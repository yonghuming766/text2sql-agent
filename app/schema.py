"""Single source of truth for the demo schema, whitelist and LLM prompt text."""

from __future__ import annotations

ALLOWED_TABLES = frozenset(
    {"stores", "categories", "products", "members", "orders", "order_items", "inventory"}
)

DDL = """
CREATE TABLE stores (
    store_id      INTEGER PRIMARY KEY,
    store_name    TEXT NOT NULL UNIQUE,
    campus_zone   TEXT NOT NULL,
    opened_date   TEXT NOT NULL
);

CREATE TABLE categories (
    category_id   INTEGER PRIMARY KEY,
    category_name TEXT NOT NULL UNIQUE
);

CREATE TABLE products (
    product_id     INTEGER PRIMARY KEY,
    product_name   TEXT NOT NULL UNIQUE,
    category_id    INTEGER NOT NULL REFERENCES categories(category_id),
    unit_price     REAL NOT NULL CHECK (unit_price >= 0),
    unit_cost      REAL NOT NULL CHECK (unit_cost >= 0),
    supplier       TEXT NOT NULL,
    shelf_life_days INTEGER NOT NULL,
    is_active      INTEGER NOT NULL CHECK (is_active IN (0, 1))
);

CREATE TABLE members (
    member_id     INTEGER PRIMARY KEY,
    member_code   TEXT NOT NULL UNIQUE,
    member_name   TEXT NOT NULL,
    member_level  TEXT NOT NULL CHECK (member_level IN ('普通', '银卡', '金卡')),
    join_date     TEXT NOT NULL,
    points        INTEGER NOT NULL
);

CREATE TABLE orders (
    order_id        INTEGER PRIMARY KEY,
    member_id       INTEGER REFERENCES members(member_id),
    store_id        INTEGER NOT NULL REFERENCES stores(store_id),
    order_time      TEXT NOT NULL,
    payment_method  TEXT NOT NULL CHECK (payment_method IN ('微信', '支付宝', '校园卡', '现金')),
    total_amount    REAL NOT NULL CHECK (total_amount >= 0)
);

CREATE TABLE order_items (
    item_id     INTEGER PRIMARY KEY,
    order_id    INTEGER NOT NULL REFERENCES orders(order_id),
    product_id  INTEGER NOT NULL REFERENCES products(product_id),
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    unit_price  REAL NOT NULL CHECK (unit_price >= 0),
    UNIQUE (order_id, product_id)
);

CREATE TABLE inventory (
    store_id         INTEGER NOT NULL REFERENCES stores(store_id),
    product_id       INTEGER NOT NULL REFERENCES products(product_id),
    stock_qty        INTEGER NOT NULL CHECK (stock_qty >= 0),
    reorder_level    INTEGER NOT NULL CHECK (reorder_level >= 0),
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (store_id, product_id)
);

CREATE INDEX idx_orders_time ON orders(order_time);
CREATE INDEX idx_orders_store ON orders(store_id);
CREATE INDEX idx_orders_member ON orders(member_id);
CREATE INDEX idx_items_order ON order_items(order_id);
CREATE INDEX idx_items_product ON order_items(product_id);
CREATE INDEX idx_products_category ON products(category_id);
"""

SCHEMA_DOC = (
    "数据库方言：SQLite 3（窗口函数、CTE 可用）。业务数据库是只读的，只能查询下列 7 张表。\n"
    "数据期间：orders.order_time 覆盖 2025-09-01 00:00:00 至 2025-12-31 23:59:59；"
    "members.join_date 为 'YYYY-MM-DD'。\n"
    "金额单位均为人民币元。orders.total_amount 等于该订单所有 "
    "order_items.quantity * order_items.unit_price 之和（两位小数）。\n"
    "orders.member_id 为 NULL 表示匿名（非会员）订单。products.is_active = 1 表示在售，"
    "0 表示已下架（历史订单中仍可能出现）。inventory 是 2025-12-31 的库存快照；"
    "stock_qty < reorder_level 表示低于补货线。\n"
    "表结构：\n"
    + DDL.strip()
    + "\n\n提示：\n"
    "- 只输出一条 SELECT 或 WITH ... SELECT 查询，不要输出 Markdown 代码块或解释。\n"
    "- 不要使用多语句、DDL、DML、PRAGMA、ATTACH、sqlite_master / sqlite_schema。\n"
    "- 不要使用 REPLACE() 函数；不要读写文件或加载扩展。\n"
    "- 返回行数上限 200 行；查询超时约 2 秒。需要明细列表时请按题意排序并适度限制行数。\n"
)
