"""데이터 폴더 위치를 정한다."""

import os
from pathlib import Path

DATA_DIR_ENV = "INSTAGRAM_ANALYZER_DATA_DIR"
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def data_dir() -> Path:
    """기본은 저장소의 data/. 환경 변수가 있으면 그 폴더(테스트·캡처용)."""
    custom = os.environ.get(DATA_DIR_ENV, "").strip()
    return Path(custom).resolve() if custom else DEFAULT_DATA_DIR


def db_path() -> Path:
    return data_dir() / "app.db"
