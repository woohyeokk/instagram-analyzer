"""붙여넣은 좋아요 목록 해석."""

import pytest

from instagram_analyzer import likes_paste
from instagram_analyzer.likes_paste import (
    LikesPasteError,
    classify_link,
    extract,
    extract_html,
    extract_text,
)
from tests.fixtures.graph_api import USERNAME
from tests.fixtures.likes import SITE, page, person, sample_html, sample_text, user


def names(extraction):
    return {liker.username: liker.display_name for liker in extraction.likers}


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        (f"{SITE}/example_user01/", ("absolute", "example_user01")),
        (f"{SITE}/example.user_01?hl=ko", ("absolute", "example.user_01")),
        ("http://instagram.com/example_user01", ("absolute", "example_user01")),
        ("/example_user01/", ("relative", "example_user01")),
        (f"/{'a' * 30}/", ("relative", "a" * 30)),
        (f"/{'a' * 31}/", ("excluded", "아이디 규칙에 맞지 않음")),
        ("/Example/", ("excluded", "아이디 규칙에 맞지 않음")),
        ("/예시/", ("excluded", "아이디 규칙에 맞지 않음")),
        (f"{SITE}/p/example01/", ("excluded", "p")),
        ("/reel/example01/", ("excluded", "reel")),
        ("/reels/", ("excluded", "reels")),
        ("/explore/", ("excluded", "explore")),
        ("/accounts/login/", ("excluded", "accounts")),
        ("/stories/example_user01/", ("excluded", "stories")),
        ("/direct/", ("excluded", "direct")),
        ("/example_user01/followers/", ("excluded", "아이디 아래 주소")),
        (f"{SITE}/", ("excluded", "홈")),
        ("https://example.com/example_user01/", ("excluded", "다른 사이트")),
        ("https://instagram.com.example.com/example_user01/", ("excluded", "다른 사이트")),
        ("javascript:void(0)", ("excluded", "그 밖의 주소")),
        ("#", ("excluded", "그 밖의 주소")),
        ("https://[bad", ("excluded", "잘못된 주소")),
        ("", ("excluded", "주소 없음")),
        (None, ("excluded", "주소 없음")),
    ],
)
def test_classify_link(href, expected):
    assert classify_link(href) == expected


def test_sample_html():
    result = extract_html(sample_html())
    assert result.kind == "html"
    assert [liker.username for liker in result.likers] == [
        user(1), user(2), USERNAME, *(user(n) for n in range(3, 18))
    ]  # fmt: skip
    assert [liker.position for liker in result.likers] == list(range(1, 19))
    found = names(result)
    assert found[user(1)] == "가짜 이름 🌸"
    assert found[user(2)] == "Example & Co"
    assert found[user(3)] is None  # 다음 사람의 이름을 가져오지 않는다
    assert found[user(4)] == "홍길동 🙂"  # span으로 나뉜 이름은 이어 붙인다
    assert {(liker.method, liker.needs_check) for liker in result.likers} == {("link", False)}
    assert (result.link_count, result.absolute_links, result.relative_links) == (39, 30, 6)
    assert result.excluded_links == {"p": 1, "explore": 1, "stories": 1}
    assert result.button_line_count == 18  # 버튼 17개와 제목 "좋아요"


def test_name_rules():
    html = page(
        f'<a href="/{user(1)}/"><div>{user(1)}</div><div>링크 안 이름</div></a>',
        f'<div><a href="/{user(2)}/">{user(2)}</a><span>붙은 이름</span><button>팔로우</button></div>',
        f'<div><a href="/{user(3)}/">{user(3)}</a><svg><title>인증</title></svg><div>뒤 이름</div></div>',
        f'<div><a href="/{user(4)}/">{user(4)}</a><br>팔로잉<br></div>',
        person(user(1), "나중 이름"),
    )
    assert names(extract_html(html)) == {
        user(1): "링크 안 이름",
        user(2): "붙은 이름",
        user(3): "뒤 이름",
        user(4): None,
    }


def test_broken_html_is_read():
    html = f'</span></svg><a href="/{user(1)}/">{user(1)}<div>이름<p><svg><a href="/{user(2)}/">숨은 글자'
    assert names(extract_html(html)) == {user(1): "이름", user(2): None}


def test_text_rule():
    result = extract_text(sample_text())
    assert [(x.username, x.display_name, x.needs_check) for x in result.likers] == [
        (user(1), "가짜 이름 🌸", False),
        (user(2), None, False),
        # 버튼 글자를 빼면 아이디 줄이 이어지므로 둘째 줄부터 확인이 필요하다
        (user(3), None, False),
        ("example", None, True),
        (USERNAME, "가짜 내 이름", True),
    ]
    assert {liker.method for liker in result.likers} == {"text_rule"}
    assert (result.line_count, result.button_line_count) == (14, 5)


def test_text_ignores_repeated_and_unknown_lines():
    result = extract_text(f"아무 제목\n{user(1)}\n{user(1)}\n이름 하나\n다른 줄\n{user(2)}")
    assert [(x.username, x.display_name, x.needs_check) for x in result.likers] == [
        (user(1), "이름 하나", False),
        (user(2), None, False),
    ]


def test_html_first_then_text():
    assert extract(sample_html(), sample_text()).kind == "html"
    assert extract("", sample_text()).kind == "text"
    fallback = extract("<p>링크 없음</p>", sample_text())
    assert (fallback.kind, fallback.content) == ("text", sample_text())


def test_rejected_pastes(monkeypatch):
    with pytest.raises(LikesPasteError, match="글자가 없습니다"):
        extract(" ", "\n")
    with pytest.raises(LikesPasteError, match="찾지 못했습니다"):
        extract("<p>가짜</p>", "가짜 문장입니다")
    monkeypatch.setattr(likes_paste, "MAX_PASTE_CHARS", 10)
    with pytest.raises(LikesPasteError, match="상한 3,000만 글자"):
        extract("", "a" * 11)


def test_broken_characters_can_be_saved():
    result = extract("", f"{user(1)}\n이름 \ud83d")
    result.content.encode("utf-8")
    assert names(result) == {user(1): "이름 ?"}


def test_content_is_not_in_repr():
    assert "가짜 이름 🌸</span>" not in repr(extract_html(sample_html()))
