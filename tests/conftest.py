"""여러 테스트가 함께 쓰는 임시 DB와 가짜 ZIP 픽스처."""

from contextlib import closing
from datetime import UTC, datetime

import pytest

from instagram_analyzer import graph_api
from instagram_analyzer.db import connect
from instagram_analyzer.importer import import_zip
from instagram_analyzer.settings import DATA_ROOT_ENV
from tests.fixtures.export_zip import write_zip
from tests.fixtures.graph_api import FakeGraph

NOW = datetime(2026, 12, 20, 3, 0, tzinfo=UTC)


def drop_v3(conn):
    """예전 버전 DB를 흉내 내려고 버전 3부터 더한 테이블을 지운다."""
    newer = ("folder_account", "post_likers", "like_pastes", "tagged_media", "commenter_usernames", "comments")
    for table in (*newer, "post_metrics", "posts", "account_metrics", "api_syncs"):
        conn.execute(f"DROP TABLE {table}")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """어떤 테스트도 실제 Graph API에 접속하지 못하게 한다."""

    def blocked(*args, **kwargs):
        raise AssertionError("테스트에서 네트워크를 쓰려고 했습니다")

    monkeypatch.setattr(graph_api._OPENER, "open", blocked)


@pytest.fixture(autouse=True)
def no_real_data(monkeypatch, tmp_path):
    """어떤 테스트도 저장소의 data/를 앱으로 열지 못하게 한다."""
    monkeypatch.setenv(DATA_ROOT_ENV, str(tmp_path / "root"))


@pytest.fixture
def graph(monkeypatch):
    fake = FakeGraph()
    monkeypatch.setattr(graph_api, "_send", fake.send)
    return fake


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def conn(data_dir):
    with closing(connect(data_dir / "app.db")) as conn:
        yield conn


@pytest.fixture
def make_zip(data_dir):
    def make(files, day="2026-12-14", suffix="abc"):
        folder = data_dir / "raw" / day
        folder.mkdir(parents=True, exist_ok=True)
        return write_zip(folder / f"instagram-example_me-{day}-{suffix}.zip", files)

    return make


@pytest.fixture
def load(conn, data_dir, make_zip):
    return lambda *args, **kwargs: import_zip(
        conn, make_zip(*args, **kwargs), data_dir, NOW
    )
