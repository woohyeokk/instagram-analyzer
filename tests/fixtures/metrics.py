"""지표·백업용 가짜 데이터. 기준일 2026-12-20에 맞췄다. 테스트와 캡처가 함께 쓴다. 값은 모두 가짜다.

들어 있는 경우
  - ZIP 스냅샷 5개. 11-21에 example_user005가 example_user905로 바꿨고, 확정했다.
  - API 받기 7번: 성공 6번(12-12은 두 번), 실패 1번(12-05).
  - 최신 ZIP(12-19)과 가장 가까운 API 기록(12-20)은 날짜가 다르고, ZIP 팔로잉이 2명 많다.
  - 게시물 10개. 뒤의 받기일수록 게시물이 늘고 좋아요·댓글 수가 커진다.
"""

from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from instagram_analyzer.api_sync import sync
from instagram_analyzer.db import connect
from instagram_analyzer.graph_api import GraphApiError
from instagram_analyzer.import_flow import import_upload
from instagram_analyzer.kst import KST
from instagram_analyzer.renames import decide, list_links
from instagram_analyzer.token_store import connect_token
from tests.fixtures.export_zip import FOLLOW, TIME, follower, following, write_zip
from tests.fixtures.graph_api import FAKE_TOKEN, USERNAME, FakeGraph

TODAY = date(2026, 12, 20)
RENAMED = (5, 905)  # 넷째 ZIP(11-21)부터 새 아이디다

# 기준일 → (팔로워 번호, 팔로잉 번호). 300번대는 나만 팔로우하는 계정이다
SNAPSHOTS = {
    "2026-06-20": (range(1, 183), (*range(61, 183), *range(301, 328))),
    "2026-08-22": (range(4, 196), (*range(61, 191), *range(301, 326))),
    "2026-10-17": ((5, *range(9, 209)), (5, *range(61, 199), *range(301, 325))),
    "2026-11-21": ((905, *range(12, 220)), (905, *range(64, 204), *range(301, 324))),
    "2026-12-19": ((905, *range(18, 233)), (905, *range(64, 208), *range(301, 325))),
}
# 받은 시각(한국 시간) → (팔로워, 팔로잉, 올린 게시물 수). None은 실패한 받기
SYNCS = {
    "2026-08-22 21:00": (192, 154, 5),
    "2026-10-17 21:00": (201, 162, 7),
    "2026-11-21 21:00": (209, 163, 8),
    "2026-12-05 21:00": None,
    "2026-12-12 09:00": (213, 165, 9),
    "2026-12-12 21:30": (214, 166, 9),
    "2026-12-20 09:00": (217, 167, 10),
}
# (올린 시각(한국 시간), 마지막 좋아요 수, 마지막 댓글 수). 번호는 1부터
POSTS = [
    ("2026-03-14 12:00", 42, 3),
    ("2026-04-25 19:00", 55, 6),
    ("2026-06-07 18:30", 38, 2),
    ("2026-07-18 20:00", 71, 11),
    ("2026-08-15 12:00", 64, 8),
    ("2026-09-19 21:00", 49, 4),
    ("2026-10-10 13:00", 83, 14),
    ("2026-11-14 18:00", 58, 5),
    ("2026-12-06 19:30", 76, 9),
    ("2026-12-18 20:00", 61, 7),
]


def user(number: int) -> str:
    return f"example_user{number:03}"


def at(text: str) -> datetime:
    """한국 시간 "YYYY-MM-DD HH:MM"."""
    return datetime.fromisoformat(text).replace(tzinfo=KST)


def media_id(post: int) -> str:
    return f"1800000000000{post:04}"


def zip_files(followers, followings) -> dict:
    def time(number: int) -> int:  # 아이디가 바뀌어도 팔로우 시각은 같다
        return TIME - 86_400 * (RENAMED[0] if number == RENAMED[1] else number)

    return {
        FOLLOW + "followers_1.json": [follower(user(n), time(n)) for n in followers],
        FOLLOW + "following.json": {
            "relationships_following": [following(user(n), time(n) + 60) for n in followings]
        },
    }


def _set_graph(graph: FakeGraph, step: int, counts: tuple[int, int, int]) -> None:
    """step번째 받기의 응답. 좋아요는 올린 뒤 받을 때마다 늘어 마지막에 POSTS의 값이 된다."""
    followers, followings, posts = counts
    graph.profile |= {
        "followers_count": followers,
        "follows_count": followings,
        "media_count": posts,
    }
    left = len(SYNCS) - 1 - step
    graph.posts = [
        {
            "id": media_id(n),
            "timestamp": at(time).strftime("%Y-%m-%dT%H:%M:%S%z"),
            "permalink": f"https://www.instagram.com/p/metric{n:02}/",
            "media_type": "IMAGE",
            "caption": f"가짜 게시물 {n}",
            "like_count": max(likes - left * 3, 1),
            "comments_count": max(comments - left, 0),
        }
        for n, (time, likes, comments) in enumerate(POSTS[:posts], 1)
    ]
    graph.comments, graph.replies, graph.tags = {}, {}, []


def make_metrics_data(data_dir: Path, temp: Path, graph: FakeGraph) -> None:
    """토큰, ZIP 5개, 받기 7번. graph_api._send는 graph.send여야 한다."""
    stored = connect_token(data_dir, FAKE_TOKEN, at("2026-08-22 20:50"))
    with closing(connect(data_dir / "app.db")) as conn:
        for day, people in SNAPSHOTS.items():
            content = write_zip(temp / "source.zip", zip_files(*people)).read_bytes()
            zip_name = f"instagram-{USERNAME}-{day}-fake01.zip"
            import_upload(conn, data_dir, zip_name, content, at(f"{day} 20:00"))
        for link in list_links(conn):
            if (link.old, link.new) == tuple(map(user, RENAMED)):
                decide(conn, link.id, "confirmed", at("2026-11-21 20:10"))

        for step, (time, counts) in enumerate(SYNCS.items()):
            if counts:
                _set_graph(graph, step, counts)
                sync(conn, data_dir, stored, at(time))
                continue
            graph.fail(2, status=500)
            try:
                sync(conn, data_dir, stored, at(time))
            except GraphApiError:
                graph.error = None
            else:
                raise AssertionError("실패해야 하는 받기가 성공했습니다")
