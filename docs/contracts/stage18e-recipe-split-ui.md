# 단계 18 E — 시험 레시피(방법)·PKG 분리 화면 계약 (E0·E1·E2·E3)

배경: D1(조합 백엔드, `stage18-recipe-combos.md` §0–§3)과 D2(마찰, 같은 문서 §5)가 들어갔다. PR 83이 케이스 생성을 2단계 '케이스별 하중' 탭(`ui/pages/case_loads.py`)으로 옮겼다.
이 계약은 화면을 방법·조합 기준으로 바꾼다. D3(v1→v2 변환·옛 API 삭제)와 **같은 배포**로 낸다. E는 D3가 지울 옛 API를 쓰지 않는다.
사용자 결정: 시험 레시피 = 시험법, PKG = 시료 설계, 확정 = 조합 검사 기록, 4단계는 케이스로 조합 참조. 사용성 우선·필수 버튼만·한국어·1280×720.
경로는 `src/ap_pkg_matfit/` 기준, 줄 번호는 main eaad06a(+D2) 기준이며 참고용이다.

## 0. 원칙
- 화면은 두 입구만 부른다: 조합 조회·확정·케이스 = `App.recipe_links`(RecipeLinkService), 방법 만들기·고치기·지우기·미리보기 = `recipe_links.service(kind)`.
- 편집 표는 `setEditTriggers`를 연다. UI 테스트는 실제 키 입력(QTest.keyClick → keyClicks → Return/Space/화살표)으로 한다.
- 가드 테스트 `tests/unit/test_ui_no_legacy_api.py`: ui/** 소스에 `new_draft`, `save_draft`, `derive_for_package`, `link_confirmed`, `link_targets`, `confirmed_rows`, `recipes.confirm(`, `recipes.draft(`, `recipe_confirm`이 없어야 한다.
- 결정(12-15, 권장안 채택): **E0 PKG 고르기·복사를 넣는다**(지금 PKG 탭은 첫 적층 PKG만 고침 → N:M을 화면에서 못 만듦). **굽힘 [미리보기]는 메쉬·검사만** 하고 해석 덱은 만들지 않는다(덱은 실행 때, CHIT는 확정본에 model.k).

## 1. E0 — PKG 고르기·복사(model_page.py)
- PKG 탭 위 줄: [PKG ▾](프로젝트 PKG 전부) [새 ID 칸] [PKG 복사]. 고르면 편집기가 그 PKG를 연다(미저장이면 먼저 저장/버림 확인).
- [PKG 복사]: 지금 PKG를 새 ID로 복사해 저장(ID 21자 이하·정규식, 겹치면 거절). 삭제는 다음 PR.
- PKG가 하나도 없으면 이 단추가 **[새로 만들기]**다: 두 층 PKG(`NEW_PACKAGE` = 템플릿 치수)를 만들어 바로 저장하고 편집기에 연다(테이프 시편의 [새로 만들기]와 같음). ID를 비우면 `pkg_a`, 이미 쓰면 `pkg_a_2` …. 만들기 전에는 처음 치수를 보이되 칸·재료 표·[PKG 저장]을 끈다.
- 빈 ID는 저장할 수 없다(`check_package_slot`: 화면·가져오기·에이전트 도구 공통). 예전에 ID ""로 저장된 프로젝트는 그대로 열리고 콤보에 "(ID 없음)"으로 보인다. '새 PKG ID' 칸에 ID를 넣고 [PKG 저장]하면 그 PKG를 대신하고 시편 연결도 옮긴다(`update_package(names_blank=True)`).
- 시험 탭의 적용 PKG·조합 현황이 새 PKG를 바로 보인다.

## 2. 시험 탭(공통 틀 test_panel.py, 굽힘·CHIT)
- **하위 탭 순서**: 시험기(CHIT만) → 위치 조건 → 지그·치수 → 케이스별 하중 → **적용 PKG** → **조합 현황**. "확정 목록" 탭은 없앤다.
- **시험 레시피 줄**: [방법 ▾ "bend_std · 확정 2/3"] [새 ID] [새로 만들기] [복사] [삭제].
  - ID 검사·툴팁 = `recipe_combos.check_method_id`(40자, `--`·앞뒤 `-` 금지).
  - 새로 만들기 — 굽힘: `BendMethod(m, 탭 첫 시험, kind.default_jig, (), 기본 메쉬, (front,), applies_to = 조합 ID 규칙을 통과하는 적층 PKG 전부)`. CHIT: `new_method(m, 시험기 탭의 시험기, 하중 조건, 방향, 모든 PKG)`.
  - 복사: CHIT `copy_method`(`<m>_tN`), 굽힘 `replace(method_id=…)` 후 저장. 삭제: `delete_method`(확인창, 거절 사유 그대로 표시).
- **저장 규칙**: 위치 조건 표·적용 PKG 체크는 바꾸면 바로 저장. 지그·치수·마찰·CHIT 폼은 [미리보기]·[시험 레시피 확정]·방법 전환·다시 읽기 때 저장(그 전엔 배지 "미저장"). 저장은 새 `RecipeLinkService.save_method(kind, m)`(B1 = save_method + 적용 PKG마다 sync_cases)로만 한다.
- **위치 조건 — 굽힘**(bend_conditions.py를 방법 조건 표로): 열 = 키(자동 front/rear/front_2, 만든 뒤 고정) | 전면/후면 | 굽힘선 | 스팬 이동 | 케이스 수(툴팁 ID). 4점은 굽힘선·스팬 칸 끔. [조건 추가] = 고른 행 복사, [조건 삭제] = 쓰는 케이스가 있으면 거절(B6). 피팅 기준(역할)은 3단계로 옮긴다.
- **위치 조건 — CHIT**(조건 1개 = 방법 1개): 지금 칸(하중·방향·타점·[타점 적용]) 유지. [조건 추가] = `copy_method` 후 타점 적용·저장. 삭제는 위 줄 [삭제].
- **지그·치수 — 굽힘**: 새 `BendMethodEditor`(model_editors.py) — 시험 콤보(3점/4점, 그 방법 케이스가 없을 때만 켬), 지그 칸(jig_groups 재사용), 받침/압자 재질, **마찰 FrictionBox → `BendMethod.friction_*`**, mesh_id 읽기 전용. D2의 케이스 단위 마찰 경로(JigEditor 마찰 묶음, `set_friction`·`follow_case_friction`)는 화면에서 지운다(백엔드 함수는 recipe_link 없는 시험용으로 남김). JigEditor는 recipe_link 없는 시험의 케이스 단위 편집으로만 남는다. 조건에 v1에서 옮긴 별도 지그·마찰 값이 있으면 경고 줄.
- **지그·치수 — CHIT**: chit.contacts 마찰 포함 지금 칸이 곧 방법 값. 패키지 콤보는 지운다. 시험기 설정 갱신 규칙(current_draft)을 `current_method`로 옮긴다.
- **적용 PKG 탭**(새 `ui/pages/combo_tabs.py` AppliesTable): 행 = 프로젝트 PKG. 열 = ☑ | PKG | 구성(적층 n층 / 블록 n / 가져온 모델) | 미리보기·검사(이번 세션: 통과 n/n · 실패 첫 항목 · 변경됨) | 조합 상태(확정 h8 / 재확정 필요 / 미확정, 툴팁 = reason) | 케이스 수. ☑ = `set_applies_to`(거절되면 되돌리고 사유). `method_issues`의 `applies_to.<p>` 오류는 그 행에 빨간 글. 행을 고르면 오른쪽 3D·메쉬 검사·모델 콤보(굽힘은 조건별)가 그 조합을 보인다.
- **조합 현황 탭**(ComboMatrix): 행 PKG × 열 이 탭의 방법(`combo_table(kind)`). 칸 = 확정(녹) / 재확정 필요(주황) / 미확정(회) / —(적용 안 함). 툴팁 = 사유·해시 8자리·케이스, 고른 칸 사유는 표 아래 한 줄. 편집 없음 + 여러 칸 선택. Enter·더블클릭 = 그 방법 선택 + 적용 PKG 탭의 그 행. [선택 조합 확정], [모두 확정](적용 칸 중 확정 아닌 것) → 방법별 `confirm_combos`.
- **단계 표시줄**(recipe_steps.py): "① 시험 조건 ② 적용 PKG 검사 ③ 조합 확정". ① 저장됨/미저장/입력 오류 n(method_issues), ② "통과 a/n · 실패 b"(PKG 탭 미저장이면 REDO "PKG 미저장"), ③ "확정 k/n (pkg_b 재확정, pkg_c 미확정)". 배지: 확정됨 k/n / 재확정 필요 / 미확정 / 미저장 / 시험 레시피 없음. 안내 띠 = 재확정 필요 조합의 사유.
- **[미리보기]**: PKG 탭 저장 → 폼 저장 → 적용 PKG를 하나씩. 작업은 공통 `run_task`(chit_panel `_run` 틀을 올림)로, 작업 중 버튼 끔.
  - 굽힘: 조건마다 `preview_combo(m, p, keys=[k])`(B5). MESH_INVALID면 그 조건 실패 행·이슈 목록(3D 없음). 굽힘 model_only 실행·RecipePicker·RunPanel은 지운다. 단면 그림은 `ui/combo_model.built_summary(BuiltModel)`(pipeline 요약과 같은 키), 3D 배열은 run_service.model_preview와 같은 계산.
  - CHIT: `generate_combo` + diagnose.
- **[시험 레시피 확정]**: 이 방법 적용 PKG 중 확정 아닌 것에 `confirm_combos(kind, m, pkgs)`. 미리보기 없이 눌러도 된다(백엔드가 검사). PKG별 성공/실패 사유/연결 케이스 한 줄씩, `recipe_confirmed(조합, 해시)` 신호. 모두 확정이면 버튼 끔.
- **케이스별 하중**(case_loads.py): 열 = 케이스 | 조건 | PKG | 속도 | 질량 | 종료 시간 | Time step. 조건 칸 = 이 탭 모든 방법의 `m:key`(CHIT `m`) 콤보, PKG 칸 = 그 방법 applies_to 콤보, 바꾸면 바로 `assign_case`(B2). 추가 줄: [새 ID] [조건 ▾(기본 지금 방법 첫 조건)] [PKG ▾] [하중 추가] [하중 삭제]. [하중 추가] = 고른 행이 있으면 그 하중 복사(replace, 데이터 비움) + 조건·PKG 적용, 없으면 `case_for_condition(kind, cond, id, specimen_for(p))` → add_case, 그다음 `autolink_new_case`(B3): 확정된 조합이면 바로 연결, 아니면 "조합 m--p 미확정 — [시험 레시피 확정]" 안내.

## 3. 3·4단계(E3)
- 3단계(test_data_page.py): "레시피" 열 = `case_status(c, stale)`("✓ m--p@h8 / ⚠ 재확정 필요 m--p / 미확정 m--p / 미연결"). 역할 열 = 피팅/검증 콤보. ChitLinkTable 카드와 chit_panel의 연결 표 코드는 지운다(연결은 조건·PKG로 자동). 고른 케이스가 미확정·재확정 필요면 [2단계에서 확정] → 2. 모델 그 탭의 조합 현황 그 칸으로.
- 4단계: stage_pick 상태 = case_status, 행 글에 PKG. 고르기 창 위 [PKG ▾](기본 계획 PKG, "모든 PKG") 거름. 다른 PKG인데 골라 둔 케이스는 "⚠ 다른 PKG". sync_package는 그대로.

## 4. 백엔드 보탬(E 소유, 최소)
- B1 `RecipeLinkService.save_method(kind, m) -> tuple[str, ...]` = save_method + 적용 PKG마다 sync_cases(반환 = 갱신 케이스).
- B2 `assign_case(case_id, condition_id, package_id) -> str`: 시편 PKG와 조건 사본(굽힘 case_from_condition 칸, CHIT 방향)을 쓰고, 조합이 바뀌면 연결을 풀고, 확정된 조합이면 연결.
- B3 `autolink_new_case`에 condition_id 경로(확정이면 확정본 읽어 autolink_combo).
- B4 `ProjectService.specimen_for(p) -> str`: 없으면 `spec_<p>` 생성.
- B5 `preview_combo(m, p, keys=None)`.
- B6 굽힘 `save_method`가 케이스가 쓰는 조건 키를 지우면 INVALID_INPUT(케이스 목록).
- 컴파일러·해시·확정 경로·domain은 그대로.

## 5. 파일
- 새: `ui/pages/combo_tabs.py`(AppliesTable·ComboMatrix), `ui/combo_model.py`(Qt 없음: 단계·배지 계산, 미리보기 "변경됨" = 방법 해시 + PKG 형상 해시, built_summary, 3D 배열), `tests/fixtures/combo_project.py`(방법만으로 만든 bending_3point + PKG 2 + 대역 시험기, 옛 API 안 씀).
- 고침: test_panel.py, recipe_steps.py, jig_panel.py(recipe_link 있으면 방법 모드), bend_conditions.py, model_editors.py(BendMethodEditor, JigEditor 마찰 제거), chit_panel.py, chit_model.py, case_loads.py, test_data_page.py, stage_pick.py, stage_page.py, main_window.py, model_page.py(E0, show_combo), recipe_links.py·project_service.py·bend_recipes.py(B1–B6), tools/capture_screenshots.py, test-kind.md.
- 삭제: `ui/pages/recipe_confirm.py`.
- 그대로: domain/**, recipe_compiler.py, recipe_combos.py, rig_recipes.py 확정 경로, pipeline·run_service·solvers.
- D3 소유(손대지 않음): project_service schema 2·MIGRATION_REQUIRED, migrate_v1.py, 옛 API 삭제, project_templates, cli, `ui/__main__` v1 변환 창.

## 6. 나누기(같은 브랜치에 순서대로 커밋)
- **E0+E1**: PKG 고르기·복사, 공통(combo_tabs·combo_model·test_panel·recipe_steps·case_loads + B1–B6) + 굽힘.
- **E2**: CHIT(+ ChitLinkTable 제거).
- **E3**: 3·4단계, main_window, 끝까지 Mock 흐름, 캡처, recipe_confirm.py 삭제, 가드 테스트.

## 7. 테스트·캡처
- UI(offscreen, 실제 키): 방법 새로/복사/케이스 있을 때 삭제 거절; 조건 표 콤보 Down·스팬 입력 Enter → method.json 변경·연결 케이스 ⚠; 지그·마찰 입력(DC 활성 규칙) → 그 방법 열만 재확정 필요; 적용 PKG Space 체크·케이스 있는 PKG 빼기 거절·되돌림; 미리보기 통과·실패 행; 확정 → 행렬 확정·③ k/n, PKG 두께 저장 → 그 행만 재확정 필요; 행렬 화살표+Enter, [선택 조합 확정]; 하중 표 조건·PKG 콤보 키 입력, [하중 추가] → condition_id·시편 PKG·자동 연결; 3단계 상태 글·역할 콤보·[2단계에서 확정]; 4단계 PKG 거름; E0 PKG 고르기·복사.
- 끝까지(Mock, `tests/integration/test_recipe_split_flow.py`): PKG 2 × 굽힘 방법(front·rear) + CHIT 방법 → [모두 확정] → 하중 탭 pkg_b 케이스 3개 → 합성 데이터 → 4단계 pkg_b 케이스 → 계획 PKG 자동 맞춤 → recipe 실행 worker → succeeded, 플랜 스냅샷 `bend_std--pkg_b`·`chit_rear--pkg_b`. PKG 수정 → 컴파일 막힘 → [모두 확정] → 다시 실행.
- 가드 테스트(§0).
- 캡처(1280×720, 가로 스크롤 없음 단정) → 프로젝트 공유 폴더 `shots/recipe-split/33a…33i`: 위치 조건(방법), 지그·치수+마찰, 적용 PKG(통과 2·실패 1 + 3D), 조합 현황(사유 줄), CHIT 적용 PKG, 케이스별 하중(조건·PKG), 3단계 상태+[2단계에서 확정], 4단계 PKG 거름, E0 PKG 고르기·복사.
- 전체 스위트(unit·integration·ui 따로): main에서도 실패하는 기존 7건 외 0. 골든·parity fixture 무수정.

## 8. 위험
1. 방법 수정과 케이스·실행 어긋남: 굽힘은 B1로 막힘. CHIT는 재확정 전까지 연결 케이스가 옛 확정본으로 실행(지금과 같음), 행렬에 재확정 필요 표시.
2. E와 D3 사이 옛 API 혼재: 가드 테스트 + 같은 배포.
3. 굽힘 미리보기가 화면 안 계산: UI 스레드 밖에서, 작업 중 버튼 끔.
4. 방법 mesh_id ≠ 계획 mesh → 컴파일 오류(기본 둘 다 aligned_hexa_v1).
5. 1280 폭에서 하중 표 7열·큰 행렬 스크롤.
6. recipe_links.py·project_service.py에서 D3와 충돌 → E 먼저, D3가 그 위.

## 9. 구현 메모(E0+E1)
- 굽힘 방법 화면은 jig_panel.py 모드 대신 새 `ui/pages/method_panel.py`(`MethodTestPanel`)로 나눴다. `PANEL_FACTORIES["jig"] = jig_test_panel`: 연결 서비스에 조합 API(`preview_combo`·`combo_status`)가 있으면 방법 화면, 없으면 예전 `JigTestPanel`(시험용 인장 등, recipe_confirm.py는 E3까지 이것과 CHIT이 쓴다).
  (단계 27 T2-2) 방법 고르기·저장·미리보기·확정 흐름은 `ui/pages/method_flow.py`(`MethodFlow` 믹스인)로 옮겨 테이프 정적 화면과 함께 쓴다. `method_panel.py`에는 위치 조건·굽힘 지그·단면·블록 PKG 안내만 남는다. 물려받는 순서와 시험마다 채울 것은 그 모듈 설명에 있다.
- 굽힘 탭이 함께 가진 recipe_link 없는 시험(소형 충격 compact)은 지그·치수 탭 아래 "예전 시험(케이스 단위 지그)" 묶음(JigEditor)으로 남는다(그런 케이스가 있을 때만 보임).
- 위치 조건 표 저장은 저장본에 조건만 바꿔 쓴다(지그 폼 미저장 편집은 그대로, 배지 "미저장" 유지). 저장 뒤 적용 PKG에 맞지 않는 형상 오류(`applies_to.<p>.conditions.<k>.geometry`)는 조건 표 메시지에 첫 사유를 바로 보인다.
- ② "통과 a/n"은 이번 세션 미리보기 통과 + 이미 확정된 조합(확정 때 백엔드가 검사함)을 센다.
- 미리보기 실패 칸: MESH_INVALID는 실패 검사 항목, 그 밖의 입력 오류(지지 스팬 등)는 첫 issue 사유. 오른쪽 경고 = 그 PKG의 method_issues 경고 + 블록 PKG(2개 이상) 보 이론 근사 경고.
- 새 방법 ID 기본값 `<연결 종류>_std`(있으면 `_2`…), 굽힘 복사 기본 `<m>_2`…(`_tN`은 CHIT `copy_method`).
- [PKG 복사]는 적층 PKG만, PKG 탭에 미저장 편집이 있으면 거절(복사는 저장본 기준). 가져온 모델 PKG는 고르기만 된다.
- 하중 표 머리글은 두 줄(예: "속도\n[mm/s]")이고 케이스·조건·PKG 열에 폭 상한(`FitTable`)을 둬 1280×720에서 가로 스크롤이 없다(§8-5). 긴 값은 콤보 목록·툴팁으로 본다.
- 굽힘 피팅 기준(역할) 칸은 조건 표에서 빠졌고 3단계 역할 콤보는 E3.
- 예전 굽힘 레시피(초안·확정 목록) UI 테스트는 지우고 `tests/ui/test_recipe_split_ui.py`로 옮겼다.

### E2(CHIT)
- `ChitLinkTable`(3단계 CHIT 연결 표)은 3단계가 아직 chit_panel.py에서 가져다 써서 E3(3단계 카드)까지 남긴다. CHIT 탭은 더 쓰지 않는다.
- CHIT 탭은 방법(시험 레시피)만 보인다. 예전 CHIT 레시피(초안·확정)는 D3 변환 전까지 목록에 없고, 거기 연결된 케이스는 하중 표에 남는다(질량 경고는 연결 확정본 팁 기준).
- [새로 만들기] ID 기본값은 하중 조건·방향(`comp_rear`, `bend_front`, 있으면 `_2`…). 위치 조건 탭의 하중 조건·방향 칸은 새 방법의 선택이라 지금 방법에는 저장 값으로 되돌려 저장한다(다른 칸 편집은 먼저 저장).
- [조건 추가]는 폼을 먼저 저장한 뒤 `copy_method`(새 ID 칸, 비우면 `<m>_tN`) → 타점 적용 → 저장. CHIT에는 [조건 삭제]가 없다(조건 = 방법, [삭제]).
- 적용 PKG 미리보기 칸은 조합당 모델 1개라 "통과 1/1"·"실패 · <m>: 첫 사유"(검사 실패 항목 또는 입력 오류). 실패 조합은 3D를 비우고 제목 "<m>--<p> · 미리보기 실패".
- [PKG 저장]의 "다시 확정" 안내는 방법 조합(재확정 필요가 된 `m--p`)만 센다. 예전 CHIT 레시피 형상 비교 안내는 없앴다.

### E3(3·4단계·흐름·캡처)
- **recipe_confirm.py는 남긴다**(계약 §5 삭제의 예외): 조합 API 없는 지그 시험(인장 등, `JigTestPanel`)이 아직 확정 목록·`link_targets`·`confirmed_rows`를 쓴다. 가드 테스트는 `pages/recipe_confirm.py`·`pages/jig_panel.py`만 빼고, D3가 옛 API와 함께 지운다. `ChitLinkTable`·`link_key`, `chit_model.chit_cases`·`unlinked_chit_cases`는 지웠다.
- 3단계 역할 열은 칸 위젯이 아니라 표 대리자 콤보(F2·더블클릭·Enter로 열기, 피팅/검증, 바꾸면 바로 저장). 레시피 열 = `case_status(c, stale)`(⚠·미확정은 주황 글). 표 아래 상태 줄(고른 케이스의 전체 상태)과 [2단계에서 확정](미확정·재확정 필요일 때만) → `main_window.show_combo` → `model_page.show_combo`(그 시험 탭, 숨은 탭이면 보이게, 조합 현황 그 칸 + 초점). 오른쪽 탭(데이터 등록·산포 분석)의 최소 폭은 보이는 탭 기준(숨은 산포 패널이 왼쪽 표를 좁히지 않게).
- 4단계 고르기 창: 행 글 두 줄("케이스 · PKG · 역할 · 데이터" / "레시피 <case_status>"), 목록은 폭에서 줄바꿈(가로 스크롤 없음). [PKG ▾] 거름은 PKG를 바꿀 때만 숨기고(체크를 풀어도 행이 바로 사라지지 않음), "⚠ 다른 PKG"는 거른 PKG 기준으로 PKG 바로 뒤에 붙는다. [케이스 모두]는 보이는 행만 체크. 창 기본 크기 980×560. Stage 표 기본 열 폭을 줄여 1280×720에서 마지막 열(Lock 확정)까지 보인다.
- 1280×720 잘림 정리(캡처에서 찾음): `FitTable` 칸 위젯은 칸 전체·작은 여백(조건·PKG 콤보 글이 "pk"로 잘리던 것), 적용 PKG 표 열 상한(긴 실패 사유는 툴팁), 단계 표시줄 배지는 모자라면 긴 배지만 '…'(전체 글은 `text()`·툴팁, 두 줄 배지는 아래 검증 보완), 방법 줄 [새 ID] 최대 96(방법 콤보 글), 3D 제목은 줄바꿈.
- 끝까지 흐름 테스트는 PKG 두께를 바꾼 뒤 재확정하고 Mock 참값 데이터를 새 형상으로 다시 등록해 실행한다(옛 데이터로는 게이트가 막는다 — 게이트 정책 stop).
- 캡처 `MATFIT_CAPTURE_ONLY=recipe-split`(33a–33i): 고르기 창·PKG 콤보 목록은 offscreen에서 따로 뜨는 창이라 창 grab 위에 겹쳐 찍는다. 공개 캡처라 머리글 프로젝트 폴더는 예시 경로로 바꿔 찍는다. 예전 장면(08·11·31·32)도 방법 API로 옮겼다(08f는 연결 표 대신 조건·PKG 자동 연결). 기본 장면(02 이하)의 `mp.jig_editor` 등은 이 PR 전부터 깨져 있어 그대로 둔다.

### 검증 보완(E 리뷰 6건)
- **확정 두 단계**: 배경 작업은 `RecipeLinkService.confirm_snapshots`(PKG마다 `confirm_combo` = 스냅샷 쓰기만, project.json 안 씀), 끝난 뒤 UI 스레드의 `done`에서 `link_combos`(`sync_cases`·`autolink_combo` = 케이스 조건 사본·연결, project.json). `confirm_combos` = 둘을 이어 부름(CLI·시험, 결과 같음). `ProjectService._mutate`는 읽기-바꾸기-저장을 잠금(RLock) 안에서 한다(다른 스레드의 `_mutate`는 기다림 — 옛 매니페스트로 덮어써 편집을 잃지 않게). 데이터 등록의 케이스 연결도 `_mutate`.
- **작업 중 잠금**: `run_task`(미리보기·확정·시험기 가져오기) 동안 하위 탭 내용을 모두 끈다(`TestPanelFrame.task_locked`: 위치 조건 표·지그 폼·하중 표·[하중 추가]·적용 PKG·조합 현황, CHIT 시험기 탭). 탭 줄·방법 콤보·오른쪽 3D는 그대로. 작업 중 방법을 바꿔도 [새로 만들기]·[복사]·[삭제]는 끝날 때까지 꺼져 있다. 다른 화면(3단계 역할 등)의 바로 저장은 UI 스레드라 확정 연결과 겹치지 않는다.
- **하중 표 조건·PKG 칸**(`CellCombo`): 목록에서 고르면(마우스·Enter) 바로 저장(§2 "바꾸면 바로" = 고른 값). 닫힌 칸에서 화살표·글자·휠로 옮기는 동안은 저장하지 않고 Enter·다른 칸으로 초점 이동·1초 멈춤 중 먼저 오는 때 한 번 `assign_case`(중간 값마다 연결 풀기·다시 연결 없음). 표를 다시 채울 때 칸 콤보를 다시 써(내용만 바꿈) 초점·키 이동이 이어진다. 위치 조건 표 콤보는 지금처럼 바꾸면 바로 저장(칸을 다시 만들지 않아 초점 유지).
- **단계 표시줄 두 줄**(방법·조합 화면, 굽힘·CHIT): 배지 1줄 "✓ ① 제목", 2줄 상태 글. 1280×720에서 ② "통과 a/n · 실패 b"·③ "확정 k/n (…)"이 보인다(③ 괄호 안 긴 목록은 끝 '…', 전체 글은 `text()`·툴팁). 예전 레시피 화면(조합 API 없는 지그 시험)은 한 줄 그대로.
- **좁은 칸 콤보**(`ElideCombo`): 닫힌 칸 글은 가운데를 '…'로 줄이고(끝을 자르지 않음) 툴팁 = 전체 글. 하중 표 조건 글은 키를 앞에 "front · bend_std"(CHIT = 방법 ID), 열 상한 케이스 104·조건 128·PKG 72·숫자 열은 두 줄 머리글 폭(68/56/84, 아래 재검증 보완), 케이스 칸 툴팁 = 케이스 ID. 위치 조건 표 전면/후면·굽힘선은 닫힌 칸에 짧은 글("전면(패키지)"·"후면(PCB)", "폭(W) 방향"·"길이(L) 방향"), 목록·툴팁은 전체 글.
- **[하중 추가] 복사**: 복사본을 추가한 뒤 조건·PKG 적용(`assign_case`)이 실패하면 그 복사본을 지운다(레시피 단계에 넣은 것도 뺌). 안내 "하중을 추가하지 않았습니다 — 사유".

### 재검증 보완(4건)
- **확정 중 앱 닫기**: 마지막 창을 닫으면 이벤트 루프가 끝나 확정 `done`(케이스 연결)이 돌 곳이 없었다. `main_window.wait_deferred_windows`는 삭제를 미룬 창의 작업을 기다린 뒤 결과 처리(`settle_threads`: 작업·패널로 큐에 쌓인 호출)까지 하고, 결과 처리가 새 작업을 시작하면 그것도 기다린다. `ui.__main__`이 `exec()` 다음에 부르고 atexit에도 남는다(앱 객체가 없으면 기다리기만). 루프를 붙잡아 두는 방식(QEventLoopLocker 등)보다 결정적이고 시험하기 쉽다.
- **확정인데 연결 안 된 케이스**(강제 종료 등으로 2단계 전에 끝난 확정): `RecipeLinkService.unlinked_cases(statuses)`(확정 조합의 `sync_targets` 중 그 확정본에 연결 안 된 케이스, 쓰기 없음)·`relink_combos(kind, ids)`(확정본을 다시 읽어 `link_combos`만, 스냅샷 안 씀). 패널(굽힘·CHIT, `ComboLinkState`)은 **처음 읽을 때 한 번** 자동으로 잇고(UI 스레드, 작업 중이면 건너뜀) 메시지 줄에 알린다 — 다시 읽을 때마다 하지 않는 것은 숨은 쓰기를 줄이려는 선택. 그 뒤 생긴 것은 ③ "확정 n/n · 미연결 u"(툴팁 "연결 안 된 케이스 u개 — [시험 레시피 확정]으로 연결")·안내 띠·조합 현황 칸 "확정 · 미연결 u"로 알리고 [시험 레시피 확정]·[선택 조합 확정]·[모두 확정]이 켜져 연결만 한다(배경 작업 없음). 잇기를 해 봤는데 남은 케이스(케이스 조건이 확정본과 달라 자동 연결이 건너뜀)는 같은 확정본에서 다시 세지 않는다.
- **하중 표 종료 시간 열** 상한 68 → 84(CHIT "0.00026"이 다 보임, 1280 가로 스크롤 없음), 칸 툴팁 = "값 s — 자동/직접 안내"(고치면 툴팁 값도). 넓힌 열이 마지막 열(Time step) 머리글을 밀어내면 `FitTable`이 내용·머리글보다 넓은 열(여유)에서 덜어낸다(굽힘 표: 종료 시간 71, 머리글 모두 보임).
- **칸 콤보 옮긴 값**: 표를 다시 채우기 전(`load` 처음)·표가 숨을 때(창 닫기·탭 전환, `hideEvent`) 아직 정하지 않은 칸(`pending`)을 먼저 `assign_case`한다(`commit_pending`, 바뀜 알림 `assigned`는 하던 일이 끝난 뒤). 저장했으면 `load`는 넘겨받은 목록 대신 저장본으로 채운다.
- **[하중 추가] 복사 되돌리기**: 복사본은 `add_case(join_stages=False)` → `assign_case` 성공 뒤 `ProjectService.join_stages`로 레시피 단계에 넣는다(되돌릴 때 레시피 파일을 다시 쓰지 않음 — 블록 서식 그대로). 실패하면 복사본을 지우고 이번에 새로 생겨 아무도 안 쓰는 시편(`specimen_for`가 만든 `spec_<p>`)을 `drop_unused_specimens`로 지운다: project.json·recipes/*.yaml이 바이트까지 추가 전과 같다.
- 테마 표(`theme.Table`)의 열 맞춤 예약도 문맥 객체 = 표(창을 닫은 뒤 지워진 표에서 돌지 않게).
