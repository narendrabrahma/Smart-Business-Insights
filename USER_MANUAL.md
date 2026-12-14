# Smart Business Insights — Complete User & Operations Manual

**Smart Business Insights** is an offline-first Windows desktop analytics application for retail stores and local businesses. All accounts, uploaded datasets, analysis results, and backups stay locally on your computer in a single SQLite file (`data/smart_insights.db`).

---

## 1. Quick Start & Running the Application

### Launching on Windows
1. **Recommended (Windows Desktop App `.exe`)**:
   Double-click **`SmartBusinessInsights.exe`** inside the `Smart_Business_Insights` folder.
   - Starts without a terminal window, displays a brief startup splash screen, opens the application in a dedicated desktop window, and automatically stops the background server when you close the window.
   - **Important**: Keep `SmartBusinessInsights.exe` inside the `Smart_Business_Insights` project folder alongside `index.py`, `desktop_app.py`, `src/`, `models/`, and `assets/`.
2. **Create Desktop & Start Menu Shortcuts**:
   Double-click **`Create_Windows_Shortcut.bat`** inside the project folder to create shortcuts named **Smart Business Insights** with the custom app icon (`assets/app_icon.ico`).
3. **Silent VBScript Fallback Launcher**:
   Double-click **`Smart_Business_Insights.vbs`** (behaves identically to the `.exe` launcher).
4. **Browser Mode**:
   Double-click **`SETUP_AND_RUN.bat`** (or run `.\.venv\Scripts\python.exe -m streamlit run index.py`) to open the app in your default web browser.

---

## 2. Installing on Another Windows Computer

1. Install **Python 3.11 or newer** (tested on **Python 3.14.6**) from [python.org/downloads](https://www.python.org/downloads/), enabling **Add Python to PATH** and the **Python Launcher (`py`)**.
2. Copy the entire `Smart_Business_Insights` folder to the target Windows computer.
   - Optional: If you want a fresh empty database without existing test accounts, omit `data/smart_insights.db`; the app creates a clean database automatically on first launch.
3. Double-click **`SmartBusinessInsights.exe`** (or **`SETUP_AND_RUN.bat`**).
   - Because `.venv` contains machine-specific paths from the original PC, the launcher automatically detects that the copied `.venv` cannot run on the new PC, rebuilds `.venv`, installs packages from `requirements.txt`, and opens the app.

### Rebuilding `SmartBusinessInsights.exe` (Optional)
If you ever modify `launcher\SmartBusinessInsightsLauncher.cs` or `assets\app_icon.ico`, run **`BUILD_EXE.bat`** (uses Windows built-in .NET Framework 4.x `csc.exe`).

---

## 3. Accounts, PINs & Password Recovery

1. **Create Account**:
   - Open the **Create account** tab on the Sign-in screen.
   - Enter **Username**, **Store / business name**, **Display currency** (`₹`, `$`, `€`, `£`, `AED`, `SGD`, `AUD`, `CAD`), and a **4–8 digit numeric PIN**.
   - **Save your Recovery Code**: After creating an account, a one-time recovery code is shown (`XXXX-XXXX-XXXX`). Confirm you saved it, then sign in with your username and PIN.
2. **Sign In**:
   - Signs in directly to **Workspace & profile**.
   - 5 incorrect PIN attempts in a row temporarily lock the account for 5 minutes.
3. **Forgot Password / Reset PIN**:
   - Click **Forgot password?** beneath the Sign-in button, enter your **Username**, saved **Recovery code**, and a new **4–8 digit PIN**. Resetting rotates your recovery code and issues a new one.

---

## 4. Uploading Datasets & Supported Formats

Go to **Workspace & profile → Data & Import** to upload **CSV**, **XLSX**, or **XLS** files (up to 200 MB per file).

### Automatic Column Detection
Headers are matched flexibly (supporting spaces, underscores, and **CamelCase / PascalCase** names such as `UnitPrice`, `TotalPrice`, `OrderID`, `OrderDate`, `CustomerName`):

| Business Field | Recognized Column Names (Examples) |
| :--- | :--- |
| **Order Date** | `Date`, `OrderDate`, `order_date`, `purchase_date`, `transaction_date`, `invoice_date` |
| **Sales Amount / Revenue** | `Sales`, `Revenue`, `TotalPrice`, `TotalSales`, `SalesAmount`, `OrderTotal`, `TotalAmount`, `LineTotal`, `NetSales` |
| **Price** | `UnitPrice`, `Price`, `unit_price`, `selling_price`, `product_price` |
| **Quantity** | `Quantity`, `Qty`, `Units`, `UnitsSold`, `quantity_sold` |
| **Product** | `Product`, `ProductName`, `Item`, `SKU`, `Description` |
| **Category** | `Category`, `ProductCategory`, `Department` |
| **Cost** *(optional, enables Profit)* | `UnitCost`, `Cost`, `COGS`, `TotalCost`, `cost_price` |
| **Order ID / Customer / Region** | `OrderID`, `InvoiceNo`, `CustomerID`, `CustomerName`, `Region`, `Location`, `Country` |
| **Reviews & Ratings** *(optional)* | `ReviewText`, `CustomerReview`, `Feedback`, `Comments`, `Rating`, `Stars` |

- Datasets must contain at least **sales columns** (`Revenue`/`Sales`/`TotalPrice` or `Price`/`UnitPrice` × `Quantity`) or **customer review text** (`ReviewText`).
- **Duplicate detection**: Files are hashed (`SHA-256`). If the exact file was already saved in your workspace, you can reopen the existing dataset in one click or save a new copy.
- **Switching saved datasets**: Use the sidebar **Switch dataset** selector (`#1 · ...`, `#2 · ...`) or **Saved datasets library** in **Workspace & profile** at any time.

---

## 5. Analytics Pages Overview

Use the top navigation bar (and sidebar **Display** / **Filters & period** controls) to explore active dataset insights:

1. **Overview**: Executive summary with KPI cards, top performing products, sales trend (`Day` / `Week` / `Month` + moving average toggle), distinct-color **Sales by category** chart, product ranking, and priority actions.
2. **Sales**: Top products (`Top 5 / 10 / 15 / 25`), category & region breakdowns, slowest sellers table, and downloadable CSV exports.
3. **Profit**: Total profit, total cost, top products by profit, profit by category, and any loss-making items *(requires a Cost column)*.
4. **Growth**: Period-over-period comparisons using **First half vs Next half** or **Manual dates** across products, categories, and regions, plus concentration risk and period anomaly detection.
5. **Feedback**: Offline scikit-learn sentiment classification (`Positive`, `Neutral`, `Negative`), star ratings breakdown, complaint topic detection (Quality, Delivery, Fit & size, Price, Comfort, Packaging, Service), and searchable review browser.
6. **Recommendations**: Root-cause diagnostics comparing **First half vs Next half** or **Manual dates**, urgency breakdown chart, evidence + likely reason + action cards, and local action tracking (`Pending`, `In Progress`, `Implemented`, `Dismissed` + owner notes).
7. **Compare**: Side-by-side comparison of **two time periods** within one dataset or **two saved datasets** across KPIs, categories, and products.
8. **Data check**: Column detection mapping, row/column completeness chart, data quality notes, and raw table preview.
9. **Workspace & profile** *(also accessible via the top-right user initial circle)*:
   - **Data & Import**: Upload new datasets and manage the Saved datasets library.
   - **Store & Profile**: Update Store/business name, Display currency, Location, and account PIN, inspect local SQLite stats, download a `.db` snapshot, or delete your account (PIN required).
   - **Recycle bin & Backups**: Restore or permanently purge deleted datasets (PIN required), generate integrity-checked **JSON backups** or **SQLite snapshots**, and safely verify/restore backups.

---

## 6. Verification & Diagnostic Commands

Run any of these checks from `Smart_Business_Insights` in PowerShell:

```powershell
# 1. Check EXE & Desktop Launcher readiness
.\SmartBusinessInsights.exe --check
.\.venv\Scripts\python.exe desktop_app.py --check

# 2. Run pure sales, profit, margin, sentiment & column detection tests (15 checks)
.\.venv\Scripts\python.exe tests/test_sales_calculations.py

# 3. Run UI page rendering smoke tests across all pages & states
.\.venv\Scripts\python.exe tests/smoke_pages.py

# 4. Run full unittest suite (Auth, DB layer, Workflows, Comparisons, Backups, Desktop EXE/Server)
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

---

## 7. Troubleshooting

- **`SmartBusinessInsights.exe` shows missing files error**: Ensure `SmartBusinessInsights.exe` stays inside the main `Smart_Business_Insights` folder (not moved alone to Desktop — use `Create_Windows_Shortcut.bat` for Desktop/Start Menu shortcuts).
- **Copied project fails on a new PC**: Ensure Python `3.11+` is installed on the new PC and run `SmartBusinessInsights.exe` or `SETUP_AND_RUN.bat` with internet access once so `.venv` rebuilds and installs `requirements.txt`.
- **"Local database problem"**: Move the folder out of write-protected directories (for example to `Documents\Smart_Business_Insights`) or close other running copies, then click **Retry**.
- **Sentiment model warning (`InconsistentVersionWarning`)**: `models/sentiment_model.joblib` was serialized with `scikit-learn 1.6.1` and verified working cleanly under `1.9.1`. Optionally retrain a native `1.9.1` model file (`sentiment_model_v2.joblib`) via `.\.venv\Scripts\python.exe tests/train_sentiment.py`.
