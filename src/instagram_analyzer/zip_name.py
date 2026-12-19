"""내보내기 ZIP 파일 이름에서 날짜와 계정 아이디를 읽는다.

이름 형식: instagram-<아이디>-YYYY-MM-DD-<임의 문자>.zip
"""

import re

ZIP_NAME = re.compile(
    r"instagram-(?P<username>[^-]+)-(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})-.+\.zip",
    re.IGNORECASE,
)
_USERNAME = re.compile(r"[A-Za-z0-9._]+")


def zip_username(name: str) -> str | None:
    """파일 이름에 적힌 계정 아이디. 형식이 다르면 None."""
    match = ZIP_NAME.fullmatch(name)
    if match and _USERNAME.fullmatch(match["username"]):
        return match["username"].lower()
    return None
