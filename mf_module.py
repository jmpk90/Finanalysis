"""
EQUITEX PRO — Mutual Fund & CAS Portfolio Module
==================================================
• Multi-account: import CAS statements for self + spouse + family
• casparser library for CDSL / NSDL / CAMS / KFintech PDF parsing
• pdfplumber fallback regex parser if casparser not installed
• Live NAV via mfapi.in (AMFI, free, no key needed)
• Fund search by name → auto-link AMFI scheme code
• Per-account and combined portfolio views
• Returns analysis: absolute, CAGR, XIRR estimate, period NAVs
• Auto-syncs totals → Finance Advisor
"""

import streamlit as st
import os, re, io, datetime, tempfile, time
import requests
import html as _html
import logging

from equitex_core import (clean_mf_store, fund_value, fund_words, fund_xirr,
                          month_year_to_iso, num, plan_of, to_date)

import equitex_ui as ui

_log = logging.getLogger("equitex.mf")


def esc(v):
    """HTML-escape user/PDF-derived text before it goes into unsafe_allow_html markup."""
    return _html.escape("" if v is None else str(v), quote=True)

# ── Constants ─────────────────────────────────────────────────
MFAPI_LATEST = "https://api.mfapi.in/mf/{}/latest"
AMFI_NAVALL  = "https://portal.amfiindia.com/spages/NAVAll.txt"   # official list: ISIN → scheme code, NAV
MFAPI_HIST   = "https://api.mfapi.in/mf/{}"
CACHE_TTL    = 3600

MF_CATEGORIES = [
    "Large Cap","Mid Cap","Small Cap","Flexi Cap","Multi Cap",
    "ELSS (Tax Saver)","Index Fund","ETF","Debt / Liquid",
    "Hybrid / Balanced","International","Sectoral / Thematic","Other"
]

ACCOUNT_RELATIONS = ["Self","Spouse","Father","Mother","Son","Daughter","Other"]

# ── Disk persistence ──────────────────────────────────────────
def get_store() -> dict:
    from equitex_store import get_mf_store
    store, problems = clean_mf_store(get_mf_store())
    if problems:
        _log.warning("Stored mutual funds needed repair: %s", problems)
    st.session_state.mf_store = store
    return store

def save_store(store: dict):
    st.session_state.mf_store = store
    from equitex_store import save_mf_store
    return save_mf_store(store)

# ── Account helpers ───────────────────────────────────────────
def get_accounts(store: dict) -> dict:
    return store.setdefault("accounts", {})

def all_funds(store: dict) -> list:
    out = []
    for acc_id, acc in store.get("accounts", {}).items():
        for i, f in enumerate(acc.get("funds", [])):
            out.append({**f, "_account_id": acc_id, "_idx": i,
                        "_account_name": acc.get("name", acc_id),
                        "_relation": acc.get("relation", "")})
    for i, f in enumerate(store.get("funds", [])):
        out.append({**f, "_account_id": "manual", "_idx": i,
                    "_account_name": "Manual", "_relation": "Self"})
    return out

def fund_list(store: dict, acc_id: str) -> list:
    """The stored (editable) list a fund from all_funds() belongs to."""
    if acc_id == "manual":
        return store.setdefault("funds", [])
    return store["accounts"][acc_id].setdefault("funds", [])

# ── NAV sources ───────────────────────────────────────────────
# The cached functions raise on failure: Streamlit caches only successful results,
# so a network blip is retried on the next attempt instead of being remembered.
@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def _search_funds(q):
    r = requests.get("https://api.mfapi.in/mf/search", params={"q": q}, timeout=8)
    r.raise_for_status()
    return r.json()[:50]

def search_funds(q: str) -> list:
    if len(q) < 3: return []
    try:
        return _search_funds(q)
    except Exception:
        _log.warning("Fund search failed", exc_info=True)
        return []

@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def _latest_nav(code):
    r = requests.get(MFAPI_LATEST.format(code), timeout=8)
    r.raise_for_status()
    d = r.json()["data"][0]
    return {"nav": float(d["nav"]), "date": d["date"]}

def fetch_latest_nav(code) -> dict:
    hit = amfi_index()["by_code"].get(str(code))
    if hit:
        return {"nav": hit["nav"], "date": hit["date"]}
    try:
        return _latest_nav(code)
    except Exception:
        _log.warning("NAV lookup failed for %s", code, exc_info=True)
        return {}

@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def _nav_history(code):
    r = requests.get(MFAPI_HIST.format(code), timeout=12)
    r.raise_for_status()
    return r.json()["data"]

def fetch_nav_history(code, days=400) -> list:
    """Newest first, covering the last N calendar days."""
    try:
        cutoff = datetime.date.today() - datetime.timedelta(days=days)
        return [h for h in _nav_history(code) if (to_date(h["date"]) or datetime.date.min) >= cutoff]
    except Exception:
        _log.warning("NAV history failed for %s", code, exc_info=True)
        return []

def parse_amfi(text: str) -> dict:
    """AMFI NAVAll.txt → {"by_isin": {...}, "by_code": {...}}"""
    by_isin, by_code = {}, {}
    for line in text.splitlines():
        c = [x.strip() for x in line.split(";")]
        if len(c) < 6 or not c[0].isdigit() or num(c[-2]) <= 0:
            continue
        rec = {"code": int(c[0]), "name": c[3], "nav": num(c[-2]), "date": c[-1]}
        by_code[c[0]] = rec
        for isin in c[1:3]:
            if re.fullmatch(r"IN[A-Z0-9]{10}", isin):
                by_isin[isin] = rec
    return {"by_isin": by_isin, "by_code": by_code}

@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def _amfi_download():
    r = requests.get(AMFI_NAVALL, timeout=20)
    r.raise_for_status()
    idx = parse_amfi(r.text)
    if len(idx["by_code"]) < 100:
        raise ValueError("AMFI list looks incomplete")
    return idx

_amfi_retry_at = 0.0

def amfi_index() -> dict:
    global _amfi_retry_at
    if time.time() < _amfi_retry_at:               # one slow failure must not repeat per fund
        return {"by_isin": {}, "by_code": {}}
    try:
        return _amfi_download()
    except Exception:
        _amfi_retry_at = time.time() + 60
        _log.warning("AMFI NAV list unavailable", exc_info=True)
        return {"by_isin": {}, "by_code": {}}

def resolve_scheme(name, isin="", amfi="", known_nav=0.0):
    """AMFI scheme code for exactly this fund and plan, or None.

    ISIN is definitive. A name match is used only if the Direct/Regular and
    Growth/IDCW variants agree and the NAV is near the statement's — a wrong plan
    would silently misprice the holding."""
    idx = amfi_index()
    if isin and isin in idx["by_isin"]:
        return idx["by_isin"][isin]["code"]
    if str(amfi or "").isdigit():
        return int(amfi)
    want, plan = fund_words(name), plan_of(name)
    if not want:
        return None
    best = None
    for r in search_funds(" ".join(str(name).split()[:4])):
        cand = r.get("schemeName", "")
        got = fund_words(cand)
        score = len(want & got) / len(want | got) if got else 0
        if plan_of(cand) == plan and score >= 0.75 and (best is None or score > best[0]):
            best = (score, r["schemeCode"])
    if not best:
        return None
    if known_nav > 0:
        nav = fetch_latest_nav(best[1]).get("nav", 0)
        if not nav or not 0.7 <= nav / known_nav <= 1.4:
            return None
    return best[1]

# ── Financial calcs ───────────────────────────────────────────
def abs_ret(inv, cur):
    return (cur - inv) / inv * 100 if inv > 0 else 0.0

def nav_period_ret(history, days):
    """Return over the last N calendar days, or None if history is too short."""
    pts = [(to_date(h.get("date")), num(h.get("nav"))) for h in history]
    pts = [(d, n) for d, n in pts if d and n > 0]
    if not pts: return None
    latest_d, latest = max(pts)
    target = latest_d - datetime.timedelta(days=days)
    older = [x for x in pts if x[0] <= target]
    if not older: return None
    past = max(older)[1]
    return (latest - past) / past * 100

def fmt(n):
    return ui.short(n)

def mask_pan(pan):
    """Show only the last 4 characters of a PAN — the rest is masked
    since PAN is a sensitive personal identifier, not something that
    needs to be fully visible on screen for day-to-day use."""
    pan = str(pan or "").strip()
    if len(pan) < 5:
        return pan if pan else "N/A"
    return "•" * (len(pan) - 4) + pan[-4:]

# ══════════════════════════════════════════════════════════════
# CAS PARSING
# ══════════════════════════════════════════════════════════════


def parse_generic_mf_holdings(file_bytes: bytes) -> dict:
    """Parser for a real-world flat MF holdings export — one row per fund,
    columns like Scheme Name / ISIN / Folio No. / Closing Bal (Units) /
    NAV / Cumulative Amount Invested / Valuation. No 'Account ID' column
    (unlike the bespoke EQUITEX template), so everything goes into one
    default account."""
    try:
        import openpyxl, io as _io, re as _re
        wb = openpyxl.load_workbook(_io.BytesIO(file_bytes), data_only=True)

        ws, header_row_idx, col = None, None, {}
        for sheet in wb.sheetnames:
            w = wb[sheet]
            for i, row in enumerate(w.iter_rows(min_row=1, max_row=10, values_only=True), start=1):
                cells = [str(c).strip().lower() if c else "" for c in row]
                if any("scheme name" in c or "fund name" in c for c in cells) and \
                   any("closing bal" in c or "closing units" in c for c in cells):
                    ws, header_row_idx = w, i
                    for idx, h in enumerate(row):
                        hl = _re.sub(r'\s+', ' ', str(h or '').lower().replace("(", "").replace(")", ""))
                        if "scheme name" in hl or "fund name" in hl: col["name"] = idx
                        elif "isin" in hl: col["isin"] = idx
                        elif "folio" in hl: col["folio"] = idx
                        elif "closing bal" in hl or "closing units" in hl: col["units"] = idx
                        elif hl.startswith("nav"): col["nav"] = idx
                        elif "cumulative amount" in hl or "invested" in hl or "cost" in hl: col["cost"] = idx
                        elif "valuation" in hl: col["value"] = idx
                    break
            if ws:
                break

        if not ws:
            return {"ok": False, "errors": ["Couldn't find Scheme Name / Closing Bal columns in any sheet."]}

        schemes = []
        for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
            name = row[col["name"]] if "name" in col else None
            if not name or str(name).strip().lower() in ("", "grand total", "total"):
                continue
            units = float(row[col["units"]] or 0) if "units" in col else 0.0
            if units <= 0:
                continue
            schemes.append({
                "scheme": str(name)[:80],
                "isin":   str(row[col["isin"]]).strip() if "isin" in col and row[col["isin"]] else "",
                "folio":  str(row[col["folio"]]).strip() if "folio" in col and row[col["folio"]] else "",
                "amc": "", "amfi": "",
                "units": round(units, 3),
                "nav":   float(row[col["nav"]] or 0) if "nav" in col else 0.0,
                "cost":  float(row[col["cost"]] or 0) if "cost" in col else 0.0,
                "value": float(row[col["value"]] or 0) if "value" in col else 0.0,
                "valuation_date": "",
            })

        if not schemes:
            return {"ok": False, "errors": ["Found the header row, but no fund rows below it."]}

        return {
            "ok": True, "source": "generic_excel", "file_type": "EXCEL",
            "investor": {"name": "", "pan": "", "email": "", "mobile": ""},
            "statement_period": {"from": "", "to": ""},
            "folios": [{
                "folio": "IMPORTED", "amc": "Multiple", "pan": "",
                "_account_id": "SELF_IMPORT", "_account_name": "My Holdings", "_relation": "Self",
                "schemes": schemes,
            }],
        }
    except Exception:
        _log.error("Holdings Excel parse failed", exc_info=True)
        return {"ok": False, "errors": ["Couldn't read that Excel file. Please check it is an unmodified export."]}


def parse_mf_excel_router(file_bytes: bytes) -> dict:
    """Try the bespoke EQUITEX template first (Account ID-based), then
    fall back to a real-world flat holdings export (Scheme Name-based)."""
    result = parse_mf_excel(file_bytes)
    if result.get("ok"):
        return result
    fallback = parse_generic_mf_holdings(file_bytes)
    if fallback.get("ok"):
        return fallback
    # Neither matched — surface both error sets so the user knows what was tried
    return {"ok": False, "errors": (result.get("errors", [])) + (fallback.get("errors", []))}


def parse_mf_excel(file_bytes: bytes) -> dict:
    """Parse EQUITEX PRO Excel template — reads Portfolio Summary sheet."""
    try:
        import openpyxl, io as _io, re as _re
        wb = openpyxl.load_workbook(_io.BytesIO(file_bytes), data_only=True)

        def _sheet(*names):
            low = {s.lower().replace(" ",""): s for s in wb.sheetnames}
            for n in names:
                k = n.lower().replace(" ","")
                if k in low: return wb[low[k]]
            return None

        def _v(c): return str(c.value).strip() if c.value is not None else ""
        def _n(c):
            v = c.value
            if v is None: return 0.0
            if isinstance(v,(int,float)): return float(v)
            try: return float(str(v).replace(",","").replace("₹","").strip())
            except: return 0.0

        # ── Accounts ──────────────────────────────────
        accs = {}
        ws_a = _sheet("accounts")
        if ws_a:
            for row in ws_a.iter_rows(min_row=3):
                cs = list(row)
                if not cs or cs[0].value is None: continue
                aid = _v(cs[0])
                if not aid or aid.lower()=="account id": continue
                accs[aid] = {
                    "name":     _v(cs[1]) if len(cs)>1 else "",
                    "relation": _v(cs[2]) if len(cs)>2 else "Self",
                    "pan":      _v(cs[3]) if len(cs)>3 else "",
                }

        # ── Portfolio Summary (primary) ────────────────
        by_acc = {}
        ws_s = _sheet("portfoliosummary","portfolio summary","portfolio")
        if ws_s:
            hrow = None
            for r in ws_s.iter_rows(min_row=1, max_row=8):
                for c in r:
                    if str(c.value or "").strip().lower() in ("account id","closing units","isin"):
                        hrow = c.row; break
                if hrow: break
            if hrow:
                col = {}
                for c in ws_s[hrow]:
                    h = _re.sub(r'\s+',' ', str(c.value or "").lower().replace("(","").replace(")","").strip())
                    if "account id"    in h: col["aid"]      = c.column
                    if "fund name"     in h: col["name"]     = c.column
                    if "isin"          in h: col["isin"]     = c.column
                    if "folio"         in h: col["folio"]    = c.column
                    if "closing units" in h: col["units"]    = c.column
                    if "invested"      in h: col["invested"] = c.column
                    if "fund house"    in h: col["amc"]      = c.column
                for row in ws_s.iter_rows(min_row=hrow+1):
                    cs = list(row)
                    if not cs: continue
                    aid  = _v(cs[col["aid"]-1])  if "aid"  in col else ""
                    name = _v(cs[col["name"]-1]) if "name" in col else ""
                    if not aid or not name: continue
                    u = _n(cs[col["units"]-1])    if "units"    in col else 0.0
                    i = _n(cs[col["invested"]-1]) if "invested" in col else 0.0
                    if u <= 0: continue
                    by_acc.setdefault(aid, []).append({
                        "scheme": name[:80],
                        "isin":   _v(cs[col["isin"]-1])  if "isin"  in col else "",
                        "folio":  _v(cs[col["folio"]-1]) if "folio" in col else "",
                        "amc":    _v(cs[col["amc"]-1])   if "amc"   in col else "",
                        "amfi":"", "units":round(u,3), "nav":0.0,
                        "value":0.0, "cost":i, "valuation_date":"",
                        "_account_id": aid,
                    })

        # ── Transactions fallback ──────────────────────
        if not by_acc:
            ws_t = _sheet("transactions")
            if ws_t:
                hrow=None
                for r in ws_t.iter_rows(min_row=1,max_row=8):
                    for c in r:
                        if str(c.value or "").strip().lower() in ("account id","transaction type"):
                            hrow=c.row; break
                    if hrow: break
                if hrow:
                    hdr={}
                    for c in ws_t[hrow]:
                        h=_re.sub(r'\s+',' ',str(c.value or "").lower().replace("(","").replace(")","").strip())
                        hdr[h]=c.column
                    COL={}
                    for canon,variants in {
                        "aid":   ["account id"],
                        "house": ["fund house"],
                        "name":  ["fund name & plan","fund name","scheme"],
                        "isin":  ["isin"],"folio":["folio / ucc","folio"],
                        "type":  ["transaction type"],
                        "amt":   ["amount ₹","amount rs","amount"],
                        "nav":   ["nav ₹","nav rs","nav"],
                        "units": ["units"],
                    }.items():
                        for v in variants:
                            if v in hdr: COL[canon]=hdr[v]; break
                    PURCH={"sip purchase","lumpsum purchase","switch in","dividend reinvestment","opening balance"}
                    ledger={}
                    for row in ws_t.iter_rows(min_row=hrow+1):
                        cs=list(row)
                        if not cs: continue
                        gv=lambda k: _v(cs[COL[k]-1]) if k in COL else ""
                        gn=lambda k: _n(cs[COL[k]-1]) if k in COL else 0.0
                        aid=gv("aid"); nm=gv("name")
                        if not aid or not nm: continue
                        isin=gv("isin"); tx=gv("type").lower()
                        uv=gn("units"); nv=gn("nav"); av=gn("amt")
                        fk=(aid,isin or nm)
                        if fk not in ledger:
                            ledger[fk]={"aid":aid,"name":nm,"isin":isin,"folio":gv("folio"),
                                "house":gv("house"),"open":0.0,"close":None,
                                "pu":0.0,"ru":0.0,"inv":0.0,"nav":0.0}
                        rd=ledger[fk]
                        if nv>0: rd["nav"]=nv
                        if tx=="opening balance": rd["open"]=uv
                        elif tx=="closing balance": rd["close"]=uv
                        elif tx in PURCH: rd["pu"]+=uv; rd["inv"]+=av if av>0 else uv*nv
                        elif tx in ("redemption","switch out"): rd["ru"]+=uv
                    for fk,rd in ledger.items():
                        cl=rd["close"] if rd["close"] is not None else rd["open"]+rd["pu"]-rd["ru"]
                        if cl<=0: continue
                        cost=rd["inv"] if rd["inv"]>0 else round(cl*rd["nav"],2)
                        by_acc.setdefault(rd["aid"],[]).append({
                            "scheme":rd["name"][:80],"isin":rd["isin"],"amfi":"",
                            "folio":rd["folio"],"amc":rd["house"],
                            "units":round(cl,3),"nav":rd["nav"],
                            "value":round(cl*rd["nav"],2) if rd["nav"]>0 else 0.0,
                            "cost":cost,"valuation_date":"","_account_id":rd["aid"],
                        })

        if not by_acc:
            return {"ok":False,"errors":["No fund data found. Fill Portfolio Summary sheet."]}

        folios=[]
        for aid,schemes in by_acc.items():
            ai=accs.get(aid,{})
            folios.append({"folio":aid,"amc":"Multiple","pan":ai.get("pan",""),
                "_account_id":aid,"_account_name":ai.get("name",aid),
                "_relation":ai.get("relation","Self"),"schemes":schemes})

        fa=next(iter(accs.values()),{})
        tf=sum(len(x["schemes"]) for x in folios)
        return {"ok":True,"source":"excel_template","file_type":"EXCEL",
            "investor":{"name":fa.get("name",""),"pan":fa.get("pan",""),"email":"","mobile":""},
            "statement_period":{"from":"","to":""},"folios":folios,
            "errors":[]}

    except Exception:
        _log.error("Excel parse failed", exc_info=True)
        return {"ok":False,"errors":["Couldn't read that Excel file. Check it matches the template and try again."]}

def parse_cas_pdf(file_bytes: bytes, password: str = "") -> dict:
    """
    Parse CDSL/NSDL CAS PDF.
    Tries several text extractors with our own CDSL parser, then casparser.
    """
    errors  = []
    raw_text = None

    # ── helper: try all pdfplumber modes without crashing on color PDFs ──
    def _try_pdfplumber(source):
        import pdfplumber
        open_kw = {}
        if password and password.strip():
            open_kw["password"] = password.strip()
        pages = []
        with pdfplumber.open(source, **open_kw) as pdf:
            for pg in pdf.pages:
                t = None
                # Mode 1: extract_words (bypasses DeviceRGB/Decimal crash)
                try:
                    words = pg.extract_words(x_tolerance=3, y_tolerance=3,
                                             keep_blank_chars=False, use_text_flow=True)
                    if words:
                        from itertools import groupby
                        ws = sorted(words, key=lambda w: (round(w["top"] / 5) * 5, w["x0"]))
                        lines = [" ".join(w["text"] for w in g)
                                 for _, g in groupby(ws, key=lambda w: round(w["top"] / 5) * 5)]
                        t = "\n".join(lines)
                except Exception:
                    pass
                # Mode 2: extract_text_simple
                if not t:
                    try:
                        t = pg.extract_text_simple()
                    except Exception:
                        pass
                # Mode 3: plain extract_text
                if not t:
                    try:
                        t = pg.extract_text()
                    except Exception:
                        pass
                if t:
                    pages.append(t)
        return "\n".join(pages)

    # ── 1. pdfminer — most robust, handles CDSL color PDFs natively ──────
    try:
        from pdfminer.high_level import extract_text as _pdfminer_extract
        from pdfminer.layout import LAParams
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp.write(file_bytes)
                tmp_path = tmp.name
            raw_text = _pdfminer_extract(tmp_path, password=password or "", laparams=LAParams())
        finally:
            if tmp_path:
                try: os.unlink(tmp_path)
                except Exception: pass
        if raw_text and raw_text.strip():
            _log.info("Parsed via pdfminer")
    except ImportError:
        pass
    except Exception as e:
        errors.append(f"pdfminer: {type(e).__name__} {e}"); _log.warning("pdfminer failed", exc_info=True)

    # ── 2. pypdf ──────────────────────────────────────────────────────────
    if not (raw_text and raw_text.strip()):
        try:
            import pypdf
            reader = pypdf.PdfReader(io.BytesIO(file_bytes))
            if reader.is_encrypted and password:
                reader.decrypt(password)
            pages = []
            for pg in reader.pages:
                t = pg.extract_text()
                if t: pages.append(t)
            raw_text = "\n".join(pages)
            if raw_text and raw_text.strip():
                _log.info("Parsed via pypdf")
        except ImportError:
            pass
        except Exception as e:
            errors.append(f"pypdf: {type(e).__name__} {e}"); _log.warning("pypdf failed", exc_info=True)

    # ── 3. pdfplumber (temp file) ─────────────────────────────────────────
    if not (raw_text and raw_text.strip()):
        try:
            import pdfplumber
            tmp_path = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                    tmp.write(file_bytes)
                    tmp_path = tmp.name
                raw_text = _try_pdfplumber(tmp_path)
                if raw_text and raw_text.strip():
                    _log.info("Parsed via pdfplumber")
            finally:
                if tmp_path:
                    try: os.unlink(tmp_path)
                    except Exception: pass
        except ImportError:
            errors.append("pdfplumber not installed — run: pip install pdfplumber")
        except Exception as e:
            errors.append(f"pdfplumber: {type(e).__name__} {e}"); _log.warning("pdfplumber failed", exc_info=True)

    # ── 4. pymupdf (fitz) ─────────────────────────────────────────────────
    if not (raw_text and raw_text.strip()):
        try:
            import fitz
            doc = fitz.open(stream=file_bytes, filetype="pdf")
            if doc.is_encrypted and password:
                doc.authenticate(password)
            pages = [pg.get_text("text") for pg in doc]
            doc.close()
            raw_text = "\n".join(pages)
            if raw_text and raw_text.strip():
                _log.info("Parsed via pymupdf")
        except ImportError:
            pass
        except Exception as e:
            errors.append(f"pymupdf: {type(e).__name__} {e}"); _log.warning("pymupdf failed", exc_info=True)

    # ── Parse whatever text we got ────────────────────────────────────────
    if raw_text and raw_text.strip():
        result = _parse_cdsl_text(raw_text)
        if result.get("ok"):
            result["errors"] = []
            return result

    # CAMS / KFintech statements (and CDSL/NSDL layouts the parser above doesn't know)
    result, reason = _parse_with_casparser(file_bytes, password)
    if result:
        return result
    if raw_text and raw_text.strip():
        errors = ["No mutual fund rows were recognised in this statement."]
    elif reason == "password" or any("password" in e.lower() or "decrypt" in e.lower() for e in errors):
        errors = ["The PDF is password-protected and that password didn't work."]
    else:
        errors = ["No text could be read from this PDF. It may be a scan."]

    return {
        "ok": False, "source": "error",
        "investor": {}, "folios": [],
        "statement_period": {}, "file_type": "",
        "errors": errors,
    }


def casdata_to_parsed(raw) -> dict:
    """casparser result (CAMS/KFintech or NSDL/CDSL) → our common structure."""
    g = lambda o, k, d="": getattr(o, k, None) or d
    folios = []
    for folio in g(raw, "folios", []):
        schemes = []
        for s in g(folio, "schemes", []):
            val, units = g(s, "valuation", None), num(g(s, "close", 0))
            if units <= 0:
                continue
            flows, tx = [], g(s, "transactions", [])
            for t in tx:
                kind, amt = str(getattr(t.type, "value", t.type)).upper(), num(t.amount)
                if amt and not any(k in kind for k in ("REINVEST", "TAX", "SEGREGATION", "MISC", "UNKNOWN", "REVERSAL")):
                    # purchases are positive in the statement; a payout is money received
                    flows.append([str(t.date), abs(amt) if "PAYOUT" in kind else -amt])
            # Cash flows give an exact XIRR only if they start from zero units.
            complete = bool(flows) and num(g(s, "open", 0)) == 0 and not any(
                k in str(getattr(t.type, "value", t.type)).upper() for t in tx
                for k in ("REVERSAL", "GIFT", "TRANSMISSION", "MERGER", "UNKNOWN"))
            nav, value = num(g(val, "nav", 0)), num(g(val, "value", 0))
            schemes.append({
                "scheme": str(g(s, "scheme")), "isin": str(g(s, "isin")), "amfi": str(g(s, "amfi")),
                "units": units, "nav": nav, "value": value or units * nav, "cost": num(g(val, "cost", 0)),
                "valuation_date": str(g(val, "date")), "flows": flows if complete else [],
            })
        if schemes:
            folios.append({"folio": str(g(folio, "folio")), "amc": str(g(folio, "amc")),
                           "pan": str(g(folio, "PAN")), "schemes": schemes})
    for acc in g(raw, "accounts", []):                       # demat statements
        rows = [{"scheme": str(g(m, "name") or g(m, "isin")), "isin": str(g(m, "isin")), "amfi": str(g(m, "amfi")),
                 "units": num(g(m, "balance", 0)), "nav": num(g(m, "nav", 0)), "value": num(g(m, "value", 0)),
                 "cost": num(g(m, "total_cost", 0)), "folio": str(g(m, "folio")), "valuation_date": ""}
                for m in g(acc, "mutual_funds", [])]
        rows = [r for r in rows if r["units"] > 0]
        if rows:
            owner = (g(acc, "owners", []) or [None])[0]
            folios.append({"folio": "", "amc": "", "pan": str(g(owner, "PAN")), "schemes": rows})
    info, per = g(raw, "investor_info", None), g(raw, "statement_period", None)
    pans = {f["pan"] for f in folios if f["pan"]}
    return {
        "ok": bool(folios), "source": "casparser", "folios": folios, "errors": [],
        "investor": {"name": str(g(info, "name")), "email": "", "mobile": "",
                     "pan": pans.pop() if len(pans) == 1 else ""},
        "statement_period": {"from": str(g(per, "from_")), "to": str(g(per, "to"))},
        "file_type": str(getattr(getattr(raw, "file_type", "CAS"), "value", getattr(raw, "file_type", "CAS"))),
    }


def _parse_with_casparser(file_bytes, password):
    """(parsed or None, reason)"""
    try:
        import casparser
        from casparser.exceptions import IncorrectPasswordError
    except ImportError:
        _log.warning("casparser is not installed; CAMS/KFintech statements can't be read")
        return None, "missing"
    try:
        parsed = casdata_to_parsed(casparser.read_cas_pdf(io.BytesIO(file_bytes), password or ""))
        return (parsed, "") if parsed["ok"] else (None, "empty")
    except IncorrectPasswordError:
        return None, "password"
    except Exception:
        _log.warning("casparser could not read the statement", exc_info=True)
        return None, "unreadable"


def _parse_cdsl_text(text: str) -> dict:
    """
    Dedicated CDSL CAS PDF parser.

    The CDSL PDF has two useful sections:
      A) Account Details — lists AMC Name, Scheme Name, ISIN, Folio for each fund
      B) Holdings Summary Table — tabular rows with ISIN, folio, units, NAV, invested, value

    We build the scheme name & AMC from section A, and units/NAV/values from section B.
    The ISIN is the reliable join key between both sections.
    """
    # Strip non-ASCII (handles Hindi/Devanagari overlay text in CDSL PDFs)
    clean = re.sub(r'[^\x00-\x7F]+', ' ', text)
    clean = re.sub(r'[ \t]+', ' ', clean)

    errors = []

    # ── Investor info ─────────────────────────────────────────
    investor = {"name": "", "email": "", "pan": "", "mobile": ""}
    m = re.search(r'([A-Z][A-Z ]{3,40})\s*\(\s*PAN\s*[:\s]+([A-Z]{5}\d{4}[A-Z])\s*\)', clean)
    if m:
        investor["name"] = m.group(1).strip()
        investor["pan"]  = m.group(2).strip()
    else:
        m = re.search(r'PAN\s*[:\s]+([A-Z]{5}\d{4}[A-Z])', clean)
        if m: investor["pan"] = m.group(1).strip()
    m = re.search(r'Email\s*[Ii]d?\s*[:\s]+([\w.\-+]+@[\w.\-]+)', clean)
    if m: investor["email"] = m.group(1).strip()
    m = re.search(r'Mobile\s*No\s*[:\s]+(\d[\dX]{9})', clean, re.I)
    if m: investor["mobile"] = m.group(1).strip()

    # ── Statement period ──────────────────────────────────────
    period = {"from": "", "to": ""}
    m = re.search(
        r'(?:from|FROM)\s+(\d{2}[/-][A-Za-z]{3}[/-]\d{4}|\d{2}-\d{2}-\d{4})'
        r'.{0,30}?(?:to|TO)\s+(\d{2}[/-][A-Za-z]{3}[/-]\d{4}|\d{2}-\d{2}-\d{4})',
        clean, re.I
    )
    if m: period = {"from": m.group(1), "to": m.group(2)}

    file_type = "CDSL" if "CDSL" in clean else ("NSDL" if "NSDL" in clean else "CAS")

    # ── Build ISIN → scheme name lookup from Account Details ──
    # Pattern: "Scheme Name : <Name> Scheme Code : <CODE>"
    # then "ISIN : INF..."
    isin_to_scheme = {}
    isin_to_amc    = {}
    isin_to_folio  = {}

    for m in re.finditer(r'AMC Name\s*:\s*([^\n]+)', clean):
        amc_name = m.group(1).strip()
        # Scan forward up to 600 chars for Scheme Name and ISIN
        ctx = clean[m.start(): m.start()+600]
        sm = re.search(r'Scheme Name\s*:\s*(.*?)(?:Scheme Code|ISIN)', ctx, re.S)
        im = re.search(r'ISIN\s*:\s*(IN[FE][A-Z0-9]{9})', ctx)
        fm = re.search(r'Folio\s*No\s*:\s*([\w/]+)', ctx)
        if im:
            isin = im.group(1)
            if isin not in isin_to_amc:
                isin_to_amc[isin] = amc_name
            if sm and isin not in isin_to_scheme:
                scheme_raw = re.sub(r'\s+', ' ', sm.group(1)).strip()
                isin_to_scheme[isin] = scheme_raw
            if fm and isin not in isin_to_folio:
                isin_to_folio[isin] = fm.group(1)

    # ── Parse holdings table rows ─────────────────────────────
    # Row format (one line):  ISIN  folio  units  nav  invested  valuation  pl  pl%
    ISIN_ROW = re.compile(
        r'\b(IN[FE][A-Z0-9]{9})\b\s+'
        r'([\d]+(?:/[\d]+)?)\s+'   # folio number
        r'([\d,]+\.\d+)\s+'        # closing balance (units) — must have decimal
        r'([\d,]+\.?\d*)\s+'       # NAV
        r'([\d,]+\.?\d*)\s+'       # cumulative invested
        r'([\d,]+\.?\d*)\s+'       # valuation
        r'(-?[\d,]+\.?\d*)\s+'     # unrealised P/L
        r'(-?[\d,]+\.?\d*)'        # unrealised P/L %
    )

    funds_raw = []
    seen = set()
    for m in ISIN_ROW.finditer(clean):
        isin  = m.group(1)
        folio = m.group(2)
        key   = (isin, folio)
        if key in seen: continue
        seen.add(key)

        try:
            units    = float(m.group(3).replace(',', ''))
            nav      = float(m.group(4).replace(',', ''))
            invested = float(m.group(5).replace(',', ''))
            value    = float(m.group(6).replace(',', ''))
        except Exception:
            continue

        if units <= 0 or value <= 0:
            continue

        # Scheme name: prefer account-details lookup, fall back to surrounding text
        scheme = isin_to_scheme.get(isin, '')
        if not scheme:
            pre = clean[max(0, m.start()-300): m.start()]
            pre_lines = [l.strip() for l in pre.split('\n')
                         if l.strip() and len(l.strip()) > 4
                         and not re.match(r'^[\d\s,.%\-]+$', l.strip())
                         and not re.match(r'^(Page |INR|Profit|Cumul|Closing|Opening|Stamp|ISIN|Grand|Scheme)', l.strip(), re.I)]
            if pre_lines:
                scheme = re.sub(r'^[A-Z0-9]{2,6}\s*-\s*', '', ' '.join(pre_lines[-3:])).strip()

        funds_raw.append({
            "scheme":         (scheme or isin)[:80],
            "isin":           isin,
            "amfi":           "",
            "units":          units,
            "nav":            nav,
            "value":          value,
            "cost":           invested,
            "valuation_date": period.get("to", ""),
            "_amc":           isin_to_amc.get(isin, ""),
            "_folio":         folio,
        })

    if not funds_raw:
        errors.append("No fund rows found in holdings table. "
                      "The PDF may need pymupdf for better text extraction: pip install pymupdf")

    # ── Group into folios by folio number ────────────────────
    folio_groups: dict = {}
    for s in funds_raw:
        fkey = s.get("_folio", "unknown")
        if fkey not in folio_groups:
            folio_groups[fkey] = {
                "folio":   fkey,
                "amc":     s.get("_amc", ""),
                "pan":     investor.get("pan", ""),
                "schemes": []
            }
        clean_s = {k: v for k, v in s.items() if not k.startswith("_")}
        folio_groups[fkey]["schemes"].append(clean_s)

    folios = list(folio_groups.values())

    return {
        "ok": bool(funds_raw),
        "investor": investor,
        "statement_period": period,
        "file_type": file_type,
        "folios": folios,
        "errors": errors,
    }


# ── Convert parsed CAS → fund dicts ──────────────────────────
def cas_to_funds(parsed: dict) -> list:
    """Convert parsed data to fund objects, priced at today's NAV when the exact
    scheme can be identified and at the statement's NAV otherwise."""
    funds=[]; source=parsed.get("source","CAS")
    for folio in parsed.get("folios",[]):
        amc=folio.get("amc","")
        faid=folio.get("_account_id",""); fanm=folio.get("_account_name",""); frel=folio.get("_relation","")
        for s in folio.get("schemes",[]):
            nm=s.get("scheme",""); isin=s.get("isin",""); amfi=s.get("amfi","")
            units=float(s.get("units",0) or 0); nav=float(s.get("nav",0) or 0)
            value=float(s.get("value",0) or 0); cost=float(s.get("cost",0) or 0)
            if not nm or (units==0 and value==0 and cost==0): continue

            sc = resolve_scheme(nm, isin, amfi, nav)
            lnav, ldate = nav, s.get("valuation_date","")
            if sc:
                nd = fetch_latest_nav(sc)
                if nd:
                    lnav, ldate = nd["nav"], nd["date"]

            lval = units*lnav if units>0 and lnav>0 else (value if value>0 else 0.0)
            inv  = cost if cost>0 else (value if value>0 else round(units*nav,2))
            pnl  = round(lval - inv, 2)
            aid  = s.get("_account_id") or faid
            obj={
                "name":nm[:80],"scheme_code":sc,"isin":isin,"amfi":amfi,
                "amc":s.get("amc","") or amc,"folio":s.get("folio","") or folio.get("folio",""),
                "category":"Other","units":units,"avg_nav":round(inv/units,4) if units>0 else nav,
                "invested":inv,"current_value":lval,"latest_nav":lnav,"nav_date":ldate,
                "pnl":pnl,"cas_nav":nav,"cas_value":value,"sip":0,"since":"","since_date":"","source":source,
            }
            obj["flows"] = s.get("flows") or []     # always set: old cash flows never outlive new units
            if aid:
                obj["_import_account_id"]   = aid
                obj["_import_account_name"] = s.get("_account_name",fanm)
                obj["_import_relation"]     = s.get("_relation",frel)
            funds.append(obj)
    return funds

_KEEP_ON_IMPORT = ("sip", "since", "since_date", "category")

def merge_funds(existing: list, new: list):
    """Apply a newer statement to an account. Same fund + same folio → update units,
    cost and value but keep what the user entered. Returns (added, updated)."""
    def same(a, b):
        fa, fb = str(a.get("folio") or "").replace(" ", ""), str(b.get("folio") or "").replace(" ", "")
        if fa and fb and fa != fb:
            return False
        if a.get("isin") and b.get("isin"):
            return a["isin"] == b["isin"]
        return a.get("name", "").lower() == b.get("name", "").lower()
    added = updated = 0
    taken = set()
    for f in new:
        i = next((i for i, x in enumerate(existing) if i not in taken and same(x, f)), None)
        if i is None:
            existing.append(f); taken.add(len(existing) - 1); added += 1
        else:
            old = existing[i]
            existing[i] = {**old, **f, **{k: old[k] for k in _KEEP_ON_IMPORT if old.get(k)}}
            taken.add(i); updated += 1
    return added, updated

def refresh_navs(funds: list) -> int:
    """Update NAVs in place; returns how many were updated. The scheme is re-checked
    by ISIN, which also repairs funds linked to the wrong plan by older versions."""
    n = 0
    for f in funds:
        idx = amfi_index()["by_isin"]
        if f.get("isin") in idx:
            f["scheme_code"] = idx[f["isin"]]["code"]
        elif f.get("isin") and num(f.get("cas_nav")) > 0 or not f.get("scheme_code"):
            f["scheme_code"] = resolve_scheme(f.get("name", ""), f.get("isin", ""), f.get("amfi", ""),
                                              num(f.get("cas_nav")) or num(f.get("latest_nav")))
        nd = fetch_latest_nav(f["scheme_code"]) if f.get("scheme_code") else {}
        if nd:
            f["latest_nav"], f["nav_date"] = nd["nav"], nd["date"]
            if num(f.get("units")) > 0:
                f["current_value"] = round(num(f["units"]) * nd["nav"], 2)
                f["pnl"] = round(f["current_value"] - num(f.get("invested")), 2)
            n += 1
    return n


def sync_to_finance(store: dict):
    funds = all_funds(store)
    fa_list = [{
        "name":        f.get("name",""),
        "invested":    f.get("invested", 0),
        "value":       f.get("current_value", f.get("invested", 0)),
        "sip":         f.get("sip", 0),
        "scheme_code": f.get("scheme_code"),
        "units":       f.get("units", 0),
        "nav":         f.get("latest_nav", 0),
        "nav_date":    f.get("nav_date", ""),
    } for f in funds]
    try:
        from finance_advisor import fa_load, fa_save, set_profile
        fa_load()                       # never write before the stored profile is known
        if not st.session_state.get("fa_loaded"):
            return
        set_profile("mf_list", fa_list)
        fa_save()
    except Exception:
        _log.warning("MF → Finance sync skipped", exc_info=True)


def _funds_overview(store, accounts, funds):
    inv, cur = sum(num(f.get("invested")) for f in funds), sum(fund_value(f) for f in funds)
    returns = [(f, fund_xirr(f)[0]) for f in funds]
    ui.kpis([("Current value", ui.money(cur), "", ""), ("Invested", ui.money(inv), "", ""),
             ("Gain", ui.money(cur - inv, True), ui.pct(abs_ret(inv, cur)), ui.tone(cur - inv)),
             ("Monthly SIP", ui.money(sum(num(f.get("sip")) for f in funds)), "", "")])
    multi = len({f["_account_id"] for f in funds}) > 1
    rows = []
    for f, x in returns:
        v, i = fund_value(f), num(f.get("invested"))
        row = {"Fund": f.get("name", "")}
        if multi: row["Account"] = f["_account_name"]
        row.update({"Category": f.get("category") or "Other", "Units": num(f.get("units")), "NAV": num(f.get("latest_nav")) or None, "NAV date": f.get("nav_date", ""),
                    "Invested": i, "Value": v, "Weight": v / (cur or 1) * 100, "Gain": v - i, "Gain %": abs_ret(i, v) if i else None, "XIRR": x, "SIP": num(f.get("sip")) or None})
        rows.append(row)
    ui.table(sorted(rows, key=lambda r: -r["Value"]), {"Units": "qty", "NAV": "price", "Invested": "money", "Value": "money", "Weight": "pct",
             "Gain": "gain", "Gain %": "change", "XIRR": "change", "SIP": "money"}, key="fund_table")
    if any(x is None for _, x in returns):
        st.caption("XIRR needs a start date. Add one under Edit a fund.")

    with st.expander("Edit a fund: SIP, start date, category, amounts"):
        k = st.selectbox("Fund", range(len(funds)), key="ef_sel", format_func=lambda i: funds[i].get("name", "")
                         + (f" · {funds[i]['folio']}" if funds[i].get("folio") else "") + (f" · {funds[i]['_account_name']}" if multi else ""))
        f = funds[k]; acc_id, idx = f["_account_id"], f["_idx"]; key = f"ef_{acc_id}_{idx}_"
        a, b, c = st.columns(3)
        name  = a.text_input("Name", value=f.get("name", ""), key=key + "name")
        sip   = b.number_input("Monthly SIP (₹)", value=num(f.get("sip")), min_value=0.0, step=500.0, key=key + "sip")
        since = c.text_input("Invested since (MM/YYYY)", value=f.get("since", ""), key=key + "since")
        a, b, c = st.columns(3)
        cat   = a.selectbox("Category", MF_CATEGORIES, index=MF_CATEGORIES.index(f["category"]) if f.get("category") in MF_CATEGORIES else len(MF_CATEGORIES) - 1, key=key + "cat")
        e_inv = b.number_input("Invested (₹)", value=num(f.get("invested")), min_value=0.0, step=100.0, key=key + "inv")
        units = c.number_input("Units", value=num(f.get("units")), min_value=0.0, step=0.001, format="%.3f", key=key + "units")
        s1, s2, _ = st.columns([1, 1, 4])
        target = fund_list(store, acc_id)
        if s1.button("Save", key=key + "save", type="primary", width="stretch"):
            iso = month_year_to_iso(since)
            if since.strip() and not iso:
                st.error("Write the start date as MM/YYYY, for example 04/2021."); return
            upd = {"name": name.strip() or f["name"], "sip": sip, "since": since, "since_date": iso, "category": cat, "invested": e_inv, "units": units}
            if units != num(f.get("units")) or e_inv != num(f.get("invested")):
                upd["flows"] = []              # statement transactions no longer match
            if units != num(f.get("units")) and num(f.get("latest_nav")):
                upd["current_value"] = round(units * num(f["latest_nav"]), 2)
            target[idx].update(upd)
            save_store(store); sync_to_finance(store); st.rerun()
        if s2.button("Remove", key=key + "del", width="stretch"):
            target.pop(idx)
            save_store(store); sync_to_finance(store); st.rerun()

    left, right = st.columns(2)
    def split(key):
        out = {}
        for f in funds: out[key(f)] = out.get(key(f), 0) + fund_value(f)
        return [(n, v, f"{fmt(v)} · {v / (cur or 1) * 100:.0f}%") for n, v in sorted(out.items(), key=lambda x: -x[1])]
    with left:
        ui.section("By category"); ui.bars(split(lambda f: f.get("category") or "Other"), scale=cur)
    with right:
        ui.section("By account"); ui.bars(split(lambda f: f["_account_name"]), scale=cur)


def page_mf_portfolio():
    store    = get_store()
    accounts = get_accounts(store)
    funds    = all_funds(store)

    head, btn = st.columns([5, 1.2], vertical_alignment="center")
    with head:
        ui.page_header("Mutual funds", f"{len(funds)} funds · {len(accounts)} accounts · NAVs refreshed {store.get('last_refresh', 'never')}")
    with btn:
        if st.button("Refresh NAVs", icon=":material/refresh:", key="ov_refresh", width="stretch", disabled=not funds):
            with st.spinner("Fetching NAVs…"):
                n = refresh_navs(store.get("funds", [])) + sum(refresh_navs(a.get("funds", [])) for a in accounts.values())
            from equitex_store import notify
            if n:
                store["last_refresh"] = datetime.datetime.now().strftime("%d %b %Y %H:%M")
                if save_store(store):
                    sync_to_finance(store)
                    notify(f"Updated {n} of {len(funds)} fund(s).", "success")
            if n < len(funds):
                notify(f"{len(funds) - n} fund(s) couldn't be matched to a live NAV and keep their last known value.", "info")
            st.rerun()

    t1, t2, t3, t4, t5 = ui.tabs(["Funds", "Analyze a fund", "Import statement", "Add fund", "Accounts"], "mf_tabs")

    if t1.open:
        if not funds:
            ui.empty("No funds yet", "Import your CAS statement, or add a fund by name.")
        else:
            _funds_overview(store, accounts, funds)

    # ═════════════════════════════ ACCOUNTS ═══════════════════
    if t5.open:
        if accounts:
            for acc_id, acc in list(accounts.items()):
                af = acc.get("funds", [])
                c1, c2 = st.columns([12, 1], vertical_alignment="center")
                with c1:
                    ui.rows([f'<b style="flex:1">{esc(acc.get("name", ""))}</b><span>{esc(acc.get("relation", ""))}</span><span>PAN {esc(mask_pan(acc.get("pan")))}</span>'
                             f'<span>{len(af)} funds</span><b>{fmt(sum(fund_value(f) for f in af))}</b>'])
                with c2:
                    if st.button(":material/delete:", key=f"del_acc_{acc_id}", help="Delete account", type="tertiary"):
                        st.session_state[f"confirm_del_{acc_id}"] = True
                if st.session_state.get(f"confirm_del_{acc_id}"):
                    st.warning(f"Delete **{acc.get('name','')}** and all {len(af)} funds?")
                    dc1, dc2, _ = st.columns([1,1,4])
                    with dc1:
                        if st.button("Yes, delete", key=f"yes_{acc_id}", type="primary"):
                            del accounts[acc_id]
                            st.session_state.pop(f"confirm_del_{acc_id}", None)
                            save_store(store)
                            sync_to_finance(store)
                            st.rerun()
                    with dc2:
                        if st.button("Cancel", key=f"no_{acc_id}"):
                            st.session_state.pop(f"confirm_del_{acc_id}", None)
                            st.rerun()
        else:
            st.info("No accounts yet. Import a CAS PDF to create one automatically.")

        ui.section("Add an account")
        am1, am2, am3 = st.columns(3)
        with am1: acc_name_i = st.text_input("Name", key="acc_name_i", placeholder="Priya Kumar")
        with am2: acc_rel_i  = st.selectbox("Relation", ACCOUNT_RELATIONS, key="acc_rel_i")
        with am3: acc_pan_i  = st.text_input("PAN (optional)", key="acc_pan_i")
        if st.button("Add Account", key="add_acc_btn", type="primary"):
            if acc_name_i.strip():
                aid = f"acc_{len(accounts)+1}_{int(datetime.datetime.now().timestamp())}"
                accounts[aid] = {
                    "name": acc_name_i.strip(), "relation": acc_rel_i,
                    "pan": acc_pan_i.strip().upper(), "funds": [],
                    "source": "Manual", "statement_period": "",
                    "import_date": datetime.date.today().isoformat(),
                }
                save_store(store)
                st.success(f"Account **{acc_name_i}** created. Import CAS or add funds manually.")
                st.rerun()
            else:
                st.error("Enter the account holder name.")


    # ═════════════════════════════ IMPORT CAS ═════════════════
    if t3.open:
        # ── Show post-import confirmation (survives rerun) ──────
        if st.session_state.get("_import_ok"):
            msg = st.session_state.pop("_import_ok")
            st.success(msg)

        # ── Step 1: Upload & Parse ───────────────────────────────
        st.caption("Use the consolidated account statement (CAS) that CDSL, NSDL, CAMS or KFintech emails you, or an Excel holdings export.")
        cas_format = st.radio("Format", ["PDF (CDSL/NSDL/CAMS/KFintech CAS)", "Excel"],
                               horizontal=True, key="cas_format_choice", label_visibility="collapsed")

        if cas_format.startswith(""):
            cas_file = st.file_uploader(
                "Upload CAS PDF", type=["pdf"], key="cas_pdf_up",
                help="The monthly/annual CAS PDF emailed by CDSL (cdslindia.com) or NSDL — usually password-protected."
            )
            cas_password = st.text_input(
                "PDF Password (if protected)", type="password", key="cas_pdf_pw",
                help="Usually your PAN in uppercase, or PAN+DOB depending on the issuer — check the email that sent you the CAS."
            )
            if cas_file:
                file_bytes = cas_file.read()
                st.info(f"**{cas_file.name}** ready")
                if st.button("Parse PDF", key="parse_pdf_btn", type="primary"):
                    with st.spinner("Reading CAS PDF — this can take a few seconds…"):
                        parsed = parse_cas_pdf(file_bytes, cas_password)
                    if not parsed.get("ok"):
                        st.error("Parse failed: " + " | ".join(parsed.get("errors", ["Unknown error"])))
                        st.markdown('<div style="font-size:11px;color:var(--text-muted);">Common fixes: double-check the password, or make sure this is a genuine CDSL/NSDL CAS PDF (not a screenshot/scan).</div>', unsafe_allow_html=True)
                    else:
                        st.session_state["_cas_parsed"] = parsed
                        st.session_state["_cas_is_excel"] = False
                        nf = len(parsed.get("folios", []))
                        ns = sum(len(x["schemes"]) for x in parsed.get("folios", []))
                        st.success(f"Parsed: {nf} folio(s), {ns} fund(s) found")
        else:
            cas_file = st.file_uploader(
                "Upload MF Portfolio Excel (.xlsx)",
                type=["xlsx","xls"], key="cas_excel_up"
            )
            if cas_file:
                file_bytes = cas_file.read()
                st.info(f"**{cas_file.name}** ready")
                if st.button("Parse Excel", key="parse_btn", type="primary"):
                    with st.spinner("Reading Excel..."):
                        parsed = parse_mf_excel_router(file_bytes)
                    if not parsed.get("ok"):
                        st.error("Parse failed: " + " | ".join(parsed.get("errors",[])))
                    else:
                        st.session_state["_cas_parsed"] = parsed
                        st.session_state["_cas_is_excel"] = True
                        nf = len(parsed.get("folios",[]))
                        ns = sum(len(x["schemes"]) for x in parsed.get("folios",[]))
                        st.success(f"Parsed: {nf} folio(s), {ns} fund(s) found")

        # ── Step 2: Import ───────────────────────────────────────
        if st.session_state.get("_cas_parsed"):
            pc = st.session_state["_cas_parsed"]
            ns = sum(len(x["schemes"]) for x in pc.get("folios",[]))
            inv = pc.get("investor",{})

            ui.section(f"{ns} funds found")
            if inv.get("name"): st.caption(f"Statement of {inv['name']}")

            # Preview funds
            with st.expander(f"Preview {ns} funds", expanded=False):
                for folio in pc.get("folios",[]):
                    for s in folio.get("schemes",[]):
                        st.write(f"• {s.get('scheme','')} — {s.get('units',0)} units — {fmt(s.get('cost',0))} invested")

            # A PDF belongs to one person: match by PAN, then name, and let the user decide.
            target, new_name, new_rel = None, "", "Self"
            if not any(fo.get("_account_id") for fo in pc.get("folios", [])):
                ids = [None] + list(accounts)
                pan, nm = inv.get("pan", ""), inv.get("name", "").strip().lower()
                guess = next((a for a in accounts if pan and accounts[a].get("pan") == pan), None) \
                    or next((a for a in accounts if nm and accounts[a].get("name", "").strip().lower() == nm), None)
                target = st.selectbox("Import into", ids, index=ids.index(guess), key="cas_target",
                    format_func=lambda a: "New account" if a is None else f"{accounts[a].get('relation','')} — {accounts[a].get('name','')}")
                if target is None:
                    na, nb = st.columns(2)
                    with na: new_name = st.text_input("Account holder", value=inv.get("name", ""), key="cas_new_name")
                    with nb: new_rel = st.selectbox("Relation", ACCOUNT_RELATIONS, key="cas_new_rel")
            st.caption("Funds already in the account are updated to this statement; your SIPs, dates and categories are kept. "
                       "Funds missing from the statement are left as they are — delete them if you have sold them.")

            col1, col2 = st.columns([1,4])
            with col1:
                if st.button("Import Funds", key="do_import", type="primary", width='stretch'):
                    try:
                        with st.spinner("Importing..."):
                            new_funds = cas_to_funds(pc)

                        if not new_funds:
                            st.error("No funds with units were found in this file.")
                        else:
                            inv_info   = pc.get("investor", {})
                            per        = pc.get("statement_period", {})
                            period_str = f"{per.get('from','')} to {per.get('to','')}"
                            total_added = total_updated = 0

                            # Group by account
                            by_acc = {}
                            for f in new_funds:
                                by_acc.setdefault(f.get("_import_account_id","SELF"), []).append(f)

                            for imp_id, flist in by_acc.items():
                                ff       = flist[0]
                                imp_name = ff.get("_import_account_name", imp_id)
                                imp_rel  = ff.get("_import_relation", "Self")
                                if imp_id == "SELF":           # PDF: use the choice made above
                                    imp_name, imp_rel = new_name.strip() or "My Holdings", new_rel

                                # Find or create account
                                mid = target if imp_id == "SELF" else None
                                for eid, ea in accounts.items():
                                    if not mid and ea.get("name","").lower() == imp_name.lower():
                                        mid = eid; break
                                if not mid:
                                    mid = f"mf_{imp_id}_{int(time.time())}"
                                    accounts[mid] = {
                                        "name":             imp_name,
                                        "relation":         imp_rel,
                                        "pan":              inv_info.get("pan",""),
                                        "source":           pc.get("file_type") or "Import",
                                        "statement_period": period_str,
                                        "import_date":      str(__import__("datetime").date.today()),
                                        "funds":            [],
                                    }

                                # Add funds
                                clean    = [{k:v for k,v in f.items() if not k.startswith("_import_")} for f in flist]
                                added, updated = merge_funds(accounts[mid].setdefault("funds", []), clean)
                                total_added += added; total_updated += updated
                                accounts[mid]["statement_period"] = period_str

                            # Save
                            store["accounts"] = accounts
                            store["last_refresh"] = str(__import__("datetime").datetime.now().strftime("%d %b %Y %H:%M"))
                            if save_store(store):
                                sync_to_finance(store)
                                st.session_state["_import_ok"] = f"{total_added} fund(s) added, {total_updated} updated."
                            st.session_state.pop("_cas_parsed", None)
                            st.session_state.pop("_cas_is_excel", None)
                            st.rerun()

                    except Exception:
                        _log.error("MF import failed", exc_info=True)
                        st.error("Something went wrong while importing. Please check the file and try again.")

            with col2:
                if st.button("✕ Discard", key="discard_cas"):
                    st.session_state.pop("_cas_parsed", None)
                    st.session_state.pop("_cas_is_excel", None)
                    st.rerun()


    if t4.open:
        if accounts:
            add_opts = {"No account (manual pool)": "manual"}
            for aid, acc in accounts.items():
                add_opts[f"{acc.get('relation','')} — {acc.get('name','')}"] = aid
            add_lbl = st.selectbox("Add to:", list(add_opts.keys()), key="add_acc_sel")
            add_aid = add_opts[add_lbl]
        else:
            add_aid = "manual"
            st.info("No accounts yet — fund will go into the manual pool.")

        sq = st.text_input("Search fund name",
                           placeholder="e.g. Mirae Asset Large Cap, HDFC Mid Cap",
                           key="af_search")
        sel_fund = None
        if sq and len(sq) >= 3:
            with st.spinner("Searching AMFI..."):
                results = search_funds(sq)
            if results:
                opts = {f"{r['schemeName']} (#{r['schemeCode']})": r for r in results}
                chosen = st.selectbox("Select", list(opts.keys()), key="af_sel")
                sel_fund = opts[chosen]
                nd = fetch_latest_nav(sel_fund["schemeCode"])
                if nd:
                    st.caption(f"NAV ₹{nd['nav']:,.4f} on {nd['date']}")
            else:
                st.warning("No matching funds found.")

        d1, d2, d3 = st.columns(3)
        with d1:
            mf_name = st.text_input("Fund name *",
                                     value=sel_fund["schemeName"] if sel_fund else "",
                                     key="af_name")
        with d2: mf_cat = st.selectbox("Category", MF_CATEGORIES, key="af_cat")
        with d3: mf_sip = st.number_input("Monthly SIP Rs", 0, 1000000, 0, 500, key="af_sip")

        d4, d5, d6 = st.columns(3)
        with d4: mf_units   = st.number_input("Units held", 0.0, 1e7, 0.0, 0.001,
                                               format="%.3f", key="af_units")
        with d5: mf_avg_nav = st.number_input("Avg purchase NAV Rs", 0.0, 1e5, 0.0, 0.01,
                                               format="%.4f", key="af_avg_nav")
        with d6: mf_inv     = st.number_input("Invested Rs (0=auto)", 0, 10_000_000, 0, 1000,
                                               key="af_inv")
        d7, d8 = st.columns(2)
        with d7: mf_since = st.text_input("Since MM/YYYY", placeholder="01/2021", key="af_since")
        with d8: mf_folio = st.text_input("Folio (optional)", key="af_folio")

        auto_inv = mf_units * mf_avg_nav if mf_units > 0 and mf_avg_nav > 0 else 0
        disp_inv = mf_inv if mf_inv > 0 else auto_inv
        if auto_inv > 0 and mf_inv == 0:
            st.caption(f"Auto-calc invested: {fmt(auto_inv)}")

        if st.button("Add Fund", key="do_add", type="primary"):
            if not mf_name.strip():
                st.error("Fund name required.")
            else:
                sc   = sel_fund["schemeCode"] if sel_fund else None
                nd   = fetch_latest_nav(sc) if sc else {}
                lnav = nd.get("nav", mf_avg_nav or 0)
                ldt  = nd.get("date", "")
                cur  = mf_units * lnav if mf_units > 0 and lnav > 0 else disp_inv
                sd   = ""
                try:
                    m2, y2 = mf_since.split("/")
                    sd = datetime.date(int(y2), int(m2), 1).isoformat()
                except Exception:
                    pass

                nf = {
                    "name": mf_name.strip(), "scheme_code": sc,
                    "isin": "", "amfi": "", "amc": "", "folio": mf_folio,
                    "category": mf_cat, "units": mf_units, "avg_nav": mf_avg_nav,
                    "invested": disp_inv, "current_value": cur,
                    "latest_nav": lnav, "nav_date": ldt,
                    "sip": mf_sip, "since": mf_since, "since_date": sd,
                    "source": "Manual",
                }
                if add_aid == "manual":
                    store.setdefault("funds", []).append(nf)
                else:
                    accounts[add_aid].setdefault("funds", []).append(nf)

                store["last_refresh"] = datetime.datetime.now().strftime("%d %b %Y %H:%M")
                save_store(store)
                sync_to_finance(store)
                for k in ["af_search","af_name","af_units","af_avg_nav",
                          "af_inv","af_sip","af_since","af_folio","af_sel"]:
                    st.session_state.pop(k, None)
                st.success(f"Added **{mf_name.strip()}** — current value {fmt(cur)}")
                st.rerun()

    # ═════════════════════════════ ANALYZE ════════════════════
    if t2.open:
        if not funds:
            st.info("Add funds first to see analysis.")
            return

        if accounts:
            af_opts = {"All accounts": None}
            for aid, acc in accounts.items():
                af_opts[f"{acc.get('relation','')} — {acc.get('name','')}"] = aid
            af_lbl = st.selectbox("Filter by account", list(af_opts.keys()), key="an_filter")
            af_id  = af_opts[af_lbl]
            filtered = [f for f in funds if af_id is None or f.get("_account_id") == af_id]
        else:
            filtered = funds

        if not filtered:
            st.info("No funds in selected account.")
            return

        idx = st.selectbox(
            "Select fund",
            range(len(filtered)),
            format_func=lambda i: (
                f"{filtered[i].get('name','')[:50]}"
                + (f" — {filtered[i].get('_account_name','')}" if len(accounts) > 1 else "")
            ),
            key="an_sel"
        )
        f  = filtered[idx]
        sc = f.get("scheme_code")

        history = []
        if sc:
            with st.spinner("Loading NAV history..."):
                history = fetch_nav_history(sc)

        inv  = f.get("invested", 0)
        cur  = f.get("current_value", inv)
        units= f.get("units", 0)
        sip  = f.get("sip", 0)
        ar   = abs_ret(inv, cur)
        xi, xi_basis = fund_xirr(f)
        ui.kpis([("Current value", ui.money(cur), "", ""), ("Invested", ui.money(inv), "", ""),
                 ("Gain", ui.money(cur - inv, True), ui.pct(ar), ui.tone(cur - inv)),
                 ("XIRR", ui.pct(xi) if xi is not None else "—", {"transactions": "From your transactions", "estimate": "Estimated from start date and SIP"}.get(xi_basis, "Add a start date to see this"), ui.tone(xi)),
                 ("Latest NAV", f"₹{num(f.get('latest_nav')):,.2f}", f"Your average {num(f.get('avg_nav')):,.2f}" if num(f.get("avg_nav")) else "", "")])
        if history:
            ui.section("NAV over the past year")
            ui.kpis([(lbl, ui.pct(r) if r is not None else "—", "", ui.tone(r)) for lbl, r in
                     ((l, nav_period_ret(history, d)) for l, d in (("1 week", 7), ("1 month", 30), ("3 months", 91), ("6 months", 182), ("1 year", 365)))])
            import plotly.graph_objects as go
            pts = sorted((to_date(h["date"]), num(h["nav"])) for h in history if to_date(h["date"]) and num(h["nav"]) > 0)
            fig = go.Figure(go.Scatter(x=[p[0] for p in pts], y=[p[1] for p in pts], mode="lines", name="NAV", line=dict(color=ui.SERIES[0], width=2), hovertemplate="₹%{y:,.2f}<extra></extra>"))
            if num(f.get("avg_nav")):
                fig.add_hline(y=num(f["avg_nav"]), line=dict(color=ui.MUTED, width=1, dash="dot"), annotation_text="Your average cost", annotation_font=dict(color=ui.SOFT, size=11))
            ui.plot(fig, height=300, legend=False, key="nav_chart")
        else:
            st.caption("NAV history isn't available for this fund.")
        if sip > 0:
            rate = min(15.0, max(6.0, xi if xi is not None else 10.0))     # keep long projections realistic
            r = rate / 1200
            ui.section("If you keep the SIP going", f"{fmt(sip)} a month at {rate:.1f}% a year, new contributions only")
            ui.kpis([(f"{y} years", fmt(sip * ((1 + r) ** (y * 12) - 1) / r * (1 + r)), f"Paid in {fmt(sip * 12 * y)}", "") for y in (3, 5, 10, 15)])
        st.caption("Past returns don't guarantee future performance.")


# ── Backwards-compat exports for finance_advisor.py ──────────
def get_mf_portfolio() -> dict:
    store = get_store()
    return {**store, "funds": all_funds(store)}

def set_mf_portfolio(port: dict):
    store = get_store()
    if "funds" in port:
        store["funds"] = port["funds"]
    save_store(store)

def _refresh_all_navs(funds: list) -> list:
    refresh_navs(funds)
    return funds

def sync_mf_to_finance(port: dict):
    sync_to_finance(get_store())
