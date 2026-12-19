"""가짜 Graph API. 네트워크 없이 graph_api._send를 대신한다. 값은 모두 가짜다."""

import json
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from instagram_analyzer.graph_api import API_URL

FAKE_TOKEN = "FAKE+TOKEN/example=0001"  # 주소에서 %로 바뀌는 글자도 넣는다
ACCOUNT_ID = "17840000000000001"
USERNAME = "example_me"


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
            "comments_count": n,
        }
        for n in range(count, 0, -1)
    ]
    del posts[0]["like_count"], posts[1]["caption"]
    return posts


class FakeGraph:
    """토큰·페이징·오류를 흉내 낸다. 받은 주소는 urls에 남는다."""

    def __init__(self, posts: int = 7, page_size: int = 3) -> None:
        self.posts = make_posts(posts)
        self.page_size = page_size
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
            data = self._media_page(path, query)
        else:
            return 404, b"not found"
        return 200, json.dumps(data).encode()

    def _media_page(self, path: str, query: dict[str, str]) -> dict[str, Any]:
        start = int(query.get("after", 0))
        end = start + self.page_size
        paging: dict[str, Any] = {"cursors": {"before": str(start), "after": str(end)}}
        if end < len(self.posts):
            # 실제 응답처럼 next 주소에 토큰이 들어 있다
            params = query | {"access_token": FAKE_TOKEN, "after": end}
            paging["next"] = f"{API_URL}/{path}?{urlencode(params)}"
        return {"data": self.posts[start:end], "paging": paging}
