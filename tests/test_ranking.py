"""10단계: 사람 합치기, 항목별 집계, 기간, 순위와 변화. 화면은 test_ranking_screen.py."""

from contextlib import closing
from datetime import UTC, date, datetime

import pytest

from instagram_analyzer import kst
from instagram_analyzer.db import connect
from instagram_analyzer.people import People
from instagram_analyzer.ranking import (
    DEFAULT_WEIGHTS,
    ITEMS,
    NEW_VALUE,
    change_label,
    custom_periods,
    has_interactions,
    load_ranking,
    month_periods,
    ranking_table,
    scope_lines,
)
from instagram_analyzer.ranking_settings import (
    RankingSettings,
    RankingSettingsError,
    clean_username,
    load_settings,
    save_settings,
    settings_path,
)
from tests.fixtures.graph_api import USERNAME
from tests.fixtures.likes import user
from tests.fixtures.ranking import TODAY, make_ranking_data

ONE_MONTH = month_periods(TODAY, 1)


@pytest.fixture
def filled(graph, data_dir, tmp_path):
    make_ranking_data(data_dir, tmp_path, graph)
    with closing(connect(data_dir / "app.db")) as conn:
        yield conn


def rank(conn, periods=ONE_MONTH, weights=DEFAULT_WEIGHTS, excluded=(), mine=()):
    return load_ranking(conn, *periods, weights, excluded, mine)


def by_name(ranking):
    return {row.username: row for row in ranking.rows}


def counts(row):
    return tuple(row.counts.values())


def add_relation(conn, import_id, section, name):
    conn.execute("INSERT INTO accounts (username) VALUES (?) ON CONFLICT DO NOTHING", (name,))
    conn.execute(
        """
        INSERT INTO relation_items (import_id, section, account_id)
        SELECT ?, ?, id FROM accounts WHERE username = ?
        """,
        (import_id, section, name),
    )


def add_snapshot(conn, followers=(), following=(), day="2026-11-30"):
    import_id = conn.execute(
        "INSERT INTO imports (sha256, file_path, snapshot_date, imported_at) "
        "VALUES ((SELECT count(*) FROM imports), '', ?, '')",
        (day,),
    ).lastrowid
    for section, names in (("followers", followers), ("following", following)):
        conn.execute("INSERT INTO sections VALUES (?, ?, ?)", (import_id, section, len(names)))
        for name in names:
            add_relation(conn, import_id, section, name)


def last_import(conn):
    return conn.execute("SELECT max(id) FROM imports").fetchone()[0]


def unfollow(conn, name):
    """최신 스냅샷의 두 목록에서 지운다."""
    conn.execute(
        "DELETE FROM relation_items WHERE import_id = ? "
        "AND account_id = (SELECT id FROM accounts WHERE username = ?)",
        (last_import(conn), name),
    )


# ---- 기간 ----


@pytest.mark.parametrize(
    ("today", "months", "expected"),
    [
        ("2026-12-19", 1, "2026-11-20 ~ 2026-12-19 | 2026-10-20 ~ 2026-11-19"),
        ("2026-12-19", 3, "2026-09-20 ~ 2026-12-19 | 2026-06-20 ~ 2026-09-19"),
        ("2026-12-19", 6, "2026-06-20 ~ 2026-12-19 | 2025-12-20 ~ 2026-06-19"),
        ("2026-12-19", 12, "2025-12-20 ~ 2026-12-19 | 2024-12-20 ~ 2025-12-19"),
        ("2026-03-31", 1, "2026-03-01 ~ 2026-03-31 | 2026-02-01 ~ 2026-02-28"),
        ("2028-03-30", 1, "2028-03-01 ~ 2028-03-30 | 2028-01-31 ~ 2028-02-29"),
        ("2026-01-15", 1, "2025-12-16 ~ 2026-01-15 | 2025-11-16 ~ 2025-12-15"),
    ],
)
def test_month_periods(today, months, expected):
    periods = month_periods(date.fromisoformat(today), months)
    assert " | ".join(map(str, periods)) == expected


def test_custom_periods_have_same_length():
    period, previous = custom_periods(date(2026, 12, 1), date(2026, 12, 10))
    assert str(period) == "2026-12-01 ~ 2026-12-10"
    assert str(previous) == "2026-11-21 ~ 2026-11-30"
    day = date(2026, 12, 1)
    assert str(custom_periods(day, day)[1]) == "2026-11-30 ~ 2026-11-30"


def test_dates_are_korean():
    assert kst.kst_date("2026-12-18T14:59:59+00:00") == date(2026, 12, 18)
    assert kst.kst_date("2026-12-18T15:00:00+00:00") == date(2026, 12, 19)
    assert kst.kst_date(None) is None


# ---- 가짜 데이터 전체 ----


def test_one_month_counts_and_ranks(filled):
    ranking = rank(filled)
    rows = by_name(ranking)
    # 받은 좋아요, 받은 댓글, 태그, 내가 한 좋아요, 내가 한 댓글 / 점수, 순위, 변화
    expected = {
        user(1): ((3, 2, 0, 2, 1), 11, 1, "▲4"),
        user(5): ((2, 1, 1, 0, 1), 9, 2, "▲7"),
        user(2): ((3, 0, 1, 1, 0), 7, 3, "–"),
        user(13): ((1, 1, 1, 0, 0), 6, 4, "NEW"),
        user(24): ((2, 2, 0, 0, 0), 6, 4, "▲1"),
        user(20): ((1, 0, 0, 2, 1), 5, 6, "▼1"),
        user(3): ((2, 1, 0, 0, 0), 4, 7, "▼6"),
    }
    for name, (values, score, place, change) in expected.items():
        row = rows[name]
        assert (counts(row), row.score, row.rank) == (values, score, place), name
        assert change_label(row.change) == change, name
    assert [row.rank for row in ranking.rows] == [1, 2, 3, 4, 4, 6, 7, 8, 8, 8, 8, 12, 12, 12]
    assert {name for name, row in rows.items() if row.both_ways} == {
        user(n) for n in (1, 2, 5, 20)
    }


def test_only_latest_paste_is_used(filled):
    # 6번과 9번은 rank1의 첫 붙여넣기에만 있다
    assert not {user(6), user(9)} & by_name(rank(filled)).keys()


def test_confirmed_and_igsid_renames_are_merged(filled):
    everyone = by_name(rank(filled, (None, None)))
    assert everyone[user(20)].old_usernames == (user(10),)
    assert everyone[user(24)].old_usernames == (user(4),)
    assert not {user(4), user(10)} & everyone.keys()
    # 같은 활동이 10과 20으로 두 행씩 있지만 좋아요 2번, 댓글 1번이다
    stored = filled.execute(
        "SELECT count(*) FROM my_activity JOIN accounts ON accounts.id = account_id "
        "WHERE username IN (?, ?)",
        (user(10), user(20)),
    ).fetchone()[0]
    assert stored == 5
    assert counts(everyone[user(20)])[3:] == (2, 1)
    # 최신 스냅샷에는 바꾸기 전 아이디(04)로 있지만 관계를 찾는다
    assert everyone[user(24)].relation == "맞팔"


def test_candidate_is_not_merged(filled):
    row = by_name(rank(filled))[user(21)]
    assert (counts(row), row.old_usernames) == ((0, 0, 0, 1, 0), ())
    # 이전 아이디(11)는 다른 사람으로 보므로 최신 목록에 없어 빠진다
    assert user(11) not in by_name(rank(filled))
    add_relation(filled, last_import(filled), "followers", user(11))
    row = by_name(rank(filled))[user(11)]
    assert (counts(row), row.old_usernames) == ((0, 0, 0, 1, 0), ())


def test_korean_midnight_boundary(filled):
    add_relation(filled, last_import(filled), "followers", user(17))
    assert counts(by_name(rank(filled))[user(18)]) == (0, 1, 0, 0, 0)  # 11-20 00:00:00
    before = by_name(rank(filled, (ONE_MONTH[1], None)))
    assert counts(before[user(17)]) == (0, 1, 0, 0, 0)  # 11-19 23:59:59
    assert user(17) not in by_name(rank(filled))
    assert user(18) not in before


def test_custom_period_and_all(filled):
    ranking = rank(filled, custom_periods(date(2026, 12, 18), date(2026, 12, 19)))
    assert [(row.username, change_label(row.change)) for row in ranking.rows] == [
        (user(5), "NEW")
    ]
    everything = rank(filled, (None, None))
    assert not everything.compared
    assert "변화" not in ranking_table(everything)
    assert by_name(everything)[user(3)].counts["comments_received"] == 5


def test_me_and_liked_comments_are_not_ranked(filled):
    names = by_name(rank(filled, (None, None))).keys()
    assert USERNAME not in names
    assert user(23) not in names  # liked_comment에만 있다
    assert filled.execute("SELECT count(*) FROM comments WHERE username = ?", (USERNAME,)).fetchone()[0] == 2


def test_excluded_person_leaves_ranking(filled):
    # 이전 아이디로 넣어도, 같은 사람을 두 번 넣어도 한 사람이 빠진다
    ranking = rank(filled, excluded=[user(5), user(10), user(20), USERNAME])
    assert ranking.excluded_count == 2
    rows = by_name(ranking)
    assert not {user(5), user(10), user(20)} & rows.keys()
    assert rows[user(2)].rank == 2
    assert rows[user(24)].rank == 3


def test_weights(filled):
    only_tags = dict.fromkeys(ITEMS, 0) | {"tags_received": 10}
    ranking = rank(filled, weights=only_tags)
    assert [(row.rank, row.username, row.score) for row in ranking.rows] == [
        (1, user(2), 10),
        (1, user(5), 10),
        (1, user(13), 10),
    ]
    assert by_name(ranking)[user(5)].both_ways  # 가중치가 0인 항목으로도 양방향이다
    assert rank(filled, weights=dict.fromkeys(ITEMS, 0)).rows == []


def test_relations(filled):
    rows = by_name(rank(filled))
    assert [rows[user(n)].relation for n in (1, 13, 5)] == ["맞팔", "나만 팔로우", "상대만 팔로우"]
    assert {row.relation for row in rows.values()} == {"맞팔", "나만 팔로우", "상대만 팔로우"}


# ---- 팔로우 관계가 없는 사람 빼기 ----


def test_unrelated_people_are_left_out(filled):
    ranking = rank(filled)
    assert user(11) not in by_name(ranking)
    assert ranking.unrelated_count == 3  # 이번 구간의 11, 비교 구간의 9·17
    everything = rank(filled, (None, None))
    assert not {user(n) for n in (9, 11, 16, 17)} & by_name(everything).keys()
    assert everything.unrelated_count == 4
    # 점수가 없으면 세지 않고, 제외 목록에도 있는 사람은 "제외"로만 센다
    only_tags = dict.fromkeys(ITEMS, 0) | {"tags_received": 1}
    assert rank(filled, weights=only_tags).unrelated_count == 0
    ranking = rank(filled, excluded=[user(11), user(17)])
    assert (ranking.excluded_count, ranking.unrelated_count) == (2, 1)


def test_unrelated_person_takes_no_rank(filled):
    """이번·비교 구간 모두 처음부터 없던 사람처럼 순위를 매긴다(제외 목록과 같은 결과)."""
    before = by_name(rank(filled))
    expected = rank(filled, excluded=[user(1)])
    unfollow(filled, user(1))
    ranking = rank(filled)
    assert ranking.rows == expected.rows
    assert ranking.unrelated_count == 4
    rows = by_name(ranking)
    assert (before[user(5)].rank, rows[user(5)].rank) == (2, 1)
    assert (before[user(5)].previous_rank, rows[user(5)].previous_rank) == (9, 8)
    assert change_label(rows[user(13)].change) == "NEW"


def test_unrelated_person_in_previous_period_only(db):
    """비교 구간에서 1위였어도 지금 관계가 없으면 앞 순위를 차지하지 않는다."""
    for _ in range(3):
        add_tag(db, "example_gone", "2026-11-10T03:00:00+00:00")
    add_tag(db, "example_a", "2026-11-10T03:00:00+00:00")
    add_tag(db, "example_a")
    add_tag(db, "example_b")
    add_snapshot(db, ["example_gone", "example_a"], day="2026-11-01")  # 전에는 팔로워였다
    add_snapshot(db, ["example_a"], ["example_b"])
    ranking = rank(db)
    assert [(row.username, change_label(row.change)) for row in ranking.rows] == [
        ("example_a", "–"),
        ("example_b", "NEW"),
    ]
    assert ranking.unrelated_count == 1


def test_old_username_in_snapshot_is_related(db):
    """최신 목록에 이전 아이디로만 있어도 확정 쌍이나 IGSID로 합쳐진 사람은 남는다."""
    add_sync(db, 1, "2026-12-01")
    add_sync(db, 2, "2026-12-08")
    confirm(db, "example_old", "example_new")
    add_commenter(db, "9", "example_before", 1, 1)
    add_commenter(db, "9", "example_after", 2, 2)
    for name in ("example_new", "example_after", "example_stranger"):
        add_tag(db, name)
    add_snapshot(db, followers=["example_old"], following=["example_before"])
    ranking = rank(db)
    assert {row.username: row.relation for row in ranking.rows} == {
        "example_old": "상대만 팔로우",  # 표시는 마지막으로 본 아이디다(example_new와 한 사람)
        "example_after": "나만 팔로우",
    }
    assert by_name(ranking)["example_old"].old_usernames == ("example_new",)
    assert ranking.unrelated_count == 1


@pytest.mark.parametrize("missing", ["followers", "following"])
def test_missing_list_is_unknown(filled, missing):
    filled.execute(
        "DELETE FROM sections WHERE import_id = ? AND section = ?", (last_import(filled), missing)
    )
    ranking = rank(filled)  # 앞 스냅샷에 두 목록이 있어도 쓰지 않는다
    assert (ranking.rows, ranking.unrelated_count) == ([], None)


def test_no_snapshot_is_unknown_but_empty_lists_are_not(db):
    add_tag(db, "example_a")
    assert (rank(db).rows, rank(db).unrelated_count) == ([], None)
    add_snapshot(db)  # 두 목록이 있고 0명이면 "모름"이 아니다
    assert (rank(db).rows, rank(db).unrelated_count) == ([], 1)


def test_table_and_scope(filled):
    ranking = rank(filled)
    table = ranking_table(ranking)
    assert list(table) == [
        "순위", "변화", "아이디", "관계", "받은 좋아요", "받은 댓글", "태그",
        "내가 한 좋아요", "내가 한 댓글", "종합 점수", "양방향", "이전 아이디",
    ]  # fmt: skip
    assert table["아이디"][0] == f"https://www.instagram.com/{user(1)}/"
    assert table["변화"][3] == NEW_VALUE
    found = ranking_table(ranking, " @USER04 ")  # 이전 아이디로도 찾고 순위는 그대로다
    assert (found["순위"], found["이전 아이디"]) == ([4], [user(4)])
    assert ranking_table(ranking, "nobody")["순위"] == []
    assert scope_lines(ranking.scope) == [
        "받은 좋아요는 붙여넣은 게시물 6개 / 전체 게시물 9개만 반영",
        "받은 좋아요와 태그는 게시물을 올린 날짜로 기간을 나눔",
        "마지막 ZIP 기준일: 2026-12-18",
        "마지막 Graph API 받은 시각: 2026-12-19 09:00 (한국 시간)",
    ]


# ---- 직접 넣은 행으로 확인하는 경우 ----


@pytest.fixture
def db(conn):
    conn.execute("PRAGMA foreign_keys = OFF")  # 필요한 표의 행만 넣는다
    return conn


def add_sync(conn, sync_id, day, username=USERNAME):
    conn.execute(
        "INSERT INTO api_syncs (id, fetched_at, ig_user_id, ok) VALUES (?, ?, '1', 1)",
        (sync_id, f"{day}T03:00:00+00:00"),
    )
    conn.execute(
        "INSERT INTO account_metrics (sync_id, username) VALUES (?, ?)", (sync_id, username)
    )


def add_commenter(conn, from_id, username, first, last):
    conn.execute(
        "INSERT INTO commenter_usernames VALUES (?, ?, ?, ?)", (from_id, username, first, last)
    )


def add_comment(conn, from_id, username, time="2026-12-10T03:00:00+00:00"):
    conn.execute(
        """
        INSERT INTO comments (comment_id, media_id, from_id, username, commented_at,
                              first_sync_id, last_sync_id)
        VALUES ((SELECT count(*) FROM comments), '1', ?, ?, ?, 1, 1)
        """,
        (from_id, username, time),
    )


def add_tag(conn, username, time="2026-12-10T03:00:00+00:00"):
    conn.execute(
        """
        INSERT INTO tagged_media (media_id, owner_username, posted_at, first_sync_id, last_sync_id)
        VALUES ((SELECT count(*) FROM tagged_media), ?, ?, 1, 1)
        """,
        (username, time),
    )


def confirm(conn, old, new):
    ids = []
    for name in (old, new):
        conn.execute("INSERT INTO accounts (username) VALUES (?) ON CONFLICT DO NOTHING", (name,))
        ids += conn.execute("SELECT id FROM accounts WHERE username = ?", (name,)).fetchone()
    conn.execute(
        """
        INSERT INTO username_links (old_account_id, new_account_id, status, found_at)
        VALUES (?, ?, 'confirmed', '')
        """,
        ids,
    )


def test_first_and_last_day_are_included(db):
    names = []
    for name, time in {
        "example_before": "2026-11-19T14:59:59+00:00",
        "example_first": "2026-11-19T15:00:00+00:00",
        "example_last": "2026-12-19T14:59:59+00:00",
        "example_after": "2026-12-19T15:00:00+00:00",
        "example_unknown": None,
    }.items():
        add_tag(db, name, time)
        names.append(name)
    add_snapshot(db, names)
    assert by_name(rank(db)).keys() == {"example_first", "example_last"}
    assert len(rank(db, (None, None)).rows) == 5  # 날짜를 모르는 기록은 전체에서만 센다


def test_links_and_igsid_join_into_one_person(db):
    """A → B는 사용자가 확정했고 B → C는 IGSID가 같다."""
    add_sync(db, 1, "2026-12-01")
    add_sync(db, 2, "2026-12-08")
    confirm(db, "Example_A", "example_b")
    add_commenter(db, "9", "example_b", 1, 1)
    add_commenter(db, "9", "example_c", 2, 2)
    add_comment(db, "9", "example_c")
    add_tag(db, "example_a")
    add_tag(db, "EXAMPLE_B")
    add_snapshot(db, ["example_a"])
    (row,) = rank(db).rows
    assert (row.username, row.old_usernames) == ("example_c", ("example_b", "example_a"))
    assert counts(row) == (0, 1, 2, 0, 0)


def test_username_taken_over_by_another_person(db):
    """9번이 쓰던 아이디를 8번이 이어 쓰면 두 사람이다. 아이디만 있는 기록은 8번 것이다."""
    add_sync(db, 1, "2026-12-01")
    add_sync(db, 2, "2026-12-08")
    add_commenter(db, "9", "example_shared", 1, 1)
    add_commenter(db, "9", "example_moved", 2, 2)
    add_commenter(db, "8", "example_shared", 2, 2)
    for from_id, username in (("9", "example_shared"), ("9", "example_moved"), ("8", "example_shared")):
        add_comment(db, from_id, username)
    add_tag(db, "example_shared")
    add_snapshot(db, ["example_moved", "example_shared"])
    rows = by_name(rank(db))
    assert counts(rows["example_moved"]) == (0, 2, 0, 0, 0)
    assert counts(rows["example_shared"]) == (0, 1, 1, 0, 0)


def test_username_changed_back_is_the_latest(db):
    add_sync(db, 1, "2026-12-01")
    add_sync(db, 2, "2026-12-08")
    add_sync(db, 3, "2026-12-15")
    add_commenter(db, "9", "example_a", 1, 3)
    add_commenter(db, "9", "example_b", 2, 2)
    assert People(db).usernames(People(db).by_igsid("9")) == ["example_a", "example_b"]


def test_every_own_username_is_removed(db):
    add_sync(db, 1, "2026-12-01", "example_me_old")
    add_sync(db, 2, "2026-12-08")
    db.execute("INSERT INTO folder_account VALUES (1, 'example_me_zip')")
    names = ("example_me_old", USERNAME, "example_me_zip", "example_me_token", "example_a")
    for name in names:
        add_tag(db, name)
    add_snapshot(db, names)
    assert by_name(rank(db, mine=["Example_Me_Token"])).keys() == {"example_a"}


def test_unknown_commenter_is_reported(db):
    add_comment(db, None, None)
    add_comment(db, "7", None)
    add_comment(db, None, "example_a")
    add_snapshot(db, ["example_a"])
    ranking = rank(db)
    assert [row.username for row in ranking.rows] == ["example_a"]
    assert "작성자를 알 수 없는 댓글 2개는 세지 않음" in scope_lines(ranking.scope)


def test_empty_db(conn):
    assert not has_interactions(conn)
    ranking = rank(conn)
    assert ranking.rows == [] and ranking.excluded_count == 0
    assert ranking.unrelated_count is None
    assert scope_lines(ranking.scope)[2:] == [
        "마지막 ZIP 기준일: 없음",
        "마지막 Graph API 받은 시각: 없음",
    ]


def test_ranking_does_not_change_db(filled):
    before = filled.total_changes
    rank(filled)
    assert filled.total_changes == before


# ---- 설정 파일 ----


def test_settings_are_saved_per_folder(data_dir):
    assert load_settings(data_dir) == RankingSettings(DEFAULT_WEIGHTS, [])
    assert not data_dir.exists()  # 읽기만 해서는 만들지 않는다
    changed = RankingSettings(DEFAULT_WEIGHTS | {"tags_received": 0}, [user(1)])
    save_settings(data_dir, changed)
    assert load_settings(data_dir) == changed
    assert load_settings(data_dir / "accounts" / "account-2") == RankingSettings()
    assert [path.name for path in data_dir.iterdir()] == ["ranking.json"]


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        '{"weights": {}}',
        '{"weights": [], "excluded": []}',
        '{"weights": {"likes_received": 11, "comments_received": 2, "tags_received": 3, '
        '"likes_given": 1, "comments_given": 2}}',
        '{"excluded": "example_user01"}',
        '{"excluded": ["../x"]}',
        '{"other": 1}',
    ],
)
def test_broken_settings_are_an_error(data_dir, content):
    data_dir.mkdir()
    settings_path(data_dir).write_text(content, encoding="utf-8")
    with pytest.raises(RankingSettingsError):
        load_settings(data_dir)


def test_clean_username():
    assert clean_username(" @Example_User01 ") == user(1)
    for text in ("", "@", "한글", "a b", "a" * 31):
        with pytest.raises(RankingSettingsError):
            clean_username(text)


def test_today_is_korean_date(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 18, 15, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(kst, "datetime", Clock)
    assert kst.today() == date(2026, 12, 19)
