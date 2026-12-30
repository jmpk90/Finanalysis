import datetime, io, json
import openpyxl, pytest
from conftest import App, stock, pf

LOAN = {"Loan": "New", "Outstanding": 5}
add = lambda row: lambda rows: rows + [row]

PROFILE = {"self_name": "Asha", "loan_list": [{"name": "Home", "outstanding": 500000, "emi": 5000, "rate": 8, "months": 60}],
           "asset_registry": [{"name": "PPF", "type": "PPF", "value": 90000, "owner": "self"}],
           "monthly_budgets": {"2020-01": {"income": [{"label": "Sal", "amount": 100, "owner": "self"}], "fixed": [], "variable": [], "savings": []}}}

def add_portfolio(a, name):
    return a.click("nav_add_pf").set("text_input", "new_pf_name", name).click("create_pf_btn")

def test_failed_load_pauses_app_then_recovers(db):
    db.put("portfolios", [pf("A"), pf("B")]); db.fail = {"portfolios"}
    a = App(); assert "paused to protect" in a.messages and "nav_add_pf" not in a.keys
    db.fail = set(); a.click("retry_load").ok(); add_portfolio(a, "C").ok()
    assert [p["name"] for p in db.get("portfolios")] == ["A", "B", "C"]

@pytest.mark.parametrize("table", ["profiles", "mf_store"])
def test_any_failed_table_pauses_app(db, table):
    db.fail = {table}; assert "paused to protect" in App().messages

def test_profile_without_name_is_kept(db):
    db.put("profiles", {k: v for k, v in PROFILE.items() if k != "self_name"})
    App("W", w_tabs="Loans").edit("loans", add(LOAN)).ok(); p = db.get("profiles")
    assert len(p["loan_list"]) == 2 and p["asset_registry"] and p["monthly_budgets"]

def test_two_tabs_cannot_overwrite_each_other(db):
    db.put("portfolios", [pf("A")]); t1, t2 = App(), App()
    add_portfolio(t1, "FROM1"); add_portfolio(t2, "FROM2")
    assert [p["name"] for p in db.get("portfolios")] == ["A", "FROM1"]
    assert "another tab" in t2.messages and [p["name"] for p in t2.at.session_state["portfolios"]] == ["A", "FROM1"]
    add_portfolio(t2, "FROM2").ok(); assert len(db.get("portfolios")) == 3

def test_two_first_saves_conflict(db):
    t1, t2 = App(), App(); add_portfolio(t1, "ONE"); add_portfolio(t2, "TWO")
    assert [p["name"] for p in db.get("portfolios")] == ["ONE"]

def test_works_without_version_column(db):
    db.no_version = True; db.put("portfolios", [pf("A")]); t1, t2 = App(), App()
    add_portfolio(t1, "FROM1").ok(); add_portfolio(t2, "FROM2")
    assert [p["name"] for p in db.get("portfolios")] == ["A", "FROM1"]

def test_failed_save_is_reported(db):
    a = App(); db.fail = {"portfolios"}; add_portfolio(a, "X")
    assert "Could not save" in a.messages and "created with" not in a.messages

def template(**cells):
    wb = openpyxl.Workbook()
    for n in ["01 Profile & Income", "02 Assets", "03 Realty & Insurance", "04 Liabilities", "05 Monthly Budget", "06 Goals & Projections"]: wb.create_sheet(n)
    wb["01 Profile & Income"].cell(5, 3).value = "Asha New"; wb["02 Assets"].cell(19, 3).value = 77000
    b = io.BytesIO(); wb.save(b); return b.getvalue()

def test_template_import_keeps_everything_else(db):
    db.put("profiles", {**PROFILE, "self_age": 44})
    App("U").send(("t.xlsx", template())).ok(); p = db.get("profiles")
    assert (p["self_name"], p["epf_balance"], p["self_age"]) == ("Asha New", 77000, 44)
    assert p["loan_list"] and p["asset_registry"] and p["monthly_budgets"]

def test_restore_once_and_session_refreshes(db):
    db.put("profiles", PROFILE); db.put("portfolios", [pf("OLD")])
    bk = json.dumps({"_equitex_backup_version": 1, "portfolios": [pf("NEW")], "profile": {"self_name": "Restored"}, "mf_store": {}})
    a = App("S"); a.upload("restore_upload", "b.json", bk.encode()); assert db.get("portfolios")[0]["name"] == "OLD"
    n = len([c for c in db.calls if c[0] in ("update", "insert")]); a.click("restore_apply").ok()
    assert len([c for c in db.calls if c[0] in ("update", "insert")]) - n == 3
    assert a.at.session_state["fa_profile"]["self_name"] == "Restored" and a.at.session_state["portfolios"][0]["name"] == "NEW"
    a.go("W").tab("w_tabs", "Loans").edit("loans", add(LOAN)).ok(); assert db.get("profiles")["self_name"] == "Restored"

@pytest.mark.parametrize("bad", [{"portfolios": [1]}, {"portfolios": [{"stocks": [5]}]}, {"profile": {"loan_list": "x"}}, {"mf_store": {"accounts": {"a": 1}}}])
def test_damaged_backup_refused(db, bad):
    from equitex.store import check_backup
    assert check_backup(json.dumps({"_equitex_backup_version": 1, **bad}))[0] is None

def test_already_damaged_account_opens(db):
    db.put("portfolios", [1, pf("GOOD", stock("TCS.NS"))]); db.put("profiles", {"loan_list": [3, {"name": "x"}]}); db.put("mf_store", {"accounts": {"a": 2}})
    a = App().ok(); assert [p["name"] for p in a.at.session_state["portfolios"]] == ["GOOD"]
    for p in "PWB": a.go(p).ok()

def test_no_empty_backup(db):
    from streamlit.testing.v1 import AppTest
    db.fail = {"profiles"}
    at = AppTest.from_string("import equitex.store as e, streamlit as st\nst.code(repr(e.export_full_backup()))")
    at.secrets["SUPABASE_URL"] = at.secrets["SUPABASE_KEY"] = "x"; at.session_state["_sb_user_id"] = "u"
    assert at.run().code[0].value == "None"

def test_copy_month_is_independent(db):
    n = datetime.date.today(); mk = f"{n:%Y-%m}"; prev = f"{n.replace(day=1) - datetime.timedelta(1):%Y-%m}"
    db.put("profiles", {"self_name": "A", "monthly_budgets": {prev: PROFILE["monthly_budgets"]["2020-01"]}})
    App("B").click(f"copy_{mk}").edit("budget", add({"Item": "Bonus", "Kind": "Income", "Amount": 500})).ok()
    b = db.get("profiles")["monthly_budgets"]; assert len(b[prev]["income"]) == 1 and len(b[mk]["income"]) == 2

def test_holder_kept_and_delete_needs_a_tick(db):
    db.put("portfolios", [pf("A", stock("TCS.NS"))]); a = App("P").click("refresh_0").ok(); assert db.get("portfolios")[0]["holder"] == "Dad"
    a.click("edit_btn_0"); assert a.at.button(key="yes_del_0").disabled
    a.at.checkbox(key="sure_del_0").check().run(); a.click("yes_del_0").ok(); assert db.get("portfolios") == []

def test_delete_everything(db):
    db.put("portfolios", [pf("A")]); db.put("profiles", PROFILE); a = App("S")
    a.at.checkbox(key="confirm_delete_all").check().run(); a.click("delete_all_btn").ok()
    assert not db.rows and "Everything was deleted" in a.messages and a.at.session_state["portfolios"] == []

def test_edit_loan_saves_only_on_save(db):
    from conftest import EDITS
    change = lambda rows: [{**rows[0], "Outstanding": 1}]
    db.put("profiles", PROFILE); EDITS["loans"] = change; a = App("W", w_tabs="Loans").ok()
    assert db.get("profiles")["loan_list"][0]["outstanding"] == 500000
    a.edit("loans", change).ok(); l = db.get("profiles")["loan_list"][0]; assert l["outstanding"] == 1 and l["emi"] == 5000

def test_daily_net_worth_is_recorded_once_and_quietly(db):
    db.put("profiles", PROFILE); t1, t2 = App("D"), App("D"); t = datetime.date.today().isoformat()
    assert db.get("profiles")["nw_history"] == {t: -410000}
    n = len([c for c in db.calls if c[0] == "update"]); t1.go("D"); t2.go("D").ok(); assert len([c for c in db.calls if c[0] == "update"]) == n and "another tab" not in t2.messages
    p = db.get("profiles"); p["nw_history"] = {"2026-01-01": 5}; db.put("profiles", p)
    t3 = App("D").ok(); assert len(db.get("profiles")["nw_history"]) == 2 and t3.at.get("plotly_chart")
