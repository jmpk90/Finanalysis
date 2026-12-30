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
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d/%m/%y", "%d-%m-%y", "%d-%b-%y", "%b-%y", "%b-%Y", "%b %Y", "%m/%Y"):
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


def fund_flows(f, today=None):
    """(dated cash flows with money in negative, basis). basis: 'transactions' (exact),
    'estimate' (from the start date and SIP amount), or None when no dates are known."""
    today = today or _dt.date.today()
    if f.get("flows"):
        flows = [(to_date(d), num(a)) for d, a in f["flows"]]
        if all(d for d, _ in flows): return flows, "transactions"
    inv, sip = num(f.get("invested")), num(f.get("sip"))
    since = to_date(f.get("since_date")) if f.get("since_date") else None
    if not since or inv <= 0 or fund_value(f) <= 0 or (today - since).days < 30:
        return [], None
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
    return flows, "estimate"


def fund_xirr(f, today=None):
    """(xirr %, basis), see fund_flows."""
    today = today or _dt.date.today()
    flows, basis = fund_flows(f, today)
    r = xirr(flows + [(today, fund_value(f))]) if flows else None
    if r is None and basis == "transactions":
        return fund_xirr({**f, "flows": []}, today)
    return (r, basis) if flows else (None, None)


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
    "rd_list": ("monthly", "rate", "months", "paid"),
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
    if "members" in p:
        p["members"] = [{**m, "name": str(m.get("name") or "").strip()} for m in _dicts(p["members"], "members", problems) if str(m.get("name") or "").strip()]
    if "nw_history" in p:
        h = p["nw_history"] if isinstance(p["nw_history"], dict) else {}
        p["nw_history"] = {str(d): num(v) for d, v in h.items() if to_date(d)}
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


ASSET_GROUPS = ("Stocks", "Mutual funds", "EPF, PPF, NPS", "Gold", "Property", "FD & RD", "Cash & other")


def asset_group(asset_type):
    t = str(asset_type).lower()
    for words, g in ((("stock",), 0), (("mutual",), 1), (("epf", "ppf", "nps"), 2), (("gold",), 3), (("real",), 4), (("fd", "deposit"), 5)):
        if any(w in t for w in words):
            return ASSET_GROUPS[g]
    return ASSET_GROUPS[6]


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
BROKER_NAMES = ["Zerodha", "Angel One", "Other broker"]

def _same_stock(a, b):
    ia, ib = str(a.get("isin") or "").upper(), str(b.get("isin") or "").upper()
    if ia and ib:
        return ia == ib
    return a.get("ticker") == b.get("ticker") or str(a.get("name", "")).strip().lower() == str(b.get("name", "")).strip().lower()


def merge_holdings(old, new, broker):
    """Bring one broker's file into a portfolio. Returns (holdings, summary).

    The file is the full truth for that broker: its old rows are replaced. Other brokers'
    rows are untouched. Rows from before brokers were recorded are replaced when the
    stock is in the file and kept (and reported) when it isn't.
    Tickers the user confirmed by hand are kept."""
    rows = []
    for n in new:
        n = {**n, "broker": broker}
        fixed = next((o for o in old if _same_stock(o, n) and o.get("ticker_check") is False), None)
        if fixed and n.get("ticker_check"):
            n.update(ticker=fixed["ticker"], ticker_check=False)
        prior = next((o for o in old if o.get("ticker") == n.get("ticker") and num(o.get("ltp"))), None)
        if prior and not num(n.get("ltp")):        # keep the last known price until a new one arrives
            n.update({k: prior[k] for k in ("ltp", "prev_close", "priced_at") if k in prior}, market_value=round(num(n.get("qty")) * num(prior["ltp"]), 2))
        rows.append(n)
    in_file = lambda o: any(_same_stock(o, n) for n in new)
    others = [o for o in old if o.get("broker") and o["broker"] != broker]
    unknown = [o for o in old if not o.get("broker") and not in_file(o)]
    before = [o for o in old if o.get("broker") in (None, "", broker)]
    added = sum(1 for n in new if not any(_same_stock(o, n) for o in before))
    names = lambda xs: list(dict.fromkeys(o.get("name", "") for o in xs))
    return others + unknown + rows, {"added": added, "updated": len(new) - added, "unknown": names(unknown),
                                     "removed": names(o for o in old if o.get("broker") == broker and not in_file(o))}


# ── Deposits (FD and RD) ──────────────────────────────────────────
# Indian banks compound quarterly; interest is taken as paid at maturity. Figures are
# estimates: the bank's own receipt is final. Without a rate, only the money put in counts.
def _grow(amount, rate, start, end):
    return amount * (1 + num(rate) / 400) ** (4 * max(0, (end - start).days) / 365)

def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    last = (_dt.date(y + (m == 11), (m + 1) % 12 + 1, 1) - _dt.timedelta(1)).day
    return _dt.date(y, m + 1, min(d.day, last))

def fd_values(f, today=None):
    """{"now", "end"} — value today and at maturity (None when the dates aren't known)."""
    today, amt = today or _dt.date.today(), num(f.get("amount"))
    opened, matures = to_date(f.get("opened")), to_date(f.get("matures"))
    if not opened:
        return {"now": amt, "end": None}
    return {"now": _grow(amt, f.get("rate"), opened, min(today, matures) if matures else today),
            "end": _grow(amt, f.get("rate"), opened, matures) if matures else None}

def rd_values(r, today=None):
    """{"paid" (instalments), "deposited", "now", "end", "matures"}. When the number paid
    isn't entered, every instalment due so far is taken as paid."""
    today, m, n = today or _dt.date.today(), num(r.get("monthly")), int(num(r.get("months"), 12)) or 12
    start = to_date(r.get("start"))
    if not start:
        paid = int(num(r.get("paid")))
        return {"paid": paid, "deposited": m * paid, "now": m * paid, "end": None, "matures": None}
    due = (today.year - start.year) * 12 + today.month - start.month + (1 if today.day >= start.day else 0)
    paid = int(num(r["paid"])) if r.get("paid") not in (None, "") else due
    paid, matures = max(0, min(n, paid)), add_months(start, n)
    at = lambda k, end: sum(_grow(m, r.get("rate"), add_months(start, i), end) for i in range(k))
    return {"paid": paid, "deposited": m * paid, "now": at(paid, min(today, matures)), "end": at(n, matures), "matures": matures}

FD_COLUMNS = (("Account", "Needed. Your own group name, for example Personal", 18), ("Bank", "Needed", 20), ("Holder", "Optional. Whose FD it is. Empty means you", 14),
              ("Amount", "Needed", 14), ("Rate %", "Interest rate a year. Without it no interest is counted", 10), ("Opened", "Needed. Day/month/year", 14),
              ("Matures", "Day/month/year. Needed for reminders", 14), ("In net worth", "Yes or No. Empty means Yes", 14), ("Note", "Optional. Never write FD or account numbers", 40))
RD_COLUMNS = (("RD name", "Needed. For example Home loan", 24), ("Bank", "Optional", 20), ("Holder", "Optional. Whose RD it is. Empty means you", 14), ("Monthly amount", "Needed", 16), ("Rate %", "Interest rate a year", 10),
              ("First month", "Needed. Date of the first instalment", 14), ("Months", "Needed. How many instalments in total", 10),
              ("Instalments paid", "Leave empty if none were missed: the app counts them", 18), ("In net worth", "Yes or No. Empty means Yes", 14), ("Note", "Optional", 40))

LENT_COLUMNS = (("Person", "Needed", 24), ("Amount", "Needed. What they still owe you", 14), ("Date", "Optional. Day/month/year", 14), ("Note", "Optional", 40))

def deposits_workbook(fds=(), rds=(), lent=()):
    """The deposits Excel: a blank template, or filled with what is stored so it can be updated and uploaded again."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    yes = lambda x: "No" if x.get("count") is False else "Yes"
    blank = lambda v: v if v not in (0, 0.0, "") else None
    data = {"FD": (FD_COLUMNS, [[f.get("account"), f.get("bank"), f.get("holder"), num(f.get("amount")), blank(num(f.get("rate"))), to_date(f.get("opened")), to_date(f.get("matures")),
                                 yes(f), f.get("note")] for f in fds]),
            "RD": (RD_COLUMNS, [[r.get("name"), r.get("bank"), r.get("holder"), num(r.get("monthly")), blank(num(r.get("rate"))), to_date(r.get("start")), int(num(r.get("months"))),
                                 r.get("paid"), yes(r), r.get("note")] for r in rds]),
            "Lent": (LENT_COLUMNS, [[str(x.get("name", "")).removeprefix("Lent to "), num(x.get("value")), to_date(x.get("date")), x.get("note")] for x in lent])}
    head, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
    wb = Workbook(); wb.remove(wb.active)
    for name, (cols, rows) in data.items():
        ws = wb.create_sheet(name)
        ws.append([x[0] for x in cols])
        for r in rows: ws.append(r)
        for i, (title, _, width) in enumerate(cols, 1):
            letter = get_column_letter(i)
            ws.column_dimensions[letter].width = width
            fmt = {"Date": "dd/mm/yyyy", "Opened": "dd/mm/yyyy", "Matures": "dd/mm/yyyy", "First month": "dd/mm/yyyy", "Amount": "#,##0", "Monthly amount": "#,##0"}.get(title)
            for k in range(2, max(len(rows), 60) + 20):
                if fmt: ws.cell(k, i).number_format = fmt
            if title == "In net worth":
                dv = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True); ws.add_data_validation(dv); dv.add(f"{letter}2:{letter}400")
        for x in ws[1]: x.font, x.fill = head, fill
        ws.freeze_panes = "A2"
    ws = wb.create_sheet("How to fill")
    ws.append(["Sheet", "Column", "What to enter"])
    for name, (cols, _) in data.items():
        for title, note, _ in cols: ws.append([name, title, note])
    ws.append(["", "Uploading", "Upload on the Upload page. FDs: every account in the file is replaced. RDs and money lent: replaced by name. Anything not in the file stays."])
    for x in ws[1]: x.font, x.fill = head, fill
    for letter, width in zip("ABC", (10, 22, 80)): ws.column_dimensions[letter].width = width
    for row in ws.iter_rows(min_row=2):
        for x in row: x.alignment = Alignment(wrap_text=True, vertical="top")
    out = io.BytesIO(); wb.save(out)
    return out.getvalue()

def clean_deposit(kind, r):
    """One row (template headings) → (record, problem). (None, None) for an empty row."""
    t = lambda k: str(r.get(k) if r.get(k) is not None else "").strip()
    date, rate = (lambda k: to_date(r[k]) if t(k) else None), num(r.get("Rate %"))
    if 0 < rate < 0.3: rate *= 100                     # typed as a percentage cell: 7% is stored as 0.07
    rate = round(rate, 4)
    if kind == "Lent":
        if not t("Person") and not num(r.get("Amount")): return None, None
        if not t("Person"): return None, "the person's name is missing."
        if num(r.get("Amount")) <= 0: return None, "the amount is missing."
        if t("Date") and not date("Date"): return None, f"Date '{t('Date')}' isn't a date. Use day/month/year."
        return {"name": f"Lent to {t('Person')}", "type": "Money lent", "value": num(r.get("Amount")), "invested": 0, "monthly": 0, "owner": "self",
                "date": date("Date").isoformat() if date("Date") else "", "note": t("Note")}, None
    base = {"bank": t("Bank"), "holder": t("Holder"), "rate": rate, "count": t("In net worth").lower() not in ("no", "n", "false"), "note": t("Note")}
    for k in ("Opened", "Matures", "First month"):
        if t(k) and k in r and not date(k): return None, f"{k} '{t(k)}' isn't a date. Use day/month/year."
    if kind == "FD":
        if not num(r.get("Amount")) and not t("Bank"): return None, None
        if num(r.get("Amount")) <= 0: return None, "the amount is missing."
        if not t("Bank"): return None, "the bank is missing."
        o, m = date("Opened"), date("Matures")
        if o and m and m <= o: return None, "the maturity date is before the opening date."
        return {**base, "account": t("Account") or "Other", "amount": num(r.get("Amount")), "opened": o.isoformat() if o else "", "matures": m.isoformat() if m else ""}, None
    if not num(r.get("Monthly amount")) and not t("RD name"): return None, None
    if num(r.get("Monthly amount")) <= 0: return None, "the monthly amount is missing."
    if not date("First month"): return None, "the first month is missing."
    return {**base, "name": t("RD name") or "RD", "monthly": num(r.get("Monthly amount")), "start": date("First month").isoformat(), "months": int(num(r.get("Months"), 12)) or 12,
            "paid": int(num(r.get("Instalments paid"))) if t("Instalments paid") else None}, None

def parse_deposits(data):
    """The deposits Excel → (fds, rds, money lent, problems)."""
    import io
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(data), data_only=True)
    except Exception:
        return [], [], [], ["That file could not be opened. Upload the deposits Excel as .xlsx."]
    out, problems = {"FD": [], "RD": [], "Lent": []}, []
    if not set(out) & set(wb.sheetnames):
        return [], [], [], ["This isn't the deposits Excel: it needs a sheet named FD, RD or Lent."]
    for kind, cols in (("FD", FD_COLUMNS), ("RD", RD_COLUMNS), ("Lent", LENT_COLUMNS)):
        if kind not in wb.sheetnames: continue
        rows = list(wb[kind].iter_rows(values_only=True))
        head = [str(h or "").strip().lower() for h in (rows[0] if rows else [])]
        need = "monthly amount" if kind == "RD" else "amount"
        if need not in head:
            problems.append(f"The {kind} sheet has no '{need.capitalize()}' heading in its first row."); continue
        where = {c[0]: head.index(c[0].lower()) for c in cols if c[0].lower() in head}
        for n, row in enumerate(rows[1:], 2):
            rec, bad = clean_deposit(kind, {k: row[i] for k, i in where.items()})
            if bad: problems.append(f"{kind} sheet, row {n}: {bad}")
            elif rec: out[kind].append(rec)
    if not problems and not any(out.values()):
        problems.append("No deposits were found in that file.")
    return out["FD"], out["RD"], out["Lent"], problems

def merge_deposits(p, fds, rds):
    """Replace the accounts (FD) and names (RD) that are in the file; keep the rest. An FD
    that only moved to another account name is recognised, so renaming never duplicates it."""
    acc, names = {f["account"].lower() for f in fds}, {r["name"].lower() for r in rds}
    ident = lambda f: (str(f.get("bank") or "").lower(), num(f.get("amount")), f.get("opened") or "", str(f.get("holder") or "").lower())
    moved = {ident(f) for f in fds if f.get("opened")}
    keep_fd = [f for f in p.get("fd_list", []) if str(f.get("account") or "").lower() not in acc and ident(f) not in moved]
    keep_rd = [r for r in p.get("rd_list", []) if str(r.get("name") or "").lower() not in names]
    return keep_fd + fds, keep_rd + rds

def merge_lent(registry, lent):
    names = {x["name"].lower() for x in lent}
    return [a for a in registry if not (a.get("type") == "Money lent" and str(a.get("name", "")).lower() in names)] + lent


# ── Who owns what ─────────────────────────────────────────────────
# An owner is stored as "self", "spouse", "joint", or a family member's own name.
RELATIONS = ["Father", "Mother", "Son", "Daughter", "Brother", "Sister", "Other"]

def owner_key(p, text, default="self"):
    """The owner a typed name stands for. An unknown name is a new family member."""
    t = str(text or "").strip()
    low = t.lower()
    if not t: return default
    if low in ("self", "me", "myself", str(p.get("self_name") or "").strip().lower()): return "self"
    if low in ("joint", "both"): return "joint"
    if low == "spouse" or p.get("include_spouse") and low == str(p.get("spouse_name") or "").strip().lower(): return "spouse"
    return next((m["name"] for m in p.get("members", []) if m.get("name", "").lower() == low), t)

def deposit_owner(p, d):
    return owner_key(p, d.get("holder"), d.get("owner") or "self")

def account_owner(p, name, relation="", saved=None):
    """Owner of a mutual fund account: what was chosen, else its relation, else its name."""
    if saved: return saved
    rel = str(relation or "").lower()
    return "self" if rel == "self" or not str(name or "").strip() else "spouse" if rel == "spouse" and p.get("include_spouse") else owner_key(p, name)

def owner_names(p, extra=()):
    """{owner: name to show}. You first, joint last, and anyone who already owns something."""
    out = {"self": p.get("self_name") or "Me"}
    if p.get("include_spouse"):
        out["spouse"] = p.get("spouse_name") or "Spouse"
    for m in p.get("members", []):
        if m.get("name"): out.setdefault(m["name"], m["name"])
    used = [deposit_owner(p, d) for k in ("fd_list", "rd_list") for d in p.get(k, [])] + [x.get("owner") for k in ("gold_list", "re_list", "asset_registry", "loan_list") for x in p.get(k, [])]
    for o in [*used, p.get("epf_owner"), p.get("nps_owner"), *extra]:
        if o and o != "joint": out.setdefault(o, "Spouse" if o == "spouse" else o)
    out["joint"] = "Joint"
    seen = {}
    for k, v in out.items():                       # two people can't share one label in a pick list
        out[k] = f"{v} ({k})" if v.lower() in seen else v
        seen[out[k].lower()] = k
    return out

def rename_owner(p, old, new):
    """The profile with a family member's name changed everywhere."""
    def swap(x):
        x = dict(x)
        if x.get("owner") == old: x["owner"] = new
        if str(x.get("holder") or "").lower() == old.lower(): x["holder"] = new
        return x
    out = {**p, **{k: [swap(x) for x in p[k]] for k in ("fd_list", "rd_list", "gold_list", "re_list", "asset_registry", "loan_list") if k in p}}
    for k in ("epf_owner", "nps_owner"):
        if p.get(k) == old: out[k] = new
    return out
