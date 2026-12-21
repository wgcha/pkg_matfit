"""도구 구현 공용 도우미: App 서비스 꺼내기, 결과 크기 맞추기, 스키마 조각.

A2(§9.3): 쓰기 도구 공용 입력 조각 `H`(`expected_manifest_hash`)·`A`(`approval_id`·`rationale`)와 `with_hash`·
`with_approval`, 경로·이름 검사 도우미(`absolute_path`·`folder_name_issue`·`recipe_rel`·`check_pattern`). §4 부분집합에
`pattern`이 없으므로 형식(64 hex·ID 정규식)은 서버가 검사한다."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable

from ..messages import internal_error
from ..spec import ToolContext

SOFT_RESULT_BYTES = 7800        # 봉투 상한(8192 B) 아래에서 목록을 줄이기 시작하는 크기
ID_MAX = 80                     # 실행·단계·케이스 ID 입력 최대 길이(서버 검증 보조)


def service(ctx: ToolContext, name: str) -> Any:
    """App의 공개 서비스(없으면 INTERNAL: 조립 누락)."""
    svc = getattr(ctx.app, name, None)
    if svc is None:
        raise MatfitError(ErrorCode.INTERNAL, internal_error(f"{name} 서비스가 없음"))
    return svc


def size_of(data: object) -> int:
    return len(json.dumps(to_jsonable(data), sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False).encode("utf-8"))


def fit_budget(data: dict[str, Any], keys: Sequence[str], limit: int = SOFT_RESULT_BYTES) -> dict[str, Any]:
    """결과가 `limit`를 넘으면 `keys` 목록 중 가장 긴 것을 반으로 줄이고 `<key>_more`에 뺀 수를 더한다(결정적)."""
    while size_of(data) > limit:
        lists = [(len(data.get(k) or []), k) for k in keys if isinstance(data.get(k), list) and data.get(k)]
        if not lists:
            break
        n, key = max(lists)
        keep = n // 2
        data[key] = data[key][:keep]
        data[f"{key}_more"] = int(data.get(f"{key}_more") or 0) + (n - keep)
    return data


def fit_untrusted(data: dict[str, Any], keys: Sequence[str], limit: int = SOFT_RESULT_BYTES) -> dict[str, Any]:
    """신뢰하지 않는 칸(`data["untrusted"]`, 로컬 층 글 등)부터 줄인다(단계 22 K5 검증 수정): 결과가 `limit`를 넘으면
    `keys` 목록 중 바이트가 가장 큰 것을 반으로 줄이고 `untrusted["<key>_more"]`에 뺀 수를 더하며 `untrusted["truncated"]
    = True`(잘렸다는 표시). 그래도 넘으면 부르는 쪽이 `fit_budget`으로 바깥 목록을 줄인다(결정적)."""
    u = data.get("untrusted")
    if not isinstance(u, dict):
        return data
    while size_of(data) > limit:
        lists = [(size_of(u[k]), k) for k in keys if isinstance(u.get(k), list) and u.get(k)]
        if not lists:
            break
        _n, key = max(lists)
        n = len(u[key])
        keep = n // 2
        u[key] = u[key][:keep]
        u[f"{key}_more"] = int(u.get(f"{key}_more") or 0) + (n - keep)
        u["truncated"] = True
    return data


def id_prop(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description, "maxLength": ID_MAX}


def object_schema(properties: dict[str, Any] | None = None, required: Sequence[str] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": dict(properties or {}), "required": list(required),
            "additionalProperties": False}


# ---------------------------------------------------------------- A2 공용 입력 조각(§9.3)

HASH_KEY = "expected_manifest_hash"
HASH_LEN = 64
APPROVAL_ID_MAX = 40
RATIONALE_MAX = 500
PATH_MAX = 1024

H: Mapping[str, Any] = {HASH_KEY: {
    "type": "string", "maxLength": HASH_LEN,
    "description": ("프로젝트 상태 확인값(manifest_hash, 64자리 16진수): project_open·project_overview·직전 쓰기 결과의 "
                    "manifest_hash를 그대로 넣는다. 그사이 GUI 등에서 프로젝트가 바뀌었으면 CONFLICT가 나므로 "
                    "project_overview로 다시 읽는다. 이번 대화에서 프로젝트를 바꿨으면 바꾼 뒤 받은 값만 쓸 수 있다")}}
A: Mapping[str, Any] = {
    "approval_id": {"type": "string", "maxLength": APPROVAL_ID_MAX,
                    "description": ("사람이 GUI에서 승인한 승인 요청 번호(apr-…). NEEDS_APPROVAL 오류의 detail.approval_id를 "
                                    "승인 뒤 같은 인자에 붙여 다시 부른다")},
    "rationale": {"type": "string", "maxLength": RATIONALE_MAX,
                  "description": "왜 이 해석 비용이 필요한지 한두 문장(승인 요청에 그대로 보인다)"}}


def with_hash(properties: Mapping[str, Any] | None = None, required: Sequence[str] = ()) -> dict[str, Any]:
    """`H`(필수)를 더한 입력 스키마."""
    return object_schema({**dict(properties or {}), **H}, [*required, HASH_KEY])


def with_approval(properties: Mapping[str, Any] | None = None, required: Sequence[str] = (), *,
                  expected_hash: bool = True) -> dict[str, Any]:
    """`A`(선택)와 (기본) `H`(필수)를 더한 비용 도구 입력 스키마."""
    props = {**dict(properties or {}), **A}
    return with_hash(props, required) if expected_hash else object_schema(props, required)


# ---------------------------------------------------------------- 경로·이름 검사 도우미

_WIN_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                           *(f"LPT{i}" for i in range(1, 10))})
_BAD_NAME_CHARS = set('/\\:*?"<>|')


def invalid(path: str, message: str, hint: Sequence[str] | None = None) -> MatfitError:
    """INVALID_INPUT(issue 하나). `hint`를 주면 도구 정의 hints 대신 그것(레지스트리가 `hint` 속성을 먼저 본다)."""
    err = MatfitError(ErrorCode.INVALID_INPUT, f"{path}: {message}" if path else message,
                      issues=(Issue(ErrorCode.INVALID_INPUT, path, message),))
    if hint is not None:
        err.hint = tuple(hint)  # type: ignore[attr-defined]
    return err


def absolute_path(raw: object, path: str = "path") -> Path:
    """절대 경로 입력(정규화 전 문자열 검사): 빈 글·상대 경로·NUL·OS가 이름으로 받지 않는 경로 → INVALID_INPUT.
    있는지는 보지 않는다(쓰는 쪽이 NOT_FOUND). `project_open`의 쓸 수 없는 경로 검사와 같은 규칙(§10.5)."""
    text = raw if isinstance(raw, str) else ""
    if not text.strip() or len(text) > PATH_MAX or not Path(text).is_absolute():
        raise invalid(path, "절대 경로여야 합니다")
    if "\x00" in text:
        raise invalid(path, "경로에 NUL 문자(\\x00)가 있습니다")
    try:
        os.stat(text)
    except ValueError as e:
        raise invalid(path, f"쓸 수 없는 경로입니다: {e}") from None
    except OSError:
        pass                                # 없음·권한은 쓰는 쪽이 판단
    return Path(text)


def folder_name_issue(name: object) -> str | None:
    """경로 한 토막 이름 검사(§9.3.7 `folder_name`): `/`·`\\`·`:`·`*?"<>|`·제어 문자 없음, `.`·`..` 아님, 앞뒤 공백·끝
    `.` 없음, Windows 예약 이름(CON·PRN·AUX·NUL·COM1~9·LPT1~9, 확장자가 붙어도) 아님, ≤64. 문제가 없으면 None."""
    if not isinstance(name, str) or not name:
        return "빈 이름"
    if len(name) > 64:
        return "64자 이하여야 합니다"
    if name in (".", ".."):
        return "'.'·'..'은 쓸 수 없습니다"
    if name != name.strip() or name.endswith("."):
        return "앞뒤 공백이나 끝 '.'이 있습니다"
    if any(ch in _BAD_NAME_CHARS or ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return '쓸 수 없는 문자(/ \\ : * ? " < > | 또는 제어 문자)'
    if name.split(".", 1)[0].upper() in _WIN_RESERVED:
        return f"Windows 예약 이름: {name}"
    return None


def check_pattern(value: object, pattern: str | re.Pattern[str], path: str, what: str) -> str:
    """서버 쪽 형식 검사(§4 부분집합에 pattern 없음). 아니면 INVALID_INPUT."""
    rx = re.compile(pattern) if isinstance(pattern, str) else pattern
    if not isinstance(value, str) or not rx.fullmatch(value):
        raise invalid(path, f"{what} 형식이 아닙니다: {value!r}")
    return value


def recipe_rel(raw: object, path: str = "recipe_path") -> str:
    """프로젝트 상대 레시피 경로(`recipes/…​.yaml|.yml`, 슬래시, `..`·절대·드라이브 없음) → 정규화한 상대 경로."""
    text = raw.replace("\\", "/") if isinstance(raw, str) else ""
    p = PurePosixPath(text)
    if (not text or text.startswith("/") or ":" in text or ".." in p.parts or len(p.parts) < 2
            or p.parts[0] != "recipes" or p.suffix.lower() not in (".yaml", ".yml")):
        raise invalid(path, "프로젝트 안의 계획 파일 경로(recipes/<이름>.yaml)여야 합니다")
    return p.as_posix()
