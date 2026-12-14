"""Read one uploaded CSV or Excel file into a DataFrame and compute its content hash."""
import hashlib
from io import BytesIO

import openpyxl
import pandas as pd


def _read_xlsx_fast(raw_bytes: bytes) -> pd.DataFrame:
    """Stream .xlsx values in read-only mode (much faster & lower RAM on large sheets)."""
    wb = openpyxl.load_workbook(BytesIO(raw_bytes), read_only=True, data_only=True)
    try:
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        headers = None
        for row in rows_iter:
            if row and any(cell is not None for cell in row):
                headers = list(row)
                break
        if not headers:
            return pd.DataFrame()

        # Trim trailing empty header columns when no data sits beyond them
        while headers and headers[-1] is None:
            headers.pop()
        if not headers:
            return pd.DataFrame()

        width = len(headers)
        clean_headers = [
            f"Unnamed: {idx}" if (h is None or str(h).strip() == "") else str(h).strip()
            for idx, h in enumerate(headers)
        ]
        # Disambiguate duplicate header names the same way pandas.read_excel does (.1, .2, ...)
        seen: dict[str, int] = {}
        unique_headers = []
        for h in clean_headers:
            count = seen.get(h, 0)
            unique_headers.append(h if count == 0 else f"{h}.{count}")
            seen[h] = count + 1

        data_rows = []
        for row in rows_iter:
            if not row:
                continue
            vals = row[:width] if len(row) >= width else tuple(list(row) + [None] * (width - len(row)))
            if any(v is not None for v in vals):
                data_rows.append(vals)

        return pd.DataFrame.from_records(data_rows, columns=unique_headers)
    finally:
        wb.close()


def _read_dataframe_from_bytes(raw_bytes: bytes, filename: str) -> tuple[pd.DataFrame, str]:
    name = filename.lower()
    if name.endswith(".csv"):
        buffer = BytesIO(raw_bytes)
        try:
            return pd.read_csv(buffer, low_memory=False), "csv"
        except UnicodeDecodeError:
            buffer.seek(0)
            return pd.read_csv(buffer, encoding="latin-1", low_memory=False), "csv"
    if name.endswith(".xlsx"):
        try:
            df = _read_xlsx_fast(raw_bytes)
            if not df.empty or len(df.columns) > 0:
                return df, "xlsx"
        except Exception:
            pass
        return pd.read_excel(BytesIO(raw_bytes), engine="openpyxl"), "xlsx"
    if name.endswith(".xls"):
        return pd.read_excel(BytesIO(raw_bytes), engine="xlrd"), "xls"
    raise ValueError("Unsupported file format. Upload a CSV, XLSX or XLS file.")


def read_dataframe_with_hash(raw_bytes: bytes, filename: str) -> tuple[pd.DataFrame, str, str]:
    """Return (DataFrame, file_type, sha256_hex) directly from raw bytes."""
    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    df, file_type = _read_dataframe_from_bytes(raw_bytes, filename)
    return df, file_type, file_hash


def read_uploaded_file(uploaded_file):
    uploaded_file.seek(0)
    raw_bytes = uploaded_file.read()
    df, _ = _read_dataframe_from_bytes(raw_bytes, uploaded_file.name)
    return df


def read_uploaded_file_with_hash(uploaded_file) -> tuple[pd.DataFrame, str, str]:
    """Return (DataFrame, file_type, sha256_hex) for an uploaded Streamlit file."""
    uploaded_file.seek(0)
    raw_bytes = uploaded_file.read()
    return read_dataframe_with_hash(raw_bytes, uploaded_file.name)
