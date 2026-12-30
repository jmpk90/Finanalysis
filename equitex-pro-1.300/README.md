# EQUITEX PRO

| Where | What it is |
|---|---|
| `FinAnalysis_Pro.py` | Start file. Streamlit runs this |
| `requirements.txt` | Libraries the app needs |
| `equitex/app.py` | Pages: Dashboard, Portfolio, Analyzer, Settings; stock prices and scores |
| `equitex/funds.py` | Mutual funds |
| `equitex/finance.py` | Wealth, Budget and AI Advisor |
| `equitex/store.py` | Login and saving to Supabase |
| `equitex/core.py` | Calculations, data checks and import formats |
| `equitex/upload.py` | The Upload page |
| `equitex/market.py` | Nifty 50 and gold price |
| `equitex/ui.py` | Colours, tables and charts |
| `.streamlit/config.toml` | Theme |
| `docs/` | Database script and change history |
| `tests/` | Automated checks. Not needed to run the app |

Secrets needed in Streamlit: `SUPABASE_URL` and `SUPABASE_KEY` (the anon key).
