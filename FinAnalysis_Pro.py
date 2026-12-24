import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import requests
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
import warnings
import io
import re
import sys, os
import openpyxl
sys.path.insert(0, os.path.dirname(__file__))
from equitex_core import clean_portfolios, clean_qty, decision_for, has_price, holding_value, num
from equitex_store import notify
try:
    from finance_advisor import page_finance
    _FA_AVAILABLE = True
except Exception as _fa_err:
    _FA_AVAILABLE = False
    pass
    import logging as _lg; _lg.getLogger("equitex.app").error("finance_advisor import failed", exc_info=True)

try:
    from mf_module import page_mf_portfolio
    _MF_AVAILABLE = True
except Exception as _mf_err:
    _MF_AVAILABLE = False
    pass
    import logging as _lg; _lg.getLogger("equitex.app").error("mf_module import failed", exc_info=True)
warnings.filterwarnings("ignore")

import logging, uuid
_log = logging.getLogger("equitex.app")

import html as _html_mod

def _esc(v):
    """HTML-escape user-supplied text (profile names, portfolio names…) for unsafe_allow_html."""
    return _html_mod.escape("" if v is None else str(v), quote=True)

def _install_html_cleaner():
    """Markdown treats any line indented 4+ spaces after a blank line as a CODE BLOCK.
    Our f-string HTML often yields blank/indented lines (e.g. an empty optional field),
    which made stray text like '</div>' appear on screen. Clean every HTML snippet once, here."""
    import re as _re
    from streamlit.delta_generator import DeltaGenerator
    if getattr(DeltaGenerator, "_eq_clean_installed", False):
        return
    _orig = DeltaGenerator.markdown
    def _clean(body):
        body = _re.sub(r"(?m)^[ \t]+", "", body)      # drop leading indentation
        body = _re.sub(r"\n\s*\n+", "\n", body)        # drop blank lines
        return body
    def _markdown(self, body, *a, **kw):
        if kw.get("unsafe_allow_html") and isinstance(body, str) and "<" in body:
            body = _clean(body)
        return _orig(self, body, *a, **kw)
    DeltaGenerator.markdown = _markdown
    st.markdown = lambda body, *a, **kw: _markdown(st._main, body, *a, **kw)
    DeltaGenerator._eq_clean_installed = True

_install_html_cleaner()

def _report_error(label):
    """Log the full traceback server-side; show the user only a short message
    plus a reference ID (never stack traces, file paths or secrets)."""
    ref = uuid.uuid4().hex[:8]
    _log.error("[%s] error in %s", ref, label, exc_info=True)
    st.markdown(
        f'<div class="danger-block">⚠️ Something went wrong in <b>{label}</b>. '
        f'Please refresh and try again. <span style="opacity:.7">(ref {ref})</span></div>',
        unsafe_allow_html=True)

# ─────────────────────────────────────────────
# PAGE CONFIG
# ─────────────────────────────────────────────
st.set_page_config(
    page_title="EQUITEX PRO · Indian Equity Intelligence",
    page_icon="◈",
    layout="wide",
    initial_sidebar_state="expanded"
)

# ─────────────────────────────────────────────
# THEME — "THE LEDGER"
# One deliberate identity, inspired by the Indian passbook/
# ledger book: bond-paper canvas, fountain-pen ink text,
# a seal-green primary ink for actions, and a brass-gold
# reserved for the one signature moment (the verdict seal).
# ─────────────────────────────────────────────
THEMES = {
    "ledger": {
        "label": "📘 The Ledger",
        "--bg-primary":    "#F0F1EA",
        "--bg-secondary":  "#E6E8DF",
        "--bg-card":       "#FFFFFF",
        "--bg-card-hover": "#FAFAF4",
        "--bg-input":      "#FFFFFF",
        "--border":        "#DBDDD1",
        "--border-bright": "#C4C7B7",
        "--text-primary":  "#192623",
        "--text-secondary":"#4C5A55",
        "--text-muted":    "#8B948C",
        "--accent-gold":   "#0E6E58",
        "--accent-gold2":  "#12876A",
        "--accent-amber":  "#A8752E",
        "--accent-blue":   "#2E5C86",
        "--accent-cyan":   "#3E8BA0",
        "--accent-green":  "#1F8A5F",
        "--accent-red":    "#A23B41",
        "--accent-purple": "#6B5B95",
        "--glow-blue":     "rgba(46,92,134,0.08)",
        "--glow-green":    "rgba(31,138,95,0.08)",
        "--glow-red":      "rgba(162,59,65,0.08)",
        "--glow-gold":     "rgba(14,110,88,0.10)",
        "--navbar-bg":     "#172236",
        "--sidebar-bg":    "#172236",
        "--navbar-text":   "#F0F1EA",
        "--score-bg":      "#E6E8DF",
        "--is-light":      "1",
        "--font-display":  "'IBM Plex Sans', sans-serif",
        "--font-mono":     "'IBM Plex Mono', monospace",
        "--font-serif":    "'Fraunces', serif",
    },
}

def inject_theme():
    """Inject the active theme CSS — complete, explicit, no bleed-through."""
    theme_key = st.session_state.get("theme", "ledger")
    t = THEMES.get(theme_key, THEMES["ledger"])
    vars_css = " ".join(f"{k}: {v};" for k, v in t.items() if k.startswith("--"))

    bg      = t["--bg-primary"]
    bgcard  = t["--bg-card"]
    bgsec   = t["--bg-secondary"]
    bginp   = t["--bg-input"]
    border  = t["--border"]
    borderbr= t["--border-bright"]
    tp      = t["--text-primary"]
    ts      = t["--text-secondary"]
    tm      = t["--text-muted"]
    accent  = t["--accent-gold"]
    accent2 = t["--accent-gold2"]
    green   = t["--accent-green"]
    red     = t["--accent-red"]
    glow    = t["--glow-gold"]
    font    = t.get("--font-display", "'Plus Jakarta Sans', sans-serif")

    st.markdown(f"""<style>
    :root {{ {vars_css} }}

    /* ── BASE ── */
    html, body, .stApp, [class*="css"] {{
        background-color: {bg} !important;
        color: {tp} !important;
        font-family: {font} !important;
    }}
    .stApp {{ background-color: {bg} !important; }}
    .main .block-container {{
        background-color: {bg} !important;
        padding-top: 0 !important;
    }}

    /* ── GLOBAL TEXT — explicit, no inherit ── */
    p, h1, h2, h3, h4, h5, h6 {{
        color: {tp} !important;
    }}
    span, li {{ color: {tp}; }}
    label {{ color: {ts} !important; }}
    small, .stCaption, [data-testid="stCaptionContainer"] p {{
        color: {tm} !important;
    }}
    .stMarkdown, .stMarkdown p, .stMarkdown span {{
        color: {tp} !important;
    }}
    code {{ color: {accent} !important; background: {bgsec} !important; }}

    /* ── SIDEBAR ── */
    [data-testid="stSidebar"] {{
        background-color: {bgsec} !important;
        border-right: 1px solid {border} !important;
    }}
    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] span,
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] div {{
        color: {ts} !important;
    }}
    [data-testid="collapsedControl"] {{
        background-color: {bgsec} !important;
        border-right: 1px solid {border} !important;
    }}

    /* ── INPUTS ── */
    .stTextInput input,
    .stNumberInput input,
    textarea,
    .stTextArea textarea {{
        background-color: {bginp} !important;
        border: 1px solid {borderbr} !important;
        color: {tp} !important;
        border-radius: 6px !important;
        font-family: {font} !important;
    }}
    .stTextInput input:focus,
    .stNumberInput input:focus,
    textarea:focus {{
        border-color: {accent} !important;
        box-shadow: 0 0 0 2px {glow} !important;
        outline: none !important;
    }}
    [data-baseweb="select"] > div {{
        background-color: {bginp} !important;
        border: 1px solid {borderbr} !important;
        color: {tp} !important;
        border-radius: 6px !important;
    }}
    [data-baseweb="select"] [data-testid="stMarkdownContainer"] p {{
        color: {tp} !important;
    }}
    [data-baseweb="menu"] {{
        background-color: {bgcard} !important;
        border: 1px solid {border} !important;
    }}
    [data-baseweb="option"] {{
        background-color: {bgcard} !important;
        color: {tp} !important;
    }}
    [data-baseweb="option"]:hover {{
        background-color: {bgsec} !important;
    }}

    /* ── BUTTONS ── */
    .stButton > button {{
        background: transparent !important;
        border: 1px solid {borderbr} !important;
        color: {ts} !important;
        border-radius: 6px !important;
        font-family: {font} !important;
        font-size: 12px !important;
        font-weight: 500 !important;
        transition: all 0.15s ease !important;
    }}
    .stButton > button:hover {{
        border-color: {accent} !important;
        color: {accent} !important;
        background: {glow} !important;
    }}
    [data-testid="baseButton-primary"] {{
        background: {accent} !important;
        border-color: {accent} !important;
        color: {bgcard} !important;
        font-weight: 600 !important;
    }}
    [data-testid="baseButton-primary"]:hover {{
        background: {accent2} !important;
        border-color: {accent2} !important;
    }}

    /* ── TABS ── */
    .stTabs [data-baseweb="tab-list"] {{
        background: {bgsec} !important;
        border-bottom: 1px solid {border} !important;
        gap: 0 !important;
        padding: 0 !important;
    }}
    .stTabs [data-baseweb="tab"] {{
        background: transparent !important;
        color: {tm} !important;
        font-size: 11px !important;
        font-weight: 500 !important;
        letter-spacing: 0.6px !important;
        text-transform: uppercase !important;
        padding: 0 16px !important;
        height: 44px !important;
        border-radius: 0 !important;
        border-bottom: 2px solid transparent !important;
        font-family: {font} !important;
    }}
    .stTabs [aria-selected="true"] {{
        color: {accent} !important;
        border-bottom: 2px solid {accent} !important;
        background: transparent !important;
    }}
    .stTabs [data-baseweb="tab-panel"] {{
        background: {bg} !important;
        padding: 20px 4px !important;
        color: {tp} !important;
    }}
    .stTabs [data-baseweb="tab-panel"] p,
    .stTabs [data-baseweb="tab-panel"] span,
    .stTabs [data-baseweb="tab-panel"] label,
    .stTabs [data-baseweb="tab-panel"] div {{
        color: {tp} !important;
    }}

    /* ── EXPANDER ── */
    .stExpander {{
        background-color: {bgcard} !important;
        border: 1px solid {border} !important;
        border-radius: 8px !important;
    }}
    .streamlit-expanderHeader, details summary {{
        background: {bgcard} !important;
        color: {tp} !important;
        border-radius: 8px !important;
        font-family: {font} !important;
    }}
    .streamlit-expanderHeader p,
    .streamlit-expanderHeader span {{
        color: {tp} !important;
    }}
    .streamlit-expanderContent, details[open] > div {{
        background: {bgsec} !important;
        color: {tp} !important;
    }}
    .streamlit-expanderContent p,
    .streamlit-expanderContent span,
    .streamlit-expanderContent label,
    .streamlit-expanderContent div {{
        color: {tp} !important;
    }}

    /* ── RADIO & CHECKBOX ── */
    .stRadio label, .stCheckbox label {{
        color: {tp} !important;
    }}
    .stRadio [data-testid="stMarkdownContainer"] p {{
        color: {tp} !important;
    }}
    [data-testid="stRadio"] > label {{
        color: {ts} !important;
    }}

    /* ── FILE UPLOADER ── */
    [data-testid="stFileUploader"] {{
        background: {bgcard} !important;
        border: 1px dashed {borderbr} !important;
        border-radius: 8px !important;
    }}
    [data-testid="stFileUploader"] p,
    [data-testid="stFileUploader"] span {{
        color: {ts} !important;
    }}
    [data-testid="stFileUploaderDropzone"] {{
        background: {bgsec} !important;
    }}
    [data-testid="stFileUploaderDropzone"] p,
    [data-testid="stFileUploaderDropzone"] span {{
        color: {ts} !important;
    }}

    /* ── ALERTS / SPINNERS ── */
    [data-testid="stAlert"] {{
        background: {bgsec} !important;
        color: {tp} !important;
        border-radius: 6px !important;
    }}
    [data-testid="stAlert"] p {{ color: {tp} !important; }}
    [data-testid="stAlert"], [data-testid="stAlert"] > div, [data-testid="stAlertContainer"] {{
        background: {bgcard} !important; border: 1px solid {border} !important; color: {tp} !important;
    }}
    [data-testid="stAlert"] *, [data-testid="stAlertContainer"] * {{ color: {tp} !important; }}
    .stSpinner > div {{ border-top-color: {accent} !important; }}
    .stSpinner p {{ color: {ts} !important; }}

    /* ── SLIDER ── */
    [data-testid="stSlider"] [data-baseweb="slider"] div[role="progressbar"] {{
        background: {accent} !important;
    }}
    [data-testid="stSlider"] p {{ color: {ts} !important; }}

    /* ── METRICS ── */
    [data-testid="stMetric"] {{
        background: {bgcard} !important;
        border: 1px solid {border} !important;
        border-radius: 8px !important;
        padding: 12px 16px !important;
    }}
    [data-testid="stMetricLabel"] p {{ color: {ts} !important; }}
    [data-testid="stMetricValue"] {{ color: {tp} !important; }}

    /* ── PROGRESS ── */
    .stProgress > div > div {{
        background: {accent} !important;
        border-radius: 4px !important;
    }}
    .stProgress > div {{
        background: {border} !important;
        border-radius: 4px !important;
    }}

    /* ── SCROLLBAR ── */
    ::-webkit-scrollbar {{ width: 5px; height: 5px; }}
    ::-webkit-scrollbar-track {{ background: {bg}; }}
    ::-webkit-scrollbar-thumb {{ background: {borderbr}; border-radius: 3px; }}

    /* ── NUMBER INPUT ARROWS ── */
    .stNumberInput [data-testid="stNumberInputField"] {{
        color: {tp} !important;
    }}
    button[kind="stepper"] {{
        background: {bgsec} !important;
        color: {ts} !important;
        border-color: {border} !important;
    }}
    </style>""", unsafe_allow_html=True)

# ─────────────────────────────────────────────
# EQUITEX — "THE LEDGER" THEME
# Bond-paper canvas · Ink-navy text · Seal-green primary
# Fonts: Fraunces (serif headlines) + IBM Plex Sans (UI) + IBM Plex Mono (data)
# ─────────────────────────────────────────────
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,500;9..144,600;9..144,700&family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600;700&display=swap');

    html, body, [class*="css"] {
        font-family: var(--font-display, 'Plus Jakarta Sans', sans-serif) !important;
        background-color: var(--bg-primary) !important;
        color: var(--text-primary) !important;
    }

    .stApp { background-color: var(--bg-primary) !important; }
    .main .block-container { padding: 0 0 40px 0 !important; max-width: 100% !important; }
    #MainMenu, footer, [data-testid="stToolbarActions"], [data-testid="stMainMenu"], [data-testid="stAppDeployButton"], .stDeployButton { visibility: hidden !important; display: none !important; }

    /* ── SIDEBAR ── */
    [data-testid="stSidebar"] {
        background-color: var(--bg-secondary) !important;
        border-right: 1px solid var(--border) !important;
    }
    [data-testid="stSidebar"] * { color: var(--text-secondary) !important; }
    [data-testid="collapsedControl"] {
        display: flex !important; visibility: visible !important;
        background-color: var(--bg-secondary) !important;
        border-right: 1px solid var(--border) !important;
    }
    [data-testid="collapsedControl"] button,
    [data-testid="collapsedControl"] svg {
        display: block !important; visibility: visible !important;
        color: var(--accent-cyan) !important; fill: var(--accent-cyan) !important;
    }

    /* ── INPUTS ── */
    .stTextInput input, .stSelectbox select, .stNumberInput input {
        background-color: var(--bg-input) !important;
        border: 1px solid var(--border-bright) !important;
        color: var(--text-primary) !important;
        border-radius: 6px !important;
        font-family: 'DM Mono', monospace !important;
        font-size: 13px !important;
    }
    .stTextInput input:focus, .stSelectbox select:focus {
        border-color: var(--accent-gold) !important;
        box-shadow: 0 0 0 3px var(--glow-gold) !important;
    }

    /* ── BUTTONS ── */
    .stButton button {
        background: transparent !important;
        border: 1px solid var(--border-bright) !important;
        color: var(--text-secondary) !important;
        border-radius: 6px !important;
        font-family: 'DM Mono', monospace !important;
        font-size: 11px !important;
        font-weight: 500 !important;
        letter-spacing: 0.8px !important;
        text-transform: uppercase !important;
        transition: all 0.18s ease !important;
    }
    .stButton button:hover {
        border-color: var(--accent-gold) !important;
        color: var(--accent-gold) !important;
        background: var(--glow-gold) !important;
    }
    [data-testid="baseButton-primary"] {
        background: linear-gradient(135deg, var(--accent-gold), var(--accent-gold2)) !important;
        border-color: transparent !important;
        color: var(--bg-primary) !important;
        font-weight: 700 !important;
        box-shadow: 0 4px 16px rgba(201,168,76,0.35) !important;
    }
    [data-testid="baseButton-primary"]:hover {
        background: var(--accent-gold2) !important;
        box-shadow: 0 4px 24px rgba(201,168,76,0.5) !important;
    }

    /* ── TABS ── */
    .stTabs [data-baseweb="tab-list"] {
        background: var(--bg-secondary) !important;
        border-bottom: 1px solid var(--border) !important;
        gap: 0 !important; padding: 0 !important;
    }
    .stTabs [data-baseweb="tab"] {
        background: transparent !important;
        color: var(--text-muted) !important;
        font-size: 10px !important; font-weight: 500 !important;
        letter-spacing: 1px !important; text-transform: uppercase !important;
        padding: 0 18px !important; height: 44px !important;
        border-radius: 0 !important;
        border-bottom: 2px solid transparent !important;
        font-family: 'DM Mono', monospace !important;
    }
    .stTabs [aria-selected="true"] {
        color: var(--accent-gold) !important;
        border-bottom: 2px solid var(--accent-gold) !important;
        background: transparent !important;
    }
    .stTabs [data-baseweb="tab-panel"] {
        background: var(--bg-primary) !important;
        padding: 20px 24px !important;
    }

    /* ── EXPANDER ── */
    .streamlit-expanderHeader {
        background: var(--bg-card) !important;
        border: 1px solid var(--border) !important;
        color: var(--text-primary) !important;
        border-radius: 4px !important;
        font-family: var(--font-mono, 'Fira Code', monospace) !important;
        font-size: 12px !important;
    }
    .streamlit-expanderContent {
        background: var(--bg-secondary) !important;
        border: 1px solid var(--border) !important;
        border-top: none !important;
    }

    /* ── FILE UPLOADER ── */
    [data-testid="stFileUploader"] {
        background: var(--bg-card) !important;
        border: 1px dashed var(--border-bright) !important;
        border-radius: 6px !important;
    }
    [data-testid="stFileUploader"] * { color: var(--text-secondary) !important; }
    [data-testid="stFileUploaderDropzone"] {
        background: var(--bg-input) !important;
        border: 1px dashed var(--accent-blue) !important;
    }

    /* ── RADIO ── */
    .stRadio [data-testid="stMarkdownContainer"] p { color: var(--text-secondary) !important; }
    .stRadio label { color: var(--text-primary) !important; }

    /* ── SCROLLBAR ── */
    ::-webkit-scrollbar { width: 6px; height: 6px; }
    ::-webkit-scrollbar-track { background: var(--bg-primary); }
    ::-webkit-scrollbar-thumb { background: var(--border-bright); border-radius: 3px; }

    /* ── BLOOMBERG TOP BAR ── */
    .bb-topbar {
        background: var(--bg-secondary);
        border-bottom: 1px solid var(--border);
        padding: 0 20px;
        height: 48px;
        display: flex;
        align-items: center;
        gap: 0;
    }
    .bb-logo {
        font-family: 'Fraunces', serif;
        font-size: 22px;
        letter-spacing: 2px;
        color: var(--accent-amber);
        padding-right: 20px;
        border-right: 1px solid var(--border);
        margin-right: 4px;
    }
    .bb-nav-item {
        padding: 0 16px;
        height: 48px;
        display: inline-flex;
        align-items: center;
        font-family: var(--font-mono, 'Fira Code', monospace);
        font-size: 11px;
        font-weight: 600;
        letter-spacing: 0.8px;
        text-transform: uppercase;
        color: var(--text-muted);
        cursor: pointer;
        border-bottom: 2px solid transparent;
        transition: all 0.15s ease;
    }
    .bb-nav-item.active {
        color: var(--accent-amber);
        border-bottom: 2px solid var(--accent-amber);
    }

    /* ── TERMINAL CARD ── */
    .t-card {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 4px;
        overflow: hidden;
        margin-bottom: 12px;
    }
    .t-card-header {
        padding: 10px 16px;
        border-bottom: 1px solid var(--border);
        display: flex;
        align-items: center;
        justify-content: space-between;
        background: var(--bg-secondary);
    }
    .t-card-title {
        font-family: var(--font-mono, 'Fira Code', monospace);
        font-size: 10px;
        font-weight: 600;
        letter-spacing: 1.5px;
        text-transform: uppercase;
        color: var(--text-muted);
    }

    /* ── STAT TILE ── */
    .stat-tile {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 4px;
        padding: 14px 16px;
        position: relative;
        overflow: hidden;
    }
    .stat-tile::before {
        content: '';
        position: absolute;
        top: 0; left: 0; right: 0;
        height: 2px;
    }
    .stat-tile.blue::before { background: var(--accent-blue); }
    .stat-tile.green::before { background: var(--accent-green); }
    .stat-tile.red::before { background: var(--accent-red); }
    .stat-tile.amber::before { background: var(--accent-amber); }
    .stat-tile.cyan::before { background: var(--accent-cyan); }
    .stat-label {
        font-family: var(--font-mono, 'Fira Code', monospace);
        font-size: 9px;
        font-weight: 600;
        letter-spacing: 1.5px;
        text-transform: uppercase;
        color: var(--text-muted);
        margin-bottom: 8px;
    }
    .stat-value {
        font-family: var(--font-mono, 'Fira Code', monospace);
        font-size: 20px;
        font-weight: 700;
        color: var(--text-primary);
        line-height: 1.2;
    }
    .stat-value.blue  { color: var(--accent-blue); }
    .stat-value.green { color: var(--accent-green); }
    .stat-value.red   { color: var(--accent-red); }
    .stat-value.amber { color: var(--accent-amber); }
    .stat-value.cyan  { color: var(--accent-cyan); }
    .stat-sub {
        font-size: 10px;
        color: var(--text-muted);
        margin-top: 4px;
        font-family: var(--font-mono, 'Fira Code', monospace);
    }

    /* ── TABLE ── */
    .t-table { width: 100%; border-collapse: collapse; font-size: 12px; }
    .t-table th {
        padding: 8px 14px;
        font-family: var(--font-mono, 'Fira Code', monospace);
        font-size: 9px;
        font-weight: 600;
        letter-spacing: 1.5px;
        text-transform: uppercase;
        color: var(--text-muted);
        background: var(--bg-secondary);
        border-bottom: 1px solid var(--border);
        text-align: left;
        white-space: nowrap;
    }
    .t-table td {
        padding: 9px 14px;
        border-bottom: 1px solid var(--border);
        color: var(--text-primary);
        font-size: 12px;
        font-family: 'IBM Plex Sans', sans-serif;
    }
    .t-table tr:last-child td { border-bottom: none; }
    .t-table tr:hover td { background: var(--bg-card-hover); }
    .mono { font-family: var(--font-mono, 'Fira Code', monospace) !important; font-size: 12px !important; }

    /* ── BADGES ── */
    .badge {
        display: inline-flex; align-items: center;
        padding: 2px 8px; border-radius: 2px;
        font-family: var(--font-mono, 'Fira Code', monospace);
        font-size: 10px; font-weight: 700; letter-spacing: 0.5px;
    }
    .badge-buy  { background: rgba(0,200,122,0.15); color: var(--accent-green); border: 1px solid rgba(0,200,122,0.3); }
    .badge-hold { background: rgba(255,176,0,0.15);  color: var(--accent-amber); border: 1px solid rgba(255,176,0,0.3); }
    .badge-avoid{ background: rgba(255,59,92,0.12);  color: var(--accent-red);   border: 1px solid rgba(255,59,92,0.3); }

    /* ── SCORE BAR ── */
    .score-bar { display: flex; align-items: center; gap: 8px; }
    .score-track { flex: 1; height: 3px; background: var(--border); border-radius: 2px; overflow: hidden; }
    .score-fill { height: 100%; border-radius: 2px; }
    .score-num { font-family: var(--font-mono, 'Fira Code', monospace); font-size: 11px; color: var(--text-secondary); min-width: 24px; }

    /* ── SIGNAL ROWS ── */
    .sig-row {
        display: flex; align-items: center; padding: 9px 16px; gap: 10px;
        border-bottom: 1px solid var(--border); font-size: 12px;
    }
    .sig-row:last-child { border-bottom: none; }
    .sig-green  { color: var(--accent-green);  font-family: var(--font-mono, 'Fira Code', monospace); font-size: 11px; font-weight: 600; }
    .sig-red    { color: var(--accent-red);    font-family: var(--font-mono, 'Fira Code', monospace); font-size: 11px; font-weight: 600; }
    .sig-amber  { color: var(--accent-amber);  font-family: var(--font-mono, 'Fira Code', monospace); font-size: 11px; font-weight: 600; }
    .sig-cyan   { color: var(--accent-cyan);   font-family: var(--font-mono, 'Fira Code', monospace); font-size: 11px; font-weight: 600; }

    /* ── BLOCKS ── */
    .info-block  { background:rgba(0,144,255,0.08); border-left:3px solid var(--accent-blue); border-radius:0 4px 4px 0; padding:10px 14px; margin:6px 0; font-size:12px; color:var(--text-primary); }
    .warn-block  { background:rgba(255,176,0,0.08); border-left:3px solid var(--accent-amber);border-radius:0 4px 4px 0; padding:10px 14px; margin:6px 0; font-size:12px; color:var(--text-primary); }
    .ok-block    { background:rgba(0,200,122,0.08); border-left:3px solid var(--accent-green); border-radius:0 4px 4px 0; padding:10px 14px; margin:6px 0; font-size:12px; color:var(--text-primary); }
    .danger-block{ background:rgba(255,59,92,0.08); border-left:3px solid var(--accent-red);   border-radius:0 4px 4px 0; padding:10px 14px; margin:6px 0; font-size:12px; color:var(--text-primary); }

    /* ── DIVIDEND SPECIFIC ── */
    .div-badge-consistent { background:rgba(0,200,122,0.12); color:var(--accent-green); border:1px solid rgba(0,200,122,0.3); padding:2px 8px; border-radius:2px; font-family:var(--font-mono,'Fira Code',monospace); font-size:10px; font-weight:700; }
    .div-badge-irregular  { background:rgba(255,176,0,0.12);  color:var(--accent-amber); border:1px solid rgba(255,176,0,0.3); padding:2px 8px; border-radius:2px; font-family:var(--font-mono,'Fira Code',monospace); font-size:10px; font-weight:700; }
    .div-badge-no-div     { background:rgba(255,59,92,0.10);   color:var(--accent-red);   border:1px solid rgba(255,59,92,0.3);  padding:2px 8px; border-radius:2px; font-family:var(--font-mono,'Fira Code',monospace); font-size:10px; font-weight:700; }

    /* ── DIVIDER ── */
    .t-divider { border:none; border-top:1px solid var(--border); margin:12px 0; }

    /* ── UPLOAD MODAL ── */
    .upload-panel {
        background: var(--bg-card);
        border: 1px solid var(--border-bright);
        border-radius: 6px;
        padding: 24px;
        margin-bottom: 20px;
    }

    /* ── GRADE BADGE ── */
    .grade { width:30px; height:30px; border-radius:3px; display:inline-flex; align-items:center; justify-content:center; font-family:var(--font-mono,'Fira Code',monospace); font-size:14px; font-weight:700; }
    .grade-A { background:rgba(0,200,122,0.15); color:var(--accent-green); border:1px solid rgba(0,200,122,0.4); }
    .grade-B { background:rgba(0,144,255,0.15); color:var(--accent-blue); border:1px solid rgba(0,144,255,0.4); }
    .grade-C { background:rgba(255,176,0,0.15); color:var(--accent-amber); border:1px solid rgba(255,176,0,0.4); }
    .grade-D { background:rgba(255,59,92,0.12); color:var(--accent-red); border:1px solid rgba(255,59,92,0.4); }

    /* ── SECTION HEADER ── */
    .sec-hdr {
        font-family: var(--font-mono, 'Fira Code', monospace);
        font-size: 9px; font-weight: 600;
        letter-spacing: 2px; text-transform: uppercase;
        color: var(--text-muted);
        padding: 8px 0 6px;
        border-bottom: 1px solid var(--border);
        margin-bottom: 12px;
    }

    /* ── TICKER STRIP (decorative) ── */
    .ticker-strip {
        background: var(--bg-secondary);
        border-bottom: 1px solid var(--border);
        padding: 4px 0;
        font-family: var(--font-mono, 'Fira Code', monospace);
        font-size: 10px;
        overflow: hidden;
        white-space: nowrap;
    }

    /* ── PAGE TITLE ── */
    .page-hdr {
        padding: 16px 24px 12px;
        border-bottom: 1px solid var(--border);
        background: var(--bg-secondary);
        margin-bottom: 20px;
    }
    .page-title {
        font-family: 'Fraunces', serif;
        font-size: 24px; letter-spacing: 2px;
        color: var(--text-primary);
    }
    .page-subtitle {
        font-family: var(--font-mono, 'Fira Code', monospace);
        font-size: 10px; color: var(--text-muted);
        letter-spacing: 0.5px;
        margin-top: 2px;
    }

    /* ── PROGRESS BAR ── */
    .stProgress > div > div { background: var(--accent-blue) !important; }

    /* ── COMPARE CARD ── */
    .cmp-card {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-radius: 4px;
        overflow: hidden;
    }
    .cmp-hdr {
        padding: 12px 16px;
        border-bottom: 1px solid var(--border);
        background: var(--bg-secondary);
        display: flex; align-items: center; gap: 8px;
    }
    .cmp-name { font-size: 13px; font-weight: 600; color: var(--text-primary); }
    .cstat { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; font-size: 12px; }
    .cstat-label { color: var(--text-muted); font-size: 11px; }
    .cstat-val { font-family: var(--font-mono, 'Fira Code', monospace); font-weight: 600; font-size: 12px; color: var(--text-primary); }

    /* ── NEUTRAL STBUTTON SIDEBAR ── */
    [data-testid="stSidebar"] .stButton button {
        border-color: var(--border-bright) !important;
        color: var(--text-secondary) !important;
    }

    /* ── SENTIMENT TAGS ── */
    .sent-pos { background:rgba(0,200,122,0.12); color:var(--accent-green); border:1px solid rgba(0,200,122,0.3); padding:1px 7px; border-radius:2px; font-family:var(--font-mono,'Fira Code',monospace); font-size:9px; font-weight:700; }
    .sent-neg { background:rgba(255,59,92,0.10); color:var(--accent-red); border:1px solid rgba(255,59,92,0.3); padding:1px 7px; border-radius:2px; font-family:var(--font-mono,'Fira Code',monospace); font-size:9px; font-weight:700; }
    .sent-neu { background:rgba(122,144,168,0.10); color:var(--text-secondary); border:1px solid var(--border); padding:1px 7px; border-radius:2px; font-family:var(--font-mono,'Fira Code',monospace); font-size:9px; font-weight:700; }

    .news-item { padding: 10px 16px; border-bottom: 1px solid var(--border); }
    .news-item:last-child { border-bottom: none; }
    .news-headline { font-size: 12px; color: var(--text-primary); line-height: 1.5; margin-bottom: 4px; }
    .news-meta { display: flex; align-items: center; gap: 8px; font-size: 10px; color: var(--text-muted); }

    /* ── METRIC CARD ── */
    .metric-card {
        background: var(--bg-card);
        border: 1px solid var(--border);
        border-left: 3px solid var(--accent-blue);
        border-radius: 0 4px 4px 0;
        padding: 12px 14px;
        margin-bottom: 8px;
    }
    .metric-label { font-family:var(--font-mono,'Fira Code',monospace); font-size:9px; letter-spacing:1.5px; text-transform:uppercase; color:var(--text-muted); margin-bottom:5px; }
    .metric-val { font-family:var(--font-mono,'Fira Code',monospace); font-size:16px; font-weight:700; color:var(--text-primary); }
    .metric-note { font-size:10px; color:var(--text-muted); margin-top:3px; font-family:var(--font-mono,'Fira Code',monospace); }

    /* ── DIV HISTORY BAR ── */
    .div-bar-row { display:flex; align-items:center; gap:8px; margin-bottom:7px; font-size:11px; }
    .div-bar-year { color:var(--text-muted); width:36px; font-family:var(--font-mono,'Fira Code',monospace); font-size:10px; }
    .div-bar-track { flex:1; height:6px; background:var(--border); border-radius:2px; overflow:hidden; }
    .div-bar-fill { height:100%; border-radius:2px; background:linear-gradient(90deg,#0090ff,#00d4ff); }
    .div-bar-val { font-family:var(--font-mono,'Fira Code',monospace); font-size:10px; color:var(--text-secondary); width:50px; text-align:right; }
</style>
""", unsafe_allow_html=True)

# ─────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────
PORTFOLIO_COLORS = ["#0090ff","#00c87a","#ffb000","#ff3b5c","#a855f7","#00d4ff","#ff6b35"]

DEFAULT_PORTFOLIO = [
    {"ticker":"RELIANCE.NS","name":"Reliance Industries","qty":10,"buy_price":2400,"invested":24000,"market_value":0,"pnl_broker":0,"sector":"Energy","ltp":0,"market_cap_type":"Large Cap"},
    {"ticker":"TCS.NS","name":"Tata Consultancy Services","qty":5,"buy_price":3500,"invested":17500,"market_value":0,"pnl_broker":0,"sector":"IT","ltp":0,"market_cap_type":"Large Cap"},
    {"ticker":"HDFCBANK.NS","name":"HDFC Bank","qty":15,"buy_price":1500,"invested":22500,"market_value":0,"pnl_broker":0,"sector":"Banking","ltp":0,"market_cap_type":"Large Cap"},
    {"ticker":"INFY.NS","name":"Infosys","qty":12,"buy_price":1400,"invested":16800,"market_value":0,"pnl_broker":0,"sector":"IT","ltp":0,"market_cap_type":"Large Cap"},
    {"ticker":"BAJFINANCE.NS","name":"Bajaj Finance","qty":3,"buy_price":6800,"invested":20400,"market_value":0,"pnl_broker":0,"sector":"NBFC","ltp":0,"market_cap_type":"Large Cap"},
]

POSITIVE_WORDS = ["profit","growth","surge","rally","strong","beat","record","upgrade","buy","bullish","gain","rise","positive","outperform","robust","expansion","acquisition","dividend","win","success"]
NEGATIVE_WORDS = ["loss","decline","fall","crash","weak","miss","downgrade","sell","bearish","drop","negative","underperform","concern","risk","fraud","investigation","penalty","debt","warning","layoff"]

# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def page_header(title, eyebrow=""):
    st.markdown(f'<div class="eq-ph"><p class="eq-eyebrow">{_esc(eyebrow)}</p><h1 class="eq-h1">{_esc(title)}</h1></div>',
                unsafe_allow_html=True)

def stat_cards(items):
    """items: list of (label, value, sub, tone) — tone in {'', 'pos', 'neg'}"""
    html = ['<div class="eq-stats">']
    for label, value, sub, tone in items:
        cls = f" eq-{tone}" if tone in ("pos", "neg") else ""
        sub_html = f'<div class="eq-stat-sub{cls}">{_esc(sub)}</div>' if sub else ""
        html.append(f'<div class="eq-stat"><p class="eq-stat-label">{_esc(label)}</p>'
                    f'<div class="eq-stat-value{cls}">{_esc(value)}</div>{sub_html}</div>')
    html.append('</div>')
    st.markdown("".join(html), unsafe_allow_html=True)

def _polish_css():
    """Small consistency layer on top of the theme: bordered containers,
    forms, buttons, inputs and mobile spacing all share one look."""
    st.markdown("""<style>
    /* bordered containers (st.container(border=True)) — replaces the old split <div> wrappers */
    [data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) {
        background: var(--bg-card);
        border-color: var(--border) !important;
        border-radius: 10px !important;
    }
    /* forms (login / signup) */
    [data-testid="stForm"] {
        background: var(--bg-card);
        border: 1px solid var(--border) !important;
        border-radius: 12px !important;
        padding: 18px 18px 14px !important;
        box-shadow: 0 1px 2px rgba(25,38,35,.05);
    }
    /* buttons — consistent radius + subtle motion */
    .stButton > button, .stDownloadButton > button, [data-testid="stFormSubmitButton"] > button {
        border-radius: 8px !important;
        transition: transform .08s ease, box-shadow .15s ease, filter .15s ease;
    }
    .stButton > button:hover, [data-testid="stFormSubmitButton"] > button:hover { filter: brightness(.97); }
    .stButton > button:active, [data-testid="stFormSubmitButton"] > button:active { transform: translateY(1px); }
    /* keyboard focus is always visible */
    .stButton > button:focus-visible, input:focus-visible, textarea:focus-visible {
        outline: 2px solid var(--accent-blue) !important; outline-offset: 1px;
    }
    /* never let wide tables / charts push the page sideways */
    [data-testid="stDataFrame"], .js-plotly-plot { max-width: 100%; }
    .block-container { max-width: 1280px; }
    /* header stays (it holds the sidebar toggle) but loses its white band */
    [data-testid="stHeader"] { background: transparent !important; }
    [data-testid="stToolbar"] { display: flex !important; visibility: visible !important; }
    [data-testid="stToolbarActions"], [data-testid="stMainMenu"], [data-testid="stAppDeployButton"], .stDeployButton { display: none !important; }

    /* the button that re-opens a collapsed sidebar: always visible, readable on any page */
    [data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"] {
        display: flex !important; visibility: visible !important; opacity: 1 !important; z-index: 1000002 !important;
    }
    [data-testid="stExpandSidebarButton"] { background: var(--sidebar-bg) !important; border-radius: 10px !important; }
    [data-testid="stExpandSidebarButton"] *, [data-testid="collapsedControl"] button, [data-testid="collapsedControl"] svg {
        color: #FFFFFF !important; fill: #FFFFFF !important;
    }
    [data-testid="stSidebarCollapseButton"] *, [data-testid="stSidebar"] button[kind="headerNoPadding"] * { color: #D5DBE6 !important; fill: #D5DBE6 !important; }

    /* zero-height helper iframes (login cookie sync) take no space */
    [data-testid="stElementContainer"]:has(iframe[height="0"]) { position: absolute !important; height: 0 !important; width: 0 !important; overflow: hidden !important; margin: 0 !important; }

    /* keep native widgets readable regardless of the visitor's OS dark/light setting */
    .stApp { color-scheme: light; }
    [data-testid="stSidebar"] { color-scheme: dark; }

    /* ── SIDEBAR: navy ── */
    [data-testid="stSidebar"], [data-testid="stSidebarContent"] { background-color: var(--sidebar-bg) !important; border-right: 0 !important; }
    [data-testid="stSidebar"] p, [data-testid="stSidebar"] span, [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] div, [data-testid="stSidebar"] li { color: #D5DBE6 !important; }
    [data-testid="stSidebar"] [data-testid="stSidebarContent"] p, [data-testid="stSidebar"] [data-testid="stSidebarContent"] label,
    [data-testid="stSidebar"] [data-testid="stSidebarContent"] span, [data-testid="stSidebar"] [data-testid="stSidebarContent"] small,
    [data-testid="stSidebar"] [data-testid="stSidebarContent"] li { color: #D5DBE6 !important; }
    [data-testid="stSidebar"] hr { border-color: rgba(255,255,255,.14) !important; }
    [data-testid="stSidebar"] .eq-brand { display:flex; align-items:center; gap:12px; padding: 6px 4px 22px; }
    [data-testid="stSidebar"] .eq-brand-name { font-family: var(--font-serif,'Fraunces',serif); font-size: 20px; font-weight: 600; letter-spacing: .03em; line-height: 1.1; color: #FFFFFF !important; }
    [data-testid="stSidebar"] .eq-brand-sub { font-family: 'IBM Plex Mono', monospace; font-size: 10px; letter-spacing: .2em; margin-top: 3px; color: #AEB8C9 !important; }
    [data-testid="stSidebar"] .eq-sb-label { font-family: 'IBM Plex Mono', monospace; font-size: 11px; letter-spacing: .09em; text-transform: uppercase; color: #AEB8C9 !important; padding: 22px 4px 8px; }
    [data-testid="stSidebar"] .eq-profile { display:flex; align-items:center; gap:12px; padding: 18px 4px 8px; }
    [data-testid="stSidebar"] .eq-avatar { width:36px; height:36px; border-radius:50%; background: rgba(255,255,255,.14); display:flex; align-items:center; justify-content:center; font-weight:600; color:#FFFFFF !important; }
    [data-testid="stSidebar"] .eq-pname { font-size:14px; font-weight:600; color:#FFFFFF !important; }
    [data-testid="stSidebar"] .eq-psub { font-size:12px; color:#AEB8C9 !important; }
    [data-testid="stSidebar"] .eq-pf-row { display:flex; align-items:center; gap:8px; padding: 6px 4px; font-size: 13px; }
    [data-testid="stSidebar"] .eq-pf-row .eq-dot { width:8px; height:8px; border-radius:50%; flex:none; }
    [data-testid="stSidebar"] .sb-pos { color:#7FD1A8 !important; font-weight:600; }
    [data-testid="stSidebar"] .sb-neg { color:#F0A3A8 !important; font-weight:600; }

    /* sidebar radio lists (menu + portfolios): vertical list items, no radio dots */
    [data-testid="stSidebar"] [data-testid="stRadio"] [role="radiogroup"] { flex-direction: column; gap: 4px; }
    [data-testid="stSidebar"] [data-testid="stRadio"] label[data-baseweb="radio"] {
        width: 100%; margin: 0; padding: 10px 14px; border-radius: 8px; cursor: pointer;
        background: transparent; border: 0; transition: background .15s ease;
    }
    [data-testid="stSidebar"] [data-testid="stRadio"] label[data-baseweb="radio"] > div:not(:has([data-testid="stMarkdownContainer"])) { display: none !important; }
    [data-testid="stSidebar"] [data-testid="stRadio"] label[data-baseweb="radio"]:hover { background: rgba(255,255,255,.08); }
    [data-testid="stSidebar"] [data-testid="stRadio"] label[data-baseweb="radio"]:has(input:checked) { background: rgba(255,255,255,.14); }
    [data-testid="stSidebar"] [data-testid="stRadio"] label[data-baseweb="radio"] p { font-size: 14px; font-weight: 500; color: #D5DBE6 !important; }
    [data-testid="stSidebar"] [data-testid="stRadio"] label[data-baseweb="radio"]:has(input:checked) p { color: #FFFFFF !important; font-weight: 600; }

    /* sidebar buttons */
    [data-testid="stSidebar"] .stButton > button { border-color: rgba(255,255,255,.28) !important; color: #E6EBF2 !important; background: transparent !important; }
    [data-testid="stSidebar"] .stButton > button:hover { border-color: rgba(255,255,255,.6) !important; background: rgba(255,255,255,.08) !important; color:#FFFFFF !important; }

    /* ── PRIMARY BUTTONS (both old and new Streamlit test-ids) ── */
    [data-testid="baseButton-primary"], [data-testid="stBaseButton-primary"],
    [data-testid="stSidebar"] [data-testid="stBaseButton-primary"], [data-testid="stSidebar"] [data-testid="baseButton-primary"] {
        background: var(--accent-gold) !important; border-color: var(--accent-gold) !important; color: #FFFFFF !important; font-weight: 600 !important;
    }
    [data-testid="baseButton-primary"]:hover, [data-testid="stBaseButton-primary"]:hover,
    [data-testid="stSidebar"] [data-testid="stBaseButton-primary"]:hover, [data-testid="stSidebar"] [data-testid="baseButton-primary"]:hover {
        background: #0A5A47 !important; border-color: #0A5A47 !important; color: #FFFFFF !important;
    }
    [data-testid="stBaseButton-primary"] p, [data-testid="baseButton-primary"] p { color: #FFFFFF !important; }

    /* ── TABS: quiet text tabs with a green underline ── */
    .stTabs [data-baseweb="tab-list"] { background: transparent !important; border-bottom: 1px solid var(--border) !important; gap: 26px !important; padding: 0 !important; }
    .stTabs [data-baseweb="tab"] {
        height: 44px !important; padding: 0 2px !important; background: transparent !important;
        font-size: 14px !important; font-weight: 500 !important; letter-spacing: 0 !important; text-transform: none !important;
        color: var(--text-secondary) !important;
    }
    .stTabs [data-baseweb="tab"]:hover { color: var(--accent-gold) !important; }
    .stTabs [aria-selected="true"] { color: var(--accent-gold) !important; font-weight: 600 !important; }
    .stTabs [data-baseweb="tab-highlight"] { background-color: var(--accent-gold) !important; height: 2px !important; }
    .stTabs [data-baseweb="tab-border"] { display: none !important; }

    /* ── PAGE HEADER + STAT CARDS ── */
    .eq-ph { padding: 4px 0 22px; }
    .eq-eyebrow { font-family: 'IBM Plex Mono', monospace; font-size: 11px; letter-spacing: .09em; text-transform: uppercase; color: #5E6B64; margin: 0; }
    .eq-h1 { font-family: var(--font-serif,'Fraunces',serif); font-size: 34px; font-weight: 600; line-height: 1.1; margin: 6px 0 0; color: var(--text-primary); }
    .eq-stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(200px,100%), 1fr)); gap: 14px; margin: 4px 0 20px; }
    .eq-stat { background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; }
    .eq-stat-label { font-family: 'IBM Plex Mono', monospace; font-size: 11px; letter-spacing: .09em; text-transform: uppercase; color: #5E6B64; margin: 0; }
    .eq-stat-value { font-family: var(--font-serif,'Fraunces',serif); font-size: 28px; font-weight: 600; margin-top: 8px; line-height: 1.1; color: var(--text-primary); font-variant-numeric: lining-nums tabular-nums; }
    .eq-stat-sub { font-size: 13px; margin-top: 4px; color: #5E6B64; }
    .eq-pos { color: #176B49 !important; } .eq-neg { color: #A23B41 !important; }
    .eq-pf-head { display:flex; align-items:center; gap:10px; padding: 2px 0 12px; }
    .eq-pf-head .eq-dot { width:10px; height:10px; border-radius:50%; flex:none; }
    .eq-pf-name { font-family: var(--font-serif,'Fraunces',serif); font-size: 20px; font-weight: 600; color: var(--text-primary); }
    .eq-pf-holder { font-size: 13px; color: #5E6B64; }
    /* button labels: never cut off with "…" */
    .stButton button p, [data-testid="stFormSubmitButton"] button p {
        white-space: nowrap; overflow: visible !important; text-overflow: clip !important;
    }
    .stButton > button { letter-spacing: .4px !important; padding: .4rem .7rem !important; min-height: 38px; }
    /* Main action buttons. Selector is deliberately specific: the general .stButton rules use !important. */
    html body .stApp button[kind^="primary"][data-testid], html body .stApp .stButton > button[kind="primary"] {
        background: var(--accent-green) !important; border-color: var(--accent-green) !important; color: #FFFFFF !important; }
    html body .stApp button[kind^="primary"][data-testid] * { color: #FFFFFF !important; }
    @media (max-width: 640px) {
        .block-container { padding-left: .8rem !important; padding-right: .8rem !important; }
        [data-testid="stForm"] { padding: 14px !important; }
    }
    </style>""", unsafe_allow_html=True)


def safe_get(val, default=None):
    try:
        if val is None or (isinstance(val, float) and np.isnan(val)): return default
        return val
    except: return default

def pct(val):
    if val is None: return "N/A"
    return f"{val*100:.1f}%"

def fmt_cr(val):
    if val is None: return "N/A"
    if _values_hidden(): return "••••••"
    if abs(val) >= 1e7: return f"₹{val/1e7:.1f}Cr"
    if abs(val) >= 1e5: return f"₹{val/1e5:.1f}L"
    return f"₹{val:.0f}"

def _values_hidden():
    try:
        import streamlit as _st
        return _st.session_state.get("values_hidden", True)
    except Exception:
        return False

def fmt_inr(val):
    if _values_hidden():
        return "••••••"
    if abs(val) >= 1e7: return f"₹{val/1e7:.1f}Cr"
    if abs(val) >= 1e5: return f"₹{val/1e5:.1f}L"
    return f"₹{val:,.0f}"

def money(val, signed=False):
    """Exact rupees, respecting the hide-values switch. Use for every personal amount."""
    if _values_hidden():
        return "••••••"
    val = num(val)
    sign = "−" if val < 0 else ("+" if signed else "")
    return f"{sign}₹{abs(val):,.0f}"

def score_to_badge_html(score_100):
    if score_100 >= 75: grade, cls = "A", "grade-A"
    elif score_100 >= 60: grade, cls = "B", "grade-B"
    elif score_100 >= 45: grade, cls = "C", "grade-C"
    else: grade, cls = "D", "grade-D"
    return f'<span class="grade {cls}">{grade}</span>'

def score_fill(score_100):
    if score_100 >= 70: return "linear-gradient(90deg,#00c87a,#00d4ff)"
    elif score_100 >= 50: return "linear-gradient(90deg,#0090ff,#00d4ff)"
    elif score_100 >= 35: return "linear-gradient(90deg,#ffb000,#ff6b35)"
    else: return "linear-gradient(90deg,#ff3b5c,#ff6b35)"

def score_bar_html(score_100):
    color = score_fill(score_100)
    return f"""<div class="score-bar">
        <div class="score-track"><div class="score-fill" style="width:{score_100}%;background:{color};"></div></div>
        <div class="score-num">{score_100}</div>
    </div>"""

def decision_badge(decision):
    cls = {"BUY":"badge-buy","HOLD":"badge-hold","AVOID":"badge-avoid"}.get(decision,"badge-hold")
    return f'<span class="badge {cls}">{_esc(decision)}</span>'

def portfolio_totals(stocks):
    """(invested, value, pnl, pnl %, unpriced count) — the one place these are computed.
    Unpriced stocks count at cost."""
    inv = sum(num(s.get("invested")) for s in stocks)
    val = sum(holding_value(s) for s in stocks)
    return inv, val, val - inv, (val - inv) / inv * 100 if inv > 0 else 0.0, sum(1 for s in stocks if not has_price(s))

def unpriced_note(n):
    if n:
        st.caption(f"ℹ️ {n} stock{'s have' if n != 1 else ' has'} no live price and {'are' if n != 1 else 'is'} counted at cost. "
                   "Check the ticker, or run Analyze to try again.")

def avg_score_of(results):
    ok = [r["score_100"] for r in results if not r.get("error")]
    return round(np.mean(ok)) if ok else None

def portfolio_color(idx): return PORTFOLIO_COLORS[idx % len(PORTFOLIO_COLORS)]

# ─────────────────────────────────────────────
# DIVIDEND FUNCTIONS
# ─────────────────────────────────────────────
@st.cache_data(ttl=3600, show_spinner=False)
def _dividend_source(ticker):
    """Raises on failure, so failures are not cached."""
    stock = yf.Ticker(ticker)
    return stock.info or {}, stock.dividends

def fetch_dividend_data(ticker_symbol, qty=0):
    """3 years of dividend history. total_received assumes today's quantity was held throughout."""
    result = {
        "yield_pct": None,
        "history": {},        # {year: total_dividend_per_share}
        "total_received": 0,  # qty * dividends received
        "consistency": "NO_DIV",
        "consistency_label": "No Dividend",
        "last_dividend": None,
        "forward_annual": None,
    }
    try:
        info, dividends = _dividend_source(ticker_symbol)

        # Forward annual dividend
        result["forward_annual"] = safe_get(info.get("dividendRate"))

        # Yield = annual dividend / price. (Yahoo's own dividendYield field has changed
        # between fraction and percent across yfinance versions, so it isn't used.)
        price = num(info.get("currentPrice")) or num(info.get("regularMarketPrice")) or num(info.get("previousClose"))
        annual = num(result["forward_annual"])

        # 3-year history
        now = datetime.now()
        start = now - timedelta(days=365*3 + 30)
        if dividends is not None and not dividends.empty:
            # Filter last 3 years
            dividends = dividends.copy()
            dividends.index = pd.to_datetime(dividends.index).tz_localize(None)
            if not annual:
                annual = float(dividends[dividends.index >= pd.Timestamp(now - timedelta(days=365))].sum())
            three_yr_divs = dividends[dividends.index >= pd.Timestamp(start)]

            if not three_yr_divs.empty:
                for year in [now.year - 3, now.year - 2, now.year - 1, now.year]:
                    yr_total = three_yr_divs[three_yr_divs.index.year == year].sum()
                    if yr_total > 0:
                        result["history"][year] = round(yr_total, 2)

                # Total dividends received for user's qty
                result["total_received"] = round(three_yr_divs.sum() * qty, 2)
                result["last_dividend"] = round(float(three_yr_divs.iloc[-1]), 2)

                # Consistency badge
                # The running year may not have paid yet, so judge the last 3 complete years.
                years_with_div = sum(1 for y in range(now.year - 3, now.year)
                                     if dividends[dividends.index.year == y].sum() > 0)
                if years_with_div >= 3:
                    result["consistency"] = "CONSISTENT"
                    result["consistency_label"] = "Consistent Payer"
                elif years_with_div >= 1 or result["history"]:
                    result["consistency"] = "IRREGULAR"
                    result["consistency_label"] = "Irregular Payer"
                else:
                    result["consistency"] = "NO_DIV"
                    result["consistency_label"] = "No Dividend"
            else:
                result["consistency"] = "NO_DIV"
                result["consistency_label"] = "No Dividend"
        else:
            result["consistency"] = "NO_DIV"
            result["consistency_label"] = "No Dividend"
        result["yield_pct"] = annual / price * 100 if annual and price else None
    except Exception:
        _log.warning("Dividend lookup failed for %s", ticker_symbol, exc_info=True)
    return result

def render_dividend_section(div_data):
    """Render the dividend card HTML."""
    badge_cls = {
        "CONSISTENT": "div-badge-consistent",
        "IRREGULAR":  "div-badge-irregular",
        "NO_DIV":     "div-badge-no-div",
    }.get(div_data["consistency"], "div-badge-no-div")

    yield_str = f"{div_data['yield_pct']:.2f}%" if div_data["yield_pct"] else "—"
    last_div_str = f"₹{div_data['last_dividend']}" if div_data["last_dividend"] else "—"
    fwd_str = f"₹{div_data['forward_annual']:.2f}/yr" if div_data["forward_annual"] else "—"
    total_str = fmt_inr(div_data["total_received"]) if div_data["total_received"] > 0 else "—"

    # Build bar chart for 3-year history
    history = div_data.get("history", {})
    max_div = max(history.values()) if history else 1
    now = datetime.now()
    bar_rows = ""
    for yr in [now.year - 2, now.year - 1, now.year]:
        val = history.get(yr, 0)
        width = int(val / max_div * 100) if max_div > 0 and val > 0 else 0
        bar_rows += f"""<div class="div-bar-row">
            <span class="div-bar-year">{yr}</span>
            <div class="div-bar-track"><div class="div-bar-fill" style="width:{width}%;"></div></div>
            <span class="div-bar-val">₹{val:.2f}</span>
        </div>"""

    if not bar_rows:
        bar_rows = '<div style="font-size:11px;color:var(--text-muted);padding:8px 0;">No dividend data available for last 3 years</div>'

    return f"""
    <div class="t-card">
        <div class="t-card-header">
            <div class="t-card-title">💰 DIVIDEND ANALYSIS — 3 YEAR HISTORY</div>
            <span class="{badge_cls}">{div_data['consistency_label'].upper()}</span>
        </div>
        <div style="padding:16px;">
            <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px;">
                <div>
                    <div class="stat-label">DIVIDEND YIELD</div>
                    <div class="stat-value {'green' if div_data['yield_pct'] and div_data['yield_pct']>2 else 'amber' if div_data['yield_pct'] else ''}">{yield_str}</div>
                </div>
                <div>
                    <div class="stat-label">LAST DIVIDEND</div>
                    <div class="stat-value">{last_div_str}</div>
                </div>
                <div>
                    <div class="stat-label">FWD ANNUAL</div>
                    <div class="stat-value">{fwd_str}</div>
                </div>
                <div>
                    <div class="stat-label">TOTAL RCVD (3Y)</div>
                    <div class="stat-value cyan">{total_str}</div>
                    <div class="stat-sub">if you held today's qty throughout</div>
                </div>
            </div>
            <div class="sec-hdr">3-YEAR DIVIDEND PER SHARE HISTORY</div>
            {bar_rows}
        </div>
    </div>"""

# ─────────────────────────────────────────────
# TECHNICAL INDICATORS
# ─────────────────────────────────────────────
def compute_indicators(df):
    close, high, low, vol = df["Close"], df["High"], df["Low"], df["Volume"]
    df["SMA20"]  = close.rolling(20).mean()
    df["SMA50"]  = close.rolling(50).mean()
    df["SMA200"] = close.rolling(200).mean()
    delta = close.diff()
    gain  = delta.clip(lower=0).rolling(14).mean()
    loss  = (-delta.clip(upper=0)).rolling(14).mean()
    rs    = gain / loss.replace(0, np.nan)
    df["RSI"] = 100 - (100 / (1 + rs))
    ema12, ema26 = close.ewm(span=12, adjust=False).mean(), close.ewm(span=26, adjust=False).mean()
    df["MACD"] = ema12 - ema26
    df["MACD_Signal"] = df["MACD"].ewm(span=9, adjust=False).mean()
    df["MACD_Hist"]   = df["MACD"] - df["MACD_Signal"]
    tr1 = high - low
    tr2 = (high - close.shift()).abs()
    tr3 = (low  - close.shift()).abs()
    df["ATR"] = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1).rolling(14).mean()
    sma20, std20 = close.rolling(20).mean(), close.rolling(20).std()
    df["BB_Upper"] = sma20 + 2*std20
    df["BB_Lower"] = sma20 - 2*std20
    df["BB_Mid"]   = sma20
    df["Vol_MA20"] = vol.rolling(20).mean()
    df["Support"]       = low.rolling(60, min_periods=1).min()
    df["StrongSupport"] = low.rolling(120, min_periods=1).min()
    df["Resistance"]    = high.rolling(60, min_periods=1).max()
    return df

# ─────────────────────────────────────────────
# SCORING
# ─────────────────────────────────────────────
def technical_score(df, info):
    score, reasons, warnings_list = 0, [], []
    row   = df.iloc[-1]
    price = row["Close"]
    sma200, sma50, sma20 = row["SMA200"], row["SMA50"], row["SMA20"]
    rsi, macd, macd_s     = row["RSI"], row["MACD"], row["MACD_Signal"]
    atr, support          = row["ATR"], row["Support"]

    if not np.isnan(sma200):
        if price > sma200 * 1.02:
            score += 1; reasons.append("✅ Price comfortably above 200 DMA — strong long-term uptrend")
        elif price > sma200:
            score += 0.5; reasons.append("⚠️ Price slightly above 200 DMA — weak uptrend")
        else:
            warnings_list.append("❌ Price below 200 DMA — long-term downtrend")

    if not np.isnan(sma50) and not np.isnan(sma200):
        if sma50 > sma200:
            score += 0.5; reasons.append("✅ Golden Cross: 50 DMA above 200 DMA — bullish structure")
        else:
            warnings_list.append("❌ Death Cross: 50 DMA below 200 DMA — bearish structure")

    if not np.isnan(rsi):
        if 45 <= rsi <= 65:
            score += 1; reasons.append(f"✅ RSI at {rsi:.0f} — healthy momentum zone (45–65)")
        elif rsi < 35:
            score += 0.5; reasons.append(f"⚠️ RSI oversold at {rsi:.0f} — potential bounce")
        elif rsi > 75:
            warnings_list.append(f"❌ RSI overbought at {rsi:.0f} — avoid chasing")
        else:
            score += 0.3; reasons.append(f"✅ RSI at {rsi:.0f} — neutral zone")

    if not np.isnan(macd) and not np.isnan(macd_s):
        if macd > macd_s:
            score += 1; reasons.append("✅ MACD bullish crossover — positive momentum")
        else:
            warnings_list.append("❌ MACD bearish — negative momentum")

    if not np.isnan(atr) and not np.isnan(support):
        upside   = (row["Resistance"] - price) / price
        downside = (price - support) / price
        if upside > downside * 1.5:
            score += 1; reasons.append(f"✅ Favorable risk-reward: {upside*100:.1f}% upside vs {downside*100:.1f}% downside")
        elif upside > downside:
            score += 0.5; reasons.append(f"⚠️ Moderate risk-reward: {upside*100:.1f}% upside vs {downside*100:.1f}% downside")
        else:
            warnings_list.append(f"❌ Poor risk-reward: only {upside*100:.1f}% upside vs {downside*100:.1f}% downside")

    if not np.isnan(sma20):
        if price > sma20:
            score += 0.5; reasons.append("✅ Price above 20 DMA — short-term bullish")
        else:
            warnings_list.append("❌ Price below 20 DMA — short-term bearish")

    return round(min(score, 5), 1), reasons, warnings_list


def fundamental_score(info):
    score, reasons, warnings_list = 0, [], []
    pe = safe_get(info.get("trailingPE"))
    if pe:
        if pe < 15:    score += 1.5; reasons.append(f"✅ PE {pe:.1f}x — attractively valued (<15x)")
        elif pe < 25:  score += 1.0; reasons.append(f"✅ PE {pe:.1f}x — reasonably valued (15–25x)")
        elif pe < 40:  score += 0.5; reasons.append(f"⚠️ PE {pe:.1f}x — moderately expensive (25–40x)")
        else:          warnings_list.append(f"❌ PE {pe:.1f}x — overvalued (>40x)")

    roe = safe_get(info.get("returnOnEquity"))
    if roe:
        if roe > 0.20: score += 1;   reasons.append(f"✅ ROE {pct(roe)} — excellent capital efficiency (>20%)")
        elif roe>0.12: score += 0.5; reasons.append(f"⚠️ ROE {pct(roe)} — adequate (12–20%)")
        else:          warnings_list.append(f"❌ ROE {pct(roe)} — low (<12%)")

    de = safe_get(info.get("debtToEquity"))
    if de is not None:
        if de < 30:    score += 1;   reasons.append(f"✅ D/E {de:.1f} — low leverage")
        elif de < 100: score += 0.5; reasons.append(f"⚠️ D/E {de:.1f} — moderate leverage")
        else:          warnings_list.append(f"❌ D/E {de:.1f} — high leverage")

    rg = safe_get(info.get("revenueGrowth"))
    if rg:
        if rg > 0.15:  score += 1;   reasons.append(f"✅ Revenue growth {pct(rg)} — strong")
        elif rg > 0.05:score += 0.5; reasons.append(f"⚠️ Revenue growth {pct(rg)} — moderate")
        else:          warnings_list.append(f"❌ Revenue growth {pct(rg)} — slow")

    margin = safe_get(info.get("profitMargins"))
    if margin:
        if margin > 0.15:  score += 0.5; reasons.append(f"✅ Net margin {pct(margin)} — high profitability")
        elif margin > 0.05:score += 0.3; reasons.append(f"⚠️ Net margin {pct(margin)} — thin margins")
        else:              warnings_list.append(f"❌ Net margin {pct(margin)} — very thin margins")

    return round(min(score, 5), 1), reasons, warnings_list


def parse_screener(t):
    """Read the figures from a Screener.in company page. A figure that isn't found
    stays None — it is never guessed from nearby text."""
    R = {"pe":None,"roe":None,"roce":None,"sales_growth":None,"promoter_pct":None,"ok":False}

    def ratio(label):
        m = re.search(r'<span class="name">\s*' + label + r'\s*</span>(.*?)</li>', t, re.S | re.I)
        n = re.search(r'<span class="number">\s*(-?[\d,.]+)', m.group(1)) if m else None
        return num(n.group(1), None) if n else None
    R["pe"] = ratio(r"Stock P/E")
    for key, label in (("roe", "ROE"), ("roce", "ROCE")):
        v = ratio(label)
        R[key] = v / 100 if v is not None else None
    m = re.search(r'Compounded Sales Growth(.*?)</table>', t, re.S | re.I)
    m = re.search(r'TTM:?\s*</td>\s*<td[^>]*>\s*(-?[\d.]+)\s*%', m.group(1), re.S | re.I) if m else None
    if m: R["sales_growth"] = float(m.group(1)) / 100
    m = re.search(r'id="shareholding"(.*?)</section>', t, re.S | re.I)
    m = re.search(r'Promoters.*?</tr>', m.group(1), re.S | re.I) if m else None
    pcts = re.findall(r'<td[^>]*>\s*([\d.]+)\s*%', m.group(0)) if m else []
    if pcts: R["promoter_pct"] = float(pcts[-1])                     # latest quarter
    R["ok"] = any(v is not None for k, v in R.items() if k != "ok")
    return R

@st.cache_data(ttl=6*3600, show_spinner=False)
def _screener_page(sym):
    for suffix in ("/consolidated/", "/"):
        r = requests.get(f"https://www.screener.in/company/{sym}{suffix}", headers={"User-Agent":"Mozilla/5.0"}, timeout=8)
        if r.status_code == 200:
            R = parse_screener(r.text)
            if R["pe"] is not None or suffix == "/":
                return R
    raise ValueError(f"no Screener page for {sym}")

def fetch_screener_data(ticker):
    try:
        return _screener_page(requests.utils.quote(ticker.replace(".NS","").replace(".BO","")))
    except Exception:
        _log.info("Screener data unavailable for %s", ticker, exc_info=True)
        return parse_screener("")


@st.cache_data(ttl=3600, show_spinner=False)
def _fetch_ticker_info_cached(ticker):
    """Cached .info lookup — used for peer comparison so the same 4 sector
    peers aren't re-fetched from Yahoo on every single stock analysis."""
    return yf.Ticker(ticker).info or {}

def peer_comparison_score(ticker, info, screener):
    """Compare stock vs sector peers. Returns 0-15 pts."""
    PEERS = {
        "IT":["TCS.NS","INFY.NS","WIPRO.NS","HCLTECH.NS","TECHM.NS"],
        "Banking":["HDFCBANK.NS","ICICIBANK.NS","SBIN.NS","KOTAKBANK.NS","AXISBANK.NS"],
        "Energy":["RELIANCE.NS","ONGC.NS","BPCL.NS","IOC.NS"],
        "Auto":["MARUTI.NS","TMPV.NS","M&M.NS","BAJAJ-AUTO.NS","HEROMOTOCO.NS"],
        "Pharma":["SUNPHARMA.NS","DRREDDY.NS","CIPLA.NS","DIVISLAB.NS"],
        "FMCG":["HINDUNILVR.NS","ITC.NS","NESTLEIND.NS","BRITANNIA.NS","DABUR.NS"],
        "NBFC":["BAJFINANCE.NS","BAJAJFINSV.NS","MUTHOOTFIN.NS","CHOLAFIN.NS"],
    }
    reasons, warnings_list = [], []
    yf_sector = safe_get(info.get("sector"),"")
    peers = []
    for sec, tlist in PEERS.items():
        if ticker in tlist:
            peers = [t for t in tlist if t != ticker][:4]; break
    if not peers:
        ys = yf_sector.lower()
        if any(w in ys for w in ["tech","software","it"]): peers = [t for t in PEERS["IT"] if t!=ticker][:4]
        elif any(w in ys for w in ["bank","financial"]): peers = [t for t in PEERS["Banking"] if t!=ticker][:4]
        elif any(w in ys for w in ["pharma","health"]): peers = [t for t in PEERS["Pharma"] if t!=ticker][:4]
        elif any(w in ys for w in ["auto","vehicle"]): peers = [t for t in PEERS["Auto"] if t!=ticker][:4]
        elif any(w in ys for w in ["fmcg","consumer","food"]): peers = [t for t in PEERS["FMCG"] if t!=ticker][:4]
    if not peers:
        return 8, ["No sector peers found — neutral score applied"], [], []

    peer_pes, peer_roes, peer_sgs = [], [], []
    peer_details = []
    for p in peers:
        try:
            pi = _fetch_ticker_info_cached(p)
            peer_details.append({"ticker":p,"name":safe_get(pi.get("shortName"),p),
                "pe":safe_get(pi.get("trailingPE")), "roe":safe_get(pi.get("returnOnEquity")),
                "sg":safe_get(pi.get("revenueGrowth")), "r1y":safe_get(pi.get("52WeekChange"))})
            if safe_get(pi.get("trailingPE")): peer_pes.append(pi["trailingPE"])
            if safe_get(pi.get("returnOnEquity")): peer_roes.append(pi["returnOnEquity"])
            if safe_get(pi.get("revenueGrowth")): peer_sgs.append(pi["revenueGrowth"])
        except: pass

    score = 0
    pe_self  = screener.get("pe") or safe_get(info.get("trailingPE"))
    roe_self = screener.get("roe") or safe_get(info.get("returnOnEquity"))
    sg_self  = screener.get("sales_growth") or safe_get(info.get("revenueGrowth"))

    if pe_self and peer_pes:
        med = float(np.median(peer_pes))
        if pe_self < med*0.75: score+=5; reasons.append(f"P/E {pe_self:.1f}x is 25%+ below sector median {med:.1f}x — clear value vs peers")
        elif pe_self < med*0.95: score+=3; reasons.append(f"P/E {pe_self:.1f}x below sector median {med:.1f}x — modest discount")
        elif pe_self <= med*1.1: score+=2; reasons.append(f"P/E {pe_self:.1f}x in-line with sector median {med:.1f}x")
        else: warnings_list.append(f"P/E {pe_self:.1f}x premium to sector median {med:.1f}x — expensive vs peers")
    if roe_self and peer_roes:
        med = float(np.median(peer_roes))
        if roe_self > med*1.35: score+=5; reasons.append(f"ROE {pct(roe_self)} well above sector median {pct(med)} — superior capital efficiency")
        elif roe_self > med*1.1: score+=3; reasons.append(f"ROE {pct(roe_self)} above sector median {pct(med)}")
        elif roe_self >= med*0.85: score+=2; reasons.append(f"ROE {pct(roe_self)} broadly in-line with sector")
        else: warnings_list.append(f"ROE {pct(roe_self)} below sector median {pct(med)}")
    if sg_self is not None and peer_sgs:
        med = float(np.median(peer_sgs))
        if sg_self > med*1.4: score+=5; reasons.append(f"Revenue growth {pct(sg_self)} outpacing sector median {pct(med)} significantly")
        elif sg_self > med*1.1: score+=3; reasons.append(f"Revenue growth {pct(sg_self)} above sector median {pct(med)}")
        elif sg_self >= med*0.7: score+=2; reasons.append(f"Revenue growth {pct(sg_self)} broadly in-line with sector")
        else: warnings_list.append(f"Revenue growth {pct(sg_self)} lagging sector median {pct(med)}")
    if not peer_pes and not peer_roes: score = 8; reasons.append("Limited peer data — neutral assumption")
    return min(round(score,1), 15), reasons, warnings_list, peer_details


def historical_pattern_score(df, info):
    """Score multi-timeframe price history + volatility + drawdown. Returns 0-10 pts."""
    score, reasons, warnings_list = 0, [], []
    close = df["Close"]
    row = df.iloc[-1]

    def r(col):
        v = row.get(col, np.nan)
        return float(v) if not (isinstance(v,float) and np.isnan(v)) else None

    # Add return columns if not present
    if "Return1M" not in df.columns: df["Return1M"] = close.pct_change(21)
    if "Return3M" not in df.columns: df["Return3M"] = close.pct_change(63)
    if "Return6M" not in df.columns: df["Return6M"] = close.pct_change(126)
    if "Volatility" not in df.columns: df["Volatility"] = close.pct_change().rolling(60).std()*np.sqrt(252)
    row = df.iloc[-1]

    r1m = float(df["Return1M"].iloc[-1]) if not np.isnan(df["Return1M"].iloc[-1]) else None
    r3m = float(df["Return3M"].iloc[-1]) if not np.isnan(df["Return3M"].iloc[-1]) else None
    r1y = safe_get(info.get("52WeekChange"))
    vola= float(df["Volatility"].iloc[-1]) if not np.isnan(df["Volatility"].iloc[-1]) else None

    positives = sum(1 for v in [r1m,r3m,r1y] if v is not None and v>0)
    negatives = sum(1 for v in [r1m,r3m,r1y] if v is not None and v<=0)
    if positives >= 3: score+=4; reasons.append(f"All timeframes positive: 1M {(r1m or 0)*100:+.0f}% / 3M {(r3m or 0)*100:+.0f}% / 1Y {(r1y or 0)*100:+.0f}%")
    elif positives >= 2: score+=2; reasons.append(f"Mostly positive across timeframes: 1M {(r1m or 0)*100:+.0f}% / 3M {(r3m or 0)*100:+.0f}%")
    elif negatives >= 3: warnings_list.append(f"All timeframes negative: 1M {(r1m or 0)*100:+.0f}% / 3M {(r3m or 0)*100:+.0f}%")
    else: score+=1; reasons.append("Mixed multi-timeframe signals")

    if vola:
        if vola<0.25: score+=3; reasons.append(f"Low volatility {vola*100:.0f}% — stable, low-risk mover")
        elif vola<0.40: score+=2; reasons.append(f"Moderate volatility {vola*100:.0f}% — acceptable risk")
        elif vola<0.60: score+=1; reasons.append(f"High volatility {vola*100:.0f}% — size carefully")
        else: warnings_list.append(f"Very high volatility {vola*100:.0f}% — speculative profile")

    if len(df)>=252:
        peak = close.rolling(252).max().iloc[-1]
        dd   = (row["Close"]-peak)/peak
        if dd>-0.05: score+=3; reasons.append(f"Near 52w high ({dd*100:.1f}%) — strong trend")
        elif dd>-0.15: score+=2; reasons.append(f"{dd*100:.1f}% from 52w high — healthy pullback")
        elif dd>-0.30: score+=1; reasons.append(f"{dd*100:.1f}% from 52w high — moderate correction")
        else: warnings_list.append(f"{dd*100:.1f}% from 52w high — deep drawdown risk")

    return min(round(score,1),10), reasons, warnings_list


def compute_projection(info, tech_s, fund_s, current_price):
    base_cagr = 10
    pe    = safe_get(info.get("trailingPE"), 25)
    roe   = safe_get(info.get("returnOnEquity"), 0.10)
    rev_g = safe_get(info.get("revenueGrowth"), 0.08)
    if pe < 15:    base_cagr += 4
    elif pe < 25:  base_cagr += 2
    elif pe > 40:  base_cagr -= 4
    if roe > 0.20: base_cagr += 3
    elif roe>0.12: base_cagr += 1
    if rev_g > 0.15: base_cagr += 3
    elif rev_g > 0.05: base_cagr += 1
    elif rev_g < 0:    base_cagr -= 3
    base_cagr += (tech_s - 2.5) * 1.5 + (fund_s - 2.5) * 1.5
    cagr = max(2, min(35, round(base_cagr, 1)))
    proj_3y = current_price * ((1 + cagr/100)**3)
    return cagr, proj_3y


def compute_buy_plan(df, info):
    row   = df.iloc[-1]
    price = float(row["Close"])
    atr   = float(row["ATR"]) if not np.isnan(row["ATR"]) else price * 0.02
    return {
        "current":        round(price, 2),
        "support":        round(float(row["Support"]), 2),
        "strong_support": round(float(row["StrongSupport"]), 2),
        "stop_loss":      round(price - 2*atr, 2),
        "atr":            round(atr, 2),
        "resistance":     round(float(row["Resistance"]), 2),
    }

# ─────────────────────────────────────────────
# SENTIMENT & NEWS
# ─────────────────────────────────────────────
_POS_RE = re.compile(r"\b(" + "|".join(POSITIVE_WORDS) + r")(s|es|ed|ing)?\b", re.I)
_NEG_RE = re.compile(r"\b(" + "|".join(NEGATIVE_WORDS) + r")(s|es|ed|ing)?\b", re.I)
NO_NEWS = "No recent news"

def headline_balance(h):
    """Positive minus negative words, whole words only ('window' is not 'win')."""
    return len(_POS_RE.findall(h)) - len(_NEG_RE.findall(h))

def headline_tag(h):
    b = headline_balance(h)
    return ('<span class="sent-pos">POSITIVE</span>' if b > 0 else
            '<span class="sent-neg">NEGATIVE</span>' if b < 0 else '<span class="sent-neu">NEUTRAL</span>')

def analyze_sentiment(headlines):
    if not headlines: return 0, NO_NEWS
    avg = sum(headline_balance(h) for h in headlines) / len(headlines)
    if avg >= 1.5:    return avg, "Strongly Positive"
    elif avg >= 0.5:  return avg, "Positive"
    elif avg >= -0.4: return avg, "Neutral"
    elif avg >= -1.5: return avg, "Negative"
    else:             return avg, "Strongly Negative"

def parse_news_rss(content):
    from xml.etree import ElementTree
    root = ElementTree.fromstring(content)
    titles = [(i.findtext("title") or "").strip() for i in root.iter("item")]
    return [t for t in titles if len(t) > 15][:8]

@st.cache_data(ttl=1800, show_spinner=False)
def _news(ticker_symbol):
    r = requests.get("https://feeds.finance.yahoo.com/rss/2.0/headline",
                     params={"s": ticker_symbol, "region": "IN", "lang": "en-IN"},
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
    r.raise_for_status()
    return parse_news_rss(r.content)

def fetch_news(ticker_symbol, company_name=None):
    """Real headlines only; an empty list when there are none."""
    try:
        return _news(ticker_symbol)
    except Exception:
        _log.info("News unavailable for %s", ticker_symbol, exc_info=True)
        return []

def generate_commentary(info, df, tech_s, fund_s, score_100, cagr, bp, sent_label):
    price  = df["Close"].iloc[-1]
    name   = safe_get(info.get("longName"), info.get("shortName", "This company"))
    sector = safe_get(info.get("sector"), "N/A")
    pe, roe = safe_get(info.get("trailingPE")), safe_get(info.get("returnOnEquity"))
    decision = decision_for(score_100)
    lines = []
    if decision == "BUY":
        lines.append(f"**{name}** scores well on this app's checks, at {score_100}/100.")
    elif decision == "HOLD":
        lines.append(f"**{name}** shows mixed signals with a score of {score_100}/100. Some checks pass and others don't.")
    else:
        lines.append(f"**{name}** shows weakness across multiple dimensions with a score of {score_100}/100. Review the warnings before adding more.")
    rsi = df["RSI"].iloc[-1]
    macd_bull = df["MACD"].iloc[-1] > df["MACD_Signal"].iloc[-1]
    s200 = df["SMA200"].iloc[-1]
    dma = "has too little history for a 200 DMA" if np.isnan(s200) else f"is {'above' if price > s200 else 'below'} its 200 DMA"
    lines.append(f"**Technically**, the stock {dma}, RSI at {rsi:.0f} ({'healthy' if 40<rsi<70 else 'extended' if rsi>70 else 'oversold'}), MACD {'bullish' if macd_bull else 'bearish'}. Technicals: {tech_s}/5.")
    lines.append(f"**Fundamentally**, {sector} sector with {'PE of '+str(round(pe,1)) if pe else 'PE N/A'}, ROE {pct(roe) if roe else 'N/A'}. Fundamentals: {fund_s}/5.")
    lines.append(f"**3-Year illustration**: if the price grew {cagr}% a year (a rule-of-thumb rate, not a forecast) it would reach ₹{bp['current']*((1+cagr/100)**3):.0f} by {datetime.now().year+3}.")
    lines.append(f"**News**: {sent_label}." if sent_label == NO_NEWS else f"**News**: {sent_label}, based on words in recent headlines.")
    lines.append(f"**Risk**: Stop loss ₹{bp['stop_loss']} (2× ATR). Staggered entry: 40% at ₹{bp['current']}, 30% at ₹{bp['support']}, 30% at ₹{bp['strong_support']}.")
    return "\n\n".join(lines)

# ─────────────────────────────────────────────
# CHART
# ─────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────
# FIBONACCI RETRACEMENT
# ─────────────────────────────────────────────────────────────────
def compute_fibonacci(df):
    """Compute Fibonacci retracement levels from swing high/low in df."""
    high = float(df["High"].max())
    low  = float(df["Low"].min())
    diff = high - low
    return {
        "f0":    high,
        "f236":  high - 0.236 * diff,
        "f382":  high - 0.382 * diff,
        "f500":  high - 0.500 * diff,
        "f618":  high - 0.618 * diff,
        "f786":  high - 0.786 * diff,
        "f1000": low,
        "high":  high,
        "low":   low,
    }

# ─────────────────────────────────────────────────────────────────
# DYNAMIC SUPPORT / RESISTANCE  (pivot-based)
# ─────────────────────────────────────────────────────────────────
def compute_sr_levels(df, n_levels=3):
    """
    Find significant S/R levels by clustering pivot highs/lows.
    Returns dict with lists of support and resistance price levels.
    """
    highs = df["High"].values
    lows  = df["Low"].values
    close = df["Close"].values
    price = close[-1]

    pivot_highs, pivot_lows = [], []
    window = 5
    for i in range(window, len(df) - window):
        if highs[i] == max(highs[i-window:i+window+1]):
            pivot_highs.append(highs[i])
        if lows[i] == min(lows[i-window:i+window+1]):
            pivot_lows.append(lows[i])

    def cluster(levels, tol=0.015):
        if not levels: return []
        levels = sorted(levels)
        clusters = []
        group = [levels[0]]
        for v in levels[1:]:
            if (v - group[-1]) / group[-1] < tol:
                group.append(v)
            else:
                clusters.append(sum(group)/len(group))
                group = [v]
        clusters.append(sum(group)/len(group))
        return clusters

    all_sr = cluster(pivot_highs + pivot_lows)
    supports   = sorted([v for v in all_sr if v < price * 0.999], reverse=True)[:n_levels]
    resistances= sorted([v for v in all_sr if v > price * 1.001])[:n_levels]
    return {"supports": supports, "resistances": resistances}

# ─────────────────────────────────────────────────────────────────
# ENHANCED CHART  (Fibonacci + dynamic S/R + term-aware MAs)
# ─────────────────────────────────────────────────────────────────
def build_chart_enhanced(df, bp, show_fib=True, show_sr=True, term_view="All Indicators"):
    fig = make_subplots(
        rows=3, cols=1, row_heights=[0.60, 0.20, 0.20],
        shared_xaxes=True, vertical_spacing=0.03,
        subplot_titles=("", "Volume", "RSI (14)")
    )

    # ── Candlestick ───────────────────────────────────────────
    fig.add_trace(go.Candlestick(
        x=df.index, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"],
        name="Price",
        increasing_line_color="#00c87a", decreasing_line_color="#ff3b5c",
        increasing_fillcolor="#00c87a",  decreasing_fillcolor="#ff3b5c",
    ), row=1, col=1)

    # ── Moving averages by term ───────────────────────────────
    if "Short" in term_view or "All" in term_view:
        fig.add_trace(go.Scatter(x=df.index, y=df["SMA20"],
            name="20 DMA", line=dict(color="#f59e0b", width=1.5, dash="dot")), row=1, col=1)
    if "Mid" in term_view or "All" in term_view:
        fig.add_trace(go.Scatter(x=df.index, y=df["SMA50"],
            name="50 DMA", line=dict(color="#ffb000", width=1.5)), row=1, col=1)
    if "Long" in term_view or "All" in term_view:
        fig.add_trace(go.Scatter(x=df.index, y=df["SMA200"],
            name="200 DMA", line=dict(color="#0090ff", width=2)), row=1, col=1)

    # ── Bollinger Bands ───────────────────────────────────────
    if "All" in term_view or "Short" in term_view:
        fig.add_trace(go.Scatter(x=df.index, y=df["BB_Upper"],
            name="BB Upper", line=dict(color="rgba(128,128,128,0.6)", width=1, dash="dash"), opacity=0.6), row=1, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=df["BB_Lower"],
            name="BB Lower", line=dict(color="rgba(128,128,128,0.6)", width=1, dash="dash"), opacity=0.6,
            fill="tonexty", fillcolor="rgba(61,82,104,0.05)"), row=1, col=1)

    # ── Fibonacci levels ─────────────────────────────────────
    if show_fib:
        fib = compute_fibonacci(df)
        fib_colors = {
            "f0":   ("#c9a84c", "0% — Swing High"),
            "f236": ("#a78bfa", "23.6%"),
            "f382": ("#60a5fa", "38.2%"),
            "f500": ("#34d399", "50.0%"),
            "f618": ("#f97316", "61.8% — Golden"),
            "f786": ("#f43f5e", "78.6%"),
            "f1000":("#6b7280", "100% — Swing Low"),
        }
        for key, (clr, lbl) in fib_colors.items():
            val = fib[key]
            fig.add_hline(
                y=val, line_color=clr, line_dash="dot", line_width=1,
                annotation_text=f"Fib {lbl} ₹{val:,.0f}",
                annotation_font_color=clr, annotation_font_size=9,
                annotation_position="right",
                row=1, col=1
            )

    # ── Dynamic Support / Resistance ─────────────────────────
    if show_sr:
        sr = compute_sr_levels(df)
        for i, sv in enumerate(sr["supports"]):
            fig.add_hline(
                y=sv, line_color="#00c87a", line_dash="dashdot", line_width=1.2,
                annotation_text=f"S{i+1} ₹{sv:,.0f}",
                annotation_font_color="#00c87a", annotation_font_size=9,
                annotation_position="left",
                row=1, col=1
            )
        for i, rv in enumerate(sr["resistances"]):
            fig.add_hline(
                y=rv, line_color="#ff3b5c", line_dash="dashdot", line_width=1.2,
                annotation_text=f"R{i+1} ₹{rv:,.0f}",
                annotation_font_color="#ff3b5c", annotation_font_size=9,
                annotation_position="left",
                row=1, col=1
            )

    # ── Buy plan levels ───────────────────────────────────────
    fig.add_hline(y=bp["support"],   line_color="#ffb000", line_dash="dot",
        annotation_text=f"Support ₹{bp['support']:,.0f}",
        annotation_font_color="#ffb000", annotation_font_size=9, row=1, col=1)
    fig.add_hline(y=bp["stop_loss"], line_color="#ff3b5c", line_dash="dashdot",
        annotation_text=f"Stop Loss ₹{bp['stop_loss']:,.0f}",
        annotation_font_color="#ff3b5c", annotation_font_size=9, row=1, col=1)

    # ── Volume ────────────────────────────────────────────────
    bar_colors = ["#00c87a" if c >= o else "#ff3b5c"
                  for c, o in zip(df["Close"], df["Open"])]
    fig.add_trace(go.Bar(x=df.index, y=df["Volume"],
        name="Volume", marker_color=bar_colors, opacity=0.6), row=2, col=1)
    fig.add_trace(go.Scatter(x=df.index, y=df["Vol_MA20"],
        name="Vol MA20", line=dict(color="#0090ff", width=1)), row=2, col=1)

    # ── RSI ───────────────────────────────────────────────────
    fig.add_trace(go.Scatter(x=df.index, y=df["RSI"],
        name="RSI", line=dict(color="#a855f7", width=1.5)), row=3, col=1)
    fig.add_hline(y=70, line_color="#ff3b5c", line_dash="dot", row=3, col=1)
    fig.add_hline(y=30, line_color="#00c87a", line_dash="dot", row=3, col=1)
    fig.add_hrect(y0=40, y1=60, fillcolor="rgba(0,200,122,0.04)",
        line_width=0, row=3, col=1)

    # ── MACD histogram (replace second subplot if long term) ──
    if "Long" in term_view or "All" in term_view:
        pass  # keep volume as row2

    # ── Layout ───────────────────────────────────────────────
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#7a90a8", family="Fira Code"),
        showlegend=True,
        legend=dict(bgcolor="rgba(0,0,0,0)", bordercolor="#1e2d3d",
                    borderwidth=1, font=dict(size=10),
                    orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0),
        xaxis_rangeslider_visible=False,
        height=680,
        margin=dict(l=10, r=120, t=40, b=10),
    )
    for i in range(1, 4):
        fig.update_xaxes(gridcolor="rgba(128,128,128,0.15)", showgrid=True, zeroline=False,
                         row=i, col=1, color="rgba(128,128,128,0.6)")
        fig.update_yaxes(gridcolor="rgba(128,128,128,0.15)", showgrid=True, zeroline=False,
                         row=i, col=1, color="rgba(128,128,128,0.6)")
    return fig

def build_stock_chart(df, buy_price, ticker):
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df.index, y=df["Close"], name="Price", line=dict(color="#0090ff", width=2)))
    fig.add_trace(go.Scatter(x=df.index, y=df["SMA50"],  name="50 DMA",  line=dict(color="#ffb000", width=1, dash="dot")))
    fig.add_trace(go.Scatter(x=df.index, y=df["SMA200"], name="200 DMA", line=dict(color="#00c87a", width=1.5)))
    if buy_price > 0:
        fig.add_hline(y=buy_price, line_color="#a855f7", line_dash="dash", annotation_text=f"Buy ₹{buy_price:.0f}", annotation_font_color="#a855f7")
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#7a90a8", family="Fira Code"), height=280,
        margin=dict(l=5, r=5, t=10, b=5), showlegend=True,
        legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(size=10)),
        xaxis=dict(gridcolor="rgba(128,128,128,0.15)", color="rgba(128,128,128,0.6)"),
        yaxis=dict(gridcolor="rgba(128,128,128,0.15)", color="rgba(128,128,128,0.6)")
    )
    return fig

# ─────────────────────────────────────────────
# PORTFOLIO PARSING
# ─────────────────────────────────────────────
KNOWN_MAP = {
    "RELIANCE":"RELIANCE.NS","TCS":"TCS.NS","HDFC BANK":"HDFCBANK.NS",
    "HDFCBANK":"HDFCBANK.NS","INFOSYS":"INFY.NS","INFY":"INFY.NS",
    "WIPRO":"WIPRO.NS","ICICI BANK":"ICICIBANK.NS","SBI":"SBIN.NS",
    "BAJAJ FINANCE":"BAJFINANCE.NS","MARUTI":"MARUTI.NS",
    "TATA MOTORS":"TMPV.NS","ASIAN PAINTS":"ASIANPAINT.NS",
    "KOTAK":"KOTAKBANK.NS","AXIS BANK":"AXISBANK.NS",
    "HINDUSTAN UNILEVER":"HINDUNILVR.NS","HUL":"HINDUNILVR.NS",
    "NESTLE":"NESTLEIND.NS","ITC":"ITC.NS","BHARTI AIRTEL":"BHARTIARTL.NS",
    "ADANI PORTS":"ADANIPORTS.NS","TITAN":"TITAN.NS","ULTRACEMCO":"ULTRACEMCO.NS",
    "TATA STEEL":"TATASTEEL.NS","ONGC":"ONGC.NS","NTPC":"NTPC.NS",
    "POWERGRID":"POWERGRID.NS","L&T":"LT.NS","COAL INDIA":"COALINDIA.NS",
    "SUN PHARMA":"SUNPHARMA.NS","DIVIS":"DIVISLAB.NS","CIPLA":"CIPLA.NS",
    "DR REDDYS":"DRREDDY.NS","APOLLO HOSPITALS":"APOLLOHOSP.NS",
    "BAJAJ AUTO":"BAJAJ-AUTO.NS","HERO MOTOCORP":"HEROMOTOCO.NS",
    "EICHER MOTORS":"EICHERMOT.NS","TATA CONSUMER":"TATACONSUM.NS",
    "HINDALCO":"HINDALCO.NS","JSW STEEL":"JSWSTEEL.NS",
    "GRASIM":"GRASIM.NS","INDUSIND BANK":"INDUSINDBK.NS",
    "TECH MAHINDRA":"TECHM.NS","HAVELLS":"HAVELLS.NS",
    "PIDILITE":"PIDILITIND.NS","ZOMATO":"ETERNAL.NS","ETERNAL":"ETERNAL.NS","PAYTM":"PAYTM.NS",
    "HCLTECH":"HCLTECH.NS","LTI":"LTIM.NS","MPHASIS":"MPHASIS.NS",
    "TATA POWER":"TATAPOWER.NS","ADANI GREEN":"ADANIGREEN.NS",
    "VEDANTA":"VEDL.NS","SAIL":"SAIL.NS","IRCTC":"IRCTC.NS",
    "KOTAK MAHINDRA BANK":"KOTAKBANK.NS","KOTAK BANK":"KOTAKBANK.NS","STATE BANK OF INDIA":"SBIN.NS",
    "LARSEN AND TOUBRO":"LT.NS","LARSEN TOUBRO":"LT.NS","BHARAT ELECTRONICS":"BEL.NS","TATA CONSULTANCY SERVICES":"TCS.NS",
    "RELIANCE INDUSTRIES":"RELIANCE.NS","MARUTI SUZUKI":"MARUTI.NS","MARUTI SUZUKI INDIA":"MARUTI.NS",
    "TITAN COMPANY":"TITAN.NS","NESTLE INDIA":"NESTLEIND.NS","TATA CONSUMER PRODUCTS":"TATACONSUM.NS",
    "HINDALCO INDUSTRIES":"HINDALCO.NS","GRASIM INDUSTRIES":"GRASIM.NS","PIDILITE INDUSTRIES":"PIDILITIND.NS",
    "SUN PHARMACEUTICAL INDUSTRIES":"SUNPHARMA.NS","DIVIS LABORATORIES":"DIVISLAB.NS","HCL TECHNOLOGIES":"HCLTECH.NS",
    "ULTRATECH CEMENT":"ULTRACEMCO.NS","DR REDDYS LABORATORIES":"DRREDDY.NS","POWER GRID CORPORATION OF INDIA":"POWERGRID.NS",
}
# Symbols that changed; older saved portfolios still use the old ones.
RENAMED = {"ZOMATO.NS": "ETERNAL.NS", "TATAMOTORS.NS": "TMPV.NS"}

def _norm_company(name):
    n = str(name).upper().replace("&", " AND ").replace("'", "").replace(".", " ")
    n = re.sub(r"[^A-Z0-9 ]", " ", n)
    n = re.sub(r"\b(LTD|LIMITED|PVT|PRIVATE)\b", " ", n)
    return re.sub(r"\s+", " ", n).strip()

_KNOWN = {_norm_company(k): v for k, v in KNOWN_MAP.items()}

def parse_nse_list(text):
    """NSE EQUITY_L.csv → ({isin: symbol}, {normalised company name: symbol})"""
    df = pd.read_csv(io.StringIO(text))
    df.columns = [c.strip().upper() for c in df.columns]
    syms = df["SYMBOL"].astype(str).str.strip()
    return (dict(zip(df["ISIN NUMBER"].astype(str).str.strip(), syms)),
            {_norm_company(n): s for n, s in zip(df["NAME OF COMPANY"], syms)})

@st.cache_data(ttl=24*3600, show_spinner=False)
def _nse_list():
    r = requests.get("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
    r.raise_for_status()
    return parse_nse_list(r.text)

_nse_retry_at = 0.0

def nse_list():
    global _nse_retry_at
    if datetime.now().timestamp() < _nse_retry_at:
        return {}, {}
    try:
        return _nse_list()
    except Exception:
        _nse_retry_at = datetime.now().timestamp() + 60
        _log.warning("NSE company list unavailable", exc_info=True)
        return {}, {}

def resolve_ticker(name, isin=""):
    """(ticker, certain). ISIN first, then an EXACT company name, then live search.
    certain=False means it is a guess the user must check."""
    by_isin, by_name = nse_list()
    isin = str(isin or "").strip().upper()
    if re.fullmatch(r"IN[A-Z0-9]{10}", isin):
        if isin in by_isin:
            return f"{by_isin[isin]}.NS", True
        hits = search_ticker_live(isin)
        if hits:
            return hits[0][1], True
    n = _norm_company(name)
    if not n:
        return None, False
    if n in _KNOWN:
        return _KNOWN[n], True
    if n in by_name:
        return f"{by_name[n]}.NS", True
    raw = str(name).strip().upper()
    if raw in by_isin.values():
        return f"{raw}.NS", True
    hits = search_ticker_live(str(name))
    if hits:
        exact = [t for label, t in hits if _norm_company(label.split(" — ")[0]) == n]
        return (exact[0], True) if exact else (hits[0][1], False)
    symbol = re.sub(r"[^A-Z0-9&-]", "", raw)
    return (f"{symbol}.NS", False) if symbol else (None, False)

@st.cache_data(ttl=3600, show_spinner=False)
def _yahoo_search(query):
    resp = requests.get(
        "https://query1.finance.yahoo.com/v1/finance/search",
        params={"q": query, "quotesCount": 8, "newsCount": 0, "listsCount": 0},
        headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
    resp.raise_for_status()
    return resp.json().get("quotes", [])

def search_ticker_live(query):
    """Live company-name → ticker search using Yahoo Finance's public search
    endpoint. Returns a list of (label, ticker) for NSE/BSE-listed equities.
    Cached for 1hr per query so repeated searches don't hit Yahoo every keystroke."""
    if not query or len(query.strip()) < 2:
        return []
    try:
        quotes = _yahoo_search(query.strip())
    except Exception:
        return []

    results = []
    for q in quotes:
        sym = q.get("symbol", "")
        if not (sym.endswith(".NS") or sym.endswith(".BO")):
            continue
        name = q.get("shortname") or q.get("longname") or sym
        exch = "NSE" if sym.endswith(".NS") else "BSE"
        results.append((f"{name} — {sym} ({exch})", sym))
    return results

@st.cache_data(ttl=900, show_spinner=False)
def _stock_data(ticker, period):
    stock = yf.Ticker(ticker)
    df = stock.history(period=period)
    df = df.dropna(subset=["Close"]) if not df.empty else df
    if df.empty:
        raise LookupError(ticker)
    return df, stock.info or {}

def fetch_stock_data_cached(ticker, period):
    """(df, info, error_message). Successes are cached for 15 minutes; failures are
    not cached, so trying again really does try again."""
    ticker = RENAMED.get(ticker, ticker)
    try:
        df, info = _stock_data(ticker, period)
        return df, info, None
    except LookupError:
        return None, None, f'No data for "{ticker}". Check the symbol or try again in a minute.'
    except Exception as e:
        _log.warning("Price fetch failed for %s", ticker, exc_info=True)
        msg = f"{type(e).__name__} {e}"
        if "Too Many Requests" in msg or "rate" in msg.lower() or "429" in msg:
            return None, None, "Yahoo Finance is limiting requests right now. Please wait 30-60 seconds and try again."
        return None, None, "Price data could not be fetched. Please try again in a moment."

@st.cache_data(ttl=900, show_spinner=False)
def _last_close(ticker):
    close = yf.Ticker(ticker).history(period="5d")["Close"].dropna()
    if close.empty:
        raise LookupError(ticker)
    return float(close.iloc[-1])

def quick_ltp(ticker):
    """Latest close only (no company info, so it is fast). 0.0 when unavailable."""
    try:
        return _last_close(RENAMED.get(ticker, ticker))
    except Exception:
        _log.info("No price for %s", ticker, exc_info=True)
        return 0.0


def refresh_current_values(stocks):
    """Populate market_value/pnl_broker for a list of stock dicts using a
    quick live-price fetch per ticker — called right after import so
    Current Value and Net Worth are accurate immediately, not only after
    a full manual Analyze run."""
    from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
    ctx = get_script_run_ctx()
    def price(t):
        add_script_run_ctx(ctx=ctx)
        return quick_ltp(t)
    with ThreadPoolExecutor(4) as pool:            # a few at a time, to stay under rate limits
        prices = list(pool.map(price, [s.get("ticker", "") for s in stocks]))
    for s, ltp in zip(stocks, prices):
        if ltp > 0:
            s["ltp"] = round(ltp, 2)
            s["market_value"] = round(num(s.get("qty")) * ltp, 2)
            s["pnl_broker"] = round(s["market_value"] - num(s.get("invested")), 2)
    return stocks


def parse_master_template(file_bytes, fname):
    """
    Robust parser for master template and common Indian broker formats.
    Handles: formula-only rows, None stock names, comma-formatted numbers,
    ₹ symbols, multi-row headers, blank rows.

    Template columns:
    Stock Name | ISIN | Total Qty | Avg Price | LTP | Invested Value | Market Value | P&L | P&L %
    """
    def _safe_float(series_row, col):
        """Extract float from pandas Series — handles NaN, strings with commas/₹."""
        if col is None:
            return 0.0
        try:
            val = series_row[col]
            if val is None or (isinstance(val, float) and pd.isna(val)):
                return 0.0
            cleaned = str(val).replace(',', '').replace('₹', '').replace(' ', '').replace('(', '-').replace(')', '')
            return float(cleaned)
        except:
            return 0.0

    def _safe_str(series_row, col):
        if col is None:
            return ""
        try:
            val = series_row[col]
            if val is None or (isinstance(val, float) and pd.isna(val)):
                return ""
            return str(val).strip()
        except:
            return ""

    try:
        fname_lower = fname.lower()
        df_raw = None

        if fname_lower.endswith(".csv"):
            for enc in ["utf-8", "latin-1", "cp1252"]:
                try:
                    df_raw = pd.read_csv(io.BytesIO(file_bytes), encoding=enc)
                    break
                except:
                    continue
        else:
            # Try header at rows 0–3: some broker files have a title row on top
            for hrow in [0, 1, 2, 3]:
                try:
                    df_try = pd.read_excel(io.BytesIO(file_bytes), header=hrow)
                    cols_lower = " ".join(str(c).lower() for c in df_try.columns)
                    if any(kw in cols_lower for kw in ["stock","name","qty","quantity","company","instrument","isin","scrip"]):
                        df_raw = df_try
                        break
                except:
                    continue
            if df_raw is None:
                df_raw = pd.read_excel(io.BytesIO(file_bytes))

        if df_raw is None:
            return None, "File could not be read. Please ensure it is a valid .xlsx or .csv file."

        # Normalise column names
        df_raw.columns = [str(c).strip() for c in df_raw.columns]

        # Drop completely empty rows
        df_raw = df_raw.dropna(how="all").reset_index(drop=True)

        # Values in the name column that indicate junk/header/total rows
        SKIP = {
            "stock name", "total", "grand total", "nan", "none",
            "company", "company name", "instrument", "scrip", "scrip name",
            "stock", "symbol", "name", "#", "sl.no", "sr.no", "s.no",
            "holdings", "holding", "portfolio", ""
        }

        def find_col(keywords):
            for kw in keywords:
                for c in df_raw.columns:
                    if kw.lower() in str(c).lower():
                        return c
            return None

        col_name = find_col(["stock name", "company name", "instrument", "scrip name",
                              "stock", "company", "name", "symbol"])
        col_isin = find_col(["isin"])
        col_qty  = find_col(["total qty", "net qty", "qty", "quantity", "shares",
                              "units", "no. of shares", "no of shares"])
        col_avg  = find_col(["avg price", "average price", "avg buy", "cost price",
                              "purchase price", "avg cost", "average cost", "avg"])
        col_ltp  = find_col(["ltp", "cmp", "last price", "market price",
                              "current price", "close price", "rate"])
        col_inv  = find_col(["invested value", "invested amount", "cost value",
                              "book value", "purchase value", "total cost", "amount invested"])
        col_mkt  = find_col(["market value", "current value", "present value",
                              "ltp value", "mkt value", "market val"])
        col_pnl  = find_col(["p&l", "pnl", "unrealised", "profit loss",
                              "profit & loss", "gain/loss", "gain loss", "p / l"])

        if not col_name:
            return None, (
                "Could not find a 'Stock Name' or 'Company' column.\n\n"
                f"Columns found in your file: {list(df_raw.columns)}\n\n"
                "Please fill in your stock names in the 'Stock Name' column and re-upload."
            )

        portfolio = []
        skipped   = 0

        for _, row in df_raw.iterrows():
            name = _safe_str(row, col_name)

            # Skip blank names, formula residue, totals, headers
            if not name or name.lower() in SKIP:
                skipped += 1
                continue
            # Skip rows that still look like column headers repeated mid-sheet
            if name.lower() in [str(c).lower().strip() for c in df_raw.columns]:
                skipped += 1
                continue

            qty = _safe_float(row, col_qty)
            avg = _safe_float(row, col_avg)
            ltp = _safe_float(row, col_ltp)
            inv = _safe_float(row, col_inv) or round(qty * avg, 2)
            mkt = _safe_float(row, col_mkt) or (round(ltp * qty, 2) if ltp else 0.0)
            pnl = _safe_float(row, col_pnl) or (round(mkt - inv, 2) if mkt else 0.0)

            # A row with no qty AND no avg AND no invested value is useless
            if qty == 0.0 and avg == 0.0 and inv == 0.0:
                skipped += 1
                continue

            isin = _safe_str(row, col_isin)
            ticker, certain = resolve_ticker(name, isin)
            if not ticker or qty <= 0:
                skipped += 1
                continue

            portfolio.append({
                "ticker":       ticker,
                "name":         name,
                "isin":         isin,
                "ticker_check": not certain,
                "qty":          clean_qty(qty),
                "buy_price":    round(avg, 2),
                "invested":     round(inv, 2),
                "market_value": round(mkt, 2),
                "pnl_broker":   round(pnl, 2),
                "ltp":          round(ltp, 2),
                "sector":       "N/A",
                "market_cap_type": "N/A",
            })

        if not portfolio:
            hint = (
                "The file was read successfully but no stock rows were found.\n\n"
                f"• Columns detected: {list(df_raw.columns)}\n"
                f"• Total rows read: {len(df_raw)}  |  Rows skipped (blank/header): {skipped}\n\n"
                "Most likely cause: The 'Stock Name' column is empty — "
                "please fill in your stock names and Qty / Avg Price, then re-upload."
            )
            return None, hint

        return portfolio, None

    except Exception:
        _log.error("Broker/portfolio file parse failed", exc_info=True)
        return None, "Couldn't read that file. Please check it is an unmodified broker export or the EQUITEX template."


def _clean_zerodha_symbol(sym):
    """Zerodha appends single/double-letter series suffixes (e.g. DEEPAKSP-X,
    GOLDBEES-E, DHARAN-Z) that aren't part of the real NSE trading symbol."""
    sym = str(sym).strip().upper()
    m = re.match(r'^([A-Z0-9&]+)-([A-Z]{1,2})$', sym)
    return m.group(1) if m else sym


def parse_zerodha_holdings(file_bytes):
    """Dedicated parser for Zerodha Console's Holdings export (Equity sheet).
    Real header row (Symbol, ISIN, Sector, Quantity Available, ..., Average
    Price, ...) sits ~20 rows below a Summary block, so generic header
    detection (which only checks rows 0-3) can't find it."""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        ws = wb["Equity"] if "Equity" in wb.sheetnames else wb[wb.sheetnames[0]]

        header_row_idx, headers = None, None
        for i, row in enumerate(ws.iter_rows(min_row=1, max_row=60, values_only=True), start=1):
            cells = [str(c).strip().lower() if c else "" for c in row]
            if "symbol" in cells and "isin" in cells and any("average price" in c for c in cells):
                header_row_idx, headers = i, [str(c).strip() if c else "" for c in row]
                break

        if header_row_idx is None:
            return None, "This doesn't look like a Zerodha Holdings export — couldn't find the Symbol/ISIN/Average Price header row."

        col = {h: idx for idx, h in enumerate(headers) if h}
        c_sym = col.get("Symbol")
        c_isin = col.get("ISIN")
        c_sector = col.get("Sector")
        c_qty = col.get("Quantity Available")
        c_avg = col.get("Average Price")
        c_prev = col.get("Previous Closing Price")

        portfolio, skipped_bonds = [], 0
        for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
            sym_raw = row[c_sym] if c_sym is not None else None
            if not sym_raw or not str(sym_raw).strip():
                continue
            isin = str(row[c_isin]).strip() if c_isin is not None and row[c_isin] else ""

            # Skip Sovereign Gold Bonds / govt securities — not equities, not analyzable here
            if "SGB" in str(sym_raw).upper() or isin.startswith("IN002"):
                skipped_bonds += 1
                continue

            qty = float(row[c_qty] or 0) if c_qty is not None else 0
            avg = float(row[c_avg] or 0) if c_avg is not None else 0
            prev_close = float(row[c_prev] or 0) if c_prev is not None else 0
            sector = str(row[c_sector]).strip() if c_sector is not None and row[c_sector] else "N/A"
            if qty <= 0:
                continue

            clean_sym = _clean_zerodha_symbol(sym_raw)
            ticker = f"{clean_sym}.NS"
            invested = round(qty * avg, 2)

            portfolio.append({
                "ticker": ticker,
                "name": clean_sym,
                "isin": isin,
                "qty": clean_qty(qty),
                "buy_price": round(avg, 2),
                "invested": invested,
                "market_value": round(qty * prev_close, 2) if prev_close else invested,
                "pnl_broker": round(qty * prev_close - invested, 2) if prev_close else 0.0,
                "ltp": round(prev_close, 2),
                "sector": sector,
                "market_cap_type": "N/A",
            })

        if not portfolio:
            return None, "No holdings found in the Zerodha file (or all rows were bonds/gold bonds, which aren't supported)."

        note = f" ({skipped_bonds} bond/SGB row(s) skipped — not supported)" if skipped_bonds else ""
        return portfolio, None if not note else ("__WARN__" + note)

    except Exception:
        _log.error("Zerodha file parse failed", exc_info=True)
        return None, "Couldn't read that Zerodha file. Please upload the original export."


def parse_angel_broking_holdings(file_bytes):
    """Dedicated parser for Angel One's 'Equity Holdings Details' export.
    Real header row (Company Name, ISIN, ..., Total Quantity, ..., Avg
    Trading Price, ...) sits ~14 rows below a Summary block."""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        ws = wb[wb.sheetnames[0]]

        header_row_idx, headers = None, None
        for i, row in enumerate(ws.iter_rows(min_row=1, max_row=60, values_only=True), start=1):
            cells = [str(c).strip().lower() if c else "" for c in row]
            if "company name" in cells and "isin" in cells and any("avg trading price" in c for c in cells):
                header_row_idx, headers = i, [str(c).strip() if c else "" for c in row]
                break

        if header_row_idx is None:
            return None, "This doesn't look like an Angel One Holdings export — couldn't find the Company Name/ISIN/Avg Trading Price header row."

        col = {h: idx for idx, h in enumerate(headers) if h}
        c_name = col.get("Company Name")
        c_isin = col.get("ISIN")
        c_sector = col.get("Sector")
        c_qty = col.get("Total Quantity")
        c_avg = col.get("Avg Trading Price")
        c_ltp = col.get("LTP")

        portfolio = []
        for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
            name_raw = row[c_name] if c_name is not None else None
            if not name_raw or str(name_raw).strip().lower() in ("", "total", "nan"):
                continue

            isin = str(row[c_isin]).strip() if c_isin is not None and row[c_isin] else ""
            qty = float(row[c_qty] or 0) if c_qty is not None else 0
            avg = float(row[c_avg] or 0) if c_avg is not None else 0
            ltp = float(row[c_ltp] or 0) if c_ltp is not None else 0
            sector = str(row[c_sector]).strip() if c_sector is not None and row[c_sector] else "N/A"
            if qty <= 0:
                continue

            name = str(name_raw).strip()
            ticker, certain = resolve_ticker(name, isin)
            if not ticker:
                continue

            invested = round(qty * avg, 2)

            portfolio.append({
                "ticker": ticker,
                "name": name,
                "isin": isin,
                "ticker_check": not certain,
                "qty": clean_qty(qty),
                "buy_price": round(avg, 2),
                "invested": invested,
                "market_value": round(qty * ltp, 2) if ltp else invested,
                "pnl_broker": round(qty * ltp - invested, 2) if ltp else 0.0,
                "ltp": round(ltp, 2),
                "sector": sector,
                "market_cap_type": "N/A",
            })

        if not portfolio:
            return None, "No holdings found in the Angel One file."
        return portfolio, None

    except Exception:
        _log.error("Angel One file parse failed", exc_info=True)
        return None, "Couldn't read that Angel One file. Please upload the original export."


def parse_broker_file(file_bytes, fname, broker_hint="auto"):
    """Router: picks the right parser based on an explicit choice, or by
    sniffing the file's headers for each broker's fingerprint columns."""
    fname_lower = fname.lower()

    def _looks_like(keywords):
        try:
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
            ws = wb[wb.sheetnames[0]] if "Equity" not in wb.sheetnames else wb["Equity"]
            for row in ws.iter_rows(min_row=1, max_row=60, values_only=True):
                cells = " ".join(str(c).lower() for c in row if c)
                if all(kw in cells for kw in keywords):
                    return True
        except Exception:
            return False
        return False

    if broker_hint == "zerodha" or (broker_hint == "auto" and not fname_lower.endswith((".csv",)) and _looks_like(["symbol", "average price"])):
        result, err = parse_zerodha_holdings(file_bytes)
        if result is not None:
            return result, err
    if broker_hint == "angel" or (broker_hint == "auto" and _looks_like(["company name", "avg trading price"])):
        return parse_angel_broking_holdings(file_bytes)
    if broker_hint in ("zerodha", "angel"):
        # explicit choice but dedicated parser found nothing — don't silently fall through
        return None, "Could not find the expected columns for this broker format in the uploaded file."

    return parse_master_template(file_bytes, fname)


# ─────────────────────────────────────────────
# PORTFOLIO ANALYSIS HELPERS
# ─────────────────────────────────────────────
def holding_decision(r):
    sc = r.get("score_100", 50)
    action = decision_for(sc)
    color  = {"BUY":"#00c87a","HOLD":"#ffb000","AVOID":"#ff3b5c"}.get(action,"#ffb000")
    return {"action": action, "color": color, "score_100": sc}

def concentration_risk(results):
    alerts = []
    total_val = sum(holding_value(r) for r in results)
    if not total_val: return alerts
    sector_map = {}
    for r in results:
        sec = r.get("sector","N/A")
        val = holding_value(r)
        sector_map[sec] = sector_map.get(sec,0) + val
    for r in results:
        alloc = holding_value(r) / total_val * 100
        if alloc > 20:
            alerts.append({"msg": f"{r['name']} is {alloc:.1f}% of portfolio — consider trimming"})
    for sec, val in sector_map.items():
        alloc = val / total_val * 100
        if alloc > 35:
            alerts.append({"msg": f"{sec} sector is {alloc:.1f}% of portfolio — heavily concentrated"})
    return alerts

def market_cap_label(info):
    """Approximate SEBI/AMFI size bands (AMFI revises the exact cut-offs twice a year)."""
    cap = num(info.get("marketCap"))
    if not cap: return "N/A"
    return "Large Cap" if cap >= 1e12 else "Mid Cap" if cap >= 3.3e11 else "Small Cap"

def score_stock(ticker):
    """THE score. Used by both the portfolio analysis and the Analyzer, always on
    2 years of prices, so a stock gets the same score and signal everywhere."""
    df_raw, info, err = fetch_stock_data_cached(ticker, "2y")
    if err:
        return {"error": err}
    df = compute_indicators(df_raw.copy())
    tech_s, tech_r, tech_w = technical_score(df, info)
    fund_s, fund_r, fund_w = fundamental_score(info)
    screener = fetch_screener_data(ticker)
    peer_s, peer_r, peer_w, peer_details = peer_comparison_score(ticker, info, screener)
    hist_s, hist_r, hist_w = historical_pattern_score(df, info)
    promoter_pct = screener.get("promoter_pct")
    if promoter_pct is None:
        promoter_pct = num(info.get("heldPercentInsiders")) * 100
    prom_s = 15 if promoter_pct >= 55 else (11 if promoter_pct >= 40 else (6 if promoter_pct >= 25 else 4))
    inst_pct = num(info.get("heldPercentInstitutions")) * 100
    fii_s = 15 if inst_pct >= 30 else (9 if inst_pct >= 15 else 4)
    # 20 technical + 25 fundamental + 15 promoter + 15 institutions + 15 peers + 10 history = 100
    score_100 = min(100, int(tech_s / 5 * 20 + fund_s / 5 * 25 + prom_s + fii_s + peer_s + hist_s))
    price = float(df["Close"].iloc[-1])
    cagr, proj_3y = compute_projection(info, tech_s, fund_s, price)
    return {
        "error": None, "df": df, "info": info, "price": price, "cmp": price,
        "tech_s": tech_s, "tech_r": tech_r, "tech_w": tech_w, "tech_reasons": tech_r, "tech_warnings": tech_w,
        "fund_s": fund_s, "fund_r": fund_r, "fund_w": fund_w, "fund_reasons": fund_r, "fund_warnings": fund_w,
        "screener": screener, "peer_s": peer_s, "peer_r": peer_r, "peer_w": peer_w, "peer_details": peer_details,
        "hist_s": hist_s, "hist_r": hist_r, "hist_w": hist_w,
        "prom_s": prom_s, "fii_s": fii_s, "promoter_pct": promoter_pct, "inst_pct": inst_pct,
        "score_100": score_100, "score_10": round(score_100 / 10, 1), "decision": decision_for(score_100),
        "cagr": cagr, "proj_3y": proj_3y, "bp": compute_buy_plan(df, info),
    }

def analyze_single_portfolio_stock(stock_item):
    ticker    = stock_item.get("ticker","")
    name      = stock_item.get("name", ticker)
    buy_price = stock_item.get("buy_price", 0)
    qty       = stock_item.get("qty", 0)
    invested  = stock_item.get("invested", buy_price * qty)

    result = {
        "ticker":ticker,"name":name,"qty":qty,"buy_price":buy_price,"invested":invested,
        "market_value":stock_item.get("market_value",0),"pnl_broker":stock_item.get("pnl_broker",0),
        "sector":"N/A","market_cap_type":"N/A",
        "score_10":0,"score_100":0,"tech_s":0,"fund_s":0,
        "tech_reasons":[],"tech_warnings":[],"fund_reasons":[],"fund_warnings":[],
        "cmp":0,"pnl_pct":0,"pnl_abs":0,"decision":"N/A","decision_color":"#7a90a8",
        "pe":None,"roe":None,"de":None,"rev_growth":None,
        "df":None,"info":{},"error":None,"cagr":10,"bp":{},
        "headlines":[],"sent_label":"Neutral","div_data":None,
    }
    try:
        scored = score_stock(ticker)
        if scored["error"]:
            result["error"] = scored["error"]
            return result
        info = scored["info"]
        result.update(scored)
        cmp     = scored["cmp"]
        pnl_abs = (cmp - buy_price) * qty if buy_price > 0 else 0
        pnl_pct = ((cmp - buy_price) / buy_price * 100) if buy_price > 0 else 0
        headlines = fetch_news(ticker, safe_get(info.get("longName"), name))
        _, sent_label = analyze_sentiment(headlines)

        # Fetch dividend data
        div_data = fetch_dividend_data(ticker, qty)

        result.update({
            "sector":       safe_get(info.get("sector"),"N/A"),
            "market_cap_type": market_cap_label(info),
            "pnl_pct":pnl_pct,"pnl_abs":pnl_abs,"market_value":cmp*qty,
            "decision_color":{"BUY":"#00c87a","HOLD":"#ffb000","AVOID":"#ff3b5c"}[scored["decision"]],
            "pe":safe_get(info.get("trailingPE")),
            "roe":safe_get(info.get("returnOnEquity")),
            "de":safe_get(info.get("debtToEquity")),
            "rev_growth":safe_get(info.get("revenueGrowth")),
            "headlines":headlines,"sent_label":sent_label,
            "div_data":div_data,
        })
    except Exception:
        _log.error("Analysis failed for %s", ticker, exc_info=True)
        result["error"] = "Analysis failed for this stock."
    return result

def generate_excel_report(results):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        rows = []
        for r in results:
            div = r.get("div_data") or {}
            rows.append({
                "Company":r["name"],"Ticker":r["ticker"],
                "Sector":r.get("sector","N/A"),"Qty":r["qty"],
                "Buy Price":r["buy_price"],"CMP":round(r.get("cmp",0),2),
                "Invested":round(r["invested"],0),"Market Value":round(r.get("market_value",0),0),
                "P&L (₹)":round(r.get("pnl_abs",0),0),"P&L (%)":round(r.get("pnl_pct",0),1),
                "Score":r.get("score_100",0),"Decision":r.get("decision","HOLD"),
                "PE":r.get("pe"),"ROE":pct(r.get("roe")),
                "D/E":r.get("de"),
                "Div Yield %":f"{div.get('yield_pct'):.2f}%" if div.get("yield_pct") else "—",
                "Div Consistency":div.get("consistency_label","—"),
                "Total Div Rcvd (3Y)":div.get("total_received",0),
            })
        pd.DataFrame(rows).to_excel(writer, index=False, sheet_name="Portfolio Analysis")
    output.seek(0)
    return output.getvalue()

# ─────────────────────────────────────────────
# NAV BAR
# ─────────────────────────────────────────────
NAV_LABELS = [
    ":material/dashboard:  Dashboard",
    ":material/trending_up:  Portfolio",
    ":material/account_balance:  Wealth",
    ":material/pie_chart:  Budget",
    ":material/chat:  AI Advisor",
]

def render_navbar():
    portfolios = st.session_state.get("portfolios", [])
    from equitex_store import current_profile_name
    name = current_profile_name() or "You"
    n_stocks = sum(len(pf.get("stocks", [])) for pf in portfolios)

    with st.sidebar:
        st.markdown("""<div class="eq-brand">
            <svg width="38" height="38" viewBox="0 0 36 36" aria-hidden="true"><rect width="36" height="36" rx="9" fill="#0E6E58"/><path d="M11 12h14M11 18h10M11 24h14" stroke="#F0F1EA" stroke-width="2.4" stroke-linecap="round" fill="none"/></svg>
            <div><div class="eq-brand-name">EQUITEX</div><div class="eq-brand-sub">PRO</div></div>
        </div>""", unsafe_allow_html=True)

        page = st.radio("Navigate", NAV_LABELS, label_visibility="collapsed", key="main_nav")

        st.markdown('<div style="height:14px"></div>', unsafe_allow_html=True)
        if st.button("Add portfolio", icon=":material/add:", key="nav_add_pf", width='stretch', type="primary"):
            st.session_state.show_add_portfolio = True
            st.rerun()

        st.markdown('<div class="eq-sb-label">My portfolios</div>', unsafe_allow_html=True)
        active_idx = st.session_state.get("active_portfolio_idx", 0)
        if portfolios:
            _MD_SPECIAL = set("\\`*_{}[]()#+-.!|:~<>$")
            def _md_safe(t):
                return "".join("\\" + c if c in _MD_SPECIAL else c for c in str(t))

            def _pf_label(i):
                pf  = portfolios[i]
                pv  = portfolio_totals(pf.get("stocks", []))[3]
                tone = "green" if pv >= 0 else "red"
                pstr = f"+{pv:.1f}%" if pv >= 0 else f"\u2212{abs(pv):.1f}%"
                return f"{_md_safe(pf['name'][:16])}  \u00b7  {len(pf.get('stocks', []))} stk  \u00b7  :{tone}[{pstr}]"

            safe_idx = min(active_idx, len(portfolios) - 1)
            new_idx = st.radio("pf_select", list(range(len(portfolios))), index=safe_idx,
                               format_func=_pf_label, label_visibility="collapsed",
                               key="sidebar_pf_radio")
            if new_idx != active_idx:
                st.session_state.active_portfolio_idx = new_idx
                st.rerun()
        else:
            st.markdown('<div style="font-size:13px;padding:4px;">No portfolios yet. Use Add portfolio to start.</div>',
                        unsafe_allow_html=True)

        st.markdown(
            f'<div class="eq-profile"><div class="eq-avatar">{_esc(name[:1].upper())}</div>'
            f'<div><div class="eq-pname">{_esc(name)}</div>'
            f'<div class="eq-psub">{len(portfolios)} portfolio{"s" if len(portfolios)!=1 else ""} \u00b7 {n_stocks} stocks</div></div></div>',
            unsafe_allow_html=True)
        if st.button("Log out", icon=":material/logout:", key="logout_btn", width='stretch'):
            from equitex_store import sign_out
            sign_out()
            st.rerun()

    return page

# ─────────────────────────────────────────────
# ADD PORTFOLIO MODAL
# ─────────────────────────────────────────────
def render_add_portfolio_modal():
    st.markdown("""
    <div style="background:var(--bg-card);border:1px solid var(--border);border-radius:6px;padding:20px 24px;margin-bottom:20px;">
        <div style="font-family:'Fraunces',serif;font-size:22px;font-weight:600;color:var(--accent-gold);margin-bottom:4px;">ADD NEW PORTFOLIO</div>
        <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:10px;color:var(--text-muted);letter-spacing:0.5px;">
            Upload your master template Excel or create manually. Supports the standard template format.
        </div>
    </div>""", unsafe_allow_html=True)

    c1, c2, c3 = st.columns([2,2,1])
    with c1:
        pf_name = st.text_input("Portfolio Name *", placeholder="e.g. Long Term Growth, Retirement Fund...", key="new_pf_name")
    with c2:
        pf_holder = st.text_input("Account Holder Name", placeholder="e.g. Rahul Kumar, Priya (Spouse)...", key="new_pf_holder",
                                   help="Whose demat account this is — shown alongside the portfolio everywhere.")
    with c3:
        color_idx = st.selectbox("Color Tag", range(len(PORTFOLIO_COLORS)),
            format_func=lambda i: ["🔵 Blue","🟢 Green","🟡 Amber","🔴 Red","🟣 Purple","🩵 Cyan","🟠 Orange"][i],
            key="new_pf_color")

    st.markdown("""
    <div class="t-card" style="margin:12px 0;">
        <div class="t-card-header"><div class="t-card-title">📂 UPLOAD BROKER FILE</div></div>
        <div style="padding:12px 16px;">
            <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:10px;color:var(--text-muted);margin-bottom:8px;">
                Upload your Zerodha or Angel One holdings export directly — no reformatting needed.
                Or use the Master Template below for other brokers.
            </div>
        </div>
    </div>""", unsafe_allow_html=True)

    broker_choice = st.selectbox(
        "Broker format",
        ["Auto-detect", "Zerodha Holdings", "Angel One Holdings", "Generic / Master Template"],
        key="new_pf_broker",
        label_visibility="collapsed",
    )
    _broker_map = {
        "Auto-detect": "auto",
        "Zerodha Holdings": "zerodha",
        "Angel One Holdings": "angel",
        "Generic / Master Template": "generic",
    }

    uploaded = st.file_uploader(
        "Upload file",
        type=["xlsx","xls","csv"],
        key="new_pf_file",
        label_visibility="collapsed",
        help="Zerodha: Console → Portfolio → Holdings → download Excel. Angel One: download your Holdings statement."
    )

    if uploaded:
        st.markdown(f'<div class="ok-block">✅ File ready: <b>{_esc(uploaded.name)}</b></div>', unsafe_allow_html=True)

    # Download master template button
    master_df = pd.DataFrame(columns=["Stock Name","ISIN","Total Qty","Avg Price","LTP","Invested Value","Market Value","P&L","P&L %"])
    buf = io.BytesIO()
    master_df.to_excel(buf, index=False)
    buf.seek(0)
    st.download_button("⬇ Download Master Template", data=buf.getvalue(),
                       file_name="FinAnalysis_Master_Template.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    st.markdown("<br>", unsafe_allow_html=True)
    ca, cb, _ = st.columns([1,1,2])
    with ca:
        if st.button("✕ Cancel", key="cancel_add_pf", width='stretch'):
            st.session_state.show_add_portfolio = False
            for k in ["new_pf_name","new_pf_holder","new_pf_color","new_pf_file"]: st.session_state.pop(k, None)
            st.rerun()
    with cb:
        if st.button("🚀 Create Portfolio", key="create_pf_btn", width='stretch', type="primary"):
            if not pf_name or not pf_name.strip():
                st.error("Please enter a portfolio name.")
                return

            stocks, parse_error, parse_warning = [], None, None
            if uploaded is not None:
                try:
                    file_bytes = uploaded.read()
                    if uploaded.name.lower().endswith(".csv") and _broker_map[broker_choice] != "generic":
                        # dedicated parsers are Excel-only (they need openpyxl row scanning);
                        # CSV always goes through the generic column-matcher
                        parsed, err = parse_master_template(file_bytes, uploaded.name)
                    else:
                        parsed, err = parse_broker_file(file_bytes, uploaded.name, _broker_map[broker_choice])
                    if err and str(err).startswith("__WARN__"):
                        parse_warning = err.replace("__WARN__", "").strip()
                        stocks = parsed or []
                    elif err:
                        parse_error = err
                    else:
                        stocks = parsed or []
                except Exception:
                    _log.error("Import failed", exc_info=True)
                    parse_error = "that file could not be read."

            if parse_error:
                st.error(f"❌ Could not parse file: {parse_error}")
                return

            if stocks:
                with st.spinner(f"Fetching live prices for {len(stocks)} stocks…"):
                    stocks = refresh_current_values(stocks)

            new_pf = {
                "name": pf_name.strip(),
                "holder": pf_holder.strip(),
                "color": PORTFOLIO_COLORS[color_idx],
                "stocks": stocks,
                "results": [],
                "analyzed": False,
                "pnl_pct": 0,
            }
            if "portfolios" not in st.session_state:
                st.session_state.portfolios = []
            if len(st.session_state.portfolios) >= MAX_PORTFOLIOS:
                st.error(f"⚠️ Maximum {MAX_PORTFOLIOS} portfolios reached. Delete one first.")
                return
            st.session_state.portfolios.append(new_pf)
            st.session_state.active_portfolio_idx = len(st.session_state.portfolios) - 1
            st.session_state.show_add_portfolio = False
            for k in ["new_pf_name","new_pf_holder","new_pf_color","new_pf_file"]: st.session_state.pop(k, None)
            if save_portfolios():
                notify(f"Portfolio '{pf_name.strip()}' created with {len(stocks)} stocks.", "success")
            if parse_warning:
                notify(parse_warning, "info")
            st.rerun()

    st.markdown("---")

# ─────────────────────────────────────────────
# OVERVIEW PAGE
# ─────────────────────────────────────────────
def render_stock_summary_block(portfolios):
    """Aggregate stock stats + per-portfolio comparison + unified holdings table.
    This is the ONE place these numbers are computed and shown — used by the
    Dashboard so the Portfolio tab doesn't have to repeat them."""
    all_results = []
    all_stocks  = []
    for pf in portfolios:
        all_results.extend(pf.get("results",[]))
        all_stocks.extend(pf.get("stocks",[]))

    total_invested, total_mkt, total_pnl, total_pnl_pct, unpriced = portfolio_totals(all_stocks)
    total_stocks   = sum(len(pf.get("stocks",[])) for pf in portfolios)
    buy_count      = sum(1 for r in all_results if r.get("decision")=="BUY")
    total_div_rcvd = sum(r.get("div_data",{}).get("total_received",0) for r in all_results if r.get("div_data"))

    c1,c2,c3,c4,c5 = st.columns(5)
    tiles = [
        ("TOTAL INVESTED", fmt_inr(total_invested), f"{total_stocks} stocks", "blue"),
        ("CURRENT VALUE",  fmt_inr(total_mkt) if total_mkt>0 else "—", f"{len(portfolios)} portfolios", "cyan"),
        ("TOTAL P&L",      money(total_pnl, signed=True), f"{total_pnl_pct:+.1f}% overall", "green" if total_pnl>=0 else "red"),
        ("BUY SIGNALS",    str(buy_count), f"{buy_count}/{total_stocks} stocks", "green"),
        ("DIV INCOME (3Y)", fmt_inr(total_div_rcvd) if total_div_rcvd>0 else "—", "if held throughout", "amber"),
    ]
    for col,(lbl,val,sub,accent) in zip([c1,c2,c3,c4,c5],tiles):
        with col:
            st.markdown(f"""<div class="stat-tile {accent}">
                <div class="stat-label">{lbl}</div>
                <div class="stat-value {accent}">{val}</div>
                <div class="stat-sub">{sub}</div>
            </div>""", unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    unpriced_note(unpriced)
    if len(portfolios) > 1:
        cmp_cols = [c for _ in range(0, len(portfolios), 4) for c in st.columns(4)]
        for i,(pf,col) in enumerate(zip(portfolios,cmp_cols)):
            with col:
                results = pf.get("results",[])
                pf_inv, pf_mkt, pf_pnl, pf_pnl_pct, _ = portfolio_totals(pf.get("stocks",[]))
                pf_buy  = sum(1 for r in results if r.get("decision")=="BUY")
                pf_hold = sum(1 for r in results if r.get("decision")=="HOLD")
                pf_avoid= sum(1 for r in results if r.get("decision")=="AVOID")
                avg_score = avg_score_of(results) if avg_score_of(results) is not None else "—"
                color = pf.get("color",portfolio_color(i))
                pnl_col = "var(--accent-green)" if pf_pnl>=0 else "var(--accent-red)"
                st.markdown(f"""<div class="cmp-card">
                    <div class="cmp-hdr">
                        <div style="width:8px;height:8px;border-radius:50%;background:{color};"></div>
                        <div>
                            <div class="cmp-name">{_esc(pf['name'])}</div>
                            {f'<div style="font-size:10px;color:var(--text-muted);">{_esc(pf.get("holder",""))}</div>' if pf.get('holder') else ''}
                        </div>
                        <div style="margin-left:auto;font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:9px;color:var(--text-muted);">{len(pf.get('stocks',[]))} STOCKS</div>
                    </div>
                    <div style="padding:12px 16px;">
                        <div class="cstat"><span class="cstat-label">Invested</span><span class="cstat-val">{fmt_inr(pf_inv)}</span></div>
                        <div class="cstat"><span class="cstat-label">Current</span><span class="cstat-val">{fmt_inr(pf_mkt) if pf_mkt>0 else '—'}</span></div>
                        <div class="cstat"><span class="cstat-label">P&L</span><span class="cstat-val" style="color:{pnl_col};">{fmt_inr(pf_pnl)} ({pf_pnl_pct:+.1f}%)</span></div>
                        <div class="cstat"><span class="cstat-label">Avg Score</span><span class="cstat-val">{avg_score}/100</span></div>
                    </div>
                    <div style="display:flex;gap:4px;padding:8px 12px;border-top:1px solid var(--border);">
                        <div style="flex:1;text-align:center;background:var(--glow-green);border:1px solid var(--border);border-radius:2px;padding:3px;font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:10px;color:var(--accent-green);">B {pf_buy}</div>
                        <div style="flex:1;text-align:center;background:var(--glow-gold);border:1px solid var(--border);border-radius:2px;padding:3px;font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:10px;color:var(--accent-amber);">H {pf_hold}</div>
                        <div style="flex:1;text-align:center;background:var(--glow-red);border:1px solid var(--border);border-radius:2px;padding:3px;font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:10px;color:var(--accent-red);">A {pf_avoid}</div>
                    </div>
                </div>""", unsafe_allow_html=True)
        st.markdown("<br>", unsafe_allow_html=True)

    if not all_results:
        st.markdown('<div class="info-block">💡 Go to the Portfolio tab, open a portfolio, and click <b>Analyze Portfolio</b> to see scores and signals here.</div>', unsafe_allow_html=True)
        return

    rows_html = ""
    for pf in portfolios:
        color = pf.get("color","#0090ff")
        for r in pf.get("results",[]):
            pnl_c = "var(--accent-green)" if r.get("pnl_pct",0)>=0 else "var(--accent-red)"
            pnl_s = f"+{r.get('pnl_pct',0):.1f}%" if r.get("pnl_pct",0)>=0 else f"{r.get('pnl_pct',0):.1f}%"
            sc    = r.get("score_100",50)
            div   = r.get("div_data") or {}
            dy    = f"{div.get('yield_pct'):.1f}%" if div.get("yield_pct") else "—"
            div_badge = {
                "CONSISTENT": f'<span class="div-badge-consistent">CONSISTENT</span>',
                "IRREGULAR":  f'<span class="div-badge-irregular">IRREGULAR</span>',
                "NO_DIV":     f'<span class="div-badge-no-div">NO DIV</span>',
            }.get(div.get("consistency","NO_DIV"),'<span class="div-badge-no-div">—</span>')

            rows_html += f"""<tr>
                <td><div style="display:flex;align-items:center;gap:6px;">
                    <div style="width:6px;height:6px;border-radius:50%;background:{color};"></div>
                    <span style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:9px;color:var(--text-muted);">{_esc(pf['name'][:10])}</span>
                </div></td>
                <td><div style="font-weight:600;">{_esc(r['name'][:22])}</div></td>
                <td class="mono">₹{r.get('cmp',0):,.0f}</td>
                <td class="mono" style="color:{pnl_c};">{pnl_s}</td>
                <td>{score_bar_html(sc)}</td>
                <td class="mono" style="color:{'var(--accent-green)' if (r.get('pe') or 99)<25 else 'var(--accent-amber)'};">{f"{r.get('pe'):.1f}x" if r.get('pe') else '—'}</td>
                <td class="mono">{dy}</td>
                <td>{div_badge}</td>
                <td>{decision_badge(r.get('decision','HOLD'))}</td>
            </tr>"""

    st.markdown(f"""<div class="t-card">
        <div class="t-card-header"><div class="t-card-title">ALL STOCKS — UNIFIED VIEW</div></div>
        <table class="t-table"><thead><tr>
            <th>Portfolio</th><th>Company</th><th>CMP</th><th>P&L</th>
            <th>Score</th><th>P/E</th><th>Div Yield</th><th>Div</th><th>Signal</th>
        </tr></thead><tbody>{rows_html}</tbody></table>
    </div>""", unsafe_allow_html=True)


def page_overview():
    """Portfolio workspace — holdings management per portfolio.
    Aggregate totals live on the Dashboard now, not here, so nothing is shown twice."""
    portfolios = st.session_state.get("portfolios",[])

    col_t, col_a = st.columns([4,1])
    with col_t:
        st.markdown(f"""
        <div style="padding:0 0 16px;">
            <div style="font-family:'Fraunces',serif;font-size:24px;font-weight:600;color:var(--text-primary);">YOUR PORTFOLIOS</div>
            <div style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:10px;color:var(--text-muted);margin-top:2px;">
                {len(portfolios)} PORTFOLIO{'S' if len(portfolios)!=1 else ''} · AS OF {datetime.now().strftime('%d %b %Y %H:%M')}
            </div>
        </div>""", unsafe_allow_html=True)
    with col_a:
        if st.button("⟳ Re-analyze All", key="reanalyze_all"):
            for pf in portfolios:
                pf["analyzed"] = False
                pf["results"]  = []
            st.rerun()

    if not portfolios:
        st.markdown("""
        <div style="text-align:center;padding:80px 20px;">
            <div style="font-family:'Fraunces',serif;font-size:48px;font-weight:600;color:var(--text-muted);margin-bottom:12px;">NO PORTFOLIOS</div>
            <div style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:11px;color:var(--text-muted);">Click ＋ Add Portfolio to get started</div>
        </div>""", unsafe_allow_html=True)
        return

    if len(portfolios) == 1:
        render_portfolio_tab(portfolios[0], 0)
        return

    tab_labels = [f"💼 {pf['name'].upper()}" + (f" · {pf['holder']}" if pf.get('holder') else "") for pf in portfolios]
    tabs = st.tabs(tab_labels)
    for i,(pf,tab) in enumerate(zip(portfolios, tabs)):
        with tab:
            render_portfolio_tab(pf, i)

# ─────────────────────────────────────────────
# PORTFOLIO TAB
# ─────────────────────────────────────────────
def render_ticker_check(pf, pf_idx):
    """Lets the user confirm guessed tickers, and re-check ones saved by older versions."""
    doubtful = [i for i, s in enumerate(pf["stocks"]) if s.get("ticker_check")]
    with st.expander(f"⚠️ Check {len(doubtful)} ticker(s)" if doubtful else "Check or correct tickers", expanded=bool(doubtful)):
        if doubtful:
            st.caption("We couldn't match these companies with certainty. Please confirm or correct each ticker.")
        else:
            st.caption("Use this if a company shows the wrong price.")
        rows = doubtful or list(range(len(pf["stocks"])))
        i = st.selectbox("Stock", rows, key=f"tc_sel_{pf_idx}",
                         format_func=lambda k: f"{pf['stocks'][k]['name']} — {pf['stocks'][k]['ticker']}") if rows else None
        if i is None:
            return
        stock = pf["stocks"][i]
        new = st.text_input("Ticker", value=stock["ticker"], key=f"tc_val_{pf_idx}_{i}_{stock['ticker']}")
        c1, c2, _ = st.columns([1, 1, 2])
        def reset(st_):
            st_.update({"ltp": 0, "market_value": 0, "pnl_broker": 0})
        with c1:
            if st.button("Confirm ticker", key=f"tc_ok_{pf_idx}", type="primary", width='stretch') and new.strip():
                t = new.strip().upper()
                if t != stock["ticker"]:
                    stock["ticker"] = t if t.endswith((".NS", ".BO")) else t + ".NS"
                    reset(stock)
                stock["ticker_check"] = False
                refresh_current_values([stock])
                pf["results"] = []; pf["analyzed"] = False
                save_portfolios(); st.rerun()
        with c2:
            if st.button("Re-match all", key=f"tc_all_{pf_idx}", width='stretch',
                         help="Matches every stock again by ISIN and company name. Only certain matches are changed."):
                changed = []
                for s_ in pf["stocks"]:
                    t, certain = resolve_ticker(s_["name"], s_.get("isin", ""))
                    if certain:
                        s_["ticker_check"] = False
                        if t != RENAMED.get(s_["ticker"], s_["ticker"]):
                            changed.append(f"{s_['name']}: {s_['ticker']} → {t}")
                            s_["ticker"] = t; reset(s_)
                refresh_current_values([s_ for s_ in pf["stocks"] if not has_price(s_)])
                pf["results"] = []; pf["analyzed"] = False
                notify("Corrected: " + "; ".join(changed) if changed else "No corrections were needed.", "info")
                save_portfolios(); st.rerun()

def render_portfolio_tab(pf, pf_idx):
    stocks  = pf.get("stocks",[])
    results = pf.get("results",[])
    color   = pf.get("color", portfolio_color(pf_idx))

    col_info = st.container()
    col_btns = st.container()
    with col_info:
        total_inv, total_value, total_pnl, pnl_pct, unpriced = portfolio_totals(stocks)
        holder = pf.get("holder", "").strip()
        holder_html = f'<span class="eq-pf-holder">\u00b7 {_esc(holder)}</span>' if holder else ""
        st.markdown(
            f'<div class="eq-pf-head"><span class="eq-dot" style="background:{_esc(color)}"></span>'
            f'<span class="eq-pf-name">{_esc(pf.get("name",""))}</span>{holder_html}</div>',
            unsafe_allow_html=True)
        tone = "pos" if total_pnl >= 0 else "neg"
        sign = "+" if total_pnl >= 0 else "\u2212"
        stat_cards([
            ("Holdings",       f"{len(stocks)}",                    "",                                  ""),
            ("Invested",       money(total_inv),           "",                                  ""),
            ("Current value",  money(total_value),         "",                                  ""),
            ("P&L",            money(total_pnl, signed=True), f"{sign}{abs(pnl_pct):.1f}%", tone),
        ])
        unpriced_note(unpriced)
    with col_btns:
        bc1,bc2,bc3,bc4,bc5 = st.columns(5)
        with bc1:
            if st.button("Add stock", icon=":material/add:", key=f"add_stock_{pf_idx}", width='stretch'):
                st.session_state[f"show_add_stock_{pf_idx}"] = True
        with bc2:
            if st.button("Import", icon=":material/upload_file:", key=f"import_stocks_{pf_idx}", width='stretch'):
                st.session_state[f"show_import_stocks_{pf_idx}"] = True
        with bc3:
            if st.button("Load sample", icon=":material/layers:", key=f"sample_{pf_idx}", width='stretch'):
                st.session_state[f"confirm_replace_{pf_idx}"] = "sample"
        with bc4:
            if st.button("Clear", icon=":material/backspace:", key=f"clear_{pf_idx}", width='stretch'):
                st.session_state[f"confirm_replace_{pf_idx}"] = "clear"
        with bc5:
            if st.button("Delete", icon=":material/delete:", key=f"del_pf_{pf_idx}", type="secondary", width='stretch'):
                st.session_state[f"confirm_del_{pf_idx}"] = True

    action = st.session_state.get(f"confirm_replace_{pf_idx}")
    if action:
        if stocks:
            st.warning(f"This removes the {len(stocks)} holdings now in this portfolio"
                       + (" and loads sample data instead." if action == "sample" else ".") + " This cannot be undone.")
        else:
            st.info("Load sample holdings into this portfolio?" if action == "sample" else "This portfolio is already empty.")
        ra, rb, _ = st.columns([1,1,3])
        with ra:
            if st.button("Yes, continue", key=f"yes_replace_{pf_idx}", type="primary"):
                pf["stocks"] = [dict(d) for d in DEFAULT_PORTFOLIO] if action == "sample" else []
                pf["results"] = []; pf["analyzed"] = False
                if action == "sample":
                    refresh_current_values(pf["stocks"])
                st.session_state.pop(f"confirm_replace_{pf_idx}", None)
                save_portfolios()
                st.rerun()
        with rb:
            if st.button("Cancel", key=f"no_replace_{pf_idx}"):
                st.session_state.pop(f"confirm_replace_{pf_idx}", None)
                st.rerun()

    # Delete confirmation
    if st.session_state.get(f"confirm_del_{pf_idx}"):
        st.markdown(f'<div class="warn-block">⚠️ Delete portfolio <b>{_esc(pf.get("name",""))}</b>? This cannot be undone.</div>', unsafe_allow_html=True)
        dc1, dc2, _ = st.columns([1,1,3])
        with dc1:
            if st.button("✅ Yes, delete", key=f"yes_del_{pf_idx}", type="primary"):
                portfolios = st.session_state.get("portfolios", [])
                portfolios.pop(pf_idx)
                st.session_state.portfolios = portfolios
                st.session_state.active_portfolio_idx = max(0, pf_idx - 1)
                st.session_state.pop(f"confirm_del_{pf_idx}", None)
                save_portfolios()
                st.rerun()
        with dc2:
            if st.button("✗ Cancel", key=f"no_del_{pf_idx}"):
                st.session_state.pop(f"confirm_del_{pf_idx}", None)
                st.rerun()

    if st.session_state.get(f"show_import_stocks_{pf_idx}"):
        with st.expander("📂 IMPORT HOLDINGS FROM FILE", expanded=True):
            st.markdown('<div style="font-size:11px;color:var(--text-muted);margin-bottom:8px;">Upload your Zerodha or Angel One holdings export — parsed stocks are added to this portfolio (existing holdings are kept).</div>', unsafe_allow_html=True)
            imp_broker = st.selectbox(
                "Broker format", ["Auto-detect", "Zerodha Holdings", "Angel One Holdings", "Generic / Master Template"],
                key=f"imp_broker_{pf_idx}", label_visibility="collapsed",
            )
            _imp_broker_map = {"Auto-detect": "auto", "Zerodha Holdings": "zerodha",
                                "Angel One Holdings": "angel", "Generic / Master Template": "generic"}
            imp_file = st.file_uploader("Upload file", type=["xlsx","xls","csv"],
                                         key=f"imp_file_{pf_idx}", label_visibility="collapsed")
            ic1, ic2, _ = st.columns([1,1,3])
            with ic1:
                if st.button("✅ Import", key=f"do_import_{pf_idx}", type="primary"):
                    if imp_file is None:
                        st.error("Choose a file first.")
                    else:
                        try:
                            fbytes = imp_file.read()
                            if imp_file.name.lower().endswith(".csv") and _imp_broker_map[imp_broker] != "generic":
                                parsed, err = parse_master_template(fbytes, imp_file.name)
                            else:
                                parsed, err = parse_broker_file(fbytes, imp_file.name, _imp_broker_map[imp_broker])
                            warn = None
                            if err and str(err).startswith("__WARN__"):
                                warn = err.replace("__WARN__", "").strip(); err = None
                            if err:
                                st.error(f"❌ {err}")
                            else:
                                new_stocks = parsed or []
                                if new_stocks:
                                    with st.spinner(f"Fetching live prices for {len(new_stocks)} stocks…"):
                                        new_stocks = refresh_current_values(new_stocks)
                                pf["stocks"].extend(new_stocks)
                                pf["results"] = []; pf["analyzed"] = False
                                if save_portfolios():
                                    notify(f"Imported {len(new_stocks)} stocks into '{pf['name']}'.", "success")
                                if warn: notify(warn, "info")
                                st.session_state[f"show_import_stocks_{pf_idx}"] = False
                                st.rerun()
                        except Exception:
                            _log.error("Import failed", exc_info=True)
                            st.error("❌ That file could not be imported. Please check it and try again.")
            with ic2:
                if st.button("✕ Cancel", key=f"cancel_import_{pf_idx}"):
                    st.session_state[f"show_import_stocks_{pf_idx}"] = False
                    st.rerun()

    if st.session_state.get(f"show_add_stock_{pf_idx}"):
        with st.expander("＋ ADD STOCK MANUALLY", expanded=True):
            ac1,ac2,ac3,ac4,ac5 = st.columns([2,2,1,1,1])
            with ac1: new_tick = st.text_input("Ticker (.NS)", placeholder="RELIANCE.NS", key=f"nt_{pf_idx}")
            with ac2: new_nm   = st.text_input("Name", placeholder="Reliance Industries", key=f"nn_{pf_idx}")
            with ac3: new_qt   = st.number_input("Qty", min_value=0.001, value=10.0, step=1.0, format="%g", key=f"nq_{pf_idx}")
            with ac4: new_pr   = st.number_input("Avg Price ₹", min_value=0.01, value=100.0, key=f"np_{pf_idx}")
            with ac5:
                st.markdown("<br>", unsafe_allow_html=True)
                if st.button("Add", key=f"do_add_{pf_idx}"):
                    if new_tick:
                        inv = new_qt * new_pr
                        pf["stocks"].append({
                            "ticker":new_tick.strip().upper(),"name":new_nm or new_tick,
                            "qty":clean_qty(new_qt),"buy_price":new_pr,"invested":inv,
                            "market_value":0,"pnl_broker":0,"sector":"N/A","ltp":0,"market_cap_type":"N/A",
                        })
                        refresh_current_values(pf["stocks"][-1:])
                        pf["results"] = []; pf["analyzed"] = False
                        st.session_state[f"show_add_stock_{pf_idx}"] = False
                        save_portfolios()
                        st.rerun()

    if not stocks:
        st.markdown('<div class="warn-block">No stocks in this portfolio. Click ＋ Stock or ⊡ Sample to get started.</div>', unsafe_allow_html=True)
        return

    rows_html = ""
    for s in stocks:
        pnl_b = holding_value(s) - num(s.get("invested"))
        pc = "#00c87a" if pnl_b >= 0 else "#ff3b5c"
        cur_val = s.get("market_value", 0)
        rows_html += f"""<tr>
            <td><div style="font-weight:600;">{_esc(s['name'][:25])}{' ⚠️' if s.get('ticker_check') else ''}</div></td>
            <td class="mono" style="color:var(--text-muted);">{_esc(s['ticker'])}</td>
            <td class="mono">{s['qty']}</td>
            <td class="mono">{'••••••' if _values_hidden() else f"₹{s['buy_price']:,.1f}"}</td>
            <td class="mono">{money(s.get('invested',0))}</td>
            <td class="mono">{money(cur_val) if cur_val else "—"}</td>
            <td class="mono" style="color:{pc};">{money(pnl_b, signed=True) if has_price(s) else "—"}</td>
        </tr>"""

    st.markdown(f"""<div class="t-card">
        <div class="t-card-header">
            <div class="t-card-title">
                <span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:{color};margin-right:8px;"></span>
                {_esc(pf['name'].upper())} — {len(stocks)} HOLDINGS
            </div>
        </div>
        <table class="t-table"><thead><tr>
            <th>Company</th><th>Ticker</th><th>Qty</th><th>Avg Price</th><th>Invested</th><th>Current Value</th><th>P&L</th>
        </tr></thead><tbody>{rows_html}</tbody></table>
    </div>""", unsafe_allow_html=True)

    render_ticker_check(pf, pf_idx)

    if not pf.get("analyzed") or not results:
        st.markdown("<br>", unsafe_allow_html=True)
        st.markdown(
            '<div class="info-block">📡 This will fetch live price data from NSE/BSE for each stock. '
            'Allow 5–10 seconds per stock.</div>',
            unsafe_allow_html=True
        )
        if st.button(f"🔍 Analyze {pf['name']} Portfolio", key=f"analyze_{pf_idx}", width='stretch', type="primary"):
            total    = len(stocks)
            progress = st.progress(0, text=f"Starting analysis — 0 / {total} stocks...")
            status   = st.empty()
            analyzed = []

            # Run sequentially — avoids Streamlit thread-safety crash
            # (st.progress cannot be called from ThreadPoolExecutor threads)
            for i, item in enumerate(stocks):
                status.markdown(
                    f'<div class="info-block">🔄 Analyzing <b>{_esc(item.get("name", item["ticker"]))}</b> '
                    f'({i+1}/{total})…</div>',
                    unsafe_allow_html=True
                )
                result = analyze_single_portfolio_stock(item)
                analyzed.append(result)
                progress.progress((i + 1) / total, text=f"Done {i+1} / {total} stocks")

            progress.empty()
            status.empty()
            pf["results"]  = analyzed
            pf["analyzed"] = True
            # Sync live prices back into the raw holdings list so the
            # Current Value column reflects real data, not the stale
            # import-time placeholder.
            by_ticker = {r.get("ticker"): r for r in analyzed if not r.get("error")}
            for s in pf["stocks"]:
                r = by_ticker.get(s.get("ticker"))
                if r:
                    s["market_value"] = round(r.get("market_value", 0), 2)
                    s["ltp"] = round(r.get("cmp", 0), 2)
                    s["pnl_broker"] = round(r.get("market_value", 0) - s.get("invested", 0), 2)
            pf["pnl_pct"] = portfolio_totals(pf["stocks"])[3]
            failed = [r["name"] for r in analyzed if r.get("error")]
            if failed:
                notify(f"No analysis for: {', '.join(failed[:8])}. {next(r['error'] for r in analyzed if r.get('error'))}")
            save_portfolios()
            st.rerun()
    else:
        render_portfolio_results(results, pf, pf_idx)

# ─────────────────────────────────────────────
# PORTFOLIO RESULTS
# ─────────────────────────────────────────────
def render_portfolio_results(results, pf, pf_idx):
    if not results: return
    color = pf.get("color", portfolio_color(pf_idx))

    total_inv, total_mkt, total_pnl, total_pnl_pct, _ = portfolio_totals(results)
    buy_c  = sum(1 for r in results if r.get("decision")=="BUY")
    hold_c = sum(1 for r in results if r.get("decision")=="HOLD")
    avoid_c= sum(1 for r in results if r.get("decision")=="AVOID")
    avg_score = avg_score_of(results) or 0
    total_div = sum(r.get("div_data",{}).get("total_received",0) for r in results if r.get("div_data"))

    c1,c2,c3,c4,c5 = st.columns(5)
    summary = [
        ("INVESTED",     fmt_inr(total_inv),  f"{len(results)} holdings", "blue"),
        ("CURRENT VALUE",fmt_inr(total_mkt),  "live prices",              "cyan"),
        ("TOTAL P&L",    money(total_pnl, signed=True), f"{total_pnl_pct:+.1f}%", "green" if total_pnl>=0 else "red"),
        ("AVG SCORE",    f"{avg_score}/100",   "portfolio quality",        "blue"),
        ("DIV INCOME 3Y",fmt_inr(total_div) if total_div>0 else "—", f"{buy_c}B·{hold_c}H·{avoid_c}A", "amber"),
    ]
    for col,(lbl,val,sub,accent) in zip([c1,c2,c3,c4,c5],summary):
        with col:
            st.markdown(f"""<div class="stat-tile {accent}">
                <div class="stat-label">{lbl}</div>
                <div class="stat-value {accent}">{val}</div>
                <div class="stat-sub">{sub}</div>
            </div>""", unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    col_table, col_side = st.columns([3,1])

    with col_table:
        # Table header
        st.markdown(f"""<div class="t-card">
            <div class="t-card-header">
                <div class="t-card-title">
                    <span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:{color};margin-right:8px;"></span>
                    HOLDINGS — SORTED BY SCORE
                </div>
                <div style="font-family:'DM Mono',monospace;font-size:9px;color:#2e4060;">CLICK ◆ TO OPEN IN ANALYZER</div>
            </div>
        </div>""", unsafe_allow_html=True)

        sorted_results = sorted(results, key=lambda x: -x.get("score_100",0))
        for row_idx, r in enumerate(sorted_results):
            pnl_pct  = r.get("pnl_pct",0)
            pnl_str  = f"+{pnl_pct:.1f}%" if pnl_pct>=0 else f"{pnl_pct:.1f}%"
            pnl_col  = "#3ecf8e" if pnl_pct>=0 else "#e05252"
            sc       = r.get("score_100",50)
            dec      = r.get("decision","HOLD")
            dec_col  = {"BUY":"#3ecf8e","HOLD":"#c9a84c","AVOID":"#e05252"}.get(dec,"#c9a84c")
            div      = r.get("div_data") or {}
            dy       = f"{div.get('yield_pct'):.1f}%" if div.get("yield_pct") else "—"
            roe_val  = r.get("roe")
            roe_str  = pct(roe_val) if roe_val else "—"
            roe_col  = "#3ecf8e" if (roe_val or 0)>0.15 else ("#c9a84c" if roe_val else "#2e4060")
            fill     = score_fill(sc)
            ticker   = r.get("ticker","")
            # Unique key: portfolio index + row index (avoid ticker dots causing key issues)
            btn_key  = f"az_btn_{pf_idx}_{row_idx}"

            row_c1, row_c2 = st.columns([6, 1])
            with row_c1:
                st.markdown(f"""<div style="background:linear-gradient(145deg,#111827,#0d1220);border:1px solid #1e2d46;
                    border-radius:8px;padding:10px 16px;margin-bottom:6px;display:flex;align-items:center;gap:16px;">
                  <div style="width:36px;height:36px;background:linear-gradient(135deg,#1a2338,#2e4060);border-radius:6px;
                    display:flex;align-items:center;justify-content:center;font-family:'DM Mono',monospace;
                    font-size:11px;font-weight:700;color:#a8b8cc;flex-shrink:0;">{_esc(ticker.replace('.NS','').replace('.BO','')[:4])}</div>
                  <div style="flex:1;min-width:0;">
                    <div style="font-size:13px;font-weight:600;color:#e2e8f0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{_esc(r['name'][:26])}</div>
                    <div style="font-family:'DM Mono',monospace;font-size:9px;color:#5a7090;">{_esc(r.get('sector','N/A'))} · {_esc(ticker)}</div>
                  </div>
                  <div style="text-align:right;flex-shrink:0;">
                    <div style="font-family:'DM Mono',monospace;font-size:13px;font-weight:600;color:#e2e8f0;">₹{r.get('cmp',0):,.0f}</div>
                    <div style="font-family:'DM Mono',monospace;font-size:11px;color:{pnl_col};">{pnl_str}</div>
                  </div>
                  <div style="flex-shrink:0;width:80px;">
                    <div style="height:4px;background:#1e2d46;border-radius:2px;overflow:hidden;margin-bottom:3px;">
                      <div style="width:{sc}%;height:100%;background:{fill};border-radius:2px;"></div>
                    </div>
                    <div style="font-family:'DM Mono',monospace;font-size:10px;color:#a8b8cc;">{sc}/100</div>
                  </div>
                  <div style="flex-shrink:0;text-align:center;">
                    <div style="font-family:'DM Mono',monospace;font-size:9px;color:#5a7090;">ROE</div>
                    <div style="font-family:'DM Mono',monospace;font-size:11px;font-weight:600;color:{roe_col};">{roe_str}</div>
                  </div>
                  <div style="flex-shrink:0;text-align:center;">
                    <div style="font-family:'DM Mono',monospace;font-size:9px;color:#5a7090;">DIV</div>
                    <div style="font-family:'DM Mono',monospace;font-size:11px;color:#a8b8cc;">{dy}</div>
                  </div>
                  <span style="background:{dec_col};color:#080b12;font-family:'DM Mono',monospace;font-size:9px;
                    font-weight:700;padding:3px 8px;border-radius:4px;flex-shrink:0;">{dec}</span>
                </div>""", unsafe_allow_html=True)
            with row_c2:
                if st.button("◆ Analyze", key=btn_key, width='stretch'):
                    existing = dict(r)
                    existing["company_name"] = r.get("name", ticker)
                    existing["dec_col"]  = dec_col
                    existing["tech_r"]   = r.get("tech_reasons", [])
                    existing["tech_w"]   = r.get("tech_warnings", [])
                    existing["fund_r"]   = r.get("fund_reasons", [])
                    existing["fund_w"]   = r.get("fund_warnings", [])
                    existing["price"]    = r.get("cmp", 0)
                    existing["proj_3y"]  = r.get("cmp", 0) * ((1 + r.get("cagr", 10) / 100) ** 3)
                    if r.get("df") is not None and not r["df"].empty:
                        try:
                            existing["commentary"] = generate_commentary(
                                r.get("info", {}), r["df"], r.get("tech_s", 0), r.get("fund_s", 0),
                                r.get("score_100", 0), r.get("cagr", 10),
                                r.get("bp", {}), r.get("sent_label", "Neutral")
                            )
                        except Exception:
                            existing["commentary"] = "Commentary unavailable."
                    else:
                        existing["commentary"] = "Re-run analysis for full commentary."
                    st.session_state.az_ticker = ticker
                    st.session_state.az_result = existing
                    notify(f"{r.get('name', ticker)} is ready in the Analyzer tab.", "info")
                    st.rerun()

        alerts = concentration_risk(results)
        if alerts:
            for a in alerts:
                st.markdown(f'<div class="warn-block">⚠️ {_esc(a["msg"])}</div>', unsafe_allow_html=True)

    with col_side:
        # Sector donut
        sector_map = {}
        for r in results:
            sec = r.get("sector","N/A")
            val = holding_value(r)
            sector_map[sec] = sector_map.get(sec,0) + val
        total_val = sum(sector_map.values()) or 1
        sec_colors = ["#0090ff","#00c87a","#ffb000","#ff3b5c","#a855f7","#00d4ff"]
        legend_html, conic_parts, running = "", [], 0
        for j,(sec,val) in enumerate(sorted(sector_map.items(), key=lambda x:-x[1])[:5]):
            pct_val = val/total_val*100
            c = sec_colors[j%len(sec_colors)]
            conic_parts.append(f"{c} {running:.0f}deg {running+pct_val*3.6:.0f}deg")
            running += pct_val*3.6
            legend_html += f"""<div style="display:flex;align-items:center;gap:6px;margin-bottom:5px;font-size:10px;">
                <div style="width:7px;height:7px;border-radius:1px;background:{c};flex-shrink:0;"></div>
                <span style="color:#7a90a8;flex:1;">{_esc(str(sec)[:14])}</span>
                <span style="font-family:var(--font-mono,'Fira Code',monospace);font-size:9px;color:var(--text-muted);">{pct_val:.0f}%</span>
            </div>"""
        conic = ",".join(conic_parts)

        st.markdown(f"""<div class="t-card">
            <div class="t-card-header"><div class="t-card-title">SECTOR ALLOCATION</div></div>
            <div style="padding:16px;text-align:center;">
                <div style="width:90px;height:90px;border-radius:50%;background:conic-gradient({conic});margin:0 auto 12px;position:relative;">
                    <div style="position:absolute;width:52px;height:52px;background:var(--bg-card);border-radius:50%;top:50%;left:50%;transform:translate(-50%,-50%);display:flex;align-items:center;justify-content:center;flex-direction:column;">
                        <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:12px;font-weight:700;color:var(--text-primary);">{len(results)}</div>
                        <div style="font-size:8px;color:var(--text-muted);">stks</div>
                    </div>
                </div>
                {legend_html}
            </div>
        </div>""", unsafe_allow_html=True)

        # Key signals
        avg_pe  = np.mean([r.get("pe") for r in results if r.get("pe")]) if any(r.get("pe") for r in results) else None
        avg_roe = np.mean([r.get("roe") for r in results if r.get("roe")]) if any(r.get("roe") for r in results) else None
        div_payers = sum(1 for r in results if (r.get("div_data") or {}).get("consistency","NO_DIV")!="NO_DIV")
        consistent_payers = sum(1 for r in results if (r.get("div_data") or {}).get("consistency")=="CONSISTENT")

        st.markdown(f"""<div class="t-card">
            <div class="t-card-header"><div class="t-card-title">KEY SIGNALS</div></div>
            <div>
                <div class="sig-row"><span>📊</span><span style="flex:1;font-size:11px;color:#7a90a8;">Avg Score</span><span class="{'sig-green' if avg_score>=60 else 'sig-amber'}">{avg_score}/100</span></div>
                <div class="sig-row"><span>🏦</span><span style="flex:1;font-size:11px;color:#7a90a8;">Avg ROE</span><span class="{'sig-green' if avg_roe and avg_roe>0.15 else 'sig-amber'}">{pct(avg_roe) if avg_roe else '—'}</span></div>
                <div class="sig-row"><span>💰</span><span style="flex:1;font-size:11px;color:#7a90a8;">Avg P/E</span><span class="{'sig-green' if avg_pe and avg_pe<25 else 'sig-amber' if avg_pe and avg_pe<40 else 'sig-red'}">{f'{avg_pe:.1f}x' if avg_pe else '—'}</span></div>
                <div class="sig-row"><span>✅</span><span style="flex:1;font-size:11px;color:#7a90a8;">BUY Signals</span><span class="sig-green">{buy_c}/{len(results)}</span></div>
                <div class="sig-row"><span>💸</span><span style="flex:1;font-size:11px;color:#7a90a8;">Div Payers</span><span class="sig-cyan">{div_payers}/{len(results)}</span></div>
                <div class="sig-row"><span>🔁</span><span style="flex:1;font-size:11px;color:#7a90a8;">Consistent</span><span class="sig-green">{consistent_payers}/{len(results)}</span></div>
            </div>
        </div>""", unsafe_allow_html=True)

    # Export
    st.markdown("<br>", unsafe_allow_html=True)
    ec1,ec2,ec3 = st.columns([1,1,2])
    with ec1:
        excel_data = generate_excel_report(results)
        st.download_button("⬇ Export Excel", data=excel_data,
                           file_name=f"{pf['name']}_analysis.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           width='stretch')
    with ec2:
        if st.button("🔬 Deep Dive", key=f"deep_{pf_idx}", width='stretch'):
            st.session_state[f"show_deep_{pf_idx}"] = not st.session_state.get(f"show_deep_{pf_idx}", False)
            st.rerun()

    if st.session_state.get(f"show_deep_{pf_idx}"):
        st.markdown('<div class="sec-hdr" style="margin-top:16px;">DEEP STOCK ANALYSIS</div>', unsafe_allow_html=True)
        for r in sorted(results, key=lambda x: -x.get("score_100",0)):
            render_deep_stock(r)

# ─────────────────────────────────────────────
# DEEP DIVE STOCK CARD
# ─────────────────────────────────────────────
def render_deep_stock(r):
    sc = r.get("score_100",50)
    dec = r.get("decision","HOLD")
    dec_col = {"BUY":"#00c87a","HOLD":"#ffb000","AVOID":"#ff3b5c"}.get(dec,"#ffb000")

    with st.expander(f"{'▲' if dec=='BUY' else '►' if dec=='HOLD' else '▼'} {r['name']} — {sc}/100 — {dec}", expanded=False):
        pnl_pct = r.get("pnl_pct",0)
        pnl_str = f"+{pnl_pct:.1f}%" if pnl_pct>=0 else f"{pnl_pct:.1f}%"
        pnl_col = "#00c87a" if pnl_pct>=0 else "#ff3b5c"
        grade   = score_to_badge_html(sc)

        st.markdown(f"""<div style="background:var(--bg-card);border:1px solid var(--border);border-radius:4px;padding:16px 20px;margin-bottom:16px;display:flex;align-items:center;gap:16px;">
            <div style="width:44px;height:44px;background:linear-gradient(135deg,#0090ff,#00d4ff);border-radius:4px;
                display:flex;align-items:center;justify-content:center;font-family:var(--font-mono,'Fira Code',monospace);font-size:14px;font-weight:700;color:white;">
                {_esc(r['ticker'][:2])}
            </div>
            <div style="flex:1;">
                <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:10px;color:#0090ff;letter-spacing:1px;">{_esc(r['ticker'])}</div>
                <div style="font-size:16px;font-weight:700;color:var(--text-primary);">{_esc(r['name'])}</div>
                <div style="font-size:10px;color:var(--text-muted);">{_esc(r.get('sector','N/A'))} · {r.get('market_cap_type','N/A')}</div>
            </div>
            <div style="display:flex;align-items:center;gap:20px;">
                <div>
                    <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:9px;color:var(--text-muted);letter-spacing:1px;">SCORE</div>
                    <div style="display:flex;align-items:center;gap:8px;">{grade}<span style="font-family:var(--font-mono,'Fira Code',monospace);font-size:22px;font-weight:700;color:var(--text-primary);">{sc}<span style="font-size:12px;color:var(--text-muted);">/100</span></span></div>
                </div>
                <div style="text-align:right;">
                    <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:9px;color:var(--text-muted);">CMP</div>
                    <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:20px;font-weight:700;color:var(--text-primary);">₹{r.get('cmp',0):,.0f}</div>
                    <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:11px;color:{pnl_col};">{pnl_str} from buy</div>
                </div>
                <span style="background:{dec_col};color:white;font-family:var(--font-mono,'Fira Code',monospace);font-size:11px;font-weight:700;padding:6px 14px;border-radius:2px;letter-spacing:1px;">{dec}</span>
            </div>
        </div>""", unsafe_allow_html=True)

        # Metrics
        mc1,mc2,mc3,mc4 = st.columns(4)
        metrics = [
            ("P/E RATIO",  f"{r.get('pe'):.1f}x" if r.get('pe') else "N/A"),
            ("ROE",        pct(r.get('roe')) if r.get('roe') else "N/A"),
            ("D/E RATIO",  f"{r.get('de'):.1f}" if r.get('de') is not None else "N/A"),
            ("REV GROWTH", pct(r.get('rev_growth')) if r.get('rev_growth') else "N/A"),
        ]
        for col,(lbl,val) in zip([mc1,mc2,mc3,mc4],metrics):
            with col:
                st.markdown(f"""<div class="metric-card">
                    <div class="metric-label">{lbl}</div>
                    <div class="metric-val">{val}</div>
                </div>""", unsafe_allow_html=True)

        # Dividend section
        div_data = r.get("div_data")
        if div_data:
            st.markdown(render_dividend_section(div_data), unsafe_allow_html=True)

        # Chart
        if r.get("df") is not None and not r["df"].empty:
            st.plotly_chart(build_stock_chart(r["df"], r["buy_price"], r["ticker"]), width='stretch')

        # Scorecard
        tc1,tc2 = st.columns(2)
        with tc1:
            st.markdown(f'<div class="sec-hdr">TECHNICAL SCORE: {r.get("tech_s",0)}/5</div>', unsafe_allow_html=True)
            for reason in r.get("tech_reasons",[])[:4]:
                st.markdown(f'<div class="ok-block">{reason}</div>', unsafe_allow_html=True)
            for warn in r.get("tech_warnings",[])[:3]:
                st.markdown(f'<div class="danger-block">{warn}</div>', unsafe_allow_html=True)
        with tc2:
            st.markdown(f'<div class="sec-hdr">FUNDAMENTAL SCORE: {r.get("fund_s",0)}/5</div>', unsafe_allow_html=True)
            for reason in r.get("fund_reasons",[])[:4]:
                st.markdown(f'<div class="ok-block">{reason}</div>', unsafe_allow_html=True)
            for warn in r.get("fund_warnings",[])[:3]:
                st.markdown(f'<div class="danger-block">{warn}</div>', unsafe_allow_html=True)

        # News
        headlines = r.get("headlines",[])
        if headlines:
            st.markdown('<div class="sec-hdr" style="margin-top:12px;">LATEST NEWS</div>', unsafe_allow_html=True)
            with st.container(border=True):
                for h in headlines[:4]:
                    sent_html = headline_tag(h)
                    st.markdown(f"""<div class="news-item">
                        <div class="news-headline">{_esc(h[:120])}</div>
                        <div class="news-meta">{sent_html}</div>
                    </div>""", unsafe_allow_html=True)

# ─────────────────────────────────────────────
# STOCK ANALYZER PAGE
# ─────────────────────────────────────────────
def page_analyzer():
    st.markdown("""
    <div style="padding:0 0 16px;">
        <div style="font-family:'Fraunces',serif;font-size:24px;font-weight:600;color:var(--text-primary);">STOCK DEEP DIVE</div>
        <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:10px;color:var(--text-muted);margin-top:2px;">
            FULL TECHNICAL + FUNDAMENTAL + DIVIDEND ANALYSIS FOR ANY NSE/BSE STOCK
        </div>
    </div>""", unsafe_allow_html=True)

    # ── Persistent state so switching tabs doesn't wipe the result ──
    if "az_ticker"  not in st.session_state: st.session_state.az_ticker  = ""
    if "az_result"  not in st.session_state: st.session_state.az_result  = None
    if "az_query"   not in st.session_state: st.session_state.az_query   = ""

    ss = st.session_state
    c1, c2 = st.columns([4,1])
    with c1:
        query_input = st.text_input("Search company or ticker", placeholder="e.g. Reliance, HDFC Bank, TCS.NS…",
                                    label_visibility="collapsed", key="analyzer_query")
    with c2:
        do_search = st.button("🔍 Search", width='stretch', key="do_search")

    q = query_input.strip()
    new_search = bool(q) and (do_search or q != ss.az_query)
    if new_search:
        ss.az_query = q
        qu = q.upper()
        if qu.endswith((".NS", ".BO")):
            ss.az_matches = [(qu, qu)]
        else:
            with st.spinner("Searching NSE/BSE…"):
                ss.az_matches = search_ticker_live(q)
                if not ss.az_matches:
                    guess, certain = resolve_ticker(q)
                    ss.az_matches = [(guess if certain else f"{guess} (best guess)", guess)] if guess else []
        if not ss.az_matches:
            st.markdown('<div class="warn-block">⚠️ No matching NSE/BSE company found. Try a shorter or different name.</div>', unsafe_allow_html=True)

    matches, target = ss.get("az_matches", []), None
    if q and matches:
        target = matches[0][1]
        if len(matches) > 1:
            labels = dict((t, label) for label, t in matches)
            target = st.selectbox("Select the company", list(labels), format_func=labels.get, key=f"analyzer_pick_{ss.az_query}")
        elif "best guess" in matches[0][0]:
            st.markdown(f'<div class="info-block">No live match found — trying best guess: <b>{_esc(target)}</b></div>', unsafe_allow_html=True)

    # Analyse only when the user searched or picked something else, so a stock opened
    # from a portfolio isn't replaced by an old search.
    if target and (new_search or target != ss.get("az_target")):
        ss.az_target = ss.az_ticker = target
        ss.az_result = None
        with st.spinner(f"Fetching {target}…"):
            scored = score_stock(target)
            if scored["error"]:
                st.markdown(f'<div class="danger-block">❌ {_esc(scored["error"])}</div>', unsafe_allow_html=True)
                return
            info = scored["info"]
            headlines = fetch_news(target)
            sent_label = analyze_sentiment(headlines)[1]
            ss.az_result = {**scored, "company_name": safe_get(info.get("longName"), target),
                "headlines": headlines, "sent_label": sent_label, "div_data": fetch_dividend_data(target),
                "commentary": generate_commentary(info, scored["df"], scored["tech_s"], scored["fund_s"],
                                                  scored["score_100"], scored["cagr"], scored["bp"], sent_label)}

    # ── Render stored result (survives tab switches) ──
    R = st.session_state.az_result

    # If result came from portfolio but has no usable data, clear it so user can re-fetch
    if R is not None and (R.get("df") is None or R.get("error")):
        err = R.get("error","")
        st.markdown(f'<div class="warn-block">⚠️ No data available for <b>{_esc(st.session_state.az_ticker)}</b>{(": " + _esc(err)) if err else ""}. Search for it above to try again, or check the ticker symbol.</div>', unsafe_allow_html=True)
        st.session_state.az_result = None
        return

    if R is None:
        st.markdown("""
        <div style="text-align:center;padding:80px 20px;">
            <div style="font-family:'Fraunces',serif;font-size:48px;font-weight:600;letter-spacing:4px;color:#1e2d46;margin-bottom:12px;">ENTER A TICKER</div>
            <div style="font-family:'DM Mono',monospace;font-size:11px;color:#5a7090;">
                RELIANCE.NS · TCS.NS · HDFCBANK.NS · INFY.NS · BAJFINANCE.NS
            </div>
            <div style="font-family:'DM Mono',monospace;font-size:10px;color:#2e4060;margin-top:8px;">
                or click ◆ Analyze on any analysed stock in the Stocks tab
            </div>
        </div>""", unsafe_allow_html=True)
        return

    # unpack — safe for both fresh Analyzer results AND portfolio-sourced results
    df           = R.get("df");          info        = R.get("info", {})
    tech_s       = R.get("tech_s", 0);  tech_r      = R.get("tech_r") or R.get("tech_reasons", []);  tech_w = R.get("tech_w") or R.get("tech_warnings", [])
    fund_s       = R.get("fund_s", 0);  fund_r      = R.get("fund_r") or R.get("fund_reasons", []);  fund_w = R.get("fund_w") or R.get("fund_warnings", [])
    score_100    = R.get("score_100", 50)
    decision     = R.get("decision", "HOLD")
    dec_col      = R.get("dec_col", {"BUY":"#3ecf8e","HOLD":"#c9a84c","AVOID":"#e05252"}.get(decision,"#c9a84c"))
    price        = R.get("price") or R.get("cmp", 0)
    cagr         = R.get("cagr", 10)
    proj_3y      = R.get("proj_3y", price * ((1 + cagr/100)**3) if price else 0)
    bp           = R.get("bp", {})
    company_name = R.get("company_name") or R.get("name", st.session_state.az_ticker)
    headlines    = R.get("headlines", [])
    sent_label   = R.get("sent_label", "Neutral")
    commentary   = R.get("commentary", "")
    div_data     = R.get("div_data")
    ticker       = st.session_state.az_ticker

    grade = score_to_badge_html(score_100)

    # Hero header
    st.markdown(f"""<div style="background:var(--bg-card);border:1px solid var(--border);border-radius:4px;padding:18px 24px;margin-bottom:20px;display:flex;align-items:center;gap:16px;">
        <div style="width:52px;height:52px;background:linear-gradient(135deg,#0090ff,#00d4ff);border-radius:4px;
            display:flex;align-items:center;justify-content:center;font-family:var(--font-mono,'Fira Code',monospace);font-size:18px;font-weight:700;color:white;">
            {safe_get(info.get('symbol'),ticker)[:2]}
        </div>
        <div style="flex:1;">
            <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:10px;color:#0090ff;letter-spacing:2px;">{safe_get(info.get('symbol'),ticker)} · {safe_get(info.get('exchange'),'NSE')}</div>
            <div style="font-size:20px;font-weight:700;color:var(--text-primary);">{_esc(company_name)}</div>
            <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:9px;color:var(--text-muted);">{safe_get(info.get('sector'),'N/A')} · {safe_get(info.get('industry'),'N/A')}</div>
        </div>
        <div style="display:flex;align-items:center;gap:24px;">
            <div>
                <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:9px;color:var(--text-muted);letter-spacing:1.5px;">SCORE</div>
                <div style="display:flex;align-items:center;gap:8px;margin-top:4px;">{grade}
                    <span style="font-family:var(--font-mono,'Fira Code',monospace);font-size:26px;font-weight:700;color:var(--text-primary);">{score_100}<span style="font-size:13px;color:var(--text-muted);">/100</span></span>
                </div>
            </div>
            <div style="text-align:right;">
                <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:9px;color:var(--text-muted);letter-spacing:1.5px;">LAST PRICE</div>
                <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:28px;font-weight:700;color:var(--text-primary);margin-top:4px;">₹{price:,.2f}</div>
            </div>
            <span style="background:{dec_col};color:white;font-family:var(--font-mono,'Fira Code',monospace);font-size:13px;font-weight:700;padding:10px 20px;border-radius:2px;letter-spacing:1.5px;">{decision}</span>
        </div>
    </div>""", unsafe_allow_html=True)

    # Metric row
    pe    = safe_get(info.get("trailingPE"))
    roe   = safe_get(info.get("returnOnEquity"))
    de    = safe_get(info.get("debtToEquity"))
    rev_g = safe_get(info.get("revenueGrowth"))
    mktcap= safe_get(info.get("marketCap"))

    m1,m2,m3,m4,m5 = st.columns(5)
    for col,(lbl,val,note) in zip([m1,m2,m3,m4,m5],[
        ("P/E RATIO",   f"{pe:.1f}x" if pe else "N/A",          "lower = cheaper"),
        ("ROE",          pct(roe) if roe else "N/A",              "higher = better"),
        ("D/E RATIO",    f"{de:.1f}" if de is not None else "N/A", "lower = safer"),
        ("REV GROWTH",   pct(rev_g) if rev_g else "N/A",          "YoY"),
        ("MARKET CAP",   fmt_cr(mktcap) if mktcap else "N/A",     "total valuation"),
    ]):
        with col:
            st.markdown(f"""<div class="stat-tile blue">
                <div class="stat-label">{lbl}</div>
                <div class="stat-value" style="font-size:16px;">{val}</div>
                <div class="stat-sub">{note}</div>
            </div>""", unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    tab1,tab2,tab3,tab4,tab5,tab6,tab7 = st.tabs(["📈 Chart","◈ Score","⊕ Peer Compare","💰 Dividends","📍 Buy Plan","📰 News","🧠 Analysis"])

    with tab1:
        if df is None or df.empty:
            st.markdown('<div class="warn-block">⚠️ No price data available for this ticker.</div>', unsafe_allow_html=True)
        else:
            # ── Chart controls ────────────────────────────────
            cc1,cc2,cc3,cc4 = st.columns([2,2,2,2])
            with cc1:
                chart_tf = st.selectbox("Timeframe", ["1mo","3mo","6mo","1y","2y","3y","5y"], index=3, key="chart_tf")
            with cc2:
                term_view = st.selectbox("View", [
                    "All Indicators","Short Term (3mo)","Mid Term (1y)","Long Term (3y+)"
                ], key="chart_term")
            with cc3:
                show_fib = st.checkbox("📐 Fibonacci", value=True, key="chart_fib")
            with cc4:
                show_sr  = st.checkbox("🎯 Support/Resistance", value=True, key="chart_sr")

            # Re-slice df by selected timeframe
            tf_days = {"1mo":30,"3mo":90,"6mo":180,"1y":365,"2y":730,"3y":1095,"5y":1825}
            days_back = tf_days.get(chart_tf, 365)
            df_full = df
            if days_back > 700:                    # scoring uses 2 years; longer charts need more
                longer, _, err5 = fetch_stock_data_cached(ticker, "5y")
                if not err5:
                    df_full = compute_indicators(longer.copy())
            df_view = df_full[df_full.index >= df_full.index[-1] - pd.Timedelta(days=days_back)]

            # Build enhanced chart
            st.plotly_chart(
                build_chart_enhanced(df_view, bp, show_fib=show_fib, show_sr=show_sr, term_view=term_view),
                width='stretch'
            )

            # ── Term-specific interpretation ──────────────────
            row = df.iloc[-1]
            if "Short" in term_view:
                st.markdown('<div class="sec-hdr">SHORT TERM SIGNALS (Days to Weeks)</div>', unsafe_allow_html=True)
                sc1,sc2,sc3,sc4 = st.columns(4)
                with sc1:
                    ab20 = row["Close"] > row["SMA20"]
                    c = "green" if ab20 else "red"
                    st.markdown(f'<div class="stat-tile {c}"><div class="stat-label">20 DMA</div><div class="stat-value {c}">{"ABOVE ▲" if ab20 else "BELOW ▼"}</div></div>', unsafe_allow_html=True)
                with sc2:
                    rsi_v = row["RSI"]
                    rsig = "HEALTHY" if 40<rsi_v<65 else ("OVERBOUGHT" if rsi_v>=65 else "OVERSOLD")
                    rc = "green" if rsig=="HEALTHY" else ("red" if rsig=="OVERBOUGHT" else "amber")
                    st.markdown(f'<div class="stat-tile {rc}"><div class="stat-label">RSI (14)</div><div class="stat-value {rc}">{rsi_v:.1f} — {rsig}</div></div>', unsafe_allow_html=True)
                with sc3:
                    mb = row["MACD"] > row["MACD_Signal"]
                    c = "green" if mb else "red"
                    st.markdown(f'<div class="stat-tile {c}"><div class="stat-label">MACD</div><div class="stat-value {c}">{"BULLISH ▲" if mb else "BEARISH ▼"}</div></div>', unsafe_allow_html=True)
                with sc4:
                    bp_pos = (price - row["BB_Lower"]) / (row["BB_Upper"] - row["BB_Lower"]) * 100 if (row["BB_Upper"] - row["BB_Lower"]) != 0 else 50
                    st.markdown(f'<div class="stat-tile blue"><div class="stat-label">BB POSITION</div><div class="stat-value">{bp_pos:.0f}%</div><div class="stat-sub">0%=lower · 100%=upper</div></div>', unsafe_allow_html=True)
            elif "Mid" in term_view:
                st.markdown('<div class="sec-hdr">MID TERM SIGNALS (Weeks to Months)</div>', unsafe_allow_html=True)
                sc1,sc2,sc3,sc4 = st.columns(4)
                with sc1:
                    ab50 = row["Close"] > row["SMA50"]
                    c = "green" if ab50 else "red"
                    st.markdown(f'<div class="stat-tile {c}"><div class="stat-label">50 DMA</div><div class="stat-value {c}">{"ABOVE ▲" if ab50 else "BELOW ▼"}</div></div>', unsafe_allow_html=True)
                with sc2:
                    rsi_v = row["RSI"]
                    rsig = "HEALTHY" if 40<rsi_v<65 else ("OVERBOUGHT" if rsi_v>=65 else "OVERSOLD")
                    rc = "green" if rsig=="HEALTHY" else ("red" if rsig=="OVERBOUGHT" else "amber")
                    st.markdown(f'<div class="stat-tile {rc}"><div class="stat-label">RSI (14)</div><div class="stat-value {rc}">{rsi_v:.1f} — {rsig}</div></div>', unsafe_allow_html=True)
                with sc3:
                    golden = row["SMA50"] > row["SMA200"] if not (np.isnan(row["SMA50"]) or np.isnan(row["SMA200"])) else False
                    c = "green" if golden else "red"
                    st.markdown(f'<div class="stat-tile {c}"><div class="stat-label">50/200 CROSS</div><div class="stat-value {c}">{"GOLDEN ▲" if golden else "DEATH ▼"}</div></div>', unsafe_allow_html=True)
                with sc4:
                    st.markdown(f'<div class="stat-tile blue"><div class="stat-label">SUPPORT</div><div class="stat-value">₹{bp["support"]:,.0f}</div><div class="stat-sub">60-day low</div></div>', unsafe_allow_html=True)
            else:  # Long term or All
                st.markdown('<div class="sec-hdr">LONG TERM SIGNALS (Months to Years)</div>', unsafe_allow_html=True)
                sc1,sc2,sc3,sc4 = st.columns(4)
                with sc1:
                    ab200 = row["Close"] > row["SMA200"] if not np.isnan(row["SMA200"]) else False
                    c = "green" if ab200 else "red"
                    st.markdown(f'<div class="stat-tile {c}"><div class="stat-label">200 DMA</div><div class="stat-value {c}">{"ABOVE ▲" if ab200 else "BELOW ▼"}</div></div>', unsafe_allow_html=True)
                with sc2:
                    rsi_v = row["RSI"]
                    rsig = "HEALTHY" if 40<rsi_v<65 else ("OVERBOUGHT" if rsi_v>=65 else "OVERSOLD")
                    rc = "green" if rsig=="HEALTHY" else ("red" if rsig=="OVERBOUGHT" else "amber")
                    st.markdown(f'<div class="stat-tile {rc}"><div class="stat-label">RSI (14)</div><div class="stat-value {rc}">{rsi_v:.1f} — {rsig}</div></div>', unsafe_allow_html=True)
                with sc3:
                    st.markdown(f'<div class="stat-tile blue"><div class="stat-label">STRONG SUPPORT</div><div class="stat-value">₹{bp["strong_support"]:,.0f}</div><div class="stat-sub">120-day low</div></div>', unsafe_allow_html=True)
                with sc4:
                    st.markdown(f'<div class="stat-tile blue"><div class="stat-label">RESISTANCE</div><div class="stat-value">₹{bp["resistance"]:,.0f}</div><div class="stat-sub">60-day high</div></div>', unsafe_allow_html=True)

            # ── Fibonacci table ───────────────────────────────
            if show_fib:
                st.markdown('<div class="sec-hdr" style="margin-top:12px;">📐 FIBONACCI RETRACEMENT LEVELS</div>', unsafe_allow_html=True)
                fib = compute_fibonacci(df_view)
                f1,f2,f3,f4,f5,f6 = st.columns(6)
                for col,(lbl,val,desc) in zip([f1,f2,f3,f4,f5,f6], [
                    ("0%",    fib["f0"],    "Swing High"),
                    ("23.6%", fib["f236"],  "Weak retracement"),
                    ("38.2%", fib["f382"],  "Moderate support"),
                    ("50%",   fib["f500"],  "Midpoint"),
                    ("61.8%", fib["f618"],  "Golden ratio"),
                    ("100%",  fib["f1000"], "Swing Low"),
                ]):
                    is_near = abs(price - val) / price < 0.015  # within 1.5%
                    border = "border-left:3px solid #c9a84c;" if is_near else ""
                    col.markdown(
                        '<div style="background:var(--bg-card);border:1px solid var(--border);' + border +
                        'border-radius:6px;padding:10px 12px;margin-bottom:4px;">' +
                        '<div style="font-size:9px;color:var(--accent-gold);font-family:DM Mono,monospace;letter-spacing:1px;">' + lbl + (" ★" if is_near else "") + '</div>' +
                        '<div style="font-size:14px;font-weight:700;color:var(--text-primary);">₹' + f"{val:,.0f}" + '</div>' +
                        '<div style="font-size:9px;color:var(--text-muted);">' + desc + '</div></div>',
                        unsafe_allow_html=True
                    )

    with tab2:
        screener   = R.get("screener",{})
        peer_s     = R.get("peer_s",0);  peer_r = R.get("peer_r",[]); peer_w = R.get("peer_w",[])
        hist_s     = R.get("hist_s",0);  hist_r = R.get("hist_r",[]); hist_w = R.get("hist_w",[])
        prom_s     = R.get("prom_s",0);  fii_s  = R.get("fii_s",0)
        prom_pct   = R.get("promoter_pct",0); inst   = R.get("inst_pct",0)
        t20  = int((tech_s/5)*20);  f25 = int((fund_s/5)*25)
        st.markdown(f'<div class="sec-hdr">COMPOSITE SCORE: {score_100}/100 — {decision}</div>', unsafe_allow_html=True)
        sources = [
            ("NSE/BSE Technical",  t20,  20, "#4a9eff",  tech_r,  tech_w),
            ("Fundamentals",f25, 25, "#3ecf8e",  fund_r,  fund_w),
            ("Promoter Holding",   prom_s,15,"#c9a84c",  [f"Promoter: {prom_pct:.1f}%" if prom_pct else "Data unavailable"],[]),
            ("FII / DII Inst.",    fii_s, 15,"#2dd4bf",  [f"Institutional: {inst:.1f}%" if inst else "Data unavailable"],[]),
            ("Peer Comparison",    peer_s,15,"#a78bfa",  peer_r,  peer_w),
            ("Historical Patterns",hist_s,10,"#f59e0b",  hist_r,  hist_w),
        ]
        col_list = st.columns(3)
        for i,(name,sc,mx,clr,pos,neg) in enumerate(sources):
            with col_list[i%3]:
                pct_fill = int(sc/mx*100)
                pos_html = "".join(f'<div style="font-size:10px;color:#a8b8cc;padding:2px 0;border-bottom:1px solid #1e2d46;">▸ {p[:55]}</div>' for p in pos[:2])
                neg_html = "".join(f'<div style="font-size:10px;color:#f07070;padding:2px 0;border-bottom:1px solid #1e2d46;">▾ {n[:55]}</div>' for n in neg[:2])
                st.markdown(f"""<div style="background:linear-gradient(145deg,#111827,#0d1220);border:1px solid #1e2d46;
                    border-radius:8px;padding:14px 16px;margin-bottom:12px;">
                  <div style="font-family:'DM Mono',monospace;font-size:9px;letter-spacing:2px;color:#5a7090;margin-bottom:6px;">{name.upper()}</div>
                  <div style="font-family:'Fraunces',serif;font-size:32px;font-weight:700;color:{clr};line-height:1;">{sc:.0f}<span style="font-size:12px;color:#2e4060;">/{mx}</span></div>
                  <div style="height:4px;background:#1e2d46;border-radius:2px;margin:8px 0 10px;overflow:hidden;">
                    <div style="width:{pct_fill}%;height:100%;background:{clr};border-radius:2px;"></div>
                  </div>
                  {pos_html}{neg_html}
                </div>""", unsafe_allow_html=True)

        if screener.get("ok"):
            st.markdown('<div class="sec-hdr" style="margin-top:4px;">SCREENER.IN DATA</div>', unsafe_allow_html=True)
            s1,s2,s3,s4,s5 = st.columns(5)
            for col,(lbl,val) in zip([s1,s2,s3,s4,s5],[
                ("PE",f"{screener.get('pe'):.1f}x" if screener.get("pe") else "—"),
                ("ROE",f"{screener.get('roe')*100:.1f}%" if screener.get("roe") else "—"),
                ("ROCE",f"{screener.get('roce')*100:.1f}%" if screener.get("roce") else "—"),
                ("SALES GR",f"{screener.get('sales_growth')*100:.1f}%" if screener.get("sales_growth") else "—"),
                ("PROMOTER",f"{screener.get('promoter_pct'):.1f}%" if screener.get("promoter_pct") else "—"),
            ]):
                with col:
                    st.markdown(f'<div class="metric-card"><div class="metric-label">{lbl}</div><div class="metric-val">{val}</div></div>', unsafe_allow_html=True)

    with tab3:
        peer_details = R.get("peer_details",[])
        st.markdown(f'<div class="sec-hdr">SECTOR PEER COMPARISON — Score {peer_s:.0f}/15</div>', unsafe_allow_html=True)
        if peer_details:
            self_pe  = R.get("screener",{}).get("pe") or safe_get(info.get("trailingPE"))
            self_roe = R.get("screener",{}).get("roe") or safe_get(info.get("returnOnEquity"))
            self_sg  = safe_get(info.get("revenueGrowth"))
            rows_html = f"""<tr style="background:rgba(201,168,76,0.06);border-left:3px solid #c9a84c;">
              <td style="padding:10px 16px;font-weight:600;color:#e8c96e;">{_esc(company_name[:22])} ★</td>
              <td style="padding:10px 16px;font-family:'DM Mono',monospace;color:#e8c96e;">{f"{self_pe:.1f}x" if self_pe else "—"}</td>
              <td style="padding:10px 16px;font-family:'DM Mono',monospace;color:#e8c96e;">{pct(self_roe) if self_roe else "—"}</td>
              <td style="padding:10px 16px;font-family:'DM Mono',monospace;color:#e8c96e;">{pct(self_sg) if self_sg is not None else "—"}</td>
            </tr>"""
            for p in peer_details:
                r1y_c = "#3ecf8e" if (p.get("r1y") or 0)>=0 else "#e05252"
                rows_html += f"""<tr>
                  <td style="padding:10px 16px;color:#a8b8cc;">{_esc(p.get("name",p["ticker"])[:22])}</td>
                  <td style="padding:10px 16px;font-family:'DM Mono',monospace;">{f"{p['pe']:.1f}x" if p.get("pe") else "—"}</td>
                  <td style="padding:10px 16px;font-family:'DM Mono',monospace;">{pct(p.get("roe")) if p.get("roe") else "—"}</td>
                  <td style="padding:10px 16px;font-family:'DM Mono',monospace;color:{r1y_c};">{f"{(p.get('r1y') or 0)*100:+.0f}%" }</td>
                </tr>"""
            st.markdown(f"""<div class="t-card">
              <table style="width:100%;border-collapse:collapse;font-size:12px;">
                <thead><tr style="background:#0d1220;border-bottom:1px solid #1e2d46;">
                  <th style="padding:9px 16px;font-family:'DM Mono',monospace;font-size:9px;letter-spacing:2px;color:#2e4060;text-align:left;">COMPANY</th>
                  <th style="padding:9px 16px;font-family:'DM Mono',monospace;font-size:9px;letter-spacing:2px;color:#2e4060;text-align:left;">P/E</th>
                  <th style="padding:9px 16px;font-family:'DM Mono',monospace;font-size:9px;letter-spacing:2px;color:#2e4060;text-align:left;">ROE</th>
                  <th style="padding:9px 16px;font-family:'DM Mono',monospace;font-size:9px;letter-spacing:2px;color:#2e4060;text-align:left;">1Y RETURN</th>
                </tr></thead><tbody>{rows_html}</tbody>
              </table>
            </div>""", unsafe_allow_html=True)
            for item in peer_r: st.markdown(f'<div class="ok-block">◆ {item}</div>', unsafe_allow_html=True)
            for item in peer_w: st.markdown(f'<div class="danger-block">◈ {item}</div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="warn-block">No peer data available for this ticker.</div>', unsafe_allow_html=True)

    with tab4:
        if div_data:
            st.markdown(render_dividend_section(div_data), unsafe_allow_html=True)

    with tab5:
        bp_c1,bp_c2 = st.columns(2)
        with bp_c1:
            st.markdown('<div class="sec-hdr">STAGGERED ENTRY PLAN</div>', unsafe_allow_html=True)
            for lbl,ep,note,clr in [
                ("TRANCHE 1 — 40%", f"₹{bp['current']:,.2f}", "Current price", "#0090ff"),
                ("TRANCHE 2 — 30%", f"₹{bp['support']:,.2f}", "Buy at support on dip", "#ffb000"),
                ("TRANCHE 3 — 30%", f"₹{bp['strong_support']:,.2f}", "Deep dip / strong support", "#ff3b5c"),
            ]:
                st.markdown(f"""<div class="metric-card" style="border-left-color:{clr};">
                    <div class="metric-label">{lbl}</div>
                    <div class="metric-val" style="color:{clr};">{ep}</div>
                    <div class="metric-note">{note}</div>
                </div>""", unsafe_allow_html=True)
            st.markdown(f'<div class="warn-block">⚠️ STOP LOSS: ₹{bp["stop_loss"]} (2× ATR of ₹{bp["atr"]})</div>', unsafe_allow_html=True)
        with bp_c2:
            st.markdown('<div class="sec-hdr">3-YEAR ILLUSTRATION</div>', unsafe_allow_html=True)
            st.markdown(f"""<div class="t-card">
                <div style="padding:20px;">
                    <div class="stat-label">ILLUSTRATIVE CAGR</div>
                    <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:44px;font-weight:700;color:#0090ff;margin:8px 0;">{cagr}%</div>
                    <div class="stat-sub">Rule-of-thumb rate from P/E, ROE, growth and trend — not a forecast</div>
                    <hr class="t-divider">
                    <div style="display:flex;justify-content:space-between;align-items:flex-end;">
                        <div>
                            <div class="stat-label">CURRENT PRICE</div>
                            <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:18px;color:var(--text-primary);">₹{price:,.2f}</div>
                        </div>
                        <div style="text-align:right;">
                            <div class="stat-label">3Y AT THAT RATE</div>
                            <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:26px;font-weight:700;color:#00c87a;">₹{proj_3y:,.0f}</div>
                            <div class="stat-sub">by {datetime.now().year+3}</div>
                        </div>
                    </div>
                </div>
            </div>""", unsafe_allow_html=True)

    with tab6:
        sent_col = "#3ecf8e" if "Positive" in sent_label else ("#e05252" if "Negative" in sent_label else "#c9a84c")
        st.markdown(f"""<div class="stat-tile" style="border-top-color:{sent_col};margin-bottom:16px;">
            <div class="stat-label">OVERALL SENTIMENT</div>
            <div style="font-size:20px;font-weight:700;color:{sent_col};margin-top:8px;">{sent_label.upper()}</div>
            <div class="stat-sub">Counts positive and negative words in recent headlines</div>
        </div>""", unsafe_allow_html=True)
        with st.container(border=True):
            if not headlines:
                st.info("No recent headlines were found for this stock.")
            for h in headlines:
                st_html = headline_tag(h)
                st.markdown(f"""<div class="news-item">
                    <div class="news-headline">{_esc(h)}</div>
                    <div class="news-meta">{st_html}</div>
                </div>""", unsafe_allow_html=True)

    with tab7:
        st.markdown('<div class="sec-hdr">AUTOMATED SUMMARY</div>', unsafe_allow_html=True)
        safe_commentary = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", _esc(commentary or "Analysis not available.")).replace(chr(10), "<br>")
        st.markdown(f'<div class="info-block" style="font-size:13px;line-height:1.8;">{safe_commentary}</div>', unsafe_allow_html=True)
        desc = safe_get(info.get("longBusinessSummary"))
        if desc:
            st.markdown('<div class="sec-hdr" style="margin-top:20px;">COMPANY OVERVIEW</div>', unsafe_allow_html=True)
            safe_desc = _esc(desc[:2000])
            st.markdown(f'<div class="info-block" style="font-size:12px;line-height:1.7;color:#a8b8cc;">{safe_desc}</div>', unsafe_allow_html=True)

# ─────────────────────────────────────────────
# COMPARE PAGE
# ─────────────────────────────────────────────
def page_compare():
    st.markdown("""
    <div style="padding:0 0 16px;">
        <div style="font-family:'Fraunces',serif;font-size:24px;font-weight:600;color:var(--text-primary);">PORTFOLIO COMPARISON</div>
        <div style="font-family:var(--font-mono,'Fira Code',monospace);font-size:10px;color:var(--text-muted);">SIDE-BY-SIDE PERFORMANCE & QUALITY METRICS</div>
    </div>""", unsafe_allow_html=True)

    portfolios = st.session_state.get("portfolios",[])
    if not portfolios:
        st.markdown('<div class="warn-block">No portfolios yet. Add a portfolio first.</div>', unsafe_allow_html=True)
        return

    cols = [c for _ in range(0, len(portfolios), 3) for c in st.columns(3)]
    best_pnl = max((portfolio_totals(pf.get("stocks",[]))[3] for pf in portfolios), default=0)

    for i,(pf,col) in enumerate(zip(portfolios,cols)):
        with col:
            results = pf.get("results",[])
            stocks  = pf.get("stocks",[])
            pf_inv, pf_mkt, pf_pnl, pf_pnl_pct, _ = portfolio_totals(stocks)
            buy_c   = sum(1 for r in results if r.get("decision")=="BUY")
            hold_c  = sum(1 for r in results if r.get("decision")=="HOLD")
            avoid_c = sum(1 for r in results if r.get("decision")=="AVOID")
            avg_score = avg_score_of(results) if avg_score_of(results) is not None else "—"
            avg_roe   = np.mean([r.get("roe") for r in results if r.get("roe")]) if any(r.get("roe") for r in results) else None
            total_div = sum(r.get("div_data",{}).get("total_received",0) for r in results if r.get("div_data"))
            color   = pf.get("color",portfolio_color(i))
            pnl_col = "#00c87a" if pf_pnl>=0 else "#ff3b5c"
            is_best = pf_pnl_pct >= best_pnl and pf_pnl_pct > 0
            border  = f"border:1px solid {color};" if is_best else ""

            st.markdown(f"""<div class="cmp-card" style="{border}">
                <div class="cmp-hdr" style="{'background:rgba(0,200,122,0.06);' if is_best else ''}">
                    <div style="width:9px;height:9px;border-radius:50%;background:{color};"></div>
                    <div>
                        <div class="cmp-name">{_esc(pf['name'])}</div>
                        {f'<div style="font-size:10px;color:var(--text-muted);">{_esc(pf.get("holder",""))}</div>' if pf.get('holder') else ''}
                    </div>
                    {'<div style="background:rgba(0,200,122,0.15);color:#00c87a;font-family:\'Fira Code\',monospace;font-size:9px;font-weight:700;padding:2px 7px;border-radius:2px;margin-left:auto;">🏆 BEST</div>' if is_best else f'<div style="margin-left:auto;font-family:\'Fira Code\',monospace;font-size:9px;color:var(--text-muted);">{len(stocks)} STKS</div>'}
                </div>
                <div style="padding:12px 16px;">
                    <div class="cstat"><span class="cstat-label">Invested</span><span class="cstat-val">{money(pf_inv)}</span></div>
                    <div class="cstat"><span class="cstat-label">Current Value</span><span class="cstat-val">{money(pf_mkt)}</span></div>
                    <div class="cstat"><span class="cstat-label">P&L</span><span class="cstat-val" style="color:{pnl_col};">{money(pf_pnl, signed=True)} ({pf_pnl_pct:+.1f}%)</span></div>
                    <div class="cstat"><span class="cstat-label">Avg Score</span><span class="cstat-val">{avg_score}/100</span></div>
                    <div class="cstat"><span class="cstat-label">Avg ROE</span><span class="cstat-val">{pct(avg_roe) if avg_roe else '—'}</span></div>
                    <div class="cstat"><span class="cstat-label">Div Income 3Y</span><span class="cstat-val" style="color:#ffb000;">{fmt_inr(total_div) if total_div>0 else '—'}</span></div>
                </div>
                <div style="display:flex;gap:4px;padding:8px 12px;border-top:1px solid #1e2d3d;">
                    <div style="flex:1;text-align:center;background:rgba(0,200,122,0.08);border:1px solid rgba(0,200,122,0.2);border-radius:2px;padding:4px;font-family:var(--font-mono,'Fira Code',monospace);font-size:10px;color:#00c87a;">B {buy_c}</div>
                    <div style="flex:1;text-align:center;background:rgba(255,176,0,0.08);border:1px solid rgba(255,176,0,0.2);border-radius:2px;padding:4px;font-family:var(--font-mono,'Fira Code',monospace);font-size:10px;color:#ffb000;">H {hold_c}</div>
                    <div style="flex:1;text-align:center;background:rgba(255,59,92,0.08);border:1px solid rgba(255,59,92,0.2);border-radius:2px;padding:4px;font-family:var(--font-mono,'Fira Code',monospace);font-size:10px;color:#ff3b5c;">A {avoid_c}</div>
                </div>
            </div>""", unsafe_allow_html=True)

    # Unified table
    all_res = [(pf,r) for pf in portfolios for r in pf.get("results",[])]
    if all_res:
        st.markdown("<br>", unsafe_allow_html=True)
        rows_html = ""
        for pf,r in sorted(all_res, key=lambda x:-x[1].get("score_100",0)):
            color   = pf.get("color","#0090ff")
            pnl_pct = r.get("pnl_pct",0)
            pnl_s   = f"+{pnl_pct:.1f}%" if pnl_pct>=0 else f"{pnl_pct:.1f}%"
            pnl_col = "#00c87a" if pnl_pct>=0 else "#ff3b5c"
            sc      = r.get("score_100",50)
            div     = r.get("div_data") or {}
            dy      = f"{div.get('yield_pct'):.1f}%" if div.get("yield_pct") else "—"
            rows_html += f"""<tr>
                <td><div style="display:flex;align-items:center;gap:6px;">
                    <div style="width:6px;height:6px;border-radius:50%;background:{color};"></div>
                    <span style="font-family:var(--font-mono,'Fira Code',monospace);font-size:9px;color:var(--text-muted);">{_esc(pf['name'][:12])}</span>
                </div></td>
                <td><div style="font-weight:600;">{_esc(r['name'][:20])}</div></td>
                <td class="mono">₹{r.get('cmp',0):,.0f}</td>
                <td class="mono" style="color:{pnl_col};">{pnl_s}</td>
                <td>{score_bar_html(sc)}</td>
                <td class="mono">{pct(r.get('roe')) if r.get('roe') else '—'}</td>
                <td class="mono">{f"{r.get('pe'):.1f}x" if r.get('pe') else '—'}</td>
                <td class="mono">{dy}</td>
                <td>{decision_badge(r.get('decision','HOLD'))}</td>
            </tr>"""

        st.markdown(f"""<div class="t-card">
            <div class="t-card-header"><div class="t-card-title">ALL STOCKS — UNIFIED VIEW ({len(all_res)} stocks)</div></div>
            <table class="t-table"><thead><tr>
                <th>Portfolio</th><th>Company</th><th>CMP</th><th>P&L</th>
                <th>Score</th><th>ROE</th><th>P/E</th><th>Div Yield</th><th>Signal</th>
            </tr></thead><tbody>{rows_html}</tbody></table>
        </div>""", unsafe_allow_html=True)
    else:
        st.markdown('<div class="info-block">💡 Analyze your portfolios first to see the unified comparison view.</div>', unsafe_allow_html=True)


# ═══════════════════════════════════════════════════════════════════
# PAGE: DASHBOARD — unified overview of everything
# ═══════════════════════════════════════════════════════════════════
def page_dashboard():
    """Single-page overview: stocks + MF + wealth + budget snapshot."""
    from datetime import datetime as _dt

    page_header("Dashboard", f"{_dt.now().strftime('%d %B %Y')} \u00b7 Complete financial snapshot")

    portfolios = st.session_state.get("portfolios", [])

    # ── Key numbers: all from the one shared calculation ──────
    from finance_advisor import current_funds, get_profile, net_worth_summary
    profile = get_profile()
    nw = net_worth_summary(profile)
    all_stocks = [s for pf in portfolios for s in pf.get("stocks", [])]
    total_mkt, mf_value, wealth_total, loan_total, family_nw = nw["stocks"], nw["mf"], nw["wealth"], nw["loans"], nw["net"]
    total_pnl = portfolio_totals(all_stocks)[2]
    funds = current_funds(profile)
    mf_invested = sum(num(f.get("invested")) for f in funds)
    mf_sip = sum(num(f.get("sip")) for f in funds)

    # Budget snapshot
    budget_income = budget_exp = budget_sav = 0
    try:
        from finance_advisor import get_month_budget, current_month_key, _budget_summary
        bgt = get_month_budget(current_month_key())
        budget_income, budget_exp, budget_sav, _, _, _ = _budget_summary(bgt)
    except Exception:
        _log.warning("Budget snapshot unavailable", exc_info=True)

    pnl_color = "var(--accent-green)" if total_pnl >= 0 else "var(--accent-red)"

    # ── Net worth banner ──────────────────────────────────────
    if "values_hidden" not in st.session_state:
        st.session_state.values_hidden = True  # hidden by default

    def _mask(text):
        return "••••••" if st.session_state.values_hidden else text

    nw_hcol1, nw_hcol2 = st.columns([10,1])
    with nw_hcol2:
        eye = "🙈" if st.session_state.values_hidden else "👁️"
        if st.button(eye, key="toggle_nw_visibility", help="Show/hide ALL financial values across the app"):
            st.session_state.values_hidden = not st.session_state.values_hidden
            st.rerun()

    st.markdown(f"""<div style="background:var(--bg-card);border:1px solid var(--border);
        border-left:4px solid var(--accent-gold);border-radius:10px;
        padding:20px 24px;margin-bottom:20px;
        display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;">
        <div>
            <div style="font-size:13px;color:var(--text-muted);font-weight:500;
                letter-spacing:0.5px;margin-bottom:4px;">TOTAL FAMILY NET WORTH</div>
            <div style="font-family:var(--font-serif,'Fraunces',serif);font-size:36px;font-weight:700;color:var(--text-primary);">
                {_mask(fmt_inr(family_nw))}</div>
            <div style="font-size:12px;color:var(--text-muted);margin-top:4px;">
                Stocks + MF + Wealth − Loans</div>
        </div>
        <div style="display:flex;gap:24px;flex-wrap:wrap;">
            <div style="text-align:center;">
                <div style="font-size:10px;color:var(--text-muted);margin-bottom:3px;">STOCKS</div>
                <div style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:18px;font-weight:600;color:var(--text-primary);">{_mask(fmt_inr(total_mkt))}</div>
                <div style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:11px;color:{pnl_color};">{_mask(f"{total_pnl:+,.0f}")}</div>
            </div>
            <div style="text-align:center;">
                <div style="font-size:10px;color:var(--text-muted);margin-bottom:3px;">MF</div>
                <div style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:18px;font-weight:600;color:var(--text-primary);">{_mask(fmt_inr(mf_value))}</div>
                <div style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:11px;color:var(--accent-blue);">SIP {_mask(fmt_inr(mf_sip))}/mo</div>
            </div>
            <div style="text-align:center;">
                <div style="font-size:10px;color:var(--text-muted);margin-bottom:3px;">WEALTH</div>
                <div style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:18px;font-weight:600;color:var(--text-primary);">{_mask(fmt_inr(wealth_total))}</div>
                <div style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:11px;color:var(--accent-red);">Loans {_mask(fmt_inr(loan_total))}</div>
            </div>
        </div>
    </div>""", unsafe_allow_html=True)

    # ── 3 non-stock summary cards (stocks get full detail below) ──
    c1,c2,c3 = st.columns(3)
    cards = [
        ("MF Value",  fmt_inr(mf_value),   f"Invested {fmt_inr(mf_invested)}", "var(--accent-blue)"),
        ("This Month Income",  fmt_inr(budget_income), f"Exp {fmt_inr(budget_exp)} · Sav {fmt_inr(budget_sav)}", "var(--accent-green)"),
        ("Loans Outstanding",  fmt_inr(loan_total),  f"Wealth {fmt_inr(wealth_total)}", "var(--accent-red)"),
    ]
    for col,(lbl,val,sub,ac) in zip([c1,c2,c3], cards):
        with col:
            st.markdown(f"""<div style="background:var(--bg-card);border:1px solid var(--border);
                border-top:3px solid {ac};border-radius:8px;padding:14px 16px;margin-bottom:16px;">
                <div style="font-size:10px;font-weight:600;letter-spacing:1px;
                    color:var(--text-muted);margin-bottom:6px;">{lbl}</div>
                <div style="font-family:var(--font-mono,'IBM Plex Mono',monospace);font-size:20px;font-weight:700;color:{ac};margin-bottom:3px;">{val}</div>
                <div style="font-size:11px;color:var(--text-muted);">{sub}</div>
            </div>""", unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    # ── Stocks — the one place these numbers live ─────────────
    st.markdown('<div style="font-size:13px;font-weight:600;color:var(--text-primary);margin-bottom:10px;">Stock Portfolios</div>', unsafe_allow_html=True)
    if portfolios:
        render_stock_summary_block(portfolios)
    else:
        st.markdown("""<div style="background:var(--bg-card);border:1px solid var(--border);
            border-radius:8px;padding:24px;text-align:center;margin-bottom:16px;">
            <div style="font-size:14px;color:var(--text-muted);margin-bottom:8px;">No portfolios yet</div>
            <div style="font-size:12px;color:var(--text-muted);">Go to Portfolio tab → Add Portfolio to get started</div>
        </div>""", unsafe_allow_html=True)

    # ── Budget progress bar ───────────────────────────────────
    if budget_income > 0:
        st.markdown('<br>', unsafe_allow_html=True)
        st.markdown(f'<div style="font-size:13px;font-weight:600;color:var(--text-primary);margin-bottom:10px;">This Month\'s Budget</div>', unsafe_allow_html=True)
        exp_pct = min(100, round(budget_exp/budget_income*100))
        sav_pct = min(100, round(budget_sav/budget_income*100))
        for label, pct_val, color in [
            ("Expenses", exp_pct, "var(--accent-red)"),
            ("Savings",  sav_pct, "var(--accent-green)"),
        ]:
            st.markdown(f"""<div style="margin-bottom:10px;">
                <div style="display:flex;justify-content:space-between;font-size:12px;
                    color:var(--text-secondary);margin-bottom:4px;">
                    <span>{label}</span><span style="font-weight:600;">{pct_val}%</span>
                </div>
                <div style="height:6px;background:var(--border);border-radius:3px;overflow:hidden;">
                    <div style="width:{pct_val}%;height:100%;background:{color};border-radius:3px;"></div>
                </div>
            </div>""", unsafe_allow_html=True)

    # ── Backup & Restore — good practice, not a survival necessity now ──
    st.markdown('<br>', unsafe_allow_html=True)
    st.markdown(
        '<div style="font-size:11px;color:var(--text-muted);padding:6px 2px;">'
        '💾 Your data is saved in a real database now, so app reboots/redeploys won\'t wipe it — '
        'but a backup is still good practice in case you ever want to move accounts.</div>',
        unsafe_allow_html=True
    )
    with st.expander("💾 Backup & Restore"):
        st.markdown("""<div style="font-size:12px;color:var(--text-muted);margin-bottom:12px;">
            Your portfolios, wealth profile, and mutual fund data are saved to your account,
            protected by your login — no one else can see or restore it without your password.
        </div>""", unsafe_allow_html=True)

        from equitex_store import check_backup, export_full_backup, restore_full_backup
        bcol1, bcol2 = st.columns(2)
        with bcol1:
            backup = export_full_backup()
            if backup is None:
                st.error("A backup can't be made right now because your data couldn't be read.")
            else:
                st.download_button("⬇ Download Backup", data=backup,
                    file_name=f"equitex_backup_{_dt.now().strftime('%Y%m%d')}.json",
                    mime="application/json", width='stretch', key="dl_full_backup")
        with bcol2:
            restore_file = st.file_uploader("Restore from backup", type=["json"],
                                             label_visibility="collapsed", key="restore_upload")
            if restore_file is not None:
                text = restore_file.getvalue().decode("utf-8", errors="replace")
                payload, summary = check_backup(text)
                if payload is None:
                    st.error(summary)
                else:
                    st.info(f"This backup contains: {summary}")
                    st.warning("Restoring replaces your current data with this backup.")
                    if st.button("Restore this backup", key="restore_apply", type="primary"):
                        ok, msg = restore_full_backup(text)
                        notify(msg, "success" if ok else "error")
                        st.rerun()

    # ── Danger zone: delete everything ─────────────────────────
    with st.expander("🗑️ Delete Profile — Full Reset"):
        st.markdown("""<div style="font-size:12px;color:var(--accent-red);margin-bottom:10px;">
            ⚠️ This permanently deletes <b>everything</b> — all portfolios, your wealth profile,
            and all mutual fund data. There is no undo except restoring from a backup file, if you
            have one. Please download a backup first if you're not sure.
        </div>""", unsafe_allow_html=True)
        confirm_del = st.checkbox("I understand this deletes everything and cannot be undone", key="confirm_delete_all")
        if st.button("🗑️ Delete Everything", key="delete_all_btn", type="secondary", disabled=not confirm_del):
            from equitex_store import delete_all_data
            failed = delete_all_data()
            if failed:
                notify("Some data could not be deleted. Please try again.", "error")
            else:
                notify("Everything was deleted.", "success")
            st.rerun()


# ═══════════════════════════════════════════════════════════════════
# PAGE: PORTFOLIO — Stocks + MF in one place
# ═══════════════════════════════════════════════════════════════════
def page_portfolio():
    """Stocks & Mutual Funds — both in sub-tabs."""
    page_header("Portfolio", "Stocks \u00b7 Mutual funds \u00b7 Analysis")

    sub = st.tabs(["Stocks", "Mutual funds", "Analyzer", "Compare"])

    with sub[0]:
        # Stocks — existing page_overview logic
        page_overview()

    with sub[1]:
        # MF — existing mf_module
        if _MF_AVAILABLE:
            try:
                page_mf_portfolio()
            except Exception:
                _report_error("Mutual Funds")
        else:
            st.warning("The Mutual Fund module is currently unavailable.")
            st.info("Make sure `mf_module.py` is in the same folder as this file.")

    with sub[2]:
        # Deep stock analyzer
        try:
            page_analyzer()
        except Exception:
            _report_error("Analyzer")

    with sub[3]:
        # Compare portfolios
        try:
            page_compare()
        except Exception:
            _report_error("Compare")


# ═══════════════════════════════════════════════════════════════════
# PAGE: WEALTH — Assets, EPF, NPS, Gold, Property, FDs, Loans, Goals, Projections
# ═══════════════════════════════════════════════════════════════════
def page_wealth():
    """Wealth: Overview, Profile, Assets, Liabilities, Goals, Projections."""
    from finance_advisor import (
        get_profile, render_overview_section, render_profile_section,
        render_assets_section, render_liabilities_section,
        render_goals_section, render_projections_section,
        render_template_import_inner, render_wealth_holdings_section
    )

    p = get_profile()

    eyebrow = "Family"
    if p.get("self_name"):
        eyebrow = f"Family \u00b7 {p.get('self_name')}"
        if p.get("include_spouse") and p.get("spouse_name"):
            eyebrow += f" + {p.get('spouse_name')}"
    page_header("Wealth", eyebrow)

    wtabs = st.tabs(["Overview", "Profile", "Assets", "Liabilities", "Goals", "Projections"])
    with wtabs[0]:
        render_overview_section()
    with wtabs[1]:
        render_profile_section()
        st.markdown('<div style="height:18px"></div>', unsafe_allow_html=True)
        render_template_import_inner()
        st.caption("For a full backup of portfolios, wealth profile and mutual funds together, use Backup & Restore on the Dashboard.")
    with wtabs[2]:
        render_assets_section()
        st.markdown('<div style="height:10px"></div>', unsafe_allow_html=True)
        render_wealth_holdings_section()
    with wtabs[3]:
        render_liabilities_section()
    with wtabs[4]:
        render_goals_section()
    with wtabs[5]:
        render_projections_section()


# ═══════════════════════════════════════════════════════════════════
# PAGE: BUDGET — Monthly budget + Family dashboard
# ═══════════════════════════════════════════════════════════════════
def page_budget_tab():
    """Monthly budget & family financial dashboard."""
    page_header("Budget", "Monthly budgets \u00b7 Family dashboard")

    from finance_advisor import (
        render_budget_section, render_family_dashboard
    )

    btabs = st.tabs(["Monthly budget", "Family dashboard"])
    with btabs[0]: render_budget_section()
    with btabs[1]: render_family_dashboard()


# ═══════════════════════════════════════════════════════════════════
# PAGE: AI ADVISOR — analyse stocks, MF, wealth, or all
# ═══════════════════════════════════════════════════════════════════
def page_ai_advisor():
    """AI advisor with context selector — stocks, MF, wealth, or full picture."""
    page_header("AI Advisor", "Llama 3.3 via Groq \u00b7 Stocks, funds, wealth or the full picture")

    # ── Context selector ──────────────────────────────────────
    st.markdown("""<div style="font-size:12px;font-weight:600;color:var(--text-secondary);
        margin-bottom:8px;">What should the AI analyse?</div>""", unsafe_allow_html=True)

    context_opts = {
        "📈 Stock portfolios only":   "stocks",
        "💼 Mutual funds only":       "mf",
        "🏦 Wealth & assets only":    "wealth",
        "📊 Budget & cashflow only":  "budget",
        "🔍 Everything (full picture)": "all",
    }
    chosen_ctx = st.radio(
        "context", list(context_opts.keys()),
        horizontal=True, label_visibility="collapsed", key="ai_context_sel"
    )

    st.markdown('<div style="border-bottom:1px solid var(--border);margin:12px 0 16px;"></div>',
                unsafe_allow_html=True)

    from finance_advisor import render_ai_advisor_section
    render_ai_advisor_section(context_opts[chosen_ctx])


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────
# PORTFOLIO PERSISTENCE — per-user, via equitex_store (Supabase)
# ─────────────────────────────────────────────
MAX_PORTFOLIOS = 5

def _strip_for_storage(portfolios):
    """Return a JSON-safe copy — no DataFrames, no yfinance info dicts."""
    safe = []
    for pf in portfolios:
        safe.append({
            "name":     pf.get("name", "Portfolio"),
            "holder":   pf.get("holder", ""),
            "color":    pf.get("color", "#4a9eff"),
            "stocks":   pf.get("stocks", []),
            "analyzed": False,
            "results":  [],
            "pnl_pct":  pf.get("pnl_pct", 0),
        })
    return safe

def save_portfolios():
    """Write current portfolios to the logged-in user's own row. True if stored."""
    from equitex_store import save_portfolios as _store_save
    data = _strip_for_storage(st.session_state.get("portfolios", []))
    return _store_save(data)

def render_storage_restore():
    """Load the logged-in user's portfolios on first run of the session."""
    if st.session_state.get("_restored"):
        return
    from equitex_store import get_portfolios
    st.session_state.portfolios, problems = clean_portfolios(get_portfolios())
    if problems:
        _log.warning("Stored portfolios needed repair: %s", problems)
    st.session_state._restored = True


def render_load_error():
    """Shown instead of the app when saved data can't be read, so that nothing can be
    edited (and saved) on top of missing data."""
    st.error("Your saved data couldn't be loaded, so the app is paused to protect it. Nothing has been lost.")
    a, b, _ = st.columns([1,1,3])
    with a:
        st.button("Try again", key="retry_load", type="primary", width='stretch')
    with b:
        if st.button("Log out", key="logout_btn_err", width='stretch'):
            from equitex_store import sign_out
            sign_out(); st.rerun()


def main():
    from equitex_store import begin_run, ensure_loaded, render_flash, render_login_gate
    begin_run()
    defaults = {
        "portfolios": [], "active_portfolio_idx": 0,
        "show_add_portfolio": False, "main_nav": NAV_LABELS[0],
        "theme": "ledger",
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

    inject_theme()
    _polish_css()

    if not render_login_gate():
        return
    if not ensure_loaded():
        render_load_error()
        return

    render_storage_restore()
    if _FA_AVAILABLE:
        from finance_advisor import fa_load
        fa_load()

    try:
        page = render_navbar()
        render_flash()

        if st.session_state.get("show_add_portfolio"):
            render_add_portfolio_modal()
            return

        def _safe_run(fn, label):
            try:
                fn()
            except Exception:
                _report_error(label)

        if "Dashboard" in page:
            _safe_run(page_dashboard, "Dashboard")

        elif "Portfolio" in page:
            _safe_run(page_portfolio, "Portfolio")

        elif "Wealth" in page:
            if _FA_AVAILABLE:
                _safe_run(page_wealth, "Wealth")
            else:
                st.error("The Finance module could not be loaded. Please contact the app owner.")

        elif "Budget" in page:
            if _FA_AVAILABLE:
                _safe_run(page_budget_tab, "Budget")
            else:
                st.error("The Finance module could not be loaded. Please contact the app owner.")

        elif "AI Advisor" in page:
            _safe_run(page_ai_advisor, "AI Advisor")

    except Exception:
        _report_error("the app")


if __name__ == "__main__":
    main()
