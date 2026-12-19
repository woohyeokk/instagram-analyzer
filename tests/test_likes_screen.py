"""좋아요 붙여넣기 화면 흐름(AppTest). 붙여넣기 칸의 브라우저 동작은 캡처에서 확인한다."""

from contextlib import closing
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from instagram_analyzer import paste_box
from instagram_analyzer.api_sync import sync
from instagram_analyzer.db import connect
from instagram_analyzer.likes_paste import TOO_LARGE
from instagram_analyzer.settings import DATA_DIR_ENV
from instagram_analyzer.token_store import connect_token
from tests.conftest import NOW
from tests.fixtures.graph_api import FAKE_TOKEN, USERNAME
from tests.fixtures.likes import sample_html, sample_text, user

APP = Path(__file__).resolve().parents[1] / "app.py"
URL = "https://www.instagram.com/p/example02/"


class FakeBox:
    """브라우저 대신 붙여넣기 칸의 값을 한 번 돌려준다."""

    def __init__(self):
        self.value = None

    def __call__(self, **kwargs):
        self.pasted, self.value = self.value, None
        return self


@pytest.fixture
def box(monkeypatch):
    fake = FakeBox()
    monkeypatch.setattr(paste_box, "_component", fake)
    return fake


@pytest.fixture
def with_posts(graph, data_dir):
    with closing(connect(data_dir / "app.db")) as conn:
        sync(conn, data_dir, connect_token(data_dir, FAKE_TOKEN, NOW), NOW)


def rerun(target):
    at = target.run()
    assert not at.exception
    return at


@pytest.fixture
def app(monkeypatch, data_dir):
    monkeypatch.setenv(DATA_DIR_ENV, str(data_dir))
    at = rerun(AppTest.from_file(str(APP), default_timeout=30))
    return lambda: rerun(at.switch_page("screens/likes.py"))


def texts(at):
    return " ".join(
        e.value for e in [*at.markdown, *at.info, *at.success, *at.warning, *at.error, *at.caption]
    )


def saved(data_dir):
    with closing(connect(data_dir / "app.db")) as conn:
        count = conn.execute("SELECT count(*) FROM like_pastes").fetchone()[0]
    return count, len(list(data_dir.glob("raw/*/likes-*")))


def test_without_posts_guides_to_sync(app, graph, data_dir):
    connect_token(data_dir, FAKE_TOKEN, NOW)
    at = app()
    assert "가져오기 화면에서 Graph API 새로 받기를 먼저 하세요" in at.info[0].value
    assert not at.selectbox
    assert not (data_dir / "app.db").exists()


def test_real_component_is_drawn(with_posts, app):
    assert "아직 저장한 붙여넣기가 없습니다" in texts(app())


def test_paste_preview_and_save(with_posts, app, box, data_dir):
    at = app()
    box.value = {"html": sample_html(), "text": ""}
    rerun(at)
    assert "붙여넣은 18명 / 게시물을 고르면" in texts(at)
    assert at.button(key="likes_save").disabled
    rerun(at.text_input(key="likes_url_0").set_value(URL))
    assert at.selectbox[0].value == "18000000000000002"
    assert "붙여넣은 18명 / API 좋아요 수 20 (2026-12-20 12:00) → 수집 완료율 90.0%" in texts(at)
    table = at.data_editor[0].value
    assert list(table["아이디"][:3]) == [user(1), user(2), USERNAME]
    assert list(table["내 계정"][:3]) == ["", "", "내 계정"]

    # 체크를 풀면 완료율이 바뀌고 저장에서 빠진다
    at.session_state["likes_table_1"] = {
        "edited_rows": {2: {"포함": False}}, "added_rows": [], "deleted_rows": []
    }  # fmt: skip
    rerun(at)
    assert "붙여넣은 17명" in texts(at) and "85.0%" in texts(at)
    assert saved(data_dir) == (0, 0)  # 미리보기만으로는 아무것도 남지 않는다

    rerun(at.button(key="likes_save").click())
    assert at.success[0].value == "좋아요 17명을 저장했습니다."
    assert saved(data_dir) == (1, 1)
    assert not at.data_editor
    assert at.selectbox[0].value is None
    history = at.dataframe[0].value
    assert list(history.iloc[0][["인원", "API 좋아요 수", "완료율"]]) == ["17", "20", "85.0%"]

    box.value = {"html": sample_html(), "text": ""}
    rerun(at.text_input(key="likes_url_1").set_value(URL))
    rerun(at.button(key="likes_save").click())
    assert "이미 저장한 붙여넣기입니다" in at.info[0].value
    assert saved(data_dir) == (1, 1)


def test_text_area_and_errors(with_posts, app, box, data_dir):
    at = app()
    at.text_area(key="likes_text_0").set_value(sample_text())
    rerun(at.button(key="likes_read_text").click())
    assert "붙여넣은 5명" in texts(at)
    assert "확인 필요 2명" in at.warning[0].value

    box.value = {"too_large": True}
    rerun(at)
    assert at.error[0].value == TOO_LARGE
    assert not at.data_editor  # 전 결과가 남아 있으면 이번 것으로 착각할 수 있다
    rerun(at.text_input(key="likes_url_0").set_value("https://www.instagram.com/p/nothere/"))
    assert "이 주소와 같은 것이 없습니다" in at.warning[0].value
    assert saved(data_dir) == (0, 0)
