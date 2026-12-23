# 단계 23 — 원격 HPC 잡 전달 감시자(제출 확인·진척·안전한 재제출)

근거: 2026-12-21 사용자 보고("원격 HPC 솔버 모드에서 가끔 GUI는 실행 중인데 게이트웨이 잡 목록·웹에는 잡이 없다")와
권장안 확정("권장안대로", 2026-12-21). 단계 21(`stage21-remote-gateway.md`) 실행기 위에 얹는다. 공개 저장소라 주소·토큰은 적지 않는다.

## 0. 코드상 원인(main 9d5fd1d)

| # | 이전 동작 | 결과 |
| --- | --- | --- |
| G1 | 제출 응답에 잡 id가 오면 바로 실행 중. PENDING 계열(SUBMITTED·QUEUED·WAITING 포함)은 시간 제한 없음(`job_timeout_s`는 RUNNING부터) | 게이트웨이가 id만 주고 SLURM에 못 넘긴 잡은 무한 대기 |
| G2 | 제출 POST 연결 실패·타임아웃·5xx → `LICENSE_UNAVAILABLE`로 120 s 쉬고 새 시도 폴더로 재제출 | POST가 실제로 접수됐는데 응답만 끊겼으면 중복 잡 |
| G3 | 폴링 연결 실패는 `job_timeout_s`까지 실행 중 | 그대로 둔다(연결 실패는 '없음'이 아니다) |
| G4 | 폴링 상세(원격 상태·응답 없음 등)가 실행 기록·화면에 남지 않음 | 감시 이벤트를 실행 기록에 남긴다(§5) |

## 1. 원칙

- 제출·재제출 주체는 하나: worker 안의 `GatewayExecutor`. 별도 예약 작업·감시 프로세스는 쓰지 않는다.
- 감시자 = 잡마다 시각 조건(트리거)을 가진 상태 기계(`infrastructure/execution/remote_watch.py`, 순수·시계 주입).
  실행기 공통 루프가 `poll()`을 부를 때(`poll_interval_s`, 원격 기본 20 s) 기한이 된 트리거만 처리한다. 대기는 모두 비차단.
- '있다'는 증거는 1번이면 충분하다. '없다'는 기한 + 연속 확인으로만 판정한다.
- 게이트웨이 연결 실패·토큰 거부는 '없음'이 아니다(판정 보류, 재제출하지 않음, 연속 부재 횟수도 0으로).
- SLURM 대기(PENDING)는 정상이다. 재제출하지 않는다.
- 공통 루프(`evaluations.py`)의 재시도 규칙과 로컬 실행기 동작은 바꾸지 않는다. 공통 루프에는 감시 메모를 실행 기록으로 넘기는 선택 연결만 더한다(§5).

## 2. 잡 단계(`WatchPhase`)

```
POSTING ──응답 id──▶ ACCEPTED ──등록 증거──▶ CONFIRMED ──RUNNING──▶ RUNNING ──▶ 끝(기존 처리)
   │ (응답 애매)        │ (T1 부재 판정)
   ▼                    ▼
AMBIGUOUS ──(T6)──▶ GHOST ──▶ RESUBMIT_WAIT ──기한──▶ POSTING …
HELD(회로 차단 중, 새 제출·재제출 보류) ──해제──▶ POSTING
```

- 등록 증거(`presence`): ① 응답에 SLURM 잡 번호 칸(§2.1)이 비어 있지 않음, 또는 ② 상태가 RUNNING 계열·COMPLETED·FAILED 계열·CANCELLED,
  또는 ③ 상태가 PENDING이고 이 실행기가 아직 SLURM 번호 칸을 본 적이 없음.
- 부재(`absent`): HTTP 404, 또는 상태가 `watch_absent_states`(기본 SUBMITTED·QUEUED·WAITING·UPLOADING·CREATED·NEW·ACCEPTED)에 있음,
  또는 상태가 PENDING인데 SLURM 번호 칸을 본 적이 있는 게이트웨이에서 그 값이 비어 있음.
- 중립: 연결 실패·5xx·429·401·403, 빈 상태 문자열. 연속 부재 횟수를 0으로 되돌린다.
- CONFIRMED 뒤의 404는 기존대로 `NOT_FOUND` 실패(감시자 재제출 대상 아님).

### 2.1 SLURM 번호 칸
응답 최상위 또는 `job` 안의 `slurm_job_id`·`slurm_id`·`slurm_jobid`·`scheduler_job_id`·`scheduler_id`·`batch_job_id` 중 처음 있는 칸.
칸이 하나라도 있으면(값이 null이어도) 그 실행기 인스턴스는 "번호 칸 있는 게이트웨이"로 기억한다.

## 3. 트리거와 기본값

| 트리거 | 시각 조건 | 확인 | 판정·조치 |
| --- | --- | --- | --- |
| T1 등록 마감 | 제출 응답부터 `watch_confirm_s`(180 s) | 마감까지 등록 증거 0회 **그리고** 마지막 `watch_confirm_checks`(3)회 연속 부재, 그 연속 부재의 처음과 끝이 60 s 이상 떨어짐 | GHOST |
| T2 진척 | RUNNING 뒤 `watch_progress_s`(300 s)마다 | `GET /api/jobs/<id>?log_lines=30`. 로그에서 해석 시간 `t`(마지막 값)와 로그 꼬리 해시 | 25 % 단위 이정표를 넘으면 메모. `t`·꼬리가 `watch_stall_warn_s`(1800 s) 동안 그대로면 경고 메모 1회(다시 움직이면 재무장). 자동 조치 없음 |
| T3 대기 장기 | PENDING(등록 확인 뒤) 1800 s마다 | 대기 사유 칸(`reason`·`state_reason`·`pending_reason`) | 메모. `watch_pending_warn_s`(7200 s) 넘으면 경고 메모 1회("HPC 웹에서 잡이 보이는지 확인"). RUNNING 뒤 다시 PENDING 계열(requeue 등)이면 대기 처리(CONFIRMED)로 돌아가 T3 타이머를 다시 재고, T2 로그 요청은 다시 RUNNING이 된 뒤 `watch_progress_s`마다 |
| T4 재제출 | GHOST 뒤 `watch_resubmit_backoff_s`[k](60 s, 180 s, ±20 % 지터, 마지막 값 반복) | 옛 id `DELETE`(404 = 이미 없음, 그 밖 실패는 기록만) → 같은 `upload_id`가 살아 있으면(이 프로세스가 티켓을 갖고 있고 크기 일치) 재사용, 아니면 새 업로드 → `POST /api/jobs`(재사용이 4xx로 거부되면 새 업로드로 한 번 더) | 잡(시도 폴더)당 재제출 최대 `watch_resubmit_max`(2)회. 넘으면 FAILED · `OUTPUT_MISSING`, 사유 "게이트웨이 전달 실패: N번 제출했으나 HPC에 등록되지 않음(원격 잡 id …)" → 공통 루프가 판정 불가로 넘기고 다음 설계점 진행 |
| T5 회로 차단 | 900 s 안에 서로 다른 잡 GHOST 3건 | — | 600 s 동안 새 제출·재제출을 HELD로 보류, 경고 메모. 보류 해제 뒤 다시 세기 |
| T6 애매한 제출 | POST가 시간 초과·연결 끊김·500·502·504 | 잡 목록 `GET /api/jobs`가 있으면(200·목록) `upload_id`가 같은 잡을 찾음 | 찾으면 그 id로 ACCEPTED(재제출 아님). 못 찾거나 목록 API가 없으면 `watch_confirm_s` 뒤 한 번 더 찾고, 그래도 없으면 GHOST(재제출 횟수에 포함). 목록 항목 중 하나라도 `upload_id`가 없으면 목록 API가 없는 것과 같이 다룬다(찾으면 붙잡되 '없음'은 믿지 않음 → GHOST 때 §4 중복 확인 메모) |

- POST가 연결 거부·이름 해석 실패·429·503이면 전달되지 않은 것으로 본다: 기존처럼 `LICENSE_UNAVAILABLE`(자원 대기 후 새 시도).
  첫 제출(`submit`)의 업로드 단계(POST 전) 실패도 기존 그대로(일시 장애 3번 시도).
- 폴링 중 (재)제출(T4 재제출, HELD 뒤 제출)은 그 자리에서 기다리지 않는다(다른 잡 폴링이 멈추지 않게). 업로드 단계(POST 전)
  일시 장애면 RESUBMIT_WAIT로 두고 마지막 `watch_resubmit_backoff_s` 값(지터 포함) 뒤 다시 한다(재제출 횟수는 쓰지 않음).
  첫 실패부터 `job_timeout_s`를 넘으면 FAILED · `LICENSE_UNAVAILABLE`("게이트웨이 연결 실패", 공통 루프의 자원 대기·새 시도 —
  옛 id는 이미 `DELETE`를 보냈고 새 POST는 없었다. 그 취소 요청이 실패했으면 옛 잡이 남을 수 있음은 일반 재제출과 같고 `ghost_ids`·기록에 남는다).
- T6 찾기(잡 목록 조회)가 연결 실패·토큰 거부(새 토큰 없음)로 막히면 판정 보류(QUEUED, 재제출 없음). 그 상태가 `job_timeout_s`보다
  오래 이어지면 FAILED · `OUTPUT_MISSING`(공통 루프가 판정 불가로 넘김, 자동 재제출 없음), 사유 "게이트웨이 전달 확인 불가: …",
  `remote_watch.jsonl`과 실행 기록에 "응답 끊긴 제출의 원격 잡을 확인할 수 없음 — HPC 웹에서 중복 잡 확인".
- POST가 401·403이면 기존 그대로(`INVALID_INPUT`, 저장 토큰이 바뀌었으면 한 번 더).
- HELD·RESUBMIT_WAIT·AMBIGUOUS·POSTING 동안 `poll()`은 `JobState.QUEUED`를 돌려준다(`SOLVER_TIMEOUT`에 넣지 않음. 위 두 한도 —
  T6 찾기 막힘·폴링 중 업로드 실패 — 만 `job_timeout_s`로 끝낸다).
- 취소(`cancel`)는 단계와 무관하게 현재 원격 id가 있으면 `DELETE`, 없으면 바로 CANCELLED.

## 4. 중복 방지

- **제출 전 기록**: POST 직전에 `remote_job.json`의 `submissions`에 `{seq, upload_id, state:"posting", posted_utc}`를 먼저 쓴다.
  응답이 오면 `remote_job_id`·`state:"accepted"`·`accepted_utc`. 애매하면 `state:"ambiguous"`.
- 재제출 전 옛 id에 `DELETE` + `state:"ghost_cancelled"`(취소 실패면 `cancel_detail`). 판독은 현재 id만 한다.
- **불변식**: 시도 폴더 하나의 `submissions`에서 `accepted`(살아 있는 것으로 보는) 항목은 최대 1개.
- 재시작(`adopt`): 마지막 항목이 `accepted`면 그 id를 다시 감시한다. 단계는 `watch.phase`가 CONFIRMED·RUNNING이면 그대로,
  아니면 ACCEPTED로 하고 T1 기한은 붙잡은 때부터 다시 잰다(오판 방지). 마지막 항목이 `posting`·`ambiguous`면 AMBIGUOUS로 붙잡아 T6.
  업로드 티켓은 저장하지 않으므로 재시작 뒤 재제출은 새 업로드.
- 예전(단계 21) `remote_job.json`(submissions 없음)은 `remote_job_id` 하나짜리 `accepted`로 읽는다.
- 남는 위험: 잡 목록 API가 없는(또는 항목에 `upload_id`가 없는) 게이트웨이에서 응답이 끊긴 제출이 실제로 접수됐다면 그 원격 잡은
  찾을 수 없어 중복이 남을 수 있다. 이때(그리고 목록 조회가 `job_timeout_s` 넘게 막혀 끝낼 때) `remote_watch.jsonl`과 실행 기록에
  "응답 끊긴 제출의 원격 잡을 확인할 수 없음 — HPC 웹에서 중복 잡 확인"을 남긴다.
- 합친 입력과 업로드 티켓은 메모리에만 두고, 잡이 끝나면(FINISHED·FAILED·CANCELLED) 버린다.

## 5. 상태 기록

- `remote_job.json`(v2, 단계가 바뀔 때만 원자적 쓰기): 단계 21 칸 유지(`remote_job_id`·`upload_id`·`submitted_utc` = 현재 제출, 애매·대기 중이면 `remote_job_id` null)
  + `schema: 2` + `submissions[]` + `watch{phase, confirmed_utc, last_progress_utc, sim_time, end_time, resubmits}`. 주소·토큰·티켓은 쓰지 않는다.
- `remote_watch.jsonl`(시도 폴더, `append_line`, 폴링마다가 아니라 판정·조치 때만): `{utc, trigger, remote_job_id, remote_state, decision, action, detail}`.
  잡마다 첫 200(JSON) 응답과 GHOST 판정(그 판정을 낸 200 응답) 때는 `keys`(응답 칸 이름 목록)도 남긴다(첫 실기에서 게이트웨이
  응답 모양 확인용). 404 등 오류 응답으로는 `keys`를 남기지 않는다.
- `done.json`: `resubmits`(정수), `ghost_ids`(목록) 추가(0·빈 목록이어도 원격이면 쓴다).
- **실행 기록**: 실행기 선택 메서드 `drain_notes() -> list[tuple[job_id, text]]`. 공통 루프는 폴링·제출 뒤 이것을 비워 ledger 선택 메서드
  `note(job_id, text)`로 넘긴다. 파이프라인 ledger는 `MessageCode.REMOTE_WATCH` 이벤트(화면 이름 "HPC 감시", detail = text)를 남긴다.
  공통 루프가 `LICENSE_UNAVAILABLE`로 자원 대기에 들어갈 때 실행기 사유(`status.detail`)도 같은 길로 메모한다.
  메모 문구 예: "HPC 등록 확인 안 됨(3분, 원격 SUBMITTED) → 옛 잡 취소, 1분 뒤 다시 제출 1/2", "다시 제출함(원격 잡 id …)",
  "HPC 등록 확인(SLURM …)", "진행 50 %(t=…/… s)", "30분째 진행 없음(t=…)", "원격 대기 2시간 넘음 — HPC 웹에서 잡이 보이는지 확인",
  "게이트웨이 전달 실패 3건/15분 → 새 제출 10분 보류", "응답이 끊긴 제출을 목록에서 찾음(원격 잡 id …)".
  모니터 화면 코드는 바꾸지 않는다(이벤트 목록에 그대로 보인다). 실행 기록에 남기는 문구에 주소·토큰은 넣지 않는다
  (전체 주소·host:port·호스트 이름 모두 지운다 — 인증서 오류 문구 등에 호스트 이름만 나와도).

## 6. 설정(실행 프로필, 기본값이면 JSON·해시에서 빠짐, 화면 없음)

| 필드 | 기본 | 범위 |
| --- | --- | --- |
| `watch_confirm_s` | 180 | 60~1800 |
| `watch_confirm_checks` | 3 | 2~10 |
| `watch_resubmit_max` | 2 | 0~5 (0 = 감시·기록만, 재제출 없음 → 마감에 바로 전달 실패) |
| `watch_resubmit_backoff_s` | [60, 180] | 각 10~1800, 1~5개 |
| `watch_progress_s` | 300 | 60~3600 |
| `watch_stall_warn_s` | 1800 | 300~86400 |
| `watch_pending_warn_s` | 7200 | 600~172800 |
| `watch_absent_states` | §2 기본 7개 | 대문자 문자열 목록 |

회로 차단(3건·900 s·600 s), 대기 메모 간격(1800 s), 로그 줄 수(30)는 모듈 상수. 로컬 실행기는 이 필드를 읽지 않는다.

## 7. 해석 시간과 종료 시간

- 종료 시간: 합친 입력의 `*CONTROL_TERMINATION` 첫 데이터 줄 첫 칸(고정 10칸 또는 쉼표). 못 읽으면 `end_time` null, 진행률 없이 `t`만.
- 해석 시간: 로그 꼬리에서 LS-DYNA 사이클 줄의 `t <수>` 마지막 값(예: `  12345 t 1.2345E-03 dt 1.00E-07 …`).

## 8. 시험(가짜 게이트웨이, 단조 시계·sleep·난수 주입, 실제 대기 없음)

1. id를 주고 계속 SUBMITTED → T1에 옛 id DELETE + 재제출 1회, 두 번째는 정상 → FINISHED. 어느 순간에도 accepted 1개.
2. 120 s에 RUNNING으로 나타남 → 재제출 없음.
3. POST 응답 끊김(서버는 잡 생성), 목록 API 있음 → upload_id로 찾아 붙잡기, 게이트웨이 잡 수 1.
4. POST 응답 끊김, 목록 API 없음, 서버도 잡 없음 → T1 뒤 재제출 1회.
5. 확인 중 연결 실패가 이어짐 → 재제출 없음(부재 횟수 0으로).
6. 계속 SUBMITTED → 재제출 2회 뒤 FAILED · OUTPUT_MISSING, 다른 잡은 계속.
7. 서로 다른 잡 3개 GHOST → 600 s HELD(제출 POST 없음) 뒤 재개.
8. PENDING 3 h(번호 칸 없음) → 재제출 없음, 대기 경고 메모 1회.
9. 번호 칸이 있는 게이트웨이에서 번호 없는 PENDING이 계속 → GHOST.
10. 재시작: posting 기록 → AMBIGUOUS로 붙잡기, accepted 기록 → 재제출 없이 이어서 감시, 예전 v1 기록 → 그대로 붙잡기.
11. 진척: `t` 이정표 메모, 1800 s 무변화 경고 1회.
12. 메모가 파이프라인 이벤트 `REMOTE_WATCH`로 남고, 문구·`remote_job.json`·`remote_watch.jsonl`에 주소·토큰 없음.
13. 단계 21 시험 전부 그대로 통과.
14. 후속 수정: 끝난 잡은 합친 입력·업로드 티켓을 들고 있지 않음. T6 찾기가 `job_timeout_s` 넘게 막히면 `OUTPUT_MISSING`(다시 POST 없음,
    중복 확인 메모). 폴링 중 재제출은 sleep 없음(업로드 실패는 다음 기한에, 한도 넘으면 `LICENSE_UNAVAILABLE`). 호스트 이름만 있는
    오류 문구도 지움. `upload_id` 없는 목록 = 목록 없음(중복 확인 메모). requeue 뒤 T3 다시·로그 요청은 RUNNING 때만.
    `keys`는 200 응답에서만.
