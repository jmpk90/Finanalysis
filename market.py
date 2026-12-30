"""Market reference data: Nifty 50 and the gold price. Failures are not cached."""
import logging

import pandas as pd
import streamlit as st
import yfinance as yf

_log = logging.getLogger("equitex.market")
NIFTY = "^NSEI"
GOLD_IMPORT_DUTY = 0.15          # India, since 13 May 2026 (10% customs + 5% AIDC). Change it here if the government does.
GRAMS_PER_OUNCE = 31.1035


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _closes(ticker, period):
    # auto_adjust off: prices without dividends, so stocks and the index are compared alike
    s = yf.Ticker(ticker).history(period=period, auto_adjust=False)["Close"].dropna()
    if s.empty:
        raise LookupError(ticker)
    s.index = pd.to_datetime([d.date() for d in s.index])
    return s[~s.index.duplicated(keep="last")]


def closes(ticker, period="1y"):
    """Daily closing prices, or None when unavailable."""
    try:
        return _closes(ticker, period)
    except Exception:
        _log.warning("No history for %s", ticker, exc_info=True)
        return None


def gold_per_gram():
    """Estimated 24K price in ₹ per gram with import duty, before GST; None when unavailable."""
    usd, inr = closes("GC=F", "5d"), closes("INR=X", "5d")
    if usd is None or inr is None:
        return None
    return float(usd.iloc[-1]) / GRAMS_PER_OUNCE * float(inr.iloc[-1]) * (1 + GOLD_IMPORT_DUTY)


def basket_vs_nifty(holdings):
    """(DataFrame of two lines starting at 100, share of value covered, names left out).

    holdings: [(name, ticker, qty, value)]. Shows how TODAY's holdings moved over the past
    year; it says nothing about when they were bought."""
    index = closes(NIFTY)
    if index is None:
        return None, 0, []
    total, basket, covered, left_out = sum(h[3] for h in holdings) or 1, None, 0, []
    for name, ticker, qty, value in holdings:
        s = closes(ticker)
        if s is None or s.index[0] > index.index[0] + pd.Timedelta(days=10):      # listed or priced for less than the year
            left_out.append(name); continue
        s = s.reindex(index.index).ffill().bfill() * qty
        basket = s if basket is None else basket + s
        covered += value
    if basket is None:
        return None, 0, left_out
    return pd.DataFrame({"Your stocks": basket / basket.iloc[0] * 100, "Nifty 50": index / index.iloc[0] * 100}), covered / total, left_out


def same_money_in_nifty(flows):
    """What dated investments [(date, amount)], money in negative, would be worth in the Nifty 50 today."""
    s = closes(NIFTY, "10y")
    if s is None or not flows:
        return None
    units = 0.0
    for d, amount in flows:
        d = pd.Timestamp(d)
        if d < s.index[0] - pd.Timedelta(days=7):
            return None                            # older than the index data
        after = s[s.index >= d]
        units += -amount / float(after.iloc[0] if len(after) else s.iloc[-1])
    return units * float(s.iloc[-1])
