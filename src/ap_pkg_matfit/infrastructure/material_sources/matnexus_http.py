"""MatNexus 접속(단계 31): 표준 라이브러리 HTTP 호출과 이 PC의 접속 정보 파일.

`matnexus.py`(단계 5)는 내려받아 둔 카드를 프로젝트 폴더에서 읽는 것이고, 이 파일은 서버에 직접 묻는다.
"""
from __future__ import annotations

import http.client
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Mapping
from email.message import Message
from pathlib import Path
from typing import Any

from ap_pkg_matfit.application.ports import MatNexusAccount, MatNexusReply
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

from ..files.replacing import read_bytes

ACCOUNT_FILE = "common.conf"
TIMEOUT_S = 30.0                           # 서버가 아무 말이 없을 때
TOTAL_S = 60.0                             # 본문을 조금씩 끝없이 보낼 때
MAX_BYTES = 20 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """다른 주소로 넘기는 답을 따라가지 않는다: urllib은 토큰 머리글까지 그 주소로 다시 보낸다."""

    def redirect_request(self, *_args: object) -> None:  # type: ignore[override]
        return None


class UrllibMatNexusTransport:  # MatNexusTransport
    """TLS 검증은 끄지 않는다(Windows 인증서 저장소 사용). 프록시는 시스템 설정을 따른다."""

    def __init__(self, timeout: float = TIMEOUT_S, max_bytes: int = MAX_BYTES, total: float = TOTAL_S) -> None:
        self._timeout = timeout
        self._total = total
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
                data = self._body(resp)
                status, headers = int(resp.status), resp.headers
        except (OSError, http.client.HTTPException, ValueError) as e:   # URLError·시간 초과는 OSError, 호스트 이름 오류는 ValueError
            raise MatfitError(ErrorCode.NOT_FOUND, f"MatNexus 서버에 연결하지 못했습니다({_why(e)}). 서버 주소와 사내망 연결을 "
                                                   "확인하세요") from None
        if len(data) > self._max:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"MatNexus의 답이 너무 큽니다({self._max // (1 << 20)} MB 초과)")
        declared = headers.get("Content-Length") or ""
        if declared.isdecimal() and len(data) < int(declared):      # 중간에 끊긴 답: urllib은 오류 없이 받은 만큼만 준다
            raise MatfitError(ErrorCode.INVALID_STATE, "MatNexus의 답이 중간에 끊겼습니다. 다시 하세요")
        return MatNexusReply(status, data, _filename(headers), headers.get("Location") or "")

    def _body(self, resp: Any) -> bytes:
        """본문을 크기 상한 + 1바이트까지 읽는다. 전체 시간이 넘으면 TimeoutError."""
        until = time.monotonic() + self._total
        out = bytearray()
        while len(out) <= self._max:
            part = resp.read1(min(1 << 16, self._max + 1 - len(out)))
            if not part:
                break
            out += part
            if time.monotonic() >= until:          # Windows 시계는 약 16 ms마다 바뀐다
                raise TimeoutError
        return bytes(out)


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
    """`%APPDATA%\\MatNexus\\common.conf`(APPDATA 없으면 `~/.config/MatNexus/`): MatNexus의 해석 프로그램 플러그인과 함께 쓰는 접속
    정보. 한 프로그램에서 넣은 주소·토큰을 나머지가 같이 쓴다(계약 stage31 §1)."""
    appdata = os.environ.get("APPDATA")
    return (Path(appdata) if appdata else Path.home() / ".config") / "MatNexus" / ACCOUNT_FILE


class MatNexusAccountFile:  # MatNexusAccountStore
    """`server=`·`token=` 두 줄(UTF-8). 다른 프로그램이 바꿀 수 있으므로 값을 들고 있지 않고 부를 때마다 읽는다."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    def load(self) -> MatNexusAccount:
        """없거나 읽을 수 없거나 둘 중 하나라도 비었으면 빈 접속 정보(다시 넣게 한다)."""
        try:
            text = read_bytes(self._path).decode("utf-8-sig")
        except (OSError, UnicodeDecodeError):
            return MatNexusAccount()
        found = {key.strip(): value.strip() for key, _eq, value in (ln.partition("=") for ln in text.splitlines())}
        account = MatNexusAccount(found.get("server", ""), found.get("token", ""))
        return account if account.ready else MatNexusAccount()

    def save(self, account: MatNexusAccount) -> None:
        text = f"server={account.server}\ntoken={account.token}\n"
        tmp = self._path.with_name(f"{self._path.name}.{uuid.uuid4().hex[:12]}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.touch(mode=0o600, exist_ok=False)                # 글을 쓰기 전에 권한부터(Windows는 사용자 폴더 ACL에 맡긴다)
            tmp.write_text(text, encoding="utf-8", newline="\n")
            os.replace(tmp, self._path)
        except OSError as e:
            raise MatfitError(ErrorCode.INVALID_STATE, f"접속 정보를 저장하지 못했습니다({type(e).__name__}): {self._path}") from e
        finally:
            tmp.unlink(missing_ok=True)                          # 바꾸지 못했으면 토큰이 든 임시 파일을 남기지 않는다


__all__ = ["UrllibMatNexusTransport", "MatNexusAccountFile", "default_account_path", "ACCOUNT_FILE"]
