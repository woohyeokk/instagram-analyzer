"""데이터 폴더 전체를 ZIP 하나로 백업하고 바로 확인한다. 규칙은 docs/backup-design.md를 따른다.

- secrets/(토큰)와 backups/는 어디에 있든 넣지 않는다.
- 오류 문장과 manifest.json에 절대 경로와 아이디를 넣지 않는다.
"""

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import IO

from instagram_analyzer.kst import KST
from instagram_analyzer.settings import data_root, fixed_data_dir
from instagram_analyzer.zip_name import ZIP_NAME

BACKUPS = "backups"
EXCLUDED_FOLDERS = {"secrets", BACKUPS}
DB_NAME = "app.db"
TEMP_SUFFIXES = (".db-journal", ".db-wal", ".db-shm")
MANIFEST = "manifest.json"
HIDDEN_USERNAME = "<아이디>"
# 이미 압축된 파일은 다시 압축해도 거의 줄지 않는다
COMPRESSED = {".zip", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".mp4", ".mov"}
_NAME = re.compile(r"backup-(\d{8}-\d{6})(?:-\d+)?(-unverified)?\.zip")
_CHUNK = 1024 * 1024


class BackupError(Exception):
    """백업할 수 없거나 백업 폴더가 잘못됐을 때 발생한다. 메시지에 경로를 넣지 않는다."""


@dataclass(frozen=True)
class BackupResult:
    name: str
    file_count: int  # manifest.json은 세지 않는다
    size: int
    problem: str | None  # 확인에 실패한 이유. 문제가 없으면 None


@dataclass(frozen=True)
class BackupFile:
    name: str
    size: int
    made_on: date  # 파일 이름에 적힌 한국 날짜
    verified: bool


# ---- 백업 폴더 ----


def backup_source() -> Path:
    """백업할 폴더. 환경 변수로 폴더 하나만 쓰면 그 폴더, 아니면 모든 계정이 든 폴더."""
    return fixed_data_dir() or data_root()


def _settings_path(root: Path) -> Path:
    return root / "backup.json"


def check_folder(root: Path, folder: Path) -> Path:
    """백업을 둘 수 있는 폴더인지 확인한다. 백업이 자기 자신을 담지 않게 한다."""
    folder, root = folder.resolve(), root.resolve()
    if folder.is_relative_to(root):
        parts = folder.relative_to(root).parts
        if not parts or parts[0].casefold() != BACKUPS:
            raise BackupError(
                "데이터 폴더 안에는 backups 폴더에만 백업할 수 있습니다. 다른 폴더를 고르세요."
            )
    return folder


def load_folder(root: Path) -> Path | None:
    """설정한 백업 폴더. 설정하지 않았으면(기본 위치) None."""
    try:
        saved = json.loads(_settings_path(root).read_text(encoding="utf-8"))["folder"]
        if not isinstance(saved, str) or not Path(saved).is_absolute():
            raise ValueError
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError):
        raise BackupError("백업 설정 파일(backup.json)을 읽을 수 없습니다.") from None
    return Path(saved)


def save_folder(root: Path, text: str) -> None:
    """백업 폴더를 바꾼다. 있는 폴더만 받는다."""
    # Windows의 "경로로 복사"는 앞뒤에 큰따옴표를 붙인다
    text = text.strip().strip('"').strip()
    if not text:
        raise BackupError("백업 폴더의 경로를 입력하세요.")
    folder = Path(text)
    if not folder.is_absolute():
        raise BackupError("드라이브 이름부터 시작하는 전체 경로를 입력하세요.")
    if not folder.is_dir():
        raise BackupError("폴더를 찾을 수 없습니다. 먼저 만들고 경로를 확인하세요.")
    folder = check_folder(root, folder)
    path = _settings_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    try:
        content = json.dumps({"folder": str(folder)}, ensure_ascii=False, indent=2)
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)  # 쓰다가 멈춰도 기존 파일이 깨지지 않게 바꿔 넣는다
    finally:
        temp.unlink(missing_ok=True)


def reset_folder(root: Path) -> None:
    _settings_path(root).unlink(missing_ok=True)


def location_label(folder: Path | None) -> str:
    """화면에 보일 위치. 경로에 PC 사용자 이름이 들어 있을 수 있어 전체를 보여주지 않는다."""
    if folder is None:
        return f"data\\{BACKUPS}"
    drive = folder.drive if re.fullmatch(r"[A-Za-z]:", folder.drive) else ""
    return f"직접 정한 폴더({drive} 드라이브)" if drive else "직접 정한 폴더"


# ---- 만들기 ----


def _source_files(root: Path) -> Iterator[Path]:
    """백업할 파일. 순서는 항상 같다."""
    for folder, names, files in os.walk(root, onerror=_raise):
        names[:] = sorted(n for n in names if n.casefold() not in EXCLUDED_FOLDERS)
        for name in sorted(files):
            path = Path(folder) / name
            if name.casefold().endswith(TEMP_SUFFIXES):
                continue
            if path == root / MANIFEST:  # 복원할 때 백업 ZIP에서 풀려 나온 것
                continue
            yield path


def _raise(error: OSError) -> None:
    raise error  # 읽지 못한 폴더를 조용히 빼고 백업하지 않는다


def _hide_username(path: str) -> str:
    """내보내기 ZIP의 이름에 든 아이디를 가린다."""
    folder, slash, name = path.rpartition("/")
    if match := ZIP_NAME.fullmatch(name):
        name = name[: match.start("username")] + HIDDEN_USERNAME + name[match.end("username") :]
    return folder + slash + name


def _schema_version(db: Path) -> int:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def _copy_db(source: Path, target: Path) -> None:
    """앱이 쓰는 중이어도 온전한 사본이 되도록 SQLite의 backup 기능으로 복사한다."""
    with closing(sqlite3.connect(source)) as old, closing(sqlite3.connect(target)) as new:
        old.backup(new)


def _copy(source: IO[bytes], target: IO[bytes] | None = None) -> tuple[int, str]:
    """(크기, sha256). target이 있으면 읽은 내용을 그대로 쓴다."""
    size, digest = 0, hashlib.sha256()
    while chunk := source.read(_CHUNK):
        size += len(chunk)
        digest.update(chunk)
        if target:
            target.write(chunk)
    return size, digest.hexdigest()


def _write(root: Path, target: Path, now: datetime) -> int:
    """백업 ZIP을 쓰고 넣은 파일 수를 돌려준다."""
    files, databases = [], []
    with (
        tempfile.TemporaryDirectory() as temp,
        zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as archive,
    ):
        copied = Path(temp) / DB_NAME
        for path in _source_files(root):
            name = path.relative_to(root).as_posix()
            info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
            packed = path.suffix.casefold() in COMPRESSED
            info.compress_type = zipfile.ZIP_STORED if packed else zipfile.ZIP_DEFLATED
            content = path
            if path.name.casefold() == DB_NAME:
                copied.unlink(missing_ok=True)
                _copy_db(path, copied)
                databases.append({"path": name, "schema_version": _schema_version(copied)})
                content = copied
            with content.open("rb") as source, archive.open(info, "w", force_zip64=True) as entry:
                size, sha256 = _copy(source, entry)
            files.append({"path": _hide_username(name), "size": size, "sha256": sha256})
        manifest = {
            "made_at": now.isoformat(timespec="seconds"),
            "files": files,
            "databases": databases,
        }
        archive.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
    return len(files)


def verify(path: Path) -> str | None:
    """백업 ZIP을 다시 열어 확인한다. 문제가 있으면 이유, 없으면 None.

    manifest의 파일 이름은 아이디를 가린 것이라, ZIP에 든 순서대로 짝을 지어 비교한다.
    """
    try:
        with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory() as temp:
            manifest = json.loads(archive.read(MANIFEST))
            entries = [info for info in archive.infolist() if info.filename != MANIFEST]
            listed = [file["path"] for file in manifest["files"]]
            if [_hide_username(info.filename) for info in entries] != listed:
                return "들어 있는 파일이 목록과 다릅니다."
            wrong = 0
            for info, file in zip(entries, manifest["files"], strict=True):
                with archive.open(info) as source:
                    wrong += _copy(source) != (file["size"], file["sha256"])
            if wrong:
                return f"파일 {wrong:,}개의 내용이 목록과 다릅니다."
            copied = Path(temp) / DB_NAME
            for database in manifest["databases"]:
                with archive.open(database["path"]) as source, copied.open("wb") as target:
                    _copy(source, target)
                with closing(sqlite3.connect(copied)) as conn:
                    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                        return "DB 검사(integrity_check)에서 문제가 나왔습니다."
                if _schema_version(copied) != database["schema_version"]:
                    return "DB의 스키마 버전이 목록과 다릅니다."
    except sqlite3.Error:
        return "DB 복사본을 열 수 없습니다."
    except (zipfile.BadZipFile, zipfile.LargeZipFile, KeyError, ValueError, TypeError):
        return "백업 ZIP을 다시 읽을 수 없습니다."
    return None


def _free_path(folder: Path, stem: str, suffix: str) -> Path:
    path, number = folder / f"{stem}{suffix}", 1
    while path.exists():
        number += 1
        path = folder / f"{stem}-{number}{suffix}"
    return path


def create_backup(root: Path, folder: Path | None, now: datetime) -> BackupResult:
    """백업을 만들고 확인한다. folder가 None이면 기본 위치(<데이터 폴더>/backups).

    다 쓰기 전에는 이름이 .part로 끝나므로 쓰다가 멈춘 파일이 백업으로 보이지 않는다.
    확인에 실패한 백업은 지우지 않고 이름에 -unverified를 붙인다.
    """
    if folder is None:
        if not root.is_dir():
            raise BackupError("백업할 데이터가 없습니다.")
        folder = root / BACKUPS
        folder.mkdir(exist_ok=True)
    elif not folder.is_dir():
        raise BackupError(
            "백업 폴더를 찾을 수 없습니다. 외장 드라이브라면 연결했는지 확인하세요."
        )
    folder = check_folder(root, folder)
    if next(_source_files(root), None) is None:
        raise BackupError("백업할 데이터가 없습니다.")
    now = now.astimezone(KST)
    stem = f"backup-{now:%Y%m%d-%H%M%S}"
    temp = _free_path(folder, stem, ".part")
    try:
        file_count = _write(root, temp, now)
        problem = verify(temp)
        path = _free_path(folder, stem, "-unverified.zip" if problem else ".zip")
        temp.rename(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return BackupResult(path.name, file_count, path.stat().st_size, problem)


# ---- 목록 ----


def list_backups(root: Path, folder: Path | None) -> list[BackupFile]:
    """백업 폴더에 있는 백업. 최근 것부터. 폴더가 없으면 빈 목록."""
    folder = folder or root / BACKUPS
    found = []
    for path in folder.iterdir() if folder.is_dir() else ():
        match = _NAME.fullmatch(path.name)
        if match and path.is_file():
            try:
                made_on = datetime.strptime(match[1], "%Y%m%d-%H%M%S").date()
            except ValueError:
                continue
            found.append(BackupFile(path.name, path.stat().st_size, made_on, not match[2]))
    return sorted(found, key=lambda backup: backup.name, reverse=True)


def last_backup_text(backups: list[BackupFile], today: date) -> str:
    """확인을 마친 백업만 센다."""
    days = [backup.made_on for backup in backups if backup.verified]
    if not days:
        return "마지막 백업: 없음"
    ago = (today - max(days)).days
    return f"마지막 백업: {f'{ago:,}일 전' if ago > 0 else '오늘'}"


def size_text(size: int) -> str:
    if size < 1024:
        return f"{size:,}B"
    value = float(size)
    for unit in ("KB", "MB", "GB"):
        value /= 1024
        if value < 1024 or unit == "GB":
            break
    return f"{value:,.1f}{unit}"


def backup_table(backups: list[BackupFile]) -> dict[str, list[str]]:
    return {
        "이름": [backup.name for backup in backups],
        "크기": [size_text(backup.size) for backup in backups],
        "만든 날짜": [backup.made_on.isoformat() for backup in backups],
        "확인": ["완료" if backup.verified else "실패" for backup in backups],
    }
