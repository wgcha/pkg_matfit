"""시험 레시피 라이브러리 도구(단계 25 §10, since 0.7.0): 표준 시험기·지그 조합의 목록과 불러오기.

- `recipe_library_list`(R0): 라이브러리 레시피, 이 프로젝트에서 라이브러리를 참조하는 방법의 상태, 불러올 때 고를 수 있는
  PKG·시험기. 쓰기 없음.
- `recipe_library_load`(R1): 고른 레시피를 새 시험 레시피(방법)로 저장한다. `expected_manifest_hash` 필수. 레시피별 실패는
  `ok: false` 행이다(예기치 않은 예외도 — 앞에서 저장한 결과를 잃지 않게). 다른 시험 레시피가 쓰는 시험기의 설정은 바꾸지
  않고 새 시험기를 더한다(`rig_choice="add"`). 케이스는 만들지 않는다: 다음 단계는 `combo_confirm`과 `case_add`다.

판단은 모두 `App.recipe_library`(`RecipeLibraryService`)가 하고 여기서는 인자 확인과 결과 정리만 한다. 등록·새 버전
바꾸기·숨기기·다른 레시피가 쓰는 시험기 설정 바꾸기는 사람이 GUI에서 한다(도구에 칸이 없다).
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Mapping

from ap_pkg_matfit.application.recipe_library import LoadPick
from ap_pkg_matfit.domain.digest import clip_text
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

from .. import guard
from ..spec import Tier, ToolContext, ToolSpec
from .common import (
    ID_MAX, SOFT_RESULT_BYTES, fit_budget, id_prop, invalid, object_schema, service, size_of, with_hash,
)

_log = logging.getLogger(__name__)

SINCE = "0.7.0"
MAX_LOAD = 8
MAX_PACKAGE_IDS = 20
MAX_TARGET_IDS = 40
MAX_MESSAGES = 3                # 치수 검사 한 칸(오류·경고)에 담는 글 수
MAX_WARNINGS = 6
MAX_RIG_CHANGES = 20            # 시험기 설정을 바꾼 값(예전 값) 수
TEXT_MAX = 200
CHECK_TEXT_MAX = 160
MESSAGE_MAX = 300
SHORT_TEXT_MAX = 80             # 8 KB를 넘을 때 실패 사유·경고 글
RIG_ACTIONS: Mapping[str, str] = {"same": "same", "apply": "apply", "conflict": "add"}
NEXT_TOOLS = ("combo_confirm", "case_add")


def _kind(lib: Any, raw: object) -> str:
    kinds = lib.kinds()
    if raw not in kinds:
        raise invalid("kind", f"시험 레시피 라이브러리를 쓰지 않는 종류 {raw!r} — {', '.join(kinds) or '(없음)'} 중 하나")
    return str(raw)


def _not_found(path: str, message: str) -> MatfitError:
    return MatfitError(ErrorCode.NOT_FOUND, message, issues=(Issue(ErrorCode.NOT_FOUND, path, message),))


def _text(value: object, limit: int = TEXT_MAX) -> str | None:
    return clip_text(value, limit) or None


def _reason(e: Exception, what: str) -> str:
    """오류 → 결과에 적을 글. 예기치 않은 예외는 종류만 적는다(글에 절대 경로가 섞일 수 있다). 전체는 로그에 남긴다."""
    if isinstance(e, MatfitError):
        return e.message
    _log.error("%s: 예기치 않은 오류", what, exc_info=e)
    return f"예기치 않은 오류({type(e).__name__})"


def _capped(row: dict[str, Any], key: str, values: tuple[str, ...]) -> None:
    row[key] = list(values[:MAX_TARGET_IDS])
    if len(values) > MAX_TARGET_IDS:
        row[f"{key}_more"] = len(values) - MAX_TARGET_IDS


# ---------------------------------------------------------------- recipe_library_list

def _list(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    lib = service(ctx, "recipe_library")
    kinds = (_kind(lib, args["kind"]),) if args.get("kind") else lib.kinds()
    recipes: list[dict[str, Any]] = []
    methods: list[dict[str, Any]] = []
    targets: list[dict[str, Any]] = []
    seen: set[str] = set()
    for kind in kinds:
        for r in lib.recipes(kind):
            e = r.entry
            if e.recipe_id in seen:             # 종류를 알 수 없는 손상 항목은 종류마다 나온다
                continue
            seen.add(e.recipe_id)
            recipes.append({"kind": e.kind or None, "recipe_id": e.recipe_id, "title": e.recipe_id,
                            "test": r.test, "side": r.side, "builtin": e.base == "builtin",
                            "rev": e.latest.rev if e.latest is not None else None, "versions_n": len(e.versions),
                            "rig_id": r.rig_id or None, "loaded": list(r.loaded), "error": _text(r.error)})
        for mid, st in lib.method_statuses(kind):
            methods.append({"kind": kind, "method_id": mid, "recipe_id": st.ref.recipe_id, "rev": st.ref.rev,
                            "state": st.state, "newer": st.newer, "latest_rev": st.latest_rev,
                            "error": _text(st.error)})
        target: dict[str, Any] = {"kind": kind}
        _capped(target, "package_ids", lib.packages(kind))
        try:
            _capped(target, "rig_ids", lib.rig_ids(kind))
        except Exception as e:  # noqa: BLE001 - 깨진 시험기 하나가 목록 전체를 막지 않게
            target.update(rig_ids=[], error=_text(_reason(e, f"{kind} 시험기 목록")))
        targets.append(target)
    return fit_budget({"recipes": recipes, "methods": methods, "targets": targets}, ("recipes", "methods", "targets"))


RECIPE_LIBRARY_LIST = ToolSpec(
    name="recipe_library_list", title="시험 레시피 라이브러리 목록", tier=Tier.R0, since=SINCE, handler=_list,
    input_schema=object_schema({"kind": {"type": "string", "maxLength": 20,
                                         "description": "연결 종류(combo_status의 kind: bend 굽힘, rig 시험기, tape 테이프 정적, tape_impact 테이프 고속, tape_shear 테이프 고속 전단, compression 압축). 안 주면 전부"}}),
    hints={"INVALID_INPUT": ("combo_status",)},
    description=(
        "단계: 2. 모델(시험 레시피 라이브러리). 표준으로 저장해 둔 시험기·지그 조건 목록을 본다(읽기만). data: recipes[{kind, "
        "recipe_id, title, test, side, builtin(프로그램 기본), rev(최신), versions_n, rig_id(저장된 시험기. null이면 불러올 때 "
        "고르거나 시험기를 쓰지 않음), loaded(이 프로젝트에서 이 레시피를 쓰는 방법 ID), error(있으면 쓸 수 없음)}], "
        "methods[{kind, method_id, recipe_id, rev, state: same|changed|unknown, newer(새 버전 있음), latest_rev, "
        "error}](라이브러리에서 온 방법만), targets[{kind, package_ids, rig_ids, error(시험기 목록을 읽지 못했을 때만)}]"
        "(불러올 때 고를 수 있는 PKG·시험기). 다음은 recipe_library_load. 등록·새 버전으로 바꾸기·숨기기는 사람이 GUI에서 "
        "한다(request_human_action)."))


# ---------------------------------------------------------------- recipe_library_load

def _picks(args: Mapping[str, Any]) -> list[LoadPick]:
    rows = args["recipes"]
    if not rows:
        raise invalid("recipes", f"1~{MAX_LOAD}개를 준다")
    seen: set[str] = set()
    out = []
    for i, row in enumerate(rows):
        rid = str(row["recipe_id"])
        if rid in seen:
            raise invalid(f"recipes[{i}].recipe_id", f"같은 레시피가 두 번 있다: {rid}")
        seen.add(rid)
        out.append(LoadPick(rid, row.get("rev")))
    return out


def _check_targets(app: Any, lib: Any, kind: str, package_ids: list[str], rig_id: str | None) -> None:
    if not package_ids:
        raise invalid("package_ids", f"1~{MAX_PACKAGE_IDS}개를 준다")
    project = app.project_service.load()
    supported = lib.packages(kind)
    for i, pid in enumerate(package_ids):
        if project.package(pid) is None:
            raise _not_found(f"package_ids[{i}]", f"PKG 없음: {pid}")
        if pid not in supported:
            raise invalid(f"package_ids[{i}]", f"이 시험({kind})을 할 수 없는 종류의 PKG다: {pid}")
    if rig_id is not None:
        # 시험기를 쓰지 않는 종류는 시험기를 읽지 않고 그 ID가 있는지만 본다(깨진 시험기가 있어도 불러오게)
        if not (rig_id in lib.rig_ids(kind) if lib.uses_rigs(kind) else app.rigs.exists(rig_id)):
            raise _not_found("rig_id", f"시험기 없음: {rig_id}")


def _messages(values: tuple[str, ...]) -> list[str]:
    return [clip_text(v, CHECK_TEXT_MAX) for v in values[:MAX_MESSAGES]]


def _cut(row: dict[str, Any], key: str, keep: list[Any]) -> None:
    """목록을 `keep`으로 줄이고 뺀 수를 `<key>_more`에 더한다."""
    n = len(row[key]) - len(keep)
    if n:
        row[f"{key}_more"] = row.get(f"{key}_more", 0) + n
        row[key] = keep


def _halve(data: dict[str, Any], key: str) -> None:
    """한도 안에 들 때까지 `key` 목록이 가장 큰 행부터 반씩 줄인다."""
    while size_of(data) > SOFT_RESULT_BYTES and any(r.get(key) for r in data["results"]):
        row = max(data["results"], key=lambda r: size_of(r.get(key) or []))
        _cut(row, key, row[key][:len(row[key]) // 2])


def _shrink(data: dict[str, Any]) -> dict[str, Any]:
    """결과가 크면 레시피 행(저장 결과)은 두고 덜 중요한 것부터 줄인다: 걸린 것이 없는 검사 → 뒤쪽 검사 → 적용 PKG →
    경고(하나만) → 바뀐 시험기 설정 → 긴 글. 뺀 수는 `<키>_more`."""
    rows = data["results"]

    def each(fn: Callable[[dict[str, Any]], None]) -> None:
        if size_of(data) > SOFT_RESULT_BYTES:
            for row in rows:
                fn(row)

    def shorten(row: dict[str, Any]) -> None:
        row["message"] = _text(row.get("message"), SHORT_TEXT_MAX)
        row["warnings"] = [clip_text(w, SHORT_TEXT_MAX) for w in row["warnings"]]

    each(lambda row: _cut(row, "checks", [c for c in row["checks"] if c["errors"] or c["warnings"]]))
    _halve(data, "checks")
    _halve(data, "applies_to")
    each(lambda row: _cut(row, "warnings", row["warnings"][:1]))
    _halve(data, "rig_changes")
    each(shorten)
    each(lambda row: _cut(row, "warnings", []))
    return fit_budget(data, ("results",))


def _rig_note(plan: Any, rig_id: str | None) -> list[str]:
    """준 `rig_id`를 쓰지 않았다는 안내(썼는지는 계획이 알려 준다)."""
    if rig_id is None or plan.rig_id_used:
        return []
    why = "이 시험은 시험기를 쓰지 않습니다" if plan.rig is None else "이 레시피에는 시험기가 저장되어 있습니다"
    return [f"준 rig_id({rig_id})를 쓰지 않았습니다. {why}"]


def _load_one(ctx: ToolContext, lib: Any, kind: str, pick: LoadPick, package_ids: list[str],
              rig_id: str | None) -> tuple[dict[str, Any], str]:
    """레시피 하나를 계획하고 불러와 (결과 행, 새로 추가한 시험기 ID)를 만든다. 예외는 이 행에만 남긴다."""
    row: dict[str, Any] = {
        "recipe_id": pick.recipe_id, "rev": pick.rev, "method_id": None, "ok": False, "message": None, "applies_to": [],
        "rig_id": None, "rig_action": None, "rig_changes": [], "checks": [], "errors_n": 0, "warnings": []}
    try:
        [plan] = lib.plan_load(kind, [pick], package_ids, rig_id)
        error, added = plan.error, ""
        if not error:                           # 결과 행은 계획으로 채우므로 계획이 된 것만 저장한다
            [res] = lib.load(kind, [pick], package_ids, rig_id)
            error, added = res.error, res.added_rig
    except Exception as e:  # noqa: BLE001 - 레시피 하나의 예외가 앞에서 저장한 결과를 버리지 않게
        row["message"] = _text(_reason(e, f"시험 레시피 {pick.recipe_id} 불러오기"), MESSAGE_MAX)
        return row, ""
    ok = not error
    if ctx.call_info is not None:               # 저장한 것은 다른 일을 하기 전에 감사에 남긴다
        if ok:
            ctx.call_info.add_created("method", plan.method_id)
        if added:
            ctx.call_info.add_created("rig", added)
    row.update(rev=plan.rev or None, method_id=plan.method_id or None, ok=ok, message=_text(error, MESSAGE_MAX))
    warnings = list(plan.warnings)
    if ok:
        warnings = [*_rig_note(plan, rig_id), *warnings]
        row["applies_to"] = [c.package_id for c in plan.checks]
        row["checks"] = [{"package_id": c.package_id, "errors": _messages(c.errors), "warnings": _messages(c.warnings)}
                         for c in plan.checks]
        row["errors_n"] = sum(bool(c.errors) for c in plan.checks)
        if plan.rig is not None:
            row["rig_action"] = RIG_ACTIONS.get(plan.rig.action)
            if plan.rig.action == "apply":
                row["rig_changes"] = [{"path": c.path, "before": c.old, "after": c.new} for c in plan.rig.changes]
            try:
                row["rig_id"] = added or lib.method_rig_id(kind, plan.method_id)
            except Exception as e:  # noqa: BLE001 - 저장은 됐다
                why = _reason(e, f"시험 레시피 {plan.method_id}의 시험기 확인")
                warnings.insert(0, f"저장했지만 시험기를 확인하지 못했습니다: {why}")
    row["warnings"] = [clip_text(w, TEXT_MAX) for w in warnings]
    _cut(row, "warnings", row["warnings"][:MAX_WARNINGS])
    _cut(row, "rig_changes", row["rig_changes"][:MAX_RIG_CHANGES])
    return row, added


def _load(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    picks = _picks(args)
    package_ids = list(dict.fromkeys(str(p) for p in args["package_ids"]))
    rig_id = args.get("rig_id") or None
    with guard.write_project(ctx, args) as app:
        lib = service(ctx, "recipe_library")
        kind = _kind(lib, args["kind"])
        _check_targets(app, lib, kind, package_ids, rig_id)
        # 하나씩 계획하고 불러온다: 앞 레시피의 저장이 실패해도 계획이 지금 상태와 같다
        done = [_load_one(ctx, lib, kind, pick, package_ids, rig_id) for pick in picks]
        rows = [row for row, _rig in done]
        data = {"results": rows, "added_rigs": [rig for _row, rig in done if rig],
                "hint": list(NEXT_TOOLS) if any(r["ok"] for r in rows) else [], **guard.result_meta(app)}
    return _shrink(data)


_PICK_ITEM = {"type": "object", "additionalProperties": False, "required": ["recipe_id"], "properties": {
    "recipe_id": id_prop("라이브러리 레시피 ID(recipe_library_list)"),
    "rev": {"type": "integer", "minimum": 1, "description": "버전(안 주면 최신)"}}}

RECIPE_LIBRARY_LOAD = ToolSpec(
    name="recipe_library_load", title="시험 레시피 불러오기", tier=Tier.R1, since=SINCE, handler=_load,
    input_schema=with_hash({
        "kind": {"type": "string", "maxLength": 20, "description": "연결 종류(recipe_library_list의 kind)"},
        "recipes": {"type": "array", "maxItems": MAX_LOAD, "items": _PICK_ITEM,
                    "description": "불러올 레시피 1~8개(같은 것 두 번 안 됨)"},
        "package_ids": {"type": "array", "maxItems": MAX_PACKAGE_IDS, "items": {"type": "string", "maxLength": ID_MAX},
                        "description": "적용할 PKG ID 1~20"},
        "rig_id": id_prop("시험기 ID. recipe_library_list의 rig_id가 null인 시험기 종류 레시피에만 쓴다(안 주면 내장 표준 시험기 "
                          "chit_standin). 시험기가 저장된 레시피에는 쓰지 않고 warnings에 적는다"),
    }, ["kind", "recipes", "package_ids"]),
    hints={"CONFLICT": ("project_overview",), "NOT_FOUND": ("recipe_library_list",),
           "INVALID_INPUT": ("recipe_library_list", "request_human_action")},
    description=(
        "단계: 2. 모델(시험 레시피 불러오기). 라이브러리 레시피를 새 시험 레시피(방법)로 저장하고 PKG에 적용한다. 기존 방법은 "
        "덮어쓰지 않는다(ID가 겹치면 _2, _3 …). 시험기 설정이 다르고 다른 레시피가 그 시험기를 쓰면 새 이름 시험기를 "
        "더한다. 다음은 combo_confirm(확정). 하중 케이스는 만들지 않는다: 케이스가 없으면 case_add로 만들고, 하중은 "
        "case_set. expected_manifest_hash 필수. data: results[{recipe_id, rev, "
        "method_id, ok(false면 저장 안 됨, message에 이유), applies_to(적용한 PKG), rig_id, rig_action: same|apply(시험기 "
        "설정을 레시피 값으로 바꿈)|add(새 시험기)|null, rig_changes[{path, before, after}](apply로 바뀐 값), "
        "checks[{package_id, errors, warnings}](치수 검사. 오류가 있어도 저장한다), errors_n(오류가 있는 PKG 수. 줄인 것도 "
        "센다), warnings}], added_rigs, hint, manifest_hash, project_root. 길면 뒤를 줄이고 뺀 수를 checks_more처럼 "
        "<키>_more에 적는다. 라이브러리 등록, 새 버전으로 바꾸기, 다른 레시피가 쓰는 시험기 설정 바꾸기는 사람이 GUI에서 "
        "한다(request_human_action)."))


RECIPE_LIBRARY_TOOLS: tuple[ToolSpec, ...] = (RECIPE_LIBRARY_LIST, RECIPE_LIBRARY_LOAD)
