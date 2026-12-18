import pytest

import compare_snapshots
from instagram_analyzer.compare import (
    Changes,
    Relations,
    SnapshotNotFoundError,
    get_changes,
    get_relations,
    list_snapshots,
)
from tests.fixtures.export_zip import FOLLOW, follower, following, labeled

A, B, C, D, E = (f"example_user{n:02}" for n in range(1, 6))


def export(followers=None, followings=None, unfollowed=None):
    """None인 섹션은 ZIP에 파일 자체를 넣지 않는다."""
    files = {}
    if followers is not None:
        files[FOLLOW + "followers_1.json"] = [follower(name) for name in followers]
    if followings is not None:
        files[FOLLOW + "following.json"] = {
            "relationships_following": [following(name) for name in followings]
        }
    if unfollowed is not None:
        files[FOLLOW + "recently_unfollowed_profiles.json"] = [
            labeled(name) for name in unfollowed
        ]
    return files


@pytest.fixture
def snap(load):
    """가짜 ZIP을 가져오고 스냅샷 번호를 돌려준다."""
    return lambda day, *args, **kwargs: load(export(*args, **kwargs), day=day).import_id


def test_relations_of_one_snapshot(conn, snap):
    one = snap("2026-12-01", [A, B], [B, C, D])
    assert get_relations(conn, one) == Relations(
        not_following_me={C, D}, not_followed_by_me={A}, mutual={B}
    )


def test_changes_between_two_snapshots(conn, snap):
    before = snap("2026-12-01", [A, B], [B, C, D])
    # E는 최근 언팔로우 목록에만 있다. 팔로잉 비교가 기준이므로 결과에 넣지 않는다
    after = snap("2026-12-08", [B, C], [B, E], [C, E])
    assert get_changes(conn, before, after) == Changes(
        new_followers={C},
        new_following={E},
        lost_followers={A},
        unfollowed={C, D},
        unfollowed_in_recent={C},
        # 가짜 항목은 팔로우 시각이 모두 같다. 팔로워는 1:1이라 후보,
        # 팔로잉은 사라진 계정이 둘(C, D)이라 모호함
        rename_candidates={(A, C)},
        ambiguous_renames=1,
    )


def test_empty_section_is_zero_not_unavailable(conn, snap):
    before = snap("2026-12-01", [A], [])
    after = snap("2026-12-08", [], [], [])
    assert get_relations(conn, after) == Relations(set(), set(), set())
    assert get_changes(conn, before, after) == Changes(
        set(), set(), {A}, set(), set()
    )


@pytest.mark.parametrize("missing_first", [True, False])
def test_missing_section_is_unavailable(conn, snap, missing_first):
    """팔로워 파일이 어느 쪽에 없어도 팔로워 항목만 비교 불가다."""
    without = ("2026-12-01", None, [B, C])
    full = ("2026-12-08", [A, B], [B], [C])
    if missing_first:
        before, after = snap(*without), snap(*full)
        expected = Changes(None, set(), None, {C}, {C})
        assert get_relations(conn, before) == Relations(None, None, None)
    else:
        before, after = snap(*full), snap(*without)
        # 이후 스냅샷에 최근 언팔로우 파일이 없으면 표시만 할 수 없다
        expected = Changes(None, {C}, None, set(), None)
    assert get_changes(conn, before, after) == expected


def test_missing_following_is_unavailable(conn, snap):
    before = snap("2026-12-01", [A], [B])
    after = snap("2026-12-08", [A, C], None, [B])
    assert get_relations(conn, after) == Relations(None, None, None)
    # 최근 언팔로우 목록이 있어도 팔로잉을 비교할 수 없으면 추측하지 않는다
    assert get_changes(conn, before, after) == Changes({C}, None, set(), None, None)


def test_account_that_left_and_came_back(conn, snap):
    first = snap("2026-12-01", [A, B], [A, B])
    second = snap("2026-12-08", [B], [B], [A])
    # 다시 팔로우한 뒤에도 최근 언팔로우 목록에 남아 있을 수 있다
    third = snap("2026-12-15", [A, B], [A, B], [A])
    none = frozenset()
    assert get_changes(conn, first, second) == Changes(none, none, {A}, {A}, {A})
    assert get_changes(conn, second, third) == Changes({A}, {A}, none, none, none)
    assert get_changes(conn, first, third) == Changes(none, none, none, none, none)


def test_unknown_snapshot_is_an_error(conn, snap):
    one = snap("2026-12-01", [A], [A])
    for call in (
        lambda: get_relations(conn, 99),
        lambda: get_changes(conn, 99, one),
        lambda: get_changes(conn, one, 99),
    ):
        with pytest.raises(SnapshotNotFoundError, match="99"):
            call()


def test_snapshots_are_ordered_by_date_then_import(conn, snap):
    late = snap("2026-12-08", [A], [])
    early = snap("2026-12-01", [A, B], [])
    # 같은 파일 이름을 덮어써도 내용이 다르면 별도 스냅샷이다
    same_day = snap("2026-12-08", [A, C], [])
    assert [s.id for s in list_snapshots(conn)] == [early, late, same_day]


@pytest.fixture
def run(monkeypatch, capsys, data_dir):
    monkeypatch.setattr(compare_snapshots, "DATA_DIR", data_dir)

    def run():
        code = compare_snapshots.main([])
        return code, capsys.readouterr()

    return run


def test_command_without_snapshots(run, data_dir):
    code, output = run()
    assert code == 1
    assert "저장된 스냅샷이 없습니다" in output.err
    assert not (data_dir / "app.db").exists()  # 빈 DB를 만들지 않는다


def test_command_with_one_snapshot(run, snap):
    snap("2026-12-01", [A, B], [B, C, D])
    code, output = run()
    assert code == 0
    assert output.out.splitlines() == [
        "[스냅샷 2026-12-01]",
        "내가 팔로우하지만 나를 팔로우하지 않는 계정: 2명",
        "나를 팔로우하지만 내가 팔로우하지 않는 계정: 1명",
        "맞팔: 1명",
        "",
        "스냅샷이 하나뿐이라 변화는 비교하지 않았습니다.",
    ]


def test_command_compares_latest_two(run, snap):
    # 가져온 순서가 아니라 기준일로 최근 두 개를 고른다
    snap("2026-12-15", None, [B], [C])
    snap("2026-12-01", [], [])
    snap("2026-12-08", [A, B], [B, C, D])
    code, output = run()
    assert code == 0
    assert output.out.splitlines() == [
        "[스냅샷 2026-12-15]",
        "내가 팔로우하지만 나를 팔로우하지 않는 계정: 비교 불가",
        "나를 팔로우하지만 내가 팔로우하지 않는 계정: 비교 불가",
        "맞팔: 비교 불가",
        "",
        "[변화 2026-12-08 → 2026-12-15]",
        "새 팔로워: 비교 불가",
        "새 팔로잉: 0명",
        "사라진 팔로워: 비교 불가",
        "내가 언팔로우한 계정: 2명 (최근 언팔로우 목록에도 있음: 1명)",
        "아이디 변경 확정 0쌍, 후보 0쌍(모호함 0)",
    ]
    assert "example" not in output.out
