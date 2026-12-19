"""Instagram Graph API(통합 로그인) 읽기 요청. 규칙은 docs/api-design.md를 따른다.

토큰은 이 모듈에서 주소에 붙인 뒤 밖으로 내보내지 않는다. 응답은 돌려주기 전에
토큰을 지우고, 오류 문장에는 서버가 보낸 글이나 요청 주소를 넣지 않는다.
"""

import http.client
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, build_opener

API_VERSION = "v27.0"
API_URL = f"https://graph.facebook.com/{API_VERSION}"
TIMEOUT_SECONDS = 30
PAGE_SIZE = 100
COMMENT_PAGE_SIZE = 50  # 댓글은 한 번에 최대 50개

ACCOUNT_FIELDS = "id,username,followers_count,follows_count,media_count"
MEDIA_FIELDS = "id,timestamp,permalink,media_type,caption,like_count,comments_count"
REPLY_FIELDS = "id,text,timestamp,username,from,like_count,hidden,parent_id"
COMMENT_FIELDS = f"{REPLY_FIELDS},replies{{{REPLY_FIELDS}}}"
TAG_FIELDS = "id,username,timestamp,permalink,media_type,caption,like_count,comments_count"

REMOVED = "REMOVED"
_TOKEN_PARAM = re.compile(r"(access_token=)[^&\s\"'<>]+")
_ID = re.compile(r"[A-Za-z0-9_-]+")  # 주소와 원본 파일 이름에 그대로 써도 되는 글자

BAD_RESPONSE = "Graph API 응답을 이해할 수 없습니다. 잠시 뒤 다시 시도하세요."


class GraphApiError(Exception):
    """Graph API 요청 실패. 메시지는 화면에 그대로 보일 수 있는 한국어다."""


class GraphPermissionError(GraphApiError):
    """권한이 부족해 거절된 요청(오류 코드 10, 200~299)."""


@dataclass(frozen=True)
class Account:
    id: str
    username: str | None


class _NoRedirect(HTTPRedirectHandler):
    """토큰이 든 요청이 다른 주소로 옮겨 가지 않게 한다."""

    def redirect_request(self, *args: Any) -> None:
        return None


_OPENER = build_opener(_NoRedirect)


def redact(value: Any, token: str) -> Any:
    """문자열·목록·사전 안의 토큰을 모두 지운 사본을 돌려준다."""
    if isinstance(value, str):
        for secret in {token, quote(token, safe="")}:
            value = value.replace(secret, REMOVED)
        return _TOKEN_PARAM.sub(rf"\g<1>{REMOVED}", value)
    if isinstance(value, list):
        return [redact(item, token) for item in value]
    if isinstance(value, dict):
        return {
            redact(key, token): REMOVED if key == "access_token" else redact(item, token)
            for key, item in value.items()
        }
    return value


def _send(url: str) -> tuple[int, bytes]:
    """주소를 열어 상태 코드와 본문을 돌려준다."""
    try:
        try:
            with _OPENER.open(url, timeout=TIMEOUT_SECONDS) as response:
                return response.status, response.read()
        except HTTPError as error:
            with error:
                return error.code, error.read()
    # from None: 원래 오류에 요청 주소(토큰 포함)가 들어 있을 수 있어 이어 붙이지 않는다.
    except TimeoutError:
        reason = "응답이 너무 늦습니다"
    except (OSError, http.client.HTTPException) as error:
        timed_out = isinstance(getattr(error, "reason", None), TimeoutError)
        reason = "응답이 너무 늦습니다" if timed_out else "연결하지 못했습니다"
    raise GraphApiError(
        f"Graph API에 {reason}. 인터넷 연결을 확인하고 다시 시도하세요."
    ) from None


def _api_error(status: int, error: Any) -> GraphApiError:
    """오류 코드를 한국어 안내로 바꾼다. 서버 문장에는 토큰이 섞일 수 있어 쓰지 않는다."""
    code = error.get("code") if isinstance(error, dict) else None
    if not isinstance(code, int):
        return GraphApiError(f"Graph API가 요청을 처리하지 못했습니다. (HTTP {status})")
    if code in (102, 190):
        reason = "토큰이 올바르지 않거나 취소·만료됐습니다. 토큰을 다시 확인하세요."
    elif code == 10 or 200 <= code <= 299:
        return GraphPermissionError(
            "권한이 부족합니다. 토큰에 instagram_basic, instagram_manage_comments 권한이 있고 "
            f"인스타그램 계정이 할당됐는지 확인하세요. (오류 코드 {code})"
        )
    elif code in (4, 17, 32, 341, 613):
        reason = "요청 한도를 넘었습니다. 시간을 두고 다시 시도하세요."
    elif code in (1, 2):
        reason = "Graph API에 일시적인 문제가 있습니다. 잠시 뒤 다시 시도하세요."
    else:
        reason = "Graph API가 요청을 거절했습니다."
    return GraphApiError(f"{reason} (오류 코드 {code})")


def _get(token: str, path: str, **params: str | int) -> dict[str, Any]:
    """GET 요청 하나. 토큰을 지운 JSON 응답을 돌려준다."""
    status, body = _send(f"{API_URL}/{path}?{urlencode(params | {'access_token': token})}")
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if isinstance(data, dict) and "error" in data:
        raise _api_error(status, data["error"])
    if status != 200:
        raise _api_error(status, None)
    if not isinstance(data, dict):
        raise GraphApiError(BAD_RESPONSE)
    return redact(data, token)


def _items(page: dict[str, Any]) -> list[dict[str, Any]]:
    """응답의 data 목록. 항목마다 올바른 id가 있어야 한다."""
    items = page.get("data")
    if not isinstance(items, list) or not all(
        isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and _ID.fullmatch(item["id"])
        for item in items
    ):
        raise GraphApiError(BAD_RESPONSE)
    return items


def find_account(token: str) -> Account:
    """토큰에 할당된 인스타그램 계정을 찾는다. 정확히 하나여야 한다."""
    page = _get(token, "me/assigned_instagram_accounts", fields="id,username")
    accounts = _items(page)
    if not accounts:
        raise GraphApiError(
            "토큰에 할당된 인스타그램 계정이 없습니다. "
            "Meta 비즈니스 설정에서 시스템 사용자에게 계정을 할당했는지 확인하세요."
        )
    if len(accounts) > 1:
        raise GraphApiError(
            f"토큰에 인스타그램 계정이 {len(accounts)}개 할당돼 있습니다. "
            "이 프로그램은 내 계정 하나만 다루므로 하나만 할당하세요."
        )
    return Account(accounts[0]["id"], accounts[0].get("username"))


def get_account(token: str, account_id: str) -> dict[str, Any]:
    """계정 정보 응답."""
    account = _get(token, quote(account_id, safe=""), fields=ACCOUNT_FIELDS)
    if not isinstance(account.get("username"), str):
        raise GraphApiError(BAD_RESPONSE)
    return account


def _get_pages(
    token: str, path: str, params: dict[str, str | int], *, cursor_only: bool = False
) -> list[dict[str, Any]]:
    """목록 응답을 마지막 페이지까지 받는다. params에 after가 있으면 그 다음부터 받는다.

    next 주소를 그대로 열지 않고 커서만 꺼내 쓴다. 토큰을 응답이 준 주소로 보내지 않기
    위해서다. next가 없으면 마지막 페이지다.
    cursor_only: next 없이 커서만 주는 목록. next가 없어도 after로 이어서 받고,
    data가 비었거나 after가 없거나 이미 쓴 커서면 끝낸다.
    """
    params = dict(params)
    pages: list[dict[str, Any]] = []
    seen = {params["after"]} if "after" in params else set()
    while True:
        page = _get(token, path, **params)
        items = _items(page)
        pages.append(page)
        paging = page.get("paging") or {}
        after = (paging.get("cursors") or {}).get("after")
        is_new = isinstance(after, str) and after != "" and after not in seen
        if not paging.get("next") and not (cursor_only and items and is_new):
            return pages
        if not is_new:  # 같은 곳을 맴돌지 않게 한다
            raise GraphApiError(BAD_RESPONSE)
        seen.add(after)
        params["after"] = after


def get_media_pages(token: str, account_id: str) -> list[dict[str, Any]]:
    """내 게시물 응답 전체."""
    path = f"{quote(account_id, safe='')}/media"
    return _get_pages(token, path, {"fields": MEDIA_FIELDS, "limit": PAGE_SIZE})


def get_comment_pages(token: str, media_id: str) -> list[dict[str, Any]]:
    """게시물 하나의 최상위 댓글 응답 전체. 답글은 댓글마다 replies에 들어 있다."""
    path = f"{quote(media_id, safe='')}/comments"
    return _get_pages(token, path, {"fields": COMMENT_FIELDS, "limit": COMMENT_PAGE_SIZE})


def get_more_reply_pages(token: str, comment: dict[str, Any]) -> list[dict[str, Any]]:
    """댓글 응답의 replies에 다 들어오지 못한 나머지 답글 응답. 더 없으면 빈 목록."""
    replies = comment.get("replies")
    if replies is None:
        return []
    if not isinstance(replies, dict):
        raise GraphApiError(BAD_RESPONSE)
    _items(replies)
    paging = replies.get("paging") or {}
    if not paging.get("next"):
        return []
    after = (paging.get("cursors") or {}).get("after")
    if not isinstance(after, str) or not after:
        raise GraphApiError(BAD_RESPONSE)
    path = f"{quote(comment['id'], safe='')}/replies"
    return _get_pages(
        token, path, {"fields": REPLY_FIELDS, "limit": COMMENT_PAGE_SIZE, "after": after}
    )


def get_tag_pages(token: str, account_id: str) -> list[dict[str, Any]]:
    """나를 태그한 게시물 응답 전체. 문서에 따르면 next 없이 커서만 온다."""
    path = f"{quote(account_id, safe='')}/tags"
    return _get_pages(token, path, {"fields": TAG_FIELDS}, cursor_only=True)
