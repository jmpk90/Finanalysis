"""The Upload page: one place for every file. It recognises each file and replaces the right data."""
import hashlib
import io
import logging

import openpyxl
import streamlit as st

import equitex.ui as ui
from equitex.core import deposits_workbook, merge_deposits, merge_lent, parse_deposits

_log = logging.getLogger("equitex.upload")
RELATIONS = ["Self", "Spouse", "Father", "Mother", "Son", "Daughter", "Other"]


def recognise(name, data):
    """'pdf' | 'deposits' | 'funds' | 'finance' | 'stocks' | 'backup' | None"""
    low = name.lower()
    if low.endswith(".pdf"): return "pdf"
    if low.endswith(".json"): return "backup"
    if low.endswith(".csv"): return "stocks"
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        sheets = [s.lower() for s in wb.sheetnames]
        if "01 profile & income" in sheets: return "finance"
        if {"fd", "rd", "lent"} & set(sheets): return "deposits"
        for ws in wb.worksheets:
            if ws.title.lower() == "how to fill": continue
            for row in ws.iter_rows(max_row=10, values_only=True):
                cells = [str(c).strip().lower() for c in row if c is not None]
                if any(c.startswith(("scheme name", "fund name")) or c == "account id" for c in cells): return "funds"
        return "stocks"
    except Exception:
        _log.warning("Unreadable upload", exc_info=True)
        return None


def read_file(name, data, password=""):
    """{"kind", "title", "error" or the parsed content}. Kept for the session, so ticking a box doesn't read it again."""
    cache = st.session_state.setdefault("_upload_read", {})
    key = hashlib.sha256(data + password.encode() + name.encode()).hexdigest()
    if key not in cache:
        with st.spinner(f"Reading {name}…"):
            cache[key] = _read(name, data, password)
    return cache[key]


def _read(name, data, password):
    from equitex import app, finance, funds
    kind = recognise(name, data)
    try:
        if kind == "stocks":
            rows, broker, note, error = app.read_holdings(name, data)
            return {"kind": kind, "error": error} if error else {"kind": kind, "title": f"{broker}: {len(rows)} stock{'s' if len(rows) != 1 else ''}", "rows": rows, "broker": broker, "note": note}
        if kind == "deposits":
            fds, rds, lent, problems = parse_deposits(data)
            if problems: return {"kind": kind, "error": " ".join(problems[:6])}
            accounts = list(dict.fromkeys(f["account"] for f in fds))
            return {"kind": kind, "title": "Deposits: " + ", ".join(x for x in (f"{len(fds)} FDs" if fds else "", f"{len(rds)} RDs" if rds else "", f"money lent to {len(lent)}" if lent else "") if x),
                    "note": f"Replaces what is stored for: {', '.join(accounts + [r['name'] for r in rds] + [x['name'] for x in lent])}.", "fds": fds, "rds": rds, "lent": lent}
        if kind in ("funds", "pdf"):
            parsed = funds.parse_cas_pdf(data, password) if kind == "pdf" else funds.parse_mf_excel_router(data)
            if not parsed.get("ok"):
                return {"kind": kind, "error": " ".join(parsed.get("errors", [])) or "No funds were found in this file."}
            n = sum(len(f["schemes"]) for f in parsed["folios"])
            who = parsed.get("investor", {}).get("name")
            return {"kind": "funds", "title": f"Mutual funds: {n} funds" + (f" of {who}" if who else ""), "parsed": parsed}
        if kind == "finance":
            profile, warns = finance.import_from_template(io.BytesIO(data))
            return {"kind": kind, "title": "Equitex Finance Template", "profile": profile} if profile else {"kind": kind, "error": " ".join(warns)}
        if kind == "backup":
            return {"kind": kind, "error": "This looks like a backup. Restore it in Settings."}
    except Exception:
        _log.error("Upload could not be read", exc_info=True)
    return {"kind": kind, "error": "This file could not be read. Compare it with the templates below."}


def _options(i, f):
    """The few questions only the user can answer. Returns the choices."""
    from equitex.core import BROKER_NAMES, merge_holdings
    if f["kind"] == "stocks":
        pfs, out = st.session_state.get("portfolios", []), {"broker": f["broker"], "portfolio": 0 if st.session_state.get("portfolios") else None}
        cols = iter(st.columns(3))
        if f["broker"] == "Other broker":
            out["broker"] = next(cols).selectbox("Which broker is this?", BROKER_NAMES, index=BROKER_NAMES.index("Other broker"), key=f"up_broker_{i}")
        if len(pfs) > 1:
            has = [k for k, p in enumerate(pfs) if any(s.get("broker") == out["broker"] for s in p["stocks"])]
            start = has[0] if has else min(st.session_state.get("active_portfolio_idx", 0), len(pfs) - 1)
            out["portfolio"] = next(cols).selectbox("Portfolio", range(len(pfs)), index=start, format_func=lambda k: pfs[k]["name"], key=f"up_pf_{i}")
        if pfs:                                    # say what will disappear before it does
            gone = merge_holdings(pfs[out["portfolio"]]["stocks"], f["rows"], out["broker"])[1]["removed"]
            if gone:
                st.warning(f"{len(gone)} {out['broker']} stock{'s are' if len(gone) > 1 else ' is'} not in this file and will be removed: {', '.join(gone[:8])}{'…' if len(gone) > 8 else ''}.")
        return out
    if f["kind"] == "funds" and not any(x.get("_account_id") for x in f["parsed"]["folios"]):
        from equitex.funds import get_accounts, get_store
        accounts, inv = get_accounts(get_store()), f["parsed"].get("investor", {})
        pan, name = inv.get("pan"), (inv.get("name") or "").strip().lower()
        guess = next((a for a in accounts if pan and accounts[a].get("pan") == pan), None) or next((a for a in accounts if name and accounts[a]["name"].strip().lower() == name), None)
        if not guess and len(accounts) == 1 and not name:
            guess = next(iter(accounts))
        cols, ids = st.columns(3), [*accounts, None]
        target = cols[0].selectbox("Whose funds are these?", ids, index=ids.index(guess), key=f"up_acc_{i}", format_func=lambda a: "Someone new" if a is None else accounts[a]["name"])
        if target is not None: return {"target": target}
        return {"target": None, "name": cols[1].text_input("Name", value=inv.get("name", ""), key=f"up_name_{i}"), "relation": cols[2].selectbox("Relation", RELATIONS, key=f"up_rel_{i}")}
    return {}


def _apply(f, o):
    """Store one file. Returns a sentence for the user, or None if it wasn't saved."""
    from equitex import app, finance, funds
    if f["kind"] == "stocks":
        return app.import_stocks(f["rows"], o["broker"], o["portfolio"])
    if f["kind"] == "funds":
        return funds.import_parsed(f["parsed"], o.get("target"), o.get("name", ""), o.get("relation", "Self"))
    p = finance.get_profile()
    if f["kind"] == "deposits":
        new = dict(p)
        new["fd_list"], new["rd_list"] = merge_deposits(p, f["fds"], f["rds"])
        new["asset_registry"] = merge_lent(p.get("asset_registry", []), f["lent"])
        text = f["title"] + " updated"
        if any(x.get("type") == "FD / RD" for x in new["asset_registry"]):
            text += ". You also have FD / RD rows in Wealth, Assets: delete them there if they are the same deposits"
    else:
        new = finance.merge_template(p, finance.clean_profile(f["profile"])[0])[0]
        text = "Finance template imported"
    st.session_state.fa_profile = new
    if not finance.fa_save():
        return None
    for k in ("fds", "rds", "assets", "loans", "goals"): ui.edited(k)
    return text + "."


def page_upload():
    from equitex.store import notify
    ui.page_header("Upload", "One place for every file. It replaces the old data for you")
    n = st.session_state.setdefault("_upload_n", 0)
    files = st.file_uploader("Drop one or more files here", type=["xlsx", "csv", "pdf"], accept_multiple_files=True, key=f"up_files_{n}")
    ready = []
    if files:
        password = st.text_input("Password of the PDF", type="password", key="up_pw", help="Usually your PAN in capitals") if any(f.name.lower().endswith(".pdf") for f in files) else ""
        for i, file in enumerate(files):
            f = read_file(file.name, file.getvalue(), password)
            with st.container(border=True):
                if f.get("error"):
                    st.markdown(f"**{ui.md(file.name)}**")
                    st.error(f["error"])
                    continue
                st.markdown(f"**{ui.md(f['title'])}** &nbsp; :gray[{ui.md(file.name)}]")
                if f.get("note"): st.caption(f["note"])
                ready.append((f, _options(i, f)))
        if ready and st.button("Update my data", key="up_apply", type="primary"):
            for f, o in ready:
                try:
                    with st.spinner(f"Updating {f['title']}…"):
                        text = _apply(f, o)
                    if text: notify(text, "success")
                except Exception:
                    _log.error("Upload could not be stored", exc_info=True)
                    notify(f"{f['title']} could not be saved. Nothing was changed for it.", "error")
            st.session_state._upload_n = n + 1
            st.session_state.pop("_upload_read", None)
            st.rerun()
    else:
        ui.rows(["<b>Zerodha, Angel One</b><span>Their own holdings Excel, unchanged. Only that broker's stocks are replaced</span>",
                 "<b>Mutual funds</b><span>Your CAS PDF, or the template below</span>",
                 "<b>FD, RD and money lent</b><span>The template below. Accounts in the file are replaced, the rest stays</span>"])

    ui.section("Templates", "Fill one in and upload it above")
    ui.format_downloads(("zerodha", "angel", "generic", "mf"), "up")
    from equitex.finance import get_profile
    p = get_profile()
    lent = [a for a in p.get("asset_registry", []) if a.get("type") == "Money lent"]
    has = bool(p.get("fd_list") or p.get("rd_list") or lent)
    a, _, _ = st.columns([1.35, 1, 1.65])
    a.download_button("FD, RD and money lent" + (" (with my data)" if has else ""), data=deposits_workbook(p.get("fd_list", []), p.get("rd_list", []), lent), file_name="Deposits.xlsx",
                      key="dep_dl", icon=":material/download:", width="stretch", on_click="ignore", disabled=ui.hidden() and has,
                      help="Turn off Hide amounts to download" if ui.hidden() and has else "Change it and upload it again whenever something changes",
                      mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
