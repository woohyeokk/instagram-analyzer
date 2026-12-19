"""좋아요 붙여넣기의 게시물 선택, 저장, 기록."""

import hashlib
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from io import FileIO

import pytest

from instagram_analyzer import db, likes_store
from instagram_analyzer.api_sync import sync
from instagram_analyzer.db import connect
from instagram_analyzer.likes_paste import LikesPasteError, extract
from instagram_analyzer.likes_store import (
    completion_line,
    find_post,
    latest_likers,
    list_posts,
    paste_table,
    post_labels,
    preview_table,
    save_paste,
)
from instagram_analyzer.token_store import connect_token
from tests.conftest import NOW
from tests.fixtures.graph_api import FAKE_TOKEN, USERNAME
from tests.fixtures.likes import page, person, sample_html, sample_text, user

POST_2 = "18000000000000002"  # 좋아요 20
POST_7 = "18000000000000007"  # 좋아요 수를 숨긴 게시물


@pytest.fixture
def posts(graph, conn, data_dir):
    sync(conn, data_dir, connect_token(data_dir, FAKE_TOKEN, NOW), NOW)
    return list_posts(conn)


@pytest.fixture
def save(posts, conn, data_dir):
    def run(extraction, included=None, media_id=POST_2, now=NOW):
        if included is None:
            included = {liker.username for liker in extraction.likers}
        return save_paste(conn, data_dir, media_id, extraction, included, now)

    return run


class FullDisk(FileIO):
    """조금 쓰다가 실패하는 파일."""

    def write(self, data):
        super().write(data[:10])
        raise OSError("disk full")


def rows(conn, table):
    return conn.execute(f"SELECT * FROM {table}").fetchall()


def raw_files(data_dir):
    return sorted(p.relative_to(data_dir).as_posix() for p in data_dir.glob("raw/*/likes-*"))


def test_posts_newest_first_with_labels(posts):
    labels = list(post_labels(posts).values())
    assert labels[0] == "2026-01-07 12:00 · 가짜 게시물 7 🙂 · 좋아요 알 수 없음"
    assert labels[1] == "2026-01-06 12:00 · (본문 없음) · 좋아요 60"
    assert len(labels) == 7
    long = replace(posts[0], caption="가" * 31)
    twins = post_labels([long, replace(long, media_id="2")])
    assert [label[-4:] for label in twins.values()] == ["(#1)", "(#2)"]
    assert "가" * 30 + "…" in twins["2"]


@pytest.mark.parametrize(
    "url",
    [
        "https://www.instagram.com/p/example02/",
        " https://www.instagram.com/reel/example02/?igsh=abc ",
        "https://www.instagram.com/example_me/p/example02",
        "/p/example02#x",
    ],
)
def test_find_post_by_url(posts, url):
    assert find_post(posts, url).media_id == POST_2


@pytest.mark.parametrize(
    "url",
    ["", "example02", "https://www.instagram.com/p/example0/", "/p/Example02/", "/tip/example02/"],
)
def test_unknown_url_selects_nothing(posts, url):
    assert find_post(posts, url) is None


def test_completion_line(posts):
    post = find_post(posts, "/p/example02/")
    assert completion_line(18, post) == (
        "붙여넣은 18명 / API 좋아요 수 20 (2026-12-20 12:00) → 수집 완료율 90.0%"
    )
    assert "완료율" not in completion_line(1, replace(post, like_count=0))
    assert "API 좋아요 수 없음" in completion_line(1, posts[0])
    assert "게시물을 고르면" in completion_line(1, None)


def test_hidden_like_count_does_not_use_older_value(graph, posts, conn, data_dir):
    graph.posts[5].pop("like_count")  # 2번 게시물
    sync(conn, data_dir, connect_token(data_dir, FAKE_TOKEN, NOW), NOW + timedelta(days=1))
    assert find_post(list_posts(conn), "/p/example02/").like_count is None


def test_preview_marks_me_and_unsure():
    table = preview_table(extract("", sample_text()), USERNAME)
    assert table["포함"] == [True] * 5
    assert table["아이디"][3:] == ["example", USERNAME]
    assert table["확인 필요"] == ["", "", "", "확인 필요", "확인 필요"]
    assert table["내 계정"] == ["", "", "", "", "내 계정"]
    assert table["표시 이름"][1] == ""
    assert set(table["추출 방법"]) == {"글자 규칙"}


def test_save_keeps_raw_and_skips_unchecked(save, conn, data_dir):
    extraction = extract(sample_html(), "")
    included = {liker.username for liker in extraction.likers} - {user(1), USERNAME}
    result = save(extraction, included)
    assert (result.is_new, result.liker_count) == (True, 16)

    path = f"raw/2026-12-20/likes-{POST_2}-120000.html"
    assert raw_files(data_dir) == [path]
    content = (data_dir / path).read_bytes()
    assert content == sample_html().encode()
    sha256 = hashlib.sha256(content).hexdigest()
    assert rows(conn, "like_pastes") == [
        (1, POST_2, sha256, path, "html", "2026-12-20T03:00:00+00:00", 16, 20, 1)
    ]
    saved = latest_likers(conn, POST_2)
    assert [(x.position, x.username) for x in saved[:2]] == [(2, user(2)), (4, user(3))]
    assert (saved[0].display_name, saved[0].method) == ("Example & Co", "link")
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 0


def test_same_and_changed_pastes(save, conn, data_dir):
    first = extract(page(person(user(1)), person(user(2))), "")
    second = extract("", f"{user(2)}\r\n가짜 이름\r\n")
    assert save(first).is_new
    again = save(first, {user(1)}, now=NOW + timedelta(hours=1))
    assert (again.is_new, again.liker_count) == (False, 2)
    assert len(raw_files(data_dir)) == len(rows(conn, "like_pastes")) == 1

    assert save(second).is_new  # 같은 초라도 확장자가 다르다
    third = extract(page(person(user(3))), "")
    assert save(third).is_new
    assert raw_files(data_dir) == [
        f"raw/2026-12-20/likes-{POST_2}-120000{end}" for end in ("-2.html", ".html", ".txt")
    ]
    text_file = data_dir / f"raw/2026-12-20/likes-{POST_2}-120000.txt"
    assert text_file.read_bytes() == second.content.encode()  # 줄바꿈도 그대로
    assert [x.username for x in latest_likers(conn, POST_2)] == [user(3)]
    assert len(rows(conn, "post_likers")) == 4  # 전 이력은 남는다

    assert save(first, media_id=POST_7).is_new  # 다른 게시물이면 같은 내용도 저장한다
    assert [x.username for x in latest_likers(conn, POST_7)] == [user(1), user(2)]
    assert latest_likers(conn, "18000000000000001") == []
    table = paste_table(conn)
    assert table["게시물"][:2] == [
        "2026-01-07 12:00 · 가짜 게시물 7 🙂",
        "2026-01-02 12:00 · 가짜 게시물 2 🙂",
    ]
    assert table["인원"] == ["2", "1", "1", "2"]
    assert table["API 좋아요 수"] == ["알 수 없음", "20", "20", "20"]
    assert table["완료율"] == ["", "5.0%", "5.0%", "10.0%"]
    assert table["방식"] == ["HTML(링크)", "HTML(링크)", "글자", "HTML(링크)"]
    assert table["붙여넣은 시각"][0] == "2026-12-20 12:00:00"


def test_nothing_checked_is_not_saved(save, conn, data_dir):
    with pytest.raises(LikesPasteError, match="체크된 사람이 없어"):
        save(extract(sample_html(), ""), set())
    assert raw_files(data_dir) == rows(conn, "like_pastes") == []


@pytest.mark.parametrize("failure", ["write", "database", "unknown post"])
def test_failure_leaves_nothing(save, conn, data_dir, monkeypatch, failure):
    media_id = POST_2
    if failure == "write":
        monkeypatch.setattr(likes_store.Path, "open", FullDisk)
    elif failure == "database":
        # 커밋할 때 실패하게 한다. 이때 원본 파일은 이미 쓰여 있다.
        conn.execute(
            "CREATE TABLE late (id TEXT REFERENCES posts (media_id)"
            " DEFERRABLE INITIALLY DEFERRED)"
        )
        conn.execute(
            "CREATE TRIGGER fail AFTER INSERT ON post_likers"
            " BEGIN INSERT INTO late VALUES ('없음'); END"
        )
    else:
        media_id = "123"
    with pytest.raises((OSError, db.sqlite3.Error)):
        save(extract(sample_html(), ""), media_id=media_id, now=NOW + timedelta(days=3))
    monkeypatch.undo()
    assert raw_files(data_dir) == []
    assert not (data_dir / "raw" / "2026-12-23").exists()
    assert rows(conn, "like_pastes") == rows(conn, "post_likers") == []
    assert not conn.in_transaction


def test_version_4_db_is_upgraded(data_dir, monkeypatch):
    path = data_dir / "app.db"
    with monkeypatch.context() as patch:
        patch.setattr(db, "SCHEMA_VERSION", 4)  # 8단계 프로그램이 만든 DB
        with closing(connect(path)) as old:
            old.execute(
                "INSERT INTO api_syncs (id, fetched_at, ig_user_id, ok) VALUES (1, '2026', '1', 1)"
            )
            old.execute("INSERT INTO posts VALUES ('5', '1', NULL, NULL, NULL, 'x', 1, 1)")
            before = list(old.iterdump())
    with closing(connect(path)) as new:
        assert new.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert set(before) <= set(new.iterdump())
        assert rows(new, "like_pastes") == []
        assert completion_line(1, list_posts(new)[0]).endswith("(숨겼거나 받지 못함)")
