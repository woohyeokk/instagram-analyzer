"""Graph API를 가짜로 바꾼 뒤 앱을 띄운다. 캡처(make_captures.py)에서만 쓴다.

환경 변수 FAKE_TODAY(YYYY-MM-DD)가 있으면 화면의 "오늘"을 그 날짜로, "지금"을 그날 21:05로 고정한다.

사용법: python tests/fixtures/run_fake_app.py <streamlit run 옵션...>
"""

import os
import sys
from datetime import datetime, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from streamlit.web import cli  # noqa: E402

from instagram_analyzer import graph_api, kst  # noqa: E402
from tests.fixtures.graph_api import FakeGraph  # noqa: E402

if __name__ == "__main__":
    graph_api._send = FakeGraph().send
    if fixed := os.environ.get("FAKE_TODAY"):
        fixed_now = datetime.combine(datetime.fromisoformat(fixed), time(21, 5), kst.KST)
        kst.now = lambda: fixed_now  # kst.today()도 이 값을 쓴다
    sys.argv = ["streamlit", "run", str(ROOT / "app.py"), *sys.argv[1:]]
    sys.exit(cli.main())
