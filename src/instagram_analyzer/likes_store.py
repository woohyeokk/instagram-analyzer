"""좋아요 붙여넣기의 게시물 선택, 완료율, 저장, 기록. 규칙은 docs/likes-design.md를 따른다."""

import hashlib
import re
import sqlite3
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from instagram_analyzer.db import transaction
from instagram_analyzer.kst import KST, format_kst
from instagram_analyzer.likes_paste import Extraction, Liker, LikesPasteError

UNKNOWN = "알 수 없음"
KIND_LABELS = {"html": "HTML(링크)", "text": "글자"}
METHOD_LABELS = {"link": "링크", "text_rule": "글자 규칙"}
INCLUDE = "포함"
_CAPTION_LENGTH = 30
_POST_CODE = re.compile(r"(?:^|/)(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)(?=[/?#]|$)")


@dataclass(frozen=True)
class Post:
    """좋아요 수는 이 게시물을 마지막으로 받은 값. 그때 없었으면 None."""

    media_id: str
    posted_at: str | None
    permalink: str | None
    caption: str | None
    like_count: int | None
    synced_at: str | None


@dataclass(frozen=True)
class SaveResult:
    is_new: bool
    liker_count: int


# ---- 게시물 선택 ----


def list_posts(conn: sqlite3.Connection) -> list[Post]:
    """저장된 게시물. 최근에 올린 것부터."""
    return [
        Post(*row)
        for row in conn.execute(
            """
            SELECT p.media_id, p.posted_at, p.permalink, p.caption, m.like_count, s.fetched_at
            FROM posts p
            LEFT JOIN post_metrics m ON m.media_id = p.media_id AND m.sync_id = p.last_sync_id
            LEFT JOIN api_syncs s ON s.id = m.sync_id
            ORDER BY p.posted_at DESC, p.media_id DESC
            """
        )
    ]


def _short_caption(caption: str | None) -> str:
    text = " ".join((caption or "").split())
    if not text:
        return "(본문 없음)"
    return text if len(text) <= _CAPTION_LENGTH else text[:_CAPTION_LENGTH] + "…"


def post_title(posted_at: str | None, caption: str | None) -> str:
    return f"{format_kst(posted_at) or '시각 모름'} · {_short_caption(caption)}"


def post_labels(posts: list[Post]) -> dict[str, str]:
    """게시물 id → 선택 상자에 보일 이름. 같은 이름이 둘 이상이면 번호를 붙인다."""
    names = {}
    for post in posts:
        likes = UNKNOWN if post.like_count is None else f"{post.like_count:,}"
        names[post.media_id] = f"{post_title(post.posted_at, post.caption)} · 좋아요 {likes}"
    repeated = {name for name, count in Counter(names.values()).items() if count > 1}
    seen: Counter[str] = Counter()
    for media_id, name in names.items():
        if name in repeated:
            seen[name] += 1
            names[media_id] = f"{name} (#{seen[name]})"
    return names


def post_code(url: str | None) -> str | None:
    """게시물 주소의 코드. 앞에 아이디가 있거나 뒤에 ?가 붙은 주소도 받는다."""
    match = _POST_CODE.search((url or "").strip())
    return match[1] if match else None


def find_post(posts: list[Post], url: str) -> Post | None:
    code = post_code(url)
    if code is None:
        return None
    return next((post for post in posts if post_code(post.permalink) == code), None)


# ---- 완료율과 미리보기 표 ----


def completion_rate(liker_count: int, like_count: int | None) -> str:
    return f"{liker_count / like_count:.1%}" if like_count else ""


def completion_line(liker_count: int, post: Post | None) -> str:
    pasted = f"붙여넣은 {liker_count:,}명"
    if post is None:
        return f"{pasted} / 게시물을 고르면 API 좋아요 수와 비교합니다"
    if post.like_count is None:
        return f"{pasted} / API 좋아요 수 없음 (숨겼거나 받지 못함)"
    line = f"{pasted} / API 좋아요 수 {post.like_count:,} ({format_kst(post.synced_at)})"
    if rate := completion_rate(liker_count, post.like_count):
        line += f" → 수집 완료율 {rate}"
    return line


def preview_table(extraction: Extraction, my_username: str | None) -> dict[str, list]:
    likers = extraction.likers
    return {
        INCLUDE: [True] * len(likers),
        "순서": [liker.position for liker in likers],
        "아이디": [liker.username for liker in likers],
        "표시 이름": [liker.display_name or "" for liker in likers],
        "추출 방법": [METHOD_LABELS[liker.method] for liker in likers],
        "확인 필요": ["확인 필요" if liker.needs_check else "" for liker in likers],
        "내 계정": ["내 계정" if liker.username == my_username else "" for liker in likers],
    }


# ---- 저장 ----


def _raw_path(data_dir: Path, media_id: str, kind: str, now: datetime) -> Path:
    local = now.astimezone(KST)
    folder = data_dir / "raw" / local.date().isoformat()
    stem = f"likes-{media_id}-{local:%H%M%S}"
    suffix = {"html": ".html", "text": ".txt"}[kind]
    path, number = folder / f"{stem}{suffix}", 1
    while path.exists():  # 같은 초에 두 번 저장해도 덮어쓰지 않는다
        number += 1
        path = folder / f"{stem}-{number}{suffix}"
    return path


def _insert(
    conn: sqlite3.Connection,
    media_id: str,
    extraction: Extraction,
    likers: list[Liker],
    sha256: str,
    raw_path: str,
    now: datetime,
) -> None:
    api = conn.execute(
        """
        SELECT like_count, sync_id FROM posts
        JOIN post_metrics USING (media_id) WHERE media_id = ? AND sync_id = last_sync_id
        """,
        (media_id,),
    ).fetchone() or (None, None)
    paste_id = conn.execute(
        """
        INSERT INTO like_pastes (media_id, sha256, raw_path, source_kind, pasted_at,
                                 liker_count, api_like_count, api_sync_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
        """,
        (
            media_id,
            sha256,
            raw_path,
            extraction.kind,
            now.astimezone(UTC).isoformat(timespec="seconds"),
            len(likers),
            *api,
        ),
    ).fetchone()[0]
    conn.executemany(
        """
        INSERT INTO post_likers (paste_id, position, username, display_name, method)
        VALUES (?, ?, ?, ?, ?)
        """,
        [(paste_id, x.position, x.username, x.display_name, x.method) for x in likers],
    )


def save_paste(
    conn: sqlite3.Connection,
    data_dir: Path,
    media_id: str,
    extraction: Extraction,
    included: Collection[str],
    now: datetime,
) -> SaveResult:
    """체크된 아이디만 저장하고 원본을 보관한다. 실패하면 파일도 DB도 남기지 않는다."""
    likers = [liker for liker in extraction.likers if liker.username in included]
    if not likers:
        raise LikesPasteError("포함에 체크된 사람이 없어 저장하지 않았습니다.")
    content = extraction.content.encode("utf-8")
    sha256 = hashlib.sha256(content).hexdigest()
    path = _raw_path(data_dir, media_id, extraction.kind, now)
    new_folder = not path.parent.exists()
    created = False
    try:
        with transaction(conn):
            existing = conn.execute(
                "SELECT liker_count FROM like_pastes WHERE media_id = ? AND sha256 = ?",
                (media_id, sha256),
            ).fetchone()
            if existing:
                return SaveResult(False, existing[0])
            raw_path = path.relative_to(data_dir).as_posix()
            _insert(conn, media_id, extraction, likers, sha256, raw_path, now)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as file:  # x: 그 사이에 생긴 파일도 덮어쓰지 않는다
                created = True
                file.write(content)
    except BaseException:
        if created:
            path.unlink(missing_ok=True)
        if new_folder and path.parent.exists() and not any(path.parent.iterdir()):
            path.parent.rmdir()
        raise
    return SaveResult(True, len(likers))


# ---- 저장한 내용 ----


def latest_likers(conn: sqlite3.Connection, media_id: str) -> list[Liker]:
    """게시물의 현재 좋아요 목록: 가장 최근 붙여넣기에 있던 사람."""
    return [
        Liker(*row)
        for row in conn.execute(
            """
            SELECT position, username, display_name, method FROM post_likers
            WHERE paste_id = (SELECT max(id) FROM like_pastes WHERE media_id = ?)
            ORDER BY position
            """,
            (media_id,),
        )
    ]


def paste_table(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """붙여넣기 기록. 최근에 붙여넣은 것부터 보여준다."""
    rows = conn.execute(
        """
        SELECT posted_at, caption, pasted_at, liker_count, api_like_count, source_kind
        FROM like_pastes JOIN posts USING (media_id) ORDER BY like_pastes.id DESC
        """
    ).fetchall()
    return {
        "게시물": [post_title(row[0], row[1]) for row in rows],
        "붙여넣은 시각": [format_kst(row[2], seconds=True) for row in rows],
        "인원": [f"{row[3]:,}" for row in rows],
        "API 좋아요 수": [UNKNOWN if row[4] is None else f"{row[4]:,}" for row in rows],
        "완료율": [completion_rate(row[3], row[4]) for row in rows],
        "방식": [KIND_LABELS[row[5]] for row in rows],
    }
