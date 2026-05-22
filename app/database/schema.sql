CREATE TABLE IF NOT EXISTS stores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_code TEXT NOT NULL UNIQUE,
    store_name TEXT NOT NULL,
    platform TEXT DEFAULT 'Walmart',
    is_enabled INTEGER DEFAULT 1,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_code TEXT NOT NULL,
    store_name TEXT NOT NULL,
    platform_order_id TEXT NOT NULL,
    purchase_order_id TEXT,
    order_type TEXT,
    payment_time TEXT,
    ship_deadline TEXT,
    ship_time TEXT,
    delivery_date TEXT,
    customer_name TEXT,
    recipient_phone TEXT DEFAULT '',
    address1 TEXT DEFAULT '',
    address2 TEXT DEFAULT '',
    city TEXT DEFAULT '',
    state TEXT DEFAULT '',
    postal_code TEXT DEFAULT '',
    country TEXT DEFAULT '',
    shipping_method TEXT,
    tracking_number TEXT,
    seller_tail_shipping_usd REAL DEFAULT 0,
    order_status TEXT,
    order_total_amount REAL DEFAULT 0,
    created_at TEXT,
    updated_at TEXT,
    is_exception INTEGER DEFAULT 0,
    exception_remark TEXT
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_code TEXT NOT NULL,
    store_name TEXT NOT NULL,
    platform_order_id TEXT NOT NULL,
    line_no TEXT,
    sku TEXT,
    product_name TEXT,
    unit_price REAL DEFAULT 0,
    quantity REAL DEFAULT 0,
    item_amount REAL DEFAULT 0,
    carrier TEXT,
    tracking_number TEXT,
    ad_cost REAL DEFAULT 0,
    -- Deprecated: retained only for backward compatibility with historical data snapshots.
    real_profit REAL DEFAULT 0,
    -- Deprecated: retained only for backward compatibility with historical data snapshots.
    real_margin REAL DEFAULT 0,
    ad_batch_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_stores_store_code
ON stores(store_code);

CREATE INDEX IF NOT EXISTS idx_orders_store_platform
ON orders(store_code, platform_order_id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_unique_platform
ON orders(platform_order_id);

CREATE INDEX IF NOT EXISTS idx_orders_payment_time
ON orders(payment_time);

CREATE INDEX IF NOT EXISTS idx_items_store_platform
ON order_items(store_code, platform_order_id);

CREATE INDEX IF NOT EXISTS idx_items_sku
ON order_items(sku);

CREATE UNIQUE INDEX IF NOT EXISTS idx_items_unique_line
ON order_items(store_code, platform_order_id, line_no, sku);

CREATE TABLE IF NOT EXISTS return_order_reasons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_code TEXT NOT NULL,
    store_name TEXT NOT NULL,
    return_order_id TEXT NOT NULL,
    return_order_line_number TEXT NOT NULL,
    customer_order_id TEXT DEFAULT '',
    purchase_order_id TEXT DEFAULT '',
    seller_order_id TEXT DEFAULT '',
    sku TEXT DEFAULT '',
    product_name TEXT DEFAULT '',
    refund_mode TEXT DEFAULT '',
    return_type TEXT DEFAULT '',
    refund_channel TEXT DEFAULT '',
    return_channel TEXT DEFAULT '',
    return_reason TEXT DEFAULT '',
    return_description TEXT DEFAULT '',
    current_refund_status TEXT DEFAULT '',
    line_status TEXT DEFAULT '',
    event_tags TEXT DEFAULT '',
    event_descriptions TEXT DEFAULT '',
    total_refund_amount REAL DEFAULT 0,
    unit_price REAL DEFAULT 0,
    line_total REAL DEFAULT 0,
    quantity REAL DEFAULT 0,
    return_order_date TEXT DEFAULT '',
    status_time TEXT DEFAULT '',
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(store_code, return_order_id, return_order_line_number)
);

CREATE INDEX IF NOT EXISTS idx_return_order_reasons_lookup
ON return_order_reasons(store_code, purchase_order_id, sku);

CREATE INDEX IF NOT EXISTS idx_return_order_reasons_return_order
ON return_order_reasons(return_order_id, return_order_line_number);

CREATE TABLE IF NOT EXISTS order_store_conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform_order_id TEXT NOT NULL,
    purchase_order_id TEXT,
    existing_store_code TEXT NOT NULL,
    existing_store_name TEXT,
    incoming_store_code TEXT NOT NULL,
    incoming_store_name TEXT,
    source_module TEXT NOT NULL,
    source_batch_id TEXT,
    resolution TEXT NOT NULL DEFAULT 'blocked',
    detail_json TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_order_store_conflicts_platform
ON order_store_conflicts(platform_order_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_order_store_conflicts_incoming_store
ON order_store_conflicts(incoming_store_code, created_at DESC);

CREATE TABLE IF NOT EXISTS inventory_wfs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_code TEXT NOT NULL,
    store_name TEXT NOT NULL,
    sku TEXT NOT NULL,
    item_id TEXT,
    product_name_cn TEXT,
    daily_sales REAL DEFAULT 0,
    daily_units_sold REAL DEFAULT 0,
    available_units REAL DEFAULT 0,
    reserved_units REAL DEFAULT 0,
    inbound_units REAL DEFAULT 0,
    unavailable_units REAL DEFAULT 0,
    days_of_supply REAL DEFAULT 0,
    out_of_stock_date TEXT,
    sell_through_rate REAL DEFAULT 0,
    local_available_qty REAL DEFAULT 0,
    overseas_warehouse_qty REAL DEFAULT 0,
    first_leg_inbound_qty REAL DEFAULT 0,
    total_available_qty REAL DEFAULT 0,
    sales_group TEXT,
    nearest_arrival_date TEXT,
    final_arrival_date TEXT,
    production_cycle_days REAL DEFAULT 0,
    shipping_lead_days REAL DEFAULT 0,
    launch_date TEXT,
    remark TEXT,
    updated_at TEXT,
    UNIQUE(store_code, sku)
);

CREATE TABLE IF NOT EXISTS inventory_snapshot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store TEXT,
    store_code TEXT,
    sku TEXT NOT NULL,
    item_id TEXT,
    product_name_cn TEXT,
    launch_date TEXT,
    available_units REAL DEFAULT 0,
    reserved_units REAL DEFAULT 0,
    inbound_units REAL DEFAULT 0,
    local_available_qty REAL DEFAULT 0,
    overseas_warehouse_qty REAL DEFAULT 0,
    first_leg_inbound_qty REAL DEFAULT 0,
    total_inbound_qty REAL DEFAULT 0,
    nearest_arrival_date TEXT,
    final_arrival_date TEXT,
    daily_units_7d REAL DEFAULT 0,
    daily_units_30d REAL DEFAULT 0,
    tacos REAL DEFAULT 0,
    unit_profit_usd REAL DEFAULT 0,
    listing_quality REAL DEFAULT 0,
    production_cycle_days REAL DEFAULT 0,
    shipping_lead_days REAL DEFAULT 0,
    remark TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(store_code, sku)
);

CREATE TABLE IF NOT EXISTS sku_master (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store TEXT,
    sku TEXT NOT NULL UNIQUE,
    parent_sku TEXT,
    warehouse_code TEXT DEFAULT '',
    product_id TEXT,
    variant_group_id TEXT,
    primary_category_path TEXT,
    product_name TEXT,
    product_name_en TEXT,
    product_name_cn TEXT,
    product_group TEXT,
    listing_quality_score REAL DEFAULT 0,
    content_discoverability_score REAL DEFAULT 0,
    offer_score REAL DEFAULT 0,
    rating_review_score REAL DEFAULT 0,
    shipping_score REAL DEFAULT 0,
    price_score REAL DEFAULT 0,
    publish_instock_score REAL DEFAULT 0,
    listing_issue_count INTEGER DEFAULT 0,
    listing_issue_summary TEXT,
    listing_quality_store_code TEXT,
    listing_quality_updated_at TEXT,
    exchange_rate REAL DEFAULT 0,
    sale_price_usd REAL DEFAULT 0,
    volume TEXT,
    weight_kg REAL DEFAULT 0,
    package_length_in REAL DEFAULT 0,
    package_width_in REAL DEFAULT 0,
    package_height_in REAL DEFAULT 0,
    product_weight_lb REAL DEFAULT 0,
    chargeable_weight_lb REAL DEFAULT 0,
    product_cost_rmb REAL DEFAULT 0,
    product_cost_usd REAL DEFAULT 0,
    first_leg_usd REAL DEFAULT 0,
    platform_commission_rate REAL DEFAULT 0,
    monthly_storage_usd REAL DEFAULT 0,
    transaction_fee_usd REAL DEFAULT 0,
    base_cost_usd REAL DEFAULT 0,
    wfs_fee_usd REAL DEFAULT 0,
    seller_tail_shipping_usd REAL DEFAULT 0,
    wfs_total_cost_usd REAL DEFAULT 0,
    seller_total_cost_usd REAL DEFAULT 0,
    tax_usd REAL DEFAULT 0,
    total_cost_usd REAL DEFAULT 0,
    gross_profit_usd REAL DEFAULT 0,
    offer_start_date TEXT,
    reviews_count INTEGER DEFAULT 0,
    average_rating REAL DEFAULT 0,
    primary_image_url TEXT,
    item_page_url TEXT,
    platform_gross_margin REAL DEFAULT 0,
    gross_profit_rmb REAL DEFAULT 0,
    ad_rate REAL DEFAULT 0,
    return_rate REAL DEFAULT 0,
    net_margin REAL DEFAULT 0,
    net_profit_rmb REAL DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    created_at TEXT,
    updated_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_sku_master_sku
ON sku_master(sku);

CREATE INDEX IF NOT EXISTS idx_sku_master_product_id
ON sku_master(product_id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_sku_master_unique_sku
ON sku_master(sku);

CREATE INDEX IF NOT EXISTS idx_sku_master_warehouse_code
ON sku_master(warehouse_code);

CREATE INDEX IF NOT EXISTS idx_inventory_wfs_store_code
ON inventory_wfs(store_code);

CREATE INDEX IF NOT EXISTS idx_inventory_wfs_sku
ON inventory_wfs(sku);

CREATE INDEX IF NOT EXISTS idx_inventory_wfs_sales_group
ON inventory_wfs(sales_group);

CREATE UNIQUE INDEX IF NOT EXISTS idx_inventory_wfs_unique_store_sku
ON inventory_wfs(store_code, sku);

CREATE INDEX IF NOT EXISTS idx_inventory_snapshot_store_sku
ON inventory_snapshot(store_code, sku);

CREATE TABLE IF NOT EXISTS ad_import_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL UNIQUE,
    store_code TEXT NOT NULL,
    store_name TEXT NOT NULL,
    source_file TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    row_count INTEGER DEFAULT 0,
    start_date TEXT,
    end_date TEXT,
    created_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_ad_import_batches_store_hash
ON ad_import_batches(store_code, file_hash);

CREATE TABLE IF NOT EXISTS ad_data (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    store_code TEXT NOT NULL,
    store_name TEXT NOT NULL,
    report_date TEXT NOT NULL,
    sku TEXT,
    item_id TEXT,
    ad_spend REAL DEFAULT 0,
    ad_sales REAL DEFAULT 0,
    ad_orders REAL DEFAULT 0,
    impressions REAL DEFAULT 0,
    clicks REAL DEFAULT 0,
    campaign_name TEXT,
    campaign_id TEXT,
    ad_type TEXT,
    allocation_status TEXT DEFAULT '',
    source_file TEXT,
    created_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_ad_data_store_date
ON ad_data(store_code, report_date);

CREATE INDEX IF NOT EXISTS idx_ad_data_store_sku
ON ad_data(store_code, sku);

CREATE INDEX IF NOT EXISTS idx_ad_data_store_item
ON ad_data(store_code, item_id);

CREATE INDEX IF NOT EXISTS idx_ad_data_batch
ON ad_data(batch_id);
