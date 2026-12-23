# 버전이 바뀔 때의 파일 안전장치

상태: 확정(2026-12-23, 사용자 결정: 설치 파일(exe) 배포 + 업데이트 안전장치).
목적: 업데이트하거나 이전 버전으로 되돌려도 설정과 프로젝트 값을 조용히 잃지 않는다.
위치: `src/ap_pkg_matfit/infrastructure/files/version_guard.py`, 연결은 `bootstrap.build_app`·`ui/__main__`.

## 1. 버전 번호

- `ap_pkg_matfit.__version__` 한 곳(`pyproject.toml`은 여기서 읽는다). 숫자와 점만 쓴다(`0.2.0`).
- **배포할 때마다 올린다.** 같은 번호로 낸 두 배포판은 아래 장치가 구분하지 못한다.
- 창 제목, 실행 기록(`app_build`), 설치 파일 이름에 나온다.

## 2. 프로젝트

`config/app_version.json` = `{"last": 마지막으로 저장한 버전, "newest": 저장한 적 있는 가장 높은 버전}`.

| 때 | 하는 일 |
| --- | --- |
| 열기만 할 때 | 아무것도 쓰지 않는다 |
| `last`가 지금 버전과 다르고 설정 파일을 처음 쓰기 직전 | 설정 파일을 `backups/v<last>_before_v<지금>_<UTC>/`에 복사하고 `last`·`newest`를 고친다. `last`가 없으면(0.2.0 전 프로그램) 이름은 `older_before_…` |
| `newest`가 지금 버전보다 높고 `project.json`에 모르는 칸이 있을 때 | GUI는 열기 전에 묻는다(기본 [열지 않기]). [백업하고 열기]를 고른 창만 저장할 수 있다. CLI·MCP의 `project.json` 저장은 `INVALID_STATE`(`reason=newer_project`) |

- 백업 대상은 2 MiB 이하 json·yaml이다. 맨 위 폴더 `runs`·`.runtime`·`publish`·`agent`·`backups`는 뺀다(실행 결과와 기록).
- 모르는 칸 = `_codec.unknown_keys(ProjectManifest, …)`: `decode`가 버리는 키와 같은 규칙이다.
- `project.json`을 백업하지 못하면 저장하지 않는다(`INVALID_STATE`, `reason=backup_failed`).
- 이미 배포 전 버전(0.1.0)에는 이 장치가 없다. 0.2.0 프로젝트를 0.1.0으로 열면 막지 못한다.

## 3. 사용자 설정 폴더(`%APPDATA%\ap_pkg_matfit`)

GUI를 다른 버전으로 처음 켤 때 json·yaml을 그 폴더의 `backups/`에 복사하고 `app_version.json`에 버전을 적는다.
게이트웨이 토큰(`gateway_tokens.json`)·승인 키·`agent/`·시험기 형상(.k)은 복사하지 않는다. 실패해도 프로그램은 켜진다.

## 4. 되돌리는 방법

1. 이전 버전을 다시 설치한다. 2. 프로젝트가 열리지 않거나 값이 이상하면 `backups/`에서 업데이트 직전 폴더의 파일을 프로젝트 폴더에 복사한다.
백업은 자동으로 지우지 않는다.
