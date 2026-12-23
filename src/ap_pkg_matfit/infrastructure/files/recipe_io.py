"""레시피 v1 판독: YAML(safe_load)/JSON → jsonschema 검증 → RecipeSpec.

레시피 DTO는 Application이 직접 쓰므로 `application.ports`에 정의하고 여기서 다시 내보낸다.
"""
from __future__ import annotations

import json
import re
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
           "RecipeSpec", "YamlJsonRecipeReader", "load_recipe_text", "SCHEMA_PATH", "join_case_refs", "prune_case_refs", "retarget_profile_refs"]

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
        issues = tuple(Issue(ErrorCode.INVALID_INPUT, "/".join(map(str, e.absolute_path)) or "$", e.message)
                       for e in errors)
        raise _invalid(f"계획 파일 형식 오류 {len(issues)}건: {issues[0].path}: {issues[0].message}", issues)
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
