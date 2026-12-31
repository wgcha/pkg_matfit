"""압축 시험 탭(`CompressionPanel`, 계약 stage29-compression §9.2·§16.10): 압축 시편(원기둥·직육면체·원뿔대)과 가져온 상세
모델(.k, §8 — 장착면이 아래 평판에 닿는다)의 시험 레시피.

준정적 압축과 충격 압축이 이 탭 하나를 나눠 쓴다(같은 `model_tab`·같은 확정본: 시편 × 방법). 방식은 케이스마다 '케이스별 하중'
표의 방식 칸에서 고른다(`RecipeLink.per_case_test`). 하위 탭: 지그·치수(`CompressionJigEditor`: 평판↔시편 마찰·요소 크기) →
케이스별 하중 → 대상 시편 → 시편별 확정 현황. 방법 고르기·저장·미리보기·확정과 고칠 칸 찾기는 테이프와 같은
`tape_panel.SpecimenFlow`이고, 여기는 압축에만 있는 것(지그 폼·도식, 3D 범례 이름, 방식별 말풍선, 시편이 없을 때의 안내)만 둔다.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields
from typing import Any

from PySide6.QtWidgets import QWidget

from ap_pkg_matfit.application.compression_recipes import CompressionMethod
from ap_pkg_matfit.domain.compression_spec import CompressionSpecimen, default_specimen
from ap_pkg_matfit.domain.geometry import is_imported, package_test_issue
from ap_pkg_matfit.domain.tests import DT2MS_KEY
from ap_pkg_matfit.ui import combo_model as cm
from ap_pkg_matfit.ui.compression_diagram import CompressionJigDiagram
from ap_pkg_matfit.ui.pages.combo_tabs import ComboLinkState
from ap_pkg_matfit.ui.pages.compression_jig_editor import SIZE_KEY, CompressionJigEditor
from ap_pkg_matfit.ui.pages.recipe_library_actions import RecipeLibraryActions
from ap_pkg_matfit.ui.pages.tape_panel import SpecimenFlow
from ap_pkg_matfit.ui.pages.test_panel import PanelContext, TestPanelFrame

DESCRIPTION = ("시험 레시피(시험 방법)의 평판 마찰과 요소 크기를 정하고 대상 시편을 고른 뒤 [미리보기]로 시편마다 메쉬를 검사하고 "
               "[시험 레시피 확정]으로 시편별 시험 모델을 확정합니다.")
EMPTY_TEXT = ("압축 시편이 없습니다. 시편 설계 탭에서 [압축 시편]을 만들거나 PKG 쪽 '상세 모델 가져오기'로 실물 모델(.k)을 "
              "가져오세요.")
DESIGN_HINT = "시편 설계 탭에서 압축 시편(원기둥·직육면체·원뿔대)을 만들거나 상세 모델(.k)을 가져오세요"
LOAD_HINT = ("방식은 케이스마다 고릅니다(시험 데이터를 붙이기 전에만). 준정적 = 위 평판이 정한 속도로 계속 내려옴, 종료 시간 = "
             "데이터 끝 변위 ÷ 속도. 충격 = 질량을 가진 위 평판이 닿는 속도로 부딪쳐 느려지다 되튐(질량 필수), 종료 시간 = 데이터 "
             "길이 × 1.5. 종료 시간에 값을 넣으면 고정, 비우면 자동입니다. Time step은 DT2MS(음수 = 질량 스케일링(mass scaling), "
             "충격에서는 비우기 권장). 시험 레시피와 무관해 다시 확정할 필요가 없습니다.")
# 하중 표 8열(케이스 · 조건 · 시편 · 방식 · 속도 · 질량 · 종료 시간 · Time step)의 열 폭 상한
LOAD_CAPS = {0: 104, 1: 96, 2: 88, 3: 72, 4: 60, 5: 72, 6: 68}
LEFT_WIDTH = 680                # 왼쪽 카드 최소 폭: 1280 폭 창에서 하중 표 8열이 가로 스크롤·잘린 칸 없이(테이프 고속 705)
# 방식(시험 설명서의 가로축)별 하중 칸 말풍선. 질량은 충격만 쓴다(준정적 행은 칸을 잠근다)
MODE_TIPS: Mapping[str, Mapping[str, str]] = {
    "displacement": {
        "velocity": "준정적: 위 평판이 계속 내려오는 속도 [mm/s]. 실제 시험보다 빨라도 되지만 너무 빠르면 관성 하중이 섞입니다"
                    "(4. 해석 계획의 검사가 알립니다).",
        "end_time": "자동: 시험 데이터의 끝 변위 ÷ 속도. 값을 넣으면 그 값으로 고정합니다.",
        "mass": "준정적에서는 위 평판이 정한 속도로 내려와 질량이 하중에 거의 들어가지 않아 쓰지 않습니다(충격으로 바꿀 때 쓰려고 "
                "남겨 둔 값).",
    },
    "time": {
        "velocity": "충격: 위 평판이 시편에 닿는 순간의 속도 [mm/s](5 m/s = 5000 mm/s, 낙하 높이 h면 √(2gh)). 닿은 뒤에는 "
                    "시편이 받쳐 느려집니다.",
        "end_time": "자동: 시험 데이터 길이 × 1.5. 값을 넣으면 그 값으로 고정합니다.",
        "mass": "충격: 떨어지는 위 평판 쪽 전체의 질량 [g]. 꼭 넣어야 합니다. 위 평판 밀도 = 질량 ÷ 평판 부피로 자동 계산합니다.",
        DT2MS_KEY: "Time step(DT2MS) [s]. 충격에서 음수(질량 스케일링(mass scaling))를 쓰면 시편에 질량이 더해져 하중이 바뀔 수 "
                   "있어 비우기를 권합니다.",
    },
}
# 메쉬 검사 이름(쉬운 말, 항목 칸에 다 보이게). 기준·상세 칸이 뜻을 보탠다(야코비안 값은 요약 줄에)
CHECK_LABELS: Mapping[str, str] = {
    "jacobian_positive": "요소 찌그러짐 없음", "aspect_ratio": "요소 길이 비",
    "platen_gap": "평판·시편 틈", "platen_margin": "평판 여유",
    "imported_volume": "원본 요소 부피", "mount_segments": "장착면이 아래 평판에"}
FIXES: Mapping[str, tuple[str | None, str | None, str]] = {
    "jacobian_positive": ("jig", SIZE_KEY, "찌그러진 요소가 있습니다 — 지그·치수의 요소 크기를 줄이세요."),
    "aspect_ratio": ("jig", SIZE_KEY, "가늘고 긴 요소가 있습니다 — 요소 크기를 시편의 가장 짧은 치수보다 충분히 작게 하세요."),
    "platen_gap": ("pkg", None, "평판이 시편 면에서 떨어져 있습니다 — 시편 설계 탭에서 높이를 확인하세요."),
    "platen_margin": ("pkg", None, "평판이 눌린 시편을 다 덮지 못합니다 — 시편 설계 탭에서 치수를 확인하세요."),
    "imported_volume": ("pkg", None, "가져온 모델에 부피가 0 이하인 요소가 있습니다 — 원본 모델을 고쳐 다시 가져오세요."),
    "mount_segments": ("pkg", None, "장착면이 아래 평판에 닿지 않습니다 — 시편 설계 탭의 상세 모델 장착면 방향을 확인하세요."),
}
# 가져온 모델을 고르면 메쉬 검사 카드의 경고 줄에 한 줄(계약 §7 끝: Mock은 같은 부피·높이의 원기둥과 등가 재료로 푼다)
IMPORTED_MOCK_NOTE = "가져온 모델의 시험용 가상 솔버 결과는 같은 부피 원기둥 근사입니다 — 흐름 확인용(값은 실제 해석으로 판정)"
LEGEND = {"지지 지그": "평판(위·아래)"}          # 3D 범례의 공용 이름 → 이 시험의 이름(시편 층은 `legend_name`)
_FIELD_OF = {"friction": "friction_static"}     # 값 오류의 경로(`jig.` 뒤) → 칸 이름. 없는 것은 경로가 그대로 칸 이름이다


class CompressionPanel(RecipeLibraryActions, ComboLinkState, SpecimenFlow, TestPanelFrame):
    """방법·대상 시험 탭(준정적·충격 압축)."""
    noun = "시편"
    applies_empty = EMPTY_TEXT
    design_hint = DESIGN_HINT
    form_fields = ("jig",)
    form_paths, specimen_paths = "jig.", "package.compression."
    check_labels = CHECK_LABELS
    fixes = FIXES

    def __init__(self, ctx: PanelContext, parent: QWidget | None = None) -> None:
        super().__init__(ctx.label or "시험", DESCRIPTION, parent, titles=cm.step_titles(self.noun))
        self.init_flow(ctx)
        self._test = self.tests[0]               # 대상 짝을 묻는 시험(두 방식은 같은 시편을 받는다)
        self.new_btn.setToolTip("새 시험 레시피(처음 마찰·요소 크기, 압축 시편 전부 적용)를 만듭니다.")
        self.issue_field_btn.setToolTip("이 실패를 고칠 입력 칸(지그·치수 또는 시편 설계 탭)으로 이동합니다.")
        self.generate_btn.setToolTip("시편·지그 편집을 저장하고 대상 시편마다 메쉬를 만들어 검사합니다(덱은 만들지 않습니다).")

        self.add_form_tab(CompressionJigEditor())
        self.add_flow_tabs()
        self.loads.hint.setText(LOAD_HINT)
        self.loads.mode_tips = MODE_TIPS
        self.loads.table.set_caps(LOAD_CAPS, grow=0)
        self.load_save_btn.setToolTip("바꾼 속도·질량·종료 시간·Time step만 케이스에 저장합니다(시험 레시피와 무관, 다시 확정 불필요).")
        self.set_diagram(CompressionJigDiagram())
        self.split.widget(0).setMinimumWidth(LEFT_WIDTH)
        self.start_flow()

    # ================================================================ 대상·새 방법·미리보기 모델
    def takes(self, package: Any) -> bool:
        return package_test_issue(package, self._test) is None

    def default_method(self, method_id: str) -> CompressionMethod:
        """처음 마찰·요소 크기, 압축 시편 전부 적용."""
        return self.svc.new_method(method_id, self.valid_targets(method_id, self._packages))

    def preview_summary(self, preview: Any) -> dict[str, Any]:
        return {"assembly": preview.assembly, "title": f"옆면 · {preview.package.package_id}"}

    def field_of(self, path: str) -> str:
        return _FIELD_OF.get(path, path)

    def package_warnings(self, package_id: str) -> list[str]:
        """방법 검사의 그 대상 경고에, 가져온 모델이면 시험용 가상 솔버가 같은 부피 원기둥으로 푼다는 한 줄(`IMPORTED_MOCK_NOTE`)."""
        out = super().package_warnings(package_id)
        if any(p.package_id == package_id and is_imported(p) for p in self._packages):
            out.append(IMPORTED_MOCK_NOTE)
        return out

    def library_dirty(self) -> bool:
        return self.method_editor.dirty                 # 하중 편집은 시험 레시피 값이 아니다

    def show_model(self, idx: int) -> None:
        """3D 범례를 이 시험의 말로(시편 · 평판)."""
        super().show_model(idx)
        if not (0 <= idx < len(self._shown)) or self._shown[idx].summary is None:
            return
        canvas = self.viewer.canvas
        canvas.legend = [(legend_name(text), color) for text, color in canvas.legend]
        canvas.update()

    def show_package(self, package_id: str | None) -> None:
        super().show_package(package_id)
        self.refresh_diagram()                          # 도식은 고른 시편의 치수로

    # ================================================================ 변수 도식
    def refresh_diagram(self) -> None:
        """도식은 오른쪽에 고른 시편(없으면 첫 시편, 시편이 없으면 처음 원기둥)의 치수와 지그 칸 값으로 그린다."""
        if self.diagram is None:
            return
        shown = self._shown_pkg or next((p.package_id for p in self._packages), "")
        spec = next((diagram_specimen(p) for p in self._packages if p.package_id == shown), None) or default_specimen()
        self.diagram.set_values({**{f.name: getattr(spec, f.name) for f in fields(spec)}, **self.method_editor.values()})


def legend_name(text: str) -> str:
    """3D 범례 이름: 평판은 이 시험의 말로, 시편 층은 "시편(재료)", 가져온 모델의 원본 재료 파트("keep:<MID>")는
    "시편(원본 재료 번호(MID) n)"."""
    if not text.startswith("층 "):
        return LEGEND.get(text, text)
    material = text[2:]
    return f"시편(원본 재료 번호(MID) {material[5:]})" if material.startswith("keep:") else f"시편({material})"


def diagram_specimen(package: Any) -> CompressionSpecimen | None:
    """도식에 그릴 시편: 압축 시편은 그대로, 가져온 상세 모델은 바닥 외곽(L × W)·높이의 직육면체(실제 모양은 3D 미리보기)."""
    if package.compression is not None:
        return package.compression
    if is_imported(package) and package.imported is not None:
        return CompressionSpecimen("box", height_mm=float(package.imported.height_mm), length_mm=float(package.length_mm),
                                   width_mm=float(package.width_mm))
    return None


__all__ = ["CHECK_LABELS", "DESCRIPTION", "EMPTY_TEXT", "FIXES", "IMPORTED_MOCK_NOTE", "LEFT_WIDTH", "LOAD_CAPS", "LOAD_HINT",
           "MODE_TIPS", "CompressionPanel", "diagram_specimen", "legend_name"]
