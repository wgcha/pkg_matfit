"""레시피 v1 판독: YAML(safe_load)/JSON → jsonschema 검증 → RecipeSpec.

레시피 DTO는 Application이 직접 쓰므로 `application.ports`에 정의하고 여기서 다시 내보낸다.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Literal

import jsonschema
import yaml

from ap_pkg_matfit.application.ports import (
    GateRef, OptimizerSpec, ProjectFiles, ProjectInputs, PublishSpec, RecipeSpec, StageSpec, ValidationSpec,
)
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes

__all__ = ["OptimizerSpec", "GateRef", "StageSpec", "ProjectInputs", "ValidationSpec", "PublishSpec",
           "RecipeSpec", "YamlJsonRecipeReader", "load_recipe_text", "SCHEMA_PATH", "join_case_refs", "prune_case_refs", "retarget_profile_refs",
           "package_plan_refs", "rename_plan_refs"]

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "resources" / "schemas" / "recipe-v1.schema.json"


@lru_cache(maxsize=1)
def _validator() -> jsonschema.protocols.Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    cls = jsonschema.validators.validator_for(schema)
    cls.check_schema(schema)
    return cls(schema)


def _invalid(msg: str, issues: tuple[Issue, ...] = ()) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=issues)


MACHINE_PATH_MESSAGE = "solver_command(실행 파일 경로)는 이 PC 설정·내장 솔버 실행 설정에서만 지정한다"


def _machine_path_keys(data: object, path: str = "") -> list[str]:
    """레시피 어디에든 있는 `solver_command` 키 경로(머신 경로는 레시피에서 받지 않는다)."""
    out: list[str] = []
    if isinstance(data, dict):
        for k, v in data.items():
            p = f"{path}/{k}" if path else str(k)
            if k == "solver_command":
                out.append(p)
            out += _machine_path_keys(v, p)
    elif isinstance(data, list):
        for i, v in enumerate(data):
            out += _machine_path_keys(v, f"{path}/{i}")
    return out


def _empty_stages(data: object) -> list[tuple[int, str]]:
    """`cases`가 빈 목록인 단계 (순번, id). 새 템플릿·케이스 삭제 뒤에 생길 수 있다."""
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list):
        return []
    return [(i, str(st.get("id", i))) for i, st in enumerate(data["stages"])
            if isinstance(st, dict) and st.get("cases") == []]


# 계획 파일 항목의 화면 이름(4. 해석 계획의 말). 없으면 파일의 이름을 그대로 쓴다.
_FIELD_KO = {
    "schema_version": "파일 형식 버전", "id": "ID", "revision": "개정 번호", "created_by": "만든 이", "seed": "난수 씨앗",
    "execution_profile": "솔버 실행 설정", "project_inputs": "계획 대상", "package": "PKG·시편", "material_model": "재료 모델",
    "mesh": "메쉬 설정", "stages": "단계", "test": "시험", "cases": "케이스", "material_keys": "피팅 변수",
    "optimizer": "탐색 방법", "max_evaluations": "시도 횟수", "batch_size": "한 회차의 해석 수", "objective": "목적함수",
    "gate": "합격 기준", "policy": "기준 미달 시", "outputs": "내보낼 값", "lock": "넘길 값 이름", "lock_from": "앞 단계 확정값 받기",
    "parallel": "실행 순서", "lock_confirmation": "결과 확정", "validation": "검증", "publish": "물성 카드 내보내기",
}
_TYPE_KO = {"string": "글자여야", "integer": "정수여야", "object": "항목 묶음이어야", "array": "목록이어야", "boolean": "true 또는 false여야"}
_PATTERN_KO = {
    "user_id": "영어 소문자·숫자·_·-만 쓸 수 있고(첫 글자는 소문자나 숫자) 64자까지입니다",
    "plugin_ref": "'이름@번호' 꼴이어야 합니다",
    "material_key": "'재료 이름.변수 이름' 꼴이어야 합니다(예: emc.static_e)",
}


def _field(name: str) -> str:
    ko = _FIELD_KO.get(name)
    return f"{ko}({name})" if ko else name


def _shown(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 60 else text[:57] + "…"


def _schema_text(e: jsonschema.ValidationError) -> str:
    """형식 검사 오류 하나를 쉬운 말로(jsonschema의 글은 영어다)."""
    name = next((str(p) for p in reversed(e.absolute_path) if isinstance(p, str)), "")
    what, want, got = _field(name) if name else "계획 파일", e.validator_value, e.instance
    if e.validator == "required":
        key = next((k for k in want if k not in got and f"'{k}'" in e.message), "")
        return f"{_field(key)} 값이 없습니다"
    if e.validator == "additionalProperties":
        extra = sorted(str(k) for k in set(got) - set(e.schema.get("properties", ())))
        return f"모르는 항목이 있습니다: {', '.join(extra)}"
    if got == "":
        return f"{what} 값이 비어 있습니다"
    if e.validator == "minItems":
        return f"{what} 값이 하나 이상 있어야 합니다"
    if e.validator == "uniqueItems":
        return f"{what} 값이 겹칩니다: {_shown(got)}"
    if e.validator == "type":
        return f"{what} 값은 {_TYPE_KO.get(str(want), f'{want} 꼴이어야')} 합니다(지금 {_shown(got)})"
    if e.validator == "minimum":
        return f"{what} 값은 {want} 이상이어야 합니다(지금 {_shown(got)})"
    if e.validator == "maxLength":
        return f"{what} 값은 {want}자까지입니다"
    if e.validator == "const":
        return f"{what} 값은 {_shown(want)}이어야 합니다(지금 {_shown(got)})"
    if e.validator == "enum":
        return f"{what} 값은 {', '.join(map(str, want))} 중 하나여야 합니다(지금 {_shown(got)})"
    if e.validator == "pattern":
        rule = next((ko for k, ko in _PATTERN_KO.items() if _validator().schema["$defs"][k]["pattern"] == want), "꼴이 다릅니다")
        return f"{what} 값이 맞지 않습니다: {rule}(지금 {_shown(got)})"
    if name == "lock_from":
        return f"{what} 값은 '단계 ID.넘길 값 이름' 꼴이어야 합니다(지금 {_shown(got)})"
    return f"{what} 값이 맞지 않습니다(지금 {_shown(got)})"


def load_recipe_text(text: str, fmt: Literal["yaml", "json"]) -> RecipeSpec:
    try:
        data = yaml.safe_load(text) if fmt == "yaml" else json.loads(text)
    except (yaml.YAMLError, json.JSONDecodeError) as e:
        raise _invalid(f"계획 파일 구문 오류: {e}") from e
    if fmt not in ("yaml", "json"):
        raise _invalid(f"알 수 없는 계획 파일 형식: {fmt}")
    machine = tuple(Issue(ErrorCode.INVALID_INPUT, p, MACHINE_PATH_MESSAGE) for p in _machine_path_keys(data))
    if machine:
        raise _invalid(f"계획 파일에 솔버 경로 지정: {machine[0].path}", machine)
    empty = _empty_stages(data)
    if empty:
        issues = tuple(Issue(ErrorCode.INVALID_INPUT, f"stages/{i}/cases", f"단계 {sid}에 케이스가 없다")
                       for i, sid in empty)
        raise _invalid(f"단계 {', '.join(sid for _, sid in empty)}에 케이스가 없습니다. "
                       "3. 시험 데이터에서 케이스를 추가하거나 4. 단계 표의 케이스 열에 넣으세요.", issues)
    errors = sorted(_validator().iter_errors(data), key=lambda e: list(map(str, e.absolute_path)))
    if errors:
        issues = tuple(Issue(ErrorCode.INVALID_INPUT, "/".join(map(str, e.absolute_path)) or "$", _schema_text(e))
                       for e in errors)
        where = "" if issues[0].path == "$" else f"{issues[0].path}: "
        raise _invalid(f"계획 파일 형식 오류 {len(issues)}건: {where}{issues[0].message}", issues)
    stages = tuple(StageSpec(
        id=s["id"], test=s["test"], cases=tuple(s["cases"]), material_keys=tuple(s["material_keys"]),
        optimizer=OptimizerSpec(s["optimizer"]["id"], int(s["optimizer"]["max_evaluations"]),
                                s["optimizer"].get("batch_size")),
        objective=s["objective"], gate=GateRef(s["gate"]["policy"], s["gate"]["profile"]),
        outputs=tuple(sorted((str(k), str(v)) for k, v in s.get("outputs", {}).items())),
        lock_from=s.get("lock_from"),
        parallel=bool(s.get("parallel", False)),
        lock_confirmation=s.get("lock_confirmation", "auto"),
    ) for s in data["stages"])
    v = data.get("validation")
    validation = None if v is None else ValidationSpec(
        v["profile"], tuple(v["comparison_sets"]), bool(v.get("required_for_release", False)))
    p = data.get("publish", {})
    publish = PublishSpec(
        approval_mode=p.get("approval_mode", "manual"),
        outputs=tuple(p.get("outputs", ("html", "csv"))),
        retention_profile=p.get("retention_profile", "keep_all"),
        preauthorization_policy=p.get("preauthorization_policy"),
    )
    pi = data["project_inputs"]
    return RecipeSpec(
        schema_version=data["schema_version"], id=data["id"], revision=data["revision"],
        execution_profile=data["execution_profile"],
        project_inputs=ProjectInputs(pi["package"], pi["material_model"], pi["mesh"]),
        stages=stages, seed=int(data.get("seed", 0)), validation=validation, publish=publish,
    )


class YamlJsonRecipeReader:  # RecipeReader
    def __init__(self, files: ProjectFiles) -> None:
        self._files = files

    def read(self, rel_path: str) -> tuple[RecipeSpec, str]:
        data = self._files.read_bytes(rel_path)
        ext = rel_path.rsplit(".", 1)[-1].lower()
        if ext in ("yaml", "yml"):
            fmt: Literal["yaml", "json"] = "yaml"
        elif ext == "json":
            fmt = "json"
        else:
            raise _invalid(f"계획 파일 확장자는 .yaml/.yml/.json: {rel_path}")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise _invalid(f"계획 파일은 UTF-8이어야 한다: {e}") from e
        return load_recipe_text(text, fmt), sha256_bytes(data)


def _rewrite_recipes(files: ProjectFiles, edit: object) -> list[tuple[str, list[str], list[str]]]:
    """`recipes/`의 YAML·JSON 레시피마다 `edit(stages) -> (바꾼 단계, 빈 단계)`를 적용하고 바뀐 파일만 다시 쓴다."""
    lister = getattr(files, "list_names", None)
    if lister is None:
        return []
    out: list[tuple[str, list[str], list[str]]] = []
    for rel in lister("recipes", ""):
        low = rel.lower()
        fmt = "json" if low.endswith(".json") else "yaml" if low.endswith((".yaml", ".yml")) else None
        if fmt is None:
            continue
        try:
            text = files.read_bytes(rel).decode("utf-8")
            data = json.loads(text) if fmt == "json" else yaml.safe_load(text)
        except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError, MatfitError):
            continue
        if not isinstance(data, dict) or not isinstance(data.get("stages"), list):
            continue
        touched, emptied = edit(data["stages"])  # type: ignore[operator]
        if not touched:
            continue
        new = (json.dumps(data, ensure_ascii=False, indent=2) + "\n" if fmt == "json"
               else yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=None))
        files.write_bytes_atomic(rel, new.encode("utf-8"), kind="recipe")
        out.append((rel, touched, emptied))
    return out


def join_case_refs(files: ProjectFiles, case_id: str, test_id: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """사용자가 만든 피팅 케이스를 같은 시험(`test`)의 레시피 단계 `cases` 끝에 넣는다.

    반환 ((레시피 경로, 넣은 단계들), ...). 이미 있거나 시험이 다른 단계는 손대지 않는다.
    """
    def edit(stages: list) -> tuple[list[str], list[str]]:
        touched = []
        for st in stages:
            if (isinstance(st, dict) and st.get("test") == test_id and isinstance(st.get("cases", []), list)
                    and case_id not in st.get("cases", [])):
                st["cases"] = list(st.get("cases", [])) + [case_id]
                touched.append(str(st.get("id", "?")))
        return touched, []
    return tuple((rel, tuple(t)) for rel, t, _ in _rewrite_recipes(files, edit))


def prune_case_refs(files: ProjectFiles, case_id: str) -> tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...]:
    """케이스 삭제 뒤 `recipes/` 레시피의 단계 `cases`에서 그 케이스를 뺀다(남겨 두면 '알 수 없는 케이스').

    반환 ((레시피 경로, 뺀 단계들, 그래서 케이스가 비게 된 단계들), ...). 해당 없는 파일은 손대지 않는다.
    다시 쓴 YAML은 주석·서식이 정리된다(내용은 같음). 읽을 수 없는 파일은 건너뛴다.
    """
    def edit(stages: list) -> tuple[list[str], list[str]]:
        touched, emptied = [], []
        for st in stages:
            if not isinstance(st, dict) or not isinstance(st.get("cases"), list) or case_id not in st["cases"]:
                continue
            st["cases"] = [c for c in st["cases"] if c != case_id]
            sid = str(st.get("id", "?"))
            touched.append(sid)
            if not st["cases"]:
                emptied.append(sid)
        return touched, emptied
    return tuple((rel, tuple(t), tuple(e)) for rel, t, e in _rewrite_recipes(files, edit))


_PROFILE_LINE_RE = re.compile(r"^execution_profile:[ \t]*(['\"]?)([A-Za-z0-9_.@-]*)\1[ \t]*(#.*)?$", re.M)


def retarget_profile_refs(files: ProjectFiles, old: str, new: str) -> tuple[str, ...]:
    """프로젝트 기본 실행 프로필을 `old` → `new`로 바꿀 때 `recipes/` 레시피의 `execution_profile`도 따라가게 한다.

    예전 기본과 같거나 비어 있는 레시피만 바꾼다(템플릿이 기본 프로필을 적어 둔 경우). 사용자가 따로 고른 다른
    프로필은 그대로 둔다. YAML은 그 한 줄만 고쳐 주석·서식을 지킨다. 반환 = 바꾼 레시피 경로.
    """
    lister = getattr(files, "list_names", None)
    if lister is None or not new:
        return ()
    follow = {old or "", ""}
    out: list[str] = []
    for rel in lister("recipes", ""):
        low = rel.lower()
        fmt = "json" if low.endswith(".json") else "yaml" if low.endswith((".yaml", ".yml")) else None
        if fmt is None:
            continue
        try:
            text = files.read_bytes(rel).decode("utf-8")
            data = json.loads(text) if fmt == "json" else yaml.safe_load(text)
        except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError, MatfitError):
            continue
        if not isinstance(data, dict) or "stages" not in data:
            continue
        cur = data.get("execution_profile")
        if (cur or "") not in follow or cur == new:
            continue
        data["execution_profile"] = new
        if fmt == "json":
            body = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        else:
            m = list(_PROFILE_LINE_RE.finditer(text))
            body = ""
            if len(m) == 1:
                g = m[0]
                line = f"execution_profile: {new}" + (f" {g.group(3)}" if g.group(3) else "")
                body = text[:g.start()] + line + text[g.end():]
                try:
                    if yaml.safe_load(body) != data:
                        body = ""
                except yaml.YAMLError:
                    body = ""
            if not body:
                body = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=None)
        files.write_bytes_atomic(rel, body.encode("utf-8"), kind="recipe")
        out.append(rel)
    return tuple(out)


def _plan_files(files: ProjectFiles) -> Iterator[tuple[str, str, str, dict]]:
    """`recipes/` 계획 파일의 (경로, 형식, 글, 내용). 읽을 수 없는 파일은 건너뛴다."""
    lister = getattr(files, "list_names", None)
    for rel in lister("recipes", "") if lister is not None else ():
        low = rel.lower()
        fmt = "json" if low.endswith(".json") else "yaml" if low.endswith((".yaml", ".yml")) else None
        if fmt is None:
            continue
        try:
            text = files.read_bytes(rel).decode("utf-8")
            data = json.loads(text) if fmt == "json" else yaml.safe_load(text)
        except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError, MatfitError):
            continue
        if isinstance(data, dict):
            yield rel, fmt, text, data


def _plan_package(data: dict) -> object:
    inputs = data.get("project_inputs")
    return inputs.get("package") if isinstance(inputs, dict) else None


def package_plan_refs(files: ProjectFiles, package_id: str) -> tuple[str, ...]:
    """계획 대상(`project_inputs.package`)이 `package_id`인 `recipes/` 파일 경로."""
    return tuple(rel for rel, _fmt, _text, data in _plan_files(files) if _plan_package(data) == package_id)


def rename_plan_refs(files: ProjectFiles, packages: Mapping[str, str], cases: Mapping[str, str]) -> tuple[str, ...]:
    """PKG·시편 ID(`packages`)나 케이스 이름(`cases`)을 바꿀 때 계획 파일의 대상과 단계의 케이스도 옛 이름 → 새 이름으로 바꾼다. YAML은 그
    이름만 고쳐 주석·서식을 지킨다. 반환 = 바꾼 파일 경로."""
    out: list[str] = []
    for rel, fmt, text, data in tuple(_plan_files(files)):
        swaps: list[tuple[str, str, str]] = []             # (줄 앞에 있는 칸 이름, 옛 이름, 새 이름)
        target = _plan_package(data)
        if isinstance(target, str) and target in packages:
            data["project_inputs"]["package"] = packages[target]
            swaps.append(("package", target, packages[target]))
        for st in data["stages"] if isinstance(data.get("stages"), list) else ():
            if isinstance(st, dict) and isinstance(st.get("cases"), list) and any(c in cases for c in st["cases"] if isinstance(c, str)):
                swaps += [("", c, cases[c]) for c in st["cases"] if isinstance(c, str) and c in cases]
                st["cases"] = [cases.get(c, c) if isinstance(c, str) else c for c in st["cases"]]
        if not swaps:
            continue
        body = json.dumps(data, ensure_ascii=False, indent=2) + "\n" if fmt == "json" else _renamed_text(text, swaps, data)
        files.write_bytes_atomic(rel, body.encode("utf-8"), kind="recipe")
        out.append(rel)
    return tuple(out)


def _renamed_text(text: str, swaps: list[tuple[str, str, str]], data: dict) -> str:
    """이름만 고친 YAML. 그 결과가 `data`와 다르면(같은 글이 다른 뜻으로도 쓰임) 전체를 다시 쓴 글(주석은 사라진다)."""
    names = {old: new for field, old, new in swaps if not field}
    body = text
    if names:
        body = re.sub("|".join(rf"(?<![\w.@-]){re.escape(n)}(?![\w.@-])" for n in sorted(names, key=len, reverse=True)),
                      lambda m: names[m.group()], body)
    for field, old, new in swaps:
        if field:
            body = re.sub(rf"(\b{field}:[ \t]*['\"]?){re.escape(old)}(?![\w.@-])", rf"\g<1>{new}", body, count=1)
    try:
        if yaml.safe_load(body) == data:
            return body
    except yaml.YAMLError:
        pass
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=None)
