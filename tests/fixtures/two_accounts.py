"""가짜 계정 두 개가 든 데이터 폴더. 테스트와 캡처가 함께 쓴다. 값은 모두 가짜다.

  main       example_user01: ZIP 2개 + Graph API 토큰
  account-2  example_user02: ZIP 1개
"""

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from instagram_analyzer.accounts import MAIN, account_folder, add_account, remember
from instagram_analyzer.db import connect
from instagram_analyzer.import_flow import import_upload
from instagram_analyzer.token_store import connect_token
from tests.fixtures.export_zip import FOLLOW, follower, following, write_zip
from tests.fixtures.graph_api import FAKE_TOKEN, FakeGraph
from tests.fixtures.two_snapshots import AFTER_DAY, BEFORE_DAY, after_files, before_files

FIRST, SECOND = "example_user01", "example_user02"
NOW = datetime(2026, 12, 20, 3, 0, tzinfo=UTC)


def zip_name(username: str, day: str) -> str:
    return f"instagram-{username}-{day}-fake01.zip"


def second_files() -> dict:
    """팔로워 3명, 팔로잉 1명."""
    return {
        FOLLOW + "followers_1.json": [follower(f"example_friend{n}") for n in (1, 2, 3)],
        FOLLOW + "following.json": {"relationships_following": [following("example_friend1")]},
    }


def rename_graph(graph: FakeGraph, username: str) -> None:
    graph.accounts[0]["username"] = graph.profile["username"] = username


def make_accounts(root: Path, temp: Path) -> str:
    """두 계정을 만들고 두 번째 계정의 이름을 돌려준다. graph_api._send는 가짜여야 한다."""
    second = add_account(root)
    for account_id, username, day, files in (
        (MAIN, FIRST, BEFORE_DAY, before_files()),
        (MAIN, FIRST, AFTER_DAY, after_files()),
        (second, SECOND, AFTER_DAY, second_files()),
    ):
        folder = account_folder(root, account_id)
        content = write_zip(temp / "source.zip", files).read_bytes()
        with closing(connect(folder / "app.db")) as conn:
            import_upload(conn, folder, zip_name(username, day), content, NOW)
    connect_token(root, FAKE_TOKEN, NOW)
    remember(root, MAIN)
    return second
