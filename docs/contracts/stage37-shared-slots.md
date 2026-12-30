# 단계 37 — 실행 여러 개를 함께 돌리기 (PC 전체 공유 동시 해석 자리)

상태: 2026-12-30 구현. 앞 단계 = 단계 36(`stage36-fill-slots.md`, 한 실행 안 빈 칸 바로 채우기). 이 PR은 그 위에 쌓는다.

## 1. 요구

- 사용자: "가상검증 1회 시도했고 그다음에 최적화를 실행했으면, 자원이 최대 2개니까 병렬로 해도 되지 않나(가상검증은 선행 단계가 없다)".
- 전에는 프로젝트마다 worker 하나가 실행(run)을 하나씩 처리해, 가상검증이 끝나야 최적화가 시작됐다. 또 동시 작업 수는 실행마다 셌으므로 다른 프로젝트의 실행을 함께 돌리면 합이 한도를 넘었다.

## 2. 규칙

1. **공유 자리(JobSlots)**: 잡 하나 = 자리 하나. 키 = 솔버 실행 설정 ID(`ExecutionProfile.profile_id`), 한도 = 그 실행의 `max_parallel_jobs`(제출 때 고정한 값). 같은 PC(같은 Windows 사용자)의 모든 실행·프로젝트·가상검증·설계안 비교가 함께 센다. 한도는 자리를 잡는 쪽의 값으로 판단한다(키의 자리 수 < 내 한도면 잡음).
2. **평가 실행기**: 제출 직전에 자리를 잡는다. 못 잡으면 제출하지 않고 조회 간격(`poll_interval_s`)만큼 기다린다. 잡이 끝나거나(성공·실패·취소) 덱 생성·제출이 실패하면 놓는다. `run()`이 예외로 끝나도 쥔 자리를 모두 놓는다. 재시작 때 이미 도는 잡을 다시 붙잡으면(`_adopt`) 한도와 관계없이 센다(`force`).
3. **자리 기록**: 로컬 데이터 폴더 `%LOCALAPPDATA%\ap_pkg_matfit\job_slots.sqlite3`(Linux `~/ap_pkg_matfit/`, 지워도 됨 — 사용자 설정 폴더는 로밍·네트워크 폴더일 수 있어 SQLite를 두지 않고, 에이전트가 사용자 설정 폴더에서 바꾸는 것은 `agent/`·`settings.json`뿐이라는 규칙도 지킨다), 표 `slots(holder PK, key, host, pid, expires)`. holder = 실행기마다 다른 접두어 + 잡 id. 잡을 때 만료된 행과 이 PC에서 끝난 프로세스의 행을 지운다. 만료 = `max(2 × lease_s, 300 s)`, 실행기 반복마다 연장(지워졌으면 다시 넣음). 기록을 열 수 없으면 막지 않고 허락한다(실행마다 세던 예전 동작).
4. **보조 실행 프로세스**: 프로젝트 worker가 실행 하나를 도는 동안 대기 실행이 있고, 그 실행의 솔버 실행 설정으로 도는 실행 수(lease가 살아 있는 RUNNING·WAITING_LICENSE)가 그 설정의 `max_parallel_jobs`보다 적으면 `worker --project P --once`를 띄운다. 보조 프로세스는 등록부에 오르지 않고(프로젝트 worker는 여전히 하나) 대기 실행 하나를 `claim_next`로 가져가 끝내고 종료한다. 로그 `.runtime/worker-helper.log`.
   - 띄운 뒤 그 실행이 아직 대기 중이면 60 s 기다린다. 끝내 못 가져가면 기다림을 두 배씩(최대 600 s) 늘려 다시 띄운다.
   - worker가 쉬는 중이면 띄우지 않는다(worker 반복이 직접 가져간다). 업데이트 대기(`STOP_FILE`)·대체됨이면 띄우지 않는다.
   - 보조 프로세스가 도는 동안 worker는 쉬는 시간(`max_idle`)을 세지 않는다.
5. **바뀌지 않는 것**: 계획·결과·해시. 최대 동시 작업 수 1이면 보조 실행이 없고 실행은 전처럼 차례로 돈다. 같은 PC 안에서만 센다(다른 PC와는 나누지 않음).

## 3. 인터페이스

- `application/ports.py`: `JobSlots.acquire(key, limit, holder, ttl_s, force=False) -> bool`, `renew(key, holders, ttl_s)`, `release(holder)`; `RunHelpers.spawn()`, `busy()`; `RunStore.queue_state() -> (다음 대기 실행 ID | None, 도는 실행 ID들)`.
- `EvaluationRunner(..., slots=None)`, `RunExecutor(..., slots=None)`, `VirtualTestService(..., slots=None)`.
- `WorkerRuntime(..., helpers=None, run_slots=None, monotonic=time.monotonic, helper_grace_s=60.0)`, `dispatch_once() -> bool`. `run_slots(run_id)` = 스냅샷 `runs/<id>/snapshot/execution_profile.json`의 (profile_id, max_parallel_jobs).
- 구현: `infrastructure/execution/job_slots.py`(`SqliteJobSlots`), `local_worker.py`(`LocalRunHelpers`, `helper_command`).

## 4. 시험

- `tests/unit/test_job_slots.py`: 한도·키별·놓기·두 인스턴스 공유·force·만료·연장 복구·죽은 PID·기록 실패 시 허락.
- `tests/unit/test_worker_dispatch.py`: 띄우기 조건, 시작 중 다시 안 띄움, 못 가져가면 늦춰 다시, 한도 1·다른 설정, 쉬는 시간.
- `tests/unit/test_evaluation_runner.py`: 다른 실행이 자리 하나를 쥐면 1개로만, 다 차면 기다렸다 진행, 예외에도 놓음.
- `tests/integration/test_shared_slots.py`: 가상검증 → 최적화 제출 시 두 실행이 겹쳐 돌고 동시 잡 ≤ 2, 한도 1이면 차례로, 실제 보조 프로세스가 대기 실행을 끝냄.
