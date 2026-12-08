"""UI가 받는 `App`(bootstrap.App)의 구조적 타입. ui는 bootstrap을 import하지 않는다(__main__ 제외)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class AppLike(Protocol):
    project_root: Path
    project_service: Any
    run_service: Any
    worker: Any
    approval_service: Any
    publish_service: Any
    library: Any
    virtual_test_service: Any
    profile_catalog: Any        # ExecutionProfile 조회(설계안 비교)
