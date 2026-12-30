# 단계 31 — MatNexus(사내 물성 DB)에서 재료카드 가져오기

목적: 1. 환경 › 재료카드 라이브러리에서 MatNexus의 LS-DYNA 해석 카드를 찾아 바로 등록한다(2026-12-30 사용자 요청). 지금까지는 MatNexus 웹에서 .k를 내려받아 [.k 가져오기…]로 넣었다. MatNexus가 HyperMesh·Ansys·Abaqus 플러그인에 내주는 API를 그대로 쓰므로 MatNexus 쪽에서 바꿀 것은 없다.

원칙: **등록되는 내용은 MatNexus가 내보낸 카드와 같다.** 값을 바꾸거나 단위를 환산하지 않는다. 그대로 담을 수 없으면 등록하지 않고 까닭을 보인다.

`matnexus.py`(단계 5, `App.matnexus`)는 프로젝트 폴더에 내려받아 둔 카드를 읽는 다른 기능이고 그대로 둔다.

## 1. 서버 호출 (`infrastructure/material_sources/matnexus_http.py`, `application/matnexus_import.py`)

| 하는 일 | 호출(`<서버>/api` 아래) | 쓰는 칸 |
| --- | --- | --- |
| 연결 확인 | `GET /materials?limit=1` | `items` |
| 찾기 | `GET /materials?limit=50[&q=]`, 글이 있으면 `&use=`(적용 제품·부품)도 | `items[].id`, `total` |
| 목적 이름 | `GET /fitting/purposes` | `key`, `label`, `basic_note` |
| 나오는 카드 | `POST /fitting/purpose-readiness {"material_ids"}` | 재료마다 목적 → 솔버 `dyna` → 형식(`ready`, `extension` = `k`, `level`, `card_*`, `missing`) |
| 받기 | `GET /fitting/cards/<id>/export?format=<key>&units=mm_n_tonne` | 본문, `Content-Disposition` 파일 이름 |

- 목적 가운데 `forming`(판재 성형)은 보지 않는다: 이 프로그램의 해석이 아니고, 그 형식(036)은 셸 전용이라 판독기도 거부한다.
- 인증은 `Authorization: Bearer <토큰>`(읽기 전용 토큰으로 된다). 시간 제한은 답이 없을 때 30초·본문 전체 60초, 답은 20 MB까지, TLS 검증은 끄지 않는다. 사내망 서버가 `http://`일 수 있어 둘 다 받는다.
- MatNexus 토큰은 사람과 읽기 전용 여부에만 묶이고 프로그램 구분이 없다(이름은 표시용). 다른 플러그인용으로 발급한 토큰을 그대로 쓸 수 있다.
- 다른 주소로 넘기는 답(3xx)은 따라가지 않는다. urllib은 토큰까지 새 주소로 보내기 때문이다. 바꿀 주소를 오류로 알린다.
- 서버 주소는 `http(s)://호스트[:포트]`만 남긴다(화면 경로를 붙여 넣어도 됨, 아이디·비밀번호가 든 주소는 거부).
- `Content-Length`보다 짧게 끊긴 답은 받지 않는다(urllib은 오류 없이 받은 만큼만 준다).
- 시스템 프록시 설정을 따른다. `http://` 서버를 프록시로 부르면 토큰이 프록시를 지난다(브라우저로 MatNexus를 볼 때와 같다).
- 오류는 할 일을 말한다: 401 = 토큰 다시 발급, 서버가 준 `error.message`는 그대로, 404·JSON이 아닌 답 = 주소·MatNexus 버전 확인.

**접속 정보**: `%APPDATA%\ap_pkg_matfit\matnexus.json`(서버 주소·토큰). 게이트웨이 토큰과 같은 규칙이다 — 설정 폴더를 공유 위치로 바꿔도 이 PC의 사용자 폴더에 두고, 업데이트 백업에서 빼고, 프로젝트·라이브러리·오류 글·repr에 넣지 않는다. 서버가 받아 준 것만 저장하고, 확인을 기다리는 사이 [취소]하면 저장하지 않는다(`check`와 `save`를 나눈 까닭). 토큰 칸을 비우면 저장된 토큰을 쓰되 같은 서버일 때만이다.

## 2. 받은 카드 확인 (`MatNexusImport.fetch`)

다음을 모두 지나야 등록할 수 있다.

1. **단위계**: 파일 이름이 `_mm_n_tonne.k`로 끝난다. 형식이 단위계를 정해 두면 요청과 다른 계로 나올 수 있고, 서버는 실제 단위계를 파일 이름에 적는다. 이름이 없으면 덱 머리의 `Consistent units: tonne, mm, s, MPa`를 본다. 덱 머리가 다른 단위계를 적었으면 파일 이름과 관계없이 거부한다.
2. **끝까지 받음**: `*END` 줄이 있다(MatNexus의 덱은 모두 `*END`로 끝난다).
3. **판정**: `.k 가져오기`와 같은 판독기(`MaterialCardLibrary.preview_data`)로 재료가 하나이고 거부되지 않는다.
4. **빠짐없음**: 받은 파일의 키워드 블록(주석 빼고, `*KEYWORD`·`*END` 제외)이 라이브러리에 저장될 글과 모두 같다. 하나라도 남으면 그 키워드를 적고 거부한다.

경고(등록은 됨): 초안 카드, 간이 카드(MatNexus `basic_note`), MatNexus가 단위를 바꾸지 못한 값(`SI 로 남긴 값`).

## 3. 라이브러리 (`material_card_library.py`, 단계 18에 더함)

- `card.json`의 `origin`(선택, `CardOrigin`): `system`("matnexus")·카드 번호·카드 uid·확정 상태·형식·재료 번호·이름·받은 파일의 머리 주석. 없으면 쓰지 않는다(예전 card.json 바이트 그대로). ID·sha 밖이다. 서버 주소는 넣지 않는다.
- 같은 내용을 다시 받으면 이름·메모는 그대로 두고 `origin`만 새로 쓴다(초안 → 확정). `.k` 파일로 다시 가져오면 있던 `origin`을 둔다.
- 이미 있는 항목의 파일이 손상됐으면(`card_files` 실패) 등록 단추를 켜 두고 다시 쓰게 한다. `card.k` 내용이 바뀐 폴더는 단계 18 규칙대로 덮어쓰지 않고 까닭을 보인다.
- 머리 주석을 따로 담는 까닭: `card.k`에는 `*MAT` 앞의 주석이 남지 않는데, 값의 근거와 시험한 속도 범위가 거기 있다.
- MatNexus의 기본 MID는 카드 id에서 나와 바뀌지 않으므로, 같은 카드를 다시 받으면 같은 `card_id`가 된다.

판독기(`card_reader.py`, `raw_cards.py`):
- `*MAT_THERMAL_*`·`*MAT_T01` 등 열해석 재료는 거부한다(전에는 원본 카드로 받았음). 전에 등록한 것은 적용할 때 까닭을 알린다.
- `*MAT_LOW_DENSITY_FOAM`(057)의 곡선 칸(카드 1의 LCID)을 안다 → 원본 카드. 그 칸이 가리키는 곡선이 파일에 없으면 거부한다(전에는 받았고, 덱에 없는 곡선 번호가 그대로 나갔다).

MatNexus 형식별 판정(실제 렌더러 출력에 합성 값을 넣어 확인, 2026-12-30): 선형(001) = 값 카드, 탄소성(024 표)·속도 의존(024 로그 보간 표)·점탄성(076)·초탄성(027/077)·저밀도 폼(057) = 원본 카드, 열물성·판재 이방성(036, 셸 전용) = 거부.

## 4. 화면 (`ui/pages/matnexus_dialog.py`)

- `MaterialCardsPanel`의 [.k 가져오기…] 옆에 [MatNexus에서 가져오기…]. 라이브러리 관리는 1번 탭 한 곳이라는 결정(2026-12-15 B안)에 따라 2·4번 탭의 카드 고르기 창에는 넣지 않는다.
- `MatNexusDialog`: 검색 칸·[찾기]·[연결 설정…], 결과 표(재료 번호·재료·카드 형식·사용 목적·카드 번호·상태), 고른 카드의 판정·경고·본문, 라이브러리 이름, [라이브러리에 등록]·[닫기]. 등록해도 창이 닫히지 않아 이어서 고른다. 카드가 없는 재료는 흐리게, 모자란 물성을 적는다.
- `MatNexusAccountDialog`: 서버 주소·토큰·[저장하고 연결]. 접속 정보가 없을 때 [찾기]를 누르면 저절로 열린다. 저장된 토큰은 화면에 보이지 않는다.
- 호출은 배경에서 하고, 작업은 창보다 오래 사는 `MaterialCardsPanel`이 가진다. 늦게 온 답과 닫은 창의 답은 버린다.
- 목록 '출처' = `MatNexus C-000038`(초안이면 `(초안)`). 상세에 재료·형식과 머리 주석(되풀이되는 줄은 뺌).

## 5. 시험

- `tests/integration/test_matnexus_import.py`, `tests/ui/test_matnexus_ui.py`: 흉내 서버(`tests/fixtures/matnexus_server.py`, 127.0.0.1, 지어낸 값)로 연결·찾기·받기·등록·거부·오류·늦은 답.
- `tests/integration/test_material_card_library.py`: 열해석 재료 거부, 폼 곡선, `origin` 없는 card.json 바이트.
- 실제 MatNexus 코드(v1.359.0)를 띄워 읽기 전용 토큰으로 연결·찾기·받기·등록을 한 번 확인했다(2026-12-30, 지어낸 재료 3개). 사내 서버의 실제 자료로는 사내에서 확인해야 한다.

## 6. 하지 않은 것

- 카드 개정 확인(`POST /fitting/card-updates`): 등록한 카드의 MatNexus 최신판을 알려 주는 기능. 필요한 값(카드 번호·형식)은 `origin`에 있다.
- CLI·에이전트 도구, 여러 카드 한꺼번에 등록.
