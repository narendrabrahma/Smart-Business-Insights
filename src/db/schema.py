"""SQLite schema for Smart Business Insights.

Every account (user) owns exactly one business profile. Central continuous ledgers
(sales_records, customer_reviews, expenses, products, customers) hold all records once,
while logical datasets act as overlapping date-range / domain views over those records.
"""

SCHEMA_VERSION = 2

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        pin_salt TEXT NOT NULL,
        pin_hash TEXT NOT NULL,
        recovery_salt TEXT NOT NULL,
        recovery_hash TEXT NOT NULL,
        failed_attempts INTEGER NOT NULL DEFAULT 0,
        locked_until REAL NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        last_login_at TEXT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS business_profile (
        business_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL UNIQUE,
        business_name TEXT NOT NULL,
        business_type TEXT NOT NULL DEFAULT 'Retail / E-Commerce',
        currency TEXT NOT NULL DEFAULT '₹',
        location TEXT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS data_imports (
        import_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        file_name TEXT NOT NULL,
        file_type TEXT NOT NULL,
        dataset_type TEXT NOT NULL,
        uploaded_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        total_rows INTEGER NOT NULL DEFAULT 0,
        imported_rows INTEGER NOT NULL DEFAULT 0,
        failed_rows INTEGER NOT NULL DEFAULT 0,
        import_status TEXT NOT NULL DEFAULT 'completed',
        error_message TEXT NULL,
        file_hash TEXT NOT NULL,
        source_columns_json TEXT NULL,
        detected_columns_json TEXT NULL,
        meta_json TEXT NULL,
        period_start TEXT NULL,
        period_end TEXT NULL,
        deleted_at TEXT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_imports_business ON data_imports (business_id, deleted_at)",
    "CREATE INDEX IF NOT EXISTS idx_imports_hash ON data_imports (business_id, file_hash)",
    """
    CREATE TABLE IF NOT EXISTS sales_records (
        record_id INTEGER PRIMARY KEY AUTOINCREMENT,
        import_id INTEGER NOT NULL,
        business_id INTEGER NULL,
        source_row_number INTEGER NOT NULL,
        transaction_date TEXT NULL,
        order_id TEXT NULL,
        customer_id TEXT NULL,
        product_name TEXT NULL,
        category TEXT NULL,
        region TEXT NULL,
        quantity REAL NULL,
        unit_price REAL NULL,
        revenue REAL NULL,
        cost REAL NULL,
        profit REAL NULL,
        discount REAL NULL,
        payment_method TEXT NULL,
        notes TEXT NULL,
        source_type TEXT NOT NULL DEFAULT 'imported',
        record_status TEXT NOT NULL DEFAULT 'active',
        external_key TEXT NULL,
        raw_data_json TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NULL,
        modified_by_import_id INTEGER NULL,
        FOREIGN KEY (import_id) REFERENCES data_imports(import_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_sales_import_row ON sales_records (import_id, source_row_number)",
    """
    CREATE TABLE IF NOT EXISTS customer_reviews (
        review_id INTEGER PRIMARY KEY AUTOINCREMENT,
        import_id INTEGER NOT NULL,
        business_id INTEGER NULL,
        record_id INTEGER NULL,
        source_row_number INTEGER NOT NULL,
        review_date TEXT NULL,
        product_name TEXT NULL,
        category TEXT NULL,
        region TEXT NULL,
        rating REAL NULL,
        review_text TEXT NOT NULL,
        predicted_sentiment TEXT NOT NULL,
        sentiment_confidence REAL NULL,
        combined_sentiment TEXT NOT NULL,
        sentiment_basis TEXT NULL,
        themes_json TEXT NULL,
        raw_data_json TEXT NULL,
        source_type TEXT NOT NULL DEFAULT 'imported',
        record_status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NULL,
        FOREIGN KEY (import_id) REFERENCES data_imports(import_id) ON DELETE CASCADE,
        FOREIGN KEY (record_id) REFERENCES sales_records(record_id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_reviews_import ON customer_reviews (import_id)",
    """
    CREATE TABLE IF NOT EXISTS analysis_snapshots (
        snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
        import_id INTEGER NOT NULL,
        business_id INTEGER NOT NULL,
        kpis_json TEXT NOT NULL,
        insights_json TEXT NOT NULL,
        briefing_text TEXT NOT NULL,
        summary_stats_json TEXT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (import_id) REFERENCES data_imports(import_id) ON DELETE CASCADE,
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_snapshots_import ON analysis_snapshots (import_id)",
    """
    CREATE TABLE IF NOT EXISTS recommendations (
        recommendation_id INTEGER PRIMARY KEY AUTOINCREMENT,
        import_id INTEGER NOT NULL,
        business_id INTEGER NOT NULL,
        priority TEXT NOT NULL,
        area TEXT NOT NULL,
        title TEXT NOT NULL,
        evidence TEXT NOT NULL,
        possible_reason TEXT NOT NULL,
        suggested_action TEXT NOT NULL,
        metric_to_watch TEXT NOT NULL,
        impact_score REAL NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'Pending',
        owner_notes TEXT NULL,
        implemented_at TEXT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (import_id) REFERENCES data_imports(import_id) ON DELETE CASCADE,
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_recs_import ON recommendations (import_id, status)",
    """
    CREATE TABLE IF NOT EXISTS datasets (
        dataset_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        description TEXT NULL,
        dataset_type TEXT NOT NULL DEFAULT 'sales',
        period_preset TEXT NOT NULL DEFAULT 'custom',
        start_date TEXT NOT NULL,
        end_date TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        archived_at TEXT NULL,
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE,
        UNIQUE (business_id, name COLLATE NOCASE)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_datasets_biz_status ON datasets (business_id, status, start_date, end_date)",
    """
    CREATE TABLE IF NOT EXISTS products (
        product_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        sku TEXT NULL,
        name TEXT NOT NULL,
        category TEXT NULL,
        current_price REAL NOT NULL DEFAULT 0,
        unit_cost REAL NULL,
        notes TEXT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE,
        UNIQUE (business_id, name COLLATE NOCASE)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_products_biz ON products (business_id, status)",
    """
    CREATE TABLE IF NOT EXISTS customers (
        customer_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        customer_code TEXT NOT NULL,
        name TEXT NOT NULL,
        phone TEXT NULL,
        email TEXT NULL,
        region TEXT NULL,
        notes TEXT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE,
        UNIQUE (business_id, customer_code COLLATE NOCASE)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_customers_biz ON customers (business_id, status)",
    """
    CREATE TABLE IF NOT EXISTS expenses (
        expense_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        expense_date TEXT NOT NULL,
        category TEXT NOT NULL,
        title TEXT NOT NULL,
        amount REAL NOT NULL,
        payment_method TEXT NULL,
        notes TEXT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_expenses_biz_date ON expenses (business_id, expense_date, status)",
    """
    CREATE TABLE IF NOT EXISTS import_history (
        history_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        import_id INTEGER NULL,
        target_dataset_id INTEGER NULL,
        original_filename TEXT NOT NULL,
        file_hash TEXT NULL,
        import_mode TEXT NOT NULL,
        added_count INTEGER NOT NULL DEFAULT 0,
        updated_count INTEGER NOT NULL DEFAULT 0,
        rejected_count INTEGER NOT NULL DEFAULT 0,
        duplicate_count INTEGER NOT NULL DEFAULT 0,
        removed_count INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'completed',
        column_mapping_json TEXT NULL,
        notes TEXT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE,
        FOREIGN KEY (import_id) REFERENCES data_imports(import_id) ON DELETE SET NULL,
        FOREIGN KEY (target_dataset_id) REFERENCES datasets(dataset_id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_imphist_biz ON import_history (business_id, created_at)",
    """
    CREATE TABLE IF NOT EXISTS record_history (
        history_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        entity_type TEXT NOT NULL,
        entity_id INTEGER NOT NULL,
        action TEXT NOT NULL,
        previous_json TEXT NULL,
        new_json TEXT NULL,
        source TEXT NOT NULL DEFAULT 'manual',
        import_id INTEGER NULL,
        changed_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_rechist_entity ON record_history (business_id, entity_type, entity_id, changed_at)",
    """
    CREATE TABLE IF NOT EXISTS dataset_history (
        history_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        dataset_id INTEGER NULL,
        action TEXT NOT NULL,
        details_json TEXT NULL,
        changed_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE,
        FOREIGN KEY (dataset_id) REFERENCES datasets(dataset_id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_dshist_biz ON dataset_history (business_id, dataset_id, changed_at)",
    """
    CREATE TABLE IF NOT EXISTS activity_history (
        activity_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NOT NULL,
        category TEXT NOT NULL,
        summary TEXT NOT NULL,
        details_json TEXT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_acthist_biz ON activity_history (business_id, created_at)",
    """
    CREATE TABLE IF NOT EXISTS backup_history (
        backup_id INTEGER PRIMARY KEY AUTOINCREMENT,
        business_id INTEGER NULL,
        backup_kind TEXT NOT NULL,
        file_name TEXT NOT NULL,
        checksum_sha256 TEXT NOT NULL,
        size_bytes INTEGER NOT NULL DEFAULT 0,
        summary_json TEXT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
        FOREIGN KEY (business_id) REFERENCES business_profile(business_id) ON DELETE SET NULL
    )
    """,
]

# Additive migrations for existing databases (run idempotently when upgrading from v1 -> v2)
ALTER_COLUMNS = {
    "sales_records": (
        ("business_id", "INTEGER NULL"),
        ("payment_method", "TEXT NULL"),
        ("notes", "TEXT NULL"),
        ("source_type", "TEXT NOT NULL DEFAULT 'imported'"),
        ("record_status", "TEXT NOT NULL DEFAULT 'active'"),
        ("external_key", "TEXT NULL"),
        ("updated_at", "TEXT NULL"),
        ("modified_by_import_id", "INTEGER NULL"),
    ),
    "customer_reviews": (
        ("business_id", "INTEGER NULL"),
        ("source_type", "TEXT NOT NULL DEFAULT 'imported'"),
        ("record_status", "TEXT NOT NULL DEFAULT 'active'"),
        ("updated_at", "TEXT NULL"),
    ),
}

POST_MIGRATION_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_sales_biz_date_status ON sales_records (business_id, transaction_date, record_status)",
    "CREATE INDEX IF NOT EXISTS idx_sales_external_key ON sales_records (business_id, external_key)",
    "CREATE INDEX IF NOT EXISTS idx_reviews_biz_date_status ON customer_reviews (business_id, review_date, record_status)",
)
