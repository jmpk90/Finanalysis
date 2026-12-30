import re, time
import pytest, requests, yfinance as yf
from conftest import App, stock, pf, Ticker

def test_no_invented_news(db):
    import equitex.app as F
    assert F.fetch_news("X.NS") == [] and F.analyze_sentiment([])[1] == "No recent news"
    assert F.headline_balance("Company to open window for wind power") == 0 and F.headline_balance("Profits surge") == 2
    assert F.parse_news_rss(b"<rss><channel><title>Yahoo news feed title</title><item><title>TCS wins a large new order</title></item></channel></rss>") == ["TCS wins a large new order"]

def test_analyzer_second_match_and_same_score(db, monkeypatch):
    import equitex.app as F
    class R:
        def raise_for_status(s): pass
        def json(s): return {"quotes": [{"symbol": "TATAPOWER.NS", "shortname": "Tata Power"}, {"symbol": "TATASTEEL.NS", "shortname": "Tata Steel"}]}
    def get(u, **k):
        if "search" in u: return R()
        raise ConnectionError
    monkeypatch.setattr(requests, "get", get)
    db.put("portfolios", [pf("A", stock("TATASTEEL.NS"))])
    a = App("A", adv_tabs="Stocks", adv_view="Any stock").set("text_input", "analyzer_query", "tata").ok(); assert a.at.session_state["az_ticker"] == "TATAPOWER.NS"
    box = next(s for s in a.at.selectbox if (s.key or "").startswith("analyzer_pick")); box.set_value("TATASTEEL.NS").run(); a.ok()
    assert a.at.session_state["az_ticker"] == "TATASTEEL.NS"
    score = a.at.session_state["az_result"]["score_100"]
    for tab in ("Score and peers", "Dividends", "News and summary", "Chart"): a.tab("az_tabs", tab).ok(); assert a.at.session_state["az_result"]["score_100"] == score
    a.tab("adv_view", "My stocks").click("analyze").ok(); r = a.at.session_state["portfolios"][0]["results"][0]
    assert r["score_100"] == score and r["decision"] == a.at.session_state["az_result"]["decision"]
    a.at.session_state["az_result"] = None; a.click("az_open_0").ok(); assert a.at.session_state["az_result"]["score_100"] == score and a.at.session_state["adv_view"] == "Any stock"
    assert "<b>Co</b>" not in a.html
    a.go("D").ok()

def test_failed_analysis_is_not_a_hold(db, market):
    market.dead = {"X.NS"}; db.put("portfolios", [pf("A", stock("X.NS", value=1200))]); a = App("A", adv_tabs="Stocks").click("analyze").ok()
    r = a.at.session_state["portfolios"][0]["results"][0]; assert r["decision"] == "N/A" and db.get("portfolios")[0]["stocks"][0]["market_value"] == 1200
    assert "limiting requests" in a.messages

def test_failures_are_not_cached(market):
    import equitex.app as F
    market.dead = {"Z.NS"}; assert F.fetch_stock_data_cached("Z.NS", "2y")[2]
    market.dead = set(); assert F.fetch_stock_data_cached("Z.NS", "2y")[2] is None

def test_hidden_values_stay_hidden(db):
    db.put("portfolios", [pf("A", stock("X.NS", 10, 12345, 1234567)), pf("B", stock("Y.NS", 10, 12345, 1234567))])
    db.put("profiles", {"self_name": "R", "monthly_budgets": {__import__("datetime").date.today().strftime("%Y-%m"): {"income": [{"label": "S", "amount": 1234567}]}}})
    a = App("P", values_hidden=True)
    leak = re.compile(r"1,?234,?567|12,34,567|123,?450|1,23,450|12,345|1,111,117|12\.35\sL")
    for p, key, names in (("P", "pf_tabs", ("Stocks", "Mutual funds")), ("A", "adv_tabs", ("Stocks", "Goals", "Projections")), ("D", None, [None]), ("B", "b_tabs", ("Monthly budget", "Family")),
                          ("W", "w_tabs", ("Overview", "Assets", "FD & RD", "Loans"))):
        a.go(p)
        for n in names:
            if n: a.tab(key, n)
            a.ok(); assert not leak.search(a.html), (p, n)

SCOPES = {"stocks": ("INFY.NS", ["Axis Fund", "Home loan"]), "mf": ("Axis Fund", ["INFY.NS", "Home loan"]), "wealth": ("Home loan", ["INFY.NS", "Axis Fund (", "Left over"]), "budget": ("Left over", ["INFY.NS", "Home loan"])}
@pytest.mark.parametrize("scope", SCOPES)
def test_ai_scope_and_real_figures(db, monkeypatch, scope):
    import json
    db.put("portfolios", [pf("A", stock("INFY.NS", value=1500))]); db.put("mf_store", {"funds": [{"name": "Axis Fund", "invested": 5}]})
    db.put("profiles", {"self_name": "R", "loan_list": [{"name": "Home loan", "outstanding": 700, "emi": 1}]})
    sent = []
    class R:
        status_code = 200
        def json(s): return {"choices": [{"message": {"content": "<img src=x>hi"}}]}
    monkeypatch.setattr(requests, "post", lambda u, **k: sent.append(k["json"]["messages"][0]["content"]) or R())
    a = App("A", groq_api_key="gsk_test1234", values_hidden=True)
    label = next(o for o in a.at.radio(key="ai_context_sel").options if {"stocks": "Stocks", "mf": "Mutual", "wealth": "Wealth", "budget": "Budget"}[scope] in o)
    a.at.radio(key="ai_context_sel").set_value(label).run(); a.set("text_area", "fa_user_question", "q").click("fa_send").ok()
    yes, no = SCOPES[scope]; assert yes in sent[0] and "••" not in sent[0] and not any(n in sent[0] for n in no)
    assert "<img src=x>" not in a.html

def test_login_lock_survives_refresh_and_network_error_is_not_a_failure(db):
    from equitex.store import _synth_email
    db.accounts[_synth_email("Asha")] = "longpassword"
    def login(pw):
        a = App(login=False); a.at.text_input(key="login_name").set_value("Asha"); a.at.text_input(key="login_pw").set_value(pw)
        a.at.button[0].click().run(); return a
    db.fail = {"auth"}
    for _ in range(6): assert "Couldn't reach" in login("longpassword").messages
    db.fail = set(); login("longpassword").ok(); assert True
    for _ in range(5): assert "Incorrect" in login("wrong").messages
    assert "Too many failed" in login("longpassword").messages

def test_ended_session_goes_to_login(db):
    db.auth_dead = True; a = App(); assert "session has ended" in a.messages and "_sb_user_id" not in a.at.session_state

def test_one_load_per_session(db):
    db.put("profiles", {"self_name": "R"}); a = App("A", adv_tabs="Goals").ok(); a.edit("goals", lambda r: [{"Goal": "Car", "Target": 5}]).ok(); a.go("D"); a.go("P").ok()
    assert len([c for c in db.calls if c[0] == "select"]) == 3 and len([c for c in db.calls if c[0] == "auth"]) == 1

def test_html_in_names_is_escaped(db):
    db.put("portfolios", [pf("<i>P</i>", stock("X.NS", name="<i>S</i>")), pf("<i>Q</i>")]); a = App("P").ok(); a.go("A").tab("adv_tabs", "Stocks").click("analyze").ok()
    for p in "PDAW": assert not any("<i>P" in m.value or "<i>S" in m.value or "<i>Q" in m.value for m in a.go(p).at.markdown)

def test_fix_wrong_ticker(db, monkeypatch):
    db.put("portfolios", [pf("A", stock("RELIANCE.NS", name="Reliance Power", ticker_check=True))]); a = App("P").ok(); assert "needs checking" in a.messages
    a.click("edit_btn_0").edit("stocks_0", lambda r: [{**r[0], "Ticker": "rpower", "Check ticker": False}, {"Company": "Wipro", "Qty": 2.5, "Avg cost": 100, "Broker": "Zerodha"}]).ok()
    w = db.get("portfolios")[0]["stocks"][1]; assert (w["ticker"], w["qty"], w["broker"], w["invested"]) == ("WIPRO.NS", 2.5, "Zerodha", 250) and w["market_value"] > 0
    s = db.get("portfolios")[0]["stocks"][0]; assert s["ticker"] == "RPOWER.NS" and not s["ticker_check"] and s["market_value"] > 0

def test_mf_edit_and_delete_touch_one_folio(db):
    f = lambda fo: {"name": "F", "folio": fo, "units": 1, "invested": 100, "current_value": 150, "latest_nav": 150}
    db.put("mf_store", {"accounts": {"a": {"name": "Me", "relation": "Self", "funds": [f("1"), f("2")]}}}); a = App("P", pf_tabs="Mutual funds", edit_funds=True).ok()
    a.edit("funds", lambda r: [r[0], {**r[1], "Since": "01/2020", "Monthly SIP": 500}]).ok()
    fs = db.get("mf_store")["accounts"]["a"]["funds"]; assert fs[1]["since_date"] == "2020-01-01" and fs[1]["sip"] == 500 and not fs[0].get("since_date")
    a.edit("funds", lambda r: r[1:]).ok(); assert [x["folio"] for x in db.get("mf_store")["accounts"]["a"]["funds"]] == ["2"]
    assert len(db.get("profiles")["mf_list"]) == 1
    a.edit("funds", lambda r: [{**r[0], "Since": "soon"}]); assert db.get("mf_store")["accounts"]["a"]["funds"][0]["since"] == "01/2020"

def test_pdf_import_into_spouse_account(db, monkeypatch):
    parsed = {"ok": True, "source": "CAS", "file_type": "CDSL", "investor": {"name": "PRIYA", "pan": "ABCDE1234F"}, "statement_period": {"from": "a", "to": "b"},
              "folios": [{"folio": "9", "schemes": [{"scheme": "F", "isin": "INF000000001", "units": 10, "nav": 5, "value": 50, "cost": 40}]}]}
    import equitex.funds as M
    monkeypatch.setattr(M, "parse_cas_pdf", lambda data, pw: parsed if pw == "PAN" else {"ok": False, "errors": ["The PDF is password-protected and that password didn't work."]})
    a = App("U").send(("cas.pdf", b"x")); assert "password" in a.messages and "up_apply" not in a.keys
    a.set("text_input", "up_pw", "PAN").set("selectbox", "up_rel_0", "Spouse").click("up_apply").ok()
    acc = list(db.get("mf_store")["accounts"].values())[0]; assert (acc["name"], acc["relation"], acc["pan"]) == ("PRIYA", "Spouse", "ABCDE1234F") and acc["funds"][0]["current_value"] == 50

def test_every_tab_opens(db):
    db.put("portfolios", [pf("A", stock("X.NS", value=1500)), pf("B", stock("Y.NS"))])
    db.put("mf_store", {"accounts": {"a": {"name": "Me", "relation": "Self", "funds": [{"name": "F", "units": 1, "invested": 100, "current_value": 150, "sip": 100, "since_date": "2020-01-01"}]}}})
    db.put("profiles", {"self_name": "R", "include_spouse": True, "spouse_name": "S", "fd_list": [{"bank": "X", "amount": 5}], "gold_list": [{"grams": 1, "rate": 7000}], "re_list": [{"name": "H", "current": 9}],
        "loan_list": [{"name": "L", "outstanding": 100, "emi": 1}], "goal_list": [{"name": "G", "target": 100, "saved": 5, "years": 3}], "asset_registry": [{"name": "P", "type": "PPF", "value": 3000}]})
    a = App("D").ok()
    for page, key, names in (("P", "pf_tabs", ("Stocks", "Mutual funds")), ("A", "adv_tabs", ("Ask AI", "Stocks", "Mutual funds", "Goals", "Projections")),
                             ("W", "w_tabs", ("Profile", "Overview", "Assets", "FD & RD", "Loans")), ("B", "b_tabs", ("Monthly budget", "Family")),
                             ("S", None, [])):
        a.go(page).ok()
        for n in names: a.tab(key, n).ok()

def test_refresh_prices_and_last_session(db):
    db.put("portfolios", [pf("A", stock("X.NS"))]); a = App("D").click("refresh_all").ok()
    s = db.get("portfolios")[0]["stocks"][0]; assert s["prev_close"] > 0 and s["priced_at"] and "Prices from" in a.html

def filled(kind, rows=1):
    """The downloadable format, filled with its own example row."""
    import io, openpyxl
    import equitex.core as c
    wb = openpyxl.load_workbook(io.BytesIO(c.format_workbook(kind)))
    for _ in range(rows): wb.worksheets[0].append([x[2] for x in c.IMPORT_FORMATS[kind]["columns"]])
    b = io.BytesIO(); wb.save(b); return b.getvalue()

@pytest.mark.parametrize("kind", ["zerodha", "angel", "generic"])
def test_stock_formats_import(db, kind):
    import equitex.app as F, equitex.core as c
    for hint in (kind, "auto"):
        rows, err = F.parse_broker_file(filled(kind), "f.xlsx", hint)
        assert not err and [(r["ticker"], r["qty"], r["buy_price"], r["isin"], r["ltp"]) for r in rows] == [("INFY.NS", 10, 1400.5, "INE009A01021", 1520)]
        assert not F.parse_broker_file(c.format_workbook(kind), "f.xlsx", hint)[0]       # an unedited format imports nothing

def test_mf_format_imports_through_the_page(db):
    import equitex.funds as M, equitex.core as c, equitex.app as F
    assert not M.parse_mf_excel_router(c.format_workbook("mf"))["ok"]
    assert "mutual fund file" in F.parse_broker_file(filled("mf"), "f.xlsx", "auto")[1]
    App("U").send(("f.xlsx", filled("mf")), up_name_0="Ravi", up_rel_0="Spouse").ok()
    acc = list(db.get("mf_store")["accounts"].values())[0]; f = acc["funds"][0]
    assert (acc["name"], acc["relation"], f["units"], f["invested"], f["isin"]) == ("Ravi", "Spouse", 150.25, 20000, "INF000000001")

def test_one_upload_place_with_every_template(db):
    db.put("portfolios", [pf("A", stock("X.NS"))]); db.put("profiles", {"self_name": "R"}); a = App("U").ok()
    assert {"fmt_up_zerodha", "fmt_up_angel", "fmt_up_generic", "fmt_up_mf", "dep_dl"} <= {d.key for d in a.at.get("download_button")} and len(a.at.file_uploader) == 1
    for page, key, tabs in (("P", "pf_tabs", ("Stocks", "Mutual funds")), ("W", "w_tabs", ("Assets", "FD & RD", "Profile"))):
        a.go(page)
        for tab in tabs: a.tab(key, tab).ok(); assert not a.at.file_uploader
    a.go("P").click("import_stocks_0").ok(); assert a.at.file_uploader

def import_file(a, kind="zerodha", **k): return a.send(("z.xlsx", filled(kind)), **k).ok()

def test_everything_in_one_go(db):
    import equitex.core as c
    dep = c.deposits_workbook([{"account": "Land", "bank": "Eq", "amount": 5, "opened": "2026-01-01"}])
    a = App("U").send(("z.xlsx", filled("zerodha")), ("a.xlsx", filled("angel")), ("m.xlsx", filled("mf")), ("d.xlsx", dep), ("bad.xlsx", b"junk"), up_name_2="Me").ok()
    assert have(db) == [("INFY.NS", 10, "Zerodha"), ("INFY.NS", 10, "Angel One")] and db.get("portfolios")[0]["name"] == "My stocks"
    assert db.get("profiles")["fd_list"][0]["account"] == "Land" and list(db.get("mf_store")["accounts"].values())[0]["name"] == "Me"
    assert not a.at.file_uploader(key="up_files_1").value

OLD = lambda: pf("A", stock("INFY.NS", 5, 900, isin="INE009A01021"), stock("INFY.NS", 5, 900, isin="INE009A01021"), stock("SOLD.NS", 1, 50, broker="Zerodha"))
have = lambda db: [(s["ticker"], s["qty"], s.get("broker")) for s in db.get("portfolios")[0]["stocks"]]

def test_import_replaces_only_that_broker(db):
    db.put("portfolios", [OLD(), pf("B", stock("TCS.NS"))]); a = App("U"); a.at.file_uploader(key="up_files_0").set_value([("z.xlsx", filled("zerodha"), "x")]).run(); assert "SOLD.NS" in a.messages and len(have(db)) == 3
    a = import_file(App("P")); assert have(db) == [("INFY.NS", 10, "Zerodha")] and "SOLD.NS" in a.messages
    import_file(a); assert have(db) == [("INFY.NS", 10, "Zerodha")]
    import_file(a, "angel"); assert have(db) == [("INFY.NS", 10, "Zerodha"), ("INFY.NS", 10, "Angel One")] and len(db.get("portfolios")[1]["stocks"]) == 1
    a.go("P"); assert "Angel One" in a.html and "Zerodha" in a.html
    a.at.session_state["broker_0"] = "Zerodha"; a.at.run(); a.ok(); assert "Angel One" not in a.at.dataframe[0].value.to_string()
    import_file(a, "generic"); assert have(db)[-1][2] == "Other broker" and len(have(db)) == 3

def test_bad_file_never_removes_holdings(db):
    import equitex.core as c
    db.put("portfolios", [OLD()]); a = App("U").send(("z.xlsx", c.format_workbook("zerodha"))); assert len(db.get("portfolios")[0]["stocks"]) == 3 and a.at.error and "up_apply" not in a.keys

def test_choosing_portfolio_and_broker(db):
    db.put("portfolios", [pf("A", stock("X.NS")), pf("B", stock("TCS.NS", broker="Zerodha"))])
    import_file(App("U")); assert [len(p["stocks"]) for p in db.get("portfolios")] == [1, 1] and db.get("portfolios")[1]["stocks"][0]["ticker"] == "INFY.NS"
    import_file(App("U"), "generic", up_broker_0="Angel One", up_pf_0=0); assert have(db)[-1] == ("INFY.NS", 10, "Angel One")

def test_prices_update_by_themselves(db, market):
    db.put("portfolios", [pf("A", stock("X.NS", value=1), stock("DEAD.NS", value=70))]); market.dead = {"DEAD.NS"}
    db.put("mf_store", {"accounts": {"a": {"name": "M", "funds": [{"name": "F", "isin": "I", "units": 1}]}}})
    a = App("D", _auto_done=False).ok(); s = db.get("portfolios")[0]["stocks"]; assert s[0]["market_value"] > 100 and s[1]["market_value"] == 70
    n = len(market.calls); a.go("P").go("D"); assert len(market.calls) == n

def test_nifty_on_the_page(db):
    db.put("portfolios", [pf("A", stock("X.NS", value=1500))]); a = App("A", adv_tabs="Stocks"); a.at.toggle(key="adv_nifty").set_value(True).run(); a.ok(); assert "Nifty 50 " in a.html
    db.put("mf_store", {"funds": [{"name": "F", "units": 1, "invested": 100, "current_value": 150, "since_date": "2024-01-01"}]}); a = App("A", adv_tabs="Mutual funds").ok(); assert "Same money in Nifty 50" in a.html

def test_confirmed_ticker_survives_import():
    import equitex.core as c
    rows, _ = c.merge_holdings([{"name": "Abc Ltd", "ticker": "ABCX.NS", "ticker_check": False}], [{"name": "ABC LTD", "ticker": "ABCLTD.NS", "ticker_check": True, "qty": 2}], "Zerodha")
    assert rows == [{"name": "ABC LTD", "ticker": "ABCX.NS", "ticker_check": False, "qty": 2, "broker": "Zerodha"}]

def test_version_is_shown_and_mixed_files_are_reported(db, monkeypatch):
    import equitex
    a = App(login=False); assert f"Version {equitex.VERSION}" in a.html
    monkeypatch.setattr(equitex, "WRONG_FILES", []); a = App("D").ok(); assert f"Version {equitex.VERSION}" in a.html and "not complete" not in a.messages
    monkeypatch.setattr(equitex, "FILES", {"app.py": "old", "gone.py": "x"}); assert equitex._mismatched() == ["app.py", "gone.py"]
    monkeypatch.setattr(equitex, "WRONG_FILES", ["app.py"]); assert "app.py" in App("D").messages

def test_layout_as_asked(db):
    db.put("portfolios", [pf("A", stock("SECRETCO.NS", value=1500))]); db.put("mf_store", {"funds": [{"name": "MyFund", "invested": 5, "current_value": 9}]})
    db.put("profiles", {"self_name": "R", "gold_list": [{"grams": 1, "rate": 7000}], "re_list": [{"name": "H", "current": 9000}], "fd_list": [{"bank": "Eq", "amount": 800}], "loan_list": [{"name": "Home", "outstanding": 100, "emi": 1, "owner": "Dad"}]})
    a = App("D").ok()
    for x in ("Stocks", "Mutual funds", "Gold", "Property", "FD &amp; RD", "EPF, PPF, NPS", "Loans", "Dad"): assert x in a.html, x
    assert "SECRETCO" not in a.html and "MyFund" not in a.html
    a.go("P"); assert "SECRETCO" in a.html and not any((k or "").startswith("analyze") for k in a.keys) and "Nifty" not in a.html and "edit_btn_0" in a.keys
    a.tab("pf_tabs", "Mutual funds").ok(); assert "MyFund" in a.html and "Nifty" not in a.html
    assert App("W").at.session_state["w_tabs"] == "Profile" if "w_tabs" in App("W").at.session_state else App("W").at.text_input(key="fa_self_name")

def test_hidden_amounts_can_be_shown_and_edited_on_the_spot(db):
    db.put("profiles", {"self_name": "R", "loan_list": [{"name": "Home loan", "type": "Home Loan", "outstanding": 3800000.55, "emi": 42000, "rate": 8.6, "months": 144}]})
    a = App("W", w_tabs="Loans", values_hidden=True).ok(); assert "42,000" not in a.html
    a.click("show_loans").ok(); assert "₹42,000" in a.html and "show_loans" not in a.keys
    a.edit("loans", lambda r: [{**r[0], "EMI": "₹ 41,500"}]).ok(); l = db.get("profiles")["loan_list"][0]
    assert l["emi"] == 41500 and l["outstanding"] == 3800000.55
    a.edit("loans", lambda r: [{**r[0], "Outstanding": "36,50,000"}]).ok(); assert db.get("profiles")["loan_list"][0]["outstanding"] == 3650000

def test_dashboard_edit_loans_opens_the_loans_table(db):
    db.put("profiles", {"self_name": "R", "loan_list": [{"name": "Home loan", "outstanding": 100, "emi": 5}]})
    a = App("D", values_hidden=True).click("dash_edit_loans").ok()
    assert a.at.session_state["w_tabs"] == "Loans" and a.at.session_state["values_hidden"] is False and "show_loans" not in a.keys

def test_amounts_are_grouped_the_indian_way_and_keep_decimals():
    from equitex.ui import grouped
    assert [grouped(v) for v in (1234567, 0, 12.5, 2410.1234, None, 999)] == ["12,34,567", "0", "12.5", "2,410.1234", None, "999"]

def test_theme_is_light_and_config_file_agrees():
    import tomllib, pathlib
    from equitex import ui
    t = tomllib.loads((pathlib.Path(__file__).parent.parent / ".streamlit/config.toml").read_text())["theme"]
    side = t.pop("sidebar"); assert t == ui._THEME and side == ui._SIDEBAR and t["base"] == "light"
