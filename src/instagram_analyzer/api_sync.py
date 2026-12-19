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
from instagram_analyzer.graph_api import GraphApiError, get_account, get_media_pages
from instagram_analyzer.import_flow import error_message
from instagram_analyzer.kst import KST, format_kst
from instagram_analyzer.token_store import StoredToken

UNKNOWN = "알 수 없음"


@dataclass(frozen=True)
class SyncResult:
    """받기 한 번의 결과. 계정 수치는 응답에 없으면 None."""

    sync_id: int
    username: str
    followers_count: int | None
    follows_count: int | None
    media_count: int | None  # 계정 정보에 적힌 게시물 수
    post_count: int  # 실제로 받은 게시물 수


def _save_raw(
    data_dir: Path, now: datetime, account: dict[str, Any], pages: list[dict[str, Any]]
) -> Path:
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
    files = {"account.json": account}
    files |= {f"media-{n:03}.json": page for n, page in enumerate(pages, start=1)}
    try:
        for file_name, content in files.items():
            (folder / file_name).write_text(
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
    raw_path: str | None = None,
    error: str | None = None,
) -> int:
    return conn.execute(
        """
        INSERT INTO api_syncs (fetched_at, ig_user_id, ok, post_count, raw_path, error)
        VALUES (?, ?, ?, ?, ?, ?) RETURNING id
        """,
        (
            now.astimezone(UTC).isoformat(timespec="seconds"),
            account_id,
            error is None,
            post_count,
            raw_path,
            error,
        ),
    ).fetchone()[0]


def _save_db(
    conn: sqlite3.Connection,
    now: datetime,
    account_id: str,
    raw_path: str,
    account: dict[str, Any],
    pages: list[dict[str, Any]],
) -> SyncResult:
    # 받는 도중 새 글이 올라오면 같은 게시물이 두 페이지에 나올 수 있다.
    posts = {item["id"]: item for page in pages for item in page["data"]}
    counts = [_count(account, f"{n}_count") for n in ("followers", "follows", "media")]
    with transaction(conn):
        sync_id = _insert_sync(
            conn, now, account_id, post_count=len(posts), raw_path=raw_path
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
    return SyncResult(sync_id, account["username"], *counts, len(posts))


def sync(
    conn: sqlite3.Connection, data_dir: Path, stored: StoredToken, now: datetime
) -> SyncResult:
    """계정 정보와 게시물 전체를 받아 저장한다.

    모두 받은 뒤에만 원본과 DB에 쓴다. 받기에 실패하면 실패 기록만 남긴다.
    """
    try:
        account = get_account(stored.token, stored.account_id)
        pages = get_media_pages(stored.token, stored.account_id)
        folder = _save_raw(data_dir, now, account, pages)
    except (GraphApiError, OSError) as error:
        with transaction(conn):
            _insert_sync(conn, now, stored.account_id, error=error_message(error))
        raise
    raw_path = folder.relative_to(data_dir).as_posix()
    try:
        return _save_db(conn, now, stored.account_id, raw_path, account, pages)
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
    return [
        posts,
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
        SELECT fetched_at, ok, post_count, followers_count, follows_count, raw_path, error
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
        "팔로워": numbers(3),
        "팔로잉": numbers(4),
        "원본 폴더": [row[5] or "" for row in rows],
        "실패 이유": [row[6] or "" for row in rows],
    }
