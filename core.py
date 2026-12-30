"""EQUITEX core — pure calculation and validation helpers (no Streamlit, no network).

Everything that decides a money figure or whether data is safe to store lives here,
so it can be unit-tested and so every page uses the same rule.
"""
import datetime as _dt
import math
import re

# ── One BUY / HOLD / AVOID rule for the whole app ─────────────────
BUY_AT, HOLD_AT = 70, 50


def decision_for(score_100):
    return "BUY" if score_100 >= BUY_AT else ("HOLD" if score_100 >= HOLD_AT else "AVOID")


# ── Numbers ───────────────────────────────────────────────────────
def num(v, default=0.0):
    """Finite float from anything (strings with ₹ and commas included)."""
    if v is None or isinstance(v, bool):
        return default
    try:
        f = float(str(v).replace(",", "").replace("₹", "").strip())
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def clean_qty(q):
    """Keep fractional quantities; show whole ones without a trailing .0"""
    q = round(num(q), 6)
    return int(q) if q == int(q) else q


# ── Holdings ──────────────────────────────────────────────────────
def has_price(h):
    return num(h.get("market_value")) > 0 or num(h.get("ltp")) > 0 or num(h.get("cmp")) > 0


def holding_value(h):
    """Current value of a holding. A holding with no price counts at cost, so a
    failed price lookup can never look like a 100% loss."""
    mv = num(h.get("market_value"))
    if mv > 0:
        return mv
    price = num(h.get("ltp")) or num(h.get("cmp"))
    if price > 0:
        return price * num(h.get("qty"))
    return num(h.get("invested")) or num(h.get("buy_price")) * num(h.get("qty"))


def fund_value(f):
    return num(f.get("current_value")) or num(f.get("value")) or num(f.get("invested"))


# ── Loans ─────────────────────────────────────────────────────────
def loan_balance(loan, months_elapsed):
    """Outstanding balance after N months of EMIs, with interest."""
    bal, emi = num(loan.get("outstanding")), num(loan.get("emi"))
    n = months_elapsed
    if num(loan.get("months")) > 0:
        n = min(n, num(loan.get("months")))
    if bal <= 0 or n <= 0 or emi <= 0:
        return max(0.0, bal)
    r = num(loan.get("rate")) / 1200
    if r == 0:
        return max(0.0, bal - emi * n)
    g = (1 + r) ** n
    return max(0.0, bal * g - emi * (g - 1) / r)


# ── Returns ───────────────────────────────────────────────────────
def to_date(v):
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y"):
        try:
            return _dt.datetime.strptime(str(v).strip(), fmt).date()
        except ValueError:
            pass
    return None


def month_year_to_iso(text):
    """'01/2021' → '2021-01-01'; anything else → ''"""
    m = re.fullmatch(r"\s*(\d{1,2})\s*/\s*(\d{4})\s*", str(text or ""))
    if not m:
        return ""
    try:
        return _dt.date(int(m.group(2)), int(m.group(1)), 1).isoformat()
    except ValueError:
        return ""


def xirr(flows):
    """Annualised % return of dated cash flows (money in is negative).
    None when it cannot be computed."""
    flows = [(to_date(d), num(a)) for d, a in flows]
    flows = [(d, a) for d, a in flows if d and a]
    if not flows or not (any(a > 0 for _, a in flows) and any(a < 0 for _, a in flows)):
        return None
    t0 = min(d for d, _ in flows)
    if max(d for d, _ in flows) == t0:
        return None
    pts = [((d - t0).days / 365.0, a) for d, a in flows]

    def npv(r):
        return sum(a / (1 + r) ** t for t, a in pts)
    lo, hi = -0.99, 10.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2 * 100


def fund_xirr(f, today=None):
    """(xirr %, basis). basis: 'transactions' (exact), 'estimate' (from the start
    date and SIP amount), or None when no dates are known."""
    today = today or _dt.date.today()
    cur, inv, sip = fund_value(f), num(f.get("invested")), num(f.get("sip"))
    if f.get("flows"):
        r = xirr([tuple(x) for x in f["flows"]] + [(today, cur)])
        if r is not None:
            return r, "transactions"
    since = to_date(f.get("since_date")) if f.get("since_date") else None
    if not since or inv <= 0 or cur <= 0 or (today - since).days < 30:
        return None, None
    flows, left = [], inv
    if sip > 0:
        d = since
        while d <= today and left > 0:
            amt = min(sip, left)
            flows.append((d, -amt))
            left -= amt
            y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
            d = _dt.date(y, m, 1)
    if left > 0:                                   # not explained by the SIP → lump sum
        flows.append((since, -left))
    return xirr(flows + [(today, cur)]), "estimate"


# ── Mutual fund plan matching ─────────────────────────────────────
def plan_of(name):
    """(is_direct, is_payout) — two funds only match if both agree."""
    n = " " + re.sub(r"[^a-z0-9]+", " ", str(name).lower()) + " "
    direct = " direct " in n
    payout = any(w in n for w in (" idcw ", " dividend ", " payout ", " div "))
    return direct, payout


_FUND_NOISE = {"fund", "plan", "option", "growth", "direct", "regular", "scheme", "the",
               "gr", "dir", "reg", "erstwhile", "formerly", "known", "as"}


def fund_words(name):
    words = re.sub(r"[^a-z0-9]+", " ", str(name).lower()).split()
    return {w for w in words if w not in _FUND_NOISE and len(w) > 1}


# ── Validation of stored / restored data ──────────────────────────
_NUM_STOCK = ("qty", "buy_price", "invested", "market_value", "pnl_broker", "ltp")
_LISTS = {
    "loan_list": ("outstanding", "emi", "rate", "months"),
    "goal_list": ("target", "saved", "years"),
    "fd_list": ("amount", "rate", "months"),
    "gold_list": ("grams", "rate", "invested"),
    "re_list": ("purchased", "current", "rent", "loan"),
    "ins_list": ("cover", "premium", "maturity", "monthly_payout"),
    "mf_list": ("invested", "value", "sip"),
    "asset_registry": ("value", "invested", "monthly"),
}
_NUM_PROFILE = ("self_monthly_inc", "self_bonus", "spouse_monthly_inc", "spouse_bonus", "epf_balance",
                "epf_monthly", "epf_employer", "spouse_epf", "nps_balance", "nps_monthly",
                "spouse_nps", "gold_value", "self_age", "self_retire")
_SECTIONS = ("income", "fixed", "variable", "savings")


def _dicts(v, where, problems):
    if v is None:
        return []
    if not isinstance(v, list):
        problems.append(f"{where} is not a list")
        return []
    good = [x for x in v if isinstance(x, dict)]
    if len(good) != len(v):
        problems.append(f"{where} contains invalid rows")
    return good


def clean_portfolios(v):
    """(clean list, problems). The clean list is always safe to render."""
    problems, out = [], []
    for i, pf in enumerate(_dicts(v, "portfolios", problems), 1):
        stocks = []
        for s in _dicts(pf.get("stocks"), f"portfolio {i} stocks", problems):
            if not s.get("ticker"):
                problems.append(f"portfolio {i} has a stock without a ticker")
                continue
            s = {**s, "ticker": str(s["ticker"]), "name": str(s.get("name") or s["ticker"])}
            for k in _NUM_STOCK:
                s[k] = num(s.get(k))
            s["qty"] = clean_qty(s["qty"])
            stocks.append(s)
        color = str(pf.get("color") or "")
        out.append({**pf, "name": str(pf.get("name") or "Portfolio"),
                    "holder": str(pf.get("holder") or ""),
                    "color": color if re.fullmatch(r"#[0-9a-fA-F]{3,8}", color) else "#0090ff",
                    "stocks": stocks, "results": [], "analyzed": False,
                    "pnl_pct": num(pf.get("pnl_pct"))})
    return out, problems


def clean_profile(v):
    problems = []
    if not isinstance(v, dict):
        return {}, ["profile is not an object"]
    p = dict(v)
    for key, nums in _LISTS.items():
        if key in p:
            p[key] = [{**row, **{k: num(row[k]) for k in nums if k in row}}
                      for row in _dicts(p[key], key, problems)]
    for row in p.get("loan_list", []):
        row.setdefault("outstanding", 0); row.setdefault("emi", 0)
    for row in p.get("fd_list", []):
        row.setdefault("amount", 0)
    for row in p.get("ins_list", []):
        row.setdefault("premium", 0); row.setdefault("type", "Other")
    for row in p.get("goal_list", []):
        row["name"] = str(row.get("name") or row.get("type") or "Goal")
        row["type"] = str(row.get("type") or "Other")
    for k in _NUM_PROFILE:
        if k in p:
            f = num(p[k])
            p[k] = int(f) if f == int(f) else f
    for k in ("expenses", "custom_rates"):
        if k in p:
            if isinstance(p[k], dict):
                p[k] = {str(a): num(b) for a, b in p[k].items()}
            else:
                problems.append(f"{k} is not an object"); p.pop(k)
    if "monthly_budgets" in p:
        src, months = p["monthly_budgets"], {}
        if not isinstance(src, dict):
            problems.append("monthly_budgets is not an object"); src = {}
        for mk, b in src.items():
            if not isinstance(b, dict) or not re.fullmatch(r"\d{4}-\d{2}", str(mk)):
                problems.append(f"budget {mk} is invalid"); continue
            months[mk] = {s: [{**e, "amount": num(e.get("amount"))}
                              for e in _dicts(b.get(s), f"budget {mk} {s}", problems)] for s in _SECTIONS}
        p["monthly_budgets"] = months
    return p, problems


_NUM_FUND = ("units", "avg_nav", "invested", "current_value", "latest_nav", "sip", "pnl")


def clean_mf_store(v):
    problems = []
    if not isinstance(v, dict):
        return {}, ["mutual funds is not an object"]
    s = dict(v)

    def funds(rows, where):
        return [{**f, "name": str(f.get("name") or "Fund"), **{k: num(f[k]) for k in _NUM_FUND if k in f}}
                for f in _dicts(rows, where, problems)]
    if "funds" in s:
        s["funds"] = funds(s["funds"], "funds")
    if "accounts" in s:
        src = s["accounts"]
        if not isinstance(src, dict):
            problems.append("mutual fund accounts is not an object"); src = {}
        s["accounts"] = {}
        for aid, acc in src.items():
            if not isinstance(acc, dict):
                problems.append(f"account {aid} is invalid"); continue
            s["accounts"][aid] = {**acc, "name": str(acc.get("name") or aid),
                                  "funds": funds(acc.get("funds"), f"account {aid} funds")}
    return s, problems


# ── Money display (Indian grouping) ───────────────────────────────
def inr(v, signed=False, decimals=0):
    """1234567 → ₹12,34,567"""
    v = round(num(v), decimals)
    sign = "−" if v < 0 else ("+" if signed and v > 0 else "")
    whole, _, frac = f"{abs(v):.{decimals}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        head, tail = head[:-2], head[-2:] + "," + tail
    return f"{sign}₹{tail}" + (f".{frac}" if frac else "")


def inr_short(v, signed=False):
    """Compact: ₹6.02 L, ₹1.35 Cr; exact below one lakh."""
    v = num(v)
    sign = "−" if v < 0 else ("+" if signed and v > 0 else "")
    a = abs(v)
    if a >= 1e7:
        return f"{sign}₹{a / 1e7:,.2f} Cr"
    if a >= 1e5:
        return f"{sign}₹{a / 1e5:.2f} L"
    return inr(v, signed)


ASSET_GROUPS = ("Stocks", "Mutual funds", "Retirement", "Gold", "Property", "Cash & other")


def asset_group(asset_type):
    t = str(asset_type).lower()
    for words, g in ((("stock",), 0), (("mutual",), 1), (("epf", "ppf", "nps"), 2), (("gold",), 3), (("real",), 4)):
        if any(w in t for w in words):
            return ASSET_GROUPS[g]
    return ASSET_GROUPS[5]


# ── Downloadable import formats ───────────────────────────────────
# Each has the exact headers its importer looks for. The first sheet is left empty, so
# uploading an unedited file can never import example holdings.
IMPORT_FORMATS = {
    "zerodha": {
        "label": "Zerodha", "file": "Zerodha_holdings_format.xlsx", "sheet": "Equity",
        "where": "Zerodha Console, Portfolio, Holdings, then download as Excel. Upload that file unchanged.",
        "columns": [("Symbol", "Needed. NSE symbol", "INFY"), ("ISIN", "Needed. 12 characters", "INE009A01021"), ("Sector", "Optional", "IT"),
                    ("Quantity Available", "Needed", 10), ("Average Price", "Needed. Your average buy price", 1400.5),
                    ("Previous Closing Price", "Optional", 1520)]},
    "angel": {
        "label": "Angel One", "file": "Angel_One_holdings_format.xlsx", "sheet": "Holdings",
        "where": "Angel One, Portfolio, then download the Equity Holdings statement. Upload that file unchanged.",
        "columns": [("Company Name", "Needed", "Infosys Ltd"), ("ISIN", "Needed. 12 characters", "INE009A01021"), ("Sector", "Optional", "IT"),
                    ("Total Quantity", "Needed", 10), ("Avg Trading Price", "Needed. Your average buy price", 1400.5), ("LTP", "Optional. Latest price", 1520)]},
    "generic": {
        "label": "Any other broker", "file": "Stock_holdings_format.xlsx", "sheet": "Stocks",
        "where": "For any other broker: copy your holdings into this file, one stock per row.",
        "columns": [("Stock Name", "Needed. Company name or NSE symbol", "Infosys"), ("ISIN", "Recommended. Makes sure the right company is matched", "INE009A01021"),
                    ("Total Qty", "Needed. Fractions are fine", 10), ("Avg Price", "Needed. Your average buy price", 1400.5), ("LTP", "Optional. Latest price", 1520)]},
    "mf": {
        "label": "Mutual funds", "file": "Mutual_fund_holdings_format.xlsx", "sheet": "Funds",
        "where": "If you don't have a CAS PDF: copy your funds into this file, one folio per row.",
        "columns": [("Scheme Name", "Needed. Full name, including Direct or Regular and Growth or IDCW", "Example Index Fund - Direct Plan - Growth"),
                    ("ISIN", "Recommended. Makes sure the right plan is matched", "INF000000001"), ("Folio No.", "Optional", "12345678"),
                    ("Closing Bal (Units)", "Needed. Units you hold", 150.25), ("NAV", "Optional. NAV on the statement date", 165.2),
                    ("Cumulative Amount Invested", "Needed", 20000), ("Valuation", "Optional. Value on the statement date", 24821.3)]},
}


def format_workbook(kind):
    """The .xlsx for one import format: an empty sheet to fill in, and a guide."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    f = IMPORT_FORMATS[kind]
    head, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
    wb = Workbook()
    ws = wb.active
    ws.title = f["sheet"]
    guide = wb.create_sheet("How to fill")
    guide.append(["Column", "What to enter", "Example"])
    for i, (name, note, example) in enumerate(f["columns"], 1):
        ws.cell(1, i, name)
        ws.column_dimensions[get_column_letter(i)].width = 46 if name == "Scheme Name" else max(16, len(name) + 4)
        guide.append([name, note, example])
    guide.append([])
    guide.append(["Where to get it", f["where"]])
    guide.append(["Remember", f"Type into the '{f['sheet']}' sheet and keep the column names as they are."])
    for sheet in (ws, guide):
        for c in sheet[1]:
            c.font, c.fill = head, fill
        sheet.freeze_panes = "A2"
    for col, width in zip("ABC", (28, 70, 46)):
        guide.column_dimensions[col].width = width
    for row in guide.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top", horizontal="left")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ── Importing into a portfolio that already has holdings ──────────
def _same_stock(a, b):
    ia, ib = str(a.get("isin") or "").upper(), str(b.get("isin") or "").upper()
    if ia and ib:
        return ia == ib
    return a.get("ticker") == b.get("ticker") or str(a.get("name", "")).strip().lower() == str(b.get("name", "")).strip().lower()


def merge_holdings(old, new, replace=True):
    """Bring a holdings file into a portfolio. Returns (holdings, summary).

    replace=True: the file is the full truth; anything not in it is dropped.
    replace=False: stocks in the file replace their old rows (duplicates included);
    all other holdings stay.
    Tickers the user confirmed by hand are kept either way."""
    rows = []
    for n in new:
        before = [o for o in old if _same_stock(o, n)]
        n = dict(n)
        fixed = next((o for o in before if o.get("ticker_check") is False), None)
        if fixed and n.get("ticker_check"):
            n.update(ticker=fixed["ticker"], ticker_check=False)
        rows.append(n)
    gone = [o for o in old if not any(_same_stock(o, n) for n in new)]
    added = sum(1 for n in new if not any(_same_stock(o, n) for o in old))
    summary = {"added": added, "updated": len(new) - added, "not_in_file": list(dict.fromkeys(o.get("name", "") for o in gone))}
    return (rows if replace else gone + rows), summary
