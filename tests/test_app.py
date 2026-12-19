"""Streamlit AppTest로 화면 흐름을 확인한다. 데이터 폴더는 항상 임시 폴더다."""

import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from instagram_analyzer.relation_view import SINGLE_SNAPSHOT
from instagram_analyzer.settings import DATA_DIR_ENV
from tests.fixtures.export_zip import FOLLOW, follower, write_zip
from tests.fixtures.two_snapshots import (
    AFTER_DAY,
    AFTER_NAME,
    BEFORE_DAY,
    BEFORE_NAME,
    after_files,
    before_files,
    user,
)

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture
def app(monkeypatch, data_dir):
    monkeypatch.setenv(DATA_DIR_ENV, str(data_dir))
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    return at


def card(at, key):
    return at.button(key=f"card_{key}").label


def rerun(target):
    """앱이나 위젯을 다시 실행하고 예외가 없는지 확인한다."""
    at = target.run()
    assert not at.exception
    return at


def open_imports(at):
    return rerun(at.switch_page("screens/imports.py"))


def upload(at, tmp_path, name, files):
    content = write_zip(tmp_path / "source.zip", files).read_bytes()
    at.file_uploader[0].set_value((name, content, "application/zip"))
    return rerun(at)


def texts(at):
    return " ".join(e.value for e in [*at.markdown, *at.info, *at.success, *at.error])


def test_no_snapshot_guides_to_import(app, data_dir):
    assert "저장된 스냅샷이 없습니다" in app.info[0].value
    assert not data_dir.exists()  # 보기만 해서는 DB를 만들지 않는다
    open_imports(app)
    assert not data_dir.exists()


def test_single_snapshot(app, load):
    load(before_files(), day=BEFORE_DAY)
    rerun(app)
    assert "6명" in card(app, "not_following_me")
    assert SINGLE_SNAPSHOT in card(app, "new_followers")
    assert app.button(key="card_renames").disabled


def test_list_search_and_sort(app, load):
    load(before_files(), day=BEFORE_DAY)
    load(after_files(), day=AFTER_DAY)
    rerun(app)
    rerun(app.button(key="card_new_followers").click())
    assert len(app.dataframe[0].value) == 8
    rerun(app.text_input(key="search").set_value("user2"))
    assert list(app.dataframe[0].value["아이디"]) == [user(n) for n in (20, 21, 22, 23)]


def test_confirm_updates_cards(app, load, conn):
    load(before_files(), day=BEFORE_DAY)
    load(after_files(), day=AFTER_DAY)
    rerun(app)
    assert "후보 2쌍" in card(app, "renames")
    rerun(app.button(key="card_renames").click())
    rerun(app.button(key="compared_confirmed_1").click())
    assert "7명" in card(app, "new_followers")
    assert "6명" in card(app, "lost_followers")
    assert "확정 1쌍 · 후보 1쌍" in card(app, "renames")
    assert app.button(key="compared_confirmed_1").disabled
    rerun(app.button(key="all_rejected_1").click())  # 전체 목록에서도 바꿀 수 있다
    assert "8명" in card(app, "new_followers")


def test_candidates_are_saved_once_per_pair(app, load, monkeypatch):
    from instagram_analyzer import renames

    calls = []
    original = renames.save_candidates
    monkeypatch.setattr(
        renames, "save_candidates", lambda *args: calls.append(args[1:3]) or original(*args)
    )
    ids = [
        load(files, day=day).import_id
        for files, day in (
            (before_files(), BEFORE_DAY),
            (after_files(), AFTER_DAY),
            ({FOLLOW + "followers_1.json": [follower(user(1))]}, "2026-03-01"),
        )
    ]
    rerun(rerun(app))
    assert calls == [(ids[1], ids[2])]
    rerun(app.selectbox(key="after_id").set_value(ids[1]))
    assert app.selectbox(key="before_id").value == ids[0]  # 이전은 이후보다 앞으로 맞춘다
    rerun(app.selectbox(key="after_id").set_value(ids[2]))
    assert calls == [(ids[1], ids[2]), (ids[0], ids[1]), (ids[0], ids[2])]
    rerun(app)
    assert len(calls) == 3


def test_upload_flow(app, tmp_path, data_dir):
    open_imports(app)
    upload(app, tmp_path, BEFORE_NAME, before_files())
    assert "첫 스냅샷이라 비교할 대상이 없음" in texts(app)
    upload(app, tmp_path, AFTER_NAME, after_files())
    assert "후보 2쌍" in texts(app)
    assert list(app.dataframe[-1].value["기준일"]) == [AFTER_DAY, BEFORE_DAY]

    upload(app, tmp_path, "again.zip", after_files())
    assert "이미 가져온 ZIP입니다" in texts(app)
    assert len(list((data_dir / "raw").rglob("*.zip"))) == 2


def test_upload_between_opens_that_pair(app, tmp_path, load):
    """관계 화면에서 다른 쌍을 보던 중이어도 방금 가져온 비교로 열린다."""
    first = load(before_files(), day=BEFORE_DAY).import_id
    last = load({FOLLOW + "followers_1.json": []}, day="2026-03-01").import_id
    rerun(app)
    assert app.selectbox(key="after_id").value == last
    open_imports(app)
    upload(app, tmp_path, AFTER_NAME, after_files())
    rerun(next(b for b in app.button if b.label == "관계 화면에서 보기").click())
    assert app.selectbox(key="before_id").value == first
    assert app.selectbox(key="after_id").value not in (first, last)


def test_bad_upload_shows_korean_error(app, data_dir):
    open_imports(app)
    app.file_uploader[0].set_value((BEFORE_NAME, b"broken", "application/zip"))
    rerun(app)
    assert app.error[0].value == "ZIP 파일을 열 수 없습니다."
    assert not list((data_dir / "raw").iterdir())


def test_import_from_folder_button(app, make_zip):
    make_zip(before_files(), BEFORE_DAY)
    open_imports(app)
    rerun(next(b for b in app.button if b.label == "가져오기").click())
    assert "새 스냅샷을 가져왔습니다" in app.success[0].value
    assert "새 ZIP이 없습니다." in texts(app)


def test_db_error_is_shown_without_details(app, data_dir):
    data_dir.mkdir(exist_ok=True)
    (data_dir / "app.db").write_bytes(b"example_me is not a database" * 50)
    rerun(app)
    assert "DB를 읽거나" in app.error[0].value
    with pytest.raises(sqlite3.Error):
        sqlite3.connect(data_dir / "app.db").execute("SELECT * FROM imports")
