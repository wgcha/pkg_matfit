# 단계 10 — 반복 시험 산포 분석 (계약)

동일 조건 n회 시험(예: 동일 소재 3점굽힘 200회) 곡선으로 분포를 맞추고, 시그마(기본 ±3σ와 중앙) 또는 분위 대표 커브를 만들어
대표 케이스별로 물성카드를 피팅한다. 새 의존성 없음(numpy만).

## 1. domain/scatter.py (순수 계산)

| 이름 | 규칙 |
| --- | --- |
| `extract_features(curve)` | `peak_load`, `peak_x`, `end_x`, `stiffness`(x=변위만, 피크 전 0<F≤20%·Fmax+원점 최소제곱), `energy`(끝까지 적분) |
| `fit_distribution(values, family)` | `normal`·`lognormal`·`weibull`(2모수) MLE. n≥3, 로그정규·Weibull은 양수만, 산포 0은 `INVALID_INPUT`. AIC, KS D·근사 p(참고값) |
| `fit_best(name, values, families, force)` | AIC 최소(또는 `force` 고정). 산포 0이면 `constant`. 이상치 = robust z(MAD) > 3.5 위치(표시만, 자동 제외 안 함) |
| `ScatterSpec` | `sigma`(0.1~6, 기본 3) → 자리 3개 -kσ·중앙·+kσ. `quantiles`(0<q<1, 중복 금지)를 적으면 시그마 대신 그 분위. `levels` = 자리 목록(`Level`: `quantile`·`sigma`·`tag`·`label`), `families`, `family`(고정), `n_points`(≥11), `exclude`(replicate 이름) |
| `analyze_scatter(curves, spec)` | 시편 ≥3. 형상 = 피크 기준 2구간 정규화 `s`(전 x/x_pk, 후 1+(x−x_pk)/(x_end−x_pk)), `v=y/F_pk`의 점별 중앙값. 분위 q 대표 커브 = 형상 × (F_pk(q), x_pk(q), x_end(q)) |
| 시그마 자리 값 `FeatureFit.at_sigma(z)` | 정규 = μ + z·s, 로그정규 = exp(μ + z·s), s = 표본표준편차(n−1, 화면의 평균·CoV로 검산한 값과 같다). Weibull = 확률 Φ(z)의 분위. 산포 0 = 그 값 |
| 알릴 점 `notes` | 대표 최대하중이 시험 범위 밖이면 추정값임을, 최대하중 뒤 구간(x_end/x_pk − 1)이 시험 중앙값의 20 %보다 짧으면 그 사실을 적는다(막지 않음) |
| 분위 결합 | `peak_x`·`end_x`는 F_pk와 Spearman ρ가 유의(|ρ| ≥ 1.96/√(n−1))하면 양 → q, 음 → 1−q, 아니면 0.5(중앙). 시그마면 z, −z, 0 |
| 피크 후 구간 | 모든 시편이 피크 뒤 점을 가지면 사용(`has_post_peak`), 아니면 피크까지만 |
| `Level.tag` | 분위 0.05→`p05`, 0.5→`p50`, 0.975→`p97_5`. 시그마 −3→`lo3s`, 0→`p50`, +2.5→`hi2_5s`. 화면 이름은 `tag_label`(`-3σ`) |

## 2. application/scatter_service.py

- `ScatterService.analyze(case_id, spec) -> ScatterReport`: 케이스 데이터셋의 반복 곡선(`ProjectService.dataset_curves`)을 분석해
  `inputs/normalized/<dataset_id>/scatter/<analysis_id>/`에 `stats.json`·`features.csv`·`shape.csv`·`representatives.csv` 저장.
  `analysis_id = "sc-" + content_hash({dataset_id, spec})[:12]`(같은 입력 → 같은 폴더. spec의 `sigma` 칸은 시그마로 정한 분석에만 있어 분위로 정한 옛 ID는 그대로다). 원본 케이스·데이터셋은 바꾸지 않는다.
- `make_representative_cases(case_id, spec) -> (ScatterReport, case_ids)`: 자리마다 `<case>_<tag>` 케이스(원본 복사)를 만들고
  대표 커브 1개를 데이터셋으로 등록(`ProjectService.register_curves`, meta `import.scatter`에 원본 케이스·분석 ID·분위·특징량).
  이미 있는 같은 이름 케이스는 **같은 원본에서 만든 대표 케이스일 때만** 데이터셋을 교체하고, 아니면 아무것도 만들지 않고 `INVALID_INPUT`.
  종료 시간은 `apply_auto_end_time`(실패 시 그대로).
- `source_of(case_id)`: 대표 케이스의 원본 케이스 ID(아니면 None).
- 피팅은 기존 파이프라인 그대로: 대표 케이스마다 물성카드 1장.

## 3. CLI

`matfit data scatter --case <id> [--sigma 3 | --quantiles 0.05,0.5,0.95] [--family normal|lognormal|weibull] [--exclude r01,r02] [--make-cases]`

## 4. 필수 테스트

`tests/unit/test_scatter.py`(MLE 회복·AIC 선택·ppf↔cdf, 오류, 특징량·이상치, 대표 커브 = 분위값, 결합 규칙, 제외, 피크 후 없음·시간 축),
`tests/integration/test_scatter_service.py`(곡선 왕복, 저장·결정성, 대표 케이스 생성·갱신, 사용자 케이스 덮어쓰기 거부, CLI).

## 5. GUI (3번 시험 케이스·데이터 탭)

- [찾아보기...]는 여러 파일 선택. 2개 이상이면 첫 파일로 미리보기, 매핑은 모두 같게, 끝점은 파일마다 추천 끝점(끝점 칸 비활성), [데이터 등록] 한 번으로 전부 등록.
- 오른쪽 탭 [데이터 등록] | [산포 분석]. 산포 분석(`ui/pages/scatter_panel.py`)은 탭이 보일 때 선택 케이스의 반복 곡선으로 domain `analyze_scatter`를 불러 미리보기(디스크 쓰기 없음).
  입력: 시그마(기본 ±3 σ, 칸 하나), 분포(자동 AIC/정규/로그정규/Weibull), 최대하중 이상치 제외. 표시: 곡선 무리+대표 커브, 특징량 히스토그램+맞춘 분포+대표 값 선+이상치, 특징량 표, 알릴 점(`notes`).
- 버튼은 [대표 케이스 만들기] 하나: `ScatterService.make_representative_cases`(저장 + `<case>_lo3s·_p50·_hi3s`) 후 케이스 표 갱신.
- 시험: `tests/ui/test_scatter_panel.py`.
- 보류(제안): 결과 탭의 분위별 물성카드 비교표.
