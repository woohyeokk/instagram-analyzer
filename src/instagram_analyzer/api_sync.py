"""Graph API 새로 받기: 요청 → 원본 보관 → DB 저장. 규칙은 docs/api-design.md를 따른다."""

import json
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from instagram_analyzer.compare import list_snapshots
from instagram_analyzer.db import transaction
from instagram_analyzer.graph_api import (
    GraphApiError,
    GraphPermissionError,
    get_account,
    get_comment_pages,
    get_media_pages,
    get_more_reply_pages,
    get_tag_pages,
)
from instagram_analyzer.import_flow import error_message
from instagram_analyzer.kst import KST, format_kst
from instagram_analyzer.token_store import StoredToken

UNKNOWN = "알 수 없음"
NOT_RECEIVED = "받지 못함"

Item = dict[str, Any]  # 응답 항목 하나(게시물, 댓글 등)
Pages = list[dict[str, Any]]  # 목록 응답. 페이지마다 하나


@dataclass(frozen=True)
class SyncResult:
    """받기 한 번의 결과. 계정 수치는 응답에 없으면 None."""

    sync_id: int
    username: str
    followers_count: int | None
    follows_count: int | None
    media_count: int | None  # 계정 정보에 적힌 게시물 수
    post_count: int  # 실제로 받은 게시물 수
    expected_comments: int | None  # 게시물 정보의 댓글 수 합계. 모르는 게시물이 있으면 None
    comment_count: int  # 받은 댓글과 답글
    reply_count: int  # 그 가운데 답글
    commenter_count: int  # 댓글이나 답글을 쓴 사람(나 포함)
    tag_count: int | None  # 태그를 받지 못했으면 None
    tags_error: str | None


@dataclass(frozen=True)
class _Fetched:
    """받기 한 번에 온 응답 전체. 토큰은 이미 지워져 있다."""

    account: Item
    media: Pages
    comments: dict[str, Pages]  # 게시물 id별
    replies: dict[str, Pages]  # 댓글 id별. 댓글 응답에 다 들어오지 못한 답글만
    tags: Pages | None
    tags_error: str | None

    def posts(self) -> dict[str, Item]:
        return _by_id(self.media)

    def all_comments(self) -> dict[str, tuple[str, str | None, Item]]:
        """댓글과 답글 전체: 댓글 id → (게시물 id, 부모 댓글 id, 항목)."""
        found: dict[str, tuple[str, str | None, Item]] = {}
        for media_id, pages in self.comments.items():
            for comment_id, comment in _by_id(pages).items():
                found[comment_id] = (media_id, _text(comment, "parent_id"), comment)
                first = comment.get("replies") or {"data": []}
                replies = _by_id([first, *self.replies.get(comment_id, [])])
                for reply_id, reply in replies.items():
                    parent = _text(reply, "parent_id") or comment_id
                    found[reply_id] = (media_id, parent, reply)
        return found

    def files(self) -> dict[str, Item]:
        """원본 폴더 안의 파일 이름 → 내용."""
        groups = {"media": self.media, "tags": self.tags or []}
        groups |= {f"comments/{key}": pages for key, pages in self.comments.items()}
        groups |= {f"replies/{key}": pages for key, pages in self.replies.items()}
        return {"account.json": self.account} | {
            f"{name}-{n:03}.json": page
            for name, pages in groups.items()
            for n, page in enumerate(pages, start=1)
        }


def _by_id(pages: Pages) -> dict[str, Item]:
    """받는 도중 새 항목이 생기면 같은 것이 두 페이지에 나올 수 있어 id로 하나만 남긴다."""
    return {item["id"]: item for page in pages for item in page["data"]}


def _fetch(stored: StoredToken) -> _Fetched:
    """계정 → 게시물 → 댓글 → 태그 순으로 모두 받는다."""
    token, account_id = stored.token, stored.account_id
    account = get_account(token, account_id)
    media = get_media_pages(token, account_id)
    comments: dict[str, Pages] = {}
    replies: dict[str, Pages] = {}
    for media_id, post in _by_id(media).items():
        if _count(post, "comments_count") == 0:
            continue
        comments[media_id] = get_comment_pages(token, media_id)
        for comment_id, comment in _by_id(comments[media_id]).items():
            if more := get_more_reply_pages(token, comment):
                replies[comment_id] = more
    tags, tags_error = None, None
    try:
        tags = get_tag_pages(token, account_id)
    except GraphPermissionError as error:
        # 지금 토큰 권한으로 태그를 받을 수 있는지 문서로는 알 수 없다. 나머지는 저장한다.
        tags_error = str(error)
    return _Fetched(account, media, comments, replies, tags, tags_error)


def _save_raw(data_dir: Path, now: datetime, files: dict[str, Item]) -> Path:
    """토큰을 지운 응답을 data/raw/api/<날짜>/<시각>/(한국 시간)에 저장한다."""
    local = now.astimezone(KST)
    day = data_dir / "raw" / "api" / local.date().isoformat()
    day.mkdir(parents=True, exist_ok=True)
    name = local.strftime("%H%M%S")
    folder, number = day / name, 1
    while folder.exists():  # 같은 초에 두 번 받아도 덮어쓰지 않는다
        number += 1
        folder = day / f"{name}-{number}"
    folder.mkdir()
    try:
        for file_name, content in files.items():
            path = folder / file_name
            path.parent.mkdir(exist_ok=True)
            path.write_text(
                json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def _count(item: dict[str, Any], key: str) -> int | None:
    """응답에 없는 수치는 0과 구분해 None으로 둔다(좋아요 수를 숨긴 게시물 등)."""
    value = item.get(key)
    return value if type(value) is int else None


def _text(item: dict[str, Any], key: str) -> str | None:
    value = item.get(key)
    return value if isinstance(value, str) and value else None


def _author(comment: Item) -> tuple[str | None, str | None]:
    """댓글 작성자의 (IGSID, 아이디). 응답에 없으면 None."""
    sender = comment.get("from")
    if not isinstance(sender, dict):
        sender = {}
    return _text(sender, "id"), _text(comment, "username") or _text(sender, "username")


def _count_people(comments: list[Item]) -> int:
    """IGSID로 사람을 센다. IGSID가 없는 댓글은 아이디로 같은 사람인지 본다."""
    authors = {_author(comment) for comment in comments}
    ids = {from_id for from_id, _ in authors if from_id}
    known = {username for from_id, username in authors if from_id}
    return len(ids) + len({name for from_id, name in authors if not from_id and name} - known)


def _utc(timestamp: Any) -> str | None:
    try:
        return datetime.fromisoformat(timestamp).astimezone(UTC).isoformat()
    except (TypeError, ValueError):
        return None


def _insert_sync(
    conn: sqlite3.Connection,
    now: datetime,
    account_id: str,
    *,
    post_count: int | None = None,
    comment_count: int | None = None,
    tag_count: int | None = None,
    tags_error: str | None = None,
    raw_path: str | None = None,
    error: str | None = None,
) -> int:
    return conn.execute(
        """
        INSERT INTO api_syncs (fetched_at, ig_user_id, ok, post_count, comment_count,
                               tag_count, tags_error, raw_path, error)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
        """,
        (
            now.astimezone(UTC).isoformat(timespec="seconds"),
            account_id,
            error is None,
            post_count,
            comment_count,
            tag_count,
            tags_error,
            raw_path,
            error,
        ),
    ).fetchone()[0]


def _save_comments(
    conn: sqlite3.Connection,
    sync_id: int,
    comments: dict[str, tuple[str, str | None, Item]],
) -> None:
    rows = [
        (comment_id, media_id, parent_id, *_author(item), _utc(item.get("timestamp")), item)
        for comment_id, (media_id, parent_id, item) in comments.items()
    ]
    # 오래된 댓글부터 넣어, 한 번에 아이디가 둘 나와도 새 댓글의 아이디를 나중 것으로 본다.
    for comment_id, media_id, parent_id, from_id, username, time, item in sorted(
        rows, key=lambda row: row[5] or ""
    ):
        hidden = item.get("hidden")
        conn.execute(
            """
            INSERT INTO comments (comment_id, media_id, parent_id, from_id, username, text,
                                  commented_at, like_count, hidden, first_sync_id, last_sync_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (comment_id) DO UPDATE SET
                -- 작성자는 바뀌지 않으므로 이번 응답에 빠졌으면 알던 값을 남긴다.
                from_id = ifnull(excluded.from_id, from_id),
                username = ifnull(excluded.username, username),
                text = excluded.text,
                like_count = excluded.like_count,
                hidden = excluded.hidden,
                last_sync_id = excluded.last_sync_id
            """,
            (
                comment_id,
                media_id,
                parent_id,
                from_id,
                username,
                _text(item, "text"),
                time,
                _count(item, "like_count"),
                hidden if isinstance(hidden, bool) else None,
                sync_id,
                sync_id,
            ),
        )
        if from_id and username:
            conn.execute(
                """
                INSERT INTO commenter_usernames (from_id, username, first_sync_id, last_sync_id)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (from_id, username) DO UPDATE SET
                    last_sync_id = excluded.last_sync_id
                """,
                (from_id, username, sync_id, sync_id),
            )


def _save_tags(conn: sqlite3.Connection, sync_id: int, tags: dict[str, Item]) -> None:
    for media_id, item in tags.items():
        conn.execute(
            """
            INSERT INTO tagged_media (media_id, owner_username, posted_at, permalink, media_type,
                                      caption, like_count, comments_count,
                                      first_sync_id, last_sync_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (media_id) DO UPDATE SET
                owner_username = excluded.owner_username,
                posted_at = excluded.posted_at,
                permalink = excluded.permalink,
                media_type = excluded.media_type,
                caption = excluded.caption,
                like_count = excluded.like_count,
                comments_count = excluded.comments_count,
                last_sync_id = excluded.last_sync_id
            """,
            (
                media_id,
                _text(item, "username"),
                _utc(item.get("timestamp")),
                _text(item, "permalink"),
                _text(item, "media_type"),
                _text(item, "caption"),
                _count(item, "like_count"),
                _count(item, "comments_count"),
                sync_id,
                sync_id,
            ),
        )


def _save_db(
    conn: sqlite3.Connection,
    now: datetime,
    account_id: str,
    raw_path: str,
    fetched: _Fetched,
) -> SyncResult:
    account, posts, comments = fetched.account, fetched.posts(), fetched.all_comments()
    tags = None if fetched.tags is None else _by_id(fetched.tags)
    tag_count = None if tags is None else len(tags)
    counts = [_count(account, f"{n}_count") for n in ("followers", "follows", "media")]
    with transaction(conn):
        sync_id = _insert_sync(
            conn,
            now,
            account_id,
            post_count=len(posts),
            comment_count=len(comments),
            tag_count=tag_count,
            tags_error=fetched.tags_error,
            raw_path=raw_path,
        )
        conn.execute(
            """
            INSERT INTO account_metrics
                (sync_id, username, followers_count, follows_count, media_count)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sync_id, account["username"], *counts),
        )
        for media_id, post in posts.items():
            conn.execute(
                """
                INSERT INTO posts (media_id, ig_user_id, posted_at, permalink,
                                   media_type, caption, first_sync_id, last_sync_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (media_id) DO UPDATE SET
                    posted_at = excluded.posted_at,
                    permalink = excluded.permalink,
                    media_type = excluded.media_type,
                    caption = excluded.caption,
                    last_sync_id = excluded.last_sync_id
                """,
                (
                    media_id,
                    account_id,
                    _utc(post.get("timestamp")),
                    post.get("permalink"),
                    post.get("media_type"),
                    post.get("caption"),
                    sync_id,
                    sync_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO post_metrics (sync_id, media_id, like_count, comments_count)
                VALUES (?, ?, ?, ?)
                """,
                (
                    sync_id,
                    media_id,
                    _count(post, "like_count"),
                    _count(post, "comments_count"),
                ),
            )
        _save_comments(conn, sync_id, comments)
        _save_tags(conn, sync_id, tags or {})
    expected = [_count(post, "comments_count") for post in posts.values()]
    return SyncResult(
        sync_id,
        account["username"],
        *counts,
        post_count=len(posts),
        expected_comments=None if None in expected else sum(expected),
        comment_count=len(comments),
        reply_count=sum(parent is not None for _, parent, _ in comments.values()),
        commenter_count=_count_people([item for _, _, item in comments.values()]),
        tag_count=tag_count,
        tags_error=fetched.tags_error,
    )


def sync(
    conn: sqlite3.Connection, data_dir: Path, stored: StoredToken, now: datetime
) -> SyncResult:
    """계정 정보, 게시물, 댓글, 나를 태그한 게시물을 받아 저장한다.

    모두 받은 뒤에만 원본과 DB에 쓴다. 받기에 실패하면 실패 기록만 남긴다.
    태그만 권한 오류로 실패하면 이유를 남기고 나머지는 저장한다.
    """
    try:
        fetched = _fetch(stored)
        folder = _save_raw(data_dir, now, fetched.files())
    except (GraphApiError, OSError) as error:
        with transaction(conn):
            _insert_sync(conn, now, stored.account_id, error=error_message(error))
        raise
    raw_path = folder.relative_to(data_dir).as_posix()
    try:
        return _save_db(conn, now, stored.account_id, raw_path, fetched)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # DB에 없는 원본을 남기지 않는다
        raise


# ---- 화면에 보일 문장과 표 ----


def _people(count: int | None) -> str:
    return UNKNOWN if count is None else f"{count:,}명"


def result_lines(result: SyncResult) -> list[str]:
    posts = f"받은 게시물: {result.post_count:,}개"
    if result.media_count is not None and result.media_count != result.post_count:
        posts += f" (계정 정보의 게시물 수는 {result.media_count:,}개)"
    comments = (
        f"받은 댓글: {result.comment_count:,}개 (답글 {result.reply_count:,}개 포함), "
        f"댓글 단 사람 {result.commenter_count:,}명"
    )
    if result.expected_comments not in (None, result.comment_count):
        comments += (
            f" (게시물 정보의 댓글 수 합계 {result.expected_comments:,}개 — "
            "제한한 사용자 댓글 등은 받을 수 없음)"
        )
    if result.tag_count is None:
        tags = f"태그: {NOT_RECEIVED} — {result.tags_error}"
    else:
        tags = f"나를 태그한 게시물: {result.tag_count:,}개"
    return [
        posts,
        comments,
        tags,
        f"팔로워(API): {_people(result.followers_count)}",
        f"팔로잉(API): {_people(result.follows_count)}",
    ]


def zip_comparison(conn: sqlite3.Connection, api_followers: int | None) -> str:
    """최근 ZIP 스냅샷의 팔로워 목록이 API 팔로워 수의 몇 %인지 보여준다."""
    snapshots = list_snapshots(conn)
    if not snapshots:
        return "가져온 ZIP이 없어 팔로워 수를 비교하지 않았습니다."
    latest = snapshots[-1]
    key = (latest.id, "followers")
    if not conn.execute(
        "SELECT 1 FROM sections WHERE import_id = ? AND section = ?", key
    ).fetchone():
        return f"최근 ZIP(기준일 {latest.date})에 팔로워 파일이 없어 비교하지 않았습니다."
    listed = conn.execute(
        "SELECT count(*) FROM relation_items WHERE import_id = ? AND section = ?", key
    ).fetchone()[0]
    rate = f" → 수집 완료율 {listed / api_followers:.1%}" if api_followers else ""
    return (
        f"ZIP 목록 {listed:,}명 / API 팔로워 {_people(api_followers)}{rate}"
        f" (ZIP 기준일 {latest.date})"
    )


def sync_table(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """API 받은 기록. 최근에 받은 것부터 보여준다."""
    rows = conn.execute(
        """
        SELECT fetched_at, ok, post_count, followers_count, follows_count, raw_path, error,
               comment_count, tag_count, tags_error
        FROM api_syncs LEFT JOIN account_metrics ON sync_id = api_syncs.id
        ORDER BY api_syncs.id DESC
        """
    ).fetchall()

    def numbers(column: int) -> list[str]:
        return [
            "" if not row[1] else UNKNOWN if row[column] is None else f"{row[column]:,}"
            for row in rows
        ]

    return {
        "받은 시각": [format_kst(row[0], seconds=True) for row in rows],
        "결과": ["성공" if row[1] else "실패" for row in rows],
        "게시물": numbers(2),
        # 댓글·태그를 받기 전(스키마 버전 3)의 기록은 빈칸이다.
        "댓글": ["" if row[7] is None else f"{row[7]:,}" for row in rows],
        "태그": [
            NOT_RECEIVED if row[9] else "" if row[8] is None else f"{row[8]:,}" for row in rows
        ],
        "팔로워": numbers(3),
        "팔로잉": numbers(4),
        "원본 폴더": [row[5] or "" for row in rows],
        "실패 이유": [row[6] or "" for row in rows],
    }
