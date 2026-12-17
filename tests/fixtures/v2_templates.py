"""v2 템플릿 바이트 골든(단계 18 D3 §1.4): `project init`과 템플릿 3종이 쓰는 환경 무관 JSON 파일의 sha256.

`python -m tests.fixtures.v2_templates`로 `v2_template_bytes.json`을 다시 만든다(바꿀 때는 이유를 커밋에 적는다)."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

GOLDEN_PATH = Path(__file__).resolve().parent / "v2_template_bytes.json"
TEMPLATES = ("standard_2stage", "bending_3point", "chit_impact")
FILES = ("project.json", "bend_recipes/index.json", "bend_recipes/bend_std/method.json", "test_recipes/index.json",
         "test_recipes/chit_rear_comp/method.json")


def make_app(root: Path):  # noqa: ANN201
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from tests.fixtures.make_project import FakeClock, Sleeper

    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


def make_template(root: Path, template_id: str):  # noqa: ANN201
    from ap_pkg_matfit.application import project_templates as pt

    app = make_app(root)
    pt.create_project(app.project_service, template_id, "demo", "Demo", profile="mock_test", links=app.recipe_links)
    return app


def shas(root: Path, names=FILES) -> dict[str, str | None]:  # noqa: ANN001
    return {n: (hashlib.sha256((root / n).read_bytes()).hexdigest() if (root / n).is_file() else None) for n in names}


def generate() -> dict:
    out: dict = {"_comment": "stage18d3 §1.4 v2 템플릿 바이트(환경 무관 JSON). tests/fixtures/v2_templates.py로 만든다.",
                 "init": {}, "templates": {}}
    with tempfile.TemporaryDirectory() as d:
        os.environ["APPDATA"] = str(Path(d) / "_appdata")
        os.environ["AP_PKG_MATFIT_SETTINGS"] = str(Path(d) / "_appdata" / "settings.json")
        os.environ.pop("AP_PKG_MATFIT_MACHINE_PROFILE", None)
        app = make_app(Path(d) / "init")
        app.project_service.init_project("demo", "Demo")
        out["init"] = shas(Path(d) / "init", ("project.json",))
        for t in TEMPLATES:
            make_template(Path(d) / t, t)
            out["templates"][t] = shas(Path(d) / t)
    return out


if __name__ == "__main__":
    data = generate()
    GOLDEN_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(data['templates'])} templates → {GOLDEN_PATH}", file=sys.stderr)
