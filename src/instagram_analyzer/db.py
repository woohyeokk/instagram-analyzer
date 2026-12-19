"""SQLite 연결과 스키마 생성. 테이블 구조와 규칙은 docs/db-design.md를 따른다."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from instagram_analyzer.zip_name import zip_username

SCHEMA_VERSION = 6

# 버전 1: 내보내기 ZIP 저장 (3단계)
_SCHEMA_V1 = (
    """
    CREATE TABLE imports (
        id            INTEGER PRIMARY KEY,
        sha256        TEXT NOT NULL UNIQUE,
        file_path     TEXT NOT NULL,
        snapshot_date TEXT NOT NULL,
        imported_at   TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE sections (
        import_id  INTEGER NOT NULL REFERENCES imports (id),
        section    TEXT NOT NULL,
        item_count INTEGER NOT NULL,
        PRIMARY KEY (import_id, section)
    )
    """,
    """
    CREATE TABLE accounts (
        id              INTEGER PRIMARY KEY,
        username        TEXT NOT NULL UNIQUE,
        first_seen_date TEXT
    )
    """,
    """
    CREATE TABLE relation_items (
        import_id  INTEGER NOT NULL REFERENCES imports (id),
        section    TEXT NOT NULL,
        account_id INTEGER NOT NULL REFERENCES accounts (id),
        event_time TEXT,
        url        TEXT,
        PRIMARY KEY (import_id, section, account_id)
    )
    """,
    """
    CREATE TABLE my_activity (
        id              INTEGER PRIMARY KEY,
        kind            TEXT NOT NULL,
        account_id      INTEGER REFERENCES accounts (id),
        event_time      TEXT,
        url             TEXT,
        text            TEXT,
        first_import_id INTEGER NOT NULL REFERENCES imports (id)
    )
    """,
    # 일반 UNIQUE는 NULL끼리 서로 다르게 보므로 빈 문자열로 바꿔 비교한다.
    """
    CREATE UNIQUE INDEX my_activity_unique ON my_activity (
        kind,
        ifnull(account_id, ''),
        ifnull(event_time, ''),
        ifnull(url, ''),
        ifnull(text, '')
    )
    """,
)

# 버전 2: 아이디 변경 후보와 사용자 결정 (5단계, docs/rename-design.md)
_SCHEMA_V2 = (
    """
    CREATE TABLE username_links (
        id             INTEGER PRIMARY KEY,
        old_account_id INTEGER NOT NULL REFERENCES accounts (id),
        new_account_id INTEGER NOT NULL REFERENCES accounts (id),
        status         TEXT NOT NULL DEFAULT 'candidate'
                       CHECK (status IN ('candidate', 'confirmed', 'rejected')),
        found_at       TEXT NOT NULL,
        decided_at     TEXT,
        UNIQUE (old_account_id, new_account_id)
    )
    """,
    """
    CREATE TABLE username_link_evidence (
        link_id          INTEGER NOT NULL REFERENCES username_links (id),
        section          TEXT NOT NULL,
        before_import_id INTEGER NOT NULL REFERENCES imports (id),
        after_import_id  INTEGER NOT NULL REFERENCES imports (id),
        event_time       TEXT,
        PRIMARY KEY (link_id, section, before_import_id, after_import_id)
    )
    """,
)

# 버전 3: Graph API에서 받은 기록 (7단계, docs/api-design.md)
_SCHEMA_V3 = (
    """
    CREATE TABLE api_syncs (
        id         INTEGER PRIMARY KEY,
        fetched_at TEXT NOT NULL,
        ig_user_id TEXT NOT NULL,
        ok         INTEGER NOT NULL CHECK (ok IN (0, 1)),
        post_count INTEGER,
        raw_path   TEXT,
        error      TEXT
    )
    """,
    """
    CREATE TABLE account_metrics (
        sync_id         INTEGER PRIMARY KEY REFERENCES api_syncs (id),
        username        TEXT NOT NULL,
        followers_count INTEGER,
        follows_count   INTEGER,
        media_count     INTEGER
    )
    """,
    """
    CREATE TABLE posts (
        media_id      TEXT PRIMARY KEY,
        ig_user_id    TEXT NOT NULL,
        posted_at     TEXT,
        permalink     TEXT,
        media_type    TEXT,
        caption       TEXT,
        first_sync_id INTEGER NOT NULL REFERENCES api_syncs (id),
        last_sync_id  INTEGER NOT NULL REFERENCES api_syncs (id)
    )
    """,
    """
    CREATE TABLE post_metrics (
        sync_id        INTEGER NOT NULL REFERENCES api_syncs (id),
        media_id       TEXT NOT NULL REFERENCES posts (media_id),
        like_count     INTEGER,
        comments_count INTEGER,
        PRIMARY KEY (sync_id, media_id)
    )
    """,
)

# 버전 4: 댓글, 댓글 작성자 아이디, 태그된 게시물 (8단계, docs/api-design.md)
_SCHEMA_V4 = (
    """
    CREATE TABLE comments (
        comment_id    TEXT PRIMARY KEY,
        media_id      TEXT NOT NULL REFERENCES posts (media_id),
        parent_id     TEXT,
        from_id       TEXT,
        username      TEXT,
        text          TEXT,
        commented_at  TEXT,
        like_count    INTEGER,
        hidden        INTEGER,
        first_sync_id INTEGER NOT NULL REFERENCES api_syncs (id),
        last_sync_id  INTEGER NOT NULL REFERENCES api_syncs (id)
    )
    """,
    """
    CREATE TABLE commenter_usernames (
        from_id       TEXT NOT NULL,
        username      TEXT NOT NULL,
        first_sync_id INTEGER NOT NULL REFERENCES api_syncs (id),
        last_sync_id  INTEGER NOT NULL REFERENCES api_syncs (id),
        PRIMARY KEY (from_id, username)
    )
    """,
    """
    CREATE TABLE tagged_media (
        media_id       TEXT PRIMARY KEY,
        owner_username TEXT,
        posted_at      TEXT,
        permalink      TEXT,
        media_type     TEXT,
        caption        TEXT,
        like_count     INTEGER,
        comments_count INTEGER,
        first_sync_id  INTEGER NOT NULL REFERENCES api_syncs (id),
        last_sync_id   INTEGER NOT NULL REFERENCES api_syncs (id)
    )
    """,
    "ALTER TABLE api_syncs ADD COLUMN comment_count INTEGER",
    "ALTER TABLE api_syncs ADD COLUMN tag_count INTEGER",
    "ALTER TABLE api_syncs ADD COLUMN tags_error TEXT",
)

# 버전 5: 붙여넣은 좋아요 목록 (9단계, docs/likes-design.md)
_SCHEMA_V5 = (
    """
    CREATE TABLE like_pastes (
        id             INTEGER PRIMARY KEY,
        media_id       TEXT NOT NULL REFERENCES posts (media_id),
        sha256         TEXT NOT NULL,
        raw_path       TEXT NOT NULL,
        source_kind    TEXT NOT NULL CHECK (source_kind IN ('html', 'text')),
        pasted_at      TEXT NOT NULL,
        liker_count    INTEGER NOT NULL,
        api_like_count INTEGER,
        api_sync_id    INTEGER REFERENCES api_syncs (id),
        UNIQUE (media_id, sha256)
    )
    """,
    """
    CREATE TABLE post_likers (
        paste_id     INTEGER NOT NULL REFERENCES like_pastes (id),
        position     INTEGER NOT NULL,
        username     TEXT NOT NULL,
        display_name TEXT,
        method       TEXT NOT NULL CHECK (method IN ('link', 'text_rule')),
        PRIMARY KEY (paste_id, username)
    )
    """,
)

# 버전 6: 이 데이터 폴더의 계정. 한 행만 둔다 (docs/db-design.md)
_SCHEMA_V6 = (
    """
    CREATE TABLE folder_account (
        id       INTEGER PRIMARY KEY CHECK (id = 1),
        username TEXT NOT NULL
    )
    """,
)

# 버전 n으로 올리는 문장들. 새 DB는 1부터 차례로 모두 실행한다.
_MIGRATIONS = {
    1: _SCHEMA_V1,
    2: _SCHEMA_V2,
    3: _SCHEMA_V3,
    4: _SCHEMA_V4,
    5: _SCHEMA_V5,
    6: _SCHEMA_V6,
}


class SchemaVersionError(Exception):
    """DB의 스키마 버전을 이 프로그램이 다룰 수 없을 때 발생한다."""


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """블록 전체를 한 트랜잭션으로 실행한다. 중간에 실패하면 모두 되돌린다."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def folder_username(conn: sqlite3.Connection) -> str | None:
    """이 폴더의 계정 아이디. 이름에 아이디가 있는 ZIP을 아직 가져오지 않았으면 None."""
    row = conn.execute("SELECT username FROM folder_account").fetchone()
    return row[0] if row else None


def set_folder_username(conn: sqlite3.Connection, username: str) -> None:
    conn.execute("INSERT INTO folder_account (id, username) VALUES (1, ?)", (username,))


def _fill_folder_account(conn: sqlite3.Connection) -> None:
    """버전 6 이전에 가져온 ZIP 가운데 이름에 아이디가 있는 첫 번째 것으로 채운다."""
    for (file_path,) in conn.execute("SELECT file_path FROM imports ORDER BY id").fetchall():
        if username := zip_username(PurePosixPath(file_path).name):
            set_folder_username(conn, username)
            return


def connect(db_path: str | Path) -> sqlite3.Connection:
    """DB를 열고, 새 파일이면 스키마를 만들고, 예전 버전이면 최신 버전으로 올린다.

    버전 올리기는 테이블과 열을 더하기만 하므로 기존 데이터는 그대로다. 쓰기는 transaction()으로 묶는다.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: 트랜잭션 시작과 끝을 transaction()에서만 정한다.
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if not 0 <= version <= SCHEMA_VERSION:
            raise SchemaVersionError(
                f"지원하지 않는 DB 버전입니다: {version} (지원 버전 {SCHEMA_VERSION})"
            )
        if version < SCHEMA_VERSION:
            # 모든 단계를 한 트랜잭션으로: 중간에 실패하면 원래 버전 그대로 남는다.
            with transaction(conn):
                for step in range(version + 1, SCHEMA_VERSION + 1):
                    for statement in _MIGRATIONS[step]:
                        conn.execute(statement)
                    if step == 6:
                        _fill_folder_account(conn)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    except BaseException:
        conn.close()
        raise
    return conn
