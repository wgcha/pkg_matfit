"""임시 디버그: 계획 해시 구성요소를 플랫폼별로 출력."""
import os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tests" / "unit")]
tmp = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(tmp / "_appdata")
os.environ["AP_PKG_MATFIT_SETTINGS"] = str(tmp / "_appdata" / "ap_pkg_matfit" / "settings.json")
import ap_pkg_matfit.application.recipe_compiler as rc
rc.APP_BUILD = "0.1.0"
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from tests.fixtures.make_project import make_project
from tests.fixtures.chit_project import make_chit_project

def walk(obj, path, depth):
    print(f"{path} {content_hash(obj)[:16]}")
    if depth <= 0:
        if isinstance(obj, (str, int, float)) or obj is None:
            print(f"{path} = {obj!r}"[:300])
        return
    if isinstance(obj, dict):
        for k in sorted(obj):
            walk(obj[k], f"{path}.{k}", depth - 1)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            walk(v, f"{path}[{i}]", depth - 1)
    else:
        print(f"{path} = {obj!r}"[:300])

fx = make_project(tmp / "a", n_cases=2, budgets=(4, 3))
plan = fx.app().run_service._compile(RunRequest("model_only", fx.recipe_path))[3]
print("STD_MODEL_ONLY", plan.plan_hash())
walk(to_jsonable(plan), "std", 7)
