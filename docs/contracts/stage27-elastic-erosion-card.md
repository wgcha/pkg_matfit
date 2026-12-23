# 단계 27 — 탄성 + 침식 재료카드를 값 카드로(다음 최적화 초기값)

2026-12-23 사용자 요청("제안대로 초기값 반영기술도 개발해"). 탄성 + 침식으로 맞춘 재료의 카드(`*MAT_ELASTIC(_TITLE)`/`*MAT_001` + 값 있는 `*MAT_ADD_EROSION`)를 **값 카드**로 판정한다. 그러면 6 › 최적화 [재료카드 라이브러리에 등록]이나 1. 환경 가져오기로 넣은 그 카드를 2. 모델 › PKG에 적용할 때 재료 행 값(침식 값 포함)과 층 재료 모델이 채워지고, 다음 최적화가 그 값에서 출발한다.

범위: PR 하나. 판독기의 한 규칙, 카드 mode 상수, 라이브러리의 예전 항목 다시 판정, 표시 글 두 곳, 도움말·업데이트 이력, 시험. 인코더·재료 모델·층 모드·컴파일러·PKG 적용 코드는 바꾸지 않는다(§3.7). 저장소는 공개다 — 시험과 예시는 합성 값만 쓴다(사내 재료 값·치수·경로 금지).

## 0. 코드 사실 (main 514bef9)

| 사실 | 위치 |
| --- | --- |
| 판독기가 001 + 값 있는 침식을 값 카드에서 뺀다: `if not is024 and has_erosion: raise _NotValue("탄성(*MAT_ELASTIC) 카드의 침식 값은 값 카드로 바꾸지 않음")` | `infrastructure/solvers/lsdyna/card_reader.py:467-468` |
| 값 카드 mode: `"elastic" if not is024 else ("plastic_erosion" if has_erosion else "plastic")` | `card_reader.py:497` |
| 매핑 칸(`_MAPPED_001` = mid·ro·e·pr, `_MAPPED_EROSION` = mid·mxpres·mneps·sigp1·mxeps), NUMFIP·NCS는 0/빈 칸/1이면 기본값, 나머지 칸이 0이 아니면 raw("읽기 도구가 버리는 칸 값 있음: …") | `card_reader.py:50-54`, `:435-454` |
| 왕복 검사: 판독 값 → `Mat024ErosionEncoder`(MID 1, 제목 "") → 다시 판독 = 같은 값(상대 1e-9), 어긋나면 raw | `card_reader.py:473-496` |
| 값 카드 mode 목록 `VALUE_MODES = ("elastic", "plastic", "plastic_erosion")`(card.json 형식 검사가 쓴다) | `domain/material_cards.py:19`, `application/material_card_library.py:86-97` |
| `effective_material_modes`: 값 카드 연결은 층 모드를 카드 mode로 덮고, 결과에서 `"auto"`를 뺀다(= 그 재료는 자동) | `domain/material_cards.py:105-117` |
| 재료 모델 모드 `"auto"`: `sigma_y`·경화식이 없으면 `ro·pr·e`만, 침식 값(>0)은 유지 → 인코더가 `*MAT_ELASTIC_TITLE` + `*MAT_ADD_EROSION`을 쓴다. `"elastic"`은 침식을 버리고, `"plastic_erosion"`은 `sigma_y`가 필수 | `plugins/materials/plastic_erosion.py:94`, `:177-206`; `lsdyna/material_cards.py:194-204` |
| 데모 프로젝트 emc = 층 모드 auto(기본값) + `emc.tens_strain` → 최적화 덱·발행 카드가 MAT_001 + ADD_EROSION | `application/project_templates.py:31-35`; `infrastructure/reporting/mat_export.py:47-48` |
| 판독 매핑: `ro→rho`, `pr→nu`, `e→static_e`(동적 E 구분 없음), `sigp1→tens_stress`, `mxeps→tens_strain`, `mxpres→comp_pressure`, `mneps→comp_strain`(부호 반대), 0인 침식 칸은 키 없음 | `lsdyna/material_cards.py:323-325`, `:376-385` |
| 라이브러리 값 카드는 재료 모델 `resolve(values, (("m", mode),))`도 통과해야 한다(못 하면 raw "재료 모델 범위·PKG별 시험 모델 밖") | `material_card_library.py:217-228` |
| `card.json` 판정 필드는 `card.k`의 캐시: `card_files`가 다시 판독해 다르면 INVALID_STATE "재료카드 라이브러리 card.json 손상"(적용·가상검증 원천·제출 복사가 이 길을 탄다) | `material_card_library.py:438-453`, `:527-583`; `application/project_service.py:1023`; `application/verify_plan.py:164-178`; `application/verify_service.py:346` |
| 같은 내용 다시 가져오기·등록(`_store`)은 판정 필드가 다르면 고쳐 쓰고 이름·메모를 유지한다 | `material_card_library.py:373-391` |
| `card.json` 쓰기 바이트 = `canonical_json(obj) + b"\n"` | `infrastructure/files/project_files.py:95-96`, `domain/hashing.py:45` |
| PKG 적용(`apply_material_card`)은 `<재료>.*`를 지우고 값 카드 values를 넣고, 연결 mode = 카드 mode. 화면 [적용]은 층 재료 모델을 카드 mode로 바꾼다 | `project_service.py:991-1006`; `ui/pages/model_page.py:934-948` |
| 피팅 키: 원본 카드 재료는 "원본 카드 고정(<이름>)", 탄성 모드는 "탄성 모드 재료는 탐색 불가", auto는 제한 없음(침식 키도 동적 단계에서 탐색) | `project_service.py:1078-1128`, `:69-80` |
| 컴파일러는 연결의 kind(매니페스트)와 프로젝트 사본으로 원본 카드를 계획에 싣는다(라이브러리를 읽지 않음) | `application/recipe_compiler.py:285`, `:296-308` |
| 등록 성공 글은 원본 카드 이름 뒤에 " (원본 카드)" | `ui/pages/report_page.py:518` |
| 1. 환경 종류 글 `value_kind`(탄성·이선형·경화식), 키워드 글 `list_keyword`(plastic_erosion만 "+ ADD_EROSION") | `ui/pages/material_cards_page.py:71-88` |
| 도움말 "탄성 재료에 파단 값을 넣은 것은 지금은 원본 카드로 들어갑니다." | `resources/help/features.yaml:1458` |
| 계약 문구: 단계 18 §8 "001 + 값 있는 ADD_EROSION은 raw", 단계 19b §15 "데모의 emc는 원본 카드" | `stage18-material-cards.md:28`·`:75`, `stage19b-verify-ui.md:574` |
| 단계 26 cohesive: `*MAT_240`은 값 카드 판독 대상이 아니다(원본 카드 유지), 모드 이름 `"cohesive"` | `card_reader.py:39-40`·`:404`, `domain/cohesive.py:20` |

## 1. 값 카드가 되는 모양과 mode

### 1.1 판정 (단계 18 §2 규칙 2에 한 줄을 더한다 — 위에서부터 첫 일치, rejected 규칙은 그대로)

| 모양 | 판정 |
| --- | --- |
| MAT 블록 `*MAT_ELASTIC`·`*MAT_ELASTIC_TITLE`·`*MAT_001`·`*MAT_001_TITLE`(base ∈ `_VALUE_001`), 카드 1의 DA·DB·K = 0/빈 칸, 블록 안 `$# matfit-hr` 줄 없음 | 아래 조건으로 |
| 같은 MID의 `*MAT_ADD_EROSION` 1개: 카드 1 EXCL·EFFEPS·VOLEPS = 0/빈 칸, NUMFIP·NCS ∈ {0, 빈 칸, 1}; 카드 2 MNPRES·SIGVM·EPSSH·SIGTH·IMPULSE·FAILTM = 0/빈 칸; 카드 3 이후 빈 칸 | 아래 조건으로 |
| 침식 기준 MXPRES·MNEPS·SIGP1·MXEPS 중 하나라도 0이 아님 + 왕복 검사 통과 + 재료 모델 검사 통과 | **value, mode `"auto"`** (새로 바뀜) |
| 침식 기준이 모두 0(또는 ADD_EROSION 없음) | value, mode `"elastic"`(지금 그대로) |
| 위 칸 중 하나라도 0이 아님(DA, EFFEPS, SIGVM, NUMFIP 2 등) | raw, 이유 "읽기 도구가 버리는 칸 값 있음: <칸>"(지금 그대로) |
| 왕복 검사 불일치(쉼표 형식에서 유효숫자 7자리를 넘는 값 등) | raw, "왕복 검사 불일치: <파라미터>"(지금 그대로) |
| 재료 모델 범위 밖(예: MNEPS > 0 → comp_strain < 0, MXEPS > 1, E < 1e2) | 판독기는 value, 라이브러리 `_model_check`가 raw로 내린다("재료 모델 범위·PKG별 시험 모델 밖: …", 지금 그대로) |
| ADD_EROSION 3번째 카드 사용, 같은 MID의 ADD_EROSION 2개, 다른 `*MAT_ADD_*` | rejected(지금 그대로) |

`*MAT_024` 계열·`*MAT_240`·그 밖 키워드의 판정은 바뀌지 않는다.

### 1.2 mode = 기존 모드 `"auto"`를 그대로 쓴다

- 최적화기가 이 덱을 쓰는 모드가 이미 `"auto"`다(§0: `sigma_y` 없는 auto 재료 + 침식 값 → `*MAT_ELASTIC_TITLE` + `*MAT_ADD_EROSION`, 데모 emc가 바로 이것). `"elastic"`은 침식을 버리고 `"plastic_erosion"`은 `sigma_y`가 필요해 쓸 수 없다.
- 그래서 새 재료 모드를 만들지 않는다: `geometry.LAYER_MATERIAL_MODES`·재료 모델 `_MODES`·`resolve`·컴파일러·층 모드 콤보·지식(K1~K5) 표는 그대로다. 새로 만들면 층 모드·화면·지식 표를 모두 고쳐야 하고, 예전 버전이 새 PKG를 열 수 없다.
- domain에 이름을 붙인다: `domain/material_cards.py`에 `ELASTIC_EROSION_MODE = "auto"`(주석: "탄성 + 침식 값 카드의 mode — 최적화기가 같은 덱을 쓰는 층 모드 auto")를 두고 `VALUE_MODES = ("elastic", "plastic", "plastic_erosion", ELASTIC_EROSION_MODE)`로 늘린다. 판독기는 이 상수를 쓴다. `MaterialCardLink`·`CardEntry.from_json` 독스트링의 mode 목록에 auto를 더한다.
- 값 카드 연결 mode가 `"auto"`면 `effective_material_modes`가 그 재료를 auto로 둔다(층 모드가 elastic이어도 카드가 정한다 — 코드 변경 없음, 지금 동작).

### 1.3 왕복 규칙(정보 손실 없음)

- 판정 안 검사(지금 그대로, 값 비교): 판독 값 → `Mat024ErosionEncoder`(MID 1, 제목 "") → 다시 판독 = 같은 파라미터 집합·값(상대 1e-9). 판독기가 버리는 칸이 모두 0/빈 칸/기본값이므로 카드의 모든 의미 있는 칸이 파라미터에 들어 있다.
- 바이트 동일(시험으로 고정, §5.1-3): 최적화기가 쓴 카드 텍스트 T(`resolve(values, (("emc","auto"),))` → 인코더, 같은 `CardContext`)를 가져와 얻은 값 V로 다시 `resolve(V, auto)` → 인코더 하면 T와 바이트가 같다. 가져온 `card.k` = T에서 첫 머리 줄(`$# matfit lsdyna-mat024-erosion/1 …`)과 다른 재료 블록을 뺀 그 재료의 MAT + ADD_EROSION 블록이다. 인코더의 실수 표기(유효숫자 7자리부터 줄임)는 다시 써도 같은 글자가 나와야 한다(멱등).

## 2. 판독 매핑과 쓰기

### 2.1 칸 → 파라미터 (기존 `decoded_to_parameters` 그대로)

| 카드 칸 | 파라미터 | 단위 | 규칙 |
| --- | --- | --- | --- |
| MAT RO | `rho` | t/mm^3 | 그대로 |
| MAT E | `static_e` | MPa | 그대로(`dynamic_e`는 카드에 없다 — 단계 18 규칙, §6 Q1) |
| MAT PR | `nu` | - | 그대로 |
| ADD_EROSION MXPRES | `comp_pressure` | MPa | 0이면 키 없음 |
| ADD_EROSION MNEPS | `comp_strain` | - | `comp_strain = −MNEPS`, 0이면 키 없음 |
| ADD_EROSION SIGP1 | `tens_stress` | MPa | 0이면 키 없음 |
| ADD_EROSION MXEPS | `tens_strain` | - | 0이면 키 없음 |

`values`는 재료 키 접두사 없는 이름(`card.json` 규칙). `hint`는 지금처럼 (ro, e, pr).

### 2.2 바꾸는 코드

- `card_reader.py`: 467-468줄의 `_NotValue`를 지우고 mode를 `ELASTIC_EROSION_MODE if (not is024 and has_erosion)`로 정한다(나머지 분기 그대로). 판정 순서·이유 문구·`text`·`bundle`·`hint`는 그대로다.
- 인코더(`lsdyna/material_cards.py`)·재료 모델은 바꾸지 않는다. 덱은 지금처럼 연결된 값 카드의 values를 기준값에 넣고 `resolve` → 인코더로 쓴다(값 카드는 `card.k`를 덱에 넣지 않는다).

## 3. 효과

### 3.1 1. 환경 가져오기
- 미리보기·확정 판정 칩이 "값 카드 · 탄성+파단"이다. `ImportCandidate.mode = "auto"`, `values`에 침식 키가 있다. 이미 있는 card_id면 지금처럼 "이미 있음 = <이름>"(§4.1에 따라 그 항목도 값 카드로 보인다).

### 3.2 6 › 최적화 [재료카드 라이브러리에 등록] (19b §8.1·§15)
- `register_approved`는 코드 변경 없이 가져오기 판정을 따른다: 데모 emc(MAT_001 + MXEPS)는 **값 카드**(mode auto)로 등록되고 성공 글에 " (원본 카드)"가 붙지 않는다(`report_page.py:518` 규칙 그대로, kind가 value). 툴팁 문구는 그대로 둔다(손실 없이 못 바꾸는 재료는 여전히 원본 카드).
- 19b §15 첫 항목 문구를 "… 탄성 + 침식 재료는 단계 27부터 값 카드(mode auto) …"로 고친다.

### 3.3 2. 모델 › PKG 적용
- 백엔드(`apply_material_card`, 코드 변경 없음): `<재료>.*` 전부 지우고 카드 values(`rho·nu·static_e` + 침식 키)를 넣는다. 연결 = `MaterialCardLink(material, card_id, sha, "value", "auto")`. 사본 card.json = §4.1의 바이트.
- 화면(코드 변경 없음): [적용] → 행 값 채움(침식 칸 포함, `applicable("auto", …)` 참), 그 재료 층들의 재료 모델 = "자동"(`set_material_mode(material, "auto")`), 카드 칸 "<이름> · 값". [직접 입력으로]는 첫 [적용] 직전 층 모드로 되돌린다(지금 규칙).

### 3.4 피팅 키·초기값·탐색 범위
- 연결 재료의 유효 모드 = auto. `fit_key_options`: `static_e`(정적 단계), `dynamic_e`·침식 키(동적 단계)가 사유 없이 나오고, 카드에 있던 키는 `has_baseline` 참(초기값 = 카드 값), 범위 = 지금 규칙(카드 값 기준 자동 또는 저장된 사용자 지정). `dynamic_e`는 `initial_from = static_e`(지금 규칙). 원본 카드였을 때의 "원본 카드 고정" 사유는 없어진다.
- 컴파일러: 원본 카드가 아니므로 피팅·Lock 키 거부가 없다. 계획 기준값 = 카드 값.
- 값을 고치면 지금처럼 연결 `edited`(수정됨)가 켜진다. 사용자가 `sigma_y`·경화식 값을 더하면 auto 규칙대로 MAT_024가 된다(수정됨 표시, auto 재료의 지금 동작).

### 3.5 4 › 가상검증 덮어쓰기
- 설계안 덮어쓰기 = `apply_card_values` + `card_link`(mode auto) → 그 설계안의 그 재료는 카드 값의 MAT_001 + ADD_EROSION. 재료 표 행 mode = "auto".
- `card_source`(미리보기 원천)는 같은 sha의 온전한 프로젝트 사본이 있으면 **사본 항목 전체**를 쓴다(지금은 이름만 사본에서). 제출은 온전한 사본을 다시 쓰지 않고 사본으로 컴파일하므로(`copy_project_card`·`copy_source`) 미리보기와 실행이 같아진다. 단계 27 전 원본 사본을 가진 프로젝트(§4.2)에서만 결과가 달라지고, 그 밖에는 사본과 라이브러리의 판정 필드가 같아 지금과 같다.

### 3.6 표시 글·도움말·문서
- `material_cards_page.value_kind`: mode `"auto"` → "탄성+파단". `list_keyword`: mode `"plastic_erosion"` 또는 `"auto"`이면 " + ADD_EROSION"(→ "MAT_001 + ADD_EROSION"). PKG 표·적용 문구는 `CardInfo.label`(= `kind_text`)을 쓰므로 따라 바뀐다.
- `features.yaml:1458` 끝 문장 → "탄성 재료에 파단 값을 넣은 것도 값 카드로 들어가 2. 모델 › PKG에 적용하면 다음 최적화의 초기값이 됩니다."
- `changelog.yaml` PR 날짜 항목에 한 줄: "개선: 탄성 + 파단 값 재료카드(MAT_001 + ADD_EROSION)도 값을 읽은 카드로 — PKG에 적용하면 값이 채워지고 다음 최적화가 그 값에서 시작(이미 원본 카드로 연결한 PKG는 그 카드를 다시 [적용])".
- 계약: 단계 18 §2 mode 줄(28)과 §8(75)에 "단계 27에서 바뀜 → stage27 §1" 꼬리, 단계 19b §15 첫 항목(§3.2).

### 3.7 바꾸지 않는 것
인코더·`decode_cards`·`decoded_to_parameters`, 재료 모델(`plastic_erosion.py`), `geometry`(층 모드), `effective_material_modes` 본문, `recipe_compiler`, `project_service`(적용·피팅 키·기준값 쓰기), `material_table`·`model_page`·`report_page` 코드, `*MAT_024`·`*MAT_240` 판정, CLI(`matfit cards list/show`는 mode 칸에 `auto`를 그대로 보인다).

## 4. 호환

### 4.1 라이브러리의 예전 원본 항목: 읽을 때 다시 판정(메모리), 읽기만으로는 쓰지 않음
- 결정: 단계 27 전 판독기로 등록된 이 모양의 항목(`card.json` kind raw, mode null, values 빈 객체)은 **읽을 때 지금 규칙으로 다시 판정**한다. 근거: ① 단계 18 §8은 `card.json` 판정 필드를 `card.k`의 캐시로 정했다 — `card.k`·card_id·sha256은 그대로라 같은 카드의 판정만 새로 계산하는 것이다. ② 그대로 두면 `card_files`의 다시 판독이 value를 내 판정 필드가 달라지고, 그 항목의 적용·가상검증 원천·제출 복사가 모두 "card.json 손상"으로 막힌다. ③ "그대로 두고 아무것도 안 함"이면 사용자가 이미 등록한 피팅 결과를 초기값으로 쓸 수 없다(이 단계의 목적). 1. 환경 가져오기는 같은 card_id를 "이미 있음"으로 막아 사용자가 다시 판정시킬 길도 없다.
- `MaterialCardLibrary._rejudge(e: CardEntry) -> CardEntry`(내부): 대상은 `e.kind == "raw"`이고 `e.base_keyword ∈ {"*MAT_ELASTIC", "*MAT_001"}`인 항목만(그 밖은 `card.k`를 읽지 않고 그대로). `card.k`를 sha 확인으로 읽어 판독기 + `_model_check`로 다시 판정하고, 결과가 재료 1개·value·mode `"auto"`이며 keyword·base_keyword·source_mid·curves·hint가 같으면 kind·mode·values·reasons만 바꾼 항목을 돌려준다. 그 밖(`card.k` 없음·sha 불일치·판독 오류·다른 결과)은 `e` 그대로(오류 아님 — 손상 판정은 지금처럼 `card_files`가 한다).
- `_entry`(= `get`·`list`·`card_files`·`_store`·`rename`·`set_notes`·`hide`가 거치는 곳)가 `_rejudge`를 부른다. 디스크 `card.json`은 읽기만으로는 바꾸지 않는다. 그 항목의 `card.json`을 다른 이유로 쓸 때(이름·메모·숨김, 숨긴 항목 다시 가져오기) `_save`가 새 판정을 그대로 기록한다.
- `card_files`가 다시 판정한 항목을 돌려줄 때 세 번째 값(사본으로 복사할 card.json 바이트)은 `canonical_json(entry.as_json()) + b"\n"`(= `_save`가 쓸 바이트)이다. 저장된 바이트를 그대로 주면 프로젝트 사본이 raw인데 연결은 value가 된다.
- card_id·sha256·`card.k`·폴더는 바뀌지 않는다. 다시 판정은 결정적이다(같은 `card.k` → 같은 결과).

### 4.2 이미 원본 카드로 연결한 프로젝트
- 매니페스트 연결(kind raw, mode "card")과 프로젝트 사본(`inputs/material_cards/<id>/card.json` raw)은 **사용자가 다시 적용할 때까지 그대로**다. 컴파일러는 연결 kind와 사본만 읽으므로(§0) `RunPlan.raw_cards`·계획 해시·덱 바이트가 같다. 가상검증도 사본을 쓰고(§3.5) 제출은 온전한 사본을 다시 쓰지 않는다.
- PKG 표는 사본을 읽어 "원본"으로 보이고 피팅 키는 지금처럼 회색이다. 2. 모델 › PKG에서 그 카드를 다시 고르고 [적용] → [PKG 저장]하면 `apply_material_card`가 §4.1의 항목·바이트로 사본 card.json을 다시 쓰고 연결 value/auto, 기준값 `<재료>.*` = 카드 값이 된다(이때부터 계획·덱이 바뀌는 것은 사용자 동작의 결과).

### 4.3 바이트·해시 불변
- 새 필드 없음: `MaterialCardLink`·`CardEntry`·`ParsedMaterialCard`·`RunPlan`·`MaterialState`·매니페스트·card.json 스키마(1) 그대로. `OMIT_DEFAULT` 대상 없음.
- 재료카드 연결이 없는 프로젝트, 값 카드(elastic·plastic·plastic_erosion) 연결, 원본 카드 연결(§4.2) 프로젝트의 매니페스트·계획·덱·골든 파일 바이트와 해시가 같다. 인코더가 그대로라 같은 기준값의 덱도 같다.
- 판정이 바뀌는 것은 001 + 값 있는 침식 카드의 새 가져오기·등록 결과와 §4.1의 메모리 항목뿐이다.

### 4.4 예전 버전과 같은 라이브러리를 쓸 때
- 예전 버전의 `CardEntry.from_json`은 mode `"auto"` 값 카드를 형식 오류로 본다: 새 버전이 기록한 항목(새로 등록·가져온 것, §4.1로 이름·메모·숨김을 고친 것)은 예전 버전 목록에서 빠지고 적용이 막힌다. 예전 버전 프로젝트의 사본·덱은 영향 없다. 새 버전 프로젝트의 사본(mode auto)은 예전 버전에서 "사본 손상"이다(더 새 버전 프로젝트 경고와 같은 종류). 사내 PC를 함께 올리면 된다(§6 위험).

## 5. 시험 (합성 카드만)

### 5.1 단위 (`tests/unit/test_material_card_reader.py`, 새 `tests/unit/test_elastic_erosion_card.py`)
1. 판정 표(§1.1) 한 줄씩: 001 + MXEPS → value auto `{rho, nu, static_e, tens_strain}`; `*MAT_001_TITLE` + 네 기준 모두 → comp_strain = −MNEPS 포함 7개 키; NUMFIP 빈 칸·0·1 → value, NUMFIP 2 → raw "NUMFIP"; EFFEPS·SIGVM·FAILTM·EXCL·DA 각각 → raw 이유에 칸 이름; 침식 모두 0 → value elastic(불변); 쉼표 형식 유효숫자 초과 → raw "왕복 검사 불일치"; 블록 안 `$# matfit-hr` → raw(불변); 3번째 카드·ADD_EROSION 2개 → rejected(불변); 024 + 침식 → plastic_erosion(불변).
2. 기존 시험 `test_more_rejections`의 406 행(001 + MXEPS 0.1)은 value·mode auto·reasons 빈 것으로 바꾼다.
3. 바이트 왕복: `resolve(P, (("die","elastic"), ("emc","auto")))` → 인코더(같은 `CardContext`) = T. P는 다시 쓰면 둥글어지는 값 포함(예 `static_e = 21234.5678`, `tens_strain = 0.0312345`, `comp_strain = 0.05`). T를 판독기로 나눠 emc가 value auto, `card.k` = T의 emc 블록(§1.3), 값 V로 `resolve(V, auto)` → 인코더 = T(바이트 동일). `rate="static"`(굽힘)도 같다.
4. `VALUE_MODES`에 auto, `ELASTIC_EROSION_MODE == "auto"`. `CardEntry.from_json`이 value/auto를 받고 raw/auto·value/card는 지금처럼 거부.

### 5.2 통합
1. `tests/integration/test_v2b_register_report.py:122-126`: 데모 발행본 등록 → die value elastic, **emc value auto**(values에 `tens_strain`), 다시 눌러도 항목 2개·프로젝트 트리 불변. 성공 글에 "(원본 카드)" 없음.
2. 적용 → 초기값(`test_material_card_library.py` 또는 새 파일): 합성 001 + 침식 .k 가져오기 → `apply_material_card("emc", id)` → 기준값 `emc.*` = 카드 값(예전 `emc.dynamic_e`·`emc.sigma_y` 지워짐), 연결 value/auto, `fit_key_options("static")`의 `emc.static_e`와 `fit_key_options("dynamic")`의 `emc.tens_strain`이 사유 "" · `has_baseline` 참(기준값 = 카드 값) · `bounds_source` auto(카드 값 기준 범위). `emc.static_e`를 피팅 키로 한 레시피 컴파일 성공, 기준값 덱 `material.k`의 emc가 `*MAT_ELASTIC_TITLE` + `*MAT_ADD_EROSION`이고 칸 값이 카드와 같다. Mock 끝-끝 1회(Stage 1 static_e) 성공.
3. 예전 원본 항목(§4.1): 라이브러리에 예전 판정 `card.json`(kind raw, mode null, values {}, reasons = 예전 문구)을 직접 쓴다 → `get`·`list`가 value auto, 디스크 `card.json` 바이트 불변, card_id·sha 불변. `card_files` 오류 없음, 세 번째 값 = `canonical_json(as_json()) + b"\n"`. `set_notes` 뒤 디스크 card.json = value auto(이름 유지). 다시 판정 대상이 아닌 항목(값 카드, MAT_024 원본, DA ≠ 0인 001 원본)은 `card.k`를 읽지 않거나(읽기 횟수 세는 판독기 감싸개) 그대로 raw. `card.k`가 빠진 예전 항목: `get`은 저장값 그대로, `card_files`는 지금 오류 그대로.
4. 예전 원본 연결 프로젝트(§4.2): 매니페스트 raw 연결 + raw 사본을 만든 프로젝트 → 라이브러리 `list`·`card_files`·가상검증 미리보기(`card_source`)·제출(같은 카드로 설계안 덮어쓰기) 전후로 계획 해시·`RunPlan.raw_cards`·덱 `material.k` 바이트·사본 파일 바이트가 같고, 미리보기 재료 행과 제출 계획이 모두 원본 카드다. 다시 적용하면 사본 card.json = §4.1 바이트, 연결 value/auto, 원본 카드 계획 항목 없음.
5. 바이트 불변: 기존 골든·fixture 시험(매니페스트·계획·덱·Lock 해시, `test_raw_card_deck.py`, cohesive `*MAT_240` 판정) 그대로 통과.

### 5.3 화면 (offscreen)
1. `value_kind("auto", …) == "탄성+파단"`, 1. 환경 목록 키워드 칸 "MAT_001 + ADD_EROSION", 가져오기 창 판정 칩 값 카드.
2. PKG 표: 값 카드(auto) [적용] → emc 행 `rho·nu·static_e·tens_strain` 채움, 층 재료 모델 콤보 "자동", 카드 칸 "<이름> · 값", 탐색 범위 표에 `emc.static_e`·`emc.tens_strain` 행(원본 카드 회색 줄 없음) → [PKG 저장] → 연결 value/auto.
3. `test_verify_ui_v2b.py` 등록: 성공 글에 die·emc 이름이 있고 "(원본 카드)"가 없다.

### 5.4 완료 기준
`python -m pytest tests/unit tests/integration tests/ui -q` 전체 통과 + `tests/unit/test_layering.py`·`test_module_independence.py` 통과(새 import 없음: 판독기 → domain 상수만).

## 6. 범위 밖·미결 질문

범위 밖: 새 재료 모드(`elastic_erosion`) 추가, `*MAT_024` 외 소성 키워드·`*MAT_240` 값 카드 판독, ADD_EROSION의 다른 기준(EFFEPS·SIGVM 등) 매핑, 이미 원본으로 연결한 PKG의 자동 다시 적용(해시 불변 요구), 발행 카드 형식 변경, 에이전트 도구.

미결 질문(권장 기본값으로 구현 — 2026-12-23 결정은 §7):
1. **발행 카드의 E는 동적 E가 있으면 동적 E다**(`mat_export`가 `resolve` 기본 rate "dynamic"). 그 카드를 등록해 적용하면 `static_e` = 동적 E가 되어 다음 굽힘 최적화 초기값이 동적 값에서 시작한다(MAT_024 값 카드도 같은 기존 규칙). 권장: 이 PR은 단계 18 규칙(`e → static_e`) 유지, 도움말 한 줄도 넣지 않음. 따로 PR에서 발행 카드에 `$# matfit-e <mid> static_e=… dynamic_e=…` 주석 줄(점착 요소 `$# matfit-coh`과 같은 방식)을 남기고 판독기가 되돌리게 한다.
2. **이미 원본 카드로 연결한 PKG 안내**: 권장: 화면 변경 없이 업데이트 이력·도움말에 "다시 [적용]" 한 줄만(§3.6). 자동 전환은 하지 않는다(계획·덱 불변).
3. **1. 환경 종류 글**: 권장 "탄성+파단"(층 모델 이름 "탄소성+파단(요소 삭제)"과 짝). 층 모델 칸은 "자동" 그대로 둔다.

위험: 예전 버전과 라이브러리 공유(§4.4), auto 재료에 사용자가 `sigma_y`를 더하면 탄소성으로 바뀜(수정됨으로 보임), 예전 원본 연결 PKG는 다시 적용 전까지 원본(§4.2).

## 7. 결정 (2026-12-23)

§6 미결 질문의 결정. 1은 권장안(따로 PR)과 달리 **이 PR에서** 한다 — 사용자 요청 "초기값 반영"의 핵심이 "다음 최적화가 피팅 값에서 출발"이고, 발행 카드의 E는 동적 E라 카드만으로는 정적 E를 알 수 없기 때문이다.

1. **승인 최적화에서 등록한 값 카드는 정적·동적 E를 모두 보관한다.** 발행 `material.k` 바이트는 바꾸지 않는다(E 하나, 동적 E가 있으면 동적 E). 대신:
   - `card.json`에 선택 필드 `fit_values: {파라미터: 값}`(재료 키 접두사 없음, values와 같은 형식). 비면 쓰지 않는다 → 예전 항목·가져온 항목의 바이트 그대로. `CardEntry.fit_values`(기본 빈 값), `CardEntry.initial_values` = 값 카드면 확인된 `fit_values`, 없으면 카드 `values`(원본 카드는 빈 값).
   - 키 = 그 재료의 승인 물성 중 **카드에 쓰이는 키(판독 values의 키) + `dynamic_e`**(예: 탄성 + 침식 = rho·nu·static_e·dynamic_e·침식 키, MAT_024 경화식 = rho·nu·static_e·dynamic_e·경화식 계수). 재료 키 = 카드 제목(발행 카드 제목 = 재료 키).
   - 확인 규칙(`MaterialCardLibrary.fit_problem`, card.json 값을 card.k로 다시 확인하는 기존 규칙과 같은 뜻): 값 카드이고, 키가 위 범위 안이고, `fit_values`를 카드 mode로 재료 모델 `resolve`(발행과 같은 rate 기본 dynamic) → 발행·최적화와 같은 인코더(`Mat024ErosionEncoder`, 같은 MID·제목) → 판독기 정규화한 카드 텍스트가 `card.k`와 **같아야** 쓴다. 아니면 그 항목을 읽을 때(메모리) `fit_values`를 버리고 카드 값으로 돌아가며 판정 근거 끝에 `"최적화 결과 값(fit_values)을 쓰지 않음: <이유>"`를 붙인다(디스크는 읽기만으로 바꾸지 않음, `card_files`의 사본 card.json = 확인한 항목 바이트). card.json 형식 오류(NaN 등)는 지금처럼 "card.json 손상".
   - 한계: 동적 E가 있으면 카드의 E = 동적 E라 정적 E는 card.k로 가려낼 수 없다(재료 모델 범위 검사만). 원본 카드나 인코더가 없는 라이브러리는 `fit_values`를 쓰지 않는다.
   - `card_id`는 지금처럼 `card.k` 내용 ID다(`fit_values`는 ID·sha 밖). 같은 `card.k`를 다른 실행에서 다시 등록하면 **처음 보관한 `fit_values`를 그대로 둔다**(이름·메모·출처도 유지). 기존 항목에 `fit_values`가 없었으면(파일로 먼저 가져옴, 예전 버전 등록) 등록할 때 더한다. 6 › 등록 성공 글은 다른 출처(가져오기·다른 실행)로 이미 있던 항목 이름 뒤에 `" (이미 있음)"`을 붙인다.
   - 흐름: `ApprovalService.approved_card`가 발행 매니페스트에 든 `publish/approved_material.json`(그 sha로 읽음, 같은 결정·지금 결과)의 파라미터를 `ApprovedCard.fit_values`로 돌려주고(못 읽으면 빈 값 — 등록은 카드 값만으로 계속), 화면이 `register_approved(data, run_id, fit_values)`로 넘긴다. `register_approved`는 값 카드마다 위 키를 골라 확인한 것만 보관한다.
   - 적용: `apply_material_card`·가상검증 `apply_card_values`·연결 `edited` 비교·PKG 표(`CardInfo.from_entry`)·1. 환경 값 표가 `initial_values`를 쓴다 → `static_e` = 피팅 정적 E, `dynamic_e` = 피팅 동적 E, 피팅 키는 그 값을 초기값(`has_baseline`)으로 사유 없이 나온다. `fit_values`가 없는 카드(파일로 가져온 카드)는 지금처럼 E 하나(`static_e`). MAT_024 값 카드도 같은 필드·같은 확인이다.
2. 이미 원본 카드로 연결한 PKG: 자동 전환 없음(계획·덱 불변, §4.2). 도움말(`CardPickDialog.table`)과 업데이트 이력에 "다시 [적용]" 한 줄.
3. 1. 환경 종류 글 = **"값을 읽은 카드 · 탄성+파단"**(`material_cards_page.ELASTIC_EROSION_KIND`), 층 모델 칸은 "자동" 그대로. 위임 지시문은 "탄성+침식"이라고 적었지만 같은 줄의 근거("기존 종류 글과 맞춤")와 화면 용어(단계 23: EROSION → '파단', 층 모델 '탄소성+파단(요소 삭제)', 재료 표 '인장 파단변형률')·§6 권장안에 따라 '파단'으로 했다(상수 하나라 바꾸기 쉽다).

## 8. § 보완(구현에서 정한 것 — 코드 기준)

- §4.3 "새 필드 없음"은 결정 1 때문에 둘이 생겼다: `CardEntry.fit_values`(card.json에 비면 안 씀 — 예전 바이트 그대로)와 `ApprovedCard.fit_values`(저장하지 않는 반환 값). 매니페스트·계획·덱·발행 파일·`MaterialCardLink`·`RunPlan` 스키마는 그대로다. `MaterialCardLibrary(…, encoder=None)` 선택 인자(bootstrap이 `Mat024ErosionEncoder`를 넘긴다).
- §3.7 "바꾸지 않는 것" 중 결정 1로 고친 곳: `project_service`(적용 값·edited 비교 = `initial_values`, 적용 전 이름 검사에 fit_values 포함), `report_page`(fit_values 전달·"(이미 있음)"), `material_cards_page`(`CardInfo.from_entry`·값 표 = `initial_values`, 판정 근거 끝 "적용 값 = 승인한 최적화 결과(정적 E·동적 E 따로).")·CLI `cards show`("최적화 결과(적용 값)" 줄). `material_table`·`model_page` 코드는 그대로다.
- §3.5 `card_source`: 온전한 사본이 있으면 사본 항목 전체를 쓰되 숨김 표시(`hidden`)만 라이브러리 상태를 따른다(계획에 들어가지 않는 "숨긴 카드" 경고 — 단계 19 시험 그대로).
- §4.1 `_rejudge`는 단위계가 이 프로그램 단위계가 아닌 항목도 건너뛴다. 읽을 때 순서 = `_rejudge` → `_check_fit`(`MaterialCardLibrary._load`가 (저장된 항목, 다시 판정한 쓸 바탕)을 돌리고, `get`·`card_files`가 그 바탕에 `_check_fit`을 해 `card_files`는 그 결과로 사본 바이트를 고른다).
- §5 시험 파일: 단위 판정·왕복은 `tests/unit/test_elastic_erosion_reader.py`(통합 시험과 같은 파일 이름이면 pytest 모듈 이름이 부딪힌다), 통합 `tests/integration/test_elastic_erosion_card.py`(다시 판정·적용·예전 원본 연결·가상검증·결정 1), 화면 `tests/ui/test_elastic_erosion_ui.py`. §5.2-2 Mock 끝-끝은 데모 합성 데이터 참값과 같은 ρ·ν·인장 파단변형률의 합성 카드로 정적 단계 `emc.static_e`만 탐색한다(카드 값이 참값과 다르면 4회 탐색으로는 합격 기준 미달로 멈춘다). 데모 프로젝트는 `emc.static_e`에 사용자 지정 범위가 있어 그 키의 범위 출처는 manual이다(침식 키는 auto).
- 검증 뒤 고친 것(2026-12-23): (1) 6 › 등록 결과의 "(이미 있음)"은 등록을 시작한 실행 기준이고, 끝났을 때 다른 실행을 보고 있으면 결과 글 앞에 "실행 <id>의 등록 결과 — "를 붙인다(`report_page._register_rid`). (2) 이름·메모·숨김 편집과 다시 가져와 숨김 풀기는 저장된 항목을 다시 판정한 것(`_base`)을 바탕으로 써 `fit_values`를 그대로 두고 `FIT_IGNORED` 이유를 card.json에 쓰지 않는다(확인은 읽을 때만, 바뀌는 것은 확인한 새 값으로 다시 등록할 때뿐). (3) 확인 실패 이유의 모르는 키는 앞 3개(키마다 40자, 나머지 "외 n개"), 이유 전체 200자까지 — 화면·사본 card.json이 키 길이로 커지지 않는다. card.json 형식 오류 글의 틀린 키 이름도 같은 한도. (4) values·fit_values의 실수 범위를 넘는 정수(·source_mid Infinity)는 NaN·inf처럼 그 항목만 "card.json 손상"이고 `list()`는 계속한다(main에도 있던 결함).
