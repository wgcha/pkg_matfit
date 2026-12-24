# pkg_matfit 작업 지침 (Claude·개발자 공용)

공개 저장소다. 코드·커밋·PR·이슈·CI 로그·산출물에 사내 경로·주소·계정, 실제 치수·재료값을 넣지 않는다.

## 시험은 GitHub에서 돌린다 (토큰·시간 절약)

전체 시험(약 5,400개, 화면 시험 포함 4코어에서 20분 넘게)은 PR을 올리면 GitHub Actions `tests`가 돌린다. 로컬(컨테이너)에서 전체 시험을 반복하거나 긴 로그를 읽지 않는다.

1. 로컬에서는 바꾼 코드와 직접 관련된 시험 파일만 돌린다.
   ```bash
   python -m pytest tests/unit/test_user_settings.py -q
   python -m pytest tests/unit/test_mock_chit.py::test_tests_tuple_has_chit -q
   ```
2. 커밋 전에 설치 PC 기준(Python 3.11) 문법 검사를 한다. 몇 초 걸린다. 3.12 전용 문법(f-string 안 같은 따옴표 중첩, f-string 식 안 역슬래시)은 3.11 PC에서 앱이 켜지지 않게 만든다.
   ```bash
   python3.11 tools/ci/check_syntax.py
   ```
3. 푸시하고 PR을 올리면 전체 시험이 돈다. 결과는 실패 항목만 본다.
   ```bash
   python tools/ci_report.py <PR 번호>        # 검사별 결과 + 실패한 시험 id·한 줄 이유
   python tools/ci_report.py <PR 번호> --log  # 실패 목록이 비었을 때만: 실패 작업 로그 끝 60줄
   ```
   종료 코드 0 = 전부 통과, 1 = 실패 있음, 2 = 아직 도는 중. 실패하면 그 시험만 로컬에서 다시 돌려 고치고 다시 푸시한다.
4. PR을 지켜볼 때는 반복 조회(sleep·폴링) 대신 PR 알림을 받고, 알림이 오면 `ci_report.py`를 한 번 실행한다.

## GitHub 검증을 쓸 수 없는 PC(사내 등)

앱 실행·설치(install.bat)·업데이트는 GitHub 검증과 관계없다. 사내에서는 main에 들어간(검증을 통과한) 코드를 `git pull`로 받으면 된다.
그 PC에서 코드를 직접 고칠 때는 같은 검사를 인터넷·gh 없이 로컬로 돌린다. 실패한 시험 id와 한 줄 이유만 찍고, 전체 로그는 `.pytest_tmp/local_check/`에 남는다.
```bat
.venv\Scripts\python tools\ci\local_check.py --quick        :: 문법 + unit (몇 분)
.venv\Scripts\python tools\ci\local_check.py                :: 문법 + unit·integration·ui 전체
.venv\Scripts\python tools\ci\local_check.py tests\unit\test_user_settings.py   :: 고른 파일만
```
pytest가 없으면 `.venv\Scripts\python -m pip install -e ".[dev]" pytest-xdist`(사내 pip 미러). 종료 코드 0 = 통과, 1 = 실패, 2 = 준비 안 됨.

## CI 구성 (`.github/workflows/`)

| 작업 | 언제 | 내용 |
| --- | --- | --- |
| `Python 3.11 문법` | 모든 PR·main | `tools/ci/check_syntax.py` (실패하면 시험은 돌지 않는다) |
| `pytest unit / integration / ui-1 / ui-2 (Linux 3.11)` | 모든 PR·main | 폴더별 전체 시험(화면 시험은 파일을 번갈아 두 묶음), `pytest-xdist` 병렬, 시험 하나당 15분 제한 |
| `pytest unit / integration (Windows 3.11.9)` | 모든 PR·main | 설치 PC와 같은 Python 판. Windows 전용 시험(taskkill·콘솔 창·하드링크)이 여기서 돈다 |
| `tests 통과` | 모든 PR·main | 위 작업이 모두 통과했을 때만 성공. main 보호 규칙 필수 검사는 이것 하나만 건다 |
| `windows-installer` | 설치·실행 관련 경로를 바꾼 PR, 수동 | 설치 파일 빌드·설치·업데이트·되돌리기·제거. 일부 PR에서만 돌므로 필수 검사로 걸지 않는다 |

## 로컬 환경 메모

- Linux에서 화면 시험(`tests/ui`, PySide6 offscreen)은 글꼴에 따라 머리글 폭·글자 그림 시험 결과가 달라진다. CI는 개발 컨테이너와 같게 맞춘다: `apt-get install -y libegl1 libxkbcommon0 libfontconfig1 libdbus-1-3 fonts-inter fonts-wqy-zenhei` + `tools/ci/fonts/*.conf`를 `/etc/fonts/conf.d/`에(기본 Inter, 회색조·힌팅 없음).
- 시험 의존성: `pip install -e ".[ui,agent,dev]"` (병렬은 `pytest-xdist`를 따로 설치해 `-n auto`).
- 시험을 끄거나 건너뛰어 통과시키지 않는다. 플랫폼 전용 동작을 확인하는 시험만 `skipif(sys.platform ...)`를 쓰고, 그 플랫폼 CI에서 돌게 한다.
- 버튼·칸·표를 넣거나 이름을 바꾸는 PR은 `src/ap_pkg_matfit/resources/help/features.yaml` 설명과, 사용자가 알아챌 변화면 같은 폴더 `changelog.yaml` 한 줄도 함께 고친다(빠지면 `tests/ui/test_help.py` 실패, 계약 `docs/contracts/stage24-help.md`).
