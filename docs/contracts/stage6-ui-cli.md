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

**종료 코드**

| 코드 | 의미 |
| --- | --- |
| 0 | 성공. `run status`는 `succeeded`·`completed_with_warnings`. `worker --once`는 처리 건이 없어도 0. `study run`은 설계안 ≥ 1개 `ok` |
| 1 | 분류되지 않은 내부 오류(`INTERNAL`) |
| 2 | 사용법 오류(argparse) |
| 3 | 입력·검증 오류: `INVALID_INPUT`, `MESH_INVALID`, `KEY_OVERLAP`, `LOCK_MISMATCH`, `HASH_MISMATCH`, `CARD_INVALID`, `REGISTRY_CONFLICT` |
| 4 | `NOT_FOUND`, `OFFLINE_CACHE_MISS` |
| 5 | 상태 충돌: `INVALID_STATE`, `STALE_WORKER`, `APPROVAL_DENIED` |
| 6 | `run status`가 `gate_blocked` |
| 7 | `run status`가 `failed`·`cancelled`, 또는 `study run`의 모든 설계안 실패 |
| 8 | `run status`가 비종료(`queued`, `running`, `waiting_license`, `interrupted`) |

매핑은 `cli.py`의 `EXIT_CODES: Mapping[ErrorCode, int]` 하나로 둔다. `cli.py`는 `bootstrap`과 `application`만 import한다.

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
