"""계정 목록과 계정별 데이터 폴더. 화면과 세션은 다루지 않는다(docs/screen-design.md).

- 첫 계정(main)은 data/ 그대로, 나머지는 data/accounts/account-2, account-3, …
- 목록과 마지막으로 고른 계정은 data/accounts.json에 둔다. 아이디는 적지 않는다.
"""

import json
import re
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from instagram_analyzer.db import SchemaVersionError, connect, folder_username
from instagram_analyzer.importer import ZipLocationError
from instagram_analyzer.token_store import TokenError, load_token, token_path

MAIN = "main"
NEW_ACCOUNT = "새 계정"
_NAME = re.compile(r"account-([1-9][0-9]*)")
# 탭마다 다른 스레드에서 설정 파일을 읽고 고치므로 한 번에 하나씩 한다.
_lock = threading.RLock()


@dataclass(frozen=True)
class Account:
    id: str
    zip_username: str | None  # 처음 가져온 ZIP의 아이디
    token_username: str | None
    has_token: bool

    @property
    def username(self) -> str | None:
        return self.zip_username or self.token_username

    @property
    def description(self) -> str:
        return "ZIP + Graph API" if self.has_token else "ZIP만"

    @property
    def mismatched(self) -> bool:
        """한 폴더에 서로 다른 계정의 ZIP과 토큰이 있는지."""
        zip_name, token_name = self.zip_username, self.token_username
        return bool(zip_name and token_name and zip_name.lower() != token_name.lower())

    @property
    def hue(self) -> int:
        """동그라미 색(0~359). 황금각만큼 돌려 계정이 늘어도 서로 다르게 한다."""
        return round(210 + 137.5 * (_number(self.id) - 1)) % 360


def _number(account_id: str) -> int:
    match = _NAME.fullmatch(account_id)
    return int(match[1]) if match else 1


def _settings_path(root: Path) -> Path:
    return root / "accounts.json"


def _read(root: Path) -> tuple[list[str], str]:
    """(계정 목록, 마지막 계정). 설정 파일이 없거나 깨졌으면 있는 폴더로 다시 만든다."""
    try:
        saved = json.loads(_settings_path(root).read_text(encoding="utf-8"))
        names, last = list(saved["accounts"]), saved["last"]
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        names = sorted((path.name for path in root.glob("accounts/*")), key=_number)
        last = MAIN
    ids = [MAIN] + [
        name
        for name in names
        if isinstance(name, str)
        and _NAME.fullmatch(name)
        and (root / "accounts" / name).is_dir()
    ]
    return ids, last if last in ids else MAIN


def _write(root: Path, ids: list[str], last: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = _settings_path(root)
    temp = path.with_suffix(".tmp")
    try:
        content = {"accounts": [name for name in ids if name != MAIN], "last": last}
        temp.write_text(json.dumps(content, indent=2), encoding="utf-8")
        temp.replace(path)  # 쓰다가 멈춰도 기존 파일이 깨지지 않게 바꿔 넣는다
    finally:
        temp.unlink(missing_ok=True)


def list_ids(root: Path) -> list[str]:
    with _lock:
        return _read(root)[0]


def last_id(root: Path) -> str:
    with _lock:
        return _read(root)[1]


def remember(root: Path, account_id: str) -> None:
    """새로 연 탭이 이 계정으로 시작하게 한다."""
    with _lock:
        _write(root, _read(root)[0], account_id)


def add_account(root: Path) -> str:
    """빈 폴더를 만들고 마지막으로 고른 계정으로 적는다. 있는 폴더는 다시 쓰지 않는다."""
    with _lock:
        ids, _ = _read(root)
        number = 2
        while (root / "accounts" / f"account-{number}").exists():
            number += 1
        account_id = f"account-{number}"
        account_folder(root, account_id).mkdir(parents=True)
        _write(root, [*ids, account_id], account_id)
    return account_id


def account_folder(root: Path, account_id: str) -> Path:
    return root if account_id == MAIN else root / "accounts" / account_id


def load_account(account_id: str, folder: Path) -> Account:
    """폴더에 저장된 아이디와 토큰 여부. 읽지 못하면 모르는 것으로 둔다.

    오류는 그 폴더를 쓰는 화면에서 안내한다. 한 계정의 DB가 깨져도 다른 계정은 열 수 있다.
    """
    zip_name = token_name = None
    path = folder / "app.db"
    try:
        if path.exists():  # connect()는 없는 DB를 새로 만들므로 먼저 확인한다
            with closing(connect(path)) as conn:
                zip_name = folder_username(conn)
    except (sqlite3.Error, SchemaVersionError, OSError):
        pass
    try:
        stored = load_token(folder)
        token_name = stored.username if stored else None
    except (TokenError, OSError):
        pass
    return Account(account_id, zip_name, token_name, token_path(folder).exists())


def folder_for_zip(root: Path, zip_path: Path) -> Path:
    """ZIP이 data/accounts/<계정>/ 안에 있으면 그 계정 폴더, 아니면 data/."""
    try:
        parts = zip_path.resolve().relative_to((root / "accounts").resolve()).parts
    except ValueError:
        return root
    if not parts or parts[0] not in list_ids(root):
        raise ZipLocationError(
            "앱에서 만든 계정 폴더가 아닙니다. 사이드바의 계정 추가로 만든 폴더에 넣으세요."
        )
    return account_folder(root, parts[0])
