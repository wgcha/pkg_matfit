# 단계 16 PR B — 다단 블록 PKG 소형충격(CHIT) 계약

배경: PR A(`stage16-blocks.md`)로 블록 PKG의 데이터·검사·3점/4점굽힘이 들어갔다. 지금 CHIT와 간이 충격(impact.compact)은 블록 PKG를 INVALID_INPUT으로 막는다.
이 PR은 CHIT에서 막힘을 풀고 조립·메쉬·검사·덱·Mock을 블록에 맞춘다. 블록 데이터·검사 규칙(§1–§2)과 좌표 규칙은 PR A 계약을 그대로 쓴다.
범위 밖: 마찰 GUI·레시피 분리(PR D·E), PKG 탭 화면(PR C), 간이 충격(계속 거절).
경로는 `src/ap_pkg_matfit/` 기준이다. 줄 번호는 main 0e3afe5 기준이며 참고용이다.

## 0. 불변 규칙(가장 중요)
- `pkg.blocks == ()`인 CHIT 경로는 **바이트 그대로**다. model.k·case.k·output_mapping·메쉬·검사 목록·IdPlan·레시피 해시·Mock 곡선이 모두 같아야 한다.
- 새 동작은 `if pkg.blocks:` / `if asm.blocks:` 분기, 키워드 기본값, OMIT_DEFAULT 필드로만 들어간다. 공유 함수(`_package_block`, `id_counts`, `unbonded_pairs`, `_checks`)는 블록이 없을 때 지금과 같은 값을 내야 한다.

## 1. 변경 전 골든(코드 수정 전 첫 커밋)
- `tests/fixtures/legacy_chit.py` + `tests/fixtures/legacy_chit_goldens.json` + `tests/unit/test_legacy_chit_goldens.py`를 `tests/fixtures/legacy_bend.py` 방식으로 만든다. 지문·검사 요약·환경 함수는 legacy_bend.py 것을 재사용한다.
- 덱 행렬(standin 시험기, 기존 테스트의 `_recipe`·`_case` 절차를 fixture로 옮김):
  - 기본 8개: {압축형, 굽힘형} × {전면, 후면} × 팁 {aluminum 곡면, rigid 평팁}.
  - 추가: 후면 압축형 비접합 3층(비접합 접촉 + 홈), 전면 굽힘형 board="automatic"·friction 0.1, 전면 압축형 rotation 90 + 배치·팁 오프셋, 단면 센서(axis_force 없음) 후면 굽힘형, urethane 팁, 새 초안 메쉬(NEW_DRAFT_MESH) 1건, rig_board 모드 전면·후면.
- 설정마다 기록: model.k·case.k sha256, output_mapping JSON, 메쉬 지문(반올림 지문 + 같은 환경이면 원시 지문), 검사 목록, IdPlan, recipe_hash, package_geometry_hash, `content_hash(to_jsonable(asm))`, Mock 곡선 sha, validate_chit 결과.
- 메쉬 행렬(도메인만): 4조합 × 충격축 {−x, +z}, rig id 사용이 겹쳐 IdPlan이 재배치되는 1건.
- 기존 골든(`tests/fixtures/lsdyna/chit_small_model.k`·`chit_small_case.k`)도 그대로 통과해야 한다.

## 2. 형상 `build_assembly`(정준 좌표 n·a·b)
- **블록 높이**: 국소 z 범위 = `block_z_ranges`, 평면 중심 = `block_centers`(domain/geometry.py). 블록 1(인덱스 0)의 z = 0 면이 전면·후면 모두 PCB에 붙는다. 층 순서는 뒤집지 않는다(지금 `local_to_canonical` 규칙).
- **평면 위치**: 블록 0은 지금 식(ca ± pa/2, cb ± pb/2) 그대로다. 블록 k는 (u, v) = (cx, cy), rotation 90이면 (−cy, cx)이고 길이·폭을 맞바꾼다. a = ca + u ± 반폭, b = cb + s·v ± 반폭(전면 s = +1, 후면 s = −1).
- **n 방향**: 전면 n = pcb_top + z(팁 쪽으로 쌓임), 후면 n = pcb_bot − z(아래로 매달림). 층 상자는 평탄 층 순서(블록 0 층 → 블록 1 층 …)의 BoxPart다.
- **새 필드** `ChitAssembly.blocks: tuple[ChitBlock, ...] = ()`(OMIT_DEFAULT). `ChitBlock(name, index, on_block, a0, a1, b0, b1, first_layer, layer_n)`. first_layer = 평탄 층 인덱스, layer_n = PCB 쪽부터 바깥쪽 순 경계.
- 블록 경로의 `asm.layer_n` = **블록 0의 layer_n**이다(PR A `Geometry.layer_z`와 같은 규칙). 그래서 pkg_bottom·tie_gap·front_side 판정은 바뀌지 않는다.
- **충격 방향**: 팁은 +n 쪽에서 −n으로 온다. 맞는 대상은 전면 = 패키지, 후면 = PCB다. 후면 팁 규칙은 그대로다.
- **전면 팁 꼭짓점**(PR A 굽힘 원호 간격 규칙을 그대로 옮김)
  - apex_n = max_b( top_b − sag(d_b) ) + gap. b = 팁 원판(닫힌 범위, d_b ≤ r + 1e-9)에 드는 블록, d_b = 팁 축에서 블록 평면 사각형까지 거리(축을 덮으면 0).
  - sag(ρ) = R − √(R² − ρ²)이고 평팁이면 0이다. 축 아래 블록이 가장 높으면 top + gap이라 지금 식과 같다.
- **전면 타점 한도(가정, 사용자 확인 전)**: 블록 PKG 전면에서는 팁 축이 블록 0 평면(= PKG 외곽, 닫힌 범위) 안이어야 한다. 위반은 INVALID_INPUT(경로 `chit.tip.offset_a_mm` / `offset_b_mm`, "블록 PKG 전면 타점은 PKG 외곽 안이어야 한다"). PCB가 꼭짓점 높이를 정하는 경우를 없애려는 것이다. 후면과 블록 없는 경로는 지금처럼 한도가 없다.
- **접촉 블록**(공용 함수 `contact_block(blocks, ta, tb, 지름, 캡 반경)`): 조립 꼭짓점·`chit_warnings`·메쉬 tip_gap·Mock이 같은 함수를 쓴다. 항은 블록 0의 PCB 쪽 면(layer_n[0]) 기준 높이로 비교한다(경고는 PCB 면 n = 0, 조립·Mock은 실제 PCB 면). 최대 항에서 1e-9 mm 안의 항은 동률이고, 동률이면 축을 덮는 블록(d_b ≤ 1e-9)이 먼저, 그다음 작은 인덱스다(0.1 + 0.35와 0.1 + 0.1 + 0.25처럼 끝자리만 다른 높이). 꼭짓점 높이는 동률과 상관없이 최대 항 그대로다.
- **경고**: 접촉 블록의 d_b > 0이면 severity="warning" "팁이 블록 <name> 모서리에 먼저 닿는다". 새 순수 함수 `chit_warnings(spec, pkg)`가 만들고 컴파일러 CHIT 레시피 연결 검사(`rig_recipes.RigRecipeLink.check_compile`, 경로 `cases.<id>.test_recipe.<issue path>`)가 경고로 넘긴다.
- **후면 높이**: H = `package_height(pkg)`(최대 윗면). `validate_chit`·`build_assembly`에서 층 두께 합을 쓰는 곳을 `pkg.blocks`일 때만 package_height로 바꾼다.
  - 홈 깊이 = H + `plate.groove_offset_mm`(사용자 결정 12-14: 홈 깊이 = 총 높이, 12-29: 음각 오프셋을 더함, 기본 0), 홈 바닥 n = plate_t − 홈 깊이. 오프셋이 0이면 가장 높은 블록의 바깥면만 홈 바닥에 닿고 나머지 블록은 떠 있다.
  - 홈 폭·위치와 홈 폭 검사는 블록 0 기준 그대로다(위 블록은 블록 0 평면 안이라 항상 홈 안).
  - 후면 굽힘형의 H ≤ 지지 두께 검사와 지지 사이 검사도 그대로다(H만 max top).
- `chit_geometry()`: 블록이면 layers·layer_z = 블록 0, flexure 두께 = package_height다. `Geometry.blocks`는 ()로 두고 CHIT 블록 정보는 `geo.chit.blocks`에만 둔다.

## 3. 메쉬 `mesh_chit`
- `_package_block`에 `axes=None` 키워드를 더한다. None이면 지금 계산 그대로다. 블록 경로는 블록마다 따로 불러 블록 사이 절점을 공유하지 않는다. 블록 안 bonded 규칙은 그대로이고, 블록 첫 층의 bonded_to_below는 무시한다(PR A와 같음).
- **격자**: a·b 축은 PR A `mesh._block_axis`를 재사용한다. candidates = 부모·자식 블록 엣지(조각 규칙 0.5 × target). mandatory = 전면에서 팁 원판에 드는 블록의 팁 축 선(a = ta, b = tb)이다. 그래야 블록마다 최근접점이 절점이 되어 tip_gap이 정확하다. 후면에는 mandatory 선이 없다.
- **순서·파트**: 비층 상자 → 블록 0 … 블록 n → 팁. 파트 순서 = 평탄 층 순서. pkg_bottom(블록 0 밑면)과 PCB 쪽 TIED 세트는 그대로다.
- **블록 TIED 세그먼트 세트**
  - slave = 자식 첫 층의 PCB 쪽 면(전면 LOW_N, 후면 HIGH_N), 평면 n = child.layer_n[0].
  - master = 부모 끝 층의 바깥면(전면 HIGH, 후면 LOW) 중 자식 평면과 양의 면적으로 겹치는 면(PR A `_overlaps` 규칙을 (a, b)에 적용).
  - 이름 `tied_<block>_slave` / `tied_<block>_master`, 기존 세트 뒤에 붙인다.
  - set_id = plan.set + 10 + 2(k − 1), master는 +1(k = 1..3 → +10..+15). 기존 범위(+0..+4, +100..+104, imported +200~)와 겹치지 않고 예약 개수 식은 바뀌지 않는다.
- 새 노출 접촉 세트는 만들지 않는다. 팁 접촉 master와 홈 접촉은 층 파트 세트 기반이라 새 블록 파트가 자동으로 들어간다.
- 비접합 층 수(n_unbonded)는 같은 블록 안 경계만 센다.

## 4. 덱·IdPlan
- 접촉 순서: 고정 k0..k3 → 비접합 층 쌍 → 홈(있으면) → **블록 TIED(블록 인덱스 순)**. cid = contact + 4 + n_unbonded + g + (k − 1).
- 하중 채널 매핑(rcforc cid, 단면 secforc)과 k0..k3·비접합·홈 cid는 같은 구성의 블록 없는 덱과 같아야 한다.
- 카드: 블록마다 `*SET_SEGMENT` slave·master와 `*CONTACT_TIED_SURFACE_TO_SURFACE_ID`(제목 `matfit_block_<name>`, sstyp = mstyp = 0, 마찰 0). 위치는 홈 접촉 뒤, *END 앞이다.
- `unbonded_pairs`는 `layers[i].block == layers[i−1].block`인 쌍만 낸다(블록 없는 PKG는 결과 같음).
- IdPlan 데이터 클래스는 그대로다. `id_counts`의 contact만 4 + n_unbonded + g + max(블록 수 − 1, 0)이 된다.
- 위험 대비: 실제 LS-DYNA에서 블록 TIED가 PCB TIED_OFFSET·AUTOMATIC 접촉과 함께 문제가 있으면 블록 카드만 `_OFFSET_ID`로 바꾼다(사용자 실기 확인 뒤).

## 5. 메쉬 검사(블록 경로만 바뀜, 블록 없는 경로의 목록·값은 그대로)
- `tip_gap`(전면): 층 절점 중 팁 축 거리 ρ ≤ r + 1e-9인 절점에서 apex_mesh + sag(ρ) − n의 최솟값을 설계 gap과 비교한다. 후면은 지금 그대로.
- `penetration`: 팁↔층 상자는 곡면 깊이(apex + sag(d))로 본다(평팁이면 지금 값). 상자끼리는 그대로(맞닿음 깊이 0).
- `shared_interface_nodes`: 블록 안 접합 경계만 본다.
- 그대로: tie_gap, rear_clearance, rig_clearance, id_range, jacobian, aspect.
- 새 항목(블록 경로만, 목록 끝): `tied_interface`(PR A 규칙을 정준 n에 적용), `min_inplane_size`(층 요소 a·b 폭 ≥ 0.1 × target, 실패 문구 "블록 엣지와 팁 축 선이 가까워 얇은 요소 — 타점 또는 블록 dx·dy 조정").
- 진단(`domain/chit_diagnose.py`): `tied_interface`는 층 파트 위치와 블록 dx·dy·크기 안내, `min_inplane_size`는 가장 얇은 층 요소 위치와 팁 오프셋 a·b 칸(일반 "기준 …" 문구 대신).

## 6. Mock(`asm.blocks`가 있을 때만)
- 접촉 블록 c = §2 `contact_block`(동률 허용차 1e-9, 축을 덮는 블록 → 작은 인덱스 순). 전면 접촉 재료 = c의 끝 층.
- 압축형 전면: 하중 경로 = c → on_block → … → 0. 강성은 경로 블록 층들의 직렬 t/(E·A_b)와 PCB·고정구 항의 합으로 둔다. 블록이 1개면 지금 식과 수학적으로 같다. 후면 압축형은 그대로.
- 굽힘형(전면·후면): PKG EI = 팁 축 a 단면, PR A 방식(열린 구간, a ± 1e-6 두 단면 평균). PCB EI 더하는 부분은 그대로.
  - 단면 a는 먼저 블록 0 a 범위 [a0 + 2ε, a1 − 2ε](ε = 1e-6)로 자른다. 전면 타점이 블록 0 경계(타점 한도 안)이거나 후면 타점이 PKG 밖이어도 두 단면이 늘 PKG를 지나므로 한쪽 EI가 0이 되지 않는다.
  - 블록이 1개면 블록 없는 식(`_bending_ei`, 폭 = PKG 폭, layers = 블록 0 = 전체 층)을 그대로 쓴다. 블록 1개 PKG는 모든 타점에서 블록 없는 PKG와 같은 값이다.
- 파손 변위에 쓰는 높이 h = 굽힘형은 package_height, 압축형은 접촉 블록에서 블록 0까지 경로 높이(경로 블록 두께 합). 후면 압축형은 홈 바닥에 닿는 가장 높은 블록이 하중 경로라 package_height다. 블록 0 높이는 덱 `geometry.layer_z[-1]`을 그대로 써서 블록 1개면 블록 없는 식과 같은 값이다.

## 7. 간이 충격(impact.compact)
- 거절을 유지한다(예전 프로젝트 호환용, 템플릿에서 빠짐). 거절 문구만 "블록 PKG는 3점·4점굽힘과 CHIT 충격에서만 지원"으로 바꾼다.

## 8. 필수 테스트(완료 기준)
1. §1 골든을 먼저 커밋하고, 수정 뒤 모두 일치한다. 골든 파일은 수정하지 않는다.
2. 형상: 2블록 탑·3블록 나란히 × 4조합 × rotation 0/90. 상자 a·b·n, layer_n = 블록 0, 후면 SiP(층 합 > max top)의 홈 깊이·두께 검사가 max top 기준, apex 식(축 위 최고 블록, 곡면 팁 축 밖 블록 top − sag + gap, d_b = r, 평팁), 타점 한도 오류, 모서리 경고.
3. 메쉬: 4조합 검사 통과, tied_interface 통과, 블록 사이 공유 절점 0, TIED set_id +10~, 곡면 팁 축이 낮은 블록 위일 때 tip_gap = gap·관통 없음(모든 층 절점 기준으로 직접 계산), 비접합 접촉은 블록 안 쌍만, 타점이 엣지에서 0.02 mm면 min_inplane_size 실패, 충격축 −x·+z 정준 좌표 같음, 퇴화 비교(같은 크기 2블록 2+3층 vs 1블록 5층: 요소 중심 집합·요소 수 같음, 절점은 TIED 면에서만 중복).
4. 덱: TIED가 홈·비접합 접촉 뒤, k0..k3·비접합·홈 cid와 output_mapping이 블록 없는 덱과 같음, 80자 한도, contact 개수, 세트 ID 같은 종류 안 중복 없음. CHIT 레시피 확정 → Mock 실행 통합 테스트.
5. Mock: 블록 없는 경로 결과 불변, 높은 스택 위 압축 강성이 더 작음, 형제 경계 단면 폭 한 번만.
6. 컴파일: CHIT 블록 케이스 허용(기존 거절 테스트를 허용 테스트로 바꿈), 간이 충격 거절 유지, 블록 PKG CHIT 레시피 recipe.json 왕복에서 blocks 보존.
7. `pytest tests/unit`, `pytest tests/integration`(따로), `tests/ui`(offscreen). main에서도 실패하는 기존 실패 외 0.

## 9. 위험(높은 순)
1. 공유 함수 수정으로 블록 없는 출력이 바뀜 → §1 골든 + 분기로만 막는다.
2. 실제 LS-DYNA 미검증(블록 TIED + PCB TIED_OFFSET + AUTOMATIC 조합) → 사용자 실기 1회, 문제 시 `_OFFSET_ID`.
3. 팁 축 mandatory 선이 블록 엣지에 가까우면 얇은 요소 → min_inplane_size 안내 문구.
4. 전면 타점 한도는 가정 → 사용자 확인.
5. Mock은 근사.
