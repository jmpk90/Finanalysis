# ═══════════════════════════════════════════════════════════════════
# EQUITEX STORE — Real accounts (Profile Name + Password)
#
# Replaces the earlier cookie/device-ID approach entirely. That system
# went through several iterations (browser localStorage, then cookies,
# then a URL-based fallback) and each had a real failure mode — data
# loss on refresh, a URL that could leak identity if shared, and a
# separate shared-file bug in the Wealth module. This version uses
# Supabase Auth for real password-based login, which doesn't depend on
# browser storage tricks at all.
#
# No real email required: signup only asks for a Profile Name and
# Password. Internally, the profile name is converted into a synthetic
# address (e.g. "rahul@equitex.internal") purely because Supabase's
# auth API expects an email-shaped string — nothing is ever sent there,
# and the person never sees or types an email anywhere.
#
# Isolation is enforced by the DATABASE itself via Row Level Security
# (see supabase_setup.sql) — each row is only ever visible to the
# logged-in user it belongs to, checked by Postgres on every query, not
# just by app-level logic.
# ═══════════════════════════════════════════════════════════════════
import datetime
import hashlib
import json
import logging
import re
import threading
import time
import unicodedata
import urllib.parse
import streamlit as st

from equitex_core import clean_mf_store, clean_portfolios, clean_profile

_log = logging.getLogger("equitex.store")

_BACKUP_VERSION = 1
_MIN_PASSWORD_LEN = 8
_MAX_FAILED_LOGINS = 5
_LOCKOUT_SECONDS = 60
_TABLES = ("portfolios", "profiles", "mf_store")

# Persistent login: the Supabase refresh token (and the profile name) live in a
# browser cookie so a page refresh keeps you signed in. Logging out revokes the
# token on the server AND clears the cookie.
_COOKIE_RT = "eq_rt"
_COOKIE_PN = "eq_pn"
_COOKIE_DAYS = 30

# Session keys that belong to the *person*, not the browser tab. Everything
# else in session_state is wiped on login/logout so one user can never see
# another user's data (or API key) in a shared browser session.
_KEEP_ON_RESET = {"theme", "main_nav"}

# Kept when only the DATA is reloaded (after a restore, delete or save conflict).
_KEEP_ON_RELOAD = _KEEP_ON_RESET | {"values_hidden", "groq_api_key", "_restore_tried", "_cookie_rt",
                                    "_eq_flash", "_eq_remember"}

# Failed logins per account, shared by every session of this server process, so
# refreshing the page does not reset the counter. (Supabase's own rate limits
# remain the backstop across restarts and multiple servers.)
_ATTEMPTS = {}
_ATTEMPTS_LOCK = threading.Lock()


def _is_auth_rejection(e):
    """True when Supabase itself rejected the credentials/session (as opposed to
    a network problem, which must not sign anyone out)."""
    from supabase_auth import errors as ae
    if isinstance(e, ae.AuthApiError):
        return 400 <= int(getattr(e, "status", 0) or 0) < 500 and getattr(e, "status", 0) != 429
    return isinstance(e, (ae.AuthSessionMissingError, ae.AuthInvalidJwtError))


def _get_client():
    """One Supabase client per session, holding that person's login.

    The client is primed once; afterwards get_session() is a local lookup that
    only goes to the network when the token is about to expire."""
    ss = st.session_state
    if "_sb_client" not in ss:
        from supabase import ClientOptions, create_client
        # auto_refresh off: a background refresh would rotate the token without
        # the login cookie ever hearing about it.
        ss._sb_client = create_client(st.secrets.get("SUPABASE_URL", ""), st.secrets.get("SUPABASE_KEY", ""),
                                      options=ClientOptions(auto_refresh_token=False))
        ss._sb_primed = False
    client, sess = ss._sb_client, ss.get("_sb_session")
    if not sess:
        return client
    try:
        if ss.get("_sb_primed"):
            live = client.auth.get_session()
        else:
            resp = client.auth.set_session(sess["access_token"], sess["refresh_token"])
            live = resp.session if resp else None
            ss._sb_primed = live is not None
        if live is None:
            ss._auth_lost = True
        else:
            # Supabase rotates refresh tokens: always remember the latest pair.
            ss._sb_session = {"access_token": live.access_token, "refresh_token": live.refresh_token}
    except Exception as e:
        if _is_auth_rejection(e):
            ss._auth_lost = True
        _log.warning("Supabase session check failed", exc_info=True)
        raise
    return client


# ── Messages that survive st.rerun() ──────────────────────────────
def notify(msg, kind="warning"):
    st.session_state.setdefault("_eq_flash", []).append((kind, msg))


def render_flash():
    for kind, msg in st.session_state.pop("_eq_flash", []):
        getattr(st, kind)(msg)


def _normalise_name(profile_name):
    """Case-fold, collapse whitespace, Unicode-normalise."""
    n = unicodedata.normalize("NFKC", profile_name or "")
    return re.sub(r"\s+", " ", n).strip().casefold()


def _synth_email(profile_name):
    """Turn a profile name into a synthetic, never-contacted address —
    just to satisfy Supabase Auth's email-shaped requirement.

    Uses a hash of the normalised name, so names that differ only in
    punctuation ("Rahul S" vs "rahul_s!") can no longer collide, and
    non-Latin names (e.g. Devanagari) work."""
    digest = hashlib.sha256(_normalise_name(profile_name).encode("utf-8")).hexdigest()[:24]
    return f"u_{digest}@equitex.internal"


def _legacy_synth_email(profile_name):
    """The pre-hash scheme, kept ONLY so existing accounts can still log in."""
    clean = re.sub(r'[^a-z0-9_]', '', profile_name.strip().lower().replace(" ", "_"))
    return f"{clean}@equitex.internal" if clean else None


def _reset_user_state(keep_client=False):
    """Wipe all per-user session data."""
    client = st.session_state.get("_sb_client") if keep_client else None
    for k in list(st.session_state.keys()):
        if k not in _KEEP_ON_RESET:
            st.session_state.pop(k, None)
    if client is not None:
        st.session_state._sb_client = client


# ═══════════════════════════════════════════════════════════════════
# AUTH
# ═══════════════════════════════════════════════════════════════════
def is_logged_in():
    return bool(st.session_state.get("_sb_user_id"))


def current_profile_name():
    return st.session_state.get("_sb_profile_name", "")


def _lockout_remaining(key):
    with _ATTEMPTS_LOCK:
        return max(0, int(_ATTEMPTS.get(key, (0, 0))[1] - time.time() + 0.999))


def _register_failed_login(key):
    now = time.time()
    with _ATTEMPTS_LOCK:
        if len(_ATTEMPTS) > 10_000:               # bound memory
            for k in [k for k, (_, until, seen) in _ATTEMPTS.items() if now - seen > 3600]:
                del _ATTEMPTS[k]
        n = _ATTEMPTS.get(key, (0, 0, 0))[0] + 1
        if n >= _MAX_FAILED_LOGINS:
            _ATTEMPTS[key] = (0, now + _LOCKOUT_SECONDS, now)
        else:
            _ATTEMPTS[key] = (n, 0, now)


def _clear_failed_logins(key):
    with _ATTEMPTS_LOCK:
        _ATTEMPTS.pop(key, None)


def _start_session(resp, profile_name, remember=True):
    # Clear anything left over from a previous user BEFORE storing the new one.
    _reset_user_state(keep_client=True)
    st.session_state._sb_session = {
        "access_token": resp.session.access_token,
        "refresh_token": resp.session.refresh_token,
    }
    st.session_state._sb_primed = True             # signing in already primed the client
    st.session_state._sb_user_id = resp.user.id
    st.session_state._eq_remember = bool(remember)
    st.session_state._sb_profile_name = profile_name.strip()


def _read_cookie(name):
    try:
        return st.context.cookies.get(name)
    except Exception:
        return None


def _write_cookies(values, clear=False):
    """Set (or clear) browser cookies via a zero-height component."""
    js_lines = []
    for k, v in values.items():
        val = "" if clear else urllib.parse.quote(str(v), safe="")
        age = 0 if clear else _COOKIE_DAYS * 86400
        js_lines.append(f"set('{k}','{val}',{age});")
    html = ("<script>(function(){try{var d=window.parent.document;"
            "var sec=window.parent.location.protocol==='https:'?'; Secure':'';"
            "function set(k,v,a){d.cookie=k+'='+v+'; path=/; max-age='+a+'; SameSite=Lax'+sec;}"
            + "".join(js_lines) + "}catch(e){}})();</script>")
    if hasattr(st, "iframe"):
        st.iframe(html, height=1)
    else:                                          # Streamlit older than st.iframe
        import streamlit.components.v1 as components
        components.html(html, height=0)


def _sync_cookie():
    """Keep the cookie in step with the current (possibly rotated) refresh token."""
    sess = st.session_state.get("_sb_session")
    if not sess or not st.session_state.get("_eq_remember", True):
        return
    rt = sess.get("refresh_token")
    if rt and rt != st.session_state.get("_cookie_rt"):
        _write_cookies({_COOKIE_RT: rt, _COOKIE_PN: current_profile_name()})
        st.session_state._cookie_rt = rt


def _try_restore_from_cookie():
    """On a fresh browser session (refresh / new tab), sign back in from the cookie."""
    if st.session_state.get("_restore_tried"):
        return False
    st.session_state._restore_tried = True
    rt = _read_cookie(_COOKIE_RT)
    if not rt:
        return False
    try:
        client = _get_client()
        resp = client.auth.refresh_session(urllib.parse.unquote(rt))
        if resp and resp.session and resp.user:
            meta = getattr(resp.user, "user_metadata", None) or {}
            pn = (urllib.parse.unquote(_read_cookie(_COOKIE_PN) or "")
                  or meta.get("profile_name") or "Member")
            _start_session(resp, pn)
            return True
    except Exception as e:
        _log.info("Cookie session restore failed", exc_info=True)
        if not _is_auth_rejection(e):
            return False                      # network problem: keep the cookie for next time
    st.session_state._eq_clear_cookie = True      # stale cookie: remove it
    return False


def sign_up(profile_name, password, remember=True):
    if not profile_name or not profile_name.strip():
        return False, "Enter a profile name."
    if len(profile_name.strip()) > 40:
        return False, "Profile name must be 40 characters or fewer."
    if len(password) < _MIN_PASSWORD_LEN:
        return False, f"Password must be at least {_MIN_PASSWORD_LEN} characters."
    if _normalise_name(password) == _normalise_name(profile_name):
        return False, "Password must be different from your profile name."
    client = _get_client()
    email = _synth_email(profile_name)
    try:
        resp = client.auth.sign_up({"email": email, "password": password,
                                    "options": {"data": {"profile_name": profile_name.strip()}}})
        if resp.session:
            _start_session(resp, profile_name, remember)
            return True, "Profile created!"
        _log.error("Signup returned no session — is 'Confirm email' still ON in Supabase?")
        return False, "Signup is not available right now. Please contact the app owner."
    except Exception as e:
        msg = str(e).lower()
        if "already registered" in msg or "already exists" in msg or "already been registered" in msg:
            return False, "That profile name is already taken — try logging in instead, or pick a different name."
        _log.error("Signup failed: %s", e)
        return False, "Could not create profile. Please try again in a moment."


def sign_in(profile_name, password, remember=True):
    if not profile_name or not password:
        return False, "Enter both profile name and password."
    key = _synth_email(profile_name)
    wait = _lockout_remaining(key)
    if wait:
        return False, f"Too many failed attempts. Please wait {wait}s and try again."
    client = _get_client()
    candidates = [key]
    legacy = _legacy_synth_email(profile_name)
    if legacy and legacy not in candidates:
        candidates.append(legacy)          # accounts created before the hash scheme
    for email in candidates:
        try:
            resp = client.auth.sign_in_with_password({"email": email, "password": password})
            if resp and resp.session:
                _start_session(resp, profile_name, remember)
                _clear_failed_logins(key)
                return True, "Logged in!"
        except Exception as e:
            if not _is_auth_rejection(e):
                _log.error("Login could not be checked", exc_info=True)
                return False, "Couldn't reach the login service. Please try again in a moment."
    _register_failed_login(key)
    return False, "Incorrect profile name or password."


def sign_out():
    try:
        _get_client().auth.sign_out()
    except Exception:
        _log.warning("Supabase sign_out failed", exc_info=True)
    # Wipe EVERYTHING per-user: profile, portfolios, MF store, Groq key, widget state.
    _reset_user_state(keep_client=False)
    st.session_state._eq_clear_cookie = True      # remove the login cookie on the next render
    st.session_state._restore_tried = True        # and don't auto-sign-in from the old one


def render_login_gate():
    """Call at the very top of the app. Returns True if the person is
    logged in and the rest of the app should render; otherwise shows
    the login/signup screen and returns False."""
    if not is_logged_in():
        if _try_restore_from_cookie():
            st.rerun()
    if is_logged_in():
        try:
            _get_client()
        except Exception:
            pass                                   # network trouble is handled when loading data
        if not st.session_state.get("_auth_lost"):
            _sync_cookie()
            return True
        # The login really ended (expired or signed out elsewhere). Leave the cookie:
        # another tab may have stored a newer one, which a page refresh will use.
        _reset_user_state(keep_client=False)
        st.session_state._restore_tried = True
        notify("Your session has ended. Refresh the page or log in again.")

    render_flash()
    if st.session_state.pop("_eq_clear_cookie", False):
        _write_cookies({_COOKIE_RT: "", _COOKIE_PN: ""}, clear=True)
        st.session_state.pop("_cookie_rt", None)

    st.markdown("""
    <style>
    .eq-login-brand{text-align:center;padding:48px 0 22px;}
    .eq-login-mark{display:inline-flex;align-items:center;justify-content:center;width:52px;height:52px;
        border-radius:14px;background:var(--bg-card);border:1px solid var(--border);font-size:26px;
        box-shadow:0 1px 2px rgba(25,38,35,.06);margin-bottom:14px;}
    .eq-login-title{font-family:var(--font-serif,'Fraunces',serif);font-size:30px;font-weight:600;
        color:var(--text-primary);letter-spacing:.5px;}
    .eq-login-sub{font-size:13px;color:var(--text-muted);margin-top:6px;}
    .eq-login-note{font-size:11px;color:var(--text-muted);text-align:center;margin-top:14px;line-height:1.6;}
    </style>
    <div class="eq-login-brand">
        <div class="eq-login-mark">📘</div>
        <div class="eq-login-title">EQUITEX PRO</div>
        <div class="eq-login-sub">Sign in with a profile name and password — no email needed</div>
    </div>""", unsafe_allow_html=True)

    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        tab1, tab2 = st.tabs(["🔑 Login", "✨ Create Profile"])

        with tab1:
            with st.form("login_form", clear_on_submit=False):
                name = st.text_input("Profile Name", key="login_name")
                pw = st.text_input("Password", type="password", key="login_pw")
                keep = st.checkbox("Keep me signed in on this device", value=True, key="login_keep",
                                   help="Turn this off on a shared computer.")
                submitted = st.form_submit_button("Login", type="primary", width='stretch')
            if submitted:
                ok, msg = sign_in(name, pw, keep)
                if ok:
                    st.rerun()
                else:
                    st.error(msg)

        with tab2:
            with st.form("signup_form", clear_on_submit=False):
                name2 = st.text_input("Choose a Profile Name", key="signup_name")
                pw2 = st.text_input(f"Choose a Password (min {_MIN_PASSWORD_LEN} characters)",
                                    type="password", key="signup_pw")
                keep2 = st.checkbox("Keep me signed in on this device", value=True, key="signup_keep",
                                    help="Turn this off on a shared computer.")
                submitted2 = st.form_submit_button("Create Profile", type="primary", width='stretch')
            st.markdown('<div class="eq-login-note">⚠️ There is <b>no password recovery</b> because no email is stored. '
                        'Keep your password safe and download a backup from the Dashboard now and then.</div>',
                        unsafe_allow_html=True)
            if submitted2:
                ok, msg = sign_up(name2, pw2, keep2)
                if ok:
                    st.rerun()
                else:
                    st.error(msg)

    return False


# ═══════════════════════════════════════════════════════════════════
# STORAGE — each function only ever touches the logged-in user's own
# row, enforced both here (via user_id) and at the database level
# (Row Level Security policies in supabase_setup.sql).
#
# Each row is read once per session and remembered together with its version
# (updated_at). A save only succeeds if the stored version is still the one we
# read, so another tab or device can never be silently overwritten.
# ═══════════════════════════════════════════════════════════════════
def _row_key(table):
    return f"_row_{table}"


def _missing_version_column(e):
    return "updated_at" in str(e)


def _fetch_row(table, uid):
    q = _get_client().table(table)
    if not st.session_state.get("_no_version_column"):
        try:
            resp = q.select("data,updated_at").eq("user_id", uid).limit(1).execute()
            r = resp.data[0] if resp.data else None
            return {"exists": bool(r), "raw": r["data"] if r else None, "ver": r["updated_at"] if r else None}
        except Exception as e:
            if not _missing_version_column(e):
                raise
            _log.warning("Table %s has no updated_at column — run supabase_setup.sql", table)
            st.session_state._no_version_column = True
    resp = _get_client().table(table).select("data").eq("user_id", uid).limit(1).execute()
    r = resp.data[0] if resp.data else None
    return {"exists": bool(r), "raw": r["data"] if r else None, "ver": None}


def _table_get(table, default):
    uid = st.session_state.get("_sb_user_id")
    if not uid:
        return default
    try:
        row = st.session_state.get(_row_key(table))
        if row is None:
            row = _fetch_row(table, uid)
            if row["exists"]:
                json.loads(row["raw"])            # unreadable data counts as a failed load
            st.session_state[_row_key(table)] = row
        return json.loads(row["raw"]) if row["exists"] else default
    except Exception:
        _log.error("Load failed for table %s", table, exc_info=True)
        return default


def load_failed(table):
    """True until this table has been read successfully in this session."""
    return _row_key(table) not in st.session_state


def ensure_loaded():
    """Read all of this person's data. False if any of it could not be read — the
    app must then stop, so nothing can be edited on top of missing data."""
    for t in _TABLES:
        _table_get(t, None)
    return not any(load_failed(t) for t in _TABLES)


def request_reload():
    """Forget everything loaded in this session; the next run reads it afresh."""
    st.session_state._eq_reload = True


def begin_run():
    if st.session_state.pop("_eq_reload", False):
        for k in list(st.session_state.keys()):
            if k not in _KEEP_ON_RELOAD and not k.startswith("_sb_"):
                st.session_state.pop(k, None)


class _Conflict(Exception):
    pass


def _table_save(table, value):
    """True only if the value is now stored."""
    uid = st.session_state.get("_sb_user_id")
    if not uid:
        return False
    if load_failed(table):
        notify("Your saved data could not be loaded, so this change was NOT saved (to avoid overwriting it).")
        return False
    row = st.session_state[_row_key(table)]
    raw = json.dumps(value, default=str)
    if row["exists"] and raw == row["raw"]:
        return True
    try:
        tbl = lambda: _get_client().table(table)
        payload = {"data": raw}
        if not st.session_state.get("_no_version_column"):
            payload["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        if not row["exists"]:
            try:
                resp = tbl().insert({"user_id": uid, **payload}).execute()
            except Exception as e:
                if "23505" in str(e) or "duplicate key" in str(e):
                    raise _Conflict
                raise
        elif row["ver"]:
            resp = tbl().update(payload).eq("user_id", uid).eq("updated_at", row["ver"]).execute()
        else:                                      # no version column: compare the content instead
            if _fetch_row(table, uid)["raw"] != row["raw"]:
                raise _Conflict
            resp = tbl().update(payload).eq("user_id", uid).execute()
        if not resp.data:
            raise _Conflict
        st.session_state[_row_key(table)] = {"exists": True, "raw": raw, "ver": resp.data[0].get("updated_at")}
        return True
    except _Conflict:
        _log.warning("Save conflict on table %s", table)
        notify("This data was changed in another tab or device, so your last change was not saved. "
               "The latest version has been loaded — please make the change again.")
        request_reload()
        return False
    except Exception:
        _log.error("Save failed for table %s", table, exc_info=True)
        notify("Could not save your last change. Please check your connection and try again.")
        return False


def get_portfolios():
    return _table_get("portfolios", [])

def save_portfolios(portfolios):
    return _table_save("portfolios", portfolios)


def get_finance_profile():
    return _table_get("profiles", {})

def save_finance_profile(profile):
    return _table_save("profiles", profile)


def get_mf_store():
    return _table_get("mf_store", {})

def save_mf_store(store):
    return _table_save("mf_store", store)


def delete_all_data():
    """Wipe this account's data (all 3 tables) — the account itself still exists.
    Returns the list of tables that could NOT be deleted."""
    uid = st.session_state.get("_sb_user_id")
    failed = []
    for table in _TABLES:
        try:
            _get_client().table(table).delete().eq("user_id", uid).execute()
        except Exception:
            _log.error("Delete failed for table %s", table, exc_info=True)
            failed.append(table)
    request_reload()
    return failed


# ═══════════════════════════════════════════════════════════════════
# FULL BACKUP — export everything to one downloadable file, and restore
# from it.
# ═══════════════════════════════════════════════════════════════════
def export_full_backup():
    """The backup as JSON text, or None if any part could not be read (never an
    empty file that merely looks like a backup)."""
    if not ensure_loaded():
        return None
    payload = {
        "_equitex_backup_version": _BACKUP_VERSION,
        "portfolios": get_portfolios(),
        "profile":    get_finance_profile(),
        "mf_store":   get_mf_store(),
    }
    return json.dumps(payload, indent=2, default=str)


def check_backup(json_text):
    """(payload, message). payload is None when the file must not be restored."""
    if len(json_text) > 5_000_000:
        return None, "Backup file is too large."
    try:
        payload = json.loads(json_text)
    except ValueError:
        return None, "That doesn't look like a valid backup file."
    if not isinstance(payload, dict) or "_equitex_backup_version" not in payload:
        return None, "This file doesn't look like an EQUITEX PRO backup."
    clean, problems = {}, []
    for key, fn in (("portfolios", clean_portfolios), ("profile", clean_profile), ("mf_store", clean_mf_store)):
        if key in payload:
            clean[key], bad = fn(payload[key])
            problems += bad
    if problems:
        return None, "This backup is damaged and was not restored: " + "; ".join(problems[:3]) + "."
    if not clean:
        return None, "Backup file was valid but contained no recognizable data."
    funds = sum(len(a["funds"]) for a in clean.get("mf_store", {}).get("accounts", {}).values()) \
        + len(clean.get("mf_store", {}).get("funds", []))
    return clean, (f"{len(clean.get('portfolios', []))} portfolio(s), {funds} mutual fund(s), "
                   f"profile: {clean.get('profile', {}).get('self_name') or 'no name set'}")


def restore_full_backup(json_text):
    payload, msg = check_backup(json_text)
    if payload is None:
        return False, msg
    savers = {"portfolios": save_portfolios, "profile": save_finance_profile, "mf_store": save_mf_store}
    failed = [k for k in payload if not savers[k](payload[k])]
    request_reload()                               # drop the old copy held in this session
    if failed:
        return False, "Only part of the backup was restored. Not restored: " + ", ".join(failed) + ". Please try again."
    return True, "Backup restored."
