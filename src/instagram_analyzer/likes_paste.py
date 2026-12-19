"""붙여넣은 좋아요 목록에서 아이디를 뽑는다. 규칙은 docs/likes-design.md를 따른다."""

import re
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_PASTE_CHARS = 30_000_000  # HTML과 글자 각각의 상한
TOO_LARGE = (
    f"붙여넣은 내용이 너무 큽니다(상한 {MAX_PASTE_CHARS // 10_000:,}만 글자). "
    "좋아요 목록만 드래그했는지 확인하거나 아래 '글자로 붙여넣기'를 쓰세요."
)

USERNAME = re.compile(r"[a-z0-9._]{1,30}")
INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com"}
# 주소의 첫 칸이 이것이면 프로필이 아니다.
NON_PROFILE_PATHS = frozenset(
    "p reel reels explore accounts stories direct tv about legal developer developers "
    "web api graphql oauth challenge emails directory your_activity".split()
)
# 목록에 함께 복사되는 버튼·제목·표시. 줄 전체가 같을 때만 뺀다.
BUTTON_TEXTS = frozenset(
    (
        *("팔로우", "팔로잉", "맞팔로우", "맞팔로우하기", "요청됨", "메시지", "메시지 보내기"),
        *("삭제", "닫기", "검색", "좋아요", "인증됨", "·", "•"),
        *("Follow", "Following", "Follow Back", "Follow back", "Requested", "Message"),
        *("Remove", "Close", "Search", "Likes", "Verified"),
    )
)
PICTURE_TEXT = re.compile(r".*(님의 프로필 사진|['’]s profile picture)")

# 글자를 나누지 않는 태그. 그 밖의 태그는 앞뒤에서 줄을 나눈다.
_INLINE_TAGS = frozenset("span b i em strong font u s small bdi bdo img wbr mark".split())
_BLOCK_STYLE = re.compile(r"display\s*:\s*(block|flex|grid|table|list-item|-webkit-box)\b", re.I)
_SKIPPED_TAGS = frozenset(("svg", "style", "script", "title"))


class LikesPasteError(Exception):
    """붙여넣은 내용을 쓸 수 없을 때 발생한다. 메시지에 내용을 넣지 않는다."""


@dataclass(frozen=True)
class Liker:
    position: int  # 1부터
    username: str
    display_name: str | None
    method: str  # link, text_rule
    needs_check: bool = False  # 아이디가 아니라 앞사람의 표시 이름일 수 있다


@dataclass(frozen=True)
class Extraction:
    """해석 결과. content는 해석에 쓴 원본이고 저장할 때 그대로 보관한다."""

    kind: str  # html, text
    content: str = field(repr=False)
    likers: tuple[Liker, ...]
    link_count: int = 0  # <a> 수
    absolute_links: int = 0  # 프로필 링크 가운데 https://로 시작하는 것
    relative_links: int = 0
    excluded_links: dict[str, int] = field(default_factory=dict)  # 종류 → 개수
    line_count: int = 0  # 빈 줄을 뺀 글자 줄
    button_line_count: int = 0

    @property
    def profile_links(self) -> int:
        return self.absolute_links + self.relative_links


def is_username(value: str) -> bool:
    return USERNAME.fullmatch(value) is not None


def is_button_text(line: str) -> bool:
    return line in BUTTON_TEXTS or PICTURE_TEXT.fullmatch(line) is not None


def classify_link(href: str | None) -> tuple[str, str]:
    """(absolute 또는 relative, 아이디) 또는 (excluded, 제외한 종류).

    제외한 종류는 도구가 출력하므로 주소의 값을 넣지 않는다.
    """
    if not href or not href.strip():
        return "excluded", "주소 없음"
    try:
        parts = urlsplit(href.strip())
        host = parts.hostname
    except ValueError:
        return "excluded", "잘못된 주소"
    if host:
        if parts.scheme not in ("http", "https", "") or host not in INSTAGRAM_HOSTS:
            return "excluded", "다른 사이트"
    elif parts.scheme or not parts.path.startswith("/"):
        return "excluded", "그 밖의 주소"
    segments = [segment for segment in parts.path.split("/") if segment]
    if not segments:
        return "excluded", "홈"
    if segments[0] in NON_PROFILE_PATHS:
        return "excluded", segments[0]
    if len(segments) > 1:
        return "excluded", "아이디 아래 주소"
    if not is_username(segments[0]):
        return "excluded", "아이디 규칙에 맞지 않음"
    return "absolute" if host else "relative", segments[0]


class _LikesParser(HTMLParser):
    """링크와 글자 줄을 나온 순서대로 읽는다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.names: dict[str, str | None] = {}  # 아이디 → 표시 이름. 처음 나온 순서
        self.links: Counter[str] = Counter()
        self.excluded: Counter[str] = Counter()
        self.lines = self.button_lines = 0
        self._current: str | None = None  # 마지막으로 나온 프로필 링크의 아이디
        self._text: list[str] = []
        self._skipping: list[str] = []  # 열려 있는 _SKIPPED_TAGS
        self._block_spans: list[bool] = []  # 열려 있는 span이 줄을 나누는지

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping.append(tag)
        if tag == "span":
            is_block = _BLOCK_STYLE.search(dict(attrs).get("style") or "") is not None
            self._block_spans.append(is_block)
            if is_block:
                self.end_line()
        elif tag not in _INLINE_TAGS:
            self.end_line()
        if tag == "a":
            kind, value = classify_link(dict(attrs).get("href"))
            self.links[kind] += 1
            if kind == "excluded":
                self.excluded[value] += 1
            else:
                self._current = value
                self.names.setdefault(value, None)

    def handle_endtag(self, tag: str) -> None:
        if tag in self._skipping:
            del self._skipping[self._skipping.index(tag) :]
        if tag == "span":
            if self._block_spans and self._block_spans.pop():
                self.end_line()
        elif tag not in _INLINE_TAGS:
            self.end_line()

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self._text.append(data)

    def end_line(self) -> None:
        line = " ".join("".join(self._text).split())
        self._text.clear()
        if not line:
            return
        self.lines += 1
        if is_button_text(line):
            self.button_lines += 1
        elif self._current and line != self._current and self.names[self._current] is None:
            self.names[self._current] = line


def extract_html(content: str) -> Extraction:
    parser = _LikesParser()
    parser.feed(content)
    parser.close()
    parser.end_line()
    return Extraction(
        "html",
        content,
        tuple(
            Liker(position, username, name, "link")
            for position, (username, name) in enumerate(parser.names.items(), start=1)
        ),
        link_count=parser.links.total(),
        absolute_links=parser.links["absolute"],
        relative_links=parser.links["relative"],
        excluded_links=dict(parser.excluded),
        line_count=parser.lines,
        button_line_count=parser.button_lines,
    )


def extract_text(content: str) -> Extraction:
    """줄 단위 규칙. 아이디 줄이 연달아 나오면 둘째 줄부터 확인이 필요하다."""
    lines = [line for raw in content.splitlines() if (line := " ".join(raw.split()))]
    useful = [line for line in lines if not is_button_text(line)]
    found: dict[str, tuple[str | None, bool]] = {}  # 아이디 → (표시 이름, 확인 필요)
    previous: str | None = None  # 바로 앞줄이 아이디였으면 그 아이디
    for line in useful:
        if line == previous:
            continue
        if is_username(line):
            found.setdefault(line, (None, previous is not None))
            previous = line
        else:
            if previous is not None and found[previous][0] is None:
                found[previous] = (line, found[previous][1])
            previous = None
    return Extraction(
        "text",
        content,
        tuple(
            Liker(position, username, name, "text_rule", needs_check)
            for position, (username, (name, needs_check)) in enumerate(found.items(), start=1)
        ),
        line_count=len(lines),
        button_line_count=len(lines) - len(useful),
    )


def extract(html: str, text: str) -> Extraction:
    """HTML에 프로필 링크가 있으면 그것을, 없으면 글자를 해석한다."""
    if max(len(html), len(text)) > MAX_PASTE_CHARS:
        raise LikesPasteError(TOO_LARGE)
    # 짝이 맞지 않는 글자(깨진 이모지 등)는 파일에 쓸 수 없어 ?로 바꾼다.
    html, text = (value.encode("utf-8", "replace").decode("utf-8") for value in (html, text))
    if not html.strip() and not text.strip():
        raise LikesPasteError("붙여넣은 내용에 글자가 없습니다. 좋아요 목록을 다시 복사하세요.")
    result = extract_html(html)
    if not result.likers:
        result = extract_text(text)
    if not result.likers:
        raise LikesPasteError(
            "아이디를 찾지 못했습니다. 좋아요 목록을 드래그해 복사했는지 확인하세요."
        )
    return result
