# 시험 곡선의 처음 휜 구간(toe) 보정 (2026-12-31)

굽힘 시험의 하중–변위 곡선은 시편 휨·지그 유격·평행 어긋남이 자리 잡는 동안 완만하게 휘어 오르고, 그 뒤에야 시편의 강성대로 곧게 오른다. 해석 모델에는 이 구간이 없어, 그대로 견주면 0점이 어긋나고 찾은 탄성계수가 낮게 나온다. ASTM D790 부속서의 toe compensation처럼 곧은 구간의 직선을 하중 0까지 늘려 만나는 변위를 새 0점으로 삼는다. 휜 길이는 고정값이 아니라 곡선마다 찾는다.

코드: `domain/toe.py`(찾기·없애기, 순수 계산), `application/curve_table.py`(`without_toe`·`build_curve(toe=)`), `ProjectService.import_table(toe=)`, 3번 탭 `TestDataPage`.

## 1. 적용 범위

- `TestKind.toe`가 참인 시험(3점·4점굽힘)의 하중–변위 곡선만. 다른 시험에 `toe=True`를 줘도 무시한다.
- 데이터를 등록할 때만 고친다. 이미 등록한 데이터·계획·실행 결과는 바꾸지 않으므로, 고치려면 [교체...]로 다시 등록한다.
- CLI `import-dataset`과 예제 데이터(가상 곡선)는 고치지 않는다.

## 2. 계산

`find_toe(curve) -> Toe(status, zero, line_from, slope)`

1. 첫 파손(`first_failure`)까지만 본다. 200칸으로 고르게 나눠 칸마다 평균한다.
2. 하중이 최대의 30 % 오르는 창 가운데 기울기가 가장 큰 자리에서 직선을 맞추고, 최대 하중의 1 %(잡음이 크면 남은 잡음의 3배) 넘게 벗어나지 않는 데까지 앞뒤로 넓혀 다시 맞춘다.
3. 직선이 하중 0과 만나는 변위가 `zero`, 곧은 구간의 처음이 `line_from`이다.

| status | 조건 | 등록 |
| --- | --- | --- |
| `found` | 곧은 구간의 하중 폭이 최대의 40 % 이상이고 `zero`가 첫 파손 변위의 2 %보다 큼 | 고친다 |
| `none` | `zero`가 그보다 작음(처음부터 곧음) | 그대로 |
| `unclear` | 곧은 구간이 짧음, 뒤 반의 기울기가 앞 반보다 10 % 넘게 큼(끝까지 휨), 가운데가 전체보다 7 % 넘게 가파름(S자), 기울기의 표준 오차가 3 % 초과, 첫 파손까지 점 12개 미만, 시간 축 | 그대로 두고 알린다 |

`remove_toe(curve, toe)`: 변위에서 `zero`를 빼고, `line_from` 앞의 점은 직선 위로 옮긴다. 첫 점은 (0, 0)이다. 곧은 구간부터의 하중은 원래 값 그대로다. `history`에 `toe:-zero,line_from=,slope=`를 남긴다.

닿기 전 헛움직임(하중 0인 구간)과 변위가 0에서 시작하지 않은 기록도 같은 계산으로 0점이 맞춰진다.

정확도(휜 길이·모양·잡음·점 수를 바꾼 가상 곡선 약 1,000개): 잡음이 최대 하중의 0.5 % 이하면 기울기 오차 −6~+2 %. 잡음 2 %이고 점이 30~60개면 ±16 %까지 벌어지므로 미리보기에서 확인해야 한다. 실제 시험 데이터로는 확인하지 않았다.

## 3. 화면(3번 탭 시험 데이터 등록)

- 굽힘 케이스에서 파일을 고르면 끝점 아래에 '처음 휜 구간 보정'(기본 켜짐)과 찾은 결과 한 줄이 나온다. 파란 파선 = 등록할 곡선, 회색 점선 = 원본.
- 파일이 여럿이면 등록할 때 파일마다 따로 찾는다. 미리보기는 첫 파일이다.
- 등록 글과 등록된 케이스의 글에 보정한 폭을 보인다(`ProjectService.toe_shifts`).

## 4. 저장

- 원본 파일은 전처럼 `inputs/raw`에 그대로 둔다. 고친 것은 `curves.csv`·`target.csv`뿐이다.
- `meta.json`의 `import.trim[]`에 `toe`(status)와 `toe_mm`(옮긴 폭)을 남긴다. 보정을 고르지 않은 등록은 두 칸이 없어 데이터셋 ID가 예전과 같다.
- 덧붙일 때 한쪽에는 고친 곡선이, 다른 쪽에는 찾아 보지 않은 곡선이 있으면 0점이 서로 다르다고 알린다(`last_data_notes`). 막지는 않는다.

## 5. 에이전트 (TOOLSET 0.19.0)

- `data_preview_table`: `case_id`가 굽힘 케이스면 `toe{status, shift_mm, line_from_mm}`, 아니면 null.
- `data_import`: 선택 칸 `remove_toe`(기본 false: 예전 호출의 결과가 바뀌지 않게). 결과 `trims[]`에 `toe`·`toe_mm`. 정할 수 없던 파일은 `data_check` 경고로 알린다.

## 6. 시험

`tests/unit/test_toe.py`, `tests/integration/test_project_editing.py`(toe), `tests/integration/test_agent_tools_write.py`(toe), `tests/ui/test_toe_box.py`, `tests/unit/test_agent_compat.py`.
