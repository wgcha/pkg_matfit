# 단계 19 B — 가상검증 화면(V2): '4. 해석 계획', 4·5·6번 하위 탭 [최적화 | 가상검증] 연동

배경: 2026-12-15 사용자와 최종 화면 구조를 정했다(목업 project-files `shots/material-verify/45a_final_structure.png` 전체 지도, 45b~45d는 PR 85로 들어감, 45e~45h는 이 계약). 단계 19 V1(PR 97, `stage19-virtual-verify.md`)은 백엔드만 넣었다. 그래서 2026-12-18 사용자 지적처럼 **화면은 그대로**고 4번은 아직 '최적화 계획'이다("가상 검증 모드 개발해놓고 gui는 바뀌지 않았어. 4단계가 해석 실행계획이어야 하는데 최적화계획이야. 전반적 다시 체크해바").
합의된 규칙(45a):
- ① 한 단계의 하위 탭은 한 줄이다(탭 안에 탭 없음).
- ② 4·5·6번은 같은 하위 탭 [최적화 | 가상검증]을 두고 셋이 연동한다.
- ③ 1·2·3번은 두 모드가 같이 쓰는 자산이라 모드 탭이 없다.

사용자 결정 B안(12-15): 재료카드 관리는 1. 환경 한 곳에서만 한다. 2. 모델 › PKG는 재료 키별 기본 카드를 할당하고, 4 › 가상검증은 설계안별로 카드를 바꿔 끼운다(재료 스터디). 고르기 창에는 가져오기가 없고 [라이브러리 열기]만 있다(`CardPickDialog` 재사용).
필수 버튼만 둔다. 한국어. 1280×720에서 잘리지 않아야 한다(스크롤은 된다).
경로는 `src/ap_pkg_matfit/` 기준, 줄 번호는 main bbe0b6b 기준이며 참고용이다. 이름·값은 모두 예시다.

## 0. 점검(지금 main ↔ 목업)
### 0.1 화면 항목(45a 6단계 + 45b~45h)
| 목업 항목 | 지금 main — 파일:줄 | 차이 → 이 계약 |
| --- | --- | --- |
| 1. 환경 하위 탭 …·시험기·지그 라이브러리·**재료카드 라이브러리** | `ui/pages/env_page.py:251-255` | 없음 |
| 1 › 재료카드 라이브러리: .k 가져오기·값/원본 판정·이름·메모·숨기기(45b) | `ui/pages/material_cards_page.py:429-870`(가져오기 447, 숨기기 538) | 없음 |
| 45b 카드 종류 표의 '가상검증' 열(✓ / ✓ 원본 그대로) | 4열 표(종류·판정·PKG 재료 표·최적화), `material_cards_page.py:468-478` | 열 없음(stage18 §9.6이 V1로 미뤘고 V1은 백엔드만) → §5.4 |
| 45b 상세 칩 "가상검증: 원본 그대로 사용" | 칩은 '최적화' 하나, `material_cards_page.py:518, 744` | 칩 없음 → §5.4 |
| 라이브러리 목록 '이 프로젝트에서 쓰는 재료 키' | PKG 연결만 보임, `material_cards_page.py:635-645` | 가상검증 설계안 쓰임(`VerifyService.card_usage`)이 안 보임 → §5.4 |
| 2 › PKG 재료 물성 표 '재료카드' 칸(45d) | `ui/pages/material_table.py:57, 145-150`, 고르기 `model_page.py:640` | 없음(PR 89·91 뒤에도 그대로) |
| 카드 고르기 창: 가져오기 없음, [라이브러리 열기] | `CardPickDialog`, `material_cards_page.py:873-935`(버튼: 라이브러리 열기·직접 입력으로·취소·적용) | 없음. 가상검증에서 다시 쓸 때 문구 2곳만 다르다 → §3.3 |
| 2번 하위 탭 PKG·3점굽힘·소형충격·[+ 시험] | `model_page.py:241, 265`, `test_tabs.py:22` | 없음 |
| 3번 하위 탭 없음, 시험 데이터 없는 케이스는 가상검증에만 씀 | `test_data_page.py`, 백엔드 `CaseRow.has_data` | 역할 툴팁만 옛 이름(`test_data_page.py:116`) → §7 |
| 탭 이름 "4. 해석 계획" | `ui/main_window.py:37-38` "4. 최적화 계획" | 바꿈 → §1.1 |
| 4번 하위 탭 [최적화 \| 가상검증] | `ui/pages/stage_page.py:154-156` 'Stage 편집기 \| 단독 Stage 실행' | 바꿈 → §1·§2 |
| 4 › 최적화 = Stage 편집기(그대로) + **[선택 Stage만 실행]**(45e ①) | 편집기 `stage_page.py:107-152`. 단독 실행은 별도 탭 `FitPage`(`ui/pages/fit_page.py:17-121`: 레시피·단계·케이스·재료 키·평가 횟수 덮어쓰기 칸과 자체 `RunPanel`) | 버튼 새로 + `FitPage` 삭제 → §2 |
| 4 › 가상검증(45f: 설계안·설계안 재료·케이스·실행) | 없음. 백엔드는 있음: `VerifyService`(`application/verify_service.py:189-363`), `App.verify`(`bootstrap.py:129, 283`). `AppLike`에 `verify` 없음(`ui/_app.py:8-23`) | 새로 → §3 |
| 5번 하위 탭 [최적화 \| 가상검증] | `ui/pages/monitor_page.py:71-75`, 하위 탭 없음 | 새로 → §1·§4 |
| 5 › 최적화 = 지금 화면 | 실행 목록 `auto_page.py:62-84`이 verify 실행도 섞어 보인다(종류 칸에 'verify' 글 그대로, `MODE_KO` :14). 고르면 `RunPanel.set_run`이 가상검증 계획을 최적화 계획처럼 읽는다(`run_panel.py:171-176`) | verify를 거른다 → §4.1 |
| 5 › 가상검증(45g: 실행 목록 + 설계안×케이스 격자 + 잡 로그) | 없음. `runs`·`grid`·`cell_events`(`verify_service.py:376-492`) 있음 | 새로 → §4 |
| 6번 하위 탭 [최적화 \| 가상검증] | `report_page.py:166-169` '승인·발행 \| 설계안 비교 카드 \| 설계안 비교' | 바꾸고 옛 둘은 지움 → §5·§5.3 |
| 6 › 최적화 실행 고르기 | `report_page.py:190-206` 콤보에 verify 실행도 나옴 | 거름 → §5.1 |
| 6 › 최적화 [재료카드 라이브러리에 등록] | '설계안 비교 카드' 탭 [승인 결과를 라이브러리에 등록](`library_page.py:29, 151-160`) → **프로젝트 S9 라이브러리**(`infrastructure/material_sources/local_library.py:247`). 전역 라이브러리 등록 경로 없음 | V2b → §8.1 |
| 6 › 가상검증(45h: 케이스×설계안 표 + 겹친 곡선 + [리포트 열기]) | 없음. `result`·`cell_curves`(`verify_service.py:437-474`) 있음, HTML 렌더러 없음 | 표·곡선 → §5.2, [리포트 열기] V2b → §8.2 |
| 흐름: 4·5·6 하위 탭 연동, [실행] → 5번 같은 모드 | 없음. `show_run`(`main_window.py:274-277`)은 모드를 모르고, `watch_run`(:259-262)은 모든 실행을 6번 승인 화면에 `set_run` | §1.2·§1.3 |
| 45g 격자 표시 | `VerifyService.grid`(`verify_service.py:390-435`): ① 라이선스 대기 중 취소된 칸이 끝난 실행에서 `waiting_license`로 보임 ② 재개 뒤 다시 제출되기 전에 취소된 예전 실패 칸이 result.json은 `cancelled`인데 격자는 `failed` | §6 |

### 0.2 옛 이름·옛 하위 탭을 가리키는 글(이 PR에서 모두 고침, §7)
| 곳 | 지금 글 |
| --- | --- |
| `ui/main_window.py:1, 38, 275, 311` | 독스트링·탭 제목 "최적화 계획", "설계안 비교" 배경 작업 |
| `ui/pages/stage_page.py:1-2, 47, 156` | "최적화 계획 탭 … 단독 Stage 실행(기존 `FitPage`)", 탭 '단독 Stage 실행' |
| `ui/pages/auto_page.py:2, 35` | "'4. 최적화 계획' 탭의 [이 계획으로 실행]"(빈 목록 문구) |
| `ui/pages/stage_pick.py:1` | "4. 최적화 계획 > Stage 한 행…" |
| `ui/pages/test_data_page.py:116` | ROLE_TIP "피팅 = 4. 최적화 계획 Stage가…" |
| `ui/pages/scatter_panel.py:242` | "4번 탭에서 이 케이스들을 피팅하면…" |
| `ui/pages/report_page.py:1-2, 167-169`, `ui/pages/library_page.py`(전체) | '설계안 비교 카드'·'설계안 비교' |
| `agent/mcp_server.py:54-57` | 서버 instructions "4. 최적화 계획" / "4 Optimization plan" |
| `README.md:17` | 작업 순서 "4. 최적화 계획" |
| `docs/HANDOVER.md:125-127, 141, 155`, `docs/CURRENT_VERSION.md:137-149` | 4·5·6번 탭 설명, "6. 결과·리포트 > 설계안 비교" |
| `tools/capture_screenshots.py:11, 17, 327, 648`, 11c 장면(559-575, `rep.study`) | 장면 제목·S9 화면 |
| 시험: `tests/ui/test_six_tabs.py:18, 46, 71-72`, `tests/ui/test_ui_smoke.py:17, 135-137, 383-420, 451-456`, `tests/ui/test_material_cards_ui.py:694-696`, `tests/unit/test_agent_schema_export.py:94`, `tests/ui/test_view_models.py:10, 44`(parse_study_spec) | 옛 탭 이름·FitPage·LibraryPanel·StudyPanel |
- `docs/decisions.md:38`(12-11 기록)는 역사라 고치지 않고 새 기록을 더한다. 백엔드 메시지 "가상검증 실행에는 최적화 계획이 없다"(`application/_snapshot.py:76`)는 동결 `RunPlan`을 가리키므로 그대로 둔다.

### 0.3 에이전트·MCP(PR 92·93·99·100) — 참고만
- 탭 이름은 서버 instructions에만 있다(`mcp_server.py:54-57`). §7에서 고친다. 도구 설명에는 탭 이름이 없고 toolset 버전도 그대로다.
- 가상검증 도구 `verify_grid`·`verify_submit`(`agent/tools/run.py:503-580`)는 이미 있다. 둘 다 **저장된 설정**(`load_study`)만 다룬다. 설계안을 편집하는 도구는 없다(범위 밖 §10).
  - §3.6 자동 저장 덕분에 에이전트가 보는 설정은 화면에 보이는 설정과 같다.
  - §6 격자 수정은 `verify_grid`에도 그대로 들어간다.
- 원격 HPC 실행 프로필(PR 95·98)은 `executor`만 다르고 `solver_ref`는 같다. 가상검증 프로필 콤보는 등록된 모든 실행 프로필을 보인다(최적화와 같은 목록).

## 1. 탭 구조·모드 연동
### 1.1 탭 제목
`TABS`(main_window.py)의 4번을 `("stage", "4. 해석 계획")`으로 바꾼다. 키 `stage`·`monitor`·`report`와 페이지 클래스 이름은 그대로 둔다.

### 1.2 모드 탭 — 새 `ui/modes.py`
```
MODES = ("optimize", "verify");  MODE_TITLES = {"optimize": "최적화", "verify": "가상검증"}
LINK_TIP = "4·5·6번 하위 탭은 연동됩니다 — 한 곳에서 바꾸면 셋이 같이 바뀝니다."
class ModeTabs(QTabWidget):
    mode_changed = Signal(str)                    # 사용자가 탭을 바꿨다(set_mode로 바꾼 것은 내지 않음)
    def __init__(self, optimize: QWidget, verify: QWidget, parent=None)   # 0 = 최적화, 1 = 가상검증, tabBar 툴팁 = LINK_TIP
    def mode(self) -> str
    def set_mode(self, mode: str) -> None         # blockSignals로 조용히, 모르는 값은 ValueError
```
- 목업의 분홍 글 "4·5·6번 하위 탭 연동 — …"은 설명 표시다. 화면에는 툴팁으로만 둔다. 목업의 '새로'·'이름 바꿈'·'옮김' 꼬리표도 화면에 넣지 않는다.
- StagePage·MonitorPage·ReportPage는 각각 `self.mode_tabs: ModeTabs`를 가진다. 이 페이지들 안에 다른 `QTabWidget`은 없어야 한다(§9 시험). StagePage의 `sub_tabs`와 ReportPage의 `tabs` 속성은 없앤다.

### 1.3 연동 상태(MainWindow)
- 상태는 `MainWindow.mode: str`(시작값 `"optimize"`) 한 곳에 둔다. 다시 열면 늘 최적화로 시작한다(저장하지 않음).
- `MODE_PAGES = ("stage", "monitor", "report")`. 각 `mode_tabs.mode_changed`는 `set_mode`에 연결한다.
- `set_mode(mode)`(공개, 같은 값이면 아무것도 안 함):
  1. `self.mode = mode`, 세 페이지의 `mode_tabs.set_mode(mode)`를 부른다.
  2. 이벤트 감시를 그 모드의 5번 선택 실행으로 옮긴다: `rid = monitor.selected_run(mode)`. rid가 있고 감시 중인 실행과 다르면, 지금 감시 실행의 `event_bridge.last_seq`를 `self._seen_seq[run_id]`에 적어 두고 `event_bridge.watch(rid, self._seen_seq.get(rid, 0))`를 부른다. 최적화 RunPanel 로그가 겹치지 않게 하려는 것이다. 가상검증이면 `monitor.verify.refresh_grid()`도 부른다.
- 하나뿐인 `EventBridge`는 지금 보이는 모드의 선택 실행만 감시한다. 다른 모드의 실행은 모드를 바꾸는 순간 따라잡는다(§11 위험 1).
- 페이지 키 추가: `pages["verify_plan"] = stage.verify`, `pages["verify_runs"] = monitor.verify`, `pages["verify_result"] = report.verify`. `pages["fit"]`은 없앤다. `pages["auto"]`는 그대로다.

### 1.4 실행 → 5번 같은 모드(어느 버튼이든)
- 4번의 세 실행 버튼([이 계획으로 실행]·[선택 Stage만 실행]·[가상검증 실행])은 모두 `StagePage.plan_submitted(run_id)`를 낸다. `VerifyPlanPanel.submitted`는 StagePage가 `plan_submitted`로 넘긴다. `StagePage.run_submitted` 신호는 없앤다(FitPage가 쓰던 것).
- `show_run(run_id)`: `mode = "verify" if run_service.run_mode(run_id) == "verify" else "optimize"`로 정하고, `set_mode(mode)` → `attach_run(run_id, 0)` → 5번 탭으로 간다.
- `attach_run(run_id, seq)`:
  - verify면 `monitor.verify.attach_run(run_id)`(목록을 다시 읽고 그 행을 고르고 격자를 그림).
  - 아니면 지금처럼 `monitor.attach_run`.
  - 그다음 `watch_run(run_id, seq)`.
- `watch_run(run_id, seq)`: `event_bridge.watch` 다음 6번을 고른다. verify면 `report.verify.refresh_runs(); report.verify.set_run(run_id)`, 아니면 지금처럼 `report.refresh_runs(); report.set_run(run_id)`.
- 이벤트·상태 전달:
  - `_on_event`는 지금 받는 곳에 더해 `monitor.verify.on_event(ev)`에도 보낸다.
  - `_on_summary`는 `monitor.verify.on_summary(s)`에도 보낸다. verify 실행이 종료 상태가 되면 `report.verify.refresh_runs()`를 부른다(그 실행을 보고 있으면 다시 그림).
  - 받는 쪽은 자기 실행이 아닌 것을 무시한다.
- 그 밖의 연결:
  - `stage.verify.combo_requested` → 기존 `show_combo`.
  - `stage.verify.library_requested` → 기존 `open_card_library`.
  - `monitor.verify.run_selected` → `attach_run(rid, 0)`.
  - `env.profile_changed`는 지금처럼 `stage.project_profile_changed`로 간다. StagePage가 그 안에서 `self.verify.fill_profiles()`도 부른다.
  - `stage.cases_changed`(데이터·모델 변경 훅, `EXTERNAL_RELOAD_HOOKS` 포함)가 `self.verify.project_changed()`도 부른다.

## 2. 4 › 최적화 (45e)
### 2.1 화면
`StagePage`의 최적화 탭 = 지금 편집기 위젯 그대로(레시피 줄·도구 줄·Stage 표·Wave 미리보기·검사).
- 도구 줄: [+ Stage 추가] [삭제] [위로] [아래로] [케이스·피팅 키 고르기] [적응형 탐색 ☐] ⟷ **[선택 Stage만 실행]**(오른쪽 끝, 새 `self.run_stage_btn`).
- 적응형 탐색 체크 글은 "적응형 탐색"으로 줄인다. 지금 긴 글("adaptive_lhs@3: 초기점 재중심·가장자리 패닝·조기 종료")은 툴팁으로 옮긴다. 1280 폭에서 도구 줄이 잘리지 않게 하려는 것이다.
- `run_stage_btn`:
  - 켜짐: Stage 행을 하나 골랐을 때만.
  - 기본 툴팁: "고른 Stage 행을 그 행의 케이스·피팅 키·평가 횟수로 따로 실행합니다. 값을 바꿔 돌리려면 표에서 고친 뒤 누르세요."
  - 행의 Lock 참조가 앞 Stage(`<stage>.<lock>`, `project:` 아님)이면 끈다. 이때 툴팁: "앞 Stage Lock을 참조하는 Stage는 따로 실행할 수 없습니다 — [이 계획으로 실행]으로 전체를 돌리세요."
  - 표 선택·Lock 참조 콤보가 바뀔 때 다시 판정한다.

### 2.2 `StagePage.run_selected_stage() -> str | None`(지금 FitPage API 재사용)
1. `sync_from_table()`을 부르고 전체 계획을 저장한다. 이때 `save_and_validate`에서 저장 부분만 떼어 낸 `_save_recipe() -> str | None`(sync_package·종료 시간 맞춤 포함)을 쓴다. 전체 계획의 검증 결과로 막지 않는다. 다른 Stage에 오류가 있어도 고른 Stage는 돌릴 수 있다.
2. 레시피 = `view_models.build_stage_recipe(self.model.to_recipe(), RecipeDraft(rel, stage_id))`(덮어쓰기 없음). 이것을 `project_service.save_recipe(draft.target_path, dump_recipe(…))`로 `recipes/_fit_<stage>.yaml`에 쓴다. 지금 FitPage와 같은 파일·같은 함수다.
3. `_validate(target, "선택 Stage")`를 부른다. 결과는 검사 카드·배지에 나온다. 오류면 멈추고 `message`에 "선택 Stage 검증 오류가 있어 실행하지 않았습니다"를 쓴다.
4. `run_service.submit(RunRequest("recipe", target, lsdyna_verify=self.lsdyna_check.isChecked()))` → `ensure_worker()` → `plan_submitted.emit(run_id)`를 부른다. 메인 창이 5 › 최적화로 가서 그 실행을 고른다.
- 지운다: `ui/pages/fit_page.py`(FitPage), StagePage의 `fit` 인자·속성, `load_recipe`의 `self.fit.picker.set_path`, `_recipe_picker.py`에서 FitPage만 쓰던 도우미(`stacked`·`case_list`·`checked`, 쓰는 곳이 없을 때만).
- 그대로 둔다: `view_models.RecipeDraft`·`build_stage_recipe`·`stage_ids`.

## 3. 4 › 가상검증 (45f) — 새 `ui/pages/verify_plan.py` `VerifyPlanPanel`
### 3.1 배치
- 왼쪽 카드 "가상검증"과 오른쪽 좁은 카드 "가상검증이 쓰는 것"을 `QSplitter`로 나눈다(오른쪽 고정 폭 280, 접히지 않음).
- 왼쪽 부제: "최적화 없이 고른 재료로 바로 해석해 하중을 봅니다. PKG·시험 레시피·케이스·재료카드는 최적화와 같은 것을 씁니다."
- 왼쪽은 위에서 아래로 ①~④(§3.2~§3.5) 순서다. 바깥 `PageTabs` 스크롤이 세로 넘침을 맡는다(안쪽 스크롤 영역 없음).
- 표 최소 높이: 설계안 3행, 재료 4행, 케이스 5행.
- 오른쪽 카드는 글만 있다(버튼·링크 없음).
  - 재료카드 — 1. 환경 › 재료카드 라이브러리
  - PKG(재료카드 적용 포함) — 2. 모델 › PKG
  - 시험 레시피·조합 확정 — 2. 모델 › 시험 탭
  - 케이스(조건·하중) — 3. 시험 케이스·데이터
  - 필요 없는 것: 최적화 계획(Stage)·최적화 실행·승인·Lock. 시험 데이터는 있으면 결과에서 겹쳐 비교한다.
  - 흐름: [가상검증 실행] → 5. 실행·진행 상황 › 가상검증. 끝나면 6. 결과·리포트 › 가상검증.
- `app.verify`가 None이면 왼쪽 전체를 끄고 "가상검증을 쓸 수 없습니다" 한 줄만 둔다.

### 3.2 ① 설계안 표 `variant_table`
- 열 `("설계안", "PKG", "재료", "해석")`. 행 = `study.variants`. 고른 행이 '지금 설계안'이 되고 ②가 그 설계안을 보인다.
- 설계안 칸 = label. 두 번 누르거나 F2로 고친다. 검사는 새 공개 `domain.verify.label_problem(label) -> str | None`(지금 `_bad_label`의 공개 이름)과 중복 검사다. 틀리면 되돌리고 `issues_label`에 사유를 쓴다.
- PKG 칸 = 프로젝트 PKG 콤보. 없는 PKG를 가리키면 "<id> (없음)" 항목을 빨간 글로 고른 채 둔다. 이 경우 `check`의 NOT_FOUND가 실행을 막는다.
  - PKG를 바꾸면 새 PKG에 없는 재료 키의 덮어쓰기를 뺀다. 이때 `message`에 "PKG에 없는 재료 키 덮어쓰기를 뺐습니다: x"를 쓴다.
- 재료 칸(읽기 전용):
  - 덮어쓰기가 없으면 "PKG 재료 그대로".
  - 있으면 `"emc ← EMC_A, die ← DIE_2"`처럼 쓴다. 카드 이름은 라이브러리(`material_cards.list(include_hidden=True)`)에서 찾고, 없으면 card_id다.
- 해석 칸: 미리보기에서 그 설계안의 실행 칸 수(예 "3")다. 제외가 있으면 `"2 (1 제외)"`이고 괄호 부분은 주황이다. 미리보기 전·오류면 "—".
- [+ 설계안] `add_variant_btn`:
  - 새 variant_id = 쓰지 않은 가장 작은 `v<n>`(n ≥ 2), label = `설계안 <n>`.
  - PKG는 지금 설계안의 PKG, 덮어쓰기는 없다. 새 행을 고른다.
  - 설계안 × 케이스가 `MAX_CELLS`(200)를 넘으면 끄고 툴팁에 한도를 쓴다.
- [− 설계안] `remove_variant_btn`: 지금 설계안을 지운다. 1개 남으면 끈다.

### 3.3 ② "설계안 '<label>'의 재료" 표 `materials_table`
- 열 `("재료 키", "PKG 기본", "이 설계안")`. 행 = `verify.variant_materials(pkg, overrides)`(재료 키 순, 쓰기 없음).
  - PKG 기본 칸은 같은 PKG의 `variant_materials(pkg, ())`에서 읽는다(PKG마다 한 번 캐시).
  - 표시: "<카드 이름>" + 값/원본 칩(`material_cards_page.chip_label`·`kind_text` 재사용) + "수정됨"(주황, edited), 또는 "직접 입력".
- 이 설계안 칸은 칸 전체 버튼이다. 2번 재료카드 칸과 같은 방식이고, 그 델리게이트(`material_table.py:84`, 지금 비공개)를 공개 이름 `FullCellDelegate`로 바꿔 같이 쓴다.
  - 덮어쓰기가 있으면 "[<카드 이름> ▸]" + 칩이고, 재료 키 칸이 굵다.
  - 없으면 회색 "기본과 같음 ▸"다.
  - 누르면 `pick_card(material)`.
- `pick_card(material)`은 `CardPickDialog(app.material_cards, material, current_card_id, self, clear_text="기본과 같음", context="verify")`를 연다.
  - 창 띄우기는 시험에서 바꿔 끼우는 `self.run_pick`(ModelPage와 같은 훅)이다.
  - apply면 `set_override(m, entry.card_id)`, clear면 `set_override(m, None)`이다.
  - library면 아무것도 바꾸지 않고 `library_requested`(창이 1. 환경 › 재료카드 라이브러리로 간다)를 낸다.
  - `app.material_cards`가 None이면 버튼을 끄고 툴팁에 "재료카드 라이브러리를 쓸 수 없습니다"를 쓴다.
- `CardPickDialog` 보탬(선택 인자만, PKG 화면 동작·문구 불변):
  - `clear_text: str = "직접 입력으로"`. `context="verify"`면 clear 툴팁은 "이 설계안의 덮어쓰기를 빼고 PKG 기본(2. 모델 › PKG 재료카드 칸)을 씁니다."
  - `context: str = "pkg"`. `"verify"`면 설명 글을 바꾼다.
    - 값 카드: "이 설계안에서만 <m> 값을 카드 값으로 바꿔 해석합니다(PKG는 바꾸지 않음)."
    - 원본 카드: "이 설계안에서만 덱에 원본(MID·곡선 ID만 바꿈)이 들어갑니다(PKG는 바꾸지 않음)."
  - clear 버튼은 `context="verify"`면 덮어쓰기가 있을 때만 켠다.
  - 가져오기 버튼은 두 경우 모두 없다(B안).
- 표 아래 한 줄: "값 카드는 값을, 원본 카드는 원본을 이 설계안에만 씁니다. 다른 설계안·최적화·PKG는 그대로입니다."

### 3.4 ③ 시험 케이스 표 `case_table`
- 행 = 프로젝트 케이스 전부(매니페스트 순).
- 열 `("", "케이스", "시험", "조건", "하중", "시험 데이터", "조합 확정 (<label> · <label> …)")`. 마지막 머리글에는 설계안 label을 넣는다.
  - ☑ = `study.case_ids`에 있음. 바꾸면 매니페스트 순으로 다시 쓴다.
  - 시험 = `TEST_KINDS.get(test_id).label`. 조건 = `condition_id` 그대로(없으면 "—").
  - 하중 = `load_text(case.load)`: 예 "속도 3 m/s · 질량 10 g". 속도는 1000 mm/s 이상이면 m/s로 쓴다. 전체 값은 툴팁이다.
  - 시험 데이터 = "있음"/"없음"(dataset_id와 meta 파일).
- 조합 확정 칸(체크한 행만, 체크 안 한 행은 "—"):
  - 미리보기 `cells`로 설계안 순서대로 표시를 " · "로 잇는다.
    - 실행 칸 "✓"(녹색).
    - `code == "combo"`: "⚠ 미확정" 또는 "⚠ 재확정 필요"(`combo_state`, 주황).
    - 설계안 오류(`card`·`material`): "✕ 카드".
    - 그 밖 제외: "✕"(빨강).
    - 표시마다 툴팁 = reason.
  - combo 제외가 하나라도 있으면 끝에 링크 "2. 모델에서 확정"을 붙인다(`QLabel` rich text).
    - 링크를 누르면 첫 combo 제외 칸의 `PreviewCell.combo`(`"<method>--<pkg>"`, 방법 ID에는 `--`가 없으므로 첫 `--`에서 나눔)로 `combo_requested(test_id, method, package)`를 낸다.
- 표 아래 한 줄: "⚠·✕ 칸은 실행에서 빠집니다(실행을 막지 않음). 지표는 고르지 않고 시험 종류별로 자동입니다(굽힘: 최대 하중·초기 강성·파손 변위, 충격: 최대 힘·충격량)."
- 체크 안 한 케이스의 조합 상태는 보이지 않는다(미리보기 비용·200칸 한도, §10).
- 저장된 설정의 `case_ids`에 지금 없는 케이스가 있으면 불러올 때 빼고 `message`에 "지운 케이스를 설정에서 뺐습니다: x"를 쓴다.

### 3.5 ④ 실행
- 줄 구성: [실행 프로필 ▾] `profile_combo` · `count_label` ⟷ **[가상검증 실행]** `run_btn`(primary). 그 아래 `issues_label`(빨강)과 `message`.
- 프로필 콤보 채우기는 `StagePage.fill_profiles`와 같다(내장·머신·프로젝트 + 프로젝트 기본 "(기본)").
  - 현재값 = `study.profile_id`, 없으면 프로젝트 기본.
  - "(기본)" 항목을 고르면 `profile_id=None`으로 저장한다. 1. 환경에서 기본을 바꾸면 따라간다.
  - 툴팁 = "<id>: 솔버 … · ncpu n · 동시 작업 k".
- `count_label`:
  - 보통: `"해석 {runnable}회 = 설계안 {v} × 케이스 {c} − 제외 {excluded}"`(제외 0이면 뒤를 뺌).
  - 미리보기 중: "해석 … 계산 중". 구조 오류면 "해석 — (설정 오류 n건)".
- `issues_label`: `preview.issues` 중 error의 message 앞 3개 + "외 n건". warning(숨긴 카드 등)은 회색 한 줄이다.
- `run_btn`:
  - 끔: 마지막 미리보기에 error가 있거나 runnable 0일 때.
  - 켬: 미리보기 계산 중. 누르면 서비스가 다시 검사한다.
- `run_verify() -> str | None`:
  - 순서: `verify.submit(self.study(), None)` → `run_service.ensure_worker()` → `message`(녹색) "제출됨: <run_id>. 5. 실행·진행 상황 › 가상검증에서 진행을 봅니다." → `submitted.emit(run_id)`.
  - 오류면 `describe_error` + issues 앞 3개를 빨강으로 쓰고 None.
  - 화면 스레드에서 바로 부르고 대기 커서를 쓴다. 컴파일은 칸 수만큼이고 보통 1초 안이다.
- 아래 회색 한 줄: "설정은 바꾸면 자동 저장됩니다(저장 버튼 없음). 실행하면 5번 탭으로 이동하고, 결과는 6. 결과·리포트 › 가상검증에 나옵니다."

### 3.6 상태·미리보기·자동 저장
- 편집 값은 `VerifyStudy` 하나다(`self.study()`가 지금 값). 편집은 Qt 없는 `ui/verify_model.py` 함수로 새 값을 만든다.
  - 함수: `add_variant`, `remove_variant`, `set_label`, `set_package(study, vid, pkg, materials) -> (study, dropped)`, `set_override`, `set_cases`, `set_profile`.
  - `dataclasses.replace`는 `from dataclasses import replace as with_fields`로 쓴다. UI 소스의 `.replace` 속성 호출은 `test_ui_does_not_write_project_files`에 걸린다.
- 미리보기:
  - 바꾼 뒤 400 ms(지금 자동 저장 관례) 디바운스 다음 `BackgroundTask(lambda: verify.preview(study))`를 돌린다.
  - 요청 번호를 붙여, 늦게 온 옛 결과는 버린다.
  - 시험용: `refresh_preview(sync=False)`, `wait_preview(timeout_ms=10000) -> bool`, `preview() -> VerifyPreview | None`.
- 자동 저장: 미리보기가 돌아왔고 issues에 error가 없으며 `study_hash`가 마지막 저장과 다르면 화면 스레드에서 `verify.save_study(study)`를 조용히 부른다. 실패는 `issues_label`에 쓴다. 제출은 서비스가 다시 저장한다.
- 다시 읽기:
  - `reload()`: `load_study()`, 화면 전체.
  - `project_changed()`: PKG·케이스 목록과 카드 이름만 다시 읽고 편집 값은 유지 + 미리보기.
  - `showEvent` → `project_changed()`. 다른 탭(1·2·3번)에서 고친 내용이 돌아올 때 반영된다.
- 공개 API(시험·캡처용):
  - `study()`, `current_variant()`, `select_variant(vid)`, `add_variant() -> str`, `remove_variant() -> bool`
  - `set_package(vid, pkg) -> bool`, `set_label(vid, label) -> bool`, `pick_card(material)`, `set_override(material, card_id | None)`
  - `set_case_checked(case_id, on) -> bool`, `set_profile(pid | None) -> bool`
  - `combo_text(case_id) -> str`, `variant_runs_text(vid) -> str`, `run_verify()`, `fill_profiles()`
  - 위 미리보기 3개.
- 신호: `submitted(str)`, `combo_requested(str, str, str)`, `library_requested()`.

## 4. 5. 실행·진행 상황
### 4.1 5 › 최적화
- `MonitorPage`의 최적화 탭은 지금 내용(수동 Lock 확정 카드 + `AutoPage`)이다.
- `AutoPage.refresh_runs`는 `run_brief(...).mode == "verify"`인 실행을 뺀다. 빈 목록 문구: "아직 실행이 없습니다. '4. 해석 계획 › 최적화'에서 [이 계획으로 실행]을 누르세요."
- `MonitorPage.selected_run(mode) -> str | None`: optimize = `auto.panel.run_id`, verify = `verify.run_id`.

### 4.2 5 › 가상검증 (45g) — 새 `ui/pages/verify_runs.py` `VerifyRunsPanel`
- 왼쪽 카드 "가상검증 실행"과 오른쪽 카드를 `QSplitter`로 나눈다(390 : 나머지). 부제: "이 탭에는 가상검증 실행만 보입니다. 최적화·미리보기 실행은 [최적화] 탭에 있습니다."
- `run_table`: 열 `("실행", "상태", "진행", "설계안 × 케이스", "시작")`. 행 = `verify.runs()`, 최신이 위다.
  - 실행 = `run_labels(rows)[run_id]`(`v-MMDD-nn`, 날짜별 제출 순번, 툴팁 = run_id).
  - 상태 = `status_label` 배지 색(`theme.status_kind`).
  - 진행 = `done/planned`.
  - 설계안 × 케이스 = `"3 × 3 (제외 1)"`.
  - 시작 = `run_time_text(created_utc, run_id)`. AutoPage의 `_time_text`를 `view_models.run_time_text`로 옮겨 같이 쓴다.
  - 표 아래 회색: "최적화와 같은 실행기(worker)라 창을 닫아도 계속 돌고, 다시 열면 이어서 보입니다."
  - 빈 목록: "아직 가상검증 실행이 없습니다. '4. 해석 계획 › 가상검증'에서 [가상검증 실행]을 누르세요."
  - 행을 고르면 `run_selected(run_id)`.
- 오른쪽 머리:
  - `title_label` "<label> · 가상검증" + `status_badge` "<상태> <done>/<planned>".
  - `meta_label` "설계안 3 × 케이스 3 (제외 1) · 프로필 <id> (ncpu n) · 동시 k". 프로필 값은 `profile_catalog.execution(id)`, 못 읽으면 id만이다.
  - 오른쪽 끝 [취소] `cancel_btn`, [재개] `resume_btn`.
    - 취소: 끝나지 않은 실행일 때 켬 → `run_service.cancel`.
    - 재개: 상태가 interrupted·failed·cancelled·completed_with_warnings일 때 켬 → `run_service.resume` + `ensure_worker`. 툴팁 "실패·취소·미실행 칸만 다시 풉니다(끝난 칸은 그대로 씀)".
    - 결과는 `message` 한 줄이다.
- ① 진행 격자 `grid`(QTableWidget, 편집 없음):
  - 행 = 설계안 label, 열 = 케이스. 모서리 머리글 "설계안 \ 케이스".
  - 칸 = `verify.grid(run_id)`의 `CellState` → `cell_lines(cell)`(두 줄)과 `cell_tone(state)`.
    | state | 첫 줄 | 둘째 줄 | 색 |
    | --- | --- | --- | --- |
    | ok | ✓ 완료 | 머리 지표 "최대 412 N" | 녹색 |
    | failed | ✕ 실패 | error_code | 빨강 |
    | running | ● 실행 중 | 시도 n(2 이상일 때) | 파랑 |
    | waiting_license | ⏸ 라이선스 대기 | — | 주황 |
    | pending | ○ 대기 | — | 회색 |
    | cancelled | 취소 | — | 회색 |
    | not_run | 미실행 | — | 회색 |
    | excluded | — 제외 | 짧은 사유(조합 미확정·재확정 필요·카드·조건 없음…) | 회색 |
  - 툴팁 = reason 전체 + job_id.
  - 칸을 누르면 `select_cell(variant_id, case_id)`.
  - 실행을 열면 기본 선택 칸 = 첫 running → 첫 failed 순이고, 없으면 선택 없음.
- ② 잡 로그:
  - `log_title` "잡 로그 — <label> · <case>". `log` = 읽기 전용 고정폭.
  - 내용 = `verify.cell_events(run_id, v, c)`를 `cell_log_line(ev)` = `"[hh:mm:ss] <message_label> <detail>"`로 쓴 것이다. 첫 줄은 설계안 STAGE_STARTED("재료 emc ← EMC_A(값 카드) …")다.
  - 선택이 없으면 "칸을 고르면 그 칸의 잡 로그를 봅니다."
- 아래 안내(회색): "끝나면 6. 결과·리포트 › 가상검증에서 곡선·표를 봅니다. 실패·취소 칸만 다시 돌리려면 [재개]."
- 갱신:
  - `on_event(ev)`·`on_summary(s)`가 자기 실행이면 300 ms 디바운스 타이머로 `refresh_grid()`(+ 고른 칸 로그)를 부른다. 상태 배지·버튼은 summary로 바로 고친다.
  - `showEvent`면 `refresh_runs()`.
  - 이벤트는 메인 창이 이 실행을 감시할 때만 온다(§1.3).
- 공개 API:
  - 속성: `run_id`
  - 메서드: `refresh_runs()`, `run_ids()`, `select_run(rid)`, `attach_run(rid)`, `refresh_grid()`, `cell_text(v, c) -> str`(두 줄을 `\n`으로), `select_cell(v, c) -> bool`, `cancel()`, `resume()`
  - 신호: `run_selected(str)`

## 5. 6. 결과·리포트
### 5.1 6 › 최적화
- 지금 '승인·발행' 위젯 그대로다.
- `ReportPage.refresh_runs`는 verify 실행을 뺀다(`run_brief(...).mode`). 첫 실행을 자동으로 고를 때도 같다.
- [재료카드 라이브러리에 등록]은 V2b다(§8.1).

### 5.2 6 › 가상검증 (45h) — 새 `ui/pages/verify_result.py` `VerifyResultPanel`
- 왼쪽 카드(표)와 오른쪽 카드(곡선)를 `QSplitter`로 나눈다(1 : 1, 둘 다 접히지 않음).
- 왼쪽 머리: "실행" `run_combo`. 항목 = verify 실행(최신이 위) `"<label> · MM-DD HH:MM · <상태> <done>/<planned>"`.
  - `set_run(rid)`가 그 항목을 고른다. 처음에는 가장 최근 종료 실행이다.
  - [리포트 열기]는 V2b가 이 줄 오른쪽에 더한다.
- ① 케이스 × 설계안 표 `table`:
  - 열 `("케이스", "설계안", "최대 하중", "시험 최대", "차이", "초기 강성 [N/mm]", "상태")`.
  - 행 = `result_rows(result)`. 순서는 `result.cases` × `result.variants`이고 제외 칸·설계안 오류 행도 넣는다. 케이스 이름은 묶음 첫 행에만 쓴다.
  - 최대 하중 = 시험 종류 첫 지표(굽힘 max_load, 충격 peak_force) `force_text`("412 N", 1000 N 이상이면 "1.92 kN").
  - 시험 최대 = 그 지표의 observed. 차이 = diff_pct `"+1.7%"`.
  - 초기 강성 = stiffness(충격은 "—"). 값이 없으면 "—".
  - 상태: 완료(녹)·"실패 <code>"(빨강)·취소·미실행·"제외(<짧은 사유>)"(회색).
  - 행 툴팁 = 그 칸 모든 지표·단위·note·combo.
  - 행을 고르면 그 케이스 묶음 행을 모두 고르고 곡선을 그린다.
- 표 아래 회색 두 줄:
  - "시험 데이터가 있는 케이스만 '시험 최대'·'차이'를 채웁니다."
  - "실행할 때의 설정(설계안·카드 sha·조합 해시)이 실행에 고정돼, 라이브러리나 PKG를 나중에 바꿔도 이 결과는 그대로입니다."
- 결과가 없으면(`verify.result(rid) is None` = 아직 실행 중) 표를 비우고 "실행이 끝나면 표·곡선이 나옵니다(진행은 5번 › 가상검증)."를 쓴다.
- `result.demo`면 `demo_banner()`를 보인다.
- ② 곡선(`make_canvas` + matplotlib):
  - 제목 `"<case> · 하중–변위"`(시간축이면 "하중–시간").
  - 곡선 = `verify.cell_curves(rid, case_id)`. 설계안 곡선은 `theme.SERIES_COLORS[설계안 순번]` 실선(범례 = label)이다. 시험 곡선은 회색(`#9CA3AF`) 점선이고 범례는 "시험"이다.
  - 축: "변위 [mm]" / "시간 [ms]"(x_unit이 s면 ×1000). y는 "하중 [N]".
  - 곡선이 없으면 `empty_axes`.
  - 아래 회색: "지표는 시험 종류별 자동: 굽힘 = 최대 하중·초기 강성·파손 변위, 충격 = 최대 힘·충격량. 충격 케이스는 힘–시간 곡선."
- 공개 API: `refresh_runs()`, `set_run(rid)`, `run_id`, `rows()`, `select_case(case_id) -> bool`, `plotted() -> list[tuple[str, bool]]`((범례, 시험 여부)).

### 5.3 옛 6번 하위 탭 삭제
- 지운다:
  - `ui/pages/library_page.py`(`LibraryPanel`·`StudyPanel`)와 ReportPage의 `library`·`study` 속성.
  - UI에서만 쓰던 S9 도우미: `view_models.parse_study_spec`, `run_data.StudyData`·`read_study`, `_files.study_report_path`(쓰는 곳이 남으면 그대로).
  - MainWindow `shutdown` 독스트링의 "설계안 비교".
- 백엔드는 그대로 둔다: `virtual_test_service.py`(CLI `matfit study run`이 씀), `App.library`·`LocalMaterialLibrary`(CLI `matfit library …`), `render_study`. 다음 정리 PR에서 지울지 정한다(§10).
- 프로젝트 S9 라이브러리 등록 버튼([승인 결과를 라이브러리에 등록])도 같이 사라진다. 전역 라이브러리 등록은 V2b(§8.1)가 넣는다. 두 PR 사이에는 화면 등록 경로가 없고 CLI `matfit library register`는 남는다.
- 시험:
  - `test_library_import_and_study_panel`은 지운다.
  - `test_submit_events_and_completion`의 라이브러리 단정은 지운다. V2b가 전역 등록 단정으로 바꾼다.
  - `test_report_library_tab_renamed_with_pointer`는 하위 탭 `["최적화", "가상검증"]` 단정으로 바꾼다.
  - `test_view_models`의 parse_study_spec 단정은 지운다.
- 캡처 11c(S9 설계안별 패키지 비교)는 지운다. 47b가 대신한다.

### 5.4 1. 환경 › 재료카드 라이브러리(45b의 남은 것, `material_cards_page.py`)
- 카드 종류 표 `kinds_table`에 다섯째 열 "가상검증"을 더한다. 값 카드 행은 "✓", 원본 카드 행은 "✓ 원본 그대로"(녹색)다.
- 상세 칩 줄의 '최적화' 칩(`use_chip`) 옆에 `verify_chip`을 더한다.
  - 값 카드: "가상검증: 값 그대로 사용". 원본 카드: "가상검증: 원본 그대로 사용". 둘 다 success 톤이다.
  - 상수는 `VERIFY_VALUE_USE`·`VERIFY_RAW_USE`.
- '이 프로젝트에서 쓰는 재료 키' 칸: 지금 글 뒤에 `app.verify.card_usage()`의 설계안 label을 `" · 가상검증: EMC_A로"`로 붙인다.
  - 쓰임이 가상검증뿐이면 "가상검증: EMC_A로"만 쓴다.
  - `app.verify`가 없거나 오류면 지금 글 그대로다.
  - 이 칸은 탭을 열 때(`showEvent`) 다시 읽으므로 4번에서 덮어쓰기를 바꾸고 돌아오면 반영된다.

## 6. 격자 표시 수정(`VerifyService.grid`, 백엔드)
- G1·G2를 한 규칙으로 고친다. **끝난 실행(`RunStatus in TERMINAL`)에서는 `verify/result.json`이 칸 상태의 단일 출처다.**
- `res = read_result(files, rid)`가 있고 `res.plan_hash == st.plan_hash`이면, 실행 칸의 값은 아래와 같다.
  - state = 결과 칸 `status`(ok·failed·cancelled·not_run).
  - headline = ok일 때 `metrics[0]`.
  - error_code = 결과 칸 error_code. reason = `detail or note`.
  - attempt·job_id = 잡 행(없으면 0·계산한 job_id).
  - 이때 잡 행 상태와 예전 칸 파일은 상태 판정에 쓰지 않는다.
- 끝났지만 result.json이 없거나 해시가 다르거나 그 칸이 없으면(예전 worker 실패 등): 잡 행이 진행 상태(starting·running·queued·unknown·waiting_license)일 때 실행 상태가 cancelled면 `cancelled`, 아니면 `not_run`이다. 그 밖은 지금 규칙이다.
- 끝나지 않은 실행(재개 중 포함)은 지금 규칙 그대로다.
- `VerifyGrid.done`(ok + failed)·`runs()`는 그대로다.
- `stage19-virtual-verify.md` §10 '격자'에 "끝난 실행은 result.json 우선(19b §6)" 한 줄을 더한다.
- 에이전트 `verify_grid`도 이 결과를 그대로 쓴다(코드 변경 없음).

## 7. 이름·문구 바꾸기(§0.2 전부)
- 4번 이름은 **"4. 해석 계획"**이다(미결 §13-1). 하위 탭은 "최적화"·"가상검증"이다.
  - 문서·문구에서 4번 최적화 화면을 가리킬 때는 "4. 해석 계획 › 최적화"로 쓴다.
  - "단독 Stage 실행"은 "[선택 Stage만 실행]"으로 쓴다.
  - "설계안 비교"(6번)는 "4. 해석 계획 › 가상검증"으로 쓴다.
- 고칠 곳별 내용:
  - `main_window.py:1` 독스트링: "6탭(…·해석 계획·…) + 4·5·6번 하위 탭 [최적화 | 가상검증] 연동".
  - `show_run` 독스트링.
  - `auto_page.py:2, 35`.
  - `stage_page.py` 모듈 독스트링(최적화·가상검증 하위 탭, [선택 Stage만 실행]).
  - `stage_pick.py:1`.
  - `test_data_page.py:116`: "피팅 = 4. 해석 계획 › 최적화의 Stage가 맞추는 케이스, 검증 = … (가상검증은 역할과 관계없이 케이스를 고릅니다)".
  - `scatter_panel.py:242`: "4. 해석 계획 › 최적화에서".
  - `report_page.py:1-2`.
- MCP instructions(`mcp_server.py:54-57`):
  - 한국어: "앱 흐름(탭): 1. 환경 → 2. 모델(PKG·시험 레시피 확정) → 3. 시험 케이스·데이터 → 4. 해석 계획(하위 탭 최적화 | 가상검증) → 5. 실행·진행 상황 → 6. 결과·리포트."
  - 영어: "4 Analysis plan (Optimize | Virtual verify)".
  - 한 줄 추가: "가상검증: verify_grid(저장된 설정 미리보기) → verify_submit → run_wait → verify_grid(run_id). 설정 편집은 GUI 4 › 가상검증."
  - `test_agent_schema_export.py:94`의 탭 목록을 "4. 해석 계획"으로 바꾼다. toolset 버전은 그대로다.
- 문서:
  - `README.md:17`: 작업 순서에 4번 이름과 가상검증 한 줄을 넣는다.
  - `docs/HANDOVER.md` §4.1 4·5·6행, 141, 155.
  - `docs/CURRENT_VERSION.md` §4 4·5·6번.
  - `docs/decisions.md`에 새 기록: 12-15 최종 구조·12-18 V2a·이름 결정.
  - `docs/contracts/README.md` 표에 이 문서 행.
  - `tools/capture_screenshots.py` 독스트링 04·08f 제목.

## 8. V2b — 재료카드 라이브러리에 등록·가상검증 리포트(두 번째 PR)
### 8.1 6 › 최적화 [재료카드 라이브러리에 등록]
- 지금 사실:
  - 발행(`PublishService.publish`, `publish_service.py:255-262`)은 승인됐을 때만 `runs/<id>/publish/material.k`(값 카드: MAT_024 경화식 `$# matfit-hr`·MAT_001 + ADD_EROSION, 재료 제목 = 재료 키)를 쓴다. 매니페스트에 decision_id·파일 sha가 남는다.
  - 전역 라이브러리(`MaterialCardLibrary`)는 경로만 받는다(`commit(path, …)`, `material_card_library.py:240-264`). 승인 실행에서 등록하는 경로는 없다.
- 백엔드 보탬(가장 작게):
  1. `MaterialCardLibrary.commit_data(data: bytes, source_file: str, unit_system=REQUIRED_UNIT_SYSTEM, picks=None) -> tuple[CardEntry, ...]`. 지금 `commit`은 `commit_data(path.read_bytes(), path.name, …)`가 된다(`_parse`를 바이트 판으로 나눔, 동작·바이트 불변).
  2. `MaterialCardLibrary.register_approved(data: bytes, run_id: str) -> tuple[CardEntry, ...]` = `commit_data(data, f"최적화 승인 {run_id}", picks=모든 MID)`.
     - 새 항목 이름 = `"<재료 제목>_fit_<MMDD>"`(run_id 날짜, `check_card_name` 통과).
     - 같은 내용은 같은 card_id라 다시 눌러도 하나다(`_store` 규칙: 이미 있으면 이름·메모 유지, 숨김이면 다시 보임).
     - 출처 칸은 `"최적화 승인 run-… (MID n)"`이다(45b 'emc_fit_1214' 행).
  3. `ApprovalService.approved_card(run_id) -> ApprovedCard(run_id, decision_id, data: bytes)`. 검사는 `LocalMaterialLibrary.register_approved`(local_library.py:247-262)와 같다.
     - 최신 결정이 approved이고, 그 result_hash가 지금 `frozen_result.json` sha와 같아야 한다.
     - `publish/manifest.json`의 decision_id가 최신 결정과 같고 `publish/material.k` 항목이 있어야 하며, 그 sha로 읽는다.
     - 어긋나면 APPROVAL_DENIED("승인 뒤 내보낸 물성 카드가 없습니다 — [승인] 뒤 [물성 카드 내보내기]를 먼저 누르세요").
- 화면(ReportPage '검토·승인' 카드):
  - [물성 카드 내보내기] 줄 아래 오른쪽 정렬로 `register_btn` "재료카드 라이브러리에 등록"을 둔다.
  - 켜짐: `approval_state == "approved"`이고 `report_paths(...).material_card`가 있고 `app.material_cards`가 있을 때. 툴팁 "승인 뒤 내보낸 물성 카드(material.k)를 재료마다 1. 환경 › 재료카드 라이브러리에 값 카드로 등록합니다. 같은 내용은 한 항목입니다."
  - 누르면 `approval_service.approved_card(rid)` → `material_cards.register_approved(card.data, rid)`.
    - 성공 `message`: "재료카드 라이브러리에 등록: emc_fit_1214, die_fit_1214 — 2. 모델 › PKG 재료카드 칸이나 4 › 가상검증 설계안에서 고를 수 있습니다."
    - 그다음 `cards_registered` 신호를 낸다. MainWindow가 `env.material_cards.refresh()`와 `model.refresh_card_names`를 부른다.
- 에이전트: 등록 도구는 만들지 않는다(승인·발행은 사람 일, R3).

### 8.2 6 › 가상검증 [리포트 열기]
- `ReportRenderer`에 `render_verify(result: "VerifyRunResult", curves: Mapping[str, Sequence["CellCurve"]], target: WorkspaceRef) -> Sequence[ArtifactRef]`를 더한다. `HtmlReportRenderer`는 S9 `_study_html`의 틀(`_head`·`_table`·`_plot_svg`·`_VARIANT_COLORS`)을 재사용한다.
  - 내용: 머리(실행 label·프로필·solver·demo 띠), 설계안 표(PKG·쓴 카드 이름·출처·sha 8자), 케이스마다 지표 표(설계안 행: 지표·시험·차이)와 겹친 곡선 SVG(시험 회색 점선), 제외 목록(사유).
  - 결과: `runs/<id>/verify/report.html`. 시각·run_id 없이 결정적이다(같은 result → 같은 바이트).
- `VerifyService.__init__`에 선택 인자 `renderer: ReportRenderer | None = None`(bootstrap이 넘김)을 더한다.
  - `VerifyService.report(run_id) -> ArtifactRef`: result.json이 없으면 INVALID_STATE, renderer가 없으면 NOT_FOUND. 부를 때마다 다시 쓴다(바이트 같음).
- 화면: `run_combo` 줄 오른쪽 `open_btn` "리포트 열기"(result가 있을 때 켬) → `verify.report(rid)` → `QDesktopServices.openUrl`.

## 9. 시험·캡처
공용 고정 자료: `tests/integration/test_verify_run.py`의 모듈 프로젝트 빌더(템플릿 `chit_impact` + PKG B, 굽힘 방법 2조건 A·B 확정, CHIT 방법 A만 확정, 합성 데이터 케이스, 값·원본 합성 카드)를 `tests/fixtures/verify_project.py`로 옮긴다. 통합 시험과 UI 시험이 같이 쓴다(통합 시험 동작 불변).

### 9.1 V2a — `tests/ui/test_verify_ui.py`(새, offscreen, Mock 솔버)
1. 구조:
   - 탭 제목 6개(4번 "4. 해석 계획").
   - stage·monitor·report마다 `mode_tabs` 글이 `["최적화", "가상검증"]`이다. 그 페이지 안에 다른 `QTabWidget`이 없다(`findChildren`, mode_tabs 제외 0).
   - 연동: `stage.mode_tabs`를 가상검증으로 바꾸면 `win.mode == "verify"`이고 monitor·report도 바뀐다. report에서 되돌리면 셋 다 최적화로 돌아간다.
   - 4번 탭에 '단독 Stage 실행'이 없고 `pages`에 "fit"이 없다.
2. [선택 Stage만 실행]:
   - 행 선택 전에는 꺼져 있다.
   - static_fit 행을 고르고 누르면 `recipes/_fit_static_fit.yaml`에 그 Stage만 있고(다른 Stage·validation 없음) 실행이 생긴다. 창은 5번 › 최적화이고 그 실행이 골라져 있다.
   - 앞 Stage Lock 참조 행이면 꺼져 있고 툴팁이 있다.
   - 단독 레시피 검증 오류(예: 케이스 비움)는 검사 카드에 나오고 실행은 없다.
   - 워커 연결(`_FakeLauncher` 호출 수)은 지금 `test_pages_request_worker_through_run_service`를 이 버튼으로 바꾼다.
3. 4 › 가상검증 불러오기:
   - 기본 설정(base + 연결 케이스)이 보인다.
   - 재료 표 행 = PKG 재료 키이고, PKG 기본 칸 글은 카드 이름 또는 "직접 입력"이다.
   - `wait_preview()` 뒤 `count_label`·해석 칸이 `verify.preview(study)`의 수와 같다.
4. 설계안 편집:
   - [+ 설계안] → v2·"설계안 2". PKG를 B로 바꾸면 덮어쓰기 정리 메시지가 나온다.
   - `run_pick` 훅(가짜 창: apply + 값 카드)으로 emc를 덮어쓰면 이 설계안 칸 = 카드 이름 + 칩이고 재료 칸 = "emc ← <이름>"이다.
   - clear면 "기본과 같음"이다. library면 1. 환경 › 재료카드 라이브러리로 간다.
   - label을 키 입력으로 고친다(중복이면 되돌림 + 사유, 정상이면 저장).
5. 조합 표시:
   - B의 CHIT 케이스 칸에 "⚠ 미확정"과 링크가 있다.
   - 링크를 누르면 2. 모델 › 소형충격 › 조합 현황의 (chit_m, B) 칸이 골라진다(`show_combo`).
   - 해석 칸이 "n (1 제외)"이고 `count_label`의 제외 수가 맞다.
6. 자동 저장·오류:
   - 편집 뒤 `wait_preview` → `verify/study.json` = `normalized(panel.study())`이다.
   - 케이스를 모두 끄면 저장하지 않고 `issues_label`에 사유가 나오며 `run_btn`이 꺼진다.
   - project.json 바이트는 그대로다.
7. 실행 흐름:
   - [가상검증 실행]을 누르면 run_mode가 verify인 실행이 생긴다. `win.mode == "verify"`이고 5번 탭에서 그 실행이 골라져 있다.
   - 워커 스레드(`run_once`)가 끝나면 격자 칸은 ok·excluded이고 ok 칸 둘째 줄에 머리 지표가 있다.
   - 칸을 고르면 로그 첫 줄에 STAGE_STARTED 재료 줄이 있다.
   - 6번 › 가상검증:
     - 그 실행이 골라져 있다.
     - 표 행 = 케이스 × 설계안이고 제외 행 "제외(미확정)"이 있다.
     - 데이터 케이스에 시험 최대·차이가 있고, 굽힘 행에 초기 강성, 충격 행은 "—"이다.
     - 곡선은 ok 설계안 수 + 시험 1개이고 시험은 점선이다(`plotted()`).
8. 목록 거름: 5 › 최적화 `auto.run_ids()`와 6 › 최적화 `run_combo`에 verify 실행이 없다. 5 › 가상검증 목록에는 recipe·model_only 실행이 없다.
9. 취소·재개:
   - Mock `on_submit` 훅으로 취소하면 CANCELLED이고 [재개]가 켜진다.
   - 누르면 requeue되고 다시 돌리면 SUCCEEDED이며 격자가 모두 ok다.
10. 1번: 카드 종류 표에 '가상검증' 열이 있다. 상세에 가상검증 칩이 있다. 덮어쓰기에 쓴 카드의 쓰임 칸에 "가상검증: <label>"이 있다.
11. 6번 옛 탭: `report.mode_tabs` 글 `["최적화", "가상검증"]`, `library`·`study` 속성 없음, `ap_pkg_matfit.ui.pages.library_page` import 실패.
12. 1280×720: `win.resize(1280, 720)`에서 4 › 최적화, 4 › 가상검증, 5 › 가상검증, 6 › 가상검증마다 확인한다.
    - 페이지 스크롤(`pageScroll`)의 가로 스크롤바가 안 보인다.
    - `run_stage_btn`·`run_btn`·`cancel_btn`·`resume_btn` 폭이 sizeHint 이상이다.
    - `ensureWidgetVisible(run_btn)` 뒤 run_btn이 보인다.
13. `CardPickDialog`: 두 문맥 모두 '가져오기'가 든 버튼이 없다. verify 문맥의 clear 글은 "기본과 같음"이다. PKG 문맥 글·동작은 그대로다(기존 시험 통과).

### 9.2 V2a — 단위·통합
- `tests/unit/test_verify_view.py`(Qt 없음, `ui/verify_model.py`):
  - `run_labels`(날짜별 순번).
  - `cell_lines`·`cell_tone`(모든 state).
  - `force_text`(N/kN 경계), `load_text`.
  - `material_summary`, `runs_text`, `count_text`.
  - `result_rows`(제외·설계안 오류·충격 행).
  - 편집 함수: v<n> 번호, 덮어쓰기 정리, 케이스 순서, 원본 불변.
- `tests/integration/test_verify_run.py` 추가:
  - **G1**: `license_busy_polls`로 한 칸이 라이선스 대기일 때 취소 → CANCELLED. 그 칸 `grid` state는 result.json 칸 status(cancelled 또는 not_run)이고 `waiting_license`가 아니다.
  - **G2**: 두 칸에 `fail_jobs` → COMPLETED_WITH_WARNINGS. `max_parallel_jobs=1`로 재개하고 첫 제출 훅에서 취소한다. 다시 제출되지 않은 둘째 칸이 result.json `cancelled` = grid `cancelled`다(예전 failed 파일이 남아 있어도).
  - 끝나지 않은 실행의 격자 규칙 불변(기존 §7-10·11 통과). 에이전트 `verify_grid`도 같은 state.
- 문구 가드 `tests/unit/test_ui_tab_names.py`(새): `ui/**`·`agent/mcp_server.py`·`README.md`에 "최적화 계획"·"단독 Stage 실행"·"설계안 비교 카드"가 없다.
- 기존 시험 고침(§0.2 목록): 탭 제목, `pages["fit"]` 단정, FitPage 시험 2개를 [선택 Stage만 실행]으로, S9 화면 시험 삭제, report 하위 탭 단정, MCP 탭 단정.
- 완료 기준: unit·integration·ui 전체가 기존 실패 외 0이고, `test_layering`·`test_module_independence` 통과.

### 9.3 V2b
- `commit`(경로) 결과·card.json 바이트가 이 PR 전과 같다(기존 L1 시험 통과). `commit_data` = `commit`.
- 등록:
  - 승인·발행한 실행에서 `register_approved` → 재료마다 값 카드, 이름 `<m>_fit_<MMDD>`, 출처 "최적화 승인 <run>".
  - 두 번 불러도 항목 수가 같다.
  - 보류·반려 뒤, 발행 전, 결정 뒤 결과 해시가 바뀐 경우는 APPROVAL_DENIED.
  - UI: 발행 전에는 꺼져 있다. 누르면 1번 목록과 2번 카드 고르기 창에 새 카드가 있다.
- 리포트:
  - `verify.report(rid)`를 두 번 부르면 바이트가 같다.
  - 설계안 label·케이스·제외 사유·demo 띠가 들어 있다. 실행 중이면 INVALID_STATE다.
  - UI [리포트 열기]는 result가 있을 때만 켜지고 `QDesktopServices.openUrl`(monkeypatch)을 부른다.

### 9.4 캡처(`tools/capture_screenshots.py`, `MATFIT_CAPTURE_ONLY=verify`, 1280×720, 머리글 프로젝트 폴더는 예시 경로)
- 결과는 `/mnt/project-files/shots/material-verify/`(끝에 `/`)에 복사한다.
- V2a 장면:
  - `47a_plan_optimize`(4 › 최적화, 행 선택 + [선택 Stage만 실행])
  - `47b_plan_verify`(설계안 3: 기본 / emc 덮어쓰기 / PKG B, 케이스 ⚠ + 링크, 해석 n회)
  - `47c_verify_card_pick`(가상검증 문맥 카드 고르기 창)
  - `47d_run_verify_running`(격자 실행 중 + 잡 로그)
  - `47e_run_verify_done`
  - `47f_result_verify`(표 + 곡선)
  - `47g_run_optimize_list`(5 › 최적화, verify 없음)
  - `47h_env_library_verify_column`
- V2b 장면: `47i_report_register`(등록 뒤 메시지), `47j_env_library_registered`.
- 11c 장면은 지운다.

## 10. 범위 밖
- 설계안 편집 에이전트 도구(`verify_study_get/set`). 지금은 화면이 자동 저장한 설정을 `verify_submit`이 돌린다.
- 체크 안 한 케이스의 조합 상태 표시.
- 실행 중 칸의 해석 시각 진행("t = 6.2 / 10 ms", 솔버 진행 판독 필요).
- 모드 선택을 다음 실행까지 기억하기.
- 여러 이름 붙은 스터디, 설계안별 직접 입력 값, 파라미터 스윕.
- S9 백엔드·CLI(`study run`·`library`)·`App.library` 삭제(다음 정리 PR에서 쓰임을 보고 정함).
- `RecipePicker`에서 `_fit_*.yaml` 숨기기.

## 11. 위험
1. EventBridge는 한 실행만 감시한다. 보이지 않는 모드의 실행은 모드를 바꿀 때 따라잡는다(`_seen_seq`). 두 모드 실행을 동시에 실시간으로 보지는 않는다.
2. 미리보기 배경 스레드:
   - 창을 닫을 때 `MainWindow.shutdown`의 QThread 대기 규칙이 처리한다(부모 = 패널).
   - 칸이 200개 가까우면 계산이 수 초 걸린다. 400 ms 디바운스 + 늦은 결과 버림으로 막는다.
3. 큰 PR이라 둘로 나눈다(§12). V2a와 V2b 사이에는 6번 화면에서 승인 결과를 라이브러리에 넣는 경로가 없다(CLI만).
4. 1280×720에서 4 › 가상검증은 세로로 길다. 바깥 스크롤로 내려야 [가상검증 실행]이 보인다(§9.1-12가 막힘 없음을 단정).

## 12. 나누기·순서
- **PR V2a(먼저, 브랜치 `feat/verify-ui`)**: §1~§7 + §9.1·§9.2·§9.4 V2a 장면.
  - 커밋 순서:
    1. `ui/modes.py` + MainWindow 연동 + 이름
    2. 4 › 최적화 [선택 Stage만 실행]·FitPage 삭제
    3. `verify_model.py` + 4 › 가상검증
    4. 5 › 가상검증·목록 거름
    5. 6 › 가상검증·옛 탭 삭제
    6. 격자 수정(G1·G2)
    7. 1번 가상검증 열·칩
    8. 문구·문서·MCP·캡처
  - 사내 시험 가능한 최소 단위: 가상검증 설정 → 실행 → 진행 → 결과가 화면에서 끝까지 된다.
- **PR V2b(다음)**: §8 + §9.3 + 47i·47j. V2a 병합 뒤 main에서 새 브랜치를 딴다. 백엔드 보탬(`commit_data`·`register_approved`·`approved_card`·`render_verify`·`VerifyService.report`)과 ReportPage·VerifyResultPanel 버튼 두 개다.

## 13. 미결 질문(권장 기본값으로 구현)
1. 4번 탭 이름: 사용자 글은 "해석 실행계획"이었고 목업 합의는 "4. 해석 계획"이다. **기본 = "4. 해석 계획"**(목업·45a 그대로, 하위 탭 최적화·가상검증 모두 '해석 계획'의 한 종류).
2. 가상검증 설정 저장 시점: 목업 문구는 "실행할 때 자동 저장"이다. **기본 = 바꾸고 400 ms 뒤에도 조용히 저장(구조 오류 없을 때) + 실행 때 저장**. 창을 닫아도 편집이 남고, 에이전트 `verify_submit`·1번 쓰임 표시가 화면과 같은 설정을 본다.
3. 6 › 가상검증 [리포트 열기]: **기본 = V2b에서 S9 렌더러 틀을 재사용한 단순 HTML**(표 + 케이스별 겹친 곡선 SVG + 제외 사유). V2a에는 버튼이 없다(빈 버튼을 두지 않음).

## 14. § 보완(V2a 구현에서 정한 것 — 코드 기준)
- §3.1 오른쪽 카드 '필요 없는 것' 글은 "4 › 최적화의 Stage·최적화 실행·승인·Lock. …"이다. 계약 글 "최적화 계획(Stage)"은 §9.2 문구 가드("최적화 계획" 금지)와 부딪혀 가드를 따른다.
- §3.2 이름 칸 편집 확정(Enter)은 편집기 처리가 끝난 뒤(0 ms 타이머) `set_label`로 반영한다. 표를 다시 채우면 편집기가 지워져 그 자리에서 반영하면 Qt가 중단된다.
- §5.2 6 › 가상검증 나눔은 늘 1 : 1(stretch)이지만 처음 크기는 표 800 : 곡선 440이다. 곡선 그림의 크기 힌트가 커서 그냥 두면 표가 최소 폭(360)까지 밀려 1280 폭에서 7열이 가로 스크롤된다. 숫자 열 폭 상한(최대 하중·시험 최대·차이 84, 케이스 140, 설계안 130)을 둔다. 상태 칸("실패 <code>")이 줄임표 없이 보이게 표 쪽을 넓게 둔다.
- §5.2 상태 칸 제외 사유는 목업 45h대로 짧게 "제외(미확정)"이다(`short_reason(..., compact=True)`). 5 › 가상검증 격자 둘째 줄은 §4.2 표대로 "조합 미확정"이다.
- §1.4 가상검증 실행을 감시하면(`watch_run`) 6 › 가상검증도 그 실행을 고른다(끝나기 전에는 "실행이 끝나면…" 안내, 끝나면 표·곡선). 최적화 실행이 6 › 최적화에서 골라지는 것과 같다.
- §9 공용 고정 자료는 `tests/fixtures/verify_project.py`의 `verify_template(base)`·`copy_env(tpl, tmp_path, monkeypatch)`·`study_of`이고, 두 시험 모듈이 각자 모듈 고정 자료로 감싼다.
- §9.1-4 공용 자료의 PKG B는 PKG A와 재료 키가 같아(die·emc) B로 바꾸면 덮어쓰기가 남는다. 덮어쓰기 정리 메시지는 시험에서 재료 키가 다른 PKG(`pkg_mini`: die·sub)를 더해 확인한다. 이름 키 입력은 QTest가 ASCII만 쳐서 "EMC C"로 시험한다.
- §9.1-9 취소 시험은 Mock `on_submit` 첫 제출에서 취소, §9.2 G1은 라이선스 대기 sleep 중 취소로 시나리오를 만든다(다시 제출하는 순간에는 잡 행이 이미 starting이다).
- §9.2 S9 화면 시험 `test_package_import_panel.py::test_study_panel_variant_package_combo`는 화면(`StudyPanel`)과 함께 지웠다. 설계안별 PKG는 `test_verify_ui.py`가 본다(S9 백엔드 시험 `test_design_study_packages.py`는 그대로).
- §1.2 하위 탭(`ModeTabs`)은 안 보이는 탭의 크기 정책을 Ignored로 둔다. 그냥 두면 가상검증 탭이 최적화 탭의 최소 높이를 물려받아 1280×720에서 페이지가 세로로 스크롤된다(보이는 탭은 원래 정책 그대로).
- §3 4 › 가상검증 오른쪽 안내 카드(폭 280 고정)는 나눔막대 없이 가로 배치다. 나눔막대에 두면 고정 폭 칸 옆에 빈 틈이 남는다. 빈 안내 줄(검사·참고·메시지)은 글이 없으면 숨긴다.
- §4.2 5 › 가상검증 처음 나눔은 목록 560 : 격자 720이고 '상태' 열 폭 상한은 118(긴 상태는 줄임표 + 툴팁)이다. 1280 폭에서 5열이 가로 스크롤 없이 들어간다. 실행 요약(`on_summary`)이 목록 행의 상태와 '진행'(done/planned)을 같이 고친다.
- §5.4 1번 '종류' 표는 열 폭 상한(판정 280, PKG 재료 표 170, 최적화 150, 툴팁에 전체 글)을 둔다. '가상검증' 열이 늘어 1280 폭에서 가로 스크롤이 생겼기 때문이다. 상세의 쓰임 칩 두 개(최적화·가상검증)는 한 줄에 하나씩 둔다(오른쪽 칸이 좁아도 잘리지 않음).
- §9.4 47b는 720 높이에 다 들어가지 않아 두 장이다: `47b_plan_verify`(하위 탭 ~ 설계안·재료), `47b_plan_verify_cases`(케이스 ⚠ + 링크, 해석 n회). 47g의 5 › 최적화 실행 목록 가로 스크롤과 47h 값 표 1 px 가로 스크롤은 기존 화면(RunPanel 최소 폭 약 930 px, 단계 18 L2 값 표) 그대로라 캡처 검사에서 봐준다.
- §1.4 가상검증 실행의 상태 표시줄 한 줄은 `VerifyRunsPanel.summary_text`("v-MMDD-nn · 가상검증: <상태> · 진행 d/p · 설계안 <이름>")다. 실행 요약의 `stage_id`는 가상검증에서 설계안 ID라 최적화처럼 "단계 v2"로 쓰지 않는다. 최적화 실행은 지금 글 그대로다.
- §3.2 미리보기가 오류로 끝나면 설계안 '해석' 칸과 케이스 '조합 확정' 칸도 "—"로 돌린다(옛 수를 남기지 않음). 오류 글은 `issues_label`, 자동 저장은 하지 않는다.
- §13-2 창을 닫거나(프로젝트 전환 포함) 저장 설정을 다시 읽기(`reload`) 전에 아직 저장 안 된 편집(400 ms 디바운스·배경 미리보기 대기 중)은 미리보기를 기다리지 않고 화면 스레드에서 바로 저장한다(`VerifyPlanPanel.flush`, 닫기는 `MainWindow.shutdown`이 부름). 검사는 `save_study`의 `check`(구조 검사 + 프로젝트 대조)라 오류 설정은 쓰지 않고, 미리보기 컴파일은 하지 않는다. 닫은 뒤 끝나는 배경 미리보기는 저장도 새 미리보기도 하지 않는다.

## 15. § 보완(V2b 구현에서 정한 것 — 코드 기준)
- §8.1 등록은 "재료마다 값 카드"가 아니라 가져오기 판정 그대로다(단계 18 §2: 손실 없이 값으로 못 바꾸는 재료는 원본 카드). 발행본의 탄성 + 침식 재료(MAT_001 + ADD_EROSION, 데모의 emc)는 단계 27부터 값 카드(mode auto)다(stage27 §3.2 — 그 전에는 "탄성 카드의 침식 값은 값 카드로 바꾸지 않음" 규칙으로 원본 카드였다). 단계 27 결정 1부터 승인 물성(정적·동적 E 등)을 card.json `fit_values`로 함께 보관한다(stage27 §7). 성공 메시지는 그 이름 뒤에 " (원본 카드)"를 붙이고, 툴팁은 "…재료마다 … 값 카드로 등록합니다(값으로 손실 없이 못 바꾸는 재료는 원본 카드). 같은 내용은 한 항목입니다."이다. MAT_024 경화식 재료는 값 카드다.
- §8.1 `register_approved`는 run_id 형식(`run-YYYYMMDDTHHMMSSZ-…`)이 아니거나 카드에 재료가 없으면 INVALID_INPUT이다. 재료 제목이 비면 가져오기 기본 이름에 `_fit_<MMDD>`를 붙인다.
- §8.1 `approved_card`는 계약 검사에 둘을 더 한다. ① 단계 22 K1 물리 타당성 UNPHYSICAL이면 APPROVAL_DENIED "물리 타당성: 물리적으로 불가능한 값은 재료카드 라이브러리에 등록할 수 없습니다(<키>)"(화면 버튼도 꺼지고 툴팁·아래 줄에 같은 사유). ② 발행 뒤 `material.k`가 바뀌면(매니페스트 sha 불일치) APPROVAL_DENIED. 거부 글은 계약 문구 뒤 괄호에 사유(승인 결정 없음 / 최신 결정 <판정> / 결정 뒤 결과가 바뀜 / 내보내기 전 / 내보낸 뒤 material.k가 바뀜)를 붙인다. 오류는 모두 아래 한 줄(위험 색)이고 창은 띄우지 않는다.
- §8.2 리포트 머리에는 실행 label(v-MMDD-nn)을 쓰지 않는다. label은 run_id에서 나와 "시각·run_id 없이 결정적" 조건과 부딪힌다. 대신 프로필·solver·계획 해시 8자·설정(study) 해시 8자와 설계안 × 케이스·해석·완료·실패/취소/미실행·제외 수를 쓴다.
- §8.2 케이스 지표 표 열은 설계안·상태·지표·단위·해석·시험·차이이고 값은 유효 숫자 4자리다. 표 옆에 겹친 곡선을 두고(폭이 모자라면 아래로) 그림 설명은 "설계안 = 실선, 시험 = 회색 점선"이다. 제외 칸은 끝에 따로 표로 둔다.
- §8.2 `report()`는 result가 없을 때뿐 아니라 실행이 아직 끝나지 않았을 때도 INVALID_STATE "가상검증 결과가 아직 없다 — 실행이 끝나면 리포트를 만들 수 있다(진행은 5번 › 가상검증)"다(§9.3 "실행 중이면 INVALID_STATE"). [리포트 열기]도 result가 있고 실행이 끝났을 때만 켜진다.
- §8.2 [리포트 열기]는 배경 작업(`BackgroundTask`)으로 렌더한다(큰 리포트에서 화면 멈춤 없음, 그동안 "리포트 만드는 중…"으로 꺼짐). 성공하면 아래 줄 "리포트를 열었습니다: runs/<id>/verify/report.html"(프로젝트 기준, 전체 경로는 툴팁), 실패는 위험 색 한 줄이다. 버튼 세로 여백은 콤보와 같다(5 px). 실행 줄이 높아지면 1280×720에서 표에 세로 스크롤이 생겨 상태 칸이 잘린다.
- §9.4 V2b 캡처에 `47k_result_verify_report`(6 › 가상검증 [리포트 열기] 뒤)와 `47l_verify_report_html`(렌더된 report.html, headless Chromium)을 더한다. 47i·47j는 최적화 실행이 있어야 해서 데모 프로젝트(Mock 최적화 → 승인 → 내보내기 → 등록)로 만든다. 복사 위치는 V2a 캡처와 같은 `/mnt/project-files/shots/verify-ui/`다.
- §8.1 등록(`commit_data`, 가져오기 `commit`도 같다)은 쓰기 전에 고른 재료를 모두 읽기만으로 확인한다. 같은 card_id 폴더에 다른 `card.k`, 다른 내용을 가리키는 손상된 `card.json`, 쓸 자리에 파일·폴더가 아닌 것 중 하나라도 있으면 아무것도 쓰지 않는다(`.tmp-*`도 없음). 오류 한 줄은 "재료 N개 중 M개를 등록할 수 없어 아무것도 등록하지 않았다 — <이름>(MID n): <사유>; …"로 막힌 재료를 모두 쓴다(재료가 하나면 예전 오류 그대로). 같은 내용은 그대로 둔다(다시 눌러도 바이트·항목 수 같음, 성공 메시지).
- §8.1 확인 뒤에도 쓰기가 도중에 실패하면(I/O) `PartialCommitError`(`written` = 그때까지 등록한 항목)다. 화면은 경고 색 한 줄 "재료카드 일부만 등록했다: <이름> — <이름>(MID n)에서 쓰기 실패: <사유>"를 쓰고 `cards_registered`를 내 1. 환경 목록을 다시 읽는다. 다시 누르면 나머지가 채워진다.
- §8.1 [재료카드 라이브러리에 등록]은 배경 작업(`BackgroundTask`)으로 `approved_card`(K1 포함)와 라이브러리 쓰기를 한다. 그동안 버튼은 꺼지고 아래 줄은 "등록하는 중…"이다. 끝나면 결과 한 줄이다. `register_cards()`는 시작했으면 True이고 결과는 `registered`, 기다리기는 `wait_register()`다(시험·캡처).
- 단계 23(쉬운 말) 병합 뒤 V2b 문구: '발행' → '내보내기', '비물리' → '물리적으로 불가능한 값'. 오류 한 줄은 `describe_error`의 `표시명: 메시지 (CODE)` 꼴이다(도중 쓰기 실패는 "프로그램 내부 오류: 재료카드 일부만 등록했다: … (INTERNAL)"). 가상검증 리포트의 제외 사유 짧은 이름은 화면(`short_reason`)과 같다(PKG 미확정 · 다시 확정 필요 · 확정 모델이 없는 시험 · 모델 생성 오류 · 카드 · 재료 · 조건 없음). 설계안 표 머리는 '재료 이름'·'파일 식별값'이고 머리 줄의 '프로필'은 '솔버 실행 설정'이다.
- 단계 24 도움말: `features.yaml`에 `ReportPage.register_btn`(6번 '승인·내보내기')과 `VerifyResultPanel.open_btn`(6번 '가상검증 결과')을 둔다. 둘 다 `hide_own`(버튼 툴팁이 설명과 같음, 꺼졌을 때의 이유는 그대로 보임).
