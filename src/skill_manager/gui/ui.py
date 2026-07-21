"""Shared visual language for the Streamlit application.

The GUI intentionally keeps interactive controls native to Streamlit.  This module
only adds a project theme and small, escaped presentation helpers so visual polish
does not weaken widget accessibility or expose user-provided skill content as HTML.
"""

from __future__ import annotations

from html import escape
from typing import Literal

import streamlit as st

StatusTone = Literal["neutral", "info", "success", "warning", "danger"]


_GLOBAL_CSS = r"""
<style>
:root {
    --sm-canvas: #080b0d;
    --sm-panel: #101619;
    --sm-panel-raised: #151d21;
    --sm-panel-soft: #0d1215;
    --sm-line: #263238;
    --sm-line-strong: #3a484e;
    --sm-text: #eeece4;
    --sm-muted: #8f9da0;
    --sm-amber: #f0b44d;
    --sm-amber-deep: #b86b18;
    --sm-cyan: #69c7d0;
    --sm-green: #57c88d;
    --sm-red: #ef7272;
    --sm-shadow: 0 22px 60px rgba(0, 0, 0, .28);
    --sm-display: "Bahnschrift", "Aptos Display", "Microsoft YaHei UI", sans-serif;
    --sm-body: "Microsoft YaHei UI", "Noto Sans CJK SC", "Source Sans 3", sans-serif;
    --sm-mono: "Cascadia Code", "JetBrains Mono", "Source Code Pro", monospace;
}

html, body, [class*="css"] {
    font-family: var(--sm-body);
}

.stApp,
[data-testid="stAppViewContainer"] {
    color: var(--sm-text);
    background-color: var(--sm-canvas);
    background-image:
        radial-gradient(circle at 76% -12%, rgba(105, 199, 208, .09), transparent 32rem),
        radial-gradient(circle at 14% 14%, rgba(240, 180, 77, .06), transparent 24rem),
        linear-gradient(rgba(105, 199, 208, .026) 1px, transparent 1px),
        linear-gradient(90deg, rgba(105, 199, 208, .026) 1px, transparent 1px);
    background-size: auto, auto, 32px 32px, 32px 32px;
}

[data-testid="stHeader"] {
    background: rgba(8, 11, 13, .72);
    backdrop-filter: blur(14px);
    border-bottom: 1px solid rgba(58, 72, 78, .45);
}

.block-container {
    max-width: 1480px;
    padding: 2.2rem 3rem 5rem;
}

h1, h2, h3, h4,
[data-testid="stMetricLabel"],
[data-testid="stMetricValue"] {
    font-family: var(--sm-display);
    letter-spacing: -.015em;
}

h1, h2, h3 {
    color: var(--sm-text);
}

p, label, [data-testid="stCaptionContainer"] {
    color: var(--sm-muted);
}

a {
    color: var(--sm-cyan) !important;
}

/* Sidebar / navigation */
[data-testid="stSidebar"] {
    background:
        linear-gradient(180deg, rgba(17, 23, 26, .98), rgba(9, 13, 15, .99)),
        var(--sm-panel);
    border-right: 1px solid var(--sm-line);
}

[data-testid="stSidebar"] > div:first-child {
    padding-top: .8rem;
}

[data-testid="stSidebarNav"] {
    padding-top: .55rem;
}

[data-testid="stSidebarNav"] a {
    min-height: 2.75rem;
    margin: .18rem .55rem;
    border: 1px solid transparent;
    border-radius: 8px;
    color: #aab5b7 !important;
    transition: color .18s ease, border-color .18s ease, background .18s ease,
        transform .18s ease;
}

[data-testid="stSidebarNav"] a:hover {
    color: var(--sm-text) !important;
    border-color: var(--sm-line);
    background: rgba(105, 199, 208, .055);
    transform: translateX(2px);
}

[data-testid="stSidebarNav"] a[aria-current="page"] {
    color: #fff5dd !important;
    border-color: rgba(240, 180, 77, .34);
    background: linear-gradient(90deg, rgba(184, 107, 24, .24), rgba(184, 107, 24, .04));
    box-shadow: inset 3px 0 0 var(--sm-amber);
}

.sm-brand {
    position: relative;
    margin: .15rem .15rem 1.2rem;
    padding: 1rem 1rem .9rem 1.15rem;
    overflow: hidden;
    border: 1px solid var(--sm-line);
    background: linear-gradient(135deg, rgba(240, 180, 77, .08), rgba(105, 199, 208, .025));
    box-shadow: 0 14px 34px rgba(0, 0, 0, .22);
}

.sm-brand::after {
    content: "";
    position: absolute;
    inset: 0 auto 0 0;
    width: 3px;
    background: var(--sm-amber);
    box-shadow: 0 0 18px rgba(240, 180, 77, .55);
}

.sm-brand__mark {
    display: inline-grid;
    width: 2.1rem;
    height: 2.1rem;
    place-items: center;
    margin-bottom: .8rem;
    border: 1px solid rgba(240, 180, 77, .55);
    color: var(--sm-amber);
    font: 700 .72rem/1 var(--sm-mono);
    letter-spacing: .08em;
    background: rgba(240, 180, 77, .07);
}

.sm-brand__name {
    color: var(--sm-text);
    font: 700 1.08rem/1.1 var(--sm-display);
    letter-spacing: .02em;
}

.sm-brand__sub {
    margin-top: .34rem;
    color: var(--sm-muted);
    font-size: .74rem;
    letter-spacing: .05em;
}

.sm-sidebar-meta {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: .45rem;
    margin: .25rem .15rem .95rem;
}

.sm-sidebar-meta__item {
    padding: .65rem .72rem;
    border: 1px solid var(--sm-line);
    background: rgba(8, 11, 13, .55);
}

.sm-sidebar-meta__value {
    color: var(--sm-text);
    font: 650 .92rem/1 var(--sm-display);
    font-variant-numeric: tabular-nums;
}

.sm-sidebar-meta__label {
    margin-top: .28rem;
    color: #718084;
    font-size: .66rem;
    letter-spacing: .08em;
    text-transform: uppercase;
}

/* Page identity */
.sm-page-head {
    position: relative;
    display: flex;
    align-items: flex-end;
    justify-content: space-between;
    gap: 1.5rem;
    min-height: 9.2rem;
    margin: -.25rem 0 1.65rem;
    padding: 1.55rem 1.7rem 1.45rem 2rem;
    overflow: hidden;
    border: 1px solid var(--sm-line);
    background:
        linear-gradient(112deg, rgba(21, 29, 33, .97) 0 58%, rgba(12, 18, 21, .88)),
        var(--sm-panel);
    box-shadow: var(--sm-shadow);
    animation: sm-rise .42s cubic-bezier(.2, .8, .2, 1) both;
}

.sm-page-head::before {
    content: "";
    position: absolute;
    inset: 0 auto 0 0;
    width: 4px;
    background: var(--sm-amber);
    box-shadow: 0 0 24px rgba(240, 180, 77, .5);
}

.sm-page-head::after {
    content: "";
    position: absolute;
    right: -5rem;
    top: -7rem;
    width: 17rem;
    height: 17rem;
    border: 1px solid rgba(105, 199, 208, .13);
    transform: rotate(45deg);
}

.sm-page-head__copy { position: relative; z-index: 1; max-width: 52rem; }

.sm-eyebrow {
    margin-bottom: .65rem;
    color: var(--sm-amber);
    font: 600 .69rem/1 var(--sm-mono);
    letter-spacing: .16em;
    text-transform: uppercase;
}

.sm-page-head h1 {
    margin: 0;
    color: var(--sm-text);
    font: 680 clamp(1.65rem, 3vw, 2.65rem)/1.04 var(--sm-display);
    letter-spacing: -.035em;
}

.sm-page-head p {
    max-width: 48rem;
    margin: .72rem 0 0;
    color: #a9b3b5;
    font-size: .92rem;
    line-height: 1.65;
}

.sm-page-head__aside { position: relative; z-index: 1; flex: 0 0 auto; }

.sm-badge {
    display: inline-flex;
    align-items: center;
    gap: .42rem;
    min-height: 1.75rem;
    padding: .28rem .62rem;
    border: 1px solid var(--sm-line-strong);
    color: #c3ccce;
    background: rgba(8, 11, 13, .72);
    font: 600 .68rem/1 var(--sm-mono);
    letter-spacing: .06em;
    white-space: nowrap;
}

.sm-badge::before {
    content: "";
    width: .42rem;
    height: .42rem;
    border-radius: 50%;
    background: #77868a;
}

.sm-badge--info { border-color: rgba(105, 199, 208, .42); color: #a9e1e6; }
.sm-badge--info::before { background: var(--sm-cyan); }
.sm-badge--success { border-color: rgba(87, 200, 141, .42); color: #a5e4c3; }
.sm-badge--success::before { background: var(--sm-green); box-shadow: 0 0 10px rgba(87, 200, 141, .7); animation: sm-pulse 2.2s ease-in-out infinite; }
.sm-badge--warning { border-color: rgba(240, 180, 77, .46); color: #f4cf8d; }
.sm-badge--warning::before { background: var(--sm-amber); }
.sm-badge--danger { border-color: rgba(239, 114, 114, .44); color: #f3aaaa; }
.sm-badge--danger::before { background: var(--sm-red); }

.sm-section-label {
    display: flex;
    align-items: center;
    gap: .65rem;
    margin: 1.8rem 0 .75rem;
    color: var(--sm-text);
    font: 650 .98rem/1.2 var(--sm-display);
}

.sm-section-label::before {
    content: "";
    width: 1.65rem;
    height: 2px;
    background: var(--sm-amber);
}

.sm-empty {
    position: relative;
    margin: .7rem 0 1.3rem;
    padding: 2rem 2rem 1.85rem;
    border: 1px dashed var(--sm-line-strong);
    background: linear-gradient(135deg, rgba(105, 199, 208, .045), rgba(240, 180, 77, .025));
}

.sm-empty__code { color: var(--sm-cyan); font: 600 .66rem/1 var(--sm-mono); letter-spacing: .14em; }
.sm-empty h3 { margin: .7rem 0 .35rem; font: 650 1.2rem/1.2 var(--sm-display); }
.sm-empty p { max-width: 46rem; margin: 0; color: var(--sm-muted); line-height: 1.65; }

.sm-flow {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 1px;
    margin: .4rem 0 1.25rem;
    border: 1px solid var(--sm-line);
    background: var(--sm-line);
}

.sm-flow__step { position: relative; padding: .8rem 1rem; background: var(--sm-panel-soft); }
.sm-flow__num { color: var(--sm-amber); font: 600 .66rem/1 var(--sm-mono); }
.sm-flow__label { margin-top: .3rem; color: #bcc5c7; font-size: .79rem; }

.sm-inline-note {
    margin: .4rem 0 1rem;
    padding: .78rem .9rem;
    border-left: 2px solid var(--sm-cyan);
    color: #aab7b9;
    background: rgba(105, 199, 208, .045);
    font-size: .82rem;
    line-height: 1.55;
}

/* Native component refinements */
[data-testid="stMetric"] {
    min-height: 7.15rem;
    padding: 1rem 1.05rem;
    border: 1px solid var(--sm-line);
    border-top-color: rgba(240, 180, 77, .48);
    background: linear-gradient(155deg, rgba(21, 29, 33, .94), rgba(13, 18, 21, .94));
    box-shadow: 0 14px 32px rgba(0, 0, 0, .18);
    transition: border-color .18s ease, transform .18s ease, box-shadow .18s ease;
}

[data-testid="stMetric"]:hover {
    transform: translateY(-2px);
    border-color: var(--sm-line-strong);
    box-shadow: 0 18px 38px rgba(0, 0, 0, .25);
}

[data-testid="stMetricLabel"] { color: #8e9c9f; font-size: .76rem; letter-spacing: .04em; }
[data-testid="stMetricValue"] { color: var(--sm-text); font-variant-numeric: tabular-nums; }

[data-testid="stVerticalBlockBorderWrapper"] {
    border-color: var(--sm-line) !important;
    background: rgba(13, 18, 21, .72);
    box-shadow: 0 14px 34px rgba(0, 0, 0, .16);
}

[data-testid="stButton"] button,
[data-testid="stDownloadButton"] button {
    min-height: 2.55rem;
    border-color: var(--sm-line-strong);
    border-radius: 6px;
    color: #d8dedf;
    background: #141b1f;
    font-family: var(--sm-display);
    font-weight: 600;
    letter-spacing: .01em;
    transition: transform .16s ease, border-color .16s ease, background .16s ease,
        box-shadow .16s ease;
}

[data-testid="stButton"] button:hover,
[data-testid="stDownloadButton"] button:hover {
    transform: translateY(-1px);
    border-color: rgba(240, 180, 77, .62);
    color: #fff7e7;
    background: #1a2226;
    box-shadow: 0 8px 22px rgba(0, 0, 0, .22);
}

[data-testid="stButton"] button[kind="primary"] {
    border-color: #cf8228;
    color: #fff;
    background: linear-gradient(135deg, #c27620, #9f5410);
    box-shadow: 0 9px 25px rgba(184, 107, 24, .2);
}

[data-testid="stButton"] button:focus-visible,
[data-testid="stDownloadButton"] button:focus-visible,
input:focus-visible,
[role="combobox"]:focus-visible {
    outline: 2px solid var(--sm-cyan) !important;
    outline-offset: 2px;
}

[data-baseweb="input"] > div,
[data-baseweb="select"] > div,
[data-testid="stNumberInput"] > div > div,
[data-testid="stFileUploaderDropzone"] {
    border-color: var(--sm-line-strong) !important;
    border-radius: 6px !important;
    background: rgba(12, 17, 20, .9) !important;
}

[data-testid="stFileUploaderDropzone"] {
    min-height: 8rem;
    border-style: dashed !important;
}

[data-testid="stDataFrame"],
[data-testid="stTable"] {
    overflow: hidden;
    border: 1px solid var(--sm-line);
    border-radius: 6px;
    background: rgba(12, 17, 20, .88);
    box-shadow: 0 14px 32px rgba(0, 0, 0, .16);
}

[data-baseweb="tab-list"] {
    gap: .35rem;
    padding: .25rem;
    border: 1px solid var(--sm-line);
    background: rgba(12, 17, 20, .72);
}

[data-baseweb="tab"] {
    min-height: 2.65rem;
    border-radius: 4px;
    color: var(--sm-muted);
    font-family: var(--sm-display);
}

[aria-selected="true"][data-baseweb="tab"] {
    color: #fff2d8;
    background: rgba(184, 107, 24, .15);
}

[data-testid="stExpander"] {
    border-color: var(--sm-line);
    border-radius: 6px;
    background: rgba(13, 18, 21, .76);
}

[data-testid="stAlert"] {
    border-radius: 5px;
    border-width: 1px;
}

[data-testid="stCodeBlock"] {
    border: 1px solid var(--sm-line);
    border-radius: 5px;
    background: #080c0e;
}

code, pre { font-family: var(--sm-mono) !important; }

hr {
    border-color: var(--sm-line) !important;
    margin: 1.7rem 0 !important;
}

[data-testid="stDialog"] > div {
    border: 1px solid rgba(239, 114, 114, .3);
    background: #11171a;
    box-shadow: 0 30px 90px rgba(0, 0, 0, .5);
}

@keyframes sm-rise {
    from { opacity: 0; transform: translateY(9px); }
    to { opacity: 1; transform: translateY(0); }
}

@keyframes sm-pulse {
    0%, 100% { opacity: .58; transform: scale(.86); }
    50% { opacity: 1; transform: scale(1); }
}

@media (max-width: 900px) {
    .block-container { padding: 1.6rem 1.15rem 4rem; }
    .sm-page-head { min-height: auto; padding: 1.35rem 1.2rem 1.25rem 1.45rem; }
    .sm-page-head__aside { display: none; }
    .sm-flow { grid-template-columns: 1fr; }
}

@media (max-width: 560px) {
    .block-container { padding-left: .8rem; padding-right: .8rem; }
    .sm-page-head h1 { font-size: 1.65rem; }
    .sm-page-head p { font-size: .84rem; }
}

@media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
        animation-duration: .01ms !important;
        animation-iteration-count: 1 !important;
        transition-duration: .01ms !important;
        scroll-behavior: auto !important;
    }
}
</style>
"""


def apply_theme() -> None:
    """Inject the app-wide visual system once per Streamlit rerun."""

    st.markdown(_GLOBAL_CSS, unsafe_allow_html=True)


def status_badge(label: str, tone: StatusTone = "neutral") -> str:
    """Return a compact escaped status badge for controlled UI composition."""

    safe_tone: StatusTone = tone if tone in {
        "neutral", "info", "success", "warning", "danger"
    } else "neutral"
    return (
        f'<span class="sm-badge sm-badge--{safe_tone}">'
        f"{escape(str(label))}</span>"
    )


def page_header(
    kicker: str,
    title: str,
    description: str,
    *,
    status: str | None = None,
    tone: StatusTone = "neutral",
) -> None:
    """Render the shared operational-console page identity block."""

    aside = status_badge(status, tone) if status else ""
    st.markdown(
        """
        <section class="sm-page-head">
          <div class="sm-page-head__copy">
            <div class="sm-eyebrow">{kicker}</div>
            <h1>{title}</h1>
            <p>{description}</p>
          </div>
          <div class="sm-page-head__aside">{aside}</div>
        </section>
        """.format(
            kicker=escape(kicker),
            title=escape(title),
            description=escape(description),
            aside=aside,
        ),
        unsafe_allow_html=True,
    )


def section_label(title: str) -> None:
    """Render a compact section divider label."""

    st.markdown(
        f'<div class="sm-section-label">{escape(title)}</div>',
        unsafe_allow_html=True,
    )


def empty_state(code: str, title: str, description: str) -> None:
    """Render a non-interactive empty state; actions stay native widgets."""

    st.markdown(
        """
        <section class="sm-empty">
          <div class="sm-empty__code">{code}</div>
          <h3>{title}</h3>
          <p>{description}</p>
        </section>
        """.format(
            code=escape(code),
            title=escape(title),
            description=escape(description),
        ),
        unsafe_allow_html=True,
    )


def process_flow(steps: list[str]) -> None:
    """Render a short, escaped workflow strip."""

    items = "".join(
        (
            '<div class="sm-flow__step">'
            f'<div class="sm-flow__num">{index:02d}</div>'
            f'<div class="sm-flow__label">{escape(label)}</div>'
            "</div>"
        )
        for index, label in enumerate(steps, start=1)
    )
    st.markdown(f'<div class="sm-flow">{items}</div>', unsafe_allow_html=True)


def inline_note(message: str) -> None:
    """Render a quiet explanatory note using escaped text."""

    st.markdown(
        f'<div class="sm-inline-note">{escape(message)}</div>',
        unsafe_allow_html=True,
    )


def sidebar_brand(total: int, running: bool) -> None:
    """Render the branded sidebar identity and two live telemetry values."""

    state = "在线" if running else "待机"
    state_color = "var(--sm-green)" if running else "var(--sm-muted)"
    st.markdown(
        f"""
        <div class="sm-brand">
          <div class="sm-brand__mark">SM</div>
          <div class="sm-brand__name">Skill Manager</div>
          <div class="sm-brand__sub">AGENT CAPABILITY OPERATIONS</div>
        </div>
        <div class="sm-sidebar-meta">
          <div class="sm-sidebar-meta__item">
            <div class="sm-sidebar-meta__value">{int(total):02d}</div>
            <div class="sm-sidebar-meta__label">Managed</div>
          </div>
          <div class="sm-sidebar-meta__item">
            <div class="sm-sidebar-meta__value" style="color:{state_color}">{state}</div>
            <div class="sm-sidebar-meta__label">Daemon</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
