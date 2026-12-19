"""인스타그램 공식 "내 정보 다운로드" ZIP(JSON 형식)을 읽는다.

파일 구조와 처리 규칙은 docs/export-format.md를 따른다.
ZIP은 메모리에서 읽기만 하며 압축을 풀거나 복사하지 않는다.
"""

import json
import re
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_FOLLOW_DIR = "connections/followers_and_following/"
_ACTIVITY_DIR = "your_instagram_activity/"

_URL_LABEL = "URL"
_USERNAME_LABEL = "사용자 이름"
_OWNER_TITLE = "소유자"

# ExportData의 필드 이름(= DB의 section) → 화면·명령에 보일 이름
SECTION_LABELS = {
    "followers": "팔로워",
    "following": "팔로잉",
    "recently_unfollowed": "최근 언팔로우",
    "pending_follow_requests": "대기 중인 팔로우 요청",
    "recent_follow_requests": "최근 팔로우 요청",
    "removed_suggestions": "추천 제거",
    "blocked": "차단",
    "liked_posts": "좋아요 누른 게시물",
    "liked_comments": "좋아요 누른 댓글",
    "comments": "내가 쓴 댓글",
}


class ExportReadError(Exception):
    """내보내기 ZIP을 읽을 수 없을 때 발생한다. 메시지에 계정 정보를 넣지 않는다."""


@dataclass(frozen=True)
class ExportItem:
    """내보내기 항목 하나. 원본에 없거나 비어 있는 값은 None이다."""

    username: str | None  # 상대 계정. 좋아요·댓글에서는 게시물(댓글) 주인
    time: datetime | None  # UTC
    url: str | None  # 원본에 적힌 주소 그대로
    text: str | None = None  # 내가 쓴 댓글의 내용
    # 글자만 복원한 원본 항목. 의미를 아직 확인하지 못한 값도 여기 남는다.
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass
class ExportData:
    followers: list[ExportItem] = field(default_factory=list)
    following: list[ExportItem] = field(default_factory=list)
    recently_unfollowed: list[ExportItem] = field(default_factory=list)
    pending_follow_requests: list[ExportItem] = field(default_factory=list)
    recent_follow_requests: list[ExportItem] = field(default_factory=list)
    removed_suggestions: list[ExportItem] = field(default_factory=list)
    blocked: list[ExportItem] = field(default_factory=list)
    liked_posts: list[ExportItem] = field(default_factory=list)
    liked_comments: list[ExportItem] = field(default_factory=list)
    comments: list[ExportItem] = field(default_factory=list)
    # ZIP에 파일이 있었던 항목 이름. "파일 없음"과 "0개"를 구분하는 데 쓴다.
    found: set[str] = field(default_factory=set)

    @property
    def mutual_usernames(self) -> set[str]:
        """서로 팔로우하는 계정의 아이디."""
        followers = {item.username for item in self.followers if item.username}
        following = {item.username for item in self.following if item.username}
        return followers & following


def restore_text(text: str) -> str:
    """latin-1로 잘못 저장된 UTF-8 문자열을 복원한다. 실패하면 그대로 돌려준다."""
    try:
        return text.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return text


def _restore(value: Any) -> Any:
    if isinstance(value, str):
        return restore_text(value)
    if isinstance(value, list):
        return [_restore(item) for item in value]
    if isinstance(value, dict):
        return {restore_text(key): _restore(item) for key, item in value.items()}
    return value


def _as_list(value: Any) -> list[dict[str, Any]]:
    """목록은 그대로, 객체 하나는 한 개짜리 목록으로 바꾼다."""
    if isinstance(value, dict):
        value = [value] if value else []
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    """빈 문자열은 없는 값으로 다룬다."""
    return value.strip() or None if isinstance(value, str) else None


def _time(value: Any) -> datetime | None:
    if not isinstance(value, int) or value <= 0:
        return None
    return datetime.fromtimestamp(value, UTC)


def _username_from_url(url: str | None) -> str | None:
    return urlsplit(url).path.rstrip("/").rpartition("/")[2] or None if url else None


def _parse_relationship(item: dict[str, Any]) -> Iterator[ExportItem]:
    """팔로워·팔로잉. 아이디는 value → title → href 끝부분 순서로 찾는다."""
    for entry in _as_list(item.get("string_list_data")) or [{}]:
        url = _text(entry.get("href"))
        username = (
            _text(entry.get("value"))
            or _text(item.get("title"))
            or _username_from_url(url)
        )
        yield ExportItem(username, _time(entry.get("timestamp")), url, raw=item)


def _parse_liked_comment(item: dict[str, Any]) -> Iterator[ExportItem]:
    """내가 좋아요를 누른 댓글. value는 아이디가 아니므로 title만 아이디로 쓴다."""
    for entry in _as_list(item.get("string_list_data")) or [{}]:
        yield ExportItem(
            _text(item.get("title")),
            _time(entry.get("timestamp")),
            _text(entry.get("href")),
            raw=item,
        )


def _label_entry(entries: Any, label: str) -> dict[str, Any]:
    return next((e for e in _as_list(entries) if e.get("label") == label), {})


def _label_url(entries: Any) -> str | None:
    entry = _label_entry(entries, _URL_LABEL)
    return _text(entry.get("href")) or _text(entry.get("value"))


def _parse_labeled(item: dict[str, Any]) -> Iterator[ExportItem]:
    """최근 언팔로우, 팔로우 요청, 추천 제거, 차단."""
    labels = item.get("label_values")
    username = _text(_label_entry(labels, _USERNAME_LABEL).get("value"))
    yield ExportItem(
        username, _time(item.get("timestamp")), _label_url(labels), raw=item
    )


def _parse_liked_post(item: dict[str, Any]) -> Iterator[ExportItem]:
    labels = item.get("label_values")
    username = None
    for section in _as_list(labels):
        if section.get("title") != _OWNER_TITLE:
            continue
        for group in _as_list(section.get("dict")):
            entry = _label_entry(group.get("dict"), _USERNAME_LABEL)
            username = username or _text(entry.get("value"))
    yield ExportItem(
        username, _time(item.get("timestamp")), _label_url(labels), raw=item
    )


def _parse_comment(item: dict[str, Any]) -> Iterator[ExportItem]:
    """내가 쓴 댓글. 원본에 게시물 주소가 없으므로 url은 항상 None이다."""
    data = _as_dict(item.get("string_map_data"))
    yield ExportItem(
        _text(_as_dict(data.get("Media Owner")).get("value")),
        _time(_as_dict(data.get("Time")).get("timestamp")),
        None,
        text=_text(_as_dict(data.get("Comment")).get("value")),
        raw=item,
    )


@dataclass(frozen=True)
class _Source:
    name: str  # ExportData의 필드 이름
    path: str  # ZIP 안의 경로. "#"은 파일 번호 자리
    parse: Callable[[dict[str, Any]], Iterator[ExportItem]]
    wrapper: str | None = None  # 목록을 감싸는 최상위 키


_SOURCES = (
    _Source("followers", _FOLLOW_DIR + "followers_#.json", _parse_relationship),
    _Source(
        "following",
        _FOLLOW_DIR + "following.json",
        _parse_relationship,
        "relationships_following",
    ),
    _Source(
        "recently_unfollowed",
        _FOLLOW_DIR + "recently_unfollowed_profiles.json",
        _parse_labeled,
    ),
    _Source(
        "pending_follow_requests",
        _FOLLOW_DIR + "pending_follow_requests.json",
        _parse_labeled,
    ),
    _Source(
        "recent_follow_requests",
        _FOLLOW_DIR + "recent_follow_requests.json",
        _parse_labeled,
    ),
    _Source(
        "removed_suggestions", _FOLLOW_DIR + "removed_suggestions.json", _parse_labeled
    ),
    _Source("blocked", _FOLLOW_DIR + "blocked_profiles.json", _parse_labeled),
    _Source("liked_posts", _ACTIVITY_DIR + "likes/liked_posts.json", _parse_liked_post),
    _Source(
        "liked_comments",
        _ACTIVITY_DIR + "likes/liked_comments.json",
        _parse_liked_comment,
        "likes_comment_likes",
    ),
    _Source(
        "comments", _ACTIVITY_DIR + "comments/post_comments_#.json", _parse_comment
    ),
)


def _matching_files(names: list[str], path: str) -> list[str]:
    """path에 해당하는 파일을 번호 순서로 찾는다(_2가 _10보다 먼저)."""
    pattern = re.compile(re.escape(path).replace(r"\#", r"(\d+)"))
    matches = [m for name in names if (m := pattern.fullmatch(name))]
    matches.sort(key=lambda m: [int(number) for number in m.groups()])
    return [m.string for m in matches]


def _load_items(
    archive: zipfile.ZipFile, name: str, wrapper: str | None
) -> list[dict[str, Any]]:
    try:
        data = _restore(json.loads(archive.read(name)))
    except ValueError as error:
        raise ExportReadError(f"JSON을 읽을 수 없습니다: {name}") from error
    if wrapper and isinstance(data, dict):
        if data and wrapper not in data:
            raise ExportReadError(f"예상한 키 {wrapper}가 없습니다: {name}")
        data = data.get(wrapper)
    return _as_list(data)


def read_export(zip_path: str | Path) -> ExportData:
    """내보내기 ZIP을 읽어 항목별로 나눠 돌려준다. ZIP에 없는 파일은 건너뛴다.

    ZIP이 아니거나, 아는 파일이 하나도 없으면(HTML 형식 등) ExportReadError를 낸다.
    """
    result = ExportData()
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
            for source in _SOURCES:
                for name in _matching_files(names, source.path):
                    result.found.add(source.name)
                    items = getattr(result, source.name)
                    for item in _load_items(archive, name, source.wrapper):
                        items.extend(source.parse(item))
    except FileNotFoundError as error:
        raise ExportReadError("ZIP 파일을 찾을 수 없습니다.") from error
    except (OSError, zipfile.BadZipFile) as error:
        raise ExportReadError("ZIP 파일을 열 수 없습니다.") from error
    if not result.found:
        raise ExportReadError(
            "읽을 수 있는 파일이 없습니다. JSON 형식으로 받은 ZIP인지 확인하세요."
        )
    return result
