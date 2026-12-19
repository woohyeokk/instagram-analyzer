"""내보내기 ZIP을 SQLite에 저장한다. 규칙은 docs/db-design.md를 따른다."""

import hashlib
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from instagram_analyzer.db import folder_username, set_folder_username, transaction
from instagram_analyzer.export_reader import ExportItem, ExportReadError, read_export
from instagram_analyzer.kst import KST
from instagram_analyzer.zip_name import ZIP_NAME, zip_username

# 스냅샷마다 전체를 저장하는 섹션
RELATION_SECTIONS = (
    "followers",
    "following",
    "recently_unfollowed",
    "pending_follow_requests",
    "recent_follow_requests",
    "removed_suggestions",
    "blocked",
)
# 처음 본 것만 추가하는 섹션 → my_activity.kind
ACTIVITY_KINDS = {
    "liked_posts": "liked_post",
    "liked_comments": "liked_comment",
    "comments": "comment",
}

_FOLDER_NAME = re.compile(r"(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})")

NO_ACCOUNT_IN_NAME = (
    "파일 이름에서 계정 아이디를 읽지 못해 이 계정의 ZIP인지 확인하지 못했습니다."
)


class ZipLocationError(Exception):
    """ZIP이 data/ 밖에 있을 때 발생한다."""


class OtherAccountError(Exception):
    """이 데이터 폴더의 계정이 아닌 ZIP일 때 발생한다. 메시지에 아이디를 넣지 않는다."""

    def __init__(self) -> None:
        super().__init__(
            "다른 계정의 ZIP입니다. 사이드바에서 그 계정으로 바꾼 뒤 가져오세요."
        )


@dataclass
class ImportResult:
    is_new: bool  # False면 이미 가져온 ZIP이라 아무것도 저장하지 않았다
    import_id: int
    snapshot_date: str
    # ZIP에 있던 섹션만 들어 있다. 값은 원본의 항목 수
    counts: dict[str, int]
    # 새로 저장할 때만 채운다. 관계 섹션에서 저장하지 않은 항목 수
    missing_usernames: dict[str, int] = field(default_factory=dict)
    duplicates: dict[str, int] = field(default_factory=dict)
    # 파일 이름에 아이디가 없어 어느 계정의 ZIP인지 확인하지 못했다
    unknown_account: bool = False


def _valid_date(match: re.Match[str] | None) -> str | None:
    if not match:
        return None
    try:
        return date.fromisoformat(match["date"]).isoformat()
    except ValueError:
        return None


def snapshot_date_for(zip_path: Path, now: datetime) -> str:
    """기준일: 파일 이름의 날짜 → 상위 폴더 이름 → 가져온 날짜(한국 시간)."""
    return (
        _valid_date(ZIP_NAME.fullmatch(zip_path.name))
        or _valid_date(_FOLDER_NAME.fullmatch(zip_path.parent.name))
        or now.astimezone(KST).date().isoformat()
    )


def file_sha256(path: Path) -> str:
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except FileNotFoundError as error:
        raise ExportReadError("ZIP 파일을 찾을 수 없습니다.") from error
    except OSError as error:
        raise ExportReadError("ZIP 파일을 열 수 없습니다.") from error


def find_import(conn: sqlite3.Connection, sha256: str) -> ImportResult | None:
    """같은 내용의 ZIP을 이미 가져왔으면 그 결과를, 아니면 None을 돌려준다."""
    row = conn.execute(
        "SELECT id, snapshot_date FROM imports WHERE sha256 = ?", (sha256,)
    ).fetchone()
    if row is None:
        return None
    counts = conn.execute(
        "SELECT section, item_count FROM sections WHERE import_id = ?", (row[0],)
    )
    return ImportResult(False, row[0], row[1], dict(counts.fetchall()))


def _account_id(conn: sqlite3.Connection, username: str, snapshot_date: str) -> int:
    """계정 번호를 찾거나 만든다. 옛 ZIP을 나중에 넣으면 처음 나온 날짜를 앞당긴다."""
    return conn.execute(
        """
        INSERT INTO accounts (username, first_seen_date) VALUES (?, ?)
        ON CONFLICT (username) DO UPDATE
            SET first_seen_date = min(first_seen_date, excluded.first_seen_date)
        RETURNING id
        """,
        (username, snapshot_date),
    ).fetchone()[0]


def _event_time(item: ExportItem) -> str | None:
    return item.time.isoformat() if item.time else None


def _save_relations(
    conn: sqlite3.Connection, result: ImportResult, section: str, items: list[ExportItem]
) -> None:
    seen: set[int] = set()
    missing = duplicates = 0
    for item in items:
        if item.username is None:
            missing += 1
            continue
        account_id = _account_id(conn, item.username, result.snapshot_date)
        duplicates += account_id in seen
        seen.add(account_id)
        # 한 섹션에 같은 계정이 여러 번 나오면 가장 최근 항목을 남긴다.
        conn.execute(
            """
            INSERT INTO relation_items (import_id, section, account_id, event_time, url)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (import_id, section, account_id) DO UPDATE
                SET event_time = excluded.event_time, url = excluded.url
                WHERE excluded.event_time > ifnull(event_time, '')
            """,
            (result.import_id, section, account_id, _event_time(item), item.url),
        )
    if missing:
        result.missing_usernames[section] = missing
    if duplicates:
        result.duplicates[section] = duplicates


def _save_activity(
    conn: sqlite3.Connection, result: ImportResult, kind: str, items: list[ExportItem]
) -> None:
    for item in items:
        account_id = (
            _account_id(conn, item.username, result.snapshot_date)
            if item.username
            else None
        )
        conn.execute(
            """
            INSERT INTO my_activity
                (kind, account_id, event_time, url, text, first_import_id)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            (
                kind,
                account_id,
                _event_time(item),
                item.url,
                item.text,
                result.import_id,
            ),
        )


def _check_account(conn: sqlite3.Connection, username: str) -> None:
    """처음이면 이 폴더의 계정으로 적고, 이미 적힌 계정과 다르면 거부한다."""
    owner = folder_username(conn)
    if owner is None:
        set_folder_username(conn, username)
    elif owner.lower() != username:
        raise OtherAccountError


def import_zip(
    conn: sqlite3.Connection,
    zip_path: str | Path,
    data_dir: str | Path,
    now: datetime | None = None,
) -> ImportResult:
    """ZIP 하나를 한 트랜잭션으로 저장한다. 같은 ZIP이면 저장하지 않는다.

    파일 이름의 아이디가 이 폴더의 계정과 다르면 OtherAccountError.

    now는 가져온 시각(시간대 포함)이며 생략하면 현재 시각이다.
    """
    zip_path = Path(zip_path).resolve()
    now = now or datetime.now(UTC)

    sha256 = file_sha256(zip_path)
    if existing := find_import(conn, sha256):
        return existing
    try:
        file_path = zip_path.relative_to(Path(data_dir).resolve()).as_posix()
    except ValueError as error:
        raise ZipLocationError(
            "ZIP을 data/raw/<날짜>/ 폴더에 넣은 뒤 다시 실행하세요."
        ) from error

    data = read_export(zip_path)
    snapshot_date = snapshot_date_for(zip_path, now)
    username = zip_username(zip_path.name)
    with transaction(conn):
        if username:
            _check_account(conn, username)
        import_id = conn.execute(
            """
            INSERT INTO imports (sha256, file_path, snapshot_date, imported_at)
            VALUES (?, ?, ?, ?) RETURNING id
            """,
            (
                sha256,
                file_path,
                snapshot_date,
                now.astimezone(UTC).isoformat(timespec="seconds"),
            ),
        ).fetchone()[0]
        result = ImportResult(
            True, import_id, snapshot_date, {}, unknown_account=username is None
        )
        for section in (*RELATION_SECTIONS, *ACTIVITY_KINDS):
            if section not in data.found:
                continue
            items = getattr(data, section)
            result.counts[section] = len(items)
            conn.execute(
                "INSERT INTO sections (import_id, section, item_count) VALUES (?, ?, ?)",
                (import_id, section, len(items)),
            )
            if section in ACTIVITY_KINDS:
                _save_activity(conn, result, ACTIVITY_KINDS[section], items)
            else:
                _save_relations(conn, result, section, items)
    return result
