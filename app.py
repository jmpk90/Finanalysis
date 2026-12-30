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
import openpyxl
from equitex.core import clean_portfolios, clean_qty, decision_for, has_price, holding_value, merge_holdings, num
from equitex.store import notify
import equitex.ui as ui
try:
    import equitex.finance  # noqa: F401 — checks that the module loads
    _FA_AVAILABLE = True
except Exception as _fa_err:
    _FA_AVAILABLE = False
    pass
    import logging as _lg; _lg.getLogger("equitex.app").error("finance module failed to load", exc_info=True)

try:
    from equitex.funds import page_mf_portfolio
    _MF_AVAILABLE = True
except Exception as _mf_err:
    _MF_AVAILABLE = False
    pass
    import logging as _lg; _lg.getLogger("equitex.app").error("funds module failed to load", exc_info=True)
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
        f'<div class="danger-block">Something went wrong in <b>{label}</b>. '
        f'Please refresh and try again. <span style="opacity:.7">(ref {ref})</span></div>',
        unsafe_allow_html=True)

# ─────────────────────────────────────────────
# PAGE CONFIG
# ─────────────────────────────────────────────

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
def safe_get(val, default=None):
    try:
        if val is None or (isinstance(val, float) and np.isnan(val)): return default
        return val
    except: return default

def pct(val):
    if val is None: return "N/A"
    return f"{val*100:.1f}%"

def _values_hidden():
    return ui.hidden()

def portfolio_totals(stocks):
    """(invested, value, pnl, pnl %, unpriced count) — the one place these are computed.
    Unpriced stocks count at cost."""
    inv = sum(num(s.get("invested")) for s in stocks)
    val = sum(holding_value(s) for s in stocks)
    return inv, val, val - inv, (val - inv) / inv * 100 if inv > 0 else 0.0, sum(1 for s in stocks if not has_price(s))

def unpriced_note(n):
    if n:
        st.caption(f"{n} stock{'s have' if n != 1 else ' has'} no live price and {'are' if n != 1 else 'is'} counted at cost. "
                   "Check the ticker, or refresh prices.")

def avg_score_of(results):
    ok = [r["score_100"] for r in results if not r.get("error")]
    return round(np.mean(ok)) if ok else None

def portfolio_color(idx): return PORTFOLIO_COLORS[idx % len(PORTFOLIO_COLORS)]

def holding_rows(portfolios, with_portfolio=False):
    """One row per holding, joined with its analysis when there is one."""
    out = []
    total = sum(holding_value(s) for pf in portfolios for s in pf.get("stocks", [])) or 1
    for pf in portfolios:
        by_ticker = {r["ticker"]: r for r in pf.get("results", []) if not r.get("error")}
        for s in pf.get("stocks", []):
            r, v, inv, priced = by_ticker.get(s["ticker"], {}), holding_value(s), num(s.get("invested")), has_price(s)
            ltp, prev = num(s.get("ltp")), num(s.get("prev_close"))
            row = {"Company": s["name"], "Ticker": s["ticker"].replace(".NS", "") + (" (check)" if s.get("ticker_check") else "")}
            if with_portfolio:
                row["Portfolio"] = pf["name"]
            row.update({"Qty": s["qty"], "Avg cost": num(s.get("buy_price")), "Price": ltp or None,
                        "Day": (ltp / prev - 1) * 100 if ltp and prev else None,
                        "Invested": inv, "Value": v, "Weight": v / total * 100,
                        "P&L": v - inv if priced else None, "P&L %": (v / inv - 1) * 100 if priced and inv else None})
            if pf.get("results"):
                row.update({"Score": r.get("score_100"), "Signal": r.get("decision"), "P/E": r.get("pe"),
                            "ROE": num(r["roe"]) * 100 if r.get("roe") else None,
                            "Yield": (r.get("div_data") or {}).get("yield_pct")})
            out.append(row)
    return sorted(out, key=lambda x: -x["Value"])

HOLDING_KINDS = {"Qty": "qty", "Avg cost": "money", "Price": "price", "Day": "change", "Invested": "money", "Value": "money",
                 "Weight": "pct", "P&L": "gain", "P&L %": "change", "Score": "int", "Signal": "signal", "P/E": "x", "ROE": "pct", "Yield": "pct"}

def day_change(stocks):
    """(₹ change, %) of the last session for holdings that have both prices; (None, None) otherwise."""
    rows = [(num(s["qty"]) * num(s["ltp"]), num(s["qty"]) * num(s["prev_close"])) for s in stocks
            if num(s.get("ltp")) and num(s.get("prev_close"))]
    prev = sum(p for _, p in rows)
    return (sum(n for n, _ in rows) - prev, (sum(n for n, _ in rows) / prev - 1) * 100) if prev else (None, None)

def prices_as_of(stocks):
    dates = [s["priced_at"] for s in stocks if s.get("priced_at")]
    return f"Prices from {max(dates)}" if dates else "Prices not refreshed yet"

def refresh_prices_button(stocks, key):
    if st.button("Refresh prices", icon=":material/refresh:", key=key, width="stretch", disabled=not stocks):
        with st.spinner("Fetching prices…"):
            _last_two_closes.clear()
            refresh_current_values(stocks)
        save_portfolios()
        st.rerun()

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
            score += 1; reasons.append("Price comfortably above 200 DMA — strong long-term uptrend")
        elif price > sma200:
            score += 0.5; reasons.append("Price slightly above 200 DMA — weak uptrend")
        else:
            warnings_list.append("Price below 200 DMA — long-term downtrend")

    if not np.isnan(sma50) and not np.isnan(sma200):
        if sma50 > sma200:
            score += 0.5; reasons.append("Golden Cross: 50 DMA above 200 DMA — bullish structure")
        else:
            warnings_list.append("Death Cross: 50 DMA below 200 DMA — bearish structure")

    if not np.isnan(rsi):
        if 45 <= rsi <= 65:
            score += 1; reasons.append(f"RSI at {rsi:.0f} — healthy momentum zone (45–65)")
        elif rsi < 35:
            score += 0.5; reasons.append(f"RSI oversold at {rsi:.0f} — potential bounce")
        elif rsi > 75:
            warnings_list.append(f"RSI overbought at {rsi:.0f} — avoid chasing")
        else:
            score += 0.3; reasons.append(f"RSI at {rsi:.0f} — neutral zone")

    if not np.isnan(macd) and not np.isnan(macd_s):
        if macd > macd_s:
            score += 1; reasons.append("MACD bullish crossover — positive momentum")
        else:
            warnings_list.append("MACD bearish — negative momentum")

    if not np.isnan(atr) and not np.isnan(support):
        upside   = (row["Resistance"] - price) / price
        downside = (price - support) / price
        if upside > downside * 1.5:
            score += 1; reasons.append(f"Favorable risk-reward: {upside*100:.1f}% upside vs {downside*100:.1f}% downside")
        elif upside > downside:
            score += 0.5; reasons.append(f"Moderate risk-reward: {upside*100:.1f}% upside vs {downside*100:.1f}% downside")
        else:
            warnings_list.append(f"Poor risk-reward: only {upside*100:.1f}% upside vs {downside*100:.1f}% downside")

    if not np.isnan(sma20):
        if price > sma20:
            score += 0.5; reasons.append("Price above 20 DMA — short-term bullish")
        else:
            warnings_list.append("Price below 20 DMA — short-term bearish")

    return round(min(score, 5), 1), reasons, warnings_list


def fundamental_score(info):
    score, reasons, warnings_list = 0, [], []
    pe = safe_get(info.get("trailingPE"))
    if pe:
        if pe < 15:    score += 1.5; reasons.append(f"PE {pe:.1f}x — attractively valued (<15x)")
        elif pe < 25:  score += 1.0; reasons.append(f"PE {pe:.1f}x — reasonably valued (15–25x)")
        elif pe < 40:  score += 0.5; reasons.append(f"PE {pe:.1f}x — moderately expensive (25–40x)")
        else:          warnings_list.append(f"PE {pe:.1f}x — overvalued (>40x)")

    roe = safe_get(info.get("returnOnEquity"))
    if roe:
        if roe > 0.20: score += 1;   reasons.append(f"ROE {pct(roe)} — excellent capital efficiency (>20%)")
        elif roe>0.12: score += 0.5; reasons.append(f"ROE {pct(roe)} — adequate (12–20%)")
        else:          warnings_list.append(f"ROE {pct(roe)} — low (<12%)")

    de = safe_get(info.get("debtToEquity"))
    if de is not None:
        if de < 30:    score += 1;   reasons.append(f"D/E {de:.1f} — low leverage")
        elif de < 100: score += 0.5; reasons.append(f"D/E {de:.1f} — moderate leverage")
        else:          warnings_list.append(f"D/E {de:.1f} — high leverage")

    rg = safe_get(info.get("revenueGrowth"))
    if rg:
        if rg > 0.15:  score += 1;   reasons.append(f"Revenue growth {pct(rg)} — strong")
        elif rg > 0.05:score += 0.5; reasons.append(f"Revenue growth {pct(rg)} — moderate")
        else:          warnings_list.append(f"Revenue growth {pct(rg)} — slow")

    margin = safe_get(info.get("profitMargins"))
    if margin:
        if margin > 0.15:  score += 0.5; reasons.append(f"Net margin {pct(margin)} — high profitability")
        elif margin > 0.05:score += 0.3; reasons.append(f"Net margin {pct(margin)} — thin margins")
        else:              warnings_list.append(f"Net margin {pct(margin)} — very thin margins")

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
    return ui.tag("Positive", "up") if b > 0 else ui.tag("Negative", "down") if b < 0 else ui.tag("Neutral")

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

def build_price_chart(df, view, show_fib, show_sr):
    """Candles with moving averages; volume and RSI below."""
    fig = make_subplots(rows=3, cols=1, row_heights=[.66, .15, .19], shared_xaxes=True, vertical_spacing=.025)
    fig.add_trace(go.Candlestick(x=df.index, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"], name="Price",
        increasing=dict(line=dict(color=ui.UP, width=1), fillcolor=ui.UP), decreasing=dict(line=dict(color=ui.DOWN, width=1), fillcolor=ui.DOWN)), 1, 1)
    lines = {"Short term": ("SMA20",), "Medium term": ("SMA50",), "Long term": ("SMA200",)}.get(view, ("SMA20", "SMA50", "SMA200"))
    for col, name, color in (("SMA20", "20-day average", ui.SERIES[3]), ("SMA50", "50-day average", ui.SERIES[0]), ("SMA200", "200-day average", ui.SERIES[5])):
        if col in lines:
            fig.add_trace(go.Scatter(x=df.index, y=df[col], name=name, line=dict(color=color, width=1.5)), 1, 1)
    if view == "Short term":
        for col, fill in (("BB_Upper", None), ("BB_Lower", "tonexty")):
            fig.add_trace(go.Scatter(x=df.index, y=df[col], name="Bollinger band", showlegend=fill is not None, fill=fill,
                fillcolor="rgba(136,148,162,.08)", line=dict(color="rgba(136,148,162,.5)", width=1)), 1, 1)
    def level(y, text, color):
        fig.add_hline(y=y, line=dict(color=color, width=1, dash="dot"), annotation_text=text, annotation_position="right",
                      annotation_font=dict(color=ui.SOFT, size=11), row=1, col=1)
    if show_sr:
        lv = compute_sr_levels(df)
        for name, values, color in (("S", lv["supports"], ui.UP), ("R", lv["resistances"], ui.DOWN)):
            for n, v in enumerate(values, 1):
                level(v, f"{name}{n} {v:,.0f}", color)
    if show_fib:
        fib = compute_fibonacci(df)
        for k, name in (("f236", "23.6%"), ("f382", "38.2%"), ("f500", "50%"), ("f618", "61.8%"), ("f786", "78.6%")):
            level(fib[k], f"Fib {name}  {fib[k]:,.0f}", ui.MUTED)
    fig.add_trace(go.Bar(x=df.index, y=df["Volume"], name="Volume", marker=dict(color="rgba(136,148,162,.5)", line_width=0), showlegend=False), 2, 1)
    fig.add_trace(go.Scatter(x=df.index, y=df["RSI"], name="RSI", line=dict(color=ui.SERIES[5], width=1.5), showlegend=False), 3, 1)
    for y in (30, 70):
        fig.add_hline(y=y, line=dict(color="rgba(136,148,162,.45)", width=1, dash="dot"), row=3, col=1)
    fig.update_yaxes(title_text="Volume", row=2, col=1, nticks=3, tickformat="~s")
    fig.update_yaxes(title_text="RSI", row=3, col=1, range=[0, 100], tickvals=[30, 70])
    fig.update_layout(xaxis_rangeslider_visible=False)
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
def _last_two_closes(ticker):
    close = yf.Ticker(ticker).history(period="5d")["Close"].dropna()
    if close.empty:
        raise LookupError(ticker)
    return float(close.iloc[-1]), float(close.iloc[-2]) if len(close) > 1 else 0.0, close.index[-1].strftime("%d %b %Y")

def quick_price(ticker):
    """(latest close, previous close, date) — no company info, so it is fast. Zeros when unavailable."""
    try:
        return _last_two_closes(RENAMED.get(ticker, ticker))
    except Exception:
        _log.info("No price for %s", ticker, exc_info=True)
        return 0.0, 0.0, ""


def refresh_current_values(stocks):
    """Populate market_value/pnl_broker for a list of stock dicts using a
    quick live-price fetch per ticker — called right after import so
    Current Value and Net Worth are accurate immediately, not only after
    a full manual Analyze run."""
    from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
    ctx = get_script_run_ctx()
    def price(t):
        add_script_run_ctx(ctx=ctx)
        return quick_price(t)
    with ThreadPoolExecutor(4) as pool:            # a few at a time, to stay under rate limits
        prices = list(pool.map(price, [s.get("ticker", "") for s in stocks]))
    for s, (ltp, prev, day) in zip(stocks, prices):
        if ltp > 0:
            s["prev_close"], s["priced_at"] = round(prev, 2), day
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

    try:                                           # a fund file here would import units as shares
        head = (pd.read_csv(io.BytesIO(file_bytes), header=None, nrows=10, encoding="latin-1", on_bad_lines="skip") if fname_lower.endswith(".csv")
                else pd.read_excel(io.BytesIO(file_bytes), header=None, nrows=10))
        cells = {str(c).strip().lower() for c in head.to_numpy().ravel()}
        if any(c.startswith(("scheme name", "fund name")) for c in cells):
            return None, "This is a mutual fund file. Upload it under Portfolio, Mutual funds, Import statement."
    except Exception:
        pass                                       # unreadable files are reported by the parsers below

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
    ":material/space_dashboard: Dashboard",
    ":material/candlestick_chart: Portfolio",
    ":material/account_balance: Wealth",
    ":material/receipt_long: Budget",
    ":material/forum: AI Advisor",
    ":material/settings: Settings",
]

def go_to(page):
    """Switch page on the next run (the menu can't be changed once it is drawn)."""
    st.session_state._nav_to = next(l for l in NAV_LABELS if l.endswith(page))

def _open_portfolio(i):
    st.session_state.active_portfolio_idx = i
    st.session_state.show_add_portfolio = False
    go_to("Portfolio")

def render_navbar():
    from equitex.store import current_profile_name, sign_out
    portfolios = st.session_state.get("portfolios", [])
    special = set("\\`*_{}[]()#+-.!|:~<>$")
    md = lambda t: "".join("\\" + c if c in special else c for c in str(t))
    with st.sidebar:
        st.markdown(f'<div class="eq-brand">{ui.LOGO}<span>Equitex Pro</span></div>', unsafe_allow_html=True)
        def leave_form():
            st.session_state.show_add_portfolio = False
        page = st.radio("Navigate", NAV_LABELS, label_visibility="collapsed", key="main_nav", on_change=leave_form)
        st.markdown('<div class="eq-sb-label">Portfolios</div>', unsafe_allow_html=True)
        for i, pf in enumerate(portfolios):
            change = portfolio_totals(pf["stocks"])[3]
            st.button(f"{md(pf['name'][:18])} &nbsp;:{'green' if change >= 0 else 'red'}[{ui.pct(change)}]", key=f"pfnav_{i}",
                      type="tertiary", on_click=_open_portfolio, args=(i,))
        if st.button("Add portfolio", icon=":material/add:", key="nav_add_pf", width="stretch"):
            st.session_state.show_add_portfolio = True
            st.rerun()
        st.markdown(f'<div class="eq-user">Signed in as {_esc(current_profile_name() or "you")}</div>', unsafe_allow_html=True)
        st.toggle("Hide amounts", key="values_hidden")
        if st.button("Log out", icon=":material/logout:", key="logout_btn", width="stretch"):
            sign_out()
            st.rerun()
    return page

# ─────────────────────────────────────────────
# ADD PORTFOLIO MODAL
# ─────────────────────────────────────────────
BROKER_FORMATS = {"Detect automatically": "auto", "Zerodha": "zerodha", "Angel One": "angel", "Any other broker": "generic"}
STOCK_FORMATS = ("zerodha", "angel", "generic")

def render_add_portfolio_modal():
    ui.page_header("Add portfolio", "Upload a holdings file, or create an empty portfolio and add stocks later")
    c1, c2, c3 = st.columns([2,2,1])
    with c1:
        pf_name = st.text_input("Portfolio Name *", placeholder="e.g. Long Term Growth, Retirement Fund...", key="new_pf_name")
    with c2:
        pf_holder = st.text_input("Account Holder Name", placeholder="e.g. Rahul Kumar, Priya (Spouse)...", key="new_pf_holder",
                                   help="Whose demat account this is — shown alongside the portfolio everywhere.")
    with c3:
        color_idx = st.selectbox("Color Tag", range(len(PORTFOLIO_COLORS)),
            format_func=lambda i: ["Blue","Green","Amber","Red","Purple","Cyan","Orange"][i],
            key="new_pf_color")

    broker_choice = st.selectbox("Which file are you uploading?", list(BROKER_FORMATS), key="new_pf_broker")

    uploaded = st.file_uploader(
        "Holdings file (optional)",
        type=["xlsx", "csv"],
        key="new_pf_file",
    )
    ui.format_downloads(STOCK_FORMATS, "new")

    cb, ca, _ = st.columns([1,1,2])
    with ca:
        if st.button("Cancel", key="cancel_add_pf", width='stretch'):
            st.session_state.show_add_portfolio = False
            for k in ["new_pf_name","new_pf_holder","new_pf_color","new_pf_file"]: st.session_state.pop(k, None)
            st.rerun()
    with cb:
        if st.button("Create portfolio", key="create_pf_btn", width='stretch', type="primary"):
            if not pf_name or not pf_name.strip():
                st.error("Please enter a portfolio name.")
                return

            stocks, parse_error, parse_warning = [], None, None
            if uploaded is not None:
                try:
                    file_bytes = uploaded.read()
                    if uploaded.name.lower().endswith(".csv"):
                        # dedicated parsers are Excel-only (they need openpyxl row scanning);
                        # CSV always goes through the generic column-matcher
                        parsed, err = parse_broker_file(file_bytes, uploaded.name, "generic")
                    else:
                        parsed, err = parse_broker_file(file_bytes, uploaded.name, BROKER_FORMATS[broker_choice])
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
                st.error(f"Could not parse file: {parse_error}")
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
                st.error(f"Maximum {MAX_PORTFOLIOS} portfolios reached. Delete one first.")
                return
            st.session_state.portfolios.append(new_pf)
            _open_portfolio(len(st.session_state.portfolios) - 1)
            st.session_state.show_add_portfolio = False
            for k in ["new_pf_name","new_pf_holder","new_pf_color","new_pf_file"]: st.session_state.pop(k, None)
            if save_portfolios():
                notify(f"Portfolio '{pf_name.strip()}' created with {len(stocks)} stocks.", "success")
            if parse_warning:
                notify(parse_warning, "info")
            st.rerun()


# ─────────────────────────────────────────────
# PORTFOLIO PAGE — STOCKS
# ─────────────────────────────────────────────
def page_overview():
    portfolios = st.session_state.get("portfolios", [])
    if not portfolios:
        ui.empty("No portfolios yet", "Import your broker's holdings file, or add stocks one by one.")
        if st.button("Add portfolio", key="empty_add", type="primary"):
            st.session_state.show_add_portfolio = True
            st.rerun()
        return
    i = min(st.session_state.get("active_portfolio_idx", 0), len(portfolios) - 1)
    render_portfolio_tab(portfolios[i], i)

def render_ticker_check(pf, pf_idx):
    """Lets the user confirm guessed tickers, and re-check ones saved by older versions."""
    doubtful = [i for i, s in enumerate(pf["stocks"]) if s.get("ticker_check")]
    with st.expander(f"Check {len(doubtful)} ticker(s)" if doubtful else "Check or correct tickers", expanded=bool(doubtful)):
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
    stocks, results = pf.get("stocks", []), pf.get("results", [])
    inv, value, pnl, pnl_pct, unpriced = portfolio_totals(stocks)

    head, b1, b2, b3 = st.columns([4, 1.3, 1.3, 1], vertical_alignment="center")
    with head:
        ui.page_header(pf["name"], " · ".join(x for x in (pf.get("holder", "").strip(), f"{len(stocks)} holdings", prices_as_of(stocks)) if x))
    with b1:
        analyze = st.button("Re-analyze" if results else "Analyze", icon=":material/query_stats:", key=f"analyze_{pf_idx}",
                            type="primary", width="stretch", disabled=not stocks)
    with b2:
        refresh_prices_button(stocks, f"refresh_{pf_idx}")
    with b3, st.popover("Manage", width="stretch"):
        if st.button("Add stock", icon=":material/add:", key=f"add_stock_{pf_idx}", width="stretch", type="tertiary"):
            st.session_state[f"show_add_stock_{pf_idx}"] = True
        if st.button("Import holdings", icon=":material/upload_file:", key=f"import_stocks_{pf_idx}", width="stretch", type="tertiary"):
            st.session_state[f"show_import_stocks_{pf_idx}"] = True
        if st.button("Load sample data", icon=":material/dataset:", key=f"sample_{pf_idx}", width="stretch", type="tertiary"):
            st.session_state[f"confirm_replace_{pf_idx}"] = "sample"
        if st.button("Clear holdings", icon=":material/backspace:", key=f"clear_{pf_idx}", width="stretch", type="tertiary"):
            st.session_state[f"confirm_replace_{pf_idx}"] = "clear"
        if st.button("Delete portfolio", icon=":material/delete:", key=f"del_pf_{pf_idx}", width="stretch", type="tertiary"):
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
        st.markdown(f'<div class="warn-block">Delete portfolio <b>{_esc(pf.get("name",""))}</b>? This cannot be undone.</div>', unsafe_allow_html=True)
        dc1, dc2, _ = st.columns([1,1,3])
        with dc1:
            if st.button("Delete portfolio", key=f"yes_del_{pf_idx}", type="primary"):
                portfolios = st.session_state.get("portfolios", [])
                portfolios.pop(pf_idx)
                st.session_state.portfolios = portfolios
                st.session_state.active_portfolio_idx = max(0, pf_idx - 1)
                st.session_state.pop(f"confirm_del_{pf_idx}", None)
                save_portfolios()
                st.rerun()
        with dc2:
            if st.button("Cancel", key=f"no_del_{pf_idx}"):
                st.session_state.pop(f"confirm_del_{pf_idx}", None)
                st.rerun()

    if st.session_state.get(f"show_import_stocks_{pf_idx}"):
        with st.expander("Import holdings", expanded=True):
            imp_broker = st.selectbox("Which file are you uploading?", list(BROKER_FORMATS), key=f"imp_broker_{pf_idx}")
            imp_file = st.file_uploader("Holdings file", type=["xlsx", "csv"], key=f"imp_file_{pf_idx}")
            ui.format_downloads(STOCK_FORMATS, f"imp{pf_idx}")
            replace = True
            if stocks:
                replace = st.radio("What should happen to the holdings already here?", [True, False], key=f"imp_mode_{pf_idx}",
                    format_func=lambda r: "Replace them with this file" if r else "Update matching stocks and keep the rest",
                    captions=["For a full, up-to-date export. Stocks you have sold disappear.", "For a second broker, or a file with only some of your stocks."])
            ic1, ic2, _ = st.columns([1,1,3])
            with ic1:
                if st.button("Import", key=f"do_import_{pf_idx}", type="primary"):
                    if imp_file is None:
                        st.error("Choose a file first.")
                    else:
                        try:
                            fbytes = imp_file.getvalue()
                            if imp_file.name.lower().endswith(".csv"):
                                parsed, err = parse_broker_file(fbytes, imp_file.name, "generic")
                            else:
                                parsed, err = parse_broker_file(fbytes, imp_file.name, BROKER_FORMATS[imp_broker])
                            warn = None
                            if err and str(err).startswith("__WARN__"):
                                warn = err.replace("__WARN__", "").strip(); err = None
                            if err:
                                st.error(f"{err}")
                            else:
                                new_stocks, done = merge_holdings(pf["stocks"], parsed or [], replace)
                                if new_stocks:
                                    with st.spinner(f"Fetching live prices for {len(new_stocks)} stocks…"):
                                        new_stocks = refresh_current_values(new_stocks)
                                pf["stocks"] = new_stocks
                                pf["results"] = []; pf["analyzed"] = False
                                if save_portfolios():
                                    gone, n_gone = done["not_in_file"], len(done["not_in_file"])
                                    names = ", ".join(gone[:6]) + (f" and {n_gone - 6} more" if n_gone > 6 else "")
                                    notify(f"{pf['name']}: {done['added']} added, {done['updated']} updated."
                                           + (f" {'Removed' if replace else 'Kept'}, not in the file: {names}." if gone else ""), "success")
                                if warn: notify(warn, "info")
                                st.session_state[f"show_import_stocks_{pf_idx}"] = False
                                st.rerun()
                        except Exception:
                            _log.error("Import failed", exc_info=True)
                            st.error("That file could not be imported. Please check it and try again.")
            with ic2:
                if st.button("Cancel", key=f"cancel_import_{pf_idx}"):
                    st.session_state[f"show_import_stocks_{pf_idx}"] = False
                    st.rerun()

    if st.session_state.get(f"show_add_stock_{pf_idx}"):
        with st.expander("Add a stock", expanded=True):
            ac1,ac2,ac3,ac4,ac5 = st.columns([2,2,1,1,1], vertical_alignment="bottom")
            with ac1: new_tick = st.text_input("Ticker (.NS)", placeholder="RELIANCE.NS", key=f"nt_{pf_idx}")
            with ac2: new_nm   = st.text_input("Name", placeholder="Reliance Industries", key=f"nn_{pf_idx}")
            with ac3: new_qt   = st.number_input("Qty", min_value=0.001, value=10.0, step=1.0, format="%g", key=f"nq_{pf_idx}")
            with ac4: new_pr   = st.number_input("Avg Price ₹", min_value=0.01, value=100.0, key=f"np_{pf_idx}")
            with ac5:
                if st.button("Add", key=f"do_add_{pf_idx}", type="primary", width="stretch"):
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
        ui.empty("This portfolio is empty", "Open Manage to import holdings or add a stock.")
        return

    if analyze:
        run_analysis(pf)

    day, day_pct = day_change(stocks)
    best = max(stocks, key=lambda s: (holding_value(s) / num(s.get("invested")) if num(s.get("invested")) else 0))
    ui.kpis([
        ("Current value", ui.money(value), "", ""),
        ("Invested", ui.money(inv), "", ""),
        ("Total P&L", ui.money(pnl, True), ui.pct(pnl_pct), ui.tone(pnl)),
        ("Last session", ui.money(day, True) if day is not None else "—", ui.pct(day_pct) if day is not None else "Refresh prices to see this", ui.tone(day)),
        ("Best performer", best["name"][:18], ui.pct((holding_value(best) / num(best["invested"]) - 1) * 100) if num(best.get("invested")) else "", ""),
    ])
    unpriced_note(unpriced)
    ui.table(holding_rows([pf]), HOLDING_KINDS, key=f"holdings_{pf_idx}")
    render_ticker_check(pf, pf_idx)
    if results:
        render_portfolio_results(results, pf, pf_idx)
    else:
        st.caption("Analyze scores each holding on trend, fundamentals, ownership, peers and price history. Allow a few seconds per stock.")

def run_analysis(pf):
    stocks = pf["stocks"]
    total    = len(stocks)
    progress = st.progress(0, text=f"Analyzing {total} stocks…")
    from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
    ctx = get_script_run_ctx()
    def one(item):
        add_script_run_ctx(ctx=ctx)
        return analyze_single_portfolio_stock(item)
    analyzed = []
    with ThreadPoolExecutor(4) as pool:            # results come back in order; only this thread draws
        for r in pool.map(one, stocks):
            analyzed.append(r)
            progress.progress(len(analyzed) / total, text=f"{len(analyzed)} of {total} · {r['name']}")
    progress.empty()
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
            closes = r["df"]["Close"]
            s["prev_close"], s["priced_at"] = round(float(closes.iloc[-2]), 2), closes.index[-1].strftime("%d %b %Y")
            s["pnl_broker"] = round(r.get("market_value", 0) - s.get("invested", 0), 2)
    pf["pnl_pct"] = portfolio_totals(pf["stocks"])[3]
    failed = [r["name"] for r in analyzed if r.get("error")]
    if failed:
        notify(f"No analysis for: {', '.join(failed[:8])}. {next(r['error'] for r in analyzed if r.get('error'))}")
    save_portfolios()
    st.rerun()

def open_in_analyzer(r):
    """Show an already analysed holding in the Analyzer without fetching it again."""
    st.session_state.az_ticker = r["ticker"]
    st.session_state.az_result = {**r, "company_name": r["name"], "commentary": generate_commentary(
        r["info"], r["df"], r["tech_s"], r["fund_s"], r["score_100"], r["cagr"], r["bp"], r["sent_label"])}
    st.session_state._pf_tab = "Analyzer"

def render_portfolio_results(results, pf, pf_idx):
    good = [r for r in results if not r.get("error")]
    if not good:
        return
    count = lambda d: sum(1 for r in good if r["decision"] == d)
    mean = lambda k: np.mean([r[k] for r in good if r.get(k)]) if any(r.get(k) for r in good) else None
    pe, roe = mean("pe"), mean("roe")
    div = sum((r.get("div_data") or {}).get("total_received", 0) for r in good)
    ui.section("Analysis", "Scores are rule-based screens, not investment advice")
    ui.kpis([
        ("Average score", f"{avg_score_of(good)} / 100", "", ""),
        ("Buy / Hold / Avoid", f"{count('BUY')} / {count('HOLD')} / {count('AVOID')}", "Buy from 70, Hold from 50", ""),
        ("Average P/E", f"{pe:.1f}" if pe else "—", "", ""),
        ("Average ROE", ui.pct(roe * 100, False) if roe else "—", "", ""),
        ("Dividends, 3 years", ui.money(div) if div else "—", "At today's quantity", ""),
    ])
    left, right = st.columns(2)
    with left:
        ui.section("Sector allocation")
        sectors = {}
        for r in good:
            sectors[r.get("sector") or "N/A"] = sectors.get(r.get("sector") or "N/A", 0) + holding_value(r)
        total = sum(sectors.values()) or 1
        ui.bars([(k, v, ui.pct(v / total * 100, False)) for k, v in sorted(sectors.items(), key=lambda x: -x[1])[:8]], scale=total)
    with right:
        ui.section("Concentration")
        alerts = concentration_risk(good)
        ui.rows([_esc(a["msg"]) for a in alerts] or ["No single stock is above 20% and no sector is above 35%."])
        ranked = sorted(good, key=lambda r: -r["score_100"])
        a, b = st.columns([2, 1], vertical_alignment="bottom")
        with a:
            pick = st.selectbox("Look closer at", range(len(ranked)), key=f"az_pick_{pf_idx}",
                                format_func=lambda i: f"{ranked[i]['name']} · {ranked[i]['score_100']} · {ranked[i]['decision']}")
        with b:
            if st.button("Open", icon=":material/arrow_forward:", key=f"az_open_{pf_idx}", width="stretch"):
                open_in_analyzer(ranked[pick]); st.rerun()
        st.download_button("Export analysis to Excel", data=generate_excel_report(results), icon=":material/download:",
                           file_name=f"{pf['name']}_analysis.xlsx", key=f"xl_{pf_idx}",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

# ─────────────────────────────────────────────
# STOCK ANALYZER PAGE
# ─────────────────────────────────────────────
def page_analyzer():
    # ── Persistent state so switching tabs doesn't wipe the result ──
    if "az_ticker"  not in st.session_state: st.session_state.az_ticker  = ""
    if "az_result"  not in st.session_state: st.session_state.az_result  = None
    if "az_query"   not in st.session_state: st.session_state.az_query   = ""

    ss = st.session_state
    c1, c2 = st.columns([5,1], vertical_alignment="bottom")
    with c1:
        query_input = st.text_input("Search company or ticker", placeholder="Search a company or ticker: Reliance, HDFC Bank, TCS.NS",
                                    label_visibility="collapsed", key="analyzer_query")
    with c2:
        do_search = st.button("Search", width='stretch', key="do_search")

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
            st.markdown('<div class="warn-block">No matching NSE/BSE company found. Try a shorter or different name.</div>', unsafe_allow_html=True)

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
                st.markdown(f'<div class="danger-block">{_esc(scored["error"])}</div>', unsafe_allow_html=True)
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
        st.markdown(f'<div class="warn-block">No data available for <b>{_esc(st.session_state.az_ticker)}</b>{(": " + _esc(err)) if err else ""}. Search for it above to try again, or check the ticker symbol.</div>', unsafe_allow_html=True)
        st.session_state.az_result = None
        return

    if R is None:
        ui.empty("Search for a stock", "See its price trend, score, peers, dividends and news. Works for any NSE or BSE company.")
        return
    render_stock_report(R, st.session_state.az_ticker)


VIEWS = ["All averages", "Short term", "Medium term", "Long term"]
SPANS = {"1M": 30, "3M": 91, "6M": 182, "1Y": 365, "2Y": 730, "5Y": 1826}

@st.fragment
def render_chart_panel(R, ticker):
    """A fragment: changing the range or view redraws only the chart."""
    a, b, c, d = st.columns([2.4, 2.8, 1, 1], vertical_alignment="center")
    with a: span = st.segmented_control("Range", list(SPANS), default="1Y", key="chart_tf", label_visibility="collapsed") or "1Y"
    with b: view = st.segmented_control("Averages", VIEWS, default=VIEWS[0], key="chart_term", label_visibility="collapsed") or VIEWS[0]
    with c: levels = st.checkbox("Levels", value=True, key="chart_sr", help="Support (S) and resistance (R) from past turning points")
    with d: fib = st.checkbox("Fibonacci", key="chart_fib")
    df = R["df"]
    if SPANS[span] > 700:                          # scoring uses 2 years; longer charts need more
        longer, _, err = fetch_stock_data_cached(ticker, "5y")
        if not err:
            df = compute_indicators(longer.copy())
    view_df = df[df.index >= df.index[-1] - pd.Timedelta(days=SPANS[span])]
    ui.plot(build_price_chart(view_df, view, fib, levels), height=600, key="price_chart", right=110 if fib else 62 if levels else 12)
    row = df.iloc[-1]
    def versus(col):
        gap = None if pd.isna(row[col]) else (row["Close"] / row[col] - 1) * 100
        return (ui.pct(gap), "above" if (gap or 0) >= 0 else "below", ui.tone(gap)) if gap is not None else ("—", "Not enough history", "")
    rsi = row["RSI"]
    ui.kpis([("vs 20-day average", *versus("SMA20")), ("vs 50-day average", *versus("SMA50")), ("vs 200-day average", *versus("SMA200")),
             ("RSI (14)", "—" if pd.isna(rsi) else f"{rsi:.0f}", "" if pd.isna(rsi) else "Overbought" if rsi > 70 else "Oversold" if rsi < 30 else "Normal range", ""),
             ("MACD", "Bullish" if row["MACD"] > row["MACD_Signal"] else "Bearish", "vs its signal line", "up" if row["MACD"] > row["MACD_Signal"] else "down")])


def render_stock_report(R, ticker):
    info, decision, score = R["info"], R["decision"], R["score_100"]
    price, closes = R["price"], R["df"]["Close"]
    move = (closes.iloc[-1] / closes.iloc[-2] - 1) * 100 if len(closes) > 1 else None
    year = closes.iloc[-252:]
    st.markdown(f'''<div class="eq-panel" style="display:flex;justify-content:space-between;align-items:center;gap:24px;flex-wrap:wrap">
        <div><div style="font-size:20px;font-weight:600;color:var(--text-primary)">{_esc(R.get("company_name") or ticker)}</div>
        <div style="font-size:13px;color:var(--text-muted);margin-top:3px">{_esc(ticker)} · {_esc(safe_get(info.get("sector"), "Sector not available"))} · {market_cap_label(info)}</div></div>
        <div style="display:flex;gap:34px;align-items:center">
        <div style="text-align:right"><div style="font-size:24px;font-weight:600;color:var(--text-primary)">₹{price:,.2f}</div><div class="{ui.tone(move)}" style="font-size:13px">{ui.pct(move, d=2)} last session</div></div>
        <div style="text-align:right"><div style="font-size:24px;font-weight:600;color:var(--text-primary)">{score}<span style="font-size:13px;color:var(--text-muted);font-weight:400"> / 100</span></div>{ui.tag(decision.title(), ui.SIGNAL_TONE.get(decision, ""))}</div>
        </div></div>''', unsafe_allow_html=True)
    g = lambda k: safe_get(info.get(k))
    pc = lambda v: ui.pct(v * 100, False) if v is not None else "—"
    from equitex.core import inr_short
    ui.kpis([("P/E", f"{g('trailingPE'):.1f}" if g("trailingPE") else "—", "", ""), ("ROE", pc(g("returnOnEquity")), "", ""),
             ("Debt / equity", f"{g('debtToEquity'):.0f}%" if g("debtToEquity") is not None else "—", "", ""),
             ("Revenue growth", pc(g("revenueGrowth")), "Year on year", ""), ("Market cap", inr_short(g("marketCap")) if g("marketCap") else "—", "", ""),
             ("52-week range", f"{year.min():,.0f} – {year.max():,.0f}", "", "")])
    t = ui.tabs(["Chart", "Score", "Peers", "Dividends", "Levels", "News", "Summary"], "az_tabs")
    if t[0].open: render_chart_panel(R, ticker)
    if t[1].open: _report_score(R)
    if t[2].open: _report_peers(R, info)
    if t[3].open: _report_dividends(R.get("div_data"))
    if t[4].open: _report_levels(R, price)
    if t[5].open:
        heads = R.get("headlines", [])
        st.caption("Tone is judged from positive and negative words in each headline.")
        ui.rows([f"{headline_tag(h)}<b>{_esc(h)}</b>" for h in heads] or ["No recent headlines were found for this stock."])
    if t[6].open:
        text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", _esc(R.get("commentary") or "Not available.")).replace(chr(10) * 2, "<br><br>")
        st.markdown(f'<div class="info-block" style="font-size:14px;max-width:78ch;line-height:1.7">{text}</div>', unsafe_allow_html=True)
        if g("longBusinessSummary"):
            ui.section("About the company")
            st.markdown(f'<div style="font-size:14px;max-width:78ch;line-height:1.7;color:var(--text-secondary)">{_esc(g("longBusinessSummary")[:2000])}</div>', unsafe_allow_html=True)


def _report_score(R):
    parts = [("Price trend", R["tech_s"] / 5 * 20, 20), ("Fundamentals", R["fund_s"] / 5 * 25, 25), ("Promoter holding", R["prom_s"], 15),
             ("Institutional holding", R["fii_s"], 15), ("Against peers", R["peer_s"], 15), ("Price history", R["hist_s"], 10)]
    left, right = st.columns([1, 1.4])
    with left:
        ui.section("Where the score comes from")
        ui.bars([(n, v / m, f"{v:.0f} / {m}") for n, v, m in parts], scale=1)
        st.caption(f"Promoters {R['promoter_pct']:.1f}% · Institutions {R['inst_pct']:.1f}%" if R.get("promoter_pct") else "Promoter holding was not available.")
    with right:
        ui.section("What helped and what hurt")
        good = R["tech_r"] + R["fund_r"] + R["peer_r"] + R["hist_r"]
        bad = R["tech_w"] + R["fund_w"] + R["peer_w"] + R["hist_w"]
        ui.rows([f'<span class="up">+</span><span>{_esc(x)}</span>' for x in good] + [f'<span class="down">−</span><span>{_esc(x)}</span>' for x in bad])


def _report_peers(R, info):
    peers = R.get("peer_details", [])
    if not peers:
        ui.empty("No peers to compare", "This company's sector isn't in the comparison list."); return
    scr, m = R.get("screener", {}), lambda v: v * 100 if v is not None else None
    me = {"Company": f"{R.get('company_name')} (this stock)", "P/E": scr.get("pe") or safe_get(info.get("trailingPE")),
          "ROE": m(scr.get("roe") if scr.get("roe") is not None else safe_get(info.get("returnOnEquity"))),
          "Revenue growth": m(safe_get(info.get("revenueGrowth"))), "1-year return": m(safe_get(info.get("52WeekChange")))}
    ui.table([me] + [{"Company": p["name"], "P/E": p["pe"], "ROE": m(p["roe"]), "Revenue growth": m(p["sg"]), "1-year return": m(p["r1y"])} for p in peers],
             {"P/E": "x", "ROE": "pct", "Revenue growth": "change", "1-year return": "change"}, key="peer_table")
    ui.rows([_esc(x) for x in R["peer_r"] + R["peer_w"]] or ["Not enough data for a comparison."])


def _report_dividends(d):
    if not d or not d["history"]:
        ui.empty("No dividends", "No dividend was found for this stock in the last three years."); return
    ui.kpis([("Yield", ui.pct(d["yield_pct"], False, 2) if d["yield_pct"] else "—", "", ""),
             ("Last dividend", f"₹{d['last_dividend']:,.2f}" if d["last_dividend"] else "—", "Per share", ""),
             ("Annual rate", f"₹{d['forward_annual']:,.2f}" if d["forward_annual"] else "—", "Per share", ""),
             ("Record", d["consistency_label"], "Last three full years", "")])
    ui.section("Dividend per share by year")
    years = sorted(d["history"])
    fig = go.Figure(go.Bar(x=[str(y) for y in years], y=[d["history"][y] for y in years], marker_color=ui.SERIES[0], width=.4,
                           text=[f"₹{d['history'][y]:,.2f}" for y in years], textposition="outside", cliponaxis=False,
                           hovertemplate="₹%{y:,.2f}<extra></extra>"))
    ui.plot(fig, height=260, legend=False, key="div_chart")


def _report_levels(R, price):
    bp = R["bp"]
    far = lambda v: (v / price - 1) * 100
    ui.table([{"Level": n, "Price": v, "From today": far(v), "How it is set": h} for n, v, h in (
        ("Resistance", bp["resistance"], "Highest price in 60 sessions"), ("Current price", bp["current"], "Last close"),
        ("Support", bp["support"], "Lowest price in 60 sessions"), ("Strong support", bp["strong_support"], "Lowest price in 120 sessions"),
        ("Stop loss", bp["stop_loss"], f"Two average daily ranges (₹{bp['atr']:,.2f} each) below the price"))],
        {"Price": "price", "From today": "change"}, key="level_table")
    ui.kpis([("Illustrative growth rate", f"{R['cagr']}% a year", "Rule of thumb from valuation, returns and trend", ""),
             ("Price in 3 years at that rate", f"₹{R['proj_3y']:,.0f}", "An illustration, not a forecast", "")])


def page_compare():
    portfolios = [pf for pf in st.session_state.get("portfolios", []) if pf.get("stocks")]
    if len(portfolios) < 2:
        ui.empty("Nothing to compare yet", "Add a second portfolio with holdings to see them side by side."); return
    rows = []
    for pf in portfolios:
        inv, val, pnl, p, _ = portfolio_totals(pf["stocks"])
        good = [r for r in pf.get("results", []) if not r.get("error")]
        roes = [r["roe"] for r in good if r.get("roe")]
        top = max(pf["stocks"], key=holding_value)
        rows.append({"Portfolio": pf["name"], "Holder": pf.get("holder", ""), "Holdings": len(pf["stocks"]), "Invested": inv, "Value": val, "P&L": pnl,
                     "P&L %": p, "Largest holding": top["name"], "Its weight": holding_value(top) / val * 100 if val else None,
                     "Avg score": avg_score_of(good), "Avg ROE": np.mean(roes) * 100 if roes else None})
    ui.table(rows, {"Holdings": "int", "Invested": "money", "Value": "money", "P&L": "gain", "P&L %": "change", "Its weight": "pct", "Avg score": "int", "Avg ROE": "pct"}, key="cmp_table")
    ui.section("Return on cost")
    fig = go.Figure(go.Bar(y=[r["Portfolio"] for r in rows], x=[r["P&L %"] for r in rows], orientation="h", width=.45,
                           marker_color=[ui.UP if r["P&L %"] >= 0 else ui.DOWN for r in rows], text=[ui.pct(r["P&L %"]) for r in rows],
                           textposition="outside", cliponaxis=False, hovertemplate="%{x:.1f}%<extra></extra>"))
    span = max(abs(r["P&L %"]) for r in rows) or 1
    low = min(r["P&L %"] for r in rows)
    fig.update_xaxes(visible=False, range=[-span * 1.25 if low < 0 else 0, span * 1.25])
    fig.update_yaxes(showgrid=False)
    ui.plot(fig, height=40 + 44 * len(rows), legend=False, key="cmp_chart")
    ui.section("All holdings")
    ui.table(holding_rows(portfolios, True), HOLDING_KINDS, key="cmp_all")


# ═══════════════════════════════════════════════════════════════════
# PAGE: DASHBOARD — unified overview of everything
# ═══════════════════════════════════════════════════════════════════
def page_dashboard():
    from equitex.core import ASSET_GROUPS, asset_group
    from equitex.finance import _budget_summary, current_funds, current_month_key, get_month_budget, get_profile, net_worth_summary
    portfolios = st.session_state.get("portfolios", [])
    stocks = [s for pf in portfolios for s in pf.get("stocks", [])]
    profile = get_profile()
    nw, funds = net_worth_summary(profile), current_funds(profile)

    head, btn = st.columns([5, 1.2], vertical_alignment="center")
    with head: ui.page_header("Dashboard", f"{datetime.now():%d %B %Y} · {prices_as_of(stocks)}")
    with btn: refresh_prices_button(stocks, "refresh_all")

    groups = dict.fromkeys(ASSET_GROUPS, 0.0)
    for a in nw["assets"]:
        groups[asset_group(a.get("type"))] += num(a.get("value"))
    ui.hero("Family net worth", ui.short(nw["net"]), f"Assets {ui.short(nw['gross'])} · Loans {ui.short(nw['loans'])}",
            [(g, v, ui.SERIES[i]) for i, (g, v) in enumerate(groups.items()) if v > 0])

    inv, val, pnl, pnl_pct, unpriced = portfolio_totals(stocks)
    day, day_pct = day_change(stocks)
    mf_inv = sum(num(f.get("invested")) for f in funds)
    income, spent, saved, surplus, _, _ = _budget_summary(get_month_budget(current_month_key()))
    ui.kpis([
        ("Stocks", ui.short(val), f"Invested {ui.short(inv)}", ""),
        ("Stock P&L", ui.short(pnl, True), f"{ui.pct(pnl_pct)} overall", ui.tone(pnl)),
        ("Last session", ui.short(day, True) if day is not None else "—", ui.pct(day_pct) if day is not None else "Refresh prices to see this", ui.tone(day)),
        ("Mutual funds", ui.short(nw["mf"]), f"{ui.pct((nw['mf'] / mf_inv - 1) * 100)} on cost" if mf_inv else "None added", ""),
        ("Monthly SIP", ui.short(sum(num(f.get("sip")) for f in funds)), "", ""),
        ("Left this month", ui.short(surplus) if income else "—", f"Income {ui.short(income)}" if income else "No budget entered", ui.tone(surplus) if surplus < 0 else ""),
    ])
    unpriced_note(unpriced)

    left, right = st.columns([2.3, 1])
    with left:
        ui.section("Holdings", f"{len(stocks)} stocks in {len(portfolios)} portfolio{'s' if len(portfolios) != 1 else ''}")
        if stocks:
            keep = ("Company", "Portfolio", "Price", "Day", "Value", "Weight", "P&L", "P&L %")      # full detail is on the Portfolio page
            ui.table([{k: r[k] for k in keep if k in r} for r in holding_rows(portfolios, len(portfolios) > 1)], HOLDING_KINDS, key="dash_holdings", max_rows=12)
        else:
            ui.empty("No stocks yet", "Import your broker's holdings file to start.")
            if st.button("Add portfolio", key="dash_add", type="primary"):
                st.session_state.show_add_portfolio = True
                st.rerun()
    with right:
        ui.section("Needs attention")
        notes = []
        for s_ in stocks:
            w = holding_value(s_) / val * 100 if val else 0
            if w > 20 and len(stocks) > 1: notes.append(f"<span><b>{_esc(s_['name'])}</b> is {w:.0f}% of your stocks</span>")
        doubtful = sum(1 for s_ in stocks if s_.get("ticker_check"))
        if doubtful: notes.append(f"<span><b>{doubtful} ticker{'s' if doubtful > 1 else ''}</b> to confirm on the Portfolio page</span>")
        emi = sum(num(l.get("emi")) for l in profile.get("loan_list", []))
        if income and emi / income > .4: notes.append(f"<span><b>EMIs</b> take {emi / income * 100:.0f}% of this month's income</span>")
        if income and surplus < 0: notes.append("<span><b>This month's budget</b> is more than your income</span>")
        if not profile.get("self_name"): notes.append("<span><b>Your profile</b> isn't filled in yet. See Wealth, Profile</span>")
        ui.rows(notes[:6] or ["Nothing right now."])
        if income:
            ui.section("This month")
            ui.bars([("Spent", spent, ui.short(spent)), ("Saved", saved, ui.short(saved)), ("Left", max(0, surplus), ui.short(surplus))], scale=income)


def page_settings():
    ui.page_header("Settings", "Backup, restore and data")
    ui.section("Backup and restore")
    st.caption("A backup holds your portfolios, wealth profile, budgets and mutual funds. Keep one in a safe place: there is no password recovery.")
    from equitex.store import check_backup, export_full_backup, restore_full_backup
    bcol1, bcol2 = st.columns(2)
    with bcol1:
        backup = export_full_backup()
        if backup is None:
            st.error("A backup can't be made right now because your data couldn't be read.")
        else:
            st.download_button("Download backup", data=backup,
                file_name=f"equitex_backup_{datetime.now().strftime('%Y%m%d')}.json",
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

    ui.section("File formats for importing")
    ui.format_downloads((*STOCK_FORMATS, "mf"), "set", "Every file this app can import. Each one has a sheet to fill in and a guide with an example.")

    ui.section("Delete all data")
    st.caption("Removes every portfolio, your wealth profile, budgets and mutual funds. Your login stays. This can't be undone.")
    sure = st.checkbox("I understand that this can't be undone", key="confirm_delete_all")
    if st.button("Delete everything", key="delete_all_btn", icon=":material/delete:", disabled=not sure):
        from equitex.store import delete_all_data
        if delete_all_data():
            notify("Some data could not be deleted. Please try again.", "error")
        else:
            notify("Everything was deleted.", "success")
        st.rerun()


# ═══════════════════════════════════════════════════════════════════
# PAGE: PORTFOLIO — Stocks + MF in one place
# ═══════════════════════════════════════════════════════════════════
def page_portfolio():
    if "_pf_tab" in st.session_state:
        st.session_state.pf_tabs = st.session_state.pop("_pf_tab")
    t = ui.tabs(["Stocks", "Mutual funds", "Analyzer", "Compare"], "pf_tabs")
    def run(fn, label):
        try:
            fn()
        except Exception:
            _report_error(label)
    if t[0].open: run(page_overview, "Stocks")
    if t[1].open:
        if _MF_AVAILABLE: run(page_mf_portfolio, "Mutual funds")
        else: st.warning("The mutual fund module is currently unavailable.")
    if t[2].open: run(page_analyzer, "Analyzer")
    if t[3].open: run(page_compare, "Compare")


# ═══════════════════════════════════════════════════════════════════
# PAGE: WEALTH — Assets, EPF, NPS, Gold, Property, FDs, Loans, Goals, Projections
# ═══════════════════════════════════════════════════════════════════
def page_wealth():
    """Wealth: Overview, Profile, Assets, Liabilities, Goals, Projections."""
    from equitex.finance import (
        get_profile, render_overview_section, render_profile_section,
        render_assets_section, render_liabilities_section,
        render_goals_section, render_projections_section,
        render_template_import_inner, render_wealth_holdings_section
    )

    p = get_profile()

    eyebrow = "Family"
    if p.get("self_name"):
        eyebrow = str(p.get('self_name'))
        if p.get("include_spouse") and p.get("spouse_name"):
            eyebrow += f" + {p.get('spouse_name')}"
    ui.page_header("Wealth", eyebrow if p.get("self_name") else "")

    wtabs = ui.tabs(["Overview", "Assets", "Liabilities", "Goals", "Projections", "Profile"], "w_tabs")
    if wtabs[0].open:
        render_overview_section()
    if wtabs[5].open:
        render_profile_section()
        render_template_import_inner()
        st.caption("For a full backup of portfolios, wealth profile and mutual funds together, use Settings.")
    if wtabs[1].open:
        render_assets_section()
        render_wealth_holdings_section()
    if wtabs[2].open:
        render_liabilities_section()
    if wtabs[3].open:
        render_goals_section()
    if wtabs[4].open:
        render_projections_section()


# ═══════════════════════════════════════════════════════════════════
# PAGE: BUDGET — Monthly budget + Family dashboard
# ═══════════════════════════════════════════════════════════════════
def page_budget_tab():
    """Monthly budget & family financial dashboard."""
    ui.page_header("Budget", "What comes in, what goes out, and who pays")

    from equitex.finance import (
        render_budget_section, render_family_dashboard
    )

    btabs = ui.tabs(["Monthly budget", "Family"], "b_tabs")
    if btabs[0].open: render_budget_section()
    if btabs[1].open: render_family_dashboard()


# ═══════════════════════════════════════════════════════════════════
# PAGE: AI ADVISOR — analyse stocks, MF, wealth, or all
# ═══════════════════════════════════════════════════════════════════
def page_ai_advisor():
    """AI advisor with context selector — stocks, MF, wealth, or full picture."""
    ui.page_header("AI Advisor", "Llama 3.3 through Groq, using only the data you choose")

    # ── Context selector ──────────────────────────────────────
    context_opts = {
        "Stocks":   "stocks",
        "Mutual funds":       "mf",
        "Wealth and loans":    "wealth",
        "Budget":  "budget",
        "Everything": "all",
    }
    chosen_ctx = st.radio(
        "What should the AI look at?", list(context_opts.keys()),
        horizontal=True, key="ai_context_sel"
    )

    from equitex.finance import render_ai_advisor_section
    render_ai_advisor_section(context_opts[chosen_ctx])


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────
# PORTFOLIO PERSISTENCE — per-user, via equitex.store (Supabase)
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
    from equitex.store import save_portfolios as _store_save
    data = _strip_for_storage(st.session_state.get("portfolios", []))
    return _store_save(data)

def render_storage_restore():
    """Load the logged-in user's portfolios on first run of the session."""
    if st.session_state.get("_restored"):
        return
    from equitex.store import get_portfolios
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
            from equitex.store import sign_out
            sign_out(); st.rerun()


def main():
    st.set_page_config(
        page_title="EQUITEX PRO · Indian Equity Intelligence",
        page_icon="",
        layout="wide",
        initial_sidebar_state="expanded"
    )
    from equitex.store import begin_run, ensure_loaded, render_flash, render_login_gate
    begin_run()
    if "_nav_to" in st.session_state:
        st.session_state.main_nav = st.session_state.pop("_nav_to")
    defaults = {
        "portfolios": [], "active_portfolio_idx": 0,
        "show_add_portfolio": False, "main_nav": NAV_LABELS[0],
        "values_hidden": True,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

    ui.inject()

    if not render_login_gate():
        return
    if not ensure_loaded():
        render_load_error()
        return

    render_storage_restore()
    if _FA_AVAILABLE:
        from equitex.finance import fa_load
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

        elif "Settings" in page:
            _safe_run(page_settings, "Settings")

    except Exception:
        _report_error("the app")

