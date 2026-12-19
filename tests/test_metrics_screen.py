"""지표 화면과 설정 화면의 백업 부분(AppTest). 지금은 2026-12-20 21:05로 고정한다."""

import json
from datetime import datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from instagram_analyzer import kst
from instagram_analyzer.settings import DATA_DIR_ENV
from instagram_analyzer.token_store import connect_token, delete_token
from tests.conftest import NOW
from tests.fixtures.graph_api import FAKE_TOKEN
from tests.fixtures.metrics import SNAPSHOTS, make_metrics_data, media_id, zip_files
from tests.fixtures.two_accounts import make_accounts

APP = Path(__file__).resolve().parents[1] / "app.py"
FIXED = datetime(2026, 12, 20, 21, 5, tzinfo=kst.KST)
HEADINGS = ["① 팔로워·팔로잉 추이 (ZIP)", "② API 숫자", "③ ZIP과 API 비교", "④ 게시물 반응"]
NAME = "backup-20261220-210500.zip"


def rerun(target):
    at = target.run()
    assert not at.exception
    return at


def texts(at):
    return " ".join(
        e.value for e in [*at.markdown, *at.info, *at.success, *at.warning, *at.error, *at.caption]
    )


def headings(at):
    return [s.value for s in at.subheader]


def charts(at):
    return [json.loads(e.proto.spec) for e in at.get("vega_lite_chart")]


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(kst, "now", lambda: FIXED)


@pytest.fixture
def open_page(monkeypatch, data_dir):
    monkeypatch.setenv(DATA_DIR_ENV, str(data_dir))

    def open_(name):
        at = rerun(AppTest.from_file(str(APP), default_timeout=30))
        return rerun(at.switch_page(f"screens/{name}.py"))

    return open_


@pytest.fixture
def filled(graph, data_dir, tmp_path):
    make_metrics_data(data_dir, tmp_path, graph)


# ---- 지표 ----


def test_metrics_screen(filled, open_page):
    at = open_page("metrics")
    assert at.title[0].value == "지표"
    assert headings(at) == HEADINGS
    table = at.dataframe[0].value
    assert list(table["기준일"]) == list(SNAPSHOTS)
    assert list(table.iloc[-1]) == [
        *("2026-12-19", "216", "169", "145", "+7", "+5", "+4", "13", "6"),
    ]
    shown = texts(at)
    assert "**ZIP 기준일** 2026-12-19 · **API 받은 날** 2026-12-20" in shown
    assert "ZIP 216명 / API 217명" in shown and "ZIP 169명 / API 167명" in shown
    assert "날짜가 달라" in at.warning[0].value
    assert "게시물 10개를" in shown
    # ① 하나, ② 둘, ④ 막대 둘과 추이 둘
    assert len(charts(at)) == 7


def test_period_applies_to_first_two_only(filled, open_page):
    at = open_page("metrics")
    rerun(at.segmented_control(key="metrics_period").set_value("1M"))
    assert "**2026-11-21 ~ 2026-12-20**" in texts(at)
    assert list(at.dataframe[0].value["기준일"]) == ["2026-11-21", "2026-12-19"]
    assert "성공한 기록이 있는 날 3일" in texts(at)
    assert "ZIP 216명 / API 217명" in texts(at) and "게시물 10개를" in texts(at)


def test_period_without_records(filled, open_page, monkeypatch):
    monkeypatch.setattr(kst, "now", lambda: FIXED.replace(year=2028))
    at = open_page("metrics")
    rerun(at.segmented_control(key="metrics_period").set_value("3M"))
    assert [i.value for i in at.info] == [
        "이 기간에는 ZIP 스냅샷이 없습니다.",
        "이 기간에는 성공한 Graph API 기록이 없습니다.",
    ]


def test_choose_post(filled, open_page):
    at = open_page("metrics")
    box = at.selectbox(key="metrics_post")
    assert box.options[0] == "2026-12-18 #10" and len(box.options) == 10
    rerun(box.set_value(media_id(1)))
    assert at.selectbox(key="metrics_post").value == media_id(1)


def test_single_snapshot_without_token(open_page, load):
    load(zip_files(range(1, 4), range(1, 3)))
    at = open_page("metrics")
    assert headings(at) == HEADINGS[:1]
    assert at.info[0].value == "변화는 ZIP이 두 개 이상일 때부터 보입니다."
    assert len(at.dataframe[0].value) == 1 and len(charts(at)) == 1


def test_records_are_hidden_after_token_is_deleted(filled, open_page, data_dir):
    delete_token(data_dir)
    assert headings(open_page("metrics")) == HEADINGS[:1]


def test_token_without_records(graph, open_page, data_dir, load):
    connect_token(data_dir, FAKE_TOKEN, NOW)
    load(zip_files(range(1, 4), range(1, 3)))
    at = open_page("metrics")
    assert headings(at) == HEADINGS and len(at.info) == 4


def test_opening_does_not_create_db(open_page, data_dir):
    at = open_page("metrics")
    assert "가져온 ZIP이 없습니다" in at.info[0].value
    assert not data_dir.exists()


def test_stays_on_metrics_when_switching_to_account_without_token(graph, tmp_path):
    second = make_accounts(tmp_path / "root", tmp_path)
    at = rerun(AppTest.from_file(str(APP), default_timeout=30))
    rerun(at.switch_page("screens/metrics.py"))
    assert headings(at) == HEADINGS
    rerun(at.button(key=f"choose_{second}").click())
    assert at.title[0].value == "지표" and headings(at) == HEADINGS[:1]


# ---- 백업 ----


def test_backup_button(filled, open_page, data_dir):
    at = open_page("settings")
    assert "마지막 백업: 없음" in texts(at)
    assert not (data_dir / "backups").exists()  # 누르기 전에는 아무것도 만들지 않는다
    rerun(at.button(key="create_backup").click())
    assert "확인 완료" in at.success[0].value and f"data\\backups\\{NAME}" in at.success[0].value
    assert (data_dir / "backups" / NAME).exists()
    assert "마지막 백업: 오늘" in texts(at)
    row = at.dataframe[0].value.iloc[0]
    assert (row["이름"], row["만든 날짜"], row["확인"]) == (NAME, "2026-12-20", "완료")
    assert str(data_dir) not in texts(at)


def test_backup_covers_all_accounts_from_any_account(graph, tmp_path):
    second = make_accounts(tmp_path / "root", tmp_path)
    at = rerun(AppTest.from_file(str(APP), default_timeout=30))
    rerun(at.switch_page("screens/settings.py"))
    rerun(at.button(key=f"choose_{second}").click())  # 토큰 없는 계정에서도 만들 수 있다
    rerun(at.button(key="create_backup").click())
    assert (tmp_path / "root" / "backups" / NAME).exists()
    assert "파일 6개" in at.success[0].value


def test_change_backup_folder(filled, open_page, data_dir, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    at = open_page("settings")

    def save(text):
        next(x for x in at.text_input if x.label == "백업 폴더 바꾸기").set_value(text)
        rerun(at.button(key="save_backup_folder").click())

    save(str(data_dir / "raw"))
    assert "backups 폴더에만" in at.error[0].value
    save(str(outside))
    assert "직접 정한 폴더" in texts(at)
    assert str(tmp_path) not in texts(at)
    rerun(at.button(key="create_backup").click())
    assert (outside / NAME).exists()
    rerun(at.button(key="reset_backup_folder").click())
    assert "`data\\backups` (기본)" in texts(at)


def test_broken_backup_settings_are_warned(filled, open_page, data_dir):
    (data_dir / "backup.json").write_text("{", encoding="utf-8")
    at = open_page("settings")
    assert "backup.json" in at.warning[0].value
    rerun(at.button(key="reset_backup_folder").click())
    assert not at.warning


def test_backup_without_data(open_page, data_dir):
    at = open_page("settings")
    rerun(at.button(key="create_backup").click())
    assert "백업할 데이터가 없습니다" in at.error[0].value
    assert not data_dir.exists()
