# 단계 10 — GPU Dyna 실행 프로필·결과 판독·LS-DYNA 검증

근거: 이슈 #34(GPU Dyna 사용 설명서, Phase 4 출력 가이드). GPU Dyna는 LS-DYNA 키파일을 그대로 읽어 풀고
결과를 CSV로 낸다. 같은 덱 빌더(`lsdyna@1`)를 쓰고 실행 명령·판독기만 바꾼다.

## 1. 실행 프로필 (`ExecutionProfile`)
| 필드 | 값 | 비고 |
| --- | --- | --- |
| `solver_mode` | `smp` \| `mpp` \| `gpu` | `gpu`면 판독기 `GpuResultReader` |
| `gpu_device` | `""` \| `cuda:N` | 비면 솔버 기본 GPU. 실행기가 `--device`로 붙임 |
| `gpu_precision` | `mixed` \| `fp64` | `fp64`면 `--fp64` |
| `verify_profile` | 프로필 ID | 확정 카드 LS-DYNA 검증용 CPU(SMP·MPP) 프로필 |

세 필드는 기본값이면 JSON·해시에서 빠진다(예전 프로필·계획 해시 불변). 내장 `local_dyna_gpu`:
라이선스 판별 없음, `verify_profile = local_dyna_mpp`. 등록 GUI 기본 명령: `[cmd /c] <bat> {input} --out {out}`.
자리표시 `{out}` = `<잡 폴더>/gpu`, `{workdir}` = 잡 폴더. 명령에 `--device`·`--fp64`가 이미 있으면 다시 붙이지 않는다.
GPU가 비0으로 끝나면 콘솔 마지막 줄(지원하지 않는 키워드 등)을 실패 사유에 붙인다.

## 2. 결과 판독 (`gpu_hist.csv`)
- rcforc 접촉 i ↔ `c<i>_fx/fy/fz`(슬레이브 쪽 합력). `(master, i) = −c<i>`, `(slave, i) = +c<i>`. i = 덱의 접촉 순번.
- rbdout 강체 pid ↔ `rb<pid>_dx/dy/dz`. nodout(변형체 절점 변위)은 없음 → `OUTPUT_MISSING`.
- `gpu_meta.json`의 `candidate_overflow > 0` → 품질 플래그 `gpu_candidate_overflow`(판정에는 쓰지 않음).
- 미검증: c<i> 번호·부호 규약은 설명서 기준. 첫 LS-DYNA 검증 결과로 확인한다.

## 3. 확정 카드 LS-DYNA 검증
- `RunRequest.lsdyna_verify`(기본 True, GUI "LS-DYNA 검증 포함", CLI `--no-lsdyna-verify`). recipe 실행이고
  프로필이 GPU면 `RunPlan.verify_profile`에 검증 프로필을 동결한다. 프로필이 없거나 GPU면 `INVALID_INPUT`.
- 모든 Wave가 끝나고 게이트로 막히지 않았으면 fit Stage마다 최적 후보(같은 Lock·같은 파라미터)를 검증 프로필로
  다시 푼다. 잡 ID `<run>.<stage>.<후보>_lsdyna.<case>`.
- 산출물 `<stage>/lsdyna_check.json`(`StageCheck`: 케이스별 NRMSE·최대값 차·면적 차·목적 손실·지표 판정 GPU→LS-DYNA),
  `lsdyna_check_curves.csv`, 이벤트 `LSDYNA_CHECK_STARTED`·`LSDYNA_CHECK_FINISHED`(한 줄 요약, NRMSE > 5%면 "차이 큼"),
  고정 결과 `lsdyna_checks`, 리포트 "LS-DYNA 검증 (GPU 대비)" 표.
- 고지 전용: 게이트·Lock·카드·실행 상태를 바꾸지 않고 재최적화하지 않는다. LS-DYNA 잡 실패도 실행을 실패시키지 않는다.

## 4. 테스트
`tests/unit/test_gpu_output.py`, `tests/integration/test_gpu_solver.py`(가짜 GPU `tests/fixtures/fake_gpu_dyna.py`),
`tests/ui/test_solver_profiles.py::test_gpu_profile_dialog_register_and_edit`.
