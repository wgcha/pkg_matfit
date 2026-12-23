"""가짜 원격 HPC 게이트웨이(단계 21 시험용): REST 네 단계(업로드·제출·상태·결과)를 127.0.0.1에서 흉내 낸다.

제출하면 올라온 `main.k`로 가짜 LS-DYNA(`fake_lsdyna.py`)를 바로 돌려 결과 폴더를 만들고, 상태는 폴링마다
PENDING ×`pending_polls` → RUNNING ×`running_polls` → COMPLETED/FAILED로 넘어간다. `hold=True`면 PENDING에 머문다.

단계 23 감시자 시험용 장애: `ghost_next`(다음 n개 잡은 `ghost_state`에 머묾 = SLURM에 안 넘어간 잡),
`prefix_states`(새 잡 상태 앞에 붙임), `post_faults`(제출 POST 응답 끊김·5xx), `list_api`(`GET /api/jobs` 목록,
`list_upload_ids=False`면 항목에 upload_id 없음),
`slurm_field`(응답에 SLURM 번호 칸), `job_get_status`(상태 조회를 그 HTTP 코드로 실패), `log_text`(로그 바꿔치기).
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FAKE = str(Path(__file__).resolve().parent / "fake_lsdyna.py")
PAT = "pat-test-token"


@dataclass
class _Job:
    jid: str
    folder: Path
    states: list[str]
    exit_code: int
    polls: int = 0
    state: str = "PENDING"
    upload_id: str = ""
    ghost: bool = False
    slurm: str = ""


@dataclass
class FakeGateway:
    root: Path
    solver_args: tuple[str, ...] = ()
    pending_polls: int = 1
    running_polls: int = 1
    hold: bool = False
    refuse_binary: bool = False            # result/file로 binout* 요청이면 415(zip으로 받게)
    extra_results: dict[str, bytes] = field(default_factory=dict)   # 결과 폴더에 더 둘 파일(d3plot 등)
    pat: str = PAT                         # 받아 주는 개인 토큰(바꾸면 예전 토큰은 401 = 만료·폐기 흉내)
    calls: list[tuple[str, str]] = field(default_factory=list)
    uploads: dict[str, dict] = field(default_factory=dict)
    jobs: dict[str, _Job] = field(default_factory=dict)
    params_seen: list[dict] = field(default_factory=list)
    # 단계 23 감시자 시험
    ghost_next: int = 0                    # 다음 n개 잡은 ghost_state에 머문다(SLURM에 넘어가지 않음)
    ghost_state: str = "SUBMITTED"
    prefix_states: tuple[str, ...] = ()    # 새 잡 상태 앞에 붙임(예: SUBMITTED 몇 번 뒤에 나타남)
    post_faults: list[str] = field(default_factory=list)   # 제출 POST마다 하나씩: drop|drop_after_create|<코드>[_after_create]
    list_api: bool = False                 # GET /api/jobs 목록 제공(아니면 404)
    list_upload_ids: bool = True           # 목록 항목에 upload_id 칸을 넣는다
    slurm_field: bool = False              # 잡 응답에 slurm_job_id(ghost면 null)
    job_get_status: int | None = None      # 설정하면 GET /api/jobs/<id>를 그 코드로 실패(연결 장애 흉내)
    log_text: str | None = None            # 설정하면 잡 로그 대신 이 문자열
    pending_reason: str = ""               # PENDING 응답의 reason 칸

    def __post_init__(self) -> None:
        gw = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401 - 조용히
                pass

            def _reply(self, code: int, body: bytes | dict, ctype: str = "application/json") -> None:
                data = json.dumps(body).encode() if isinstance(body, dict) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _auth(self) -> str:
                return self.headers.get("Authorization", "").removeprefix("Bearer ").strip()

            def _body(self) -> bytes:
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _drop(self) -> None:
                """응답 없이 연결을 끊는다(클라이언트에는 '응답 전 연결 끊김')."""
                self.close_connection = True

            def _route(self, method: str) -> None:
                u = urllib.parse.urlparse(self.path)
                path = urllib.parse.unquote(u.path)
                q = urllib.parse.parse_qs(u.query)
                gw.calls.append((method, path))
                parts = [p for p in path.split("/") if p]
                if parts[:2] != ["api", "uploads"] or method == "POST":
                    if self._auth() != gw.pat:
                        return self._reply(401, {"detail": "bad token"})
                try:
                    return gw._handle(self, method, parts, q)
                except KeyError:
                    return self._reply(404, {"detail": "not found"})

            def do_GET(self):
                self._route("GET")

            def do_POST(self):
                self._route("POST")

            def do_PUT(self):
                self._route("PUT")

            def do_DELETE(self):
                self._route("DELETE")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def count(self, method: str, path: str) -> int:
        return sum(1 for m, p in self.calls if m == method and p == path)

    # ------------------------------------------------------------------ 처리
    def _handle(self, h, method: str, parts: list[str], q: dict) -> None:
        if parts[:2] == ["api", "uploads"]:
            if method == "POST" and len(parts) == 2:
                h._body()
                uid = f"u{len(self.uploads) + 1}"
                self.uploads[uid] = {"ticket": f"ticket-{uid}", "files": {}}
                return h._reply(200, {"id": uid, "ticket": f"ticket-{uid}", "expires": "2099-01-01T00:00:00Z"})
            up = self.uploads[parts[2]]
            if h._auth() != up["ticket"]:
                return h._reply(403, {"detail": "bad ticket"})
            if method == "PUT" and len(parts) == 4:
                up["files"][parts[3]] = h._body()
                return h._reply(200, {"ok": True})
            if method == "GET" and len(parts) == 3:
                files = [{"name": n, "size": len(b)} for n, b in up["files"].items()]
                return h._reply(200, {"id": parts[2], "files": files, "bytes": sum(len(b) for b in up["files"].values())})
        if parts[:2] == ["api", "jobs"]:
            if method == "POST" and len(parts) == 2:
                form = urllib.parse.parse_qs(h._body().decode())
                uid = form["upload_id"][0]
                params = json.loads(form["params"][0])
                fault = self.post_faults.pop(0) if self.post_faults else ""
                code, _, after = fault.partition("_after_")
                if fault == "drop":
                    return h._drop()
                if code.isdigit() and not after:
                    return h._reply(int(code), {"detail": f"fault {code}"})
                self.params_seen.append({"app": form["app"][0], **params})
                jid = self._start(uid)
                if fault == "drop_after_create":
                    return h._drop()
                if code.isdigit():
                    return h._reply(int(code), {"detail": f"fault {code}"})
                return h._reply(200, {"id": jid})
            if method == "GET" and len(parts) == 2:
                if not self.list_api:
                    raise KeyError(parts)
                return h._reply(200, {"jobs": [{"id": j.jid, "state": j.state,
                                                **({"upload_id": j.upload_id} if self.list_upload_ids else {})}
                                               for j in self.jobs.values()]})
            job = self.jobs[parts[2]]
            if method == "DELETE":
                job.state = "CANCELLED"
                job.states = ["CANCELLED"]
                return h._reply(200, {"id": job.jid, "state": "CANCELLING"})
            if len(parts) == 3:
                if self.job_get_status is not None:
                    return h._reply(self.job_get_status, {"detail": "gateway trouble"})
                self._advance(job)
                body = {"id": job.jid, "state": job.state}
                if self.slurm_field:
                    body["slurm_job_id"] = None if job.ghost else job.slurm
                if job.state == "PENDING" and self.pending_reason:
                    body["reason"] = self.pending_reason
                if job.state in ("COMPLETED", "FAILED"):
                    body["exit_code"] = job.exit_code
                    body["has_result"] = True
                n = int(q.get("log_lines", ["20"])[0])
                text = self.log_text if self.log_text is not None else (
                    (job.folder / "slurm.out").read_text(encoding="utf-8", errors="replace"))
                body["log"] = "\n".join(text.splitlines()[-n:])
                return h._reply(200, body)
            if parts[3] == "result" and len(parts) == 4:
                files = [{"name": p.name, "size": p.stat().st_size, "mtime": 0}
                         for p in sorted(job.folder.iterdir()) if p.is_file() and p.name != "main.k"]
                return h._reply(200, {"files": files})
            if parts[3] == "result" and parts[4] == "file":
                name = "/".join(parts[5:])
                if self.refuse_binary and name.startswith("binout"):
                    return h._reply(415, {"detail": "binary not served here"})
                return h._reply(200, (job.folder / name).read_bytes(), "application/octet-stream")
            if parts[3] == "result.zip":
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as z:
                    for p in sorted(job.folder.iterdir()):
                        if p.is_file():
                            z.writestr(f"result/{p.name}", p.read_bytes())
                return h._reply(200, buf.getvalue(), "application/zip")
        raise KeyError(parts)

    def _start(self, uid: str) -> str:
        jid = f"j{len(self.jobs) + 1}"
        folder = self.root / jid
        folder.mkdir(parents=True)
        for name, data in self.uploads[uid]["files"].items():
            (folder / name).write_bytes(data)
        res = subprocess.run([sys.executable, FAKE, "i=main.k", *self.solver_args], cwd=folder,
                             capture_output=True, text=True, check=False)
        (folder / "slurm.out").write_text(res.stdout + res.stderr + "\nslurm: job finished\n", encoding="utf-8")
        for name, data in self.extra_results.items():
            (folder / name).write_bytes(data)
        final = "COMPLETED" if res.returncode == 0 else "FAILED"
        states = (list(self.prefix_states) + ["PENDING"] * self.pending_polls + ["RUNNING"] * self.running_polls
                  + [final])
        ghost = self.ghost_next > 0
        if ghost:
            self.ghost_next -= 1
            states = [self.ghost_state]
        self.jobs[jid] = _Job(jid, folder, states, res.returncode, upload_id=uid, ghost=ghost,
                              slurm=str(1000 + len(self.jobs)))
        return jid

    def _advance(self, job: _Job) -> None:
        if job.ghost and job.state != "CANCELLED":
            job.state = self.ghost_state                    # SLURM에 넘어가지 않은 잡: 그 상태에 머문다
            return
        if self.hold and job.state == "PENDING":
            return
        if job.states:
            job.state = job.states.pop(0)
