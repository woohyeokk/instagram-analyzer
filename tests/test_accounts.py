"""계정 전환: 폴더 나누기, 다른 계정 ZIP 막기, 화면 전환. 데이터는 모두 임시 폴더의 가짜다."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import import_export
from instagram_analyzer import accounts, db, paste_box
from instagram_analyzer.accounts import MAIN, add_account, last_id, list_ids, load_account
from instagram_analyzer.compare import list_snapshots
from instagram_analyzer.db import connect, folder_username
from instagram_analyzer.import_flow import error_message, import_from_folder, import_upload
from instagram_analyzer.importer import OtherAccountError, ZipLocationError
from instagram_analyzer.settings import DATA_DIR_ENV, DATA_ROOT_ENV
from instagram_analyzer.token_store import connect_token, delete_token
from instagram_analyzer.zip_name import zip_username
from tests.conftest import NOW
from tests.fixtures.export_zip import FOLLOW, follower, write_zip
from tests.fixtures.graph_api import FAKE_TOKEN
from tests.fixtures.likes import sample_text
from tests.fixtures.two_accounts import FIRST, SECOND, make_accounts, rename_graph, zip_name

APP = Path(__file__).resolve().parents[1] / "app.py"
OTHER_ZIP = "다른 계정의 ZIP입니다"


def files(*names):
    return {FOLLOW + "followers_1.json": [follower(name) for name in names]}


def content(tmp_path, *names):
    return write_zip(tmp_path / "source.zip", files(*names)).read_bytes()


# ---- 파일 이름과 이 폴더의 계정 ----


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("instagram-example_user01-2026-12-14-aB3.zip", "example_user01"),
        ("instagram-Example.user01-2026-12-14-aB3 (1).ZIP", "example.user01"),
        ("instagram-2026-12-14-aB3.zip", None),
        ("instagram-example user-2026-12-14-a.zip", None),
        ("export.zip", None),
    ],
)
def test_username_from_zip_name(name, expected):
    assert zip_username(name) == expected


def test_other_account_zip_is_refused(conn, data_dir, tmp_path):
    def upload(username, *names):
        name = zip_name(username, "2026-12-14")
        return import_upload(conn, data_dir, name, content(tmp_path, *names), NOW)

    assert not upload(FIRST, "example_a").result.unknown_account
    assert folder_username(conn) == FIRST
    with pytest.raises(OtherAccountError, match=OTHER_ZIP) as caught:
        upload(SECOND, "example_b")
    assert "example" not in error_message(caught.value)
    assert upload(FIRST, "example_c").result.is_new
    assert len(list_snapshots(conn)) == 2
    assert len(list((data_dir / "raw").rglob("*.zip"))) == 2

    # 폴더에 직접 넣은 ZIP도 거부하지만 파일은 지우지 않는다
    path = write_zip(
        data_dir / "raw" / "2026-12-14" / zip_name(SECOND, "2026-12-14"), files("example_d")
    )
    with pytest.raises(OtherAccountError):
        import_from_folder(conn, data_dir, path, NOW)
    assert path.exists()
    assert len(list_snapshots(conn)) == 2


def test_name_without_username_is_allowed(conn, data_dir, tmp_path):
    first = import_upload(conn, data_dir, "a.zip", content(tmp_path, "example_a"), NOW)
    assert first.result.unknown_account
    assert folder_username(conn) is None
    name = zip_name(FIRST, "2026-12-14")
    import_upload(conn, data_dir, name, content(tmp_path, "example_b"), NOW)
    assert folder_username(conn) == FIRST
    last = import_upload(conn, data_dir, "c.zip", content(tmp_path, "example_c"), NOW)
    assert last.result.is_new and last.result.unknown_account


def test_failed_first_zip_does_not_claim_folder(conn, data_dir, tmp_path):
    conn.execute(
        "CREATE TRIGGER fail BEFORE INSERT ON imports BEGIN SELECT RAISE(ABORT, 'x'); END"
    )
    with pytest.raises(sqlite3.IntegrityError):
        name = zip_name(FIRST, "2026-12-14")
        import_upload(conn, data_dir, name, content(tmp_path, "example_a"), NOW)
    assert folder_username(conn) is None


@pytest.mark.parametrize("named", [True, False])
def test_version_5_db_is_filled_from_zip_names(data_dir, monkeypatch, named):
    path = data_dir / "app.db"
    names = ["export.zip"]
    if named:
        names += [zip_name(FIRST, "2026-12-01"), zip_name(SECOND, "2026-12-02")]
    with monkeypatch.context() as patch:
        patch.setattr(db, "SCHEMA_VERSION", 5)  # 9단계 프로그램이 만든 DB
        with closing(connect(path)) as old:
            for n, name in enumerate(names):
                old.execute(
                    "INSERT INTO imports VALUES (?, ?, ?, '2026-12-01', '2026-12-01')",
                    (n + 1, str(n), f"raw/2026-12-01/{name}"),
                )
            before = list(old.iterdump())
    with closing(connect(path)) as new:
        assert new.execute("PRAGMA user_version").fetchone()[0] == 6
        assert folder_username(new) == (FIRST if named else None)
        assert set(before) <= set(new.iterdump())


# ---- 계정 목록 ----


def test_account_list_and_last(tmp_path):
    root = tmp_path / "root"
    assert (list_ids(root), last_id(root)) == ([MAIN], MAIN)
    assert not root.exists()  # 보기만 해서는 만들지 않는다
    assert [add_account(root), add_account(root)] == ["account-2", "account-3"]
    assert last_id(root) == "account-3"
    accounts.remember(root, "account-2")
    assert (list_ids(root), last_id(root)) == ([MAIN, "account-2", "account-3"], "account-2")
    hues = {load_account(i, accounts.account_folder(root, i)).hue for i in list_ids(root)}
    assert len(hues) == 3

    # 설정 파일이 깨져도 폴더가 있으면 계정을 잃지 않는다
    settings = root / "accounts.json"
    settings.write_text("{broken", encoding="utf-8")
    assert (list_ids(root), last_id(root)) == ([MAIN, "account-2", "account-3"], MAIN)
    # data/ 밖을 가리키는 이름과 없는 폴더는 무시한다
    saved = {"accounts": ["../account-2", "account-9", "account-3"], "last": "account-9"}
    settings.write_text(json.dumps(saved), encoding="utf-8")
    assert (list_ids(root), last_id(root)) == ([MAIN, "account-3"], MAIN)
    assert add_account(root) == "account-4"  # 남아 있는 account-2 폴더는 다시 쓰지 않는다


def test_command_uses_account_folder(monkeypatch, capsys, tmp_path):
    root = tmp_path / "root"
    monkeypatch.setattr(import_export, "DATA_DIR", root)
    second = accounts.account_folder(root, add_account(root))

    def run(folder, name, *names):
        day = folder / "raw" / "2026-12-14"
        day.mkdir(parents=True, exist_ok=True)
        code = import_export.main([str(write_zip(day / name, files(*names)))])
        output = capsys.readouterr()
        assert "example" not in output.out + output.err
        return code, output.err

    assert run(root, zip_name(FIRST, "2026-12-14"), "example_a") == (0, "")
    assert run(second, zip_name(SECOND, "2026-12-14"), "example_b") == (0, "")
    for folder, owner in ((root, FIRST), (second, SECOND)):
        with closing(connect(folder / "app.db")) as conn:
            assert folder_username(conn) == owner
            assert len(list_snapshots(conn)) == 1
    code, error = run(root, zip_name(SECOND, "2026-12-15"), "example_c")
    assert code == 1 and OTHER_ZIP in error
    code, error = run(root, "export.zip", "example_d")
    assert code == 0 and error.startswith("경고: 파일 이름에서 계정 아이디를 읽지 못해")
    with pytest.raises(ZipLocationError, match="계정 폴더가 아닙니다"):
        accounts.folder_for_zip(root, root / "accounts" / "other" / "a.zip")


# ---- 화면 ----


@pytest.fixture
def root(monkeypatch, tmp_path, graph):
    folder = tmp_path / "root"
    monkeypatch.delenv(DATA_DIR_ENV, raising=False)
    monkeypatch.setenv(DATA_ROOT_ENV, str(folder))
    rename_graph(graph, FIRST)
    return folder


@pytest.fixture
def two(root, tmp_path):
    return make_accounts(root, tmp_path)


def rerun(target):
    at = target.run()
    assert not at.exception
    return at


def open_tab():
    return rerun(AppTest.from_file(str(APP), default_timeout=30))


def choose(at, account_id):
    return rerun(at.button(key=f"choose_{account_id}").click())


def followers(at):
    return at.metric[0].value


def menu(at):
    """사이드바의 화면 링크."""
    return [e.proto.label for e in at.sidebar.get("page_link")]


def title(at):
    return at.title[0].value


def test_switching_shows_other_account(two):
    at = open_tab()
    assert followers(at) == "20명"
    assert menu(at) == ["관계", "랭킹", "지표", "가져오기", "좋아요 붙여넣기", "설정"]
    choose(at, two)
    assert followers(at) == "3명"
    assert menu(at) == ["관계", "지표", "가져오기", "설정"]
    rerun(at.switch_page("screens/imports.py"))
    assert not [b for b in at.button if b.key == "api_sync"]
    assert list(at.dataframe[-1].value["팔로워"]) == ["3"]
    choose(at, MAIN)
    assert title(at) == "가져오기"  # 보던 화면에 그대로 있다
    assert [b for b in at.button if b.key == "api_sync"]
    assert list(at.dataframe[0].value["팔로워"]) == ["20", "19"]


def test_switching_clears_session_values(two):
    at = open_tab()
    first = at.selectbox(key="before_id").value
    rerun(at.button(key="card_new_followers").click())
    rerun(at.text_input(key="search").set_value("user2"))
    assert at.session_state["pair"][0] == first
    at.session_state["sync_outcome"] = "앞 계정의 결과"
    choose(at, two)
    for key in ("pair", "before_id", "after_id", "card", "search", "sync_outcome"):
        assert key not in at.session_state
    assert at.session_state["account_id"] == two
    assert not at.text_input


def test_likes_preview_is_cleared_and_page_left(two, graph, monkeypatch):
    monkeypatch.setattr(paste_box, "_component", lambda **_: type("Box", (), {"pasted": None}))
    at = rerun(open_tab().switch_page("screens/imports.py"))
    rerun(at.button(key="api_sync").click())
    rerun(at.switch_page("screens/likes.py"))
    at.text_area(key="likes_text_0").set_value(sample_text())
    rerun(at.button(key="likes_read_text").click())
    assert at.data_editor
    choose(at, two)
    assert title(at) == "관계"  # 토큰이 없는 계정에는 좋아요 화면이 없다
    assert "likes_extraction" not in at.session_state
    choose(at, MAIN)
    rerun(at.switch_page("screens/likes.py"))
    assert not at.data_editor
    # 번호가 달라진 새 입력칸이라 브라우저에 남은 글자가 되살아나지 않는다
    assert at.text_area[0].key != "likes_text_0" and at.text_area[0].value == ""


def test_tabs_are_separate_and_last_account_is_remembered(root, two):
    one, other = open_tab(), open_tab()
    choose(other, two)
    assert followers(rerun(one)) == "20명"
    assert followers(rerun(other)) == "3명"
    assert followers(open_tab()) == "3명"
    choose(other, MAIN)
    assert followers(open_tab()) == "20명"


def test_add_account_and_import(root, two, tmp_path):
    at = open_tab()
    rerun(at.button(key="add_account").click())
    assert title(at) == "가져오기"
    assert at.session_state["account_id"] == "account-3"
    assert "data/accounts/account-3/raw" in at.caption[0].value
    assert "아직 가져온 ZIP이 없습니다." in [m.value for m in at.markdown]
    assert not (root / "accounts" / "account-3" / "app.db").exists()

    def upload(name, *names):
        at.file_uploader[0].set_value((name, content(tmp_path, *names), "application/zip"))
        rerun(at)

    upload(zip_name("example_user03", "2026-12-14"), "example_a")
    assert "새 스냅샷을 가져왔습니다" in at.success[0].value
    upload(zip_name(FIRST, "2026-12-15"), "example_b")
    assert at.error[0].value.startswith(OTHER_ZIP)
    upload("export.zip", "example_c")
    assert "계정 아이디를 읽지 못해" in at.warning[0].value
    assert len(at.dataframe[-1].value) == 2
    assert load_account(MAIN, root).username == FIRST


def test_token_of_other_account_is_warned(root, two, graph):
    rename_graph(graph, "example_user09")
    connect_token(root, FAKE_TOKEN, NOW)
    at = open_tab()
    assert "기록이 섞이지 않게" in at.warning[0].value
    delete_token(root)
    rerun(at)
    assert not at.warning
    assert "좋아요 붙여넣기" not in menu(at)


def test_broken_db_of_one_account_does_not_block_others(root, two):
    (root / "accounts" / two / "app.db").write_bytes(b"not a database" * 99)
    at = open_tab()
    assert followers(at) == "20명"
    choose(at, two)
    assert "DB를 읽거나" in at.error[0].value


def test_names_in_menu(root, two):
    add_account(root)
    accounts.remember(root, MAIN)
    labels = {i: load_account(i, accounts.account_folder(root, i)) for i in list_ids(root)}
    assert [(a.username, a.description) for a in labels.values()] == [
        (FIRST, "ZIP + Graph API"),
        (SECOND, "ZIP만"),
        (None, "ZIP만"),
    ]
    at = open_tab()
    shown = [b.label for b in at.button if b.key and b.key.startswith("choose_")]
    assert len(shown) == 2 and "**새 계정**" in " ".join(shown)


def test_fixed_folder_has_no_menu(monkeypatch, two, tmp_path):
    monkeypatch.setenv(DATA_DIR_ENV, str(tmp_path / "data"))
    at = open_tab()
    assert not [b for b in at.button if b.key == "add_account"]
    assert "저장된 스냅샷이 없습니다" in at.info[0].value
