# 단계 21 — 원격 HPC 게이트웨이 실행기(SLURM 클러스터, REST)

근거: 사내 HPC 게이트웨이 사용 안내(2026-12-17 사용자 공유. 공개 저장소라 주소·클러스터 이름·토큰은 적지 않는다).
게이트웨이가 SLURM 제출과 로그(`slurm.out`) 회수를 맡는다. 이 프로그램은 sbatch를 쓰지 않고 REST 네 단계만 쓴다.
덱 빌더·판독기는 로컬 LS-DYNA(`lsdyna@1`)와 같고 `JobExecutor`만 바꾼다(`infrastructure/execution/remote_gateway.py`).

## 1. 실행 프로필

| 필드 | 값 | 비고 |
| --- | --- | --- |
| `executor` | `remote_gateway` | `local_process`·`in_process`와 같은 자리 |
| `gateway_url` | `https://…` | 머신 프로필에서만(프로젝트 `config/profiles/execution/*.json`에 있으면 INVALID_INPUT). https만 |
| `gateway_app` | 기본 `lsdyna` | 게이트웨이 앱 id |
| `ncpu`·`memory` | 128 · `2000m` | 잡 인자 `params={"ncpu":…, "memory":…}`. 앱이 128코어 고정 → 1잡 = 노드 1대 |
| `max_parallel_jobs` | 기본 2 | 동시 잡 수 = 점유 노드 수. 화면 이름 "동시 잡 수(= 점유 노드 수)" |
| `poll_interval_s` | 20 | 완료 알림(push)이 없어 폴링 |
| `solver_mode` | `smp`·`mpp`(GPU 불가) | 판독기 선택에만 쓴다 |

새 필드는 기본값이면 JSON·해시에서 빠진다(예전 프로필·계획 해시 불변). 내장 `remote_hpc`가 기본값을 갖고, 새 id를
원격으로 등록하면 이 값을 바탕으로 채운다.

**개인 토큰(PAT)** 은 프로필·프로젝트 폴더·로그·`remote_job.json`에 두지 않는다. 찾는 순서: 환경 변수
`AP_PKG_MATFIT_HPC_TOKEN` → 사용자 폴더 `%APPDATA%\ap_pkg_matfit\gateway_tokens.json`(`{프로필 id: 토큰}`, 머신 프로필을
환경 변수로 공유 위치에 둬도 토큰은 사용자 폴더). 프로필을 지우거나 초기화하면 그 토큰도 지운다.
사용자는 게이트웨이 포털 'API 토큰' 화면에서 PAT를 한 번 발급받아 솔버 프로필에 붙여 넣는다(게이트웨이는 계정 로그인 API도 있지만 세션이 만료돼 장시간 최적화에 맞지 않아 쓰지 않는다, 2026-12-17 사용자 결정). 잡마다 필요한 업로드 티켓은 실행기가 PAT로 받는다.

## 2. 잡 한 건(`GatewayExecutor`)

1. **입력**: 덱 `main.k`의 `*INCLUDE`(실행 공유 `models/…/model.k`, 시도 폴더 `material.k`·rig·case 등)를 재귀로 그 내용으로
   바꿔 `main.k` 한 파일로 만든다(포함 파일의 `*KEYWORD` 줄과 `*END` 이후는 뺀다). `*INCLUDE_PATH` 등 변형·절대 경로·
   프로젝트 밖 경로·순환은 INVALID_INPUT. `POST /api/uploads`(PAT, 본문 없음) → `{id, ticket}`,
   `PUT /api/uploads/<id>/main.k`(티켓), `GET /api/uploads/<id>`로 크기 확인(다르면 다시). 업로드 단계 일시 장애는 3번까지(5 s, 15 s 쉼).
2. **제출**: `POST /api/jobs`(PAT, form: `app`, `params`(JSON 문자열), `upload_id`) → `id`(또는 `job_id`).
   시도 폴더 `remote_job.json` = {remote_job_id, upload_id, app, params, input, input_bytes, input_sha256, input_fingerprint,
   submitted_utc}. 주소·토큰은 적지 않는다. `JobHandle.scheduler_id` = 원격 잡 id.
3. **대기**: `GET /api/jobs/<id>`의 `state`.
   - PENDING 계열 → `JobState.QUEUED`(타임아웃에 넣지 않음). RUNNING·COMPLETING·모르는 값 → RUNNING, 타임아웃(`job_timeout_s`)은 RUNNING을 처음 본 때부터.
   - COMPLETED(종료 코드 0·없음) → 결과 받기 → FINISHED. 종료 코드가 0이 아니면 FAILED와 같이.
   - FAILED·TIMEOUT·NODE_FAIL·OUT_OF_MEMORY 등 → `log_lines=200`으로 로그 꼬리를 `slurm.out`에 저장, d3hsp·messag를 받아
     라이선스 문구(`license_patterns`)가 있으면 `LICENSE_UNAVAILABLE`(재시도), 아니면 `NUMERICAL_FAILURE`(사유 = 원격 상태·종료 코드·로그 마지막 줄).
   - CANCELLED(밖에서 취소) → CANCELLED.
4. **결과**: `GET /api/jobs/<id>/result` 목록에서 판독·진단에 쓰는 파일만 받는다: 출력 채널 소스(rcforc·nodout·rbdout 등), `rcforc`(소재 하중, 단계 33),
   `binout*`, `d3hsp`, `messag`, `mes####`, `status.out`, `slurm.out`. 그 밖(d3plot·재시작 파일 등)은 받지 않는다.
   파일 하나 받기(`result/file/<경로>`)가 4xx로 거부되면(바이너리 등) `result.zip`을 시도 폴더 임시 파일로 받아 그 파일만 꺼낸다.
   정상 종료인데 출력이 없고 로그에 라이선스 문구가 있으면 `LICENSE_UNAVAILABLE`.
5. **취소**: `DELETE /api/jobs/<id>`(실패해도 CANCELLED로 기록, 사유에 남김).

모든 끝 상태에서 `done.json`(로컬 실행기와 같은 모양 + `remote_job_id`·`remote_state`)을 쓴다.

## 3. 오류 분류

| 상황 | 상태·코드 | 실행기 공통 경로 |
| --- | --- | --- |
| 업로드 중 연결 실패·5xx·429(3번 시도 뒤), 제출 POST 연결 거부·이름 해석 실패·429·503(닿지 않음) | FAILED · `LICENSE_UNAVAILABLE`, 사유 "게이트웨이 연결 실패" | 자원 대기(license_wait_s × license_max_retries) 후 재제출 |
| 제출 POST 시간 초과·연결 끊김·500·502·504(접수됐을 수 있음, 단계 23) | QUEUED 유지(AMBIGUOUS) | 다시 POST하지 않고 잡 목록에서 업로드 id로 찾는다. 못 찾으면 기한 뒤 재제출(`stage23-remote-watchdog.md` T6) |
| 제출 때 토큰 거부(401·403)·주소/토큰 없음·덱 합치기 실패 | FAILED · `INVALID_INPUT` | 재시도 없음(토큰 거부는 저장 토큰이 바뀌었으면 한 번 더) |
| 제출 뒤 폴링·결과 받기 중 토큰 거부(PAT 만료·폐기) | RUNNING 유지 | 저장 토큰이 바뀌면 그 토큰으로 이어서. `job_timeout_s` 넘으면 `INVALID_INPUT`(사유에 원격 잡 id) |
| 폴링 연결 실패 | RUNNING 유지 | `job_timeout_s`보다 오래 이어지면 원격 취소 요청 후 `SOLVER_TIMEOUT` |
| 원격 잡이 없음(404 등, 등록 확인 뒤) | FAILED · `NOT_FOUND` | 실패(등록 확인 전 404는 단계 23 부재 판정) |
| 결과 받기 연결 실패 | RUNNING 유지(다음 폴링에서 다시) | `job_timeout_s` 넘으면 `OUTPUT_MISSING` |
| 결과 받기 거부(4xx, zip도 실패) | FAILED · `OUTPUT_MISSING` | 판정 불가 |

## 4. 재시작 시 다시 붙잡기(중복 제출 방지)

실행기 선택 메서드 `adopt(spec) -> JobHandle | None`. `EvaluationRunner`는 장애 전 기록이 진행 중(STARTING·RUNNING·QUEUED·UNKNOWN)이고
지문이 같은 시도에 대해 ① 완료 출력 판독(`_reconcile`) ② 실패하면 `adopt` ③ 그것도 없으면 새 시도 폴더로 제출 순서로 처리한다.
원격 실행기의 `adopt`는 그 시도 폴더에 `remote_job.json`이 있고(입력 지문 같음) `done.json`이 없으면 그 원격 잡을 다시 폴링한다.
로컬 실행기에는 `adopt`가 없어 동작이 그대로다.
단계 23부터 `remote_job.json`은 v2(제출 전 기록 `submissions`·감시 단계 `watch`)이고, 응답이 끊긴 제출·재제출 대기도 붙잡는다
(`stage23-remote-watchdog.md` §4). 이 절의 예전 기록(submissions 없음)도 그대로 읽는다.

## 5. 화면(1. 환경 > 솔버 실행 프로필)

- 등록 대화상자 맨 위 "실행 위치": 이 PC | 원격 HPC 게이트웨이(SLURM). 원격이면 솔버 파일·mpiexec·종류·명령 미리보기를 숨기고
  게이트웨이 주소, 앱, 개인 토큰(PAT, 가림 입력, 저장돼 있으면 "저장됨 · 바꿀 때만 입력"), [연결 시험], 코어·메모리·동시 잡 수를 받는다.
- [연결 시험] = 업로드 티켓 하나 발급 + 조회(파일은 올리지 않음, 티켓은 24 h 뒤 만료). 토큰 칸이 비면 저장된 토큰으로.
- 목록: 종류 "원격 HPC", 상태 "연결 설정됨"(주소·토큰 있음) | "주소·토큰 미설정", 명령 칸 "게이트웨이 앱 <app> · <n>코어 · 동시 <k>잡"(툴팁 주소).
- 실행 전 환경 점검(`check_environment`): 주소 없음(`gateway_url`), 토큰 없음(`gateway_token`)을 오류로 보인다.

## 6. 확인하지 못한 것(첫 실제 실행에서 볼 것)

- `result/file/<경로>`가 binout 같은 바이너리도 주는지(안 주면 zip으로 대체하도록 구현).
- `POST /api/jobs` 응답의 잡 id 키(`id`/`job_id`), 결과 목록 모양(`files`/목록), 로그 키(`log`). 몇 가지 모양을 받아들이게 했다.
