"""랭킹 가중치와 제외 목록. 계정 데이터 폴더의 ranking.json에 둔다(docs/ranking-design.md)."""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from instagram_analyzer.likes_paste import USERNAME
from instagram_analyzer.ranking import DEFAULT_WEIGHTS

MAX_WEIGHT = 10


class RankingSettingsError(Exception):
    """설정 파일이나 입력한 아이디가 잘못됐을 때 발생한다."""


@dataclass(frozen=True)
class RankingSettings:
    weights: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    excluded: list[str] = field(default_factory=list)  # 소문자, 넣은 순서


def settings_path(data_dir: Path) -> Path:
    return data_dir / "ranking.json"


def clean_username(text: str) -> str:
    name = text.strip().removeprefix("@").lower()
    if not USERNAME.fullmatch(name):
        raise RankingSettingsError(
            "아이디는 영문, 숫자, 점, 밑줄로 된 30자 이하여야 합니다."
        )
    return name


def _check(weights: dict, excluded: list) -> None:
    if weights.keys() != DEFAULT_WEIGHTS.keys() or not all(
        type(value) is int and 0 <= value <= MAX_WEIGHT for value in weights.values()
    ):
        raise ValueError
    if not isinstance(excluded, list) or not all(
        isinstance(name, str) and USERNAME.fullmatch(name) for name in excluded
    ):
        raise ValueError


def load_settings(data_dir: Path) -> RankingSettings:
    """저장된 설정. 파일이 없으면 기본값."""
    try:
        settings = RankingSettings(
            **json.loads(settings_path(data_dir).read_text(encoding="utf-8"))
        )
        _check(settings.weights, settings.excluded)
    except FileNotFoundError:
        return RankingSettings()
    except (ValueError, TypeError, AttributeError):
        raise RankingSettingsError("랭킹 설정 파일(ranking.json)을 읽을 수 없습니다.") from None
    return settings


def save_settings(data_dir: Path, settings: RankingSettings) -> None:
    path = settings_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    try:
        temp.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
        temp.replace(path)  # 쓰다가 멈춰도 기존 파일이 깨지지 않게 바꿔 넣는다
    finally:
        temp.unlink(missing_ok=True)
