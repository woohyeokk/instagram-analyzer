"""지표 계산. 데이터는 tests/fixtures/metrics.py의 가짜 값이다."""

from datetime import date, datetime

import pytest

from instagram_analyzer.api_sync import sync
from instagram_analyzer.compare import list_snapshots
from instagram_analyzer.graph_api import GraphApiError
from instagram_analyzer.metrics import (
    ALL,
    PERIODS,
    ApiPoint,
    Counts,
    compare_sources,
    comparison_text,
    follow_rows,
    load_api_points,
    load_posts,
    load_snapshot_points,
    nearest,
    period_for,
    post_count_rows,
    post_history,
    snapshot_rows,
    snapshot_table,
    within,
)
from instagram_analyzer.ranking import month_periods
from instagram_analyzer.relation_view import load_view
from instagram_analyzer.token_store import load_token
from tests.fixtures.export_zip import FOLLOW, follower, following
from tests.fixtures.metrics import TODAY, at, make_metrics_data, media_id


@pytest.fixture
def filled(graph, conn, data_dir, tmp_path):
    make_metrics_data(data_dir, tmp_path, graph)
    return conn


def files(followers, followings=("a",)):
    return {
        FOLLOW + "followers_1.json": [follower(f"example_{n}") for n in followers],
        FOLLOW + "following.json": {
            "relationships_following": [following(f"example_{n}") for n in followings]
        },
    }


# ---- 기간 ----


def test_periods_match_ranking():
    assert PERIODS == ("전체", "1M", "3M", "6M", "1Y")
    assert period_for(ALL, TODAY) is None
    assert period_for("3M", TODAY) == month_periods(TODAY, 3)[0]
    assert str(period_for("1M", TODAY)) == "2026-11-21 ~ 2026-12-20"


def test_period_keeps_both_ends_and_previous_comparison(filled):
    points = load_snapshot_points(filled)
    api = load_api_points(filled)
    month = period_for("1M", TODAY)
    cut = within(points, month)
    assert [p.label for p in cut] == ["2026-11-21", "2026-12-19"]  # 시작일도 들어간다
    # 기간의 첫 줄도 기간 밖의 직전 스냅샷(10-17)과 비교한 값이다
    assert cut[0] == points[3] and cut[0].previous == points[2].counts
    assert [p.day.isoformat() for p in within(api, month)] == [
        "2026-11-21",
        "2026-12-12",
        "2026-12-20",
    ]
    assert within(points, None) == points


# ---- ① ZIP ----


def test_numbers_match_relations_screen(filled):
    snapshots = list_snapshots(filled)
    points = load_snapshot_points(filled)
    assert len(points) == 5
    for i, (snapshot, point) in enumerate(zip(snapshots, points, strict=True)):
        view = load_view(filled, snapshots[i - 1].id if i else None, snapshot.id)
        summary, counts = view.summary, point.counts
        assert summary.followers == f"{counts.followers:,}명"
        assert summary.following == f"{counts.following:,}명"
        assert summary.mutual == f"{counts.mutual:,}명"
        if i:
            cards = {card.key: card.count for card in view.change_cards}
            assert cards["new_followers"] == f"{point.new_followers:,}명"
            assert cards["lost_followers"] == f"{point.lost_followers:,}명"


def test_snapshot_table_excludes_confirmed_rename(filled):
    table = snapshot_table(load_snapshot_points(filled))
    rows = list(zip(*table.values(), strict=True))
    assert list(table) == [
        *("기준일", "팔로워", "팔로잉", "맞팔"),
        *("팔로워 증감", "팔로잉 증감", "맞팔 증감", "새 팔로워", "사라진 팔로워"),
    ]
    assert rows[0] == ("2026-06-20", "182", "149", "122", *["–"] * 5)
    # 11-21에 아이디를 바꾼 한 명은 새 팔로워에도 사라진 팔로워에도 없다
    assert rows[3] == ("2026-11-21", "209", "164", "141", "+8", "+1", "+2", "11", "3")
    for point in load_snapshot_points(filled)[1:]:
        gained = point.counts.followers - point.previous.followers
        assert gained == point.new_followers - point.lost_followers


def test_single_snapshot(conn, load):
    load(files("abc"))
    (point,) = load_snapshot_points(conn)
    assert point.counts == Counts(3, 1, 1) and point.previous is None
    assert snapshot_table([point])["사라진 팔로워"] == ["–"]
    assert [(r["구분"], r["수"]) for r in snapshot_rows([point])] == [
        ("팔로워", 3),
        ("팔로잉", 1),
        ("맞팔", 1),
    ]


def test_missing_file_is_not_zero(conn, load):
    load(files("abc"), day="2026-12-01")
    load({FOLLOW + "followers_1.json": [follower("example_a")]}, day="2026-12-10")
    points = load_snapshot_points(conn)
    table = snapshot_table(points)
    assert (table["팔로워"][1], table["팔로워 증감"][1]) == ("1", "-2")
    assert table["팔로잉"][1] == table["맞팔"][1] == table["팔로잉 증감"][1] == "비교 불가"
    assert [r["구분"] for r in snapshot_rows(points[1:])] == ["팔로워"]


def test_same_day_snapshots_draw_last_only(conn, load):
    load(files("abc"), day="2026-12-01")
    load(files("abcd"), day="2026-12-01", suffix="later")
    points = load_snapshot_points(conn)
    assert snapshot_table(points)["기준일"] == ["2026-12-01 (#1)", "2026-12-01 (#2)"]
    assert snapshot_rows(points)[0] == {"날짜": date(2026, 12, 1), "구분": "팔로워", "수": 4}
    assert len(snapshot_rows(points)) == 3


# ---- ② API ----


def test_api_uses_last_success_of_the_day(filled):
    points = load_api_points(filled)
    assert [p.day.isoformat() for p in points] == [
        *("2026-08-22", "2026-10-17", "2026-11-21", "2026-12-12", "2026-12-20"),
    ]
    assert points[3] == ApiPoint(date(2026, 12, 12), 214, 166, 9)  # 09:00의 213이 아니다
    assert [r["수"] for r in follow_rows(points)][-2:] == [217, 167]
    assert [r["수"] for r in post_count_rows(points)] == [5, 7, 8, 9, 10]


def test_failure_after_success_and_korean_midnight(graph, filled, data_dir):
    stored = load_token(data_dir)
    graph.fail(2, status=500)
    with pytest.raises(GraphApiError):
        sync(filled, data_dir, stored, at("2026-12-20 23:00"))
    assert load_api_points(filled)[-1].followers == 217
    graph.error = None
    graph.profile["followers_count"] = 300
    del graph.profile["follows_count"]
    # UTC로는 아직 12-20이지만 한국 시간으로는 12-21이다
    sync(filled, data_dir, stored, at("2026-12-21 00:30"))
    points = load_api_points(filled)
    assert points[-2].followers == 217
    assert points[-1] == ApiPoint(date(2026, 12, 21), 300, None, 10)
    assert [r["구분"] for r in follow_rows(points[-1:])] == ["팔로워"]


# ---- ③ 비교 ----


def test_nearest_day():
    points = [ApiPoint(date(2026, 12, day), day, day, 1) for day in (1, 10, 14, 20)]
    for day, found in ((1, 1), (5, 1), (9, 10), (12, 14), (17, 20), (31, 20)):  # 12·17은 앞뒤 같음
        assert nearest(points, date(2026, 12, day)).followers == found
    assert nearest([], date(2026, 12, 1)) is None


def test_compare_sources(filled):
    snapshots, api = load_snapshot_points(filled), load_api_points(filled)
    found = compare_sources(snapshots, api)
    assert (found.zip_day.isoformat(), found.api_day.isoformat()) == ("2026-12-19", "2026-12-20")
    assert not found.same_day
    assert comparison_text(found.followers) == ("ZIP 216명 / API 217명", "API가 1명 많음")
    assert comparison_text(found.following) == ("ZIP 169명 / API 167명", "ZIP이 2명 많음")
    assert compare_sources(snapshots, []) is None
    assert compare_sources([], api) is None


def test_comparison_text():
    assert comparison_text((1200, 1200)) == ("ZIP 1,200명 / API 1,200명", "같음")
    assert comparison_text((None, 3)) == ("ZIP 알 수 없음 / API 3명", "알 수 없음")


# ---- ④ 게시물 ----


def test_posts_use_latest_metrics(filled):
    posts = load_posts(filled)
    assert [p.label for p in posts][:2] == ["2026-03-14 #1", "2026-04-25 #2"]
    assert [p.likes for p in posts] == [42, 55, 38, 71, 64, 49, 83, 58, 76, 61]
    assert [p.comments for p in posts] == [3, 6, 2, 11, 8, 4, 14, 5, 9, 7]
    assert all(p.in_last_sync for p in posts)


def test_post_missing_from_last_sync(graph, filled, data_dir):
    del graph.posts[0]  # 지운 게시물
    del graph.posts[0]["like_count"]  # 좋아요 수를 숨긴 게시물
    sync(filled, data_dir, load_token(data_dir), at("2026-12-21 09:00"))
    first, second, *rest = load_posts(filled)
    assert (first.label, first.likes, first.in_last_sync) == ("2026-03-14 #1", 42, False)
    assert (second.likes, second.comments, second.in_last_sync) == (None, 6, True)
    assert all(p.in_last_sync for p in rest)


def test_post_history_has_every_success(filled):
    rows = post_history(filled, media_id(8))
    likes = [(r["날짜"], r["수"]) for r in rows if r["구분"] == "좋아요"]
    assert likes == [
        (datetime(2026, 11, 21, 21, 0), 46),
        (datetime(2026, 12, 12, 9, 0), 52),
        (datetime(2026, 12, 12, 21, 30), 55),
        (datetime(2026, 12, 20, 9, 0), 58),
    ]
    assert [r["수"] for r in rows if r["구분"] == "댓글"] == [1, 3, 4, 5]


def test_empty_db(conn):
    assert load_snapshot_points(conn) == load_api_points(conn) == load_posts(conn) == []
