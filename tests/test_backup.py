"""백업. 데이터 폴더와 백업 폴더는 모두 임시 폴더다."""

import hashlib
import json
import sqlite3
import zipfile
from contextlib import closing
from datetime import date, datetime

import pytest

from instagram_analyzer import backup
from instagram_analyzer.accounts import MAIN, account_folder, load_account
from instagram_analyzer.backup import (
    BackupError,
    BackupFile,
    backup_source,
    check_folder,
    create_backup,
    last_backup_text,
    list_backups,
    load_folder,
    location_label,
    reset_folder,
    save_folder,
    size_text,
    verify,
)
from instagram_analyzer.db import SCHEMA_VERSION, connect, transaction
from instagram_analyzer.kst import KST
from instagram_analyzer.settings import DATA_DIR_ENV
from instagram_analyzer.token_store import load_token
from tests.fixtures.graph_api import FAKE_TOKEN
from tests.fixtures.two_accounts import FIRST, SECOND, make_accounts

NOW = datetime(2026, 12, 20, 21, 5, 0, tzinfo=KST)
NAME = "backup-20261220-210500.zip"


@pytest.fixture
def root(graph, tmp_path):
    """계정 두 개. 둘 다 토큰이 있고, 빼야 할 파일을 여러 곳에 더 넣었다."""
    root = tmp_path / "root"
    second = account_folder(root, make_accounts(root, tmp_path))
    (second / "secrets").mkdir()
    for path in (
        second / "secrets" / "graph_api.json",
        root / "secrets" / "graph_api.tmp",
        root / "raw" / "Secrets" / "old" / "copy.json",
        root / "backups" / "backup-20261201-000000.zip",
        root / "accounts" / "backups" / "old.txt",
        root / "old.db-journal",
        second / "old.db-wal",
        second / "old.db-shm",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(FAKE_TOKEN, encoding="utf-8")
    return root


def names(path):
    with zipfile.ZipFile(path) as archive:
        return archive.namelist()


def read_manifest(path):
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read("manifest.json"))


def rewrite(path, change):
    """ZIP의 파일 내용을 바꿔 다시 쓴다. change(이름, 내용) → 내용(None이면 뺌)."""
    with zipfile.ZipFile(path) as archive:
        files = [(name, archive.read(name)) for name in archive.namelist()]
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files:
            if (content := change(name, content)) is not None:
                archive.writestr(name, content)


# ---- 내용 ----


def test_contains_every_account_but_no_secrets(root):
    result = create_backup(root, None, NOW)
    path = root / "backups" / NAME
    assert (result.name, result.problem) == (NAME, None)
    assert result.size == path.stat().st_size
    found = names(path)
    assert result.file_count == len(found) - 1
    assert found == [
        "accounts.json",
        "app.db",
        "accounts/account-2/app.db",
        f"accounts/account-2/raw/2026-02-02/instagram-{SECOND}-2026-02-02-fake01.zip",
        f"raw/2026-01-05/instagram-{FIRST}-2026-01-05-fake01.zip",
        f"raw/2026-02-02/instagram-{FIRST}-2026-02-02-fake01.zip",
        "manifest.json",
    ]


def test_token_is_nowhere_in_backup(root):
    assert load_token(root).token == FAKE_TOKEN  # 토큰이 실제로 있는 상태에서 확인한다
    create_backup(root, None, NOW)
    with zipfile.ZipFile(root / "backups" / NAME) as archive:
        for name in archive.namelist():
            parts = [part.lower() for part in name.split("/")]
            assert "secrets" not in parts and "backups" not in parts
            assert FAKE_TOKEN.encode() not in archive.read(name)
    assert FAKE_TOKEN.encode() not in (root / "backups" / NAME).read_bytes()


@pytest.fixture
def simple(tmp_path):
    """DB 하나와 파일 몇 개가 든 데이터 폴더."""
    root = tmp_path / "data"
    connect(root / "app.db").close()
    folder = root / "raw" / "2026-12-19"
    folder.mkdir(parents=True)
    (folder / "instagram-example_me-2026-12-19-fake01.zip").write_bytes(b"zip" * 1000)
    (folder / "likes-1.txt").write_text("가짜\n" * 1000, encoding="utf-8")
    return root


def test_manifest(simple):
    create_backup(simple, None, NOW)
    path = simple / "backups" / NAME
    manifest = read_manifest(path)
    assert manifest["made_at"] == "2026-12-20T21:05:00+09:00"
    assert manifest["databases"] == [{"path": "app.db", "schema_version": SCHEMA_VERSION}]
    assert [file["path"] for file in manifest["files"]] == [
        "app.db",
        "raw/2026-12-19/instagram-<아이디>-2026-12-19-fake01.zip",
        "raw/2026-12-19/likes-1.txt",
    ]
    with zipfile.ZipFile(path) as archive:
        assert "example_me" not in archive.read("manifest.json").decode()
        for info, file in zip(archive.infolist(), manifest["files"], strict=False):
            content = archive.read(info)
            assert file["size"] == len(content)
            assert file["sha256"] == hashlib.sha256(content).hexdigest()
        stored = archive.infolist()[1], archive.infolist()[2]
    assert stored[0].compress_type == zipfile.ZIP_STORED
    assert stored[1].compress_size < stored[1].file_size


def test_db_copy_has_committed_data_only(simple):
    """다른 연결이 쓰는 중이어도 저장이 끝난 내용만 온전히 들어간다."""
    with closing(sqlite3.connect(simple / "app.db", isolation_level=None)) as writer:
        writer.execute("PRAGMA journal_mode = WAL")
        writer.execute("INSERT INTO folder_account VALUES (1, 'example_me')")  # -wal에만 있다
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO accounts (username) VALUES ('example_unsaved')")
        result = create_backup(simple, None, NOW)
        writer.execute("ROLLBACK")
    assert result.problem is None
    path = simple / "backups" / NAME
    assert not [n for n in names(path) if n.endswith(("-wal", "-shm"))]
    with zipfile.ZipFile(path) as archive:
        archive.extract("app.db", simple.parent / "restored")
    with closing(sqlite3.connect(simple.parent / "restored" / "app.db")) as conn:
        assert conn.execute("SELECT username FROM folder_account").fetchall() == [("example_me",)]
        assert conn.execute("SELECT count(*) FROM accounts").fetchone() == (0,)


def test_restore_by_extracting(root, tmp_path):
    create_backup(root, None, NOW)
    restored = tmp_path / "restored"
    with zipfile.ZipFile(root / "backups" / NAME) as archive:
        archive.extractall(restored)
    main = load_account(MAIN, restored)
    assert (main.username, main.has_token) == (FIRST, False)
    assert load_account("account-2", account_folder(restored, "account-2")).username == SECOND
    # 풀려 나온 manifest.json은 다음 백업에 겹쳐 들어가지 않는다
    again = create_backup(restored, None, NOW)
    assert again.problem is None
    assert names(restored / "backups" / NAME).count("manifest.json") == 1


# ---- 확인 ----


def test_verify_finds_changes(simple):
    create_backup(simple, None, NOW)
    path = simple / "backups" / NAME
    original = path.read_bytes()
    assert verify(path) is None
    rewrite(path, lambda n, c: c + b"x" if n.endswith(".txt") else c)
    assert verify(path) == "파일 1개의 내용이 목록과 다릅니다."
    path.write_bytes(original)
    rewrite(path, lambda n, c: None if n.endswith(".txt") else c)
    assert verify(path) == "들어 있는 파일이 목록과 다릅니다."
    path.write_bytes(original)
    rewrite(path, lambda n, c: None if n == "manifest.json" else c)
    assert verify(path) == "백업 ZIP을 다시 읽을 수 없습니다."
    path.write_bytes(original[: len(original) // 2])
    assert verify(path) == "백업 ZIP을 다시 읽을 수 없습니다."


def test_damaged_db_is_reported_and_kept(simple):
    with closing(connect(simple / "app.db")) as conn, transaction(conn):
        conn.executemany(
            "INSERT INTO accounts (username) VALUES (?)", [(f"example_{n}",) for n in range(5000)]
        )
    db = simple / "app.db"
    content = bytearray(db.read_bytes())
    middle = len(content) // 2 // 4096 * 4096
    content[middle : middle + 4096] = b"\xff" * 4096
    db.write_bytes(content)
    result = create_backup(simple, None, NOW)
    assert result.problem and result.name == "backup-20261220-210500-unverified.zip"
    (found,) = list_backups(simple, None)
    assert found.name == result.name and not found.verified
    assert last_backup_text([found], NOW.date()) == "마지막 백업: 없음"


def test_failure_leaves_no_partial_file(simple, monkeypatch):
    def broken(*args):
        raise OSError("디스크가 가득 참")

    monkeypatch.setattr(backup, "_copy", broken)
    with pytest.raises(OSError):
        create_backup(simple, None, NOW)
    assert list((simple / "backups").iterdir()) == []


def test_same_second_does_not_overwrite(simple):
    create_backup(simple, None, NOW)
    second = create_backup(simple, None, NOW)
    assert second.name == "backup-20261220-210500-2.zip"
    assert second.problem is None and second.file_count == 3  # 앞의 백업은 들어가지 않는다
    assert len(list_backups(simple, None)) == 2


def test_nothing_to_back_up(tmp_path):
    with pytest.raises(BackupError, match="데이터가 없습니다"):
        create_backup(tmp_path / "none", None, NOW)
    assert not (tmp_path / "none").exists()


# ---- 폴더 ----


def test_source_is_all_accounts_or_fixed_folder(tmp_path, monkeypatch):
    assert backup_source() == (tmp_path / "root").resolve()  # conftest가 정한 DATA_ROOT
    monkeypatch.setenv(DATA_DIR_ENV, str(tmp_path / "one"))
    assert backup_source() == (tmp_path / "one").resolve()


def test_folder_inside_data_is_refused(simple, tmp_path):
    for folder in (simple, simple / "raw", simple / "raw" / ".." / "raw", simple / "raw" / "backups"):
        folder.mkdir(parents=True, exist_ok=True)
        with pytest.raises(BackupError, match="backups 폴더에만"):
            save_folder(simple, str(folder))
        with pytest.raises(BackupError):  # 설정 파일을 직접 고친 때도 막는다
            create_backup(simple, folder, NOW)
    assert load_folder(simple) is None
    for allowed in (simple / "backups", simple / "Backups" / "inner", tmp_path / "data-backup"):
        check_folder(simple, allowed)


def test_custom_folder(simple, tmp_path):
    outside = tmp_path / "외장 드라이브"
    for text in ("", "backup", str(outside)):  # 빈칸, 상대 경로, 없는 폴더
        with pytest.raises(BackupError) as caught:
            save_folder(simple, text)
        assert str(tmp_path) not in str(caught.value)
    outside.mkdir()
    save_folder(simple, f' "{outside}" ')
    assert load_folder(simple) == outside.resolve()
    result = create_backup(simple, load_folder(simple), NOW)
    assert (outside / result.name).exists() and not (simple / "backups").exists()
    assert "backup.json" in names(outside / result.name)

    outside.rename(tmp_path / "뽑음")
    assert list_backups(simple, load_folder(simple)) == []
    with pytest.raises(BackupError, match="외장 드라이브"):
        create_backup(simple, load_folder(simple), NOW)
    assert not outside.exists()
    reset_folder(simple)
    assert load_folder(simple) is None


@pytest.mark.parametrize("content", ["{", "[]", "{}", '{"folder": 3}', '{"folder": "relative"}'])
def test_broken_settings(simple, content):
    (simple / "backup.json").write_text(content, encoding="utf-8")
    with pytest.raises(BackupError, match=r"backup\.json"):
        load_folder(simple)


def test_location_label_hides_path(tmp_path):
    assert location_label(None) == "data\\backups"
    label = location_label(tmp_path)
    assert label.startswith("직접 정한 폴더") and tmp_path.name not in label


# ---- 목록 ----


def test_list_and_last_backup(simple):
    folder = simple / "backups"
    folder.mkdir()
    for name in (
        "backup-20261218-090000.zip",
        "backup-20261201-090000.zip",
        "backup-20261220-090000-unverified.zip",
        "backup-20261299-090000.zip",  # 없는 날짜
        "backup-20261220-210500.part",
        "other.zip",
    ):
        (folder / name).write_bytes(b"x" * 2048)
    found = list_backups(simple, None)
    assert [b.name[7:15] for b in found] == ["20261220", "20261218", "20261201"]
    assert found[1] == BackupFile("backup-20261218-090000.zip", 2048, date(2026, 12, 18), True)
    assert last_backup_text(found, date(2026, 12, 20)) == "마지막 백업: 2일 전"
    assert last_backup_text(found, date(2026, 12, 18)) == "마지막 백업: 오늘"
    assert last_backup_text([], date(2026, 12, 18)) == "마지막 백업: 없음"


def test_size_text():
    assert [size_text(n) for n in (500, 2048, 5 * 1024**2, 3 * 1024**4)] == [
        *("500B", "2.0KB", "5.0MB", "3,072.0GB"),
    ]
