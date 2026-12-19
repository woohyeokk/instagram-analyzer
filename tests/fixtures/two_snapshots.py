"""기준일이 다른 가짜 내보내기 두 개. 화면 테스트와 캡처가 함께 쓴다. 값은 모두 가짜다.

이전 → 이후에 들어 있는 변화
  새 팔로워 8(아이디 변경 쌍의 새 아이디 2 포함), 사라진 팔로워 7(이전 아이디 2 포함)
  새 팔로잉 4, 내가 언팔로우 3(최근 언팔로우 목록에도 있는 것은 1)
  아이디 변경 후보 2쌍, 같은 시각에 여럿이 겹친 모호함 1건
"""

from typing import Any

from tests.fixtures.export_zip import FOLLOW, TIME, follower, following, labeled

BEFORE_DAY, AFTER_DAY = "2026-01-05", "2026-02-02"
BEFORE_NAME = f"instagram-example_me-{BEFORE_DAY}-fake01.zip"
AFTER_NAME = f"instagram-example_me-{AFTER_DAY}-fake02.zip"

# 팔로워·팔로잉 양쪽에서 시각이 같은 쌍과 팔로워에서만 같은 쌍
RENAMED_BOTH = ("example_user31", "example_user32")
RENAMED_ONE = ("example_user33", "example_user34")


def user(number: int) -> str:
    return f"example_user{number:02}"


def _time(number: int) -> int:
    """계정마다 다른 시각. 아이디 변경 쌍과 모호한 묶음만 같은 시각을 쓴다."""
    same_as = {32: 31, 34: 33, 36: 35, 37: 35, 38: 35}
    return TIME - 86_400 * same_as.get(number, number)


def _files(followers: list[int], followings: list[int], unfollowed: list[int]) -> dict:
    files: dict[str, Any] = {
        FOLLOW + "followers_1.json": [follower(user(n), _time(n)) for n in followers],
        FOLLOW + "following.json": {
            "relationships_following": [
                following(user(n), _time(n) + 60) for n in followings
            ]
        },
        FOLLOW + "recently_unfollowed_profiles.json": [
            labeled(user(n)) for n in unfollowed
        ],
    }
    return files


def before_files() -> dict[str, Any]:
    return _files(
        [*range(1, 13), 17, 18, 19, 31, 33, 35, 36],
        [*range(7, 17), 24, 25, 31],
        [],
    )


def after_files() -> dict[str, Any]:
    return _files(
        [*range(1, 13), 20, 21, 22, 23, 32, 34, 37, 38],
        [*range(7, 17), 26, 27, 28, 32],
        [24],
    )
