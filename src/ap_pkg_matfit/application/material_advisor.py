"""재료 추천(단계 22 K2 §6.7): PKG 재료 키마다 분류 후보·값·탐색 범위 제안, 적용 계획.

UI·에이전트가 `App`의 서비스로 그 자리에서 만든다(`bootstrap.App`에 필드를 두지 않음). 제안은 순수 계산(같은 입력 →
같은 출력)이고 아무것도 쓰지 않는다. 적용은 표의 편집 상태에 넣고, 저장 경로([PKG 저장])가 기존 서비스
(`update_baseline`·`set_search_bounds(origins=…)`·`set_material_families`)를 부른다. 별칭 파일 쓰기는
`KnowledgeService.remember_aliases` 한 곳이고 부르는 곳은 GUI 저장 경로 하나다.

매칭 이름(층 이름·가져온 `.k` 부품 이름·재료카드 이름)은 신뢰하지 않는 입력 — 매칭에만 쓰고 저장하지 않는다. 가져온 PKG의
재료 키는 기본값이 `.k` 재료 제목·부품 이름이라 별칭으로 기억하지 않는다(`MaterialInput.imported`).
제안 값·범위를 맞추는 사용자 절대 한계는 PKG 표의 저장 전 상태(`limits`)가 있으면 그것, 없으면 저장된 한계."""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Iterable, Mapping, Sequence

from ap_pkg_matfit.domain.cohesive import uses_param
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, is_imported
from ap_pkg_matfit.domain.knowledge.catalog import Family, Pair, parse_relation
from ap_pkg_matfit.domain.knowledge.matching import classify
from ap_pkg_matfit.domain.knowledge.proposal import (
    ApplyPlan, CardRef, MaterialInput, MaterialProposal, apply_plan, history_map, propose, propose_for,
)
from ap_pkg_matfit.domain.knowledge.stack import stack_roles
from ap_pkg_matfit.domain.search_bounds import Limit

from .knowledge_service import KnowledgeService
from .project_service import ProjectManifest, ProjectService


class MaterialAdvisor:
    def __init__(self, knowledge: KnowledgeService, projects: ProjectService) -> None:
        self._knowledge = knowledge
        self._projects = projects

    # -------------------------------------------------------------- 입력 모으기

    def _package(self, m: ProjectManifest, package_id: str, package: PackageSpec | None) -> PackageSpec:
        if package is not None:
            return package
        pkg = m.package(package_id)
        if pkg is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"PKG가 없습니다: {package_id}")
        return pkg

    @staticmethod
    def package_materials(pkg: PackageSpec) -> tuple[str, ...]:
        """PKG 재료 키(층 순서대로, 중복 없음). 가져온 PKG는 연결한 재료 키."""
        out: list[str] = []
        for la in pkg.layers:
            if la.material and la.material not in out:
                out.append(la.material)
        imp = pkg.imported
        if imp is not None:
            for lk in imp.links:
                if getattr(lk, "mode", "") == "link" and lk.material and lk.material not in out:
                    out.append(lk.material)
        return tuple(out)

    def _card(self, m: ProjectManifest, material: str) -> CardRef | None:
        lk = m.card_link(material)
        if lk is None:
            return None
        name = ""
        try:
            got = self._projects.material_card(material)
            if got is not None:
                name = str(got[1].name)
        except Exception:  # noqa: BLE001 - 사본을 못 읽으면 이름 없이(매칭 근거만 줄어든다)
            name = ""
        return CardRef(lk.kind, name, lk.mode)

    def inputs(self, package_id: str, *, pending_values: Mapping[str, float] | None = None,
               pending_families: Mapping[str, str] | None = None, package: PackageSpec | None = None,
               materials: Sequence[str] | None = None, cards: Mapping[str, CardRef | None] | None = None,
               imported: bool = False) -> tuple[MaterialInput, ...]:
        """재료 키마다 제안 입력. `pending_*`·`package`·`materials`·`cards` = PKG 표의 저장 전 상태(없으면 프로젝트).
        `imported` = 화면이 가져온 모델 PKG를 보고 있다(저장 전이어도) — PKG가 가져온 모델이면 늘 참."""
        m = self._projects.load()
        pkg = self._package(m, package_id, package)
        mats = tuple(materials) if materials is not None else self.package_materials(pkg)
        imp = bool(imported) or is_imported(pkg) or pkg.imported is not None
        roles = stack_roles(pkg)
        base = m.baseline.as_dict() if pending_values is None else dict(pending_values)
        saved_fams = {f.material: f for f in m.material_families}
        modes: dict[str, str] = {}
        for la in pkg.layers:
            modes.setdefault(la.material, la.material_model)
        out: list[MaterialInput] = []
        for mat in mats:
            names = [mat]
            layer_names = [la.name for la in pkg.layers if la.material == mat and la.name]
            names += layer_names
            if pkg.imported is not None:
                linked = {lk.pid for lk in pkg.imported.links if getattr(lk, "mode", "") == "link"
                          and lk.material == mat}
                names += [p.name for p in pkg.imported.parts if p.pid in linked and p.name]
            card = cards.get(mat) if cards is not None else self._card(m, mat)
            if card is not None and card.name:
                names.append(card.name)
            mode = modes.get(mat, "auto")
            if card is not None and card.kind == "value" and card.mode:
                mode = card.mode
            prefix = f"{mat}."
            values = tuple(sorted((k[len(prefix):], float(v)) for k, v in base.items() if k.startswith(prefix)))
            if pending_families is not None:
                fid, by = pending_families.get(mat, ""), ("user" if pending_families.get(mat) else "")
                if mat in saved_fams and saved_fams[mat].family_id == fid:
                    by = saved_fams[mat].by
            else:
                f = saved_fams.get(mat)
                fid, by = (f.family_id, f.by) if f is not None else ("", "")
            out.append(MaterialInput(mat, tuple(names), tuple(layer_names), values,
                                     roles.get(mat) if not imp and mat in roles else None,
                                     mode, card, fid, by, imp))
        return tuple(out)

    def _limits(self, m: ProjectManifest, material: str, pending: Mapping[str, Limit] | None = None
                ) -> dict[str, Limit]:
        """그 재료 키의 사용자 절대 한계(파라미터 → (하한|None, 상한|None)). `pending` = PKG 표의 저장 전 한계(전체 키)."""
        prefix = f"{material}."
        src = m.limits() if pending is None else pending
        return {k[len(prefix):]: v for k, v in src.items() if k.startswith(prefix)}

    def _history(self, family_ids: Iterable[str]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for fid in sorted({f for f in family_ids if f}):
            try:
                stats = self._knowledge.history_stats(fid)
            except Exception:  # noqa: BLE001 - 이력은 제안 보조(K4), 못 읽으면 카탈로그만
                stats = ()
            out[fid] = history_map(stats)
        return out

    # -------------------------------------------------------------- 제안

    def propose(self, package_id: str, *, pending_values: Mapping[str, float] | None = None,
                pending_families: Mapping[str, str] | None = None, package: PackageSpec | None = None,
                materials: Sequence[str] | None = None, cards: Mapping[str, CardRef | None] | None = None,
                limits: Mapping[str, Limit] | None = None, imported: bool = False
                ) -> tuple[MaterialProposal, ...]:
        """PKG 재료 키마다 규칙 제안 하나(PKG 재료 순서). 이미 분류된 재료 = 확신도 "assigned"(그 family 값),
        low = family 없음(사람이 골라야 적용). `limits` = PKG 표의 저장 전 사용자 절대 한계(키 → 한계, 없으면 저장본)."""
        inputs = self.inputs(package_id, pending_values=pending_values, pending_families=pending_families,
                             package=package, materials=materials, cards=cards, imported=imported)
        cat = self._knowledge.catalog()
        specs = self._knowledge.specs()
        remembered = self._knowledge.aliases()
        m = self._projects.load()
        hist = self._history(f.family_id for f in cat.families)
        return tuple(propose(inp, cat, specs, remembered, history=hist, limits=self._limits(m, inp.material, limits))
                     for inp in inputs)

    def suggestions(self, package_id: str, *, pending_values: Mapping[str, float] | None = None,
                    pending_families: Mapping[str, str] | None = None, package: PackageSpec | None = None,
                    materials: Sequence[str] | None = None, cards: Mapping[str, CardRef | None] | None = None,
                    imported: bool = False) -> dict[str, str]:
        """PKG 재료 표 분류 칸의 "제안: … — 확인 필요"(표시만): 분류되지 않은 재료 키마다 재료 제안 창과 같은 입력
        (`inputs` — 이름·입력한 값·적층 위치·카드 이름, 기억한 이름)으로 같은 `classify`를 돌려 확신도 high·medium의
        1위 family. low·이미 분류된 재료는 뺀다(K2 최종 검증 — 표와 창이 같은 결과)."""
        inputs = self.inputs(package_id, pending_values=pending_values, pending_families=pending_families,
                             package=package, materials=materials, cards=cards, imported=imported)
        cat = self._knowledge.catalog()
        remembered = self._knowledge.aliases()
        out: dict[str, str] = {}
        for inp in inputs:
            if inp.current_family and cat.family(inp.current_family) is not None:
                continue
            cls = classify(inp.names, inp.value_map(), inp.roles, cat, remembered)
            if cls.confidence in ("high", "medium") and cls.family_id:
                out[inp.material] = cls.family_id
        return out

    def proposal_for(self, package_id: str, material: str, family_id: str, *,
                     pending_values: Mapping[str, float] | None = None,
                     pending_families: Mapping[str, str] | None = None, package: PackageSpec | None = None,
                     materials: Sequence[str] | None = None, cards: Mapping[str, CardRef | None] | None = None,
                     limits: Mapping[str, Limit] | None = None, imported: bool = False
                     ) -> MaterialProposal:
        """제안 창에서 사람이 family를 직접 골랐다: 그 family로 값·범위를 다시 만든다(`chosen`, 확신도는 매칭 그대로).
        family_id ""면 고르기 전 상태(값 없음)."""
        inputs = self.inputs(package_id, pending_values=pending_values, pending_families=pending_families,
                             package=package, materials=materials, cards=cards, imported=imported)
        inp = next((i for i in inputs if i.material == material), None)
        if inp is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"PKG에 없는 재료 이름: {material}")
        cat = self._knowledge.catalog()
        if family_id and cat.family(family_id) is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"참고값표에 없는 재료 종류: {family_id}")
        specs = self._knowledge.specs()
        cls = classify(inp.names, inp.value_map(), inp.roles, cat, self._knowledge.aliases())
        conf = "assigned" if inp.current_family and cat.family(inp.current_family) else cls.confidence
        return propose_for(inp, family_id, cat, specs, classification=cls, confidence=conf,
                           chosen=bool(family_id), history=self._history([family_id]).get(family_id),
                           limits=self._limits(self._projects.load(), material, limits))

    # -------------------------------------------------------------- 에이전트 제안(단계 22 K5 §9.2·§9.4)

    def agent_proposal(self, package_id: str, material: str, family_id: str, *, confidence: str = "medium",
                       values: Mapping[str, float] | None = None, note: str = "",
                       pending_values: Mapping[str, float] | None = None,
                       pending_families: Mapping[str, str] | None = None, package: PackageSpec | None = None,
                       materials: Sequence[str] | None = None, cards: Mapping[str, CardRef | None] | None = None,
                       limits: Mapping[str, Limit] | None = None, imported: bool = False) -> MaterialProposal:
        """에이전트가 정한 family·확신도·값으로 재료 하나의 제안(`source = "agent"`). 아무것도 쓰지 않는다 — 도구
        `material_propose`가 검사에 쓰고, 사람이 [보기]를 누르면 GUI가 지금 상태로 다시 만든다(같은 함수).

        값이 없는 파라미터는 규칙 제안과 같은 카탈로그·이력 값. 에이전트 값(`values`, 파라미터 → 값)은 같은 유효 한계
        규칙(모델 하드 범위 ∩ 쪽별 병합 절대 한계 — 사용자 한계가 없는 쪽은 그 family 카탈로그 `limit`)을 넘으면
        거절하고(맞추지 않음), 지금 기준값에 넣어 본 지금 근거 판정(`KnowledgeService.check_values`)이 그 값에서 비물리면
        거절한다. 오류는 `MatfitError`(NOT_FOUND = PKG·재료·family, INVALID_INPUT = 값; `detail` = (("param", …),)).

        이미 분류된 재료(저장본 또는 표의 저장 전 분류)의 제안은 확신도 "assigned"(창에서 기본 끔 — 사람이 정한 분류·값을
        덮어쓰므로)이고, 다른 family를 제안하면 `reclassify`·`wider`·`confirm`("분류 변경" 확인 문구, 바뀐 계열 카탈로그
        한계가 더 넓으면 그 파라미터)을 채운다."""
        if confidence not in ("high", "medium", "low"):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"AI 에이전트 제안 일치 정도는 high|medium|low: {confidence!r}")
        inputs = self.inputs(package_id, pending_values=pending_values, pending_families=pending_families,
                             package=package, materials=materials, cards=cards, imported=imported)
        inp = next((i for i in inputs if i.material == material), None)
        if inp is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"PKG {package_id}에 없는 재료 이름: {material}")
        cat = self._knowledge.catalog()
        fam = cat.family(family_id) if family_id else None
        if fam is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"참고값표에 없는 재료 종류: {family_id or '(빈 값)'}")
        specs = self._knowledge.specs()
        given = {str(k): float(v) for k, v in (values or {}).items()}
        if given and inp.card is not None and inp.card.kind == "raw":
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{material}: 원본 카드 재료는 재료 종류만 제안할 수 있습니다(값은 카드 "
                                                       "원본) — values를 비우세요")
        for p, v in given.items():
            spec = specs.get(p)
            if spec is None:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"{material}: 모르는 재료 파라미터 {p}",
                                  detail=(("param", p),))
            if not uses_param(inp.mode, p):
                raise MatfitError(ErrorCode.INVALID_INPUT, f"{material}.{p}: 이 층 재료 모드({inp.mode})에는 없는 "
                                                           "파라미터입니다", detail=(("param", p),))
            if not math.isfinite(v):
                raise MatfitError(ErrorCode.INVALID_INPUT, f"{material}.{p}: 값은 유한한 수여야 합니다",
                                  detail=(("param", p),))
            if not spec.floor <= v <= float(spec.upper):
                raise MatfitError(ErrorCode.INVALID_INPUT,
                                  f"{material}.{p} = {v:g}: 재료 모델 한계 [{spec.floor:g}, {spec.upper:g}] 밖입니다",
                                  detail=(("param", p),))
        m = self._projects.load()
        cls = classify(inp.names, inp.value_map(), inp.roles, cat, self._knowledge.aliases())
        # 이미 분류된 재료(저장본·표의 저장 전 분류)는 K2 규칙 행과 같이 확신도 "지정됨" — 창에서 기본 끔(사람이 정한
        # 분류·값을 [적용] 한 번에 덮어쓰지 않게, K5 검증 수정). 에이전트 확신도는 요청 파일에 그대로 남는다
        current = inp.current_family if inp.current_family and cat.family(inp.current_family) is not None else ""
        out = propose_for(inp, family_id, cat, specs, classification=cls,
                          confidence="assigned" if current else confidence, source="agent",
                          history=self._history([family_id]).get(family_id),
                          limits=self._limits(m, material, limits), note=note, overrides=given)
        if current and current != family_id:
            out = _reclassified(out, cat.family(current), fam, inp.current_by)
        got = {v.param: v for v in out.values}
        for p, v in given.items():
            if p in out.clears:
                raise MatfitError(ErrorCode.INVALID_INPUT,
                                  f"{material}.{p}: 이 재료 종류 권장 경화 형식({out.hardening})이 쓰지 않는 파라미터입니다",
                                  detail=(("param", p),))
            pv = got.get(p)
            if pv is None or pv.origin != "agent" or not math.isclose(pv.value, v, rel_tol=1e-12, abs_tol=0.0):
                why = next((n for n in out.notes if n.startswith(f"{p}:")), "유효 한계(사용자 절대 한계·참고값표 "
                                                                            "한계·모델 한계) 밖입니다")
                raise MatfitError(ErrorCode.INVALID_INPUT, f"{material}.{p} = {v:g}: 받아들일 수 없는 값 — {why}",
                                  detail=(("param", p),))
        if given:
            base = dict(m.baseline.as_dict() if pending_values is None else pending_values)
            prefix = f"{material}."
            trial = {k: float(x) for k, x in base.items() if k.startswith(prefix)}
            trial.update({f"{prefix}{v.param}": v.value for v in out.values})
            for c in out.clears:
                trial.pop(f"{prefix}{c}", None)
            verdict = self._knowledge.check_values({material: family_id}, trial, specs=specs, materials=[material])
            for f in verdict.findings:
                p = f.key[len(prefix):]
                hit = p in given or (f.rule == "relation" and bool(set(_relation_names(f.relation)) & set(given)))
                if hit and f.grade == "unphysical":
                    what = f"관계 {f.relation}" if f.rule == "relation" else "참고값표 물리 한계"
                    raise MatfitError(ErrorCode.INVALID_INPUT,
                                      f"{f.key} = {f.value:g}: {what}를 벗어난 물리적으로 불가능한 값입니다(출처 "
                                      f"{', '.join(f.limit_src) or '-'})", detail=(("param", p),))
        return out

    # -------------------------------------------------------------- 적용 계획

    @staticmethod
    def apply_plan(proposals: Iterable[MaterialProposal], remember: Iterable[str] = ()) -> ApplyPlan:
        """체크한 제안 → 적용 계획(값·지울 키·범위·범위 출처·분류·기억할 별칭). 서비스 호출은 저장 경로가 한다."""
        return apply_plan(proposals, remember)


RECLASS_HEAD = "재료 종류 바꾸기 제안"


def wider_limits(old: Family, new: Family) -> tuple[tuple[str, Pair, Pair | None], ...]:
    """분류를 `old` → `new`로 바꾸면 카탈로그 물리 한계가 넓어지는 파라미터 (이름, 지금 한계, 바뀐 한계 | None = 한계
    없음): 지금 계열에 한계가 있는 파라미터마다 바뀐 계열 한계가 어느 쪽이든 더 넓거나 그 파라미터가 없으면. 비 항목은
    비의 대상이 같을 때만 비교한다(대상이 다르면 값의 뜻이 달라 견줄 수 없다). 추정 항목(단계 22 §3.10)은 물리 한계가
    없는 항목으로 본다."""
    out: list[tuple[str, Pair, Pair | None]] = []
    for e in old.params:
        if e.estimate:
            continue
        n = new.param(e.name)
        if n is None or n.estimate:
            out.append((e.name, e.limit, None))
        elif n.ratio_to == e.ratio_to and (n.limit[0] < e.limit[0] or n.limit[1] > e.limit[1]):
            out.append((e.name, e.limit, n.limit))
    return tuple(out)


def _pair_text(p: Pair | None) -> str:
    return "한계 없음" if p is None else f"[{p[0]:g} ~ {p[1]:g}]"


def _reclassified(p: MaterialProposal, old: Family, new: Family, by: str) -> MaterialProposal:
    """에이전트 제안이 이미 정한 분류를 바꾼다: "분류 변경" 표시·확인 문구(바뀐 계열 한계가 더 넓으면 그 사실)."""
    wide = wider_limits(old, new)
    who = "지금 재료 종류(AI 에이전트 제안을 적용한 것)" if by == "agent" else "사람이 정한 재료 종류"
    text = (f"{RECLASS_HEAD}: {who} '{old.label_ko}'({old.family_id})를 AI 에이전트 제안 '{new.label_ko}'({new.family_id})"
            "(으)로 바꿉니다 — [적용]하면 재료 종류와 값을 덮어쓰고 [PKG 저장] 때 지정한 쪽이 AI 에이전트가 됩니다.")
    if wide:
        text += (" 바뀐 재료 종류의 참고값표 물리 한계가 더 넓어 물리 타당성 가드가 느슨해집니다: "
                 + ", ".join(f"{name} {_pair_text(a)} → {_pair_text(b)}" for name, a, b in wide) + ".")
    return replace(p, reclassify=old.family_id, wider=tuple(w[0] for w in wide), confirm=text,
                   notes=(text, *p.notes))


def _relation_names(rule: str) -> tuple[str, ...]:
    try:
        return parse_relation(rule).names()
    except ValueError:
        return ()


__all__ = ["MaterialAdvisor"]
