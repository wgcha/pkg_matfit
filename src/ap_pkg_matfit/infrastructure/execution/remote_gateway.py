"""원격 HPC 게이트웨이 실행기(단계 21): 사내 SLURM 클러스터 앞의 REST 게이트웨이로 LS-DYNA 잡을 제출·대기·회수한다.

sbatch를 직접 쓰지 않는다. 게이트웨이가 SLURM 제출과 로그(`slurm.out`) 회수를 맡고, 이 실행기는 REST 네 단계만 쓴다.
1. 입력: `POST /api/uploads`(개인 토큰) → 업로드 id·티켓, `PUT /api/uploads/<id>/<파일>`(티켓), `GET`으로 크기 확인.
   덱의 `*INCLUDE`(실행 공유 폴더의 model.k 등)는 `main.k` 하나로 합쳐 올린다(주 입력 파일이 하나뿐이 되게).
2. 제출: `POST /api/jobs`(app·params{ncpu,memory}·upload_id) → 원격 잡 id. 시도 폴더 `remote_job.json`에 기록한다
   (앱·worker를 다시 켜도 같은 시도를 다시 붙잡아 중복 제출하지 않는다, `adopt`).
3. 대기: `GET /api/jobs/<id>` 폴링. PENDING은 대기, 타임아웃은 RUNNING부터 센다. 취소는 `DELETE`.
4. 결과: `GET /api/jobs/<id>/result`(목록) → 판독에 쓰는 파일만 `result/file/<경로>`로 받는다(d3plot 등은 받지 않음).
   파일 하나 받기가 거부되면 `result.zip`에서 같은 파일만 꺼낸다.

개인 토큰(PAT)은 프로필·프로젝트 폴더·로그에 두지 않는다: 환경 변수 `AP_PKG_MATFIT_HPC_TOKEN` 또는 이 컴퓨터 사용자
폴더의 `gateway_tokens.json`(머신 프로필 기본 폴더)에서 읽는다. 게이트웨이 주소도 잡 폴더 기록에 남기지 않는다.
"""
from __future__ import annotations

import io
import json
import os
import posixpath
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from ap_pkg_matfit.application.ports import (
    Clock, ExecutionProfile, JobHandle, JobSpec, JobState, JobStatus,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes

from ..files.project_files import LocalProjectFiles
from .local_process import DONE_FILE

TOKEN_ENV = "AP_PKG_MATFIT_HPC_TOKEN"
TOKEN_FILE = "gateway_tokens.json"
REMOTE_JOB_FILE = "remote_job.json"
LOG_FILE = "slurm.out"
HTTP_TIMEOUT_S = 60.0
SUBMIT_TRIES = 3                       # 업로드 단계(제출 POST 전) 일시 장애 재시도
SUBMIT_BACKOFF_S = (5.0, 15.0)
LOG_LINES_ON_FAIL = 200
_MAX_INCLUDE_DEPTH = 10
_PENDING = frozenset({"PENDING", "QUEUED", "SUBMITTED", "CONFIGURING", "REQUEUED", "SUSPENDED", "WAITING"})
_RUNNING = frozenset({"RUNNING", "COMPLETING", "STAGING", "STAGE_OUT", "CANCELLING", "UPLOADING"})
_FAILED = frozenset({"FAILED", "TIMEOUT", "NODE_FAIL", "OUT_OF_MEMORY", "BOOT_FAIL", "PREEMPTED", "DEADLINE",
                     "ERROR"})
_LOG_NAMES = ("d3hsp", "messag", "status.out", LOG_FILE)
_MES_RE = re.compile(r"^mes\d{4}$")


# ---------------------------------------------------------------------------------------------- 토큰

def token_path() -> Path:
    """개인 토큰 파일: 머신 프로필 **기본** 폴더(`%APPDATA%\\ap_pkg_matfit`)의 `gateway_tokens.json`.
    `AP_PKG_MATFIT_MACHINE_PROFILE`로 머신 프로필을 공유 위치에 둬도 토큰은 사용자 폴더에만 둔다."""
    from ..files.profiles import default_machine_profile_path   # 순환 import 회피
    return default_machine_profile_path().parent / TOKEN_FILE


def _read_tokens() -> dict:
    p = token_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def read_token(profile_id: str) -> str:
    """환경 변수 → 사용자 폴더 토큰 파일의 프로필 항목. 없으면 ""."""
    env = os.environ.get(TOKEN_ENV, "").strip()
    if env:
        return env
    v = _read_tokens().get(profile_id, "")
    return v.strip() if isinstance(v, str) else ""


def token_saved(profile_id: str) -> bool:
    return bool(read_token(profile_id))


def save_token(profile_id: str, token: str) -> None:
    """프로필 토큰 저장(빈 값이면 지움). 원자적 쓰기, 다른 프로필 항목 보존."""
    data = _read_tokens()
    token = token.strip()
    if token:
        data[profile_id] = token
    elif profile_id in data:
        del data[profile_id]
    else:
        return
    p = token_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:  # pragma: no cover - Windows는 사용자 폴더 ACL에 맡긴다
        pass
    os.replace(tmp, p)


# ---------------------------------------------------------------------------------------------- HTTP

class GatewayUnavailable(Exception):
    """연결 실패·시간 초과·5xx: 잠시 뒤 다시 시도할 수 있는 장애."""


class GatewayHTTPError(Exception):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body


def _short(e: BaseException) -> str:
    return (str(e) or type(e).__name__)[:200]


class GatewayClient:
    """게이트웨이 REST 호출(표준 라이브러리 urllib). TLS 검증은 끄지 않는다(Windows 인증서 저장소 사용)."""

    def __init__(self, base_url: str, token: str, timeout: float = HTTP_TIMEOUT_S) -> None:
        self._base = base_url.rstrip("/")
        self._token = token
        self._timeout = timeout

    def _url(self, path: str, query: Mapping[str, object] | None = None) -> str:
        url = self._base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        return url

    def _send(self, method: str, path: str, *, token: str | None = None, data: bytes | None = None,
              content_type: str = "", query: Mapping[str, object] | None = None,
              sink: io.BufferedIOBase | None = None) -> bytes:
        req = urllib.request.Request(self._url(path, query), data=data, method=method)
        req.add_header("Authorization", f"Bearer {token or self._token}")
        req.add_header("Accept", "application/json, */*")
        if content_type:
            req.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                if sink is None:
                    return resp.read()
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        return b""
                    sink.write(chunk)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace") if e.fp is not None else ""
            if e.code >= 500 or e.code == 429:
                raise GatewayUnavailable(f"HTTP {e.code}: {body[:200]}") from e
            raise GatewayHTTPError(e.code, body) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            raise GatewayUnavailable(_short(getattr(e, "reason", e))) from e

    def _json(self, method: str, path: str, **kw) -> dict:
        raw = self._send(method, path, **kw)
        try:
            obj = json.loads(raw or b"{}")
        except json.JSONDecodeError as e:
            raise GatewayHTTPError(200, f"JSON이 아닌 응답: {raw[:120]!r}") from e
        return obj if isinstance(obj, dict) else {"items": obj}

    # 1. 입력
    def create_upload(self) -> tuple[str, str]:
        up = self._json("POST", "/api/uploads")          # 본문 없음(Content-Length 0)
        uid = str(up.get("id") or up.get("upload_id") or "")
        ticket = str(up.get("ticket") or up.get("token") or "")
        if not uid or not ticket:
            raise GatewayHTTPError(200, f"업로드 응답에 id·ticket이 없다: {sorted(up)}")
        return uid, ticket

    def put_file(self, upload_id: str, ticket: str, name: str, data: bytes) -> None:
        self._send("PUT", f"/api/uploads/{_q(upload_id)}/{_q(name)}", token=ticket, data=data,
                   content_type="application/octet-stream")

    def upload_info(self, upload_id: str, ticket: str) -> dict:
        return self._json("GET", f"/api/uploads/{_q(upload_id)}", token=ticket)

    # 2. 제출
    def submit(self, app: str, params: Mapping[str, object], upload_id: str) -> str:
        body = urllib.parse.urlencode({"app": app, "params": json.dumps(dict(params)),
                                       "upload_id": upload_id}).encode("utf-8")
        j = self._json("POST", "/api/jobs", data=body, content_type="application/x-www-form-urlencoded")
        jid = str(j.get("id") or j.get("job_id") or "")
        if not jid:
            raise GatewayHTTPError(200, f"실행 요청 응답에 job id가 없다: {sorted(j)}")
        return jid

    # 3. 대기·취소
    def job(self, job_id: str, log_lines: int = 0) -> dict:
        obj = self._json("GET", f"/api/jobs/{_q(job_id)}", query={"log_lines": log_lines} if log_lines else None)
        inner = obj.get("job")
        return inner if "state" not in obj and isinstance(inner, dict) else obj

    def cancel(self, job_id: str) -> None:
        self._send("DELETE", f"/api/jobs/{_q(job_id)}")

    # 4. 결과
    def result_list(self, job_id: str) -> list[dict]:
        obj = self._json("GET", f"/api/jobs/{_q(job_id)}/result")
        items = obj.get("files", obj.get("items", []))
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []

    def result_file(self, job_id: str, path: str) -> bytes:
        return self._send("GET", f"/api/jobs/{_q(job_id)}/result/file/{_q(path, safe='/')}")

    def result_zip(self, job_id: str, sink: io.BufferedIOBase) -> None:
        self._send("GET", f"/api/jobs/{_q(job_id)}/result.zip", sink=sink)


def _q(s: str, safe: str = "") -> str:
    return urllib.parse.quote(str(s), safe=safe)


def describe_gateway_error(e: BaseException) -> str:
    if isinstance(e, GatewayHTTPError):
        if e.status in (401, 403):
            return (f"게이트웨이가 토큰을 거부했다(HTTP {e.status}). 게이트웨이 포털 'API 토큰' 화면에서 PAT를 다시 발급해 "
                    "1. 환경 > 솔버 실행 설정에 넣으세요.")
        return f"게이트웨이 오류 {e}"
    return f"게이트웨이 연결 실패: {e}"


def check_connection(url: str, token: str, app: str = "lsdyna",
                     client_factory: Callable[[str, str], GatewayClient] = GatewayClient) -> str:
    """연결 시험: 업로드 티켓을 하나 발급받고(24 h 뒤 자동 만료, 파일은 올리지 않음) 그 업로드를 조회한다."""
    if not url.strip():
        raise MatfitError(ErrorCode.INVALID_INPUT, "게이트웨이 주소를 입력하세요")
    if not url.strip().lower().startswith("https://"):
        raise MatfitError(ErrorCode.INVALID_INPUT, "게이트웨이 주소는 https://로 시작해야 한다")
    if not token.strip():
        raise MatfitError(ErrorCode.INVALID_INPUT, "개인 토큰(PAT)을 입력하세요")
    c = client_factory(url.strip(), token.strip())
    try:
        uid, ticket = c.create_upload()
        c.upload_info(uid, ticket)
    except (GatewayHTTPError, GatewayUnavailable) as e:
        raise MatfitError(ErrorCode.NOT_FOUND, describe_gateway_error(e)) from e
    return f"연결됨: 토큰 확인, 업로드 티켓 발급 가능(앱 {app})"


# ---------------------------------------------------------------------------------------------- 덱 합치기

_KW_RE = re.compile(rb"^\*([A-Za-z_0-9]+)")


def _keyword(line: bytes) -> str | None:
    m = _KW_RE.match(line)
    return m.group(1).decode("ascii").upper() if m else None


def _include_target(base_dir: str, name: str) -> str:
    name = name.strip().replace("\\", "/")
    if not name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"원격 실행은 프로젝트 안 상대 *INCLUDE만 합칠 수 있다: {name!r}")
    rel = posixpath.normpath(posixpath.join(base_dir, name)) if base_dir else posixpath.normpath(name)
    if rel.startswith("../") or rel == "..":
        raise MatfitError(ErrorCode.INVALID_INPUT, f"*INCLUDE가 프로젝트 밖을 가리킨다: {name!r}")
    return rel


def flatten_deck(files: LocalProjectFiles, main_rel: str) -> bytes:
    """`main.k`의 `*INCLUDE`를 그 파일 내용으로 바꿔 넣은 한 파일(재귀). 포함 파일의 `*KEYWORD` 줄과 `*END`(그 뒤 포함)는
    뺀다. `*INCLUDE_PATH`·`*INCLUDE_TRANSFORM` 등 변형은 지원하지 않는다(INVALID_INPUT)."""

    def expand(rel: str, depth: int, stack: tuple[str, ...], top: bool) -> list[bytes]:
        if depth > _MAX_INCLUDE_DEPTH:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"*INCLUDE가 너무 깊다: {' > '.join(stack)}")
        if rel in stack:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"*INCLUDE 순환: {' > '.join(stack + (rel,))}")
        lines = files.read_bytes(rel).splitlines(keepends=True)
        base = posixpath.dirname(rel)
        out: list[bytes] = []
        i = 0
        while i < len(lines):
            line = lines[i]
            kw = _keyword(line)
            if kw == "END" and not top:
                break
            if kw == "KEYWORD" and not top:
                i += 1
                continue
            if kw is not None and kw.startswith("INCLUDE"):
                if kw != "INCLUDE":
                    raise MatfitError(ErrorCode.INVALID_INPUT, f"원격 실행에서 지원하지 않는 *{kw}: {rel}")
                i += 1
                while i < len(lines) and lines[i].lstrip().startswith(b"$"):
                    i += 1
                if i >= len(lines):
                    raise MatfitError(ErrorCode.INVALID_INPUT, f"*INCLUDE 파일 이름이 없다: {rel}")
                name = lines[i].decode("utf-8", errors="replace").rstrip("\r\n")
                while name.rstrip().endswith(" +") and i + 1 < len(lines):   # 긴 이름 이어 쓰기
                    i += 1
                    name = name.rstrip()[:-2] + lines[i].decode("utf-8", errors="replace").strip()
                target = _include_target(base, name)
                out.append(f"$ ---- *INCLUDE {target} (원격 실행용으로 합침)\n".encode("utf-8"))
                body = expand(target, depth + 1, stack + (rel,), False)
                out.extend(body)
                if body and not body[-1].endswith((b"\n", b"\r")):
                    out.append(b"\n")
                i += 1
                continue
            out.append(line)
            i += 1
        return out

    return b"".join(expand(main_rel, 0, (), True))


# ---------------------------------------------------------------------------------------------- 실행기

@dataclass
class _Job:
    spec: JobSpec
    remote_id: str
    submitted_utc: str
    running_since: float | None = None        # RUNNING을 처음 본 시각(monotonic)
    unreachable_since: float | None = None    # 폴링 연속 실패 시작(monotonic)
    fetch_fail_since: float | None = None     # 완료 후 결과 받기 연속 실패 시작(monotonic)
    auth_fail_since: float | None = None      # 토큰 거부(401·403) 연속 시작(monotonic)
    remote_state: str = ""
    status: JobStatus | None = None


class GatewayExecutor:  # JobExecutor
    """`executor="remote_gateway"` 실행기. 실패 분류는 로컬 실행기와 같은 코드를 쓴다.

    - 게이트웨이 일시 장애(연결 실패·5xx)로 제출하지 못하면 `LICENSE_UNAVAILABLE`(사유에 '게이트웨이 연결 실패')로
      돌려 실행기 공통의 자원 대기·재시도 경로(license_wait_s × license_max_retries)를 탄다.
    - 토큰 거부(401·403)·덱 합치기 실패는 재시도하지 않는다(INVALID_INPUT).
    - 원격 FAILED: 로그 꼬리(`slurm.out`)에 라이선스 문구가 있으면 `LICENSE_UNAVAILABLE`, 아니면 `NUMERICAL_FAILURE`.
    - 폴링이 job_timeout_s보다 오래 연속 실패하면 `SOLVER_TIMEOUT`(원격 잡 취소 요청 후).
    - 실행 중 토큰 거부(PAT 만료·폐기): 저장 토큰을 다시 읽어 바뀌었으면 새 토큰으로 이어서 폴링·결과 받기를 한다.
      그대로면 RUNNING으로 기다리고(이미 제출한 원격 잡을 잃지 않게), job_timeout_s를 넘으면 `INVALID_INPUT`.
    """

    def __init__(self, files: LocalProjectFiles, profile: ExecutionProfile, clock: Clock, *,
                 token: str | None = None, client: GatewayClient | None = None,
                 monotonic: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._files = files
        self._profile = profile
        self._clock = clock
        self._mono = monotonic
        self._sleep = sleep
        self._token = read_token(profile.profile_id) if token is None else token
        self._client = client if client is not None else GatewayClient(profile.gateway_url, self._token)
        self._client_injected = client is not None
        self._jobs: dict[tuple[str, str | None], _Job] = {}
        self._patterns = tuple(re.compile(p) for p in profile.license_patterns)

    # -------------------------------------------------------------- 내부

    def _wd(self, spec: JobSpec) -> Path:
        return self._files.root.joinpath(*spec.workdir.path.split("/"))

    def _done(self, job: _Job, status: JobStatus) -> JobStatus:
        job.status = status
        self._files.write_json_atomic(f"{job.spec.workdir.path}/{DONE_FILE}", {
            "job_id": job.spec.job_id, "pid": None, "remote_job_id": job.remote_id or None,
            "remote_state": job.remote_state or None,
            "exit_code": status.exit_code, "state": status.state.value,
            "error_code": None if status.error_code is None else str(status.error_code),
            "started_utc": job.submitted_utc, "finished_utc": self._clock.now_utc(), "detail": status.detail,
        }, kind="done")
        return status

    def _failed_at_submit(self, spec: JobSpec, code: ErrorCode, detail: str) -> JobHandle:
        now = self._clock.now_utc()
        job = _Job(spec, "", now)
        key = (spec.job_id, f"local-{uuid.uuid4().hex[:8]}")
        self._jobs[key] = job
        self._done(job, JobStatus(JobState.FAILED, None, code, detail))
        return JobHandle(spec.job_id, None, now, scheduler_id=key[1])

    def _refresh_token(self) -> bool:
        """저장 토큰(환경 변수·사용자 폴더)이 지금 쓰는 것과 다르면 새 토큰으로 바꾼다. 바꿨으면 True."""
        new = read_token(self._profile.profile_id)
        if not new or new == self._token:
            return False
        self._token = new
        if not self._client_injected:
            self._client = GatewayClient(self._profile.gateway_url, new)
        return True

    def _auth_wait(self, job: _Job, e: GatewayHTTPError) -> JobStatus:
        """실행 중 토큰 거부: 새 토큰이 있으면 다음 폴링부터 그것으로, 없으면 job_timeout_s까지 기다린다."""
        if self._refresh_token():
            job.auth_fail_since = None
            return JobStatus(JobState.RUNNING, None, None, "새 토큰으로 다시 확인")
        now = self._mono()
        if job.auth_fail_since is None:
            job.auth_fail_since = now
        if now - job.auth_fail_since > job.spec.timeout_s:
            return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.INVALID_INPUT,
                                             f"{describe_gateway_error(e)} 원격 작업 {job.remote_id}은 게이트웨이에 남아 있을 수 있다."))
        return JobStatus(JobState.RUNNING, None, None,
                         "토큰 거부: 솔버 실행 설정에 새 PAT를 넣으면 이어서 확인합니다")

    def _params(self) -> dict:
        p: dict = {"ncpu": int(self._profile.ncpu)}
        if self._profile.memory:
            p["memory"] = self._profile.memory
        return p

    def _upload(self, name: str, data: bytes) -> str:
        last: Exception | None = None
        for k in range(SUBMIT_TRIES):
            try:
                uid, ticket = self._client.create_upload()
                self._client.put_file(uid, ticket, name, data)
                info = self._client.upload_info(uid, ticket)
                got = _uploaded_bytes(info, name)
                if got is not None and got != len(data):
                    raise GatewayUnavailable(f"업로드 크기 불일치 {got} != {len(data)}")
                return uid
            except GatewayUnavailable as e:
                last = e
                if k < SUBMIT_TRIES - 1:
                    self._sleep(SUBMIT_BACKOFF_S[min(k, len(SUBMIT_BACKOFF_S) - 1)])
        assert last is not None
        raise last

    def _logs_text(self, job: _Job) -> str:
        wd = self._wd(job.spec)
        texts = []
        for name in _LOG_NAMES:
            p = wd / name
            if p.is_file():
                texts.append(p.read_bytes().decode("utf-8", errors="replace"))
        for p in sorted(wd.glob("mes[0-9][0-9][0-9][0-9]"))[:2]:
            texts.append(p.read_bytes().decode("utf-8", errors="replace"))
        return "\n".join(texts)

    def _save_log(self, job: _Job, info: Mapping[str, object]) -> str:
        log = info.get("log") or info.get("log_tail") or info.get("tail") or ""
        if isinstance(log, list):
            log = "\n".join(str(x) for x in log)
        text = str(log)
        if text:
            self._files.write_bytes_atomic(f"{job.spec.workdir.path}/{LOG_FILE}", text.encode("utf-8"),
                                           kind="remote_log")
        return text

    def _wanted(self, job: _Job, name: str) -> str | None:
        """결과 목록 이름 → 잡 폴더에 둘 파일 이름(판독·진단에 쓰는 것만). 아니면 None."""
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        if not base or base in (".", "..") or base.endswith((".tmp", ".lock")):
            return None
        low = base.lower()
        sources = {c.source.lower() for c in job.spec.deck.output_mapping.channels}
        if low in sources or low.startswith("binout") or low in _LOG_NAMES or _MES_RE.match(low):
            return base
        return None

    def _fetch_results(self, job: _Job, *, logs_only: bool = False) -> list[str]:
        """판독에 필요한 결과 파일을 잡 폴더로 받는다. 받은 파일 이름 목록."""
        listing = self._client.result_list(job.remote_id)
        picks: list[tuple[str, str]] = []
        for item in listing:
            name = str(item.get("name") or item.get("path") or "")
            local = self._wanted(job, name)
            if local is None or (logs_only and local.lower() not in _LOG_NAMES and not _MES_RE.match(local.lower())):
                continue
            picks.append((name, local))
        got: list[str] = []
        zip_needed: list[tuple[str, str]] = []
        for name, local in picks:
            try:
                data = self._client.result_file(job.remote_id, name)
            except GatewayHTTPError as e:
                if e.status in (401, 403):
                    raise
                zip_needed.append((name, local))      # 바이너리 등 파일 하나 받기가 안 되면 zip에서
                continue
            self._files.write_bytes_atomic(f"{job.spec.workdir.path}/{local}", data, kind="remote_result")
            got.append(local)
        if zip_needed and not logs_only:
            got += self._from_zip(job, zip_needed)
        return got

    def _from_zip(self, job: _Job, picks: list[tuple[str, str]]) -> list[str]:
        wd = self._wd(job.spec)
        part = wd / f".result-{uuid.uuid4().hex[:8]}.zip"
        got: list[str] = []
        try:
            with open(part, "wb") as f:
                self._client.result_zip(job.remote_id, f)
            want = {n.replace("\\", "/").lstrip("./"): loc for n, loc in picks}
            by_base = {n.rsplit("/", 1)[-1]: loc for n, loc in want.items()}
            with zipfile.ZipFile(part) as z:
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    n = info.filename.replace("\\", "/").lstrip("./")
                    loc = want.get(n) or by_base.get(n.rsplit("/", 1)[-1])
                    if loc is None or loc in got:
                        continue
                    self._files.write_bytes_atomic(f"{job.spec.workdir.path}/{loc}", z.read(info),
                                                   kind="remote_result")
                    got.append(loc)
        except zipfile.BadZipFile as e:
            raise GatewayHTTPError(200, f"result.zip 형식 오류: {e}") from e
        finally:
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass
        return got

    def _missing_outputs(self, job: _Job) -> list[str]:
        wd = self._wd(job.spec)
        if any(wd.glob("binout*")):
            return []
        need = sorted({c.source for c in job.spec.deck.output_mapping.channels})
        return [n for n in need if not (wd / n).is_file()]

    def _is_license(self, text: str) -> bool:
        return any(p.search(text) for p in self._patterns)

    def _on_failed(self, job: _Job, info: Mapping[str, object], state: str) -> JobStatus:
        try:
            full = self._client.job(job.remote_id, LOG_LINES_ON_FAIL)
        except (GatewayUnavailable, GatewayHTTPError):
            full = dict(info)
        log = self._save_log(job, full)
        try:
            self._fetch_results(job, logs_only=True)          # d3hsp·messag(진단용, 실패해도 무시)
        except (GatewayUnavailable, GatewayHTTPError):
            pass
        code = _int(full.get("exit_code", info.get("exit_code")))
        text = log + "\n" + self._logs_text(job)
        if self._is_license(text):
            return self._done(job, JobStatus(JobState.FAILED, code, ErrorCode.LICENSE_UNAVAILABLE,
                                             f"라이선스 불가(원격 {state})"))
        last = _last_line(log) or _last_line(self._logs_text(job))
        detail = f"원격 작업 {state}" + (f" 종료 코드 {code}" if code is not None else "") + (f": {last}" if last else "")
        return self._done(job, JobStatus(JobState.FAILED, code, ErrorCode.NUMERICAL_FAILURE, detail))

    def _on_completed(self, job: _Job, info: Mapping[str, object]) -> JobStatus:
        code = _int(info.get("exit_code"))
        if code not in (None, 0):
            return self._on_failed(job, info, "COMPLETED")
        try:
            self._fetch_results(job)
        except GatewayUnavailable as e:   # 다음 폴링에서 다시 받는다(job_timeout_s 동안)
            now = self._mono()
            if job.fetch_fail_since is None:
                job.fetch_fail_since = now
            if now - job.fetch_fail_since <= job.spec.timeout_s:
                return JobStatus(JobState.RUNNING, None, None, f"결과 받기 재시도: {e}")
            self._save_log(job, info)
            return self._done(job, JobStatus(JobState.FAILED, code, ErrorCode.OUTPUT_MISSING,
                                             f"결과 받기 실패: {describe_gateway_error(e)}"))
        except GatewayHTTPError as e:
            if e.status in (401, 403):
                return self._auth_wait(job, e)
            self._save_log(job, info)
            return self._done(job, JobStatus(JobState.FAILED, code, ErrorCode.OUTPUT_MISSING,
                                             f"결과 받기 실패: {describe_gateway_error(e)}"))
        self._save_log(job, info)
        missing = self._missing_outputs(job)
        if missing and self._is_license(self._logs_text(job)):
            return self._done(job, JobStatus(JobState.FAILED, code, ErrorCode.LICENSE_UNAVAILABLE,
                                             f"라이선스 불가(정상 종료, 출력 없음: {','.join(missing)})"))
        return self._done(job, JobStatus(JobState.FINISHED, 0 if code is None else code))

    def _register(self, spec: JobSpec, remote_id: str, submitted_utc: str) -> JobHandle:
        self._jobs[(spec.job_id, remote_id)] = _Job(spec, remote_id, submitted_utc)
        return JobHandle(spec.job_id, None, submitted_utc, scheduler_id=remote_id)

    # -------------------------------------------------------------- 공개(JobExecutor)

    def submit(self, spec: JobSpec) -> JobHandle:
        self._wd(spec).mkdir(parents=True, exist_ok=True)
        if not self._profile.gateway_url:
            return self._failed_at_submit(spec, ErrorCode.INVALID_INPUT,
                                          "게이트웨이 주소 미설정: 1. 환경 > 솔버 실행 설정에서 등록")
        if not self._token:
            return self._failed_at_submit(spec, ErrorCode.INVALID_INPUT,
                                          "게이트웨이 개인 토큰 없음: 1. 환경 > 솔버 실행 설정에서 입력")
        try:
            data = flatten_deck(self._files, spec.deck.main.path)
        except MatfitError as e:
            return self._failed_at_submit(spec, e.code, f"원격 입력 만들기 실패: {e.message}")
        name = spec.deck.main.path.rsplit("/", 1)[-1]
        for retry in (True, False):
            try:
                uid = self._upload(name, data)
                rid = self._client.submit(self._profile.gateway_app, self._params(), uid)
                break
            except GatewayUnavailable as e:
                return self._failed_at_submit(spec, ErrorCode.LICENSE_UNAVAILABLE, describe_gateway_error(e))
            except GatewayHTTPError as e:
                if retry and e.status in (401, 403) and self._refresh_token():
                    continue                       # 실행 중 PAT를 새로 넣었으면 한 번 더
                return self._failed_at_submit(spec, ErrorCode.INVALID_INPUT, describe_gateway_error(e))
        now = self._clock.now_utc()
        self._files.write_json_atomic(f"{spec.workdir.path}/{REMOTE_JOB_FILE}", {
            "remote_job_id": rid, "upload_id": uid, "app": self._profile.gateway_app, "params": self._params(),
            "input": name, "input_bytes": len(data), "input_sha256": sha256_bytes(data),
            "input_fingerprint": spec.input_fingerprint, "submitted_utc": now,
        }, kind="remote_job")
        return self._register(spec, rid, now)

    def adopt(self, spec: JobSpec) -> JobHandle | None:
        """장애 전 이 시도 폴더에서 제출한 원격 잡을 다시 붙잡는다(재제출 없음). 기록이 없거나 이미 끝났으면 None."""
        rel = f"{spec.workdir.path}/{REMOTE_JOB_FILE}"
        if not self._files.exists(rel) or self._files.exists(f"{spec.workdir.path}/{DONE_FILE}"):
            return None
        try:
            rec = self._files.read_json(rel)
        except MatfitError:
            return None
        if not isinstance(rec, dict) or not rec.get("remote_job_id"):
            return None
        if rec.get("input_fingerprint") not in (None, spec.input_fingerprint):
            return None
        return self._register(spec, str(rec["remote_job_id"]), str(rec.get("submitted_utc") or ""))

    def poll(self, handle: JobHandle) -> JobStatus:
        job = self._jobs.get((handle.job_id, handle.scheduler_id))
        if job is None:
            return JobStatus(JobState.UNKNOWN, None, None, "이 실행기가 실행 요청한 해석이 아니다")
        if job.status is not None:
            return job.status
        now = self._mono()
        try:
            info = self._client.job(job.remote_id)
        except GatewayUnavailable as e:
            if job.unreachable_since is None:
                job.unreachable_since = now
            if now - job.unreachable_since > job.spec.timeout_s:
                try:
                    self._client.cancel(job.remote_id)
                except (GatewayUnavailable, GatewayHTTPError):
                    pass
                return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.SOLVER_TIMEOUT,
                                                 f"게이트웨이 응답 없음 {job.spec.timeout_s:.0f} s: {e}"))
            return JobStatus(JobState.RUNNING, None, None, f"게이트웨이 응답 없음(재시도): {e}")
        except GatewayHTTPError as e:
            if e.status in (401, 403):
                return self._auth_wait(job, e)
            return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.NOT_FOUND, describe_gateway_error(e)))
        job.unreachable_since = None
        job.auth_fail_since = None
        state = str(info.get("state") or "").upper()
        job.remote_state = state
        if state in _PENDING:
            return JobStatus(JobState.QUEUED, None, None, f"원격 {state}")
        if state == "COMPLETED":
            return self._on_completed(job, info)
        if state in _FAILED:
            return self._on_failed(job, info, state)
        if state == "CANCELLED":
            self._save_log(job, info)
            return self._done(job, JobStatus(JobState.CANCELLED, _int(info.get("exit_code")), ErrorCode.CANCELLED,
                                             "원격에서 취소됨"))
        # RUNNING·COMPLETING 등(모르는 상태도 실행 중으로 본다): 타임아웃은 실행 시작부터
        if job.running_since is None:
            job.running_since = now
        if now - job.running_since > job.spec.timeout_s:
            try:
                self._client.cancel(job.remote_id)
            except (GatewayUnavailable, GatewayHTTPError):
                pass
            self._save_log(job, info)
            return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.SOLVER_TIMEOUT,
                                             f"타임아웃 {job.spec.timeout_s} s(원격 실행 시작부터)"))
        return JobStatus(JobState.RUNNING, None, None, f"원격 {state or '상태 모름'}")

    def cancel(self, handle: JobHandle) -> None:
        job = self._jobs.get((handle.job_id, handle.scheduler_id))
        if job is None or job.status is not None:
            return
        detail = "취소(원격 작업 취소 요청)"
        try:
            self._client.cancel(job.remote_id)
        except (GatewayUnavailable, GatewayHTTPError) as e:
            detail = f"취소(원격 취소 요청 실패: {_short(e)})"
        self._done(job, JobStatus(JobState.CANCELLED, None, ErrorCode.CANCELLED, detail))


def _uploaded_bytes(info: Mapping[str, object], name: str) -> int | None:
    """업로드 조회 응답에서 그 파일 크기(모르면 None). `files: [{name, size|bytes}]`(목록에 없으면 0) 또는
    총 `bytes`(이 실행기는 업로드마다 파일 하나만 올린다)."""
    files = info.get("files")
    if isinstance(files, list):
        hit = False
        for f in files:
            fname = str(f.get("name") or f.get("path") or "") if isinstance(f, dict) else str(f)
            if fname.replace("\\", "/").rsplit("/", 1)[-1] != name:
                continue
            hit = True
            v = _int(f.get("size", f.get("bytes"))) if isinstance(f, dict) else None
            if v is not None:
                return v
        if not hit:
            return 0
    return _int(info.get("bytes"))


def _int(v: object) -> int | None:
    try:
        return None if v is None or v == "" else int(v)   # type: ignore[call-overload]
    except (TypeError, ValueError):
        return None


def _last_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-1][:200] if lines else ""
