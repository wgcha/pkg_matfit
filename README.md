# ap-pkg-matfit

AP PKG 가상시험 및 재료물성 자동 역추정 프로그램. 3점 굽힘 F–δ(Stage 1)와 소형충격 F–t(Stage 2) 시험 데이터로 재료 파라미터를 역추정하고, 승인된 물성을 LS-DYNA `*MAT` 카드로 발행한다.

- 설계: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), 시나리오: [docs/SCENARIOS.md](docs/SCENARIOS.md)
- 개발 계획: [docs/PLAN.md](docs/PLAN.md), 결정: [docs/decisions.md](docs/decisions.md), 계약: [docs/contracts/](docs/contracts/)

## 개발 환경 (Windows)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,ui]"
.\.venv\Scripts\python.exe -m pytest
```
