"""정규 JSON·해시·seed 유도."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from enum import Enum
from pathlib import PurePath

import numpy as np

from .errors import ErrorCode, MatfitError


OMIT_DEFAULT = "omit_default"


def to_jsonable(obj: object) -> object:
    if obj is None or isinstance(obj, (bool, str)) and not isinstance(obj, Enum):
        return obj
    if isinstance(obj, Enum):
        return to_jsonable(obj.value)
    if isinstance(obj, PurePath):
        raise MatfitError(ErrorCode.INVALID_INPUT, "Path는 JSON으로 변환할 수 없다")
    if isinstance(obj, np.ndarray):
        return to_jsonable(obj.tolist())
    if isinstance(obj, np.generic):
        return to_jsonable(obj.item())
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        return obj + 0.0 if math.isfinite(obj) else None  # -0.0 → 0.0 (해시 안정)
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        # OMIT_DEFAULT 필드는 기본값이면 빼서, 필드를 새로 더해도 예전 저장 파일·해시가 그대로이게 한다
        return {f.name: to_jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)
                if not (f.metadata.get(OMIT_DEFAULT) and getattr(obj, f.name) == f.default)}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    raise MatfitError(ErrorCode.INVALID_INPUT, f"JSON 변환 불가 타입: {type(obj).__name__}")


def canonical_json(obj: object) -> bytes:
    return json.dumps(
        to_jsonable(obj),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(obj: object) -> str:
    return sha256_bytes(canonical_json(obj))


def derive_seed(seed: int, stage_id: str) -> int:
    return int(hashlib.sha256(f"{seed}:{stage_id}".encode()).hexdigest()[:16], 16) % 2**32
