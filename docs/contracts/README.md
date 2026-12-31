# 구현 계약 — 공통 규칙

설계 원문: [ARCHITECTURE.md](../ARCHITECTURE.md)(§3~§7, §9, §11 확정 결정), [SCENARIOS.md](../SCENARIOS.md)(S1~S9, §4). 계획: [PLAN.md](../PLAN.md). 이 폴더의 단계 문서는 구현자가 따를 **공개 이름·시그니처·판정 규칙·필수 테스트**를 정한다. 문서에 없는 내부 함수는 자유롭게 둔다. 이름은 설계서 DTO·메서드를 그대로 쓴다.

| 단계 | 문서 | 범위 |
| --- | --- | --- |
| 1 | [stage1-domain.md](stage1-domain.md) | 단위·해시·오류, 곡선·밴드·CoV·QC·특징량, 재료·Lock, 평가·순위·게이트 |
| 2 | [stage2-mesh.md](stage2-mesh.md) | 시험 정의 플러그인, 지그 프로필, 형상, 정렬 Hexa 메쉬와 검사 |
| 3 | [stage3-run.md](stage3-run.md) | Registry·bootstrap, 레시피 v1, 컴파일러, LHS, Mock 솔버, RunStore, RunService, worker |
| 4 | [stage4-publish.md](stage4-publish.md) | LS-DYNA 덱·카드·출력·프로세스 실행기, 승인, 리포트, 카드 발행, 아카이브 |
| 5 | [stage5-library.md](stage5-library.md) | 물성 라이브러리, MatNexus 오프라인 포트, 설계안 비교(S9) |
| 6 | [stage6-ui-cli.md](stage6-ui-cli.md) | CLI, PySide6 UI·이벤트 브리지, PyInstaller onefile spec, InnoSetup 초안 |
| 10 | [stage10-scatter.md](stage10-scatter.md) | 반복 시험 산포 분석: 특징량 분포 맞춤, 분위 대표 커브, 대표 케이스 |
| 11 | [stage11-gpu.md](stage11-gpu.md) | GPU Dyna 실행 프로필, CSV 결과 판독, 확정 카드 LS-DYNA 검증 |
| 12 | [stage12-hardening.md](stage12-hardening.md) | 경화 곡선 계수(Swift·HS·조합) 최적화, MAT_024 LCSS 곡선 카드·CSV |
| 13 | [stage13-bend-recipe.md](stage13-bend-recipe.md) | 굽힘(3점·4점) 시험 레시피 확정(불변 스냅샷·케이스 연결·조건 변경 검사) |
| 14 | [stage14-search-bounds.md](stage14-search-bounds.md) | 초기값 기준 자동 탐색 범위, 사용자 지정, 초기점 평가, 계획·리포트 기록 |
| 15 | [stage15-recenter.md](stage15-recenter.md) | adaptive_lhs@3: 초기점 지표비로 DOE 전 재중심(확인 평가·ρ 판정·5배 멈춤), SRSM 패닝·진동 감쇠, 모니터 "탐색 범위" |
| 16 | [stage16-blocks.md](stage16-blocks.md) | 다단 블록(복합재) PKG: 데이터·검사·해시, 3점·4점굽힘 블록 형상·메쉬·TIED·덱(PR A) |
| 16b | [stage16b-chit-blocks.md](stage16b-chit-blocks.md) | 다단 블록 PKG 소형충격(CHIT): 조립·팁 간격·후면 홈 깊이·블록 TIED·덱·Mock(PR B) |
| 16c | [stage16c-pkg-ui.md](stage16c-pkg-ui.md) | 다단 블록 PKG 화면: PKG 탭 블록 표·층 표·실시간 검사·미리보기, 시험 패널 블록 단면·검사 라벨·경고(PR C) |
| 17 | [stage17-search-limits.md](stage17-search-limits.md) | 사용자 절대 한계(탐색 상·하한 제약): 유효 한계 = 모델 ∩ 사용자, 모든 최적화기 hard 경계, PKG 표 절대 하한·상한 칸 |
| 17 B | [stage17-continue.md](stage17-continue.md) | 추가 탐색: 끝난 실행의 최선점 중심 새 범위(가장자리 이동·안쪽 좁힘·한계 막힘), 앞 Stage 결과·Lock 가져옴, c0001 이전 평가 재사용, 모니터 [추가 탐색…] |
| 18 | [stage18-material-cards.md](stage18-material-cards.md) | 재료카드 라이브러리(전역): .k 분해 가져오기·값/원본 카드 판정, PKG 재료 적용(키 값 교체), 원본 카드 덱(MID·곡선 ID 바꿈), CLI |
| 18 B | [stage18-recipe-combos.md](stage18-recipe-combos.md) | 시험 레시피(방법)·PKG 분리, N:M 조합 확정·상태·자동 연결(D1), 마찰(D2), v1→v2 변환(D3) |
| 18 E | [stage18e-recipe-split-ui.md](stage18e-recipe-split-ui.md) | 분리 화면(E): PKG 고르기·복사(E0), 방법 줄·적용 PKG·조합 현황 탭, 조건·PKG 하중 표, 3단계 조합 상태·4단계 PKG 거름 |
| 18 D | [stage18d3-v1-migration.md](stage18d3-v1-migration.md) | v1→v2 한 번 변환(복사본·legacy_v1·조합 재확정·원본 불변), schema 2·MIGRATION_REQUIRED, 옛 시험 레시피 API·화면 삭제(D3a·D3b) |
| 19 | [stage19-virtual-verify.md](stage19-virtual-verify.md) | 가상검증 백엔드(V1): 설계안(PKG + 재료 키별 카드 바꿔 끼우기) × 케이스, 확정 조합 칸만 실행·제외 사유, 실행 모드 verify(같은 RunService·분리 worker·실패 칸만 재개), 결과 파일·조회 API |
| 19 B | [stage19b-verify-ui.md](stage19b-verify-ui.md) | 가상검증 화면(V2): '4. 해석 계획', 4·5·6번 하위 탭 [최적화 \| 가상검증] 연동, 설계안·설계안별 카드 덮어쓰기·케이스·실행(45f), 진행 격자·잡 로그(45g), 결과 표·겹친 곡선(45h), [선택 Stage만 실행], 6번 옛 하위 탭 삭제, 격자 표시 수정(V2a) · 재료카드 라이브러리에 등록·가상검증 리포트(V2b) |
| 20 | [stage20-agent-tools.md](stage20-agent-tools.md) | 에이전트 도구(MCP): 도구 계층·등급·봉투·감사 로그, 결과 요약(digest·플래그), `matfit tools` CLI(A1), 쓰기 도구·정책(A2), `matfit mcp` 서버·하위 호환(A3) |
| 21 | [stage21-remote-gateway.md](stage21-remote-gateway.md) | 원격 HPC 게이트웨이 실행기(SLURM, REST 업로드·제출·폴링·결과), 토큰 보관, 재시작 시 원격 잡 다시 붙잡기 |
| 23 | [stage23-ui-terms.md](stage23-ui-terms.md) | 화면·메시지·리포트·MCP 문구의 개발 용어를 쉬운 말로(표시만, 저장 값·코드 불변), 공용 표시 이름 `domain/labels.py` |
| 22 | [stage22-material-knowledge.md](stage22-material-knowledge.md) | 재료 지식: 계열 카탈로그(기본 < 팀 < 사용자)·물리 타당성 가드(Lock·승인·발행)·카탈로그 탐색 한계(K1), 재료 추천(K2), 변수 선택(K3), 피팅 이력(K4), 에이전트 도구(K5) |
| 23 | [stage23-remote-watchdog.md](stage23-remote-watchdog.md) | 원격 HPC 잡 전달 감시자: 등록 확인(3분·연속 부재)·안전한 재제출(옛 잡 취소, 최대 2회)·진척·회로 차단·POST 전 기록 |
| 24 | [stage24-help.md](stage24-help.md) | 도움말 메뉴(간단 사용 가이드·기능 설명·업데이트 이력)와 말풍선 설명: 설명 자료 `resources/help/*.yaml`, 자리 이름 규칙, 새 버튼·변경 이력을 함께 적는 규칙 |
| 25 | [stage25-recipe-library.md](stage25-recipe-library.md) | 시험 레시피 라이브러리(전역): 조건만 버전으로 저장, 기본 레시피 5개, 불러오기·등록(갱신)·새 버전 바꾸기, 시험기 설정 맞춤, 종류별 어댑터 |
| 26 | [stage26-tape-cohesive.md](stage26-tape-cohesive.md) | 테이프 cohesive 재료(T1): `plastic_erosion@1`의 `cohesive` 모드(`coh_*`)·`*MAT_240` 카드·점착제 공개 값·요소 1개 확인 덱(`matfit cohesive deck`·`compare`) |
| 27 | [stage27-elastic-erosion-card.md](stage27-elastic-erosion-card.md) | 탄성 + 침식 재료카드(`*MAT_001` + 값 있는 `*MAT_ADD_EROSION`)를 값 카드(mode `auto`)로: 등록·가져오기한 피팅 결과를 PKG에 적용하면 다음 최적화 초기값, 라이브러리 예전 원본 항목은 읽을 때 다시 판정(쓰기 없음), 원본으로 연결한 프로젝트는 다시 적용 전까지 불변 |
| 27 | [stage27-tape-static.md](stage27-tape-static.md) | 테이프 정적 시험 DCB·ENF(T2): 시편·지그·메쉬·LS-DYNA 덱, 1차원 보 계산기(정할 수 있는 계수·초기값), 흡수 에너지 지표(A부) · 시편 설계 탭·시험 레시피·MCP 연결(B부, 다른 PR 병합 뒤) |
| 27 B | [stage27b-coupon-tab.md](stage27b-coupon-tab.md) | 시편 설계 탭(T2-1): 테이프 시편(DCB·ENF) 저장·편집 화면, PKG와 전환, 시험과 시편의 짝 검사, 점착 요소 재료 칸, 에이전트 `package_get`·`package_patch` |
| 27 C | [stage27c-tape-tab.md](stage27c-tape-tab.md) | 테이프 정적 탭(T2-2): 시험 종류 `tape.static@1`, 시험 레시피(지그·마찰·메쉬 × 시편) 확정, 덱·Mock·지표 연결, 정할 수 있는 변수 알림과 [초기값 추정], 템플릿·라이브러리, 에이전트 `method_get`·`method_patch`·`case_add` |
| 28 | [stage28-tape-impact.md](stage28-tape-impact.md) | 테이프 고속 시험(T3, 듀폰 지그 두께 방향): 시험 종류 `tape.impact@1`, 프레임 시편(테이프 테두리·창판), 소형충격 시험기 위의 받침과 듀폰 지그 판 하나(원형·사각 구멍, 치수·오프셋), 구멍 메쉬, 덱·계산기·판정, 정적 → 고속 두 단계 피팅(PR A), 화면·도구·라이브러리·템플릿(PR B) |
| 29 | [stage29-compression.md](stage29-compression.md) | 압축 시험: 시험 종류 `compression.static@1`, 위·아래 강체 평판(마찰)·덱·Mock·지표(C1), 시편 설계 탭 [압축 시편](원기둥·직육면체·원뿔대, C2), 압축 탭·템플릿·라이브러리·도움말·에이전트(C3), 가져온 상세 모델(.k) 압축(C4, T3 병합 뒤) |
| 31 | [stage31-matnexus.md](stage31-matnexus.md) | MatNexus(사내 물성 DB)에서 LS-DYNA 재료카드 찾기·받기·등록: 서버 호출, 접속 정보, 받은 카드 확인(단위계·빠짐없음), 출처 보관, 화면 |
| 32 | [stage32-matnexus-curves.md](stage32-matnexus-curves.md) | MatNexus에서 시험 데이터 가져오기: 시험 찾기, 채널 고르기(차원·단위), 점 수 한도와 줄인 곡선, 출처를 적은 표 파일, 3번 탭의 창 |
| 33 | [stage33-specimen-load.md](stage33-specimen-load.md) | 소재에 가해진 하중: 시편에 닿은 면의 접촉력을 최적 후보의 해석 결과에서 읽어 센서 하중과 나란히 리포트에 그리고 CSV로 저장(덱·레시피·피팅 목표는 그대로) |
| 34 | [stage34-overmold.md](stage34-overmold.md) | 오버몰드: 기판 위 다이를 감싸는 n자 몰딩 블록 — 두께 기준, 검사, 한 격자(절점 공유)와 TIED, 후면 받침, 가상 솔버, 시편 설계 화면 |
| 35 | [stage35-direct-mount.md](stage35-direct-mount.md) | 소형충격 직접 부착: 지그·PCB 없이 패키지를 시험기 충격면에 놓는 하중 조건, 충격면 연결(TIED / 접촉만), 뒤집은 후면, 접촉 번호 |
| 36 | [stage36-fill-slots.md](stage36-fill-slots.md) | 동시 해석 칸 비우지 않기: 계획에 '한 회차의 해석 수'가 없는 피팅 단계는 다음 결과 없이 낼 수 있는 후보를 한 번에 받아 해석 하나가 끝나면 바로 다음을 넣음(결과 바이트 불변), 5번 탭 '대기 N개' |
| 37 | [stage37-shared-slots.md](stage37-shared-slots.md) | 실행 여러 개 함께 돌리기: PC 전체 공유 동시 해석 자리(솔버 실행 설정마다, 로컬 데이터 폴더 job_slots.sqlite3), worker가 실행 중 칸이 남으면 다음 대기 실행을 보조 프로세스(worker --once)로 |
| 38 | [stage38-bend-goals.md](stage38-bend-goals.md) | 3점·4점굽힘 '맞출 목표'(기울기만·기울기와 강도·파손까지): 첫 파손 전까지만 견주기, 실행 전·후 제안, 이미 푼 후보로 다시 고르기(새 해석 0회), 층별 강도 단면 계산, 에이전트 `goal`(TOOLSET 0.17.0) |
| 39 | [stage39-brittle-material.md](stage39-brittle-material.md) | 취성 재료 모델 '탄성+파단(취성)'(`brittle`): 소성 없이 인장 파단응력에서 요소 삭제, 모드가 쓰는 파라미터 규칙 한곳, 굽힘 단계에서 강도 찾기 |
| 40 | [stage40-specimen-library.md](stage40-specimen-library.md) | 시편 라이브러리(전역): PKG(가져온 .k 포함)·테이프·압축 시편의 형상과 재료 이름·초기값을 버전으로 저장, 기본 시편 8개, 불러오기(재료 이름이 겹칠 때 규칙)·등록(갱신)·새 버전 바꾸기. 저장소·창 틀은 단계 25와 공용 |
| 41 | [stage41-specimen-manage.md](stage41-specimen-manage.md) | PKG·시편(가져온 .k, 테이프, 압축 포함)의 ID 변경·복사·삭제: ID를 가리키는 곳을 모두 따라가게 하고 확정은 그대로, 쓰는 것을 보이고 지우기. 케이스 이름이 PKG·조건을 따라가는 규칙 |
| — | [pkg-mesh-size.md](pkg-mesh-size.md) | 패키지 메쉬 크기 조절: 굽힘 시험 레시피의 크기 칸(바꾼 값만 저장), 확정 해시·실행까지 잇는 길, 요소 수 어림과 경고 |
| — | [toe-compensation.md](toe-compensation.md) | 굽힘 시험 곡선의 처음 휜 구간(toe) 보정: 곡선마다 곧은 구간을 찾아 0점을 옮기는 계산, 등록·표시·저장 규칙 |
| — | [ball-layer.md](ball-layer.md) | 솔더 볼층 등가 재료 '볼층 등가(방향별)'(`ball_layer`): 솔더 본래 값과 채움 비율로 두께 방향·옆 방향 강성을 나눠 *MAT_002로, 볼 치수 계산 창, 되읽기 주석 |
| — | [ball-array.md](ball-array.md) | 볼 배열: 맨 아래 층을 볼 하나 = 요소 하나로(부피가 같은 사각 기둥, 같은 간격, 직사각형 마스킹 여러 개), 볼 TIED, 받침 높이와 양방향 접촉, 소형충격, 화면 |
| — | [bend-deck-elements.md](bend-deck-elements.md) | 굽힘 LS-DYNA 덱의 요소(ELFORM -1 기본, 1점 적분 + 아워글래스 제어 선택)·one-way 접촉과 옵션 카드 A·B·C·하중 속도 점검 |
| — | [test-kind.md](test-kind.md) | 시험 종류 설명서(TestKind): 시험 목록·이름·기본값·탭을 한곳에서, 새 시험 더하는 법 |

## 1. 레이어 위치와 import 규칙

패키지 루트 `src/ap_pkg_matfit/`. 규칙은 `tests/unit/test_layering.py`가 검사한다(설계서 §3).

| 위치 | 담는 것 | import 금지 |
| --- | --- | --- |
| `domain/` | 값 객체, 순수 계산(NumPy 허용), 시험·재료·최적화 Protocol | application, infrastructure, plugins, ui, bootstrap, PySide6, sqlite3, subprocess (디스크 IO도 금지) |
| `application/` | 서비스·유스케이스, `ports.py`(포트 Protocol과 포트 경계 DTO), 컴파일러, 파이프라인 | infrastructure, plugins, ui, bootstrap, PySide6, sqlite3, subprocess |
| `plugins/` | 시험 정의·재료 모델·최적화기 구현 | application, infrastructure, ui, PySide6 |
| `infrastructure/` | 파일·SQLite·프로세스·솔버 어댑터·렌더러 | ui, plugins, PySide6 |
| `ui/` | PySide6 화면, 이벤트 브리지 | (규칙 없음, 단 아래 §6 독립성) |
| `bootstrap.py` | 유일한 조립 지점: 구현 생성·등록 → `App` | — |
| `cli.py`, `worker.py` | 진입점. `bootstrap.build_app` 결과의 Application 서비스만 호출 | infrastructure·plugins 직접 import 금지 |

Application이 바깥을 부를 때는 `application/ports.py`의 Protocol만 쓴다. Infrastructure는 `application.ports`와 `domain`을 import해 구현한다.

## 2. 단위 (고정: `ton-mm-s-N-MPa`, 설계서 §11-4)

`domain/units.py`의 `REQUIRED_UNIT_SYSTEM`이 유일한 단위계다: **길이 mm, 시간 s, 힘 N, 응력·탄성계수 MPa, 밀도 t/mm³, 질량 t, 에너지 mJ(= N·mm), 속도 mm/s, 강성 N/mm, 충격량 N·s**. 변형률·포아송비는 무차원 `"-"`.

- 다른 단위는 입력 경계(`CurveImporter`, 프로젝트 JSON의 명시 단위) 한 곳에서 `domain.units.convert`로 바꾼다. 그 뒤 모든 DTO는 이 단위만 가진다.
- 검사 지점 세 곳: 곡선 파서(`CurveSeries.__post_init__`가 축 단위 검사), 메쉬(`MeshSpec.unit_system`), `DeckBuilder`/`MaterialEncoder`(`CardContext.unit_system`). `REQUIRED_UNIT_SYSTEM`과 다르면 `INVALID_INPUT`.
- 단위 문자열은 `domain/units.py` 상수만 쓴다(`"mm"`, `"s"`, `"N"`, `"MPa"`, `"t/mm^3"`, `"t"`, `"mJ"`, `"mm/s"`, `"N/mm"`, `"N*s"`, `"-"`).

## 3. 값 객체와 직렬화

- 전달 값은 `@dataclass(frozen=True, slots=True)`. 컬렉션 필드는 `tuple`. 매핑은 키 정렬된 `tuple[tuple[str, T], ...]`로 두고 조회 메서드(`get`, `as_dict`)를 제공한다. `dict`/`list` 필드 금지.
- NumPy 배열 필드는 `eq=False`로 두고 `__post_init__`에서 복사 후 `flags.writeable = False`.
- 외부 IO 경계는 `typing.Protocol`, 순수 계산은 모듈 함수. 쓰는 곳이 하나뿐인 계산은 클래스·Protocol로 감싸지 않는다.
- 열거형은 `enum.StrEnum`(값 = 직렬화 문자열).
- JSON 변환은 `domain/hashing.py`의 `to_jsonable(obj)` 하나만 쓴다: dataclass → 필드 dict, tuple → list, `StrEnum` → 값, `np.ndarray` → `tolist()`, `float('nan')`/`inf` → `None`, `Path` → 오류. 역변환은 각 DTO의 `from_json(data) -> Self` 클래스메서드.

## 4. ID·해시 규칙

| 대상 | 규칙 |
| --- | --- |
| 정규 JSON | `canonical_json(obj) -> bytes` = `json.dumps(to_jsonable(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")`. 프로젝트 전체에서 이 함수 하나만 쓴다. |
| 구조 해시 | `content_hash(obj) -> str` = SHA-256(`canonical_json(obj)`) 소문자 hex 64자. |
| 파일 해시 | `sha256_bytes(data) -> str`, 파일은 바이트 그대로. `ArtifactRef.sha256`. |
| 사용자 ID | 레시피·단계·케이스·시편·데이터셋·패키지·스터디·설계안: `^[a-z0-9][a-z0-9_-]{0,63}$` |
| 플러그인 참조 | `<id>@<version>`, `^[a-z0-9_.]+@[0-9]+$` (예 `bending.3point@1`, `plastic_erosion@1`, `lhs_search@1`, `lsdyna@1`, `mock@1`) |
| 재료 파라미터 키 | `<material>.<param>`, `^[a-z0-9_]+\.[a-z0-9_]+$` (예 `die.static_e`) |
| `run_id` | `run-<YYYYMMDDTHHMMSSZ>-<uuid4 hex 6자>` (유일성만 보장, 결과 해시에 넣지 않음) |
| `candidate_id` | 단계 안 제안 순번 `c<4자리>` (`c0001`) |
| `job_id` | `<run_id>.<stage_id>.<candidate_id>.<case_id>`. 폴더는 `runs/<run_id>/jobs/<stage_id>.<candidate_id>.<case_id>/attempt-<4자리>/`. S9는 `<study_id>.<variant_id>.<case_id>`. 가상검증(verify, 단계 19)은 `<run_id>.<variant_id>.<case_id>`, 폴더 `runs/<run_id>/jobs/<variant_id>.<case_id>/attempt-<4자리>/`, 잡 행 `stage_id = variant_id`·`candidate_id = None` |
| `model_id` | `m-<model fingerprint 앞 12자>` |
| `lock_id` | `lock-<static_hash 앞 16자>` |
| `dataset_id` | `ds-<정규화 곡선·메타 content_hash 앞 12자>` |
| `decision_id` | `dec-<YYYYMMDDTHHMMSSZ>-<content_hash 앞 8자>` |
| 물성 카드 ID | `mc-<card.k sha256 앞 12자>` |

결과 파일(`stage_result.json`, Lock, 평가)에는 시각·`run_id`를 넣지 않는다. 시각·실행 ID는 매니페스트·이벤트·DB에만 둔다. 그래야 결정적 재실행의 결과 해시가 같다.

## 5. 오류 코드

`domain/errors.py`: `ErrorCode(StrEnum)`, `Issue`, `MatfitError(Exception)`(필드 `code`, `message`, `retryable: bool`, `detail: tuple[tuple[str, str], ...]`, `issues: tuple[Issue, ...]`).

| 코드 | 재시도 | 쓰는 곳 |
| --- | --- | --- |
| `INVALID_INPUT` | 아니오 | 곡선·레시피·케이스·파라미터 검증 실패 |
| `NOT_FOUND` | 아니오 | 미등록 플러그인·프로필·케이스·실행·카드 |
| `REGISTRY_CONFLICT` | 아니오 | 같은 `id@version` 중복 등록 |
| `INVALID_STATE` | 아니오 | 상태상 허용되지 않는 요청(완료 실행 재개 등) |
| `MESH_INVALID` | 아니오 | 메쉬 검사 실패(gap·관통·Jacobian·ID·대칭) |
| `KEY_OVERLAP` | 아니오 | Lock 정적 키와 Stage 2 탐색 키 겹침 |
| `LOCK_MISMATCH` | 아니오 | Lock 해시·모델·스키마·단위 불일치, 덱 정적 필드 지문 불일치 |
| `HASH_MISMATCH` | 아니오 | 아티팩트·결과 해시 불일치 |
| `CARD_INVALID` | 아니오 | 카드 필드 폭·MID 범위·키워드 오류 |
| `LICENSE_UNAVAILABLE` | 예 | 라이선스 불가 → `waiting_license`, 프로필 주기 대기 후 최대 N회 재시도 |
| `SOLVER_TIMEOUT` | 예 | 잡 시간 초과 |
| `NUMERICAL_FAILURE` | 아니오 | 발산·오류 종료 → 후보 제약 위반 |
| `OUTPUT_MISSING` | 아니오 | 필수 채널·파일 누락 → 판정 불가 |
| `GATE_FAILED` | 아니오 | `stop` 게이트 |
| `APPROVAL_DENIED` | 아니오 | 승인 조건 미충족 |
| `STALE_WORKER` | 아니오 | 세대 번호 불일치 쓰기 |
| `OFFLINE_CACHE_MISS` | 아니오 | MatNexus 오프라인 캐시에 카드 없음 |
| `CANCELLED` | 아니오 | 취소로 중단된 잡/단계 |
| `MIGRATION_REQUIRED` | 아니오 | v1(schema 1) 프로젝트 — v2 복사본으로 변환해야 연다(CLI exit 5, 단계 18 D3) |
| `INTERNAL` | 아니오 | 분류되지 않은 예외(worker가 기록) |

## 6. 공용 모듈 / 모드별 계획 표 / 독립성

### 6.1 공용 모듈로 둘 계산 (모드 무관, 구현은 하나)

| 계산 | 위치 | 쓰는 모드 |
| --- | --- | --- |
| 정규 JSON·해시 | `domain/hashing.py` | 전부 |
| 보간·밴드·CoV·QC·5대 지표 `MetricSummary`·F–t 특징량·파손 판정 | `domain/curves.py` | 데이터 준비, Stage 1/2, 검증, S9 |
| 형상·정렬 Hexa 메쉬·검사 | `domain/geometry.py`, `domain/mesh.py` | model_only, Stage 1/2, 검증, S9 |
| 평가·순위·게이트 | `domain/objectives.py` (`evaluate`, `compare_rank`, `check_gate`) | Stage 1/2, 검증, S9(기준 관측이 있을 때 `evaluate`) |
| Lock 생성·병합·정적 해시 | `domain/materials.py` | Stage 1 확정, Stage 2, 승인 |
| 재료 인코더 | 솔버별 `MaterialEncoder` 하나(`lsdyna/material_cards.py`: `*MAT_024`/`*MAT_001` + `*MAT_ADD_EROSION`, Mock은 `mock.py`) | 해석 덱, `MatExporter`, 라이브러리 카드 판독 |
| 모델 조립 + 평가 실행기 | `application/evaluations.py`의 `ModelBuilder`, `EvaluationRunner` | model_only(`ModelBuilder`+`DeckBuilder`), Stage 1/2·검증(`pipeline.py`), S9(`VirtualTestService`) |

### 6.2 모드별 계획 표

모드 차이는 코드 분기가 아니라 `RunPlan.stages`의 `StagePlan` 행(stage3 문서)으로 표현한다. S9는 `DesignStudySpec`을 같은 형태의 행으로 바꿔 같은 실행기를 쓴다.

| 모드 | 진입 | `StagePlan.kind` | 입력 원천 | 대상(산출) | 재사용 정책 |
| --- | --- | --- | --- | --- | --- |
| Stage 1 | `RunService.submit(mode="recipe")` | `fit` | F–δ `ObservationSet`, 기준 `ParameterSet` + 탐색 키 | `results/stage1/`, `locked_material.json` | 모델: fingerprint 일치 재사용. 잡: `job_id`+입력 지문 일치하는 `finished` 재사용 |
| Stage 2 | 같음 | `fit` + `lock_source` | Lock(내부 단계 출력 또는 `project:` 참조) + 동적 키, F–t `ObservationSet` | `results/stage2/` | 위와 같음 + Lock `static_hash` 일치 필수 |
| 독립 검증 | 레시피 `validation` | `validate` | 최종 병합 `ParameterSet`, `ComparisonSet` 케이스 | `results/validation/` | 잡 재사용 규칙 같음. 피팅 케이스와 겹치면 컴파일 오류 |
| model_only | `RunService.submit(mode="model_only")` | `model` | 기준 `ParameterSet` | `models/<model_id>/`(메쉬 요약·기준 덱) | 솔버 잡·최적화 없음 |
| S9 비교 | `VirtualTestService.run_comparison` | `compare` | `MaterialCardRecord` → 설계안별 `ParameterSet` | `design_studies/<study_id>/results/<variant_id>/` | 재사용 없음(v1), 설계안 실패 격리 |
| 가상검증(verify) | `VerifyService.submit`(단계 19) | 없음(`VerifyPlan.cells`: 설계안 × 케이스 칸) | 설계안별 기준값 + 재료카드(PKG 기본 + 덮어쓰기), 확정 조합, 시험 데이터(있으면) | `runs/<run_id>/verify/`(칸·곡선·`result.json`·`metrics.csv`) | 잡: `job_id`+입력 지문 일치하는 `finished` 재사용(재개 = 실패·취소·미실행 칸만), 칸 실패 격리, 승인·발행 없음 |

### 6.3 독립성 (import 금지 대상, stage3에서 `tests/unit/test_module_independence.py`로 검사)

- `application/virtual_test_service.py` ↛ `application/pipeline.py`, 그 반대도 금지. 둘은 `application/evaluations.py`만 공유한다.
- `application/verify_plan.py`·`verify_run.py`·`verify_service.py` ↛ `application/virtual_test_service.py`·`application/pipeline.py`. `pipeline.py`는 그중 `verify_run.py`만 import한다. `virtual_test_service.py` ↛ `verify_*`(단계 19).
- `plugins/test_types/*` 서로 import 금지. `plugins/materials/*`, `plugins/optimizers/*`도 같은 종류끼리 금지.
- `infrastructure/solvers/mock.py` ↔ `infrastructure/solvers/lsdyna/*` 상호 import 금지.
- `ui/*`(단 `ui/__main__.py` 제외) ↛ `bootstrap`, `infrastructure`, `plugins`. `ui/__main__.py`, `cli.py`, `worker.py`만 `bootstrap`을 import한다.
- `domain/*` 안에서 `objectives.py` ↛ `mesh.py`/`geometry.py` (평가는 메쉬를 모른다).

## 7. 테스트 위치와 결정성

- `tests/unit/` 순수 단위(파일 IO는 `tmp_path`만), `tests/integration/` 임시 프로젝트 + 실제 파일·SQLite + Mock 솔버, `tests/ui/` PySide6 offscreen, `tests/fixtures/` 작은 고정 자료(golden 덱, rcforc/rbdout 샘플, 가짜 솔버 스크립트, 프로젝트 생성 헬퍼).
- 실행 명령은 저장소 루트에서 `.venv\Scripts\python.exe -m pytest ...`. 각 단계 완료 기준은 해당 단계 명령 + 이전 단계 전체 + `tests/unit/test_layering.py` 통과.
- **seed 규칙**: 전역 `np.random`·`random` 사용 금지. 난수는 `np.random.default_rng(seed)` 인스턴스만. 단계 seed = `derive_seed(recipe.seed, stage_id)` = `int(sha256(f"{seed}:{stage_id}").hexdigest()[:16], 16) % 2**32` (`domain/hashing.py`). Mock 솔버는 난수 없는 순수 함수. 결과 계산에 현재 시각을 쓰지 않는다. 시각은 `Clock` 포트(`now_utc() -> str`, ISO-8601 `Z`)로 주입한다.
- 시간 의존 동작(라이선스 대기, 폴링, heartbeat)은 `Clock`과 `sleep: Callable[[float], None]`을 주입받아 테스트에서 가짜 시계로 검증한다. 실제 대기 금지.
- Python 3.11 x64 고정(설계서 §11-9): 3.12 전용 문법(`type` 별칭문, PEP 695 제네릭) 금지. `typing.Self`, `enum.StrEnum`은 3.11에서 허용.
- 합성 곡선(`CurveSeries.synthetic=True`)은 모든 실행 프로필에서 컴파일을 통과한다. `ExecutionProfile.synthetic_allowed=False`(실제 솔버)이면 경고(`execution_profile`)를 하나 낸다. 합성 곡선이나 Mock 솔버로 얻은 결과에는 예제 표시를 붙인다(`application/example_mark.py`: 화면·리포트의 띠, `material.k` 주석, 승인 물성 경고, 재료카드 라이브러리의 이름·메모). 합성 곡선에 맞춘 값은 피팅 이력에 넣지 않는다. 게이트 정책 `continue_with_warning`은 합성 곡선이든 실제 데이터든 같게 기준 미달에서도 다음 단계로 간다(`check_gate`: 빈 `preapproved_warnings` = 미달 사유 전부). (개정 2026-12-28, 전에는 `synthetic_allowed=False`이면 거절. 같은 날 합성 곡선만 미달을 넘기던 컴파일러 규칙은 `check_gate`로 옮겨 실제 데이터에도 적용)
