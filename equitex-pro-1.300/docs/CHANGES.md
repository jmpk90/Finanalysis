# EQUITEX PRO — security & UI patch

## Data-loss fix
- `mf_module.sync_to_finance` now loads the stored profile first (`fa_load`) and aborts if it can't confirm it.
- `finance_advisor.fa_save` never writes until the stored profile is known; it merges instead of replacing.
- `equitex_store._table_save` refuses to write to a table whose last load failed (network blip can't wipe data).

## Security
- Accounts: SHA-256 based synthetic id (no more collisions / empty ids for non-Latin names). Legacy accounts still log in.
- Password min 8, can't equal the profile name; login throttle (5 failures → 60 s lock); no-recovery warning shown at signup.
- Logout and login wipe ALL session state (profile, portfolios, MF data, Groq key).
- User-supplied text (names, assets, goals, loans, funds, accounts) is HTML-escaped before `unsafe_allow_html`.
- No tracebacks, file paths or raw exception text shown to users; full details go to server logs with a short ref ID.
- Backup restore validates structure and size.
- `supabase_setup.sql` added: RLS forced on, anon revoked, 4 per-user policies per table.

## UI
- 9 split `<div>` wrappers (opened in one `st.markdown`, closed in another — they never wrapped the widgets) converted to `st.container(border=True)`.
- Login/Create Profile now use forms (Enter submits), branded card, consistent styling.
- `_polish_css()`: unified containers, forms, buttons, focus rings, mobile padding.

## Design slice 1 (navigation, headers, Wealth tabs, Portfolio header)
- Top radio navbar replaced by a navy sidebar (brand, Dashboard/Portfolio/Wealth/Budget/AI Advisor, Add portfolio, portfolio list, profile + log out).
- Shared page header (eyebrow + serif title) on Dashboard, Portfolio, Wealth, Budget, AI Advisor.
- Quiet text tabs with green underline everywhere; emoji removed from the main tab labels.
- Primary buttons fixed for current Streamlit test-ids (they were rendering as plain outlines).
- Wealth: Overview · Profile · Assets · Liabilities · Goals · Projections (Excel import moved into Profile, holdings editor into Assets).
- Portfolio: four stat cards (holdings, invested, current value, P&L) and full-label toolbar buttons with icons.
- Fixed a navigation bug: "Analyze" link set main_nav to a value that was not in the radio options.

## Fixes after first run
- Sidebar can be re-opened: the header toolbar is no longer hidden (only the Deploy/menu items are).
- Login now survives a page refresh (refresh token + profile name in a browser cookie; cleared on log out).
- Supabase refresh-token rotation handled, so sessions no longer break after ~1 hour.
- `.streamlit/config.toml` added: light base theme + navy sidebar theme so text is always readable.

---

# Release: review fixes

## Before you deploy
1. Download a backup from the current app.
2. Run `supabase_setup.sql` again (safe to repeat; it adds `updated_at` if missing).
3. Deploy every file, including the new `equitex_core.py` and `.streamlit/config.toml`. Tested on Python 3.13.
4. On the Portfolio page, open "Check or correct tickers" → "Re-match all"; on Mutual Funds, press "Refresh NAVs". This repairs links made by older versions.

## Data safety
- Data is read once per session. If any of it can't be read, the app pauses with "Try again" instead of continuing with blanks.
- Saves are version-checked: another tab or device can no longer be overwritten.
- Profiles without a name load correctly; template import merges and asks first; restore is validated, confirmed and runs once.
- A backup is refused rather than produced empty; damaged data no longer blocks the app.
- Copying a month makes a real copy; holder name is kept; Clear / Load sample ask first.

## Numbers
- One net-worth calculation (`net_worth_summary`) for every page. Unpriced holdings count at cost.
- Tickers matched by ISIN or exact name; guesses are flagged for confirmation. Fractional quantities kept.
- Funds matched by ISIN (AMFI list); a name match must agree on Direct/Regular, Growth/IDCW and NAV.
- XIRR from statement transactions where available, otherwise estimated from the start date, otherwise blank.
- Statement re-import updates funds; PDFs go to the account you choose; CAMS/KFintech read through casparser.
- Loan balances include interest; NPS no longer counted twice; size bands and dividend yield corrected.

## Behaviour
- No invented news. One score and one BUY/HOLD/AVOID rule everywhere (70 / 50), independent of the chart period.
- AI scope selector works; the AI gets real figures and the page says what is sent.
- Analyzer picks any match; hide-values covers all pages; failed lookups are not cached.
- Login lock survives a refresh; "Keep me signed in" is optional; names and AI replies escaped; no raw errors shown.

## Tests
`pip install pytest && python -m pytest tests` (no network or database needed)

---

# Release: new interface

- New dark analyst workspace. All styling now lives in `equitex_ui.py`; the three older layers of CSS are gone.
- Only the open tab is computed, and chart controls redraw only the chart, so clicks respond much faster. Portfolio analysis runs four stocks at a time.
- Holdings, funds, loans, assets and peers are sortable, searchable tables. Amounts use Indian grouping (₹12,34,567).
- Dashboard: net worth by asset class, last session's change, and a "Needs attention" list.
- "Refresh prices" on the Dashboard and each portfolio; prices show their date.
- "Hide amounts" is in the sidebar on every page. Backup, restore and delete moved to Settings.
- Editing funds, assets and loans happens in one form under each table. "Quick edit" on Wealth was removed (use Profile and Liabilities).

Upload `equitex_ui.py` with the other files, and replace `.streamlit/config.toml`.

---

# Release: import formats

- Download buttons for the Zerodha, Angel One, other-broker and mutual fund formats, next to each upload box and in Settings. Each file has a sheet to fill in and a "How to fill" guide.
- Fixed: the Excel option for mutual funds always showed the PDF upload.
- Mutual fund Excel imports now let you choose the account, like PDFs. A fund file uploaded as stocks is refused with a clear message.
- The old .xls type is no longer offered, because it could not be read. Save such files as .xlsx.

---

# Release: tidy folders

The app now lives in the `equitex` folder; see README.md. `FinAnalysis_Pro.py` is still the file to run.
Delete these old files from GitHub: equitex_core.py, equitex_store.py, equitex_ui.py, finance_advisor.py,
mf_module.py, supabase_setup.sql, CHANGES.md (the last two are now in `docs`).

---

# Release: import replaces

- Importing holdings into a portfolio now replaces the old ones instead of adding to them. A second choice updates matching stocks and keeps the rest.
- A file with no holdings never removes anything. Tickers you confirmed are kept.

---

# Release: simpler app, brokers, editing in tables

- Every stock shows its broker. Importing a file updates only that broker's stocks. Filter by broker on the Stocks page.
- Assets, loans, goals, budget, stocks and funds are edited in their own table. The separate add/edit forms are gone.
- Mutual funds has its own menu entry. Fewer tabs: Stocks 2 (was 4 with funds), Research 4 (was 7), Mutual funds 3 (was 5), Wealth 5 (was 6), Budget entries in one table (was 4 tabs).
- Net worth is recorded once a day and charted on the Dashboard.
- "Needs attention" points out regular-plan funds.
- Removed: Compare tab (a portfolio table is on the Dashboard), sample data, Clear holdings, colour tag.

---

# Release: deposits

- New Wealth, Deposits tab for FDs and RDs: value today, value at maturity, totals by account, and what matures in the next 60 days. Maturities within 30 days also show on the Dashboard.
- One Excel for all deposits: download it (blank, or with your data), change it, upload it. Accounts and RD names in the file are replaced; the rest stays.
- FDs moved out of the Assets table into Deposits.

---

# Release: one Upload page, Nifty 50, automatic prices

- New Upload page: drop one or more files (Zerodha, Angel One, other broker, mutual fund Excel, CAS PDF, FD/RD). The app recognises each one and replaces the right data. All other upload boxes are gone, except restoring a backup in Settings.
- All templates are on the Upload page. The deposits template has a new sheet for money lent.
- Prices and NAVs update by themselves once per visit.
- Compare your stocks and your funds with the Nifty 50.
- Estimated gold price for gold in Assets.
- An FD that only moved to another account name is recognised and not duplicated.

---

# Version 1.100

- The version is shown on the login page and at the bottom of the menu. The app warns when some files are from another version.
- Versions are 1.XYZ: X major change, Y minor change, Z small fix.

---

# Version 1.200

- Dashboard shows everything you own by type (stocks, mutual funds, EPF/PPF/NPS, gold, property, FD & RD, cash & other) and loans. The list of stocks is gone from it.
- Portfolio is one page with only Stocks and Mutual funds. No analysis or comparison there.
- Wealth starts with Profile. Family members can be added, and every item has an owner: you by default, or anyone in the family. Overview shows whose wealth it is and lets you change owners in one table. Loans show whose name they are in.
- Advisor holds everything that analyses or plans: Ask AI, stock analysis, fund analysis, Nifty 50 comparison, goals and projections.
- Budget, Family now shows only who earns and who pays.

---

# Version 1.201

- Same app as 1.200. Every file now carries the release date, so it is easy to see which copy is new.

---

# Version 1.300

- New light design on every page. It no longer follows an older dark setting.
- Loans: outstanding amount and EMI can be edited while amounts are hidden, with one click on "Show amounts and edit". The same button is on every table with amounts.
- Dashboard: "Edit loans" opens the loans table.
- Amounts can be typed with commas or ₹ (41,500). Before, such an entry was ignored. Amounts show the Indian way: 36,50,000.
