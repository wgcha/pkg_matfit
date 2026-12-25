"""단계 23: 해시에 들어가는 글은 저장 값을 그대로 두고 보일 때만 쉬운 말로 바꾼다."""
from __future__ import annotations

from types import SimpleNamespace

from ap_pkg_matfit.application.knowledge_service import KnowledgeService
from ap_pkg_matfit.domain.continuation import plain_note as plain_continue_note
from ap_pkg_matfit.domain.knowledge.catalog import plain_note
from ap_pkg_matfit.infrastructure.files import knowledge_files as KF
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

# 기본 참고값표의 지문. 용어 교체로는 바뀌면 안 된다(계획 해시·판정 기록에 들어간다).
# main에서 catalog.yaml이 바뀌면 이 값도 그 커밋 값으로 바꾼다(2026-12-25: 압축 시험용 값, 단계 22 §3.11;
# 2026-12-24: 압축 계열 identifiable_by에 속도 항 cs_c·cs_p, 단계 29 C3b).
BUILTIN_FINGERPRINT = "695efddbb2b7c87b441734d8d0a8ece3007ab76b9a09800c2551e72e335a86be"


def _catalog(tmp_path):
    source = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user")
    projects = SimpleNamespace(load=lambda: SimpleNamespace(material_families=(), packages=()),
                               material_specs=lambda: {s.name: s for s in PlasticErosion().parameters()})
    registry = SimpleNamespace(get=lambda _kind, _ref: PlasticErosion())
    return KnowledgeService(source, projects, reader=None, registry=registry).catalog()  # type: ignore[arg-type]


def test_builtin_catalog_fingerprint_is_unchanged(tmp_path):
    assert _catalog(tmp_path).fingerprint == BUILTIN_FINGERPRINT


def test_catalog_notes_show_plain_words(tmp_path):
    notes = [p.note for f in _catalog(tmp_path).families for p in f.params if p.note]
    shown = [plain_note(n) for n in notes]
    assert sum(a != b for a, b in zip(notes, shown)) == 4
    assert not [n for n in shown if "카탈로그" in n or "비물리" in n or "계열" in n or "몫" in n]


def test_continuation_note_shows_plain_words():
    assert plain_continue_note("k 상한 한계에 막힘 — 최선점이 한계에 붙어 있습니다.") == \
        "k 상한 한계에 막힘 — 현재 최적값이 한계에 닿아 있습니다."
    assert plain_continue_note("최선점 주변으로 좁혀 더 찾습니다") == "현재 최적값 주변으로 좁혀 더 찾습니다"
