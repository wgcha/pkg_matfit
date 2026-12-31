# 설치 파일(exe)

상태: 확정(2026-12-23, 사용자 결정 "설치 파일(exe)"). 파일 백업·버전 규칙은 [deploy-version-guard.md](deploy-version-guard.md).
위치: `packaging/`(entry.py, matfit_onedir.spec, matfit.iss, installer_test.py), `infrastructure/execution/frozen_app.py`,
`.github/workflows/windows-installer.yml`.

## 1. 설치되는 것

| 위치 | 내용 | 업데이트 때 | 제거 때 |
| --- | --- | --- | --- |
| `{localappdata}\Programs\AP_PKG_MatFit\` | `AP_PKG_MatFit.exe`(창 전용), `matfit.exe`(콘솔: CLI·worker·MCP), `_internal\`, Gemini 배치 둘 | 새 파일로 바꿈(`_internal`은 비우고 넣음) | 지움 |
| 〃 `dyna\run_lsdyna_mpp.bat` | LS-DYNA 실행 배치 | 고쳤으면 그대로, 안 고쳤으면 새 원본 | 고쳤으면 남김 |
| 〃 `dyna\run_lsdyna_mpp.default.bat` | 이 버전의 원본(비교·복구용) | 바꿈 | 지움 |
| 〃 `.gemini\` | 앱이 만든 Gemini CLI 연결 | 그대로 | 남김 |
| `%APPDATA%\ap_pkg_matfit\` | 설정·솔버·라이브러리 | 설치 프로그램은 건드리지 않음 | 〃 |
| `문서\AP_PKG_MatFit\` | 프로젝트 기본 폴더 | 〃 | 〃 |

- 사용자 계정에만 설치한다(`PrivilegesRequired=lowest`): 설치 폴더에 배치 수정본과 `.gemini`를 쓴다.
- 업데이트도 되돌리기도 그 버전의 설치 파일을 실행하는 것이다. 같은 `AppId`라 제어판에는 하나만 보인다.

## 2. 실행 중 설치

- 앱 프로세스는 이름 있는 뮤텍스 `AP_PKG_MatFit_running_<gui|worker|mcp|cli>`를 끝날 때까지 쥔다.
- `gui`·`mcp`·`cli`가 있으면 까닭을 알리고 설치하지 않는다.
- worker는 창을 닫아도 남는다. 설치 프로그램이 `%LOCALAPPDATA%\ap_pkg_matfit\stop_idle_workers`를 만들면 worker는 **실행과 실행 사이에서만**
  그것을 보고 끝난다. 최대 15초 기다린 뒤 파일을 지우고, 그래도 worker가 있으면(계산 중) 설치하지 않는다. 도는 계산과 대기열은 그대로 이어진다.
- 제거도 같은 검사를 한다. 재시작 관리자(`CloseApplications`)는 worker를 끊을 수 있어 끈다.

## 3. 소스 설치와 다른 동작

| 것 | 소스(`install.bat`) | 설치본 |
| --- | --- | --- |
| worker 명령 | `python -m ap_pkg_matfit worker` | `matfit.exe worker` |
| MCP 서버 명령 | `python -m ap_pkg_matfit.cli mcp` | `matfit.exe mcp` |
| 코드 지문 | 패키지 폴더 파일 | exe 둘의 크기·수정 시각 |
| 솔버·Gemini CLI 환경 | 그대로 물려줌 | PATH의 `_internal`·Qt 변수·DLL 폴더를 뺌(솔버가 앱의 런타임 DLL을 읽지 않게) |

## 4. 만들기와 시험

`windows-installer` 워크플로가 설치 파일을 만들고 `installer_test.py`로 설치 → mock 실행 → 창 → 실행 중 거절 → Gemini 연결 → 업데이트 → 실행 둘을 함께(단계 37) → 되돌리기 →
제거를 실제로 한다. 패키징·worker 코드나 `__version__`이 바뀐 PR에서 돌고, 손으로도 돌릴 수 있다(workflow_dispatch).

받는 곳은 GitHub Release다(누구나 받을 수 있다). **버전을 올린 PR을 병합하면 공개된다**(2026-12-31부터, 손으로 누를 것 없음).

1. PR: `__version__`, `packaging/matfit.iss`, 안내문 `packaging/release_notes.md`의 '바뀐 점'을 새 버전으로 고친다(제목의 버전이 다르면 시험이 실패).
   아직 공개하지 않은 버전이면 지금 공개된 설치 파일을 깔고 새 파일로 업데이트·되돌리기까지 해 본다(`upgrade-from-previous`).
2. 병합: main에 push될 때마다 `plan`이 `__version__`이 이미 공개됐는지 본다. 공개됐으면 거기서 끝난다.
3. 공개: 아직이면 main 코드로 설치 파일을 만들어 1의 시험을 모두 다시 하고, 다 통과했을 때만 **그 파일을** Release `v<버전>`으로 공개한다(`publish`).
   태그는 그 main 커밋을 가리키고, 안내문 끝에 SHA-256을 적는다.

- 시험이 실패하면 공개하지 않는다. 고친 PR을 병합하면 같은 버전으로 다시 시도한다. 일시적인 실패면 GitHub에서 그 실행을 다시 돌린다.
- PR과 손으로 돌린 실행(workflow_dispatch)은 시험만 하고 공개하지 않는다.
- 버전을 올린 PR의 병합 승인은 외부 공개 승인이다. 승인을 물을 때 병합하면 공개된다는 것과 아직 확인하지 못한 것을 함께 적는다.
- 공개한 버전은 고치지 않는다. 문제가 있으면 버전을 올려 다시 낸다.

직접 만들 때: `pip install -e ".[ui,agent]" pyinstaller` → `pyinstaller packaging\matfit_onedir.spec` → `iscc /DMyAppVersion=<버전> packaging\matfit.iss`
→ `dist\installer\`.

## 5. 범위 밖

코드 서명(없으면 SmartScreen·사내 보안 경고가 날 수 있음), LS-DYNA·MPI·Gemini CLI 설치, 자동 업데이트 확인.
