# 시험 종류 설명서(TestKind)

상태: 확정(2026-12-14). 목적: 새 시험(예: 단축 인장, 압축)을 더할 때 목록·이름·기본값을 여러 파일에서 복사·수정하지 않게 한다.
위치: `src/ap_pkg_matfit/domain/test_kinds.py`. 시험 플러그인(`TestDefinition`)은 검증·셋업·지표를, 설명서는 "어디에 어떤 이름으로 보이고 무엇이 기본값인가"를 가진다.

## 1. 필드

| 필드 | 뜻 | 읽는 곳 |
| --- | --- | --- |
| `test_id` | `<계열>.<이름>@<버전>`, 플러그인 `test_ref`와 같다 | 전부 |
| `label` | 표시 이름 | 3번 케이스 표·추가 콤보 |
| `model_tab`, `model_tab_label` | 2. 모델 하위 탭 키·이름(여러 시험이 한 탭을 나눠 쓴다) | 모델 탭 목록, [+ 시험], `infer_tests`, `enable_test` |
| `jig_kind`, `default_jig` | `JigProfile.kind`, 새 케이스 지그 프로필 | 새 케이스, `apply_auto_end_time` |
| `x_axis` | `displacement`/`time` | 데이터 등록 기본 x, 종료 시간 전 관측 x 검사 |
| `rate` | `static`/`dynamic` | `material_rate`(static_e/dynamic_e), 피팅 키 경고 규칙, 충격체 허용 |
| `load_defaults` | 새 케이스 `load`(키 정렬) | 3번 [추가] |
| `end_time` | 종료 시간 공식 `(x_first, x_last, v, gap) → t` | `auto_end_time_s` |
| `curve_label` | 진행 그림 Stage 부제 | `run_data.test_label` |
| `fit_keys` | 기본 체크 제안 `(항상, 기준값이 있으면)` | 4번 피팅 키 창 |
| `objective`, `gate_profile` | 4번 새 Stage 기본 | 4번 Stage 표 |
| `role_metric` | 역할 기반 검증 비교 지표 | 컴파일러 `role.<test_id>` 세트 |
| `input_panel` | 2단계 입력 화면: `"jig"` = 공용 지그·하중 편집기, 그 밖 = 전용 패널(`"chit"`) | 하중 표 필터 |
| `jig_title`, `jig_fields` | 공용 지그 편집기 묶음 제목·덮어쓰기 칸 | `JigEditor` |
| `placement`, `elastic_jig`, `impactor` | 굽힘선·스팬 이동 / 지그 탄성 재질 / 충격체 칸 허용 | `validate_case`, `set_jig_materials`, `JigEditor` |
| `legacy` | 예전 프로젝트용(읽기·실행 그대로, 새 프로젝트·템플릿·[+ 시험]에서 숨김) | `model_tabs()`, 템플릿 검사 |
| `recipe_link` | 시험 레시피 연결 종류 `"bend"`/`"rig"`/None(자리표시) | 3번 레시피 상태 열, 새 CHIT 케이스 |

카탈로그 `TEST_KINDS`(등록 순서 = 화면 순서, 첫 설명서 = 기본 시험): `ids()`, `all()`, `get`/`require`, `match`(정확히 → 같은 계열),
`resolve`(match → 기본 시험), `by_jig_kind`, `model_tabs(include_legacy)`, `model_tab_of`, `input_panel`. 같은 설명서 재등록은 무시,
같은 ID 다른 설명서는 `REGISTRY_CONFLICT`. bootstrap은 플러그인 `kind`를 플러그인과 함께 등록한다(`_register_test`).
솔버 지원 목록(`mock@1`·`lsdyna@1` `capabilities().tests`) = 등록된 시험 전체.

기본 4종: `bending.3point@1`, `bending.4point@1`, `impact.compact@1`(legacy), `impact.chit@1`.

## 2. 새 시험 더하기

1. `domain/test_kinds.py`: `TestKind` 하나를 만들고 `BUILTIN_TEST_KINDS`에 더한다.
2. `plugins/test_types/<이름>.py`: 플러그인(`kind = <설명서>`, `test_ref = kind.test_id`, 지그 프로필, 검증·셋업·지표).
3. `bootstrap.build_registry`: 플러그인을 시험 튜플에 더한다.

여기까지로 3번 목록·4번 콤보·[+ 시험]·모델 하위 탭(전용 패널 전에는 안내 자리 탭)·솔버 지원 목록·종료 시간·기본값이 따라온다
(`tests/ui/test_test_kinds_ui.py`가 가짜 `tension.uniaxial@1`로 확인).

## 3. 시험마다 꼭 따로 만들어야 하는 것

- 형상·메쉬: `domain/geometry.py`(`build_geometry`의 지그 종류 분기), `domain/mesh.py`, CHIT는 `application/evaluations.py` 조립 경로.
- 덱 작성기: `infrastructure/solvers/lsdyna/deck.py`(지그 종류 분기), Mock 응답 `infrastructure/solvers/mock.py`(`_respond`).
- 출력 매핑: `deck.py`·`mock.py`의 채널 매핑(`_output_mapping`/`_mapping`).
- 지표: 플러그인 `profile()`의 곡선·지표.
- 2단계 입력 패널: 공용 지그 편집기로 모자라면 전용 패널과 모델 탭 연결(`ui/pages/model_page.py`의 `panels`).

## 4. 아직 시험 ID로 분기하는 곳(다음 단계)

- 시험 레시피 연결(`recipe_link` 자리표시를 쓸 단계): `application/virtual_test_service.py`·`evaluations.py`·`publish_service.py`·
  `rig_recipes.py`·`recipe_compiler.py`의 `CHIT_TEST_ID`·`BEND_TESTS`, `project_service.link_rig_recipe`·`link_bend_recipe`·
  `apply_auto_end_time`의 CHIT 팁 간극, `domain/tests.validate_case`의 굽힘 레시피 검사, `ui/chit_model.py`·`bend_recipe_panel.py`.
- 가져온 패키지 지원 시험 `domain/geometry.IMPORTED_TESTS`.
- 모델 탭 패널 연결(`model_page.py`의 `panels`·`bend_tab_index`/`impact_tab_index`), CHIT·굽힘 전용 패널 안의 시험 ID.
- 템플릿(`application/project_templates.py`)은 시험별 내용이라 그대로 둔다(legacy 시험을 쓰지 않는지만 시험이 확인).
