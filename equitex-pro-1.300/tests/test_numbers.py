import datetime as dt, io, re
import pandas as pd, pytest, requests
import equitex.core as c
import equitex.funds as M
from conftest import App, stock, pf
D = dt.date

def test_net_worth_same_everywhere(db):
    db.put("portfolios", [pf("A", stock("TCS.NS", 10, 100, 1500))])
    db.put("mf_store", {"accounts": {"a": {"name": "x", "funds": [{"name": "F", "invested": 1000, "current_value": 2000}]}}})
    db.put("profiles", {"self_name": "R", "include_spouse": True, "spouse_name": "S", "epf_balance": 1000, "spouse_epf": 2000,
        "asset_registry": [{"name": "P", "type": "PPF", "value": 3000}], "loan_list": [{"name": "L", "outstanding": 500, "emi": 0}],
        "ins_list": [{"type": "Life", "maturity": 99999, "premium": 1}]})
    want = "₹9,000"                       # 1500 + 2000 + 1000 + 2000 + 3000 - 500
    a = App("D").ok(); near = lambda lab: a.text.split(lab, 1)[1][:60]
    assert want in near("Family net worth")
    a.go("W").tab("w_tabs", "Overview").ok(); assert want in near("Family net worth")
    a.go("A").tab("adv_tabs", "Projections").ok(); assert want in near("Net worth today")

def test_unpriced_stock_is_not_a_loss(db):
    db.put("portfolios", [pf("A", stock("X.NS", value=1000), stock("Y.NS"))])
    a = App("D").ok(); assert "₹0 (0.0%)" in a.text and any("counted at cost" in x.value for x in a.at.caption)

def test_loan_balance():
    l = {"outstanding": 100000, "emi": 8884.88, "rate": 12, "months": 12}
    assert c.loan_balance(l, 0) == 100000 and c.loan_balance(l, 12) == pytest.approx(0, abs=1) and 50000 < c.loan_balance(l, 6) < 52000

def test_xirr():
    assert c.xirr([(D(2020,1,1), -100), (D(2021,1,1), 110)]) == pytest.approx(10, abs=.1)
    assert c.xirr([(D(2020,1,1), -100)]) is None
    assert c.fund_xirr({"invested": 100, "current_value": 180}) == (None, None)
    r, b = c.fund_xirr({"invested": 100, "current_value": 121, "since_date": "2020-01-01"}, D(2022,1,1)); assert b == "estimate" and r == pytest.approx(10, abs=.1)
    fl = [["2020-01-01", -100], ["2021-01-01", 50]]; r, b = c.fund_xirr({"current_value": 60, "invested": 50, "flows": fl}, D(2021,1,1)); assert b == "transactions" and r == pytest.approx(10, abs=.2)
    f = [(D(2020+m//12, m%12+1, 1), -1000) for m in range(24)]; end = sum(1000*1.12**((D(2022,1,1)-d).days/365) for d, _ in f)
    r, _ = c.fund_xirr({"invested": 24000, "current_value": end, "sip": 1000, "since_date": "2020-01-01"}, D(2022,1,1)); assert r == pytest.approx(12, abs=.1)

AMFI = "Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date\n\nHDFC Mutual Fund\n" \
       "1;INF179K01AA1;-;HDFC Mid Cap Fund - Regular Plan - Growth;180.0;23-Dec-2026\n2;INF179K01XQ0;-;HDFC Mid Cap Fund - Direct Plan - Growth;200.0;23-Dec-2026\n3;INF179K01BB9;INF179K01CC7;HDFC Mid Cap Fund - Direct Plan - IDCW;50.0;23-Dec-2026\n"

def test_fund_plan_matching(monkeypatch):
    idx = M.parse_amfi(AMFI); assert idx["by_isin"]["INF179K01CC7"]["code"] == 3
    monkeypatch.setattr(M, "amfi_index", lambda: idx)
    assert M.resolve_scheme("whatever", "INF179K01XQ0") == 2
    monkeypatch.setattr(M, "search_funds", lambda q: [{"schemeCode": r["code"], "schemeName": r["name"]} for r in idx["by_code"].values()])
    assert M.resolve_scheme("HDFC Mid Cap Fund - Direct Growth", known_nav=199) == 2
    assert M.resolve_scheme("HDFC Mid Cap Fund - Direct Growth", known_nav=900) is None
    assert M.resolve_scheme("HDFC Small Cap Fund - Direct Growth") is None
    old = [{"name": "HDFC", "isin": "INF179K01XQ0", "scheme_code": 3, "units": 10, "invested": 1000}]
    assert M.refresh_navs(old) == 1 and old[0]["current_value"] == 2000

def test_statement_reimport_updates():
    ex = [{"name": "F", "isin": "I1", "folio": "1", "units": 10, "sip": 500, "flows": [1]}, {"name": "F", "isin": "I1", "folio": "2", "units": 5}]
    assert M.merge_funds(ex, [{"name": "F", "isin": "I1", "folio": "1", "units": 12, "sip": 0, "flows": []}, {"name": "G", "isin": "I2", "folio": "1", "units": 1}]) == (1, 1)
    assert ex[0]["units"] == 12 and ex[0]["sip"] == 500 and ex[0]["flows"] == [] and ex[1]["units"] == 5 and len(ex) == 3

def test_cams_statement_conversion():
    import casparser.types as T
    tx = lambda d, a, k: {"date": d, "description": "", "amount": a, "units": 1, "nav": 1, "balance": 1, "type": k}
    raw = T.CASData.model_validate({"statement_period": {"from": "a", "to": "b"}, "cas_type": "DETAILED", "file_type": "CAMS",
        "investor_info": {"name": "Asha", "email": "", "address": "", "mobile": ""},
        "folios": [{"folio": "1 / 0", "amc": "HDFC", "PAN": "ABCDE1234F", "schemes": [{"scheme": "HDFC Mid", "rta_code": "x", "rta": "CAMS", "isin": "INF179K01XQ0", "open": 0, "close": 100, "close_calculated": 100,
            "valuation": {"date": "2026-01-01", "nav": 199, "cost": 10000, "value": 19900}, "transactions": [tx("2024-01-01", 10000, "PURCHASE"), tx("2024-01-01", 1, "STAMP_DUTY_TAX"), tx("2025-01-01", -500, "REDEMPTION"), tx("2025-02-01", 40, "DIVIDEND_PAYOUT")]}]}]})
    p = M.casdata_to_parsed(raw); s = p["folios"][0]["schemes"][0]
    assert p["ok"] and p["investor"]["pan"] == "ABCDE1234F" and s["units"] == 100 and s["cost"] == 10000
    assert [x[1] for x in s["flows"]] == [-10000, 500, 40]

def test_period_returns_use_calendar_days():
    h = [{"date": (D(2026,12,1)-dt.timedelta(d)).strftime("%d-%m-%Y"), "nav": 100 if d < 30 else 80} for d in range(0, 100, 3)]
    assert M.nav_period_ret(h, 30) == pytest.approx(25) and M.nav_period_ret(h, 365) is None

NSE = "SYMBOL,NAME OF COMPANY, SERIES, ISIN NUMBER\nRPOWER,Reliance Power Limited,EQ,INE614G01033\nMCX,Multi Commodity Exchange of India Limited,EQ,INE745G01035\n"
def test_tickers(monkeypatch):
    import equitex.app as F
    monkeypatch.setattr(F, "nse_list", lambda: F.parse_nse_list(NSE)); monkeypatch.setattr(F, "search_ticker_live", lambda q: [])
    R = F.resolve_ticker
    assert R("Reliance Power Ltd") == ("RPOWER.NS", True) and R("anything", "INE745G01035") == ("MCX.NS", True)
    assert R("Reliance Industries Ltd.") == ("RELIANCE.NS", True) and R("State Bank of India")[0] == "SBIN.NS" and R("Larsen & Toubro Limited")[0] == "LT.NS"
    for n in ("SBI Cards and Payment", "SBI Life Insurance", "Titanium Ltd", "ITC Hotels"): assert R(n)[1] is False and R(n)[0] not in ("SBIN.NS", "TITAN.NS", "ITC.NS")
    assert R("RPOWER") == ("RPOWER.NS", True)
    b = io.BytesIO(); pd.DataFrame({"Stock Name": ["Wipro", "Total"], "ISIN": ["", ""], "Qty": [2.5, 9], "Avg Price": [100, 1]}).to_excel(b, index=False)
    rows, err = F.parse_master_template(b.getvalue(), "a.xlsx"); assert len(rows) == 1 and rows[0]["qty"] == 2.5 and rows[0]["pnl_broker"] == 0 and not rows[0]["ticker_check"]

def test_misc_market():
    import equitex.app as F
    assert F.market_cap_label({"marketCap": 3e10}) == "Small Cap" and F.market_cap_label({"marketCap": 5e12}) == "Large Cap"
    assert F.fetch_dividend_data("X.NS")["yield_pct"] == pytest.approx(2)
    html = '<li><span class="name"> Stock P/E </span><span class="value"><span class="number">1,025.3</span></span></li><li><span class="name">ROE</span> <span class="number">-4.5</span> %</li>' \
           'Compounded Sales Growth</th><tr><td>10 Years:</td><td>9%</td></tr><tr><td>TTM:</td> <td>-7%</td></tr></table><section id="shareholding"><tr><td><button>Promoters&nbsp;+</button></td><td>60.1%</td><td>55.2%</td></tr><tr><td>FIIs</td><td>9%</td></tr></section>'
    r = F.parse_screener(html); assert (r["pe"], r["roe"], r["sales_growth"], r["promoter_pct"]) == (1025.3, -.045, -.07, 55.2)
    assert F.parse_screener("<html>")["ok"] is False

def test_80c_does_not_double_count_nps(db):
    db.put("profiles", {"self_name": "R", "nps_monthly": 5000}); a = App("A", adv_tabs="Projections").ok()
    assert "₹10,000" in a.text.split("80C used", 1)[1][:30]

def test_indian_money_format():
    assert c.inr(1234567) == "₹12,34,567" and c.inr(-999) == "−₹999" and c.inr(100000, True) == "+₹1,00,000" and c.inr(1234.5, decimals=2) == "₹1,234.50"
    assert c.inr_short(602250) == "₹6.02 L" and c.inr_short(13500000) == "₹1.35 Cr" and c.inr_short(99999) == "₹99,999"

ASSETS = lambda: {"self_name": "Asha", "include_spouse": True, "spouse_name": "Ravi", "epf_balance": 1000, "epf_monthly": 50, "epf_employer": 50, "spouse_epf": 300, "nps_balance": 200, "nps_monthly": 10,
    "fd_list": [{"bank": "SBI", "amount": 500, "rate": 7, "months": 18, "owner": "spouse"}], "gold_list": [{"type": "Coins/Bars", "grams": 10, "rate": 70, "invested": 400, "owner": "joint"}],
    "re_list": [{"name": "Flat", "current": 9000, "purchased": 6000, "rent": 25, "owner": "joint"}], "asset_registry": [{"name": "PPF", "type": "PPF", "value": 800, "owner": "self"}]}

def test_asset_table_round_trip():
    import equitex.finance as F
    p = ASSETS(); new, err = F.apply_asset_rows(p, F.asset_rows(p)); assert not err
    total = lambda p: sum(c.num(r["Value today"]) for r in F.asset_rows(p))
    assert total(new) == total(p) == 12000 and new["re_list"][0]["rent"] == 25 and new["fd_list"] == p["fd_list"] and new["epf_monthly"] == 50 and new["gold_list"][0]["grams"] == 10

def test_asset_table_edits():
    import equitex.finance as F
    p = ASSETS(); rows = {r["_id"]: r for r in F.asset_rows(p)}
    rows["epf"].update({"Value today": 1100, "Added monthly": 120, "Invested": 900}); rows["gold:0"]["Grams"] = 20
    rows["reg:0"]["Belongs to"] = "Ravi"; rows["re:0"]["Type"] = "Other"; del rows["nps"], rows["spouse_epf"]
    new, err = F.apply_asset_rows(p, [*rows.values(), {"Asset": "Bitcoin", "Value today": 5}, {"Asset": "Chain", "Type": "Gold", "Grams": 5, "Value today": 400}, {"Asset": None}])
    assert not err and (new["epf_balance"], new["epf_monthly"], new["epf_employer"], new["epf_invested"]) == (1100, 70, 50, 900)
    assert new["nps_balance"] == new["nps_monthly"] == new["spouse_epf"] == 0 and new["fd_list"] == p["fd_list"]
    assert [(g["grams"], g["rate"]) for g in new["gold_list"]] == [(20, 70), (5, 80)] and new["re_list"] == []
    assert [(a["name"], a["type"], a["owner"]) for a in new["asset_registry"]] == [("Flat", "Other", "joint"), ("PPF", "PPF", "spouse"), ("Bitcoin", "Other", "self")]
    assert "Bitcoin needs a value" in F.apply_asset_rows(p, [{"Asset": "Bitcoin"}])[1] and "needs a name" in F.apply_asset_rows(p, [{"Value today": 5}])[1]

def test_asset_table_saves_through_the_page(db):
    db.put("profiles", ASSETS()); a = App("W", w_tabs="Assets").ok()
    a.edit("assets", lambda rows: [r for r in rows if r["_id"] != "nps"] + [{"Asset": "Car", "Type": "Other", "Value today": 70}]).ok()
    p = db.get("profiles"); assert p["nps_balance"] == 0 and [x["name"] for x in p["asset_registry"]] == ["PPF", "Car"] and p["epf_balance"] == 1000
    a.edit("assets", lambda rows: [{**r, "Asset": None} for r in rows]); assert "needs a name" in a.messages or db.get("profiles") == p

def test_budget_and_goal_tables():
    import equitex.finance as F
    names = {"self": "Asha", "joint": "Joint"}; b = {"income": [{"label": "Pay", "amount": 9, "owner": "self", "note": "x"}], "fixed": []}
    new, err = F.apply_budget_rows(b, [{"_id": "income:0", "Item": "Pay", "Kind": "Fixed expense", "Amount": 10, "Paid by": "Joint"}, {"Item": "Rent", "Kind": "Fixed expense", "Amount": 5}], names)
    assert not err and new["income"] == [] and new["fixed"][0] == {"label": "Pay", "amount": 10, "owner": "joint", "note": "x"} and new["fixed"][1]["owner"] == "self"
    assert F.apply_budget_rows(b, [{"Item": "Rent", "Amount": 5}], names)[1]
    assert F.apply_goal_rows({}, [{"Goal": "Car", "Target": 100}])[0][0]["years"] == 10

def test_brokers_do_not_overwrite_each_other():
    mk = lambda t, q, b="", **k: {"ticker": t, "name": t, "qty": q, **({"broker": b} if b else {}), **k}
    old = [mk("INFY", 1), mk("INFY", 2), mk("GONE", 1), mk("TCS", 5, "Angel One"), mk("INFY", 9, "Angel One"), mk("SOLD", 1, "Zerodha")]
    rows, d = c.merge_holdings(old, [mk("INFY", 10), mk("NEW", 3)], "Zerodha")
    assert [(r["ticker"], r["qty"], r.get("broker")) for r in rows] == [("TCS", 5, "Angel One"), ("INFY", 9, "Angel One"), ("GONE", 1, None), ("INFY", 10, "Zerodha"), ("NEW", 3, "Zerodha")]
    assert d == {"added": 1, "updated": 1, "unknown": ["GONE"], "removed": ["SOLD"]}

def test_deposit_values():
    f = {"amount": 100000, "rate": 8, "opened": "2026-01-01", "matures": "2027-01-01"}
    v = c.fd_values(f, D(2026, 7, 2)); assert v["end"] == pytest.approx(108243, abs=2) and v["now"] == pytest.approx(104030, abs=20)
    assert c.fd_values(f, D(2030, 1, 1))["now"] == pytest.approx(v["end"]) and c.fd_values({"amount": 5})["now"] == 5
    r = {"monthly": 20000, "start": "2026-11-01", "months": 12}; v = c.rd_values(r, D(2026, 12, 30))
    assert (v["paid"], v["deposited"], v["now"], v["end"], v["matures"]) == (2, 40000, 40000, 240000, D(2027, 11, 1))
    assert c.rd_values({**r, "paid": 1}, D(2026, 12, 30))["deposited"] == 20000 and c.rd_values(r, D(2026, 10, 1))["paid"] == 0 and c.rd_values(r, D(2029, 1, 1))["deposited"] == 240000
    assert c.rd_values({**r, "rate": 7})["end"] > 240000 and c.add_months(D(2026, 1, 31), 1) == D(2026, 2, 28)
    assert c.to_date("01/02/26") == D(2026, 2, 1) and c.to_date("Nov-26") == D(2026, 11, 1)

FDS = [{"account": "Personal", "bank": "Eq", "holder": "", "amount": 145000, "rate": 7.4, "opened": "2026-05-06", "matures": "2027-05-06", "count": True, "note": "x"},
       {"account": "Family", "bank": "Eq", "holder": "Dad", "amount": 50000, "rate": 0, "opened": "2026-01-01", "matures": "", "count": False, "note": ""}]
RDS = [{"name": "PF", "bank": "", "holder": "", "monthly": 20000, "rate": 0, "start": "2026-11-01", "months": 12, "paid": None, "count": True, "note": ""}]

LENT = [{"name": "Lent to Ravi", "type": "Money lent", "value": 10000, "invested": 0, "monthly": 0, "owner": "self", "date": "2026-10-01", "note": ""}]

def test_deposits_excel_round_trip_and_problems():
    import openpyxl
    data = c.deposits_workbook(FDS, RDS, LENT); assert c.parse_deposits(data) == (FDS, RDS, LENT, [])
    assert c.parse_deposits(c.deposits_workbook())[3] and c.parse_deposits(b"junk")[3]
    def change(cell, v, sheet="FD"):
        wb = openpyxl.load_workbook(io.BytesIO(data)); wb[sheet][cell] = v; b = io.BytesIO(); wb.save(b); return c.parse_deposits(b.getvalue())
    assert "row 2: the amount" in change("D2", None)[3][0] and "isn't a date" in change("F2", "soon")[3][0] and "before the opening" in change("G2", "01/01/20")[3][0]
    assert change("F2", "06/05/26")[0][0]["opened"] == "2026-05-06" and change("E2", 0.074)[0][0]["rate"] == 7.4
    fd, rd = c.merge_deposits({"fd_list": FDS + [{"bank": "Old"}], "rd_list": [{"name": "pf"}, {"name": "Car"}]}, [{**FDS[0], "amount": 1}], RDS)
    assert [x.get("amount") for x in fd] == [50000, None, 1] and [x["name"] for x in rd] == ["Car", "PF"]

def test_renaming_an_account_does_not_duplicate():
    fd, _ = c.merge_deposits({"fd_list": FDS}, [{**f, "account": "Fund X"} for f in FDS], []); assert len(fd) == 2 and {x["account"] for x in fd} == {"Fund X"}
    assert [x["value"] for x in c.merge_lent([{"name": "PPF", "type": "PPF", "value": 1}, {**LENT[0], "value": 5}], LENT)] == [1, 10000]

def test_deposits_page(db):
    today = D.today(); db.put("profiles", {"self_name": "R", "fd_list": [{**FDS[0], "account": "Land", "bank": "Soonbank", "matures": (today + dt.timedelta(3)).isoformat()}]})
    a = App("D").ok(); assert "Soonbank" in a.html and "matures in 3 days" in a.html
    a.send(("d.xlsx", c.deposits_workbook(FDS, RDS, LENT))).ok(); assert "Personal" in a.html or a.messages
    a.go("W").tab("w_tabs", "Assets").ok(); assert "Lent to Ravi" in a.html; a.tab("w_tabs", "FD & RD").ok()
    p = db.get("profiles"); assert [x["account"] for x in p["fd_list"]] == ["Land", "Personal", "Family"] and p["rd_list"][0]["name"] == "PF"
    a.edit("fds", lambda r: [{**x, "Rate %": 9, "In net worth": True} for x in r if x["Account"] != "Land"] + [{"Account": "Family", "Bank": "New", "Amount": 7, "In net worth": None}]).ok()
    p = db.get("profiles"); assert [(x["bank"], x["amount"], x["rate"], x["count"]) for x in p["fd_list"]] == [("Eq", 145000, 9, True), ("Eq", 50000, 9, True), ("New", 7, 0, True)] and p["fd_list"][0]["matures"] == "2027-05-06"
    a.edit("rds", lambda r: [{**r[0], "Instalments paid": 1}]).ok(); assert db.get("profiles")["rd_list"][0]["paid"] == 1
    a.tab("w_tabs", "Assets").ok(); assert "FDs and RDs" in a.html

def test_nifty_comparisons():
    import equitex.market as K
    df, share, out = K.basket_vs_nifty([("A", "A.NS", 1, 60), ("B", "B.NS", 5, 40)]); assert list(df.iloc[0]) == [100, 100] and share == 1 and not out
    assert df["Your stocks"].iloc[-1] == pytest.approx(df["Nifty 50"].iloc[-1])            # the fake market moves everything alike
    s = K.closes(K.NIFTY, "10y"); assert K.same_money_in_nifty([(s.index[-300].date(), -1000)]) == pytest.approx(1000 * s.iloc[-1] / s.iloc[-300])
    assert K.same_money_in_nifty([(D(1999,1,1), -5)]) is None and K.same_money_in_nifty([]) is None

def test_gold(db):
    import equitex.market as K
    x = K.closes("GC=F", "5d").iloc[-1]; assert K.gold_per_gram() == pytest.approx(x / 31.1035 * x * 1.15)
    db.put("profiles", {"self_name": "R", "gold_list": [{"type": "Physical Jewellery", "grams": 10, "rate": 1}, {"type": "Coins/Bars", "grams": 1, "rate": 1}]})
    App("W", w_tabs="Assets").click("gold_now").ok(); g = db.get("profiles")["gold_list"]; assert g[1]["rate"] == pytest.approx(K.gold_per_gram(), abs=.01) and g[0]["rate"] == pytest.approx(g[1]["rate"] * 22 / 24, abs=.01)

def owners_profile():
    return {"self_name": "Asha", "members": [{"name": "Dad", "relation": "Father"}], "loan_list": [{"name": "Home", "outstanding": 100, "emi": 1, "owner": "Dad"}],
            "fd_list": [{"account": "Fund X", "bank": "Eq", "amount": 50, "holder": "dad"}, {"account": "Fund X", "bank": "Eq", "amount": 30, "holder": ""}, {"account": "Fund X", "bank": "Eq", "amount": 5, "holder": "Uncle K"}],
            "gold_list": [{"type": "Coins/Bars", "grams": 1, "rate": 7, "owner": "self"}], "epf_balance": 200, "asset_registry": [{"name": "Car", "type": "Other", "value": 9, "owner": "Dad"}]}

def test_owner_names():
    p = owners_profile(); assert list(c.owner_names(p).values()) == ["Asha", "Dad", "Uncle K", "Joint"]
    assert [c.owner_key(p, x) for x in ("", "me", "ASHA", "DAD", "Uncle", "both")] == ["self", "self", "self", "Dad", "Uncle", "joint"]
    q = c.rename_owner(p, "Dad", "Papa"); assert q["fd_list"][0]["holder"] == "Papa" and q["loan_list"][0]["owner"] == "Papa" and p["loan_list"][0]["owner"] == "Dad"
    assert len(set(c.owner_names({"self_name": "A", "include_spouse": True, "spouse_name": "A"}).values())) == 3

def test_wealth_shows_and_changes_owners(db):
    db.put("portfolios", [pf("P", stock("TCS.NS", value=1000))]); db.put("mf_store", {"accounts": {"a": {"name": "Asha", "relation": "Self", "funds": [{"name": "F", "invested": 10, "current_value": 20}]}}})
    db.put("profiles", owners_profile()); a = App("W", w_tabs="Overview").ok()
    own = lambda: {r["Person"]: r["Net worth"] for r in a.at.dataframe[0].value.data.to_dict("records")} if hasattr(a.at.dataframe[0].value, "data") else {r["Person"]: r["Net worth"] for r in a.at.dataframe[0].value.to_dict("records")}
    assert own() == {"Asha": 20 + 30 + 7 + 200, "Dad": 1000 + 50 + 9 - 100, "Uncle K": 5}
    to = {"P": "Asha", "Fund X": "Dad", "Coins/Bars": "Dad", "EPF": "Joint", "Home": "Asha", "Asha": "Dad", "Car": "Uncle K"}
    a.edit("owners", lambda rows: [{**r, "Belongs to": to.get(r["What"], r["Belongs to"])} for r in rows]).ok()
    assert own() == {"Asha": 1000 - 100, "Dad": 20 + 85 + 7, "Uncle K": 9, "Joint": 200}
    p = db.get("profiles"); assert db.get("portfolios")[0]["owner"] == "self" and db.get("mf_store")["accounts"]["a"]["owner"] == "Dad" and {f["holder"].lower() for f in p["fd_list"]} == {"dad"} and p["epf_owner"] == "joint"

def test_profile_family_and_default_owner(db):
    db.put("portfolios", [pf("P", stock("TCS.NS", value=1000))]); p = owners_profile(); del p["self_name"]; db.put("profiles", p); a = App("W").ok()
    assert a.at.session_state["fa_profile"]["self_name"] == "Me" and a.at.text_input(key="fa_self_name").value == "Me"
    a.edit("members", lambda rows: [{**r, "Name": "Papa" if r["Name"] == "Dad" else r["Name"]} for r in rows] + [{"Name": "Mum", "Relation": "Mother"}]).ok()
    p = db.get("profiles"); assert [m["name"] for m in p["members"]] == ["Papa", "Uncle K", "Mum"] and p["fd_list"][0]["holder"] == "Papa" and p["loan_list"][0]["owner"] == "Papa" and db.get("portfolios")[0]["owner"] == "Papa"
    a.tab("w_tabs", "Loans").edit("loans", lambda r: r + [{"Loan": "Car", "Outstanding": 5}, {"Loan": "Bike", "Outstanding": 6, "Belongs to": "Mum"}]).ok(); assert [l["owner"] for l in db.get("profiles")["loan_list"]] == ["Papa", "self", "Mum"]
    a.tab("w_tabs", "FD & RD").edit("fds", lambda r: [{**x, "Belongs to": "Mum"} for x in r]).ok(); assert {f["holder"] for f in db.get("profiles")["fd_list"]} == {"Mum"}
