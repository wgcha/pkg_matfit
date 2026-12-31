# 3점 굽힘 LS-DYNA 확인

matfit의 기존 3점 굽힘(`bending.3point@1`)이 만드는 덱이 실제 LS-DYNA에서 돌고, 결과를 matfit이 바르게 읽으며, 답과 맞는지 확인한다.
치수와 재료값은 모두 가상이다. 덱은 matfit 0.5.0(커밋 `eb07723`)의 `run submit --model-only`가 만든 파일 그대로다.

## 실행 순서

1. 이 저장소를 ZIP으로 받아 공백 없는 폴더에 푼다. 관리자 권한이나 설치는 필요 없다.
2. 명령 프롬프트에서 이 폴더로 이동한다.
   ```bat
   cd /d D:\work\pkg_matfit-claude-project-thread-bc2pcl\verification\bending_3point_lsdyna
   ```
3. 짧은 덱을 푼다. 경로는 그 PC의 LS-DYNA **배정밀도(double) SMP** 실행 파일로 바꾼다. 마지막 숫자는 코어 수다.
   ```bat
   run.bat 1_quick "C:\경로\ls-dyna_smp_d.exe" 8
   ```
   - ANSYS 2025 R2(v252)의 MPP를 쓰면 `run.bat 1_quick mpp 8`. 경로는 `dyna\run_lsdyna_mpp.bat`에 적혀 있다.
   - LS-Run을 쓰면 `1_quick\main.k`를 열고 코어 8, 메모리 200m으로 돌린다.
4. 결과를 비교한다. numpy와 pyyaml이 있는 Python 3.11 이상이면 된다. MatNexus 백엔드의 `.venv`에 둘 다 있다.
   ```bat
   "MatNexus폴더\backend\.venv\Scripts\python.exe" check.py 1_quick
   ```
5. 통과하면 `2_main`으로 3번과 4번을 반복한다.
6. 두 폴더의 `check_result.txt` 내용을 알려 준다. 경로나 사용자 이름은 들어 있지 않다.

MatNexus 서버 PC에서 돌리면 푸는 동안 8코어를 모두 쓴다. 사용이 적은 시간에 돌리거나 코어 수를 4로 줄인다.

## 덱

| 폴더 | 누르는 깊이 | 확인하는 것 | 계산 스텝(추정) |
| --- | --- | --- | --- |
| `1_quick` | 0.3 mm | 덱 오류, 결과 판독과 부호, 탄성 강성 | 약 20만 |
| `2_main` | 2.0 mm | 소성까지 하중 | 약 130만 |

걸리는 시간은 PC마다 달라 미리 정하지 않았다. `2_main`은 `1_quick`의 약 6.5배로 보면 된다.

| 항목 | 값 |
| --- | --- |
| 시편 길이 × 폭 × 두께 | 36 × 5 × 1.5 mm |
| 스팬, 롤러 반지름 | 30 mm, 모두 2 mm |
| 롤러, 마찰 | 강체, 없음 |
| 누르는 속도 | 100 mm/s |
| E, 푸아송비, 밀도 | 200 GPa, 0.3, 7.8e-9 t/mm³ |
| 경화식 | Swift(800 MPa, 0.005, 0.18)와 Hockett-Sherby(300, 650 MPa, 8, 0.7)를 반씩 |
| 메쉬 | 시편과 롤러를 합쳐 요소 22,080개, 두께 방향 15칸 |

## 답과 합격 기준

- 강성 손계산: 보 이론 500 N/mm, 전단 처짐 포함 496 N/mm.
- 하중-처짐 답: `reference/reference.csv`. CalculiX 2.21로 같은 치수를 정적으로 풀었다(`reference/make_reference.py`). 강성은 500 N/mm이다.
- 합격: 강성 3 %, 각 처짐의 하중 5 %, 누름 하중과 받침 하중 합의 차이 5 % 이내. 제안값이다.
- 손계산도 CalculiX도 실제 시험이 아니다. 이 확인은 프로그램이 맞는지까지만 말해 준다.

## 결과가 나쁠 때

| `check.py` 결과 | 뜻 |
| --- | --- |
| 결과를 읽지 못함 | 덱이 오류로 멈췄거나 출력 형식이 matfit의 가정과 다르다. `d3hsp`, `messag`의 `Error` 줄을 함께 본다. |
| 하중이 음수 | `rcforc`의 부호 가정이 다르다. |
| 누름과 받침 하중이 다름 | 속도가 빨라 관성이 섞였거나 접촉이 불안정하다. |
| 강성만 다름 | 접촉 시작 상태나 메쉬를 본다. |
| 소성 구간만 다름 | 경화 곡선 전달을 본다. |

LS-DYNA로는 아직 돌려 보지 않았다. 비교 도구는 답 곡선에 진동을 얹은 가상 출력으로만 시험했다.
