"""화면 진입점. 페이지는 screens/의 파일로 나누고 여기에는 목록만 둔다.

실행: run_app.bat 또는 python -m streamlit run app.py
"""

import sys
from pathlib import Path

import streamlit as st

SRC = str(Path(__file__).resolve().parent / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

st.set_page_config(page_title="인스타그램 팔로우·교류 분석", layout="wide")

# 새 화면(랭킹·지표)은 screens/에 파일을 만들고 여기에 한 줄을 더한다.
PAGES = [
    st.Page(
        "screens/relations.py",
        title="관계",
        icon=":material/group:",
        url_path="relations",
        default=True,
    ),
    st.Page(
        "screens/imports.py",
        title="가져오기",
        icon=":material/upload_file:",
        url_path="imports",
    ),
    st.Page(
        "screens/likes.py",
        title="좋아요 붙여넣기",
        icon=":material/favorite:",
        url_path="likes",
    ),
    st.Page(
        "screens/settings.py",
        title="설정",
        icon=":material/settings:",
        url_path="settings",
    ),
]

st.navigation(PAGES, expanded=True).run()
