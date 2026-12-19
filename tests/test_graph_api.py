"""Graph API 요청, 토큰 저장, 새로 받기. 실제 네트워크는 conftest에서 막는다."""

import io
import json
import sqlite3
import traceback
from contextlib import closing
from datetime import timedelta
from urllib.error import HTTPError, URLError

import pytest

from instagram_analyzer import api_sync, graph_api
from instagram_analyzer.api_sync import result_lines, sync, sync_table, zip_comparison
from instagram_analyzer.db import SCHEMA_VERSION, connect
from instagram_analyzer.graph_api import GraphApiError, find_account, redact
from instagram_analyzer.token_store import (
    TokenError,
    connect_token,
    delete_token,
    load_token,
    token_path,
)
from tests.conftest import NOW, drop_v3
from tests.fixtures.export_zip import FOLLOW, follower, following
from tests.fixtures.graph_api import ACCOUNT_ID, FAKE_TOKEN, USERNAME


@pytest.fixture
def stored(graph, data_dir):
    return connect_token(data_dir, FAKE_TOKEN, NOW)


def assert_no_token(text):
    for secret in (FAKE_TOKEN, "FAKE%2BTOKEN", "FAKE+TOKEN"):
        assert secret not in text


def raw_files(data_dir):
    root = data_dir / "raw"
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


# ---- 토큰 저장 ----


def test_connect_saves_and_delete_removes(graph, data_dir):
    assert load_token(data_dir) is None
    saved = connect_token(data_dir, f"  {FAKE_TOKEN}\n", NOW)
    assert load_token(data_dir) == saved
    assert (saved.token, saved.account_id, saved.username) == (FAKE_TOKEN, ACCOUNT_ID, USERNAME)
    assert saved.saved_at == "2026-12-20T03:00:00+00:00"
    assert_no_token(repr(saved))
    assert [p.name for p in token_path(data_dir).parent.iterdir()] == ["graph_api.json"]
    delete_token(data_dir)
    delete_token(data_dir)  # 이미 없어도 오류가 아니다
    assert load_token(data_dir) is None


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (190, "토큰이 올바르지 않거나"),
        (10, "권한이 부족합니다"),
        (200, "권한이 부족합니다"),
        (4, "요청 한도"),
        (2, "일시적인 문제"),
        (100, "요청을 거절했습니다"),
    ],
)
def test_failed_connection_saves_nothing(graph, data_dir, code, message):
    graph.fail(code)
    with pytest.raises(GraphApiError, match=message) as caught:
        connect_token(data_dir, FAKE_TOKEN, NOW)
    assert f"오류 코드 {code}" in str(caught.value)
    assert_no_token("".join(traceback.format_exception(caught.value)))
    assert not data_dir.exists()


def test_failed_connection_keeps_old_token(stored, data_dir):
    with pytest.raises(GraphApiError, match="토큰이 올바르지"):
        connect_token(data_dir, "OTHER", NOW)
    assert load_token(data_dir) == stored


@pytest.mark.parametrize(
    ("accounts", "message"),
    [
        ([], "계정이 없습니다"),
        ([{"id": "1"}, {"id": "2"}], "2개"),
        ([{"username": "example_me"}], "이해할 수 없습니다"),
    ],
)
def test_needs_exactly_one_account(graph, data_dir, accounts, message):
    graph.accounts = accounts
    with pytest.raises(GraphApiError, match=message):
        connect_token(data_dir, FAKE_TOKEN, NOW)
    assert load_token(data_dir) is None


@pytest.mark.parametrize("text", ["", "  ", "two words", "한글", "a\nb"])
def test_bad_input_is_not_sent(graph, data_dir, text):
    with pytest.raises(TokenError):
        connect_token(data_dir, text, NOW)
    assert graph.urls == []


@pytest.mark.parametrize("content", [f'{{"token": "{FAKE_TOKEN}"', "[]", '{"token": "x"}'])
def test_broken_token_file(data_dir, content):
    path = token_path(data_dir)
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    with pytest.raises(TokenError) as caught:
        load_token(data_dir)
    assert_no_token("".join(traceback.format_exception(caught.value)))
    assert caught.value.__cause__ is None


# ---- 요청 ----


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (URLError(f"failed access_token={FAKE_TOKEN}"), "연결하지 못했습니다"),
        (URLError(TimeoutError()), "너무 늦습니다"),
        (TimeoutError(), "너무 늦습니다"),
        (ConnectionResetError(), "연결하지 못했습니다"),
    ],
)
def test_network_errors(monkeypatch, error, message):
    def open_url(url, timeout):
        assert timeout == graph_api.TIMEOUT_SECONDS
        raise error

    monkeypatch.setattr(graph_api._OPENER, "open", open_url)
    with pytest.raises(GraphApiError, match=message) as caught:
        find_account(FAKE_TOKEN)
    assert_no_token("".join(traceback.format_exception(caught.value)))


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (400, b'{"error": {"code": 190}}', "오류 코드 190"),
        (302, b"", "HTTP 302"),
        (500, b"<html>", "HTTP 500"),
    ],
)
def test_http_error_body_is_read(monkeypatch, status, body, message):
    def open_url(url, timeout):
        raise HTTPError(url, status, "no", {}, io.BytesIO(body))

    monkeypatch.setattr(graph_api._OPENER, "open", open_url)
    with pytest.raises(GraphApiError, match=message) as caught:
        find_account(FAKE_TOKEN)
    assert_no_token("".join(traceback.format_exception(caught.value)))


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"data": null}'])
def test_unexpected_response(monkeypatch, body):
    monkeypatch.setattr(graph_api, "_send", lambda url: (200, body))
    with pytest.raises(GraphApiError, match="이해할 수 없습니다"):
        find_account(FAKE_TOKEN)


def test_redirect_is_not_followed():
    handler = graph_api._NoRedirect()
    assert handler.redirect_request(None, None, 302, "", {}, "https://example.com") is None


def test_redact_walks_everything():
    value = {
        "next": "https://example.com/?access_token=OTHER&after=1",
        "list": [f"x {FAKE_TOKEN} y", 3, None],
        "access_token": "OTHER",
    }
    assert redact(value, FAKE_TOKEN) == {
        "next": "https://example.com/?access_token=REMOVED&after=1",
        "list": ["x REMOVED y", 3, None],
        "access_token": "REMOVED",
    }


def test_same_cursor_again_is_an_error(graph, conn, data_dir, stored, monkeypatch):
    page = {"data": [], "paging": {"next": "x", "cursors": {"after": "same"}}}
    monkeypatch.setattr(graph_api, "_send", lambda url: (200, json.dumps(page).encode()))
    with pytest.raises(GraphApiError, match="이해할 수 없습니다"):
        graph_api.get_media_pages(FAKE_TOKEN, ACCOUNT_ID)


# ---- 새로 받기 ----


def test_sync_saves_all_pages(graph, conn, data_dir, stored):
    result = sync(conn, data_dir, stored, NOW)
    assert result_lines(result) == [
        "받은 게시물: 7개",
        "받은 댓글: 62개 (답글 5개 포함), 댓글 단 사람 13명 (게시물 정보의 댓글 수 합계 63개 — "
        "제한한 사용자 댓글 등은 받을 수 없음)",
        "나를 태그한 게시물: 3개",
        "팔로워(API): 21명",
        "팔로잉(API): 14명",
    ]
    assert raw_files(data_dir) == [
        f"api/2026-12-20/120000/{name}.json"
        for name in (
            "account",
            "comments/18000000000000005-001",
            "comments/18000000000000006-001",
            "comments/18000000000000007-001",
            "comments/18000000000000007-002",
            *("media-001", "media-002", "media-003"),
            "replies/17900000000000102-001",
            "replies/17900000000000102-002",
            *("tags-001", "tags-002", "tags-003"),
        )
    ]
    posts = conn.execute(
        "SELECT posted_at, caption, like_count, comments_count"
        " FROM posts JOIN post_metrics USING (media_id) ORDER BY posted_at DESC"
    ).fetchall()
    assert len(posts) == 7
    assert posts[0] == ("2026-01-07T03:00:00+00:00", "가짜 게시물 7 🙂", None, 53)
    assert posts[1][1:] == (None, 60, 8)
    assert conn.execute("SELECT * FROM account_metrics").fetchall() == [
        (1, USERNAME, 21, 14, 7)
    ]


def test_token_is_nowhere_but_the_token_file(graph, conn, data_dir, stored):
    graph.posts[2]["caption"] = f"실수로 붙여넣은 {FAKE_TOKEN}"
    graph.comments[graph.posts[0]["id"]][0]["text"] = f"댓글 {FAKE_TOKEN}"
    sync(conn, data_dir, stored, NOW)
    graph.fail(190)
    with pytest.raises(GraphApiError):
        sync(conn, data_dir, stored, NOW)
    raw = "".join(p.read_text("utf-8") for p in (data_dir / "raw").rglob("*.json"))
    assert "access_token=REMOVED" in raw  # next 주소는 남고 토큰만 지워졌다
    assert_no_token(raw)
    assert_no_token("\n".join(conn.iterdump()))
    for path in data_dir.rglob("*"):
        if path.is_file() and path != token_path(data_dir):
            assert FAKE_TOKEN.encode() not in path.read_bytes()


def test_sync_twice_keeps_one_row_per_post(graph, conn, data_dir, stored):
    sync(conn, data_dir, stored, NOW)
    graph.posts[3] |= {"like_count": 999, "caption": "고친 본문"}
    del graph.posts[0]  # 지운 게시물은 남기되 last_sync_id가 멈춘다
    sync(conn, data_dir, stored, NOW)  # 같은 초에 받아도 원본을 덮어쓰지 않는다
    assert (count(conn, "posts"), count(conn, "post_metrics")) == (7, 13)
    assert count(conn, "account_metrics") == 2
    changed = graph.posts[2]["id"]
    assert conn.execute(
        "SELECT caption, first_sync_id, last_sync_id FROM posts WHERE media_id = ?", (changed,)
    ).fetchone() == ("고친 본문", 1, 2)
    likes = conn.execute(
        "SELECT like_count FROM post_metrics WHERE media_id = ? ORDER BY sync_id", (changed,)
    ).fetchall()
    assert likes == [(40,), (999,)]
    assert conn.execute("SELECT count(*) FROM posts WHERE last_sync_id = 1").fetchone()[0] == 1
    folders = [row[0] for row in conn.execute("SELECT raw_path FROM api_syncs")]
    assert folders == ["raw/api/2026-12-20/120000", "raw/api/2026-12-20/120000-2"]


def test_post_on_two_pages_is_counted_once(graph, conn, data_dir, stored):
    graph.posts.insert(3, graph.posts[2])
    result = sync(conn, data_dir, stored, NOW)
    assert result.post_count == count(conn, "post_metrics") == 7


def test_failed_sync_leaves_only_a_record(graph, conn, data_dir, stored):
    sync(conn, data_dir, stored, NOW)
    graph.fail(4, path="/media")
    with pytest.raises(GraphApiError):
        sync(conn, data_dir, stored, NOW + timedelta(minutes=1))
    assert count(conn, "account_metrics") == 1
    assert len({name.split("/")[2] for name in raw_files(data_dir)}) == 1
    table = sync_table(conn)
    assert table["받은 시각"] == ["2026-12-20 12:01:00", "2026-12-20 12:00:00"]
    assert table["결과"] == ["실패", "성공"]
    assert (table["게시물"], table["팔로워"]) == (["", "7"], ["", "21"])
    assert "요청 한도" in table["실패 이유"][0]


def test_db_failure_removes_raw_files(graph, conn, data_dir, stored):
    conn.execute("DROP TABLE post_metrics")
    with pytest.raises(sqlite3.Error):
        sync(conn, data_dir, stored, NOW)
    assert raw_files(data_dir) == []
    assert (count(conn, "api_syncs"), count(conn, "posts")) == (0, 0)


def test_raw_write_failure_is_recorded(graph, conn, data_dir, stored, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(api_sync.json, "dumps", fail)
    with pytest.raises(OSError):
        sync(conn, data_dir, stored, NOW)
    assert raw_files(data_dir) == []
    assert sync_table(conn)["결과"] == ["실패"]


def test_missing_counts_are_not_zero(graph, conn, data_dir, stored):
    del graph.profile["followers_count"]
    graph.profile["media_count"] = 9
    result = sync(conn, data_dir, stored, NOW)
    lines = result_lines(result)
    assert lines[0] == "받은 게시물: 7개 (계정 정보의 게시물 수는 9개)"
    assert lines[3] == "팔로워(API): 알 수 없음"
    assert sync_table(conn)["팔로워"] == ["알 수 없음"]


def test_zip_comparison(conn, load):
    assert "가져온 ZIP이 없어" in zip_comparison(conn, 4)
    users = [follower(f"example_user{n:02}") for n in range(3)]
    load({FOLLOW + "followers_1.json": users}, day="2026-12-01")
    assert zip_comparison(conn, 4) == (
        "ZIP 목록 3명 / API 팔로워 4명 → 수집 완료율 75.0% (ZIP 기준일 2026-12-01)"
    )
    assert "완료율" not in zip_comparison(conn, 0)
    assert "알 수 없음" in zip_comparison(conn, None)
    only_following = {"relationships_following": [following("example_user01")]}
    load({FOLLOW + "following.json": only_following}, day="2026-12-02")
    assert "팔로워 파일이 없어" in zip_comparison(conn, 4)


def test_version_2_db_is_upgraded(conn, data_dir, load):
    load({FOLLOW + "followers_1.json": [follower("example_user01")]})
    drop_v3(conn)
    conn.execute("PRAGMA user_version = 2")
    before = list(conn.iterdump())
    conn.close()
    with closing(connect(data_dir / "app.db")) as upgraded:
        assert upgraded.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 6
        assert set(before) <= set(upgraded.iterdump())
        assert sync_table(upgraded)["결과"] == []
