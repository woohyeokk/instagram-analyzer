"""여러 테스트가 함께 쓰는 임시 DB와 가짜 ZIP 픽스처."""

from contextlib import closing
from datetime import UTC, datetime

import pytest

from instagram_analyzer.db import connect
from instagram_analyzer.importer import import_zip
from tests.fixtures.export_zip import write_zip

NOW = datetime(2026, 12, 20, 3, 0, tzinfo=UTC)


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
