# 굽힘 LS-DYNA 덱의 요소·접촉 계약 (3점·4점굽힘)

요청(2026-12-31): "결과가 너무 아워글래스 짜글짜글해. automatic oneway 컨택이랑 옵션으로 ABC 켜", "elform, hourglass 기능 써보고 속도 차이도
확인해", "elform -1 해라". 그때까지 굽힘 덱의 층은 1점 적분(ELFORM 1)에 아워글래스 카드가 없어 LS-DYNA 기본 점성 제어로 풀렸다.

## 1. 덱 (`lsdyna/deck.py`, 솔버 실행 설정이 GPU가 아닐 때)

| 카드 | 값 |
| --- | --- |
| `*SECTION_SOLID` SECID 1(층) | ELFORM **-1**(기본) 또는 1. SECID 2(지그)는 1 |
| `*HOURGLASS` HGID 1 | IHQ 6, QM 0.1. 층은 1점 적분을 고른 때만, 탄성 지그는 늘 건다. 걸 파트가 없으면 카드도 없다 |
| 지그 접촉 | `*CONTACT_AUTOMATIC_ONE_WAY_SURFACE_TO_SURFACE`. slave = 지그, master = 시편(전과 같음), 마찰 칸도 전과 같음 |
| 옵션 카드 A | SOFT 1, SOFSCL 0.1, MAXPAR 1.025, SBOPT 2, DEPTH 2, FRCFRQ 1 |
| 옵션 카드 B | 모두 0(기본값) |
| 옵션 카드 C | IGAP 1, IGNORE 1, DPRFAC 0, DTSTIF 0 |
| `*CONTROL_ENERGY`, `*DATABASE_GLSTAT` | HGEN 2(아워글래스 에너지 계산), 기록 간격은 rcforc와 같음 |

- **slave는 지그여야 한다.** one-way는 slave 절점이 master 면을 뚫는지만 본다. 시편을 slave로 두면 성긴 시편 절점 사이로 반지름이 작은 롤러가
  빠져나간다. rcforc의 접촉 번호·읽는 쪽·부호도 이 순서가 기준이다.
- ELFORM 2는 납작한 요소에서 굽힘이 뻣뻣해져(전단 잠김) 고르는 값에 넣지 않는다.
- 블록 사이 TIED 접촉, 간이 소형충격(`impact.compact@1`), 소형충격, 테이프, 압축 덱은 그대로다.
- **GPU Dyna 덱은 예전 카드 그대로다**(ELFORM 1, `*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE`). GPU Dyna가 그 카드만 풀기 때문이고, 요소 계산 방식
  값은 무시한다. 그래서 'LS-DYNA 검증'(stage11 §3)에서 굽힘 케이스는 요소가 달라 하중 차이가 전보다 크게 나올 수 있다.
- `model.k` 공유 키에 덱의 판(`BEND_STYLE`)이 들어간다. 같은 실행에서 GPU 덱이나 업데이트 전 덱과 파일을 나눠 쓰지 않는다. 카드를 바꾸면 올린다.

## 2. 요소 계산 방식

- `PkgElement`: `full`(완전 적분 ELFORM -1, 기본) | `one_point`(1점 적분 + 아워글래스 제어, 빠름).
- `BendMethod.pkg_element` → `CaseSpec.pkg_element` → `TestSetup.pkg_element`. 모두 기본값이면 저장·해시에서 빠진다. 있던 시험 레시피와 확정본은
  재확정 없이 다음 실행부터 ELFORM -1로 풀린다. 끝난 실행의 결과는 바뀌지 않는다.
- 값을 바꾸면 `setup_hash`가 달라져 조합이 '재확정 필요'가 된다. 굽힘 레시피 연결 시험이 아닌 케이스에 넣으면 오류.
- 화면: '지그·치수'의 '패키지 메쉬 크기' 묶음에 '요소 계산 방식' 하나. 두께 방향 요소가 적을 때의 굽힘강성 경고는 1점 적분일 때만 낸다.

## 3. 하중 속도 점검

- 덱 메타 `static_check`: `start_s` = 닿는 시각 + 남은 시간의 10 %, `carried_mj` = 처방 속도로 움직이는 압자의 운동 에너지.
- 판독기는 `start_s` 뒤에서 (운동 에너지 − `carried_mj`) ÷ (내부 + 아워글래스 에너지)가 5 %를 넘으면 `kinetic_energy_high`를 단다. 테이프 정적
  시험과 같은 표시라 6번 탭·리포트·에이전트 요약에 그대로 나온다. 합격 판정은 바꾸지 않는다.
- 에너지 기록이 없거나 숫자가 아니면 표시 없이 로그만 남긴다(테이프와 다름: 굽힘 곡선 판독을 새로 실패시키지 않는다).

## 4. 고른 근거

LS-DYNA가 아니라 따로 만든 2D 평면변형 외연 계산으로 견주었다(예시 4층, 예시 재료, 100 mm/s). 실제 LS-DYNA로는 확인하지 않았다.

| 층 요소 | 기울기 N/mm(처음 → 끝) | 두께 방향 지그재그 µm | 계산 시간 |
| --- | --- | --- | --- |
| ELFORM 1 + 점성 제어(전) | 16.6 → 20.1 | 13.8 | 1 |
| ELFORM 1 + IHQ 6, QM 0.1 | 18.9 | 0.6 | 1.3 |
| ELFORM 2 | 21.3 | 0.3 | 4.7 |
| ELFORM -1 | 19.0 → 19.2 | 0.4 | 4.7 |

(성긴 정도를 줄인 기준 계산 19.1~19.6.) 접촉을 한쪽만 보게 바꾼 것은 기울기와 지그재그를 거의 바꾸지 않았다.

속도: 100 mm/s에서 운동/내부 에너지 1 % 이하, 200에서 4 %, 400에서 12 %, 800에서 33 %. 빠르면 하중이 출렁일 뿐 평균 선은 직선이다.

## 5. 시험

`tests/unit/test_bend_deck_elements.py`, `tests/unit/test_lsdyna_deck.py`(GPU 덱 golden `three_point_small_gpu.k`),
`tests/unit/test_legacy_goldens.py`(GPU 덱 바이트 불변), `tests/integration/test_pkg_mesh_size.py`, `tests/ui/test_pkg_mesh_ui.py`.
