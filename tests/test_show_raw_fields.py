import pytest

from instagram_analyzer.api_sync import sync
from instagram_analyzer.settings import DATA_DIR_ENV
from instagram_analyzer.token_store import connect_token
from show_raw_fields import latest_folder, main
from tests.conftest import NOW
from tests.fixtures.graph_api import FAKE_TOKEN


@pytest.fixture(autouse=True)
def fake_data(monkeypatch, data_dir):
    monkeypatch.setenv(DATA_DIR_ENV, str(data_dir))


def test_prints_names_and_counts_only(graph, conn, data_dir, capsys):
    sync(conn, data_dir, connect_token(data_dir, FAKE_TOKEN, NOW), NOW)
    assert main([]) == 0
    out = capsys.readouterr().out
    sections = {part.split("]")[0]: part.splitlines() for part in out.split("[")[1:]}
    assert sections["media"][0] == "media] 파일 3개, 항목 7개"
    assert "  caption: 6" in sections["media"]
    comments = sections["comments"]
    assert comments[0] == "comments] 파일 4개, 항목 57개"
    assert {"  from.id: 56", "  username: 57", "  replies: 1"} <= set(comments)
    assert sections["comments 안의 replies"][0].endswith("항목 2개")
    assert sections["replies"][0] == "replies] 파일 2개, 항목 3개"
    assert "  username: 3" in sections["tags"]
    for value in ("example_", "가짜", "1790", "1800", "9000", "http", "2026-01", "FAKE"):
        assert value not in out


def test_folder_choice_and_errors(data_dir, capsys):
    assert main([]) == 1
    assert "원본이 없습니다" in capsys.readouterr().err
    api = data_dir / "raw" / "api"
    for name in ("2026-12-19/235959", "2026-12-20/120000", "2026-12-20/120000-2"):
        (api / name).mkdir(parents=True)
    newest = api / "2026-12-20" / "120000-10"
    newest.mkdir()
    assert latest_folder(api) == newest
    assert main([str(api)]) == 1
    (newest / "account.json").write_text('{"id": "1", "biography": null}', encoding="utf-8")
    assert main([str(newest)]) == 0
    out = capsys.readouterr().out
    assert "  id: 1" in out and "biography" not in out
    assert "[tags] 파일 없음" in out
    (newest / "comments").mkdir()
    (newest / "comments" / "12345-001.json").write_text('{"data": "비밀', encoding="utf-8")
    assert main([]) == 1
    error = capsys.readouterr().err
    assert "comments 파일을 읽을 수 없습니다" in error
    assert "12345" not in error and "비밀" not in error
