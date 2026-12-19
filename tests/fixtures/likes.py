"""가짜 좋아요 목록 붙여넣기. 실제 클립보드 구조를 확인한 것이 아니라 가정해서 만든 모양이다."""

from tests.fixtures.graph_api import USERNAME

SITE = "https://www.instagram.com"


def user(number: int) -> str:
    return f"example_user{number:02}"


def person(
    username: str, name: str | None = None, button: str | None = "팔로우", site: str = SITE
) -> str:
    """사진 링크, 아이디 링크, 표시 이름, 버튼으로 된 한 사람."""
    link = f"{site}/{username}/"
    parts = [
        f'<a href="{link}"><img alt="{username}님의 프로필 사진" src="data:,"></a>',
        f'<div><a href="{link}" role="link"><span style="color: red">{username}</span></a></div>',
    ]
    if name:
        parts.append(f'<span style="font-size: 14px; display: block;">{name}</span>')
    if button:
        parts.append(f"<button><div>{button}</div></button>")
    return f"<div>{''.join(parts)}</div>"


def page(*people: str) -> str:
    """브라우저가 클립보드에 넣는 HTML처럼 앞뒤에 주석을 붙인다."""
    body = "\n".join(people)
    return f"<html><body>\n<!--StartFragment--><h1>좋아요</h1>{body}<!--EndFragment-->\n</body></html>"


def sample_html() -> str:
    """18명(나 포함). 표시 이름 없는 사람, 상대 주소, 이모지, 프로필이 아닌 링크가 섞여 있다."""
    names = {1: "가짜 이름 🌸", 2: "Example &amp; Co", 4: "홍<span>길동</span> 🙂"}
    buttons = ("팔로우", "팔로잉", "요청됨")
    people = [
        person(
            user(n),
            names.get(n, None if n == 3 else f"가짜 이름 {n}"),
            buttons[n % 3],
            site="" if n % 5 == 0 else SITE,
        )
        for n in range(1, 18)
    ]
    people.insert(2, person(USERNAME, "가짜 내 이름", None))
    others = (
        f'<a href="{SITE}/p/example02/">게시물</a><a href="/explore/">탐색</a>'
        f'<a href="/stories/{user(1)}/"></a>'
    )
    return page(others, *people)


def sample_text() -> str:
    """글자만 온 경우. example_user03 다음 줄은 이름인지 아이디인지 알 수 없다."""
    return "\r\n".join(
        (
            *("좋아요", ""),
            *(f"{user(1)}님의 프로필 사진", user(1), "가짜 이름 🌸", "팔로우"),
            *(user(2), "팔로잉"),
            *(user(1), "가짜 이름 🌸"),
            *(user(3), "example", "요청됨"),
            *(USERNAME, "가짜 내 이름"),
        )
    )
