import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

import import_export
from instagram_analyzer.db import SCHEMA_VERSION, SchemaVersionError, connect
from instagram_analyzer.export_reader import ExportReadError
from instagram_analyzer.importer import (
    ZipLocationError,
    import_zip,
    snapshot_date_for,
)
from tests.fixtures.export_zip import (
    ACTIVITY,
    FOLLOW,
    TIME,
    comment,
    follower,
    labeled,
    liked_post,
    sample_files,
    write_zip,
)

TABLES = ("imports", "sections", "accounts", "relation_items", "my_activity")
NOW = datetime(2026, 12, 20, 3, 0, tzinfo=UTC)
WHEN = datetime.fromtimestamp(TIME, UTC).isoformat()
FOLLOWERS = FOLLOW + "followers_1.json"
COMMENTS = ACTIVITY + "comments/post_comments_1.json"
LIKES = ACTIVITY + "likes/liked_posts.json"


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def conn(data_dir):
    with closing(connect(data_dir / "app.db")) as conn:
        yield conn


@pytest.fixture
def make_zip(data_dir):
    def make(files, day="2026-12-14", suffix="abc"):
        folder = data_dir / "raw" / day
        folder.mkdir(parents=True, exist_ok=True)
        return write_zip(folder / f"instagram-example_me-{day}-{suffix}.zip", files)

    return make


@pytest.fixture
def load(conn, data_dir, make_zip):
    return lambda *args, **kwargs: import_zip(
        conn, make_zip(*args, **kwargs), data_dir, NOW
    )


def dump(conn):
    return {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in TABLES}


def test_schema_version_and_foreign_keys(conn, data_dir):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 1
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    connect(data_dir / "app.db").close()  # 다시 열어도 오류가 없다
    conn.execute("PRAGMA user_version = 99")
    with pytest.raises(SchemaVersionError, match="99"):
        connect(data_dir / "app.db")


def test_saves_every_section(conn, load):
    result = load(sample_files())
    assert result.is_new
    expected = {
        "followers": ["example_user01", "example_user02"],
        "following": ["example_user02", "example_user03", "example_user04"],
        "recently_unfollowed": ["example_user05"],
        "pending_follow_requests": ["example_user06"],
        "recent_follow_requests": ["example_user07"],
        "removed_suggestions": ["example_user08"],
        "blocked": ["example_user09"],
    }
    saved = {}
    for section, name, time in conn.execute(
        "SELECT section, username, event_time FROM relation_items"
        " JOIN accounts ON accounts.id = account_id ORDER BY username"
    ):
        saved.setdefault(section, []).append(name)
        assert time == WHEN
    assert saved == expected

    post = "https://www.instagram.com/p/EXAMPLE/"
    assert conn.execute(
        "SELECT kind, username, event_time, url, text, first_import_id FROM my_activity"
        " JOIN accounts ON accounts.id = account_id ORDER BY username"
    ).fetchall() == [
        ("liked_post", "example_user10", WHEN, post, None, 1),
        ("liked_comment", "example_user11", WHEN, post, None, 1),
        ("comment", "example_user12", WHEN, None, "멋진 사진이에요 😀", 1),
    ]
    counts = {name: len(users) for name, users in expected.items()}
    counts |= {"liked_posts": 1, "liked_comments": 1, "comments": 1}
    assert result.counts == counts
    assert dict(conn.execute("SELECT section, item_count FROM sections")) == counts
    path, day, at = conn.execute(
        "SELECT file_path, snapshot_date, imported_at FROM imports"
    ).fetchone()
    assert path == "raw/2026-12-14/instagram-example_me-2026-12-14-abc.zip"
    assert (day, at) == ("2026-12-14", "2026-12-20T03:00:00+00:00")


def test_same_zip_is_not_saved_twice(conn, data_dir, make_zip):
    path = make_zip(sample_files())
    first = import_zip(conn, path, data_dir, NOW)
    before = dump(conn)
    # 이름과 위치가 달라도 내용이 같으면 같은 ZIP이다
    copy = data_dir / "copy.zip"
    copy.write_bytes(path.read_bytes())
    for again in (path, copy):
        second = import_zip(conn, again, data_dir)
        assert not second.is_new
        assert second.import_id == first.import_id
        assert second.snapshot_date == first.snapshot_date
        assert second.counts == first.counts
    assert dump(conn) == before


def test_missing_section_differs_from_empty(conn, load):
    result = load({FOLLOWERS: []})
    assert result.counts == {"followers": 0}
    assert conn.execute("SELECT section, item_count FROM sections").fetchall() == [
        ("followers", 0)
    ]


def test_relations_are_saved_per_snapshot(conn, load):
    load({FOLLOWERS: [follower("example_user01"), follower("example_user02")]})
    load({FOLLOWERS: [follower("example_user02")]}, day="2026-12-15")
    rows = conn.execute(
        "SELECT import_id, username FROM relation_items"
        " JOIN accounts ON accounts.id = account_id ORDER BY import_id, username"
    ).fetchall()
    assert rows == [(1, "example_user01"), (1, "example_user02"), (2, "example_user02")]


def test_activity_is_added_only_once(conn, load):
    # 아이디·시각·주소가 없는(NULL) 항목도 같은 값이면 한 번만 저장한다
    old = [comment("example_user01", "하나"), comment("", "주인 없음", time=0)]
    likes = [liked_post("example_user02", "A")]
    load({COMMENTS: old, LIKES: likes})
    second = load(
        {
            COMMENTS: [*old, comment("example_user01", "둘")],
            LIKES: [*likes, liked_post("example_user02", "B")],
        },
        day="2026-12-15",
    )
    assert second.counts == {"liked_posts": 2, "comments": 3}  # 원본의 개수
    rows = conn.execute("SELECT kind, text, url, first_import_id FROM my_activity")
    url = "https://www.instagram.com/p/{}/"
    assert sorted(rows, key=str) == sorted(
        [
            ("comment", "하나", None, 1),
            ("comment", "주인 없음", None, 1),
            ("comment", "둘", None, 2),
            ("liked_post", None, url.format("A"), 1),
            ("liked_post", None, url.format("B"), 2),
        ],
        key=str,
    )


def test_skipped_relation_items_are_counted(conn, load):
    blocked = [
        labeled(""),
        labeled("example_user01", time=TIME),
        labeled("example_user01", time=TIME + 60),
        labeled("example_user01", time=0),
    ]
    result = load({FOLLOW + "blocked_profiles.json": blocked})
    assert result.counts == {"blocked": 4}
    assert result.missing_usernames == {"blocked": 1}
    assert result.duplicates == {"blocked": 2}
    latest = datetime.fromtimestamp(TIME + 60, UTC).isoformat()
    assert conn.execute("SELECT event_time FROM relation_items").fetchall() == [
        (latest,)
    ]


def test_first_seen_date_is_earliest_snapshot(conn, load):
    for day in ("2026-12-14", "2026-12-10", "2026-12-15"):
        # 좋아요를 다르게 넣어 ZIP마다 해시가 달라지게 한다
        files = {FOLLOWERS: [follower("example_user01")], LIKES: liked_post("a", day)}
        load(files, day=day)
    assert conn.execute(
        "SELECT first_seen_date FROM accounts WHERE username = 'example_user01'"
    ).fetchone() == ("2026-12-10",)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("2026-12-01/instagram-example.me_1-2026-12-14-aB3.zip", "2026-12-14"),
        ("2026-12-01/export.zip", "2026-12-01"),
        ("2026-12-01/instagram-example_me-2026-13-40-abc.zip", "2026-12-01"),
        ("other/export.zip", "2026-12-21"),
        ("2026-02-30/export.zip", "2026-12-21"),
    ],
)
def test_snapshot_date_rules(path, expected):
    # UTC로는 20일이지만 한국 시간으로는 21일
    now = datetime(2026, 12, 20, 15, 30, tzinfo=UTC)
    assert snapshot_date_for(Path("data/raw") / path, now) == expected


def test_failure_while_saving_leaves_nothing(conn, data_dir, make_zip):
    path = make_zip(sample_files())
    # 마지막 섹션(댓글)을 저장하는 순간 실패하게 만든다
    conn.execute(
        "CREATE TRIGGER fail BEFORE INSERT ON my_activity WHEN NEW.kind = 'comment'"
        " BEGIN SELECT RAISE(ABORT, 'test failure'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="test failure"):
        import_zip(conn, path, data_dir)
    assert dump(conn) == {table: [] for table in TABLES}

    conn.execute("DROP TRIGGER fail")
    assert import_zip(conn, path, data_dir).is_new  # 실패한 ZIP을 다시 넣을 수 있다


def test_rejected_files_leave_nothing(conn, data_dir, make_zip, tmp_path):
    outside = write_zip(tmp_path / "export.zip", sample_files())
    with pytest.raises(ZipLocationError, match="data/raw"):
        import_zip(conn, outside, data_dir)
    with pytest.raises(ExportReadError, match="찾을 수 없습니다"):
        import_zip(conn, data_dir / "none.zip", data_dir)
    with pytest.raises(ExportReadError, match="JSON 형식"):
        import_zip(conn, make_zip({"start_here.html": ""}), data_dir)
    assert dump(conn) == {table: [] for table in TABLES}


def test_command_prints_status_and_counts_only(
    monkeypatch, capsys, data_dir, make_zip
):
    monkeypatch.setattr(import_export, "DATA_DIR", data_dir)
    files = sample_files()
    del files[COMMENTS]
    files[FOLLOWERS] += [follower("example_user01")]
    path = str(make_zip(files))

    assert import_export.main([path]) == 0
    first = capsys.readouterr().out
    assert import_export.main([path]) == 0
    second = capsys.readouterr().out
    assert first.splitlines()[:3] == [
        "새로 저장함 (기준일 2026-12-14)",
        "팔로워: 3 (중복 1)",
        "팔로잉: 3",
    ]
    assert second.splitlines()[:2] == ["이미 가져옴 (기준일 2026-12-14)", "팔로워: 3"]
    assert "내가 쓴 댓글: 파일 없음" in second
    assert "example" not in first + second

    assert import_export.main([str(data_dir / "none.zip")]) == 1
    assert capsys.readouterr().err == "오류: ZIP 파일을 찾을 수 없습니다.\n"
