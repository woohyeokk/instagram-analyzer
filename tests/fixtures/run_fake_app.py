"""Graph API를 가짜로 바꾼 뒤 앱을 띄운다. 캡처(make_captures.py)에서만 쓴다.

사용법: python tests/fixtures/run_fake_app.py <streamlit run 옵션...>
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from streamlit.web import cli  # noqa: E402

from instagram_analyzer import graph_api  # noqa: E402
from tests.fixtures.graph_api import FakeGraph  # noqa: E402

if __name__ == "__main__":
    graph_api._send = FakeGraph().send
    sys.argv = ["streamlit", "run", str(ROOT / "app.py"), *sys.argv[1:]]
    sys.exit(cli.main())
