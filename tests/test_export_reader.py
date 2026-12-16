import os
import subprocess
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from instagram_analyzer.export_reader import (
    ExportReadError,
    read_export,
    restore_text,
)
from tests.fixtures.export_zip import (
    ACTIVITY,
    FOLLOW,
    TIME,
    comment,
    follower,
    following,
    labeled,
    liked_post,
    sample_files,
    write_zip,
)

ROOT = Path(__file__).resolve().parent.parent
WHEN = datetime.fromtimestamp(TIME, UTC)
LABELED_FILES = {
    "recently_unfollowed": "recently_unfollowed_profiles.json",
    "pending_follow_requests": "pending_follow_requests.json",
    "recent_follow_requests": "recent_follow_requests.json",
    "removed_suggestions": "removed_suggestions.json",
    "blocked": "blocked_profiles.json",
}


@pytest.fixture
def read(tmp_path):
    return lambda files: read_export(write_zip(tmp_path / "export.zip", files))


def names(items):
    return [item.username for item in items]


def test_reads_every_category(read):
    data = read(sample_files())
    expected = {
        "followers": [
            ("example_user01", "https://www.instagram.com/example_user01"),
            ("example_user02", "https://www.instagram.com/example_user02"),
        ],
        "following": [
            (f"example_user{n}", f"https://www.instagram.com/_u/example_user{n}")
            for n in ("02", "03", "04")
        ],
        "recently_unfollowed": [("example_user05", None)],
        "pending_follow_requests": [("example_user06", None)],
        "recent_follow_requests": [("example_user07", None)],
        "removed_suggestions": [("example_user08", None)],
        "blocked": [("example_user09", None)],
        "liked_posts": [("example_user10", "https://www.instagram.com/p/EXAMPLE/")],
        "liked_comments": [("example_user11", "https://www.instagram.com/p/EXAMPLE/")],
        "comments": [("example_user12", None)],
    }
    assert data.found == set(expected)
    for name, rows in expected.items():
        items = getattr(data, name)
        assert [(item.username, item.url) for item in items] == rows, name
        assert all(item.time == WHEN for item in items), name
    assert data.mutual_usernames == {"example_user02"}


def test_restores_garbled_text(read):
    assert restore_text("ì\u009d´ë¦\u0084") == "이름"
    data = read(sample_files())
    assert data.comments[0].text == "멋진 사진이에요 😀"
    assert data.blocked[0].raw["label_values"][1] == {
        "label": "이름",
        "value": "예시 이름",
    }


@pytest.mark.parametrize("text", ["이미 정상", "café", "plain", ""])
def test_keeps_text_that_cannot_be_restored(text):
    assert restore_text(text) == text


def test_accepts_list_and_single_object(read):
    """기본 구성과 반대 모양(단일 ↔ 목록)도 읽는다."""
    data = read(
        {
            FOLLOW + "followers_1.json": follower("example_user01"),
            FOLLOW + "following.json": {
                "relationships_following": following("example_user01")
            },
            FOLLOW + "blocked_profiles.json": labeled("example_user02"),
            ACTIVITY + "likes/liked_posts.json": [
                liked_post("example_user03", "A"),
                liked_post("example_user04", "B"),
            ],
            ACTIVITY + "comments/post_comments_1.json": [
                comment("example_user05", "하나"),
                comment("example_user06", "둘"),
            ],
        }
    )
    assert names(data.followers) == names(data.following) == ["example_user01"]
    assert names(data.blocked) == ["example_user02"]
    assert names(data.liked_posts) == ["example_user03", "example_user04"]
    assert [item.text for item in data.comments] == ["하나", "둘"]


def test_missing_files_are_skipped(read):
    data = read({FOLLOW + "followers_1.json": []})
    assert data.found == {"followers"}  # 파일은 있고 항목이 0개
    assert data.followers == data.following == data.comments == []


def test_reads_numbered_files_in_order(read):
    data = read(
        {
            FOLLOW + f"followers_{n}.json": [follower(f"example_user{n:02}")]
            for n in (10, 2, 1)
        }
    )
    assert names(data.followers) == [
        "example_user01",
        "example_user02",
        "example_user10",
    ]


def test_username_falls_back_to_url(read):
    item = following("example_user01")
    item["title"] = ""
    item["string_list_data"][0]["href"] += "/?hl=ko"
    data = read({FOLLOW + "following.json": {"relationships_following": [item]}})
    assert names(data.following) == ["example_user01"]


@pytest.mark.parametrize("name", LABELED_FILES)
def test_labeled_url_is_kept_when_present(read, name):
    url = "https://www.instagram.com/example_user01"
    data = read({FOLLOW + LABELED_FILES[name]: [labeled("example_user01", url)]})
    assert getattr(data, name)[0].url == url


def test_empty_values_become_none(read):
    data = read(
        {
            FOLLOW + "blocked_profiles.json": [labeled("", time=0)],
            FOLLOW + "followers_1.json": [{"title": "", "string_list_data": []}],
            FOLLOW + "following.json": {
                "relationships_following": [{"title": "", "string_list_data": []}]
            },
        }
    )
    item = data.blocked[0]
    assert (item.username, item.time, item.url) == (None, None, None)
    assert data.mutual_usernames == set()  # 아이디 없는 항목끼리 맞팔로 세지 않는다


def test_unreadable_input_raises(tmp_path, read):
    with pytest.raises(ExportReadError, match="찾을 수 없습니다"):
        read_export(tmp_path / "none.zip")
    not_zip = tmp_path / "bad.zip"
    not_zip.write_text("not a zip")
    with pytest.raises(ExportReadError, match="열 수 없습니다"):
        read_export(not_zip)
    with pytest.raises(ExportReadError, match="JSON 형식"):
        read({"start_here.html": ""})
    with pytest.raises(ExportReadError, match="relationships_following"):
        read({FOLLOW + "following.json": {"other": []}})
    broken = tmp_path / "broken.zip"
    with zipfile.ZipFile(broken, "w") as archive:
        archive.writestr(FOLLOW + "followers_1.json", "[{")
    with pytest.raises(ExportReadError, match="followers_1.json"):
        read_export(broken)


def run_check(path):
    return subprocess.run(
        [sys.executable, str(ROOT / "check_export.py"), str(path)],
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def test_check_command_prints_counts_only(tmp_path):
    result = run_check(write_zip(tmp_path / "export.zip", sample_files()))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "팔로워: 2",
        "팔로잉: 3",
        "최근 언팔로우: 1",
        "대기 중인 팔로우 요청: 1",
        "최근 팔로우 요청: 1",
        "추천 제거: 1",
        "차단: 1",
        "좋아요 누른 게시물: 1",
        "좋아요 누른 댓글: 1",
        "내가 쓴 댓글: 1",
        "맞팔: 1",
    ]


def test_check_command_reports_missing_and_errors(tmp_path):
    files = {FOLLOW + "followers_1.json": [follower("example_user01")]}
    result = run_check(write_zip(tmp_path / "export.zip", files))
    assert "팔로잉: 파일 없음" in result.stdout
    assert "맞팔: 계산 불가" in result.stdout
    failed = run_check(tmp_path / "none.zip")
    assert failed.returncode == 1
    assert failed.stderr.strip() == "오류: ZIP 파일을 찾을 수 없습니다."
