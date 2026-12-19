"""데이터 폴더 위치를 정한다. 지금 보고 있는 계정의 폴더는 account_session에서 정한다."""

import os
from pathlib import Path

DATA_DIR_ENV = "INSTAGRAM_ANALYZER_DATA_DIR"  # 이 폴더 하나만 쓴다. 계정 전환 없음
DATA_ROOT_ENV = "INSTAGRAM_ANALYZER_DATA_ROOT"  # data/ 대신 쓸 폴더. 계정 전환 있음
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def _from_env(name: str) -> Path | None:
    custom = os.environ.get(name, "").strip()
    return Path(custom).resolve() if custom else None


def fixed_data_dir() -> Path | None:
    """환경 변수로 폴더 하나를 정했으면 그 폴더(테스트·캡처용)."""
    return _from_env(DATA_DIR_ENV)


def data_dir() -> Path:
    """명령에서 쓰는 폴더. 기본은 저장소의 data/."""
    return fixed_data_dir() or DEFAULT_DATA_DIR


def data_root() -> Path:
    """모든 계정의 데이터가 들어 있는 폴더. 기본은 저장소의 data/."""
    return _from_env(DATA_ROOT_ENV) or DEFAULT_DATA_DIR
