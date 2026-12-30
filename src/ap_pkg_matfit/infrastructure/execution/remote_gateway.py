"""원격 HPC 게이트웨이 실행기(단계 21): 사내 SLURM 클러스터 앞의 REST 게이트웨이로 LS-DYNA 잡을 제출·대기·회수한다.

sbatch를 직접 쓰지 않는다. 게이트웨이가 SLURM 제출과 로그(`slurm.out`) 회수를 맡고, 이 실행기는 REST 네 단계만 쓴다.
1. 입력: `POST /api/uploads`(개인 토큰) → 업로드 id·티켓, `PUT /api/uploads/<id>/<파일>`(티켓), `GET`으로 크기 확인.
   덱의 `*INCLUDE`(실행 공유 폴더의 model.k 등)는 `main.k` 하나로 합쳐 올린다(주 입력 파일이 하나뿐이 되게).
2. 제출: `POST /api/jobs`(app·params{ncpu,memory}·upload_id) → 원격 잡 id. 시도 폴더 `remote_job.json`에 기록한다
   (앱·worker를 다시 켜도 같은 시도를 다시 붙잡아 중복 제출하지 않는다, `adopt`).
3. 대기: `GET /api/jobs/<id>` 폴링. PENDING은 대기, 타임아웃은 RUNNING부터 센다. 취소는 `DELETE`.
4. 결과: `GET /api/jobs/<id>/result`(목록) → 판독에 쓰는 파일만 `result/file/<경로>`로 받는다(d3plot 등은 받지 않음).
   파일 하나 받기가 거부되면 `result.zip`에서 같은 파일만 꺼낸다.

단계 23 전달 감시자(`remote_watch.py`): 제출 응답에 id가 왔어도 SLURM에 등록됐다는 증거가 기한(T1) 안에 없으면 옛 잡을
취소하고 다시 제출한다(시도 폴더당 최대 `watch_resubmit_max`회). POST 응답이 끊기면(시간 초과·연결 끊김·500·502·504)
잡 목록에서 업로드 id로 찾는다(T6). POST 직전에 `remote_job.json`의 `submissions`에 먼저 적어(제출 전 기록) 재시작해도
중복 제출하지 않는다. 판정·조치는 `remote_watch.jsonl`과 감시 메모(`drain_notes`, 실행 기록 `REMOTE_WATCH`)로 남긴다.

개인 토큰(PAT)은 프로필·프로젝트 폴더·로그에 두지 않는다: 환경 변수 `AP_PKG_MATFIT_HPC_TOKEN` 또는 이 컴퓨터 사용자
폴더의 `gateway_tokens.json`(머신 프로필 기본 폴더)에서 읽는다. 게이트웨이 주소도 잡 폴더 기록에 남기지 않는다.
"""
from __future__ import annotations

import dataclasses
import errno
import http.client
import io
import json
import os
import posixpath
import random
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

from ap_pkg_matfit.application.ports import (
    Clock, ExecutionProfile, JobHandle, JobSpec, JobState, JobStatus,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes

from ..files.project_files import LocalProjectFiles
from .local_process import DONE_FILE
from .remote_watch import (
    FAILED_STATES, LOG_LINES, PENDING_STATES, RUNNING_STATES, Breaker, Evidence, JobWatch, WatchPhase, WatchPolicy,
    classify, dur, pending_reason, sim_time, slurm_field, tail_hash, termination_time,
)

TOKEN_ENV = "AP_PKG_MATFIT_HPC_TOKEN"
TOKEN_FILE = "gateway_tokens.json"
REMOTE_JOB_FILE = "remote_job.json"
WATCH_FILE = "remote_watch.jsonl"      # 감시 판정·조치 기록(단계 23)
LOG_FILE = "slurm.out"
HTTP_TIMEOUT_S = 60.0
SUBMIT_TRIES = 3                       # 업로드 단계(제출 POST 전) 일시 장애 재시도
SUBMIT_BACKOFF_S = (5.0, 15.0)
LOG_LINES_ON_FAIL = 200
_MAX_INCLUDE_DEPTH = 10
_PENDING = PENDING_STATES
_RUNNING = RUNNING_STATES
_FAILED = FAILED_STATES
_LOAD_NAMES = ("rcforc",)                     # 리포트의 소재 하중이 읽는 접촉력(MPP는 binout에 있다). 없어도 실패가 아니다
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
    """연결 실패·시간 초과·5xx·429: 잠시 뒤 다시 시도할 수 있는 장애.

    `maybe_delivered`: 요청이 서버에 닿았을 수 있다(시간 초과·연결 끊김·HTTP 500·502·504 등). 제출 POST에서 이것이면
    '애매한 제출'(단계 23 T6). 연결 거부·이름 해석 실패·429·503은 닿지 않은 것으로 본다.
    `kind`: 기록·메모용 짧은 분류(주소·응답 본문 없음)."""

    def __init__(self, message: str, *, maybe_delivered: bool = False, kind: str = "") -> None:
        super().__init__(message)
        self.maybe_delivered = maybe_delivered
        self.kind = kind or "연결 실패"


class GatewayHTTPError(Exception):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body


def _short(e: object) -> str:
    return (str(e) or type(e).__name__)[:200]


# 연결 단계에서 끝난(요청이 닿지 않은) 오류 번호. Windows 소켓 오류 번호도 함께.
_NOT_SENT_ERRNO = frozenset(v for v in (
    errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH,
    getattr(errno, "WSAECONNREFUSED", None), getattr(errno, "WSAENETUNREACH", None),
    getattr(errno, "WSAEHOSTUNREACH", None)) if v is not None)


def _delivery(reason: object) -> tuple[bool, str]:
    """연결 오류 → (요청이 서버에 닿았을 수 있는가, 짧은 분류). 단계 23 §3: 연결 거부·이름 해석 실패는 닿지 않음,
    시간 초과·연결 끊김(응답 전 끊김 포함)은 닿았을 수 있음. 모르는 오류도 닿았을 수 있는 쪽(중복 방지)."""
    if isinstance(reason, socket.gaierror):
        return False, "이름 해석 실패"
    if isinstance(reason, ConnectionRefusedError):
        return False, "연결 거부"
    if isinstance(reason, ssl.SSLCertVerificationError):
        return False, "인증서 확인 실패"
    if isinstance(reason, OSError) and reason.errno in _NOT_SENT_ERRNO:
        return False, "연결 거부"
    if isinstance(reason, str):
        return False, "연결 실패"
    if isinstance(reason, TimeoutError):
        return True, "시간 초과"
    return True, "연결 끊김"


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
            if e.code >= 500 or e.code == 429:       # 503·429 = 받지 않음, 그 밖 5xx = 처리 중 실패(닿았을 수 있음)
                raise GatewayUnavailable(f"HTTP {e.code}: {body[:200]}", kind=f"HTTP {e.code}",
                                         maybe_delivered=e.code >= 500 and e.code != 503) from e
            raise GatewayHTTPError(e.code, body) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException) as e:
            reason = getattr(e, "reason", e) if isinstance(e, urllib.error.URLError) else e
            delivered, kind = _delivery(reason)
            raise GatewayUnavailable(_short(reason), maybe_delivered=delivered, kind=kind) from e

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
        """잡 상태. `{"job": {...}}` 모양이면 안쪽 칸을 바깥 칸 위에 합친다(SLURM 번호 칸이 어느 쪽에 있어도 보이게)."""
        obj = self._json("GET", f"/api/jobs/{_q(job_id)}", query={"log_lines": log_lines} if log_lines else None)
        inner = obj.get("job")
        if "state" not in obj and isinstance(inner, dict):
            return {**{k: v for k, v in obj.items() if k != "job"}, **inner}
        return obj

    def list_jobs(self) -> list[dict] | None:
        """잡 목록 `GET /api/jobs`(단계 23 T6). 목록 API가 없으면(401·403 밖의 4xx, 목록이 아닌 응답) None."""
        try:
            obj = self._json("GET", "/api/jobs")
        except GatewayHTTPError as e:
            if e.status in (401, 403):
                raise
            return None
        items = next((obj[k] for k in ("jobs", "items", "results", "data") if isinstance(obj.get(k), list)), None)
        return None if items is None else [i for i in items if isinstance(i, dict)]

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

_META_KEYS = ("app", "params", "input", "input_bytes", "input_sha256", "input_fingerprint")
# 제출 기록(`submissions[].state`, 단계 23 §4): posting(제출 전 기록) → accepted | ambiguous | not_delivered(닿지 않음)
# | rejected(4xx). accepted → ghost_cancelled(부재 판정, 옛 id 취소). ambiguous → accepted(T6 찾음) | ghost_unknown(못 찾음).
# 불변식: accepted(살아 있는 것으로 보는) 항목은 언제나 최대 1개.
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
# 응답이 끊긴 제출의 원격 잡을 끝내 확인할 수 없을 때(계약 §3·§4 남는 위험) 기록·메모 문구
UNVERIFIABLE = "응답 끊긴 실행 요청의 원격 작업을 확인할 수 없음 — HPC 웹에서 중복 작업 확인"


@dataclass
class _Job:
    spec: JobSpec
    remote_id: str                            # 지금 판독하는 원격 잡 id(애매·재제출 대기 중이면 "")
    submitted_utc: str                        # 첫 제출 시각(done.json started_utc)
    running_since: float | None = None        # RUNNING을 처음 본 시각(monotonic)
    unreachable_since: float | None = None    # 폴링 연속 실패 시작(monotonic). AMBIGUOUS에서는 잡 목록 찾기 연속 실패
                                              # (연결 실패·토큰 거부) 시작
    fetch_fail_since: float | None = None     # 완료 후 결과 받기 연속 실패 시작(monotonic)
    auth_fail_since: float | None = None      # 토큰 거부(401·403) 연속 시작(monotonic)
    remote_state: str = ""
    status: JobStatus | None = None
    # 단계 23 전달 감시자
    watch: JobWatch = field(default_factory=JobWatch)
    meta: dict = field(default_factory=dict)          # remote_job.json 고정 칸(_META_KEYS)
    subs: list[dict] = field(default_factory=list)    # 제출 기록(POST마다 한 항목, 제출 전에 먼저 적는다)
    ghost_ids: list[str] = field(default_factory=list)
    confirmed_utc: str | None = None
    progress_utc: str | None = None
    data: bytes | None = None                 # 합친 입력(재제출용, 메모리에만, 잡이 끝나면 버린다)
    upload_id: str = ""
    ticket: str = ""                          # 업로드 티켓(메모리에만 — 파일·기록·메모에 쓰지 않는다, 끝나면 버린다)
    seen: set[str] = field(default_factory=set)   # 첫 응답 칸 이름을 기록한 원격 id


class GatewayExecutor:  # JobExecutor
    """`executor="remote_gateway"` 실행기. 실패 분류는 로컬 실행기와 같은 코드를 쓴다.

    - 게이트웨이 일시 장애(연결 실패·5xx)로 제출하지 못하면 `LICENSE_UNAVAILABLE`(사유에 '게이트웨이 연결 실패')로
      돌려 실행기 공통의 자원 대기·재시도 경로(license_wait_s × license_max_retries)를 탄다.
    - 토큰 거부(401·403)·덱 합치기 실패는 재시도하지 않는다(INVALID_INPUT).
    - 원격 FAILED: 로그 꼬리(`slurm.out`)에 라이선스 문구가 있으면 `LICENSE_UNAVAILABLE`, 아니면 `NUMERICAL_FAILURE`.
    - 폴링이 job_timeout_s보다 오래 연속 실패하면 `SOLVER_TIMEOUT`(원격 잡 취소 요청 후).
    - 실행 중 토큰 거부(PAT 만료·폐기): 저장 토큰을 다시 읽어 바뀌었으면 새 토큰으로 이어서 폴링·결과 받기를 한다.
      그대로면 RUNNING으로 기다리고(이미 제출한 원격 잡을 잃지 않게), job_timeout_s를 넘으면 `INVALID_INPUT`.
    - 전달 감시(단계 23): 잡마다 `JobWatch`. 제출 POST가 애매하면(시간 초과·연결 끊김·500·502·504) 재시도하지 않고
      잡 목록에서 찾는다(T6, 목록 찾기가 job_timeout_s 넘게 막히면 `OUTPUT_MISSING` — 새 시도로 중복을 만들지 않음).
      등록 증거 없이 T1 기한이 지나면 옛 잡 `DELETE` 뒤 다시 제출(T4), 다 쓰면 `OUTPUT_MISSING`. 폴링 중 (재)제출은
      sleep하지 않는다. 시도 폴더 하나에 `accepted` 제출은 언제나 최대 1개.
    """

    def __init__(self, files: LocalProjectFiles, profile: ExecutionProfile, clock: Clock, *,
                 token: str | None = None, client: GatewayClient | None = None,
                 monotonic: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
                 rand: Callable[[], float] = random.random) -> None:
        self._files = files
        self._profile = profile
        self._clock = clock
        self._mono = monotonic
        self._sleep = sleep
        self._rand = rand                      # 재제출 대기 지터(T4)
        self._token = read_token(profile.profile_id) if token is None else token
        self._client = client if client is not None else GatewayClient(profile.gateway_url, self._token)
        self._client_injected = client is not None
        self._jobs: dict[tuple[str, str | None], _Job] = {}
        self._patterns = tuple(re.compile(p) for p in profile.license_patterns)
        self._policy = WatchPolicy.from_profile(profile)
        self._breaker = Breaker()              # 실행기(= worker) 하나에 하나(T5)
        self._slurm_gateway = False            # SLURM 번호 칸을 본 적이 있는 게이트웨이(§2.1)
        self._notes: list[tuple[str, str]] = []
        self._tokens: set[str] = {self._token} if self._token else set()   # 기록·메모에서 지울 값(_scrub)

    # -------------------------------------------------------------- 내부

    def _wd(self, spec: JobSpec) -> Path:
        return self._files.root.joinpath(*spec.workdir.path.split("/"))

    def _done(self, job: _Job, status: JobStatus) -> JobStatus:
        if status.detail:
            status = dataclasses.replace(status, detail=self._scrub(status.detail))
        job.status = status
        self._files.write_json_atomic(f"{job.spec.workdir.path}/{DONE_FILE}", {
            "job_id": job.spec.job_id, "pid": None, "remote_job_id": job.remote_id or None,
            "remote_state": job.remote_state or None,
            "exit_code": status.exit_code, "state": status.state.value,
            "error_code": None if status.error_code is None else str(status.error_code),
            "started_utc": job.submitted_utc, "finished_utc": self._clock.now_utc(), "detail": status.detail,
            "resubmits": job.watch.resubmits, "ghost_ids": list(job.ghost_ids),
        }, kind="done")
        job.data = None                       # 끝난 잡: 합친 입력·업로드 티켓은 더 쓰지 않는다(poll은 job.status만)
        job.ticket = ""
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
        self._tokens.add(new)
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
            left = f" 원격 작업 {job.remote_id}은 게이트웨이에 남아 있을 수 있다." if job.remote_id else ""
            return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.INVALID_INPUT,
                                             f"{describe_gateway_error(e)}{left}"))
        return JobStatus(JobState.RUNNING, None, None,
                         "토큰 거부: 솔버 실행 설정에 새 PAT를 넣으면 이어서 확인합니다")

    def _params(self) -> dict:
        p: dict = {"ncpu": int(self._profile.ncpu)}
        if self._profile.memory:
            p["memory"] = self._profile.memory
        return p

    def _upload(self, name: str, data: bytes, tries: int = SUBMIT_TRIES) -> tuple[str, str]:
        """새 업로드 → (업로드 id, 티켓). 티켓은 메모리에만 둔다(재제출 때 같은 업로드 재사용, 단계 23 T4).
        일시 장애는 `tries`번까지(사이에 SUBMIT_BACKOFF_S 대기). 폴링 중 (재)제출은 1번(대기 없음)."""
        last: Exception | None = None
        for k in range(tries):
            try:
                uid, ticket = self._client.create_upload()
                self._client.put_file(uid, ticket, name, data)
                info = self._client.upload_info(uid, ticket)
                got = _uploaded_bytes(info, name)
                if got is not None and got != len(data):
                    raise GatewayUnavailable(f"업로드 크기 불일치 {got} != {len(data)}")
                return uid, ticket
            except GatewayUnavailable as e:
                last = e
                if k < tries - 1:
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
        text = _log_of(info)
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
        if low in sources or low in _LOAD_NAMES or low.startswith("binout") or low in _LOG_NAMES or _MES_RE.match(low):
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

    # -------------------------------------------------------------- 단계 23: 기록·메모

    def _rel(self, job: _Job, name: str) -> str:
        return f"{job.spec.workdir.path}/{name}"

    def _scrub(self, text: str) -> str:
        """기록·메모·사유에서 게이트웨이 주소(전체 주소·host:port·호스트 이름)·토큰·업로드 티켓을 지운다
        (공개 저장소·실행 기록 보호). 호스트 이름은 길이와 무관하게, 다른 이름의 일부가 아닌 곳만 지운다."""
        out = _URL_RE.sub("<주소>", str(text))
        url = self._profile.gateway_url.strip().rstrip("/")
        tickets = {j.ticket for j in self._jobs.values() if j.ticket and j.status is None}
        for secret in sorted({url, *self._tokens, *tickets}, key=len, reverse=True):
            if secret and len(secret) >= 4:
                out = out.replace(secret, "<비공개>")
        for host in _host_forms(url):
            out = re.sub(rf"(?<![A-Za-z0-9_.-]){re.escape(host)}(?![A-Za-z0-9_-])", "<비공개>", out,
                         flags=re.IGNORECASE if "." in host else 0)   # 점 없는 짧은 이름은 앱 문구(예: HPC)와 겹치지 않게
        return out

    def _note(self, job: _Job, text: str) -> None:
        self._notes.append((job.spec.job_id, self._scrub(text)))

    def drain_notes(self) -> list[tuple[str, str]]:
        """감시 메모(job_id, 한 줄)를 비워 돌려준다. 공통 루프가 실행 기록(`REMOTE_WATCH`)으로 넘긴다(단계 23 §5)."""
        out, self._notes = self._notes, []
        return out

    def _log(self, job: _Job, trigger: str, decision: str, action: str, detail: str = "", *,
             rid: str | None = None, keys: object = None) -> None:
        """`remote_watch.jsonl` 한 줄(폴링마다가 아니라 판정·조치 때만). `keys` = 응답 칸 이름 목록(값은 쓰지 않음)."""
        rec: dict = {"utc": self._clock.now_utc(), "trigger": trigger,
                     "remote_job_id": (job.remote_id if rid is None else rid) or None,
                     "remote_state": job.remote_state or None, "decision": decision, "action": action,
                     "detail": self._scrub(detail)}
        if keys is not None:
            rec["keys"] = sorted(str(k) for k in keys)    # type: ignore[union-attr]
        self._files.append_line(self._rel(job, WATCH_FILE), json.dumps(rec, ensure_ascii=False))

    def _save(self, job: _Job) -> None:
        """`remote_job.json` v2(단계가 바뀔 때만, 원자적 쓰기): 단계 21 칸(현재 제출) + schema·submissions·watch.
        주소·토큰·티켓은 쓰지 않는다."""
        cur = job.subs[-1] if job.subs else {}
        w = job.watch
        self._files.write_json_atomic(self._rel(job, REMOTE_JOB_FILE), {
            "remote_job_id": job.remote_id or None, "upload_id": cur.get("upload_id"),
            **{k: job.meta.get(k) for k in _META_KEYS},
            "submitted_utc": cur.get("accepted_utc") or cur.get("posted_utc") or job.submitted_utc,
            "schema": 2, "submissions": job.subs,
            "watch": {"phase": w.phase.value, "confirmed_utc": job.confirmed_utc, "last_progress_utc": job.progress_utc,
                      "sim_time": w.sim_time, "end_time": w.end_time, "resubmits": w.resubmits},
        }, kind="remote_job")

    def _input(self, job: _Job) -> bytes:
        """합친 입력(재시작 뒤 재제출이면 다시 합친다 — 같은 지문의 같은 파일)."""
        if job.data is None:
            job.data = flatten_deck(self._files, job.spec.deck.main.path)
        if job.watch.end_time is None:
            job.watch.end_time = termination_time(job.data)
        return job.data

    def _reset_remote(self, job: _Job) -> None:
        job.running_since = job.unreachable_since = job.fetch_fail_since = job.auth_fail_since = None
        job.remote_state = ""

    # -------------------------------------------------------------- 단계 23: 제출(POST)

    def _reusable(self, job: _Job, data: bytes) -> bool:
        """같은 업로드를 다시 쓸 수 있나: 이 프로세스가 티켓을 갖고 있고 올라간 크기가 같다."""
        if not (job.upload_id and job.ticket):
            return False
        try:
            got = _uploaded_bytes(self._client.upload_info(job.upload_id, job.ticket), str(job.meta.get("input")))
        except (GatewayUnavailable, GatewayHTTPError):
            return False
        return got == len(data)

    def _deliver(self, job: _Job, *, resubmit: bool = False, in_poll: bool = False) -> JobStatus:
        """업로드(재제출이면 살아 있는 업로드 재사용) → 제출 전 기록 → `POST /api/jobs`.

        접수 → ACCEPTED(T1 감시). 응답이 애매(시간 초과·연결 끊김·500·502·504) → AMBIGUOUS(T6, 다시 POST 안 함).
        닿지 않음(연결 거부·이름 해석·429·503, 업로드 단계 실패) → 기존대로 `LICENSE_UNAVAILABLE`.
        토큰 거부 → 저장 토큰이 바뀌었으면 한 번 더, 아니면 `INVALID_INPUT`. 재사용 업로드가 4xx로 거부되면 새 업로드로 한 번 더.

        `in_poll`(폴링이 부른 재제출·보류 뒤 제출): 그 자리에서 기다리지 않는다(다른 잡 폴링이 멈추지 않게). 업로드 단계
        (POST 전) 일시 장애면 업로드는 1번만 하고 RESUBMIT_WAIT로 두어 다음 기한에 다시(`_retry_later`)."""
        try:
            data = self._input(job)
        except MatfitError as e:
            return self._done(job, JobStatus(JobState.FAILED, None, e.code, f"원격 입력 만들기 실패: {e.message}"))
        name = str(job.meta.get("input"))
        reuse = resubmit and self._reusable(job, data)
        token_retry = True
        while True:
            sub: dict | None = None
            try:
                if not reuse:
                    job.upload_id, job.ticket = self._upload(name, data, 1 if in_poll else SUBMIT_TRIES)
                sub = self._begin(job)
                rid = self._client.submit(self._profile.gateway_app, self._params(), job.upload_id)
            except GatewayUnavailable as e:
                if sub is not None and e.maybe_delivered:
                    return self._ambiguous(job, sub, e)
                if sub is not None:
                    self._settle(job, sub, "not_delivered", e.kind)
                elif in_poll:                          # POST 전 실패: 아무것도 제출하지 않았다 → 다음 기한에 다시
                    return self._retry_later(job, e)
                return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.LICENSE_UNAVAILABLE,
                                                 describe_gateway_error(e)))
            except GatewayHTTPError as e:
                if sub is not None:
                    self._settle(job, sub, "rejected", f"HTTP {e.status}")
                if token_retry and e.status in (401, 403) and self._refresh_token():
                    token_retry = False                # 실행 중 PAT를 새로 넣었으면 한 번 더
                    continue
                if reuse and sub is not None and 400 <= e.status < 500 and e.status not in (401, 403):
                    reuse = False                      # 재사용 업로드 거부 → 새 업로드로 한 번 더
                    continue
                return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.INVALID_INPUT,
                                                 describe_gateway_error(e)))
            return self._accepted(job, sub, rid, resubmit)

    def _begin(self, job: _Job) -> dict:
        """제출 전 기록: POST 직전에 `submissions`에 posting 항목을 먼저 쓴다(응답이 끊기거나 죽어도 흔적이 남게)."""
        sub = {"seq": len(job.subs) + 1, "upload_id": job.upload_id, "state": "posting",
               "posted_utc": self._clock.now_utc()}
        job.subs.append(sub)
        job.remote_id = ""
        self._reset_remote(job)
        job.watch.phase = WatchPhase.POSTING
        self._save(job)
        return sub

    def _settle(self, job: _Job, sub: dict, state: str, detail: str = "") -> None:
        sub["state"] = state
        if detail:
            sub["detail"] = detail
        self._save(job)

    def _accepted(self, job: _Job, sub: dict, rid: str, resubmit: bool) -> JobStatus:
        sub.update(state="accepted", remote_job_id=rid, accepted_utc=self._clock.now_utc())
        job.remote_id = rid
        job.watch.accepted(self._mono())
        self._save(job)
        self._log(job, "T4" if resubmit else "submit", "accepted", "watch", f"실행 요청 {sub['seq']}")
        if resubmit:
            self._note(job, f"다시 실행 요청함(원격 작업 ID {rid})")
        return JobStatus(JobState.QUEUED, None, None, f"원격 실행 요청됨({rid})")

    def _ambiguous(self, job: _Job, sub: dict, e: GatewayUnavailable) -> JobStatus:
        self._settle(job, sub, "ambiguous", e.kind)
        job.watch.ambiguous(self._mono())
        self._save(job)
        self._log(job, "T6", "ambiguous", "lookup", e.kind)
        self._note(job, f"실행 요청 응답이 끊김({e.kind}) → 게이트웨이 작업 목록에서 확인")
        return JobStatus(JobState.QUEUED, None, None, f"실행 요청 응답 확인 중({e.kind})")

    def _retry_later(self, job: _Job, e: GatewayUnavailable) -> JobStatus:
        """폴링 중 (재)제출의 POST 전 일시 장애(T4): 재제출 횟수는 쓰지 않고 마지막 재제출 대기 값 뒤 다시.
        첫 실패부터 job_timeout_s를 넘으면 `LICENSE_UNAVAILABLE`(공통 루프의 자원 대기·새 시도 — 옛 id는 이미 취소를
        요청했고 새 POST는 없었다. 취소 요청이 실패했으면 옛 잡이 남을 수 있음은 일반 재제출과 같다)."""
        now = self._mono()
        w = job.watch
        first = w.retry_since is None
        if not first and now - w.retry_since > job.spec.timeout_s:
            self._log(job, "T4", "upload_failed", "fail", f"{e.kind} {dur(now - w.retry_since)}")
            return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.LICENSE_UNAVAILABLE,
                                             describe_gateway_error(e)))
        delay = w.retry_later(now, self._rand)
        if job.subs:
            self._save(job)
        self._log(job, "T4", "upload_failed", "retry_wait", f"{e.kind}, {dur(delay)} 뒤 다시")
        if first:
            self._note(job, f"실행 요청 전 업로드 실패({e.kind}) → {dur(delay)} 뒤 다시 시도")
        return JobStatus(JobState.QUEUED, None, None, f"다시 실행 요청 대기({dur(delay)}, 업로드 실패 {e.kind})")

    def _hold(self, job: _Job) -> None:
        left = self._breaker.left(self._mono())
        job.watch.phase = WatchPhase.HELD
        if job.subs:
            self._save(job)
        self._log(job, "T5", "held", "hold", f"{dur(left)} 남음")
        self._note(job, f"회로 차단 중 — 실행 요청 보류({dur(left)} 남음)")

    # -------------------------------------------------------------- 단계 23: 판정

    def _confirmed(self, job: _Job, state: str, slurm_id: str) -> None:
        job.confirmed_utc = self._clock.now_utc()
        self._save(job)
        why = f"SLURM {slurm_id}" if slurm_id else f"원격 {state}"
        self._log(job, "T1", "confirmed", "watch", why)
        self._note(job, f"HPC 등록 확인({why})")

    def _first_response(self, job: _Job, keys: object) -> None:
        if job.remote_id and job.remote_id not in job.seen:
            job.seen.add(job.remote_id)
            self._log(job, "first_response", "observed", "none", keys=keys)

    def _ghost(self, job: _Job, now: float, trigger: str, keys: object = None) -> JobStatus:
        """부재 판정(T1) 또는 애매한 제출을 찾지 못함(T6): 옛 id `DELETE`(404 = 이미 없음, 그 밖 실패는 기록만) →
        재제출 대기(T4) 또는 재제출 횟수를 다 썼으면 `OUTPUT_MISSING`."""
        w = job.watch
        sub = job.subs[-1] if job.subs else None
        gid = job.remote_id
        if trigger == "T6":
            why = f"응답이 끊긴 실행 요청이 목록에 없음({dur(w.waited(now))})"
        else:
            why = f"HPC 등록 확인 안 됨({dur(w.waited(now))}, 원격 {w.absent_state or '상태 모름'})"
        cancel_detail = ""
        if gid:
            try:
                self._client.cancel(gid)
            except GatewayHTTPError as e:
                if e.status != 404:
                    cancel_detail = f"HTTP {e.status}"
            except GatewayUnavailable as e:
                cancel_detail = e.kind
            job.ghost_ids.append(gid)
            if sub is not None:
                sub["state"] = "ghost_cancelled"
                if cancel_detail:
                    sub["cancel_detail"] = cancel_detail
        elif sub is not None:
            sub["state"] = "ghost_unknown"          # 응답이 끊긴 제출: 원격 id를 몰라 취소할 수 없음
        job.remote_id = ""
        self._reset_remote(job)
        tripped = self._breaker.ghost(now, job.spec.job_id)
        delay = w.ghost(now, self._rand)
        self._save(job)
        action = "fail" if delay is None else ("delete+" if gid else "") + "resubmit_wait"
        self._log(job, trigger, "ghost", action, why + (f" 취소 실패 {cancel_detail}" if cancel_detail else ""),
                  rid=gid, keys=keys)
        if tripped:
            self._log(job, "T5", "breaker", "hold", self._breaker.note(), rid=gid)
        if delay is None:
            ids = ", ".join(job.ghost_ids) or "모름"
            detail = f"게이트웨이 전달 실패: {w.resubmits + 1}번 실행 요청했으나 HPC에 등록되지 않음(원격 작업 ID {ids})"
            self._note(job, f"{why} → {detail}")
            status = self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.OUTPUT_MISSING, detail))
        else:
            act = "옛 원격 작업 취소, " if gid else ""
            self._note(job, f"{why} → {act}{dur(delay)} 뒤 다시 실행 요청 {w.resubmits}/{self._policy.resubmit_max}")
            status = JobStatus(JobState.QUEUED, None, None, f"다시 실행 요청 대기({dur(delay)})")
        if tripped:
            self._note(job, self._breaker.note())
        return status

    def _unreachable(self, job: _Job, now: float, e: GatewayUnavailable, state: JobState) -> JobStatus:
        """게이트웨이 연결 실패(판정 보류). job_timeout_s보다 오래 이어지면 원격 취소 요청 후 `SOLVER_TIMEOUT`."""
        if job.unreachable_since is None:
            job.unreachable_since = now
        if now - job.unreachable_since > job.spec.timeout_s:
            if job.remote_id:
                try:
                    self._client.cancel(job.remote_id)
                except (GatewayUnavailable, GatewayHTTPError):
                    pass
            return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.SOLVER_TIMEOUT,
                                             f"게이트웨이 응답 없음 {job.spec.timeout_s:.0f} s: {e}"))
        return JobStatus(state, None, None, f"게이트웨이 응답 없음(재시도): {e}")

    # -------------------------------------------------------------- 단계 23: 단계별 폴링

    def _poll_undelivered(self, job: _Job) -> JobStatus:
        """HELD·RESUBMIT_WAIT(·POSTING): 기한이 되고 회로 차단이 풀려 있으면 제출한다. 그 전에는 QUEUED."""
        now = self._mono()
        w = job.watch
        if w.phase is WatchPhase.RESUBMIT_WAIT and not w.resubmit_ready(now):
            return JobStatus(JobState.QUEUED, None, None, f"다시 실행 요청 대기({dur((w.resubmit_due or now) - now)} 남음)")
        if self._breaker.holding(now):
            if w.phase is not WatchPhase.HELD:
                self._hold(job)
            return JobStatus(JobState.QUEUED, None, None, f"HPC 실행 요청 보류(회로 차단, {dur(self._breaker.left(now))} 남음)")
        return self._deliver(job, resubmit=bool(job.subs), in_poll=True)

    def _lookup_unknown(self, job: _Job, now: float, why: str, detail: str) -> JobStatus:
        """T6 찾기 실패(잡 목록 연결 실패·토큰 거부): '없음'이 아니다 — 판정 보류(QUEUED, 재제출 없음). job_timeout_s보다
        오래 이어지면 FAILED · `OUTPUT_MISSING`(공통 루프가 판정 불가로 넘김, 자동 재제출 없음) + 중복 확인 메모."""
        if job.unreachable_since is None:
            job.unreachable_since = now
        waited = now - job.unreachable_since
        if waited <= job.spec.timeout_s:
            return JobStatus(JobState.QUEUED, None, None, detail)
        self._log(job, "T6", "unverifiable", "fail", f"{why} {dur(waited)}: {UNVERIFIABLE}")
        self._note(job, UNVERIFIABLE)
        return self._done(job, JobStatus(
            JobState.FAILED, None, ErrorCode.OUTPUT_MISSING,
            f"게이트웨이 전달 확인 불가: 응답이 끊긴 실행 요청을 {dur(waited)} 동안 작업 목록에서 확인하지 못함({why}) "
            "— HPC 웹에서 중복 작업 확인"))

    def _poll_ambiguous(self, job: _Job) -> JobStatus:
        """T6: 응답이 끊긴 제출을 잡 목록에서 업로드 id로 찾는다(처음 한 번 바로, 못 찾으면 confirm_s 뒤 한 번 더).
        목록이 없거나 항목에 업로드 id가 없으면(하나라도) '없음'을 믿을 수 없다 — 기한 뒤 GHOST로 가되 중복 확인 메모."""
        now = self._mono()
        w = job.watch
        if not w.lookup_due(now):
            return JobStatus(JobState.QUEUED, None, None, "응답이 끊긴 실행 요청 확인 대기")
        sub = job.subs[-1]
        try:
            items = self._client.list_jobs()
        except GatewayUnavailable as e:
            return self._lookup_unknown(job, now, e.kind, f"게이트웨이 응답 없음(재시도): {e}")
        except GatewayHTTPError as e:                  # 401·403: 판정 보류(새 토큰을 기다림)
            if self._refresh_token():
                job.unreachable_since = None
                return JobStatus(JobState.QUEUED, None, None, "새 토큰으로 다시 확인")
            return self._lookup_unknown(job, now, f"토큰 거부 HTTP {e.status}",
                                        "토큰 거부: 솔버 실행 설정에 새 PAT를 넣으면 이어서 확인합니다")
        job.unreachable_since = job.auth_fail_since = None
        known = {str(s.get("remote_job_id")) for s in job.subs if s.get("remote_job_id")} | set(job.ghost_ids)
        found = _find_upload(items, str(sub.get("upload_id") or ""), known) if items is not None else ""
        if found:
            sub.update(state="accepted", remote_job_id=found, accepted_utc=self._clock.now_utc())
            job.remote_id = found
            w.accepted(now)
            self._save(job)
            self._log(job, "T6", "found", "watch", f"업로드 {sub.get('upload_id')}")
            self._note(job, f"응답이 끊긴 실행 요청을 목록에서 찾음(원격 작업 ID {found})")
            return JobStatus(JobState.QUEUED, None, None, f"원격 작업 찾음({found})")
        last = w.lookup_missed(now)
        usable = items is not None and all(_upload_of(i) for i in items)
        decision = "not_found" if usable else ("no_list_api" if items is None else "no_upload_id")
        self._log(job, "T6", decision, "ghost" if last else "wait", f"찾기 {w.lookups}")
        if not last:
            return JobStatus(JobState.QUEUED, None, None, "응답이 끊긴 실행 요청 확인 대기")
        if not usable:                             # 남는 위험(계약 §4): 접수됐다면 찾을 수 없는 중복
            self._log(job, "T6", "unverifiable", "note", UNVERIFIABLE)
            self._note(job, UNVERIFIABLE)
        return self._ghost(job, now, "T6")

    def _poll_remote(self, job: _Job) -> JobStatus:
        """ACCEPTED·CONFIRMED·RUNNING: 원격 잡 상태 확인(단계 21) + 등록 증거(T1)·대기(T3)·진척(T2)."""
        now = self._mono()
        w = job.watch
        want_log = w.progress_due(now)
        try:
            info = self._client.job(job.remote_id, LOG_LINES if want_log else 0)
        except GatewayUnavailable as e:
            w.observe(now, Evidence.NEUTRAL)
            return self._unreachable(job, now, e, JobState.RUNNING)
        except GatewayHTTPError as e:
            if e.status in (401, 403):
                w.observe(now, Evidence.NEUTRAL)
                return self._auth_wait(job, e)
            if e.status == 404 and w.phase is WatchPhase.ACCEPTED:   # 등록 확인 전 404 = 부재(T1)
                job.unreachable_since = job.auth_fail_since = None
                job.remote_state = ""                # 응답 칸 이름(keys)은 200 JSON 응답에서만 남긴다
                if w.observe(now, Evidence.ABSENT, "없음(404)") == "ghost":
                    return self._ghost(job, now, "T1")
                return JobStatus(JobState.QUEUED, None, None, "원격 작업 아직 안 보임(404)")
            return self._done(job, JobStatus(JobState.FAILED, None, ErrorCode.NOT_FOUND, describe_gateway_error(e)))
        job.unreachable_since = None
        job.auth_fail_since = None
        state = str(info.get("state") or "").upper()
        job.remote_state = state
        slurm = slurm_field(info)
        if slurm[0]:
            self._slurm_gateway = True
        self._first_response(job, info.keys())
        verdict = w.observe(now, classify(state, slurm, self._slurm_gateway, self._policy.absent_states), state)
        if verdict == "ghost":
            return self._ghost(job, now, "T1", keys=info.keys())
        if verdict == "confirmed":
            self._confirmed(job, state, slurm[1])
        if state in _PENDING:
            if w.phase is WatchPhase.RUNNING:         # 다시 대기열(requeue 등): 대기 처리로(T3 다시), 진척은 RUNNING 때만
                w.requeued()
                self._save(job)
                self._log(job, "T3", "requeued", "watch", f"원격 {state}")
            for n in w.pending(now, pending_reason(info)):
                self._log(job, "T3", "pending", "note", n)
                self._note(job, n)
            return JobStatus(JobState.QUEUED, None, None, f"원격 {state}")
        if state == "COMPLETED":
            return self._on_completed(job, info)
        if state in _FAILED:
            return self._on_failed(job, info, state)
        if state == "CANCELLED":
            self._save_log(job, info)
            return self._done(job, JobStatus(JobState.CANCELLED, _int(info.get("exit_code")), ErrorCode.CANCELLED,
                                             "원격에서 취소됨"))
        if state in _RUNNING and w.phase is WatchPhase.CONFIRMED and w.running(now):
            self._save(job)
        if want_log and w.phase is WatchPhase.RUNNING:
            log = _log_of(info)
            job.progress_utc = self._clock.now_utc()
            notes = w.progress(now, sim_time(log), tail_hash(log))
            for n in notes:
                self._log(job, "T2", "stall" if "진행 없음" in n else "progress", "note", n)
                self._note(job, n)
            if notes:
                self._save(job)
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
        now = self._clock.now_utc()
        job = _Job(spec, "", now, watch=JobWatch(self._policy), data=data)
        job.watch.end_time = termination_time(data)
        job.meta = {"app": self._profile.gateway_app, "params": self._params(), "input": name,
                    "input_bytes": len(data), "input_sha256": sha256_bytes(data),
                    "input_fingerprint": spec.input_fingerprint}
        if self._breaker.holding(self._mono()):     # 회로 차단 중: POST 없이 보류(T5)
            self._hold(job)
        else:
            self._deliver(job)
        key = job.remote_id or f"local-{uuid.uuid4().hex[:8]}"
        self._jobs[(spec.job_id, key)] = job
        return JobHandle(spec.job_id, None, now, scheduler_id=key)

    def adopt(self, spec: JobSpec) -> JobHandle | None:
        """장애 전 이 시도 폴더에서 제출한 원격 잡을 다시 붙잡는다(재제출 없음). 기록이 없거나 이미 끝났으면 None.

        마지막 제출이 accepted면 그 id를 다시 감시(단계가 CONFIRMED·RUNNING이면 그대로, 아니면 ACCEPTED로 T1 기한을
        지금부터). posting·ambiguous면 AMBIGUOUS로 붙잡아 목록에서 찾는다(T6). 옛 잡을 취소하고 재제출을 기다리던
        중이었으면 그대로 재제출 대기(티켓은 저장하지 않으므로 새 업로드). 단계 21 기록(submissions 없음)은
        `remote_job_id` 하나짜리 accepted로 읽는다."""
        rel = f"{spec.workdir.path}/{REMOTE_JOB_FILE}"
        if not self._files.exists(rel) or self._files.exists(f"{spec.workdir.path}/{DONE_FILE}"):
            return None
        try:
            rec = self._files.read_json(rel)
        except MatfitError:
            return None
        if not isinstance(rec, dict):
            return None
        if rec.get("input_fingerprint") not in (None, spec.input_fingerprint):
            return None
        subs = _submissions(rec)
        if not subs:
            return None
        watch = rec.get("watch") if isinstance(rec.get("watch"), dict) else {}
        phase = str(watch.get("phase") or "")
        w = JobWatch(self._policy, resubmits=_int(watch.get("resubmits")) or 0)
        end = watch.get("end_time")
        w.end_time = float(end) if isinstance(end, (int, float)) and not isinstance(end, bool) else None
        job = _Job(spec, "", str(rec.get("submitted_utc") or ""), watch=w, subs=subs)
        job.meta = {k: rec.get(k) for k in _META_KEYS}
        job.meta["app"] = job.meta.get("app") or self._profile.gateway_app
        job.meta["params"] = job.meta.get("params") or self._params()
        job.meta["input"] = job.meta.get("input") or spec.deck.main.path.rsplit("/", 1)[-1]
        job.meta["input_fingerprint"] = job.meta.get("input_fingerprint") or spec.input_fingerprint
        job.ghost_ids = [str(s["remote_job_id"]) for s in subs
                         if s.get("state") == "ghost_cancelled" and s.get("remote_job_id")]
        job.confirmed_utc = watch.get("confirmed_utc") if isinstance(watch.get("confirmed_utc"), str) else None
        last = subs[-1]
        state = last.get("state")
        now = self._mono()
        if state == "accepted" and last.get("remote_job_id"):
            job.remote_id = str(last["remote_job_id"])
            if phase in (WatchPhase.CONFIRMED.value, WatchPhase.RUNNING.value):
                w.confirmed()
                if phase == WatchPhase.RUNNING.value:
                    w.running(now)
            else:
                w.accepted(now)                     # T1 기한은 붙잡은 때부터 다시 잰다(오판 방지)
        elif state in ("posting", "ambiguous"):
            w.ambiguous(now)
        elif state in ("ghost_cancelled", "ghost_unknown") and phase != WatchPhase.GHOST.value:
            w.phase = WatchPhase.RESUBMIT_WAIT
            w.resubmit_due = now
        else:
            return None
        key = job.remote_id or f"local-{uuid.uuid4().hex[:8]}"
        self._jobs[(spec.job_id, key)] = job
        self._log(job, "adopt", phase or "v1", w.phase.value.lower(), f"실행 요청 {last.get('seq')} {state}")
        return JobHandle(spec.job_id, None, job.submitted_utc, scheduler_id=key)

    def poll(self, handle: JobHandle) -> JobStatus:
        job = self._jobs.get((handle.job_id, handle.scheduler_id))
        if job is None:
            return JobStatus(JobState.UNKNOWN, None, None, "이 실행기가 실행 요청한 해석이 아니다")
        if job.status is not None:
            return job.status
        phase = job.watch.phase
        if phase is WatchPhase.AMBIGUOUS:
            return self._poll_ambiguous(job)
        if phase in (WatchPhase.HELD, WatchPhase.RESUBMIT_WAIT, WatchPhase.POSTING):
            return self._poll_undelivered(job)
        return self._poll_remote(job)

    def cancel(self, handle: JobHandle) -> None:
        """단계와 무관하게 지금 원격 id가 있으면 `DELETE`, 없으면(애매·재제출 대기·보류) 바로 CANCELLED."""
        job = self._jobs.get((handle.job_id, handle.scheduler_id))
        if job is None or job.status is not None:
            return
        if not job.remote_id:
            self._done(job, JobStatus(JobState.CANCELLED, None, ErrorCode.CANCELLED, "취소(원격 작업 ID 없음)"))
            return
        detail = "취소(원격 작업 취소 요청)"
        try:
            self._client.cancel(job.remote_id)
        except (GatewayUnavailable, GatewayHTTPError) as e:
            detail = f"취소(원격 취소 요청 실패: {_short(e)})"
        self._done(job, JobStatus(JobState.CANCELLED, None, ErrorCode.CANCELLED, detail))


def _submissions(rec: Mapping[str, object]) -> list[dict]:
    """`remote_job.json`의 제출 기록. 단계 21 기록(submissions 없음)은 `remote_job_id` 하나짜리 accepted로 읽는다."""
    subs = rec.get("submissions")
    if isinstance(subs, list) and subs:
        return [dict(s) for s in subs if isinstance(s, dict)]
    rid = rec.get("remote_job_id")
    if not rid:
        return []
    when = rec.get("submitted_utc")
    return [{"seq": 1, "upload_id": rec.get("upload_id"), "state": "accepted", "remote_job_id": str(rid),
             "posted_utc": when, "accepted_utc": when}]


def _upload_of(item: Mapping[str, object]) -> str:
    """잡 목록 항목의 업로드 id(최상위 또는 `job` 안 `upload_id`·`upload`). 없으면 ""."""
    inner = item.get("job")
    for o in (item, inner if isinstance(inner, Mapping) else {}):
        v = o.get("upload_id") or o.get("upload")
        if v:
            return str(v)
    return ""


def _find_upload(items: list[dict], upload_id: str, exclude: set[str]) -> str:
    """잡 목록에서 업로드 id가 같은 잡 id(이미 아는 id 제외). 없으면 ""."""
    if not upload_id:
        return ""
    for item in items:
        if _upload_of(item) != upload_id:
            continue
        objs = [item] + ([item["job"]] if isinstance(item.get("job"), dict) else [])
        jid = next((str(o.get("id") or o.get("job_id")) for o in objs if o.get("id") or o.get("job_id")), "")
        if jid and jid not in exclude:
            return jid
    return ""


def _host_forms(url: str) -> list[str]:
    """게이트웨이 주소의 호스트 표기(긴 것부터): host:port, 호스트 이름(적힌 대소문자와 소문자). 지울 값(`_scrub`)."""
    if not url:
        return []
    try:
        parts = urllib.parse.urlsplit(url if "//" in url else "//" + url)
    except ValueError:
        return []
    hostport = parts.netloc.rpartition("@")[2]
    forms = {parts.netloc, hostport, re.sub(r":\d*$", "", hostport)}
    if parts.hostname:
        forms.add(parts.hostname)
        try:
            port = parts.port
        except ValueError:
            port = None
        if port is not None and ":" not in parts.hostname:
            forms.add(f"{parts.hostname}:{port}")
    return sorted((f for f in forms if f), key=len, reverse=True)


def _log_of(info: Mapping[str, object]) -> str:
    log = info.get("log") or info.get("log_tail") or info.get("tail") or ""
    if isinstance(log, list):
        log = "\n".join(str(x) for x in log)
    return str(log)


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
