"""8단계: 댓글·답글·태그 받기와 저장, 댓글 작성자 아이디 변경, 버전 3 → 4."""

import json
from contextlib import closing
from datetime import timedelta

import pytest

from instagram_analyzer import db, graph_api
from instagram_analyzer.api_sync import result_lines, sync, sync_table
from instagram_analyzer.db import connect
from instagram_analyzer.graph_api import GraphApiError
from instagram_analyzer.renames import igsid_renames
from instagram_analyzer.token_store import connect_token
from tests.conftest import NOW
from tests.fixtures.graph_api import ACCOUNT_ID, FAKE_TOKEN, USERNAME, igsid

PARENT = "17900000000000102"
LATER = NOW + timedelta(days=1)


@pytest.fixture
def stored(graph, data_dir):
    return connect_token(data_dir, FAKE_TOKEN, NOW)


def scalar(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def raw_folders(data_dir):
    return list((data_dir / "raw" / "api").glob("*/*"))


# ---- 요청 ----


def test_comments_are_paged_and_skipped_when_zero(graph, conn, data_dir, stored):
    graph.posts[6]["comments_count"] = None  # 모르면 요청한다
    sync(conn, data_dir, stored, NOW)
    comments = graph.requested("/comments")
    assert [query.get("after") for query in comments] == [None, "50", None, None, None]
    assert {query["limit"] for query in comments} == {"50"}
    fields = "id,text,timestamp,username,from,like_count,hidden,parent_id"
    assert {query["fields"] for query in comments} == {f"{fields},replies{{{fields}}}"}
    # 답글은 댓글 응답에 들어온 2개 다음부터 이어 받는다
    replies = graph.requested(f"/{PARENT}/replies")
    assert [query["after"] for query in replies] == ["2", "4"]
    assert len(graph.requested("/replies")) == 2


@pytest.mark.parametrize("have_next", [False, True])
def test_tags_with_and_without_next(graph, have_next):
    graph.tags_have_next = have_next
    pages = graph_api.get_tag_pages(FAKE_TOKEN, ACCOUNT_ID)
    assert [item["id"] for page in pages for item in page["data"]] == [
        tag["id"] for tag in graph.tags
    ]
    assert len(graph.requested("/tags")) == len(pages) == 3  # 커서가 남아 있으면 빈 쪽까지 확인한다


def test_tags_without_cursor_or_with_same_cursor_end(monkeypatch):
    def respond(*bodies):
        left = list(bodies)
        monkeypatch.setattr(
            graph_api, "_send", lambda url: (200, json.dumps(left.pop(0)).encode())
        )
        return left

    same = {"data": [{"id": "1"}], "paging": {"cursors": {"after": "same"}}}
    left = respond(same, same, same)
    assert len(graph_api.get_tag_pages(FAKE_TOKEN, ACCOUNT_ID)) == 2
    assert len(left) == 1
    respond({"data": [{"id": "1"}]})
    assert len(graph_api.get_tag_pages(FAKE_TOKEN, ACCOUNT_ID)) == 1


def test_same_cursor_with_next_is_an_error(monkeypatch):
    paging = {"next": "x", "cursors": {"after": "same"}}
    page = {"data": [{"id": "1"}], "paging": paging}
    monkeypatch.setattr(graph_api, "_send", lambda url: (200, json.dumps(page).encode()))
    for call in (
        lambda: graph_api.get_comment_pages(FAKE_TOKEN, "1"),
        lambda: graph_api.get_tag_pages(FAKE_TOKEN, ACCOUNT_ID),
        # 댓글 응답에서 이미 받은 커서가 답글 요청에서 다시 나온 경우
        lambda: graph_api.get_more_reply_pages(FAKE_TOKEN, {"id": "1", "replies": page}),
    ):
        with pytest.raises(GraphApiError, match="이해할 수 없습니다"):
            call()


@pytest.mark.parametrize("bad_id", ["../../x", "a/b", "", 3])
def test_id_unfit_for_file_name_is_refused(graph, conn, data_dir, stored, bad_id):
    graph.posts[0]["id"] = bad_id
    with pytest.raises(GraphApiError, match="이해할 수 없습니다"):
        sync(conn, data_dir, stored, NOW)
    assert raw_folders(data_dir) == []


# ---- 저장 ----


def test_comments_are_saved(graph, conn, data_dir, stored):
    sync(conn, data_dir, stored, NOW)
    columns = "media_id, parent_id, from_id, username, text, commented_at, like_count, hidden"

    def comment(number):
        sql = f"SELECT {columns} FROM comments WHERE comment_id = ?"
        return conn.execute(sql, (f"1790000000000{number:04}",)).fetchone()

    post = "18000000000000006"
    assert scalar(conn, "SELECT count(*) FROM comments") == 62
    # from이 없는 댓글
    assert comment(101) == (
        *(post, None, None, "example_user01", "가짜 댓글 101 🙂"),
        *("2026-02-01T01:41:00+00:00", 2, 0),
    )
    # 내 답글, 이어 받은 답글
    assert comment(110)[:4] == (post, PARENT, ACCOUNT_ID, USERNAME)
    assert comment(114)[:4] == (post, PARENT, igsid(4), "example_user04")
    assert conn.execute(
        "SELECT owner_username, count(*) FROM tagged_media GROUP BY 1 ORDER BY 1"
    ).fetchall() == [("example_user01", 2), ("example_user02", 1)]


def test_reply_without_parent_id_uses_its_comment(graph, conn, data_dir, stored):
    for reply in graph.replies[PARENT]:
        del reply["parent_id"]
    assert sync(conn, data_dir, stored, NOW).reply_count == 5
    assert scalar(conn, "SELECT count(*) FROM comments WHERE parent_id = ?", PARENT) == 5


def test_missing_values_are_null(graph, conn, data_dir, stored):
    comment = graph.comments[graph.posts[2]["id"]][0]
    for key in ("like_count", "hidden", "username", "from", "text"):
        del comment[key]
    sync(conn, data_dir, stored, NOW)
    assert conn.execute(
        "SELECT like_count, hidden, username, from_id, text FROM comments WHERE comment_id = ?",
        (comment["id"],),
    ).fetchone() == (None,) * 5


def test_second_sync_updates_and_keeps(graph, conn, data_dir, stored):
    sync(conn, data_dir, stored, NOW)
    assert igsid_renames(conn) == []
    graph.change_before_second_sync()
    first = graph.comments[graph.posts[0]["id"]][0]
    first |= {"like_count": 99, "hidden": True}
    gone_tag = graph.tags.pop()
    result = sync(conn, data_dir, stored, LATER)
    assert (result.comment_count, result.commenter_count, result.tag_count) == (61, 13, 2)
    assert scalar(conn, "SELECT count(*) FROM comments") == 62
    assert conn.execute(
        "SELECT like_count, hidden, first_sync_id, last_sync_id FROM comments"
        " WHERE comment_id = ?",
        (first["id"],),
    ).fetchone() == (99, 1, 1, 2)
    # 사라진 댓글과 태그는 남고 last_sync_id가 멈춘다
    assert conn.execute("SELECT comment_id FROM comments WHERE last_sync_id = 1").fetchall() == [
        ("17900000000000202",)
    ]
    assert conn.execute(
        "SELECT media_id FROM tagged_media WHERE last_sync_id = 1"
    ).fetchall() == [(gone_tag["id"],)]
    assert igsid_renames(conn) == [
        (igsid(2), "example_user02", "example_user02_new", "2026-12-21T03:00:00+00:00")
    ]
    assert scalar(conn, "SELECT count(*) FROM username_links") == 0  # 후보와 섞지 않는다


def test_author_is_kept_when_missing_later(graph, conn, data_dir, stored):
    sync(conn, data_dir, stored, NOW)
    comment = graph.comments[graph.posts[0]["id"]][0]
    del comment["from"], comment["username"]
    sync(conn, data_dir, stored, LATER)
    assert conn.execute(
        "SELECT from_id, username FROM comments WHERE comment_id = ?", (comment["id"],)
    ).fetchone() == (igsid(5), "example_user05")


def test_two_renames_in_a_row(graph, conn, data_dir, stored):
    comment = graph.comments[graph.posts[2]["id"]][0]
    comment["from"]["id"] = "777"
    for day, name in enumerate(("example_a", "example_b", "example_c")):
        comment["username"] = name
        sync(conn, data_dir, stored, NOW + timedelta(days=day))
    assert [row[1:3] for row in igsid_renames(conn)] == [
        ("example_a", "example_b"),
        ("example_b", "example_c"),
    ]


# ---- 결과 문장과 오류 ----


def test_comment_total_note(graph, conn, data_dir, stored):
    graph.posts[0]["comments_count"] = 52
    line = result_lines(sync(conn, data_dir, stored, NOW))[1]
    assert line == "받은 댓글: 62개 (답글 5개 포함), 댓글 단 사람 13명"
    del graph.posts[0]["comments_count"]  # 합계를 알 수 없으면 비교하지 않는다
    assert result_lines(sync(conn, data_dir, stored, LATER))[1] == line


@pytest.mark.parametrize("code", [10, 200, 299])
def test_tag_permission_error_keeps_comments(graph, conn, data_dir, stored, code):
    graph.fail(code, path="/tags")
    result = sync(conn, data_dir, stored, NOW)
    assert (result.comment_count, result.tag_count) == (62, None)
    line = result_lines(result)[2]
    assert line.startswith("태그: 받지 못함 — 권한이 부족합니다")
    assert "instagram_basic, instagram_manage_comments 권한" in line
    assert line.endswith(f"(오류 코드 {code})")
    row = conn.execute("SELECT ok, comment_count, tag_count, tags_error, error FROM api_syncs")
    assert row.fetchone() == (1, 62, None, result.tags_error, None)
    table = sync_table(conn)
    assert (table["결과"], table["댓글"], table["태그"]) == (["성공"], ["62"], ["받지 못함"])
    assert not list((data_dir / "raw").rglob("tags-*"))
    assert FAKE_TOKEN not in "\n".join(conn.iterdump())


@pytest.mark.parametrize(
    ("code", "path"), [(4, "/tags"), (190, "/tags"), (10, "/comments"), (10, "/replies")]
)
def test_other_errors_fail_everything(graph, conn, data_dir, stored, code, path):
    graph.fail(code, path=path)
    with pytest.raises(GraphApiError):
        sync(conn, data_dir, stored, NOW)
    assert raw_folders(data_dir) == []
    for table in ("posts", "comments", "tagged_media", "commenter_usernames"):
        assert scalar(conn, f"SELECT count(*) FROM {table}") == 0
    table = sync_table(conn)
    assert (table["결과"], table["댓글"], table["태그"]) == (["실패"], [""], [""])


def test_version_3_db_is_upgraded(data_dir, monkeypatch):
    path = data_dir / "app.db"
    tables = ("api_syncs", "account_metrics", "posts", "post_metrics")
    with monkeypatch.context() as patch:
        patch.setattr(db, "SCHEMA_VERSION", 3)  # 7단계 프로그램이 만든 DB
        with closing(connect(path)) as old:
            old.execute("INSERT INTO api_syncs VALUES (1, '2026-12-01', '1', 1, 1, 'raw', NULL)")
            old.execute("INSERT INTO account_metrics VALUES (1, 'example_me', 1, 2, 1)")
            old.execute("INSERT INTO posts VALUES ('5', '1', NULL, NULL, NULL, 'x', 1, 1)")
            old.execute("INSERT INTO post_metrics VALUES (1, '5', 3, 4)")
            before = {t: old.execute(f"SELECT * FROM {t}").fetchall() for t in tables}
    with closing(connect(path)) as new:
        assert scalar(new, "PRAGMA user_version") == db.SCHEMA_VERSION
        after = {t: new.execute(f"SELECT * FROM {t}").fetchall() for t in tables}
        assert after.pop("api_syncs") == [(*before.pop("api_syncs")[0], None, None, None)]
        assert after == before
        assert scalar(new, "SELECT count(*) FROM comments") == 0
        table = sync_table(new)
        assert (table["결과"], table["댓글"], table["태그"]) == (["성공"], [""], [""])
