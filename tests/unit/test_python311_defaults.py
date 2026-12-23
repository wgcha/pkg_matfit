"""지원하는 가장 낮은 Python(3.11)에서 import가 깨지는 dataclass 기본값을 어느 버전에서 돌려도 잡는다.

3.11의 dataclass는 `__hash__`가 없는 타입의 기본값을 거부한다(ValueError: mutable default). mappingproxy는 3.12부터
`__hash__`가 생겨 3.12 이상에서만 시험하면 드러나지 않는다. cli가 agent 도구를 import하므로 이때 worker 프로세스도 뜨지
못하고 실행이 queued에 멈춘다."""
from __future__ import annotations

import dataclasses
import importlib
import pkgutil
import sys
from types import MappingProxyType

import ap_pkg_matfit


def _dataclasses():
    for info in pkgutil.walk_packages(ap_pkg_matfit.__path__, "ap_pkg_matfit."):
        if info.name.startswith("ap_pkg_matfit.ui") or info.name.endswith("__main__"):   # Qt 없이도 돌게
            continue
        mod = importlib.import_module(info.name)
        for obj in vars(mod).values():
            if isinstance(obj, type) and obj.__module__ == mod.__name__ and dataclasses.is_dataclass(obj):
                yield obj


def test_no_dataclass_field_defaults_to_mappingproxy():
    classes = list(_dataclasses())
    assert len(classes) > 100                       # 훑기가 비어서 통과하지 않게
    bad = [f"{c.__module__}.{c.__qualname__}.{f.name}" for c in classes for f in dataclasses.fields(c)
           if isinstance(f.default, MappingProxyType)]
    assert bad == [], f"default_factory로 바꿔야 한다(Python 3.11 import 실패, 지금 {sys.version_info[:2]})"


def test_tool_spec_hints_default_is_empty_and_read_only():
    from ap_pkg_matfit.agent.spec import Tier, ToolSpec

    spec = ToolSpec("probe_tool", "제목", "설명", {}, Tier.R0, "0.1.0", lambda ctx, args: None)
    assert dict(spec.hints) == {} and isinstance(spec.hints, MappingProxyType)
