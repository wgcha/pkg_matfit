# 단계 22 — 재료 지식 카탈로그·물리 타당성 가드·재료 추천·변수 선택·피팅 이력·에이전트 도구 (K1~K5)

설계 초안: "재료 지식·물리 타당성 설계 초안"(2026-12-18 사용자 승인, "K1부터 K5까지 연속 진행"). 이 계약은 K1~K5 구현 기준이고, K6(백테스트)·K7(문서 검색)은 §12에 개요만 둔다. PR은 하나씩, 병합은 사용자 확인 뒤.

목적: 최적화기가 수렴했다는 이유만으로 물리적으로 말이 안 되는 값(예: 문헌 범위가 수십 GPa인 EMC 탄성계수가 100 GPa를 넘는 값)을 사용자가 확정·승인·발행하지 않게 한다. **1순위는 K1 가드**이고, 에이전트·CLI 없이 GUI만 쓰는 사용자도 같은 보호를 받아야 한다.

공통 규칙(README §2·§3 그대로): 단위 ton-mm-s(응력 MPa, 밀도 t/mm³), 화면 문구 한국어, 새 의존성 없음(numpy·pyyaml·jsonschema·표준 라이브러리 `difflib`만, scipy 금지), 새 manifest·계획 필드는 `OMIT_DEFAULT`(예전 프로젝트의 해시·덱 바이트 불변). 공개 저장소: 사내 값·품번·경로·호스트 이름을 저장소에 넣지 않는다(예시는 `<사내값>`). 화면 원칙: 꼭 필요한 버튼만 — 새 버튼은 PKG 재료 표의 **[재료 추천]**과 피팅 키 창의 **[변수 추천]** 둘뿐이다(그 밖에는 가드 표시와 에이전트 제안 알림 띠).

## 0. 근거로 삼은 코드 사실 (main, 2026-12-18 확인)
- 재료 모델: `domain/materials.py:ParameterSpec(name, unit, lower, upper, default, role, optional, description, bound_rule "ratio"|"fraction", initial_from, scale_kind "modulus"|"strength"|"failure_strain"|"")`. 모델은 `plugins/materials/plastic_erosion.py`의 `plastic_erosion@1` 하나(`rho`·`nu`·`static_e`·`sigma_y`·`etan`·`dynamic_e`(initial_from `static_e`)·`tens_stress`·`tens_strain`·`comp_pressure`·`comp_strain`·`swift_*`·`hs_*`·`hs_weight`·`curve_eps_max`). 경화 형식은 파라미터가 아니라 **어떤 파라미터가 있느냐**로 정해진다(`domain/hardening.py:law_from_params`, `SWIFT_KEYS`·`HS_KEYS`·`WEIGHT_KEY`). 층 모드 `_MODES = ("auto","elastic","plastic","plastic_erosion","card")`.
- 탐색 범위: `domain/search_bounds.py:key_bounds(spec, initial, manual, limit)` — 자동 ×0.5~2(로그, `AUTO_RATIO = 2`)·분율 ±0.3, `effective_limits` = 모델 ∩ 절대 한계, `check_limit`·`check_bounds`(초기값이 절대 한계 밖이면 오류), `limit_side`. `KeyBounds(lower, upper, initial, source, log, hard_lower, hard_upper, limit)`, `SOURCE_KO`.
- 프로젝트: `application/project_service.py:ProjectManifest`(… `search_bounds`, `bounds_auto`·`search_limits`·`material_cards`는 OMIT_DEFAULT), `ProjectManifest.key_bounds(key, spec)`, `ProjectService.update_baseline·set_search_bounds(전체 교체)·set_search_limits(전체 교체)·fit_key_options·apply_material_card·manifest_hash·dataset_curves`. `FitKeyOption(key, unit, lower, upper, description, has_baseline, role, reason, bounds_source)`.
- 계획: `application/recipe_compiler.py:StagePlan(… search, lock_output, result_dir = "results/stage<i>", lock_confirmation "auto"|"manual")`, `RunPlan(… verify_profile·continuation·raw_cards OMIT_DEFAULT)` + `plan_hash`. 컴파일러가 키마다 `self._project.key_bounds(k, spec)` → `check_bounds` → `limit_side`로 `SearchSpace.limited`. 경고는 `RecipeCompiler.warnings`(Issue severity "warning") → `RunService.last_warnings`.
- `domain/optimization.py:SearchSpace(keys, lower, upper, units, hard_lower, hard_upper, initial·log_scale·sources·kinds·limited OMIT_DEFAULT)`.
- 실행·Lock: `application/run_service.py:RunService(registry, files, store, catalog, recipes, project_service, clock, default_profile, launcher, project_root, links)`, `_compile`·`_continue_plan` 둘 다 지금 프로젝트로 `RecipeCompiler`를 만든다. `confirm_lock(run_id, stage_id, reviewer, note="")` → `locks/<stage>.confirmed.json {stage_id, lock_id, sha256, reviewer, note, time_utc}` + `LOCK_CONFIRMED`. `StageRow(stage_id, index, wave, kind, test_id, lock_confirmation, max_evaluations)`.
- 파이프라인: `application/pipeline.py:manual_lock_stages(plan, wave)`(fit + manual + lock_output)만 기다린다. **Wave 경계에서 다음 Wave가 있을 때만** 멈춘다(`_unconfirmed_locks`·`_await_lock`). `_finish_fit`가 `stage_result.json`·`evaluations.json`·`best_curves.csv`·`gate.json`·`locked_material.json`을 쓰고 `GATE_DECIDED`·`LOCK_WRITTEN`·`STAGE_FINISHED`를 남긴다. `frozen_result.json`이 결과 해시 기준.
- 승인·발행: `application/approval_service.py:ApprovalDecision(decision_id, run_id, mode "manual"|"preauthorized", verdict "approved"|"held"|"rejected", reviewer, time_utc, reason, result_hash, policy_id, warnings)`, `_approved_set`(기준값 ← Lock ← 최선), `record`, `evaluate_preauthorization`(bootstrap `after_run`에서 발행과 함께 자동). `application/publish_service.py:PublishService.publish` — `material.k`는 승인됐을 때만, 경고는 `"raw_card:…"` 같은 문자열 목록. `infrastructure/reporting/render.py:_report_html·_search_table`.
- 요약·식별성: `domain/digest.py:FLAG_NAMES`(… `AT_BOUND`, `SEARCH_STOPPED`, `CURVE_TRUNCATED`, `POST_PEAK_MISMATCH`, `FAILURE_MISMATCH`, `FLAT_KEY_EST`, `CORRELATED_KEYS_EST` …), `DigestThresholds(at_bound=0.01, ident_min=8, ident_per_key=3, corr_r=0.9 …)`, `param_positions`(**선형 좌표**), `sample_identifiability`. `domain/run_view.py:AT_BOUND_FRACTION = 0.01`, `doe_sample(stage, state) -> DoeSample(basis, box, log_keys, …)`, `last_box`, `ParamRow(key, value, unit, lower, upper, box, pending, evaluating)`. `application/run_reader.py:RunReader.stage_digest·run_digest·case_digest`.
- 데이터 지표: `domain/objectives.py:MetricResult(name, unit, observed, simulated, rel_error_pct, verdict)`, `Evaluation(case_id, metrics, r2, failure_match, …)`. `domain/curves.py:metric_summary·impact_features·feature_value·cov_percent`. `domain/scatter.py:MIN_REPLICATES = 3`. `domain/prescale.py:METRIC_SCALING`(지표 → `scale_kind`), `STOP_RATIO = 5.0`, `plan_shift(…, limited)`.
- 형상: `domain/geometry.py:Layer(name, thickness_mm, material, bonded_to_below, material_model, block)`, `Block(…, on_block, offset_x_mm, offset_y_mm)`, `PackageSpec(kind "layered"|"imported", blocks)`, `package_height`, `block_z_ranges`, `block_centers`. 층 0 = 맨 아래. 재료 키 `^[a-z0-9_]+$`, 층 이름은 자유 문자열. `domain/package_import.py:ImportedPart(pid, name)` — `.k` 이름은 신뢰하지 않는 입력.
- 화면: `ui/pages/material_table.py:MaterialTable`(재료 키 | 재료카드 | 모델 | 물성…, 범위 표 절대 하한·상한 칸, **자체적으로 `key_bounds`를 다시 계산**), `ui/pages/model_page.py:_apply_package`(PKG → 값 → 범위 → 한계 → 카드 순서로 저장), `ui/pages/monitor_page.py:MonitorPage`(plan이 manual인 Stage만 확정 줄, `CONFIRM_TEXT = "결과 확정 → 다음 Stage"`), `ui/widgets.py:ParamCard`("범위 경계" 표시, `ui/pages/run_panel.py`에서 사용), `ui/pages/stage_pick.py:StagePickDialog`(기존 버튼 **[시험 맞춤 제안]**, "⚠ 식별이 어려운 조합" 줄), `ui/stage_model.py:EVALS_PER_VARIABLE = 10`·`suggested_evaluations(n) = max(12, 10n)`(main에선 ui에 있다), `ui/pages/report_page.py:decide`.
- CLI·설정: `cli.py`(`run confirm-lock`, `approve`, `publish`, `material …`, `cards …`, `tools …`, `mcp`), `bootstrap.py:user_settings_dir()`·`App`, `infrastructure/files/user_settings.py:JsonUserSettings.get/set`·`ReadOnlyUserSettings`(`get` 없음), `infrastructure/files/line_append.py:LocalLineAppender`(감사 로그 방식: `"a"` + fsync, 줄 ≤ 16 KiB), `resources/**`는 pyproject·PyInstaller에 이미 포함.
- 에이전트: (작성 당시 A2 미병합 → 2026-12-18 main bbe0b6b에 병합됨) `agent/__init__.py:TOOLSET_VERSION = "0.5.0"`, 42개(core 22), `request_human_action`(R0, kind `confirm_lock_warning` 등, 세션당 20건), `application/agent_approvals.py:ApprovalStore`, `bounds_set`(한계도 씀), `run_confirm_lock`(게이트 passed만), §9.7 `NONDEFAULT_BOUNDS`, 결과 8 KB 규칙. K5 기준 코드 사실은 §9.0.
- 해시 불변을 지키는 기존 시험: `tests/unit/test_legacy_goldens.py`(`test_legacy_bend_deck_and_mesh_unchanged`·`test_legacy_package_hashes_unchanged`·`test_legacy_template_project_json_unchanged`), `tests/unit/test_legacy_chit_goldens.py`(`test_legacy_chit_deck_unchanged`), `tests/integration/test_snapshot_plan.py::test_old_snapshot_without_new_fields_still_loads`, `tests/integration/test_search_limits.py`(한계 지우면 plan hash 같음), `tests/unit/test_hashing.py`.

## 0a. 결정 (사용자 확정 — 다시 열지 않음)
| # | 결정 |
| --- | --- |
| 1 | 순서: **K1**(가드 + 씨앗 카탈로그) → **K2**(이름 매칭 + 재료 제안 창) ∥ **K3**(변수 선택 계산) 병렬(파일 겹침 없음) → **K4**(피팅 이력) → **K5**(에이전트 도구, A2가 main에 병합된 뒤). PR 하나씩, 병합은 사용자 확인 뒤 |
| 2 | 물리 한계(`limit`) 밖 값은 **이유를 적어도 승인할 수 없다**. 유일한 예외: 로컬 카탈로그 층(사용자 또는 팀 파일)에서 그 한계를 `reason`·`src`와 함께 바꾸는 것. 그러면 가드가 한계 출처(층)를 보고한다 |
| 3 | 사내 값은 저장소 밖: 사용자 설정 폴더 `knowledge/`(`catalog.local.yaml`, `aliases.local.yaml`, `history.jsonl`) + 설정 키 `knowledge_dirs`의 팀 폴더(읽기 전용). 병합 순서 기본 < 팀 < 사용자. 이력은 제안에만 쓰는 별도 사전 층: 제안 우선순위 이력(확정 ≥ 3건) > 사용자 > 팀 > 기본 |
| 4 | 카탈로그·이력 기반 탐색 범위도 `NONDEFAULT_BOUNDS`다. Lock에 family 지정은 **필수 아님**(경고만, 등급 "미판정"). 묶은 변수·공통 배수 변수 없음. 상온 가정을 화면에 표시 |
| 5 | 등급: **정상** `ok`(`range` 안), **주의** `caution`(`range` 밖, `limit` 안), **한계에 붙음** `at_limit`(탐색 상자 또는 절대 한계의 1% 안, 정규화 좌표, 로그 키는 로그 공간 — digest `at_bound = 0.01` 재사용), **비물리** `unphysical`(`limit` 밖), **미판정** `unclassified`(family 없음). 주의·한계에 붙음 → 자동 Lock이 수동이 되고 이유 필수, 에이전트는 Lock 불가. 비물리 → Lock·발행 차단. family가 있으면 탐색 절대 한계 기본값 = 카탈로그 `limit`(출처 "catalog"), 사용자가 정한 한계가 이긴다 |
| 6 | 별칭 학습은 **사람이 GUI에서 확정한 분류만** 파일에 쓴다. 에이전트 분류·가져온 `.k` 이름은 별칭 파일에 절대 쓰지 않는다 |

## 0b. 초안과 코드가 다른 곳 → 이 계약의 처리
| 초안 | 코드 사실 | 처리 |
| --- | --- | --- |
| 변수 수 상한 `budget/10`은 `plan_builder.suggested_evaluations` | main에선 `ui/stage_model.py`(A2가 application으로 옮길 예정) | K3 `domain/knowledge/identify.py:EVALS_PER_KEY = 10`, 시험으로 `ui.stage_model.EVALS_PER_VARIABLE`와 같음을 고정 |
| 지표 = `data_summary`(A2 `domain/data_digest`) | main에 없음 | K3 특징 = Stage 목적함수 지표 `MetricResult.simulated`(DOE 후보 평가), 잡음 = 반복 곡선 `curves.metric_summary·impact_features·feature_value` + `cov_percent` |
| 경계 판정 = digest 재사용 | `param_positions`는 선형 | 가드에 로그 좌표 판정 함수를 새로 둔다(§5.2), 기준값 0.01은 같은 상수 |
| 주의 → 수동 Lock으로 멈춤 | 파이프라인은 다음 Wave가 있는 경계에서만 멈춤 | 마지막 Wave는 멈추지 않는다. 그때 강제는 승인·발행에서(§5.6) |
| 모니터에 확정 줄 | 모니터는 plan이 manual인 Stage만 보여 줌 | `StageRow.guard_lock` 추가(§5.7) |
| 에이전트는 한계를 쓰지 않음 | A2 `bounds_set`이 `limits`를 씀 | K5: 분류된 재료에서 카탈로그 한계보다 **넓히는** 것만 POLICY_DENIED `PLAUSIBILITY_LIMIT`(좁히기·지우기는 허용) |
| 표에 카탈로그 한계 표시 | `MaterialTable`이 `key_bounds`를 직접 다시 계산 | `set_bounds_context`에 기본 한계(카탈로그)를 같이 넘긴다 |
| 모니터에서 키 빼고 추가 탐색 | `continue_run`은 같은 키만 | 모니터 문구는 "4. 해석 계획에서 바꾸기"만 안내(추가 탐색에서 키 빼기는 범위 밖) |
| 제안이 모델·경화 형식을 정함 | 경화 형식 = 있는 파라미터, 층 `material_model` 바꾸면 PKG 해시가 바뀜 | 제안은 층 모드를 바꾸지 않는다. 그 family 권장 경화 형식의 파라미터만 채우고 다른 경화 형식 기준값은 지운다(§6.6) |
| 서명(signature)에 별도 숫자 창 | 출처 없는 숫자가 생김 | 서명은 **파라미터 이름 목록** + 적층 위치. 창은 그 파라미터의 `range`를 그대로 쓴다(숫자 중복·출처 누락 없음) |
| 요청 파일·`request_human_action` | A2(main 병합됨, `application/agent_approvals.py`) | 에이전트 제안 파일은 K5가 같은 `ApprovalStore`·`agent/requests/`에 kind `material_proposal`로 더함(§9.2) |
| DA1 = medium, EMC = high | 별칭 길이 차이 | 2자 이하 별칭 정확 일치는 확신도 상한 medium, 3자 이하 별칭은 유사 일치 안 함(§6.3) |

## 1. 용어
- **family**: 재료 계열(예 `polymer.emc`). `<group>.<name>` 형식. **group**: `polymer`·`laminate`·`semiconductor`·`metal`·`ceramic_glass`.
- **카탈로그 층**: `builtin`(저장소 `resources/knowledge/`) < `team`(설정 `knowledge_dirs`, 읽기 전용, 나열 순서대로) < `user`(설정 폴더 `knowledge/`). 병합 결과 = **병합 카탈로그**, 그 내용 해시 = **카탈로그 지문**.
- **분류(family 지정)**: 프로젝트 재료 키 → family. manifest `material_families`에 들어간 것만 "확정"이다. 정확한 별칭 일치로 보이는 것은 "제안(확인 필요)"일 뿐 확정이 아니다.
- **판정 근거(basis)**: `plan` = 컴파일 때 계획에 얼린 카탈로그 값(worker가 씀), `current` = 지금 manifest 분류 + 지금 병합 카탈로그(사람 결정 지점에서 씀).
- **등급**: §0a-5. 순서 `ok` < `unclassified` < `caution` < `at_limit` < `unphysical`. 여러 판정 중 가장 나쁜 것 = **worst**.

## 2. 레이어와 파일 소유 (PR별 — K2·K3는 겹치지 않는다, 둘이 같이 쓰는 것은 K1이 만든다)
| PR | 새 파일 | 고치는 파일 | 시험 파일 |
| --- | --- | --- | --- |
| **K1** 가드·씨앗 카탈로그·분류·카탈로그 한계 | `resources/knowledge/catalog.yaml`·`sources.yaml`, `domain/knowledge/__init__.py`·`catalog.py`·`plausibility.py`·`stack.py`(K2 적층 위치·K3 단면 공용), `application/knowledge_service.py`, `infrastructure/files/knowledge_files.py`, `ui/pages/lock_confirm.py` | `domain/search_bounds.py`, `domain/optimization.py`, `domain/run_view.py`, `application/ports.py`, `application/project_service.py`, `application/recipe_compiler.py`, `application/run_service.py`, `application/pipeline.py`, `application/approval_service.py`, `application/publish_service.py`, `application/events.py`, `infrastructure/files/user_settings.py`, `infrastructure/reporting/render.py`, `bootstrap.py`, `cli.py`, `ui/_app.py`, `ui/pages/material_table.py`, `ui/pages/model_page.py`, `ui/pages/monitor_page.py`, `ui/pages/run_panel.py`, `ui/pages/report_page.py`, `ui/widgets.py`, `ui/view_models.py`(이벤트 이름 한 줄), `docs/contracts/README.md`(단계 표 한 줄) | `tests/unit/test_knowledge_catalog.py`, `test_plausibility.py`, `test_knowledge_stack.py`, `test_knowledge_files.py`, `tests/integration/test_knowledge_hash_invariance.py`, `test_catalog_limits.py`, `test_plausibility_guard.py`, `tests/ui/test_lock_confirm.py` + 기존 시험 추가(§10.1) |
| **K2** 이름 매칭·재료 제안 창 | `domain/knowledge/matching.py`·`proposal.py`, `application/material_advisor.py`, `ui/pages/material_propose.py` | `ui/pages/material_table.py`([재료 추천] 버튼·제안 반영), `ui/pages/model_page.py`(저장 때 별칭 기억) | `tests/unit/test_name_matching.py`, `test_material_proposal.py`, `tests/integration/test_material_advisor.py`, `tests/ui/test_material_propose.py` |
| **K3** 변수 선택 계산 | `domain/knowledge/identify.py`, `application/fit_advisor.py` | `application/run_reader.py`(공개 메서드 1개 추가), `ui/pages/stage_pick.py`([변수 추천]), `ui/pages/stage_page.py`(추천 함수 넘김), `ui/pages/run_panel.py`(식별성 한 줄) | `tests/unit/test_identify.py`, `tests/integration/test_fit_advisor.py`, `tests/ui/test_stage_pick_advice.py` |
| **K4** 피팅 이력 | `domain/knowledge/history.py` | `application/knowledge_service.py`, `infrastructure/files/knowledge_files.py`, `application/material_advisor.py`, `application/fit_advisor.py`, `ui/pages/material_propose.py`(이력 건수 칸) | `tests/unit/test_history.py`, `tests/integration/test_history_record.py` |
| **K5** 에이전트 도구 | `agent/tools/knowledge.py` | `agent/__init__.py`(버전), `agent/toolset.py`(등록), `agent/tools/plan.py`(`fit_key_options`·`bounds_set`), `agent/tools/run.py`(`run_confirm_lock`), `agent/tools/results.py`(플래그 설명), `agent/mcp_server.py`(instructions), `application/nondefault.py`(기본 범위), `domain/digest.py`(FLAG_NAMES), `application/run_reader.py`(플래그), `application/ports.py`(`ProposalInbox`), `application/agent_approvals.py`(제안 파일·`AgentProposalInbox`), `application/knowledge_service.py`(제안함 연결), `application/material_advisor.py`(`agent_proposal`), `bootstrap.py`(호스트 `knowledge()`·제안함 연결), `ui/pages/material_table.py`(알림 띠·분류 주체), `ui/pages/model_page.py`(띠·[보기]), `ui/pages/material_propose.py`(에이전트 행) | `tests/integration/test_agent_tools_knowledge.py`, `tests/ui/test_agent_proposal_band.py` + A2 도구 정의 스냅샷·개수 시험 갱신 |

- 레이어(README §1): `domain/knowledge/*`는 순수 계산(numpy 허용, 파일 IO·yaml 금지 — yaml 읽기는 infrastructure가 dict로 넘김). UI는 `KnowledgeService`·`MaterialAdvisor`·`FitAdvisor`(application)만 부른다. `MaterialAdvisor`·`FitAdvisor`는 UI·에이전트가 `App`의 서비스로 그 자리에서 만든다(`bootstrap.App`에 필드를 더하지 않음 → K2·K3가 `bootstrap.py`를 건드리지 않는다). K2·K3에는 CLI가 없다(헤드리스는 K5 `matfit tools call …`).
- 각 PR은 이 문서의 자기 절 끝에 "구현 메모"를 덧붙인다(K1 §5.11, K2 §6.9, K3 §7.9, K4 §8.7, K5 §9.5 — 다른 절이라 병합 충돌 없음).
- K1은 A2 P1·P2 소유 파일(`run_service.py`·`project_service.py`·`ports.py`·`bootstrap.py`·`cli.py`)에도 **추가만** 한다(새 인자·새 필드·새 메서드, 기존 서명 불변). A2가 먼저 병합되면 K1이 다시 맞춘다.

## 3. 카탈로그 (K1)

### 3.1 위치·층
| 층 | 파일 | 쓰기 |
| --- | --- | --- |
| builtin | `src/ap_pkg_matfit/resources/knowledge/catalog.yaml`, `sources.yaml` | 저장소(PR로만). 공개 출처만 |
| team | 설정 키 `knowledge_dirs`(절대 경로 문자열 목록, 최대 10개)의 각 폴더 `catalog.local.yaml`·`aliases.local.yaml` | 프로그램은 **읽기만** |
| user | `<user_settings_dir()>/knowledge/catalog.local.yaml`·`aliases.local.yaml`(K1) · `history.jsonl`(K4) | 별칭은 프로그램이 씀(K2 "이 이름 기억"), 카탈로그는 사람이 텍스트로 고침 |

- 없는 파일 = 빈 층. 절대 경로가 아니거나 없는 팀 폴더, 11번째 이후는 무시하고 층 상태에 이유를 남긴다. 형식·검사 오류가 있는 로컬 층은 **그 파일 전체를 무시**(부분 적용 없음)하고 아래 층으로 돌아간다(경고). builtin이 틀리면 프로그램 오류(시험이 막는다).
- 프로그램은 팀 폴더·카탈로그 파일을 쓰지 않는다. 별칭 파일 쓰기는 사용자 층만, 원자적(임시 파일 → 이름 바꾸기).

### 3.2 `catalog.yaml` 스키마 (schema 1)
```yaml
schema: 1
units: ton-mm-s            # 다르면 층 거부(응력 MPa, 밀도 t/mm³)
temperature: room          # 상온 가정. 다른 값은 거부(후속 단계)
model: plastic_erosion@1   # 파라미터 이름 검사 기준
groups:
  polymer: {label_ko: 고분자}
  laminate: {label_ko: 적층 기판}
  semiconductor: {label_ko: 반도체}
  metal: {label_ko: 금속}
  ceramic_glass: {label_ko: 세라믹·유리}
families:
  polymer.emc:
    label_ko: 몰드 수지(EMC)
    aliases: [emc, mold, mold_cap]          # 정규화 형식(§6.2)
    not_aliases: []                         # 선택(K2): 이 이름 안의 일치는 이 family로 보지 않음(§6.3)
    modifiers:                              # 선택(K2 최종 검증 잔여): 별칭 옆 수식 토큰 → 이 family 아님(§6.3)
      - {heads: [mold], tokens: [release]}  #   reads_as: <family ID>(선택) = 그 이름을 그 family로 읽음(상한 medium)
      - {heads: [mold], known: [top, bottom]}  # 옆 낱말 규칙(K2 마지막 검증): 옆 글자 토큰이 known에 없으면 상한 medium
    signature: {params: [static_e, rho], stack_role: [top_cover]}
    models:
      - {mode: plastic_erosion, hardening: bilinear, tests: [bending.3point@1], note: "…"}
    params:
      static_e: {typical: <값>, range: [<하>, <상>], limit: [<하>, <상>], limit_basis: source, src: [<출처id>]}
      dynamic_e: {ratio_to: static_e, typical: <비>, range: [<하>, <상>], limit: [<하>, <상>], limit_basis: rule,
                  note: "동적/정적 비", src: [<출처id>]}
      nu: {fix: always, typical: <값>, range: [<하>, <상>], limit: [<하>, <상>], limit_basis: rule, src: [<출처id>]}
    relations:
      - {rule: "dynamic_e >= 0.9*static_e", grade: caution, src: [<출처id>]}
    identifiable_by:
      tens_strain: [bending.3point@1, bending.4point@1]
```
| 칸 | 규칙 |
| --- | --- |
| family ID | `^[a-z_]+\.[a-z0-9_]+$`, 앞부분 = 있는 group |
| `label_ko` | 필수, ≤ 40자 |
| `aliases` | 정규화(§6.2) 뒤 토큰을 `_`로 이은 형식, 각 ≥ 2자 |
| `not_aliases` | 선택(K2 검증 수정). `aliases`와 같은 형식, 같은 family `aliases`와 겹치거나 그 별칭 하나를 통째로 막으면(아래 접두 규칙으로) 오류(이슈 문구의 값은 `_show`). 이름 안에서 이것이 덮는 구간(접미·붙여 쓴 변형 포함, §6.3)의 별칭 일치(정확·유사·접두)는 이 family 점수가 되지 않는다(예 `semiconductor.si_die`: `silicone`·`si_3_n_4`·`sio_2`·`si_c`·`silicon_rubber`·`chip_capacitor`). 그 family 일치가 구간 밖에 있으면 "재료 토큰 다름", 다른 family 별칭이 구간 안에서 정확히 맞으면 "경계 이름"(둘 다 확신도 상한 medium, K2 최종 검증 §6.3). 빈 목록은 지문에서 빠진다(`OMIT_DEFAULT`). 로컬 층은 새 family에만 줄 수 있다(overrides 없음) |
| `modifiers` | 선택(K2 최종 검증 잔여). 수식 토큰 규칙 목록(≤ 50개): `heads`(이 family 별칭, 1개 이상) · `tokens`(비지 않은 정규화 토큰 하나 — 빈 문자열·`_`·숫자만은 안 됨(K2 마지막 검증: 빈 문자열 `''`도 거부)·이 family 별칭과 겹치지 않음, 1~200개) · `reads_as`(선택, 다른 family ID — 병합 뒤 있어야 함). 이름에서 `heads` 별칭 일치 바로 앞·뒤 토큰(숫자 토큰은 건너뜀, 복수형 `s`·`es`·`ies`(`epoxies` → `epoxy`), 붙여 쓴 꼬리 `silicongel`)이 `tokens`에 있으면 그 일치는 이 family 점수가 되지 않는다(§6.3 수식 토큰). **옆 낱말 규칙**(K2 마지막 검증): `tokens`·`reads_as` 대신 `known`(위치·번호·순서 낱말 목록, 같은 토큰 형식, 1~200개 — 이 family 별칭이어도 됨: `die`·`chip`)을 준 규칙. `heads` 일치 바로 앞·뒤(숫자 건너뜀)의 글자 토큰이 `known`(복수형 포함, 같은 머리의 모든 옆 낱말 규칙·층을 합침)에 없으면 그 이름의 일치는 확신도 상한 medium(§6.3 모르는 옆 낱말). `known`과 `tokens`·`reads_as`를 함께 주면 오류. 옆 낱말이 없는 규칙의 `known`은 지문에서 빠진다(`OMIT_DEFAULT`). 틀린 규칙은 그 층 전체를 버린다(이슈 문구의 값은 `_show`). 빈 목록은 지문에서 빠진다(`OMIT_DEFAULT`). 로컬 층은 새 family에 주거나, 아래 층 family에는 `overrides.<family>.modifiers_add`로 늘린다(§3.4, 규칙의 `layer` = 그 층) |
| `signature.params` | 그 family `params`에 있는 이름. 창 = 그 파라미터의 `range`. `stack_role` ⊆ {`bottom`, `top_cover`, `interlayer_thin`, `interlayer_thick`} |
| `models[]` | `mode` ∈ {elastic, plastic, plastic_erosion}, `hardening` ∈ {none, bilinear, swift, hs, swift_hs}, `tests` = 있는 TestKind ID. 첫 항목이 권장 |
| `params.<p>` | `p` ∈ 모델 파라미터. `typical`·`range`·`limit`·`limit_basis`(`source`\|`rule`)·`src`(≥ 1) 필수, `fix` ∈ {never(기본), prefer, always}, `ratio_to`(같은 family의 다른 파라미터, 값 = 이 값 ÷ 그 값), `note`, `estimate`(true\|false, 기본 false — 추정 항목 §3.10). `limit_basis: rule`이면 `note` 필수(근거 규칙 설명) |
| `relations[]` | `rule`(§3.5 문법), `grade` ∈ {caution, unphysical}, `src`(≥ 1) |
| `identifiable_by` | 파라미터 → TestKind ID 목록(그 시험으로 정해짐). 없으면 규칙 없음 |
| params가 빈 family | 허용(별칭·분류만, 예 유리). 가드는 그 재료 키를 "값 없음"으로 검사하지 않는다(미판정 아님) |

### 3.3 `sources.yaml`
```yaml
schema: 1
sources:
  <출처id>: {kind: paper, title: "…", year: 2010, doi: "10.…", note: "…"}
```
- `kind` ∈ {`paper`, `handbook`, `standard`, `datasheet_range`, `rule`}(builtin), 로컬 층은 `internal_test`도 허용. **builtin에는 `internal_test` 금지**(시험). `doi`는 paper면 권장, 없으면 `note`에 서지.
- 출처 ID `^[a-z0-9_]+$`. 로컬 층은 `catalog.local.yaml` 안 `sources:`에 자기 출처를 둔다(같은 형식). 참조는 그 층과 아래 층의 출처에서 찾는다.

### 3.4 로컬 층 `catalog.local.yaml`
```yaml
schema: 1
units: ton-mm-s
sources:
  team_report_a: {kind: internal_test, note: "<사내값> — 문서 번호는 적지 않아도 됨"}
families:                      # 새 family만. 이름 뒷부분은 user 층 local_*, team 층 team_* (나중의 builtin과 충돌 방지)
  polymer.local_emc_x: { …§3.2와 같은 형식… }
overrides:                     # 아래 층의 family 값 바꾸기
  polymer.emc:
    params:
      static_e: {limit: [<사내값>, <사내값>], reason: "사내 고충전 EMC 시험", src: [team_report_a]}
      tens_strain: {range: [<사내값>, <사내값>], reason: "사내 시험 범위", src: [team_report_a]}
    relations_add: [{rule: "…", grade: caution, src: [team_report_a]}]
  semiconductor.si_die:
    modifiers_add: [{heads: [chip], tokens: [led]}]      # 수식 토큰 늘리기(§3.2 modifiers 형식, heads는 그 family 별칭)
    # 옆 낱말 늘리기도 같은 자리: [{heads: [silicon], known: [bulk]}] — 같은 머리의 known은 층을 넘어 합친다
```
- `overrides`의 각 파라미터는 준 칸만 바꾼다. **판정을 바꿀 수 있는 칸(`limit`·`range`·`ratio_to`)을 바꾸면 `reason`(1~500자)과 `src` 필수**(K1 수정 — 예전엔 `limit`만). `typical`을 바꾸면 `src` 필수. `ratio_to`를 다른 대상으로 바꾸거나 지우면 `typical`·`range`·`limit`도 함께 준다(값의 뜻이 바뀜). `limit_basis`는 `limit`과 함께만 바꾼다. 아래 층에 없는 파라미터를 더하려면 §3.2 전체 칸을 준다. 아래 층에 있는 family ID를 `families:`에 다시 쓰면 오류("덮어쓰기는 overrides로").
- 별칭 파일 `aliases.local.yaml`: `{schema: 1, aliases: [{name: <정규화 이름>, family: <family_id>, added_utc: "…Z", by: user}]}`. 최대 5000개, 같은 `name`은 마지막이 이긴다(쓸 때 바꿔 쓴다). 팀 층도 같은 형식(읽기만).

### 3.5 검사 규칙 (`domain/knowledge/catalog.py:validate_layer·validate_merged`)
층마다, 그리고 병합 뒤 다시:
1. 숫자는 모두 유한. `range`·`limit`은 `[하, 상]`이고 하 < 상.
2. **`typical` ∈ `range` ⊆ `limit`**(양 끝 포함).
3. `ratio_to`가 없는 항목은 `range` ⊆ 모델 하드 범위 `[spec.lower, spec.upper]`, `limit`은 모델 범위와 겹침. `ratio_to` 항목은 비(무차원)라 모델 범위 검사를 하지 않는다(대상 파라미터는 같은 family에 있어야 함).
4. **모든 숫자 항목(`params.*`, `relations[]`)에 `src` ≥ 1개, 모두 해석됨**. `limit_basis` ∈ {source, rule}.
5. 한 층 안 별칭은 family 사이에서 겹치지 않는다. 층 사이 겹침은 위 층이 이긴다(병합 결과 표시).
6. 관계식 문법: `<항> <op> <항>`, op ∈ {`<=`, `>=`, `<`, `>`}, 항 = `[계수*]이름[/이름]` 또는 수, 이름 ∈ 모델 파라미터. 정규식 파서로만 읽는다(**`eval` 금지**, `**`·괄호·함수 호출 거부).
7. `units`·`temperature`·`model`·`schema` 불일치 → 그 층 거부.

### 3.6 병합·지문
- 병합: builtin → team(나열 순) → user. family 단위 추가, 파라미터 칸 단위 덮어쓰기, `relations_add`는 덧붙임. 각 파라미터 항목은 값이 온 층 `layer`와 한계가 온 층 `limit_layer`, 그 `limit_src`·`limit_reason`을 기억한다.
- 지문 = `content_hash(병합 카탈로그의 canonical JSON)`(층 경로 제외). 같은 내용 → 같은 지문(키 순서 무관).
- 캐시: `KnowledgeService`가 파일 mtime·크기가 바뀌면 다시 읽는다.

### 3.7 API
- domain `domain/knowledge/catalog.py`: `ParamEntry(name, typical, range, limit, limit_basis, src, fix="never", ratio_to="", note="", layer="builtin", limit_layer="builtin", limit_src=(), limit_reason="")`, `Relation(rule, lhs, op, rhs, grade, src)`, `ModelHint(mode, hardening, tests, note)`, `Family(family_id, group, label_ko, aliases, signature_params, stack_roles, models, params, relations, identifiable_by, layer)`, `Catalog(units, temperature, model_id, groups, families, sources, fingerprint)`, `LayerIssue(layer, label, message)`; `parse_layer(data: Mapping, layer: str, specs: Mapping[str, ParameterSpec], test_ids: Collection[str]) -> tuple[ParsedLayer | None, list[LayerIssue]]`, `merge(layers) -> tuple[Catalog, list[LayerIssue]]`, `parse_relation(text) -> Relation`, `normalize_name(text) -> tuple[str, ...]`(§6.2, K1에 둔다 — 분류 제안·K2 공용), `exact_alias(catalog, aliases, names) -> str | None`, `HARDENING_PARAMS: Mapping[str, tuple[str, ...]]`(none → (), bilinear → (sigma_y, etan), swift·hs·swift_hs → `domain/hardening`의 키 묶음 + 필요한 sigma_y — 정확한 묶음은 `law_from_params`가 받는 조합과 같게, 시험으로 고정), `KnowledgeBasis`·`BasisEntry`·`basis_from(catalog, families, specs) -> KnowledgeBasis | None`.
- 포트 `application/ports.py`: `KnowledgeLayer(layer, label, catalog: Mapping | None, aliases: Mapping | None, read_issues: tuple[str, ...], stamp: str)`, `KnowledgeSource(Protocol)`: `layers() -> tuple[KnowledgeLayer, ...]`, `write_aliases(entries: tuple[AliasEntry, ...]) -> None`(사용자 층 전체 교체, 원자적). K4가 `history_lines()`·`append_history(line)`을 더한다.
- infrastructure `infrastructure/files/knowledge_files.py:FileKnowledgeSource(builtin_dir: Path, user_dir: Path, team_dirs: Sequence[str])` — yaml은 `yaml.safe_load`, 크기 상한 파일당 2 MiB(넘으면 그 층 거부). `bootstrap`이 `user_settings_dir()/"knowledge"`와 설정 `knowledge_dirs`로 만든다. 에이전트 쪽(`ReadOnlyUserSettings`)도 읽을 수 있게 `ReadOnlyUserSettings.get(key, default)`를 더한다.
- application `application/knowledge_service.py:KnowledgeService(source: KnowledgeSource, projects: ProjectService, reader: RunReader, registry)`:
  - `catalog() -> Catalog`, `layers_status() -> tuple[LayerStatus, ...]`(`layer, label, loaded, issues, n_families`), `families() -> tuple[Family, ...]`
  - `assigned(manifest=None) -> dict[str, MaterialFamily]`, `alias_suggestion(material, manifest=None) -> str | None`(정확 별칭 일치만, 표시용)
  - `default_limits(families: Mapping[str, str]) -> dict[str, CatalogLimit]`(키 → `(lo, hi, layer, src, family_id)`, `ratio_to` 항목 제외)
  - `basis_for(manifest, materials) -> KnowledgeBasis | None`(확정 분류가 하나도 없으면 None)
  - `check_values(families, values, *, specs) -> Verdict`(PKG 표의 저장 전 값에도 씀), `check_baseline(manifest=None) -> Verdict`
  - `check_stage(run_id, stage_id) -> Verdict | None`, `check_run(run_id) -> Verdict | None`(§5.4 current 근거 + 원인)
  - `grade_values(run_id, stage_id, values) -> dict[str, Grade]`(모니터 실행 중 값, plan 근거·원인 없음)
  - `remember_aliases(pairs: Iterable[tuple[str, str]]) -> None`(사람 확정만 — 호출자는 GUI 저장 경로 하나)
  - `record_decision(kind, run_id, stage_id, reviewer)`: K1에선 아무것도 안 함, K4가 채운다
  - `history_stats(family_id) -> tuple[HistoryStat, ...]`: K1에선 빈 튜플, K4가 채운다

### 3.8 씨앗 카탈로그 (K1이 채움)
- family ID(이 9개는 builtin에 반드시 있음, 시험): `polymer.emc`, `laminate.substrate`, `semiconductor.si_die`, `polymer.die_attach`, `polymer.underfill`, `polymer.solder_resist`, `metal.copper`, `metal.solder`, `ceramic_glass.glass`.
- 숫자 값은 별도 조사 결과를 K1에서 넣는다. 계약은 형식·검사만 정한다. 조건: 공개 출처만(`sources.yaml`), 모든 숫자에 `src`, 응력 MPa·밀도 t/mm³, 상온. 값을 못 정한 파라미터는 항목을 만들지 않는다(빈 칸 금지, 추정값 금지 — 예외는 `estimate: true`로 표시한 추정 항목뿐, §3.10). `ceramic_glass.glass`는 params 없이 별칭만이어도 된다.
- 2026-12-25 추가: `metal.aluminum`(알루미늄 합금)·`metal.stainless_steel`(304 계열), EMC·솔더의 압축 시험용 값. 규칙은 §3.11.
- 2026-12-22 추가: `polymer.psa`(점접착제·양면테이프), `polymer.edt`(전기박리 테이프 — 전압을 걸면 떨어지는 점접착제, '전기분해 테이프'로도 부름). 규칙은 §3.9.
- `limit`은 "이 계열 재료에서 나올 수 없는 값"의 경계다(`range`의 몇 배 같은 기계적 규칙이 아니라 출처 또는 물리 규칙). `limit_basis: rule` 예: 포아송비 < 0.5, 밀도·계수 > 0.

### 3.9 연질 재료(점접착제·테이프, 2026-12-22)
- 모델 보통 하한(E 100 MPa, `tens_stress` 1 MPa)은 단단한 재료의 단위 실수(E 22 GPa를 22로 입력)를 막는 값이라 그대로 둔다. `ParameterSpec.soft_lower`(`static_e`·`dynamic_e` 1e-3, `tens_stress` 1e-2 MPa)를 더해 **ν ≥ 0.45(`SOFT_NU_MIN`, 거의 비압축)인 재료만** 그 아래 값을 받는다. 아니면 `resolve`·컴파일·재료 표가 "단위(MPa)를 확인하세요"로 거절한다.
- 탐색 하한 `search_bounds.model_lower(spec, limit, initial)`: 초기값이 보통 하한 아래, 절대 한계가 통째로 보통 하한 아래, 또는 초기값 없이 절대 하한만 보통 하한 아래일 때만 연질 하한. 그 밖의 재료는 전과 같은 값(계획 해시 불변).
- 카탈로그 검사(§3.5 규칙 3 보탬): `range` 하한이 보통 하한 아래인 family는 `nu.limit` 하한이 0.45 이상이어야 한다(층마다, 병합 뒤 다시).
- 값의 뜻: E는 상온 1 Hz 안팎의 느린 값(E ≈ 3G). 속도에 크게 좌우되므로 충격은 `dynamic_e`를 따로 맞춘다(카탈로그 항목 없음). `tens_strain`은 연신율이 모델 상한 1.0을 넘어(700%대) 항목을 만들지 않았다.
- `polymer.edt`의 E·ρ·ν는 EDT 제품의 공개 값을 찾지 못해 일반 아크릴 점접착제 값이다(메모에 표시). 제품 자료가 있으면 사용자·팀 층에서 바꾼다. 전압을 건 뒤 상태는 물성이 아니라 접촉·접착 제거로 모델링한다.
- 이름: 전기박리·전기분해·debond 수식은 `polymer.edt`로 읽고, 기재·기능이 강성을 정하는 테이프(PET·폴리이미드·차폐·방열·다이싱·다이 테이프)는 추천하지 않는다(low). 기재가 있는 테이프는 기재 층과 점착층을 나눠 넣는다. `die_attach_tape`·`daf_tape`는 `polymer.die_attach`.
- 변수 추천(§7.3): 층 사이에 E < 100 MPa인 층이 있으면 그 PKG는 사전 근거(굽힘 강성 몫)를 쓰지 않는다(플래그 `SOFT_LAYER`). 몫 식은 완전 접합 가정이라 테이프를 "둔감, 고정"으로 판정하지만 실제로는 전단 미끄럼이 굽힘 강성을 정한다.
- 시험: `tests/unit/test_tape_psa.py`, `tests/integration/test_tape_psa_plan.py`, `tests/ui/test_material_table.py::test_tape_layer_takes_mpa_modulus_and_flags_unit_mistake`.

### 3.10 추정 항목 (`estimate: true`, 2026-12-24)
사용자 요청(12-24 "저 조사문헌결과 정리해서 에이전트활용하도록"): 직접 잰 공개 값이 없는 구간도 문헌에서 어림한 출발점과 범위를 화면 재료 추천과 에이전트가 함께 쓰게 한다. 단, 추정값을 물리적으로 불가능한 값을 막는 절대 한계로 쓰지 않는다.
- 형식: `params.<p>.estimate: true`(`catalog.ParamEntry.estimate`, `OMIT_DEFAULT` — 없는 항목의 지문 그대로). 검사(`_check_estimate`, 어기면 층 거부): 비(`ratio_to`)가 아닌 모델 파라미터, `limit` = 재료 모델 입력 범위 `[spec.floor, spec.upper]` 그대로, `limit_basis: rule`(출처 `rule_model_bounds`), `note`는 `"추정, 신뢰도 낮음"`(`ESTIMATE_NOTE`)으로 시작(에이전트 상세가 메모를 160자에서 자르므로 맨 앞).
- 쓰는 곳: 제안(§6.6)의 값 = `typical`, 탐색 범위 = `range`(카탈로그 범위 규칙 그대로), 제안 메모 한 줄 "추정, 신뢰도 낮음: {파라미터} — 직접 잰 값이 없어 문헌에서 어림한 출발점입니다(물리 한계가 아니고 물리 타당성 판정도 하지 않음). 시험으로 맞추세요". 에이전트 `material_knowledge` 상세의 그 항목은 `limit: null` + `estimate: true`(추정 항목에만 싣는 칸, toolset 0.11.0). CLI `matfit knowledge families --family`는 한계 대신 "추정, 신뢰도 낮음 — 물리 한계 없음, 판정 안 함".
- 쓰지 않는 곳: 물리 타당성 판정 근거(`basis_from`이 뺀다 → 그 키는 항목이 없는 키처럼 `unchecked`, 주의·비물리 없음, 자동 Lock 그대로), 탐색 절대 한계 기본값(`KnowledgeService.default_limits`), 에이전트 `fit_key_options`의 `catalog_limit`(null)·`bounds_set` 한계 넓히기 거절, 분류 바꾸기의 "한계가 넓어짐" 비교(`wider_limits` — 추정 항목 = 한계 없음).
- 로컬 층 덮어쓰기는 `estimate`를 직접 바꾸지 않는다. `range`나 `limit`을 주면 그 층 값이 되어 추정 표시가 풀린다(그때부터 보통 항목: 범위 밖 주의, 준 limit 밖 비물리). `typical`만 바꾸면 추정 표시 그대로.
- 기본 카탈로그: `polymer.carrier_tape`(기재 양면테이프(PET·PU, 점착 요소)) — 0.1 mm 안팎 PET·PU 기재 양면 테이프를 두께 방향 점착 요소 한 층으로 넣을 때의 모드 I 값. 별칭 없음(이름 추천 결과 그대로 — 재료 제안 창·재료 분류 칸에서 고르거나 에이전트가 `family_id`로 씀), 권장 모델 cohesive. 값(모두 추정, 23 °C 안팎 자료):

| 파라미터 | 단위 | typical | range | 근거(요약) |
| --- | --- | --- | --- | --- |
| `coh_t0` | MPa | 0.8 | 0.34 ~ 1.1 | 0.1 mm 전사 테이프 맞대기 인장 1 MPa(`mmm_edt_1200_tds`), 폼·두꺼운 테이프 0.34~1.1 |
| `coh_g1c` | N/mm | 0.15 | 0.05 ~ 0.27 | 0.13 mm 전사 테이프 DCB 0.17~0.27을 한 면 44 µm로 줄임, 저속 박리 0.05~0.1 |
| `coh_t1` | MPa | 0.25 | 0.06 ~ 0.7 | 고속(약 10³ /s) 강도 = 정적의 3~5배 → T1/T0 ≈ 0.18~0.65 |
| `coh_edot_t` | 1/s | 2 | 0.07 ~ 2 | 아크릴 폼 테이프 약 2 /s 아래 평탄(`stigh2018_psa_rate`), 다른 폼 자료 0.07 /s부터 상승 |
| `coh_g1c_inf` | N/mm | 0.25 | 0.05 ~ 1.4 | tesa 100 µm PET 양면 DuPont z 0.2~0.7 J → 면적 248 mm²·충돌 손실 절반 가정 0.4~1.4, PSA 고속 평탄·감소, 박리 stick-slip 더 낮음 |
| `coh_edot_g1` | 1/s | 2 | 0.07 ~ 2 | `coh_edot_t`와 같은 근거, 1~3 m/s에서는 결과에 거의 영향 없음 |

  이름·단위는 단계 26(`coh_*`)·단계 28(테이프 고속, 후보 `coh_t1`·`coh_g1c_inf`, 기준 속도 2 /s)과 같다. 모드 II(`coh_s0`·`coh_g2c`·속도 값)는 문헌을 찾지 못해 두지 않는다. 조사 정리: 프로젝트 문서 "PU·PET 계열 PSA 테이프 속도별 파괴에너지 문헌 조사"(공개 저장소에는 결론과 출처만).
- 시험: `tests/unit/test_knowledge_estimates.py`, `tests/unit/test_cohesive_knowledge.py::test_only_published_values_are_listed_and_notes_say_so`, `tests/integration/test_agent_tools_knowledge_verify.py::test_builtin_family_details_fit_with_room`(새 family 상세도 ≤ 7300 B).

### 3.11 압축 시험용 값과 속도 항 (2026-12-25)
사용자 요청(12-24 "압축시험 전문가 문서도 보충해"): 압축 시험(단계 29)의 시작값·탐색 범위를 재료 추천과 에이전트가 쓰게 한다. 시험 쪽 지식(마찰·높이/지름 비·장비 휨·속도 항을 켤 때)과 근거 링크는 [COMPRESSION_TEST.md](../reference/COMPRESSION_TEST.md).
- 새 family: `metal.aluminum`(별칭 aluminum·aluminium·al_alloy·al_1100·al_5052·al_6061·al_6063·al_7075·알루미늄, not_aliases = 알루미나·산화/질화알루미늄), `metal.stainless_steel`(별칭 stainless·stainless_steel·sus·sus_304·sts_304·스테인리스(강)). 짧은 `al`은 별칭이 아니다(`al2o3` → `al`·`2`·`o`·`3`). `steel`·`metal`(압축 시편 처음 이름)도 별칭이 아니다. 권장 모델(`models`)은 두지 않는다 — 구리와 같이 자동 층의 카드 종류를 바꾸지 않는다.
- 추정 항목(§3.10)으로 더한 값:

| family | 파라미터 | typical | range | 근거(요약) |
| --- | --- | --- | --- | --- |
| `polymer.emc` | `sigma_y` MPa | 160 | 115 ~ 350 | EMC 21등급 압축 항복 평균 161·최고 350, 순수 에폭시(RTM6) 116~146 |
| `polymer.emc` | `cs_c` 1/s · `cs_p` | 5000 · 6.6 | 1500 ~ 20000 · 5 ~ 9 | RTM6 압축 0.001~1018 /s 6점에 맞춤(σs 110 MPa, 오차 4 % 안). σs를 100~116으로 바꾸면 C 1500~7200·p 5.3~8.6 |
| `metal.solder` | `etan` MPa | 540 | 390 ~ 1350 | 홉킨슨 봉 논문 경화식 B·εⁿ의 평균 기울기 |
| `metal.solder` | `cs_c` · `cs_p` | 1000 · 10 | 1 ~ 1e6 · 5 ~ 15 | Johnson–Cook C 0.0713을 환산. 문헌이 약 1000 /s에서 정적의 1.2~4배로 갈려 범위를 100 /s 배율 1.4~2.6에 맞춤 |
| `metal.aluminum` | `etan` MPa | 750 | 300 ~ 1650 | 항복–인장 강도(진응력) 기울기: 1100-O 310, 6061-T6 750, 7075-T6 1630 |
| `metal.aluminum` | `cs_c` · `cs_p` | 1.288e6 · 4 | 6500 ~ 1e8 · 3 ~ 10 | 6061-T6 여러 시험 평균. 교과서 6500·4는 범위 끝, 6063-T6은 118 /s까지 5 %만 상승 |
| `metal.stainless_steel` | `etan` MPa | 1700 | 1500 ~ 5400 | 어닐링 1700, 경질 5400(같은 방법), 0.2~2 % 구간 3300 |
| `metal.stainless_steel` | `cs_c` · `cs_p` | 100 · 10 | 50 ~ 1000 · 3.5 ~ 12 | 어닐링 304 맞춤, 이중상 100~900·약 4 |

- 솔더 `sigma_y`(추정 아님): range 20~32 → 20~43(준정적 압축 38·43), limit [10, 64] → [10, 172](상한 = 43 × 4, 홉킨슨 봉 강도가 정적의 약 4배). 기본인 한 속도 카드는 충격 곡선 하나로 σy를 맞추므로 예전 상한 64에서는 정상 결과가 비물리로 막힌다. 이제 43 위는 주의, 172 위만 비물리다.
- **속도 항은 제안의 값으로 채우지 않는다**(`proposal._plan_params`): 재료에 `cs_c`·`cs_p` 가운데 하나라도 값이 있거나 에이전트가 그 값을 줄 때만 값·범위를 낸다. 그 밖의 탄소성 층에는 메모 한 줄 "속도 항 참고값(cs_c …, cs_p …)은 넣지 않았습니다 — …"만 단다. 값이 있으면 카드에 바로 들어가는 키라(단계 29 17b), 채우면 기본(속도 항 없는 한 속도 카드, 사용자 결정 12-24)이 깨진다.
- **추정 항복·경화 값은 탄소성 + 파단(`plastic_erosion`) 층에서 그 값을 이미 쓰는 재료에만 채운다**: EMC의 탄성 + 파단 카드가 추천을 적용한 것만으로 탄소성 카드로 바뀌지 않게 한다. 탄소성(`plastic`) 층(압축 시편)에는 채운다.
- 두지 않은 것: 구리의 `cs_*`(상세 크기 7300 B 제한에 자리가 없다. 환산값은 참고 문서), EMC `etan`(근거 없음), 언더필·다이 접착의 압축 항복(근거 없음), 연강(PKG에 쓰지 않음, 참고 문서에만).
- `models[].tests`·`identifiable_by`에 `compression.static@1`·`compression.impact@1`은 아직 적지 않는다 — 시험이 등록되는 C3에서 더한다(등록 안 된 시험 ID는 `_parse_family`가 거절). C3b에서 더한 것은 EMC·솔더·알루미늄·스테인리스의 `identifiable_by` `cs_c`·`cs_p`: [compression.impact@1]뿐이다. `sigma_y`·`etan`은 굽힘 등 다른 시험도 정할 수 있어 그 시험 목록을 정확히 만들기 전에는 넣지 않는다(압축 둘만 적으면 다른 시험의 [변수 추천]이 고정을 권함, 단계 29 §17.13).
- 도구 모양은 그대로다(toolset 버전 안 올림). 시험: `tests/unit/test_compression_knowledge.py`, `tests/unit/test_knowledge_estimates.py`.

## 4. 재료 분류 manifest (K1)
- `ProjectManifest.material_families: tuple[MaterialFamily, ...] = ()`(OMIT_DEFAULT, 재료 키 정렬). `MaterialFamily(material: str, family_id: str, by: str = "user")` — `by` ∈ {`user`, `agent`}, `"user"`이면 JSON에서 빠진다(OMIT_DEFAULT). `agent` = 에이전트 제안 행을 사람이 GUI에서 그대로 적용한 분류(K5). 에이전트가 직접 manifest 분류를 쓰는 도구는 없다.
- `ProjectManifest.bound_origins: tuple[BoundOrigin, ...] = ()`(OMIT_DEFAULT, 키 정렬). `BoundOrigin(key, origin)`, origin ∈ {`catalog`, `history`}. 탐색 범위 출처 표시용(`KeyBounds.source`는 그대로 `"manual"` — 결정 4).
- `ProjectService.set_material_families(pairs: Mapping[str, tuple[str, str]])`: 전체 교체(material → (family_id, by)). 검사: 재료 키 형식, family ID가 지금 병합 카탈로그에 있음(없으면 INVALID_INPUT). 빈 매핑 → 필드가 비어 manifest 바이트가 원래대로.
- `ProjectService.set_search_bounds(bounds, origins: Mapping[str, str] | None = None)`: `origins`가 None이면 **값이 그대로인 키의 기존 출처만 남기고** 값이 바뀐 키의 출처는 지운다(사람이 고치면 사용자 지정).
- `ProjectManifest.key_bounds(key, spec, default_limit: Limit | None = None)`: 절대 한계 = **쪽(하한·상한)마다** 사용자 한계가 있으면 그것, 없으면 `default_limit`. `KeyBounds.limit_origin: tuple[str, str] = ("", "")`(각 쪽 `""`·`"user"`·`"catalog"`).
- 분류 수정·삭제는 GUI(PKG 재료 표)뿐. CLI에는 분류 쓰기 명령이 없다.
- 해시: 분류·출처가 없으면 `project.json` 바이트·`manifest_hash` 불변 — `test_legacy_template_project_json_unchanged`·`test_legacy_package_hashes_unchanged`와 새 `test_knowledge_hash_invariance.py`가 증명(§10.1).

## 5. 물리 타당성 가드 (K1)

### 5.1 데이터 형 (`domain/knowledge/plausibility.py`)
- `Grade(StrEnum)`: `OK="ok"`, `UNCLASSIFIED="unclassified"`, `CAUTION="caution"`, `AT_LIMIT="at_limit"`, `UNPHYSICAL="unphysical"`. `GRADE_KO = {ok: 정상, unclassified: 미판정, caution: 주의, at_limit: 한계에 붙음, unphysical: 비물리}`. `worst(grades)`.
- `AT_LIMIT_FRACTION = 0.01`(시험: `== run_view.AT_BOUND_FRACTION == DigestThresholds().at_bound`).
- `SearchedKey(key, box: (lo, hi), hard: (lo, hi), log: bool, limit_origin: (str, str))`.
- `Finding(key, value, unit, grade, rule, side, range, limit, limit_layer, limit_src, limit_reason, ratio_to, ref_value, relation)` — `rule` ∈ {`limit`, `range`, `box`, `abs_limit`, `relation`}, `side` ∈ {`lower`, `upper`, ``}.
- `Cause(code, keys, text)`. `Verdict(worst, findings, unclassified: tuple[str, ...], unchecked: tuple[str, ...], causes, basis "plan"|"current", catalog_fingerprint, temperature)`.
- 계획 근거 `KnowledgeBasis(catalog_fingerprint, temperature, families: tuple[MaterialFamily, ...], entries: tuple[BasisEntry, ...], relations: tuple[BasisRelation, ...])`, `BasisEntry(key, family_id, typical, range, limit, ratio_to, limit_layer, limit_src, limit_reason)`, `BasisRelation(material, rule, grade, src)`.

### 5.2 판정 규칙 (`check(basis, values, *, scope_materials, searched=()) -> Verdict`)
재료 m, 파라미터 p, 키 `m.p`, 값 x(병합 값, §5.4):
1. m에 family가 없으면 m을 `unclassified`에 넣고 m의 키는 판정하지 않는다.
2. family에 p 항목이 없으면 `unchecked`(등급 없음).
3. `ratio_to = r`: `m.r` 값이 없거나 ≤ 0이면 `unchecked`, 아니면 x' = x ÷ `m.r` 값. 아니면 x' = x.
4. x' < limit 하 또는 x' > limit 상 → **unphysical**(rule `limit`). 경계값은 안쪽.
5. 탐색한 키만(`searched`): t = log10(로그 키) 또는 그대로. 상자 위치 `(t(x) − t(box_lo)) / (t(box_hi) − t(box_lo))`, 유효 하드 범위 위치도 같게. 어느 쪽이든 ≤ 0.01 또는 ≥ 0.99 → **at_limit**(rule `box` 또는 `abs_limit`). 상자 = `run_view.last_box`(없으면 계획 `search` 상자), 하드 = 계획 `SearchSpace.hard_*`(카탈로그 기본 한계 포함).
6. range 밖 → **caution**(rule `range`).
7. 나머지 → ok.
- 키 등급 = 해당 판정 중 worst(판정 여러 개를 모두 `findings`에 남김).
- 관계식: 병합 값(비가 아닌 절대값)으로 계산, 이름 하나라도 없으면 건너뜀. 어기면 왼쪽 첫 이름 키에 `relation` 판정(등급 = 관계식 `grade`).
- 전체 worst = 판정·`unclassified`(있으면 최소 `unclassified`) 중 가장 나쁜 것.
- `lock_mode(verdict, plan_lock)`: plan `manual` → `"manual"`, plan `auto` + worst ∈ {caution, at_limit, unphysical} → `"manual_by_guard"`, 그 밖 `"auto"`.

### 5.3 원인 모으기 (`explain(verdict, facts) -> Verdict`, application이 사실을 모아 넘김)
판정이 caution 이상인 키마다, 해당하면 붙인다(고정 문구, 시험으로 고정):
| code | 사실 출처 | 문구 틀 |
| --- | --- | --- |
| `COLLINEAR` | `stage_digest` 식별성 `correlated`(\|r\| > 0.9, 추정)에 그 키가 있음 | "{key}는 {other}와 함께 움직입니다(상관 {r}, 추정) — 둘 중 하나를 고정하면 정해질 수 있습니다" |
| `NOT_IDENTIFIED` | 식별성 `flat_keys`(`FLAT_KEY_EST`) | "{key}를 바꿔도 손실이 거의 변하지 않습니다(추정) — 이 데이터로는 정해지지 않습니다" |
| `AT_SEARCH_BOUND` | §5.2-5 `box` | "탐색 범위 {하한\|상한}에 붙었습니다 — 범위를 넓히기 전에 물리 범위부터 확인하세요" |
| `AT_ABS_LIMIT` | §5.2-5 `abs_limit` | "절대 한계({출처})에 붙었습니다 — 모델·데이터가 값을 한계로 밀고 있습니다" |
| `MODEL_FORM` | Stage 플래그 `POST_PEAK_MISMATCH`·`CURVE_TRUNCATED`·`FAILURE_MISMATCH` | "곡선 {구간} 불일치 — 모델 형식(경화·파손)이 데이터와 맞지 않아 값이 대신 보상하고 있을 수 있습니다" |
| `INPUT_SCALE` | Stage 플래그 `SEARCH_STOPPED`, 또는 초기점 평가의 지표비 max(r, 1/r) ≥ `STOP_RATIO`이고 그 지표의 `METRIC_SCALING` 종류 = 키 `scale_kind` | "초기점 지표비 ×{r} — 시험 데이터 단위·형상·지그 입력을 먼저 확인하세요" |
| `RELATION` | §5.2 관계식 | "{rule} 위반" |
- 메시지 예(시험 고정, 합성 카탈로그): `"emc.static_e = 120000 MPa — 몰드 수지(EMC) 물리 한계 {lo}~{hi} MPa 밖(기본 카탈로그, 출처 {src}): 비물리. 원인 후보: 탐색 범위 상한에 붙음 · emc.static_e는 sub.static_e와 함께 움직임(추정)."`

### 5.4 판정 근거
- **worker(Stage 끝)**: `plan` 근거 — `RunPlan.knowledge: KnowledgeBasis | None = None`(OMIT_DEFAULT). 컴파일 때 manifest의 **확정** 분류가 있는 재료로만 만든다(정확 별칭 "제안"은 얼리지 않음 → 분류 안 한 예전 프로젝트의 계획 바이트·`plan_hash` 불변). 값 = 계획 기준값 ← 앞 Stage Lock ← 이 Stage 최선(`merge_with_lock`, 승인과 같은 병합).
- **사람 결정 지점**(Lock 확정·승인·발행·리포트): `current` 근거 — 지금 manifest 분류(지금 없으면 계획 분류), 지금 병합 카탈로그. 상자·하드 범위는 계획 것. 그래서 로컬 카탈로그 한계를 바꾸면(결정 2) 다음 확정 시도부터 반영되고, 판정에 그 한계의 층·이유·출처가 나온다.
- 범위: Stage 판정 = 그 Stage 탐색 키의 재료들(그 재료의 모든 값 판정, at_limit은 탐색 키만). 실행 판정 = 모든 Stage 탐색 키의 재료, 값은 승인 병합(`_approved_set`과 같음). 기준값 판정 = PKG의 모든 재료.

### 5.5 저장
- `<result_dir>/plausibility.json`(worker가 `_finish_fit`에서 다른 결과 파일과 같이, `STAGE_FINISHED` 커밋 전에 원자적으로): `{schema: 1, stage_id, basis: "plan", catalog_fingerprint, temperature, worst, plan_lock, lock_mode, findings[…Finding], unclassified[], unchecked[]}`. 원인은 저장하지 않는다(읽을 때 §5.3로 계산). `frozen_result.json`·결과 해시에 넣지 않는다. `RunPlan.knowledge`가 None이면 파일을 쓰지 않는다.
- 이벤트 `MessageCode.PLAUSIBILITY_CHECKED`(detail `"worst=<grade> findings=<n> lock=<lock_mode>"`), 계획 근거가 있을 때만.
- Lock 확정 파일 `locks/<stage>.confirmed.json`에 판정이 있을 때만 `plausibility: {worst, keys: ["<grade>:<key>", …], catalog_fingerprint, limit_layers: [...]}`를 더한다.
- `ApprovalDecision.plausibility: tuple[str, ...] = ()`(OMIT_DEFAULT, `"<grade>:<key>"` 정렬) + `warnings`에 한국어 줄. 발행 `PublishManifest` 경고에 `"plausibility:<grade>:<key>"`.

### 5.6 결정 지점별 동작
| 지점 | 근거 | 미판정 | 주의·한계에 붙음 | 비물리 |
| --- | --- | --- | --- | --- |
| 컴파일(제출·검증) | current | 없음 | 없음 | 탐색 키의 초기값 → 기존 `check_bounds` 오류(카탈로그 한계가 하드 한계이므로) + 문구 끝 "(카탈로그 한계: {family}, {층} — 바꾸려면 절대 하한·상한 칸에 직접 입력)". 탐색 안 하는 키 → 경고 Issue `knowledge.<key>` "기준값이 물리 한계 밖 — 이 값으로는 결과를 확정·승인할 수 없습니다" |
| Stage 끝(worker) | plan | 기록만 | 자동 Lock → `manual_by_guard` | 자동 Lock → `manual_by_guard` |
| Wave 경계 | `plausibility.json` | — | `pipeline.guard_lock_stages(run_dir, plan, wave)`를 `manual_lock_stages`와 합쳐 기다림 | 같음 |
| `confirm_lock`(사람) | current | 그대로 | `note` 비면 INVALID_INPUT(`path="note"`, "물리 타당성 주의: 확정 이유를 적어 주세요") | APPROVAL_DENIED `detail{reason: "PLAUSIBILITY", worst, keys}` |
| `confirm_lock`(`reviewer`가 `agent:`로 시작) | current | 그대로 | APPROVAL_DENIED `PLAUSIBILITY_HUMAN_ONLY` | APPROVAL_DENIED |
| 승인 `approved`(manual) | current | `warnings` 한 줄 | `reason` 비면 INVALID_INPUT | APPROVAL_DENIED(보류·반려는 됨) |
| 사전 승인 | current | 그대로 | `held` + 경고 "물리 타당성 주의 — 사람 승인 필요" | `held` + 경고 |
| 발행 | current | 경고 | 경고 문자열 | `material.k`를 만들지 않음 + 경고(승인 뒤 카탈로그가 바뀐 경우 포함) |
- 마지막 Wave에서는 파이프라인이 멈추지 않는다(기존 규칙). 그 결과는 승인·발행이 막는다.
- 앞 Wave에서 비물리로 멈춘 실행: 확정이 거부되므로 할 일은 (가) 실행 취소 후 범위·모델·데이터를 고쳐 다시, 또는 (나) 값이 맞다면 로컬 카탈로그 한계를 이유·출처와 함께 바꾼 뒤 확정(그때는 주의 → 이유 필수). 화면·CLI 문구가 이 둘을 안내한다.
- 판정 파일(`plausibility.json`)을 손으로 고쳐도 사람 결정 지점은 current로 다시 판정하므로 우회되지 않는다(시험).
- 사용자 탐색 한계를 카탈로그보다 넓게 줘도(결정 5) 가드 판정은 카탈로그 `limit` 기준이다(탐색만 넓어짐).
- 받은 Lock(`lock_from`) 읽기는 하나다: 파이프라인(Wave 경계 다시 판정·`_load_lock`)과 서비스(확정 줄·확정 창·승인 판정)가 `knowledge_service.read_received_lock`(sha 검사 — internal은 실행이 기록한 Lock sha, project는 계획의 `#sha256=`)을 쓴다. 못 읽으면 둘 다 "판정할 수 없음 → 확정 필요".
- 대기 안전망: `awaiting_lock` 동안 `stage_table`(모니터 확정 줄)·`confirm_lock`·`lock_targets`는 파이프라인이 실제로 기다리는 Stage(마지막 `LOCK_AWAITING` 묶음)도 확정 대상으로 본다 — 서비스 판정과 어긋나도 사람이 GUI에서 늘 진행할 수 있다. 다시 큐에 넣는 조건 = 그 Wave의 manual ∪ guard ∪ 기다리는 Stage가 모두 유효하게 확정됨(같은 Wave의 manual만 확정해서 확정 → 큐 → 다시 대기가 되풀이되지 않음).
- 등급과 별도로 이유가 필요한 경우(`confirm_lock`·확정 창 `RunService.lock_note_reason`): manual이 아닌 확정 대상(물리 타당성 guard·파이프라인이 기다리는 auto Stage) → 이유 필수 + 사람만(지금 근거 판정이 정상이어도 — 파이프라인이 guard Stage 확정 기록에 사람 검토자를 요구하므로); 판정할 수 없음 → 이유 필수 + 사람만(`agent:` → APPROVAL_DENIED `PLAUSIBILITY_HUMAN_ONLY`).
- "판정 불가"는 하나의 상태다(`KnowledgeService.judge_stage` → (판정, 이유), `confirm_lock`·`lock_note_reason` 공용): 판정 계산이 실패한 모든 경로 — 받은 Lock을 sha 검사로 못 읽음·이 Stage 최선을 못 읽음(`judge_problem`), 지금 근거 판정 예외(`check_stage`), auto Lock Stage의 계획 근거 다시 판정 예외(`plan_guard_mode`)·가져온 Stage의 조상 상자 못 읽음 — 가 같은 규칙(이유 필수 + 사람만)이고 manual Stage도 같다. 계산된 판정이 있으면 비물리 거부는 그대로. 분류 없는 실행(판정 대상 아님)은 판정 불가가 아니다(§5.8).
- 확정 기록(`locks/<stage>.confirmed.json`)에 이 실행 `run_id`를 넣는다. 파이프라인 Wave 경계와 `confirm_lock`의 다시 큐 조건은 같은 검사(`pipeline.confirmation_valid`)를 쓴다: `lock_id`·`sha256`·`stage_id`가 맞고 `reviewer`가 비지 않음, `run_id`가 있으면 이 실행(추가 탐색에서 가져온 Stage는 조상 실행도 — `pipeline.run_ancestors`: 동결 계획의 `continuation.parent_run_id`를 실행 DB 계획 해시로 확인하며 부모 → 조부모 …로 따라감, 깊이 상한 `ANCESTOR_DEPTH_MAX`(64)·순환이면 멈춤·못 읽는 계획에서 멈춤), guard Stage(지금 guard가 확정을 요구하는 Stage)는 `run_id`·`note`(이유)·사람 검토자(`agent:`로 시작하지 않음)가 있어야 한다 — 이 실행 기록이든 조상 기록이든. 조상 기록은 거기에 더해 기록 당시 판정(`plausibility.worst`)이 지금 요구 등급(`confirmation_valid(…, need_grade=)` — 다시 판정·가져온 판정 파일 신호 중 가장 나쁜 등급, 모르면 주의) 이상이어야 받는다(칸이 없으면 = 판정 없이 한 확정이면 받지 않음). 그래서 정상일 때 미리 한 확정·에이전트 확정은 분류가 바뀐 추가 탐색에서 쓰이지 않는다. 이 실행 기록은 등급을 다시 견주지 않는다(같은 동결 계획·자료로 `confirm_lock`이 그때 사람·이유를 요구했고, 지금 근거 판정이 계획 근거보다 가벼우면 확정 → 다시 대기가 끝없이 되풀이됨). 가져오지 않은 Stage는 이 실행 `run_id`만, 형제 실행 기록·다른 Stage 기록은 받지 않는다. `run_id`가 없는 예전(K1 전) 기록은 manual 확정에만 받는다. guard가 아닌 Stage(manual·정상 auto)의 기록은 검토자·이유를 보지 않는다(예전 형식 manual 기록 그대로).
- 추가 탐색에서 가져온 auto Lock Stage도 guard 판정 대상이다: 이 실행 계획 근거로 실행 자료(가져온 `stage_result.json` 최선·받은 Lock)를 다시 판정한다. 탐색 상자는 이 실행에 커서가 없으므로 그 결과를 만든 조상 실행(`pipeline.stage_origin_run` — 사슬을 따라 그 Stage를 가져오지 않은 가장 가까운 실행)의 마지막 체크포인트 상자(`pipeline.carried_box`, 적응형이 아니면 계획 상자; 만든 실행·상태를 못 찾으면 판정할 수 없음 → 확정 필요·판정 불가)다 — 파이프라인 Wave 경계, 서비스 다시 판정(`plan_guard_required`), 확정 창·승인(`check_run`)·리포트·파라미터 카드(`KnowledgeService._box`)가 같은 상자를 쓴다. 가져온 `plausibility.json`(조상의 Stage 끝 판정 사본)은 판정 근거가 아니지만 확정 요구를 더하기만 하는 신호다: `worst` ≥ 주의이거나 `lock_mode == manual_by_guard`(못 읽음·다른 Stage·모르는 `lock_mode`면 주의)면 다시 판정이 정상이어도 확정 필요(`knowledge_service.carried_record_need`, 고치거나 지워도 요구가 줄지 않음). `guard_lock_stages`는 여전히 가져온 Stage를 보지 않는다(파이프라인 `_guard_recheck`·서비스 `plan_guard_required`가 본다). 주의 이상·판정 불가면 유효한 확정 기록(조상 사슬 허용) 없이는 다음 Wave가 그 Lock을 받지 않는다 — 같은 Wave의 가져온 Stage는 그 Wave 경계에서, 앞 Wave에서 가져온 Stage는 가져온 직후 그 Wave 경계에서 `awaiting_lock`(모니터 확정 줄·`lock_targets`·CLI `run confirm-lock` 대상).

### 5.7 화면
- **PKG 재료 표**(`material_table.py`): "재료 키" 다음에 **"재료 분류"** 칸. 확정 = family `label_ko`, 정확 별칭 제안 = 기울임·호박색 "제안: {label} — 확인 필요", 없음 = 회색 "미분류". 칸을 두 번 누르면 group별 family 목록 + "미분류" 콤보(버튼 아님). 저장은 기존 [PKG 저장](`_apply_package` 순서 끝에 `set_material_families`). 기준값 칸 배경: 주의 호박색, 비물리 빨강(정상·미판정 없음), 툴팁 "범위 {lo}~{hi} {단위} · 한계 {lo}~{hi} ({층}: {출처})". 표 아래 한 줄: "카탈로그 값은 상온 기준입니다 · 카탈로그: 기본{ + 팀 n}{ + 사용자}" (층 오류가 있으면 "(사용자 카탈로그 오류 — 무시됨)", 툴팁에 이유). 미분류 재료가 있으면 같은 줄에 "분류 안 된 재료 n개: 물리 타당성 검사를 하지 않습니다(Lock은 막지 않음)".
- **범위 표**: 사용자 한계가 없는 쪽에 카탈로그 한계가 있으면 절대 하한·상한 칸에 회색 기울임 값 + 툴팁 "카탈로그 한계({family}, {층})". 입력하면 사용자 한계, 지우면 카탈로그 기본으로 돌아감. `set_bounds_context(…, default_limits)`로 받는다. 범위 출처 칸은 origin이 있으면 "사용자 지정(카탈로그)"·"사용자 지정(이력)".
- **모니터**: `StageRow.guard_lock: bool = False` — `plausibility.json`의 `lock_mode == "manual_by_guard"`. 확정 줄 목록 = plan manual ∪ guard_lock, guard 줄에는 "물리 타당성 확인 필요". 기존 확정 버튼(`CONFIRM_TEXT`)을 누르면 판정이 주의 이상일 때 **`ui/pages/lock_confirm.py:LockConfirmDialog`**: 표 키 | 값 | 범위 | 한계(출처) | 등급 | 원인, 이유 입력(필수), 상온 가정 줄. 비물리면 확정 단추 비활성 + "비물리 값은 확정할 수 없습니다. 값이 맞다고 판단하면 사용자 카탈로그(설정 폴더 knowledge/catalog.local.yaml)에서 그 한계를 이유·출처와 함께 바꾼 뒤 다시 여세요. 아니면 실행을 취소하고 범위·모델·데이터를 확인하세요." 새 버튼 없음(기존 버튼이 창을 연다).
- **파라미터 카드**: `ParamRow.grade: str = ""` → `ParamCard` 테두리·표시 "주의"(호박), "한계에 붙음"(주황), "비물리"(빨강), 툴팁 범위·한계·출처. 기존 "범위 경계"는 그대로(미분류 재료에도). 실행 중 값은 계획 근거로 `KnowledgeService.grade_values(run_id, stage_id, values)`가 계산.
- **리포트**: 판정이 있으면 "물리 타당성" 절 — Stage마다 키 | 값 | 단위 | 범위 | 한계(층·출처) | 등급 | 원인, 맨 위 요약("주의 2 · 한계에 붙음 0 · 비물리 0 · 미판정 1"), "카탈로그 값은 상온 기준" 줄, 실행 때 판정과 지금 판정이 다르면 "실행 때: 주의 → 지금: 정상(사용자 카탈로그 한계 변경)". 판정이 없으면 절 자체가 없다(예전 HTML 바이트 불변).
- **승인(리포트 페이지 `decide`)**: 요약 한 줄 + 주의 이상이면 이유 필수 표시, 비물리면 "승인" 선택 비활성(보류·반려는 됨).

### 5.8 예전 프로젝트·실행
- 분류가 없는 프로젝트: manifest·계획·덱 바이트, 탐색 범위, Lock 흐름, 리포트 HTML 모두 그대로. 화면에는 "미분류" 칸과 미분류 안내 줄만 보인다. 판정 대상이 아니므로 "판정 불가"(§5.6)도 아니다 — manual 확정은 예전처럼 이유 없이, 검토자 그대로.
- 예전 추가 탐색 실행(사슬 P → C1 → G)의 가져온 manual Stage 확정 기록(조부모 `run_id`)도 조상 사슬로 받는다 — 이미 확정한 Stage를 다시 묻지 않는다.
- 예전 실행(`RunPlan.knowledge` 없음): `plausibility.json` 없음 → 파이프라인 동작 그대로. 나중에 분류를 지정하면 사람 결정 지점(확정·승인·발행)은 current 근거로 판정한다(§13 질문 2, 기본 "예").
- 예전 스냅샷 계획은 그대로 읽힌다(`test_old_snapshot_without_new_fields_still_loads`).

### 5.9 CLI (읽기 전용)
- `matfit knowledge families [--family ID]`: 병합 카탈로그 family 목록(ID·이름·층·파라미터 수) 또는 한 family 상세 + 층 상태.
- `matfit knowledge validate [--file PATH]`: 병합 카탈로그 검사, 또는 로컬 파일 하나를 그 층 자리에 넣어 검사. 오류 있으면 기존 CLI 오류 코드 규칙(INVALID_INPUT)으로 끝.
- `matfit knowledge check [--run RUN [--stage STAGE]]`: 실행 없으면 기준값 판정, 있으면 Stage·실행 판정(current) + 원인. `run confirm-lock`·`approve`는 서비스 규칙(§5.6)이 그대로 적용된다(이유는 `--note`·`--reason`).

### 5.10 탐색 절대 한계 기본값 (카탈로그)
- 컴파일러: `RecipeCompiler(…, knowledge: KnowledgeBasis | None = None)`, 키마다 `project.key_bounds(k, spec, basis.limit_for(k))`. `SearchSpace.limit_origins: tuple[tuple[str, str], ...] = ()`(OMIT_DEFAULT, 모두 빈 값이면 빈 튜플), `SearchSpace.origins: tuple[str, ...] = ()`(OMIT_DEFAULT, `bound_origins`).
- `RunService.__init__(…, knowledge: KnowledgeService | None = None)`(맨 뒤 키워드, 없으면 지금과 같음). `_compile`·`_continue_plan` 둘 다 basis를 넘긴다(추가 탐색 = 새 실행, 지금 분류·카탈로그).
- `prescale`·`continuation`의 "절대 한계 도달" 문구는 바꾸지 않는다(`limited`에 카탈로그 한계도 들어감 — 출처 구분은 리포트 탐색 표에서).

### 5.11 K1 구현 메모
- 씨앗 카탈로그: 9 family, 출처 61개(공개 문헌·자료 59 + 규칙 출처 `rule_half_double`·`rule_poisson_isotropic`). `sources.yaml` 항목에 선택 칸 `url`·`quote`(짧은 인용)를 더했고 `year`는 선택. 출처 제목·인용의 공개 제품명은 인용 그대로 둔다(부품 번호·사내 값 없음).
- 값이 없는(null) 파라미터는 항목을 두지 않는다(검사 안 함): `dynamic_e`는 모든 family에서 빠짐, 유리 `tens_stress`는 대표값이 없어 빠짐. 구리 E는 출처 기반 물리 한계 66.6~191.4 GPa 그대로.
- `limit_basis`는 `source`·`rule` 외에 쪽마다 다른 `[하한, 상한]` 목록도 받는다(구리 `sigma_y` = `[rule, source]`, 섞인 한계는 쪽마다 넓힘). 규칙 한계는 [범위 하한 ÷ 2, 범위 상한 × 2], ν 규칙 한계는 0.49에서 자른다(`rule_poisson_isotropic`).
- 범위는 한 점(하한 = 상한)도 허용한다(한계는 엄격히 하한 < 상한). EMC ν·언더필 `tens_stress`는 출처 값이 하나뿐이라 그 밖 값은 모두 주의.
- 별칭: 2자 미만(예 "동", "칩")은 넣지 않는다. 정규화 형태로 적는다(`fr_4`, `sac_305`, `die_attach`, `solder_resist`, `solder_mask`).
- `SearchSpace.limit_origins`는 한쪽이라도 `"catalog"`일 때만 기록한다(사용자 한계만 있는 예전 프로젝트의 계획 해시 불변). `SearchSpace.limited`에는 카탈로그 한계도 들어간다(§5.10).
- 더한 칸(모두 기본값이면 JSON에서 빠지거나 표시 전용): `Finding.family_id`·`Finding.origin`, `Cause.short`, `Verdict.labels`·`KnowledgeBasis.labels`(family 이름), `ParamRow.grade_tip`, `LayerStatus.present`. `lock_mode`는 Lock을 내지 않는 Stage(`plan_lock` = `"none"`)에서 늘 `auto`.
- `pipeline.guard_lock_stages(files, run_id, plan, wave)`(계약의 `run_dir` 대신 파일 포트·실행 ID). `confirm_lock`은 대기 Wave의 모든 Lock Stage를 대상으로 받고 지금 근거로 다시 판정한다(판정 파일을 고쳐 guard 줄을 지워도 우회 불가). `RunService.lock_verdict`·`value_verdict`(확정 창·파라미터 카드용)를 더했다.
- 승인: 사전 승인 결정(`preauthorized`)이 주의 이상이면 `held` + 이유·경고 "물리 타당성 주의 — 사람 승인 필요", 그 상태로 approved 기록은 APPROVAL_DENIED. 결정 기록에 `plausibility`(`"<grade>:<key>"`, 비면 빠짐).
- 발행: 지금 근거가 비물리면 승인이 있어도 `material.k`를 만들지 않고 상태 `review`, 승인 물성 파일(`approved_material.json`)은 무효로 치우지 않고 그대로 둔다(근거 보존, 분류·카탈로그를 되돌리면 다시 발행됨). 경고 `plausibility:<grade>:<key>`·`plausibility:unclassified:…`·`plausibility:unphysical:…`는 `ReportData.warnings`(리포트 경고 절)로 간다(`PublishManifest`에는 경고 칸이 없음). `PlausibilityReport`는 `application/knowledge_service.py`에 둔다.
- `KnowledgeService`의 상자 판독(`_box`)은 `RunReader`의 내부 판독기(`_jobs`·`_Checkpoints`)를 그대로 쓴다(`run_reader.py`는 K3 소유라 공개 메서드를 더하지 않음). `KnowledgeSource`에 `stamp()`·`user_catalog_path()`·`read_file()`을 더했다(파일이 바뀌면 다시 읽기, `validate --file`).
- `bootstrap.knowledge_source()`(설정 `knowledge_dirs`는 `ReadOnlyUserSettings`로 읽음), `bootstrap.build_knowledge()`(프로젝트 없이 카탈로그만 — `knowledge families·validate`가 project.json 없는 폴더에서 씀). `App.knowledge` 필드.
- 화면: 재료 표는 `set_knowledge(options, checker, limits_fn, status)`·`set_families(assigned, suggestions)`로 받는다(분류를 표에서 바꾸면 카탈로그 한계 기본값도 바로 바뀌어야 해서 `set_bounds_context`에는 `origins`만 더함). 분류 칸은 논리 열 맨 끝(물성 열 번호 불변), 화면에서 재료 키 다음 — 기존 `test_material_cards_ui.py`의 머리글 순서 기대를 고쳤다. `remember_aliases`(별칭 기억)는 K1 화면에서 부르지 않는다(K2). 이벤트 이름 "물리 타당성 판정".
- CLI: `knowledge validate --layer user|team`(기본 user), 없는 파일은 NOT_FOUND. 시험은 계약의 `tests/unit/test_cli.py`가 없어 `tests/integration/test_cli.py`에 더했다.
- (검증 뒤 수정 D1) 로컬 층(사용자·팀)을 읽고·해석하고·병합하다 난 오류는 종류와 상관없이 그 층 이슈가 되고 그 층만 버린다(§3.1): yaml 값 생성 오류(`note: 2026-02-30`·`!!int abc`·`!!timestamp foo` 등 ValueError·AttributeError·KeyError)는 "yaml 값 오류", 층 읽기 예외(권한 등)는 "읽기 오류", `parse_layer` 예외는 "검사 중 오류", `merge`의 층 적용 예외는 "병합 중 오류". 기본 층 예외는 그대로 INTERNAL. 그래서 제출·Lock 확정·승인·발행·`knowledge check`·모델 화면 분류 칸은 아래 층으로 동작하고, 상태 줄·`knowledge families`·`knowledge validate`(INVALID_INPUT, INTERNAL 아님)에 그 층 오류가 보인다.
- (검증 뒤 수정 D2) 로컬 덮어쓰기로 판정을 바꿀 수 있는 칸(`limit`·`range`·`ratio_to`)은 모두 `reason`·`src`가 있어야 한다(없으면 층 거부, §3.4를 맞춤). `ratio_to`를 바꾸면 `typical`·`range`·`limit`을 함께 줘야 하므로 한계 출처(`limit_layer`·`limit_src`·`limit_reason`)가 그 층으로 보고된다. `limit_basis`는 `limit`과 함께만 바꾸고, 로컬 층이 `limit`을 바꾸며 근거를 주지 않으면 `source`(아래 층의 `rule`을 잇지 않음). 관계식은 덮어쓸 수 없고 `relations_add`(판정을 더 엄하게만)만 된다. `range`의 `reason`은 검사만 하고 따로 표시하지 않는다(파일에 남음).
- (검증 뒤 수정 D4) Wave 경계 확정 대상은 판정 파일을 그대로 믿지 않는다(fail closed). `read_record`는 없으면 None, 못 읽거나 객체가 아니면 INVALID_STATE. `pipeline.guard_lock_stages`는 판정 파일 못 읽음·객체 아님·다른 Stage·모르는 `lock_mode`·`worst`와 어긋남(주의 이상인데 auto)·Lock은 썼는데 파일 없음(가져온 Stage 제외)을 확정 필요로 본다. `RunService.confirm_lock`(다시 큐에 넣는 조건)과 대기 중 `stage_table`은 Lock을 쓴 auto Stage를 `KnowledgeService.plan_guard_required`(worker와 같은 계획 근거 판정을 실행 자료로 다시 냄, 못 내면 확정 필요)로도 본다 — 판정 파일을 고치거나 지워도 같은 Wave의 다른 Lock Stage 확정으로 guard Stage가 확정 없이 지나가지 않는다(고친 판정 파일에도 모니터 guard 줄이 남음).
- (검증 뒤 수정 D6) `henkel_8008ht_ds`의 `year: 8008`(오타)를 뺐다 — 그 출처 기록(제목·URL·인용)에 연도가 없다(`year`는 선택 칸). 기본 출처 연도는 1900~2100(시험).
- (검증 뒤 수정 D7) 표시 보조의 조용한 실패를 보이게 했다: 모델 화면은 카탈로그를 못 읽으면 분류 칸을 숨기고 표 아래 줄·PKG 메시지에 "재료 카탈로그를 읽지 못했습니다 — 재료 분류·물리 타당성 표시 없음: {이유}"(재료 표 상태 줄은 family 목록이 없어도 글이 있으면 보임), 리포트 화면은 판정을 못 내면 "물리 타당성: 판정하지 못했습니다 — {이유} (승인할 때 다시 판정합니다)". 판정 파일 읽기 실패는 D4대로 멈춤 쪽에서 확정 필요.
- (검증 뒤 수정 D9) `knowledge families --family`의 관계식은 규칙 글(`rule`)·등급·출처로 찍는다(예전엔 `Term(...)` repr).
- (검증 뒤 수정, 문서) §2 K1 줄에 `ui/view_models.py`(이벤트 이름 "물리 타당성 판정")를 더했다.
- (재검증 뒤 수정 D1) 숫자 칸(`typical`·`range`·`limit`·관계식 수·계수)은 유한하고 절댓값 ≤ 1e15(`NUM_ABS_MAX`)여야 하고(float로 못 바꾸는 큰 정수도 그 층 이슈), 출처 `year`는 모든 층에서 1900~2100 정수다 — `year: 0x…`처럼 10진 4300자리를 넘는 정수가 층 검사를 지나 병합 끝 지문 계산에서 ValueError를 내 카탈로그 전체(제출·`knowledge validate`·`families`)를 막던 것. 지문은 층 적용 안에서 계산해 지문을 못 내는 로컬 층은 "병합 중 오류"로 버리고, 마지막에 받아들인 층의 지문을 쓴다(기본 층은 그대로 INTERNAL). 이슈 문구의 값은 잘라 보이고 repr이 실패하는 값도 예외 없이 보인다. 설정 `knowledge_dirs` 항목에 NUL 등 OS가 받지 않는 글자가 있으면 그 팀 층만 "읽을 수 없는 경로(…)" 이슈가 되고 `stamp()`·층 읽기는 예외를 내지 않는다.
- (재검증 뒤 수정 D4) 파이프라인 Wave 경계도 Lock을 쓴 auto Stage를 실행 자료(계획 근거, 기준값 ← 앞 Lock ← `stage_result.json` 최선, 체크포인트 커서의 탐색 상자)로 다시 판정한다(`knowledge_service.plan_guard_mode` — worker Stage 끝 판정·`KnowledgeService.plan_guard_required`와 같은 계산, `plausibility.json`은 보지 않음). 다시 판정이 주의·한계에 붙음·비물리이거나 자료를 못 읽어 판정할 수 없으면 유효한 확정 기록(Lock sha 일치) 없이는 awaiting_lock — Stage 끝 체크포인트 뒤·대기 커밋 전에 죽은 실행의 판정 파일을 고치거나 지우고 재개해도 확정 없이 지나가지 않는다. `plan_guard_required`도 이 Stage 최선·앞 Lock을 못 읽으면 확정 필요로 본다.
- (오케스트레이터 승인) `limit_basis: rule` 한계(범위 하한 ÷ 2, 상한 × 2, ν는 0.49에서 자름)는 바깥 한계 출처를 찾지 못해 지금은 그대로 쓴다. 대신 판정 근거·판정이 근거를 싣고(`BasisEntry.limit_basis`·`Finding.limit_basis`, 출처 기반이면 JSON에서 빠짐 → 예전 계획 바이트 불변, `CatalogLimit.basis`) 재료 표 기준값 툴팁·카탈로그 한계 칸 툴팁·Lock 확정 창·판정 문구(CLI·승인 경고·파라미터 카드)·리포트 표에 "규칙 한계"(한쪽만이면 "하한 규칙 한계"·"상한 규칙 한계")를 붙인다(예전엔 출처 목록 속 `rule_half_double` ID로만 드러남). `knowledge families --family`는 전부터 근거(`rule`·`source`)를 찍는다.
- (오케스트레이터 승인) 제조사 데이터시트(`datasheet_range`)는 공개 인용으로 `sources.yaml`에 그대로 둔다.
- (재검증 2차 수정 D-1) 프로젝트 Lock(`lock_from: project:…#sha256=`)을 파이프라인은 sha 검사로, 서비스는 sha 없이 읽어 서비스 `plan_guard_required`는 False·모니터 확정 줄 없음인데 파이프라인은 기다리던 어긋남(같은 Wave에 manual Stage가 있으면 확정 → 큐 → 다시 대기 되풀이)을 고쳤다. 공용 읽기 `read_received_lock`(서비스는 internal Lock sha를 마지막 체크포인트 `locks`, 없으면 `frozen_result.json`에서 찾는다, `KnowledgeService(…, files=)`), `KnowledgeService.judge_problem`(판정할 수 없는 이유), `RunService.lock_targets`·`lock_note_reason`, 모니터는 대기 Wave 확정 대상 버튼을 켜고 등급과 별도로 이유가 필요하면 `LockConfirmDialog(…, why=)`를 연다(판정 없음도 됨). 다시 기다리는 Stage(새 `LOCK_AWAITING`)는 이미 확정했어도 버튼이 다시 켜진다.
- (재검증 2차 수정 D-2) 파이프라인이 확정 기록에서 lock_id·sha만 보던 것을 `confirmation_valid`로 바꿨다(이유·검토자 없이 lock_id·sha만 맞춘 위조, 같은 Lock 내용을 가진 다른 실행의 확정 파일 복사 → 다시 대기). 추가 탐색이 부모 실행에서 가져온 확정 기록은 부모 `run_id`로 받는다. 예전 실행(K1 전 main으로 만든 대기 실행)을 재개해 확정하면 끝까지 간다.
- (재검증 2차 수정 메모3) 분류된 재료에 사용자 상한만 카탈로그 하한보다 낮게(또는 사용자 하한만 카탈로그 상한보다 높게) 넣으면 쪽별 병합(사용자 쪽이 이김, 그대로)이 뒤집힌다. 그때 표·저장·컴파일 오류는 "{키}: 사용자 상한 {값}이 카탈로그 하한 {값}({출처 id})보다 낮음 → 반대쪽 한계도 직접 넣거나, 로컬 카탈로그 한계를 근거와 함께 바꾸세요. 카탈로그 범위 밖 값은 Lock·승인에서 비물리로 막힙니다"(`search_bounds.limit_conflict`·`check_limit(…, origin, src)`·`check_bounds(…, src)`, 예전 "절대 한계는 하한 < 상한이어야 합니다 [카탈로그 하한 ~ 사용자 상한]" 대신)이고, 자동 범위·유효 한계는 사용자 한계만으로 잘라 사용자 한계를 넘지 않는다. 사용자 한계끼리 뒤집힌 경우는 예전 문구 그대로.
- (최종 검증 수정 1) 판정 불가 단일 상태: `confirm_lock`이 `check_stage` 예외를 삼켜 판정 없음으로 두고 `_note_need`는 `judge_problem`만 봐서, 판정 계산 오류(원인 모으기 예외 등)·계획 근거 다시 판정 예외에서 `agent:` 검토자가 확정할 수 있던 것(manual은 이유 없이도)을 고쳤다. `KnowledgeService.judge_stage`가 세 경로를 모으고(`plan_guard_required`는 `_plan_guard`의 앞 값), `RunService._judge`·`_note_need(…, problem)`이 같은 이유를 쓴다.
- (최종 검증 수정 2) 손자 추가 탐색: `_carry_in`은 확정 기록을 그대로 복사하므로 손자에게는 조부모 `run_id`가 있다. `confirmation_valid(…, ancestors=)`·`run_ancestors(files, store, run_id)`로 가져온 Stage에 한해 조상 사슬을 받는다(파이프라인 Wave 경계·`confirm_lock` 다시 큐 조건 같음). `parent_run_id=` 인자는 호환으로 남겼다.
- (최종 검증 수정 3) 게이트로 막힌 부모의 같은 Wave guard Stage(확정 기록 없음)를 추가 탐색이 그대로 다음 Wave로 넘기던 것: `_CARRY_FILES`에 `plausibility.json`을 더하고(표시용), 파이프라인 `_unconfirmed_locks`·서비스 `_guard_stages`가 가져온 Stage도 실행 자료로 다시 판정한다(가져온 Stage의 상자는 아래 잔여 수정 1에서 조상 실행 상자로 바꿈 — 파이프라인 `_guard_recheck`·서비스 `_plan_guard` 같음). 추가 탐색 시작 때 가져온 앞 Wave의 경계도 검사해, 계획 근거가 바뀌어 주의가 된 가져온 Lock은 대상 Stage를 풀기 전에 확정을 받는다(재개는 그 Wave 경계 체크포인트부터).
- (최종 검증 잔여 수정 1) 가져온 Stage를 이 실행의 계획 상자로 판정해, 적응형 탐색에서 부모의 줄어든 마지막 상자 끝에 붙은(한계에 붙음) Stage가 추가 탐색에서 "정상"이 되어 사람 확정 없이 다음 Wave로 넘어가던 것(승인 `check_run`도 같은 상자): (가) 가져온 Stage는 그 결과를 만든 조상 실행의 마지막 체크포인트 상자로 판정한다(`pipeline.stage_origin_run`·`carried_box` — 파이프라인 `_guard_recheck`, `KnowledgeService._box`·`_plan_guard_need`). (나) 가져온 `plausibility.json`의 주의 이상·`manual_by_guard`를 확정 요구를 더하기만 하는 신호로 합친다(`carried_record_need`) — 부모 판정 파일과 체크포인트 상자가 어긋나도(한쪽을 고쳐도) 요구가 빠지지 않는다. 둘 다 두는 까닭: (가)만이면 부모가 판정 때 쓴 상자와 체크포인트 상자가 어긋난 경우를, (나)만이면 판정 파일을 고치거나 지운 경우를 놓친다. 공용 계산은 `knowledge_service.plan_guard_mode`(확정 필요 여부, 그대로)·`plan_guard_verdict`(요구 등급을 낼 판정)·`join_needs`(요구 등급 합치기, 모르면 주의).
- (최종 검증 잔여 수정 2) 조상 확정 기록을 받을 때 검토자·기록 당시 판정을 보지 않아, 부모에서 `agent:`가 (정상이던) auto Stage를 미리 확정한 기록이 분류를 주의로 바꾼 추가 탐색에서 그대로 쓰이던 것: `confirmation_valid`는 guard Stage 기록에 사람 검토자·이유를 요구하고, 조상 기록은 `plausibility.worst` ≥ 지금 요구 등급(`need_grade`, 파이프라인은 `_guard_recheck` 결과, `confirm_lock` 다시 큐 조건은 `KnowledgeService.plan_guard_grade`)일 때만 받는다. `need_grade`는 맨 뒤 키워드(기본 None = 주의)라 예전 호출은 그대로 된다. `confirm_lock`은 guard Stage를 지금 근거 판정과 상관없이 사람만 확정하게 했다(`_note_need` — 파이프라인이 받지 않을 에이전트 기록을 쓰고 대기에 머무르지 않게). 예전 형식 manual 기록(분류 없음, guard 아님)은 그대로 받는다.

## 6. 이름 매칭·재료 제안 창 (K2)

### 6.1 입력 이름
재료 키마다: 재료 키, 그 재료를 쓰는 층의 `Layer.name`들, 가져온 PKG면 그 재료에 연결된 `ImportedPart.name`들, 연결된 재료카드 이름. 모두 **신뢰하지 않는 입력**(매칭에만 쓰고 어디에도 저장하지 않음 — 별칭 파일엔 재료 키만, §6.7).

### 6.2 정규화 `normalize_name`(K1 `catalog.py`)
1. NFKC → 소문자. 2. 영숫자(한글 포함 `str.isalnum`)가 아닌 글자로 나눔. 3. 첫 조각이 `^(l|ly|layer)\d+$`이면 버림. 4. 각 조각을 글자 덩어리·숫자 덩어리로 나눔. 예: `"L1_EMC_A1"` → (`emc`, `a`, `1`), `"ＭＯＬＤ cap"` → (`mold`, `cap`).

### 6.3 이름 점수
- 별칭 a(정규화 토큰을 이은 문자열 `ja`, 길이 |a|). 이름의 연속 토큰 묶음(1~3개)을 이은 문자열 r.
- **기억한 이름**(사용자·팀 별칭 파일, 이름 전체 토큰이 정확히 같음): name = 2.5.
- **정확**: r == ja, |a| ≥ 3 → 2.0. **짧은 정확**: |a| ≤ 2 → 1.5.
- **유사**: |a| ≥ 4이고 `difflib.SequenceMatcher(None, r, ja).ratio()` ≥ **0.85** → 1.6 × ratio. **접두**: 짧은 쪽 ≥ 4자이고 긴 쪽이 그것으로 시작 → 1.6 × 0.9. |a| ≤ 3인 별칭은 유사·접두 일치 없음.
- **가장 긴 정확 일치가 이긴다**(K2 검증 수정): 한 이름 안에서 정확 일치(정확·짧은 정확·기억한 이름 = 이름 전체)한 토큰 묶음 안쪽의 더 짧은 정확 일치와, 그 묶음 안(같은 묶음 포함)의 유사·접두 일치는 점수가 되지 않는다. 일치 구간: 정확·유사 = 비교한 묶음, 별칭이 묶음 앞부분인 접두 = 별칭 글자가 걸친 토큰까지. 예 `die_attach` → die attach(안쪽 `die` → Si 다이 아님), `solder_resist` → 솔더 레지스트(안쪽 `solder` 정확·접두 → 금속 솔더 아님). 겹치지 않는 두 정확 일치(`emc_sub`)는 그대로 모호.
- **앞부분 관계**(K2 재검증, K2 최종 검증으로 나눔): 별칭 a와 이름 묶음 r이 앞부분 관계(r ≠ a, 짧은 쪽 ≥ 4자, |a| ≥ 4, 긴 쪽이 짧은 쪽으로 시작 — 점수 종류가 유사로 기록돼도)일 때:
  - **(i) 이름이 더 긴 별칭을 통째로 품는다**(a가 r의 앞부분, `die_attachment` ⊇ `die_attach`): 긴 별칭이 이긴다 — 그 일치 구간(별칭 글자가 걸친 토큰까지) 안쪽(더 짧은 구간)의 더 짧은 별칭 일치(정확 포함, 기억한 이름 제외)는 점수가 되지 않는다. 예 `die_attachment`·`die_attaching`·`DIE ATTACHMENTS` → 다이 접착 medium(앞부분), 안쪽 `die` → Si 다이 아님.
  - **(ii) 이름 조각이 더 긴 별칭의 진부분 앞부분이다**(r이 a의 앞부분, |r| < |a|, `die_att`·`die_a` ⊂ `die_attach`): 구간 r 안쪽의 **다른 family** 더 짧은 정확 일치 h(`die`)를 지우지 않는다. h 뒤로 r에 이어지는 글자 수(토큰 글자만, `_` 빼고)가 **3 이상**(`die_att`·`die_atta`·`solder_res`·`copper_clad`)이면 두 일치 모두 **앞부분 일치 점수 1.6 × 0.9 = 1.44**의 "이름 겹침" 후보(확신도 상한 medium, §6.5) — 값·위치 근거가 없으면 동점이라 low(두 계열이 후보로 보이고 사람이 고른다), 근거가 한쪽을 0.5 이상 올리면 그쪽 medium. **0~2글자**(`die_a`·`Die A`·`die_a1`·`DIE_A_TOP`·`top_die_a`·`die_at`·`solder_r`·`solder_m1`)면 관계없는 조각 — 그 앞부분 일치는 버리고 짧은 정확 일치가 원래 확신도로 이긴다(K2 재검증 뒤 이 이름들이 다이 접착·솔더 레지스트 medium으로 바뀌어 E 5256 MPa를 제안하던 회귀를 고침). h가 a와 같은 family면(`mold_ca` ⊂ `mold_cap`, 안쪽 `mold`) 바꾸지 않는다.
  - **(iii)** 정확 토큰이 둘이고 그 사이 조각이 관계없는 경우(`die_a_emc` = `die` + `a` + `emc`)는 (ii)로 조각의 앞부분 일치가 빠져 K2 검증 수정(a04b21f) 때처럼 두 정확 일치가 동점 → low.
  - `die`·`die_top`은 그대로 Si 다이 high.
- **재료 토큰 다름**(K2 최종 검증): 재료 이름들(§6.1, 재료 키·층 이름 등 어느 것이든) 안에 family f의 `not_aliases` 구간이 있고 f의 일치가 그 구간 밖에 따로 있으면(`SiC_die`·`si3n4_die`·`silicone_die`·`MLCC_chip`, 재료 키 `sic` + 층 이름 `die`) f로 두되 **확신도 상한 medium**("이 이름 기억" 기본 끔), 근거에 "재료 토큰 다름", 제안 메모 맨 앞에 "재료 토큰이 '{f 이름}' 계열과 다름: 이름에 이 계열로 보지 않는 재료 이름({not_alias})이 같이 있습니다 — …".
- **경계 이름**(K2 최종 검증): 별칭 일치가 **다른** family g의 `not_aliases` 구간 안이면(`muf`·`molded_underfill` — EMC 별칭이면서 언더필 not_aliases) 확신도 상한 medium, 근거 "경계 이름", 메모(K2 최종 검증 잔여 — 원인 not_alias와 출처 층) "경계 이름: '{g 이름}' 계열이 뺀 이름(not_aliases) {not_alias}({g 층}) 안에서 '{f 이름}' 계열 별칭 {a}({f 층})가 맞았습니다 — …". 원인 not_alias = 그 일치를 덮는 g의 not_alias 중 가장 좁은 구간(같으면 긴 것, `FamilyCandidate.boundary_term`). 팀·사용자 로컬 family 별칭이 기본 카탈로그 not_aliases 구간 안이면(팀 별칭 `silicone` ⊂ Si 다이 not_alias `silicone`) 이 규칙대로 상한 medium이고 메모가 두 층을 밝힌다. 그 구간 안의 더 짧은 별칭(|a| < not_alias 길이)의 유사·접두 일치는 버린다(`chip_capacitor` 안의 `chip` ⊂ `chip_attach` 앞부분 → 다이 접착 아님).
- **수식 토큰**(K2 최종 검증 잔여, 카탈로그 `modifiers` §3.2): 위 규칙들 뒤 남은 일치 중 별칭이 규칙 `heads`이고 바로 앞·뒤 토큰(숫자 토큰은 건너뜀 — `die1_epoxy`·`chip_C1`, 복수형 `s`·`es`·`ies` — `silicon_gels`·`chip_caps`·`die_epoxies`) 또는 붙여 쓴 꼬리(정확 일치가 아닌 머리 묶음이 별칭 + 수식 — `silicongel`·`chipcap`)가 규칙 `tokens`이면 그 일치는 그 family 점수가 되지 않는다(기억한 이름 제외). 역할·재료 토큰(다이·칩·실리콘) 옆에 형태·접착·부품 수식이 붙은 이름은 그 재료 자체가 아니기 때문이다(E가 수십~10^5배 다른 재료를 실리콘 다이 high + "이 이름 기억" 켬으로 주던 오답). `reads_as`가 있는 규칙이 걸리면 그 family의 **수식 읽기** 일치(종류 `modifier`, 2.0, 근거 "수식 읽기 {head}+{token}", 구간 = 머리 + 수식 — 그 안의 다른 family 유사·접두 일치는 버림 — `die_epoxy`의 `epoxy` ⊂ `epoxy_molding_compound`)를 더한다. 읽기 없는 규칙도(K2 마지막 검증) 수식 토큰 자리(그 토큰 하나) 안의 다른 family 유사·접두 일치를 버린다 — `silicon_encap`의 `encap` ⊂ `encapsulant`, `silicon_epoxy`의 `epoxy` ⊂ `epoxy_molding_compound` → EMC medium 아님(low). 머리까지 덮는 더 긴 별칭의 유사 일치(`die_1_pad` ~ `die_pad` → 구리)와 정확 일치(`si_adhesive` → 다이 접착 medium)는 남는다. 규칙이 걸린 이름의 남은 일치와, 버린 family가 다른 이름(층 이름 등)에서 맞은 일치는 모두 "수식 토큰" 표시(확신도 상한 medium — 재료 키 `die_epoxy` + 층 이름 `chip`은 실리콘 다이 high가 아님). 메모 "수식 토큰: 이름에서 별칭 {head} 옆에 수식 토큰 {token}이(가) 붙어 '{버린 family}' 계열로 보지 않습니다[ — '{reads_as}' 계열로 읽었습니다](수식 토큰 규칙: {층}) — …"(low 행에도 — 왜 그 계열이 아닌지, `Classification.modified`; 버린 계열이 다른 근거로 최종 계열이면 아래 "메모 = 최종 결과"대로). 기본 카탈로그 Si 다이 규칙: (1) 일반 — `heads` = `die`·`chip`·`si`·`silicon`·`다이`, `tokens` = `epoxy`·`paste`·`glue`·`film`·`adhesive`·`bond`·`bonding`·`gel`·`pad`·`oil`·`tim`·`grease`·`rubber`·`elastomer`·`elastomeric`·`foam`·`potting`·`sealant`·`tape`·`encap`·`encapsulation`·`encapsulating`·`encapsulated`·`emulsion`·`enamel`·`cap`·`res`·`ind`·`capacitor`·`resistor`·`inductor`·`smd`·`에폭시`·`본딩`·`접착`·`페이스트`·`필름`·`겔`·`젤`·`패드`·`테이프`(K2 마지막 검증에 encap 계열·`elastomeric`·`emulsion`·`enamel`·`tape`·한글 수식 추가 — `encapsulant`는 EMC 별칭이라 넣지 않는다: 넣으면 `silicon_encapsulant`가 EMC medium이 된다. 아래 옆 낱말 규칙으로 두 계열이 맞서 low) → 실리콘 다이 아님(silicon + gel 등 = silicone(실리콘 고무·겔) 오타 — 그 계열이 없어 low, chip + 부품 = 칩 부품 low); (2) 다이 접착 읽기 — `heads` = `die`·`chip`·`다이`, `tokens` = `epoxy`·`paste`·`glue`·`film`·`adhesive`·`bond`·`bonding`·`에폭시`·`본딩`·`접착`·`페이스트`·`필름`, `reads_as: polymer.die_attach` → 다이 접착 medium(`다이 에폭시`·`다이 본딩`·`다이 접착` 포함); (3) 칩 부품 기호 — `heads` = `chip`, `tokens` = `c`·`r`(`chip_C`·`chip_R`); (4) 옆 낱말(K2 마지막 검증, 아래) — `heads` = `si`·`silicon`, `known` = 위치·번호·순서·다이 형태 낱말. 예: `silicon_gel`·`Silicon Gel`·`silicon_pad`·`silicon_glue`·`silicon_oil`·`silicon_tim`·`si_gel` → low, `die_epoxy`·`die_paste`·`die_glue`·`die_film`·`chip_bond` → 다이 접착 medium, `chip_cap`·`chip_res`·`chip_C`·`chip_R`·`chip_ind`·`SMD_chip` → low. 그대로인 것: `si_die`·`silicon_die`·`die`·`die1`·`top_die`·`main_die`·`chip` 단독·`die_r`(위치 낱말·숫자 접미) → 실리콘 다이 high, `die_attach`·`die_attach_film`·`die_bond`·`die_pad`(더 긴 정확 별칭이 이미 이김 — 안쪽 `die`가 빠져 수식 규칙이 걸리지 않음) → 그 계열 high. 수식 토큰 목록은 데이터라 로컬 층에서 늘린다(§3.4 `modifiers_add`).
- **모르는 옆 낱말**(K2 마지막 검증, 카탈로그 `modifiers`의 `known` 규칙 §3.2): 위 규칙들 뒤 남은 일치 중 별칭이 옆 낱말 규칙 `heads`이고 바로 앞·뒤 글자 토큰(숫자 토큰은 건너뜀 — 번호는 늘 괜찮다)이 그 머리의 `known`(복수형 포함)에 없으면 그 이름의 일치와, 그 family가 다른 이름(층 이름 등)에서 맞은 일치는 모두 "모르는 옆 낱말" 표시(확신도 상한 medium, "이 이름 기억" 기본 끔, 기억한 이름 제외). silicon이 silicone(실리콘 고무·겔) 오타일 수 있어서다 — K2 최종 검증 잔여의 not_alias 붙여 쓰기 경계 수정이 `silicon` + `e…` 막힘을 풀어 `silicon_encap`·`Silicon Encapsulation`·`silicon_epoxies`·`silicon_elastomeric`·`silicon_emcs`·`silicon emulsion`·`silicon enamel` 등이 실리콘 다이 high + 기억 켬이 된 결함을 토큰 하나씩이 아니라 이 일반 규칙으로 막는다(수식 토큰에 있는 낱말은 low, 그 밖의 모르는 낱말은 medium). 기본 카탈로그 Si 다이 규칙 `heads` = `si`·`silicon`, `known` = `top`·`bottom`·`bot`·`btm`·`upper`·`lower`·`up`·`down`·`mid`·`middle`·`center`·`centre`·`left`·`right`·`inner`·`outer`·`front`·`back`·`main`·`base`·`stack`·`stacked`·`first`·`second`·`third`·`a`·`b`·`bare`·`bulk`·`dummy`·`die`·`chip`·`wafer`·`interposer`·`상부`·`하부`·`메인`·`서브`·`다이`·`칩`·`웨이퍼`(`sub`는 기판 별칭이라 넣지 않는다 — 넣으면 `si_sub`가 기판 high로 남는다, `si_core`·`si_pcb`처럼 medium). 예: `silicon_emcs`·`silicon_edge`·`silicon_etch`·`silicon_eq`·`etch_silicon` → 실리콘 다이 medium(근거 "모르는 옆 낱말"), `si_encapsulant` → EMC medium(예전 high), `silicon_encapsulant`·`silicon_emc` → 두 계열이 맞서 low, 재료 키 `silicon_emcs` + 층 이름 `die` → 실리콘 다이 medium. 그대로인 것: `si_die`·`silicon_die`·`silicon`·`top_silicon`·`silicon_1`·`silicon_top`·`silicon_wafer`·`Silicon Interposer`·`silicon_2_top`·`silicon 다이` → 실리콘 다이 high. 메모 "모르는 옆 낱말: 이름에서 '{규칙 family}' 계열 별칭 {head} 옆에 위치·번호·순서가 아닌 낱말이 붙어 철자가 비슷한 다른 재료(예: silicon ↔ silicone)일 수 있습니다(옆 낱말 규칙: {층}) — '{최종 계열}' 계열로 두지만 {확인 꼬리}"(옆 낱말 자체는 신뢰하지 않는 입력이라 메모에 넣지 않음, `Classification.neighbors`). 옆 낱말 목록은 데이터라 로컬 층 `modifiers_add`로 늘린다(같은 머리는 합침).
- **not_alias 붙여 쓰기의 경계**(K2 최종 검증 잔여): not_alias가 이름의 마지막 토큰 중간에서 끝나면(접미 변형) 그 토큰은 이름 첫 토큰이거나 not_alias 자기 토큰 경계에서 시작해야 한다(`silicon_rubbers` ⊇ `silicon_rubber`, `chip_capacitors` ⊇ `chip_capacitor`). 아니면 not_alias 낱말 하나가 다음 낱말 첫 글자까지 걸친 우연이라 막지 않는다 — 예전엔 `silicon_emc`·`silicon_encapsulant`가 `silicon` + `e…` = `silicone`으로 막혀 EMC medium + 경계 이름(메모가 `encapsulant`를 원인으로 짚음)이었다. 이제 두 정확 일치가 맞서 low(a04b21f와 같음, K2 마지막 검증부터는 모르는 옆 낱말로 두 일치 모두 상한 medium이라 그대로 low). 글자가 딱 맞으면(`silicon_e`) 그대로 막는다. 이 수정으로 풀린 `silicon` + `e…` 이름(실리콘 다이 high)은 위 수식 토큰·모르는 옆 낱말 규칙이 막는다(K2 마지막 검증).
- 확인 필요 표시(이름 겹침·재료 토큰 다름·경계 이름·수식 토큰·모르는 옆 낱말)는 기억한 이름 일치에는 붙지 않는다(사람이 확정한 이름). 같은 family의 이름 점수가 같으면 표시 없는 일치를 고른다. 이름 겹침 메모의 상대 계열은 후보 3위 밖이어도 이름을 넣는다(모든 family 순위 `ranked`에서 찾음).
- **메모 = 최종 결과**(K2 마지막 검증): 이름 메모(`proposal.name_notes(classification, family_id, catalog, *, confidence, remember)`)는 최종 결과(적용할 계열·확신도·"이 이름 기억" 기본값 `MaterialProposal.remember_default`)에서 만든다 — 꼬리는 늘 "확신도는 {높음|보통|낮음}이고 '이 이름 기억'은 기본으로 {켭니다|끕니다}. 계열을 확인하세요"(`check_note`). 수식 토큰으로 버린 계열이 최종 계열이면 "보지 않습니다" 대신 "그 이름은 '{계열}' 계열 근거로 쓰지 않았습니다 — '{계열}' 계열은 {기억한 이름으로|남은 이름 근거({종류} {별칭})로|값·위치 근거로} 정했습니다"(사람·에이전트가 고른 계열이면 "분류 결과가 아니라 고른 계열입니다"). 예전 결함: 층 이름 `chip`을 실리콘 다이로 기억해 두고 재료 키 `die_epoxy` → 실리콘 다이 high·기억 켬인데 메모는 "실리콘 다이로 보지 않습니다 … 기억 기본 끔", `die_epoxy` + 실리콘 값 → 실리콘 다이 medium인데 "실리콘 다이로 보지 않습니다". 기억한 이름은 신뢰하지 않는 입력이라 메모에 넣지 않는다.
- **`not_aliases`**(§3.2, K2 재검증으로 넓힘): 이름 토큰 경계에서 시작해 토큰을 `_` 없이 이어 붙인 글자가 not_alias(`_`를 뺀 글자)로 시작하면 그 글자가 걸친 토큰까지를 막는다(`catalog.excluded_spans`) — 접미(복수형·붙여 쓴 낱말)·붙여 쓰기·나눠 쓰기 변형도 막는다. 붙여 쓴 길이 < 4자인 not_alias(`si_c`)는 접미 없이 토큰 끝에서 끝날 때만. 막힌 구간 안 일치는 그 family 점수가 되지 않는다: `silicone`·`silicones`·`SiliconeGel`·`Silicone1`·`siliconrubber`·`silicondioxide`·`si_o_2`·`SiO2`·`Si3N4`·`SiC` → Si 다이 아님, `si_die`·`silicon_die`·`silicon` 단독·`silicon_2`는 그대로 Si 다이 high, `si3n4_die`의 `die`는 그대로 Si 다이(K2 최종 검증부터 재료 토큰 다름 → medium). 표의 "제안" 표시는 K2 최종 검증부터 재료 제안 창과 같은 `classify` 결과다(§6.7). 기본 카탈로그 별칭: 단독 `compound`는 없다(여러 토큰 `molding_compound`·`mold_compound`·`epoxy_molding_compound`만), 다이 접착에 짧은 별칭 `da`(짧은 정확 → 상한 medium).
- **기본 카탈로그 별칭 정리**(K2 최종 검증, 공개 PKG 용어만, 새 계열 없음): 다이 접착 += `die_bond`·`die_bonding`·`chip_attach`. 구리 += `die_pad`·`die_paddle`·`die_flag`(리드프레임 다이 자리 — 리드프레임 계열이 없어 구리 계열, Si 다이 아님). 기판 += `copper_clad_laminate`·`ccl`(동박 적층판 = 기판 코어, 안쪽 `copper`는 가장 긴 정확 일치로 빠짐 → 구리 high 아님). Si 다이 not_aliases += `sic`(`si_c`와 같은 글자, 명시)·`chip_capacitor`·`chip_resistor`·`mlcc`(칩 부품 → low). EMC += `molded_underfill`·`muf`, 언더필 not_aliases = [`molded_underfill`, `muf`] → EMC medium(경계 이름), 언더필 high 아님. **MUF를 EMC로 둔 근거**: 몰드 언더필은 봉지(오버몰드)와 다이 아래 채움을 한 번의 트랜스퍼 몰딩으로 하는 에폭시 몰딩 컴파운드(미세 실리카 충전 EMC)라 재료가 몰드 수지 계열이고, 모세관 언더필(CUF, 액상 디스펜스·모세관 흐름)과 재료·공정이 다르다. 다만 언더필 역할 이름이라 계열 확인을 받도록 medium.
- family 이름 점수 = 모든 이름·별칭 중 최댓값(정확 > 유사 순서로 종류도 기록).

### 6.4 값·위치 근거
- 값 v_f: family `signature.params` 중 기준값이 있는 것마다 range 안 +1, range 밖·limit 안 0, limit 밖 −1(비 항목은 §5.2-3대로) → 합 ÷ 비교한 개수(없으면 0). 범위 [−1, 1].
- 위치 r_f: `domain/knowledge/stack.py:stack_roles(pkg)`(K1). 층 PKG: 층 0 → `bottom`, 맨 위 층 → `top_cover`, 그 밖 두께 < 0.1·H → `interlayer_thin`, 아니면 `interlayer_thick`(H = `package_height`). 블록 PKG: PKG 중심(x = L/2, y = W/2)을 덮는 블록들의 층을 아래부터 쌓은 **중심 단면**에 같은 규칙, 단면에 없는 재료는 위치 모름. 가져온 PKG: 모름. 재료의 위치 = 층 위치들의 집합. family `stack_role`에 하나라도 있으면 +0.5, 위치를 알고 하나도 없으면 −0.5, 모르거나 family가 정하지 않으면 0.
- 근거 e_f = v_f + r_f ∈ [−1.5, 1.5].

### 6.5 점수 → 확신도
- score_f = name_f + e_f. 1위 f(같으면 family ID 사전순), margin = score_f − 2위 점수(2위 없으면 score_f).
- **high**: (기억한 이름 또는 정확(|a| ≥ 3)) ∧ e_f ≥ 0 ∧ margin ≥ 0.5 ∧ e_g ≥ 1이면서 e_g > e_f인 다른 g가 없음 ∧ f의 이름 일치에 확인 필요 표시(§6.3 이름 겹침·재료 토큰 다름·경계 이름·수식 토큰·모르는 옆 낱말)가 없음(K2 최종 검증, 수식 토큰은 잔여 수정, 모르는 옆 낱말은 마지막 검증).
- **medium**: high 아님 ∧ margin ≥ 0.5 ∧ ((name_f > 0 ∧ e_f ≥ 0) ∨ (name_f = 0 ∧ e_f ≥ 1)).
- **low**: 나머지. 후보는 점수 > 0인 상위 3개.
- 초안 예(합성 카탈로그로 시험 고정): `L1_EMC_A1` high, `mold_cap` high, `SUB_core` high, `DA1` medium(짧은 별칭), `MAT_7`(이름 없음·값·위치 맞음) medium, `X1`(값 없음) low.

### 6.6 제안 구조 (`domain/knowledge/proposal.py`, GUI·에이전트 공용)
- `FamilyCandidate(family_id, score, name_kind "remembered"|"exact"|"short"|"similar"|"prefix"|"", alias, evidence, values_in, values_out, role_match)`.
- `ProposedValue(param, value, origin "history"|"user"|"team"|"builtin"|"agent", n_history: int = 0)`, `ProposedBound(param, lower, upper, origin "catalog"|"history"|"auto")`("auto" = 제안 값 기준 자동 규칙, K2 검증 수정).
- `MaterialProposal(material, current_family, candidates, family_id, confidence "high"|"medium"|"low"|"assigned", source "rules"|"agent", values, bounds, mode_hint, hardening, clears: tuple[str, ...], notes, raw_card: bool, note: str = "")`.
- 값: 그 family의 권장 모델(`models[0]`)과 경화 형식의 파라미터만, 이력 중앙값(K4, n ≥ 3) → 병합 카탈로그 `typical`(층 우선순위대로). `ratio_to` 항목은 대상 값 × 비. 범위: 같은 우선순위의 `range`(로그 키면 그대로, 모델 하드 범위로 자름). **절대 한계는 쓰지 않는다**(카탈로그 기본이 이미 적용됨).
- 유효 한계(K2 검증 수정, K2 재검증으로 바꿈): 제안 값은 **모델 하드 범위 ∩ 쪽별 병합 절대 한계** 안으로 맞춘다. 쪽별 병합 = `search_bounds.merge_limit`(쪽마다 사용자 절대 한계(PKG 표의 저장 전 상태 포함)가 있으면 그것이 이기고, 없으면 그 family 카탈로그 한계; 비 항목은 카탈로그 비 한계 × 대상 값) — 표·`key_bounds`·컴파일러의 hard 한계와 같다. 맞췄으면 `notes`에 "{p}: 제안 값 x이 {사용자 절대 한계|카탈로그 한계|모델 한계} 밖이라 한계 끝 y로 맞췄습니다 — 한계에 붙음으로 판정될 수 있습니다". 범위는 같은 유효 한계로 자른다.
- 뒤집힌 유효 한계(K2 재검증): 쪽별 병합 유효 한계가 뒤집히면(하한 ≥ 상한 — 사용자 한계와 카탈로그 한계 충돌, 예 사용자 상한만 주었는데 카탈로그 하한보다 낮음 → [카탈로그 하한 ~ 사용자 상한], 사용자 한계 자체가 뒤집힘, 모델 범위와 겹치지 않음) 그 파라미터는 **값·범위를 제안하지 않는다**(지금 값 유지, 적용 계획에도 없음). `MaterialProposal.held`에 넣고 `notes`에 "{p}: 유효 한계(쪽마다 사용자 한계 우선) [lo ~ hi]가 뒤집혔습니다 — 값·탐색 범위를 제안하지 않고 지금 값을 둡니다. {원인}". 사용자 한쪽 한계와 카탈로그 반대쪽 한계가 뒤집힌 경우의 원인은 표·저장·컴파일 오류와 같은 K1 문구(`search_bounds.limit_conflict`, 카탈로그 한계 출처 id 포함: "사용자 상한 {값}이 카탈로그 하한 {값}({출처 id})보다 낮음 → 반대쪽 한계도 직접 넣거나, …")이고, 사용자 한계 자체가 뒤집힘·모델 범위와 겹치지 않음은 "{p}: 사용자 절대 한계 [..]가 뒤집혀 유효 한계 … 지금 값을 둡니다. PKG 표에서 절대 한계를 고치세요"(… 겹치지 않아 …). 창 상세에는 그 파라미터 행이 "(제안 안 함)"·"한계 충돌"로, 바꿀 값 수 칸에 "한계 충돌 n"이 보인다(표 쪽 문구는 K1). 예전엔 사용자 한계만으로 값을 맞추고 자동 규칙 범위(×0.5~×2)가 사용자 한계를 벗어났다.
- 범위 끝 규칙(K2 검증 수정): 범위가 한 점·자른 뒤 비었음·제안 값이 범위 밖·**제안 값이 범위 끝 1% 안**(정규화 좌표 — 사용자 지정 범위의 탐색 눈금(상한 ≥ 10 × 하한이면 로그)과 로그 키(비율 규칙)의 로그 눈금 중 하나라도, `AT_LIMIT_FRACTION`)이면 그 범위 대신 제안 값 기준 기존 자동 규칙(×0.5~×2 로그·±0.3 분율, `search_bounds.key_bounds`(사용자 한계 + 카탈로그 기본 한계))을 출처 "auto"로 내고 이유를 `notes`에 적는다. 적용하면 그 키의 사용자 지정 범위를 지우고 자동으로 둔다(`ApplyPlan.autos`) — 창에 보인 범위 = 표·컴파일러가 쓰는 범위. 예: 기본 카탈로그 Si 다이 E는 typical = range 상한 → 자동 규칙 범위(×0.5~×2를 카탈로그 한계로 자름).
- 층 `material_model`은 바꾸지 않는다. 층 모드가 명시되어 권장과 다르면 그 모드에 유효한 파라미터만 채우고 `notes`에 "층 모델 {mode} — 카탈로그 권장 {mode}". 다른 경화 형식의 기준값은 `clears`에 넣어 지운다(`HARDENING_PARAMS`).
- 원본 카드 재료: 분류만(값·범위 없음, stage18 규칙). 값 카드 연결 재료: 값 적용 시 `edited = True`가 된다는 `notes`.

### 6.7 재료 제안 창 (`ui/pages/material_propose.py:MaterialProposeDialog`)
- 여는 곳: PKG 재료 표의 **[재료 추천]**(이 PR의 유일한 새 버튼). 지금 PKG의 재료 키마다 한 행.
- 표의 분류 칸 "제안: {계열} — 확인 필요"(표시만, 저장 안 함)는 이 창과 같은 입력·같은 분류(`MaterialAdvisor.suggestions` — 확신도 high·medium 1위)를 쓴다(K2 최종 검증). 행을 채울 때와 표를 고칠 때 다시 만든다. 층 표의 이름·두께·순서·블록 편집(`PackageEditor.edited`)도 다시 만든다(0 ms 단발로 모음, K2 최종 검증 잔여). 분류를 정했다가 "미분류"로 풀면 표도 제안을 보인다(창과 같음).
- 칸: ☐ | 재료 키 | 층 이름 | 추천 분류(콤보) | 확신도 | 근거(예 "별칭 emc · 값 2/2 · 위치 맞음") | 바꿀 값 수 | 이 이름 기억.
- 기본 체크: high·medium 체크, low는 체크 해제 + 분류 칸 빈 값(사용자가 family를 직접 골라야 체크 가능), 이미 분류된 재료는 확신도 "지정됨"·체크 해제(값 덮어쓰기라서).
- 선택 행 아래 상세: 파라미터 | 지금 값 | 제안 값 | 출처(이력 n건·사용자·팀·기본) | 지금 탐색 범위(출처) | 제안 탐색 범위(출처). 지금 범위가 사용자 지정이고 제안이 그것을 바꾸면 "적용하면 지금 사용자 지정 탐색 범위를 바꿉니다: …" 메모(K2 검증 수정).
- "이 이름 기억": 사람이 확정한 행에서만 켜고 끌 수 있다 — 적용할 수 있는 규칙 행(low는 사람이 family를 고르기 전엔 끈 채 비활성). 기본값(K2 재검증): **high이면서 적용할 family가 매칭 1위이고 이름 근거가 정확 별칭(또는 기억한 이름) 일치일 때만 켬**(`MaterialProposal.remember_default`); 접두·유사·짧은 별칭·이름 없음(값·위치만)·low에서 고름·1위가 아닌 family를 고름·지정됨은 기본 끔(잘못 맞춘 이름을 기억하면 다음부터 2.5점으로 굳는다). 사람이 칸을 건드리지 않았으면 계열을 바꿀 때 새 기본값을 따르고, 건드렸으면 그대로 둔다. 켜진 행은 **재료 키**(정규화)만 별칭으로 기억한다(층 이름·`.k` 이름은 절대 아님). 에이전트 제안 행(K5)에는 칸이 없다. **가져온 PKG의 재료 키**는 기본값이 `.k` 재료 제목·부품 이름이라(§0a-6) 끈 채 잠근다("기억 안 함", `MaterialProposal.imported` → `rememberable` 거짓, 적용 계획에도 안 들어감). 같은 재료를 다시 적용하면 기억 여부는 마지막 적용을 따른다(끄면 이전 적용의 기억도 지움).
- [적용](대화창 기본 단추): 체크한 행을 표의 편집 상태에 넣는다(기준값·범위 + `bound_origins`·분류 `by: "user"`, 지움 목록). 저장은 기존 [PKG 저장]이고, 그때 `model_page._apply_package`가 기억할 별칭을 `KnowledgeService.remember_aliases`로 쓴다(저장 안 하면 기억도 안 함).
- `application/material_advisor.py:MaterialAdvisor(knowledge: KnowledgeService, projects: ProjectService)`: `propose(package_id, *, pending_values=None, pending_families=None) -> tuple[MaterialProposal, ...]`, `apply_plan(proposals) -> ApplyPlan(values, clears, bounds, origins, families)`(서비스 호출은 저장 경로가 함).
- 별칭 파일 쓰기(K2 검증 수정): 사용자 별칭 파일을 읽지 못했으면(yaml·형식 오류, 항목 하나라도 틀림, 사용자 층 읽기 실패, 파일 자리가 폴더 등) `remember_aliases`는 **쓰지 않고** INVALID_STATE(파일은 그대로 — 전체 교체라 덮으면 맞는 항목까지 잃는다). [PKG 저장]은 막지 않고 경고("PKG 저장됨 — … 이름 기억(별칭 파일 쓰기) 실패: …")를 띄우며, 시험 패널 `package_saved()` 알림은 늘 한다.
- 별칭 파일 쓰기 정리(K2 재검증): 빈 파일(0바이트·공백·주석만)은 빈 별칭(쓰기 허용). 다시 쓸 때 맨 위의 모르는 키는 보존한다(**주석과 항목 안의 모르는 키는 남지 않는다**). 쓰기 직전에 파일을 다시 읽어 합치고, 바꾸기 바로 전에 파일 표시(inode·mtime·크기)가 읽은 때와 다르면 다시 읽어 합친다(최대 8번, 넘으면 CONFLICT). **잠금 파일은 없다** — 표시 확인과 `os.replace` 사이의 아주 짧은 틈에 겹친 쓰기는 한쪽을 잃을 수 있다. 쓰기가 OS 오류로 실패하면 `aliases.local.yaml.<pid>.tmp`를 지우고 사용자 층 상태 이슈("별칭 파일 쓰기 실패: …", 다음 성공 때 지움)를 남긴 뒤 INVALID_STATE.

### 6.8 K2 규칙 요약
- 매칭·제안은 순수 계산(같은 입력 → 같은 출력). 별칭 파일 쓰기는 `remember_aliases` 한 곳, 호출은 GUI 저장 경로 하나.

### 6.9 K2 구현 메모
- 매칭은 `domain/knowledge/matching.py`(`name_scores`·`value_evidence`·`role_evidence`·`rank`·`confidence_of`·`classify` → `Classification(family_id, confidence, candidates, margin, ranked)`), 제안은 `proposal.py`. `FamilyCandidate`는 순환 import를 피해 `matching.py`에 두고 `proposal.py`가 다시 내보낸다. 더한 칸: `name_score`·`values_n`·`values_unphysical`(근거 문구용), `role_match`는 `"match"|"mismatch"|""` 문자열.
- |a|는 저장된 별칭 문자열 길이(`_` 포함). 기억한 이름(사용자·팀 별칭)도 재료 키뿐 아니라 모든 입력 이름과 비교한다(이름 전체 토큰 일치일 때만 2.5). 순위 키는 (−round(score, 9), family ID).
- 값 근거에는 표에 **입력한** 기준값만 쓴다(기울임 기본값 칸은 빠짐, `MaterialTable.entered_values()`). 기준값이 없으면 v = 0.
- `MaterialProposal`에 `layer_names`(창 표시)·`chosen`(사람이 직접 고른 family) 칸을 더했다. `applicable` = family가 있고 (확신도 ≠ low 또는 `chosen`) — low는 사람이 고르기 전엔 적용 계획에 들어가지 않는다(`ApplyPlan.skipped`). 이미 분류된 재료는 그 family로 값을 만들고 확신도 "assigned".
- 입력 묶음 `MaterialInput`(이름·층 이름·값·위치·층 모드·카드), `CardRef(kind, name, mode)`, 이력 사전값 자리 `HistoryPrior`·`history_map(stats)`(K4가 채움 — 지금 `history_stats()`는 비어 카탈로그 typical만 씀).
- K2 최종 검증 수정: (1) §6.3 앞부분 관계 (i)(ii)(iii) — `matching.name_scores`가 앞부분 관계 일치를 (i) 이름이 별칭을 품음(`longer`, 안쪽 짧은 일치 지움)과 (ii) 이름이 별칭의 진부분 앞부분(`partial`)으로 나누고, (i) 거른 뒤 `_overlaps`가 (ii)를 처리한다(뒤 글자 수 `OVERLAP_TAIL_MIN = 3`, 이름 겹침 점수 `PARTIAL_SCORE = 1.44`). (2) 확인 필요 표시 — `NameHit`·`FamilyCandidate`에 `overlap`(상대 별칭)·`foreign`(그 family not_alias)·`boundary`(막은 다른 family ID) 칸, `FamilyCandidate.capped`·`cautions()`, `confidence_of`는 capped 1위를 high로 올리지 않는다, `evidence_text`는 "이름 겹침"·"재료 토큰 다름"·"경계 이름"을 붙인다. 같은 점수 같은 종류면 표시 없는 일치를 고른다(`_better_hit`). (3) 메모 — `proposal.name_notes(classification, family_id, catalog)`가 적용할 family(low면 1위 후보의 이름 겹침만)의 이유를 `notes` 맨 앞에 넣는다(지정됨 행은 없음). 창은 이 메모를 상세 아래 메모 줄에 보인다. (4) 표의 "제안: … — 확인 필요" — `MaterialAdvisor.suggestions(package_id, …)`(창과 같은 `inputs`·기억한 이름·`classify`, high·medium 1위, 분류된 재료 제외)를 `model_page._refresh_suggestions`가 행을 채운 뒤와 표 편집(`edited`) 때 `MaterialTable.set_suggestions`로 넣는다(예전엔 K1 `exact_alias` 정확 별칭 규칙이라 `DIE_ATTACHMENT`를 실리콘 다이로 보였다). K1 `catalog.exact_alias`(`KnowledgeService.alias_suggestion`)도 이제 이름만으로 `classify`를 돌린 결과(high·medium 1위)다. (5) 기본 카탈로그 별칭 정리(§6.3, 지문 바뀜). 이름 표: `test_name_matching.NAME_TABLE`(m1 검증 147개 + 최종 검증 사례·변형 57개 = 204개, a04b21f 대비 family가 바뀐 이름은 `INTENDED_CHANGES`뿐). 남는 점: `chip_cap`·`chip_res`처럼 칩 부품을 줄여 쓴 이름은 not_aliases 앞부분이 아니라 그대로 Si 다이 high, `epoxy` 단독은 `epoxy_molding_compound` 앞부분이라 EMC medium(a04b21f와 같음).
- `MaterialAdvisor.propose`에 `package`·`materials`·`cards` 키워드를 더했다(저장 안 된 PKG 편집기·재료 표 상태로 제안). 창의 콤보에서 family를 바꾸면 `proposal_for(package_id, material, family_id, …)`로 그 family 제안을 다시 만든다(모르는 PKG·재료·family는 NOT_FOUND). 가져온 PKG·적층에 없는 재료는 위치 모름.
- `ApplyPlan`에 `remember`(별칭으로 기억할 (재료 키, family) — `source == "rules"`이고 "이 이름 기억"이 켜진 적용 행만)·`skipped`를 더했다. `families` = 재료 → (family ID, by), by는 규칙 행 `"user"`·에이전트 행 `"agent"`. 표는 family ID만 들고 저장은 기존 `_save_families`(by 기본 `"user"`)라 `"agent"` 기록은 K5가 잇는다.
- 범위는 카탈로그 range를 모델 하드 범위와 **유효 한계**(§6.6)로 자른다. 고정(fixed) 역할 파라미터는 범위를 내지 않는다. 한 점 range·자른 뒤 하한 ≥ 상한·제안 값이 범위 밖·범위 끝 1% 안은 검증 수정 뒤 자동 규칙 범위(§6.6 범위 끝 규칙). 표시 단위 변환은 창이 `material_table.COLUMNS`로 한다.
- 빌트인 카탈로그 family에는 `models`가 없다: 권장 모델이 없으면 층 모드 그대로, `auto` 층은 기본 파라미터(ρ·ν·정적·동적 E) + 이미 기준값이 있는 파라미터만 채우고 `clears`는 없다. 명시 `elastic` 층에도 `clears`가 없다. 경화 `none`·소성 층은 경화 파라미터를 건드리지 않는다.
- PKG 표: [재료 추천]은 지식 카탈로그가 있을 때만 보이고(`set_knowledge`), 열 고르기 칸 왼쪽에 둔다. 적용은 표의 편집 상태(값·지움·`_manual` 범위·대기 `bound_origins`·분류)로만 들어가고, [PKG 저장]의 `_apply_package`가 `set_search_bounds(…, origins=pending_origins())`·`_save_families` 뒤 `KnowledgeService.remember_aliases(remember_pairs())`를 부른다(저장 때 분류가 그 family 그대로인 재료만). 범위를 손으로 고치면 그 칸의 대기 출처는 빠진다(사용자 범위).
- 표의 사용자 편집 표시("user")는 이제 다시 읽어도 `mark_saved`까지 남는다(전엔 한 번 다시 읽으면 기본값 칸으로 돌아갈 수 있었음). 별칭 파일 쓰기 실패는 PKG 저장을 막지 않고 경고만 띄운다. 콤보 후보 점수는 툴팁에 둔다.
- 검증 수정 D1(저장 전 절대 한계): `MaterialTable.user_limits()`(저장본 + 저장 전 편집, 카탈로그 회색 칸 제외)를 `model_page._propose_context`가 `MaterialAdvisor.propose/proposal_for(limits=…)`로 넘긴다. `limits`가 오면 저장된 `m.limits()` 대신 그것(지운 한계도 반영). 표에 상한 28000만 입력하고 [재료 추천] → 적용 → [PKG 저장]이 통과한다(전엔 "탐색 범위 [11000, 30000]가 절대 한계를 벗어남").
- 검증 수정 D2(제안 값이 한계 밖): 제안 값을 유효 한계(사용자 ∩ 카탈로그 ∩ 모델, §6.6) 안으로 맞추고 맞춘 쪽 한계 이름·값을 메모한다(전엔 "범위가 한 점" — 틀린 이유). 비 항목은 맞춘 대상 값으로 계산. 범위가 그 값을 품지 못하면 자동 규칙(§6.6 범위 끝 규칙).
- 검증 수정 D3(K1 코드): `KnowledgeService._load`가 사용자 별칭 파일 오류(또는 사용자 층 읽기 실패 — 층 `stamp == "error"`)를 `_user_alias_error`로 기억하고, `remember_aliases`는 쓸 항목이 있으면 INVALID_STATE로 거부한다(파일 바이트 그대로). 쓸 것이 없으면(모르는 family 등) 조용히 끝. 맞는 항목 + 틀린 항목 파일로 시험. 쓰지 못한 쌍은 표가 저장 뒤에도 들고 있어(`MaterialTable.keep_remember`) 파일을 고친 뒤 [PKG 저장]을 다시 누르면 쓴다(버림·다시 적용 전까지).
- 검증 수정 D4: `MaterialInput`·`MaterialProposal`에 `imported`(가져온 PKG 재료 키) — `MaterialAdvisor.inputs`가 PKG `kind == "imported"`·`imported` 있음, 또는 화면이 가져온 모델을 보는 중(`imported=True`, 저장 전 가져오기)이면 켠다. `rememberable` = 규칙 행 ∧ 적용 가능 ∧ ¬imported, `apply_plan`은 `rememberable`만 `remember`에 넣는다. 창의 "이 이름 기억"은 끈 채 잠금. 키를 사람이 직접 지었는지 `.k` 이름에서 왔는지 구분할 수 없어(재료 제목은 저장되지 않음) 가져온 PKG 키는 모두 기억하지 않는다.
- 검증 수정 D5: §6.3 가장 긴 정확 일치(`matching.name_spans`·일치 구간), 카탈로그 스키마 `not_aliases`(K1 `catalog.py`: `Family.not_aliases` OMIT_DEFAULT, 검사, `excluded_spans`, `exact_alias`도 지킴), 기본 카탈로그 별칭 수정(`compound` 삭제·`molding_compound`·`mold_compound`·`epoxy_molding_compound`·`da` 추가, Si 다이 `not_aliases: [silicone, si_3_n_4, sio_2, silicon_nitride, silicon_dioxide, silicon_carbide]`). 기본 카탈로그 지문이 바뀐다(분류된 실행의 계획 근거는 계획에 얼린 값이라 영향 없음). K1 시험 `test_exact_alias_suggestion`의 `da1` → None 단정은 `da` 별칭에 맞게 고쳤다.
- 검증 수정(범위 끝 초기값): §6.6 범위 끝 규칙 — 출처 "auto" 범위는 `ApplyPlan.autos`로 표의 사용자 지정 범위를 지운다(표 `_manual` 빼고 `_user_bounds[key] = None`). 창 범위 칸은 "(자동 규칙)", 메모에 이유. 기본 카탈로그 모든 family 제안이 저장 검사(`key_bounds` + `check_bounds`)를 통과하는지 시험한다. 원래의 "한 점이면 범위 없음"도 이제 자동 규칙 범위를 낸다(남아 있던 사용자 지정 범위가 새 초기값을 품지 못해 저장이 막히던 경우를 막음).
- 검증 수정 D6: `save_package`가 별칭 쓰기 실패여도 시험 패널 `package_saved()`를 늘 부르고, 경고 문구 뒤에 실패 이유를 붙인다.
- 검증 수정 D7: `MaterialTable.apply_plan`이 계획의 `families`에 든 재료마다 기억 여부를 이번 계획대로 덮는다(끄면 `_remember`에서 뺌). 적용하지 않은 재료는 그대로.
- 검증 수정 D8: 창 상세에 "지금 탐색 범위" 칸(창을 여는 쪽이 `MaterialTable.key_bounds()`를 `current_bounds`로 넘김, 출처 자동·사용자 지정·모델 범위·절대 한계)과 사용자 지정 범위를 바꾼다는 메모. 적용 메시지의 칸 수에 자동 규칙 범위도 센다.
- 재검증 수정 1(이름 변형): `matching.prefix_related`·`name_scores`가 앞부분 관계 일치(접두, 유사로 기록돼도)를 모아 그 구간 안쪽(더 짧은 구간)의 더 짧은 별칭 일치를 버린 뒤, 남은 정확 일치로 가장 긴 정확 일치 규칙을 적용한다. 앞부분 관계 일치의 구간은 별칭이 묶음 앞부분이면 별칭 글자가 걸친 토큰까지(`_hit_end` 접두 규칙). `catalog.excluded_spans`는 토큰을 이어 붙인 글자로 not_alias 접두를 찾는다(`NOT_ALIAS_PREFIX_MIN = 4`, 3자 이하는 토큰 끝 정확히). `parse_layer`는 not_alias가 같은 family 별칭을 통째로 막으면 거부하고, not_aliases 이슈 문구는 `_show`(repr 불가 큰 정수·긴 문자열도 예외 없이). 기본 카탈로그 Si 다이 `not_aliases`에 `si_c`·`silicon_oxide`·`silicon_rubber`를 더했다(지문 바뀜). "이 이름 기억" 기본값은 `MaterialProposal.remember_default`(창은 사람이 건드린 행 `_remember_touched`만 지킨다). 이름 변형 표(대소문자·공백·하이픈·전각·숫자 접미·복수형)는 `test_name_matching.VARIANTS`. 남는 점: `SiC_die`·`silicone_die`처럼 not_alias 밖에 따로 있는 `die` 토큰은 그대로 Si 다이(§6.3 `si3n4_die`와 같은 규칙 — K2 최종 검증에서 "재료 토큰 다름" medium으로 고침), `DieAttachFilm`처럼 낱말을 붙여 쓴 양의 별칭은 일치하지 않아 low(안전 쪽).
- 재검증 수정 2(뒤집힌 한계): `proposal._effective`가 `search_bounds.merge_limit`(쪽별, 사용자 쪽이 이김)로 유효 한계를 만들고(예전엔 교집합 → 비면 사용자 한계만), 뒤집히면 None → `MaterialProposal.held`·`notes`, 값·범위·계획 없음. 비 항목 대상이 held면 비 항목은 지금 대상 값 기준. `proposal_values`는 6개 튜플 그대로(내부 `_proposal_values`가 held까지).
- K1 재검증 2차(메모3) 위로 옮김: held 메모의 원인은 사용자 한쪽·카탈로그 반대쪽이 뒤집힌 경우 K1 공용 `search_bounds.limit_conflict`(표·저장·컴파일 오류와 같은 문구, 출처 id = `limit_src` 없으면 `src`)를 부른다. 유효 한계 규칙은 둘 다 `merge_limit`(쪽별, 사용자 쪽이 이김)이고, 뒤집히면 표·컴파일러는 오류 + 자동 범위를 사용자 한계만으로 자르고, 제안은 보류(held)한다.
- 재검증 수정 3(별칭 파일): 포트 `KnowledgeSource.read_aliases() -> (내용, 오류, 파일 표시)`·`write_aliases(entries, extra=None, expect=None) -> bool`(표시가 다르면 쓰지 않고 False). `FileKnowledgeSource`는 별칭 파일 자리가 파일이 아니면 층 별칭 오류, 쓰기 실패 때 임시 파일을 지운다. `KnowledgeService._alias_write_error`가 `layers_status()` 사용자 층 이슈로 보인다.
- 검증 수정 D9: "이 이름 기억"은 `rememberable` 행에서만 켜고 끌 수 있다. 고르기 전 low 행은 끈 채 비활성("기억", 툴팁 "계열을 고르면 …"), 가져온 PKG 재료 키는 끈 채 잠금("기억 안 함"), 에이전트 행은 칸 없음. low에서 family를 고르면 켤 수 있게 되지만 기본 끔(재검증 1(c) — 기본 켬은 high·정확 일치만), 사람이 칸을 건드렸으면 다른 family로 바꿔도 그 켬·끔을 지킨다. 창 시험 도우미 `can_remember()` 추가(`has_remember()` = 체크 상자가 보임).
- K2 최종 검증 잔여 수정: (1) 수식 토큰(§6.3) — `catalog.ModifierRule(heads, tokens, reads_as, layer)`·`Family.modifiers`(OMIT_DEFAULT)·`FamilyOverride.modifiers_add`, `_parse_modifiers` 검사(§3.2 표), `_apply_override`가 heads ⊆ 별칭·tokens ∉ 별칭을, `validate_merged`가 `reads_as` family를 본다. `matching._apply_modifiers`(가장 긴 정확 일치 뒤 남은 일치에 적용), `name_detail(names, catalog, remembered) -> (hits, modified)`(`name_scores`는 hits만), `ModifierHit(family_id, head, token, reads_as, layer)`·`Classification.modified`, 이름 종류 `modifier`("수식 읽기"), 확인 필요 `modifier`("수식 토큰", `CAUTIONS`), `FamilyCandidate.modifier`. 기본 카탈로그 Si 다이 `modifiers` 3규칙(지문 바뀜). `exact_alias`·표 제안도 같은 `classify`라 그대로 따른다. (2) not_alias 붙여 쓰기 경계(`excluded_spans`, §6.3). (3) 경계 이름 메모 = 원인 not_alias(`NameHit`·`FamilyCandidate.boundary_term`) + 출처 층. (4) 이름 겹침 메모 상대 = `ranked`에서(`proposal._overlap_partner`). (5) 화면 — `model_page`가 `package_editor.edited`를 0 ms 단발 타이머(`_sugg_timer`)로 `_refresh_suggestions`에 잇고, `MaterialTable._family_cell`은 미분류(푼 재료 포함)면 제안을 보인다. 이름 표: `NAME_TABLE` 253개(잔여 사례·변형 49개 + `die adhesive` → 다이 접착 medium), a04b21f 대비 family가 바뀐 이름은 `INTENDED_CHANGES`뿐. 기존 정답 지킴: `test_modifier_rule_keeps_existing_answers`. 남는 점: 여기 없는 수식(예 `chip_led`·`led_chip`)은 그대로 실리콘 다이 high — 팀 층 `modifiers_add`로 늘린다. 규칙이 걸린 이름의 다른 계열 일치도 상한 medium이라 `emc_chip_cap`은 예전 low → EMC medium, `si_adhesive` 예전 다이 접착 high → medium(안전 쪽).
- K2 마지막 검증 수정: (1) 옆 낱말 규칙(§6.3 모르는 옆 낱말) — `catalog.ModifierRule.known`(OMIT_DEFAULT, `tokens`는 빈 튜플), `_parse_modifiers`가 `known`(비지 않은 정규화 토큰, 이 family 별칭 허용)·`tokens`/`reads_as`와 함께 주면 오류. `matching._neighbor_rules`(family → 머리 → known 합집합·첫 층)·`_apply_neighbors`(수식 토큰 뒤 남은 일치, `_beside` = 숫자 건너뛴 앞·뒤 토큰), 확인 필요 `neighbor`("모르는 옆 낱말", `CAUTIONS`)·`NameHit`·`FamilyCandidate.neighbor`(값 = 머리 별칭), `NeighborHit(family_id, head, layer)`·`Classification.neighbors`, `name_detail`이 `(hits, modified, neighbors)`. 다른 이름에서 깨끗하게 맞은 같은 family 일치도 표시(수식 토큰과 같은 규칙). (2) 수식 토큰 — 복수형 `es`·`ies`(`_plural`), 읽기 없는 규칙도 수식 토큰 자리 안의 다른 family 유사·접두 일치를 버림, 기본 Si 다이 규칙에 encap 계열·`elastomeric`·`emulsion`·`enamel`·`tape`·한글 수식(에폭시·본딩·접착·페이스트·필름 = 다이 접착 읽기, 겔·젤·패드·테이프)과 넷째 옆 낱말 규칙(지문 바뀜). (3) `tokens`·`known`의 빈 문자열 `''`은 층 거부(`catalog._single_token`). (4) 메모 = 최종 결과(§6.3) — `proposal.propose_for`가 값 메모까지 만든 뒤 `name_notes(…, confidence=, remember=remember_default)`로 이름 메모를 맨 앞에 붙인다, `check_note(confidence, remember)`. 이름 표 `NAME_TABLE` 304개(마지막 검증 51개: silicon + e… 결함 이름과 변형, 위치·번호·순서 낱말 유지, 복수형·tape·한글 수식), a04b21f 대비 family가 바뀐 이름은 `INTENDED_CHANGES`뿐. 검증 스크립트(이름 표 425개·퍼즈 22,230개)로 a04b21f·a473346·이 판을 비교해 이 수정이 새로 만든 high 0, 예전 정답(si_die·silicon_die·silicon·die·die1·top_die·main_die·chip·die_attach 류·die_pad·emc·mold·underfill·solder·cu) 그대로. 퍼즈에서 a473346 대비 바뀐 이름(582개)은 모두 `si`·`silicon` 토큰이 있는 이름(high → medium, `silicon_epoxy*`·`epoxy_si` 등 EMC medium → low). 남는 점: 철자가 맞는 `silicone_encapsulant`는 EMC high(별칭 `encapsulant`, a04b21f부터 그대로 — silicone 봉지재는 EMC가 아니지만 이번 범위 밖), `silicon_emcs`처럼 수식 토큰이 아닌 모르는 낱말은 실리콘 다이 medium(기본 체크됨, 기억 끔). 층 이름을 기억한 이름으로 high가 된 행(`die_epoxy` + 기억한 `chip`)은 기억 기본 켬이라 재료 키 `die_epoxy`가 실리콘 다이로 기억될 수 있다(메모가 그렇게 밝힌다).

## 7. 변수 선택 계산 (K3)

### 7.1 특징과 잡음
- 특징 k = Stage 케이스 c의 목적함수 지표 m(`MetricResult.simulated`) — ID `"<case>:<metric>"`. DOE 표본 중 하나라도 유한하지 않은 특징은 뺀다. 표본 사이 `failure_match`가 바뀌면 `failure_*` 지표를 빼고 `EVENT_FEATURES_EXCLUDED`.
- 변환: 모든 값 > 0이면 z = ln y, 아니면 z = y.
- 잡음 σ_k: 케이스 반복 곡선 ≥ `MIN_REPLICATES`(3)이면 `curves.metric_summary`·`impact_features`·`feature_value`로 반복마다 지표를 구해 `cov_percent` → CoV, 아니면 **5%**(`DEFAULT_NOISE`). 하한 1%. ln 특징이면 σ_k = CoV, 아니면 σ_k = CoV·|관측 평균|.

### 7.2 DOE 회귀 (basis `doe`)
- 표본 = `run_view.doe_sample(stage, state)`(A1 식별성과 같은 표본). n ≥ max(`ident_min` 8, `ident_per_key` 3 × p)(`DigestThresholds` 그대로) 아니면 `INSUFFICIENT_SAMPLES` → prior/rule로 내려감.
- φ_j = ln θ_j(로그 키) 또는 θ_j. 상자 중심 c_j, 반폭 w_j(φ 공간). u_j = (φ_j − c_j)/w_j ∈ [−1, 1].
- 특징마다 최소제곱 z_k ≈ a_k + Σ_j b_kj u_j(numpy `lstsq`). **S_kj = b_kj / σ_k**(반폭만큼 움직일 때 잡음 몇 배).
- 비선형: 특징 k의 R² < 0.5이고 잔차 표준편차 ÷ σ_k ≥ 2 → `NONLINEAR_FEATURE_EST`, 이 Stage는 "둔감해서 고정" 추천을 하지 않는다.

### 7.3 사전 근거 (basis `prior`, DOE 없을 때 — 굽힘 시험만)
- 중심 단면(K1 `stack.center_stack`, §6.4와 같은 단면)의 층 i: 폭 b_i(블록 폭 또는 PKG 폭), 두께 h_i, 중심 높이 z_i, E_i = 기준값 `static_e`(없으면 카탈로그 `typical`, 둘 다 없으면 그 PKG는 사전 근거 없음).
- z_n = Σ E_i b_i h_i z_i / Σ E_i b_i h_i, D = Σ E_i b_i [h_i³/12 + h_i (z_i − z_n)²], **s_i = E_i b_i I_i^(n) / D**(Σ s_i = 1), 재료별로 합침. 블록 PKG면 `BLOCK_PKG_APPROX`, 가져온 PKG면 사전 근거 없음.
- 특징 = PKG마다 굽힘 강성(∝ D). S_kj = s_{k,j}·w_j/σ_k, w_j = 카탈로그 `range`의 ln 반폭(없으면 ln 2 = 자동 범위 반폭). `static_e` 키에만. 충격 시험은 사전 근거 없음(rule만).
- **규칙**(basis `rule`): 카탈로그 `fix: always` → fix(`RULE_FIX_ALWAYS`), `identifiable_by`에 그 파라미터가 있는데 이 시험이 없음 → fix(`NOT_IDENTIFIABLE_BY_TEST`).
- **DOE + 사전 섞임**(실행 DOE에 없는 `static_e` 후보 키가 있을 때, `identify.combine_sensitivity`): 행을 후보 키 열 하나에 **쌓는다(블록 대각 금지)** — 행이 의존하는 키의 칸을 0으로 두면 없는 방향이 생긴다.
  - 사전 행(PKG 굽힘 강성 ln D)은 그 적층의 **모든** `static_e` 후보 키(실행 DOE 키 포함)에 대한 전 미분 s_j·w_j/σ. DOE 키 열의 w는 DOE 상자 반폭(u 한 단위의 ln θ 폭: 로그 키 = ln 반폭, 선형 키 = 반폭 ÷ 중심).
  - **이중 계산·행 나눔 금지**: DOE가 그 PKG 케이스의 강성 특징(`<case>:stiffness`)을 가졌으면(DOE가 어느 키를 움직였든) 그 PKG 사전 행을 더하지 않는다 — 같은 관측을 두 행으로 나누면 교차항이 빠져 r_eff가 는다. 사전 행은 DOE가 재지 않은 PKG·시험 조합에만.
  - 대신 그 PKG 케이스의 DOE 행은 실행에 없는 `static_e` 열 j′를 채운다(DOE가 움직인 칸은 DOE 값): S_kj′ = h_k·s_j′·w_j′, h_k = ∂z_k/∂ln D ÷ σ_k(굽힘 특징은 `static_e`에 D로만 의존 — 사전 근거와 같은 가정, 추정). DOE가 그 적층의 `static_e` 키를 움직였으면 DOE로 보정: a_j = s_j·w_j^DOE(DOE의 `static_e` 열), h_k = Σ_j S_kj a_j / Σ_j a_j². 움직이지 않았으면 강성 행만 h_k = 1/σ_k(= 사전 도함수 s_j′·w_j′/σ_k, σ_k = 그 DOE 특징의 ln 잡음 CoV — DOE 행과 같은 σ 스케일), 다른 행은 0. 그 밖의 칸(적층에 없는 재료, 굽힘 아닌 시험)은 0.
  - 후보의 `static_e` 키가 모두 DOE에 있으면 사전 근거를 쓰지 않는다(DOE 그대로). Mock 굽힘에서 die만 탐색한 실행 + 후보 die·emc → r_eff 1, γ = ∞, emc만 fit(DOE만·사전만과 같은 판정).

### 7.4 판정 (S가 있는 키)
| 양 | 정의 | 기준 |
| --- | --- | --- |
| δ_j | ‖S_:j‖₂ | **δ_j < 0.5 → fix**(`INSENSITIVE`: 상자 전체를 움직여도 잡음 1배 미만 — 초안의 사전 규칙 s_i·Δ_i < CoV와 같음, Δ = 전폭) |
| γ_K | S̃(열 단위 정규화)의 1/√λ_min(S̃_Kᵀ S̃_K) | 쌍마다 계산, **γ > 10**인 쌍을 합집합으로 묶어 `CollinearGroup`(Brun 2001) |
| r_eff | S의 특이값 중 ≥ 1인 개수 | 정해지는 방향 수 |
| 탐욕 선택 | fix 아닌 키에서 잔차 열 노름이 가장 큰 열을 고르고 나머지를 직교화(열 피벗 QR, Golub 1965). 잔차 노름 ≥ 1이고 개수 < cap인 동안 | 고른 키 → `fit` |
| cap | max(1, min(r_eff, ⌊budget / `EVALS_PER_KEY`⌋)), budget = Stage `max_evaluations`(자동이면 r_eff만) | 넘는 키 → `either`: 예산이 cap을 정했으면(⌊budget/10⌋ < r_eff) `BUDGET`, r_eff가 정했으면(예산 자동 또는 ⌊budget/10⌋ ≥ r_eff) `RANK`("데이터가 구별하는 방향 수 초과") |
| Cramér–Rao | 고른 집합에서 CR_j = √((SᵀS)⁻¹)_jj | 최대 CR > 0.5면 그 키를 빼고 다시(1개 남을 때까지) → `either`(`POORLY_DETERMINED`) |
| 부트스트랩(doe만) | DOE 행 복원 추출 B = 200, 시드 `derive_seed(StagePlan.seed, "fit_advise")` | 고른 비율 p_j. `fit`인데 p_j < 0.8, 또는 `INSENSITIVE` fix인데 δ_j 90% 분위 ≥ 0.5 → `either`(`UNSTABLE`) + `BOOTSTRAP_UNSTABLE`. δ_j 10~90% 구간을 결과에 |
- 나머지 → `either`(같은 묶음에 고른 키가 있으면 `COLLINEAR`, 아니면 `WEAK`).
- 고정값: 기준값(`baseline`) → 이력 중앙값(K4, `history`) → 카탈로그 `typical`(`catalog`).
- **뒤로 미룸**: 2차 대리모형 Sobol(p ≥ 3이면 (p+1)(p+2)/2 표본이 3p를 넘어 첫 DOE로 부족), Stage 사이 공분산 전파, 국소 야코비안(추가 해석 필요). K6 이후 검토.

### 7.5 출력 (`domain/knowledge/identify.py`)
- `KeyAdvice(key, action "fit"|"fix"|"either", reasons: tuple[str, ...], delta, delta_ci, cr, share, fixed_value, fixed_source)`, `CollinearGroup(keys, gamma)`, `FitAdvice(stage_id, basis "doe"|"prior"|"rule", n_samples, features, r_eff, cap, budget, keys, groups, flags, notes)`.
- 플래그: `INSUFFICIENT_SAMPLES`, `BLOCK_PKG_APPROX`, `NONLINEAR_FEATURE_EST`, `EVENT_FEATURES_EXCLUDED`, `DEFAULT_NOISE`, `BOOTSTRAP_UNSTABLE`, `NO_STACK`, `SOFT_LAYER`(§3.9). 모두 추정(이름 끝 `_EST`가 아닌 것도 "추정"으로 화면에 표시).
- 함수: `bending_shares(stack, moduli) -> dict[str, float]`, `doe_sensitivity(z, u, sigma) -> SensitivityFit`, `advise(S, keys, *, budget, rules, bootstrap=None) -> FitAdvice`.

### 7.6 서비스
- `application/fit_advisor.py:FitAdvisor(knowledge: KnowledgeService, projects: ProjectService, reader: RunReader)`:
  - `advise_run(run_id, stage_id) -> FitAdvice`(그 실행 DOE).
  - `advise_plan(stage_id, test_id, case_ids, keys, budget=None) -> FitAdvice`: 같은 stage_id·test_id·케이스 집합인 가장 최근 실행의 DOE가 충분하면 doe(그 실행에 없는 키는 prior/rule), 아니면 prior/rule. `notes`에 "최근 실행 {run_id} DOE 기준" 또는 "카탈로그·적층 기준(추정)".
- `RunReader.doe_data(run_id, stage_id) -> DoeData(keys, log_keys, box, sample_basis, points, evaluations)`(공개 메서드 하나 추가, 기존 메서드 불변).
- `digest.identifiability`·`result_stage_digest`는 바꾸지 않는다(추가이지 대체 아님).

### 7.7 화면
- **[변수 추천]**(`stage_pick.py`): 기존 [시험 맞춤 제안] 자리를 대신한다(버튼 수 그대로, §13 질문 1). 누르면 후보 = 지금 `suggest_keys(test, options)`(시험 기본 키) → `advise_plan` → `fit`만 체크, `fix`·`either`는 해제, 각 행 툴팁에 이유·고정값. 위 한 줄: "추천: 변수 {n}개(정해지는 방향 {r_eff}, 예산 기준 {⌊budget/10⌋ 또는 '예산 자동'}) · 고정 {m}개 · 함께 움직임 {묶음}"(cap = min(두 값)이라 cap 값을 "예산 기준"으로 붙이지 않는다) + 근거("최근 실행 DOE"/"카탈로그·적층, 추정"). 함수는 `stage_page.py`가 `StagePickDialog`에 넘긴다.
- **모니터 한 줄**(`run_panel.py`): DOE 표본이 다 차면 `advise_run` 결과를 (실행, Stage, 표본 수)로 캐시해 "변수 판별(추정, DOE n={n}): 정해지는 방향 {r_eff} / 변수 {p} · 고정 추천 {키들} · 함께 움직임 {a~b} — 바꾸려면 4. 해석 계획". 버튼 없음.

### 7.8 K3 시험 기준(요약, 자세히 §10.3)
- 2층 같은 두께·같은 E → s = 0.5/0.5, 얇은 바깥층 손계산과 일치, Σs = 1.
- y = θ1·θ2(로그) 합성 → γ 무한대 쌍, 둔감 키 δ < 0.5 → fix, cap 공식, 같은 입력 두 번 같은 결과.

### 7.9 K3 구현 메모
- `DoeData`에 칸 셋을 더했다: `candidate_ids`, `complete`(Stage 결과가 있음 / 실행 종료 / lhs 예산 소진 / adaptive 첫 라운드 끝 또는 다음 라운드 시작), `search_box`(`box_of(state)`, 지금 탐색 상자). 표본은 A1과 같은 `doe_sample`(lhs = 전 후보, adaptive = 첫 라운드에서 초기점 제외)이고, 손실이 유한하며 모든 키 값이 유한한 후보만 센다. K1 `KnowledgeService._box`는 이제 내부 판독기(`_jobs`·`_Checkpoints`) 대신 `doe_data(...).search_box`를 쓴다(§5.11의 해당 메모를 대신함, 결과 같음 — 시험으로 `last_box`와 비교).
- 모니터 연결: `monitor_page.py`(K1)를 건드리지 않으려고 `auto_page.py`가 `RunPanel(advisor=...)`에 `FitAdvisor.monitor_advice`를 넘긴다(`RunPanel.set_advisor`도 있음). `monitor_advice(run_id, stage_id)`는 `DoeData.complete`일 때만 답하고 (실행, Stage, 표본 수)로 캐시한다. 문구 끝은 실제 탭 이름을 따라 "바꾸려면 4. 최적화 계획"(계약 초안의 "4. 해석 계획" 대신). DOE 근거가 없으면 basis별 문구: 실제 이유 + prior면 " → 카탈로그·적층 기준 정해지는 방향 {r_eff} / 변수 {p}"(`IDENT_PRIOR`), rule이면 " → 카탈로그 규칙만(정해지는 방향 판정 안 함)"(`IDENT_RULE`). 이유는 표본이 모자라면 "표본 부족(필요 N)", 표본은 충분한데 특징이 없으면 서비스 note 그대로("DOE 특징 없음(지표 값이 유한하지 않음)", `WHY_NO_FEATURES`).
- 더한 공개 이름: `FitAdvice.estimate`(늘 True, JSON `"estimate": true` — digest와 같음)·`FitAdvice.as_json`·`KeyAdvice.as_json`(유효숫자 4), `FitAdvice.key()`·`keys_with()`, `advisor_for(app)`(프로젝트·실행 판독기가 없으면 None, 지식 서비스는 선택). `advise()`는 계약 인자 외에 `others`(S 없는 키)·`fixed`·`shares`·`allow_insensitive`·표시용 칸을 키워드로 받는다. 플래그는 이름 그대로, 어휘 순서로 정렬.
- S가 없는 키(사전·DOE 근거 둘 다 없음, 규칙 고정 아님)는 `fit`(`NO_ESTIMATE`)로 두되 S 키의 fit과 같은 예산 상한 ⌊budget/10⌋을 나눠 쓰고, 넘으면 `either`(`BUDGET`). 예산이 자동이면 상한 없음.
- r_eff는 받은 S 전체(규칙 고정 열 포함)의 특이값으로 센다. 함께 움직임 묶음은 fix가 아닌 S 키 사이에서만, 노름 0 열은 뺀다. γ = ∞(λ_min ≤ 1e-12)는 JSON에서 null. Mock 굽힘(k = 48EI/L³)에서는 die·emc `static_e`가 정확히 공선이라 γ = ∞.
- CR 가지치기는 탐욕 선택을 다시 돌리지 않고, 고른 집합에서 최대 CR 키를 빼고 CR만 다시 계산한다. 부트스트랩은 σ를 고정한 채 행을 복원 추출해 S를 다시 구하고 선택 전체(δ 판정·탐욕·CR)를 다시 돌린다. δ 10~90% 구간은 DOE 키에만(사전 S 키는 null).
- DOE 키와 사전 근거 키가 섞이면 §7.3 섞임 규칙대로 행을 쌓는다(블록 대각 아님). `share`는 DOE에 없는 `static_e` 키에만(PKG 몫 최댓값), `DEFAULT_NOISE`는 사전 행을 실제로 더한 PKG의 잡음이 기본값일 때만. notes: "실행 {id} DOE 기준" / "최근 실행 {id} DOE 기준" / "실행에 없는 키 n개: 카탈로그·적층 기준(추정)" / "카탈로그·적층 기준(추정)". 출력 키 순서는 후보 순서.
- DOE 특징: 케이스 × 지표, 비유한 값이 있는 특징은 뺀다. 충격 이벤트(`failure_*`)는 케이스마다 `failure_match`가 표본 사이에서 달라지면 그 케이스의 이벤트 특징만 빼고 `EVENT_FEATURES_EXCLUDED`. 모든 값이 양수면 ln 특징. 비선형 특징이 하나라도 있으면 그 Stage 전체에서 둔감 고정을 하지 않는다.
- 잡음: 반복 CoV는 `projects.dataset_curves`를 단위 형상(`FlexureGeometry` 1)으로 읽어 구한다(`failure_stress` CoV는 형상에 무관한 비율이라 같음). 사전 근거의 σ는 PKG마다 케이스 굽힘 강성 CoV 평균(없으면 5%).
- 사전 근거: 굽힘 = `rate == "static"`이고 `x_axis == "displacement"`인 시험. PKG는 케이스의 시편에서 고른다. 블록 PKG → `BLOCK_PKG_APPROX`, 가져온 PKG 또는 E 없음 → `NO_STACK` + notes "PKG {id}: …". 특징 이름 "{pkg}:bending_stiffness".
- `advise_plan`은 최근 실행 50개(`MAX_RUNS_SCANNED`)를 훑어 stage_id·test_id·케이스 집합이 같은 가장 최근 실행 하나만 본다. 그 DOE가 모자라면 `INSUFFICIENT_SAMPLES` + notes "최근 실행 {id}: {이유}" 후 prior/rule. budget < 1 → INVALID_INPUT, validate Stage → INVALID_INPUT, 없는 Stage·실행 → NOT_FOUND.
- 고정값의 이력 중앙값은 `knowledge.history_stats`가 있으면(덕 타이핑, K4가 채움) n ≥ 3일 때 중앙값. 카탈로그 대표값은 `ratio_to` 키면 대상 기준값 × 비율.
- 화면: 창의 예산은 평가 횟수가 자동값(`suggested_evaluations`)과 같으면 None(자동), 아니면 그 값. 행 글에 "· {피팅|고정|선택} 추천(이유)"를 붙이고 fix 행은 흐린 글자색(`theme.TEXT_FAINT`), 묶음·불안정이 있으면 위 줄을 경고 색으로. 추천기가 없거나 오류면 예전처럼 시험 기본 키만 체크(버튼 문구는 [변수 추천] 그대로, 버튼 수 불변).
- 시험(§10.3 파일 그대로): `tests/unit/test_identify.py` 28개, `tests/integration/test_fit_advisor.py` 11개(Mock 실행, 합성 사용자 카탈로그 `polymer.local_syn_k3`), `tests/ui/test_stage_pick_advice.py` 6개. 블록 PKG 플래그는 서비스가 붙이므로 통합 시험에서 본다. Stage 화면은 레시피를 adaptive_lhs@3으로 올리므로 UI 시험의 DOE는 예산 24로 돌린다.
- 검증 지적 수정:
  - M1(주요): 섞임 S가 블록 대각이라(사전 행을 실행에 없는 키로만 만듦) 교차 칸이 0 → 없는 방향이 생겨 die·emc 둘 다 fit(r_eff 2). §7.3 섞임 규칙으로 바꿈: 사전 행은 모든 `static_e` 키(DOE 키 포함)의 전 미분을 갖고 DOE 행 아래에 쌓는다(0으로 채운 블록 금지). 그 케이스·PKG의 강성을 DOE가 이미 쟀으면 그 사전 행은 넣지 않고 DOE 행을 몫으로 확장한다 — 그래서 γ·CR·r_eff·선택이 섞인 경우에도 공선을 잡는다. `identify.block_diag` 삭제, `combine_sensitivity`·`PkgPrior`·`doe_half_widths`·`is_prior_key` 추가. 시험: 도메인(전 미분 행 하나 → emc만 fit·γ = ∞, 확장 행 비율, 관측 안 한 PKG 사전 행, DOE 행 + 쌓은 사전 행 공선 예제 → die~emc γ > 10·블록 대각이면 놓침) + 서비스(병렬 충격 Mock 실행, die만 DOE → emc만 fit·die COLLINEAR·γ = ∞, 사전 특징 없음, DOE만·사전만과 같은 판정).
  - L1: cap을 r_eff가 정했는데도(예산 자동) 넘는 키를 `BUDGET`으로 표시 → 이유 `RANK` 추가(§7.4 표). [변수 추천] 위 한 줄도 cap 값을 "예산 기준"으로 붙이던 것을 ⌊budget/10⌋로(§7.7).
  - L2: 모니터 한 줄이 DOE가 아닌 근거를 모두 "표본 부족(필요 N) — 정해지는 방향 판정 안 함"으로 표시(사전 근거의 묶음을 보이면서) → 실제 이유 + basis별 문구(위 모니터 메모).
  - L3: UI 시험의 버튼 검사가 없는 이름("ident")을 찾아 늘 통과 → 추천기 있는/없는 패널의 버튼 문구 목록이 같고 "변수·추천·판별" 버튼이 없음을 검사.
- 재검증 지적 수정(낮음): DOE가 PKG 강성을 쟀지만 적층 `static_e` 키는 움직이지 않은 경우(예: `emc.nu`만 DOE) 사전 도함수가 별도 행으로 붙어 같은 관측이 두 행으로 나뉨 → 교차항이 빠져 r_eff +1(`emc.static_e`·`emc.nu` 둘 다 fit). §7.3대로 그 DOE 강성 행의 움직이지 않은 `static_e` 칸에 s·w/σ_k를 넣고 사전 행은 없앰(몫 보정 경로와 한 규칙 h_k). σ_k는 `combine_sensitivity(doe_ln_sigma=…)`로 받는 DOE 특징의 ln 잡음(서비스가 반복 CoV로 넘김, 없으면 PKG σ). 시험: `emc.nu`만 DOE·c1 강성 S = 3·몫 0.33/0.67 → 한 행, r_eff 1, `emc.static_e`만 fit. DOE만·사전만 출력은 그대로.

## 8. 피팅 이력 (K4)

### 8.1 파일·형식
- `<user_settings_dir()>/knowledge/history.jsonl`, 한 줄 = (결정 1건, 재료 1개), UTF-8 ≤ 4 KiB(넘으면 쓰지 않고 경고).
- `{"v":1, "kind":"lock"|"approval", "time_utc", "event_id", "run_id", "stage_id"(lock만), "project_key", "package_hash", "test_ids":[…], "material", "family_id", "family_by":"user"|"agent", "mode", "hardening", "params":{p: 값}, "grades":{p: 등급}, "worst", "app_build"}`.
- `project_key` = sha256(`"matfit-project:" + project_id`) 앞 16자(경로·이름 없음). `event_id` = sha256(kind, run_id, stage_id, material, time_utc) 앞 16자. **검토자 이름·경로·프로젝트 이름은 쓰지 않는다**. `params` = 그 재료에서 피팅한 키(Lock 키, 승인이면 어느 Stage에서든 피팅한 키)만.

### 8.2 언제 쓰나 (`KnowledgeService.record_decision`)
- `RunService.confirm_lock` 성공 뒤, `reviewer`가 `agent:`로 시작하지 않을 때 → `kind: lock`, 그 Stage Lock 키의 재료마다.
- `ApprovalService.record`에서 `mode == "manual"`이고 `verdict == "approved"` → `kind: approval`, 승인 병합의 피팅 재료마다.
- 쓰지 않음: 자동 Lock, 에이전트 확정, 사전 승인, 보류·반려, 분류 없는 재료, current 판정에서 그 재료가 비물리, 합성 시험 데이터에 맞춘 실행(2026-12-28).
- 쓰기 실패는 경고만(결정 자체는 성공). 방식: 감사 로그와 같은 `LocalLineAppender`(`"a"` + flush + fsync, 잠금 파일 없음). 읽기는 깨진 줄·모르는 `v`를 건너뛴다.

### 8.3 사전값 집계 (`domain/knowledge/history.py:aggregate(lines) -> tuple[HistoryStat, ...]`)
- 거르기: `family_by == "user"`, 그 파라미터 등급 ∈ {ok, caution}(at_limit·unphysical 제외), `event_id` 중복 제거, (project_key, package_hash, material)마다 최신 한 줄.
- (family_id, param)마다 n ≥ **3**일 때만: 양수 파라미터는 로그 공간 중앙값·p10·p90(`np.percentile`, 선형 보간), 분율 파라미터는 선형.
- 제안 범위: 중앙값 × exp(±max(1.17·(ln p90 − ln p10), ln 1.4))(≈ 정규분포 ±3σ, 최소 ×0.71~1.4), 분율은 중앙값 ± max(1.17·(p90 − p10), 0.05). 병합 카탈로그 `limit`과 모델 하드 범위로 자른다.
- 이력은 **제안 값·제안 범위와 K3 고정값에만** 쓴다. 가드의 `range`·`limit`은 바꾸지 않는다.
- `HistoryStat(family_id, param, n, median, p10, p90)`, `KnowledgeService.history_stats(family_id)`.

### 8.4 화면
- 재료 제안 창 상세의 출처 칸 "이력 {n}건(중앙값)". 새 버튼 없음.

### 8.5 개인정보·동시성
- 이력은 사용자 설정 폴더에만(프로젝트·저장소 밖), 팀 공유 없음(K6에서 검토). 여러 프로그램이 동시에 써도 줄 단위로 붙는다(Windows는 원자성 보장이 약함 → 읽을 때 깨진 줄을 건너뛰는 것으로 견딘다).

### 8.6 우선순위
- 제안 값·범위: 이력(n ≥ 3) > 사용자 > 팀 > 기본.

### 8.7 K4 구현 메모
- 공개 API: `domain/knowledge/history.py` — `HistoryStat(family_id, param, n, median, p10, p90, log=True, lower=None, upper=None)`, `aggregate(lines, *, fractions=(), limits=None) -> tuple[HistoryStat, ...]`, `proposal_range(stat, *, limit, hard)`·`with_range`, `prior_values`, `material_decisions`·`MaterialDecision`·`history_line`, `project_key`·`event_id`·`hardening_of`·`is_human`, 상수 `HISTORY_MIN_N = 3`·`MAX_LINE_BYTES = 4096`·`PRIOR_GRADES`·`SPREAD_FACTOR = 1.17`·`MIN_RATIO = 1.4`·`MIN_FRACTION_HALF = 0.05`. `KnowledgeService.record_decision(kind, run_id, stage_id, reviewer, *, decision_id=None) -> tuple[str, ...]`(경고), `history_stats(family_id) -> tuple[HistoryStat, ...]`(파라미터 정렬, 제안 범위 포함), `last_history_warnings`. 포트 `KnowledgeSource.history_lines()`·`append_history(line)`·`history_stamp()`(집계 캐시 키 — 카탈로그 `stamp`와 따로라 이력이 바뀌어도 카탈로그를 다시 읽지 않음).
- `HistoryStat`에 `log`(어느 공간에서 구했나)·`lower`·`upper`(§8.3 제안 범위, 카탈로그 limit·모델 하드 범위로 자른 값, 비면 None)를 더했다 — K2 `history_map`이 `param·n·median·lower·upper`를, K3 `FitAdvisor._history`가 `param·n·median`을 읽는다. 그래서 K2(`material_advisor.py`·`proposal.py`·`material_propose.py`)·K3(`fit_advisor.py`) 파일은 K4에서 고치지 않았다(§2 K4 줄의 그 파일들) — 훅이 그대로 붙는다. §8.4 "이력 {n}건(중앙값)"은 K2 `material_propose.origin_text`에 이미 있다(K4 화면 변경 없음). K2·K3 훅 시험(`test_k2_proposal_hook_uses_history_first`·`test_k3_fixed_value_hook_uses_history`)은 그 모듈이 있을 때만 돈다(`importorskip`, 병합 뒤 실행).
- `aggregate`의 입력은 해석한 dict(도메인에 json 없음 — `KnowledgeService`가 줄을 `json.loads`, 깨진 줄은 건너뜀). `fractions` = 모델 `bound_rule == "fraction"` 파라미터(선형), 그 밖은 값이 모두 양수면 로그 공간(0·음수가 섞이면 선형). `limits` = 지금 병합 카탈로그의 (family, 파라미터) limit(비 항목 제외): 그 밖 값은 사전값에서 뺀다(이력을 쓴 뒤 한계가 좁아져 비물리가 된 값이 제안에 들어가지 않게).
- "(project_key, package_hash, material)마다 최신 한 줄"은 **파라미터마다** 그 묶음의 최신 값으로 했다(Stage별 Lock 줄은 키가 서로 달라 줄 단위로 고르면 앞 Stage 키가 사라짐). 최신 = `time_utc`(같으면 파일 뒤쪽). 최신 값을 고른 **뒤** 거른다: 최신 값의 등급이 한계에 붙음·비물리이거나 분류가 `agent`면 예전 정상 값으로 돌아가지 않는다.
- 줄 칸: `params` = 피팅 키만(lock = 그 Stage Lock 값, approval = 모든 fit Stage 탐색 키의 승인 병합 값), `grades` = 지금 근거 판정의 키 등급, 카탈로그 항목이 없는 파라미터는 `"unchecked"`(사전값에 안 씀), `worst` = 그 재료 판정 전체(피팅 안 한 키·관계식 포함)의 worst. `test_ids` = lock은 그 Stage 시험, approval은 그 재료 키를 탐색한 fit Stage 시험(정렬). `mode` = 계획 `material_modes`(없으면 `auto`), `hardening` = 기준값 ∪ 피팅 값의 파라미터 이름으로 정한 형식(`HARDENING_PARAMS`와 같은 묶음, 탄성 → none). `package_hash` = `content_hash(계획 package)` 앞 16자, `event_id` = sha256(kind·run_id·stage_id·material·time_utc를 0x1f로 이음) 앞 16자, `time_utc` = 확정 파일·결정 기록의 시각, `app_build` = 프로그램 버전. 재료 키·family ID·실행·Stage ID는 들어간다(사용자 설정 폴더에만).
- 쓰는 곳: Lock은 K1 `RunService.confirm_lock`의 기존 호출 그대로, 승인은 `ApprovalService.attach_history(fn)`(새, bootstrap이 `record_decision` 연결) — `record`가 결정을 커밋한 뒤 `manual`·`approved`일 때만 부르고 예외는 삼킨다. `record_decision`은 넘겨받은 값을 믿지 않고 결정 기록을 다시 읽는다: lock은 `locks/<stage>.confirmed.json`의 검토자가 같고 사람이며 Lock ID가 `locked_material.json`과 같을 때, approval은 결정 기록이 `manual`·`approved`·같은 사람 검토자이고 `approved_material.json`의 `decision_id`가 같을 때만 쓴다(에이전트 확정을 사람 이름으로 다시 불러도, 사전 승인 결정 ID를 넘겨도 안 씀 — 시험). 사람이 아닌 검토자 = 빈 값·`agent:`·`policy:`(대소문자 무시) — 수동 승인이라도 `agent:` 검토자면 쓰지 않는다. 판정이 없으면(분류가 하나도 없음) 쓰지 않는다.
- 쓰기·읽기: `LocalLineAppender`(감사 로그와 같은 `"a"` + flush + fsync, 잠금 파일 없음)로 사용자 층 `history.jsonl`에만. 한 줄 ≤ 4 KiB(넘으면 그 재료 줄만 빼고 경고), 앞 쓰기가 줄 중간에서 끊겼으면(마지막 바이트가 줄바꿈 아님) 빈 줄을 먼저 붙여 새 줄을 온전히 남긴다(고쳐 쓰지 않음). 파일 크기 상한 32 MiB(`MAX_HISTORY_BYTES`, 보통 한 줄 0.5~1 KiB → 3만 줄 이상): 넘으면 쓰지 않고 경고(파일을 옮기거나 지우면 새로 시작), 읽기도 끝 32 MiB만(첫 조각 줄 버림). UTF-8이 아닌 줄·깨진 JSON·모르는 `v`·종류·칸 형식은 건너뛴다.
- 경고: 결정은 이미 기록됐으므로 `record_decision`은 예외를 내지 않고 경고를 반환값·`KnowledgeService.last_history_warnings`·로그(`logging`)로 남긴다("피팅 이력을 쓰지 못했습니다(…) — 결정은 그대로 기록됐습니다"). 화면·CLI 표시는 더하지 않았다(§8.4 범위 밖). 이력 읽기 실패 → `history_stats` 빈 튜플 + 경고(제안은 카탈로그만).
- 시험 격리: 루트 `tests/conftest.py`가 `APPDATA`와 함께 `AP_PKG_MATFIT_SETTINGS`도 시험 임시 폴더로 둔다(개발 환경 변수가 있어도 실제 설정 폴더에 이력을 쓰지 않음, 값은 APPDATA 기본 위치와 같음). `test_history_record.py`는 설정 폴더가 임시 폴더 안인지 매 시험 확인한다.
- K4가 고친 §2 밖 파일: `application/ports.py`(§3.7대로 포트 메서드), `application/approval_service.py`(`attach_history`·호출 몇 줄), `bootstrap.py`(연결 한 줄), `tests/conftest.py`(설정 폴더 격리 한 줄).
- (검증 뒤 수정 D1) 이력 읽기: 쓰기 상한(§8.1 4 KiB, `MAX_LINE_BYTES`)보다 긴 줄은 해석하지 않고 건너뛰고, `json.loads`의 RecursionError(깊게 중첩된 깨진 줄)도 깨진 줄로 그 줄만 건너뛴다 — 그런 줄 하나가 `history_stats` 전체를 빈 튜플(+ 읽기 실패 경고)로 만들던 것.
- (K1 dd304d5 위로 옮긴 뒤 보강) Lock 이력은 확정 파일의 검토자·Lock ID만 보던 것을 K1 `pipeline.confirmation_valid`로 바꿨다(파이프라인 Wave 경계·`confirm_lock` 다시 큐 조건과 같은 검사): Lock ID·sha(실행이 기록한 Lock sha — 마지막 체크포인트·고정 결과)가 같고, `run_id`가 이 실행(가져온 Stage는 `pipeline.run_ancestors` 조상 실행도)이며, auto Lock Stage(물리 타당성 guard·파이프라인 대기 때문에만 사람 확정 대상 — K1이 이유를 요구)는 `run_id`·이유가 있어야 한다. `run_id` 없는 예전(K1 전) 기록은 manual Stage만. Lock 값은 그 sha로 검사해 읽는다(`read_received_lock`). 다른 실행의 확정 파일 복사·sha 다름·이유 없는 guard 확정은 이력에 쓰지 않는다(`test_lock_history_requires_valid_confirmation`).
- (K1 5ad791f 위로 옮긴 뒤 보강) K1이 guard 확정 기록 규칙을 바꾼 것(사람 검토자·이유, 조상 기록은 기록 당시 판정 ≥ 지금 요구 등급)에 맞춰, 가져온 auto Lock Stage의 조상 확정 기록은 `confirm_lock` 다시 큐 조건과 같은 요구 등급(`KnowledgeService.plan_guard_grade`, 없으면 주의)을 `confirmation_valid(…, need_grade=)`로 넘겨 본다 — 정상일 때·판정 없이·더 가벼운 등급으로 한 조상 확정은 이력에 쓰지 않는다(`test_lock_history_ancestor_record_needs_grade_now_required`).
- (후속 과제, 검증 D2) 이력 쓰기 실패 경고(`record_decision` 반환값·`last_history_warnings`)는 아직 화면(Lock 확정·승인)에 보이지 않고 로그에만 남는다 — GUI 표시는 후속 단계에서.

## 9. 에이전트 도구 (K5 — main A2 기준 보정 2026-12-18)

### 9.0 보정 근거 (main bbe0b6b의 A2 코드, 2026-12-18 확인)
- A2는 main에 병합됐다(`TOOLSET_VERSION = "0.5.0"`, full 42·core 22). 이 절의 초안은 A2 미병합 때 쓴 것이라 아래 코드 사실에 맞춰 이름·경로·등급·입출력 칸을 고쳤다.
- 등록: `agent/toolset.py:build_toolset(toolset)` — 모듈마다 `*_TOOLS` 튜플을 정의하고 이 함수가 명시 목록으로 등록한다(`core`인 것만 `--toolset core`). K5 새 모듈 `agent/tools/knowledge.py:KNOWLEDGE_TOOLS`.
- 등급(`agent/spec.py:Tier`): **R0 읽기 · R1 초안 쓰기 · R2 확정·실행 · R3 사람 전용**(어느 모드도 불가 → POLICY_DENIED `HUMAN_ONLY`). 모드 상한 `read_only` R0 · `assist` R1 · `operate` R2(`MODE_MAX_TIER`). R1 이상은 감사 시작 줄을 먼저 쓴다(못 쓰면 실행 안 함).
- 결과 봉투(`agent/registry.py`): `{ok, tool, session_id, seq, toolset_version, warnings, data | error{code, message, issues[{path, message, severity}], retryable, hint[], detail?}}`. 결과 8192 B를 넘으면 INTERNAL(도구 결함) — 도구는 `tools/common.py:fit_budget`(목표 7800 B, 가장 긴 목록을 반씩 줄이고 `<키>_more`)으로 맞춘다. `hint`는 `ToolSpec.hints`(ErrorCode 값 → 도구) 또는 오류의 `hint` 속성(`guard.GuardError`·`common.invalid(…, hint)`)이 먼저다.
- ErrorCode: K5는 새 코드를 만들지 않는다(POLICY_DENIED·INVALID_INPUT·NOT_FOUND·INVALID_STATE·APPROVAL_DENIED). 거절 사유는 `detail.reason`.
- 열린 프로젝트: `ctx.app`(없으면 `NoOpenProject` INVALID_STATE, hint `project_recent`·`project_open`). 프로젝트 없이 쓰는 것은 `ctx.workspace.host`(bootstrap `AgentProgram`, agent 패키지는 bootstrap을 import하지 않는다).
- 요청 파일: `application/agent_approvals.py:ApprovalStore`(사용자 설정 폴더 `agent/requests/<req-…>.json`, `host.agent_files`), 세션 요청 수 `AgentSession.requests_n`·`MAX_REQUESTS_PER_SESSION = 20`(`request_human_action`). 초안의 `infrastructure/files/agent_approvals.py`는 없다.
- 기존 도구 위치: `fit_key_options`·`bounds_set` = `agent/tools/plan.py`(초안의 `tools/project.py` 아님), `run_confirm_lock` = `agent/tools/run.py`, NONDEFAULT 판정 = `application/nondefault.py`(수집)·`domain/nondefault.py`(비교), 결과 요약 도구 = `agent/tools/results.py`, 서버 instructions = `agent/mcp_server.py:instructions`.
- 스냅샷: `tests/fixtures/agent_toolset_snapshot.json`(`python -m ap_pkg_matfit.agent.compat`으로 다시 씀), 시험 `tests/unit/test_agent_compat.py`(추가만 허용·마이너 올림). Gemini 함수 선언은 도구 설명을 그대로 쓰고(`schema_export.gemini_declaration`), OpenAI 형식 검사 때문에 설명은 1024자 이하(`OPENAI_MAX_DESCRIPTION`).

### 9.1 목록 (A2 §9.3 형식)
| 도구 | 등급 | core | 감싸는 서비스 (`파일:함수`) | 해시 | 프로젝트 |
| --- | --- | --- | --- | --- | --- |
| `material_knowledge` | R0 | | `knowledge_service:KnowledgeService.catalog·layers_status·family·history_stats` — 열린 프로젝트면 `app.knowledge`, 없으면 호스트 `host.knowledge()`(새, bootstrap `build_knowledge()` — 카탈로그·이력만) | — | — (없어도 됨) |
| `fit_advise` | R0 | | `fit_advisor:advisor_for(app)` → `FitAdvisor.advise_run`(run_id) · `advise_plan`(계획) | — | ✓ |
| `plausibility_check` | R0 | ✓ | `knowledge_service:KnowledgeService.check_baseline`(인자 없음) · `check_run`(run_id) · `judge_stage`·`plan_records`(run_id + stage_id) + `run_service:RunService.lock_note_reason` | — | ✓ |
| `material_propose` | R1 | ✓ | `material_advisor:MaterialAdvisor.agent_proposal`(새 — 검사 + `propose_for` 재사용, 아무것도 안 씀) → `agent_approvals:ApprovalStore.write_material_proposal`(새) | — | ✓ |

**결정(오케스트레이터 기본값, 2026-12-18)**
1. 네 도구는 모두 **읽기와 제안만** 한다 — 어느 것도 project.json·실행·카탈로그·별칭 파일을 쓰지 않는다. A2 코드 등급으로 옮기면: 읽기 셋 = **R0**(A2에서 읽기 도구는 모두 R0 — `read_only` 모드에서도 가드 판정을 볼 수 있어야 한다), `material_propose` = **R1**(초안 쓰기: 사용자 설정 폴더에 제안 파일 하나, `assist`·`operate`에서만). 초안의 `material_propose` R0(`request_human_action`과 같게)은 R1로 바꾼다 — 제안은 사람 화면에 알림 띠를 띄우는 초안이라 `read_only`에서는 막는다. R2(확정·실행) 도구는 없다.
2. `material_propose`는 기준값·분류·탐색 범위·별칭을 **쓰지 않는다**. 제안은 GUI 알림 띠(§9.4)로 사람에게 보이고, 적용은 사람이 [재료 추천] 창에서 한다(저장은 기존 [PKG 저장]). 별칭은 에이전트 행에서 절대 기억하지 않는다(결정 6). `REQUEST_LIMIT`(세션당 20건)를 `request_human_action`과 같이 쓴다.
3. 에이전트가 기존 쓰기 도구로 카탈로그 한계 밖 값을 넣으려 하면 가드와 같은 규칙으로 막거나 드러낸다: `bounds_set`의 탐색 범위는 컴파일러와 같은 `key_bounds(…, 카탈로그 기본 한계)` + `check_bounds`로 검사(유효 절대 한계 밖 → INVALID_INPUT — 사람이 카탈로그보다 넓힌 사용자 한계 안이면 통과하고 NONDEFAULT, §9.3), 절대 한계를 카탈로그보다 넓히면 POLICY_DENIED `PLAUSIBILITY_LIMIT`, 분류된 재료 키를 `package_patch`로 바꾸면 POLICY_DENIED `MATERIAL_CLASSIFIED`(K5 검증 수정), `material_propose` 값이 병합 카탈로그 `limit` 밖(비물리)이면 INVALID_INPUT. 카탈로그·이력 출처 범위는 `NONDEFAULT_BOUNDS`로 표시. A2에는 기준값·분류·별칭·카탈로그·승인·발행을 쓰는 도구가 없다(시험으로 고정, §10.5).
4. `TOOLSET_VERSION` = **0.6.0**(0.5.0의 다음 minor), 새 도구 `since = "0.6.0"`, 스냅샷 다시 씀. 전체 42 + 4 = **46**, core 22 + 2 = **24**.
5. core에는 `plausibility_check`·`material_propose`, full에는 넷 다. A2에 core 개수 상한은 없다(§9.15 "A4 이후 추가는 core 밖 또는 기존 도구 입력 추가로"는 A4 이후 지침 — 둘만 core로 넣어 따른다). 초안의 `fit_advise` core는 뺀다(변수 추천은 계획을 세울 때만 쓰는 보조).
6. A2 `nondefault.default_bounds`는 카탈로그 기본 한계를 반영한다(§9.3) — 지금은 카탈로그 한계만으로도 `NONDEFAULT_BOUNDS`가 붙는다(K1이 `SearchSpace.limited`에 카탈로그 한계를 넣었으므로). K5 몫.

### 9.2 입출력
입력 표기는 A2 §9.3.2 그대로(필수 **굵게**, `=값`은 스키마 default, §4 부분집합 — `pattern` 없음, 깊이 ≤ 4). 목록 상한(≤ n)은 개수 상한이고, 그 뒤 8 KB 규칙(`fit_budget`)이 `<키>_more`로 더 줄인다.

| 도구 | 입력 | 출력 `data` | 오류 (hint) |
| --- | --- | --- | --- |
| `material_knowledge` | `family_id: string`(≤60, 안 줌 = 목록), `include_sources: boolean =false` | 목록: `{catalog_fingerprint, temperature, units, layers[{layer, loaded, issues_n}], families[{family_id, label_ko\|null, group, layer, params_n}](≤60), groups[{group, label}], untrusted{labels[{family_id, label_ko}], truncated}}`. 상세: `{family_id, label_ko\|null, group, layer, models[{mode, hardening, tests[]}], params[{param, unit, typical, range[2], limit[2]\|null, limit_basis[2], layer, limit_layer, src[], limit_src[]\|null, ratio_to, fix, estimate?}](≤30, 추정 항목은 limit null·estimate true — §3.10, 0.11.0), relations[{rule, grade, src[]}], identifiable_by[{param, tests[]}], history[{param, n, median, p10, p90, lower, upper}], sources[{source_id, kind, title\|null, year, doi\|null, url\|null, layer}](include_sources일 때, ≤40), untrusted{label_ko\|null, aliases[], not_aliases[], notes[{param, note, limit_reason}], sources[{source_id, title, doi, url}](include_sources일 때), truncated}}` — 팀·사용자 층 family의 `label_ko`와 그 층 출처의 `title`·`doi`·`url`은 본문에서 null이고 `untrusted`에만(K5 검증 수정). `limit_src` null = `src`와 같음 | NOT_FOUND (`material_knowledge`) |
| `fit_advise` | **`stage_id: string`**, `run_id: string`(주면 그 실행 DOE — 아래 칸은 무시), `test: string`·`keys: string`(쉼표, ≤40)·`case_ids: string`(쉼표, ≤50)·`budget: integer`(1–2000)(`run_id` 없을 때: `test`·`keys` 필수) | `{stage_id, run_id, basis: doe\|prior\|rule, n_samples, r_eff, cap, budget, estimate: true, keys[{key, action: fit\|fix\|either, reasons[], delta, delta_ci[2]\|null, cr, share, fixed_value, fixed_source: baseline\|history\|catalog\|"", fixed_src[]}](≤40), groups[{keys[], gamma\|null, proportional}](≤8), flags[], notes[](≤6)}`, 테이프 정적 케이스면 + `start_values[{key, value, can_fit, suggested, note}]`(0.10.0) | NOT_FOUND, INVALID_INPUT (`fit_key_options`) |
| `plausibility_check` | `run_id: string`, `stage_id: string`(`run_id`와 함께; 둘 다 없으면 지금 기준값, `run_id`만 = 실행 전체) | `{scope: baseline\|run\|stage, basis: current, run_id, stage_id, worst, plan_worst\|null, catalog_fingerprint, temperature, findings[{key, value, unit, grade, rule, side, family_id, range[2]\|null, limit[2]\|null, limit_layer, limit_src[], ratio_to}](≤40), unclassified[](≤20), unchecked_n, causes[{code, keys[], text}](≤12), lock{plan_lock, lock_mode, confirmed, reason_required, why, agent_may_confirm, blockers[]}\|null(stage일 때만), messages[](≤6)}` | NOT_FOUND, INVALID_INPUT (`run_status`) |
| `material_propose` | **`package_id: string`**, **`items: array`**(1–40)`<{`**`material`**`, `**`family_id`**`, confidence: enum high\|medium\|low =medium, values: string(≤800, "param=값" 쉼표 목록, 안 줌 = 카탈로그·이력 제안 그대로), note: string(≤300)}>` | `{request_id, path, state: "pending", package_id, project_root, manifest_hash, items_n, items[{material, family_id, confidence, current_family\|null, reclassify, values[{param, value, origin: agent\|history\|user\|team\|builtin, src[]}], held[], notes_n}](≤40)}` — `current_family` = 지금 저장된 분류, `reclassify` = 그 분류를 다른 계열로 바꾸는 제안(사람 창에서 기본 끔·확인 문구, §9.4) | NOT_FOUND(PKG·`items.<i>.material`·`items.<i>.family_id`), INVALID_INPUT(`items.<i>.values`: 모르는 파라미터·중복·유한성·모델 한계 밖·**병합 카탈로그 `limit` 밖(비물리)**·원본 카드 재료에 값; 같은 재료 두 번) (`material_knowledge`), POLICY_DENIED `REQUEST_LIMIT` (`journal_note`), INVALID_STATE(호스트 없음) |
- 응답 수치는 카탈로그·이력·프로젝트(기준값)에서 온 값만 쓰고 출처를 붙인다: `material_knowledge` `src`·`limit_src`(카탈로그 출처 id), `fit_advise` `fixed_src`(catalog = 그 파라미터 카탈로그 출처 id, history = `["history"]`, baseline = `["baseline"]`), `plausibility_check` `limit_src`, `material_propose` `values[].src`(카탈로그 값 = 출처 id, 이력 = `["history"]`, 에이전트가 준 값 = `[]`·origin `agent`). 에이전트가 낸 숫자는 origin `agent`로만 다시 보인다.
- `agent_may_confirm` = 판정이 정상·미판정(또는 판정 대상 아님)이고 판정 불가·guard 확정 필요(`lock_note_reason`)가 없으며 A2 게이트 조건(에이전트 실행·`awaiting_lock`·사전 승인 발행 아님·게이트 passed)을 모두 만족할 때만 true. 못 하는 이유는 `blockers[]`(`NOT_AGENT_RUN`·`NOT_AWAITING_LOCK`·`HUMAN_ONLY`·`GATE_NOT_PASSED`·`PLAUSIBILITY`).
- 요청 파일: `agent/requests/<request_id>.json` = A2 사람 요청 형식(`v, request_id, project_root, project_key, created_utc, session_id, client, created_by, state`) + `kind: "material_proposal"`, `summary`, `package_id`, `manifest_hash`(제안 당시), `toolset_version`, `items[{material, family_id, confidence, values{param: 값}, note}]`. 사람이 GUI에서 처리하면 `state` = `applied`|`dismissed` + `decided_utc`. 에이전트 분류는 별칭 파일에 쓰지 않는다(결정 6).
- 신뢰하지 않는 글(A2 `data_preview_table`처럼 **`untrusted` 아래에만**): 별칭·not_aliases(로컬 층에서 올 수 있음), 로컬 카탈로그 `note`·`reason`, 팀·사용자 층 family 이름(`label_ko`)과 그 층 출처의 제목·DOI·URL(K5 검증 수정 — 본문 칸은 null). 판정 문장(`plausibility_check.messages`)은 계열을 family ID로만 부른다(이름 없음). 제안 `note`는 요청 파일·GUI(일반 글)에만 가고 도구 결과로 돌려주지 않는다. 원인 문구 속 키 이름은 재료 키 형식(`^[a-z0-9_]+$`)이라 그대로 둔다.
- 크기: 8 KB 규칙(`fit_budget`) 앞에 **신뢰하지 않는 칸부터** 줄인다(`common.fit_untrusted` — 바이트가 가장 큰 `untrusted` 목록을 반씩, `untrusted.<키>_more`·`untrusted.truncated = true`). 긴 로컬 메모·별칭도 INTERNAL(결과 상한 초과)이 되지 않는다. 기본 카탈로그 상세(출처 포함)는 잘리지 않고 ≤ 7300 B(가장 큰 구리 약 7050 B — 이력 줄 자리).

### 9.3 기존 도구 변경
- `fit_key_options`(`agent/tools/plan.py`): 최상위 `families{재료: family_id}`·`unclassified[재료]`, 카탈로그 항목이 있는 키만 `catalog_range[2]|null`(비 항목 null)·`catalog_limit[2]|null`·`catalog_src[]`·`grade`(지금 기준값 판정의 그 키 등급) 추가(K5 구현: 키마다 `family_id`·null 칸을 두면 36키 PKG에서 8 KB를 넘어 `keys_more`가 생겨 최상위로 옮김, §9.5). `lower`·`upper`는 이미 카탈로그 기본 한계를 반영(`ProjectService.fit_key_options`, K1). `nondefault`는 아래 NONDEFAULT 규칙. 8 KB 넘으면 `keys_more`. 설명 문구에 "카탈로그 값은 출처 id와 함께".
- `bounds_set`(`agent/tools/plan.py`): `bounds[]` 항목에 `source: enum manual|catalog|history =manual`. `catalog`·`history`면 서버가 그 범위가 병합 카탈로그 `range`(그 재료 분류 family, 비 항목 제외)·이력 제안 범위(`history_stats`의 `lower`·`upper`)와 상대 1e-6 안에서 같은지 확인(다르거나 분류·이력 없음 → INVALID_INPUT `bounds.<i>.source`) → `set_search_bounds(…, origins)`로 `bound_origins`. 값이 그대로인 키의 기존 출처는 남긴다. 모든 키 검사는 컴파일러와 같은 `key_bounds(k, spec, 카탈로그 기본 한계)` + `check_bounds`(탐색 범위·초기값이 **유효 절대 한계** 밖 → INVALID_INPUT; 유효 절대 한계 = 쪽마다 사용자 한계가 있으면 그것, 없으면 카탈로그 한계. 사람이 GUI에서 카탈로그보다 넓힌 사용자 한계 안이면 카탈로그 한계 밖 범위도 통과하고 `NONDEFAULT_BOUNDS`로 표시한다 — K5 검증으로 문구를 실제 동작에 맞춤). `limits[]`: 분류된 재료 키에서 카탈로그 `limit`보다 **넓히면**(사용자 하한 < 카탈로그 하한 또는 사용자 상한 > 카탈로그 상한) POLICY_DENIED `PLAUSIBILITY_LIMIT`(`detail{reason, key, catalog_limit, limit_src}`, hint `request_human_action`). 좁히기·한쪽 생략(그쪽은 카탈로그 기본)·`clear_limits`(카탈로그 기본으로 돌아감)는 허용. 사람이 넓혀 둔 한계를 에이전트가 같은 값으로 다시 보내도 카탈로그보다 넓으므로 `PLAUSIBILITY_LIMIT`다(그 키를 `limits`에서 빼면 사람 한계가 그대로 남는다). 출력 `bounds[]`에 `limit_origin[2]`, `origin`(catalog|history|"").
- `package_patch`(`agent/tools/model.py`, K5 검증 수정): 재료 분류된 층의 재료 키를 다른 키로 바꾸는데 새 키가 같은 계열로 분류돼 있지 않으면(분류 없음·다른 계열) POLICY_DENIED `MATERIAL_CLASSIFIED`(`detail{reason, index, material, family_id, new_material}`, issue `layers[<i>].material`, hint `request_human_action`), 아무것도 쓰지 않는다. 예전엔 `emc → emcx`로 분류가 벗겨져 그 뒤 카탈로그 한계 밖 `limits`·`bounds`가 NONDEFAULT·미판정으로만 드러났다. 분류 없는 층의 키 바꾸기·같은 계열로 분류된 키로 바꾸기·두께 등 다른 칸은 그대로.
- `run_confirm_lock`(`agent/tools/run.py`): A2 검사(에이전트 실행 → `awaiting_lock` → 사전 승인 발행 아님 → 게이트 passed) 뒤 지금 근거 판정(`KnowledgeService.judge_stage`)의 worst ∈ {caution, at_limit, unphysical}, 판정 불가, 또는 `RunService.lock_note_reason`이 비지 않음(guard Stage·파이프라인이 기다리는 auto Stage) → POLICY_DENIED `detail{reason: "PLAUSIBILITY", worst, keys, why}`, hint `request_human_action`(kind `confirm_lock_warning`). 서비스의 APPROVAL_DENIED `PLAUSIBILITY_HUMAN_ONLY`(K1)는 그대로 뒷받침(도구 밖 경로).
- `result_stage_digest`·`result_run_digest` 플래그(`domain/digest.py:FLAG_NAMES` 추가): `PLAUSIBILITY_CAUTION:<key>`, `AT_PHYSICAL_LIMIT:<key>`, `PLAUSIBILITY_UNPHYSICAL:<key>`, `PLAUSIBILITY_UNCLASSIFIED:<material>` — 출처 `<result_dir>/plausibility.json`(worker 계획 근거, `application/run_reader.py:_stage_digest`). 값 추가라 하위 호환. 사람 결정 지점은 이 파일이 아니라 지금 근거로 다시 판정한다(`plausibility_check`).
- NONDEFAULT(`application/nondefault.py`, A2 §9.7.2): 기본 = 사용자 범위·한계를 뺀 `key_bounds`에 **카탈로그 기본 한계를 넣은 것**(`default_bounds(…, default_limit)` — 프로젝트는 `ProjectService.default_limits`, 계획은 `RunPlan.knowledge.limit_for`). 한계 플래그는 `limit_origin`이 `user`인 쪽만(`SearchSpace.limit_origins`, 카탈로그 한계만으로는 플래그 없음). `bound_origins`(계획 `SearchSpace.origins`)가 catalog·history인 범위는 기본과 같아도 플래그(결정 4). `fit_key_options`·`bounds_set`의 키별 `nondefault`도 같은 함수.
- 서버 instructions(`agent/mcp_server.py`)에 재료 지식 줄(한국어·영어): 네 도구의 쓰임, "**제안은 사람 확인 필요**" — 에이전트는 재료 분류 확정·별칭 기억·로컬 카탈로그 한계 변경·주의 이상 Lock 확정·승인·발행을 할 수 없다. 네 도구 설명에도 같은 문구. POLICY_DENIED 설명 줄에 물리 타당성 가드 사유 `PLAUSIBILITY`·`PLAUSIBILITY_LIMIT`·`MATERIAL_CLASSIFIED`(되풀이하지 말고 `request_human_action`)를 넣는다(K5 검증 수정).
- 신뢰하지 않는 칸(A2 규칙대로 `untrusted` 아래): 로컬 카탈로그 `note`·`reason`, 별칭 이름, 팀·사용자 층 family 이름·출처 서지(§9.2). 층 이름·`.k` 부품 이름은 도구 결과에 내지 않는다.

### 9.4 GUI 알림 띠
- PKG 재료 표(`ui/pages/material_table.py`) 위: "에이전트 재료 제안 {n}건 — 사람 확인 필요" + **[보기]**(지금 프로젝트·지금 PKG·`pending`만). n = 지금 상태로 **다시 검사한 뒤** 창에 보일 행 수(K5 검증 수정 — 창의 행 수와 같다). 다시 검사해 뺀 제안이 있으면 " · 다시 검사해 뺀 제안 {m}건"(창 위에 이유, [닫기]로 버림), 적용 대기가 있으면 " · 적용 대기 {k}건 — [PKG 저장]하면 처리됩니다". 셋 다 0이면 띠 전체 숨김, 볼 행·뺀 제안이 없으면 [보기] 숨김. 모델 화면(`ui/pages/model_page.py`)이 PKG를 다시 그릴 때 `KnowledgeService.agent_proposals(package_id)`로 센다(포트 `application/ports.py:ProposalInbox` — 구현 `application/agent_approvals.py:AgentProposalInbox`(사용자 설정 폴더 `agent/requests/`, `project_key`로 프로젝트를 묶음), `bootstrap.build_app`이 `KnowledgeService.attach_proposals`로 연결).
- [보기] → 재료 제안 창(`MaterialProposeDialog`)에 **에이전트 행만**: 출처 "에이전트"(`MaterialProposal.source = "agent"`), 확신도는 에이전트 값(이미 분류된 재료는 "지정됨"), "이 이름 기억" 칸 없음. **기본 체크는 §6.7과 같다**(K5 검증 수정): 분류 없는 재료의 high·medium 켬, 이미 분류된 재료(저장본·표의 저장 전 분류)의 행은 확신도 "지정됨"·끔 — 값만 바꾸는 행도 끔. 그 분류를 다른 계열로 바꾸는 행은 확신도 칸에 "지정됨 · 분류 변경"(`MaterialProposal.reclassify`), 사람이 켜면 단추 위에 확인 문구(`confirm`: "분류 변경: 사람이 정한 분류 '{지금}'(id)를 에이전트 제안 '{새}'(id)(으)로 바꿉니다 — [적용]하면 분류와 값을 덮어쓰고 [PKG 저장] 때 분류 주체가 에이전트가 됩니다." + 바뀐 계열 카탈로그 한계가 더 넓으면 "바뀐 계열의 카탈로그 물리 한계가 더 넓어 물리 타당성 가드가 느슨해집니다: {param} [지금] → [새](또는 한계 없음), …" — `material_advisor.wider_limits`, 비 항목은 비의 대상이 같을 때만 비교)를 보이고 행 메모 맨 앞에도 둔다. 예전엔 에이전트 확신도를 그대로 써서 사람이 분류한 재료도 high·medium이면 켜져 [적용] 한 번에 사람 분류·값을 덮어썼다. 행은 지금 프로젝트·카탈로그로 다시 만든다(`MaterialAdvisor.agent_proposal` — 그 사이 family가 없어졌거나 값이 지금 한계 밖이면 그 행은 빠지고 창 위에 이유). 같은 재료를 여러 요청이 제안했으면 가장 최근 요청의 것. 에이전트 메모(`note`)는 일반 글로 행 메모에만(신뢰하지 않는 입력). 제안 뒤 `manifest_hash`가 바뀌었으면 행 메모에 "제안 뒤 프로젝트가 바뀜".
- [적용]하면 표의 편집 상태에 넣고(분류는 `by: "agent"`로 저장 — [PKG 저장] 때 `set_material_families`), 적용된 행이 있는 요청은 **적용 대기**(`ModelPage._agent_waiting`, 파일은 `pending` 그대로 — [PKG 저장]이 성공해야 `applied`, K5 검증 수정), 보여 준 나머지 요청은 `dismissed`. 저장하지 않고 버리면(PKG 전환 '버림') 적용 대기를 비워 그 요청이 다시 처리 전 제안으로 보인다(프로그램을 닫아도 `pending`). 창을 그냥 닫으면(버림) 보여 준 요청 모두 `dismissed`(`KnowledgeService.mark_proposal` → 포트 → `ApprovalStore.mark_request`). 별칭은 쓰지 않는다.
- 이 띠의 [보기]는 띠의 일부다(PKG 표의 새 버튼은 여전히 [재료 추천] 하나).

### 9.5 K5 구현 메모 (2026-12-18)
- **등급·묶음**: §9.1 결정 1~5 그대로 — `material_knowledge`·`fit_advise`·`plausibility_check` R0, `material_propose` R1(assist·operate). `TOOLSET_VERSION = "0.6.0"`, full 46·core 24(`plausibility_check`·`material_propose`). 스냅샷 다시 씀: 도구 4개 + `bounds_set.bounds[].source` 선택 필드 추가뿐(`compat_issues` 빈 목록, 시험 `test_k5_knowledge_tools_were_added_compatibly_from_0_5_0`). 설명 4개 모두 "제안은 사람 확인 필요"를 담고 1024자 이하(Gemini 함수 선언에도 그대로).
- **도구**(`agent/tools/knowledge.py:KNOWLEDGE_TOOLS`): 계산은 K1~K4 서비스 그대로. `material_knowledge`는 열린 프로젝트의 `app.knowledge`, 없으면 호스트 `AgentProgram.knowledge()`(`build_knowledge()`를 한 번 만들어 재사용). 나머지 셋은 열린 프로젝트(없으면 INVALID_STATE, hint `project_recent`·`project_open`). `plausibility_check`의 `stage_id`만(없는 `run_id`) = INVALID_INPUT(hint `run_list`). 판정 문장(`messages`)에서 로컬 층 한계 변경 이유를 빼고 `untrusted.limit_reasons`에만 둔다(§9.2에 없던 칸 — 추가). K5 검증 수정: 판정 문장은 계열 이름 없이 family ID만(`Verdict.labels`를 비움), `material_knowledge`의 팀·사용자 층 이름·출처 서지는 `untrusted`(`label_ko`·`labels`·`sources`)에만, 신뢰하지 않는 칸부터 8 KB 줄이기(`fit_untrusted`, `truncated`), 상세 `limit_src`는 `src`와 같으면 null(구리 상세 7691 → 약 7050 B).
- **제안 검사**(`MaterialAdvisor.agent_proposal`, 도구와 GUI 공용, K5 검증 수정: 이미 분류된 재료면 확신도 "assigned", 다른 계열이면 `reclassify`·`wider`·`confirm` — 도구 결과 `current_family`·`reclassify`): 도메인 `propose_for(…, overrides=)`가 에이전트 값을 규칙 제안과 같은 유효 한계 규칙(모델 하드 범위 ∩ 쪽별 병합 절대 한계)으로 맞추고, 값이 바뀌었으면(맞춰짐)·유효 한계가 뒤집혔으면·권장 경화 형식이 지우는 파라미터면 INVALID_INPUT. 그 뒤 지금 기준값에 넣은 지금 근거 판정(`check_values`)에서 에이전트 값(또는 그 값이 든 관계식)이 비물리면 INVALID_INPUT. 값을 준 키의 범위는 카탈로그 범위가 값을 담으면 그것, 아니면 자동 규칙. 원본 카드 재료에 값 = INVALID_INPUT.
- **요청 파일·제안함**: `ApprovalStore.write_material_proposal`·`material_proposals`(최근 200개 파일 안, 최신 먼저)·`mark_request`(pending → applied|dismissed만, `decided_utc`·`decided_by`). `AgentProposalInbox`(포트 `ProposalInbox`, 사용자 설정 폴더 `agent/requests/`, `project_key` = `agent_policy.path_key(프로젝트 루트)`)를 `bootstrap.build_app`이 `KnowledgeService.attach_proposals`로 붙인다. 세션 상한은 `request_human_action`과 같은 `requests_n`(합쳐 20).
- **`run_confirm_lock`**: `agent/tools/run.py:plausibility_block`(judge_stage worst ∈ 가드 등급·판정 불가 이유·`lock_note_reason`) → POLICY_DENIED `PLAUSIBILITY`(`detail{worst, keys, why, run_id, stage_id}`), A2 검사 뒤·서비스 호출 전. `plausibility_check`의 `lock.blockers`도 같은 함수. K1 시험 `test_agent_tool_confirm_lock_on_guard_stage_is_human_only`는 도구 경로 POLICY_DENIED + 서비스 경로 APPROVAL_DENIED `PLAUSIBILITY_HUMAN_ONLY`를 함께 보게 고쳤다.
- **`bounds_set`**: 모든 키 검사 = `key_bounds(k, spec, ProjectService.default_limits)` + `check_bounds(…, 카탈로그 한계 출처)`. 한계 넓히기 POLICY_DENIED `PLAUSIBILITY_LIMIT`(`detail{key, catalog_limit, limit_src}`). `source` catalog·history 확인 뒤 `set_search_bounds(…, origins=)`. 출력 `limit_origin`·`origin`. `fit_key_options` 칸 추가: 최상위 `families`·`unclassified`, 카탈로그 항목이 있는 키만 `catalog_range`·`catalog_limit`·`catalog_src`(range·limit 출처 합집합)·`grade` — 키마다 `family_id`·null 칸을 두면 기존 시험 프로젝트(36키)도 8 KB를 넘어 키 목록이 잘려서(§9.3 초안에서 바꿈).
- **NONDEFAULT**: `application/nondefault.py` `default_bounds(…, default_limit)`·`user_limit_side`·`ORIGIN_FLAGGED`. 계획 판정은 `RunPlan.knowledge.limit_for` + `SearchSpace.limit_origins`(빈 튜플 = 예전 계획 → 모두 사용자 한계) + `SearchSpace.origins`. 근거 칸 `plan_box`에 `origin`(catalog|history)이 붙을 수 있다.
- **결과 요약 플래그**: `domain/digest.py:plausibility_flags`(키마다 worst 하나, 분류 없는 재료) + `FLAG_NAMES` 4개, `run_reader._plausibility_record`(못 읽으면 플래그 없음). `result_*_digest` 설명의 플래그 안내에 추가.
- **GUI**(§9.4): `MaterialTable.agent_band`(QFrame `#agentBand`, `set_agent_proposals(n, skipped=, waiting=)`, 신호 `agent_proposals_clicked`) — n = 다시 검사한 뒤 창의 행 수(K5 검증 수정, 예전엔 처리 전 요청들의 재료 수라 한계 밖 제안도 셌다). `ModelPage.refresh_agent_band`(PKG 다시 그릴 때 `_agent_rows`로 다시 검사 — 실시간 감시는 없다)·`open_agent_proposals`(`_agent_rows`: 재료마다 가장 최근 요청, 지금 상태로 `agent_proposal` 다시 검사 — 실패·표에 없는 재료는 창 위 "뺀 제안"에 이유, 해시가 다르면 행 메모 "제안 뒤 프로젝트가 바뀜"). `MaterialProposeDialog(…, agent=True, skipped=)`: 제목 "에이전트 재료 제안", "이 이름 기억" 칸 숨김·`remember()` 빈 집합, 에이전트 메모는 "에이전트 메모:" 일반 글. 적용 → `MaterialTable.family_by(재료) = "agent"` → [PKG 저장] 때 `MaterialFamily.by = "agent"`. 사람이 창에서 계열을 바꾼 행은 규칙 행(by user)이 되지만 기억 칸은 여전히 없다. 요청 상태: [닫기]·안 고른 요청은 창을 처리한 때 `dismissed`, 적용한 요청은 [PKG 저장](`_apply_package`) 성공 때 `applied`(`_settle_agent_requests`) — K5 검증 수정(예전엔 적용만 하고 저장하지 않아도 applied가 되어 띠가 사라졌다). K2 시험 `_outside_buttons`는 띠 안 단추를 뺀다(PKG 표의 새 단추는 여전히 [재료 추천] 하나).
- **우회 금지 시험**: `tests/integration/test_agent_tools_knowledge.py` — guard Stage `run_confirm_lock` 거절·확정 파일 없음, 카탈로그 한계 밖 범위 INVALID_INPUT·한계 넓히기 POLICY_DENIED·project.json 그대로, 카탈로그 한계만 = 플래그 없음·카탈로그 출처 범위·좁힌 사용자 한계 = NONDEFAULT, `material_propose`는 요청 파일 하나만(project.json·카탈로그·별칭 파일 그대로, read_only 거절, 한계 밖 값 거절), 쓰기 도구 입력에 기준값·분류·별칭·카탈로그·승인·발행 칸 없음·R3 도구 없음, 설명·instructions 문구. `tests/ui/test_agent_proposal_band.py` — 띠 수(다시 검사한 뒤)·[보기] 적용(적용 대기 → 저장 뒤 applied, by agent, 별칭 파일 없음)·닫기(dismissed)·지금 한계 밖 제안 뺌·저장 안 함/버림 → pending·이미 분류된 재료 행 기본 끔(분류 변경 확인 문구·값만 바꾸는 행).
- **K5 검증 수정**(독립 검증 지적 7건, `tests/integration/test_agent_tools_knowledge_verify.py`·위 화면 시험): ① 사람이 분류한 재료의 에이전트 행 기본 끔·분류 변경 확인 문구(§9.4), ② `package_patch` 분류된 재료 키 바꾸기 → `MATERIAL_CLASSIFIED`(§9.3 — 분류를 새 키로 옮기기보다 거절을 골랐다: 같은 재료인지·기준값·범위·한계·카드 연결을 같이 옮길지·옛 키를 다른 층·PKG가 쓰는지는 사람이 판단할 일이고, 거절은 쓰는 것이 없어 되돌릴 일도 없다), ③ 긴 로컬 메모 8 KB(`fit_untrusted`)·구리 여유(`limit_src` null), ④ 로컬·팀 층 글 → `untrusted`, 판정 문장은 ID만, ⑤ 적용 대기 → 저장 성공 때 applied, ⑥ instructions POLICY_DENIED 사유·같은 호출 같은 바이트 시험(도구 4개 + `fit_key_options`, `material_propose`는 요청 ID·경로 말고), ⑦ §9.3 `bounds_set` 문구(사람이 넓힌 한계 안 → 통과 + NONDEFAULT)·띠 건수(다시 검사한 뒤). 도구 입력 스키마·오류 코드·도구 수는 그대로라 스냅샷·`TOOLSET_VERSION`(0.6.0)·46/24는 바뀌지 않는다(출력 칸·설명·새 `detail.reason`은 스냅샷 밖 — stage20 §10 규칙).

## 10. 필수 테스트

### 10.1 K1
- `tests/unit/test_knowledge_catalog.py`: builtin이 검사 통과, 9개 family ID 존재, 모든 숫자 항목에 해석되는 `src`, builtin 출처에 `internal_test` 없음; 합성 층으로 오류 하나씩(typical ∉ range, range ⊄ limit, range ⊄ 모델 범위, 비유한, `limit_basis: rule`인데 note 없음, src 없음·못 찾음, 별칭 겹침, 로컬 새 family 이름 접두 위반, `limit` 덮어쓰기에 reason 또는 src 없음); 관계식 파서가 `__import__`·`**`·괄호·모르는 이름 거부(eval 미사용); 병합 순서 builtin < team < user, 틀린 사용자 층 → 무시 + 이슈 + 아래 층 값; 지문이 키 순서와 무관.
- `tests/unit/test_plausibility.py`: 규칙 1~7(경계값 = limit은 unphysical 아님), 로그 좌표 at_limit(상자 [1e3, 1e4]에서 x = 1.05e3: 선형 위치 0.0056 < 0.01이지만 로그 위치 0.021 → at_limit 아님; x = 1.02e3 → at_limit), 비 항목·관계식, 미분류, worst 순서, `AT_LIMIT_FRACTION == run_view.AT_BOUND_FRACTION == DigestThresholds().at_bound`, `lock_mode`, §5.3 문구·초안 예 메시지 고정.
- `tests/unit/test_knowledge_stack.py`: 층 PKG 위치(bottom·top_cover·thin·thick), 블록 PKG 중심 단면, 가져온 PKG = 모름.
- `tests/unit/test_knowledge_files.py`: 세 층 읽기, 팀 폴더 상대 경로·없는 폴더·11번째 무시, 2 MiB 초과 거부, 별칭 쓰기 원자적·사용자 층만, `ReadOnlyUserSettings.get`.
- `tests/integration/test_knowledge_hash_invariance.py`: 분류 없는 프로젝트 — `project.json` 바이트·`manifest_hash`·`plan_hash`가 `KnowledgeService`를 연결해도 연결 안 한 것과 같음; 분류 지정 후 해제 → 바이트 원래대로; `by: "user"`·빈 `bound_origins`·빈 `limit_origins`가 JSON에 없음. 기존 `test_legacy_goldens.py`(3개)·`test_legacy_chit_goldens.py`·`test_snapshot_plan.py::test_old_snapshot_without_new_fields_still_loads`·`test_search_limits.py`·`test_hashing.py` 그대로 통과.
- `tests/integration/test_catalog_limits.py`: 분류 지정 → `SearchSpace.hard_*` = 모델 ∩ 카탈로그 한계, `limit_origins` "catalog"; 사용자 한계 한쪽만 → 그쪽만 user; 탐색 키 초기값이 카탈로그 한계 밖 → 컴파일 오류 + 카탈로그 문구; 탐색 안 하는 키 → 경고 Issue; 분류 없으면 전과 같은 SearchSpace.
- `tests/integration/test_plausibility_guard.py`(Mock 실행 + 합성 사용자 카탈로그): 두 Wave 레시피, 1 Wave 자동 Lock Stage가 주의 → 멈춤·`StageRow.guard_lock`; 사람 `confirm_lock` 이유 없음 → INVALID_INPUT, 이유 있음 → 확정 + 확정 파일 `plausibility`; `agent:` 검토자 → APPROVAL_DENIED; 비물리 → APPROVAL_DENIED; 사용자 카탈로그에서 한계를 reason·src와 함께 넓히면 → 주의로 바뀌고 확정 가능, 판정에 `limit_layer: "user"`; 마지막 Wave 주의 → 멈추지 않음, 승인 이유 필수, 비물리 승인 거부, 사전 승인 → held, 발행에 `material.k` 없음 + 경고; `plausibility.json`을 손으로 "ok"로 고쳐도 확정 거부(우회 불가); 분류를 지운 뒤에도 계획 분류로 판정; 사용자 탐색 한계를 넓혀도 판정은 카탈로그 한계 기준; 리포트 "물리 타당성" 절 있음; 판정 없는 실행의 리포트 HTML은 기존 `test_report_render.py` 기준 바이트 그대로.
- `tests/unit/test_cli.py` 추가: `knowledge families·validate·check` 출력·종료 코드, 틀린 파일 validate → INVALID_INPUT.
- 화면: `tests/ui/test_material_table.py`(분류 칸·제안 기울임·기준값 색·회색 카탈로그 한계·입력하면 사용자 한계·상온 줄·미분류 줄), `tests/ui/test_lock_confirm.py`(이유 없으면 확정 단추 비활성, 비물리면 항상 비활성 + 안내 문구), 모니터 guard 줄·`ParamCard` 등급 표시.
- `tests/unit/test_layering.py`·`test_module_independence.py`(domain/knowledge에 IO·yaml 없음), `tests/unit/test_packaging_spec.py`(`resources/knowledge/*.yaml` 포함).

### 10.2 K2
- `tests/unit/test_name_matching.py`: 정규화(NFKC 전각, 한글, 층 접두 제거, 글자·숫자 분리), 초안 6개 예의 확신도, 0.85 경계(0.849 불일치·0.85 일치), 3자 별칭 유사 일치 없음(`emd` ≠ `emc`), 접두 규칙, 기억한 이름 → high, 동점 사전순, 후보 ≤ 3, 같은 입력 같은 출력.
- `tests/unit/test_material_proposal.py`: 값 = typical(층 우선순위), 비 항목 = 대상 × 비, 범위 = range(하드 범위로 자름), 한계 안 씀, 층 모드 안 바꿈·다른 경화 형식 `clears`, 원본 카드 재료는 분류만.
- `tests/integration/test_material_advisor.py`: 적용 → `material_families` by user·`bound_origins` catalog·기준값; 별칭 기억은 재료 키만 사용자 파일에(층 이름·`.k` 이름 안 씀); `source="agent"` 제안은 별칭을 쓰지 않음; 저장 안 하면 별칭도 안 씀.
- `tests/ui/test_material_propose.py`: 기본 체크(high·medium 켬, low 끔·분류 빈 칸이면 체크 불가, 지정됨 끔), "이 이름 기억" 기본 켬, [재료 추천]이 PKG 표의 유일한 새 버튼.
- 검증 수정 시험(K2): 가장 긴 정확 일치(`die_attach`·`solder_resist`·`solder_mask` 합성·기본 카탈로그), `compound_semiconductor`·`compound` → EMC high 아님, `silicone`·`Si3N4`·`SiO2` → Si 다이 아님(`not_aliases` 형식 검사 포함), 기본 카탈로그 `DA1` → die attach medium; 제안 값 한계 맞춤·메모, 범위 끝 자동 규칙(합성·기본 Si 다이, 모든 기본 family 저장 검사 통과); 저장 전 한계·저장된 한계로 적용 후 [PKG 저장] 통과; 맞는 + 틀린 항목 별칭 파일은 덮지 않음(사용자 층 읽기 실패 포함), 고친 뒤 다시 저장하면 씀; 가져온 `.k` 부품 이름 키는 별칭 파일에 안 감; 별칭 실패여도 시험 패널 알림; 두 번째 적용에서 끈 기억은 지움; 지금 → 제안 탐색 범위 표시; 고르기 전 low 행의 "이 이름 기억"은 끈 채 비활성.

### 10.3 K3
- `tests/unit/test_identify.py`: 몫(2층 대칭 0.5/0.5, 얇은 바깥층 손계산, Σ = 1, 블록 PKG 플래그), y = θ1·θ2 합성 → γ > 10 묶음, 둔감 키 δ < 0.5 → fix, r_eff, 탐욕 순서, cap = max(1, min(r_eff, ⌊budget/10⌋))(넘는 키 이유 BUDGET/RANK), 섞임 S(전 미분 사전 행, 이중 계산 없음), CR 가지치기, 부트스트랩 결정성(두 번 같은 바이트)·불안정 플래그, n < max(8, 3p) → `INSUFFICIENT_SAMPLES`, 비선형 플래그, 사건 특징 제외, `EVALS_PER_KEY == ui.stage_model.EVALS_PER_VARIABLE`, 임계값이 `DigestThresholds`와 같음.
- `tests/integration/test_fit_advisor.py`: Mock `lhs_search`·`adaptive_lhs` 실행 → basis doe·표본 수 = A1 식별성 n; 실행 없음 → prior/rule; DOE + 사전 섞임(die만 DOE, 후보 die·emc) → 쌓은 S, emc만 fit·γ = ∞(블록 대각 아님); `test_digest.py`·`test_run_view.py` 그대로 통과(식별성 불변).
- `tests/ui/test_stage_pick_advice.py`: [변수 추천] → fit만 체크, 툴팁 이유, 근거 줄(예산 기준 = ⌊budget/10⌋); [시험 맞춤 제안] 없음(질문 1 기본대로일 때); 모니터 한 줄 basis별 문구(doe/prior/rule).

### 10.4 K4
- `tests/unit/test_history.py`: 거르기(agent 분류·at_limit·unphysical·중복 event_id 제외, 최신 한 줄), n < 3 → 없음, 로그 중앙값·p10·p90, 제안 범위 공식·최소 ×1.4·limit으로 자름, 깨진 줄 건너뜀.
- `tests/integration/test_history_record.py`: 사람 확정 → 재료마다 한 줄; `agent:` 확정·자동 Lock·사전 승인·보류 → 안 씀; manual 승인 → 씀; 줄에 검토자·경로·프로젝트 이름 없음; 쓰기 실패 → 결정 성공 + 경고; 제안 우선순위 이력 > 사용자 > 팀 > 기본.

### 10.5 K5
- `tests/integration/test_agent_tools_knowledge.py`·`test_agent_tools_knowledge_verify.py`(K5 검증 수정): 네 도구 봉투·크기 ≤ 8192(긴 로컬 메모 포함 — `untrusted.truncated`)·같은 호출 같은 바이트(`material_knowledge`·`fit_advise`·`plausibility_check`·`fit_key_options`, `material_propose`는 요청 ID·경로 말고); 로컬·팀 층 이름·출처 서지는 `untrusted`에만, 판정 문장은 family ID만; `package_patch` 분류된 재료 키 바꾸기 → POLICY_DENIED `MATERIAL_CLASSIFIED`; 사람이 넓힌 사용자 한계 안 범위 → 통과 + NONDEFAULT; `material_knowledge` 프로젝트 없이도·출처 id·`untrusted`; `material_propose` 요청 파일 kind·`REQUEST_LIMIT` 공유·limit 밖 값 INVALID_INPUT·없는 family NOT_FOUND·`read_only` 모드 POLICY_DENIED(R1)·별칭·카탈로그·project.json 바이트 불변; `run_confirm_lock` 주의 → POLICY_DENIED `PLAUSIBILITY` + hint; `bounds_set` source 불일치 INVALID_INPUT·카탈로그 한계 밖 범위 INVALID_INPUT·한계 넓히기 POLICY_DENIED `PLAUSIBILITY_LIMIT`·좁히기 허용; digest 새 플래그; 카탈로그 한계만으로 `NONDEFAULT_BOUNDS` 없음, catalog 범위는 있음; `TOOLSET_VERSION`·46/24; 도구 정의 스냅샷; 도구 설명·instructions의 "제안은 사람 확인 필요".
- 우회 금지(에이전트 경로): guard Stage `run_confirm_lock`, 별칭 기억, 로컬 카탈로그 쓰기, 한계 밖 기준값·범위 쓰기, 비물리 결과 승인·발행 — 모두 거부되거나 NONDEFAULT로 표시(도구 목록에 승인·발행·분류·별칭·카탈로그 쓰기 도구 없음 포함).
- 화면(`tests/ui/test_agent_proposal_band.py`): 알림 띠 n건(다시 검사한 뒤)·[보기], 에이전트 행에 "이 이름 기억" 없음, 적용 → 적용 대기(요청 `pending`) → [PKG 저장] 뒤 `by: "agent"`·요청 `applied`·별칭 파일 없음, 저장 안 함·버림 → `pending`, 닫기 → `dismissed`·띠 사라짐, 이미 분류된 재료 행 기본 끔·분류 변경 확인 문구(K5 검증 수정).

## 11. 독립 검증 (구현자와 다른 서브에이전트, PR 병합 전)
- **K1(필수)**: 우회 시도 — GUI(Lock 확정 창·승인), CLI(`run confirm-lock --note`, `approve`), 서비스 직접 호출(`reviewer="agent:x"`), 판정 파일 수정, 이유·출처 없이 사용자 카탈로그 한계 변경(층 무시 확인), 분류 해제 후 승인; 예전 프로젝트 픽스처의 manifest·plan·덱 해시 불변; 레이어 규칙. 보고는 재현 명령과 결과만.
- **K3(필수)**: 몫·S·δ·γ·CR·r_eff를 구현과 다른 방법(정규방정식 직접 풀이, SVD 대신 고유값 분해)으로 다시 계산해 상대 1e-9 일치, 합성 문제에서 정답 집합 확인.
- K2·K4·K5: 구현 PR의 시험 + 검토만(필요하면 사용자가 요청).

## 12. K6·K7 개요 (상세는 착수 전)
- **K6 백테스트**: 이력(K4)과 승인된 과거 프로젝트로 한 개 빼기 검증 — 이름 매칭 확신도별 정답률, 제안 범위가 확정값을 덮는 비율, K3 고정 추천이 확정값을 바꾸지 않았는지. 결과는 사용자 설정 폴더 보고서(저장소에 값 없음). 팀 이력 공유 여부도 여기서.
- **K7 문서 검색**: 사용자가 정한 폴더의 데이터시트·보고서 본문 검색 도구 `knowledge_search`(R0). 새 의존성 없이 키워드·`difflib` 수준에서 시작, 임베딩은 의존성 결정 뒤. 검색 결과는 신뢰하지 않는 입력이고 카탈로그를 자동으로 바꾸지 않는다.

## 13. 위험·남은 질문

### 13.1 위험
- K1이 크다(도메인·서비스·파이프라인·화면·CLI). 커밋 순서를 도메인 → 서비스·파이프라인 → 화면 → CLI로 나누고 시험을 각 단계에 붙인다.
- (해소) A2 미병합 상태에서 K1이 A2 소유 파일에 추가 → 병합 충돌 위험. A2가 먼저 main에 병합됐고 K1~K4가 main을 반영했다(2026-12-18).
- 분류를 지정하면 탐색 상자·하드 한계가 바뀌어(카탈로그 한계) 같은 레시피라도 plan hash가 바뀐다(의도). 사용자 지정 범위가 카탈로그 한계 밖이면 컴파일 오류가 새로 날 수 있다(문구로 안내).
- at_limit이 상자 경계도 포함하므로 분류된 재료의 자동 Lock이 수동으로 바뀌는 일이 늘 수 있다.
- 카탈로그는 상온·단일 모델 기준이다. 온도·습도·속도 의존은 다루지 않는다(화면 표시로 알림).
- K3는 선형 근사 추정이다(비선형·사건 지표는 플래그로 알리고 고정 추천을 줄임). 블록 PKG 몫은 중심 단면 근사.
- 이력 동시 쓰기(Windows)는 줄이 깨질 수 있다 — 읽기에서 건너뜀.
- 로컬 카탈로그 값은 계획·리포트(프로젝트 안)에 복사된다. 저장소 밖이지만 프로젝트를 외부로 보낼 때 사내 값이 함께 간다.

### 13.2 남은 질문 (괄호 = 기본값. 2026-12-18 기본값으로 진행, 사용자가 바꾸면 따름)
1. 피팅 키 창의 기존 [시험 맞춤 제안]을 [변수 추천]으로 **바꿀까요**, 둘 다 둘까요? (바꿈 — 버튼 수 그대로, [변수 추천]이 시험 기본 키에서 출발)
2. 분류를 **나중에** 지정한 경우, 그 전에 돌린 실행의 Lock 확정·승인·발행에도 가드를 적용할까요? (예 — 사람 결정 지점은 지금 분류로 판정)
3. 이력 사전값에 "주의" 등급으로 확정된 값도 넣을까요? (예 — 이유를 적고 사람이 확정한 값, 한계에 붙음·비물리는 제외)
4. 에이전트가 `bounds_set`으로 카탈로그 한계보다 넓은 절대 한계를 쓰려 하면? (거절 POLICY_DENIED, 사람에게 요청으로 넘김)
5. 로컬 카탈로그를 고치는 화면이 필요할까요? (K1~K5에선 없음 — 텍스트 파일 + `matfit knowledge validate` + PKG 표 아래 층 상태 줄로 충분, 필요하면 K6 이후)
