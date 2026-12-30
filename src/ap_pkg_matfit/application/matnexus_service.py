"""MatNexus(사내 물성 DB) 서버에 묻는 공통 부분: 접속 정보, 서버 주소 규칙, 호출과 오류 글(단계 31 §1).

카드 가져오기(`matnexus_import`)와 시험 데이터 가져오기(`matnexus_curves`)가 이어받는다.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any, TypeVar
from urllib.parse import urlsplit

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

from .ports import MatNexusAccount, MatNexusAccountStore, MatNexusReply, MatNexusTransport

MESSAGE_LEN = 300
# MatNexus 1.360.0까지는 [토큰 발급] 메뉴가 없고 프로그램마다 있는 연결 화면에서 발급한다
TOKEN_PLACE = "MatNexus 웹 일반 모드의 [CAE 플러그인 > 토큰 발급](이 메뉴가 없으면 [CAE 플러그인 > Abaqus])"
TOKEN_HELP = f"{TOKEN_PLACE}에서 토큰을 발급해 [연결 설정]에 넣으세요"

T = TypeVar("T")


class _WrongAddress(MatfitError):
    """그 주소에 MatNexus의 기능이 없다(404, 다른 주소로 넘김, JSON이 아닌 답)."""


def _split_server(text: str) -> tuple[str, str]:
    """주소 → (`http(s)://호스트[:포트]`, 경로). 질의·조각은 버린다."""
    raw = text.strip()
    try:
        parts = urlsplit(raw)
        ok = (parts.scheme.lower() in ("http", "https") and bool(parts.hostname)
              and "@" not in parts.netloc and (parts.port is None or parts.port > 0)
              and raw.isascii() and not any(ch.isspace() for ch in raw))
    except ValueError:                                # 포트가 숫자가 아님 등
        ok = False
    if not ok:
        raise MatfitError(ErrorCode.INVALID_INPUT, "서버 주소는 브라우저 주소창에 보이는 그대로 http:// 또는 https://부터 넣으세요")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}", parts.path


def normalize_server(text: str) -> str:
    """서버 주소. 끝의 `/`와 `/api`를 떼고, 그 밖의 경로는 프록시 하위 경로일 수 있어 둔다(MatNexus 플러그인과 정한 규칙)."""
    origin, path = _split_server(text)
    return origin + path.rstrip("/").removesuffix("/api").rstrip("/")


def _check_token(text: str) -> str:
    token = text.strip()
    if not token or not token.isascii() or any(ch.isspace() or not ch.isprintable() for ch in token):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"토큰을 확인하세요(빈칸·한글 없이 한 줄). {TOKEN_HELP}")
    return token


class MatNexusService:
    """접속 정보와 호출. `check`와 이어받은 클래스의 찾기·받기는 네트워크를 기다리므로 배경에서 부른다."""

    def __init__(self, transport: MatNexusTransport, accounts: MatNexusAccountStore) -> None:
        self._transport = transport
        self._accounts = accounts

    # -------------------------------------------------------------- 연결

    def account(self) -> MatNexusAccount:
        """저장된 접속 정보. 다른 프로그램이나 사람이 고친 파일일 수 있어 다시 확인하고, 쓸 수 없는 값이면 없는 것으로 본다."""
        saved = self._accounts.load()
        try:
            return MatNexusAccount(normalize_server(saved.server), _check_token(saved.token))
        except MatfitError:
            return MatNexusAccount()

    def check(self, server: str, token: str) -> MatNexusAccount:
        """주소·토큰을 서버에서 확인한다(저장하지 않는다). 토큰을 비우면 저장된 것을 쓴다 — 같은 서버일 때만(저장된 토큰을 다른
        주소로 보내지 않는다). 화면 주소를 그대로 붙여 넣었으면(경로에 MatNexus가 없으면) 경로를 뺀 주소로 한 번 더 묻는다."""
        address, saved = normalize_server(server), self.account()
        addresses = tuple(dict.fromkeys((address, _split_server(address)[0])))
        if not token.strip() and saved.server in addresses:
            accounts = [saved]
        else:
            accounts = [MatNexusAccount(a, _check_token(token)) for a in addresses]
        for account in accounts:
            try:
                self._read(account, lambda page: page["items"], "/materials", {"limit": "1"})
                return account
            except _WrongAddress:
                if account is accounts[-1]:
                    raise
        raise AssertionError("주소가 하나는 있다")

    def save(self, account: MatNexusAccount) -> None:
        """확인된 접속 정보를 이 PC에 저장한다. `check`와 나눈 까닭: 기다리는 사이 사용자가 취소하면 저장하지 않는다."""
        self._accounts.save(account)

    # -------------------------------------------------------------- 호출

    def _ready_account(self) -> MatNexusAccount:
        account = self.account()
        if not account.ready:
            raise MatfitError(ErrorCode.INVALID_STATE, "MatNexus 서버 주소와 토큰이 없습니다. [연결 설정]에서 넣으세요")
        return account

    def _get(self, account: MatNexusAccount, path: str, query: Mapping[str, str] | None = None,
             body: object | None = None) -> MatNexusReply:
        return _accepted(self._transport.send(account, path, query, body))

    def _read(self, account: MatNexusAccount, take: Callable[[Any], T], path: str,
              query: Mapping[str, str] | None = None, body: object | None = None) -> T:
        """JSON 답에서 `take`로 필요한 칸만 꺼낸다."""
        return _taken(self._transport.send(account, path, query, body), take)


def _accepted(reply: MatNexusReply) -> MatNexusReply:
    if reply.status != 200:
        raise _refused(reply)
    return reply


def _taken(reply: MatNexusReply, take: Callable[[Any], T]) -> T:
    """JSON이 아니거나 `take`가 찾는 칸이 없으면 주소·버전을 확인하라는 오류."""
    try:
        return take(json.loads(_accepted(reply).body))
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as e:
        raise _WrongAddress(ErrorCode.INVALID_INPUT, "MatNexus의 답을 읽을 수 없습니다. 서버 주소가 MatNexus가 맞는지, "
                                                     "MatNexus가 최신 버전인지 확인하세요") from e


def _refused(reply: MatNexusReply) -> MatfitError:
    """200이 아닌 답 → 사용자가 할 일을 말하는 오류."""
    if 300 <= reply.status < 400:
        try:
            to = _split_server(reply.location)[0]
        except MatfitError:                           # 같은 서버의 다른 화면(로그인 등)
            return _WrongAddress(ErrorCode.INVALID_INPUT, "서버가 다른 화면으로 넘깁니다. [연결 설정]의 서버 주소가 MatNexus가 "
                                                          "맞는지 확인하세요")
        return _WrongAddress(ErrorCode.INVALID_INPUT, f"서버가 {to}(으)로 넘깁니다. [연결 설정]의 서버 주소를 그 주소로 바꾸세요")
    if reply.status == 401:
        return MatfitError(ErrorCode.INVALID_INPUT, f"MatNexus가 토큰을 받지 않았습니다(만료·폐기됐거나 잘못 붙여 넣음). {TOKEN_HELP}")
    why = ""
    try:
        why = json.loads(reply.body)["error"]["message"]
    except (ValueError, KeyError, TypeError, RecursionError):
        pass
    if isinstance(why, str) and why.strip():
        why = "".join(ch if ch.isprintable() else " " for ch in why[:MESSAGE_LEN])
        kind = _WrongAddress if reply.status == 404 else MatfitError
        return kind(ErrorCode.INVALID_INPUT, f"MatNexus가 거절했습니다: {why}")
    if reply.status == 404:
        return _WrongAddress(ErrorCode.NOT_FOUND, "이 주소에는 필요한 기능이 없습니다. 서버 주소가 MatNexus가 맞는지, MatNexus가 "
                                                  "최신 버전인지 확인하세요")
    return MatfitError(ErrorCode.INVALID_STATE, f"MatNexus 서버가 답하지 못했습니다(HTTP {reply.status}). 잠시 뒤 다시 하세요")


__all__ = ["MatNexusService", "normalize_server", "MESSAGE_LEN", "TOKEN_HELP", "TOKEN_PLACE"]
