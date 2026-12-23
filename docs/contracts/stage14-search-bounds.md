# 단계 14 — 초기값 기준 탐색 범위

PKG 재료 물성 표의 초기값(기준값, `baseline`)에서 탐색 범위를 자동으로 정하고, 최적화 스터디는 그 범위에서 초기값부터 탐색한다.

## 1. 범위 규칙 (`domain/search_bounds.py`)
| 순서 | 조건 | 범위 | 눈금 | 출처 |
|---|---|---|---|---|
| 1 | 사용자 지정 범위가 있다 | 그 범위 | 예전 규칙(하한 > 0, 상한/하한 ≥ 10이면 log) | `manual` |
| 2 | 초기값이 없다 | 재료 모델 하드 범위 | 예전 규칙 | `model` |
| 3 | `bound_rule = ratio`(기본), 초기값 > 0 | 초기값 × [0.5, 2] | log | `auto` |
| 4 | `bound_rule = fraction`(Swift 몫 α) | 초기값 ± 0.3 | 선형 | `auto` |
| 5 | ratio인데 초기값 ≤ 0(예: Etan 0) | 재료 모델 하드 범위 | 예전 규칙 | `model` |

- 자동 범위는 모델 하드 범위(물리 한계, 예: ν ≤ 0.49)로 자른다. 단계 17부터는 유효 한계(모델 ∩ 사용자 절대 한계, [stage17-search-limits.md](stage17-search-limits.md))로 자른다.
- 초기값 = 기준값. 없으면 `ParameterSpec.initial_from`(값이 없을 때 모델이 대신 쓰는 파라미터, `dynamic_e ← static_e`), 그것도 없으면 `ParameterSpec.default`.
- 검사(`check_bounds`, 컴파일 오류): 하한 < 상한, 모델 하드 범위 안, 초기값이 범위 안. 사용자 지정 범위가 초기값을 벗어나면 실행 전에 막는다.

## 2. 저장 (`ProjectManifest`)
- `search_bounds` = 사용자 지정 범위만. `bounds_auto: bool`(OMIT_DEFAULT): True면 새 규칙.
- 예전 프로젝트(`bounds_auto` 없음)의 `search_bounds`는 템플릿 고정 범위였으므로 무시하고 자동 범위를 쓴다. [PKG 저장](`set_search_bounds`)이 `bounds_auto=True`로 바꾸고 고정 범위를 버린다(2026-12-14 사용자 결정).
- 새 프로젝트·템플릿은 `search_bounds=()`, `bounds_auto=True`.

## 3. 탐색 공간 (`SearchSpace`)
새 필드(모두 OMIT_DEFAULT, 비면 예전 계획·상태와 해시 동일): `initial`(차원별 초기값; 초기값이 없는 키는 범위 중심), `log_scale`(차원별 눈금), `sources`(auto|manual|model).
- `lhs_search@1`, `adaptive_lhs@1`, `adaptive_lhs@2`: `initial`이 있으면 첫 후보(c0001) = 초기값 점(나머지는 LHS). `log_scale`이 있으면 그 눈금으로 표본·적응(×0.5~×2 log 상자의 중심 = 초기값).
- `initial`·`log_scale`이 없는 예전 공간은 표본이 비트 동일하다(재개 가능).

## 4. 기록
- 동결 계획(`runs/<id>/snapshot/plan.json`)의 단계 `search`에 키별 초기값·하한·상한·눈금·출처.
- 리포트 단계 카드에 "탐색 범위" 표(key, unit, 초기값, 하한, 상한, 출처, 눈금).

## 5. GUI
- 2. 모델 > PKG 재료 물성 표 아래 "탐색 범위" 표: 탐색할 수 있는 계수(고정 물성·탄성 모드 재료 제외)마다 초기값·하한·상한·범위. 초기값을 고치면 바로 따라 바뀐다. 하한·상한을 고치면 사용자 지정(굵게), 두 칸을 비우면 자동(한 칸만 비우면 그 칸이 자동 값, 이어서 나머지 칸을 비우면 자동). [PKG 저장] 때 함께 저장, 오류면 저장하지 않는다.
- 4. 최적화 피팅 키 목록은 실제 범위와 출처를 보여 준다.

## 6. 필수 테스트
`tests/unit/test_auto_bounds.py`(규칙·초기점·log 중심·예전 공간 비트 동일), `tests/integration/test_search_bounds.py`(예전 프로젝트 이관, 초기값 이동, 범위 밖 초기값 오류, 템플릿, 계획·리포트 기록), `tests/ui/test_material_table.py`(표 연동·저장·자동 복귀·저장 차단).
