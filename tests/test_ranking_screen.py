"""랭킹 화면과 설정 화면의 랭킹 부분(AppTest). 오늘은 2026-12-19로 고정한다."""

from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from instagram_analyzer import kst
from instagram_analyzer.accounts import MAIN
from instagram_analyzer.db import connect
from instagram_analyzer.ranking import DEFAULT_WEIGHTS
from instagram_analyzer.ranking_settings import load_settings, settings_path
from instagram_analyzer.settings import DATA_DIR_ENV
from instagram_analyzer.token_store import connect_token
from tests.conftest import NOW
from tests.fixtures.graph_api import FAKE_TOKEN
from tests.fixtures.likes import user
from tests.fixtures.ranking import TODAY, make_ranking_data
from tests.fixtures.two_accounts import make_accounts

APP = Path(__file__).resolve().parents[1] / "app.py"


def rerun(target):
    at = target.run()
    assert not at.exception
    return at


def texts(at):
    return " ".join(
        e.value for e in [*at.markdown, *at.info, *at.success, *at.warning, *at.error, *at.caption]
    )


def menu(at):
    return [e.proto.label for e in at.sidebar.get("page_link")]


def names(at):
    return [url.split("/")[-2] for url in at.dataframe[0].value["아이디"]]


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(kst, "today", lambda: TODAY)


@pytest.fixture
def open_page(monkeypatch, data_dir):
    monkeypatch.setenv(DATA_DIR_ENV, str(data_dir))

    def open_(name):
        at = rerun(AppTest.from_file(str(APP), default_timeout=30))
        return rerun(at.switch_page(f"screens/{name}.py"))

    return open_


@pytest.fixture
def filled(graph, data_dir, tmp_path):
    make_ranking_data(data_dir, tmp_path, graph)


def test_ranking_screen(filled, open_page):
    at = open_page("ranking")
    assert at.title[0].value == "랭킹"
    assert menu(at) == ["관계", "랭킹", "지표", "가져오기", "좋아요 붙여넣기", "설정"]
    shown = texts(at)
    assert "**이번 구간** 2026-11-20 ~ 2026-12-19 · **비교 구간** 2026-10-20 ~ 2026-11-19" in shown
    assert "붙여넣은 게시물 6개 / 전체 게시물 9개만 반영" in shown
    assert "14명 표시 / 전체 14명 · 제외 0명 · 팔로우 관계 없음 3명" in shown
    table = at.dataframe[0].value
    assert list(table["순위"][:5]) == [1, 2, 3, 4, 4]
    assert list(table["변화"][:3]) == [4, 7, 0]
    assert names(at)[:3] == [user(1), user(5), user(2)]

    rerun(at.text_input(key="ranking_search").set_value("user2"))
    assert "4명 표시 / 전체 14명" in texts(at)


def test_period_choices(filled, open_page):
    at = open_page("ranking")
    rerun(at.segmented_control(key="ranking_period").set_value("3M"))
    assert "**이번 구간** 2026-09-20 ~ 2026-12-19" in texts(at)
    assert names(at)[0] == user(1) and len(names(at)) == 16

    rerun(at.segmented_control(key="ranking_period").set_value("전체"))
    assert "순위 변화는 비교하지 않습니다" in texts(at)
    assert "변화" not in at.dataframe[0].value

    rerun(at.segmented_control(key="ranking_period").set_value("직접 지정"))
    assert "**이번 구간** 2026-11-20 ~ 2026-12-19" in texts(at)
    days = at.date_input(key="ranking_days")
    rerun(days.set_value((date(2026, 12, 18), date(2026, 12, 19))))
    assert "**비교 구간** 2026-12-16 ~ 2026-12-17" in texts(at)
    assert names(at) == [user(5)]
    rerun(at.date_input(key="ranking_days").set_value((date(2026, 12, 18),)))
    assert "마지막 날을 고르세요" in at.info[0].value
    assert not at.dataframe
    rerun(at.date_input(key="ranking_days").set_value((date(2026, 1, 1), date(2026, 1, 2))))
    assert "점수가 있는 사람이 없습니다" in at.info[0].value
    assert "제외 0명 · 팔로우 관계 없음 0명" in texts(at)


def test_guide_without_data(open_page, graph, data_dir):
    connect_token(data_dir, FAKE_TOKEN, NOW)
    at = open_page("ranking")
    for step in ("ZIP 가져오기", "Graph API 새로 받기", "좋아요 붙여넣기"):
        assert step in texts(at)
    assert not (data_dir / "app.db").exists()
    connect(data_dir / "app.db").close()  # DB는 있지만 교류가 없을 때
    rerun(at)
    assert "아직 교류 기록이 없습니다" in at.info[0].value


@pytest.mark.parametrize(
    "missing",
    [
        "DELETE FROM sections WHERE section = 'following' "
        "AND import_id = (SELECT max(id) FROM imports)",
        "DELETE FROM imports",
    ],
)
def test_guide_without_relations(filled, open_page, data_dir, missing):
    """관계를 알 수 없으면 0명이라고 하지 않고 ZIP을 먼저 가져오라고 한다."""
    with closing(connect(data_dir / "app.db")) as conn, conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(missing)
    at = open_page("ranking")
    assert at.info[0].value == (
        "팔로우 관계를 확인할 수 있는 ZIP(팔로워·팔로잉 포함)을 먼저 가져오세요."
    )
    assert not at.dataframe
    assert "명 표시" not in texts(at) and "관계 없음" not in texts(at)


def test_ranking_is_hidden_without_token(graph, tmp_path):
    second = make_accounts(tmp_path / "root", tmp_path)
    at = rerun(AppTest.from_file(str(APP), default_timeout=30))
    rerun(at.switch_page("screens/ranking.py"))
    assert at.title[0].value == "랭킹"
    rerun(at.button(key=f"choose_{second}").click())
    assert at.title[0].value == "관계"
    assert menu(at) == ["관계", "지표", "가져오기", "설정"]
    rerun(at.switch_page("screens/settings.py"))
    assert "랭킹" not in [s.value for s in at.subheader]
    rerun(at.button(key=f"choose_{MAIN}").click())
    assert "랭킹" in [s.value for s in at.subheader]


def weights_shown(at):
    return [field.value for field in at.number_input]


def test_weights_in_settings(filled, open_page, data_dir):
    at = open_page("settings")
    assert weights_shown(at) == [1, 2, 3, 1, 2]
    for field, value in zip(at.number_input, (0, 0, 10, 0, 0), strict=True):
        field.set_value(value)
    rerun(at.button(key="save_weights").click())
    assert "가중치를 저장했습니다." in texts(at)
    assert load_settings(data_dir).weights["tags_received"] == 10
    ranking = open_page("ranking")
    assert list(ranking.dataframe[0].value["종합 점수"]) == [10, 10, 10]

    rerun(at.button(key="reset_weights").click())
    assert "기본값으로 되돌렸습니다" in texts(at)
    assert weights_shown(at) == [1, 2, 3, 1, 2]
    assert load_settings(data_dir).weights == DEFAULT_WEIGHTS


def test_excluded_in_settings(filled, open_page, data_dir):
    at = open_page("settings")

    def add(text):
        field = next(x for x in at.text_input if x.label == "제외할 아이디")
        field.set_value(text)
        rerun(at.button(key="add_excluded").click())

    add("@Example_User05")
    assert "제외 목록에 넣었습니다." in texts(at)
    add(user(5))
    assert "이미 제외 목록에 있습니다." in texts(at)
    add("잘못된 아이디")
    assert "30자 이하여야 합니다" in at.error[0].value
    assert load_settings(data_dir).excluded == [user(5)]
    ranking = open_page("ranking")
    assert "제외 1명" in texts(ranking)
    assert user(5) not in names(ranking)

    rerun(at.button(key=f"include_{user(5)}").click())
    assert load_settings(data_dir).excluded == []
    assert user(5) in names(rerun(ranking))


def test_broken_settings_are_warned(filled, open_page, data_dir):
    settings_path(data_dir).write_text("{", encoding="utf-8")
    at = open_page("ranking")
    assert "제외 목록은 적용하지 않았습니다" in at.warning[0].value
    assert at.dataframe
    at = open_page("settings")
    assert "ranking.json" in at.warning[0].value
    rerun(at.button(key="save_weights").click())
    assert not at.warning
    assert load_settings(data_dir).weights == DEFAULT_WEIGHTS


def test_fixture_uses_fake_names_only(filled, data_dir):
    with closing(connect(data_dir / "app.db")) as conn:
        rows = conn.execute(
            "SELECT username FROM accounts UNION SELECT username FROM post_likers "
            "UNION SELECT username FROM comments UNION SELECT owner_username FROM tagged_media"
        ).fetchall()
    assert all(name.startswith("example_") for (name,) in rows)
