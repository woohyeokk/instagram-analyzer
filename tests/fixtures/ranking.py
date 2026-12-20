"""랭킹용 가짜 데이터. 기준일 2026-12-19에 맞췄다. 테스트와 캡처가 함께 쓴다. 값은 모두 가짜다.

들어 있는 경우
  - 첫 게시물(rank1)은 좋아요를 두 번 붙여넣었다. 둘째에서 06·09가 빠지고 12·20이 들어왔다.
  - example_user10 → 20: 확정한 아이디 변경. 같은 활동이 두 ZIP에 다른 아이디로 들어 있다.
  - example_user11 → 21: 후보라서 합치지 않는다. 역시 같은 활동이 두 번 있다.
  - example_user04 → 24: 두 번째 받기에서 아이디만 바뀐 댓글 작성자(같은 IGSID).
  - 내 답글, 내가 누른 내 게시물 좋아요, 내 게시물에 남긴 내 활동이 있다.
  - 17은 2026-11-19 23:59:59, 18은 2026-11-20 00:00:00(한국 시간)에 댓글을 달았다.
  - rank7~9번 게시물은 좋아요를 붙여넣지 않았다.
  - 9·11·16·17은 교류가 있지만 최신 ZIP의 팔로워·팔로잉에 없다(랭킹에서 빠진다).
    1M에서는 11이 이번 구간, 9·17이 비교 구간에만 있고 16은 더 앞에 있다.
"""

from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path

from instagram_analyzer.api_sync import sync
from instagram_analyzer.db import connect
from instagram_analyzer.import_flow import import_upload
from instagram_analyzer.kst import KST
from instagram_analyzer.likes_paste import extract
from instagram_analyzer.likes_store import save_paste
from instagram_analyzer.renames import decide, list_links, save_candidates
from instagram_analyzer.token_store import connect_token
from tests.fixtures.export_zip import (
    ACTIVITY,
    FOLLOW,
    comment,
    follower,
    following,
    liked_comment,
    liked_post,
    write_zip,
)
from tests.fixtures.graph_api import ACCOUNT_ID, FAKE_TOKEN, USERNAME, FakeGraph, igsid
from tests.fixtures.likes import page, person, user

TODAY = date(2026, 12, 19)
ME = 0  # 아래 목록에서 나를 뜻하는 번호


def at(text: str) -> datetime:
    """한국 시간 "MM-DD HH:MM[:SS]"(2026년) 또는 "YYYY-MM-DD HH:MM" → UTC."""
    text = text if text.count("-") == 2 else f"2026-{text}"
    return datetime.fromisoformat(text).replace(tzinfo=KST).astimezone(UTC)


FIRST_SYNC, SECOND_SYNC = at("12-16 21:00"), at("12-19 09:00")

POSTS = {
    1: "12-15 12:00",
    2: "12-05 19:30",
    3: "11-20 00:00",
    4: "11-10 12:00",
    5: "10-25 18:00",
    6: "09-25 12:00",
    7: "08-01 12:00",
    8: "03-10 12:00",
    9: "2025-10-10 12:00",
}
FIRST_PASTES = {
    1: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    2: [1, 2, 3, 4, 12, 13, 7],
    3: [1, 2, 5, 8, 14],
    4: [2, 3, 5, 6, 10, 14, 15],
    5: [3, 6, 9, 14, 15, 10],
    6: [1, 6, 9, 16, 14],
}
SECOND_PASTE = [1, 2, 3, 4, 5, 7, 8, 20, ME, 12]
# (사람, 게시물, 시각)
COMMENTS = [
    (1, 1, "12-16 10:00"),
    (1, 2, "12-06 09:00"),
    (1, 4, "11-12 20:00"),
    (3, 2, "12-07 08:00"),
    (3, 4, "11-11 11:00"),
    (3, 4, "11-12 11:00"),
    (3, 5, "10-26 11:00"),
    (3, 7, "08-02 11:00"),
    (4, 1, "12-15 13:00"),
    (4, 3, "11-21 13:00"),
    (4, 5, "10-30 13:00"),
    (6, 4, "11-13 22:00"),
    (6, 4, "11-14 22:00"),
    (6, 5, "10-27 22:00"),
    (13, 2, "12-10 15:00"),
    (16, 7, "08-03 15:00"),
    (16, 7, "08-04 15:00"),
    (17, 4, "11-19 23:59:59"),
    (18, 3, "11-20 00:00:00"),
]
NEW_COMMENT = (5, 1, "12-18 10:00")  # 두 번째 받기에서 처음 나온다
REPLIES = [(ME, "12-16 11:00"), (ME, "12-17 12:00")]  # 첫 댓글(1번 사람)에 단 내 답글
TAGS = [
    (2, "12-12 12:00"),
    (5, "12-01 12:00"),
    (13, "11-25 12:00"),
    (2, "11-05 12:00"),
    (15, "10-30 12:00"),
    (2, "07-20 12:00"),
]
# 내 활동. 첫 ZIP에는 11월까지만 들어 있다. 20·21은 첫 ZIP에서 10·11로 나온다.
MY_LIKES = [
    (1, "12-17 22:00"),
    (1, "12-10 22:00"),
    (20, "12-10 23:00"),
    (22, "12-08 22:00"),
    (2, "12-02 22:00"),
    (20, "11-25 22:00"),
    (21, "11-22 22:00"),
    (3, "11-05 22:00"),
    (6, "11-01 22:00"),
    (1, "08-10 22:00"),
]
MY_COMMENTS = [
    (ME, "12-16 11:00"),
    (1, "12-11 09:00"),
    (5, "12-03 09:00"),
    (20, "11-26 09:00"),
    (2, "11-08 09:00"),
]
OLD_NUMBERS = {20: 10, 21: 11}
FOLLOWERS = [1, 2, 3, 4, 5, 6, 7, 8, 12, 14, 15, 18, 20]
FOLLOWING = [1, 2, 3, 4, 7, 12, 13, 15, 20, 21, 22]


def name(number: int) -> str:
    return USERNAME if number == ME else user(number)


def _code(post: int) -> str:
    return f"1800000000000{post:04}"


def _stamp(text: str) -> str:
    return at(text).strftime("%Y-%m-%dT%H:%M:%S+0000")


def _comment(number: int, who: int, time: str) -> dict:
    author = {"id": ACCOUNT_ID if who == ME else igsid(who), "username": name(who)}
    return {
        "id": f"1790000000000{number:04}",
        "text": f"가짜 댓글 {number}",
        "timestamp": _stamp(time),
        "username": name(who),
        "from": author,
        "like_count": 0,
        "hidden": False,
    }


def fill_graph(graph: FakeGraph) -> None:
    """첫 번째 받기의 응답."""
    graph.posts = [
        {
            "id": _code(n),
            "timestamp": _stamp(time),
            "permalink": f"https://www.instagram.com/p/rank{n}/",
            "media_type": "IMAGE",
            "caption": f"가짜 게시물 {n}",
            "like_count": len(FIRST_PASTES.get(n, [])) + n,
        }
        for n, time in POSTS.items()
    ]
    graph.profile["media_count"] = len(POSTS)
    graph.comments = {_code(n): [] for n in POSTS}
    for number, (who, post, time) in enumerate(COMMENTS, 1):
        graph.comments[_code(post)].append(_comment(number, who, time))
    del graph.comments[_code(2)][0]["from"]  # 1번 사람의 댓글 하나는 IGSID가 없다
    parent = graph.comments[_code(1)][0]["id"]
    graph.replies = {
        parent: [_comment(900 + i, who, time) for i, (who, time) in enumerate(REPLIES)]
    }
    graph.tags = [
        {"id": f"1810000000000{n:04}", "username": name(who), "timestamp": _stamp(time)}
        for n, (who, time) in enumerate(TAGS, 1)
    ]


def _change_graph(graph: FakeGraph) -> None:
    """두 번째 받기의 응답. 4번 사람이 24로 바꾸고 새 댓글이 하나 생긴다."""
    for item in (item for items in graph.comments.values() for item in items):
        if item["username"] == user(4):
            item["username"] = item["from"]["username"] = user(24)
    who, post, time = NEW_COMMENT
    graph.comments[_code(post)].append(_comment(800, who, time))


def _zip_files(first: bool) -> dict:
    def shown(number: int) -> str:
        return name(OLD_NUMBERS.get(number, number) if first else number)

    def seconds(time: str) -> int:
        return int(at(time).timestamp())

    limit = at("12-01 00:00")

    def included(rows: list) -> list:
        return [(who, time) for who, time in rows if not first or at(time) < limit]

    start = seconds("2025-01-01 00:00")  # 사람마다 팔로우 시각이 다르고, 아이디가 바뀌어도 같다
    return {
        FOLLOW + "followers_1.json": [follower(shown(n), start + n) for n in FOLLOWERS],
        FOLLOW + "following.json": {
            "relationships_following": [following(shown(n), start + n + 900) for n in FOLLOWING]
        },
        ACTIVITY + "likes/liked_posts.json": [
            liked_post(shown(who), f"mylike{seconds(time)}", seconds(time))
            for who, time in included(MY_LIKES)
        ],
        ACTIVITY + "likes/liked_comments.json": {
            "likes_comment_likes": [liked_comment(user(23), seconds("11-25 12:00"))]
        },
        ACTIVITY + "comments/post_comments_1.json": [
            comment(shown(who), "가짜 내 댓글", seconds(time))
            for who, time in included(MY_COMMENTS)
        ],
    }


def make_ranking_data(data_dir: Path, temp: Path, graph: FakeGraph) -> None:
    """토큰, ZIP 2개, 받기 2번, 붙여넣기 7번. graph_api._send는 graph.send여야 한다."""
    fill_graph(graph)
    stored = connect_token(data_dir, FAKE_TOKEN, FIRST_SYNC)
    with closing(connect(data_dir / "app.db")) as conn:

        def add_zip(day: str, first: bool) -> int:
            content = write_zip(temp / "source.zip", _zip_files(first)).read_bytes()
            zip_name = f"instagram-{USERNAME}-{day}-fake01.zip"
            report = import_upload(conn, data_dir, zip_name, content, SECOND_SYNC)
            return report.result.import_id

        def paste(post: int, people: list[int], now: datetime) -> None:
            names = [name(n) for n in people]
            extraction = extract(page(*map(person, names)), "")
            save_paste(conn, data_dir, _code(post), extraction, names, now)

        before, after = add_zip("2026-12-01", True), add_zip("2026-12-18", False)
        save_candidates(conn, before, after, SECOND_SYNC)
        confirmed = next(link for link in list_links(conn) if link.old == user(10))
        decide(conn, confirmed.id, "confirmed", SECOND_SYNC)

        sync(conn, data_dir, stored, FIRST_SYNC)
        for post, people in FIRST_PASTES.items():
            paste(post, people, FIRST_SYNC)
        _change_graph(graph)
        sync(conn, data_dir, stored, SECOND_SYNC)
        paste(1, SECOND_PASTE, SECOND_SYNC)
