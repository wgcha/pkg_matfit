"""기본 시험 레시피 리소스(단계 25 §2.1): `resources/test_recipes/builtin.yaml`을 읽기만 한다.

여기서는 파일 모양(schema·recipes 목록)만 본다. 항목 하나하나의 형식은 `RecipeLibraryStore`가 받을 때 검사한다.
프로그램에 들어 있는 파일이라 없거나 깨졌으면 숨기지 않고 오류로 알린다."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import yaml

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

BUILTIN_RECIPES = Path(__file__).resolve().parents[2] / "resources" / "test_recipes" / "builtin.yaml"
SCHEMA = 1


def load_builtin_recipes(path: Path | None = None) -> tuple[Mapping, ...]:
    """기본 레시피 항목(파일 순서 = 목록 순서). 파일이 없으면 NOT_FOUND, 형식이 틀리면 INVALID_INPUT."""
    p = Path(path) if path is not None else BUILTIN_RECIPES
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise MatfitError(ErrorCode.NOT_FOUND, f"기본 시험 레시피 파일을 읽을 수 없다: {p.name}: {type(e).__name__}") from e
    except (ValueError, yaml.YAMLError) as e:       # UnicodeDecodeError·yaml 값 오류는 ValueError
        raise MatfitError(ErrorCode.INVALID_INPUT, f"기본 시험 레시피 yaml 오류: {p.name}: {e}") from e
    if not isinstance(data, Mapping) or data.get("schema") != SCHEMA:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"기본 시험 레시피 형식 오류: {p.name}: schema {SCHEMA}이 아니다")
    rows = data.get("recipes")
    if not isinstance(rows, list) or not all(isinstance(r, Mapping) for r in rows):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"기본 시험 레시피 형식 오류: {p.name}: recipes가 객체 목록이 아니다")
    return tuple(rows)
