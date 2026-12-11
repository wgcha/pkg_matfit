# 단계 12 — 경화 곡선 계수 최적화 (Swift · Hockett-Sherby · 조합)

## 1. 식 (`domain/hardening.py`)
| 식 | 응력 | 파라미터(`<재료>.<이름>`) |
|---|---|---|
| Swift | σ = K(ε0+εp)^n | `swift_k`, `swift_e0`, `swift_n` (초기 항복 = K·ε0^n, `sigma_y` 쓰지 않음) |
| Hockett-Sherby | σ = σs − (σs−σy)·exp(−m·εp^p) | `sigma_y`, `hs_sat`, `hs_m`, `hs_p` |
| Swift-HS | σ = α·Swift + (1−α)·HS | 위 둘 + `hs_weight`(α, Swift 몫 0~1) |

- 공통 선택: `curve_eps_max`(fixed, 기본 1.0) = 표 끝 εp. 표는 50점, εp_i = εmax·(i/49)² (0 근처 촘촘).
- 계수는 다른 파라미터와 같이 baseline·탐색 범위·최적화 변수로 쓴다(역할 static).
- 오류(INVALID_INPUT): 계수 일부만, 경화식+`etan`, Swift만인데 `sigma_y`, 조합인데 `hs_weight` 없음, `hs_weight`만, `hs_sat < sigma_y`, 곡선이 양수·단조 증가가 아님.
- 재료 모드 plastic/plastic_erosion은 `sigma_y` 또는 경화식 계수가 있으면 된다. elastic이면 경화식은 무시.

## 2. 재료 상태 필드
`sigy`=σ(0), `etan`=0~0.05 할선 경화율 H의 등가 Et=E·H/(E+H) (Mock 등 근사 솔버용), `hr_kind`(1 swift, 2 hs, 3 swift_hs), `hr_*` 계수.

## 3. LS-DYNA 카드 (`Mat024ErosionEncoder`)
- `*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE`: SIGY=σ(0), ETAN=0, LCSS = 8,000,000 + MID.
- `*DEFINE_CURVE` LCID 같은 값, (εp, σ) 50점, 20자 필드.
- 계수는 참조용 주석으로만 싣는다(MAT_024는 계수 입력 없음, 2026-12-11 사용자 결정: 계수 카드 형식 MAT_018/036은 만들지 않음): 식 줄 `$# hardening (reference) mid <mid>: <식>`, 계수 줄 `$# matfit-hr <mid> kind=<식>`, `$# matfit-hr <mid> hr_<계수>=<값>` — 판독(`decode_cards`)과 라이브러리 가져오기가 이 줄로 계수를 되돌린다. LCSS≠0인데 이 줄이 없으면 CARD_INVALID.
- 경화식이 없으면 카드 바이트는 이전과 같다(인코더 버전 유지).

## 4. 발행
`publish/material.k` 옆에 경화식 재료마다 `hardening_<재료>.csv`(`eps_p,sigma_MPa`).

## 5. 다음(PR B, 미구현)
곡선 미리보기 GUI, 인장 σ-ε 직접 맞춤 초기값.
