"""새 프로젝트 폴더(1. 환경 › 템플릿으로 새 프로젝트): 위치(상위 폴더)와 프로젝트 ID로 만들 폴더를 정하고 만든다.

규칙
- 만들 폴더 = `위치/ID`. 위치가 없으면 상위 폴더까지 만든다.
- 위치의 마지막 이름이 ID와 같으면(대소문자 무시) 위치 자체를 쓴다 — 미리 만든 `E:\\work\\pkg_b`를 고르고 ID `pkg_b`를
  넣어도 `pkg_b\\pkg_b`로 겹치지 않는다. 이 판정은 글자만 보고(`preview_dir`, 파일 시스템을 건드리지 않음) 입력 중
  미리보기에 바로 쓴다.
- 만들 폴더는 없거나 비어 있어야 한다. 이미 프로젝트면 거절(열기를 쓰라고 안내), 위치가 다른 프로젝트 안이어도 거절.
- `target_dir`는 검사만 하고 아무것도 쓰지 않는다. `make_dir`는 폴더만 만든다(파일은 `project_templates.create_project`).
"""
from __future__ import annotations

import os
from pathlib import Path

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

PROJECT_FILE = "project.json"
FOLDER_NAME_MAX = 64
_BAD_CHARS = set('<>:"/\\|?*')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def _invalid(path: str, message: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, message, issues=(Issue(ErrorCode.INVALID_INPUT, path, message),))


def folder_name_problem(name: str) -> str | None:
    """폴더 한 토막 이름 검사(Windows 규칙, 모든 OS). 문제가 없으면 None, 있으면 사유."""
    if not name:
        return "빈 이름"
    if len(name) > FOLDER_NAME_MAX:
        return f"{FOLDER_NAME_MAX}자 이하여야 합니다"
    if name in (".", ".."):
        return "'.'·'..'은 쓸 수 없습니다"
    if name != name.strip() or name.endswith("."):
        return "앞뒤 공백이나 끝의 '.'은 쓸 수 없습니다"
    if any(ch in _BAD_CHARS or ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return '쓸 수 없는 글자(/ \\ : * ? " < > |)가 있습니다'
    if name.split(".", 1)[0].upper() in _RESERVED:
        return f"Windows 예약 이름입니다: {name}"
    return None


def _same_name(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


def preview_dir(location: str, folder_name: str) -> str | None:
    """입력 중 미리보기: 만들 폴더 경로(글자만 계산, 파일 시스템 안 봄). 위치·ID가 비었거나 형식이 틀리면 None."""
    loc, name = location.strip(), folder_name.strip()
    if not loc or not name or folder_name_problem(name) is not None or not Path(loc).is_absolute():
        return None
    base = Path(os.path.abspath(loc))
    return str(base if _same_name(base.name, name) else base / name)


def _project_above(path: Path) -> Path | None:
    """`path` 자신이나 상위 폴더 중 프로젝트(`project.json`)가 있는 가장 가까운 폴더."""
    for p in (path, *path.parents):
        try:
            if (p / PROJECT_FILE).is_file():
                return p
        except OSError:
            continue
    return None


def target_dir(location: str, folder_name: str) -> Path:
    """만들 폴더(검사만, 쓰지 않음). 문제가 있으면 INVALID_INPUT(사유는 화면에 그대로 보일 문장)."""
    loc_text, name = location.strip(), folder_name.strip()
    if not loc_text:
        raise _invalid("location", "위치(새 프로젝트 폴더를 만들 상위 폴더)를 입력하세요.")
    if not name:
        raise _invalid("project_id", "ID를 입력하세요(폴더 이름으로도 씁니다).")
    why = folder_name_problem(name)
    if why is not None:
        raise _invalid("project_id", f"ID를 폴더 이름으로 쓸 수 없습니다: {why}")
    if "\x00" in loc_text or not Path(loc_text).is_absolute():
        raise _invalid("location", f"위치는 드라이브부터 쓴 전체 경로여야 합니다: {loc_text}")
    base = Path(os.path.abspath(loc_text))       # 사용자가 쓴 표기 유지(연결 드라이브를 UNC로 바꾸지 않음)
    target = base if _same_name(base.name, name) else base / name
    owner = _project_above(target.parent)
    if owner is not None:
        raise _invalid("location", f"위치가 다른 프로젝트 폴더 안입니다({owner}). 프로젝트 밖의 폴더를 고르세요.")
    try:
        if target.is_symlink():
            raise _invalid("location", f"{target}는 링크(바로 가기)라 쓸 수 없습니다.")
        if target.exists() and not target.is_dir():
            raise _invalid("location", f"같은 이름의 파일이 있어 폴더를 만들 수 없습니다: {target}")
        if target.is_dir():
            if (target / PROJECT_FILE).is_file():
                raise _invalid("location", f"이미 프로젝트가 있습니다: {target} — [프로젝트 열기]로 여세요.")
            if any(target.iterdir()):
                raise _invalid("location", f"폴더가 비어 있지 않습니다: {target} — 다른 ID나 위치를 쓰세요.")
    except OSError as e:
        raise _invalid("location", f"폴더를 확인할 수 없습니다: {target} ({e.strerror or e})") from None
    return target


def make_dir(target: Path) -> Path:
    """`target_dir`가 돌려준 폴더를 만든다(상위 폴더 포함, 이미 있는 빈 폴더면 그대로)."""
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"폴더를 만들 수 없습니다: {target} ({e.strerror or e})") from None
    return target
