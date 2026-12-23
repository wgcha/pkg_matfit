# 단계 18 — 재료카드 라이브러리(전역)·PKG 재료 적용·원본 카드 덱 (L1, 백엔드)

설계 초안: project-files `contracts/material-library-verify-draft.md`(목업 40a~40f). 이 PR(L1)은 **백엔드 + CLI**만 한다. 화면(1번 라이브러리 탭, PKG 재료 표 '재료카드' 칸)은 L2, 가상검증 실행 모드는 V1에서 한다(레시피 분리 PR C·D·E 뒤). 이슈 #75(JH1 카드 형식) 반영.

## 0. 용어
- **재료카드**: 재료 1개(MID 1개)의 LS-DYNA 키워드 묶음. `*MAT_…` 블록 1개 + 같은 MID의 `*MAT_ADD_EROSION` + 그 재료가 참조하는 `*DEFINE_CURVE`/`*DEFINE_CURVE_TITLE`/`*DEFINE_TABLE`(+표가 참조하는 곡선).
- **값 카드(value)**: 판독해서 이 프로그램의 재료 모델(`plastic_erosion@1`) 파라미터로 **손실 없이** 바꿀 수 있는 카드.
- **원본 카드(raw)**: 파라미터로는 못 바꾸지만 덱에 그대로 넣을 수 있는 카드. 덱에 넣을 때 MID와 곡선·표 ID만 바꾼다.
- **가져올 수 없음(rejected)**: 이유를 붙여 가져오기 목록에 보이되 등록하지 않는다.

## 1. 저장 위치·형식
- 전역 루트 = 시험기·지그 라이브러리와 같은 루트(`rig_library.default_library_root`, 환경 변수 `AP_PKG_MATFIT_LIBRARY`). 그 아래 `materials/<card_id>/card.k` + `card.json`.
- 프로젝트 사본: 적용할 때 `inputs/material_cards/<card_id>/card.k` + `card.json`으로 복사한다(바이트 동일). 실행·검사는 **사본만** 읽는다(라이브러리에서 지워도 재현 가능). 기존 프로젝트 라이브러리 `library/materials/`(S9·승인 결과 등록)는 건드리지 않는다.
- `card.k` = 정규화한 묶음 텍스트(UTF-8, 줄끝 LF, 블록 순서: MAT → ADD_EROSION → 곡선/표 원래 순서, `*KEYWORD`/`*END` 없음). 원본 `$` 주석 줄은 보존한다.
- `card_id` = `"mc-" + sha256(card.k 바이트)[:12]`. 같은 내용을 다시 가져오면 같은 항목(멱등, 이름·메모는 기존 유지). 내용은 불변이고 이름·메모·숨김만 바꾼다(`card.json`만 다시 쓴다). 이미 있는 폴더의 `card.k`는 덮어쓰지 않는다(전체 sha256이 다르면 — 12자 접두 충돌 — INVALID_STATE). 삭제 = `hidden: true`(목록에서만 뺌).
- `card.json`(정렬 키, 해시 밖 표시 필드 포함):
  `{schema: 1, card_id, sha256, name, notes, hidden, kind: "value"|"raw", keyword(정규화 대문자, _TITLE 포함 원문), base_keyword(_TITLE 뗀 것), source_file(파일 이름만), source_mid, unit_system, imported_utc, mode: "elastic"|"plastic"|"plastic_erosion"|null(raw), values: {파라미터: 값}(value만, 재료 키 접두사 없음), hint: {ro?, e?, pr?}(raw 표시·Mock용, 모르면 빈 객체), curves: [원본 곡선·표 ID 순서], reasons: [판정 근거 문자열]}`.
- 경로는 라이브러리 루트 밖으로 나가지 않는다(`..`·절대 경로·드라이브 문자·UNC 거부, 카드 이름도 같은 규칙). 쓰기는 원자적(임시 파일 → 이름 바꾸기).

## 2. 가져오기(.k 분해·판정)
- 입력: `.k` 파일 1개 + 단위계(기본 `ton-mm-s-N-MPa`). 단위계가 `U.REQUIRED_UNIT_SYSTEM`과 다르면 전체 거부(이유 표시). `*INCLUDE`는 따라가지 않는다(참조 곡선이 파일 안에 없으면 그 재료는 rejected).
- 파싱은 `infrastructure/solvers/lsdyna/keyword_reader.py`(`split_blocks`·`fields`·`_hm_name`)를 재사용한다: **10자 고정 칸(칸 사이 공백 없음 허용 — #75: `   70012341.0000E-09`)**, 쉼표 자유 형식, 빈 칸 = 기본값, 끝이 잘린 마지막 줄, `$HMNAME`/`$HWCOLOR` 주석, 7자리 이상 MID. 긴 형식(키워드 끝 `+`, `long=`)·`&` 파라미터 참조는 rejected("지원 안 함: 긴 형식/파라미터 참조").
- 미리보기 → 확정 2단계: `preview(path, unit_system) -> tuple[ImportCandidate, ...]`(MID·키워드·제목(없으면 `$HMNAME` 이름)·묶는 것·판정·이유·기본 이름·이미 있음 card_id), `commit(path, unit_system, picks: {source_mid: name}) -> tuple[CardEntry, ...]`. 같은 파일에서 고른 MID만 등록한다.
- 판정 규칙(위에서부터 첫 일치):
  1. rejected: `*MAT_RIGID`/`*MAT_020`, `*MAT_ADD_*` 단독(대상 MAT 없음), 참조 곡선·표가 파일에 없음, 곡선 칸 위치를 모르는 키워드(`RAW_CURVE_FIELDS`에 없는 `*MAT_*`) + 파일에 `*INCLUDE*` 또는 `*DEFINE_*`(곡선·표 포함) 블록이 하나라도 있음(다른 재료가 차지한 곡선·INCLUDE 속 곡선을 참조해도 알 수 없고, 덱에서 그 ID가 굽힘 `model.k` 곡선 등에 묶인다 — 이유 "곡선 칸 위치를 모르는 키워드 + 파일에 곡선/INCLUDE 있음(…)"), 좌표계 참조(`*MAT_002` AOPT < 0, `RAW_COORD_FIELDS`), `*MAT_ADD_EROSION` 3번째 카드 이후 사용, 숫자 판독 실패.
  2. value: 기존 판독기(`decode_cards`·`decoded_to_parameters`) 대상(`*MAT_001`/`ELASTIC`, `*MAT_024`/`PIECEWISE_LINEAR_PLASTICITY`(+_TITLE), `*MAT_ADD_EROSION` 1·2번째 카드, 자체 경화식 `$# matfit-hr` 줄)이고 **판독기가 버리는 칸이 모두 0/빈 칸**일 때만: MAT_024의 FAIL·TDEL·C·P·LCSR·VP·EPS1~8·ES1~8, LCSS(경화식 줄 없으면), MAT_001의 DA·DB·K, ADD_EROSION의 매핑 안 되는 칸(EXCL·NUMFIP·NCS·VOLEPS·EFFEPS·EPSSH·SIGTH·IMPULSE·FAILTM·SIGVM·MNPRES 등). 그리고 **왕복 검사**: 판독 값 → `Mat024ErosionEncoder`로 씀 → 다시 판독 = 같은 값(상대 1e-9). 하나라도 어긋나면 raw로 내린다(정보 손실 방지, 이유에 칸 이름).
  3. raw: 곡선·표 칸 위치를 아는 키워드(`*MAT_024`·`*MAT_024_LOG_INTERPOLATION`(카드 1·2 배치 같음): LCSS·LCSR·LCF, LCSS가 표면 표 + 표의 곡선) 또는 곡선을 참조하지 않는 키워드(`*MAT_001`, `*MAT_002`/`ORTHOTROPIC_ELASTIC`, `*MAT_241`/`JOHNSON_HOLMQUIST_JH1`(#75)). 그 밖 `*MAT_*`는 파일에 곡선·표·`*DEFINE_*`·`*INCLUDE`가 하나도 없을 때만 raw, 이유에 "곡선 참조 없음으로 가정". 곡선 칸 위치 표는 `RAW_CURVE_FIELDS: {base_keyword: ((카드 순번, 칸 순번), …)}` 한곳에 둔다.
- mode(value): 001 → `elastic`, 024 → `plastic`, 024+ADD_EROSION → `plastic_erosion`. (단계 27에서 바뀜: 001 + 값 있는 ADD_EROSION → `auto` — stage27 §1)
- hint(raw): 첫 카드 배치가 (MID, RO, E, PR)인 키워드는 그대로, `*MAT_002`는 RO·EA·PRBA, JH1은 RO·G·K1에서 E = 9KG/(3K+G), ν = (3K−2G)/(2(3K+G)). 모르면 빈 객체.

## 3. PKG 재료에 적용(ProjectService)
- `ProjectManifest.material_cards: tuple[MaterialCardLink, ...] = ()`(OMIT_DEFAULT, 재료 키 정렬). `MaterialCardLink(material, card_id, sha256, kind, edited: bool = False(OMIT_DEFAULT))`. 비어 있으면 manifest JSON·해시 바이트 불변(예전 프로젝트 그대로, 테스트로 고정).
- `apply_material_card(material, card_id)`: 전역 라이브러리에서 읽어 프로젝트 사본을 만들고(이미 있으면 sha 확인), 링크를 넣는다. **그 재료 키의 기준값 `<material>.*`(동적 E·침식·경화식 포함)를 전부 지우고**(탐색 범위·절대 한계 설정은 남긴다), value면 카드 values를 `<material>.<param>`으로 넣는다. raw면 기준값을 비운다. edited=False.
- `clear_material_card(material)`: 링크만 뺀다(기준값 유지 → value는 그대로 편집 가능, raw는 빈 값이라 사용자가 입력).
- 재료 모드: `effective_material_modes(package, material_cards)`(domain)가 링크된 키를 카드 mode(raw는 `"card"`)로 덮는다. PKG 층의 `material_model` 값은 바꾸지 않는다. 지금 `material_modes(pkg)`를 부르는 곳 중 **해석·검사·피팅 키·컴파일**에 쓰이는 곳은 이 함수로 바꾼다. `MATERIAL_MODES`에 `"card"`를 더하되 층 입력값으로는 받지 않는다(층 검사 그대로).
- `update_baseline`/`set_baseline`: value 링크 키의 값이 카드 값과 달라지면 edited=True, 같게 되돌리면 False. raw 링크 키에 값을 쓰면 INVALID_INPUT("원본 카드 적용 재료: 값 편집 불가, 연결 해제 후 입력").
- `fit_key_options`: raw 링크 키의 모든 파라미터 `reason = "원본 카드 고정(<카드 이름>)"`. value 링크 키는 지금 규칙 그대로(초기값 = 카드 값).
- 컴파일러(`recipe_compiler`): 피팅·Lock 키에 raw 링크 재료가 있으면 INVALID_INPUT(이유 위와 같음). 프로젝트 사본이 없거나 sha가 다르면 INVALID_STATE("재료카드 사본 손상: 다시 적용").

## 4. 원본 카드를 해석에 넣기
- `RunPlan.raw_cards: tuple[RawMaterialCard, ...] = ()`(OMIT_DEFAULT) — 컴파일 때 프로젝트 사본을 읽어 넣는다(계획 해시에 포함). `RawMaterialCard(material, card_id, sha256, base_keyword, text, curves, hint)`.
- 재료 모델 `resolve`: mode `"card"` 재료는 건너뛴다(파라미터 요구 없음, 결과 materials에 없음). `MaterialState.raw_cards: tuple[RawMaterialCard, ...] = ()`(OMIT_DEFAULT)에 붙인다(붙이는 도우미 하나, 해석·미리보기·검증 Stage가 같이 씀). 비어 있으면 해시·덱 바이트 불변.
- `Mat024ErosionEncoder.encode`: 파라미터 재료를 지금처럼 쓴 뒤 raw 카드를 쓴다. raw 재료도 "층 재료의 물성 없음" 검사에서 있는 것으로 센다. 바꾸는 것:
  - MAT 첫 카드 MID 칸 → `ctx.mid_map[material]`, ADD_EROSION MID 칸도 같이.
  - 곡선·표 ID → `RAW_CURVE_BASE(8_100_000) + MID*100 + j`(j = 1.., 원본 순서) — MAT의 곡선 칸, `*DEFINE_CURVE*` LCID, `*DEFINE_TABLE` TBID와 표가 가리키는 곡선. 굽힘 MID는 1..999, CHIT 층 MID는 시험 레시피 `ids.mid` 기저(기본 9_000_001) + j라 같은 MID 대역 안에서 값 카드 LCSS 곡선(8_000_000+MID)과 안 겹친다. 새 ID가 int32(2_147_483_647)를 넘으면(MID > 약 21_393_835) CARD_INVALID. 덱 전체(굽힘·CHIT, 시험기 .k 포함)에서 곡선·표 ID가 겹치면 CARD_INVALID로 멈춘다.
  - `_TITLE` 키워드 제목 줄 → `ctx.title_prefix + material`(값 카드와 같은 규칙). `$HM`/`$HW` 주석 줄은 버리고(옛 MID), 블록 앞에 `$# matfit raw card <card_id> <이름> (원본 MID n)` 한 줄을 쓴다. 다른 `$` 주석은 유지.
  - 칸 바꾸기는 원본 형식을 지킨다: 고정 칸이면 그 10자 칸만 오른쪽 정렬로 바꾸고, 쉼표 형식이면 그 칸만 바꾼다. 다른 칸 바이트는 그대로.
- Mock 솔버/인코더: raw 재료는 `hint.e`(없으면 INVALID_INPUT "원본 카드 <이름>: Mock용 E 없음")로 계산한다.
- 승인·발행(`mat_export`)·라이브러리 등록(`register_approved`)은 이번 범위에서 raw 재료를 빼고 쓴다(경고 문구). 고정 재료라 피팅 결과가 아님.

## 5. S9(설계안 비교) 고침
- `VirtualTestService._material`: 카드 값을 합치기 전에 그 카드의 재료 키 `<material>.*` 기준값을 지운다(지금은 병합이라 동적 E·침식이 남음 — 충격에서 카드 E 대신 기준값 동적 E가 쓰이던 문제). 나머지 S9 동작은 V1에서 바꾼다.

## 6. CLI
- `matfit cards import <file.k> [--unit-system U] [--pick MID[=이름] ...] [--dry-run]` — `--dry-run`이면 미리보기 표만, `--pick` 없으면 등록 가능한 것 전부.
- `matfit cards list [--all]`, `matfit cards show <card_id>`, `matfit cards rename <card_id> <이름>`, `matfit cards hide <card_id>`.
- `matfit material apply <재료 키> <card_id>`, `matfit material unlink <재료 키>`.
- 전역 루트는 `--library` 옵션 또는 환경 변수(테스트는 임시 폴더).

## 7. 필수 테스트(합성 카드만 — 사내 값·이슈 #75 값 복사 금지, 구조만 따라 함)
1. 분해·판정: 한 파일에 value(001, 024 이선형, 024+EROSION, 자체 경화식), raw(024 LCSS 곡선, 024 LCSS→표+곡선 2개, MAT_002, JH1 #75 형식: 제목 없음·`$HMNAME`·칸 붙음·빈 칸·잘린 끝 줄·7자리 MID), rejected(RIGID, 곡선 없는 LCSS 참조, 모르는 키워드 + 파일의 곡선(다른 재료가 차지한 것 포함)·표·`*INCLUDE`, `*MAT_002` AOPT < 0, 긴 형식) → 판정·이유·묶음.
2. 버리는 칸이 있는 024(FAIL≠0, LCSR≠0, C·P≠0, VP≠0, EPS·ES 값)·001(DA≠0)은 raw로 내려가고 이유에 칸 이름.
3. 멱등: 같은 파일 두 번 → 같은 card_id, 이름 유지. CRLF 파일 = LF 파일 같은 card_id. 같은 card_id 폴더에 다른 내용(전체 sha256 다름)이 있으면 INVALID_STATE, 내용 불변.
4. 적용: value 적용 → `<key>.*` 교체(기존 dynamic_e·침식 키 삭제), edited 토글, 연결 해제. raw 적용 → 기준값 비움, 값 쓰기 거부, fit_key_options reason, 컴파일러 거부. 라이브러리 card.json values 조작(NaN·잘못된 이름·card.k와 다른 값) → INVALID_STATE, 기준값 불변.
5. 예전 프로젝트: material_cards 없을 때 manifest·계획 JSON 바이트와 해시 불변(기존 골든/fixture), MaterialState·RunPlan 해시 불변.
6. 덱: raw 카드 적용 PKG로 굽힘·CHIT 덱 생성 → MID·곡선 ID 바뀜, 고정 칸·쉼표 형식 보존, 곡선 ID 전체 유일, 제목·주석 규칙. LS-DYNA 덱 판독기(`keyword_reader`)로 다시 읽어 MID 확인. 새 곡선 ID가 int32를 넘는 MID(CHIT 기저가 큼)나 rig와 겹치는 ID는 CARD_INVALID.
7. Mock 끝-끝: raw 재료 1개 + value 재료 피팅(다른 키) 실행 성공, raw 재료 키 피팅 계획은 거부.
8. S9 병합 고침 회귀 테스트(기준값 dynamic_e가 있을 때 충격 설계안이 카드 E를 씀).
9. 경로 안전: card_id·이름·재료 키에 `..`/구분자/절대 경로(`/etc/x`, `C:\x`, `\\server\share`)/드라이브 문자 → 거부, 라이브러리 루트 밖 쓰기 없음.
10. 층 규칙: `tests/unit/test_layering.py` 통과(domain에 IO 없음).

## 8. 구현 메모
계약이 비었거나 모호한 곳은 안전한 쪽으로 정했다(L1 구현).
- `MaterialCardLink`에 `mode`(value = 카드 mode, raw = `"card"`)를 더했다: domain의 `effective_material_modes`가 IO 없이 유효 모드를 내도록. `RawMaterialCard`에는 `name`(덱 주석 줄·Mock 오류 문구용)을 더했다.
- 값 카드는 판독·왕복 검사 뒤 재료 모델 `resolve`(범위·조합 검사)도 통과해야 한다. 못 하면 raw("재료 모델 범위·조합 밖"). 001 + 값 있는 ADD_EROSION은 raw(탄성 모드에 침식 없음), 024 + 전부 0인 ADD_EROSION은 `plastic`. (단계 27에서 바뀜: 001 + 값 있는 ADD_EROSION은 value mode `auto` — stage27 §1)
- ADD_EROSION의 NUMFIP·NCS는 0/빈 칸/1(기본값, 인코더가 1.0을 씀)이면 버리는 칸으로 보지 않는다. 같은 MID의 다른 `*MAT_ADD_*`, ADD_EROSION 2개 이상은 rejected.
- 곡선·표는 명시적 `*DEFINE_CURVE(_TITLE)`·`*DEFINE_TABLE(_TITLE)`만 지원(그 밖 `*DEFINE_*` 참조는 rejected). 표 곡선 칸이 모두 비면 표 뒤에 이어지는 곡선을 표의 곡선으로 본다. 곡선·표가 99개를 넘으면 rejected(ID 규칙 j ≤ 99).
- `card.k` 정규화: UTF-8 → CP949 → Latin-1 순으로 읽고, CRLF/CR → LF, 줄 끝 공백 제거, 블록 안 빈 줄(데이터 카드)은 보존. 덱에 쓸 때 `$# matfit-hr` 줄도 버린다(옛 MID 기준).
- 덱 곡선·표 ID 전체 유일 검사는 원본 카드가 있는 덱에서만 한다(예전 덱 바이트·동작 불변): `material.k` 안 중복 + 굽힘 `model.k`, CHIT `rig_fixed.k`·`model.k`·`case.k`와 겹침.
- 다시 가져온 카드가 숨김이면 다시 보이게 한다(이름·메모 유지). 적용할 때 프로젝트 사본 `card.json`은 매번 새로 쓰고(표시 필드), `card.k`는 sha가 다를 때만 쓴다. 적용 대상 재료 키는 어느 PKG 층(가져온 모델 연결 포함)에 있어야 하고, 해제는 연결이 없어도 오류 아님(멱등).
- S9는 이번에 병합만 고쳤다(§5). S9의 재료 모드는 아직 `material_modes`(카드 연결 무시) — V1에서 정한다.
- 리뷰 반영(L1 후속):
  - 모르는 키워드 규칙을 "남는 곡선"에서 "파일에 `*INCLUDE*`·`*DEFINE_*`가 하나라도"로 넓혔다(곡선·표 말고 좌표계·함수 참조도 같은 위험이라 `*DEFINE_*` 전체). `RAW_CURVE_FIELDS`에 `*MAT_024_LOG_INTERPOLATION`(긴 이름 포함)을 더했다. `_2D`·`_STOCHASTIC`·`_MIDFAIL`은 카드 배치를 확인하지 않아 모르는 키워드로 둔다. 024 카드 2의 6번째 칸(LCF, 파손 변형률 곡선·표)도 곡선 칸으로 본다(0이면 영향 없음, 값이 있으면 묶어서 ID를 바꾸거나 파일에 없으면 거부).
  - `*MAT_002` AOPT < 0(좌표계 ID)은 거부. 표에 올린 다른 키워드(001·024 계열·JH1)에는 좌표계·다른 키워드 ID 칸이 없다.
  - card.json 판정 필드(kind·mode·values·hint·curves·키워드·원본 MID)는 `card.k`(sha 확인)에서 다시 판독할 수 있는 캐시로 본다: 읽을 때 형식(이름 `^[a-z0-9_]+$`, 유한 실수, kind별 mode, 양의 곡선 ID)을 확인하고, 적용(`card_files`) 때 `card.k`를 다시 판독(+ 재료 모델 검사)해 같아야 기준값에 넣는다. 적용 때 파라미터 이름이 재료 모델 파라미터인지도 본다. 어긋나면 INVALID_STATE "재료카드 라이브러리 card.json 손상: 다시 가져오기". 같은 파일을 다시 가져오면 판정 필드를 고쳐 쓴다(이름·메모·가져온 시각 유지). 프로젝트 사본 card.json은 형식만 확인한다(적용 때 검사한 라이브러리 바이트를 복사한 것, 손상이면 "재료카드 사본 손상: 다시 적용").
  - 라이브러리 폴더가 이미 있으면 `card.k`를 덮어쓰지 않는다: 있는 `card.k`의 sha256 또는 card.json의 sha256(card.json이 형식 오류여도 읽히는 sha256 칸)이 새 내용과 다르면 INVALID_STATE(접두 충돌, "덮어쓰기 거부"). 같은 내용의 `card.k`가 빠졌을 때만 다시 쓴다.
  - 원본 카드 곡선 ID 상한: CHIT 층 MID = `recipe.ids.mid` 기저 + j(`card_context_for`, mid_range = 기저..기저+99). 기저는 0(자동) → 9_000_001, rig ID와 겹치면 rig 최대 위 다음 1_000_000 배수 + 1, 사용자 지정은 i10(9_999_999_999)까지(`chit_mesh.resolve_ids`). 기본 기저의 곡선 ID는 908_100_101..908_110_099로 int32 안이다. 층 MID가 약 21_393_835를 넘으면 `raw_curve_id`가 CARD_INVALID("MID 기저를 낮춰야 한다"). 덱 안 다른 곡선·표 ID와의 충돌은 그대로 `check_curve_ids`가 본다.
  - 카드 이름은 드라이브 문자 접두(`C:`)도 거부한다(가져오기 기본 이름은 `C_`로 바꾼다). 이름 안의 `:`는 허용.
- 이슈 #75 본문은 삭제돼(HTTP 410) 읽지 못했다. 형식은 이 계약 §2 설명대로 합성 카드로 시험한다.

## 9. 화면(L2) — 2026-12-15 사용자 "CLI만은 별로" → GUI 추가
목업: project-files `shots/material-verify/45b~45d`(최종, 전체 구조도 45a). 필수 버튼만 둔다(사용성 우선). 가상검증 화면(4·5·6번 하위 탭 [최적화 | 가상검증] 개편, 4번 이름 '해석 계획', '단독 Stage 실행' 탭 → 버튼)은 V1·V2에서 한다. L2는 4·5·6번 탭 구조를 바꾸지 않는다.

### 9.1 1. 환경 → 하위 탭 "재료카드 라이브러리"(45b)
- 새 파일 `ui/pages/material_cards_page.py`의 `MaterialCardsPanel(app)`. `app.material_cards`가 None이면 탭은 있되 비활성 + 이유 문구.
- 위 줄: **[.k 가져오기…]**(주 버튼), 검색 칸(이름·키워드, 입력 즉시 거름), 종류 콤보(전체/값 카드/원본 카드), "숨긴 카드 보기" 체크.
- 표 열: 이름 | 키워드 | 종류(값 카드·탄성/이선형/경화식 · 원본 카드 칩) | 출처(`파일 (MID n)` 또는 승인 실행) | 가져온 날 | 이 프로젝트에서 쓰는 재료 키(`manifest.material_cards`에서 같은 card_id, edited면 "(수정됨)"). 비면 안내 문구.
- 오른쪽 상세(행 선택): 이름(편집 칸, Enter/포커스 아웃에 `rename`), 종류 칩, 정보 표(키워드 원문, 원본 MID·함께 보관한 곡선/표, 단위계, 출처·가져온 날·card_id), 쓰임 칩(값 카드 "최적화: 초기값·피팅 가능" / 원본 카드 "최적화: 고정 재료(피팅 불가)"), 판정 근거(reasons), 값 카드면 값 표(파라미터 이름·단위는 재료 모델 ParameterSpec), 원본 카드가 곡선(LCSS 등)을 가지면 첫 곡선 미리보기 그래프, 카드 본문 읽기 전용(고정폭 글꼴, 길면 스크롤), 메모 칸(`set_notes`), **[숨기기]/[다시 보이기]**.
- 삭제 버튼은 없다(숨기기만, 계약 §1).

### 9.2 가져오기 창 `CardImportDialog`(45c)
- [.k 가져오기…] → 파일 고르기(`*.k *.key *.dyn`, 모든 파일) → 창. 맨 위 파일 경로 + [다른 파일…], 카드 단위계 콤보(기본 `ton-mm-s-N-MPa`; 다른 값을 고르면 모든 행 비활성 + "이 프로그램 단위계만 가져옵니다").
- 표: 체크 | MID | 키워드 | 제목(없으면 `$HMNAME` 이름) | 함께 묶는 것 | 판정 칩(값 카드·종류 / 원본 카드 / 이미 있음 = <이름> / 가져올 수 없음: 이유 요약) | 라이브러리 이름(편집 가능, 기본값 = 미리보기 기본 이름). 가져올 수 있는 행은 기본 체크, 이미 있음·불가 행은 체크 비활성. 판정 근거 전체는 툴팁.
- 아래: "n개 가져옴 · m개 건너뜀 · k개 불가" 요약, [취소], **[가져오기 (n개)]**(n=0이면 비활성). 끝나면 목록을 새로 읽고 첫 새 항목을 고른다. 오류는 창 안 문구로(모달 경고 창 금지).

### 9.3 2. 모델 → PKG 재료 물성 표 '재료카드' 칸(45d)
- `MaterialTable`에 재료 키 다음 열 "재료카드"를 둔다. 칸 글자 = "직접 입력" 또는 "<카드 이름>" + 종류(값/원본) + edited면 "수정됨"(주황). 칸을 누르면(클릭) 그 재료 키의 `CardPickDialog`.
- `CardPickDialog`: 검색 칸, 목록(이름|키워드|종류, 숨긴 카드 제외), [라이브러리 열기], 고른 카드 한 줄 설명(원본이면 "값 칸이 잠기고 덱에 원본(MID·곡선 ID만 바꿈)이 들어갑니다. 최적화에서는 고정 재료"), [직접 입력으로](연결 해제), [취소], **[적용]**.
- 2026-12-15 사용자 결정 B안: 라이브러리 관리(.k 가져오기·목록·미리보기·이름·메모·숨기기)는 1. 환경 › 재료카드 라이브러리 한 곳에서만 한다. 이 창은 재료 키별 기본 카드 **할당만** 하고(최적화는 이 카드에서 출발) 가져오기 버튼·경로가 없다. [라이브러리 열기]는 아무것도 적용하지 않고 창을 닫은 뒤 1. 환경 › 재료카드 라이브러리 하위 탭으로 간다(신호: 창 `library_requested` → `ModelPage.card_library_requested` → `MainWindow.open_card_library` → `EnvPage.show_material_cards`). 페이지를 다시 만들지 않아 PKG 표의 저장 전 편집은 남는다. 빈 목록 문구 "라이브러리에 카드가 없습니다. [라이브러리 열기]에서 .k를 가져오세요." 설계안별로 카드를 바꿔 끼우는 것은 4 › 가상검증(V 단계)에서 한다.
- [적용]은 **표만 바꾸고 PKG 미저장 상태로 둔다**(지금 기준값 편집과 같은 규칙). 값 카드: 그 재료 행 값을 카드 값으로 채운다(카드에 없는 칸은 비움 = 교체 규칙), 층 표에서 그 재료 키 층들의 재료 모델을 카드 mode로 바꾼다(`PackageEditor`의 기존 모드 설정 경로 사용). 원본 카드: 행의 값 칸을 잠그고 "카드 원본 사용 · <키워드>"를 보이며, 모델 열 "원본 카드"(층 표 모드는 그대로 두되 그 재료 층의 모드 칸 툴팁 "재료카드 연결: 카드가 모델을 정함").
- 값 카드 행을 고치면 카드 값과 다를 때 바로 "수정됨" 표시(같게 되돌리면 사라짐).
- [PKG 저장]: 바뀐 연결마다 먼저 `apply_material_card`/`clear_material_card`를 부른 뒤, 지금처럼 값·범위·한계를 저장한다. 원본 카드 행은 `values()`에서 빠진다(값 쓰기 거부 규칙). 적용이 실패하면(카드 없음 등) 저장을 멈추고 이유 문구.
- 탐색 범위 표: 원본 카드 재료의 행은 숨기고 회색 한 줄 "<키>.* — 원본 카드 고정: 탐색 대상 아님"을 둔다. 값 카드 재료는 지금 규칙 그대로(초기값 = 카드 값).
- 연결이 없는 예전 프로젝트: 새 열에 "직접 입력"만 보이고 저장·값 동작은 지금과 같다.

### 9.4 6. 결과·리포트의 '라이브러리' 하위 탭
- 프로젝트별 S9용 라이브러리라 V2까지 둔다(V2에서 없어지고 설계안 비교는 4 › 가상검증으로 간다). 이름을 "설계안 비교 카드"로 바꾸고 위에 한 줄 "전역 재료카드 라이브러리는 1. 환경 › 재료카드 라이브러리"를 둔다(같은 이름 두 곳 혼동 방지).

### 9.5 화면 시험·캡처
- UI 시험(offscreen): 1번 하위 탭 존재·비활성 상태, 가져오기 창 행 상태(값/원본/이미 있음/불가·단위계 바꿈), 가져오기 후 목록·이름 바꾸기·메모·숨기기, PKG 표 값 카드 적용 → 값 채움·층 모드·미저장 → 저장 → manifest 연결·기준값 교체, 원본 카드 적용 → 잠금·범위 행·저장, 연결 해제, 수정됨 표시, 예전 프로젝트 표 동작 불변(기존 UI 시험 통과).
- 1280×720(노트북)에서 표·상세가 잘리지 않게(스크롤 허용).
- 캡처(저장소에 넣지 않음): 1번 라이브러리 탭, 가져오기 창, PKG 표 + 고르기 창, 원본 카드 연결 행 + 탐색 범위.

### 9.6 §9 보완(L2 구현에서 정한 것)
- [PKG 저장] 순서: 패키지 저장 → 표 값·범위·한계 검사 → 적용할 카드 전부 검사 → 연결 변경(`apply`/`clear_material_card`, 적용은 저장된 PKG에 재료 키가 있어야 함) → 기준값 → 범위·한계. 적용이 실패하면 거기서 멈추고 이유 문구(앞서 저장한 패키지 형상은 남음 — 기존 부분 저장과 같음).
- 사용자 지정 탐색 범위·한계는 적용 뒤에도 남는다(§3). 카드 값이 범위 밖이면 저장이 "탐색 범위" 문구로 멈추고, 사용자가 범위를 고치거나 비운다. 원본 카드 재료의 저장된 범위·한계는 그대로 둔다(연결을 풀면 다시 쓴다).
- 연결된 값 카드 행은 카드 mode를 쓰고 기본값(이탤릭)을 채우지 않는다. 칸 글을 그대로 두면 카드 값을 표시 반올림 없이 정확히 저장한다.
- 저장 전 적용한 카드를 [직접 입력으로] 풀면 저장본 값으로 돌아가고, 저장된 연결을 풀면 지금 칸 값을 그대로 둔다.
- 연결 변경을 쓰기 전에 적용할 카드를 모두 검사한다(`check_material_card` = apply의 쓰기 전 검사). 하나라도 실패하면 연결·기준값·범위를 하나도 쓰지 않고 "<재료 키>: 재료카드 <이름> — <짧은 이유>" 문구(오류 코드·ID 없음, 이름을 모르면 ID). 그래도 쓰는 도중 실패하면 표의 저장 상태(연결·기준값)를 프로젝트에서 다시 읽는다(편집·저장 전 적용은 남음).
- 저장 전 적용한 값 카드를 [직접 입력으로] 풀면 층 표 재료 모델을 그 재료의 첫 [적용] 직전 모드(층별)로 되돌린다. 다른 카드로 바꿔 끼워도 되돌릴 곳은 첫 모드, [PKG 저장] 뒤에는 기억을 비운다(저장된 연결을 풀면 층 모드는 그대로).
- 1. 환경 라이브러리의 변경(`MaterialCardsPanel.changed`: 이름·숨김·가져오기)은 `MainWindow`가 `ModelPage.refresh_card_names`로 이어 PKG 표의 카드 이름만 바꾼다(값·저장 전 적용 그대로). 표의 카드 이름은 라이브러리 이름이 우선(없으면 프로젝트 사본 이름).
- '재료카드' 열은 논리상 마지막 열이고 화면에서 재료 키 다음으로 옮겨 보인다(기존 열 번호·시험 불변).
- 라이브러리 표: 출처는 `파일 (MID n)`만(L1에 승인 실행 출처 없음), 가져온 날은 `MM-DD`(전체 시각은 툴팁). 카드 단위계 콤보는 4개(이 프로그램 단위계 + 다른 3개). 숨긴 카드와 같은 내용은 "이미 있음 = <이름> (숨김)"으로 건너뛴다.
- 곡선 미리보기는 카드의 점을 그대로 그린다(SFA·OFFA 미적용, 축 이름 일반). 이를 위해 응용 계층 `card_curves(text)`(곡선·표 블록 읽기, 표시 전용)를 더했다.
- 목업의 '가상검증' 열·칩은 V1에서 넣는다. 6번 탭 이름과 함께 그 카드 제목도 "설계안 비교 카드(이 프로젝트)"로 바꿨다.
- 이름 편집 칸은 `rename` 대신 같은 동작의 `set_name`(§9.1 보완)을 부른다: UI의 `.rename` 호출은 `test_module_independence`의 파일 쓰기 검사에 걸린다. 열 최대 폭은 `theme.Table(max_widths=…)`(선택 인자, 기존 표 불변).
