# ap-pkg-matfit

AP PKG 가상시험 및 재료물성 자동 역추정 프로그램. 3점 굽힘 F–δ(Stage 1)와 소형충격 F–t(Stage 2) 시험 데이터로 재료 파라미터를 역추정하고, 승인된 물성을 LS-DYNA `*MAT` 카드로 발행한다.

- 설계: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), 시나리오: [docs/SCENARIOS.md](docs/SCENARIOS.md)
- 이관 안내(검증 현황·다듬을 곳): [docs/HANDOVER.md](docs/HANDOVER.md)
- 개발 계획: [docs/PLAN.md](docs/PLAN.md), 결정: [docs/decisions.md](docs/decisions.md), 계약: [docs/contracts/](docs/contracts/)

## 설치·실행 (Windows, 원클릭)

1. Python 3.11 x64 이상을 설치한다.
2. `install.bat`을 더블클릭한다. `.venv`를 만들고 프로그램과 GUI 패키지를 설치한다(다시 실행하면 복구·갱신).
3. 설치 폴더와 바탕화면에 생긴 **AP PKG MatFit** 바로가기를 더블클릭한다(앱 아이콘, 콘솔 창 없음, 오류는 `%APPDATA%\ap_pkg_matfit\gui.log`). 콘솔 출력을 보려면 `run_gui.bat`을 쓴다(설치가 안 돼 있으면 `install.bat`을 먼저 돌린다). 바탕화면 바로가기가 필요 없으면 `install.bat /nodesktop`.
   `--project`를 주지 않으면 현재 폴더가 프로젝트가 아닐 때 가장 최근에 연 프로젝트가 열린다. 다른 프로젝트는 1번 탭 "최근 프로젝트" 카드(고정 가능)에서 연다.
4. LS-DYNA 실행 방법은 1번 탭 > "솔버 실행 프로필"에서 [등록...]으로 실행 파일·배치를 골라 이름을 붙여 저장하고 목록에서 고른다(이 PC의 `%APPDATA%\ap_pkg_matfit\machine_profile.json`). 내장 `local_dyna_mpp`는 저장소의 `dyna\run_lsdyna_mpp.bat`(사내 R16.1 MPP 배치)을 기본으로 쓴다. 사내 HPC(SLURM)로 돌리려면 실행 위치를 "원격 HPC 게이트웨이"로 고르고(내장 `remote_hpc`를 [수정...]), 게이트웨이 주소와 게이트웨이에 로그인해 발급한 개인 토큰(PAT)을 한 번 넣은 뒤 [연결 시험]으로 확인한다. 이후 잡마다 업로드·제출·대기·결과 받기는 자동이다.

5. 작업 순서: 2번 탭 [모델 생성] → 3번 탭에서 CSV를 고르고 [데이터 등록] → "4. 해석 계획 › 최적화"에서 레시피를 고르고 [이 계획으로 실행](한 Stage만은 행을 골라 [선택 Stage만 실행]) → "5. 실행·진행 상황"(실행 목록에서 골라 보기) → "6. 결과·리포트"에서 승인·[물성 카드 내보내기]. 4·5·6번 탭의 하위 탭 [최적화 | 가상검증]은 함께 바뀐다.
   가상검증(최적화 없이 정한 재료카드로 해석만): "4. 해석 계획 › 가상검증"에서 설계안(PKG + 재료 키별 카드 덮어쓰기)과 케이스를 고르고 [가상검증 실행] → "5. 실행·진행 상황 › 가상검증"(설계안 × 케이스 격자) → "6. 결과·리포트 › 가상검증"(지표 표·겹친 곡선). 설정은 바꾸면 자동 저장된다.
6. 사내 패키지 상세 `.k`(고체 요소)는 2번 탭 > PKG 치수·층에서 "패키지 종류: 가져온 모델"로 가져와 파트별 재료를 최적화 재료에 연결하거나 원본 카드로 유지한다(CHIT 시험 전용, PCB 위 장착면 TIED). 4. 해석 계획 › 가상검증에서 설계안마다 다른 패키지를 고를 수 있다.
7. Gemini CLI 연결(선택): `connect_gemini.bat`을 더블클릭하면 설치 폴더에 Gemini CLI를 연결하고 같은 창에서 Gemini CLI가 열린다. 프로젝트나 폴더는 고르지 않는다 — 에이전트는 프로그램 전체를 다루므로 Gemini에게 "최근 프로젝트 열어 줘", "<이름> 프로젝트 열어 줘"처럼 말하면 GUI 최근 프로젝트 목록에서 찾아 연다(`project_recent`·`project_open`, 최근 목록 순서는 바꾸지 않음). 처음 연결하거나 모드를 바꾸면 무엇을 더했는지 짧게 알리고 서버를 한 번 점검한다(예전 프로젝트별 연결이 남아 있으면 그 연결이 더한 것만 정리). 해제는 `disconnect_gemini.bat`. Gemini CLI 자체는 따로 설치한다(`npm install -g @google/gemini-cli`).
8. Codex CLI·Claude Code 연결(선택): Gemini와 같은 방식으로 `connect_codex.bat`(OpenAI Codex CLI — ChatGPT 계정·키로 쓰는 `codex`)이나 `connect_claude.bat`(Claude Code — `claude`)을 더블클릭하면 설치 폴더에 연결하고 같은 창에서 연다. 쓰는 파일은 설치 폴더의 `.codex/config.toml`(Codex), `.mcp.json`과 `.claude/settings.local.json`(Claude Code)뿐이고 사용자 전역 설정은 바꾸지 않는다. 기본으로 그 폴더에서 클라이언트 내장 셸·파일 쓰기 도구를 끈다(Codex는 읽기 전용 샌드박스, Claude Code는 `Bash`·`PowerShell`·`Edit`·`Write`·`NotebookEdit` 거부; 켜려면 `--allow-shell`). 처음 실행하면 폴더 신뢰를 묻는다: Codex는 **Trust and continue**(Open restricted를 고르면 matfit 도구가 없다), Claude Code는 폴더 신뢰와 matfit 서버 사용을 모두 허용한다. 해제는 `disconnect_codex.bat`·`disconnect_claude.bat`. Codex는 matfit 서버에 정해진 환경 변수만 넘기므로(솔버 라이선스·MPI의 공개 이름은 넣어 둠) 다른 변수가 필요하면 `.codex/config.toml`의 `env_vars`에 이름을 더한다(다시 연결해도 그대로 둔다). 그 파일에 그 밖에 더해도 되는 것은 다른 MCP 서버 표와 matfit 도구별 승인 설정뿐이다(다른 설정이 있으면 연결이 파일을 바꾸지 않고 멈추며 넣을 줄을 보인다). 클라이언트 자체는 따로 설치한다(Codex `npm install -g @openai/codex`, Claude Code `irm https://claude.ai/install.ps1 | iex` 또는 `winget install Anthropic.ClaudeCode`).

인터넷이 안 되는 PC는 휠 파일을 `wheels` 폴더에 넣어 두면 그 폴더에서만 설치한다. 사내 미러·프록시는 실행 전에 `set PIP_INDEX_URL=...` 또는 `set HTTPS_PROXY=...`.

## 설치 파일(Python 없이 설치)

[Releases](https://github.com/wgcha/pkg_matfit/releases/latest)에서 `AP_PKG_MatFit_Setup_<버전>.exe`를 받아 실행하면 내 계정에만 설치된다(관리자 권한·Python 필요 없음). 시작 메뉴의 **AP_PKG_MatFit**으로 켜고, AI 도구는 시작 메뉴의 "Gemini CLI 연결"·"Codex CLI 연결"·"Claude Code 연결"로 연다. LS-DYNA와 Gemini CLI·Codex CLI·Claude Code 자체는 들어 있지 않다.

- 업데이트와 되돌리기는 원하는 버전의 설치 파일을 그대로 실행한다(먼저 제거하지 않아도 된다). 프로그램 창이 열려 있거나 계산이 도는 동안은 설치하지 않는다.
- LS-DYNA 경로가 다르면 설치 폴더(`%LOCALAPPDATA%\Programs\AP_PKG_MatFit`)의 `dyna\run_lsdyna_mpp.bat`을 고치거나 1번 탭 "솔버 실행 프로필"에서 등록한다. 고친 배치는 업데이트해도 그대로다(새 원본은 `run_lsdyna_mpp.default.bat`).
- 코드 서명이 없어 Windows나 사내 보안 프로그램이 경고할 수 있다.
- 설치 파일은 GitHub Actions `windows-installer`가 만들고 설치·업데이트·되돌리기·제거를 시험한다. 배포 순서: `__version__`·`packaging/matfit.iss`·`packaging/release_notes.md`를 새 버전으로 고친 PR을 올림 → 시험이 통과하면 병합 → main에서 설치 파일을 다시 만들어 시험하고, 통과하면 Release로 바로 공개된다(약 15분). **버전을 올린 PR의 병합이 곧 공개다.** 규칙: [docs/contracts/deploy-installer.md](docs/contracts/deploy-installer.md).

## 업데이트와 되돌리기

- 업데이트: 설치 파일로 깔았으면 새 설치 파일을, `install.bat`으로 깔았으면 프로그램을 닫고 새 코드를 받은 뒤 `install.bat`을 다시 실행한다. 설정·라이브러리는 `%APPDATA%\ap_pkg_matfit`에, 결과는 프로젝트 폴더에 있어 그대로 남는다. 지금 버전은 창 제목에 나온다.
- 자동 백업: 새 버전을 처음 켤 때 사용자 설정을, 새 버전이 프로젝트를 처음 저장하기 직전에 그 프로젝트의 설정 파일을 각각 `backups` 폴더에 복사한다(실행 결과와 게이트웨이 토큰은 복사하지 않는다).
- 되돌리기: 이전 버전을 다시 설치한다. 새 버전에서 저장한 프로젝트를 열 때 사라질 값이 있으면 먼저 묻는다. 예전 값이 필요하면 `backups`에서 업데이트 직전 폴더의 파일을 프로젝트 폴더에 복사한다. 자세한 규칙: [docs/contracts/deploy-version-guard.md](docs/contracts/deploy-version-guard.md).

## 개발 환경 (Windows)

```powershell
pymanager exec -V:3.11 -m venv .venv   # Python 3.11 x64 고정
.\.venv\Scripts\python.exe -m pip install -e ".[dev,ui]"
.\.venv\Scripts\python.exe -m pytest
```

`install.bat /dev`도 pytest까지 함께 설치한다(`install.bat /dev /nopause`처럼 옵션을 같이 쓸 수 있다).

## 사용법

설치: `pip install -e ".[ui]"`(GUI 포함) 또는 `pip install -e .`(CLI만). 명령 `matfit`, `matfit-gui`, `python -m ap_pkg_matfit`이 같다.

```powershell
matfit --project D:\proj project init --id demo --name "Demo"
matfit --project D:\proj data import --case bend_a_front --mapping mapping.json r01.csv r02.csv
matfit --project D:\proj recipe validate recipes\standard_2stage.yaml
matfit --project D:\proj --json run submit recipes\standard_2stage.yaml --start-worker   # {"run_id": ...}
matfit --project D:\proj run status RUN_ID          # 종료 코드: 0 성공, 6 게이트 차단, 7 실패·취소, 8 진행 중
matfit --project D:\proj run events RUN_ID --after 0
matfit --project D:\proj approve RUN_ID --verdict approved --reviewer eng.kim --reason "검토 완료"
matfit --project D:\proj publish RUN_ID             # 승인 후 publish\material.k
matfit cohesive deck --out D:\coh --thickness 0.2 --family polymer.psa --set coh_g2c=2.0   # 점착 요소 1개 확인 덱(--rate 100 = 속도 항도)
matfit cohesive compare D:\coh                      # LS-DYNA로 돌린 뒤 기댓값과 비교(통과 0, 실패·결과 없음 1)
matfit bend plastic input.json --table table.csv     # 단일 재료 3점 굽힘 하중-처짐 → 경화식·소성 표(솔버 없음, 검증 전)
```

- **GUI**: `matfit-gui --project D:\proj`(또는 `matfit gui`, 패키징 exe는 인자 없이 실행). 제출하면 프로젝트 worker 프로세스를 자동으로 띄운다. `--no-worker`면 띄우지 않는다.
- **도움말**: 화면 오른쪽 위 [도움말](F1 = 지금 탭의 기능 설명). 버튼·칸·표 머리글에 마우스를 대면 설명과 예시가 나온다. 문구는 `resources/help/*.yaml`([규칙](docs/contracts/stage24-help.md)).
- **worker**: 실행은 UI·CLI와 분리된 worker 프로세스가 처리하며 UI를 닫아도 계속된다(프로젝트당 하나, `.runtime\worker.sqlite3`·`.runtime\worker.log`). 다시 열면 같은 실행의 이어진 이벤트를 받는다. 직접 실행: `matfit --project D:\proj worker`(`--once`, `--poll-interval S`, `--max-idle S`).
- 오류는 stderr에 `<ErrorCode>: <message>`, 종료 코드 3 입력 오류·4 없음·5 상태 충돌·1 내부 오류. 자세한 표: [docs/contracts/stage6-ui-cli.md](docs/contracts/stage6-ui-cli.md).
