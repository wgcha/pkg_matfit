"""가짜 원격 HPC 게이트웨이(단계 21 시험용): REST 네 단계(업로드·제출·상태·결과)를 127.0.0.1에서 흉내 낸다.

제출하면 올라온 `main.k`로 가짜 LS-DYNA(`fake_lsdyna.py`)를 바로 돌려 결과 폴더를 만들고, 상태는 폴링마다
PENDING ×`pending_polls` → RUNNING ×`running_polls` → COMPLETED/FAILED로 넘어간다. `hold=True`면 PENDING에 머문다.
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
                self.params_seen.append({"app": form["app"][0], **params})
                return h._reply(200, {"id": self._start(uid)})
            job = self.jobs[parts[2]]
            if method == "DELETE":
                job.state = "CANCELLED"
                job.states = ["CANCELLED"]
                return h._reply(200, {"id": job.jid, "state": "CANCELLING"})
            if len(parts) == 3:
                self._advance(job)
                body = {"id": job.jid, "state": job.state}
                if job.state in ("COMPLETED", "FAILED"):
                    body["exit_code"] = job.exit_code
                    body["has_result"] = True
                n = int(q.get("log_lines", ["20"])[0])
                log = (job.folder / "slurm.out").read_text(encoding="utf-8", errors="replace").splitlines()
                body["log"] = "\n".join(log[-n:])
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
        states = ["PENDING"] * self.pending_polls + ["RUNNING"] * self.running_polls + [final]
        self.jobs[jid] = _Job(jid, folder, states, res.returncode)
        return jid

    def _advance(self, job: _Job) -> None:
        if self.hold and job.state == "PENDING":
            return
        if job.states:
            job.state = job.states.pop(0)
