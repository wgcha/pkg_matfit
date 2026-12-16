"""도구 구현 공용 도우미: App 서비스 꺼내기, 결과 크기 맞추기, 스키마 조각."""
from __future__ import annotations

import json
from typing import Any, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable

from ..spec import ToolContext

SOFT_RESULT_BYTES = 7800        # 봉투 상한(8192 B) 아래에서 목록을 줄이기 시작하는 크기
ID_MAX = 80                     # 실행·Stage·케이스 ID 입력 최대 길이(서버 검증 보조)


def service(ctx: ToolContext, name: str) -> Any:
    """App의 공개 서비스(없으면 INTERNAL: 조립 누락)."""
    svc = getattr(ctx.app, name, None)
    if svc is None:
        raise MatfitError(ErrorCode.INTERNAL, f"App에 {name}가 조립되지 않았다")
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


def id_prop(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description, "maxLength": ID_MAX}


def object_schema(properties: dict[str, Any] | None = None, required: Sequence[str] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": dict(properties or {}), "required": list(required),
            "additionalProperties": False}
