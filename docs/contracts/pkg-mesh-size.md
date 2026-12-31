# 패키지 메쉬 크기 조절 계약 (3점·4점굽힘, 소형충격)

요청(2026-12-31): "PKG 메쉬 크기를 조절하게 해. 너무 많아." 굽힘은 메쉬 설정 파일(`aligned_hexa_v1`)의 크기로 고정이라 화면에서 바꿀 수
없었고, 소형충격은 크기 칸은 있었지만 층당 최소 요소 수와 종횡비 한도가 화면에 없었다. 얇은 층이 많은 PKG는 이 둘이 요소 수를 정한다.

## 1. 데이터

- `domain/pkg_mesh.PkgMesh`: `target_size_x_mm`(스팬 방향), `target_size_y_mm`(지그 축 방향), `max_size_z_mm`(두께 방향 최대),
  `min_elements_per_layer`, `max_aspect_ratio`. 이름은 `MeshSpec`과 같다. **비운 칸(None)은 메쉬 설정 값**을 쓴다.
- `BendMethod.pkg_mesh`(시험 레시피) → `CaseSpec.pkg_mesh`(조건 사본) → `BendRecipe.pkg_mesh`(확정본). 모두 `OMIT_DEFAULT`라 고치지
  않은 시험 레시피·케이스·확정본의 파일과 해시는 그대로다.
- 저장할 때 메쉬 설정과 같은 값은 비운다(`own_values`). 같은 크기는 늘 같은 저장 값과 같은 해시가 된다.
- 소형충격은 `ChitMeshSpec`의 있던 값(`pkg_size_mm`, `pkg_max_size_n_mm`, `min_elements_per_layer`, `max_aspect_ratio`)을 쓴다. 새 값은 없다.
- 기본값은 바꾸지 않는다(굽힘 0.25 / 0.5 / 0.1 mm, 층당 2줄, 종횡비 20).

## 2. 흐름

1. '지그·치수'에서 고친 값을 시험 레시피에 저장하면 그 시험 레시피의 케이스에도 복사한다(`case_from_condition`).
2. 메쉬는 `ModelBuilder.build(case)` 한 곳에서 `resolve_mesh(계획의 메쉬 설정, case.pkg_mesh)`로 만든다. 미리보기·확정·최적화·가상검증·
   예제 데이터·물성 카드 덱이 모두 이 길을 쓴다. 메쉬 캐시 키에도 얹은 값이 들어간다.
3. 확정 해시의 `mesh_spec_hash`는 얹은 값의 해시다. 크기를 바꾸면 조합이 '재확정 필요'가 되고, 다시 확정하기 전에는 실행 검사가 막는다.
4. 가져온 모델(.k)은 원본 메쉬를 쓰므로 크기를 바꿔도 메쉬는 그대로다.

## 3. 검사

- 값 범위 `PKG_MESH_LIMITS`: 저장 검사, 화면 칸, 에이전트 도구가 함께 쓴다. 굽힘 레시피 연결 시험이 아닌 케이스에 넣으면 오류.
- 굽힘도 메쉬를 만들기 전에 요소 수를 어림해 `MAX_ELEMENTS`(100만)를 넘으면 INVALID_INPUT(소형충격과 같은 한도).
- 종횡비 한도는 메쉬 검사 기준이라 에이전트는 읽기만 한다(사람이 화면에서 바꾼다).

## 4. 화면

- 굽힘 '지그·치수'에 묶음 '패키지 메쉬 크기 [mm]'(칸 5개). 소형충격 '메쉬 크기' 묶음에 '패키지 층당 최소'와 '종횡비 한도'를 더한다.
- 칸 아래 안내(두 시험 같은 글, `ui/pkg_mesh_note.mesh_note`): 대상 PKG마다 요소 수 어림과 처음 크기의 요소 수, 두께 줄 수, 종횡비.
  어림은 `domain/pkg_mesh_estimate.estimate_package`가 메쉬를 만들지 않고 센다. 지그·블록 엣지에서 격자를 끊어 더해지는 몇 줄은 세지 않는다.
- 경고 둘:
  - 종횡비가 한도를 넘어 메쉬 검사에서 막힐 때.
  - 굽힘 하중에서 두께 방향 요소가 줄어 굽힘강성이 처음 크기보다 5% 넘게 낮아질 때. 요소 계산 방식이 1점 적분(ELFORM 1)일 때만 낸다(완전 적분 ELFORM -1은 해당 없음, bend-deck-elements.md). 1점 적분은 요소 하나 안의 굽힘
    응력 분포를 보지 못하고, 균질 단면이면 빠지는 비율이 Σt³/T³(t = 요소 두께, T = 붙은 덩어리 두께)이다. 이 상태로 피팅하면 탄성계수가 그만큼
    높게 맞춰진다. 층마다 재료가 다르면 비율이 달라지므로 어림이다.

## 5. 시험

`tests/unit/test_pkg_mesh.py`, `tests/integration/test_pkg_mesh_size.py`, `tests/ui/test_pkg_mesh_ui.py`.
