# 단계 33 — 소재에 가해진 하중: 보고서 그래프와 CSV

2026-12-30 사용자 요청: "최적소재 물성 결정한 후에 보고서에 오차 수렴정보외에 소재에 가해진 하중그래프도 그려줘. 3점굽힘은 직관적인데, 소형충격은 센서 하중과 소재에 가해지는 하중이 다르니까. 그리고 해당 하중을 추출해도 좋겠어."

**뜻**: 소재에 가해진 하중 = 충격체(누르개)가 시편에 닿은 면의 접촉력(N)이다. 응력·변형률은 다루지 않는다.

**고정 제약**: 덱·시험 레시피·해시·피팅 목표(센서 하중)는 바이트까지 그대로다. 덱은 모든 접촉의 힘을 이미 적고 있었고(`*DATABASE_RCFORC`) 읽지 않았을 뿐이다. 그래서 레시피를 다시 확정하지 않아도 되고, 전에 끝난 실행도 결과 파일이 남아 있으면 읽는다.

**확인하지 못한 것**: 실제 LS-DYNA 결과로는 확인하지 않았다. 접촉 번호는 덱 작성기의 값이고, 판독은 예시 rcforc(ASCII)·binout(LSDA)으로 시험했다.

## 1. 값 (`domain/specimen_load.py`)
```python
SPECIMEN, BACKING, SENSOR = "specimen", "backing", "sensor"
class LoadLine:     key; label; curve: CurveSeries              # 충격 = 하중–시간, 정적 = 하중–변위
class SpecimenLoad: stage_id; candidate_id; case_id; lines: tuple[LoadLine, ...]; note: str
def pressing(curve); def peak_of(curve) -> LoadPeak; def thinned(x, y, limit=2000)
```
- 누르는 쪽이 +다. 닿은 면은 밀기만 하므로 음수 쪽이 더 크면 출력의 방향 규칙이 반대인 것으로 보고 뒤집는다(`pressing`).
- 읽지 못한 케이스는 `lines`가 비고 `note`에 까닭이 있다.
- `thinned`는 그림용이다. 묶음마다 최소·최대를 남겨 최대 하중이 그대로 보인다. CSV는 줄이지 않는다.

## 2. 어느 힘을 읽는가 (`infrastructure/solvers/lsdyna/specimen_load.py`)
`TestKind.load_at_specimen`(기본 참)이 참인 시험은 재는 하중이 곧 소재 하중이라 판독해 둔 곡선을 그대로 쓴다: 3점·4점굽힘, DCB·ENF, 준정적 압축. 거짓인 시험은 `PLANS[TestKind.recipe_link]`가 읽을 접촉을 고른다.

| 시험 | 소재 하중 | 함께 보이는 것 |
| --- | --- | --- |
| 소형충격, 앞면 타격과 직접 부착(뒤집어 놓아도 팁이 패키지를 침, 단계 35) | 팁과 패키지의 접촉(`K_TIP`) | 센서 하중 |
| 소형충격, 뒷면 타격 | 팁과 보드의 접촉(`K_TIP`) | 받침판이 패키지를 받친 힘(홈 접촉), 센서 하중 |
| 테이프 고속(두께 방향·전단) | 팁과 창판의 접촉 | 센서 하중 |
| 충격 압축 | 위 평판과 시편의 접촉 | 센서 하중(아래 평판) |

- 뒷면 타격은 팁이 보드를 때리므로 팁의 힘과 패키지가 직접 눌린 힘이 다르다. 둘 다 보인다. 홈 접촉을 읽지 못하면 그 줄만 빠진다.
- 시험 레시피가 팁 접촉력을 시험과 견주면(`force.contact == "tip"`) 센서 줄은 같은 값이라 뺀다.
- 새 시험: 하중계가 시편에서 떨어져 있으면 `load_at_specimen=False`와 `PLANS` 항목을 함께 둔다(없으면 `tests/unit/test_specimen_load.py` 실패).

## 3. 모으기 (`application/specimen_loads.py`)
`SpecimenLoads.read(run_id, plan, snapshot_for) -> tuple[SpecimenLoad, ...]`. 피팅 단계는 최적 후보, 검증 단계는 최종 값의 해석이다. 순서는 단계, 케이스.
- 이전 실행에서 가져온 단계는 그 단계를 푼 실행에서 읽는다. 추가 탐색이 이전 해석을 다시 쓴 잡은 같은 입력으로 푼 이전 잡의 폴더에서 읽는다.
- GPU 실행은 결과에 접촉력 기록이 없다. 'LS-DYNA 검증 설정'으로 확정값을 다시 푼 잡이 있으면 거기서 읽고, 없으면 까닭을 적는다.
- 솔버 제공자는 `ports.SpecimenLoadReader.specimen_load(case, snapshot, workdir, result) -> (lines, note)`를 갖는다. 가상 솔버는 시험기를 풀지 않으므로 센서 하중이 곧 소재 하중이라고 적는다.
- **읽기 실패는 발행을 막지 않는다**: 리포트와 물성 카드는 나오고 그 자리에 까닭이 적힌다.
- 원격 HPC 실행은 `rcforc`도 받는다(`remote_gateway._LOAD_NAMES`). 없어도 실패가 아니다(MPP는 `binout*`에 있다). 이 판 전에 끝난 원격 실행은 `rcforc`를 받지 않았을 수 있다.

## 4. 리포트와 CSV
- `report.html`: 단계마다 '시험·해석 곡선 겹쳐 보기' 다음, 검증 케이스는 그 절 끝에 '소재에 가해진 하중'(설명, 최대·소재 하중 대비·최대인 때·충격량 표, 케이스별 그림).
- 시간은 해석을 시작한 때부터이고 거르지 않은 값이다. 겹쳐 보기는 시험에 맞춰 옮기고(필요하면 거른) 곡선이라 시작점이 다를 수 있어 글로 알린다.
- `publish/specimen_load.csv`(읽은 하중이 있을 때만, UTF-8, `\n`): `stage_id,candidate_id,case_id,time_s,displacement_mm,specimen_force_n,backing_force_n,sensor_force_n`. 줄은 소재 하중을 기록한 시각(정적은 변위)이고 다른 하중은 그 시각으로 잇는다. 없는 값은 빈칸이다(정적은 `time_s`, 하중계가 곧 소재 하중인 시험은 `sensor_force_n`).
- `PublishService.specimen_loads(run_id)`, `save_specimen_loads(run_id, path) -> 케이스 수`. 저장할 하중이 없으면 까닭과 함께 `INVALID_STATE`. 다시 발행했는데 읽은 하중이 없으면 전 CSV를 지운다.
- 에이전트 `result_export`도 이 파일을 함께 복사한다(도구 입력·출력 모양은 그대로).

## 5. 화면
6번 탭 '검토 대상 실행' 카드의 [소재 하중 저장(CSV)]. 끝난 실행에서만 켜진다. 저장할 곳을 고르면 배경 작업이 읽어 쓰고 결과를 한 줄로 알린다. 그림은 리포트에만 있다.

## 6. 시험
`tests/unit/test_specimen_load.py`(부호·최대·줄이기·CSV·접촉 고르기·ASCII와 binout), `tests/unit/test_report_render.py`, `tests/integration/test_specimen_load_run.py`(소형충격·테이프·충격 압축·굽힘·가상 솔버·이어 돌린 실행·다시 쓴 잡·GPU), `tests/ui/test_specimen_load_ui.py`, `tests/integration/test_remote_gateway.py`(센서가 단면력인 덱도 `rcforc`를 받는다).
