"""시험 레시피(방법)·PKG 레시피 N:M 조합(단계 18 D1, 계약 docs/contracts/stage18-recipe-combos.md §1–§3).

시험 레시피(방법) = 시험법(지그·하중 조건·CHIT 사양), PKG 레시피 = 시료 설계(PackageSpec). 둘을 따로 저장하고
방법의 `applies_to` PKG마다 조합 `<방법 ID>--<PKG ID>`로 확정한다. 확정본의 경로·파일·구조·해시 식은 예전 시험 레시피
그대로이고 폴더 ID만 조합 ID다(굽힘 `bend_recipes/<m>--<p>/`, CHIT `test_recipes/<m>--<p>/`).

이 모듈은 모든 연결 종류(굽힘 "bend", 시험기 "rig", 테이프 "tape")가 같이 쓰는 ID 규칙·상태 DTO·케이스 조회·목록 파일 도우미와
컴파일러의 조합 검사를 둔다. 확정·상태 판정은 종류별 확정 서비스(`ComboSource`: `BendRecipeService`·
`RigRecipeService`·`TapeRecipeService`)가, 화면 조회는 `RecipeLinkService`가 맡는다.
"""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import tape_material_of
from ap_pkg_matfit.domain.specimens import CaseSpec

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.refs import ArtifactRef

    from .ports import ProjectFiles
    from .project_service import ProjectManifest
    from .recipe_links import CompileScope, RecipeLink

COMBO_SEP = "--"                      # 조합 ID 구분자(방법 ID에는 쓸 수 없다)
METHOD_ID_MAX = 40                    # 방법 ID 길이 한도(조합 = 방법 40 + 2 + PKG 21 ≤ 64)
CONDITION_SEP = ":"                   # 굽힘 조건 ID "<방법>:<조건 키>"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

ComboState = Literal["확정", "재확정 필요", "미확정"]
COMBO_STATES: tuple[str, ...] = ("확정", "재확정 필요", "미확정")


def _invalid(msg: str, path: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, path, msg),))


# ---------------------------------------------------------------- ID 규칙

def check_method_id(method_id: str) -> None:
    """방법 ID = 사용자 ID 정규식 + 40자 이하 + `--` 금지 + `-`로 시작·끝 금지. 어기면 INVALID_INPUT(path method_id).
    끝 `-`를 막아야 조합 ID `<m>--<p>`를 첫 `--`에서 나눈 결과가 하나로 정해진다(`bz-` + `--` + `p` = `bz---p`)."""
    if not isinstance(method_id, str) or not method_id.strip():
        raise _invalid("시험 레시피 ID를 입력하세요(예: bend_std)", "method_id")
    if not _ID_RE.fullmatch(method_id):
        raise _invalid(f"시험 레시피 ID 형식 오류: {method_id!r} — 영문 소문자·숫자·_·-만 쓰고, 첫 글자는 소문자나 "
                       "숫자(예: bend_std)", "method_id")
    if len(method_id) > METHOD_ID_MAX:
        raise _invalid(f"시험 레시피 ID는 {METHOD_ID_MAX}자 이내여야 한다: {method_id!r}({len(method_id)}자)",
                       "method_id")
    if COMBO_SEP in method_id:
        raise _invalid(f"시험 레시피 ID에는 '{COMBO_SEP}'를 쓸 수 없다(시험 모델 이름 구분자): {method_id!r}", "method_id")
    if method_id.startswith("-") or method_id.endswith("-"):
        raise _invalid(f"시험 레시피 ID는 '-'로 시작하거나 끝날 수 없다(시험 모델 이름 구분자 '{COMBO_SEP}'와 붙는다): "
                       f"{method_id!r}", "method_id")


def is_method_id(method_id: object) -> bool:
    """`check_method_id`를 통과하는가(예외 없이)."""
    try:
        check_method_id(method_id)  # type: ignore[arg-type]
    except MatfitError:
        return False
    return True


def check_condition_key(key: str, path: str = "conditions") -> None:
    """굽힘 조건 키 = 사용자 ID 정규식(':' 없음). 어기면 INVALID_INPUT."""
    if not isinstance(key, str) or not _ID_RE.fullmatch(key):
        raise _invalid(f"조건 이름 형식 오류: {key!r} — 영문 소문자·숫자·_·-만 쓰고, 첫 글자는 소문자나 숫자"
                       "(예: front)", path)


def combo_id(method_id: str, package_id: str) -> str:
    """조합 ID `f"{m}--{p}"`. 자르지 않는다: 방법 ID 규칙, PKG ID 정규식, 결과가 ID 정규식(64자 이하)에 맞아야 한다.
    어기면 INVALID_INPUT(path method_id|package_id)."""
    check_method_id(method_id)
    if not isinstance(package_id, str) or not _ID_RE.fullmatch(package_id):
        raise _invalid(f"PKG ID 형식 오류: {package_id!r}", "package_id")
    rid = f"{method_id}{COMBO_SEP}{package_id}"
    if not _ID_RE.fullmatch(rid):
        raise _invalid(f"시험 모델 이름 {rid}가 64자를 넘는다({len(rid)}자) — 시험 레시피 ID나 PKG ID를 줄이세요"
                       "(시험 모델 이름은 자르지 않는다)", "package_id")
    return rid


def split_combo(recipe_id: str) -> tuple[str, str] | None:
    """조합 ID → (방법 ID, PKG ID). 첫 `--`에서 나눈다(방법 ID에는 `--`가 없고 `-`로 끝나지 않는다). `--`가 없거나,
    앞쪽이 방법 ID 규칙(`check_method_id`)에 맞지 않거나, 뒤쪽이 ID 정규식에 맞지 않으면 None(조합이 될 수 없는 ID).
    `combo_id`로 만든 ID는 늘 그대로 되돌아온다."""
    if not isinstance(recipe_id, str):
        return None
    m, sep, p = recipe_id.partition(COMBO_SEP)
    if not sep or not is_method_id(m) or not _ID_RE.fullmatch(p):
        return None
    return m, p


def carry_order(confirmed: Sequence[str], wanted: Collection[str]) -> tuple[str, ...]:
    """이어 옮길 확정 해시를 확정한 순서로(확정 목록에 없는 것은 앞에 — 끝이 최신이다)."""
    return (*sorted(set(wanted) - set(confirmed)), *(h for h in confirmed if h in wanted))


def swapped_targets(applies_to: Sequence[str], old: str, new: str | None) -> tuple[str, ...]:
    """대상 목록에서 `old`를 `new`로 바꾼 것(None이면 뺀 것). 순서는 그대로, 겹치면 하나만."""
    return tuple(dict.fromkeys(q for p in applies_to if (q := new if p == old else p) is not None))


def condition_method(condition_id: str) -> str:
    """케이스 condition_id의 방법 ID(굽힘 "<m>:<key>" → m, CHIT "<m>" → m)."""
    return str(condition_id).partition(CONDITION_SEP)[0]


def condition_key(condition_id: str) -> str | None:
    """굽힘 condition_id의 조건 키("<m>:<key>" → key). CHIT("<m>")는 None."""
    _, sep, key = str(condition_id).partition(CONDITION_SEP)
    return key if sep else None


def pkg_changed_reason(package_id: str) -> str:
    return f"PKG {package_id} 형상이 확정 때와 다르다"


def method_changed_reason(method_id: str) -> str:
    return f"시험 레시피 {method_id} 조건이 확정 때와 다르다"


# ---------------------------------------------------------------- DTO·Protocol

@dataclass(frozen=True, slots=True)
class ComboStatus:
    """조합 표 한 칸: (방법 m, PKG p)의 확정 상태. reason = 재확정 필요·미확정의 사유(없으면 "").
    recipe_hash = 확정이면 지금 조건과 맞는 확정본, 재확정 필요면 최신 확정본, 미확정이면 None.
    cases = 이 조합에 연결됐거나(어느 해시든) 이 방법 조건 + 이 PKG 시편인 케이스(매니페스트 순서)."""
    kind: str
    method_id: str
    package_id: str
    combo_id: str
    state: ComboState
    reason: str
    recipe_hash: str | None
    cases: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ComboResult:
    """조합 확정 하나의 결과(`RecipeLinkService.confirm_combos`). snapshot = 확정본(실패면 None),
    error = 실패 사유(성공이면 None), linked = 이번에 자동 연결한 케이스."""
    combo_id: str
    snapshot: Any | None
    error: Issue | None
    linked: tuple[str, ...]


class ComboSource(Protocol):
    """조합 확정 서비스(BendRecipeService·RigRecipeService가 같은 이름으로 구현)."""

    def methods(self) -> tuple[str, ...]: ...

    def method(self, method_id: str) -> Any: ...

    def save_method(self, method: Any) -> "ArtifactRef": ...

    def check_method(self, method: Any) -> Any: ...

    def delete_method(self, method_id: str) -> Any: ...

    def applies_to(self, method_id: str) -> tuple[str, ...]: ...

    def set_applies_to(self, method_id: str, package_ids: Sequence[str]) -> tuple[str, ...]: ...

    def method_issues(self, method_id: str) -> tuple[Issue, ...]: ...

    def combo_status(self, method_id: str, package_id: str, method: Any | None = None) -> ComboStatus: ...

    def confirm_combo(self, method_id: str, package_id: str) -> Any: ...

    def sync_cases(self, method_id: str, package_id: str) -> tuple[str, ...]: ...

    def autolink_combo(self, snapshot: Any) -> tuple[str, ...]: ...

    def replace_target(self, method_id: str, old: str, new: str | None) -> bool: ...

    def carry_combo(self, method_id: str, old: str, new: str, hashes: Collection[str]) -> tuple[str, ...]: ...


# ---------------------------------------------------------------- 목록 파일(index.json): recipes = 조합 ID, methods = 방법 ID

def _read_index(files: "ProjectFiles", rel: str) -> Mapping[str, Any]:
    if not files.exists(rel):
        return {}
    data = files.read_json(rel)
    return data if isinstance(data, Mapping) else {}


def index_methods(files: "ProjectFiles", rel: str) -> list[str]:
    """목록 파일의 방법 ID(정렬, 형식이 맞는 것만)."""
    rows = _read_index(files, rel).get("methods", [])
    return sorted({r for r in rows if isinstance(r, str) and _ID_RE.fullmatch(r)}) if isinstance(rows, list) else []


def index_payload(files: "ProjectFiles", rel: str, recipes: Iterable[str]) -> dict[str, list[str]]:
    """`recipes`를 바꿔 쓸 목록 파일 내용. 방법이 있으면 `methods`를 그대로 둔다(없으면 예전과 같은 바이트)."""
    out: dict[str, list[str]] = {"recipes": list(recipes)}
    methods = index_methods(files, rel)
    if methods:
        out["methods"] = methods
    return out


def write_index_methods(files: "ProjectFiles", rel: str, methods: Iterable[str], kind: str) -> None:
    """목록 파일의 `methods`만 바꿔 쓴다(`recipes`는 그대로, 방법이 없으면 칸을 뺀다)."""
    data = dict(_read_index(files, rel))
    ms = sorted(set(methods))
    if ms:
        data["methods"] = ms
    else:
        data.pop("methods", None)
    if "recipes" not in data:
        data["recipes"] = []
    files.write_json_atomic(rel, data, kind=kind)


# ---------------------------------------------------------------- 확정본·폴더 오류(두 종류 공용)

def not_combo_error(rel: str) -> MatfitError:
    """method_id 없는 확정본(v1)을 읽으려 함 → INVALID_STATE(계약 stage18d3 §1.2). 두 연결 종류의 로더가 쓴다.
    v1 확정본은 변환 복사본의 변환 기록 폴더에만 있고, 앱은 그것을 해석하지 않는다."""
    msg = f"PKG별 확정 모델이 아니다(v1 확정 모델): {rel}"
    return MatfitError(ErrorCode.INVALID_STATE, msg, detail=(("path", rel),),
                       issues=(Issue(ErrorCode.INVALID_STATE, "recipe_id", msg),))


def orphan_method_error(folder: str, method_id: str) -> MatfitError:
    """목록(index.json `methods`)에 없는 method.json(고아: method.json은 썼는데 목록 쓰기 전에 멈춤)이 있는 ID로 새 방법을
    만든다 → INVALID_INPUT(path method_id). 그 방법을 저장(save_method)하면 목록에 다시 넣는다."""
    msg = (f"폴더 {folder}/에 목록에 없는 시험 레시피 파일(method.json)이 남아 있다: {method_id} — 그 시험 레시피를 "
           "저장(save_method)하면 목록에 다시 넣는다. 새로 만들려면 다른 ID를 쓰세요")
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "method_id", msg),))


def orphan_adopted_message(folder: str, method_id: str) -> str:
    return f"시험 레시피 폴더 {folder}/의 method.json이 목록(index.json)에 없었다 — 저장하면서 목록에 넣었다: {method_id}"


# ---------------------------------------------------------------- 케이스 조회(두 종류 공용)

def specimen_package(project: "ProjectManifest", case: CaseSpec) -> str | None:
    """케이스 시편의 PKG ID(시편이 없으면 None)."""
    return next((s.package_id for s in project.specimens if s.specimen_id == case.specimen_id), None)


def case_combo(project: "ProjectManifest", case: CaseSpec) -> str | None:
    """케이스의 조합 = combo_id(조건의 방법, 시편 PKG). 조건이 없거나 PKG를 모르거나 ID 규칙을 어기면 None."""
    if not case.condition_id:
        return None
    p = specimen_package(project, case)
    if p is None:
        return None
    try:
        return combo_id(condition_method(case.condition_id), p)
    except MatfitError:
        return None


def _of_method(case: CaseSpec, method_id: str) -> bool:
    return bool(case.condition_id) and condition_method(case.condition_id or "") == method_id


def combo_cases(link: "RecipeLink", project: "ProjectManifest", method_id: str, package_id: str) -> tuple[str, ...]:
    """조합에 연결됐거나(어느 해시든) 이 방법 조건 + 이 PKG 시편인 케이스(매니페스트 순서)."""
    rid = f"{method_id}{COMBO_SEP}{package_id}"
    return tuple(c.case_id for c in project.cases if link.handles(c) and (
        link.fields(c)[0] == rid or (_of_method(c, method_id) and specimen_package(project, c) == package_id)))


def sync_targets(link: "RecipeLink", project: "ProjectManifest", method_id: str,
                 package_id: str) -> tuple[CaseSpec, ...]:
    """조건 사본·자동 연결 대상: 조건의 방법이 m이고 시편 PKG가 p이며 미연결이거나 같은 조합에 연결된 케이스.
    다른 레시피·조합에 연결된 케이스는 넣지 않는다."""
    rid = f"{method_id}{COMBO_SEP}{package_id}"
    out = []
    for c in project.cases:
        if not link.handles(c) or not _of_method(c, method_id) or specimen_package(project, c) != package_id:
            continue
        cur = link.fields(c)[0]
        if link.linked(c) is None or cur == rid:
            out.append(c)
    return tuple(out)


def method_cases(link: "RecipeLink", project: "ProjectManifest", method_id: str) -> tuple[str, ...]:
    """방법의 어느 조합에든 연결됐거나 이 방법 조건을 가진 케이스(방법 삭제 거절용)."""
    out = []
    for c in project.cases:
        if not link.handles(c):
            continue
        parts = split_combo(link.fields(c)[0] or "")
        if (parts is not None and parts[0] == method_id) or _of_method(c, method_id):
            out.append(c.case_id)
    return tuple(out)


def unknown_package(link: "RecipeLink") -> str:
    """프로젝트에 없는 대상을 알리는 글의 앞부분."""
    return "알 수 없는 패키지" if link.noun == "PKG" else f"알 수 없는 {link.noun}"


def check_applies_to(link: "RecipeLink", project: "ProjectManifest", method_id: str, old: Sequence[str],
                     new: Sequence[str]) -> tuple[str, ...]:
    """적용 PKG 검사: PKG 존재·조합 ID 규칙, 중복 제거·순서 유지. 빼는 PKG에 그 조합에 연결된 케이스나 그 조건의
    케이스가 있으면 INVALID_INPUT(케이스 목록). 예전 목록(`old`)에 남아 있던, 프로젝트에서 이미 지운 PKG·시편은 뺀다(그것
    때문에 다른 칸을 저장하지 못하지 않게). 정리한 목록을 돌려준다."""
    if isinstance(new, str):
        raise _invalid("적용 PKG는 목록이어야 한다", "applies_to")
    clean = tuple(p for p in dict.fromkeys(new) if p not in old or project.package(p) is not None)
    for p in clean:
        if not isinstance(p, str) or project.package(p) is None:
            raise _invalid(f"{unknown_package(link)}: {p!r}", "applies_to")
        combo_id(method_id, p)
    blocked: list[str] = []
    for p in old:
        if p in clean:
            continue
        blocked += [cid for cid in combo_cases(link, project, method_id, p) if cid not in blocked]
    if blocked:
        raise _invalid(f"시험 레시피 {method_id}의 적용 {link.noun}에서 뺄 수 없다 — 그 {link.noun}별 시험 모델에 반영됐거나 그 조건의 케이스가 "
                       f"있다: {', '.join(blocked)}", "applies_to")
    return clean


# ---------------------------------------------------------------- 컴파일러 조합 검사(계약 §3 컴파일러)

def linked_combo(files: "ProjectFiles", link: "RecipeLink", case: CaseSpec) -> tuple[str, str, str] | None:
    """케이스가 조합 확정본에 연결돼 있으면 (조합 ID, 방법 ID, PKG ID), 아니면 None. 조합 = 연결 ID가 `<m>--<p>`이고
    확정본을 읽을 수 있는 것(로더가 method_id 없는 확정본을 거절한다). 읽지 못하면 None(연결 검사 `check_compile`이
    따로 알린다)."""
    pair = link.linked(case)
    parts = split_combo(pair[0]) if pair is not None else None
    if pair is None or parts is None:
        return None
    try:
        link.load(files, *pair)
    except (MatfitError, ValueError, OSError):
        return None
    return pair[0], parts[0], parts[1]


def check_combo_compile(scope: "CompileScope", link: "RecipeLink", case: CaseSpec,
                        combo: tuple[str, str, str] | None, spec_pkg: str | None) -> None:
    """조합 연결 케이스: 조합 PKG ≠ 계획 PKG 또는 ≠ 시편 PKG → 오류(path `cases.<id>.bend_recipe|test_recipe`),
    condition_id의 조합 ≠ 연결된 조합 → 오류(`cases.<id>.condition_id`). 조합이 아니거나 미연결이면 아무것도 하지 않는다.
    계획 PKG ≠ 조합 PKG는 여기서만 알린다(연결 검사 `check_compile`은 조합 확정본이면 이슈 76 안내를 내지 않는다):
    시편 PKG도 계획 PKG와 같으면 연결이 틀렸으니 그 PKG의 조합에 연결하라고, 아니면 계획 PKG를 조합 PKG로 바꾸라고
    (이슈 76 `plan_package_message`: 4번 계획 PKG는 연결 케이스의 확정 PKG를 따른다) 한 번만 알린다.
    `by_materials` 연결은 계획의 대상이 조합의 대상과 달라도 테이프 이름이 같으면 받는다. 조합 ≠ 시편은 똑같이 오류다."""
    from .recipe_links import plan_package_message    # recipe_links가 이 모듈을 import한다(순환 피함)

    if combo is None:
        return
    rid, m, p = combo
    cid = case.case_id
    field = link.id_field[:-3] if link.id_field.endswith("_id") else link.id_field
    rpath = f"cases.{cid}.{field}"
    plan = scope.package.package_id if scope.package is not None else None
    if link.by_materials:
        _check_shared_target(scope, link, case, combo, spec_pkg, rpath)
    elif plan is not None and plan != p:
        if spec_pkg == plan:        # 계획·시편은 같은 PKG인데 다른 PKG의 조합에 연결했다
            scope.bad(rpath, f"케이스 {cid}: PKG별 시험 모델 {rid}의 PKG {p} ≠ 계획·시편 {case.specimen_id}의 PKG {plan} — "
                             f"이 PKG의 PKG별 시험 모델({m}{COMBO_SEP}{plan})에 반영하세요")
        else:                       # 계획 PKG가 조합 PKG를 따르지 않았다(이슈 76)
            scope.bad(rpath, plan_package_message(cid, rid, p, plan))
    if not link.by_materials and spec_pkg is not None and spec_pkg != p and spec_pkg != plan:
        scope.bad(rpath, f"케이스 {cid}: PKG별 시험 모델 {rid}의 PKG {p} ≠ 시편 {case.specimen_id}의 PKG {spec_pkg}")
    if case.condition_id:
        mine = f"{condition_method(case.condition_id)}{COMBO_SEP}{spec_pkg}" if spec_pkg is not None else None
        if condition_method(case.condition_id) != m or (mine is not None and mine != rid):
            scope.bad(f"cases.{cid}.condition_id",
                      f"케이스 {cid}: 조건 {case.condition_id}의 {link.noun}별 시험 모델"
                      f"({mine or condition_method(case.condition_id)}) ≠ 반영된 {link.noun}별 시험 모델 {rid}")


def _check_shared_target(scope: "CompileScope", link: "RecipeLink", case: CaseSpec, combo: tuple[str, str, str],
                         spec_pkg: str | None, rpath: str) -> None:
    """`by_materials` 연결의 대상 검사: 조합의 대상 = 케이스 시편의 대상, 계획의 대상과는 테이프 이름만 같으면 된다. 계획의 대상이
    테이프 시편이 아니거나 조합의 대상이 프로젝트에 없으면 컴파일러와 `check_compile`이 따로 알린다."""
    from .recipe_links import material_names, materials_text

    rid, m, p = combo
    if spec_pkg is not None and spec_pkg != p:
        scope.bad(rpath, f"케이스 {case.case_id}: 반영된 시험 모델 {rid}의 {link.noun} {p}가 이 케이스의 {link.noun} "
                         f"{spec_pkg}와 다릅니다 — {m}{COMBO_SEP}{spec_pkg}를 확정해 반영하세요")
    plan, mine = scope.package, scope.env.project.package(p)
    if plan is None or mine is None or tape_material_of(plan) is None:
        return
    if material_names(mine) != material_names(plan):
        scope.bad(rpath, f"케이스 {case.case_id}: {link.noun} {materials_text(mine)}와 계획의 {link.noun} {materials_text(plan)}가 "
                         "서로 다른 테이프 재료를 씁니다 — 시편 설계 탭에서 테이프 재료 이름을 맞추세요")


__all__ = ["COMBO_SEP", "METHOD_ID_MAX", "CONDITION_SEP", "COMBO_STATES", "ComboState", "ComboStatus", "ComboResult",
           "ComboSource", "check_method_id", "is_method_id", "check_condition_key", "combo_id", "split_combo",
           "condition_method", "condition_key", "pkg_changed_reason", "method_changed_reason", "index_methods",
           "index_payload", "write_index_methods", "not_combo_error", "orphan_method_error", "orphan_adopted_message", "specimen_package", "case_combo", "combo_cases",
           "sync_targets", "method_cases", "check_applies_to", "unknown_package",
           "linked_combo", "check_combo_compile"]
