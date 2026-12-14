"""Windows에서 하위 프로세스를 콘솔 창 없이 띄우는 생성 플래그.

앱은 창 전용(pythonw)으로 떠서 콘솔이 없다. 콘솔이 없는 부모가 콘솔 프로그램(솔버 exe·배치·taskkill·python.exe)을
보통 플래그로 띄우면 Windows가 자식에게 **새 콘솔 창**을 만들어 준다(작업 실행 때 뜨던 검은 창).

- 모든 하위 프로세스에 `CREATE_NO_WINDOW`를 붙인다: 자식은 창 없는 콘솔을 받고, 그 자식(배치 → 솔버, MPI 런처 →
  랭크 프로세스)도 그 콘솔을 물려받아 창이 뜨지 않는다. 출력은 지금처럼 파이프·로그 파일로 간다.
- `DETACHED_PROCESS`는 쓰지 않는다: 자식 자신은 창이 없지만 손자는 상속할 콘솔이 없어 새 창을 만든다.
  venv의 `Scripts\\python.exe`·PyInstaller onefile exe는 진짜 인터프리터를 다시 띄우는 런처라서 worker를
  DETACHED로 띄워도 실제 worker 프로세스에 창이 떴다(CPython bpo-41619).
- `CREATE_NO_WINDOW`는 GUI 프로그램(pythonw 등)에는 영향이 없다.

값은 Win32 상수다(`subprocess`의 같은 이름 상수는 Windows에만 있어 다른 OS의 시험에서도 쓰도록 여기 둔다).
"""
from __future__ import annotations

CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008


def no_window(flags: int = 0) -> int:
    """주어진 생성 플래그에 창 없는 콘솔(`CREATE_NO_WINDOW`)을 더한다."""
    return flags | CREATE_NO_WINDOW
