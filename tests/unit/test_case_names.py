"""단계 41: 케이스 이름이 PKG·시편 ID와 조건을 따라가는 규칙(순수 함수)."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.application.case_names import (
    CASE_ID_MAX, assigned_name, case_id_problem, followed_name, followed_names, mentions, next_case_id,
)


@pytest.mark.parametrize("case_id, want", [
    ("front_pkg_a", "front_pkg_sample"), ("pkg_a", "pkg_sample"), ("front-pkg_a-v50", "front-pkg_sample-v50"),
    ("front_pkg_a_l2", "front_pkg_sample_l2"), ("pkg_a_s1", "pkg_sample_s1"),
    ("front_pkg_ab", "front_pkg_ab"), ("xpkg_a", "xpkg_a"), ("bend_a_front", "bend_a_front"),      # ID가 한 마디로 들어 있지 않다
])
def test_the_package_id_in_a_name_follows(case_id, want):
    assert followed_name(case_id, "pkg_a", "pkg_sample", ()) == want
    assert mentions(case_id, "pkg_a") == (case_id != want)


def test_a_name_that_is_taken_or_too_long_is_settled():
    assert followed_name("front_pkg_a", "pkg_a", "pkg_b", {"front_pkg_b"}) == "front_pkg_b_l2"
    assert followed_name("pkg_a_s1", "pkg_a", "pkg_b", {"pkg_b_s1", "pkg_b_s2"}) == "pkg_b_s3"      # 방식 기호 뒤의 번호를 올린다
    long = "front_" + "x" * (CASE_ID_MAX - 12) + "_pkg_a"
    assert followed_name(long, "pkg_a", "pkg_sample", ()) == long
    for old, new in (("", "pkg_b"), ("pkg_a", ""), ("pkg_a", "pkg_a")):
        assert followed_name("front_pkg_a", old, new, ()) == "front_pkg_a"


def test_names_of_one_package_do_not_collide_with_each_other():
    cases = ("front_pkg_a", "front_pkg_a_l2", "mine")
    assert followed_names(cases, "pkg_a", "pkg_b", (*cases, "front_pkg_b")) == {
        "front_pkg_a": "front_pkg_b_l2", "front_pkg_a_l2": "front_pkg_b_l3"}


@pytest.mark.parametrize("case_id, before, after, want", [
    ("front_pkg_a", ("front", "pkg_a"), ("rear", "pkg_a"), "rear_pkg_a"),
    ("front_pkg_a_l3", ("front", "pkg_a"), ("rear", "pkg_b"), "rear_pkg_b_l3"),
    ("my_front_pkg_a", ("front", "pkg_a"), ("rear", "pkg_b"), "my_front_pkg_b"),        # 직접 지은 앞부분은 그대로
    ("front_1", ("front", "pkg_a"), ("rear", "pkg_b"), "front_1"),
    ("front_pkg_a", ("", "pkg_a"), ("front", "pkg_b"), "front_pkg_b"),                  # 조건이 없던 케이스
])
def test_a_case_moved_to_another_condition_or_package(case_id, before, after, want):
    assert assigned_name(case_id, before, after, {case_id}) == want


def test_problems_and_numbers():
    assert next_case_id("front_pkg_a_l2", {"front_pkg_a_l2"}) == "front_pkg_a_l3"
    assert case_id_problem("front_pkg_b", ()) == ""
    for bad, why in (("", "입력하세요"), ("Bad Id", "형식 오류"), ("x" * (CASE_ID_MAX + 1), "형식 오류"), ("old", "이미 있는")):
        assert why in case_id_problem(bad, {"old"})
