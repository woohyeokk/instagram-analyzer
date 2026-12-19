"""사이드바 맨 위의 계정 메뉴. 프로필 사진 대신 첫 글자가 든 동그라미를 CSS로 그린다."""

import re

import streamlit as st

from instagram_analyzer.account_session import ERROR, MENU, add, choose, other_accounts
from instagram_analyzer.accounts import NEW_ACCOUNT, Account

_STYLE = """
.st-key-account_menu [data-testid="stPopoverButton"],
[class*="st-key-choose_"] button { justify-content: flex-start; text-align: left; }
.st-key-account_menu [data-testid="stPopoverButton"]::before,
[class*="st-key-choose_"] button::before {
    flex: none; width: 2.25rem; height: 2.25rem; margin-right: 0.6rem; border-radius: 50%;
    display: inline-flex; align-items: center; justify-content: center;
    color: white; font-weight: 700;
}
[class*="st-key-choose_"] button > div { width: auto; }
.st-key-account_menu [data-testid="stPopoverButton"] > div {
    flex: 1; display: flex; justify-content: flex-start; }
.st-key-account_menu [data-testid="stPopoverButton"] > div > :first-child {
    flex: 1; justify-content: flex-start; }
.st-key-account_menu p, [class*="st-key-choose_"] p { overflow-wrap: anywhere; line-height: 1.35; }
"""


def escape_markdown(text: str) -> str:
    return re.sub(r"([^0-9A-Za-z])", r"\\\1", text)  # 밑줄 등이 서식이 되지 않게


def _label(account: Account) -> str:
    name = escape_markdown(account.username) if account.username else NEW_ACCOUNT
    return f"**{name}**  \n:small[{account.description}]"


def _circle(selector: str, account: Account) -> str:
    # 아이디의 첫 글자만 CSS에 넣는다. 글자나 숫자가 아니면 넣지 않는다.
    first = (account.username or "+")[0].upper()
    letter = first if first.isalnum() else "#" if account.username else "+"
    return (
        f'{selector}::before {{ content: "{letter}"; '
        f"background: hsl({account.hue} 60% 35%); }}"
    )


def show_account_menu(current: Account) -> None:
    others = other_accounts()
    circles = [_circle('.st-key-account_menu [data-testid="stPopoverButton"]', current)]
    circles += [_circle(f".st-key-choose_{a.id} button", a) for a in others]
    st.html(f"<style>{_STYLE}{' '.join(circles)}</style>")
    with st.popover(_label(current), key=MENU, on_change="rerun", width="stretch"):
        for account in others:
            st.button(
                _label(account),
                key=f"choose_{account.id}",
                type="tertiary",
                width="stretch",
                on_click=choose,
                args=(account.id,),
            )
        st.button(
            "계정 추가", key="add_account", icon=":material/add:", width="stretch", on_click=add
        )
    if error := st.session_state.pop(ERROR, None):
        st.error(error)
