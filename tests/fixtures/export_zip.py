"""docs/export-format.md의 형식대로 가짜 내보내기 ZIP을 만든다. 값은 모두 가짜다."""

import json
import zipfile
from pathlib import Path
from typing import Any

FOLLOW = "connections/followers_and_following/"
ACTIVITY = "your_instagram_activity/"
TIME = 1765000000


def garble(value: Any) -> Any:
    """실제 파일처럼 UTF-8 바이트를 latin-1 글자로 잘못 저장한 형태로 바꾼다."""
    if isinstance(value, str):
        return value.encode("utf-8").decode("latin-1")
    if isinstance(value, list):
        return [garble(item) for item in value]
    if isinstance(value, dict):
        return {garble(key): garble(item) for key, item in value.items()}
    return value


def follower(username: str, time: int = TIME) -> dict:
    href = f"https://www.instagram.com/{username}"
    return {
        "title": "",
        "media_list_data": [],
        "string_list_data": [{"href": href, "value": username, "timestamp": time}],
    }


def following(username: str, time: int = TIME) -> dict:
    href = f"https://www.instagram.com/_u/{username}"
    return {"title": username, "string_list_data": [{"href": href, "timestamp": time}]}


def labeled(username: str, url: str = "", time: int = TIME) -> dict:
    return {
        "timestamp": time,
        "media": [],
        "label_values": [
            {"label": "URL", "value": url},
            {"label": "이름", "value": "예시 이름"},
            {"label": "사용자 이름", "value": username},
        ],
    }


def liked_post(username: str, code: str = "EXAMPLE", time: int = TIME) -> dict:
    url = f"https://www.instagram.com/p/{code}/"
    owner = [
        {"label": "URL", "value": ""},
        {"label": "이름", "value": "예시 이름"},
        {"label": "사용자 이름", "value": username},
    ]
    return {
        "timestamp": time,
        "media": [],
        "label_values": [
            {"label": "URL", "value": url, "href": url},
            {"dict": [], "title": "(확인 안 됨)"},
            {"title": "소유자", "dict": [{"title": "", "dict": owner}]},
            {"dict": [], "title": "(확인 안 됨)"},
        ],
    }


def comment(username: str, text: str, time: int = TIME) -> dict:
    return {
        "media_list_data": [{"uri": ""}],
        "string_map_data": {
            "Comment": {"value": text},
            "Media Owner": {"value": username},
            "Time": {"timestamp": time},
        },
    }


def liked_comment(username: str, time: int = TIME) -> dict:
    href = "https://www.instagram.com/p/EXAMPLE/"
    entry = {"href": href, "value": "👍", "timestamp": time}
    return {"title": username, "string_list_data": [entry]}


def sample_files() -> dict[str, Any]:
    """모든 파일이 들어 있는 기본 구성. 맞팔은 example_user02 하나다."""
    return {
        FOLLOW + "followers_1.json": [
            follower("example_user01"),
            follower("example_user02"),
        ],
        FOLLOW + "following.json": {
            "relationships_following": [
                following("example_user02"),
                following("example_user03"),
                following("example_user04"),
            ]
        },
        FOLLOW + "recently_unfollowed_profiles.json": [labeled("example_user05")],
        FOLLOW + "pending_follow_requests.json": [labeled("example_user06")],
        FOLLOW + "recent_follow_requests.json": [labeled("example_user07")],
        FOLLOW + "removed_suggestions.json": [labeled("example_user08")],
        FOLLOW + "blocked_profiles.json": [labeled("example_user09")],
        ACTIVITY + "likes/liked_posts.json": liked_post("example_user10"),
        ACTIVITY + "likes/liked_comments.json": {
            "likes_comment_likes": [liked_comment("example_user11")]
        },
        ACTIVITY + "comments/post_comments_1.json": comment(
            "example_user12", "멋진 사진이에요 😀"
        ),
    }


def write_zip(path: Path, files: dict[str, Any]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            # 시각을 고정한다: 내용이 같으면 언제 만들어도 같은 ZIP(같은 해시)이 되게
            archive.writestr(zipfile.ZipInfo(name), json.dumps(garble(content)))
    return path
