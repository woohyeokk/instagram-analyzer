"""가짜 Graph API. 네트워크 없이 graph_api._send를 대신한다. 값은 모두 가짜다."""

import json
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from instagram_analyzer.graph_api import API_URL

FAKE_TOKEN = "FAKE+TOKEN/example=0001"  # 주소에서 %로 바뀌는 글자도 넣는다
ACCOUNT_ID = "17840000000000001"
USERNAME = "example_me"
COMMENTS_COUNTS = {7: 53, 6: 8, 5: 2}  # 게시물 번호별 댓글 수. 나머지는 0


def make_posts(count: int) -> list[dict[str, Any]]:
    """가짜 게시물. 첫 글은 좋아요 수가 숨겨졌고 둘째 글은 본문이 없다."""
    posts = [
        {
            "id": f"1800000000000{n:04}",
            "timestamp": f"2026-01-{n:02}T03:00:00+0000",
            "permalink": f"https://www.instagram.com/p/example{n:02}/",
            "media_type": ("IMAGE", "VIDEO", "CAROUSEL_ALBUM")[n % 3],
            "caption": f"가짜 게시물 {n} 🙂",
            "like_count": n * 10,
            "comments_count": COMMENTS_COUNTS.get(n, 0),
        }
        for n in range(count, 0, -1)
    ]
    del posts[0]["like_count"], posts[1]["caption"]
    return posts


def igsid(number: int) -> str:
    return f"9000000000000{number:03}"


def make_comment(number: int, user: int | None, parent_id: str | None = None) -> dict[str, Any]:
    """가짜 댓글. user가 None이면 내가 쓴 것이다. 번호가 클수록 나중에 쓴 댓글이다."""
    username = USERNAME if user is None else f"example_user{user:02}"
    comment = {
        "id": f"1790000000000{number:04}",
        "text": f"가짜 댓글 {number} 🙂",
        "timestamp": f"2026-02-01T{number // 60:02}:{number % 60:02}:00+0000",
        "username": username,
        "from": {"id": ACCOUNT_ID if user is None else igsid(user), "username": username},
        "like_count": number % 3,
        "hidden": False,
    }
    return comment | ({"parent_id": parent_id} if parent_id else {})


def make_comments() -> tuple[dict[str, list[Any]], dict[str, list[Any]]]:
    """(게시물 id → 최상위 댓글, 댓글 id → 답글). 모두 62개, 쓴 사람은 나를 포함해 13명.

    - 7번 글: 댓글 52개(2쪽). 댓글 수는 53이라 하나는 받을 수 없는 댓글이다.
    - 6번 글: 댓글 3개와 답글 5개. 101번은 from이 없고 102번에 내 답글이 있다.
    - 5번 글: 댓글 2개.
    """
    posts = {n: f"1800000000000{n:04}" for n in (7, 6, 5)}
    comments = {
        posts[7]: [make_comment(n, n % 12 + 1) for n in range(52, 0, -1)],
        posts[6]: [make_comment(n, n - 100) for n in (103, 102, 101)],
        posts[5]: [make_comment(n, n - 200) for n in (202, 201)],
    }
    del comments[posts[6]][2]["from"]
    parent = comments[posts[6]][1]["id"]
    users = (None, 1, 2, 3, 4)
    replies = [make_comment(110 + n, user, parent) for n, user in enumerate(users)]
    return comments, {parent: replies}


def make_tags() -> list[dict[str, Any]]:
    """나를 태그한 게시물 3개, 올린 사람 2명."""
    return [
        {
            "id": f"1810000000000{n:04}",
            "username": f"example_user{user:02}",
            "timestamp": f"2026-03-{n:02}T03:00:00+0000",
            "permalink": f"https://www.instagram.com/p/exampletag{n:02}/",
            "media_type": "IMAGE",
            "caption": f"가짜 태그 게시물 {n}",
            "like_count": n,
            "comments_count": 0,
        }
        for n, user in ((3, 1), (2, 2), (1, 1))
    ]


class FakeGraph:
    """토큰·페이징·오류를 흉내 낸다. 받은 주소는 urls에 남는다."""

    def __init__(self, posts: int = 7, page_size: int = 3) -> None:
        self.posts = make_posts(posts)
        self.page_size = page_size
        self.comments, self.replies = make_comments()
        self.reply_page_size = 2
        self.tags = make_tags()
        self.tags_have_next = False  # 문서대로 태그는 커서만 준다
        self.accounts = [{"id": ACCOUNT_ID, "username": USERNAME}]
        self.profile = {
            "id": ACCOUNT_ID,
            "username": USERNAME,
            "followers_count": 21,
            "follows_count": 14,
            "media_count": posts,
        }
        self.error: tuple[int, dict[str, Any]] | None = None
        self.error_path = ""  # 이 글자로 끝나는 경로에서만 error를 돌려준다
        self.urls: list[str] = []

    def change_before_second_sync(self) -> None:
        """example_user02가 아이디를 바꾸고, 5번 글의 202번 댓글이 사라진다."""
        groups = [*self.comments.values(), *self.replies.values()]
        for comment in (comment for group in groups for comment in group):
            if comment["username"] == "example_user02":
                comment["username"] = "example_user02_new"
                if "from" in comment:
                    comment["from"]["username"] = "example_user02_new"
        del self.comments["18000000000000005"][0]

    def requested(self, suffix: str) -> list[dict[str, str]]:
        """경로가 suffix로 끝나는 요청들의 파라미터."""
        return [
            {key: values[0] for key, values in parse_qs(parts.query).items()}
            for parts in map(urlsplit, self.urls)
            if parts.path.endswith(suffix)
        ]

    def fail(self, code: int, status: int = 400, path: str = "") -> None:
        # 실제 서버처럼 오류 문장에 토큰을 섞는다
        message = f"Malformed access token {FAKE_TOKEN}"
        self.error = (status, {"message": message, "type": "OAuthException", "code": code})
        self.error_path = path

    def send(self, url: str) -> tuple[int, bytes]:
        self.urls.append(url)
        assert url.startswith(f"{API_URL}/")
        path = urlsplit(url).path.removeprefix(urlsplit(API_URL).path + "/")
        query = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        if query.pop("access_token", None) != FAKE_TOKEN:
            return 400, json.dumps({"error": {"message": "bad", "code": 190}}).encode()
        if self.error and path.endswith(self.error_path):
            return self.error[0], json.dumps({"error": self.error[1]}).encode()
        if path == "me/assigned_instagram_accounts":
            data: dict[str, Any] = {"data": self.accounts}
        elif path == ACCOUNT_ID:
            data = self.profile
        elif path == f"{ACCOUNT_ID}/media":
            data = self._page(path, query, self.posts, self.page_size)
        elif path == f"{ACCOUNT_ID}/tags":
            data = self._page(path, query, self.tags, 2, next_url=self.tags_have_next)
        elif path.endswith("/comments"):
            data = self._comments(path, query)
        elif path.endswith("/replies"):
            data = self._page(
                path, query, self.replies[path.split("/")[0]], self.reply_page_size
            )
        else:
            return 404, b"not found"
        return 200, json.dumps(data).encode()

    def _comments(self, path: str, query: dict[str, str]) -> dict[str, Any]:
        """최상위 댓글만 주고, 답글은 replies에 앞의 몇 개만 넣는다."""
        page = self._page(path, query, self.comments.get(path.split("/")[0], []), 50)
        page["data"] = [dict(comment) for comment in page["data"]]
        for comment in page["data"]:
            if comment["id"] in self.replies:
                reply_path = f"{comment['id']}/replies"
                comment["replies"] = self._page(
                    reply_path, {}, self.replies[comment["id"]], self.reply_page_size
                )
        return page

    def _page(
        self, path: str, query: dict[str, str], items: list[Any], size: int, *, next_url=True
    ) -> dict[str, Any]:
        start = int(query.get("after", 0))
        end = start + size
        page: dict[str, Any] = {"data": items[start:end]}
        if page["data"]:
            page["paging"] = {"cursors": {"before": str(start), "after": str(end)}}
        if end < len(items) and next_url:
            # 실제 응답처럼 next 주소에 토큰이 들어 있다
            params = query | {"access_token": FAKE_TOKEN, "after": end}
            page["paging"]["next"] = f"{API_URL}/{path}?{urlencode(params)}"
        return page
