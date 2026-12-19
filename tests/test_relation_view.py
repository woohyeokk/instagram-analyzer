import pytest

from instagram_analyzer.compare import Snapshot, list_snapshots
from instagram_analyzer.kst import format_kst
from instagram_analyzer.relation_view import (
    RENAMES,
    SINGLE_SNAPSHOT,
    SORTS,
    Row,
    all_renames,
    choose_pair,
    list_table,
    load_view,
    snapshot_labels,
)
from instagram_analyzer.renames import decide, save_candidates
from instagram_analyzer.settings import DATA_DIR_ENV, DEFAULT_DATA_DIR, data_dir
from tests.conftest import NOW
from tests.fixtures.export_zip import FOLLOW, follower
from tests.fixtures.two_snapshots import (
    AFTER_DAY,
    BEFORE_DAY,
    RENAMED_BOTH,
    RENAMED_ONE,
    after_files,
    before_files,
    user,
)


@pytest.fixture
def two(conn, load):
    before = load(before_files(), day=BEFORE_DAY).import_id
    after = load(after_files(), day=AFTER_DAY).import_id
    save_candidates(conn, before, after, NOW)
    return before, after


def counts(view):
    return {card.key: card.count for card in view.relation_cards + view.change_cards}


def test_default_data_dir_and_override(monkeypatch, tmp_path):
    monkeypatch.delenv(DATA_DIR_ENV, raising=False)
    assert data_dir() == DEFAULT_DATA_DIR
    monkeypatch.setenv(DATA_DIR_ENV, str(tmp_path))
    assert data_dir() == tmp_path.resolve()


def test_format_kst():
    assert format_kst("2026-01-01T20:30:05+00:00") == "2026-01-02 05:30"
    assert format_kst("2026-01-01T20:30:05+00:00", seconds=True) == "2026-01-02 05:30:05"
    assert format_kst(None) == ""


def test_choose_pair_rules():
    one, two, three = (Snapshot(i, f"2026-01-0{i}") for i in (1, 2, 3))
    assert choose_pair([]) == (None, None)
    assert choose_pair([one]) == (None, one)
    assert choose_pair([one, two, three]) == (two, three)
    assert choose_pair([one, two, three], (1, 3)) == (one, three)
    assert choose_pair([one, two, three], (None, 2)) == (one, two)
    # 이전이 이후와 같거나 늦으면 이후의 바로 앞, 없는 번호면 기본값
    assert choose_pair([one, two, three], (3, 2)) == (one, two)
    assert choose_pair([one, two, three], (8, 9)) == (two, three)


def test_labels_show_number_only_for_same_day():
    snapshots = [Snapshot(1, "2026-01-01"), Snapshot(2, "2026-01-01"), Snapshot(3, "2026-01-02")]
    assert snapshot_labels(snapshots) == {
        1: "2026-01-01 (#1)",
        2: "2026-01-01 (#2)",
        3: "2026-01-02",
    }


def test_single_snapshot_skips_changes(conn, load):
    only = load(before_files(), day=BEFORE_DAY).import_id
    view = load_view(conn, None, only)
    assert [card.count for card in view.relation_cards] == ["6명", "12명"]
    assert {card.count for card in view.change_cards} == {SINGLE_SNAPSHOT}
    assert not any(card.available for card in view.change_cards)
    assert view.renames is None


def test_two_snapshots(conn, two):
    view = load_view(conn, *two)
    assert counts(view) == {
        "not_following_me": "7명",
        "not_followed_by_me": "13명",
        "new_followers": "8명",
        "new_following": "4명",
        "lost_followers": "7명",
        "unfollowed": "3명",
        RENAMES: "확정 0쌍 · 후보 2쌍 · 모호함 1",
    }
    assert (view.summary.followers, view.summary.following, view.summary.mutual) == (
        "20명",
        "14명",
        "7명",
    )
    cards = {card.key: card for card in view.change_cards}
    assert cards["unfollowed"].note == "최근 언팔로우 목록에도 있음: 1명"
    # 사라진 계정의 팔로우 시각은 이전 스냅샷에서 가져온다
    assert all(row.event_time for row in cards["lost_followers"].rows)


def test_confirming_changes_card_counts(conn, two):
    pair = next(row for row in load_view(conn, *two).renames if row.old == RENAMED_BOTH[0])
    assert (pair.new, pair.status, len(pair.evidence)) == (RENAMED_BOTH[1], "candidate", 2)

    decide(conn, pair.link_id, "confirmed", NOW)
    view = load_view(conn, *two)
    after = counts(view)
    assert after["new_followers"] == "7명"
    assert after["new_following"] == "3명"
    assert after["lost_followers"] == "6명"
    assert after["unfollowed"] == "2명"
    assert after[RENAMES] == "확정 1쌍 · 후보 1쌍 · 모호함 1"
    assert {row.old: row.status for row in view.renames} == {
        RENAMED_BOTH[0]: "confirmed",
        RENAMED_ONE[0]: "candidate",
    }

    decide(conn, pair.link_id, "rejected", NOW)  # 이미 정한 쌍도 바꿀 수 있다
    assert counts(load_view(conn, *two))["new_followers"] == "8명"


def test_missing_section_is_not_zero(conn, load):
    one = {FOLLOW + "followers_1.json": [follower(user(1))]}
    two_people = {FOLLOW + "followers_1.json": [follower(user(1)), follower(user(2))]}
    before = load(one, day="2026-01-01").import_id
    after = load(two_people, day="2026-01-02").import_id
    view = load_view(conn, before, after)
    result = counts(view)
    assert result["not_following_me"] == result["unfollowed"] == "비교 불가"
    assert result["lost_followers"] == "0명"
    assert view.summary.following == "파일 없음"
    assert view.summary.mutual == "비교 불가"
    cards = {card.key: card for card in view.change_cards}
    assert cards["new_following"].rows is None
    assert cards["lost_followers"].rows == []


def test_no_common_section_makes_renames_unavailable(conn, load):
    before = load({FOLLOW + "followers_1.json": [follower(user(1))]}, day="2026-01-01")
    after = load(
        {FOLLOW + "following.json": {"relationships_following": []}}, day="2026-01-02"
    )
    view = load_view(conn, before.import_id, after.import_id)
    assert counts(view)[RENAMES] == "비교 불가"
    assert view.renames is None


def test_summary_tells_stored_and_original_counts(conn, load):
    files = {FOLLOW + "followers_1.json": [follower(user(1)), follower(user(1))]}
    view = load_view(conn, None, load(files).import_id)
    assert view.summary.followers == "1명"
    assert "팔로워 2개" in view.summary.basis
    assert "팔로잉 파일 없음" in view.summary.basis


def test_list_table_search_and_sort():
    rows = [
        Row("example_user02", "2026-01-01T00:00:00+00:00"),
        Row("example_user03", None),
        Row("example_user01", "2026-01-01T00:00:00+00:00"),
        Row("example_user12", "2026-01-02T00:00:00+00:00"),
    ]
    recent = list_table(rows, "", SORTS[0])
    assert recent["아이디"] == [user(12), user(1), user(2), user(3)]
    assert recent["팔로우 시각"] == ["2026-01-02 09:00", *["2026-01-01 09:00"] * 2, ""]
    assert recent["프로필"][0] == "https://www.instagram.com/example_user12/"
    assert list_table(rows, "", SORTS[1])["아이디"] == [user(1), user(2), user(3), user(12)]
    assert list_table(rows, " @USER0", SORTS[1])["아이디"] == [user(1), user(2), user(3)]
    assert list_table(rows, "없는아이디", SORTS[0])["아이디"] == []


def test_all_renames_include_other_comparisons(conn, load, two):
    later = load({FOLLOW + "followers_1.json": []}, day="2026-03-01").import_id
    assert load_view(conn, two[1], later).renames == []
    assert [row.old for row in all_renames(conn)] == [RENAMED_BOTH[0], RENAMED_ONE[0]]
    assert len(list_snapshots(conn)) == 3


def test_pair_confirmed_elsewhere_is_listed(conn, load, two):
    """다른 비교에서 확정한 쌍이 이번 결과에서 빠졌다면 목록에도 나와야 한다."""
    link = all_renames(conn)[0]
    decide(conn, link.link_id, "confirmed", NOW)
    # 이후 아이디의 팔로우 시각이 달라 이번 비교에서는 후보로 찾지 못한다
    later = load(
        {FOLLOW + "followers_1.json": [follower(RENAMED_BOTH[1], 1)]}, day="2026-03-01"
    ).import_id
    view = load_view(conn, two[0], later)
    assert counts(view)[RENAMES].startswith("확정 1쌍")
    assert [(row.old, row.evidence) for row in view.renames] == [
        (RENAMED_BOTH[0], ("다른 비교에서 확정한 쌍",))
    ]
