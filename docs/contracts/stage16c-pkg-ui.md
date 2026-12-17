# 단계 16 PR C — PKG 탭 다단 블록 화면 계약

배경: PR A(굽힘)·PR B(CHIT)로 블록 PKG가 도메인·덱·Mock까지 들어갔다. 이 PR은 2. 모델 → PKG 탭에서 블록을 만들고 고치는 화면과, 시험 패널의 블록 표시·검사 라벨·경고를 넣는다.
목업: 프로젝트 공유 폴더 `shots/multi-block/30a`(PKG 탭)·`30b`(범위 초과)·`30c`(시험 안착)·`30d`(쌓는 방식). 결정: 나란히 놓기 허용(SiP), dx·dy = PKG 속성(놓이는 블록 중심 기준), 블록 1 = PKG 외곽, 블록 1~4·블록당 층 1~10, 층 이름 PKG 전체 유일, 범위 밖 = 빨간 칸 + 저장 비활성.
UI 원칙: 유연성보다 사용성, 필수 요소만, 읽기 쉬운 배치. 문구는 한국어.
경로는 `src/ap_pkg_matfit/` 기준, 줄 번호는 main 83946ad 기준이며 참고용이다. 이 브랜치는 PR B(`feat/pkg-blocks-chit`) 위에 쌓는다.

## 0. 불변 규칙
- 복합재 수 = 1이면 왼쪽 폼·동작은 지금 그대로다. 왼쪽에 새로 보이는 것은 "복합재(블록) 수" 스핀 한 줄뿐이고, 오른쪽 미리보기·배치 검사 카드는 블록 모드와 같게 보인다(§4). 기존 UI 테스트는 고치지 않고 통과해야 한다(1블록 미리보기를 숨긴다고 본 이 계약의 시험 1·9만 예외).
- 1블록 저장은 `PackageSpec(id, L, W, layers)`, Layer.block = 0이다. project.json에 "blocks"·"block" 키가 생기지 않고 바이트도 같다.
- 편집 표를 새로 만들면 `setEditTriggers`를 반드시 연다(theme.Table 기본은 읽기 전용, PR 58 교훈). 빨간 칸은 표 항목 배경으로만 칠한다(스핀 QSS는 화살표를 깨므로 금지).

## 1. 파일
- `ui/pages/model_editors.py` PackageEditor: 블록 수·블록 표·블록별 층 표·실시간 검사. 기존 API(`table`, `layers_spin`, `length/width_spin`, `set_layer_count`, `set_cell`, `set_mode`, `move_layer`, `layers`, `package`, `load`)는 그대로 둔다. 새로: `blocks_spin`, `block_table`, `select_block(k)`, `set_block_count(n)`, `set_block_cell(k, key, text)`, `issues`, 신호 `edited`·`issues_changed`.
- `ui/pkg_preview.py`(새): 순수 함수 `block_rects(pkg)`(domain `block_centers`·`block_z_ranges` 사용), `chip_states(pkg, issues)`, `box_faces(rects, z_scale)`; 그리기 `draw_plan_section(fig, pkg, sel, issues)`; 위젯 `PkgPreview`(미리보기 카드 + 배치 검사 카드).
- `ui/pages/model_page.py`: PKG 페이지를 QSplitter(왼쪽 편집, 오른쪽 PkgPreview — 파라미터 적층이면 블록 수 1~4 모두 보임, 상세 .k 가져오기 화면은 숨김). `edited` → 미저장 표시, `issues_changed` → [PKG 저장] 활성·메시지. 형상 같음 비교에 blocks·Layer.block을 더한다. issues가 있으면 단계 표시 "입력 오류". 저장은 `update_package(pkg, allow_drop_blocks=True)`.
- `application/project_service.py`: 블록 지우기 가드를 키워드 `allow_drop_blocks=False`로 바꾼다(기본은 지금처럼 거절, 편집기만 True). 새 PKG ID는 21자 이하(조합 ID 규칙, 단계 17)로 막는다 — 기존 PKG는 그대로 허용.
- `application/pipeline.py`: model_summary.json에 `"blocks"`를 **블록이 있을 때만** 넣는다(예전 요약 바이트 불변).
- `ui/pages/jig_panel.py`(굽힘): CHECK_LABELS·FIXES에 새 검사 2개, `draw_section`에 블록 경로(요약에 blocks가 있을 때만), 미리보기 제출 뒤 컴파일 경고 표시.
- `ui/chit_model.py` CHECK_LABELS에 2개, `ui/pages/chit_panel.py` 생성 뒤 `chit_warnings`(PR B) 표시.
- `ui/pages/test_panel.py`: 메쉬 검사 카드에 `warn_label`·`show_warnings(msgs)`(빈 목록이면 숨김). 실패 색은 theme로 옮긴다.
- `tools/capture_screenshots.py`: 블록 장면(1280×720).

## 2. 위젯
- **복합재 수**: 폼의 '패키지' 아래 `blocks_spin`(1~4) "복합재(블록) 수 (1~4)". 1이면 왼쪽은 지금 폼(길이·폭·층 수·층 표), 오른쪽은 미리보기(§4). 2 이상이면 길이·폭·층 수 폼 행을 숨기고 블록 표·블록 층 표를 보인다. 오른쪽 미리보기는 블록 수와 상관없이 같은 자리에 늘 보인다(1↔2 전환 때 숨지 않고 나눔 비율 그대로). 목업의 보라색 번호·"새로" 배지는 넣지 않는다.
- **블록 표** 열: 블록 | 이름 | 길이 L | 폭 W | 층 수 | 놓이는 곳 | dx | dy | 허용 범위. 안내 문구에 "블록 사이 TIED".
  - 이름·L·W·dx·dy는 타이핑 항목이다(숫자가 아니면 NaN → 빨간 칸). 스핀으로 막지 않는다(30b의 빨간 칸을 보여야 하고, 부모를 줄일 때 자식 dx가 몰래 잘리면 안 됨).
  - 허용 범위 칸 = `±(Lp−L)/2 · ±(Wp−W)/2`, 놓이는 곳·크기가 바뀔 때마다 다시 계산(툴팁 "−5.0 ~ 5.0 mm").
  - 층 수 칸 = QSpinBox 셀(1~10). 바꾸면 그 블록이 선택되고 층이 늘거나 준다.
  - 놓이는 곳 칸 = QComboBox 셀, 항목 "블록 j 윗면"(j < k), 기본 = 바로 앞 블록.
  - 행 0(블록 1): 놓이는 곳 "바닥(기준)", dx·dy "0" 편집 불가·흐림. L·W = PKG 외곽(숨긴 length/width_spin과 동기화).
- **층 표**: 표 하나를 선택 블록으로 거른다(제목 "블록 2 · top 의 층"). 내부 상태 `_block_layers: list[list[Layer]]`. 선택 전환 때 지금 표를 상태에 저장하고 새 블록 층을 채운다(blockSignals로 미저장 표시 안 남김).
  - ▲/▼는 선택 블록 안에서만 옮긴다. 툴팁 "층 1 = 놓이는 블록 윗면(블록 1은 PCB)에 닿는 층".
  - Layer.block은 사용자가 넣지 않는다. `layers()`가 블록 순서로 평탄화하며 붙인다. 새 층 이름 `b{k+1}_layer{n}`(PKG 전체 유일까지 n 증가), 두께·재료·모델은 그 블록 마지막 층에서 복사. 행의 원래 Layer를 UserRole에 두어 bonded_to_below를 보존한다.
- **블록 수를 늘릴 때**: 이름 `block{k+1}`, 놓이는 곳 k−1, L·W = 놓이는 블록의 1/2, dx = dy = 0, 층 1개, 그 블록 선택.
- **블록 수를 줄일 때**: 뒤 블록부터 확인창 없이 지운다. 저장 전에 다시 늘리면 지운 값을 되살린다(세션 동안 보관). 1로 줄이면 블록 1의 층만 남는다.
- 재료 물성 표는 바꾸지 않는다(모든 블록 층의 재료 키를 이미 모음).

## 3. 실시간 검사(블록 모드)
- 편집마다 QTimer(0)로 모아 `validate_package(pkg)`와 `material_modes(pkg)`를 돌려 `issues`를 바꾸고 `issues_changed`를 낸다.
- 검사 경로 → 칠할 칸: `blocks[i].name` → (i, 이름); `blocks`(이름 중복) → 같은 이름 칸 모두; `blocks[i].length_mm/width_mm` → (i, L/W); `length_mm/width_mm` → (0, L/W); `blocks[i].offset_x_mm/offset_y_mm` → (i, dx/dy) + 허용 범위 칸 빨간 글 "|dx| ≤ 5.0 초과"; 필드 없는 `blocks[j]`(j ≥ 1) → 같은 놓이는 곳의 앞 형제가 있으면 겹침(dx·dy 칠하고 허용 범위 "겹침"), 없으면 (j, 층 수); `layers[i].…` → 평탄 인덱스를 (블록, 행)으로 바꿔 선택 블록이면 그 칸, 아니면 블록 표 (k, 층 수); `layers`(층 이름 중복) → 중복 이름 칸. 메시지 글자로 구분하지 않는다.
- 빨간 칸 = 배경 FAIL_BG, 글 FAIL_FG, 툴팁 = 검사 문구. 콤보는 툴팁과 칩으로만 알린다.
- 저장: issues가 있으면 [PKG 저장]을 끄고 메시지(danger)에 첫 문구 + " 외 N건". `save_package()`도 issues가 있으면 False. 1블록 모드는 지금처럼(버튼 늘 켜짐, 저장 때 오류 표시).

## 4. 미리보기(파라미터 적층 모든 모드: 블록 수 1~4)
- 카드 제목 "PKG 미리보기 · <pkg> · 저장됨 / 저장 안 됨 / 오류 — 저장 불가".
- 1블록: 블록 1개(외곽 = PKG, 그림 이름 "PKG 외곽")로 같은 평면·단면·3D를 그리고 폼의 길이·폭·층 편집을 따라 다시 그린다. 범례에 TIED 없음, 안내 글만 1블록 문구. 배치 검사 카드도 같은 자리: 블록 사이 검사 "블록 엣지 ⊂ 놓이는 블록 윗면"·"블록 크기 ≤ 놓이는 블록"·"같은 윗면 겹침 없음"은 "· 해당 없음" 회색 배지(통과), "층 이름 유일"·"같은 재료 키 = 같은 재료 모델"은 실제 검사. 칩·제목용 검사는 `PackageEditor.preview_issues()`(같은 검사) — 1블록 `issues`·빨간 칸·[PKG 저장]은 §3대로 그대로.
- '평면·단면' 탭: 평면 = 블록 사각형(이름·L×W), 선택 블록 강조, 허용 중심 범위 점선, 부모 중심 → 블록 중심 dx·dy 화살표, 넘침·형제 겹침 빨간 빗금, 블록 클릭 = 선택. 단면 A–A(y = 선택 블록 중심) = 그 y를 지나는 블록의 층 사각형(재료 키 순서 색), TIED 빨간 점선, "두께 과장" 표기.
- '3D' 탭: 층마다 상자를 기존 메쉬 뷰어 면 그리기로 그린다. z 과장(높이 ≈ max(L, W)의 15%, "두께 ×k 과장"), 탭이 보일 때만 다시 그림.
- '배치 검사' 카드(배지 칩 2열): "블록 k 엣지 ⊂ 블록 p 윗면", "블록 크기 ≤ 놓이는 블록", "같은 윗면 겹침 없음"(형제가 있을 때만), "층 이름 유일", "같은 재료 키 = 같은 재료 모델".
- 다시 그리기는 150 ms 단발 타이머로 모은다. NaN 블록은 건너뛰고 빨간 글로 알린다.

## 5. 시험 패널
- 굽힘 단면 `draw_section`: 요약에 blocks가 있을 때만 블록 경로(블록별 층 사각형, 격자선, TIED 빨간 점선, t = 총 높이, 간극 글 "가압선 아래 최고 윗면 기준"). 없으면 지금 코드 그대로.
- 검사 라벨(굽힘·CHIT): `tied_interface` "블록 TIED 면", `min_inplane_size` "면내 최소 요소 폭".
- 굽힘 FIXES: `tied_interface` → PKG 탭 "블록 사이 TIED 면이 맞지 않습니다 — PKG 탭 블록 크기·dx·dy 확인"; `min_inplane_size` → 조건 "블록 엣지와 지그 선이 가까워 얇은 요소 — PKG dx·dy 또는 스팬 이동 조정".
- 컴파일 경고: 굽힘은 미리보기 제출 뒤 path에 "package.blocks"가 든 경고(보 이론 근사, 가압선 모서리)를, CHIT는 생성 뒤 `chit_warnings`를 `show_warnings`로 보인다. 새 미리보기 제출 때 지운다.

## 6. 하위 호환
- 읽기: blocks가 있으면 블록 모드(n = len)로 연다. blocks가 1개뿐인 PKG는 1블록으로 읽고 저장 때 blocks 키를 뺀다(그때 미저장으로 표시).
- 기존 프로젝트·템플릿은 그대로 열리고, 1블록 저장 바이트가 같다.

## 7. 필수 테스트(`tests/ui/test_pkg_blocks_ui.py`, QT_QPA_PLATFORM=offscreen)
1. 1블록: 블록 표·층 제목 숨김, 오른쪽 미리보기·배치 검사 카드 보임(길이·폭·두께 키 입력을 따라 다시 그림, 블록 사이 검사 "해당 없음"), 1↔2 전환에 미리보기가 숨지 않음, 저장 뒤 project.json 바이트 불변.
2. 블록 수 1→2→3: 행 수·기본값, 층 표 전환, `layers()`의 block 인덱스, 재료 표 행 = 모든 블록 재료 키 합집합.
3. 실제 키 입력(QTest.keyClick → keyClicks → Return): dx "6.5" → 빨간 칸·허용 범위 글·저장 비활성·문구, "3" → 모두 풀림. 이름·두께 칸도 키 입력.
4. 부모 L을 줄이면 자식 dx가 범위 밖으로 빨개진다(dx는 그대로).
5. 나란히 놓기: 겹치면 빨간 칸·칩, 변만 맞닿으면 통과.
6. 블록 사이 층 이름 중복, 같은 재료 키에 다른 모델.
7. ▲/▼는 블록 안에서만.
8. 저장 → 다시 읽기 값 같음, 단계 ① 완료 → dx 편집 → 다시 → 저장 → 재확정 안내.
9. 2→1 저장(blocks 없음, 블록 1 층만). 줄였다 다시 늘리면 복원.
10. `draw_section` 합성 블록 요약 패치 수, CHECK_LABELS·FIXES 키.
11. Mock 블록 프로젝트 굽힘 [미리보기]: "블록 TIED 면" 행과 경고 줄. CHIT 블록 생성: 검사 라벨·경고.
12. 1280×720 최소 크기. 단위 테스트 `block_rects`·`chip_states`.
- 캡처(1280×720, 프로젝트 공유 폴더 `shots/multi-block/`에 31a~31h): 블록 탭(30a 대응), dx 범위 밖(30b), 3D 탭, 나란히 3블록, 굽힘 블록 단면+검사, CHIT 블록, 1블록(왼쪽 폼이 지금과 같은지), 1블록 미리보기(31h).

## 8. 가정(사용자 확인 전)
- ~~1블록 PKG에는 미리보기를 보이지 않는다(지금 화면 그대로).~~ → 사용자 확인으로 바뀜: 1블록도 미리보기를 보인다(§4).
- 블록 수를 줄일 때 확인창 없이 지우고, 저장 전 다시 늘리면 되살린다.

## 변경 이력
- 2026-12-15: 사용자 요청("pkg 파라미터 적층에서 복합재수가 1개일때의 모델에 대한 미리보기는 없네?? 2단부터 생김. 일관성잇게 미리보기 잇어야겟어")으로 1블록에도 같은 미리보기·배치 검사 카드를 보인다(§0·§1·§2·§4·§7-1·§8).
