# Local database, accounts and PIN

Smart Business Insights keeps everything in **one SQLite file** on your computer:
`data/smart_insights.db`. There is nothing to install and nothing to configure. The file is
created the first time you start the app.

(Earlier versions used MySQL. It is no longer needed: you can uninstall it, and the `.env` file is gone.)

## Accounts and PIN

* On first start you create an account: a name and a 4 to 8 digit PIN.
* Each account has its **own business profile and its own datasets**. Accounts on the same computer cannot see each other's data.
* The PIN is never stored, only a salted hash. 5 wrong PINs in a row lock the account for 5 minutes.
* You are shown a **recovery code** once. It is the only way to choose a new PIN if you forget it. Write it down.
* Refreshing the browser signs you out. Use **Sign out** in the sidebar when you leave.

The PIN protects the app and every delete. It does not encrypt the file: anyone who can copy
`smart_insights.db` can read it with other tools. For that, turn on disk encryption (BitLocker on Windows, FileVault on Mac).

## Deleting and the Recycle bin

* **Delete a dataset** (Workspace > Saved datasets): needs your PIN, then moves it to the **Recycle bin**.
* **Restore** (Workspace > Recycle bin): brings it back, no PIN needed.
* **Delete forever** and **Empty Recycle bin**: permanent, need your PIN.
* **Delete all datasets**, and **replacing data when restoring a backup**, need your PIN and also go to the Recycle bin first.
* **Delete my account** (Workspace > Account & security): needs your PIN and removes everything for good.

## Backups

* Workspace > Export & backup: download a JSON backup, or restore one.
* Workspace > Account & security: download a copy of the whole database file (all accounts).
* Backups made by the old MySQL version still restore: sign in, then use "Restore from backup".

## Moving the database file

Set the environment variable `SMART_INSIGHTS_DB` to a full file path before starting, for example:

```powershell
$env:SMART_INSIGHTS_DB = "D:\SmartInsights\my_data.db"
python -m streamlit run index.py
```

## If the app says "Local database problem"

The folder is probably read-only or protected. Move the project to a normal folder you own
(for example Documents), close any other copy of the app, and press **Retry**.
