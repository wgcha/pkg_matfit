# 단계 27 — 테이프 정적 시험 DCB·ENF (T2)

2026-12-23 사용자 승인("정적까지 시작 (T1·T2)"). 두 판(팔) 사이에 테이프를 붙인 시편을 벌리고(DCB = 모드 I) 굽혀서(ENF = 모드 II) T1(단계 26)의 `coh_*` 정적 값을 정한다. 고속(듀폰)은 T3, PKG 테이프 층은 T4다.

사용자가 정한 것: 새 탭 "테이프 정적"(DCB+ENF 한 시험 레시피) · "PKG" 탭은 "시편 설계"로 바꾸고 위쪽에 [PKG | 테이프 시편] 전환(테이프 시편 = DCB·ENF·듀폰 프레임) · 지그 치수는 시험 레시피, 시편 치수는 시편 쪽, 둘 다 피팅 대상이 아님 · 레시피 라이브러리에는 지그·조건만 저장 · 정적 단계는 속도 항을 끔 · 테이프는 두께 방향 요소 하나(cohesive 솔리드), 위아래 판과 절점 공유 · LS-DYNA 프로필로만(GPU는 막음).

**A부(지금 구현)** 는 시편·지그·메쉬·덱·계산기·지표를 순수 함수로 만들고 화면·등록·저장 형식은 바꾸지 않는다. **B부(다른 PR 병합 뒤)** 는 저장·화면·레시피·Mock·에이전트·도움말 연결이고, 여기에는 결정·위험·완료 기준만 적었다(상세는 병합 뒤 보강). 저장소는 공개다. 기본값은 일반 예시값이고 사내 치수·재료값·경로를 넣지 않는다. 단위는 mm·s·MPa·N·mJ, 밀도 ton/mm³. 아래 코드의 클래스는 모두 `@dataclass(frozen=True, slots=True)`이고 배열을 담는 것은 `eq=False`를 더한다.

## 1. 공용 계산 · 계획 표 · 독립성

| 공용 모듈 (새 파일) | 하는 일 | 쓰는 곳 |
| --- | --- | --- |
| `domain/tape_stack.py` | 판+테이프 적층 육면체, 절점 공유 규칙 | DCB·ENF, **T3 듀폰**, T4 |
| `domain/energy_check.py` | 운동 에너지 비율 점검 | DCB·ENF 결과, **T3** |
| `domain/tape_beam.py` | 1차원 보+cohesive 계산기 | 민감도·초기값, B부 Mock |
| `domain/tape_identify.py` | 정할 수 있는 계수 판정, 초기값 추정 | B부 패널·MCP |
| `domain/curves.py: absorbed_energy` | 흡수 에너지 지표 | 목적함수, T3 |

| 시험별 계획 | 하중 | 관측 | 정하는 계수 | 재사용 규칙 |
| --- | --- | --- | --- | --- |
| DCB | 핀 벌림(처방 변위) | 단면력–벌어짐 | `coh_g1c`, `coh_t0` | 형상·메쉬 지문이 같으면 모델 파일 공유 |
| ENF | 누름 롤러(처방 변위) | 접촉력–누름 변위 | `coh_g2c`, `coh_s0`(정할 수 있을 때) | 같음 |

DCB·ENF의 차이는 `TapeCoupon.kind` 하나로 정하고 시험 이름(`test_id`)으로 가르지 않는다. 독립성(시험 `tests/unit/test_tape_independence.py`, 도우미는 `test_module_independence.py`와 같은 방식):

- `domain/tape_*`·`energy_check` ↛ `application`·`infrastructure`·`plugins`·`ui`(기존 계층 규칙), `chit_*`·`rig*`·`package_import`·`test_kinds`.
- `tape_stack`·`energy_check` ↛ 다른 `tape_*`(T3가 DCB·ENF를 끌어오지 않게). `tape_beam` ↛ `mesh`·`geometry`·`tape_static`·`tape_mesh`. `tape_identify` → `tape_beam`·`cohesive`만.
- `tape_deck` ↛ `deck`(순환 방지 — 카드 도우미는 `chit_deck`에서 가져온다), `tape_deck` ↮ `mock`. scipy 금지(numpy·표준 라이브러리만).

# A부 — 계산

## 2. 시편과 지그 (`domain/tape_static.py`)
좌표(시편 기준): x = 길이, 0 = 균열이 있는 쪽 끝. y = 폭, 0 = 폭 대칭면. z = 두께, 0 = 아래 팔 밑면.

```python
class TapeCoupon:                      # B부에서 PackageSpec.tape에 그대로 들어간다
    kind: Literal["dcb", "enf"]; length_mm: float; width_mm: float = 25.0
    arm_thickness_mm: float = 3.0; tape_thickness_mm: float = 0.2
    crack_length_mm: float = 60.0      # 시편 끝에서 테이프가 시작하는 곳까지
    arm_material: str = "arm"; tape_material: str = "tape"
class DcbJig:  load_mode: Literal["block", "hinge"] = "block"; block_length_mm: float = 20.0
               block_height_mm: float = 12.0; pin_height_mm: float = 6.0; material: str = "steel"
class EnfJig:  span_mm: float = 100.0; support_radius_mm: float = 5.0; load_radius_mm: float = 5.0
               roller_length_mm: float = 30.0; specimen_offset_mm: float = 0.0; material: str = "rigid"
class TapeMeshSpec:  size_x_mm: float = 1.0; size_y_mm: float = 2.0; arm_elements: int = 2
class TapeStaticJig:  dcb: DcbJig = DcbJig(); enf: EnfJig = EnfJig(); mesh: TapeMeshSpec = TapeMeshSpec()      # 시험 레시피의 지그 부분
    friction_static: float = 0.0; friction_dynamic: float | None = None; friction_decay: float = 0.0   # 롤러↔시편(ENF)
    crack_friction: float = 0.0        # 균열면(ENF)
class TapeAssembly:  coupon: TapeCoupon; jig: TapeStaticJig; crack_tip_x: float; free_arm_mm: float
                     pin_x: float; pin_z: float; rollers: tuple[RigidCylinder, ...]     # DCB면 빈 튜플, ENF면 pin 0
def default_coupon(kind) -> TapeCoupon           # DCB 150×25×3, t 0.2, 균열 60 / ENF 120×25×3, t 0.2, 균열 45
def validate_assembly(coupon, jig) -> tuple[Issue, ...]      # 오류 + 경고
def build_assembly(coupon, jig) -> TapeAssembly              # 오류가 있으면 INVALID_INPUT(issues 포함)
```

- `free_arm_mm`(= a, 하중점에서 균열 끝까지): DCB block = 균열 − 블록 길이/2, hinge = 균열. ENF 왼쪽 받침 x = (길이 − 스팬)/2 − `specimen_offset_mm`(+ = 시편을 붙은 쪽(+x)으로 민 거리), a = 균열 − 왼쪽 받침 x. 기본값은 DCB a 50 mm, ENF a 35 mm(= 0.7 × 스팬/2).
- 블록·힌지는 같은 요소망이다. block: 핀 = 블록 길이 가운데, 판에서 `pin_height_mm` 높이. hinge: `block_height_mm`를 힌지 판 두께로 읽고 핀 = 시편 끝 모서리(x = 0)의 같은 높이. 두 경우 모두 팔에 붙은 강성은 들어가고, 핀 둘레로는 자유롭게 돈다(솔리드 절점 한 줄만 잡음).
- 롤러는 `RigidCylinder`(이름 `support_left`·`support_right`·`punch`, y 0 ~ 롤러 길이/2), 시편 표면에 접하게(간극 0).
- 재질: DCB는 `steel`·`aluminum`(블록은 팔과 절점을 공유하는 변형체라 `rigid` 없음), ENF는 `JIG_MATERIALS`. 듀폰 프레임은 T3에서 `kind`에 더하고, A부에는 자리나 빈 분기를 만들지 않는다.

오류(코드 INVALID_INPUT, 경로 `coupon.<칸>`·`jig.dcb.<칸>`·`jig.enf.<칸>`·`jig.mesh.<칸>`, 문구에 넣은 값과 허용 범위를 함께 쉬운 말로): 유한한 양수가 아님 · 균열 ≥ 길이 · DCB 블록 길이 ≥ 균열 · `pin_height` > `block_height`(block이면 ≥) · ENF 받침이 시편 밖 · 누름 롤러가 균열 끝보다 왼쪽(a ≥ 스팬/2) 또는 a ≤ 0 · 롤러끼리 겹침 · 재질 이름 · 마찰(`friction_issues` 재사용) · `arm_elements` 2 ~ 8 정수 · 두 재료 이름이 같음 · 메쉬 크기로 어림한 요소 수가 200만 개 초과(잘못 넣은 크기로 메모리를 다 쓰지 않게). 지그는 시편 종류에 맞는 쪽만 본다. 경고: ENF a/(스팬/2) < 0.7(균열이 한 번에 자라 곡선이 튄다) · 롤러 길이 < 시편 폭 · 붙은 길이 < 20 mm.

## 3. 메쉬 (`domain/tape_stack.py`, `domain/tape_mesh.py`)
```python
class StackLayer:  name: str; z: tuple[float, ...]; cells: np.ndarray      # cells[i, j] = 요소가 있는가 (nx, ny)
                   bond_to: tuple[str, ...] = ()                           # 밑면 절점을 나눠 쓸 아래층(앞의 것부터)
class StackMesh:   nodes: np.ndarray; elements: np.ndarray; layer_of: np.ndarray; grids: Mapping[str, np.ndarray]
    def face(self, layer, side: Literal["top", "bottom"], cells=None) -> np.ndarray       # 바깥을 향하는 4절점면
def build_stack(xs, ys, layers) -> StackMesh
def mesh_assembly(asm: TapeAssembly) -> MeshResult
```

- **절점 공유 규칙**: 층 밑면의 (i, j) 절점은 `bond_to` 층 윗면에 같은 자리 절점이 있으면 그것을 쓰고, 없으면 새로 만든다. 번호는 층 → 면(z) → y → x 순이고 요소가 쓰는 자리만 붙인다(난수·집합 순회 없음). 요소 절점 1~4 = 아래, 5~8 = 위(ELFORM 19의 두께 방향).
- x 눈금은 시편 끝·블록 끝·핀·균열 끝·롤러 중심을 반드시 지나고 그 사이를 `size_x_mm` 이하로 고르게 나눈다(`mesh._axis` 재사용), y도 같다. 테이프 두께 방향은 1요소, 팔은 `arm_elements`, 블록 높이는 핀 높이에서 끊고 각 구간을 2 mm 이하로 고르게. 롤러는 `mesh._jig_block`(반원 껍질, 두께 = 반지름의 0.3배, 호 요소 길이 ≤ `size_x_mm`인 짝수 분할, y는 `size_y_mm`).
- **반폭 모델**: y = 0 대칭면으로 반만 만들고 하중 채널에 2를 곱한다. 두께 대칭은 쓰지 않는다(테이프가 반 두께가 되어 재료 두께와 강성이 바뀐다). 기본값 요소 수: DCB 6,510개(절점 9,264), ENF 4,200개(절점 6,176) + 롤러.
- 파트: 1 `arm_lower`, 2 `tape`, 3 `arm_upper`, ENF 4 `insert`(role `fixture`, 재료 없음), 지그·블록 101부터(`block_lower`·`block_upper` 또는 롤러 세 개).
- **균열부**: DCB는 요소도 접촉도 두지 않는다(벌어지기만 한다). ENF는 팔이 눌려 겹치므로 같은 두께의 삽입 필름 요소를 두고 아래 팔과만 절점을 나눈다(위 팔과는 접촉).
- 세그먼트 세트: 1 `specimen_top`, 2 `specimen_bottom`, 3 `crack_upper`(위 팔 밑면 전체), 4 `crack_lower`(필름 윗면 + 붙은 구간의 아래 팔 윗면), 롤러 11부터 `<이름>_surface`. 절점 세트: `sym_y` 201(시편·블록·탄성 롤러의 y = 0 절점, 강체 롤러 제외), DCB `pin_upper` 202·`pin_lower` 203(핀 높이의 폭 방향 한 줄), `mid_x` 204(누름 롤러 바로 아래의 위 팔 윗면 줄), ENF 롤러 `<이름>_inner` 301부터(강체 롤러에도 있음). 상수는 `tape_mesh.py`. 세트끼리 절점이 겹칠 수 있다(§4의 합치기 규칙). DCB의 `specimen_*`는 블록이 붙은 자리를 뺀다.
- 검사(`CheckResult`): 야코비안 > 0, 팔·블록 종횡비 ≤ 20(테이프·필름은 얇아서 빼고 값만), 테이프–팔 절점 공유, 균열부에서 위아래 팔 절점이 따로임, 테이프 두께 방향 1요소, 롤러 간극 ≤ 1e-6 mm.

요소 크기 근거(2차원 요소 모델 자체 계산, 팔 3 mm): 요소 길이 1 mm면 하중 곡선 차이 0.4 % 이하, 2 mm면 1.4 %, 4 mm면 최대 11 %. 팔 두께 방향 1·2·4요소의 차이는 0.3 % 이하(아워글라스 IHQ 6, QM 1.0 전제). 덱 점검에서 `size_x ≤ min(l_cz/4, 1/(1.5·λ))`를 보고 넘으면 권장값과 함께 경고한다. `l_cz = (E·G/T²)^¼·h^¾`(균열 끝 손상 구간), `λ = (2·K·b/(4·E·I))^¼`, K = modulus/두께.

## 4. LS-DYNA 덱 (`domain/tape_plan.py`, `infrastructure/solvers/lsdyna/tape_deck.py`)
```python
class ArmElastic:   e_mpa: float; nu: float; rho: float; yield_mpa: float | None = None
class TapeLoad:     end_mm: float; time_s: float; velocity_mm_s: float; period_s: float; ramp: float = 0.1
    def time_at(self, fraction: float) -> float                 # 끝 변위의 fraction에 닿는 시각
class StepEstimate: dt_s: float; steps: int; part: str; dt2ms_hint: float | None; mass_added: float
def arm_period(asm, arm) -> float;  def plan_load(asm, arm, end_mm, time_s=None) -> TapeLoad
def velocity_curve(load) -> tuple[tuple[float, float], ...]     # 램프 11점 + 일정 구간, 최댓값 1
def estimate_steps(asm, mesh, arm, law, load, dt2ms=None) -> StepEstimate;  def jig_material(asm) -> str
def carried_mass(asm, mesh) -> float;  def carried_energy(load, mass_t, time) -> np.ndarray      # 끌려가는 지그의 병진 운동 에너지
def beam_case(asm, arm) -> BeamCase;  def deck_issues(asm, mesh, arm, law: CohesiveLaw | None, load, dt2ms=None) -> tuple[Issue, ...]
class TapeDeckInput: assembly: TapeAssembly; mesh: MeshResult; mid_map: tuple[tuple[str, int], ...]
                     load: TapeLoad; dt2ms: float | None = None; end_time_s: float | None = None
def model_text(inp) -> str                                      # 형상·파트·지그 재료·세트·접촉·SPC(하중과 무관)
def main_text(inp, includes: Sequence[str]) -> str              # 제어·출력·하중 곡선·*INCLUDE
def output_mapping(inp) -> OutputMapping
```

층 재료 카드는 기존 `MaterialEncoder` 출력을 `*INCLUDE` 한다(속도 항 끔). 카드 도우미(`_f`·`_row`·`_hdr`·`_contact`·`_part_list`·`_check_lines`·`_check_ids`)는 `chit_deck`, 지그 E·ν는 `IMPACTOR_PRESETS`, 밀도는 `tape_plan`의 상수(`deck.JIG_DENSITY`와 같음을 시험으로 고정)를 쓴다.

- **요소식**: 팔·블록·필름 ELFORM 1 + `*HOURGLASS` IHQ 6, QM 1.0(요소 하나로도 탄성 굽힘 강성을 맞추는 설정 — LS-DYNA 지원 사이트 dynasupport.com의 hourglass 안내). 팔이 소성이면 `arm_elements` 4를 권하는 경고. 테이프 ELFORM 19, 아워글라스 없음.
- **필름**: `*MAT_ELASTIC` E 500, ν 0.4, ρ 2.2e-9(PTFE 필름 대표값, 상수). 입력으로 내지 않는다.
- **DCB 구속·하중**: `sym_y`는 y 고정. 핀 두 줄은 x 고정, z는 위 +v/2·아래 −v/2를 `*BOUNDARY_PRESCRIBED_MOTION_SET`(속도). 위아래를 함께 벌려 시편 전체가 움직이지 않는다. 접촉 없음.
- **ENF 구속·하중**: 받침 고정, 누름 롤러 −z 속도(강체면 `_RIGID`, 탄성이면 안쪽 절점 세트 — 기존 굽힘 덱과 같은 방식). `mid_x` 줄은 x 고정. 접촉 `AUTOMATIC_SURFACE_TO_SURFACE` 4개: cid 1·2·3 = 받침 왼·오른·누름 롤러 ↔ 시편, cid 4 = `crack_upper` ↔ `crack_lower`(마찰 `crack_friction`). cid 4는 테이프가 지워진 뒤 두 판이 겹치는 것도 막는다.
- 같은 절점의 고정 자유도는 합쳐 `*BOUNDARY_SPC_NODE` 한 줄로 쓴다(세트가 겹쳐 두 번 고정되지 않게).
- **출력 채널** 이름은 굽힘과 같은 `punch_force`·`punch_displacement`(판독기·Mock·화면을 고치지 않는다), 곡선은 `force_displacement`.
  - DCB 하중: 위 블록만 담은 파트 세트를 팔에서 첫 블록 요소의 가운데 높이로 자르는 `*DATABASE_CROSS_SECTION_PLANE_ID`, secforc z, 부호 +1(인장이 +라고 가정), × 2(반폭). 벌어짐: 위 핀 절점 nodout z × 2(위아래 대칭).
  - ENF 하중: rcforc cid 3, z, 부호 −1, × 2(반폭). 변위: 누름 롤러 절점 nodout z, 부호 −1(강체면 `rigid_pid`).
  - 응력 분포는 d3plot 40장. 균열 길이 채널은 두지 않는다(d3plot과 컴플라이언스로 볼 수 있다). `*DATABASE_GLSTAT` BINARY 3, `*CONTROL_ENERGY` HGEN·RWEN·SLNTEN·RYLEN = 2.

**하중 시간**: `T = N·T1`, 속도는 앞 10 %를 cos 램프로 올리고 일정하게 둔다(`v = 끝 변위/(0.95·T)`). T1 = 팔의 1차 굽힘 주기 — DCB는 길이 a의 외팔보, ENF는 스팬의 단순 지지 보(팔 하나 두께). N = DCB 30, ENF 15.

| 자체 계산(동적 보 모델, 블록 없음) | 최대 하중 오차 | 흡수 에너지 오차 | KE/IE |
| --- | --- | --- | --- |
| 램프 없이 일정 속도 | 20 ~ 60 % 이상 | — | — |
| DCB N = 30, 램프 10 % | 2.2 % 이하 | 0.2 % | 2.6 % 이하 |
| ENF N = 10, 램프 10 % | 0.1 % | — | 3 % 이하 |

초기 강성은 DCB N = 30에서 최대 하중의 20 %까지로 재면 2 ~ 8 %, 50 %까지로 재면 2.4 % 이하로 흔들린다 → 테이프 목적함수의 `stiffness_fraction`은 0.5.

**시간 간격(DT2MS)**: 자동으로 넣지 않는다(기본 없음, 케이스 값을 그대로). 추정 = 0.9·min(솔리드 최소 변/압축파 속도, 테이프 두께·√(ρ/max(E, G))). 기본 시편(알루미늄 3 mm)은 T 0.030 s·0.022 s, 약 21만·15만 스텝이다. 추정이 200만 스텝을 넘으면 실제로 스텝이 주는 방법만 경고에 적는다: 하중 시간이 N·T1보다 길면 줄이기, 시간 간격을 정하는 변의 방향으로 요소를 크게(두께 방향이면 요소 수를 2개로), 팔을 두껍게 하거나 균열·스팬을 줄이기(T1이 준다). 끝 변위는 하중 시간을 바꾸지 않아 줄여도 스텝이 그대로다. 필요한 DT2MS는 늘어나는 질량이 5 % 이하일 때만 권한다. 넣은 DT2MS로 늘어나는 질량이 5 %를 넘거나 DT2MS가 양수여도 경고한다.

**덱 점검** `deck_issues`. 오류: 테이프 재료가 cohesive 모드가 아님(`law` None) · `ModeLaw.issue`(두 방향, 이 시편의 테이프 두께로 성립 조건 fg < 1 − T²t/(2·modulus·G)) · 속도 항이 켜져 있음 · 끝 변위 ≤ 0. 경고: 계산기로 본 팔 최대 응력 ≥ 항복(항복을 모르면 응력 값만 알림) · 요소 길이 규칙 · 스텝 수·질량 · `time_s` < N·T1 · DCB 끝 벌어짐/a > 0.4(보 이론 추정이 부정확) · 균열이 붙은 끝까지 감 · 끝 변위까지 균열이 자라지 않음. 문구는 "무엇이 얼마이고 무엇을 바꾸면 되는가" 순서로 쓴다.

**에너지 점검** (`domain/energy_check.py`, `infrastructure/solvers/lsdyna/energies.py`):

```python
class EnergyHistory:  time: np.ndarray; kinetic: np.ndarray; internal: np.ndarray; hourglass: np.ndarray
def kinetic_ratio(hist, t_from: float, carried=None) -> float | None      # max (KE − carried)/(IE + 아워글라스), t ≥ t_from
def energy_flags(hist, t_from, limit=0.05, carried=None) -> tuple[str, ...]   # ("energy_invalid",) | ("kinetic_energy_high",) | ()
def parse_glstat_energies(text) -> EnergyHistory;  def binout_energies(tree) -> EnergyHistory | None
```

`t_from` = 끝 변위의 10 %에 닿는 시각(그 전에는 내부 에너지가 작아 비율이 의미 없다). IHQ 6·QM 1.0은 굽힘 에너지 일부를 아워글라스 에너지로 세므로 분모에 더한다. 같은 이유로 아워글라스 비율은 점검하지 않는다. 이력에 NaN·무한대가 하나라도 있으면 비율을 구하지 않고 `energy_invalid`다.

처방 운동으로 끌려가는 지그의 병진 운동 에너지는 정적인지와 무관하므로 `carried`(시각마다 mJ, 이력과 같은 반폭 기준)로 빼고, 음수는 0으로 본다. `energy_check`는 시험을 모르고 받은 값만 뺀다(T3도 쓴다). 구하는 쪽은 `tape_plan`: DCB는 강철 블록 둘이 v/2로, ENF는 누름 롤러가 v로 움직인다. 기본 덱을 3차원 동적 해석(이 저장소 밖의 자체 풀이기)으로 풀면 DCB는 KE/IE가 변위 10 %에서 12.9 %이고(운동 에너지 1.85 mJ 가운데 1.59 mJ가 블록), 빼면 1.8 %, 20 %에서는 0.5 %다. ENF(강체 롤러 제외)는 0.7 %. 팔이 1 mm인 DCB도 23 %가 1.6 %가 된다.

**확인 덱** `tools/tape_static_decks.py`(CLI·화면 등록 없음): `deck --out <폴더>`는 기본 DCB·ENF 덱을 쓰고, `compare <폴더>`는 결과의 하중–변위를 1차원 계산기와 비교한다. 초기 강성 비가 −5 ~ +15 %, 최대 하중 차이가 10 %를 벗어나면 "확인 필요"로 표시한다(판은 폭이 넓어 보 이론보다 뻣뻣하다). 두 시편이 모두 통과해야 종료 코드 0이다. 결과가 없는 시편은 이유(돌리지 않음, 흔적만 있음, 덱 없음)를, 기록이 덱 종료 시각의 99 %에 못 미치면 "확인 필요"를, 에너지에 NaN·무한대가 있으면 "실패"를 적는다. 덱 쓰기가 실패하면 쓴 파일을 지운다. B부를 기다리지 않고 사내 확인(§9)을 먼저 하려는 것이다.

## 5. 빠른 계산기 (`domain/tape_beam.py`)
```python
class BeamCase:   kind: Literal["dcb", "enf"]; e_mpa: float; width_mm: float; arm_mm: float; tape_mm: float
                  crack_mm: float; bonded_mm: float; half_span_mm: float = 0.0       # crack = 하중점(받침) 기준 a
class BeamCurve:  displacement: np.ndarray; force: np.ndarray; arm_stress: np.ndarray; tip_separation: np.ndarray
                  converged: bool; reached_end: bool
def beam_curve(case, law: ModeLaw, end_mm: float, *, steps=60, elements=None) -> BeamCurve;  def initial_stiffness(case, law) -> float
```

- 모델: Hermite 보. DCB는 한 팔 (w, θ), 벌어짐 δ = 2w. ENF는 두 팔이 같은 처짐이라 (w, θ, u), 미끄럼 δ = 2u − (팔 + 테이프 두께)·w′. 균열부는 요소 하나, 붙은 구간은 요소마다 적분점 3개. 되돌림 이력은 없다(단조 하중).
- 풀이: 전체 에너지 Π = ½qᵀKq + Σ∫φ(δ)를 줄인다. 접선(뉴턴) 스텝이 하강 방향이 아니거나 5번 반으로 줄여도 Π가 줄지 않으면 할선(T/δ) 스텝을 쓴다(할선 강성은 δ에 대해 줄기만 하므로 Π가 반드시 준다). 할선 스텝은 Π가 주는 동안 두 배씩(최대 64배) 늘린다 — 없으면 뻣뻣하고 강한 접착제(K 1e5, 강도 20)가 200회 안에 풀리지 않는다. 수렴: 예측 감소량 < 1e-10·Π. ENF는 축 강성이 커서 Π 자체의 반올림 오차가 1e-8·Π 안팎이므로, 예측 감소량이 1e-7·Π 아래로 오면 Π를 비교하지 않고 그 걸음을 그대로 더하고 끝낸다(이 규칙이 없으면 맞게 풀고도 실패로 표시된다). 변위 스텝마다 최대 200회, 실패하면 `converged=False`(예외 아님). 첫 추정은 앞 해를 변위 비로 늘린 값. `reached_end`: DCB는 상한 구간이 붙은 끝에서 1/λ(`support_length`) 안에 들면, ENF는 전 구간이 상하면 참.
- 행렬: 미지수 240 ~ 360개. 이웃한 요소 5개를 묶어 안쪽 절점을 없애는 정적 축약을 되풀이해 푼다(작은 행렬 여러 개를 한 번에). 전체를 밀집 행렬 하나로 풀면 BLAS가 스레드를 띄워, 여러 프로세스가 함께 돌 때 수백 배 느려진다. ENF는 완전히 갈라지면 두 팔이 따로 미끄러지는 특이 행렬이 되므로 u에 총 1e-9·EA/길이의 스프링을 둔다.
- 붙은 구간 분할은 120이 기본(`elements=None`). 480분할과의 차이는 점착제 수준에서 0.04 % 이하, 뻣뻣하고 강한 접착제(K 1e3 ~ 1e5, 강도 5 ~ 20 MPa)의 DCB에서 0.5 % 이하. 60스텝에 1코어 0.05 ~ 0.22 s이고 BLAS 스레드를 쓰지 않는다. 240분할은 1.6배 걸리지만 곡선 차이가 거의 없어 쓰지 않는다. 전단 변형은 넣지 않는다(오차 약 0.3 %). 2차원 요소 모델과의 차이: 초기 강성 +0.4 ~ 2.1 %, 최대 하중 1 % 이하.

## 6. 정할 수 있는 계수와 초기값 (`domain/tape_identify.py`)
```python
class ParamSense:  name: str; rms: float; status: Literal["fit", "weak", "correlated"]; partner: str = ""; correlation: float = 0.0
def identify(case, law, end_mm, *, rms_min=0.01, corr_max=0.9) -> tuple[ParamSense, ...]
class BeamEstimate: modulus: float; strength: float; energy: float; fg: float; fit_error: float
                    senses: tuple[ParamSense, ...]; notes: tuple[str, ...]; stiffness_ratio: float
def estimate(case, displacement, force, *, fg: float = 0.3) -> BeamEstimate
```

- `identify`: 이름은 `modulus`·`strength`·`energy`·`fg`(호출 쪽이 모드에 따라 `coh_e`/`coh_g` … 로 옮긴다). 민감도 = 값을 1.1배·1/1.1배 한 두 곡선의 로그 미분 ÷ 최대 하중, rms가 0.01 미만이면 `weak`. rms가 큰 순서로 받아들이며 이미 받아들인 계수와 상관이 0.9 이상이면 `correlated`(짝 이름과 값). 성립 조건을 어기는 쪽은 한쪽 차분. 120분할·40스텝으로 푼다(60분할은 뻣뻣한 DCB의 분할 오차가 탄성계수 민감도로 보인다). K 1000·강도 20 DCB의 탄성계수는 민감도 0.012(400분할 0.008)로 문턱 바로 위라 "정할 수 있음"으로 나올 수 있다.
- 자체 계산: DCB는 G(rms 0.41 ~ 0.46)와 T(0.02 ~ 0.1)가 정해지고 탄성계수(대부분 0.001 ~ 0.003)는 정할 수 없다. ENF는 구조용 접착제 수준(강도 20 MPa)이면 G·S·탄성계수가 모두 정해지지만, **연한 점착제(전단 강도 0.5 MPa)는 네 계수 모두 0.005 미만이라 ENF로는 모드 II를 정할 수 없다** — 팔이 휘는 동안 미끄럼이 파단 미끄럼의 0.1 ~ 0.5배에 그친다. 화면·MCP는 이 판정을 그대로 알린다.
- `estimate`: 계산기(120분할, 수렴하지 않은 점이 있어도 계속)로 탄성계수·강도·G 세 값을 로그 공간에서 맞춘다. `fg`는 고정.
  - 출발값: 탄성계수 = 초기 강성(최대 하중의 20 %까지 원점 통과 기울기, 점 3개 미만이면 앞 3점)에 맞는 K를 0.1 ~ 1e5 N/mm³에서 로그 이분법으로 구한 값(범위를 넘으면 끝값)의 1·4배. G = 단순 보 이론 — DCB는 최대 하중 뒤 하중이 0.3 ~ 0.95배인 점마다 유효 균열 길이 `L = (1.5·E·I·δ/P)^⅓`로 `P²L²/(b·E·I)`를 구한 중앙값(참값의 1.00 ~ 1.01배), ENF는 초기 직선의 95 % 아래로 내려가 **다시 돌아오지 않는** 첫 점에서 `9P²a²/(16b²Eh³)`. 처음 벗어난 점을 쓰면 더해지는 잡음에서 점이 많을수록 원점 가까이가 걸려 G가 100분의 1로 나온다. ENF와 균열이 자라지 않은 DCB(점 3개 미만, 최대 하중점의 값)는 하한일 뿐이라 1·3배. 강도 = √(K·G)의 0.06·0.16·0.4·1배.
  - 묶음(8 ~ 16개)을 30스텝으로 한 번씩 풀어 나은 것부터 감쇠 최소제곱(LM). 잡음(2차 차분으로 어림)과 0.003을 합친 값의 1.2배 안으로 들어오지 않으면 다음 것도 맞춰 나은 쪽을 쓴다(최대 2개). 이어 60스텝으로 마무리하고, 강도만 0.7·1.4배로 옮긴 자리에서 나머지 둘을 맞춰 더 낮아지면 거기서 다시 맞춘다(뻣뻣한 DCB는 강도가 1.4배쯤인 다른 골이 있다).
  - LM: 기울기는 로그 증분 0.05의 전방 차분으로 구해 걸음마다 고쳐 쓰고(Broyden), 새로 구한 기울기로도 오차가 5 %(마무리 1 %)보다 적게 줄 때만 멈춘다. 한 걸음 ±1.1, 최대 10회. 성립 조건을 어기는 후보는 G를 하한의 1.05배로 올려 푼다.
- 오차 `fit_error` = 하중 차이 rms ÷ 최대 하중. 5 % 초과면 notes에 "참고용". `senses`의 `weak`·`correlated` 계수는 값이 있어도 "정할 수 없음"으로 알린다. G가 `fit`이어도 균열이 자라기 전(끝 벌어짐 < 파단)에 끝난 곡선이면 고정한 `fg`에 따라 15 ~ 30 % 달라지므로 더 큰 변위까지 재라고 알린다. 측정 점 10개 미만·변위가 늘지 않음·하중 최댓값 ≤ 0은 INVALID_INPUT.
- `stiffness_ratio` = 측정한 초기 강성 ÷ 테이프가 아주 뻣뻣할 때(K 1e5 N/mm³)의 강성. 하중이 반폭 값이거나 변위가 두 배여도 연한 테이프로 0.5 % 안에 맞아 버리므로 오차만으로는 알 수 없다. 1.1배를 넘으면 "1배를 넘을 수 없으니 치수·하중 단위 확인", 가장 연한 점착제(E 0.06·G 0.02 MPa)로 계산한 비의 0.9배보다 낮으면 "하중 폭·장비 변위 확인", 갇힌 점착제(E 1.8 MPa의 17배 = 31, G 10 MPa)로 계산한 비보다 낮으면 "연한 점착제면 정상, 구조용이면 확인"을 notes에 적는다. 비가 0.55 아래인 연한 테이프에 하중을 두 배로 넣은 것은 알아낼 수 없다.
- 변위 영점이 0.1 mm 어긋나도 오차는 0.002 ~ 0.024로 작은데 탄성계수는 0.25 ~ 0.53배, ENF의 G는 0.80 ~ 0.93배가 된다(DCB의 G는 1.01배) — 처음 휘어진 구간을 빼고 영점을 맞춘 곡선을 넣는다.
- 자체 시험(계산 곡선에 잡음을 넣고 참값 되찾기, 16개 사례 × 20 seed, 정할 수 있는 값이 G ±15 %·강도 ±30 % 안인가): 하중에 **비례하는** 잡음 1 %(60점)에서 1회, 최대 하중 기준으로 **더한** 잡음 60점 1 %·200점 0.5 %·1000점 0.1 %에서 4·0·0회가 벗어났다(각 320회, 예전 방식은 5·40·68·75회). 남은 5회(ENF의 G 0.85 ~ 1.20배, 뻣뻣한 DCB의 강도 0.75 ~ 0.76배) 가운데 넷은 찾은 오차가 참값의 오차보다 작아 잡음의 한계고, 하나는 다른 골이다. 1코어 보통 2 ~ 4 s, 뻣뻣한 DCB(K 1000 이상, 강도 5 MPa 이상) 4 ~ 8 s. 정할 수 없는 계수는 흩어진다. B부 화면에서는 UI 스레드 밖에서 부른다.

## 7. 정적 목적함수
`stiffness`(초기 강성)·`max_load`·R²(곡선 일치도)는 있는 것을 쓴다. `failure_energy`는 하중이 절반으로 떨어진 곡선에서만 값이 나와 DCB에 맞지 않으므로 지표 하나만 더한다.

- `curves.absorbed_energy(curve, x_range=None) -> float`: ∫F dδ(mJ), 사다리꼴, 구간 끝은 선형 보간.
- `curves.feature_value(name, summary, impact, curve=None)`: `"absorbed_energy"`면 curve 전체의 값(없으면 None). 다른 이름의 동작은 그대로.
- `objectives.evaluate`: 이 지표는 측정·해석이 겹치는 변위 구간에서 두 값을 구한다. 겹침이 `min_overlap_fraction`보다 짧으면 `not_evaluated`. `_METRIC_UNITS["absorbed_energy"] = U.ENERGY`.
- `MetricSummary`에는 필드를 더하지 않는다(가상 시험 결과 파일이 바뀐다). 목적함수·게이트 프로필 파일은 B부.

**혼합 모드 식은 넣지 않는다.** 단계 26 §3은 T2에서 더한다고 적었지만 DCB는 모드 I, ENF는 모드 II만 쓰고 계산기도 한 방향씩 푼다. 쓰는 곳이 생기는 T3·T4에서 더한다. 카드의 혼합 모드는 LS-DYNA가 계산한다.

## 8. A부가 건드리는 기존 파일 · 구현 묶음 · 시험
기존 파일은 `domain/curves.py`·`domain/objectives.py` 둘뿐이고 UI는 0개다. 문서는 `docs/contracts/README.md`(이 단계 행)와 구현 때 `docs/decisions.md`. 2026-12-23에 `origin/main` 대비 변경 파일을 비교했다: 레시피 라이브러리·도움말·원격 HPC 감시·소형충격 PCB 기본 재료 브랜치는 두 코드 파일을 고치지 않는다. 문서 두 파일은 줄 추가라 병합 때 양쪽을 모두 남기면 된다. `test_module_independence.py`·`bootstrap.py`·`cli.py`·`ports.py`·`deck.py`·`output.py`·`mock.py`는 A부에서 고치지 않는다.

| 묶음 | 새 파일 | 시험 파일 | 순서 |
| --- | --- | --- | --- |
| ① 형상·메쉬 | `domain/tape_static.py`·`tape_stack.py`·`tape_mesh.py` | `test_tape_static_spec.py`·`test_tape_stack.py`·`test_tape_mesh.py` | 바로 |
| ② 계산기·지표 | `domain/tape_beam.py`·`tape_identify.py`, 고침 `curves.py`·`objectives.py` | `test_tape_beam.py`·`test_tape_identify.py`·`test_absorbed_energy.py` | 바로(①과 병렬) |
| ③ 덱·점검 | `domain/tape_plan.py`·`energy_check.py`, `lsdyna/tape_deck.py`·`energies.py`, `tools/tape_static_decks.py` | `test_tape_plan.py`·`test_energy_check.py`·`test_tape_deck.py`·`test_energies.py`·`test_tape_independence.py`, `tests/integration/test_tape_static_tool.py` | 위 시그니처로 시작, ①② 뒤 시험 |

필수 시험과 허용 오차(재료 = [K N/mm³, 강도, G, fg], E 70000, 폭 25, 팔 3 mm):

| 시험 | 기준값 | 허용 |
| --- | --- | --- |
| DCB 초기 강성 | `C = 2/(EI)·(a³/3 + a²/λ + a/λ² + 1/(2λ³))`(균열 끝 회전 보정), K 38.5 ~ 1e6 | 0.05 % |
| ENF 초기 강성(테이프 0.001 mm, K 1e6) | `8Ebh³/(3a³ + 2L³)`(L = 스팬/2) | 1 % |
| DCB 곡선 [840, .5, .045, .3], a 50, 붙은 150, 끝 8 mm·40스텝 | δ 0.4·2·4·8 → 12.42·28.18·19.90·14.06 N, 최대 31.52 | 0.3 % |
| DCB 곡선 [38.5, .48, .5, .3], 끝 30 mm·40스텝 | δ 1.5·7.5·15·30 → 34.02·87.13·62.73·44.23 N | 0.3 % |
| ENF 곡선 [316, 1.38, .06, .3], a 30, 붙은 70, L 50, 테이프 0.001 mm, 끝 3 mm·40스텝 | δ 0.15·0.75·1.5·3 → 113.2·329.1·581.8·1138.8 N | 0.3 % |
| ENF 곡선 [400, 5, .5, .2], 같은 시편, 끝 6 mm·40스텝 | δ 0.3·1.5·3·6 → 247.2·791.6·1210.3·2292.0 N | 0.3 % |
| DCB 정상 전파 구간 G | `P²(a_e + 1/λ)²/(b·EI)`(a_e = 컴플라이언스로 구한 균열 길이) 중앙값 = 입력 G | 2 % |
| 판정 | DCB 연질: `energy` fit·`modulus` weak. ENF [.75, .5, 1, .3]: 모두 weak. ENF [400, 20, 2, .2]: energy·strength·modulus fit | 일치 |
| 추정(고정 seed): 비례 잡음 1 %, 더한 잡음 60점 1 %·200점 0.5 %·1000점 0.1 % | 정할 수 있는 계수 | G ±15 %, 강도 ±30 % |
| 메쉬 | 기본 DCB 6,510요소·9,264절점, ENF 시편 4,200·6,176. 같은 입력이면 같은 지문. 위아래 팔이 나눠 쓰는 절점 0개(균열부) | 정확히 |
| 메쉬 부피 · 하중 | 팔·테이프 반폭 부피 · `velocity_curve` 적분 = 끝 변위 | 1e-9 · 0.5 % |
| 덱 | 기본 DCB·ENF golden 파일, 모든 줄 80자 이하·ID 8자 이하, 고정과 처방 운동이 같은 절점·같은 방향에 겹치지 않음, 속도 필드 0 | 정확히 |
| 에너지 점검 · 흡수 에너지 | 만든 glstat 글·binout 사전의 비율과 5 % 경계 양쪽, 끌려가는 지그를 뺀 비율, NaN·무한대 표시 · 삼각형 곡선, 겹침 구간·겹침 부족, 기존 지표 불변 | 1e-6 · 1e-9 |

곡선 기준값은 다른 풀이기(scipy, 300분할)로 따로 계산한 값이고, numpy 원형은 여기에 0.05 % 안으로 맞았다. 표의 곡선은 모두 `converged=True`여야 한다. 계산 시간은 목표 1 s, 시험 한도 3 s(느린 CI).
A부 완료 기준: 위 시험 + 기존 전체 시험 + `test_layering.py` 통과, 기존 덱 golden 불변.

## 9. 사내 확인 필요 (LS-DYNA 실행 — 여기서 확인하지 못함)
① IHQ 6·QM 1.0인 팔의 굽힘 강성(초기 강성 비교) ② secforc 부호(인장 +)와 binout 이름 ③ 균열면 접촉의 관통·진동(필름 강성, 기본 penalty) ④ binout glstat의 `kinetic_energy`·`internal_energy`·`hourglass_energy` 이름과 지워진 요소 에너지 포함 여부 ⑤ cohesive 요소의 실제 시간 간격 ⑥ 실행 시간. 확인 덱 두 개(§4)로 한 번에 본다. ①②가 틀리면 덱 작성기의 상수·부호만 고치면 된다.

# B부 — 연결 (다른 PR 병합 뒤, 상세는 그때 보강)
공통 불변식: 기존 PKG 프로젝트의 저장 파일·해시·덱은 **바이트까지 같다**. 새 필드는 모두 `OMIT_DEFAULT`이고, 병합 전에 만든 golden 프로젝트로 고정한다.

## B1. T2-1 — 시편 저장과 시편 설계 탭
결정: `PackageSpec.kind`에 `"tape"`, `tape: TapeCoupon | None`을 더한다(`packages` 저장소를 같이 써서 프로젝트·방법·선택 화면을 새로 만들지 않는다). `layers`는 치수에서 만드는 파생 재료 슬롯 3개(팔·테이프·팔)이고 직접 고칠 수 없다. `Geometry.tape: TapeAssembly | None`을 더하고 `deck.build`가 `chit`과 같은 자리에서 가른다.

`kind`로 갈리는 곳 전수와 처리(줄 번호는 커밋 947d5f1 기준):

| 처리 | 위치 |
| --- | --- |
| tape 가지 추가 | `geometry.py` 77(외곽)·215~230(검증)·213·354(`cohesive` 모드는 tape 시편의 테이프 층에만 허용)·418·427·567(적층 굽힘 전용, tape는 자기 문구로 거절), `chit_spec.py` 239(형상 해시, layered·imported 바이트 불변), `knowledge/stack.py` 33(None), `agent/tools/model.py` 152·213·294·312(get·patch·모드 목록) |
| 시험–시편 짝 거절 문구 | `recipe_compiler.py` 356, `virtual_test_service.py` 197, `bend_recipes.py` 822 — `IMPORTED_UNSUPPORTED_MSG`는 tape에 맞지 않으므로 `package_test_issue(pkg, test_id)` 한 함수로 모은다. PKG를 테이프 시험에 쓰는 것도 같은 함수가 막는다 |
| 소형충격에서 거절 | `chit_geometry.py` 119·390·437·477·492·529·540·544·667, `chit_mesh.py` 506, `rig_recipes.py` 335·415·459, `chit_deck.py` 322·670 — 입구(`rig_recipes`, 위 함수)에서 한 번 막고 안쪽은 고치지 않는다 |
| 그대로 | `package_import.py` 99·159, `package_import_panel.py` 136, `project_service.py` 134·1090, `verify_plan.py` 197, `knowledge_service.py` 588, `material_advisor.py` 83·95(파생 `layers`로 충분), `mock.py` 70·331 |
| 화면 | `model_page.py` 174·323·328·385·399·406·503·547·556·582·641·842·956·965, `stage_page.py` 334, `combo_tabs.py` 41, `method_panel.py` 524, `model_editors.py` 152·1104 — "layered가 아니면 가져온 모델"로 읽는 곳을 모두 고친다 |

- 화면: 탭 이름 "시편 설계"(내부 키·저장된 화면 상태는 그대로), 위쪽 [PKG | 테이프 시편]. 듀폰 프레임은 T3까지 고를 수 없는 항목과 이유로 보인다. 그림은 `TapeAssembly` 옆면(하중점·a·테이프)에 치수를 적는다.
- 위험: 화면 14곳을 놓치면 테이프 시편이 "가져온 모델"로 보인다 → `kind` 비교를 `geometry.py`의 판정 함수로 모으고 문자열 비교가 남지 않음을 시험으로 고정한다. "PKG"라는 말은 결과·리포트에 남겨도 되는 곳과 "시편"으로 바꿀 곳을 병합 뒤 목록으로 정한다.
- 완료 기준: 테이프 시편 만들기·저장·다시 열기·재료 지정(테이프 = cohesive 하나), `package_get`·`package_patch` 왕복, 기존 golden 불변.

## B2. T2-2 — 시험·레시피·실행 연결
- **TestKind** `tape.dcb@1`·`tape.enf@1`(`model_tab` 하나 "테이프 정적", `rate` static, `curve` force_displacement, `mass_scaling` 참, `fit_keys` = 모드별 G·강도), `recipe_link` 새 종류 `"tape"`. 종료 시간 = `plan_load`. 시편 `kind`와 시험이 다르면 `package_test_issue`가 막는다.
- **시험 레시피**: `TapeStaticJig` + 케이스별 하중(끝 변위, 시간, DT2MS). DCB·ENF를 한 레시피로 확정하고 한쪽 시편만 있으면 그쪽만 확정한다. 시편 해시·메쉬 지문을 함께 굳힌다(단계 13·18과 같은 흐름).
- **라이브러리**: `RecipeLibraryKind` 어댑터 하나, 내보내기는 지그·마찰·메쉬만(시편 치수·하중은 저장하지 않음), 내장 기본 레시피 1개(이 문서 기본값).
- **Mock**: `tape_beam.beam_curve`를 그대로 응답으로 쓴다(채널 이름이 같아 읽는 쪽은 그대로). 목적함수 `tape_static_v1`(stiffness·max_load·absorbed_energy 가중 1씩, `r2_weight` 0.5, `stiffness_fraction` 0.5)과 게이트 `tape_static_qualification_v1`을 새 파일로 더한다. `feature_value`를 부르는 다른 곳(`verify_run` 245, `pipeline` 452, `fit_advisor` 283, `virtual_test_service` 207·305)에 curve를 넘긴다.
- **피팅 키**: `fit_key_options`·`fit_advise`가 `identify` 결과를 사유로 보이고, 정할 수 없는 계수는 기본 체크하지 않는다(막지는 않음). 데이터가 있으면 [초기값 추정]으로 `estimate` 값을 제안하고 사람이 적용한다.
- **MCP**: 시험 레시피 읽기(R0)·지그와 조건 고치기(R1), 확정은 기존 정책대로. 도구를 더하므로 `TOOLSET_VERSION`과 스냅숏을 올리고 도구 수 상한(단계 20)을 병합 시점에 다시 센다.
- **연한 점착제의 모드 II**: ENF로 정할 수 없으면 T3의 듀폰 면내 시험에서 속도 값을 낮춘 케이스로 정한다(2026-12-23 사용자 결정, 저속용 시험을 따로 만들지 않음). 저속 케이스는 속도 항을 끄고 §4의 준정적 하중 시간으로 풀어 정적 단계에서 피팅한다(실제 저속 시간 그대로는 스텝이 너무 많다). 그때까지 화면은 "정할 수 없음"으로 알리고 입력값을 쓴다.
- **GPU 차단**: 컴파일에서 `solver_mode == "gpu"`면 오류("테이프 요소는 GPU Dyna가 지원하지 않는다 — LS-DYNA 프로필을 고른다"), 덱 작성기에서 한 번 더. GPU 뒤 LS-DYNA 확인 경로(`run_service.py` 216, `agent_policy.py` 248)는 테이프 시험에 열지 않는다.
- **결과**: `output.py`의 `_extra_flags`에 에너지 점검을 잇는다(테이프 시험만 — 기존 결과 플래그 불변). 확정(예전 Lock) 뒤 T3에서 속도 항만 피팅한다.
- 템플릿 1개(DCB+ENF, Mock으로 바로 실행), 도움말 yaml(시편·지그 용어, "정할 수 없음"의 뜻), 화면 갈무리.
- 위험: 레시피 종류를 가정한 분기(3번 상태 열·4번 경고·발행·리포트)를 놓침 → 병합 뒤 `recipe_link` 사용처 전수 표를 만들고 시작한다. 측정 변위에 기계 컴플라이언스가 섞이면 초기 강성이 낮게 나온다 → 데이터 등록 안내문에 적는다(보정 기능은 넣지 않음).
- 완료 기준: 템플릿에서 확정 → Mock 피팅으로 `coh_g1c`·`coh_t0` 되찾음(5 %·10 %) → 게이트 → 확정까지 GUI·MCP 각각 E2E, GPU 프로필 거절, 기존 golden 불변.

## 가정
측정 데이터는 전체 폭 하중(N)과 하중점 변위(mm, DCB는 벌어짐 전체)다. 두 팔은 두께와 재료가 같다(비대칭 시편은 모드가 섞여 넣지 않는다). 소성 팔도 덱은 되지만 계산기는 탄성만 다룬다(항복 경고).

## 구현 때 `docs/decisions.md`에 쓸 문장
- 단계 27 T2 A부: 테이프 정적 해석은 반폭 모델 + 준정적 외연(팔 1차 주기의 30배(DCB)·15배(ENF), 앞 10 % cos 램프)으로 하고 운동 에너지 5 %를 점검한다 · 속도를 갑자기 주면 최대 하중이 20 ~ 60 % 틀리고, 이 시간이면 2 % 안팎.
- 단계 27 T2 A부: 초기값은 단순 보 식으로 출발해 1차원 계산기를 측정 곡선에 맞춰 구하고, 정할 수 없는 계수는 값과 함께 그렇다고 알린다 · 식만 쓰면 강도가 5배까지 틀리고, 연한 점착제의 ENF는 원리상 모드 II를 정하지 못함.
- 단계 27 T2 A부: 혼합 모드 식은 T2에 넣지 않고 T3·T4로 미룬다(단계 26 §3을 고침) · 쓰는 곳이 없음.
