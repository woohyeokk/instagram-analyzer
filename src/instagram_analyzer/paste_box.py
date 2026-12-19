"""붙여넣은 내용의 HTML과 글자를 함께 받는 칸(st.components.v2).

사용자가 칸에서 Ctrl+V 했을 때의 paste 이벤트만 읽는다. 클립보드를 스스로 읽지 않고,
받은 HTML을 화면에 넣지도 않는다.
"""

from dataclasses import dataclass, field

import streamlit as st

from instagram_analyzer.likes_paste import MAX_PASTE_CHARS, TOO_LARGE, LikesPasteError

_HTML = """
<div id="box" contenteditable="true" role="textbox" spellcheck="false"
     aria-label="좋아요 목록 붙여넣기 칸"></div>
"""

_CSS = """
#box {
    box-sizing: border-box;
    padding: 2.2rem 1rem;
    border: 2px dashed var(--st-border-color);
    border-radius: var(--st-base-radius);
    background: var(--st-secondary-background-color);
    color: var(--st-text-color);
    font-family: var(--st-font);
    text-align: center;
    cursor: pointer;
    caret-color: transparent;
}
#box:focus { outline: none; border-color: var(--st-primary-color); }
#box::before { content: "여기를 누르고 Ctrl+V"; }
#box:focus::before { content: "Ctrl+V를 누르세요"; }
"""

_JS = """
export default function(component) {
    const { data, parentElement, setTriggerValue } = component;
    const box = parentElement.querySelector("#box");
    box.onpaste = (event) => {
        event.preventDefault();
        event.stopPropagation();
        const html = event.clipboardData.getData("text/html");
        const text = event.clipboardData.getData("text/plain");
        const tooLarge = Math.max(html.length, text.length) > data.limit;
        setTriggerValue("pasted", tooLarge ? { too_large: true } : { html, text });
    };
    // 붙여넣기 전용이라 글자 입력과 끌어다 놓기는 막는다.
    box.onbeforeinput = (event) => event.preventDefault();
    box.ondrop = (event) => event.preventDefault();
}
"""

_component = st.components.v2.component("likes_paste_box", html=_HTML, css=_CSS, js=_JS)


@dataclass(frozen=True)
class Pasted:
    html: str = field(repr=False)
    text: str = field(repr=False)


def paste_box(key: str) -> Pasted | None:
    """칸을 그리고, 방금 붙여넣은 내용이 있으면 한 번만 돌려준다."""
    value = _component(
        key=key, data={"limit": MAX_PASTE_CHARS}, on_pasted_change=lambda: None
    ).pasted
    if not value:
        return None
    if value.get("too_large"):
        raise LikesPasteError(TOO_LARGE)
    return Pasted(value.get("html") or "", value.get("text") or "")
