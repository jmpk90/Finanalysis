"""Runs the real app against an in-memory Supabase and fake market data. No network."""
import datetime, itertools, json, os, re, sys, types
import numpy as np, pandas as pd, pytest, requests, supabase, yfinance as yf

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from streamlit.testing.v1 import AppTest
import streamlit as st
from supabase_auth.errors import AuthApiError

NS = types.SimpleNamespace


class DB:
    def __init__(self):
        self.rows, self.fail, self.calls, self.no_version, self.accounts = {}, set(), [], False, {}
        self.auth_dead = False
        self._v = itertools.count(1)

    def put(self, table, value):
        self.rows[table] = {"data": json.dumps(value), "updated_at": f"v{next(self._v)}"}

    def get(self, table):
        return json.loads(self.rows[table]["data"]) if table in self.rows else None


class Query:
    def __init__(s, db, t): s.db, s.t, s.op, s.f, s.p = db, t, None, {}, None
    def select(s, cols): s.op, s.cols = "select", cols; return s
    def insert(s, p): s.op, s.p = "insert", p; return s
    def update(s, p): s.op, s.p = "update", p; return s
    def delete(s): s.op = "delete"; return s
    def eq(s, k, v): s.f[k] = v; return s
    def limit(s, n): return s

    def execute(s):
        db = s.db; db.calls.append((s.op, s.t))
        if s.t in db.fail: raise ConnectionError("network down")
        if db.no_version and ("updated_at" in getattr(s, "cols", "") or "updated_at" in (s.p or {})):
            raise RuntimeError("42703 column updated_at does not exist")
        row = db.rows.get(s.t)
        if s.op == "select":
            return NS(data=[{k: row[k] for k in s.cols.split(",")}] if row else [])
        if s.op == "insert" and row: raise RuntimeError("23505 duplicate key")
        if s.op == "update" and (not row or s.f.get("updated_at", row["updated_at"]) != row["updated_at"]):
            return NS(data=[])
        if s.op in ("insert", "update"):
            db.rows[s.t] = {"data": s.p["data"], "updated_at": f"v{next(db._v)}"}
            return NS(data=[dict(db.rows[s.t])])
        db.rows.pop(s.t, None); return NS(data=[])


class Auth:
    def __init__(s, db): s.db, s.live = db, None
    def _sess(s): return NS(access_token="a", refresh_token="r")
    def set_session(s, a, r):
        s.db.calls.append(("auth", "set_session"))
        if s.db.auth_dead: raise AuthApiError("Invalid Refresh Token", 400, "refresh_token_not_found")
        s.live = s._sess(); return NS(session=s.live)
    def get_session(s): return s.live
    def sign_in_with_password(s, c):
        s.db.calls.append(("auth", "sign_in"))
        if "auth" in s.db.fail: raise ConnectionError("down")
        if s.db.accounts.get(c["email"]) != c["password"]: raise AuthApiError("Invalid login", 400, "invalid_credentials")
        s.live = s._sess(); return NS(session=s.live, user=NS(id="u"))
    def sign_out(s): s.live = None


@pytest.fixture
def db(monkeypatch):
    d = DB()
    def client(*a, **k):
        auth = Auth(d)
        return NS(auth=auth, table=lambda t: Query(d, t))
    monkeypatch.setattr(supabase, "create_client", client)
    return d


class Ticker:
    dead, calls = set(), []
    def __init__(s, t): s.t = t
    def history(s, period="1y", **k):
        Ticker.calls.append((s.t, period))
        if s.t in Ticker.dead: raise RuntimeError("429 Too Many Requests")
        n = {"5d": 5, "1y": 248, "2y": 496, "5y": 1240, "10y": 2500}[period]
        c = (100 + np.cumsum(np.random.default_rng(1).normal(.1, 1, 2500)))[-n:]
        return pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1000},
                            index=pd.bdate_range(end=datetime.date.today(), periods=n, tz="Asia/Kolkata"))
    @property
    def info(s): return {"longName": f"{s.t} <b>Co</b>", "trailingPE": 20, "marketCap": 5e11, "sector": "Technology",
                         "currentPrice": 200, "dividendRate": 4, "dividendYield": 2.0}
    @property
    def dividends(s): return pd.Series(dtype=float)


@pytest.fixture(autouse=True)
def market(monkeypatch):
    import equitex.app, equitex.funds, equitex.store
    Ticker.dead, Ticker.calls = set(), []
    monkeypatch.setattr(yf, "Ticker", Ticker)
    def offline(*a, **k): raise ConnectionError("offline")
    monkeypatch.setattr(requests, "get", offline)
    monkeypatch.setattr(requests, "post", offline)
    st.cache_data.clear(); equitex.store._ATTEMPTS.clear(); equitex.funds._amfi_retry_at = equitex.app._nse_retry_at = 0.0
    return Ticker


EDITS = {}

@pytest.fixture(autouse=True)
def typed_edits(monkeypatch):
    """AppTest can't type into st.data_editor, so tests put a function in EDITS that changes its rows."""
    EDITS.clear(); real = st.data_editor
    def editor(df, *a, key=None, **k):
        real(df, *a, key=key, **k)
        for prefix, fn in EDITS.items():
            if key.startswith(prefix): return pd.DataFrame(fn(df.to_dict("records")), columns=df.columns)
        return df
    monkeypatch.setattr(st, "data_editor", editor)

NAV = {"D": ":material/space_dashboard: Dashboard", "P": ":material/candlestick_chart: Portfolio", "W": ":material/account_balance: Wealth",
       "B": ":material/receipt_long: Budget", "A": ":material/forum: Advisor", "U": ":material/upload_file: Upload", "S": ":material/settings: Settings"}


class App:
    def __init__(s, page="D", login=True, **ss):
        s.at = AppTest.from_file(ROOT + "/FinAnalysis_Pro.py", default_timeout=50)
        s.at.secrets["SUPABASE_URL"] = s.at.secrets["SUPABASE_KEY"] = "x"
        base = dict(main_nav=NAV[page])
        if login:
            base.update(_sb_user_id="u", _sb_profile_name="Me", values_hidden=False,
                        _sb_session={"access_token": "a", "refresh_token": "r"}, _cookie_rt="r", _auto_done=True)
        for k, v in {**base, **ss}.items(): s.at.session_state[k] = v
        s.at.run()
    def go(s, page): s.at.session_state["main_nav"] = NAV[page]; s.at.run(); return s
    def click(s, key): s.at.button(key=key).click().run(); return s
    def set(s, kind, key, v): getattr(s.at, kind)(key=key).set_value(v).run(); return s
    def upload(s, key, name, data):
        s.at.file_uploader(key=key).set_value((name, data, "application/octet-stream")).run(); return s
    def tab(s, key, label): s.at.session_state[key] = label; s.at.run(); return s
    @property
    def html(s):
        """Everything visible: markup plus table contents."""
        return "\n".join([m.value for m in s.at.markdown] + [d.value.to_string() for d in s.at.dataframe])
    @property
    def messages(s): return " | ".join(e.value for k in ("error", "warning", "info", "success") for e in getattr(s.at, k))
    @property
    def text(s): return re.sub(r"<[^>]+>|\s+", " ", s.html)
    @property
    def keys(s): return [b.key for b in s.at.button]
    def send(s, *files, **choices):
        """Upload files [(name, bytes)] on the Upload page and press the button."""
        s.go("U"); key = next(f.key for f in s.at.file_uploader if f.key.startswith("up_files"))
        s.at.file_uploader(key=key).set_value([(n, d, "application/octet-stream") for n, d in files]).run()
        for k, v in choices.items():
            next(w for kind in ("selectbox", "text_input") for w in getattr(s.at, kind) if w.key == k).set_value(v); s.at.run()
        if "up_apply" in s.keys: s.click("up_apply")
        return s
    def edit(s, table, fn):
        """Change a table's rows, then press Save."""
        EDITS[table] = fn; s.at.run(); s.at.button(key=next(k for k in s.keys if k and k.startswith("save_" + table))).click()
        EDITS[table] = fn; s.at.run(); EDITS.pop(table, None); s.at.run(); return s
    def ok(s):
        assert not s.at.exception, s.at.exception[0].message
        assert "Something went wrong" not in s.html
        return s


@pytest.fixture
def app(db): return App


def stock(t, q=10, b=100, value=0, **k):
    return {"ticker": t, "name": t, "qty": q, "buy_price": b, "invested": q * b, "market_value": value,
            "pnl_broker": 0, "ltp": value / q if q else 0, "sector": "N/A", **k}

def pf(name, *stocks): return {"name": name, "holder": "Dad", "color": "#0090ff", "stocks": list(stocks), "pnl_pct": 0}
