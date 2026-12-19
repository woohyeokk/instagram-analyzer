"""저장된 UTC 시각을 화면에 보일 한국 시간으로 바꾼다. DB 값은 바꾸지 않는다."""

from datetime import UTC, date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def now() -> datetime:
    """지금(한국 시간)."""
    return datetime.now(KST)


def today() -> date:
    """오늘(한국 날짜)."""
    return now().date()


def to_kst(stored: str) -> datetime:
    time = datetime.fromisoformat(stored)
    if time.tzinfo is None:  # 저장 규칙이 UTC다(docs/db-design.md)
        time = time.replace(tzinfo=UTC)
    return time.astimezone(KST)


def kst_date(stored: str | None) -> date | None:
    """UTC ISO 8601 문자열 → 한국 날짜. 시각이 없으면 None."""
    return to_kst(stored).date() if stored else None


def format_kst(stored: str | None, *, seconds: bool = False) -> str:
    """UTC ISO 8601 문자열 → "YYYY-MM-DD HH:MM"(한국 시간). 시각이 없으면 빈칸."""
    if not stored:
        return ""
    return to_kst(stored).strftime("%Y-%m-%d %H:%M" + ":%S" * seconds)
