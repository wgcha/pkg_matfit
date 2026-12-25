"""충격 압축 "속도 항까지"의 함께 맞춤(계약 stage29-compression §17, C3b): 준정적 곡선 없이 충격 곡선만 두 속도(2.5·5 m/s)일 때
한 단계가 σy·Etan·C를 함께 찾고 p는 재료 값으로 고정한다(`TestKind.rate_base` "joint").

- 그 단계는 속도 항을 켠 채 풀고(payload에 C·P), 한 속도 계획이 아니라 재료 표의 속도 값을 남긴다(시험 이름과 무관한 규칙).
- 가상 솔버(Mock)로 넓은 상자에서 찾아도 σy는 속도 효과가 없는 정적 값 쪽으로, C는 참값 근처로 돌아온다. 같은 데이터를 한 속도
  카드(5 m/s, 속도 항 없음)로 맞추면 σy에 속도 효과가 섞여 크게 나온다.
- 재료가 분류돼 있으면 비어 있는 속도 항 키의 시작값·범위와 고정할 p가 참고값표 추정 항목에서 온다(재료 값은 바꾸지 않는다).

재료 값은 교과서 예시값(알루미늄, C 6500 /s·p 4)이고 측정 데이터는 Mock 식으로 만든 가상 데이터다."""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.speed_scope import speed_scope
from ap_pkg_matfit.domain.hardening import RATE_WHERE
from tests.fixtures.compression import TRUTH, compression_registered
from tests.fixtures.make_project import submit_and_run
from tests.integration.test_compression_impact_run import HIT, _isolated, _open, write_recipe
from tests.integration.test_compression_rate_run import RATE, SLOW_HIT, _build

WIDE = [("al.sigma_y", 150.0, 450.0), ("al.etan", 765.0, 1035.0), ("al.cs_c", 650.0, 65000.0)]   # C는 참값의 0.1 ~ 10배


def stage(keys: str, cases: str, evaluations: int = 60) -> str:
    return f"""  - id: impact_fit
    test: compression.impact@1
    cases: [{cases}]
    material_keys: [{keys}]
    optimizer: {{id: adaptive_lhs@3, max_evaluations: {evaluations}, batch_size: 4}}
    objective: compression_impact_v1
    gate: {{policy: stop, profile: compression_impact_qualification_v1}}
    outputs: {{lock: impact}}
"""


JOINT = stage("al.sigma_y, al.etan, al.cs_c", f"{HIT}, {SLOW_HIT}")
ONE_SPEED = stage("al.sigma_y, al.etan", HIT)


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with compression_registered():
        yield


@pytest.fixture(scope="module")
def rated(tmp_path_factory) -> Path:  # noqa: ANN001
    """C1c 시험과 같은 프로젝트(속도 항이 든 참값으로 만든 2.5·5 m/s 충격 데이터). p는 참값으로 고정, C 처음 값은 참값의 1.1배."""
    root = _build(tmp_path_factory.mktemp("compression_joint_tpl"), rate=True)
    with pytest.MonkeyPatch.context() as mp:
        _isolated(mp, root.parent)
        e = _open(root)
        e.ps.update_baseline({"al.cs_p": RATE["al.cs_p"]})
        e.ps.set_search_bounds(WIDE)
    return root


@pytest.fixture()
def env(rated, tmp_path, monkeypatch):  # noqa: ANN001, ANN201
    _isolated(monkeypatch, tmp_path)
    return _open(shutil.copytree(rated, tmp_path / "compression", ignore=shutil.ignore_patterns(".runtime")))


def _run(e, stages: str) -> tuple[Path, dict[str, float]]:  # noqa: ANN001
    rid = submit_and_run(e.app, write_recipe(e.root, stages))
    assert e.runs.status(rid).status == RunStatus.SUCCEEDED
    run = e.root / "runs" / rid
    return run, dict(read(run / "results" / "stage1" / "locked_material.json")["values"]["values"])


def test_two_impact_speeds_find_the_static_yield_and_c_together(env):
    plan, _profile, warnings = env.runs.compile_plan(write_recipe(env.root, JOINT))
    assert not [w for w in warnings if "속도" in w.message], warnings                         # p 고정·속도 2개: 알릴 것 없음
    assert dict(plan.baseline.values)["al.cs_p"] == RATE["al.cs_p"] and speed_scope(plan) == ""   # 한 속도 계획이 아니다
    run, joint = _run(env, JOINT)
    assert set(joint) == {"al.sigma_y", "al.etan", "al.cs_c"}
    payload = read(next((run / "jobs").glob(f"impact_fit.*{SLOW_HIT}/attempt-*/deck.json")))
    fields = {m["material"]: dict(m["fields"]) for m in payload["material"]["materials"]}["al"]
    assert fields["p"] == RATE["al.cs_p"] and "c" in fields                                    # 속도 항을 켠 채 푼다
    assert joint["al.sigma_y"] == pytest.approx(TRUTH["al.sigma_y"], rel=0.10)               # 속도 효과가 빠진 정적 값
    assert abs(math.log(joint["al.cs_c"] / RATE["al.cs_c"])) < math.log(3.0)                 # 100배 넓은 상자에서 참값의 3배 안
    _run_one, one = _run(env, ONE_SPEED)
    assert one["al.sigma_y"] > 1.3 * TRUTH["al.sigma_y"] > joint["al.sigma_y"]                # 한 속도 카드에는 속도 효과가 섞인다


def test_a_classified_material_takes_reference_starts(env):
    """참고값표 알루미늄 계열의 추정 항목: 재료 값이 비면 C는 대표값에서 일반 범위로 찾고, 찾지 않는 p는 대표값으로 고정한다."""
    fam = env.app.knowledge.family("metal.aluminum")
    c, p = fam.param("cs_c"), fam.param("cs_p")
    env.ps.set_material_families({"al": ("metal.aluminum", "user")})
    env.ps.update_baseline({}, clear=["al.cs_c", "al.cs_p"])
    env.ps.set_search_bounds([b for b in WIDE if b[0] != "al.cs_c"])
    plan, _profile, warnings = env.runs.compile_plan(write_recipe(env.root, JOINT))
    texts = [w.message for w in warnings]
    assert dict(plan.baseline.values)["al.cs_p"] == p.typical
    assert any(t.startswith(f"al.cs_p는 찾지 않고 참고값표 {fam.label_ko}의 추정값 {p.typical:g}로 고정") for t in texts), texts
    assert any(t.startswith(f"al.cs_c의 시작값이 비어 있어 참고값표 {fam.label_ko}의 추정값 {c.typical:g}") for t in texts), texts
    (st,) = [s for s in plan.stages if s.kind == "fit"]
    i = st.search.keys.index("al.cs_c")
    assert (st.search.initial[i], st.search.lower[i], st.search.upper[i]) == (c.typical, c.range[0], c.range[1])
    assert st.search.sources[i] == "reference"
    assert "al.cs_p" not in env.ps.load().baseline.as_dict()                                    # 재료 값은 그대로 둔다
    env.ps.set_material_families({})
    plan, _profile, warnings = env.runs.compile_plan(write_recipe(env.root, stage("al.sigma_y, al.etan, al.cs_c, al.cs_p",
                                                                                f"{HIT}, {SLOW_HIT}")))
    texts = [w.message for w in warnings]
    # 안내 글은 시작값을 넣을 실제 칸(재료 표의 속도 항 C·p 열)을 가리킨다(QA 3)
    assert any(t.startswith(f"al.cs_c의 시작값이 비어 있어 모델 범위 전체에서 찾습니다 — {RATE_WHERE}에 시작값(예: 6061-T6 시험 "
                            "평균 C 1.288e6 /s · p 4, Hsu & Jones 2004)") for t in texts), texts
    assert any("속도 2개의 곡선으로 속도 항 C, 속도 항 p를 정적 값과 함께 찾습니다" in t for t in texts), texts
