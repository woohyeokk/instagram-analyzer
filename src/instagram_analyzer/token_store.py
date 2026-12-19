"""Graph API 토큰을 data/secrets/graph_api.json에 저장하고 읽고 지운다.

토큰은 이 파일에만 둔다. 화면·로그·오류 메시지에 내보내지 않는다(docs/api-design.md).
"""

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from instagram_analyzer.graph_api import find_account


class TokenError(Exception):
    """토큰 입력이나 토큰 파일이 잘못됐을 때 발생한다. 메시지에 토큰을 넣지 않는다."""


@dataclass(frozen=True)
class StoredToken:
    token: str = field(repr=False)  # 객체를 출력해도 토큰이 보이지 않게 한다
    saved_at: str  # UTC ISO 8601
    account_id: str
    username: str | None


def token_path(data_dir: Path) -> Path:
    return data_dir / "secrets" / "graph_api.json"


def load_token(data_dir: Path) -> StoredToken | None:
    """저장된 토큰. 파일이 없으면 None."""
    try:
        content = json.loads(token_path(data_dir).read_text(encoding="utf-8"))
        stored = StoredToken(**content)
        datetime.fromisoformat(stored.saved_at)
        if not (stored.token and isinstance(stored.token, str) and stored.account_id):
            raise ValueError
    except FileNotFoundError:
        return None
    except (ValueError, TypeError):
        # from None: JSON 오류 객체는 파일 내용(토큰)을 들고 있다.
        raise TokenError(
            "토큰 파일을 읽을 수 없습니다. 설정 화면에서 토큰을 다시 저장하세요."
        ) from None
    return stored


def connect_token(data_dir: Path, raw_token: str, now: datetime) -> StoredToken:
    """연결을 확인하고, 계정을 찾았을 때만 저장한다. 실패하면 기존 파일은 그대로다."""
    token = raw_token.strip()
    if not token:
        raise TokenError("토큰을 입력하세요.")
    if not token.isascii() or not token.isprintable() or " " in token:
        raise TokenError("토큰에 쓸 수 없는 글자가 있습니다. 토큰만 다시 복사해 넣으세요.")
    account = find_account(token)
    stored = StoredToken(
        token,
        now.astimezone(UTC).isoformat(timespec="seconds"),
        account.id,
        account.username,
    )
    path = token_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 쓰다가 멈춰도 기존 파일이 깨지지 않게 옆에 쓴 뒤 바꿔 넣는다.
    temp = path.with_suffix(".tmp")
    try:
        temp.write_text(json.dumps(asdict(stored), indent=2), encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return stored


def delete_token(data_dir: Path) -> None:
    token_path(data_dir).unlink(missing_ok=True)
