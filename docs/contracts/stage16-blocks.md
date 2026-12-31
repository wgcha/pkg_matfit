# 단계 16 — 다단 블록(복합재) PKG 계약 (PR A: 데이터·검사·3점굽힘)

배경: 가로세로 치수가 다른 복합재(블록)를 여러 개 쌓는다(SiP: 한 블록 윗면에 여러 블록 나란히 가능).
블록 사이는 TIED로 묶고, 블록 안 층은 지금처럼 `bonded_to_below`(절점 공유)다. 위치(dx·dy)는 PKG 속성이다.
목업·결정: 프로젝트 공유 폴더 `contracts/multi-block-pkg-draft.md`, `contracts/pkg-test-recipe-split-plan.md`.
이 문서는 PR A 범위다. 소형충격(CHIT)은 PR B, PKG 탭 화면은 PR C에서 한다.

## 0. 불변 규칙(가장 중요)
- `blocks == ()`인 PKG(= 지금의 모든 PKG)는 **지금 코드 경로를 그대로** 탄다. 해시·JSON 바이트·메쉬·덱 바이트·메쉬 지문·Mock 응답이 모두 바뀌지 않아야 한다.
  새 경로는 `if pkg.blocks:` 분기로만 들어간다.
- 새 필드는 모두 `OMIT_DEFAULT`다. 기본값이면 저장 JSON과 해시에서 빠진다.

## 1. 데이터(`domain/geometry.py`)
```python
@dataclass(frozen=True, slots=True)
class Block:
    name: str                 # PKG 안에서 유일, ^[a-z0-9_]+$
    length_mm: float          # PKG x(길이) 방향
    width_mm: float           # PKG y(폭) 방향
    on_block: int = -1        # 놓이는 블록 인덱스. blocks[0]만 -1(바닥 기준), 나머지는 0 ≤ on_block < 자기 인덱스
    offset_x_mm: float = 0.0  # 놓이는 블록 중심 → 이 블록 중심(PKG x)
    offset_y_mm: float = 0.0  # (PKG y)

class Layer:   # 기존 + 
    block: int = field(default=0, metadata={OMIT_DEFAULT: True})

class PackageSpec:   # 기존 +
    blocks: tuple[Block, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
```
- `blocks`가 비어 있으면 단일 블록이고 지금과 같다. 블록이 있으면 `blocks[0]`의 길이·폭 = `PackageSpec.length_mm/width_mm`(PKG 외곽)이고 오프셋은 0이다.
- `layers`는 블록 순서로 평탄화한다. 블록 0의 층(아래→위), 블록 1의 층, … 순이고 각 `Layer.block`이 소속을 가리킨다.
  재료 키·재료 모드·피팅 키 후보는 이 평탄 목록을 그대로 쓴다(변경 없음).
- `package_height(pkg)` = 블록 윗면 최대 높이. 블록 k의 밑면 z = 놓이는 블록의 윗면 z.
- `package_geometry_hash`(`domain/chit_spec.py`): 블록이 없으면 지금 식을 바이트 그대로 쓴다. 블록이 있으면 같은 dict에 `"blocks": [(name, L, W, on_block, dx, dy)]`를 더하고,
  층 튜플에 block 인덱스를 더한다. 재료 모드는 계속 넣지 않는다.
- 프로젝트 JSON 읽기·쓰기(PackageSpec 역직렬화 위치)에서 `blocks`·`Layer.block`을 읽는다. 없으면 기본값이다.

## 2. 검사 `validate_package`(INVALID_INPUT, 경로 `package.blocks[i].<필드>` 등)
블록이 없으면 지금 규칙(층 ≤ `MAX_LAYERS`=10 포함) 그대로다. 블록이 있으면 아래 규칙을 쓴다.
1. 블록 수 1~5(2026-12-31 사용자 요청으로 4 → 5). 이름 유일·형식. 길이·폭 > 0.
2. `blocks[0]`: on_block = -1, 오프셋 0, 길이·폭 = PackageSpec 값. 나머지: 0 ≤ on_block < 자기 인덱스.
3. 위 블록 L ≤ 놓이는 블록 L, W ≤ 놓이는 블록 W.
4. |dx| ≤ (Lp − L)/2 + 1e-9, |dy| ≤ (Wp − W)/2 + 1e-9. 경계값은 허용한다. 위반 메시지에는 넘친 mm와 허용 범위를 쓴다(예: "블록 top dx 6.5 mm: 놓이는 블록 base 엣지를 1.5 mm 넘는다 — 허용 −5.0 ~ 5.0 mm").
5. 같은 블록 위에 놓인 형제 블록끼리 평면 내부가 겹치면 오류다(변 맞닿음은 허용, 허용차 1e-9).
6. 블록마다 층 1~10개, PKG 전체 층 ≤ 50(블록 5 × 층 10). 층이 블록 순서로 연속인지, `Layer.block` 범위도 본다. 층 이름은 PKG 전체에서 유일하다(기존 규칙 유지).
7. `kind="imported"`이면 `blocks`는 비어 있어야 한다.

## 3. 3점굽힘·4점굽힘 형상 `build_geometry`(블록 경로)
좌표는 지금과 같다. x = span 방향(중심 0), y = 0~폭, z = 두께(위 +), 시편 맨 아래 z = 0.
- **PKG → 굽힘 좌표**: `bend_line="along_width"`이면 (x, y) = (PKG x, PKG y), `"along_length"`이면 (x, y) = (PKG y, PKG x)이고 길이·폭도 맞바꾼다.
  블록 중심은 x_c = 누적 dx, y_c = 폭/2 + 누적 dy로 놓는다(축이 바뀌면 같이 바꾼다).
- **후면(`orientation="rear"`)**: span 축(x) 기준 180° 회전이다. 즉 y → 폭 − y, z → H − z(H = 총 높이)이고, 블록 안 층 순서와 접합 플래그는 `_orient_layers`와 같은 규칙으로 뒤집는다. 그래서 블록 1(바닥 블록)이 맨 위로 가고 위 블록들은 아래로 매달린다.
- `Geometry`에 `blocks: tuple[BlockGeom, ...] = ()`(OMIT_DEFAULT)을 더한다.
  - `BlockGeom`: name, index, on_block, x0, x1, y0, y1, 층(배치 방향 적용, 아래→위), layer_z(절대 z).
  - 블록 경로에서 `Geometry.layers`·`layer_z`는 **블록 1(바닥 블록)의 층·경계**로 둔다(길이 = 층 수 + 1 규칙 유지). 나머지는 `blocks`로만 본다.
  - `length_mm`·`width_mm`·span 검사·스팬 이동 검사는 블록 1 외곽 기준이다(지금 그대로).
- **가압 지그 높이**(보완 12-14): 가압 원호와 시편 윗면의 **실제 최소 간격**이 initial_gap이 되게 둔다.
  - 중심 z = max_b( top_b + √(R² − d_b²) ) + initial_gap. b = x 범위(닫힌 구간)가 [x − R, x + R]와 겹치는 블록, d_b = x에서 블록 b의 x 범위까지 거리(x를 덮으면 0).
  - x를 덮는 블록이 가장 높으면 top + R + gap이라 지금 식과 같다.
  - 4점굽힘에서 두 가압 원통의 중심 z가 1e-6 mm보다 다르면 INVALID_INPUT("4점 가압선 아래 높이가 다르다")이다.
  - 전면에서 블록 엣지가 **열린 구간** (x − R, x + R) 안에 있으면 severity="warning" Issue("가압선이 블록 모서리에 걸린다")를 낸다(검사 실패는 아님). 엣지가 정확히 x ± R이면 경고하지 않는다.
- **지지 지그 높이**: 지지 원통 윗점 z = 그 지지선 위 시편 밑면 높이다.
  - 전면은 블록 1 밑면 z = 0이므로 지금과 같다.
  - 후면은 블록 1 밑면(이 경우 위 블록들 사이) 높이다.
  - 후면에서 위 블록의 x 범위가 [xs − Rs, xs + Rs]와 겹치면 INVALID_INPUT("블록 <name>이 지지선 x=<xs>에 걸린다 — dx 또는 span 조정")이다(사용자 결정 12-14).
- `flexure = FlexureGeometry(span, 폭 = 블록 1 폭, 두께 = H)`. 보 이론 환산은 근사다(§6 경고).

## 4. 메쉬 `mesh_hexa`(블록 경로)
- **블록마다 따로 격자를 만든다.**
  - x 격자 = `_axis(breaks, target_x)`. breaks는 블록 x0·x1, 블록 안의 0.0과 지그 center_x, 그리고 바로 위·아래 블록의 x 엣지 중 **조각을 만들지 않는 것**(그 선을 넣어도 모든 구간 ≥ 0.5 × target_x)이다.
  - y 격자도 같은 규칙이다(target_y, 엣지만).
  - 층 z 분할·`bonded_to_below` 평면 공유·비접합 경계 세그먼트 세트는 블록 안에서 지금 규칙 그대로 쓴다.
- **블록 사이 절점은 공유하지 않는다.**
  - TIED 세트: slave = 위 블록의 놓이는 쪽 면(전면: 밑면 −z, 후면: 윗면 +z), master = 놓이는 블록에서 그 면과 맞닿는 면 중 위 블록 평면 범위와 겹치는 면이다.
  - 세트 이름은 `tied_<block>_slave`, `tied_<block>_master`이고, set_id는 301부터 2개씩 쓴다.
- **파트**: 층 파트 ID = 평탄 층 순서 1..N(≤ 50)이고, 이름 = 층 이름이다. 지그는 지금처럼 101+m이다.
- **접촉 면 세트**
  - 전면: `specimen_top` = 위로 드러난 모든 윗면(블록 윗면에서 그 위에 놓인 블록 평면을 뺀 부분) + 블록 1이 아닌 블록의 옆면(±x, ±y 바깥 법선). `specimen_bottom` = 블록 1 밑면.
  - (보완 12-14) 조각 규칙으로 자식 엣지 선을 넣지 않아 일부만 덮인 요소면은 `specimen_top`에 **남긴다**(보수적: 드러난 부분의 접촉을 잃지 않음). 완전히 덮인 요소면만 뺀다.
  - 후면: 위아래를 바꿔 같은 규칙을 쓴다.
- 탄성 지그 축 분할 `_jig_ny`의 기준 ny = **블록 1의 y 분할 수**로 둔다(작은 R 수정 PR 32 동작 유지).

## 5. 메쉬 검사 `check_mesh`(블록 경로)
지금 항목 이름은 그대로 두고, 블록에 맞게 판정한다.
- `shared_interface_nodes`: 블록 안 접합 층끼리만 본다.
- `initial_penetration`: 시편 전체 bbox 대신 **블록별 상자**로 본다. 지그 절점이 어느 블록 상자 내부에 있으면 실패다.
- `mid_span_gap`(보완 12-14): 블록 없는 경로는 지금 알고리즘 그대로다. 블록 경로는 가압 원통마다 |x_n − x| ≤ R(+1e-9)인 시편 윗면 절점의 연직 간격 zc − √(R² − (x_n − x)²) − z_n의 최솟값을 initial_gap과 비교한다(허용 오차는 지금과 같음).
- `contact_sets`: 필수 세트에 tied 세트를 더한다.
- 새 항목 `tied_interface`: slave 절점 100%가 master 평면 위(|z − z_if| ≤ 1e-9)이고 놓이는 블록 평면 범위 안이어야 한다. 한 절점이 두 slave 세트에 들어가면 실패다.
- 새 항목 `min_inplane_size`: 시편 x·y 요소 폭 최솟값 ≥ 0.1 × 해당 target이어야 한다. 실패 문구는 "블록 엣지와 지그 선이 가까워 얇은 요소 — dx 또는 스팬 이동을 조정"이다.
  - 블록이 없는 경로에는 이 두 항목을 넣지 않는다(지금 결과 목록 그대로).

## 6. 덱·Mock·컴파일 경고
- `infrastructure/solvers/lsdyna/deck.py`
  - 지그 접촉 카드는 지금과 같고 순서도 같다(rcforc 순번 = 지그 순서 1..n, 출력 매핑 불변).
  - 그 **뒤에** 블록마다 `*CONTACT_TIED_SURFACE_TO_SURFACE`(ssid = tied slave, msid = tied master, sstyp = mstyp = 0)를 둔다. TIED는 항상 지그 접촉 뒤에 온다.
- `infrastructure/solvers/mock.py`
  - 블록이 있으면 굽힘 EI는 가압선(x = 가압 원통 x, 4점은 중앙) 단면으로 계산한다. 그 선을 지나는 블록들의 층 사각형(폭 = 블록 y폭, z 범위, E)을 변환단면 중립축으로 계산한다.
  - (보완 12-14) 단면에 드는 블록은 x 범위의 열린 구간으로 판정하고, EI = ( EI(x − ε) + EI(x + ε) ) / 2, ε = 1e-6 mm로 둔다. 가압선이 형제 블록 경계에 있어도 폭을 두 번 세지 않는다.
  - 블록이 없으면 지금 함수 그대로 쓴다.
- 컴파일(`application/recipe_compiler.py`): 굽힘 케이스의 PKG에 블록이 2개 이상이면 경고 "블록 적층 PKG: 보 이론 굽힘 응력(3FL/2bh²)은 근사 — 하중-변위로 비교 권장"을 낸다.
- 소형충격: `chit_geometry.validate_chit`·`build_assembly`는 블록 PKG를 INVALID_INPUT으로 거절한다("블록 적층 PKG는 소형충격에서 아직 지원하지 않는다(다음 단계)"). PR B에서 푼다.
- 화면(PackageEditor)은 이번 범위가 아니다. 블록 PKG는 JSON·테스트로만 만든다. 편집기에서 블록 PKG를 다시 저장하면 검사 오류로 막히면 된다(데이터 손실 없음).

## 7. 필수 테스트(PR A 완료 기준)
1. **변경 전 골든**(코드 수정 전에 먼저 만들어 커밋)
   - 3점굽힘 model.k sha256: 지그 R 기본, 0.1, 0.05 × 받침·압자 재질 rigid·steel·aluminum, 전면·후면, along_width·along_length, 4점굽힘 1종. `tests/fixtures/legacy_bend_decks.json`에 {설정: sha256} 형태로 둔다.
   - 같은 설정의 mesh fingerprint.
   - `package_geometry_hash`, 프로젝트 JSON 바이트(템플릿 프로젝트 1개).
   - 수정 뒤 모두 일치해야 한다.
2. **검사 표 테스트**: §2 규칙 각각의 통과·실패를 본다(경계값, 넘침 메시지, 형제 겹침, 맞닿음 허용, 크기 초과, 층 수).
3. **형상**: 2블록 전면·후면 × along_width·along_length에서 블록 좌표, 가압 높이, 후면 지지선 걸림 오류, 4점 높이 불일치 오류를 확인한다.
4. **메쉬**: 2블록과 나란히 3블록(전면·후면)에서 다음을 확인한다.
   - Jacobian > 0, 종횡비 통과.
   - `tied_interface` 통과, 블록 사이 공유 절점 0.
   - 드러난 윗면 면적이 해석값과 같다(자식 엣지 선이 모두 들어간 경우). 조각 규칙으로 선을 뺀 경우 해석값 이상, 해석값 + 부분 덮임 요소면 면적 이하다.
   - (보완 12-14) 전면 가압선이 블록 모서리에 걸리는 경우(엣지가 (x − R, x + R) 안, 엣지 = x ± R 둘 다)에 메쉬를 실제로 만들어 `check_mesh`가 모두 통과하고 실제 원호 최소 간격 = initial_gap임을 확인한다(along_width·along_length, 2블록 탑·3블록 나란히).
   - 조각 요소 규칙: 엣지가 0.03 mm 차이일 때 그 선을 넣지 않는다.
   - 작은 R(0.05, steel) 블록 경로도 통과한다.
5. **퇴화 비교**: 블록 2 = 블록 1과 같은 크기·dx = dy = 0(2+3층)과 1블록 5층 PKG를 비교한다.
   - 요소 중심 좌표 집합과 요소 수가 같아야 한다.
   - 노드는 TIED 면에서만 중복되어야 한다.
6. **덱**
   - 블록 덱에서 TIED 카드가 지그 접촉 뒤에 있고, 지그 접촉 순번과 출력 매핑 punch_force 채널 ID가 블록 없는 덱과 같아야 한다.
   - Mock 경로로 모델 생성부터 실행까지(통합) 끝나야 한다.
7. 소형충격 거절, 컴파일 경고, Mock EI(블록 없는 경로 결과 불변)를 확인한다.
8. 전체 스위트: `pytest tests/unit`, `pytest tests/integration`(**따로 실행** — conftest 이름 충돌)을 돌린다.
   - main e9ca58c에서 이미 실패하는 6건은 그대로 두고, 다른 실패는 0이어야 한다.
   - 기존 실패 6건: test_local_library `C:outside.k`, test_mock_chit compact_impact·compact_urethane, test_user_settings pinned, test_local_process timeout·cancel.

## 8. 보완 이력
- 12-14 검증 1차: 가압 높이를 원호 실제 간격 기준으로, `mid_span_gap` 블록 경로 판정, 모서리 경고 열린 구간, 부분 덮임 요소면 유지, Mock 단면 x ± ε 평균. TIED 세그먼트 세트 ID 301+는 탄성 지그 노드 세트 ID와 번호가 겹치지만 세트 종류가 달라 유지한다(키워드 매뉴얼: 세트 ID는 종류별로 유일).
- 12-14 구현 반영: `mid_span_gap` 블록 경로는 원호 끝 절점(|x_n − x| = R)도 넣는다. 가압 높이 규칙이 닫힌 구간이라, x ± R에 엣지가 있는 블록이 가장 높을 때 맞는 메쉬가 실패하지 않게 하려는 것이다.
