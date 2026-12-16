"""SQLite 연결과 스키마 생성. 테이블 구조와 규칙은 docs/db-design.md를 따른다."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 1

_SCHEMA = (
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
    f"PRAGMA user_version = {SCHEMA_VERSION}",
)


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


def connect(db_path: str | Path) -> sqlite3.Connection:
    """DB를 열고, 새 파일이면 스키마를 만든다. 쓰기는 transaction()으로 묶는다."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: 트랜잭션 시작과 끝을 transaction()에서만 정한다.
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            with transaction(conn):
                for statement in _SCHEMA:
                    conn.execute(statement)
        elif version != SCHEMA_VERSION:
            raise SchemaVersionError(
                f"지원하지 않는 DB 버전입니다: {version} (지원 버전 {SCHEMA_VERSION})"
            )
    except BaseException:
        conn.close()
        raise
    return conn
