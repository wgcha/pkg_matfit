"""MatNexus 접속(단계 31): 표준 라이브러리 HTTP 호출과 이 PC의 접속 정보 파일.

`matnexus.py`(단계 5)는 내려받아 둔 카드를 프로젝트 폴더에서 읽는 것이고, 이 파일은 서버에 직접 묻는다.
"""
from __future__ import annotations

import http.client
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from email.message import Message
from pathlib import Path

from ap_pkg_matfit.application.ports import MatNexusAccount, MatNexusReply
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

from ..files.profiles import default_machine_profile_path

ACCOUNT_FILE = "matnexus.json"
TIMEOUT_S = 30.0
MAX_BYTES = 20 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """다른 주소로 넘기는 답을 따라가지 않는다: urllib은 토큰 머리글까지 그 주소로 다시 보낸다."""

    def redirect_request(self, *_args: object) -> None:  # type: ignore[override]
        return None


class UrllibMatNexusTransport:  # MatNexusTransport
    """TLS 검증은 끄지 않는다(Windows 인증서 저장소 사용). 프록시는 시스템 설정을 따른다."""

    def __init__(self, timeout: float = TIMEOUT_S, max_bytes: int = MAX_BYTES) -> None:
        self._timeout = timeout
        self._max = max_bytes
        self._opener = urllib.request.build_opener(_NoRedirect)

    def send(self, account: MatNexusAccount, path: str, query: Mapping[str, str] | None = None,
             body: object | None = None) -> MatNexusReply:
        url = f"{account.server}/api{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        req = urllib.request.Request(url, None if body is None else json.dumps(body).encode("utf-8"))
        req.add_header("Authorization", f"Bearer {account.token}")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            try:
                resp = self._opener.open(req, timeout=self._timeout)
            except urllib.error.HTTPError as e:       # 200대가 아닌 답도 본문·머리글이 있는 답이다
                resp = e
            with resp:
                data = resp.read(self._max + 1)
                status, headers = int(resp.status), resp.headers
        except (OSError, http.client.HTTPException, ValueError) as e:   # URLError·시간 초과는 OSError, 호스트 이름 오류는 ValueError
            raise MatfitError(ErrorCode.NOT_FOUND, f"MatNexus 서버에 연결하지 못했습니다({_why(e)}). 서버 주소와 사내망 연결을 "
                                                   "확인하세요") from None
        if len(data) > self._max:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"MatNexus의 답이 너무 큽니다({self._max // (1 << 20)} MB 초과)")
        return MatNexusReply(status, data, _filename(headers), headers.get("Location") or "")


def _filename(headers: Message) -> str:
    return headers.get_filename() or ""


def _why(e: BaseException) -> str:
    """짧은 까닭(주소·토큰 없이)."""
    reason = e.reason if isinstance(e, urllib.error.URLError) else e
    if isinstance(reason, ssl.SSLError):
        return "보안 인증서 확인 실패"
    if isinstance(reason, TimeoutError):
        return "시간 초과"
    if isinstance(reason, ConnectionRefusedError):
        return "연결 거부"
    return type(reason).__name__


# ---------------------------------------------------------------- 접속 정보

def default_account_path() -> Path:
    """`%APPDATA%\\ap_pkg_matfit\\matnexus.json`. 게이트웨이 토큰처럼 설정 폴더를 공유 위치로 바꿔도 이 PC의 사용자 폴더에 둔다."""
    return default_machine_profile_path().parent / ACCOUNT_FILE


class MatNexusAccountFile:  # MatNexusAccountStore
    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    def load(self) -> MatNexusAccount:
        """없거나 읽을 수 없으면 빈 접속 정보(다시 넣게 한다)."""
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return MatNexusAccount(str(data["server"]), str(data["token"]))
        except (OSError, ValueError, KeyError, TypeError):
            return MatNexusAccount()

    def save(self, account: MatNexusAccount) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(f"{self._path.name}.{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)      # Windows는 사용자 폴더 ACL에 맡긴다
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"server": account.server, "token": account.token}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self._path)


__all__ = ["UrllibMatNexusTransport", "MatNexusAccountFile", "default_account_path", "ACCOUNT_FILE"]
