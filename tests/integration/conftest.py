from __future__ import annotations

import pytest

from tests.fixtures.make_project import make_project

BUDGETS = (8, 6)


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path, budgets=BUDGETS)
