# 단계 19 — 가상검증 백엔드(V1): 설계안 × 케이스, 실행 모드 `verify`

배경(사용자 결정 2026-12-15, B안): 재료카드 관리는 1. 환경 한 곳(단계 18, PR 81·85), 2. 모델 › PKG는 재료 키별 **기본 카드 할당**(manifest `material_cards`), 4 › 가상검증은 **설계안별 카드 바꿔 끼우기(재료 스터디)**. 가상검증 = PKG + 재료카드 + 확정 시험 레시피로 최적화 없이 바로 해석해 하중을 본다. 최적화와 독립이고 재료카드·PKG·시험 레시피·케이스는 두 모드가 같이 쓰는 자산이다.
이 PR(V1)은 **백엔드만** 한다: 설계안 저장, 칸 계획(조합 확정 확인·제외 사유), 실행 모드 `verify`(같은 RunService·분리 worker·재개), 결과 파일, V2 화면이 부를 조회 API. 화면(4·5·6번 하위 탭 [최적화 | 가상검증], 목업 `shots/material-verify/45f·45g·45h`)은 V2.
경로는 `src/ap_pkg_matfit/` 기준, 줄 번호는 main 3c9d7c9 기준이며 참고용이다.

## 0. 근거로 삼은 코드 사실
- 실행 제출·상태: `RunRequest.mode`는 `"recipe" | "model_only"`(application/run_service.py:44-52). `submit`은 컴파일 → `write_snapshot` → `store.create_run`(164-175). `resume`은 `interrupted`와 재시도 가능 실패(`LICENSE_UNAVAILABLE`·`SOLVER_TIMEOUT`)만 받는다(33, 177-183). `stage_table`·`confirm_lock`·추가 탐색은 `load_plan`으로 동결 계획을 읽는다(185-192). `runs_using_snapshot`은 끝나지 않은 실행의 동결 계획 칸(`rig_recipes`)을 보고, 계획을 못 읽으면 건너뛴다(386-400). `ensure_worker`가 분리 worker를 띄운다(452-455).
- 스냅샷: `write_snapshot`이 `runs/<id>/snapshot/{recipe_resolved,plan,inputs,execution_profile}.json`과 `runs/<id>/manifest.json`(`mode` 포함)을 쓴다(application/_snapshot.py:39-59). `load_plan`은 원본 dict 해시를 확인한 뒤 `decode(RunPlan, …)`(62-76).
- RunStore(SQLite)에는 실행 종류 칸이 없다: `runs`·`jobs(stage_id NOT NULL, candidate_id NULL 허용)`·`events`·`checkpoints`(infrastructure/storage/sqlite_runs.py:22-41), `RunSummary`에도 mode가 없다(application/ports.py:504-514). `claim_next`는 생성 순서대로 한 실행씩(134-154), `request_cancel`은 대기·중단이면 바로 `cancelled`, 실행 중이면 `cancel_requested`(249-264), `requeue`는 세대+1·`cancel_requested=0`(266-274). UI 목록은 `manifest.json`의 `mode`를 읽는다(ui/run_data.py:61-66, ui/pages/auto_page.py:14).
- 실행기: `RunExecutor.execute`가 `load_plan` 뒤 `plan.mode == "model_only"`면 `_run_models`, 아니면 `_run_recipe`(application/pipeline.py:295-327). `_Ledger`가 잡 상태를 RunStore에 커밋하고 같은 job_id·입력 지문의 `finished` 결과를 재사용하며(`reusable`, 151-166), 장애 전 시도 번호를 이어 준다(`prior`, 193-196). `on_outcome` 훅은 표시용(124, 134-139). `_run_models`가 기준값 재료를 `with_raw_cards(model.resolve(baseline, modes, rate), raw_cards)`로 만든다(382-383). 최적화 실행은 끝날 때 `approval_state="pending"`(491-493).
- 평가 공용부: `ModelBuilder`(application/evaluations.py:49-118), `EvalRequest`(121-129), `material_rate`(151-155), `_mid_card_context`(158-161), `EvaluationRunner.run`(246-376: 재사용 253, 재개 시도 257-265, 취소 329-342, 병렬 한도 `max_parallel_jobs` 271). 잡 입력 지문 = `SimulationCase.input_fingerprint`(ports.py:196-201: 케이스·setup·메쉬·재료·카드 컨텍스트).
- worker: `WorkerRuntime.run_once` → `executor.execute` → 종료면 `after_run`(worker.py:121-138). bootstrap의 `after_run`은 사전 승인 평가·발행을 부르고 INVALID_STATE만 삼킨다(bootstrap.py:214-221). 사전 승인은 `results/frozen_result.json`이 없으면 INVALID_STATE(approval_service.py:229-232), 발행은 `plan.mode != "recipe"`면 INVALID_STATE(publish_service.py:194-200).
- 컴파일러: `RunPlan`(application/recipe_compiler.py:121-162, `raw_cards` OMIT_DEFAULT 147). 재료 모드 = `effective_material_modes(package, project.material_cards)`, 연결 카드는 **프로젝트 사본만** `read_project_card`로 읽는다(224-244). 케이스 검사 `check_case`(274-308: 시험 validate, 솔버·시험·재료 모델 조합, 연결 검사 `check_compile`, 조합 검사 `check_combo_compile`). `model_only` + `case_ids`면 케이스마다 모델 행(567-581). 굽힘 연결 검사는 `scope.mode == "recipe"`일 때만 확정본 불일치를 오류로, `model_only`면 경고로 낸다(bend_recipes.py:366-388).
- 조합(단계 18 D1): `ComboStatus(state ∈ 확정·재확정 필요·미확정, reason, recipe_hash)`(recipe_combos.py:123-135), `ComboSource.combo_status(m, p)`(148-171; 굽힘 bend_recipes.py:593-627, CHIT rig_recipes.py:848), `case_combo`(274-284), `linked_combo`(349-364), `check_combo_compile`(367-396: 조합 PKG ≠ 계획 PKG·시편 PKG → 오류). `RecipeLinkService`에는 종류별 `combo_status` 공개 메서드가 없다(`_combo_source` 비공개, recipe_links.py:475-481). 굽힘 방법에 `mesh_id`(bend_recipes.py:115), CHIT 방법에는 없다(domain/chit_spec.py:170-178). CHIT 연결은 `builds_model`·`plan_field="rig_recipes"`(rig_recipes.py:231-232), 끝나지 않은 실행이 스냅샷을 쓰면 레시피 삭제 거절(503, 796).
- 케이스의 PKG는 시편이 정한다(`Specimen.package_id`, domain/specimens.py:21-24; `CaseSpec.condition_id` 40-67).
- 재료카드(단계 18): `ProjectManifest.material_cards`(OMIT, project_service.py:189), 적용 = `<material>.*` 지우고 값 카드면 카드 값(785-801), 사본 = `inputs/material_cards/<card_id>/`(material_card_library.py:38, `_copy_card` project_service.py:841-846), `read_project_card`(171-188), 라이브러리 `card_files`(sha·다시 판독, 355-370), `CardEntry.raw_card`(114-116), `effective_material_modes`(domain/material_cards.py:105-117), `with_raw_cards`(domain/materials.py:98-106).
- 지표: `metric_summary`·`impact_features`·`feature_value`(domain/curves.py:275, 325, 354-359), 시험 종류 x축·목적함수 프로필(domain/test_kinds.py:44, 50; 굽힘 `bending_stiffness_v1`, 충격 `impact_curve_damage_v1` 157·181), `ObjectiveSpec.failure_rule`·`stiffness_fraction`(domain/objectives.py:30-39).
- S9(`application/virtual_test_service.py`): 손으로 쓴 `DesignStudySpec`(62-72), 화면 스레드에서 `run_comparison`·`EvaluationRunner(ledger=None)`(322-369, 338: RunStore·재개 없음), 카드 원천 = 프로젝트 `library/materials`(MaterialCardRecord), 스터디 하나 = 시험 1종·메쉬 1개, 카드 교체 규칙(240-279), 지표(283-318), 곡선 CSV `curve,x,y,x_unit,y_unit`(127-131). pipeline ↔ virtual_test_service 상호 import 금지(tests/unit/test_module_independence.py).

## 1. 데이터 모델·저장
### 1.1 설계 사양(스터디) — `domain/verify.py`(새, 순수)
- `CardOverride(material: str, card_id: str)` — 재료 키 `^[a-z0-9_]+$`(`check_material_key`), `check_card_id`.
- `VerifyVariant(variant_id: str, label: str, package_id: str, overrides: tuple[CardOverride, ...] = ()(OMIT, 재료 키 정렬·중복 금지))`. variant_id = 사용자 ID 정규식, label = 앞뒤 공백 뺀 1..40자·제어 문자 금지(표시 이름, 예 "기본", "EMC_A로").
- `VerifyStudy(variants: tuple[VerifyVariant, ...], case_ids: tuple[str, ...], profile_id: str | None = None(OMIT), material_model: str = "plastic_erosion@1"(OMIT), mesh_id: str = "aligned_hexa_v1"(OMIT), schema: int = 1)`. 칸을 나중에 더하면 OMIT_DEFAULT로 둔다(예전 study.json·해시 불변).
- `study_hash(study) = content_hash(study)`. `study_issues(study) -> tuple[Issue, ...]`(구조만, IO 없음): 설계안 0개·케이스 0개, variant_id 형식·중복, label 형식·중복, 케이스 중복, 덮어쓰기 형식·재료 키 중복, 설계안 수 × 케이스 수 > `MAX_CELLS = 200`. path는 `variants.<id>.…`, `case_ids`.
- `default_metrics(test_id) -> tuple[str, ...]`: `TEST_KINDS.match(test_id).x_axis`가 displacement → `("max_load", "stiffness", "failure_displacement")`, time → `("peak_force", "impulse")`, 모르는 시험 → NOT_FOUND. 고르는 칸 없음(사용자: 지표는 시험 종류별 자동). `METRIC_UNITS`(N, N/mm, mm, N, N*s — `domain/units` 상수). `diff_pct(sim, obs)` = (sim − obs)/|obs| × 100, obs가 None·0이거나 sim이 None이면 None.
- `TestKind`·`CaseSpec`·`ProjectManifest`는 바꾸지 않는다.

### 1.2 저장 위치
- 작업 중 설정 = 프로젝트에 **하나**: `verify/study.json` = `canonical_json(VerifyStudy)`(write_json_atomic). 별도 저장 버튼은 없다: `submit`이 먼저 저장하고(구조 검사 통과 때), V2는 편집 중 `save_study`를 조용히 불러도 된다. `project.json`에는 아무것도 더하지 않는다.
- 덮어쓰기 카드 사본 = 단계 18과 같은 `inputs/material_cards/<card_id>/card.k|card.json`(제출 때 복사, §2.3).
- 실행 = `runs/<run_id>/`(§4.2). 제출 때 설정·카드·PKG·케이스·조합 스냅샷을 계획에 동결하므로 그 뒤 라이브러리·PKG·케이스를 고쳐도 지난 결과·재개는 그대로다.

### 1.3 동결 계획 — `application/verify_plan.py`(새)
```
VariantMaterial(material, source: "input"|"default"|"override", card_id="", sha256="", name="", kind="", mode="",
                edited: bool=False, default_card_id="")      # input = 직접 입력(기준값), default = PKG 기본 카드
VerifyVariantPlan(variant_id, label, package: PackageSpec, baseline: ParameterSet,
                  material_modes: tuple[tuple[str,str],...], materials: tuple[VariantMaterial,...],
                  raw_cards: tuple[RawMaterialCard,...] = (), error: str = "")    # error ≠ "" → 이 설계안 칸 없음
VerifyCellPlan(variant_id, case: CaseSpec, mesh: MeshSpec, combo: str, metrics: tuple[str,...],
               failure_rule: FailureRule, stiffness_fraction: float, observation: ArtifactRef | None = None, note: str = "")
CellExclusion(variant_id, case_id, code: str, reason: str, combo: str = "")
VerifyPlan(mode: Literal["verify"], study_hash, profile: ExecutionProfile, material_model_ref,
           variants: tuple[VerifyVariantPlan,...], cases: tuple[CaseSpec,...],          # cases = 3단계 원본 사본(스터디 순)
           cells: tuple[VerifyCellPlan,...], excluded: tuple[CellExclusion,...],         # 둘 다 설계안 순 × 케이스 순
           plugin_refs: tuple[str,...], app_build: str, rig_recipes: tuple[RigRecipe,...] = ())
    plan_hash() = content_hash(self);  link_snapshots() = RunPlan.link_snapshots와 같은 규칙
```
- `mode`가 첫 칸이고 값이 `"verify"`라 원본 dict만 보고 종류를 가른다. 모두 `frozen=True, slots=True`(컬렉션 tuple), JSON은 `to_jsonable` 하나.
- `cell.combo` = 그 칸이 쓴 확정본 `"<recipe_id>@<recipe_hash>"`(조합 `<m>--<P>` 또는 §3.2 예전 연결). `rig_recipes` = 칸들이 쓴 CHIT 확정 스냅샷 합집합(recipe_hash 정렬) — `runs_using_snapshot`·`ModelBuilder`가 그대로 쓴다.
- 결과 파일에 시각·run_id를 넣지 않는다(README §4). 같은 계획이면 결과 바이트가 같다.

### 1.4 바이트 불변
기존 DTO에 칸을 더하지 않는다. 바뀌는 것은 생성자 선택 인자(§3.3 `card_reader`), 컴파일 모드 값 하나(§3.3 `"verify"`), 새 공개 메서드뿐이다. 따라서 project.json·RunPlan·덱·잡 지문·골든은 그대로여야 하고 §7-13이 고정한다.

## 2. 설계안 재료 정하기
### 2.1 규칙(설계안 하나)
1. 출발 = 프로젝트 `baseline`과 `material_cards` 연결(= 2. 모델 › PKG 기본, 값 카드를 고친 "수정됨" 값 포함). 설계안 PKG 층·가져온 모델 연결에 있는 재료 키만 본다.
2. 덮어쓰기(재료 키 → 라이브러리 카드)마다 단계 18 적용 규칙을 메모리에서 한다: 그 키 `<m>.*` 기준값을 전부 지우고, 값 카드면 카드 values를 `<m>.<param>`으로 넣고, 연결을 `MaterialCardLink(m, card_id, sha, kind, mode = 값 카드 mode | "card", edited=False)`로 바꾼다. 원본 카드면 기준값이 비고 `RawMaterialCard`가 붙는다.
   이 규칙은 `material_card_library.py`에 `apply_card_values(baseline, material, entry) -> ParameterSet`, `card_link(material, entry) -> MaterialCardLink`로 둔다. `ProjectService.apply_material_card`는 고치지 않는다(PR 84 충돌 회피). 대신 두 결과가 같음을 단위 테스트로 고정한다.
3. 유효 모드·기준값 검사·`model.resolve`·원본 카드 판독은 §3.3 설계안 컴파일(= 최적화 컴파일러)이 한다.
4. `VariantMaterial` 행 = 재료 키마다 무엇을 썼는가:
   - `override`: 이 설계안 카드. 가려진 PKG 기본 카드는 `default_card_id`.
   - `default`: PKG 기본 카드(값 카드 "수정됨"이면 edited=True).
   - `input`: 직접 입력.
   - 각 행에 card_id·sha256·이름·kind·유효 mode를 기록한다. 결과에도 그대로 실린다(§5.1).

### 2.2 카드 원천(덮어쓰기)
`CardSource` 함수 하나(`verify_plan.py`): card_id → (CardEntry, card.k 텍스트).
1. 라이브러리가 연결돼 있고 그 카드가 있으면 `MaterialCardLibrary.card_files`를 쓴다(sha 확인·다시 판독·단위계 = `REQUIRED_UNIT_SYSTEM`).
2. 라이브러리에 없거나 연결되지 않았으면 프로젝트 사본을 쓴다(`card.json`의 sha로 `read_project_card`). 프로젝트를 다른 PC로 옮긴 경우다.
3. 둘 다 없으면 NOT_FOUND.
- 숨긴 카드(`hidden`)도 쓴다(숨김은 목록 표시만, 단계 18 §1). 미리보기 경고 "숨긴 카드 <이름>".
- PKG 기본 연결은 지금처럼 프로젝트 사본만 읽는다(최적화와 같음).

### 2.3 제출 때 사본
`submit`은 컴파일 전에 덮어쓰기 카드를 프로젝트 사본으로 복사한다. 새 함수 `material_card_library.copy_project_card(files, library, card_id) -> CardEntry`가 맡는다:
- 1번 원천이 있으면 사용한다. 온전한 사본은 그대로 두고, 없거나 손상된 파일만 쓴다(§10 보완).
- 라이브러리에 없고 사본만 있으면 그대로 둔다.

복사 뒤 컴파일은 사본만 읽는다(최적화와 같은 경로, §3.3). 연결(`material_cards`)과 기준값은 바꾸지 않는다. 미리보기는 아무것도 쓰지 않는다(§3.3 `card_reader`).

### 2.4 카드 문제 = 설계안 제외
카드 원천 NOT_FOUND, 라이브러리·사본 손상(INVALID_STATE), 단위계 불일치, 설계안 재료 컴파일 오류(§3.3-3: 재료 모드에 필요한 경화식·침식 기준값 없음, `model.resolve` 범위·조합 오류, 원본 카드 판독 실패)가 그 대상이다.
- 처리: `VerifyVariantPlan.error` = 한 줄 사유, 그 설계안의 모든 칸 = `CellExclusion(code="card"|"material")`.
- 다른 설계안은 실행한다(막지 않음).
- Mock 프로필에서 원본 카드 `hint.e`가 없는 경우는 컴파일이 아니라 실행 때 그 칸만 실패한다(단계 18 §4 Mock 규칙 그대로).

## 3. 칸 계획
### 3.1 격자
칸 = 설계안 v(PKG P) × 스터디 케이스 c(3단계 원본: 조건·하중·데이터). 시험 종류가 섞여도 된다(굽힘·충격). 칸마다 아래 순서로 판정하고, 처음 걸린 사유로 제외한다(실행을 막지 않음). 미확정 조합은 실행하지 않는다.

| 순서 | 판정 | code | 사유 글(예) |
| --- | --- | --- | --- |
| 0 | 설계안 오류(§2.4) | card·material | 설계안 error 그대로 |
| 1 | 케이스 시험에 시험 레시피 연결 종류가 없다(`link_for(c) is None`, 예전 간이 충격) | no_link | "<시험 이름>: 시험 레시피 조합이 없는 시험" |
| 2 | 방법 m: `condition_id`의 방법, 없으면 `linked_combo`의 방법. 둘 다 없고 예전(조합 아닌) 연결이면 §3.2 | no_condition | "시험 레시피 조건 없음 — 3단계에서 조건을 고르거나 2단계에서 확정" |
| 3 | `RecipeLinkService.combo_status(kind, m, P)`(새 공개 메서드, `_combo_source(kind).combo_status` 위임)가 "확정"이 아니다 | combo | "조합 <m>--<P> <상태>: <reason>"(reason이 비면 "2. 모델에서 시험 레시피 <m>의 적용 PKG에 <P>를 넣고 확정") |
| 4 | §3.3 칸 컴파일 오류 | compile | 오류 Issue 글 앞 2개 + "외 n건" |
| — | 그 밖 | — | 실행 칸(`VerifyCellPlan`) |

### 3.2 예전 연결(조건 없는 케이스)
연결 스냅샷의 PKG(`link.package_of`)가 P와 같으면 케이스를 그대로(재연결 없이) 칸 컴파일에 넘긴다. 다르면 제외(code `legacy_package`, "조건 없는 예전 연결: 확정 PKG <A>에서만").
- **D3 뒤 이 경로 없음**(stage18d3 §5.1): 조건 없는 케이스는 조합 확정본에 연결돼 있으면 그 방법의 조합 `<m>--<P>`로 보고(§3.1 3행), 아니면 제외(code `no_condition`). `LEGACY_STATE`·`legacy_package`는 지웠다.

### 3.3 칸 컴파일 = 최적화 컴파일러 재사용(고정 파라미터 모델 1회)
`VerifyCompiler(registry, project, catalog, files, links, cards: CardSource)`.compile(study, profile) -> VerifyPlan, `.warnings`.
1. **설계안 매니페스트**(메모리, 저장 안 함):
   - baseline·material_cards = §2.1 결과.
   - 칸 케이스의 시편 `package_id`를 P로 바꾼 `specimens`.
   - 재연결 케이스로 바꾼 `cases`: `link.with_link(c, combo_id(m, P), status.recipe_hash)`, 다른 칸은 그대로.
   - 그래서 계획 PKG = 시편 PKG = 조합 PKG가 되어 `check_combo_compile`을 정상 통과한다.
2. **합성 레시피**: `RecipeSpec(1, "verify", 1, profile.profile_id, ProjectInputs(P, study.material_model, mesh_id), stages=())`.
   - mesh_id = 굽힘 방법의 `mesh_id`(조합 해시에 메쉬 해시가 들어 있다). 그 밖(CHIT·예전 연결)은 `study.mesh_id`. 일반형 `getattr(method, "mesh_id", None) or study.mesh_id`.
3. **설계안 컴파일 1회**(`case_ids=()`): 재료·PKG 검사만 하고, 오류면 §2.4다. 결과 계획의 `package`·`baseline`·`material_modes`·`raw_cards`가 `VerifyVariantPlan`이 된다.
4. **칸 컴파일**: `RecipeCompiler(registry, 설계안 매니페스트, catalog, files, links.services, card_reader=…).compile(recipe, profile, recipe_sha256="", mode="verify", case_ids=(c,))`.
   - 결과에서 케이스(`stages[0].cases[0]`), `mesh`, `rig_recipes`, `plugin_refs`를 쓴다.
   - 경고(`compiler.warnings`)는 미리보기 칸 경고로 보인다.
5. `RecipeCompiler` 변경(추가만):
   - 생성자 선택 인자 `card_reader: Callable[[str, str], tuple[CardEntry, str]] | None = None`. None이면 지금처럼 `read_project_card(files, …)`.
   - `mode` Literal에 `"verify"`를 더한다: 모델 행은 `model_only`처럼 만들고(567 조건 `mode in ("model_only", "verify")`), 관측·검증 행·피팅 경고는 만들지 않는다.
   - `RunPlan.mode` Literal에도 더하지만 verify `RunPlan`은 저장하지 않는다.
   - 굽힘 `check_compile`은 `scope.mode != "model_only"`일 때 확정본 불일치를 오류로 낸다(366-388의 두 `== "recipe"`를 바꿈). recipe·model_only 동작은 불변이다.
   - 미리보기의 `card_reader`는 같은 sha의 프로젝트 사본이 있으면 사본, 없으면 §2.2 원천을 읽는다. 제출은 §2.3 복사 뒤 사본만 읽는다(None).
6. **칸 지표 규칙**:
   - `metrics = default_metrics(test_id)`.
   - `failure_rule`·`stiffness_fraction` = `catalog.objective(TestKind.objective)`의 값(최적화와 같은 정의). 못 읽으면 `FailureRule()`·0.2.
   - 계획에 동결한다.
7. **시험 데이터**(있으면 비교, 없어도 됨):
   - `c.dataset_id`의 `meta.json`이 있으면 `observation = ArtifactRef(dataset_id, meta 경로, "dataset_meta", 1, sha)`(컴파일러 `observation_ref`와 같은 식).
   - 합성 데이터인데 프로필이 `synthetic_allowed`가 아니면 비교하되 note "가상 시험 데이터(예제)와 비교: 실제 시험값이 아님"(개정 2026-12-28). QC 실패 데이터는 비교하되 note "장비 QC 실패 데이터".
8. 비용: 칸마다 컴파일(메쉬 생성 없음)이다. 최대 200칸이면 미리보기도 수 초 안이어야 한다. 넘으면 `combo_status`를 (kind, m, P)별로 캐시한다.

### 3.4 실행할 칸이 0개
`submit`은 INVALID_INPUT("풀 칸이 없다", issues = 제외 사유)이다. 미리보기는 그대로 격자를 준다.

## 4. 실행 모드 `verify`
### 4.1 서비스·제출 — `application/verify_service.py`(새) `VerifyService`
생성자: `(registry, files, store: RunStore, catalog, projects: ProjectService, links: RecipeLinkService, clock, default_profile: str | None)`. bootstrap이 만들고 `App.verify: VerifyService | None = None`(추가 칸)에 단다.
- `load_study() -> VerifyStudy`: 파일이 없으면 기본값을 준다. 기본값 = 설계안 1개(`base`, "기본", 첫 PKG, 덮어쓰기 없음), 케이스 = 시험 레시피 연결 종류가 있는 3단계 케이스 전부(매니페스트 순).
- `check(study) -> tuple[Issue, ...]`: `study_issues` + 프로젝트 대조(알 수 없는 PKG·케이스·재료 모델·프로필, PKG에 없는 덮어쓰기 재료 키). 지운 PKG·케이스를 가리키는 저장 설정은 여기서 오류로 보인다(자동으로 지우지 않음).
- `save_study(study) -> VerifyStudy`: `check`에 오류가 있으면 INVALID_INPUT(쓰지 않음).
- `variant_materials(package_id, overrides) -> tuple[VariantMaterial, ...]`: 45f 표 ②(재료 키 | PKG 기본 | 이 설계안). 쓰기 없음. 카드를 못 읽으면 그 행 name = card_id, kind = "".
- `preview(study, profile_id=None) -> VerifyPreview`: 쓰기 없음.
  - `VerifyPreview(study_hash, profile_id, issues, variants: tuple[VariantRow], cases: tuple[CaseRow], cells: tuple[PreviewCell], runnable: int, excluded: int)`.
  - `PreviewCell(variant_id, case_id, runnable: bool, combo: str, combo_state: str, code: str, reason: str, warnings: tuple[str, ...])`.
  - `CaseRow(case_id, test_id, test_label, condition_id, load, dataset_id, has_data, metrics)`.
  - `VariantRow(variant_id, label, package_id, materials, error)`.
  - 구조 오류가 있으면 cells는 빈 값이고 issues만 준다.
- `submit(study, profile_id=None) -> RunId`, 순서:
  1. `check`(오류면 INVALID_INPUT, 쓰기 없음).
  2. `save_study`.
  3. 덮어쓰기 카드 사본(§2.3).
  4. 프로필 = 인자 → `study.profile_id` → 프로젝트 기본 → 프로그램 기본(없으면 INVALID_INPUT).
  5. 컴파일, 실행 칸 0이면 INVALID_INPUT.
  6. run_id(`run-<시각>-<6자>`, RunService와 같은 식).
  7. `write_verify_snapshot`.
  8. `store.create_run(run_id, plan.plan_hash(), content_hash({"study_hash", "project", "plan_hash"}), None)`.
  - 워커 기동은 지금처럼 호출자가 `run_service.ensure_worker()`(PR 64 코드 지문 교체 포함).
- 조회(§5.3): `runs()`, `grid(run_id)`, `result(run_id)`, `cell_curves(run_id, case_id)`, `cell_events(run_id, variant_id, case_id)`, `card_usage()`.

### 4.2 디스크 배치
```
verify/study.json                                  작업 중 설정(프로젝트에 하나)
runs/<run_id>/manifest.json                        {run_id, mode:"verify", study_hash, plan_hash, created_utc, app_build,
                                                    plugin_refs, profile_id, parent_run_id:null, recipe_id:"", recipe_path:"",
                                                    variants:n, cases:n, cells:n, excluded:n}
runs/<run_id>/snapshot/study.json                  {study, study_hash}
runs/<run_id>/snapshot/plan.json                   {plan_hash, plan: VerifyPlan}
runs/<run_id>/snapshot/inputs.json                 {project: ProjectManifest(제출 때), observations: [ArtifactRef…]}
runs/<run_id>/snapshot/execution_profile.json
runs/<run_id>/jobs/<variant_id>.<case_id>/attempt-<4자리>/   덱·솔버 출력·simulation_result.json(_Ledger)
runs/<run_id>/verify/cells/<variant_id>.<case_id>.json      VerifyCellResult(끝난 칸마다, §5.1)
runs/<run_id>/verify/curves/<variant_id>.<case_id>.csv      curve,x,y,x_unit,y_unit(S9 형식)
runs/<run_id>/verify/result.json                   VerifyRunResult(실행 끝·취소·실패 때 갱신)
runs/<run_id>/verify/metrics.csv                   variant_id,label,case_id,test_id,status,metric,unit,value,observed,diff_pct
```
- `job_id = <run_id>.<variant_id>.<case_id>`, RunStore 잡 행은 `stage_id = variant_id`, `candidate_id = None`. 사용자 ID에 `.`가 없어 나눌 수 있다. README §4 표에 이 행, §6.2 모드 표에 verify 행을 더한다.
- `results/frozen_result.json`은 쓰지 않는다 → 사전 승인·발행이 INVALID_STATE로 건너뛴다(bootstrap `after_run` 수정 없음).

### 4.3 스냅샷·계획 판독 — `_snapshot.py`
- `write_verify_snapshot(files, run_id, *, study, study_hash, plan, profile, project, created_utc)`.
- `load_any_plan(files, run_id, expect_hash) -> RunPlan | VerifyPlan`: 해시 확인 뒤 원본 dict `mode == "verify"`면 `decode(VerifyPlan)`.
- `load_plan`은 `load_any_plan`이 VerifyPlan이면 INVALID_STATE("가상검증 실행에는 최적화 계획이 없다")를 낸다. 기존 호출자(발행·승인·추가 탐색·모델 미리보기)는 그대로 거절된다.
- `load_verify_plan`은 RunPlan이면 INVALID_STATE.

### 4.4 worker 실행 — `RunExecutor`(pipeline.py) + `application/verify_run.py`(새)
`execute`는 `load_any_plan`을 쓰고 `isinstance(plan, VerifyPlan)`이면 `_run_verify(ctx, plan)`로 간다. pipeline 추가분은 80줄 안팎이고, 칸 조립·결과 계산은 `verify_run.py` 함수로 둔다(`verify_run` ↛ pipeline).
1. `RUN_STARTED detail="mode=verify[ resume]"`, `ctx.planned = len(plan.cells)`.
2. 설계안마다 첫 칸 앞에 `STAGE_STARTED(stage_id=variant_id, detail="재료 emc ← EMC_A(값 카드), die ← DIE_1, sub ← 직접 입력 …")`. 새 MessageCode는 없다.
3. `verify_run.build_cells(plan, registry, files, run_id, ledger.register) -> (requests, built, failed)`:
   - (variant, 메쉬 해시)별 `ModelBuilder(registry, variant.package, cell.mesh, plan.link_snapshots(), package_mesh_loader(files))`.
   - (variant, 속도)별 재료 `with_raw_cards(model.resolve(variant.baseline, variant.material_modes, material_rate(test)), variant.raw_cards)`.
   - 카드 컨텍스트 `case_card_context(_mid_card_context(solver_ref, variant.package), cell.case, plan.link_snapshots())`.
   - `EvalRequest(job_id, built, material, cctx, WorkspaceRef(f"runs/<id>/jobs/<v>.<c>"))`.
   - 모델·재료 조립 실패(MatfitError)는 그 칸만 실패다: `ledger.record(job_id, FAILED, 0, "", outcome=EvalOutcome(…, "failed", None, code, 0, "", detail=메시지))`.
4. `ledger.on_outcome` = 칸이 끝날 때마다 `verify/cells`·`verify/curves`를 쓰고 `ctx.done += 1`(표시용, 실패는 삼킴).
5. `outcomes = EvaluationRunner(comps, plan.profile, files, clock, heartbeat_sleep, ledger, should_cancel).run(requests)`. 한 번에 넣고 병렬 한도는 `profile.max_parallel_jobs`다.
6. 최종: 모든 칸의 `VerifyCellResult`를 다시 계산해 셀 파일·`result.json`·`metrics.csv`를 쓴다(결정적, 훅 결과를 덮어씀). 취소·실패 때도 먼저 쓴다.
7. 종료 판정:
   - cancelled 결과가 있으면 `_Cancelled` → CANCELLED.
   - `LICENSE_UNAVAILABLE` 실패가 있으면 `_RunFailed` → FAILED(재시도 가능).
   - 그 밖에 실행 칸이 모두 ok면 SUCCEEDED, 일부 ok면 COMPLETED_WITH_WARNINGS, ok 0이면 FAILED(error_code = 칸 순서상 첫 실패 코드).
   - 제외 칸은 상태에 영향이 없다. `approval_state`는 바꾸지 않는다('none' — 승인 대상 아님).
   - `RUN_FINISHED detail="ok a/n · 실패 b · 제외 e"`.
- 체크포인트를 쓰지 않는다(최적화기 상태 없음). 재개 = 잡 원장이다.

### 4.5 상태·취소·재개·동시 실행
- 상태는 RunStatus 그대로다: queued → running/waiting_license → succeeded | completed_with_warnings | failed | cancelled, worker 장애 → interrupted(lease 만료 시 자동 재claim). awaiting_lock·gate_blocked는 없다.
- 취소 = `RunService.cancel`(그대로). 실행 중 잡은 실행기가 멈추고, 끝난 칸 파일은 남는다.
- 재개 = `RunService.resume`에 verify 분기를 더한다(`run_mode == "verify"`): `interrupted`, `failed`(코드 무관 — 예전 worker가 계획을 못 읽은 실패 포함), `cancelled`, `completed_with_warnings`면 `requeue`, `succeeded`면 INVALID_STATE("다시 풀 칸이 없다"), 대기·실행 중이면 INVALID_STATE. 최적화 실행의 재개 규칙은 불변이다.
  - 재개하면 같은 동결 계획으로 다시 돈다.
  - `finished` 칸은 `_Ledger.reusable`로 그대로 쓴다(JOB_REUSED, 솔버 제출 없음). 실패·취소·미실행 칸만 다시 푼다(시도 번호 이어짐).
  - `result.json`을 다시 쓴다. 바이트는 처음부터 끊김 없이 돈 실행과 같다.
- 동시 실행: worker는 지금처럼 프로젝트당 한 실행씩 생성 순으로 처리한다(최적화와 같은 줄). 실행 안 칸 병렬은 프로필 `max_parallel_jobs`. GPU 프로필도 쓸 수 있고 LS-DYNA 교차 검증은 하지 않는다.

### 4.6 RunService 호환(추가만)
- `run_mode(run_id) -> str`: `manifest.json`의 mode, 못 읽으면 "".
- `stage_table`(verify) → `()`.
- `runs_using_snapshot`은 `load_any_plan`을 쓴다: 끝나지 않은 verify 실행이 CHIT 확정본을 쓰면 레시피 삭제를 거절한다.
- `list_runs`·`status`·`events`·`cancel`은 그대로이고 verify 실행도 나온다. V2는 `run_mode`로 [최적화 | 가상검증] 목록을 나눈다.
- 기존 화면은 V1에서 고치지 않는다(V1에는 verify 실행을 만드는 화면 경로가 없다).

## 5. 결과·조회
### 5.1 칸 결과 `VerifyCellResult`(`verify_run.py`)
```
variant_id, case_id, test_id, status: "ok"|"failed"|"cancelled"|"not_run", error_code: str|None, detail: str,
combo: str, model_id: str|None, primary_curve: str|None,
metrics: tuple[(이름, 값|None)], observed: tuple[(이름, 값|None)] = (), diff_pct: tuple[(이름, 값|None)] = (),
dataset_id: str|None = None, note: str = "", curve_file: str|None = None, curve_sha256: str|None = None
```
- 계산 규칙:
  - 주 곡선 = `result.curve(built.profile.curve)`.
  - x가 변위면 `metric_summary(곡선, built.geometry.flexure, cell.failure_rule, cell.stiffness_fraction)`, 시간이면 `impact_features`.
  - 값 = `feature_value`. 시험 데이터는 `load_observation(files, obs.path, obs.sha256).target`에 같은 계산을 한다.
  - 차이 = `diff_pct`.
  - 지표 계산 실패는 그 값만 None이다(note에 이유).
- 시험 데이터 sha가 제출 뒤 바뀌었으면 비교하지 않는다(note "시험 데이터가 제출 뒤 바뀌어 비교하지 않음").
- `curve_file`은 실행 폴더 기준 상대 경로다(run_id 없음). 시도 횟수·재사용 여부·시각은 넣지 않는다.

### 5.2 `verify/result.json` = `VerifyRunResult`
```
{schema:1, plan_hash, study_hash, profile_id, solver_ref, demo,
 variants:[{variant_id, label, package_id, package_geometry_hash, materials:[VariantMaterial…], error}],
 cases:[{case_id, test_id, condition_id, dataset_id, metrics:[…], units:[…]}],
 cells:[VerifyCellResult… 설계안 순 × 케이스 순, 실행 칸만], excluded:[CellExclusion…],
 counts:{planned, ok, failed, cancelled, not_run, excluded}}
```
- 쓴 카드(card_id·sha256·이름·kind·출처)와 칸별 확정본(`combo`)이 결과에 남는다.
- `demo` = Mock 솔버 또는 합성 데이터.

### 5.3 V2가 부를 조회 API(`VerifyService`, 모두 읽기)
- `runs() -> tuple[VerifyRunRow, ...]`: `store.list_runs()` 중 `run_mode == "verify"`만, 제출 순.
  - `VerifyRunRow(run_id, status, created_utc, done, planned, n_variants, n_cases, excluded, profile_id)` — 45g 목록 "3 × 3 (제외 1)".
- `grid(run_id) -> VerifyGrid(run_id, status, done, planned, variants, cases, cells: tuple[CellState, ...])`. 실행 중에도 쓴다.
  - `CellState(variant_id, case_id, state, headline: (지표, 값)|None, error_code, reason, attempt, job_id)`.
  - state 우선순위: 계획 제외 → `excluded`, 칸 결과 파일 → `ok`·`failed`, RunStore 잡 행 → `running`(starting·running·queued·unknown)·`waiting_license`·`failed`·`cancelled`, 잡 행 없음 → 실행이 종료 상태면 `not_run`, 아니면 `pending`.
  - headline = 시험 종류 첫 지표(굽힘 최대 하중, 충격 최대 힘).
- `result(run_id) -> VerifyRunResult | None`.
- `cell_curves(run_id, case_id) -> tuple[CellCurve, ...]`: 그 케이스의 ok 칸 주 곡선(설계안 label 포함) + 시험 데이터 target(있고 sha가 맞으면 `variant_id=""`, `source="observed"`). `CellCurve(variant_id, label, source, x: ndarray, y, x_kind, x_unit, y_unit)`. 45h 겹쳐 그리기용이다.
- `cell_events(run_id, variant_id, case_id) -> tuple[RunEvent, ...]`: 그 job_id 이벤트 + 그 설계안 `STAGE_STARTED`. 45g 잡 로그용이다.
- `card_usage() -> dict[card_id, tuple[str, ...]]`: 저장 설정에서 그 카드를 덮어쓰기로 쓰는 설계안 label. 1번 라이브러리 '가상검증' 열(단계 18 §9.6에서 미룬 것)용이다.

## 6. 오류·경계
- 구조 오류는 제출을 막는다(INVALID_INPUT/NOT_FOUND, issues path): 설계안·케이스 없음, ID·label 형식·중복, 알 수 없는 PKG·케이스·재료 모델·프로필·솔버, 덮어쓰기 재료 키가 설계안 PKG에 없음, 200칸 초과, 실행 칸 0.
- 막지 않는 것(제외·보고): 조합 미확정·재확정 필요, 조건 없음·예전 연결 PKG 다름, 연결 없는 시험, 칸 컴파일 오류(메쉬 설정 다름·방향 다름·블록/가져온 PKG 미지원 시험·솔버 미지원 시험), 카드 없음·손상·단위계(설계안 전체).
- 실행 중 칸 실패(그 칸만): 모델 조립 실패(MESH_INVALID 등), NUMERICAL_FAILURE, OUTPUT_MISSING, 시도를 다 쓴 SOLVER_TIMEOUT, 원본 카드 Mock `hint.e` 없음.
- 같은 PKG·같은 재료의 두 설계안은 허용한다(같은 결과).
- 제출 뒤 편집은 지난 실행에 영향이 없다: PKG 형상·기본 카드·기준값·케이스 하중·라이브러리 숨김·이름 바꾸기 모두 동결 계획이 막는다.
  - 예외 1: 시험 데이터 sha가 바뀌면 비교만 생략한다.
  - 예외 2: CHIT 확정본 폴더를 끝난 실행 뒤 지우고 재개하면 그 칸은 NOT_FOUND로 실패한다(끝나지 않은 실행이 쓰는 동안은 삭제 거절).
  - 예외 3: 가져온 PKG 원본 메쉬 파일은 최적화와 같이 실행 때 읽는다.
- 예전 worker(V1 이전 코드)가 verify 실행을 잡으면 계획 판독 오류로 FAILED가 된다. `ensure_worker`의 코드 지문 교체 뒤 재개하면 된다(failed 코드 무관 재개 허용 이유).
- 라이브러리가 연결되지 않은 App(`projects.material_cards is None`)이면 덮어쓰기는 프로젝트 사본이 있을 때만 된다. 없으면 설계안 제외("재료카드 라이브러리가 연결되지 않았다").
- 경로 안전: variant_id·case_id는 ID 정규식이고 card_id는 `mc-<12자>`라 폴더 이름으로 안전하다. study.json은 프로젝트 루트 안 고정 경로다.

## 7. 필수 테스트(Mock 솔버·합성 카드만, 실제 LS-DYNA 없음)
프로젝트: `tests/integration/test_recipe_combos.py`처럼 템플릿 `chit_impact` + 두 번째 PKG를 둔다. 굽힘 방법 1개(조건 2) + CHIT 방법 1개, 조합 일부만 확정, 케이스 일부에 데이터셋, 합성 값·원본 카드(`tests/fixtures/material_card_files.py` 형식)를 쓴다. 파일 `tests/unit/test_verify_study.py`, `tests/integration/test_verify_run.py`.
1. 단위:
   - study.json 왕복, OMIT 기본값 생략, `study_hash` 안정.
   - `study_issues` 각 규칙, 200칸 한도.
   - `default_metrics`(굽힘·충격·모르는 시험), `diff_pct`(0·None).
   - `apply_card_values`·`card_link` = `ProjectService.apply_material_card` 결과(값·원본).
2. 미리보기:
   - 3설계안(기본 PKG A / A + emc 값 카드 덮어쓰기 / PKG B) × 케이스 3(굽힘 2·CHIT 1, B의 CHIT 조합 미확정) → 제외 1칸·사유·code `combo`, runnable 수, 칸 경고.
   - 프로젝트 트리(경로·sha·mtime) 불변 — 덮어쓰기 카드가 사본에 없어도.
3. 제출·실행(`worker.run_once`):
   - SUCCEEDED, `approval_state == "none"`, `result.json` 칸·제외·카드(card_id·sha·출처)·combo 기록.
   - 덮어쓰기 설계안의 지표가 기본과 다르다(Mock은 E에 반응).
   - project.json 바이트 불변, 덮어쓰기 카드 사본 생성, `verify/study.json` 저장.
4. 동결:
   - 제출 뒤 실행 전에 PKG 층 두께·기본 카드·기준값을 바꾸고 라이브러리 카드를 숨긴다 → 결과가 편집 없는 대조 실행과 `result.json` 바이트 동일.
5. 원본 카드 덮어쓰기:
   - LS-DYNA 덱 빌더로 그 칸 덱만 생성(풀이 없음) → MID·곡선 ID 바꿈(단계 18 규칙).
   - Mock은 `hint.e`로 풀린다. `hint.e` 없는 원본 카드 → 그 칸 실패.
6. 카드 문제:
   - 라이브러리에도 사본에도 없는 card_id → 그 설계안 전부 제외(code `card`), 나머지 실행.
   - 숨긴 카드 → 실행 + 미리보기 경고.
   - 손상 사본은 제출 때 라이브러리에서 고쳐 씀.
7. 시험 데이터·혼합: 데이터 있는 굽힘 칸은 observed·diff_pct, 없는 CHIT 칸은 빈 값. 합성 데이터 + 비합성 프로필 → note.
8. 실패 격리: `MockOptions.fail_jobs`로 한 칸 NUMERICAL_FAILURE → COMPLETED_WITH_WARNINGS. bootstrap `after_run`이 예외 없이 지나가고 `publish/`·승인 파일이 없다. 모든 칸 실패 → FAILED.
9. 재개:
   - `crash_after_jobs` 중단 → 재claim·재개 → 끝난 칸 JOB_REUSED(제출 횟수로 확인), `result.json` = 대조 실행 바이트.
   - COMPLETED_WITH_WARNINGS를 실패 주입 없는 App으로 재개 → 실패 칸만 다시 제출, SUCCEEDED.
   - SUCCEEDED 재개 → INVALID_STATE. 최적화 실행 재개 규칙 불변.
10. 취소: `on_submit` 훅에서 취소 → CANCELLED, 끝난 칸 파일 유지, grid `not_run`/`cancelled` → 재개로 완료. 라이선스 재시도 초과 → FAILED(LICENSE_UNAVAILABLE) → 재개.
11. 조회: `runs()`에는 verify만 나온다. `grid` — 실행 중 일부 완료 상태(훅으로 쓴 칸 파일)와 종료 후 상태. `cell_curves`에 observed 포함. `run_mode`, `card_usage`.
12. RunService 호환:
    - `stage_table(verify) == ()`.
    - 끝나지 않은 verify 실행이 쓰는 CHIT 확정본 삭제 거절(`runs_using_snapshot`).
    - 발행·승인·`continue_stages`·`model_preview` → INVALID_STATE.
    - 컴파일러 `mode="verify"`: 조건이 확정본과 다른 굽힘 케이스는 오류(제외), `model_only`는 지금처럼 경고.
13. 바이트 불변:
    - 기존 골든(`recipe_link_parity.json`, 레거시 굽힘·CHIT 덱, test_determinism, test_snapshot_plan) 무수정 통과.
    - 같은 프로젝트의 recipe·model_only `plan_hash`가 이 PR 전후 같다(main 3c9d7c9에서 계산한 값을 고정 값으로 둔다).
    - "기본" 설계안의 굽힘·CHIT 칸 덱(LS-DYNA 덱 빌더, main + includes)이 같은 PKG·케이스 model_only 덱과 바이트 동일.
14. 층·독립성:
    - `tests/unit/test_layering.py` 통과.
    - `test_module_independence.py`에 추가: `verify_plan`·`verify_run`·`verify_service` ↛ `virtual_test_service`·`pipeline`(pipeline → verify_run만 허용). `virtual_test_service` ↛ `verify_*`.
15. 전체: unit·integration·ui 기존 실패 외 0.

## 8. 범위 밖·미결
### 8.1 범위 밖
- **화면(V2)**: 4·5·6 하위 탭 [최적화 | 가상검증](45f·45g·45h), 5·6번 기존 목록에서 verify 숨기기(`run_mode`), '리포트 열기' HTML(`render_verify`), 1번 라이브러리 '가상검증' 열.
- **CLI**: 만들지 않는다. 사용자는 화면만 쓰고("CLI만은 별로", 12-15), V2가 바로 이어진다. 시험은 서비스 API로 하고, cli.py(PR 84·E와 겹치지 않게)를 건드리지 않는다.
- **S9 처리**: 고치지 않는다(`virtual_test_service.py`·6번 '설계안 비교 카드'·`design_studies/` 그대로). V2에서 화면을 없앤다.
  - V1이 S9에서 이어 받는 것: 설계안 × 케이스·설계안별 PKG·실패 격리 개념, 카드 교체 규칙, 지표 계산 함수, 곡선 CSV 형식.
  - V1이 대신하는 것: 손으로 쓰는 study.json, 화면 스레드 실행(RunStore·재개 없음), 프로젝트 `library/materials` 카드 원천, 스터디당 시험 1종·메쉬 1개, `design_studies/<id>/` 결과 폴더.
- 그 밖에 하지 않는 것: 여러 이름 붙은 스터디, 설계안별 "직접 입력" 값 덮어쓰기, verify 칸 모델 미리보기, GPU 프로필 LS-DYNA 교차 검증, 최적화 잡 결과 재사용, 파라미터 스윕.

### 8.2 결정(결과가 달라지는 것 — 권장 기본값으로 확정, V1 구현)
1. 결정: "기본" 재료 = 프로젝트 **기준값**(2단계에서 고친 "수정됨" 값 포함, 최적화 출발점과 같음) — 카드 원래 값이 아님. 카드 원래 값을 보려면 같은 카드를 덮어쓰기로 고른 설계안을 둔다.
2. 결정: 지표 정의(초기 강성 구간·파손 판정) = 시험 종류의 목적함수 프로필 값(`bending_stiffness_v1` 등, 최적화와 같음). S9처럼 0.2·기본 FailureRule로 고정하지 않는다.
3. 결정: 조건 없는 예전(v1식) 연결 케이스 = 연결된 확정본의 PKG와 같은 설계안에서만 실행하고 다른 PKG는 제외. D3(v1→v2 변환) 뒤에는 이 경우가 없어진다.

## 9. 파일·PR 메모
- 새 파일:
  - `domain/verify.py`
  - `application/verify_plan.py`
  - `application/verify_run.py`
  - `application/verify_service.py`
  - 테스트 2개
- 고치는 파일(추가만):
  - `application/_snapshot.py`(verify 쓰기·판독, `load_plan` 거절).
  - `application/pipeline.py`(분기 + `_run_verify`).
  - `application/run_service.py`(`run_mode`·resume 분기·stage_table·runs_using_snapshot).
  - `application/recipe_compiler.py`(`card_reader` 인자, `"verify"` 모드 조건 1곳) — PR 84와 같은 파일이라 그 줄 밖은 건드리지 않는다.
  - `application/bend_recipes.py`(모드 조건 2곳).
  - `application/recipe_links.py`(`combo_status` 공개 메서드).
  - `application/material_card_library.py`(`apply_card_values`·`card_link`·`copy_project_card`).
  - `bootstrap.py`(`VerifyService` 조립·`App.verify` 칸).
  - `docs/contracts/README.md`(§4 job_id 행, §6.2 모드 표 행, §6.3 독립성).
- `project_service.py`·`cli.py`·`ui/`·`virtual_test_service.py`는 고치지 않는다.
- 권장 순서: domain/verify → 카드 도우미 → 컴파일러 모드 → verify_plan(미리보기) → 스냅샷·제출 → pipeline 실행 → 결과·조회 → RunService 호환 → 바이트 불변 시험.

## 10. § 보완(V1 구현에서 정한 것 — 코드 기준)
- 독립성: `pipeline.py`는 verify 모듈 중 `verify_run`만 import한다(`VerifyPlan`은 `verify_run`이 다시 내보낸다). `run_service.py`·`_snapshot.py`는 `verify_plan`을 import한다(계획 판독).
- 미리보기:
  - 예전 연결 칸(§3.2)의 `combo_state`는 "예전 연결"이다(D3 뒤 이 칸 없음).
  - 실행 칸의 note(합성 데이터·장비 QC 실패)는 `PreviewCell.warnings` 끝에 붙는다.
  - 구조 오류가 있으면 cells뿐 아니라 variants·cases도 빈 값이다.
- `check`는 메쉬(`catalog.mesh(study.mesh_id)`)·프로필의 솔버 등록도 본다. 알 수 없는 PKG·케이스·재료 모델·메쉬·프로필은 NOT_FOUND Issue, 그 밖은 INVALID_INPUT Issue다.
- `save_study`·`submit`은 `normalized`(label 앞뒤 공백 제거, 덮어쓰기 재료 키 정렬)한 설정을 저장·해시한다.
- 제출 때 사본 복사(§2.3)가 실패한 카드는 그 오류를 설계안 제외 사유(code `card`)로 남기고 제출은 계속한다. 제출 컴파일의 카드 판독기는 프로젝트 사본만 읽는다(`card_reader=None`과 같은 동작).
- 제출은 최적화 계획·덱이 해시하는 것을 바꾸지 않는다: 온전한 사본(`read_project_card` 통과 = card.k sha가 라이브러리 sha, card.json 판독·ID·sha 일치)은 쓰지 않는다(라이브러리에서 바꾼 이름·메모·숨김이 사본에 안 들어간다 — 원본 카드 이름은 계획 해시에 들어간다). 손상만 고친다: card.k는 없거나 sha가 다를 때, card.json은 없거나 판독·ID·sha가 안 맞을 때 라이브러리 바이트로 쓴다.
- 2. 모델 › PKG [적용]·[PKG 저장](`ProjectService.apply_material_card`, 바뀐 연결만)은 사용자 명시 동작이라 사본 card.json을 늘 라이브러리 바이트로 쓴다: 라이브러리 이름 변경은 그때 사본에 들어간다(같은 카드를 쓰는 다른 재료 키·이후 가상검증 결과에도). 가상검증 제출은 이 동작을 하지 않는다.
- 미리보기 덮어쓰기 카드 이름: 같은 sha의 온전한 사본이 있으면 사본 이름이다(제출 결과·PKG 기본 행과 같음). 숨김 경고는 라이브러리 숨김을 본다.
- `RunService.submit`(`_compile`)은 mode가 recipe·model_only가 아니면 맨 앞에서 INVALID_INPUT(아무것도 쓰지 않음, issue path `mode`). 가상검증은 `VerifyService.submit`만.
- `load_plan`은 원본 dict `mode == "verify"`면 판독 전에 INVALID_STATE를 낸다(읽을 수 없는 verify 계획 포함). 발행은 `manifest.json` mode가 verify면 계획을 읽지 않고 INVALID_STATE다. 그래서 verify 실행이 어떻게 끝나도 worker `after_run`이 예외 없이 건너뛴다(`--once` traceback 없음). 상태·재개 규칙은 그대로다.
- 칸 결과:
  - 이번 실행에서 제출되지 않고 취소된 칸(시도 0)은 `not_run`, 제출 뒤 취소된 칸은 `cancelled`다.
  - 실패 `detail`에서 `runs/<run_id>/`와 run_id를 뺀다(결과 바이트 결정성).
  - 지표를 계산할 수 없는 값(예: 강성 구간 점 부족)은 None이고 note가 없다. note는 계산 오류(MatfitError)일 때만 붙는다.
  - `demo` = 솔버가 `mock*`이거나 비교한 시험 데이터 중 합성 데이터가 있음. 비교한 칸 = ok이고 시험 데이터 지표(`observed`)가 있는 칸(실패·취소 칸의 데이터는 보지 않는다).
  - 곡선 CSV는 csv 규칙으로 쓴다: 쉼표·따옴표·줄바꿈이 있는 곡선 이름만 따옴표로 감싸고, 보통 이름은 예전 바이트 그대로다.
- 격자(`grid`):
  - 제외 칸의 `error_code`는 제외 code(`combo` 등)이고 실패 칸은 솔버 오류 코드다.
  - 끝나지 않은 실행에서 다시 도는 잡 행(starting·running·queued·unknown·waiting_license)은 예전 칸 결과 파일보다 먼저 본다(재개 중 표시).
  - 칸 결과 파일은 ok·failed일 때만 쓴다(칸 훅·최종 `finish` 모두). 취소·미실행 칸은 `result.json`에만 있고, 이전 시도의 칸 파일이 있으면 그대로 둔다. 잡 행이 finished인데 파일이 없으면 ok다.
  - 잡 행이 cancelled면 칸 파일보다 먼저 본다(재개한 실패 칸을 실행 중 취소하면 이전 failed 파일이 남아 있다).
  - 끝난 실행은 result.json 우선(19b §6): 계획 해시가 맞는 `verify/result.json`의 칸 status·지표·오류가 칸 상태다(잡 행·예전 칸 파일은 보지 않는다). 결과 칸이 없는데 잡 행이 진행 상태면 취소된 실행은 cancelled, 아니면 not_run이다.
  - `VerifyGrid.done`은 ok·failed 칸 수다. `runs()`의 done은 RunStore 진행 수(최대 planned)다.
- 실행: `STAGE_STARTED`는 실행 칸이 있는 설계안마다 평가 전에 한 번에 낸다(한 번의 `EvaluationRunner.run`). 모두 실패한 실행의 `RUN_FINISHED` detail도 "ok a/n · 실패 b · 제외 e"다.
- `runs_using_snapshot`의 "끝나지 않은 실행"은 최적화와 같은 규칙이다(종료가 아니거나 재시도 가능 실패). 끝난 verify 실행 뒤 확정본을 지우고 재개하면 §6 예외 2대로 그 칸이 실패한다.
- §7-5 "hint.e 없는 원본 카드"는 곡선 참조 없는 모르는 키워드 합성 카드로 시험한다(`*MAT_ORTHOTROPIC_ELASTIC`은 판독기가 EA를 hint e로 넣는다).
