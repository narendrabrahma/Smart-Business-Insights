# Smart Business Insights

Offline-first sales, profitability, growth, and customer-feedback analytics application for small shops, retailers, and local business owners. Data is stored locally in a single **SQLite** database (`data/smart_insights.db`), protected by local accounts with a **PIN**.

Everything runs locally with **no cloud backend, no external database server, and no internet connection required** after dependency installation. See [USER_MANUAL.md](USER_MANUAL.md) for the complete user & setup guide and [LOCAL_DATABASE.md](LOCAL_DATABASE.md) for account, PIN, recovery-code, and Recycle bin details.

## Key Capabilities

- **Upload CSV / Excel datasets** (`CSV`, `XLSX`, `XLS`) with automatic column detection, preview, and validation.
- **Local accounts with a PIN**, each with its own store profile, display currency, and private datasets.
- **Persistent local SQLite storage** with automatic schema creation and migrations (`src/db/connection.py`, `src/db/schema.py`).
- **Safe deletes & Recycle bin**: deleting datasets requires PIN verification and moves datasets to a restorable Recycle bin.
- **Duplicate file detection** via SHA-256 `file_hash`, with one-click reopen of saved datasets.
- **Sales, Profit, Growth & Feedback analytics** including offline scikit-learn sentiment classification, complaint topics, low-margin watchlists, flexible First-half vs Next-half / Manual date comparisons, and cross-dataset `Compare`.
- **Root-cause Recommendations & tracking** — driver breakdowns with `Pending`, `In Progress`, `Implemented`, and `Dismissed` status tracking saved locally.
- **Verified offline backups** — export CSV reports and download or restore full JSON backups or SQLite snapshots.

## Windows Desktop App & Transfer Instructions

### Option 1: Standalone Windows Desktop Executable (`SmartBusinessInsights.exe`)
Double-click **`SmartBusinessInsights.exe`** inside the project folder (no terminal window):
1. Checks whether `.venv` works on the current computer; if transferred to a new Windows PC, automatically triggers `SETUP_AND_RUN.bat --desktop` to rebuild `.venv` and install dependencies.
2. Shows a startup splash screen (`desktop_app.py`) while starting the local server on an available loopback port, opens **Smart Business Insights** in a dedicated standalone Windows app window (`msedge --app=...` / `chrome --app=...`), and stops the background server cleanly when closed.
3. Run **`Create_Windows_Shortcut.bat`** to create **Desktop** and **Start Menu** shortcuts with the custom app icon (`assets/app_icon.ico`).
   *(Silent VBScript fallback: `Smart_Business_Insights.vbs`. To recompile the `.exe` from `launcher/SmartBusinessInsightsLauncher.cs`, run `BUILD_EXE.bat`.)*

### Option 2: Browser launch / one-click setup (`SETUP_AND_RUN.bat`)
Double-click `SETUP_AND_RUN.bat` (or run it from Command Prompt):
1. Checks whether `.venv\Scripts\python.exe` is runnable on the current computer and can import all required libraries.
2. If `.venv` is missing or cannot run on a new computer (see portability note below), it automatically recreates `.venv` using Python `3.11+`, installs `requirements.txt`, and launches Streamlit (`index.py`).

### Option 3: Manual PowerShell setup (reproducible on another Windows PC)
Requires **Python 3.11 or newer** (tested on **Python 3.14.6**). No `.env` file or credentials are needed.

```powershell
# Run inside the project root folder
if (Test-Path .venv) { Remove-Item -Recurse -Force .venv }
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run index.py
```

If transferring cleanly to another Windows machine without existing local accounts, you can omit `data/smart_insights.db` — the app creates a clean SQLite database automatically on first launch.

## Environment, Portability & Model Notes

- **Virtual environment limitation**: `.venv` is kept in this project so it launches immediately on the current machine, but it is **not directly portable across computers**. Its `.venv\pyvenv.cfg` and `.venv\Scripts\activate.bat` contain machine-specific paths (`C:\Users\HOME\AppData\Local\Python\pythoncore-3.14-64` and `C:\Users\HOME\Desktop\SE Project\Returns_Intelligence\.venv`). On another Windows computer, recreate `.venv` with `SETUP_AND_RUN.bat` or the PowerShell steps above.
- **Verified runtime dependencies** (`requirements.txt`):
  - `streamlit>=1.50` (tested `1.67.0`)
  - `pandas` (tested `3.1.1`)
  - `numpy` (tested `2.5.5`)
  - `scikit-learn==1.9.1` (tested `1.9.1`)
  - `joblib` (tested `1.6.0`)
  - `plotly` (tested `7.2.0`)
  - `openpyxl` (tested `3.1.5`)
  - `xlrd` (tested `2.0.2`)
- **Sentiment model compatibility**: `models/sentiment_model.joblib` (TF-IDF + Logistic Regression pipeline serialized under `scikit-learn 1.6.1`) was verified loading and predicting under `scikit-learn 1.9.1` (it emits `InconsistentVersionWarning` at load time, which does not block inference). To retrain a native `sentiment_model_v2.joblib` on your installed `scikit-learn` version, run:
  ```powershell
  .\.venv\Scripts\python.exe tests/train_sentiment.py
  ```

## Application Pages

- **Workspace & profile** — Upload datasets, manage your Saved datasets library, switch active datasets, edit Store & Profile details, manage the Recycle bin, and create/restore backups.
- **Overview** — Executive KPI cards, top products, sales trend, category breakdown, and priority actions.
- **Sales** — Daily/weekly/monthly trends, top products, categories, regions, slowest sellers, and CSV exports.
- **Profit** — Total profit, total cost, top products by profit, profit by category, and loss-making items (when a cost column is present).
- **Growth** — First-half vs Next-half and Manual-date period comparisons across products, categories, and regions, plus anomaly alerts.
- **Feedback** — Offline sentiment classification, star ratings, complaint themes, and searchable reviews.
- **Recommendations** — Flexible First-half vs Next-half and Manual-date driver diagnostics and saved owner action tracking.
- **Compare** — Side-by-side comparison of two saved datasets or time periods.
- **Data check** — Detected column mapping, data quality diagnostics, and table preview.

## Project Structure

- `index.py` — Streamlit entrypoint, database startup, PIN authentication gate, top navigation
- `SmartBusinessInsights.exe` — Compiled Windows desktop executable launcher (`launcher/SmartBusinessInsightsLauncher.cs`, built via `BUILD_EXE.bat`)
- `desktop_app.py` — Standalone desktop app window manager & splash lifecycle
- `Smart_Business_Insights.vbs` & `Create_Windows_Shortcut.bat` — Silent launcher & Desktop/Start Menu shortcut installer
- `SETUP_AND_RUN.bat` — Windows setup/health-check/launch script
- `USER_MANUAL.md` & `LOCAL_DATABASE.md` — Complete user guide, operations, database, PIN, and recovery manuals
- `requirements.txt` — Core runtime Python dependencies
- `.streamlit/config.toml` — Streamlit theme and layout configuration
- `assets/style.css` — Custom UI stylesheet
- `src/db/` — SQLite location (`config.py`), schema & migrations (`schema.py`, `connection.py`), PIN auth (`auth.py`), repository & verified backups (`repository.py`, `backup.py`)
- `src/analysis/` — Column detection, sales, profit, growth, sentiment analysis, insights, recommendations
- `src/page_views/` — Streamlit views and sidebar filters
- `src/ui/` — Theme, Plotly charts, reusable components, session state, PIN confirmation dialog
- `models/` — Pre-trained offline scikit-learn sentiment model (`sentiment_model.joblib`)
- `data/samples/` — `sample_store.csv` demo dataset
- `tests/` — Calculation tests, database layer tests, workflow tests, and page smoke checks

## Verification Checks

```powershell
.\.venv\Scripts\python.exe tests/test_sales_calculations.py
.\.venv\Scripts\python.exe tests/smoke_pages.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```
