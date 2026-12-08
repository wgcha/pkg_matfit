"""`python -m ap_pkg_matfit ...` = `matfit ...` (WorkerLauncher가 `python -m ap_pkg_matfit worker`로 사용)."""
from ap_pkg_matfit.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
