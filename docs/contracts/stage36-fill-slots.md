# 단계 36 — 동시 해석 칸을 비우지 않기 (한 실행 안)

사용자 요청(2026-12-30): "동시 해석 2개로 했는데 한 개씩 하는 것 같다", "왜 2개 내고 다 기다려? 하나 나오는 대로 하면 안 되나?"

## 1. 문제

파이프라인은 Wave마다 `ask(batch_size)` → 그 후보 잡 전부 실행 → `tell` 순서로 돈다. `batch_size` 기본 = `max_parallel_jobs`.
그래서 동시 2개면 2개를 낸 뒤 **둘 다** 끝나야 다음 2개를 냈다. 오래 걸리는 해석 하나가 있으면 다른 칸은 그동안 비었다.

## 2. 왜 결과가 바뀌지 않는가

| 최적화기 | 후보가 정해지는 때 | 판단(범위 이동·조기 종료)하는 때 |
| --- | --- | --- |
| `lhs_search@1` | 시작 때 예산 전부 | 없음 |
| `adaptive_lhs@1·2·3` DOE | 라운드 시작 때 그 라운드 전부(`_samples[r]`) | 라운드 끝(`_adapt`) — 라운드 후보가 모두 tell된 뒤 |
| `adaptive_lhs@3` 재중심 | 앞 결과로 다음 점 1개 | 매 후보(`_probe_step`) — `ask`가 1개만 낸다 |

`ask(n)`이 내는 후보 값·순서는 `n`과 무관하고, 라운드 안 tell을 몇 번에 나눠 하든 라운드 끝 상태는 같다. 따라서 한 번에 받는
후보 수를 늘려도 후보·평가·최적값·게이트는 같다(시험 `test_fill_slots_gives_same_results_as_fixed_batches`가 결과 파일 바이트를 비교).

## 3. 계약

- `StagePlan.fill_slots: bool = False` (`OMIT_DEFAULT` — 기본값이면 JSON·plan_hash에 없다).
  컴파일러는 계획 파일 단계의 `optimizer.batch_size`가 **없으면** `True`. 있으면 `False`(예전 동작, 그 수씩).
- 파이프라인 `ask` 한도(`_ask_limit`): `fill_slots`면 남은 예산 전부, 아니면 `min(batch_size, 남은 예산)`.
  최적화기는 다음 결과 없이 낼 수 있는 만큼만 낸다(적응형 = 라운드 끝까지, 재중심 = 1개, lhs = 전부).
- 평가 실행기(`EvaluationRunner`)는 그대로: 한도 `max_parallel_jobs`를 지키며 잡 하나가 끝나면 대기 잡을 바로 넣는다.
- 같은 Wave의 Stage가 여럿이면 후보를 Stage마다 번갈아 늘어놓는다(`_interleaved`, 후보 하나의 케이스 잡은 붙여서).
  Stage 1개면 제안 순서 그대로.
- 기다림이 남는 곳: 재중심 단계(첫 1~3회), 라운드 경계(라운드 후보가 모두 끝나야 다음 라운드), Stage 끝.

## 4. 표시

- 한 라운드를 한 번에 제안하므로 "제안됐지만 반영 안 됨" ≠ "해석 중"이다.
- `stage_live_from(..., started=None)`: `started(job_id)`를 주면 잡이 하나도 시작 안 한 후보를 `StageLive.queued`
  (status `queued`)로 나눈다. 안 주면 예전처럼 모두 `pending`(에이전트 요약 `run_reader`는 그대로).
- 화면(`ui/run_data.stage_live`)은 잡 폴더 `runs/<id>/jobs/<잡>` 존재로 시작 여부를 본다(덱을 쓰는 순간 = 제출 직전 생김).
- 5번 탭 파라미터 카드 진행 줄: `시도 n/N회 · 해석 중 c0004, c0005 · 대기 13개`. 보라 눈금·점선은 해석 중 후보만.

## 5. 바뀌지 않는 것

- 결과 파일·체크포인트 형식(커서 `batch`에 라운드 후보가 더 많이 들어갈 뿐), 재개(잡 기록 재사용), 취소.
- `batch_size`를 적은 계획 파일, 예전 실행의 재개(저장된 계획에 `fill_slots` 없음 = `False`).
- 실행끼리의 동시 처리(가상검증과 최적화 등)는 단계 37(`stage37-shared-slots.md`).
