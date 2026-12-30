"""EQUITEX design system — theme, components, tables and charts.

All visual decisions live here. Pages say WHAT to show; this file decides how it looks.
Green and red mean gain and loss, and nothing else. Blue is the only accent.
"""
import html as _html

import pandas as pd
import streamlit as st

from equitex.core import inr, inr_short, num

BG, PANEL, RAISED, LINE = "#F5F7FA", "#FFFFFF", "#EDF1F6", "#DDE3EA"
TEXT, SOFT, MUTED = "#14213A", "#3F4C5F", "#5F6B7A"
ACCENT, UP, DOWN, WARN = "#1F5EDC", "#0B7A4B", "#C4323B", "#8F5B00"
ACCENT_DARK, TINT = "#174BB3", "#E8F0FE"          # pressed button, selected menu item
# Categorical series, fixed order (validated for colour-blind separation on PANEL).
SERIES = ("#1f6fd6", "#e0602a", "#0f9d78", "#c08000", "#d1508a", "#5b46b8", "#3f8f1f")
MASK = "••••••"

# Same values as .streamlit/config.toml. Enforced from code as well: that folder is hidden,
# so it is easily missed when uploading, and an older dark theme there would clash.
_THEME = {
    "base": "light", "primaryColor": ACCENT, "backgroundColor": PANEL, "secondaryBackgroundColor": RAISED,
    "textColor": TEXT, "borderColor": LINE, "baseRadius": "6px", "baseFontSize": 14, "showWidgetBorder": True,
    "font": "IBM Plex Sans:https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&display=swap",
    "headingFont": "IBM Plex Sans", "dataframeHeaderBackgroundColor": BG, "dataframeBorderColor": LINE,
    "greenColor": UP, "redColor": DOWN, "linkColor": ACCENT,
}


_SIDEBAR = {"backgroundColor": PANEL, "secondaryBackgroundColor": RAISED, "textColor": TEXT, "primaryColor": ACCENT, "borderColor": LINE}


def ensure_theme():
    """Runs once per server start in practice: afterwards nothing differs."""
    from streamlit import config
    changed = False
    for section, values in (("theme", _THEME), ("theme.sidebar", _SIDEBAR)):
        for k, v in values.items():
            try:
                if config.get_option(f"{section}.{k}") != v:
                    config.set_option(f"{section}.{k}", v)
                    changed = True
            except Exception:
                pass                               # option unknown to this Streamlit version
    if changed and not st.session_state.get("_theme_sent"):
        st.session_state._theme_sent = True
        st.rerun()                                 # the browser receives the theme at the start of a run


_CSS = f"""<style>
:root {{
  --bg-primary:{BG}; --bg-card:{PANEL}; --bg-secondary:{RAISED}; --bg-input:{RAISED}; --bg-card-hover:{RAISED};
  --border:{LINE}; --border-bright:#B8C3D0;
  --text-primary:{TEXT}; --text-secondary:{SOFT}; --text-muted:{MUTED};
  --accent-blue:{ACCENT}; --accent-green:{UP}; --accent-red:{DOWN}; --accent-amber:{WARN};
  --accent-gold:{TEXT}; --accent-cyan:{TEXT}; --accent-purple:{TEXT};
}}
/* layout */
.block-container {{ padding:2.2rem 2.2rem 4rem !important; max-width:1480px; }}
[data-testid="stHeader"] {{ background:transparent; height:2.2rem; }}
#MainMenu, footer, [data-testid="stMainMenu"], [data-testid="stAppDeployButton"], [data-testid="stToolbarActions"] {{ display:none !important; }}
[data-testid="stMain"] [data-testid="stVerticalBlock"] {{ gap:.85rem; }}
.stApp {{ font-variant-numeric:tabular-nums; background:{BG}; }}
[data-testid="stMarkdownContainer"]:has(> div, > * > div) {{ margin-bottom:0 !important; }}
/* tabs built by ui.tabs() draw their content below, so their own empty panel takes no room */
[role="tabpanel"]:not(:has([data-testid="stElementContainer"])) {{ display:none; }}
/* no grey-out while a click is processed; the thin bar at the top shows activity */
[data-stale="true"] {{ opacity:1 !important; transition:none !important; }}
/* sidebar */
[data-testid="stSidebar"] {{ background:{PANEL}; border-right:1px solid {LINE}; }}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {{ gap:.35rem; }}
.eq-brand {{ display:flex; align-items:center; gap:10px; padding:0 6px 18px; font-size:15px; font-weight:600; letter-spacing:.02em; color:{TEXT}; }}
.st-key-main_nav, .st-key-main_nav [data-testid="stRadio"], .st-key-main_nav [role="radiogroup"], .st-key-main_nav [role="radiogroup"] > div {{ width:100%; }}
.st-key-main_nav [role="radiogroup"] {{ gap:2px; }}
.st-key-main_nav [role="radiogroup"] label {{ width:100%; padding:7px 10px; border-radius:6px; margin:0; cursor:pointer; }}
.st-key-main_nav [data-testid="stRadioOption"] > div > div:not([data-testid]) {{ display:none; }}
.st-key-main_nav [role="radiogroup"] label:hover {{ background:{BG}; }}
.st-key-main_nav [data-selected="true"] label {{ background:{TINT} !important; }}
.st-key-main_nav [role="radiogroup"] p {{ color:{SOFT}; font-size:14px; }}
.st-key-main_nav [data-selected="true"] p {{ color:{ACCENT}; font-weight:600; }}
.st-key-main_nav [role="radiogroup"] label:has(input:focus-visible) {{ outline:2px solid {ACCENT}; }}
.eq-sb-label {{ font-size:12px; color:{MUTED}; padding:18px 10px 4px; }}
[class*="st-key-pfnav_"] button {{ justify-content:flex-start; padding:5px 10px; min-height:32px; width:100%; }}
[class*="st-key-pfnav_"] button:hover {{ background:{BG}; }}
.eq-user {{ font-size:13px; color:{SOFT}; padding:16px 10px 4px; border-top:1px solid {LINE}; margin-top:14px; }}
/* headings */
.eq-ph {{ display:flex; align-items:baseline; gap:14px; flex-wrap:wrap; }}
.eq-ph .t {{ font-size:22px; font-weight:600; line-height:1.3; color:{TEXT}; letter-spacing:-.01em; }}
.eq-ph span {{ font-size:13px; color:{MUTED}; }}
.eq-sec {{ display:flex; align-items:baseline; justify-content:space-between; gap:12px; margin-top:10px; }}
.eq-sec b {{ font-size:15px; font-weight:600; color:{TEXT}; }} .eq-sec span {{ font-size:12px; color:{MUTED}; }}
/* panels */
.eq-panel, .t-card, .mf-card {{ background:{PANEL}; border:1px solid {LINE}; border-radius:8px; padding:16px 18px; box-shadow:0 1px 2px rgba(20,33,58,.05); }}
[data-testid="stVerticalBlockBorderWrapper"], [data-testid="stForm"], [data-testid="stExpander"] details {{ background:{PANEL}; border-color:{LINE} !important; border-radius:8px; }}
/* figure strip */
.eq-kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); background:{PANEL}; gap:1px; border:1px solid {LINE}; border-radius:8px; overflow:hidden; box-shadow:0 1px 2px rgba(20,33,58,.05); }}
.eq-kpi {{ background:{PANEL}; box-shadow:0 0 0 1px {LINE}; padding:13px 16px 14px; min-width:0; }}
.eq-kpi .l {{ font-size:12px; color:{MUTED}; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.eq-kpi .v {{ font-size:20px; font-weight:600; color:{TEXT}; margin-top:4px; line-height:1.25; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.eq-kpi .s {{ font-size:12px; color:{SOFT}; margin-top:3px; }}
.up, .eq-kpi .up {{ color:{UP} !important; }} .down, .eq-kpi .down {{ color:{DOWN} !important; }} .warn, .eq-kpi .warn {{ color:{WARN} !important; }}
/* hero */
.eq-hero {{ display:grid; grid-template-columns:minmax(240px,1fr) 2fr; gap:36px; align-items:center; padding:22px 24px; }}
.eq-hero .l {{ font-size:13px; color:{MUTED}; }} .eq-hero .v {{ font-size:38px; font-weight:600; letter-spacing:-.02em; line-height:1.15; margin:4px 0 6px; color:{TEXT}; }}
.eq-hero .s {{ font-size:13px; color:{SOFT}; }}
.eq-stack {{ display:flex; gap:2px; height:12px; }} .eq-stack i {{ display:block; border-radius:2px; min-width:3px; }}
.eq-legend {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px 22px; margin-top:16px; }}
.eq-legend div {{ font-size:13px; color:{SOFT}; }} .eq-legend i {{ display:inline-block; width:8px; height:8px; border-radius:2px; margin-right:7px; }}
.eq-legend b {{ display:block; color:{TEXT}; font-weight:500; margin:2px 0 0 15px; }}
/* bar list */
.eq-bars {{ display:grid; grid-template-columns:minmax(80px,max-content) 1fr auto; gap:13px 14px; align-items:center; font-size:13px; }}
.eq-bar {{ display:contents; color:{SOFT}; }}
.eq-bar .t {{ height:6px; background:{RAISED}; border-radius:3px; }} .eq-bar .t i {{ display:block; height:100%; border-radius:3px; }}
.eq-bar b {{ color:{TEXT}; font-weight:500; text-align:right; }} .eq-bar span {{ max-width:190px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
/* rows and notes */
.eq-row {{ display:flex; gap:12px; align-items:baseline; padding:9px 0; border-bottom:1px solid {LINE}; font-size:13px; color:{SOFT}; }}
.eq-row:last-child {{ border-bottom:0; }} .eq-row b {{ color:{TEXT}; font-weight:500; }}
.eq-tag {{ display:inline-block; font-size:12px; font-weight:600; padding:2px 9px; border-radius:4px; background:{RAISED}; color:{SOFT}; }}
.eq-tag.up {{ background:rgba(11,122,75,.10); }} .eq-tag.down {{ background:rgba(196,50,59,.09); }} .eq-tag.warn {{ background:rgba(192,128,0,.13); }}
.info-block, .warn-block, .ok-block, .danger-block {{ background:{PANEL}; border:1px solid {LINE}; border-radius:6px; padding:10px 14px; font-size:13px; color:{SOFT}; line-height:1.55; }}
.warn-block b, .info-block b {{ color:{TEXT}; }} .danger-block {{ border-color:rgba(196,50,59,.4); }} .warn-block {{ border-color:rgba(192,128,0,.45); }}
.eq-empty {{ text-align:center; padding:56px 20px; color:{SOFT}; font-size:14px; }} .eq-empty b {{ display:block; color:{TEXT}; font-size:16px; font-weight:600; margin-bottom:6px; }}
/* widgets: config.toml does the colours, this only tightens */
.stButton button, .stDownloadButton button, [data-testid="stPopover"] button, [data-testid="stFormSubmitButton"] button {{ min-height:36px; padding:.3rem .8rem; }}
.stButton button p, .stDownloadButton button p, [data-testid="stPopover"] button p {{ font-size:13px; font-weight:500; white-space:nowrap; }}
.stApp button[kind^="primary"]:not(:disabled) {{ color:#FFFFFF !important; font-weight:600; }} .stApp button[kind^="primary"]:not(:disabled) * {{ color:#FFFFFF !important; }}
.stApp button:disabled, .stApp button:disabled * {{ color:{MUTED} !important; }} .stApp button:disabled {{ background:{RAISED} !important; border-color:{LINE} !important; }}
[data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"], [data-testid="stNumberInputContainer"] button:not(:hover), [data-testid="stSelectbox"] [role="group"],
[data-testid="stTextArea"] [data-baseweb="textarea"], [data-testid="stTextArea"] textarea {{ background:{PANEL} !important; }}
[data-testid="stFileUploaderDropzone"] {{ background:{PANEL} !important; border:1.5px dashed #B8C3D0 !important; }}
[data-testid="stWidgetLabel"] p {{ font-size:13px; color:{SOFT}; }}
[data-testid="stTabs"] [role="tab"] p {{ font-size:14px; }}
[data-testid="stCaptionContainer"] {{ opacity:1 !important; }} [data-testid="stCaptionContainer"] p {{ color:{MUTED}; font-size:13px; }}
[data-testid="stTooltipContent"], [data-testid="stTooltipContent"] * {{ color:{TEXT} !important; }}
.stApp button[kind^="primary"]:hover:not(:disabled) {{ background:{ACCENT_DARK} !important; border-color:{ACCENT_DARK} !important; }}
@media (max-width:760px) {{
  .block-container {{ padding:2.6rem 1rem 3rem !important; }} .eq-hero {{ grid-template-columns:1fr; gap:20px; padding:18px; }}
  .eq-hero .v {{ font-size:31px; }} .eq-kpi .v {{ font-size:17px; }} .eq-kpis {{ grid-template-columns:repeat(2,1fr); }}
}}
@media (prefers-reduced-motion:reduce) {{ * {{ transition:none !important; animation-duration:.01s !important; }} }}
</style>"""

LOGO = (f'<svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true"><rect width="26" height="26" rx="6" fill="{ACCENT}"/>'
        '<path d="M6.5 18.5v-5M11 18.5V10M15.5 18.5v-6M20 18.5V7" stroke="#FFFFFF" stroke-width="2.4" stroke-linecap="round"/></svg>')


def inject():
    ensure_theme()
    st.html(_CSS)


# ── Values ────────────────────────────────────────────────────────
def esc(v):
    return _html.escape("" if v is None else str(v), quote=True)


def hidden():
    return st.session_state.get("values_hidden", True)


def money(v, signed=False):
    return MASK if hidden() else inr(v, signed)


def short(v, signed=False):
    return MASK if hidden() else inr_short(v, signed).replace(" ", "\u00a0")     # keep the unit with its number


def pct(v, signed=True, d=1):
    if v is None or pd.isna(v):
        return "—"
    return f"{'−' if v < 0 else '+' if signed and v > 0 else ''}{abs(v):.{d}f}%"


def tone(v):
    return "" if not v or pd.isna(v) else ("up" if v > 0 else "down")


SIGNAL_TONE = {"BUY": "up", "HOLD": "warn", "AVOID": "down"}


# ── Components ────────────────────────────────────────────────────
def _md(s):
    st.markdown(s, unsafe_allow_html=True)


def page_header(title, note=""):
    _md(f'<div class="eq-ph"><div class="t" role="heading" aria-level="1">{esc(title)}</div><span>{esc(note)}</span></div>')


def section(title, note=""):
    _md(f'<div class="eq-sec"><b>{esc(title)}</b><span>{esc(note)}</span></div>')


def kpis(items):
    """items: (label, value, sub, tone). Tone colours the value ('sub-up' colours only the line below it); '' leaves it neutral."""
    cells = "".join(
        f'<div class="eq-kpi"><div class="l">{esc(l)}</div><div class="v {"" if t.startswith("sub-") else t}">{esc(v)}</div>'
        + (f'<div class="s {t[4:] if t.startswith("sub-") else ""}">{esc(s)}</div>' if s else "") + "</div>" for l, v, s, t in items)
    _md(f'<div class="eq-kpis">{cells}</div>')


def tag(text, t=""):
    return f'<span class="eq-tag {t}">{esc(text)}</span>'


def bars(rows, color=ACCENT, scale=None):
    """rows: (label, number, text[, colour])"""
    top = scale or max((num(r[1]) for r in rows), default=0) or 1
    _md('<div class="eq-panel eq-bars">' + "".join(
        f'<div class="eq-bar"><span title="{esc(r[0])}">{esc(r[0])}</span><div class="t">'
        f'<i style="width:{min(100, max(0, num(r[1]) / top * 100)):.1f}%;background:{r[3] if len(r) > 3 else color}"></i></div>'
        f'<b>{esc(r[2])}</b></div>' for r in rows) + "</div>")


def rows(items):
    """items: ready-made safe HTML, one per row"""
    _md('<div class="eq-panel" style="padding:6px 18px">' + "".join(f'<div class="eq-row">{i}</div>' for i in items) + "</div>")


def empty(title, text):
    _md(f'<div class="eq-panel eq-empty"><b>{esc(title)}</b>{esc(text)}</div>')


def hero(label, value, sub, parts):
    """parts: (name, number, colour)"""
    total = sum(p[1] for p in parts) or 1
    stack = "".join(f'<i style="flex:{p[1] / total:.4f} 1 0;background:{p[2]}"></i>' for p in parts)
    legend = "".join(f'<div><i style="background:{p[2]}"></i>{esc(p[0])} {p[1] / total * 100:.0f}%<b>{esc(short(p[1]))}</b></div>' for p in parts)
    right = f'<div><div class="eq-stack">{stack}</div><div class="eq-legend">{legend}</div></div>' if parts else ""
    _md(f'<div class="eq-panel eq-hero"><div><div class="l">{esc(label)}</div><div class="v">{esc(value)}</div>'
        f'<div class="s">{esc(sub)}</div></div>{right}</div>')


def tabs(labels, key):
    """Only the open tab is computed. Use: `if t[0].open:`"""
    if key in st.session_state and st.session_state[key] not in labels:
        del st.session_state[key]
    return st.tabs(labels, key=key, on_change="rerun")


# ── Tables ────────────────────────────────────────────────────────
_KINDS = {
    "money":  lambda v: inr(v),
    "gain":   lambda v: inr(v, signed=True),
    "price":  lambda v: inr(v, decimals=2),
    "change": lambda v: pct(v),
    "pct":    lambda v: pct(v, signed=False),
    "x":      lambda v: f"{v:.1f}",
    "int":    lambda v: f"{v:.0f}",
    "qty":    lambda v: f"{v:,.6g}" if v < 1e6 else f"{v:,.0f}",
}


def table(data, kinds, key=None, max_rows=16):
    """Sortable, searchable grid. kinds: {column: kind}; columns without a kind are text.
    Personal amounts are removed from the data itself when values are hidden."""
    df = pd.DataFrame(data)
    secret = [c for c, k in kinds.items() if k in ("money", "gain") and c in df] if hidden() else []
    for c in df:
        if c in secret:
            df[c] = MASK
        elif c in kinds and kinds[c] in _KINDS:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    fmt = {c: (lambda v, f=_KINDS[k]: "—" if pd.isna(v) else f(v)) for c, k in kinds.items() if k in _KINDS and c in df and c not in secret}
    ink = {"up": f"color:{UP}", "down": f"color:{DOWN}", "warn": f"color:{WARN}"}
    s = df.style.format(fmt)
    if len(df.columns):
        s = s.map(lambda v: f"color:{TEXT}", subset=[df.columns[0]])
    for c, k in kinds.items():
        if c not in df or c in secret:
            continue
        if k in ("gain", "change"):
            s = s.map(lambda v: ink.get(tone(v), ""), subset=[c])
        elif k == "signal":
            s = s.map(lambda v: ink.get(SIGNAL_TONE.get(v), ""), subset=[c])
    first = df.columns[0] if len(df.columns) else None
    st.dataframe(s, hide_index=True, width="stretch", key=key, row_height=34,
                 height=34 * min(max(len(df), 1), max_rows) + 36, placeholder="—",
                 column_config={first: st.column_config.Column(pinned=True, width="medium" if len(df.columns) > 3 else "small")} if first else None)


# ── Charts ────────────────────────────────────────────────────────
def plot(fig, height=320, key=None, legend=True, right=12):
    fig.update_layout(
        height=height, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", colorway=SERIES,
        font=dict(family="IBM Plex Sans, sans-serif", size=12, color=SOFT), title=None, bargap=.35,
        margin=dict(l=8, r=right, t=30 if legend else 8, b=28), showlegend=legend, hovermode="x unified",
        hoverlabel=dict(bgcolor=PANEL, bordercolor=LINE, font=dict(color=TEXT, size=12)),
        legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, bgcolor="rgba(0,0,0,0)", font=dict(size=12)))
    fig.update_xaxes(showgrid=False, zeroline=False, linecolor=LINE, tickfont=dict(color=MUTED), title=None)
    fig.update_yaxes(gridcolor="rgba(95,107,122,.16)", zeroline=False, tickfont=dict(color=MUTED), automargin=True)
    st.plotly_chart(fig, width="stretch", theme=None, key=key, config={"displayModeBar": False})


# ── Import formats ────────────────────────────────────────────────
@st.cache_data(show_spinner=False)
def _format_file(kind):
    from equitex.core import format_workbook
    return format_workbook(kind)


def format_downloads(kinds, key):
    """One clearly named download per supported file, each with where to get the real one."""
    from equitex.core import IMPORT_FORMATS
    for col, kind in zip(st.columns(max(4, len(kinds))), kinds):
        f = IMPORT_FORMATS[kind]
        col.download_button(f["label"], data=_format_file(kind), file_name=f["file"], key=f"fmt_{key}_{kind}",
                            icon=":material/download:", width="stretch", help=f["where"], on_click="ignore",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ── Editing in the table ──────────────────────────────────────────
def show_amounts():
    st.session_state.values_hidden = False


def grouped(v):
    """1234567.5 → 12,34,567.5 (what an amount cell shows)"""
    if v is None or v == "" or pd.isna(v):
        return None
    whole, _, frac = f"{abs(num(v)):.4f}".partition(".")
    frac = frac.rstrip("0")
    return ("-" if num(v) < 0 else "") + inr(int(whole))[1:] + (f".{frac}" if frac else "")


def _amount_cell(c):
    return st.column_config.TextColumn(c["label"], width=c["width"], help=c["help"], disabled=c["disabled"], required=c["required"],
                                       alignment="right", validate=r"^\s*₹?\s*[0-9][0-9,]*(\.[0-9]*)?\s*$|^\s*$")


def edit_table(rows, columns, key, can_add=True, view_kinds=None, dirty=False, save_label="Save changes"):
    """A table the user types into. Returns the new rows when Save is pressed, else None.

    rows: dicts; "_id" (hidden) says which stored item a row is, None for added rows.
    columns: {name: column_config}. Deleting: tick a row, then the bin icon."""
    names = [*columns, "_id"]
    if hidden() and "money" in (view_kinds or {}).values():
        table([{k: r.get(k) for k in columns} for r in rows], view_kinds, key=f"{key}_view")
        a, b = st.columns([1.6, 4], vertical_alignment="center")
        a.button("Show amounts and edit", icon=":material/edit:", key=f"show_{key}", type="primary", width="stretch", on_click=show_amounts)
        b.caption("Amounts are hidden, so this table can't be changed yet.")
        return None
    # A number cell silently refuses "41,500", so amounts are text cells that accept commas and ₹.
    amounts = [n for n, c in columns.items() if (c or {}).get("type_config", {}).get("type") == "number" and not c["type_config"].get("step")]
    columns = {n: _amount_cell(c) if n in amounts else c for n, c in columns.items()}
    ver = st.session_state.setdefault(f"_ver_{key}", 0)
    df = pd.DataFrame(rows, columns=names)
    for n, conf in columns.items():
        kind = (conf or {}).get("type_config", {}).get("type")
        df[n] = (pd.to_numeric(df[n], errors="coerce").astype(float) if kind == "number" else
                 pd.to_datetime(df[n], errors="coerce") if kind == "date" else df[n].astype(object))
    df["_id"] = df["_id"].astype(object)
    exact = {(n, r["_id"]): r.get(n) for r in rows if r.get("_id") is not None for n in amounts}
    for n in amounts:
        df[n] = pd.Series([grouped(r.get(n)) for r in rows], index=df.index, dtype=object)
    out = st.data_editor(df, column_config={**columns, "_id": None}, num_rows="fixed" if can_add is None else "dynamic" if can_add else "delete", hide_index=True,
                         width="stretch", key=f"{key}_{ver}", row_height=36, placeholder="",
                         height=36 * (min(len(df), 18) + (2 if can_add else 1)) + 2)
    def clean(d):
        out = [{k: None if v is None or (not isinstance(v, (list, dict)) and pd.isna(v)) else v for k, v in r.items()} for r in d.to_dict("records")]
        for r in out:
            for n in amounts:
                was = exact.get((n, r["_id"]))          # untouched cells keep every decimal
                r[n] = None if r[n] in (None, "") else float(was) if was is not None and r[n] == grouped(was) else num(r[n])
        return out
    after = clean(out)
    if after == clean(df) and not dirty:
        st.caption("Click a cell to change it." if can_add is None else "Click a cell to change it. " + ("Use the empty last row to add. " if can_add else "") + "Tick a row to delete it.")
        return None
    a, b, _ = st.columns([1.2, 1, 4])
    if b.button("Undo", key=f"undo_{key}", width="stretch"):
        st.session_state[f"_ver_{key}"] = ver + 1
        st.rerun()
    return after if a.button(save_label, key=f"save_{key}", type="primary", width="stretch") else None


def edited(key):
    """Call after the rows were stored: starts the table afresh."""
    st.session_state[f"_ver_{key}"] = st.session_state.get(f"_ver_{key}", 0) + 1


def col_money(label=None, **k): return st.column_config.NumberColumn(label, min_value=0, format="localized", **k)
def col_num(label=None, **k): return st.column_config.NumberColumn(label, min_value=0, **k)
def col_text(label=None, **k): return st.column_config.TextColumn(label, **k)
def col_pick(options, label=None, **k): return st.column_config.SelectboxColumn(label, options=options, **k)
def col_date(label=None, **k): return st.column_config.DateColumn(label, format="DD/MM/YYYY", **k)


def go_to(page):
    """Switch page on the next run (the menu can't be changed once it is drawn)."""
    st.session_state._nav_to = page

def upload_button(key, label="Upload", type="secondary"):
    if st.button(label, icon=":material/upload_file:", key=key, width="stretch", type=type):
        go_to("Upload")
        st.rerun()

def md(text):
    """Plain text made safe for st.markdown."""
    return "".join("\\" + ch if ch in "\\`*_{}[]()#+-.!|:~<>$" else ch for ch in str(text))


def version_note(center=False):
    from equitex import RELEASED, VERSION, WRONG_FILES
    st.markdown(f'<div style="font-size:12px;color:{MUTED};padding:8px 10px 0;{"text-align:center" if center else ""}">Version {VERSION} · {RELEASED}</div>', unsafe_allow_html=True)
    if WRONG_FILES:
        st.warning(f"Update not complete. These files are from another version: {', '.join(WRONG_FILES)}. Upload the whole equitex folder again and reboot.")


def owner_color(names, key):
    return SERIES[list(names).index(key) % len(SERIES)] if key in names else MUTED
