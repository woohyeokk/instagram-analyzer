"""화면 진입점. 페이지는 screens/의 파일로 나누고 여기에는 목록과 사이드바만 둔다.

실행: run_app.bat 또는 python -m streamlit run app.py
"""

import sys
from pathlib import Path

import streamlit as st

SRC = str(Path(__file__).resolve().parent / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from instagram_analyzer.account_menu import escape_markdown, show_account_menu  # noqa: E402
from instagram_analyzer.account_session import GO_TO, current_account  # noqa: E402
from instagram_analyzer.settings import fixed_data_dir  # noqa: E402

st.set_page_config(
    page_title="인스타그램 팔로우·교류 분석",
    layout="wide",
    # toolbarMode가 minimal이면 앱이 정한 항목이 하나는 있어야 ⋮ 메뉴(테마 선택)가 나온다.
    menu_items={"About": "인스타그램 팔로우·교류 분석"},
)
# 메뉴를 나오게 하려고 넣은 About 항목과 그 위의 구분선은 숨겨 테마 선택만 남긴다.
st.html(
    """<style>
    [data-testid="stMainMenuItem-about"], [data-testid="stMainMenuDivider"] { display: none; }
    </style>"""
)

RELATIONS = st.Page(
    "screens/relations.py",
    title="관계",
    icon=":material/group:",
    url_path="relations",
    default=True,
)
LIKES = st.Page(
    "screens/likes.py",
    title="좋아요 붙여넣기",
    icon=":material/favorite:",
    url_path="likes",
)
RANKING = st.Page(
    "screens/ranking.py",
    title="랭킹",
    icon=":material/leaderboard:",
    url_path="ranking",
)
TOKEN_PAGES = (RANKING, LIKES)  # 토큰이 있는 계정에만 보이는 화면
# 새 화면은 screens/에 파일을 만들고 여기에 한 줄을 더한다.
PAGES = [
    RELATIONS,
    RANKING,
    st.Page(
        "screens/metrics.py",
        title="지표",
        icon=":material/monitoring:",
        url_path="metrics",
    ),
    st.Page(
        "screens/imports.py",
        title="가져오기",
        icon=":material/upload_file:",
        url_path="imports",
    ),
    LIKES,
    st.Page(
        "screens/settings.py",
        title="설정",
        icon=":material/settings:",
        url_path="settings",
    ),
]

# 기본 메뉴는 항상 사이드바 맨 위에 그려지므로 숨기고, 계정 메뉴 아래에 링크를 직접 둔다.
page = st.navigation(PAGES, position="hidden")
account = current_account()
if go_to := st.session_state.pop(GO_TO, None):
    st.switch_page(go_to)
if not account.has_token and page.url_path in [item.url_path for item in TOKEN_PAGES]:
    st.switch_page(RELATIONS)  # 랭킹이나 좋아요 화면을 보다가 토큰이 없는 계정으로 바꾼 때

with st.sidebar:
    if fixed_data_dir() is None:
        show_account_menu(account)
    for item in PAGES:
        if account.has_token or item not in TOKEN_PAGES:
            st.page_link(item)

if account.mismatched:
    st.warning(
        f"이 폴더의 ZIP은 @{escape_markdown(account.zip_username)}, Graph API 토큰은 "
        f"@{escape_markdown(account.token_username)} 계정입니다. 두 계정의 기록이 섞이지 않게 "
        "설정 화면에서 토큰을 확인하세요."
    )
page.run()
