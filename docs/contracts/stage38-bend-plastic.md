# 단계 38 — 단일 재료 3점 굽힘 탄소성(솔버 없음, MatNexus와 공통)

상태: 2026-12-31 구현, **검증 전**. 절차 이름 `bending.3point.plastic@1`.

## 1. 요구

- 사용자: matfit은 독립해서 발전하고, 계산 과정은 MatNexus와 같게 간다. matfit에서 표준화하고 검증한 계산을 MatNexus로 옮기며, 두 프로그램은 각각 돈다. 첫 대상은 단일 재료 3점 굽힘이다.
- 하중-처짐에서 Swift와 Hockett-Sherby를 섞은 경화식을 맞추고 소성 표를 낸다. LS-DYNA로 푸는 3점굽힘 시험(`bending.3point@1`)은 바뀌지 않는다.

## 2. 파일

| 파일 | 하는 일 |
| --- | --- |
| `domain/bend_plastic.py` | 공통 계산. **MatNexus가 글자 그대로 복사해 쓴다.** numpy와 표준 라이브러리만 쓰고 다른 matfit 코드를 부르지 않는다. SI 단위다 |
| `application/bend_plastic_fit.py` | 입력 JSON·CSV 읽기, mm·MPa ↔ SI, matfit 계수 이름으로 옮기기 |
| `tests/fixtures/standards/bending_3point_plastic_v1.json` | 공통 기준 데이터: 가상 치수·재료값, 곡선, 기대 결과, 허용 오차, 공통 계산 파일의 해시 |

공통 계산은 단위 규칙(README §2, mm·MPa)의 예외다. MatNexus와 같은 파일을 쓰려고 SI로 두고, 바꾸는 곳은 `bend_plastic_fit.py` 하나다.

공통 계산을 고치면 기준 데이터의 `core.sha256_lf`를 함께 고쳐야 시험이 통과한다. 결과가 허용 오차 밖으로 달라지면 절차 버전을 올린다. MatNexus에는 고친 파일과 기준 데이터를 함께 복사한다.

## 3. 계산

1. 단면 적분으로 모멘트-곡률을 만들고, 큰 처짐과 받침 반지름을 넣어 하중-처짐을 계산한다. 전단 처짐은 탄성 몫만 더한다.
2. 최대 하중까지의 곡선에 맞춘다. 최대 하중의 5 % 아래는 쓰지 않는다.
3. 최소제곱은 numpy로 직접 푼다(Levenberg-Marquardt, 경계 있음). matfit은 scipy를 쓰지 않는다. MatNexus PR 32의 scipy 결과와 7가지 곡선으로 비교해 소성 표 0.05 %, 하중 0.003 % 안에서 같았다.
4. 폭/두께가 8 이상이면 넓은 판(폭 방향 변형 0), 아니면 좁은 보로 푼다.
5. 탄성계수를 주면 고정하고 장비 처짐을 대신 찾는다.

거절: 치수가 없음, 점이 6개 미만, 바깥 면 소성변형률 0.002 미만, 표를 늘릴 변형률이 측정 범위 이하. 4점 굽힘은 다루지 않는다(입력에 하중 스팬이 없다).

## 4. 명령

```
matfit bend plastic input.json [--table table.csv] [--json]
```

```json
{
  "deflection_source": "gauge",
  "support_radius_mm": 2.0,
  "poisson": 0.3,
  "youngs_modulus_gpa": 200.0,
  "section": "auto",
  "swift_weight": 0.5,
  "extrapolate_to": 1.0,
  "specimens": [
    {"label": "S-01", "curve": "s1.csv", "span_mm": 30.0, "width_mm": 10.0, "thickness_mm": 1.5, "contact_mm": 0.0}
  ]
}
```

- 꼭 있어야 하는 것: `deflection_source`(처짐계 `gauge` 또는 크로스헤드 `crosshead`), 시편마다 `curve`·`span_mm`·`width_mm`·`thickness_mm`.
- `curve`는 두 열(처짐 mm, 하중 N) CSV이고 입력 JSON이 있는 폴더 기준이다. 하중은 누르는 쪽이 양수다.
- `contact_mm`는 접촉점의 처짐이다(초기 직선을 하중 0까지 늘린 점). 이미 0으로 맞춘 곡선이면 뺀다. 자동으로 찾지 않는다.
- `--table`은 있는 파일을 덮어쓰지 않는다. 표의 `range` 열이 측정 범위(`measured`)와 늘린 범위(`extrapolated`)를 가른다.
- 결과의 `hardening`은 matfit 재료 파라미터 이름이라 LS-DYNA 역추정의 시작값으로 쓸 수 있다. HS 표기는 `sigma_y = σ0`, `hs_sat = σ0 + Q`, `hs_m = b`, `hs_p = m`이다.

화면은 만들지 않았다.

## 5. 합격 기준(제안값)

| 확인 | 기준 | 상태 |
| --- | --- | --- |
| 식(탄성 보, 완전 소성 단면) | 0.2 %, 0.1 % | 통과 |
| CalculiX 하중(처짐 0.1 mm 이후) | 2 % | 통과 |
| 정답 소성 표 되찾기 | 경우마다 1~5 %(기준 데이터에 적음) | 통과 |
| 두 프로그램 사이 | 식 0.0001 %, 맞춘 소성 표·하중 0.1 % | MatNexus가 이 파일로 바꾼 뒤 확인 |
| LS-DYNA 하중 | 3 % | 아직 |
| 실제 시험(시편 3개 이상 평균, 맞출 때 쓰지 않은 스팬이나 두께) | 10 % | 아직 |

아래 두 줄까지 통과하면 `VERIFICATION`을 「검증됨」으로 바꾼다. 계수는 유일하게 정해지지 않으므로 판정에 쓰지 않는다. 실제 시험 자료는 이 저장소에 넣지 않는다.

## 6. 시험

`tests/unit/test_bend_plastic.py`, `tests/integration/test_bend_plastic_cli.py`.
