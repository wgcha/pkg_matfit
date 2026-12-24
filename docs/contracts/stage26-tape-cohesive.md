# 단계 26 — 테이프 cohesive 재료 (T1)

2026-12-23 사용자 승인("정적까지 시작 (T1·T2)"). 점착 테이프를 cohesive 요소 한 겹으로 풀기 위한 재료 파라미터·LS-DYNA `*MAT_240` 카드·카탈로그 초기값·요소 1개 확인 덱. 시편·시험(DCB·ENF)은 T2, 고속(듀폰)은 T3, PKG 테이프 층 적용은 T4다.

T1에서 하지 않는 것: PKG 층 모드에 "cohesive" 추가(`LAYER_MATERIAL_MODES` 불변), 화면 변경, 시험·메쉬·목적함수, `*MAT_240` 값 카드 가져오기(지금처럼 원본 카드), GPU Dyna 지원. 저장소는 공개다 — 사내 테이프 값·치수·제품 이름을 넣지 않는다(공개 자료와 일반 예시 값만).

## 1. 구조 결정: 새 모델이 아니라 `plastic_erosion@1`의 새 모드

한 계획의 재료 모델 참조는 하나이고(`project_inputs.material_model`), 테이프 시험 덱에는 피착재(탄성·탄소성)와 테이프(cohesive)가 함께 들어간다. 그래서 별도 모델을 등록하지 않고 재료별 모드 `"cohesive"`를 더한다(경화식 계수를 더한 단계 12와 같은 방식). `model_ref`·`schema_version`은 그대로다.

기존 프로젝트의 해시: 덱·카드·Lock 해시는 불변이다. 계획 해시는 재료 계열을 지정하지 않은 프로젝트에서 불변이고, 재료 계열을 지정한 프로젝트에서는 바뀐다 — 계획이 카탈로그 지문을 담는데 T1에서 카탈로그에 값을 더했기 때문이다(카탈로그를 고칠 때마다 생기는 정상 동작).

| 공용 계산(모드·시험 무관 독립 모듈) | 쓰는 곳 | import 금지 |
| --- | --- | --- |
| `domain/cohesive.py`: 삼선형 법칙·속도식·성립 조건 | 확인 덱(T1), 1차원 계산기·Mock·덱 검사(T2·T3) | application·infrastructure·plugins, 시험 종류 |
| `domain/materials.py:PARAM_UNITS`: 파라미터 이름 → 단위 한 표 | LS-DYNA·Mock 덱의 Lock 지문 | — |

모드 차이는 분기가 아니라 §3의 `uses_param(mode, name)` 한 함수로 정한다.

## 2. 파라미터 (`ParameterSpec`, `_SPECS` 끝에 이 순서로 추가)

단위 상수 추가: `U.FRACTURE_ENERGY = "N/mm"`(= kJ/m²), `U.STRAIN_RATE = "1/s"`. 변환표에 `fracture_energy`(N/mm·mJ/mm^2·kJ/m^2 = 1, J/m^2·N/m = 1e-3)와 `strain_rate`(1/s = 1, 1/ms = 1e3)를 더한다.

| 이름 | 단위 | 모델 범위 | role | 비우면 | `*MAT_240` |
| --- | --- | --- | --- | --- | --- |
| `coh_e` | MPa | 1e-3 ~ 5e5 | fixed | `static_e`(충격이면 `dynamic_e` 우선) | EMOD |
| `coh_g` | MPa | 1e-4 ~ 5e5 | fixed | EMOD / (2(1+ν)) | GMOD |
| `coh_t0` | MPa | 1e-3 ~ 1e3 | static | 필수 | T0 |
| `coh_s0` | MPa | 1e-3 ~ 1e3 | static | 필수 | S0 |
| `coh_g1c` | N/mm | 1e-5 ~ 1e3 | static | 필수 | G1C_0 |
| `coh_g2c` | N/mm | 1e-5 ~ 1e3 | static | 필수 | G2C_0 |
| `coh_fg1`·`coh_fg2` | - | 0 ~ 0.99 | fixed, `bound_rule="fraction"` | 0(이선형) | FG1·FG2 |
| `coh_t1`·`coh_s1` | MPa | 0 ~ 1e3 | dynamic | 속도 항 없음 | T1·S1(음수로 씀) |
| `coh_edot_t`·`coh_edot_s` | 1/s | 1e-6 ~ 1e7 | fixed | `coh_edot_s` ← `coh_edot_t` | EDOT_T·EDOT_S |
| `coh_g1c_inf`·`coh_g2c_inf` | N/mm | 1e-5 ~ 1e3 | dynamic | 속도 항 없음 | G1C_INF·G2C_INF |
| `coh_edot_g1`·`coh_edot_g2` | 1/s | 1e-6 ~ 1e7 | fixed | `coh_edot_g2` ← `coh_edot_g1` | EDOT_G1·EDOT_G2 |

`coh_g` 하한이 `coh_e`보다 낮은 것은 `coh_e` 하한(1e-3)에서 계산된 GMOD(ν 0.49면 3.36e-4)도 카드에서 되읽히게 하기 위해서다.

모두 `optional=True`(모델 전체로 보면 선택, cohesive 모드에서의 필수는 `resolve`가 본다). 대신 쓰는 값이 같은 재료의 파라미터면 `initial_from`에 적는다(`coh_e` ← `static_e`, `coh_edot_s` ← `coh_edot_t`, `coh_edot_g2` ← `coh_edot_g1`). `rho`·`nu`·`static_e`는 cohesive에서도 필수다(지금 규칙 그대로).

## 3. `domain/cohesive.py`

```python
COH_PARAMS: tuple[str, ...]                      # §2의 이름, 순서대로
COH_BASE = ("rho", "nu", "static_e", "dynamic_e")
COH_REQUIRED = ("coh_t0", "coh_s0", "coh_g1c", "coh_g2c")
def uses_param(mode: str, name: str) -> bool     # cohesive: COH_BASE + COH_PARAMS만 / 그 밖의 모드: COH_PARAMS만 뺀 나머지

@dataclass(frozen=True, slots=True)
class ModeLaw:                                   # 한 방향(모드 I = 두께, 모드 II = 면내)
    modulus: float; strength: float; energy: float; fg: float = 0.0
    strength_rate: float = 0.0; edot_strength: float = 0.0
    energy_inf: float | None = None; edot_energy: float = 0.0
    def strength_at(self, rate: float | None) -> float
    def energy_at(self, rate: float | None) -> float
    def points(self, thickness: float, rate: float | None = None) -> tuple[float, float, float, float]   # T, d1, d2, df
    def issue(self, thickness: float, rate: float | None = None) -> str
    def traction(self, delta: np.ndarray, thickness: float, rate: float | None = None) -> np.ndarray     # 단조 하중

def work_at(delta: np.ndarray, stress: float, d1: float, d2: float, df: float) -> np.ndarray             # points의 네 값 → 0~δ 넓이(일 곡선)

@dataclass(frozen=True, slots=True)
class CohesiveLaw:  rho: float; mode1: ModeLaw; mode2: ModeLaw
def law_from_fields(fields: Mapping[str, float]) -> CohesiveLaw | None      # §4 필드 → 법칙(emod 없으면 None)
```

식(단조 하중, 두께 t, 강성 K = modulus / t):

- T(ε̇) = T0 + T1·max(0, ln(ε̇/EDOT_T)), G(ε̇) = G0 + (G_INF − G0)·exp(−EDOT_G/ε̇). `rate=None` 또는 속도 항 없음 = T0·G0. ε̇ ≤ 0이면 G0.
- d1 = T/K, d2 = d1 + fg·G/T, df = d2 + 2·(G·(1 − fg) − T·d1/2)/T. 넓이 = G.
- 성립 조건: G·(1 − fg) > T·d1/2, 즉 fg < 1 − T²t/(2·modulus·G). 어기면 `issue`가 이유(값과 함께, 쉬운 말)를 돌려주고 `points`·`traction`은 INVALID_INPUT. 두께가 있어야 판정할 수 있으므로 `resolve`에서는 보지 않는다(확인 덱·T2 덱 작성기가 본다).
- G_INF < G0(고속에서 취성)도 허용한다.
- 혼합 모드 식은 T2에서 더한다.

## 4. `resolve` (모드 `"cohesive"`)

`_MODES`에 `"cohesive"`를 더한다. 그 재료는:

- 필수: `rho`·`nu`·`static_e` + `COH_REQUIRED`. 없으면 INVALID_INPUT(경로 `<재료>.<이름>`).
- `coh_t1 > 0`이면 `coh_edot_t`, `coh_s1 > 0`이면 `coh_edot_s` 또는 `coh_edot_t`, `coh_g1c_inf`가 있으면 `coh_edot_g1`, `coh_g2c_inf`가 있으면 `coh_edot_g2` 또는 `coh_edot_g1`이 필요하다(경로는 빠진 기준 속도 이름).
- 결과 필드(LS-DYNA 이름·부호): `ro, pr, e, emod, gmod, g1c_0, g1c_inf, edot_g1, t0, t1, edot_t, fg1, g2c_0, g2c_inf, edot_g2, s0, s1, edot_s, fg2`. `e`·`pr`은 카드에 쓰지 않고 표시·되읽기용이다.
- `rate="static"`: 속도 항을 모두 끈다(`t0 = coh_t0`, `g1c_0 = coh_g1c` 양수, 나머지 속도 필드 0). `rate="dynamic"`: `coh_t1 > 0`이면 `t0 = −coh_t0`, `t1 = −coh_t1`(음수 T1 = 로그 1차식), `coh_g1c_inf`가 있으면 `g1c_0 = −coh_g1c`. 모드 II도 같다. 속도 항이 없으면 static과 같은 카드.
- 침식·경화 키는 쓰지 않는다(무시, 지금 plastic 모드가 침식 키를 다루는 것과 같다).
- 그 밖의 모드(auto 포함)에서 `coh_*` 키는 범위 검사만 하고 필드에 쓰지 않는다. auto가 `coh_*`를 보고 cohesive로 바뀌지 않는다.

## 5. `*MAT_240` 카드 (`material_cards.py`)

키워드 `*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE_TITLE`, 고정 폭 10. 필드 순서와 부호는 Ansys 공식 파이썬 패키지 `ansys-dyna-core 0.12.1`(`keyword_classes/auto/mat/mat_cohesive_mixed_mode_elastoplastic_rate.py`)의 정의로 확인했다.

```
제목
mid ro roflg intfail emod gmod thick inicrt
g1c_0 g1c_inf edot_g1 t0 t1 edot_t fg1 lcg1c
g2c_0 g2c_inf edot_g2 s0 s1 edot_s fg2 lcg2c
```

- 고정: `roflg = 0`(부피 밀도), `intfail = 1.0`(가우스 적분점 1개 파단이면 요소 삭제, 권장값), `thick = 0.0`(메쉬 두께를 쓴다), `inicrt = 0.0`(제곱 응력 기준), `lcg1c = lcg2c = 0`. 네 번째 카드(`rfiltf`)는 쓰지 않는다.
- 칸 값(`format_field`, 10자·상대 오차 1e-4 이내): 지금까지의 표기가 되면 그대로 쓰고(기존 카드 바이트 불변), 안 될 때만 지수 표기를 시도한다 — `-1.7516e-4`, 그래도 길면 정수 가수 `-12346e-14`. 크기 1e-12 ~ 1e12의 양수·음수가 모두 들어간다(속도 항은 음수로 쓰므로 부호까지 10자다). 그 밖에서 들어가지 않는 값은 CARD_INVALID.
- 되읽기 주석: 카드 바로 앞 `$# matfit-coh <mid> nu=<v> static_e=<v>`(값은 이 둘뿐 — 나머지는 카드 칸에서 읽는다). 표시용 `pr`·`e`를 되돌린다. 원본 카드로 덱을 쓸 때는 다른 matfit 주석처럼 이 줄도 버린다.
- `decode_cards`·`decoded_to_parameters`: 이 카드를 `coh_*` 값으로 되돌린다(encode → decode → resolve 왕복이 같은 카드). 표현할 수 없는 값(양수 T1·S1, 음수 FG, ROFLG ≠ 0, THICK > 0, INICRT ≠ 0, LCG ≠ 0, INTFAIL ≠ 1, 네 번째 카드(RFILTF), 속도 항의 부호와 값이 서로 안 맞는 칸)이나 matfit 주석이 없는 카드는 CARD_INVALID. 재료카드 라이브러리의 가져오기 판정(`card_reader.py`)은 바꾸지 않는다: `*MAT_240`은 계속 원본 카드.
- `PARAM_UNITS`: `deck.py`·`mock.py`의 `_PARAM_UNITS` 두 벌을 없애고 `domain/materials.py`의 한 표를 쓴다. 시험으로 `PlasticErosion().parameters()`의 단위와 전부 같음을 고정한다.
  - 이 표에 경화식 계수(`swift_*`·`hs_*`)가 빠져 있어, 1단계에서 확정한 키에 경화식 계수가 있으면 다음 단계 덱 작성이 INVALID_INPUT "정적 키 단위 누락"으로 실패하던 문제가 함께 없어진다(회귀 시험 추가).

Mock 인코더: 필드를 그대로 JSON에 쓴다. Mock 응답 계산에 cohesive 재료가 들어오는 경로는 T1에 없다.

## 6. 모드별로 보이는 파라미터

`uses_param`을 먼저 보고 지금 규칙을 이어 쓴다. 고칠 곳: `domain/knowledge/proposal.py:mode_allows`, `ui/pages/material_table.py:applicable`(열은 더하지 않는다), `ProjectService.fit_key_options`(그 모드가 쓰지 않는 `coh_*`는 사유를 붙인 행으로도 내지 않는다 — 지금 목록 불변. cohesive 재료는 `COH_BASE`·`COH_PARAMS`만), 그리고 모든 모델 파라미터를 도는 다른 곳: 계획의 단위 표 `plan.units`(`recipe_compiler.py` — 거르지 않으면 기존 계획 해시가 바뀐다. 그 모드가 쓰지 않아도 기준값에 있는 키는 단위를 싣는다), 탐색 키 검사(`fit_key_conflicts`, 다른 모드의 키면 이유와 함께 거절), 에이전트 재료 제안(`MaterialAdvisor.agent_proposal`, 층 모드에 없는 값이면 INVALID_INPUT). `catalog.MODEL_MODES`와 `proposal.MODE_KO`에 `cohesive`("점착 요소")를 더한다.

## 7. 카탈로그 (`catalog.yaml`·`sources.yaml`)

출처로 확인한 값만 넣는다. 아래 값·출처는 확인을 마쳤다.

| 계열 | 파라미터 | typical | range | limit(rule: ÷2·×2) | 출처 |
| --- | --- | --- | --- | --- | --- |
| `polymer.psa` | `coh_t0` | 0.5 | 0.34 ~ 1.1 | 0.17 ~ 2.2 | biel2014_foam_tape, mmm_vhb_tds, rudawska2021_psa_joints, stigh2018_psa_rate |
| | `coh_s0` | 0.55 | 0.445 ~ 0.9 | 0.2225 ~ 1.8 | mmm_vhb_tds, mmm_200mp_tds |
| | `coh_g1c` | 1.0 | 0.17 ~ 2.0 | 0.085 ~ 4.0 | simoes2023_acrylic_psa, stigh2018_psa_rate, biel2014_foam_tape |
| `polymer.edt` | `coh_t0` | 1.0 | 1.0 ~ 1.0 | 0.5 ~ 2.0 | mmm_edt_1200_tds |

새 출처 2개:

- `biel2014_foam_tape`: Biel, Alfredsson & Carlberger (2014) Adhesive Tapes; Cohesive Laws for a Soft Layer. Procedia Materials Science 3:1389-1393, doi 10.1016/j.mspro.2014.06.224. 인용: "acrylic foam tape with a thickness of 1.1 mm … a fracture energy of 2 kN/m and a maximum stress about 0.5 MPa".
- `stigh2018_psa_rate`: Stigh & Biel (2018) Effects of strain rate on the cohesive properties and fracture process of a pressure sensitive adhesive. Engineering Fracture Mechanics 203:266-275, doi 10.1016/j.engfracmech.2018.07.011. 인용: "The fracture energy and cohesive law levels off below an engineering strain rate of about 2 s−1"(0.5 mm, 파괴 에너지 약 1 kN/m, 강도 1 MPa 수준).

기존 출처의 인용을 보강한다: `simoes2023_acrylic_psa` DCB 파괴 에너지 0.13 mm 균열 시작 0.17 ±0.02·진행 0.27 ±0.05 N/mm, 0.26 mm(기준) 시작 0.9 ±0.13·안정 구간 1.04 ±0.06 N/mm(`coh_g1c` 범위 하한 0.17의 근거); `mmm_vhb_tds` 겹침 전단 445~550 kPa(12.7 mm/min); `mmm_200mp_tds` 동적 전단 0.9·0.5 MPa(ASTM D1002).

note에 꼭 적을 것: `coh_g1c`는 두께에 크게 좌우된다(0.13 mm 0.27 → 0.26 mm 1.0 → 1.1 mm 2.0 N/mm). `coh_t0`는 변형률 속도 약 2 /s까지는 거의 일정하고 그 위에서 오른다(기준 속도 `coh_edot_t`의 출발점). **모드 II 파괴 에너지(`coh_g2c`)와 속도 계수는 점착 테이프의 공개 값을 찾지 못해 항목을 두지 않는다** — `coh_s0`의 note에 적는다.

- 2026-12-24 추가: PET·PU 기재 양면 테이프의 모드 I 속도 값(`coh_t1`·`coh_edot_t`·`coh_g1c_inf`·`coh_edot_g1`)과 0.1 mm 정적 값은 새 family `polymer.carrier_tape`에 **추정 항목**으로 넣었다(단계 22 §3.10 — 판정·물리 한계에 쓰지 않음). `polymer.psa`의 출처 확인 값과 위 표는 그대로다.

## 8. MCP

`material_knowledge`는 family 상세에 `coh_*`를 단위와 함께 내고, `plausibility_check`는 분류된 재료의 `coh_*` 기준값을 판정하고, `material_propose`는 층 모드가 cohesive가 아니면 `coh_*`를 제안하지 않는다(T1의 PKG에는 cohesive 층이 없으므로 제안에 나오지 않는다. 도메인 함수는 모드 "cohesive" 입력에 `COH_BASE`+카탈로그에 있는 `coh_*`를 제안하고, 카탈로그에 값이 없는 필수 항목 이름을 메모에 적는다). 도구 이름·입력 스키마·응답 칸은 그대로 → `TOOLSET_VERSION`·스냅숏 불변. PSA 상세가 7300 B 여유(단계 22 §9.2)를 넘어서 `material_knowledge` 상세의 글만 줄였다: 출처 제목 80자, 별칭 40개(기본 카탈로그의 별칭은 모두 들어간다), DOI가 있는 출처의 주소는 빈 글, 메모에서 되풀이되는 "한계 = [범위 하한 ÷ 2, 범위 상한 × 2] · " 앞머리 뺌, PSA·EDT의 긴 메모를 160자 안으로 다듬음. `untrusted` 안의 별칭·메모·한계 변경 이유·출처 서지가 글자 수나 개수 상한에서 하나라도 잘리면 그 `untrusted.truncated`가 True다(`plausibility_check`도 같다). 본문에 있는 기본 카탈로그 출처 제목은 잘리면 끝의 `…`로만 알린다.

## 9. 요소 1개 확인 덱

사내 LS-DYNA에서 카드 해석(필드 순서·부호·속도식)을 확인하는 덱. 화면 버튼은 두지 않고 CLI만 둔다.

```
matfit cohesive deck --out <폴더> --thickness 0.2 [--family polymer.psa] [--set coh_g2c=2.0 …] [--rate 100]
matfit cohesive compare <폴더> [--json]
```

- 값 = family 대표값(그 family에 있는 `rho`·`nu`·`static_e`·`coh_*`) ← `--set`. `--family`를 주지 않으면 `--set` 값만 쓴다. 필수 값이 없으면 무엇이 없는지 말하고 끝난다(코드 2). `--rate`(변형률 속도 1/s)를 주면 속도 항이 든 덱 두 개를 더한다(속도 계수 `coh_t1`·`coh_s1`·`coh_g1c_inf`·`coh_g2c_inf`가 하나도 없으면 INVALID_INPUT, 코드 3. 한쪽 방향만 있으면 다른 방향은 속도 항 없는 값으로 비교된다).
- 케이스: `tension`·`shear`(속도 항 끔), `tension_rate`·`shear_rate`(속도 항 켬). 폴더마다 `main.k`(+ `material.k`는 §5 인코더 출력 그대로 `*INCLUDE`), 위에 `check.json`(입력 값·면적과 케이스마다 속도·끝 시각·끝 변위·`tssfac`·출력 간격·추정 스텝 수, 기댓값 = 초기 강성·최대 응력·파괴 에너지·d1·d2·df, `schema` 2).
- 쓰는 순서: 모든 케이스의 글을 먼저 만들고(하나라도 실패하면 아무것도 쓰지 않는다) `check.json`, 케이스 폴더 순으로 쓴다. 쓰다가 멈춰도 `check.json`이 있으므로 같은 폴더에 다시 만들 수 있다.
- 모델: 1 × 1 mm × 두께, 8절점 요소 1개, `*SECTION_SOLID` ELFORM 19. 아래 면(절점 1~4) 완전 고정, 위 면(5~8)은 한 방향만 등속 변위(인장 z, 전단 x)이고 나머지 방향 고정. 회전은 솔리드라 없음.
- 끝 변위 = 1.2·df. 한계 시간 간격 추정 Δt = 두께·√(ro/max(emod, gmod)), 실제 간격 = TSSFAC·Δt. 모든 케이스에서 전체 20,000스텝과 항복 변위 d1까지 200스텝을 확보한다: 필요한 수 n = max(20,000, 200·끝 변위/d1).
  - 속도 항을 끈 케이스: TSSFAC 0.9, 끝 시각 = n·Δt, 속도 = 끝 변위/끝 시각.
  - `--rate` 케이스: 속도 = rate·두께라 끝 시각이 정해진다. TSSFAC = min(0.9, 끝 시각/(n·Δt)).
- 경고: 추정 스텝 수가 2,000,000을 넘을 때, 위 면의 운동 에너지 추정 ½·(ro·두께/2)·속도²(면적당)가 파괴 에너지의 1 %를 넘을 때(외부 일에 섞인다).
- 출력: `*DATABASE_GLSTAT`(binary 3, 끝 시각까지 1000줄과 d1까지 20줄이 모두 되는 간격), d3plot 20장, `*CONTROL_ENERGY` hgen·rwen·slnten·rylen 2.
- 비교: `binout*` 또는 ASCII `glstat`에서 외부 일 W(t)를 읽는다. 변위 δ = 속도·t(t = 0 줄은 위 면이 움직이기 전이라 뺀다). 네 항목이 모두 맞아야 통과이고, 표와 `--json`에 네 항목을 다 보인다.

  | 항목 | 구하는 법 | 허용 |
  | --- | --- | --- |
  | 초기 강성 | 항복 전(δ ≤ 0.9·d1) W = W0 + ½·K·δ²·면적의 최소제곱 K. W0는 위 면이 처음 움직일 때의 운동 에너지. 결과가 더 일찍 항복했으면 구간을 줄인다. 기댓값 = modulus/두께 | 5 % |
  | 최대 응력 | max(ΔW/Δδ)/면적(끝 변위의 1/1000 간격으로 묶어 ASCII 자릿수 잡음을 막는다) | 2 % |
  | 파괴 에너지 | 끝의 W/면적 | 2 % |
  | 일 곡선 모양 | max\|W/면적 − W_exp(δ)\|/G. W_exp = 법칙을 0부터 δ까지 적분한 값 | 2 % |

  최대 응력·파괴 에너지만 보면 강성 오류와 평탄 구간 몫 fg를 읽지 못한 카드를 놓친다. 항복 전 기록이 3줄보다 적으면 초기 강성을 구할 수 없어 실패다. 요소가 파단하지 않았으면(끝 5 % 구간의 평균 응력이 기대 최대 응력의 1 %를 넘음) 실패로 말하고, 이력이 끝 시각의 98 %에 못 미치면 계산 중단으로 실패다. 실패한 케이스가 하나라도 있으면 코드 1. 결과 파일이 없는 케이스는 "결과 없음"(실패가 아니라 빈 줄, 모두 없으면 코드 1).
- 코드: 덱 글·`glstat` 판독 = `infrastructure/solvers/lsdyna/cohesive_check.py`, 값 모으기·기댓값·판정 = `application/cohesive_check.py`(포트로 주고받음), 조립 = `bootstrap.py`, CLI는 `bootstrap`만 부른다. 이미 있는 폴더의 다른 파일은 지우지 않는다. `check.json`이 없거나 이 명령이 쓴 것이 아닌, 비어 있지 않은 폴더에는 쓰지 않는다. 케이스 폴더에 예전 결과 파일이 남아 있으면 알려 준다.
- 변형률 속도 정의(변위 속도 ÷ 두께)와 `external_work` 이름은 실제 LS-DYNA 출력으로 확인하지 못했다(§11).

## 10. 필수 시험

- `tests/unit/test_cohesive_law.py`: `work_at` = 응력 곡선의 적분, 넓이 = G(두께·fg·속도 여러 값, 수치 적분 1e-6), 속도식(기준 속도 이하는 T0, 아주 낮은 속도는 G0, 아주 높은 속도는 G_INF), 성립 조건 경계, `law_from_fields` 왕복.
- `tests/unit/test_cohesive_material.py`: 필수·속도 계수 짝 오류 경로, static이면 속도 항 0, dynamic 부호, 대신 쓰는 값(EMOD·GMOD·EDOT), 다른 모드에서 `coh_*` 무시, 한 상태에 탄성 피착재 + cohesive, 카드 글(골든: 줄·칸 위치), decode 왕복, 표현 못 하는 카드 거절, `coh_e` 하한에서 계산된 GMOD와 아주 작은 T1의 왕복.
- `tests/unit/test_material_cards.py`: 크기 1e-12 ~ 1e12의 무작위 양수·음수가 10자·상대 오차 1e-4 안, 예전 표기로 되던 값의 글 불변.
- `plan.units`: 기준값에 `coh_*`가 없으면 예전과 같고, 있으면 그 키의 단위가 더해진다.
- `PARAM_UNITS` = 모델 단위, 경화식 계수를 확정한 다음 단계 덱(LS-DYNA·Mock)이 만들어진다(고치기 전 실패 확인).
- 불변: 기존 골든(`test_legacy_*`, `test_hashing`, 덱·카드 골든)·`fit_key_options` 결과·에이전트 스냅숏이 고치지 않고 통과한다. `test_plastic_erosion.py`의 파라미터 목록 시험만 늘린다. 카탈로그 지문은 바뀐다(정상).
- 카탈로그: 값·출처 검사 통과, PSA·EDT의 `coh_*`가 `material_knowledge`에 단위와 함께 나오고, 기준값 `coh_t0`가 한계 밖이면 `plausibility_check`가 비물리, 탄성·탄소성·EROSION 모드 제안에 `coh_*`가 없다. 기본 카탈로그 상세는 잘리지 않고(`truncated` False), 로컬 층의 글이 칸 상한에서 잘리면 True.
- 확인 덱: 덱 글(절점·경계·곡선·끝 시각·TSSFAC·출력 간격), 강성·속도 여러 값에서 20,000스텝·d1까지 200스텝·20줄, 합성 `binout`·`glstat`(§3 법칙으로 만든 외부 일)로 통과·미파단·결과 없음, 강성 ×10·×0.5·fg 0.3 무시·응력 +5 %·넓이 −3 %가 각각 실패, 운동 에너지 경고, CLI 종료 코드와 네 항목 표·JSON, 비어 있지 않은 폴더 거절, 중간 실패 때 아무것도 쓰지 않기와 쓰다가 멈춘 폴더에 다시 만들기.

## 11. 확인하지 못한 것 (PR 본문·사용자 보고에 적는다)

- 실제 LS-DYNA 실행. 확인 덱을 사내에서 돌려야 한다: 카드 읽힘, 시간 간격 추정과 실제 스텝 수, 초기 강성·최대 응력·넓이·곡선 모양, 속도식과 변형률 속도 정의, G_INF < G0 허용 여부.
- 점착 테이프의 모드 II 파괴 에너지·속도 계수의 공개 값(없음 → 시험 또는 사용자 입력).
