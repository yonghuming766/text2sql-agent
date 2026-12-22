"""Deterministic generator for the self-contained campus retail SQLite database."""

from __future__ import annotations

import datetime as dt
import random
import sqlite3
from pathlib import Path

from . import catalog
from .schema import DDL

DEFAULT_SEED = 20251231
DATA_START = dt.date(2025, 9, 1)
DATA_END = dt.date(2025, 12, 31)
ORDER_COUNT = 1500
MEMBER_COUNT = 60

# Hour -> relative demand.  The shop is open roughly 08:00-22:59.
_HOUR_WEIGHTS = {
    8: 2, 9: 3, 10: 4, 11: 6, 12: 10, 13: 7, 14: 4, 15: 3,
    16: 4, 17: 7, 18: 10, 19: 8, 20: 6, 21: 4, 22: 2,
}
_STORE_WEIGHTS = [0.26, 0.19, 0.22, 0.21, 0.12]
_PAY_WEIGHTS = [0.32, 0.18, 0.38, 0.12]  # 微信, 支付宝, 校园卡, 现金
_LEVEL_WEIGHTS = [0.50, 0.32, 0.18]  # 普通, 银卡, 金卡


def _weighted_choice(rng: random.Random, items, weights):
    total = sum(weights)
    point = rng.random() * total
    acc = 0.0
    for item, weight in zip(items, weights):
        acc += weight
        if point < acc:
            return item
    return items[-1]


def _weighted_without_replacement(rng: random.Random, weights: dict[int, float], k: int):
    pool = dict(weights)
    picked = []
    for _ in range(k):
        ids = list(pool)
        chosen = _weighted_choice(rng, ids, [pool[i] for i in ids])
        picked.append(chosen)
        del pool[chosen]
    return picked


def _build_members(rng: random.Random):
    members = []
    fall_indexes = [i for i in range(MEMBER_COUNT) if i % 5 in (0, 1)]  # 24 members
    fall_month = {i: 9 + (k % 4) for k, i in enumerate(fall_indexes)}
    for i in range(MEMBER_COUNT):
        level = _weighted_choice(rng, catalog.MEMBER_LEVELS, _LEVEL_WEIGHTS)
        if i in fall_month:
            month = fall_month[i]
            max_day = 30 if month in (9, 11) else 31
            join_date = dt.date(2025, month, rng.randint(1, max_day)).isoformat()
        else:
            offset = rng.randrange(0, 365)
            join_date = (dt.date(2024, 9, 1) + dt.timedelta(days=offset)).isoformat()
        points_ranges = {"普通": (0, 900), "银卡": (600, 2000), "金卡": (1500, 4000)}
        low, high = points_ranges[level]
        members.append(
            (i + 1, f"M{i + 1:03d}", f"会员{i + 1:03d}", level, join_date, rng.randint(low, high))
        )
    return members


def _build_orders_and_items(rng: random.Random):
    total_days = (DATA_END - DATA_START).days + 1  # 122
    base_per_day = 8
    day_indexes = []
    for day in range(total_days):
        day_indexes.extend([day] * base_per_day)
    for _ in range(ORDER_COUNT - len(day_indexes)):
        day_indexes.append(rng.randrange(total_days))

    product_weights = catalog.product_demand_weights()
    hours = list(_HOUR_WEIGHTS)
    hour_weights = [_HOUR_WEIGHTS[h] for h in hours]
    line_count_choices = [1, 2, 3, 4]
    line_count_weights = [0.24, 0.40, 0.24, 0.12]
    qty_choices = [1, 2, 3, 4]
    qty_weights = [0.60, 0.27, 0.09, 0.04]
    price_by_id = {p[0]: p[4] for p in catalog.PRODUCTS}

    drafts = []
    for day in day_indexes:
        hour = _weighted_choice(rng, hours, hour_weights)
        stamp = dt.datetime.combine(DATA_START + dt.timedelta(days=day), dt.time(hour, 0, 0))
        stamp += dt.timedelta(minutes=rng.randint(0, 59), seconds=rng.randint(0, 59))
        store_id = _weighted_choice(rng, [1, 2, 3, 4, 5], _STORE_WEIGHTS)
        member_id = rng.randint(1, MEMBER_COUNT) if rng.random() < 0.62 else None
        payment = _weighted_choice(rng, catalog.PAYMENT_METHODS, _PAY_WEIGHTS)
        line_count = _weighted_choice(rng, line_count_choices, line_count_weights)
        product_ids = _weighted_without_replacement(rng, product_weights, line_count)
        items = []
        for product_id in product_ids:
            quantity = _weighted_choice(rng, qty_choices, qty_weights)
            items.append((product_id, quantity, price_by_id[product_id]))
        total_amount = round(sum(q * p for _, q, p in items), 2)
        drafts.append(
            {
                "order_time": stamp.strftime("%Y-%m-%d %H:%M:%S"),
                "store_id": store_id,
                "member_id": member_id,
                "payment_method": payment,
                "total_amount": total_amount,
                "items": items,
            }
        )

    drafts.sort(key=lambda o: (o["order_time"], o["store_id"], o["member_id"] or 0))
    orders = []
    items_rows = []
    item_id = 0
    for order_id, order in enumerate(drafts, start=1):
        orders.append(
            (
                order_id,
                order["member_id"],
                order["store_id"],
                order["order_time"],
                order["payment_method"],
                order["total_amount"],
            )
        )
        for product_id, quantity, unit_price in order["items"]:
            item_id += 1
            items_rows.append((item_id, order_id, product_id, quantity, unit_price))
    return orders, items_rows


def _build_inventory(rng: random.Random):
    rows = []
    for store_id, store in enumerate(catalog.STORES, start=1):
        for product_id in range(1, len(catalog.PRODUCTS) + 1):
            mean_stock = 34 if product_id <= 36 else 22
            stock = max(0, int(rng.gauss(mean_stock, 13)))
            if (store_id + product_id) % 23 == 0:
                stock = 0
            reorder = rng.randint(6, 16) if product_id <= 24 else rng.randint(3, 10)
            rows.append(
                (store_id, product_id, stock, reorder, "2025-12-31 22:00:00")
            )
    return rows


def build_database(db_path: str | Path, seed: int = DEFAULT_SEED) -> dict[str, int]:
    """Build the SQLite database atomically and return row counts.

    The output depends only on this file and ``seed``.  The database is
    generated in a temporary sibling file and moved into place at the end.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = db_path.with_name(db_path.name + ".tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    rng = random.Random(seed)
    members = _build_members(rng)
    orders, items = _build_orders_and_items(rng)
    inventory = _build_inventory(rng)
    category_id = {name: idx for idx, name in catalog.CATEGORIES}
    products = [
        (pid, name, category_id[category], price, cost, supplier, shelf_life, active)
        for pid, name, category, price, cost, supplier, shelf_life, active in catalog.PRODUCTS
    ]

    conn = sqlite3.connect(tmp_path)
    try:
        conn.executescript(DDL)
        conn.executemany(
            "INSERT INTO stores (store_id, store_name, campus_zone, opened_date) VALUES (?, ?, ?, ?)",
            catalog.STORES,
        )
        conn.executemany(
            "INSERT INTO categories (category_id, category_name) VALUES (?, ?)",
            catalog.CATEGORIES,
        )
        conn.executemany(
            "INSERT INTO products (product_id, product_name, category_id, unit_price, unit_cost, "
            "supplier, shelf_life_days, is_active) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            products,
        )
        conn.executemany(
            "INSERT INTO members (member_id, member_code, member_name, member_level, join_date, "
            "points) VALUES (?, ?, ?, ?, ?, ?)",
            members,
        )
        conn.executemany(
            "INSERT INTO orders (order_id, member_id, store_id, order_time, payment_method, "
            "total_amount) VALUES (?, ?, ?, ?, ?, ?)",
            orders,
        )
        conn.executemany(
            "INSERT INTO order_items (item_id, order_id, product_id, quantity, unit_price) "
            "VALUES (?, ?, ?, ?, ?)",
            items,
        )
        conn.executemany(
            "INSERT INTO inventory (store_id, product_id, stock_qty, reorder_level, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            inventory,
        )
        conn.commit()
        bad_fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if bad_fk:
            raise RuntimeError(f"foreign key check failed: {bad_fk[:3]}")
        tables = ["stores", "categories", "products", "members", "orders", "order_items", "inventory"]
        counts = {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in tables}
    finally:
        conn.close()

    if db_path.exists():
        db_path.unlink()
    tmp_path.replace(db_path)
    return counts
