"""가져오기 화면의 흐름: ZIP 저장 → 가져오기 → 직전 스냅샷과 비교 → 후보 저장.

오류 메시지에는 파일 이름과 경로를 넣지 않는다(파일 이름에 계정 아이디가 들어 있다).
"""

import hashlib
import re
import sqlite3
import zlib
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path, PureWindowsPath

from instagram_analyzer.compare import Changes, Snapshot, get_changes, list_snapshots
from instagram_analyzer.db import SchemaVersionError
from instagram_analyzer.export_reader import SECTION_LABELS, ExportReadError
from instagram_analyzer.graph_api import GraphApiError
from instagram_analyzer.importer import (
    ImportResult,
    OtherAccountError,
    ZipLocationError,
    file_sha256,
    find_import,
    import_zip,
    snapshot_date_for,
)
from instagram_analyzer.kst import format_kst
from instagram_analyzer.likes_paste import LikesPasteError
from instagram_analyzer.relation_view import people, recent_note, rename_counts
from instagram_analyzer.renames import save_candidates
from instagram_analyzer.token_store import TokenError

ALREADY_IMPORTED = "이미 가져온 ZIP입니다"
FIRST_SNAPSHOT = "첫 스냅샷이라 비교할 대상이 없음"
MISSING = "파일 없음"

# 화면에서 잡아 안내할 오류. 그 밖의 오류는 프로그램 버그로 보고 그대로 둔다.
EXPECTED_ERRORS = (
    ExportReadError,
    ZipLocationError,
    OtherAccountError,
    SchemaVersionError,
    GraphApiError,
    TokenError,
    LikesPasteError,
    sqlite3.Error,
    OSError,
)


@dataclass(frozen=True)
class ImportReport:
    """가져오기 한 번의 결과."""

    result: ImportResult
    previous: Snapshot | None = None  # 기준일 순서에서 바로 앞 스냅샷
    changes: Changes | None = None  # previous와 비교한 결과

    @property
    def pair(self) -> tuple[int, int] | None:
        """관계 화면에서 열 (이전 id, 이후 id)."""
        return (self.previous.id, self.result.import_id) if self.previous else None


def error_message(error: Exception) -> str:
    """사용자에게 보일 한국어 오류. 원래 메시지에 경로가 있을 수 있으면 쓰지 않는다."""
    if isinstance(
        error,
        (
            ExportReadError,
            ZipLocationError,
            OtherAccountError,
            SchemaVersionError,
            GraphApiError,
            TokenError,
            LikesPasteError,
        ),
    ):
        return str(error)
    if isinstance(error, sqlite3.Error):
        return "DB를 읽거나 저장하지 못했습니다. 다른 창에서 쓰고 있지 않은지 확인하세요."
    return "파일을 읽거나 저장하지 못했습니다. 디스크 공간과 파일 이름을 확인하세요."


# ---- ZIP 저장 위치 ----


def _safe_name(name: str) -> str:
    """브라우저가 준 파일 이름에서 폴더 부분과 Windows에서 못 쓰는 글자를 없앤다."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", PureWindowsPath(name).name)
    return cleaned or "export.zip"


def _place_upload(
    data_dir: Path, name: str, content: bytes | memoryview, sha256: str, now: datetime
) -> tuple[Path, bool]:
    """올린 ZIP을 둘 경로와, 같은 내용의 파일이 그 자리에 이미 있는지를 돌려준다.

    같은 이름의 다른 파일이 있으면 이름 뒤에 -2, -3을 붙인다.
    """
    original = Path(_safe_name(name))
    folder = data_dir / "raw" / snapshot_date_for(original, now)
    path, number = folder / original, 1
    while path.exists():
        if (
            path.is_file()
            and path.stat().st_size == len(content)
            and file_sha256(path) == sha256
        ):
            return path, True
        number += 1
        path = folder / f"{original.stem}-{number}{original.suffix}"
    return path, False


# ---- 가져오기 ----


def _read_and_save(
    conn: sqlite3.Connection, path: Path, data_dir: Path, now: datetime
) -> ImportResult:
    try:
        return import_zip(conn, path, data_dir, now)
    except (RuntimeError, zlib.error, EOFError) as error:
        # 암호가 걸렸거나 압축 데이터가 깨진 ZIP. read_export가 다루지 않는 오류다.
        raise ExportReadError(
            "ZIP 내용을 읽을 수 없습니다. 파일이 손상됐거나 암호가 걸려 있습니다."
        ) from error


def _finish(
    conn: sqlite3.Connection, result: ImportResult, now: datetime
) -> ImportReport:
    """새 스냅샷이면 바로 앞 스냅샷과 비교하고 아이디 변경 후보를 저장한다."""
    if not result.is_new:
        return ImportReport(result)
    snapshots = list_snapshots(conn)
    position = [snapshot.id for snapshot in snapshots].index(result.import_id)
    if position == 0:
        return ImportReport(result)
    previous = snapshots[position - 1]
    save_candidates(conn, previous.id, result.import_id, now)
    return ImportReport(
        result, previous, get_changes(conn, previous.id, result.import_id)
    )


def import_upload(
    conn: sqlite3.Connection,
    data_dir: Path,
    name: str,
    content: bytes | memoryview,
    now: datetime,
) -> ImportReport:
    """화면에 올린 ZIP을 data/raw/<기준일>/에 저장하고 가져온다.

    이미 가져온 내용이면 저장하지 않는다. 가져오기에 실패하면 이번에 만든 파일과
    빈 날짜 폴더를 지운다. 원래 있던 파일과 폴더는 건드리지 않는다.
    """
    sha256 = hashlib.sha256(content).hexdigest()
    if existing := find_import(conn, sha256):
        return ImportReport(existing)
    path, already_there = _place_upload(data_dir, name, content, sha256, now)
    if already_there:
        return _finish(conn, _read_and_save(conn, path, data_dir, now), now)

    new_folder = not path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with path.open("xb") as file:  # x: 그 사이에 생긴 파일도 덮어쓰지 않는다
            created = True
            file.write(content)
        result = _read_and_save(conn, path, data_dir, now)
    except BaseException:
        if created:
            path.unlink(missing_ok=True)
        if new_folder and not any(path.parent.iterdir()):
            path.parent.rmdir()
        raise
    return _finish(conn, result, now)


def import_from_folder(
    conn: sqlite3.Connection, data_dir: Path, path: Path, now: datetime
) -> ImportReport:
    """data/raw에 직접 넣어 둔 ZIP을 가져온다. 실패해도 파일은 그대로 둔다."""
    return _finish(conn, _read_and_save(conn, path, data_dir, now), now)


# ---- 폴더에서 찾기 ----


@lru_cache(maxsize=1024)
def _cached_sha256(path: Path, size: int, modified: int) -> str:
    """화면이 다시 그려질 때마다 큰 ZIP을 다시 읽지 않도록 해시를 기억한다."""
    return file_sha256(path)


def find_new_zips(conn: sqlite3.Connection | None, data_dir: Path) -> list[Path]:
    """data/raw 아래에서 아직 가져오지 않은 ZIP. DB가 없으면(None) 모두 새것이다."""
    found = []
    for path in sorted((data_dir / "raw").rglob("*.zip")):
        if not path.is_file():
            continue
        try:
            stat = path.stat()
            sha256 = _cached_sha256(path, stat.st_size, stat.st_mtime_ns)
        except (ExportReadError, OSError):
            # 아직 복사 중이라 열 수 없는 파일. 목록에는 두고 가져올 때 다시 읽는다.
            found.append(path)
            continue
        if conn is None or find_import(conn, sha256) is None:
            found.append(path)
    return found


# ---- 화면에 보일 표와 문장 ----


def section_table(result: ImportResult) -> dict[str, list[str]]:
    """섹션별 건수. ZIP에 파일이 없던 섹션은 0이 아니라 "파일 없음"이다."""

    def skipped(counts: dict[str, int], section: str) -> str:
        return f"{counts.get(section, 0):,}" if section in result.counts else ""

    return {
        "항목": list(SECTION_LABELS.values()),
        "건수": [_count(result.counts, section) for section in SECTION_LABELS],
        "아이디 없음": [skipped(result.missing_usernames, s) for s in SECTION_LABELS],
        "중복": [skipped(result.duplicates, s) for s in SECTION_LABELS],
    }


def _count(counts: dict[str, int], section: str) -> str:
    return f"{counts[section]:,}" if section in counts else MISSING


def change_lines(changes: Changes) -> list[str]:
    note = recent_note(changes)
    return [
        f"새 팔로워: {people(changes.new_followers)}",
        f"새 팔로잉: {people(changes.new_following)}",
        f"사라진 팔로워: {people(changes.lost_followers)}",
        f"내가 언팔로우한 계정: {people(changes.unfollowed)}" + (f" ({note})" if note else ""),
        f"아이디 변경: {rename_counts(changes)}",
    ]


def history_table(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """가져오기 기록. 최근에 가져온 것부터 보여준다."""
    counts: dict[int, dict[str, int]] = {}
    for import_id, section, count in conn.execute(
        "SELECT import_id, section, item_count FROM sections"
    ):
        counts.setdefault(import_id, {})[section] = count
    imports = conn.execute(
        "SELECT id, snapshot_date, imported_at, file_path FROM imports ORDER BY id DESC"
    ).fetchall()
    table = {
        "기준일": [row[1] for row in imports],
        "가져온 시각": [format_kst(row[2]) for row in imports],
        "파일": [row[3] for row in imports],
    }
    for section, label in SECTION_LABELS.items():
        table[label] = [_count(counts.get(row[0], {}), section) for row in imports]
    return table
