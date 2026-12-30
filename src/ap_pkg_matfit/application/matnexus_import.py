"""MatNexus(사내 물성 DB)에서 LS-DYNA 해석 카드를 찾아 재료카드 라이브러리에 등록한다(단계 31, 계약 stage31-matnexus.md).

MatNexus가 HyperMesh·Ansys·Abaqus 플러그인에 내주는 API를 그대로 쓴다(개인 토큰, 읽기만).
1. `search`: 재료를 찾고, 재료마다 지금 바로 나오는 LS-DYNA 형식을 받는다.
2. `fetch`: 고른 카드를 이 프로그램 단위계(MatNexus `mm_n_tonne`)로 받아 .k 가져오기와 같은 판독기로 판정한다.
3. `register`: 받은 바이트를 그대로 등록한다.

원칙: 등록되는 내용은 MatNexus가 내보낸 것과 같다. 값을 바꾸거나 단위를 환산하지 않고, 카드에 담기지 않는 키워드가
하나라도 있거나 단위계를 확인할 수 없으면 등록하지 않는다(`_problem`).
"""
from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar
from urllib.parse import quote, urlsplit

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.material_cards import safe_card_name

from .material_card_library import CardEntry, CardOrigin, ImportCandidate, MaterialCardLibrary
from .ports import MatNexusAccount, MatNexusAccountStore, MatNexusReply, MatNexusTransport

SYSTEM = "matnexus"
SOLVER = "dyna"
EXTENSION = "k"
UNITS = "mm_n_tonne"                       # MatNexus 단위계 이름 = ton-mm-s-N-MPa(U.REQUIRED_UNIT_SYSTEM)
UNITS_HEAD = "Consistent units:"           # 덱 머리의 단위계 줄
UNITS_LINE = f"{UNITS_HEAD} tonne, mm, s, MPa"          # 같은 단위계면 이렇게 적힌다
NOT_CONVERTED = "SI 로 남긴 값"             # MatNexus가 단위를 못 바꾼 값이 있을 때 덱 머리에 적는 글
OTHER_PURPOSES = ("forming",)              # 판재 성형(셸 요소): 이 프로그램의 해석이 아니라 목적·모자란 물성에서 뺀다
MATERIALS_MAX = 50                         # 검색 한 번에 받는 재료 수(플러그인과 같다)
PUBLISHED = "published"
HEADER_LINES = 60
# 덱 머리 글 가운데 화면의 다른 칸이 이미 말하는 줄(`header_notes`가 뺀다)
_REPEATED = ("MatNexus 물성 카드", "재료 ", "카드 ", UNITS_HEAD, "(LS-DYNA declares no units")
_MESSAGE_LEN = 300
TOKEN_HELP = "MatNexus 웹의 [Abaqus 연결] 같은 플러그인 연결 화면에서 토큰을 발급해 [연결 설정]에 넣으세요"

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class MatNexusRow:
    """검색 결과 한 줄 = 재료 × 바로 받을 수 있는 LS-DYNA 형식. 받을 카드가 없는 재료는 `card_id`가 빈 줄 하나."""
    material_code: str
    material_name: str
    card_id: str = ""
    card_code: str = ""
    status: str = ""
    format_key: str = ""
    format_label: str = ""
    purposes: tuple[str, ...] = ()                   # 이 형식이 맞는 사용 목적
    basic: tuple[tuple[str, str], ...] = ()          # 간이로만 쓸 수 있는 목적과 그 까닭
    missing: tuple[str, ...] = ()                    # 카드가 없을 때 모자란 물성

    @property
    def ready(self) -> bool:
        return bool(self.card_id)

    @property
    def draft(self) -> bool:
        return self.ready and self.status != PUBLISHED


@dataclass(frozen=True, slots=True)
class MatNexusResult:
    rows: tuple[MatNexusRow, ...]
    more: bool = False                               # 재료가 더 있다(검색어로 좁혀야 보인다)


@dataclass(frozen=True, slots=True)
class MatNexusCard:
    """받아서 판정한 카드. `problem`이 있으면 등록할 수 없다."""
    row: MatNexusRow
    data: bytes
    text: str
    origin: CardOrigin
    default_name: str
    candidate: ImportCandidate | None = None
    warnings: tuple[str, ...] = ()
    problem: str = ""
    existing: CardEntry | None = None                # 같은 내용이 이미 라이브러리에 있으면 그 항목
    damaged: bool = False                            # 그 항목의 파일이 손상돼 PKG 재료에 적용할 수 없다

    @property
    def registered(self) -> bool:
        """이미 등록돼 있고 다시 등록해도 바뀔 것이 없다."""
        return (self.existing is not None and not self.damaged and not self.existing.hidden
                and self.existing.origin == self.origin)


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


class MatNexusImport:
    """화면이 쓰는 서비스. `search`·`fetch`·`check`는 네트워크를 기다리므로 배경에서 부른다."""

    def __init__(self, library: MaterialCardLibrary, transport: MatNexusTransport, accounts: MatNexusAccountStore) -> None:
        self._library = library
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

    # -------------------------------------------------------------- 찾기

    def search(self, text: str) -> MatNexusResult:
        """재료 이름·번호·용도(`q`)와 적용 제품·부품(`use`)으로 찾는다. 빈 글이면 최근 재료. 카드가 있는 재료가 앞이다."""
        account = self._ready_account()
        word = text.strip()
        asks = [{"q": word}, {"use": word}] if word else [{}]
        ids: list[str] = []
        more = False
        for ask in asks:
            found, total = self._read(account, lambda page: ([str(m["id"]) for m in page["items"]], int(page["total"])),
                                      "/materials", {"limit": str(MATERIALS_MAX), **ask})
            more = more or total > len(found)
            ids += [i for i in found if i not in ids]
        if not ids:
            return MatNexusResult(())
        purposes = self._read(account, lambda items: {str(p["key"]): (str(p["label"]), str(p["basic_note"]))
                                                      for p in items}, "/fitting/purposes")
        rows = self._read(account, lambda items: [r for one in items for r in _rows(one, purposes)],
                          "/fitting/purpose-readiness", body={"material_ids": ids})
        return MatNexusResult(tuple(sorted(rows, key=lambda r: not r.ready)), more)

    # -------------------------------------------------------------- 받기·등록

    def fetch(self, row: MatNexusRow) -> MatNexusCard:
        """카드를 받아 판정한다(등록하지 않는다)."""
        reply = self._get(self._ready_account(), f"/fitting/cards/{quote(row.card_id, safe='')}/export",
                          {"format": row.format_key, "units": UNITS})
        name = safe_card_name(f"{row.material_name}_{row.card_code}", row.card_code)
        try:
            text = reply.body.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        header = _header(text)
        origin = CardOrigin(SYSTEM, row.card_code, row.card_id, row.status, row.format_key, row.format_label,
                            row.material_code, row.material_name,
                            tuple(ln[:_MESSAGE_LEN] for ln in header[:HEADER_LINES]))
        candidate, problem = None, _units_problem(reply.filename, header)
        if not text.strip():
            problem = "받은 카드가 비었거나 글자를 읽을 수 없습니다"
        elif not any(ln.upper() == "*END" for ln in _lines(text)):          # MatNexus의 덱은 모두 *END로 끝난다
            problem = "받은 카드에 끝 표시(*END)가 없습니다. 중간에 끊긴 것일 수 있으니 다시 받으세요"
        if not problem:
            found = self._library.preview_data(reply.body, _source(row))
            problem = _problem(text, found)
            candidate = found[0] if len(found) == 1 else None
        existing, damaged = None, False
        if not problem and candidate is not None and candidate.existing_card_id:
            try:
                existing = self._library.get(candidate.existing_card_id)
                self._library.card_files(existing.card_id)
            except MatfitError:                       # 읽을 수 없거나 내용이 어긋난 항목: 다시 등록할 수 있게 둔다
                damaged = True
        return MatNexusCard(row, reply.body, text, origin, name, candidate, _warnings(row, header), problem, existing,
                            damaged)

    def register(self, card: MatNexusCard, name: str = "") -> CardEntry:
        """판정한 바이트를 그대로 등록한다. 이미 있으면 이름·메모는 그대로 두고 출처를 새로 쓰며, 숨겼던 카드는 다시 보인다."""
        if card.problem or card.candidate is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, card.problem or "등록할 카드가 없습니다")
        mid = card.candidate.source_mid
        return self._library.commit_data(card.data, _source(card.row), U.REQUIRED_UNIT_SYSTEM,
                                         {mid: name.strip() or card.default_name}, origins={mid: card.origin})[0]

    # -------------------------------------------------------------- 호출

    def _ready_account(self) -> MatNexusAccount:
        account = self.account()
        if not account.ready:
            raise MatfitError(ErrorCode.INVALID_STATE, "MatNexus 서버 주소와 토큰이 없습니다. [연결 설정]에서 넣으세요")
        return account

    def _get(self, account: MatNexusAccount, path: str, query: Mapping[str, str] | None = None,
             body: object | None = None) -> MatNexusReply:
        reply = self._transport.send(account, path, query, body)
        if reply.status != 200:
            raise _refused(reply)
        return reply

    def _read(self, account: MatNexusAccount, take: Callable[[Any], T], path: str,
              query: Mapping[str, str] | None = None, body: object | None = None) -> T:
        """JSON 답에서 `take`로 필요한 칸만 꺼낸다. JSON이 아니거나 칸이 없으면 주소·버전을 확인하라는 오류."""
        reply = self._get(account, path, query, body)
        try:
            return take(json.loads(reply.body))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as e:
            raise _WrongAddress(ErrorCode.INVALID_INPUT, "MatNexus의 답을 읽을 수 없습니다. 서버 주소가 MatNexus가 맞는지, "
                                                         "MatNexus가 최신 버전인지 확인하세요") from e


# ---------------------------------------------------------------- 답 읽기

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
        why = "".join(ch if ch.isprintable() else " " for ch in why[:_MESSAGE_LEN])
        kind = _WrongAddress if reply.status == 404 else MatfitError
        return kind(ErrorCode.INVALID_INPUT, f"MatNexus가 거절했습니다: {why}")
    if reply.status == 404:
        return _WrongAddress(ErrorCode.NOT_FOUND, "이 주소에는 필요한 기능이 없습니다. 서버 주소가 MatNexus가 맞는지, MatNexus가 "
                                                  "최신 버전인지 확인하세요")
    return MatfitError(ErrorCode.INVALID_STATE, f"MatNexus 서버가 답하지 못했습니다(HTTP {reply.status}). 잠시 뒤 다시 하세요")


def _rows(one: Mapping[str, Any], purposes: Mapping[str, tuple[str, str]]) -> list[MatNexusRow]:
    """재료 하나의 목적별 준비 상태 → 형식마다 한 줄(목적에 맞는 것이 앞). 받을 카드가 없으면 모자란 물성을 적은 줄 하나."""
    code, name = str(one["material_code"]), str(one["material_name"])
    formats: dict[tuple[str, str], Mapping[str, Any]] = {}
    full: dict[tuple[str, str], list[str]] = {}
    basic: dict[tuple[str, str], list[tuple[str, str]]] = {}
    missing: list[str] = []
    for state in one["purposes"]:
        if state["key"] in OTHER_PURPOSES:
            continue
        label, note = purposes.get(str(state["key"]), (str(state["key"]), ""))
        for solver in state["solvers"]:
            if solver["key"] != SOLVER:
                continue
            for f in solver["formats"]:
                if f["extension"] != EXTENSION:
                    continue
                if not (f["ready"] and f["card_id"]):
                    if f["key"] == solver["wanted"]:
                        missing += [str(m["label"]) for m in f["missing"]]
                    continue
                key = (str(f["key"]), str(f["card_id"]))
                formats.setdefault(key, f)
                if f["level"] == "full":
                    full.setdefault(key, []).append(label)
                else:
                    basic.setdefault(key, []).append((label, note))
    if not formats:
        return [MatNexusRow(code, name, missing=tuple(dict.fromkeys(missing)))]
    return [MatNexusRow(code, name, key[1], str(f["card_code"] or ""), str(f["card_status"] or ""), key[0], str(f["label"]),
                        tuple(full.get(key, ())), tuple(basic.get(key, ())))
            for key, f in sorted(formats.items(), key=lambda kv: kv[0] not in full)]


# ---------------------------------------------------------------- 받은 카드 확인

def _source(row: MatNexusRow) -> str:
    return f"MatNexus {row.card_code}"


def _lines(text: str) -> list[str]:
    return [ln.rstrip(" ") for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]


def _header(text: str) -> tuple[str, ...]:
    """첫 재료 키워드 앞의 주석(출처·근거·단위·경고). 라이브러리 카드에는 이 글이 남지 않아 출처에 따로 담는다."""
    out: list[str] = []
    for ln in _lines(text):
        if ln.startswith("*") and ln.split()[0].upper() != "*KEYWORD":
            break
        if ln.startswith("$") and ln.strip("$ "):
            out.append(ln.lstrip("$").strip())
    return tuple(out)


def header_notes(header: tuple[str, ...]) -> tuple[str, ...]:
    """머리 글에서 재료·카드 번호·단위계처럼 되풀이되는 줄을 뺀 것: 값의 근거, 시험한 속도 범위, 주의."""
    return tuple(ln for ln in header if not ln.startswith(_REPEATED))


def _units_problem(filename: str, header: tuple[str, ...]) -> str:
    """받은 카드의 단위계 확인. 형식이 단위계를 정해 두면 요청과 다른 계로 올 수 있어, 서버가 실제 단위계를 적는 파일 이름을
    보고, 이름이 없으면 덱 머리 글을 본다. 덱 머리 글이 다른 단위계를 적었으면 파일 이름과 관계없이 받지 않는다."""
    declared = [ln for ln in header if ln.startswith(UNITS_HEAD)]
    other = next((ln for ln in declared if not ln.startswith(UNITS_LINE)), "")
    if other:
        return f"받은 카드의 단위계가 다릅니다({other[:_MESSAGE_LEN]}). 이 프로그램은 {U.REQUIRED_UNIT_SYSTEM}만 씁니다"
    stem = filename.lower().rpartition(".")[0]
    if stem.endswith(f"_{UNITS}") or (not stem and declared):
        return ""
    if stem:
        return f"이 형식은 다른 단위계로 나옵니다({filename}). 이 프로그램은 {U.REQUIRED_UNIT_SYSTEM}만 씁니다"
    return f"받은 카드의 단위계를 확인할 수 없습니다. 이 프로그램은 {U.REQUIRED_UNIT_SYSTEM}만 씁니다"


def _blocks(text: str) -> Counter[tuple[str, tuple[str, ...]]]:
    """키워드 블록(주석 빼고) 모음. `*KEYWORD`와 `*END` 뒤는 뺀다."""
    out: Counter[tuple[str, tuple[str, ...]]] = Counter()
    keyword, rows = "", []

    def close() -> None:
        while rows and not rows[-1].strip():
            rows.pop()
        if rows or (keyword and keyword != "*KEYWORD"):
            out[(keyword, tuple(rows))] += 1

    for ln in _lines(text):
        if ln.startswith("$"):
            continue
        if ln.startswith("*"):
            close()
            keyword, rows = ln.split()[0].upper(), []
            if keyword == "*END":
                return out
        else:
            rows.append(ln)
    close()
    return out


def _problem(text: str, found: tuple[ImportCandidate, ...]) -> str:
    """등록할 수 없는 이유("" = 등록할 수 있음)."""
    if not found:
        return "받은 카드에 재료(*MAT)가 없습니다"
    if len(found) > 1:
        return f"받은 카드에 재료가 {len(found)}개입니다. 재료 하나짜리 카드만 등록합니다"
    c = found[0]
    if c.status == "rejected":
        return "; ".join(c.reasons)
    received, kept = _blocks(text), _blocks(c.text)
    if received != kept:
        names = ", ".join(sorted({kw or "키워드 없는 줄" for kw, _rows_ in (received - kept)})) or "내용 차이"
        return f"재료카드에 함께 담을 수 없는 내용이 있습니다({names}). 일부만 등록하면 MatNexus가 내보낸 카드와 달라집니다"
    return ""


def _warnings(row: MatNexusRow, header: tuple[str, ...]) -> tuple[str, ...]:
    out = []
    if row.draft:
        out.append("MatNexus에서 아직 확정하지 않은 초안 카드입니다.")
    out += [f"{label} 해석에는 간이 카드입니다" + (f": {note}" if note else "") for label, note in row.basic]
    out += [f"MatNexus가 단위를 바꾸지 못한 값이 있습니다. {ln[:_MESSAGE_LEN]}" for ln in header if NOT_CONVERTED in ln]
    return tuple(out)


__all__ = ["MatNexusImport", "MatNexusRow", "MatNexusResult", "MatNexusCard", "header_notes", "normalize_server", "PUBLISHED", "SYSTEM",
           "UNITS"]
