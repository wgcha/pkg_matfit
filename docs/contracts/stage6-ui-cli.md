# 단계 6 — CLI·PySide6 UI·패키징 계약

시나리오 S1, S6.5. CLI·UI·worker는 모두 `bootstrap.build_app`으로 같은 서비스를 얻는다(설계서 §9 "CLI와 수동/자동 UI가 동일 서비스·레시피"). 패키징은 설계서 §11-10: 개발/검증은 PyInstaller **onefile** 단일 exe, 정식 배포는 InnoSetup 인스톨러(초안).

## 1. CLI — `src/ap_pkg_matfit/cli.py`

```python
def build_parser() -> argparse.ArgumentParser
def main(argv: Sequence[str] | None = None) -> int     # pyproject `matfit = ap_pkg_matfit.cli:main`
```
공통 옵션: `--project PATH`(기본 현재 폴더), `--profile ID`, `--json`(기계 판독 출력, 한 줄 JSON). 출력은 stdout, 오류는 stderr에 `<ErrorCode>: <message>` + Issue 줄(`path: message`).

| 하위명령 | 인자 | 호출 서비스 |
| --- | --- | --- |
| `project init` | `--id`, `--name` | `ProjectService.init_project` |
| `data import` | `--case`, `--mapping mapping.json`(ImportSpec), `--qc-group`, `--qc-values v1,v2,…`, `files...` | `ProjectService.import_dataset` |
| `recipe validate` | `recipe.yaml` | `RunService.validate_recipe` |
| `run submit` | `recipe.yaml`, `--model-only`, `--cases a,b` | `RunService.submit` → `run_id` 출력 |
| `run status` | `RUN_ID` | `RunService.status` |
| `run events` | `RUN_ID`, `--after N`(기본 0) | `RunService.events` (한 줄 한 이벤트) |
| `run cancel` / `run resume` | `RUN_ID` | `RunService.cancel` / `resume` |
| `worker` | `--once`, `--poll-interval S`, `--max-idle S` | `App.worker.run_once` / `loop` |
| `approve` | `RUN_ID --verdict approved|held|rejected --reviewer NAME --reason TEXT [--result-hash H]` | `ApprovalService.record`(해시 생략 시 현재 `frozen_result_hash`) |
| `publish` | `RUN_ID [--archive]` | `PublishService.publish` |
| `library list` | `--model`, `--source`, `--text` | `MaterialLibrary.list` |
| `library import` | `card.k --meta meta.json` 또는 `--folder DIR` 또는 `--from-run RUN_ID` | `import_card` / `import_folder` / `register_approved` |
| `study run` | `study.json`(DesignStudySpec) | `VirtualTestService.run_comparison` |
| `gui` | — | `ui.__main__.main` (단일 exe에서 GUI 진입) |
| `tools list`·`tools schema`·`tools call` | 단계 20 §7(`NAME`, `--args JSON`·`--args-file`, `--mode`, `--client`) | `agent.toolset.build_toolset()`·`ToolRegistry.call` — `tools call`은 `--project`면 그 폴더를 열고, 없으면 현재 폴더가 프로젝트일 때만 열며 아니면 열린 프로젝트 없이 부른다(서버와 같이 `server_info`·`project_recent`·`project_open`·`registry_list`만 되고 나머지는 5, 단계 20 §10.4·§10.5) |
| `mcp` | `--project PATH`(선택, 주면 시작할 때 연다), `--mode read_only·assist·operate`(기본 read_only), `--client-name NAME`, `--toolset full·core`(기본 full), `--run-wait-max-s S`(1~300, 기본 50), `--print-config` | `agent.mcp_server.serve_stdio` — MCP stdio 서버(표준 출력 = 프로토콜, 기록은 표준 오류; 선택 의존성 `[agent]`, 없으면 5). 프로그램 단위: `--project`가 없으면 열린 프로젝트 없이 시작하고 에이전트가 `project_recent`·`project_open`으로 연다(`--project`가 프로젝트가 아니면 4, v1이면 5). `--print-config`는 클라이언트 등록용 JSON(`mcpServers.matfit`, `--project`를 줬을 때만 args에 포함)만 출력, 파일 쓰기 없음(단계 20 §10·§10.3·§10.4) |
| `agent connect` | `--client gemini`, `--workspace PATH`(기본 현재 폴더; 배치는 설치 폴더 `"%~dp0."`), `--mode`(기본 operate), `--allow-shell`·`--no-allow-shell`, `--keep-mode`, `--check`, `--check-if-changed`, `--dry-run`, `--open-client`, `--quiet`, `--require-client`, `--run-client`; 예전 `--project`·`--recent-project`·`--pick-project`(`--pick`)는 받기만 하고 쓰지 않음(한 줄 안내) | `agent_connect.connect_gemini` — `<workspace>/.gemini/settings.json`에 프로젝트 없이 시작하는 `mcpServers.matfit`(args에 `--project` 없음, cwd = workspace)만 병합(백업·멱등·원자적 쓰기), 기록은 사용자 설정 폴더 `agent/connect_gemini.json`(작업 폴더마다 한 항목); GUI 최근·고정 프로젝트 중 예전 프로젝트 단위 연결 기록(`<project>/agent/connect_gemini.json`)이 있는 곳은 그 기록에 있는 것만 지움(`legacy_cleaned`); 최근 목록은 바꾸지 않음; `--check`는 적힌 명령으로 서버를 띄워 initialize·tools/list; `--keep-mode`는 그 작업 폴더 기록의 모드·allow_shell을 이어 씀, `--quiet`는 설정을 바꿨을 때만 짧은 요약, `--check-if-changed`는 설정을 바꿨을 때만 `--check`, `--require-client`는 gemini가 없으면 설치 안내 + 4, `--run-client`는 같은 창에서 작업 폴더에서 gemini 실행·그 종료 코드(`connect_gemini.bat`; `--json`·`--dry-run`과 함께면 3); 작업 폴더가 없으면 4(단계 20 §10.1·§10.3·§10.4) |
| `agent disconnect` | `--client gemini`, `--workspace PATH`(기본 현재 폴더), `--project PATH`(예전 프로젝트 단위 연결도 해제), `--dry-run`; `--recent-project`·`--pick-project`(`--pick`)는 받기만 함 | `agent_connect.disconnect_gemini` — 작업 폴더에서 기록된 항목만 지우고 그 기록 항목을 지움(`disconnect_gemini.bat`), `--project`면 `disconnect_legacy_project`(그 프로젝트 기록에 있는 것만, 프로젝트가 아니면 4). 사람용 출력에 작업 폴더. 승인용 `agent approve`는 두지 않는다(승인은 GUI에서만) |

**종료 코드**

| 코드 | 의미 |
| --- | --- |
| 0 | 성공. `run status`는 `succeeded`·`completed_with_warnings`. `worker --once`는 처리 건이 없어도 0. `study run`은 설계안 ≥ 1개 `ok` |
| 1 | 분류되지 않은 내부 오류(`INTERNAL`) |
| 2 | 사용법 오류(argparse) |
| 3 | 입력·검증 오류: `INVALID_INPUT`, `MESH_INVALID`, `KEY_OVERLAP`, `LOCK_MISMATCH`, `HASH_MISMATCH`, `CARD_INVALID`, `REGISTRY_CONFLICT` |
| 4 | `NOT_FOUND`, `OFFLINE_CACHE_MISS` |
| 5 | 상태 충돌: `INVALID_STATE`, `STALE_WORKER`, `APPROVAL_DENIED`, `CONFLICT`·`POLICY_DENIED`·`NEEDS_APPROVAL`(단계 20 에이전트 도구) |
| 6 | `run status`가 `gate_blocked` |
| 7 | `run status`가 `failed`·`cancelled`, 또는 `study run`의 모든 설계안 실패 |
| 8 | `run status`가 비종료(`queued`, `running`, `waiting_license`, `interrupted`) |

매핑은 `cli.py`의 `EXIT_CODES: Mapping[ErrorCode, int]` 하나로 둔다. `cli.py`는 `bootstrap`과 `application`, 단계 20의 `agent`·`agent_connect`만 import한다(`agent.mcp_server`는 해당 명령에서만 지연 import).

## 2. UI — `src/ap_pkg_matfit/ui/`

```python
# ui/__main__.py
def main(argv: Sequence[str] | None = None) -> int   # --project, --profile; build_app → MainWindow
# ui/main_window.py
class MainWindow(QMainWindow):
    def __init__(self, app: App): ...                 # 페이지 탭: env, model, fit, auto, report
    event_bridge: EventBridge
# ui/event_bridge.py
class EventBridge(QObject):
    event_received = Signal(object)                    # RunEvent
    summary_changed = Signal(object)                   # RunSummary
    poll_failed = Signal(str)
    def __init__(self, run_service: RunService, interval_ms: int = 500): ...
    def watch(self, run_id: str, after_seq: int = 0) -> None
    def stop(self) -> None
# ui/view_models.py — 페이지 입력 초안 dataclass(RecipeDraft 등), Qt 미포함
# ui/pages/{env_page, model_page, fit_page, auto_page, report_page}.py — 각 QWidget 하나
```
- `EventBridge`: 내부 `_Poller(QObject)`를 `QThread`로 옮기고 그 스레드의 `QTimer`(interval_ms)로 `RunService.events(run_id, last_seq)`와 `status(run_id)`를 호출, 결과를 시그널로 내보낸다(큐 연결로 main thread 반영). 마지막 표시 `seq`를 보관해 재접속 시 누락 이벤트부터 받는다. 예외는 `poll_failed`로 알리고 다음 주기에 재조회. `stop()`은 타이머 정지 → `quit()` → `wait()`.
- 실행 제어 규칙: UI는 실행 제출·취소·재개·상태·이벤트를 **`RunService`로만** 한다(RunStore·worker·솔버·파이프라인 직접 호출 금지). worker는 별도 프로세스이며 UI는 `RunService`가 제공하는 워커 시작 요청만 쓴다(`RunService.ensure_worker() -> None`, 포트 `WorkerLauncher`를 infrastructure `local_worker.py`가 `subprocess`로 구현). 승인·발행·라이브러리·설계안 화면은 각 Application 서비스(`ApprovalService`, `PublishService`, `MaterialLibrary`, `VirtualTestService`)를 호출하고, 오래 걸리는 `run_comparison`은 `QThread`에서 부른다.
- 페이지 역할: `env_page` 프로젝트 열기·프로필 선택·`ProjectService.check_environment` 결과 표시; `model_page` 케이스 선택 → `RunRequest(mode="model_only")` 제출, 메쉬 검사 결과 표; `fit_page` 레시피의 한 단계만 담은 레시피를 `recipes/_fit_<stage>.yaml`로 저장 후 `submit`(수동 피팅도 같은 서비스); `auto_page` 레시피 로드·`validate_recipe`·제출·진행률·취소·재개·이벤트 로그; `report_page` 실행 선택, `report.html` 경로 열기(`QDesktopServices`), 승인 입력, 발행. 그래프는 matplotlib `FigureCanvasQTAgg`.
- UI 모듈(`__main__` 제외)은 `bootstrap`·`infrastructure`·`plugins`를 import하지 않는다(README §6.3).

## 3. 패키징 — `packaging/`

| 파일 | 내용 |
| --- | --- |
| `packaging/matfit_onefile.spec` | 개발·검증용 단일 exe `AP_PKG_MatFit.exe`. 진입 스크립트 `packaging/entry.py`(인자 없으면 GUI, 있으면 `cli.main`; `worker`도 같은 exe 하위명령). `EXE(..., a.binaries, a.datas, ...)` 형태의 onefile, `console=True`(CLI·worker 출력 필요). `datas`: `src/ap_pkg_matfit/resources`(schemas, profiles) 전체. `hiddenimports`: `PySide6.QtSvg`, `matplotlib.backends.backend_qtagg`. 실행 중 쓰기는 프로젝트 폴더·`%LOCALAPPDATA%\ap_pkg_matfit`만(임시 압축 해제 폴더에 쓰지 않음). |
| `packaging/matfit_onedir.spec` | 인스톨러 입력용 onedir(`COLLECT`) 빌드, 같은 진입·데이터. |
| `packaging/matfit.iss` | InnoSetup 초안: `dist\matfit\*` 설치, `{autopf}\AP_PKG_MatFit`, 시작 메뉴 GUI 바로가기(`gui`), 제거 시 프로젝트 폴더 보존, 버전은 `ap_pkg_matfit.__version__`. 서명·LS-DYNA/MPI 설치는 범위 밖(주석). |

PyInstaller·InnoSetup은 이 환경에 없으므로 빌드는 하지 않고 spec 정적 검사만 한다.

## 4. 공유 DTO
사용만: `App`, `RunRequest`, `RunSummary`, `RunEvent`, `RunStatus`, `Issue`, `ErrorCode`, `MatfitError`, `ImportSpec`, `ApprovalDecision`, `PublishManifest`, `MaterialQuery`, `CardMeta`, `DesignStudySpec`. 새 포트: `WorkerLauncher`(`application/ports.py`, `launch(project_root: str) -> None`).

## 5. 필수 테스트

| 파일 | 확인 항목 |
| --- | --- |
| `tests/unit/test_cli.py` | 모든 하위명령 파싱; 임시 프로젝트(mock_test)로 `project init` → `data import` → `recipe validate`(0) → `run submit` → `worker --once` → `run status`(0) → `run events --after 0` 줄 수 = 이벤트 수; 잘못된 레시피 3; 없는 run 4; 완료 실행 `resume` 5; gate_blocked status 6; 취소 status 7; 제출 직후 status 8; `approve` → `publish` 후 material.k; `library import --folder`; `study run` 0/7; `EXIT_CODES` 표와 일치 |
| `tests/integration/test_same_service.py` | 같은 레시피를 CLI `run submit`과 `App.run_service.submit`(UI 경로)로 제출 → `snapshot/plan.json` plan_hash 동일 |
| `tests/ui/conftest.py` | `os.environ["QT_QPA_PLATFORM"]="offscreen"`을 import 전에 설정, 세션 `QApplication` 하나, 임시 프로젝트 + mock_test |
| `tests/ui/test_ui_smoke.py` | `MainWindow` 생성·5개 페이지 표시; auto 페이지에서 레시피 로드·검증 결과 표시; 제출 후 테스트 스레드에서 `worker.run_once` → `EventBridge.event_received`가 5 s 안에 `RUN_FINISHED` 수신(`QSignalSpy`/이벤트 루프 대기); 취소 버튼 → `RunService.cancel` 호출로 `cancelled`; 창 닫고 새 `MainWindow`로 같은 run 재접속 → `after_seq` 이후 누락 없이 수신; report 페이지가 `report.html` 경로 표시; 폴링 중 UI 이벤트 루프 응답(타이머 콜백 지연 < 1 s); 종료 시 `QThread` 정지 |
| `tests/unit/test_packaging_spec.py` | onefile spec에 `COLLECT` 없음·`resources` datas 포함·`console=True`; onedir spec에 `COLLECT`; `.iss`에 `[Setup]`·`[Files]`·`[Icons]`; `entry.py` 인자 분기 |

## 6. 완료 기준
```
.venv\Scripts\python.exe -m pytest tests/unit/test_cli.py tests/unit/test_packaging_spec.py tests/integration/test_same_service.py
.venv\Scripts\python.exe -m pytest tests/ui
.venv\Scripts\python.exe -m pytest
```

## 7. 개정 (단계 6 마무리)

- **WorkerLauncher 구현**: 포트 `WorkerLauncher.launch(project_root)`와 `WorkerPresence`(`register(generation|None) -> int|None`, `beat(generation) -> bool`, `release(generation)`)를 `application/ports.py`에 둔다. 구현은 `infrastructure/execution/local_worker.py`의 `LocalWorkerLauncher`·`WorkerRegistry`.
  - 등록부: `<project>/.runtime/worker.sqlite3` 단일 행(`generation, pid, state, heartbeat_utc`). 살아 있음 = `state ∈ {starting, running}` ∧ heartbeat가 `stale_s`(기본 15 s) 안 ∧ PID 생존(PID 기록 전 `starting` 예약은 살아 있는 것으로 본다). 예약·등록은 `BEGIN IMMEDIATE`로 직렬화.
  - `launch`: 살아 있는 worker가 없을 때만 새 세대를 `starting`으로 예약 → 자식 실행 → PID 기록. 시작 실패는 예약을 `failed`로 돌리고 `MatfitError(INTERNAL)`.
  - 자식 명령: 개발 `python -m ap_pkg_matfit worker --project ROOT --generation N [--profile P]`(`src`를 `PYTHONPATH` 앞에 추가), 패키징 exe(`sys.frozen`) `<exe> worker ...`(+ `PYINSTALLER_RESET_ENVIRONMENT=1`로 onefile 임시 폴더 비공유). Windows `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`(가능하면 `CREATE_BREAKAWAY_FROM_JOB`; 12-14 개정: `DETACHED_PROCESS`는 venv 런처·onefile이 띄운 진짜 worker에 콘솔 창이 떠서 바꿈), POSIX `start_new_session`. stdin 없음, stdout/stderr는 `.runtime/worker.log`(추가 쓰기).
  - `WorkerRuntime.serve(poll, max_idle, generation)`: 등록 → heartbeat 스레드(2 s) → `loop`. 예약 세대가 이미 바뀌었으면 실행 없이 `False`(CLI는 0 종료, `--json` `{"run_id":null,"superseded":true}`). heartbeat가 대체를 알리면 현재 실행을 마친 뒤 종료. `generation=None`(수동 `matfit worker`)은 살아 있는 worker가 없으면 등록, 있으면 등록 없이 실행(실행 claim은 RunStore 세대로 안전).
  - `matfit worker`에 내부용 `--generation N`(도움말 숨김), `run submit`에 `--start-worker`(제출 뒤 `ensure_worker`). `python -m ap_pkg_matfit`은 `cli.main`.
- **bootstrap**: `App.profile_catalog`(공개 필드) 추가. `AppOverrides.worker_launcher`(대체 launcher), `AppOverrides.launch_worker`(기본 True; False면 launcher 미연결 → `ensure_worker()` 무동작). 기본 조립은 `LocalWorkerLauncher`를 연결하고 `WorkerRuntime`에 같은 등록부를 `presence`로 준다. 시험 fixture(`ProjectFixture.app`)는 `launch_worker=False`.
- **RunService**: `launcher: WorkerLauncher | None`, 공개 속성 `has_worker_launcher: bool`. `ensure_worker()`는 launcher가 없으면 아무것도 하지 않는다.
- **UI**: `__main__`은 기본으로 launcher를 쓰고(제출·재개 때 페이지가 `ensure_worker`, 프로젝트를 열 때 `queued/running/waiting_license` 실행이 있으면 `ensure_worker`), GUI 내부 worker 스레드는 launcher가 없는 조립에서만 쓰는 폴백. `--no-worker`는 launcher를 연결하지 않는다(worker를 따로 실행). CLI·UI는 서비스의 비공개 속성(`_catalog`, `_launcher` 등)에 접근하지 않는다(`test_module_independence`가 AST로 검사).
- **수동 피팅 레시피 저장**: `ProjectService.save_recipe(rel, text) -> ArtifactRef`(원자적 쓰기, `recipes/` 아래 `.yaml/.yml/.json`만, `..`·빈 구성요소·드라이브 문자 `INVALID_INPUT`, 내용 검증은 `validate_recipe`). `fit_page`는 이것만 쓴다. `ui/_files.py`는 표시용 읽기 전용.
- **발행 버튼**: 승인 대기(`approval_state == "pending"`) 중이거나 실행이 `queued/running/waiting_license/interrupted`면 비활성. 승인·보류·반려 결정 뒤, 또는 승인 대상이 아닌(`none`) 종료 실행은 활성.
- 시험 추가: `tests/integration/test_local_worker.py`(실제 분리 프로세스가 mock 레시피 완료·`ensure_worker` 반복 시 세대 1·프로세스 하나, 등록부 세대/heartbeat 규칙, 분리 플래그, frozen 명령), `tests/ui/test_ui_smoke.py`(페이지 → launcher 요청, 실제 worker로 창 닫은 뒤 완료·새 창 `after_seq` 이어받기, 승인 전 발행 비활성), `tests/integration/test_cli.py`(`--start-worker`, 대체된 세대 0 종료, `python -m ap_pkg_matfit`), `tests/unit/test_module_independence.py`(UI 계산·실행 모듈 import 금지, 비공개 속성 접근 금지, UI 파일 쓰기 금지), `tests/unit/test_packaging_spec.py`(frozen worker 명령 해석, resources datas).
