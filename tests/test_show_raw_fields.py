import pytest

from instagram_analyzer.api_sync import sync
from instagram_analyzer.settings import DATA_DIR_ENV
from instagram_analyzer.token_store import connect_token
from show_raw_fields import latest_folder, main
from tests.conftest import NOW
from tests.fixtures.graph_api import FAKE_TOKEN
from tests.fixtures.likes import sample_html, sample_text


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


def test_paste_structure_without_values(tmp_path, capsys):
    html = tmp_path / "likes-18000000000000002-120000.html"
    html.write_text(sample_html(), encoding="utf-8")
    assert main([str(html)]) == 0
    out = capsys.readouterr().out
    for line in (
        "<a> 수: 39",
        "프로필 링크(절대 주소): 30",
        "프로필 링크(상대 주소): 6",
        "제외한 주소: 3",
        "  explore: 1",
        "서로 다른 아이디 수: 18",
        "버튼 글자 줄 수: 18",
        "추출 결과 인원: 18",
        "표시 이름 있음: 17",
    ):
        assert line in out
    text = tmp_path / "likes-18000000000000002-120000.txt"
    text.write_text(sample_text(), encoding="utf-8")
    assert main([str(text)]) == 0
    out += capsys.readouterr().out
    assert "추출 결과 인원: 5" in out and "확인 필요: 2" in out
    for value in ("example", "가짜", "길동", "1800", "http"):
        assert value not in out


def test_paste_errors_hide_file_name(tmp_path, capsys):
    for name, message in (("likes-123.html", "읽을 수 없습니다"), ("likes-123.zip", ".txt 파일")):
        (tmp_path / name).write_bytes(b"\xff\xfe")
        assert main([str(tmp_path / name)]) == 1
        error = capsys.readouterr().err
        assert message in error and "123" not in error
    assert main([str(tmp_path / "likes-123.txt")]) == 1
    assert "지정한 폴더나 파일이 없습니다" in capsys.readouterr().err
