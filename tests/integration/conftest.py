from __future__ import annotations

import pytest

from tests.fixtures.fake_gateway import FakeGateway
from tests.fixtures.make_project import make_project

BUDGETS = (8, 6)


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path, budgets=BUDGETS)


@pytest.fixture
def gateway(tmp_path):
    """가짜 원격 HPC 게이트웨이(127.0.0.1, 단계 21·23 시험 공용)."""
    gw = FakeGateway(tmp_path / "_gateway")
    yield gw
    gw.close()
