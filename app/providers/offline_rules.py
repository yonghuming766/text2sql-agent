"""Deterministic, rule/template-based Chinese Text-to-SQL provider.

This is **not** a language model.  It recognises question patterns with
hand-written regular expressions, links a small curated lexicon (stores,
products, categories, payment methods, suppliers) and renders parameterised
SQLite SQL.  It is intentionally limited to the vocabulary and intents of the
demo domain.  Unmatched questions return an explicit "not covered" result.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from .. import catalog
from .base import SQLGeneration, SQLProvider


class _NoMatch(Exception):
    """Internal signal: a regex matched but required slots were missing."""


# ---------------------------------------------------------------------------
# Lexicon and slot helpers
# ---------------------------------------------------------------------------

def _clean(text: str) -> str:
    return " ".join(text.split())


def normalize_question(text: str) -> str:
    return _clean(unicodedata.normalize("NFKC", text or ""))


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _find_store(q: str) -> str | None:
    for name in sorted(catalog.STORE_NAMES, key=len, reverse=True):
        if name in q:
            return name
    return None


def _find_category(q: str) -> str | None:
    for name in sorted(catalog.CATEGORY_NAMES, key=len, reverse=True):
        if name in q:
            return name
    return None


def _find_product(q: str) -> str | None:
    for name in sorted(catalog.PRODUCT_NAMES, key=len, reverse=True):
        if name in q:
            return name
    return None


def _find_level(q: str) -> str | None:
    for name in catalog.MEMBER_LEVELS:  # 普通, 银卡, 金卡
        if name in q:
            return name
    return None


def _find_levels_ordered(q: str) -> list[str]:
    found: list[str] = []
    for match in re.finditer("|".join(catalog.MEMBER_LEVELS), q):
        if match.group(0) not in found:
            found.append(match.group(0))
    return found


def _find_payments(q: str) -> list[str]:
    found: list[str] = []
    for match in re.finditer("|".join(catalog.PAYMENT_METHODS), q):
        if match.group(0) not in found:
            found.append(match.group(0))
    return found


def _find_categories_ordered(q: str) -> list[str]:
    pattern = "|".join(
        re.escape(name) for name in sorted(catalog.CATEGORY_NAMES, key=len, reverse=True)
    )
    found: list[str] = []
    for match in re.finditer(pattern, q):
        if match.group(0) not in found:
            found.append(match.group(0))
    return found


def _find_supplier(q: str) -> str | None:
    for name in sorted(catalog.SUPPLIERS, key=len, reverse=True):
        if name in q:
            return name
    return None


def _store_subquery(store: str) -> str:
    return f"(SELECT store_id FROM stores WHERE store_name = {_lit(store)})"


def _category_subquery(category: str) -> str:
    return f"(SELECT category_id FROM categories WHERE category_name = {_lit(category)})"


def _product_subquery(product: str) -> str:
    return f"(SELECT product_id FROM products WHERE product_name = {_lit(product)})"


# ---------------------------------------------------------------------------
# Period extraction
# ---------------------------------------------------------------------------

_PERIOD_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "day_range",
        re.compile(
            r"(?P<y1>20\d{2})年(?P<m1>\d{1,2})月(?P<d1>\d{1,2})日"
            r"\s*(?:至|到|—|–|-|~|～)\s*(?:(?P=y1)年)?(?P<m2>\d{1,2})月(?P<d2>\d{1,2})日"
        ),
    ),
    (
        "month_range",
        re.compile(
            r"(?P<y>20\d{2})年(?P<m1>\d{1,2})月"
            r"\s*(?:至|到|—|–|-|~|～)\s*(?:(?P=y)年)?(?P<m2>\d{1,2})月"
        ),
    ),
    (
        "quarter",
        re.compile(r"(?P<y>20\d{2})年第(?P<q>[一二三四1-4])季度"),
    ),
    (
        "day",
        re.compile(r"(?P<y>20\d{2})年(?P<m>\d{1,2})月(?P<d>\d{1,2})日"),
    ),
    (
        "month",
        re.compile(r"(?P<y>20\d{2})年(?P<m>\d{1,2})月"),
    ),
    (
        "year",
        re.compile(r"(?P<y>20\d{2})年(?:全年|度)?"),
    ),
]
_QUARTER_NUMBER = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def _add_months(year: int, month: int, months: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + months
    return total // 12, total % 12 + 1


@dataclass(frozen=True)
class Period:
    start: dt.date
    end: dt.date  # exclusive
    label: str

    def sql(self, column: str, *, date_only: bool = False) -> str:
        if date_only:
            return (
                f"{column} >= {_lit(self.start.isoformat())} AND "
                f"{column} < {_lit(self.end.isoformat())}"
            )
        start = self.start.isoformat() + " 00:00:00"
        end = self.end.isoformat() + " 00:00:00"
        return f"{column} >= {_lit(start)} AND {column} < {_lit(end)}"


def extract_period(question: str) -> Period | None:
    """Extract the first explicit period expression from a normalized question."""
    for kind, pattern in _PERIOD_PATTERNS:
        match = pattern.search(question)
        if not match:
            continue
        try:
            if kind == "day_range":
                start = dt.date(int(match.group("y1")), int(match.group("m1")), int(match.group("d1")))
                last = dt.date(int(match.group("y1")), int(match.group("m2")), int(match.group("d2")))
                end = last + dt.timedelta(days=1)
            elif kind == "month_range":
                year = int(match.group("y"))
                start = dt.date(year, int(match.group("m1")), 1)
                end_year, end_month = _add_months(year, int(match.group("m2")), 1)
                end = dt.date(end_year, end_month, 1)
            elif kind == "quarter":
                year = int(match.group("y"))
                quarter = _QUARTER_NUMBER[match.group("q")]
                start = dt.date(year, 3 * quarter - 2, 1)
                end_year, end_month = _add_months(year, start.month, 3)
                end = dt.date(end_year, end_month, 1)
            elif kind == "day":
                start = dt.date(int(match.group("y")), int(match.group("m")), int(match.group("d")))
                end = start + dt.timedelta(days=1)
            elif kind == "month":
                start = dt.date(int(match.group("y")), int(match.group("m")), 1)
                end_year, end_month = _add_months(start.year, start.month, 1)
                end = dt.date(end_year, end_month, 1)
            else:  # year
                start = dt.date(int(match.group("y")), 1, 1)
                end = dt.date(start.year + 1, 1, 1)
        except (ValueError, KeyError):
            continue
        return Period(start=start, end=end, label=_clean(match.group(0)))
    return None


# ---------------------------------------------------------------------------
# Reusable SQL fragments
# ---------------------------------------------------------------------------

_CATEGORY_PATTERN = "|".join(
    re.escape(name) for name in sorted(catalog.CATEGORY_NAMES, key=len, reverse=True)
)
_LEVEL_PATTERN = "|".join(catalog.MEMBER_LEVELS)
_PAYMENT_PATTERN = "|".join(catalog.PAYMENT_METHODS)
_PAYMENT_ALIAS = {
    "微信": "wechat_sales",
    "支付宝": "alipay_sales",
    "校园卡": "campus_card_sales",
    "现金": "cash_sales",
}
_CATEGORY_UNIT_ALIAS = {
    "饮料": "beverage_units",
    "零食": "snack_units",
    "乳品": "dairy_units",
    "方便食品": "instant_food_units",
    "日用品": "daily_goods_units",
    "文具": "stationery_units",
    "水果": "fruit_units",
}
_LEVEL_SALES_ALIAS = {"普通": "regular_sales", "银卡": "silver_sales", "金卡": "gold_sales"}


def _category_product_ranking_sql(period: Period, per_category: int | None) -> str:
    if per_category is None:
        rn_filter = "rn = 1"
    else:
        rn_filter = f"rn <= {int(per_category)}"
    return f"""
WITH product_sales AS (
    SELECT c.category_name AS category_name,
           p.product_id AS product_id,
           p.product_name AS product_name,
           SUM(oi.quantity * oi.unit_price) AS total_sales
    FROM order_items oi
    JOIN orders o ON o.order_id = oi.order_id
    JOIN products p ON p.product_id = oi.product_id
    JOIN categories c ON c.category_id = p.category_id
    WHERE {period.sql("o.order_time")}
    GROUP BY c.category_id, c.category_name, p.product_id, p.product_name
),
ranked AS (
    SELECT product_sales.*,
           ROW_NUMBER() OVER (
               PARTITION BY category_name
               ORDER BY total_sales DESC, product_id
           ) AS rn
    FROM product_sales
)
SELECT category_name, product_name, ROUND(total_sales, 2) AS total_sales
FROM ranked
WHERE {rn_filter}
ORDER BY category_name, total_sales DESC, product_id
""".strip()


Handler = Callable[[re.Match[str], str], tuple[str, str]]


class OfflineRuleProvider(SQLProvider):
    provider_id = "offline_rules"
    kind = "offline_rule_based"
    display_name = "离线规则/模板 provider（非 LLM）"
    is_llm = False

    def __init__(self) -> None:
        self._rules: list[tuple[str, re.Pattern[str], Handler]] = []
        self._register_rules()

    @property
    def template_count(self) -> int:
        return len(self._rules)

    def _add(self, name: str, pattern: str, handler: Handler) -> None:
        self._rules.append((name, re.compile(pattern, re.IGNORECASE), handler))

    def generate(self, question: str, feedback: str | None = None) -> SQLGeneration:
        """Match the question against ordered rules and render SQL.

        The deterministic rules do not use ``feedback`` to modify SQL.  In the
        benchmark every first attempt succeeds; the bounded retry path is
        exercised by scripted providers in tests.
        """
        normalized = normalize_question(question)
        for name, pattern, handler in self._rules:
            match = pattern.search(normalized)
            if not match:
                continue
            try:
                sql, description = handler(match, normalized)
            except _NoMatch:
                continue
            return SQLGeneration(
                sql=sql.strip(),
                template=name,
                description=description,
            )
        return SQLGeneration(
            sql=None,
            template=None,
            description=None,
            error="离线规则未覆盖该问题。该 provider 是确定式规则/模板，不是 LLM，无法泛化到任意自然语言。",
        )

    # -- common helpers -----------------------------------------------------
    @staticmethod
    def _p(q: str) -> Period:
        period = extract_period(q)
        if period is None:
            raise _NoMatch
        return period

    # -- registration -------------------------------------------------------
    def _register_rules(self) -> None:
        add = self._add

        # --- window functions / advanced grouping -------------------------
        add("pivot_level_sales", r"三个等级会员的订单金额分别是多少元", self.r_pivot_level_sales)
        add(
            "category_monthly_mom",
            r"每个品类每个月的销售额.*?(?:变化量|比上个月)",
            self.r_category_monthly_mom,
        )
        add("top_orders_ranked", r"对订单进行排名.*?前(?P<n>\d+)名", self.r_top_orders_ranked)
        add(
            "top_products_per_category",
            r"每个品类中销售额排名前(?P<n>\d+)的商品",
            self.r_top_products_per_category,
        )
        add("top_product_per_category", r"每个品类销售额最高的商品", self.r_top_product_per_category)
        add(
            "store_sales_rank",
            r"各门店销售额从高到低排名|请输出门店名称、销售额和排名",
            self.r_store_sales_rank,
        )
        add("top3_store_cum_share", r"销售额排名前(?P<n>\d+)的门店.*?累计销售额占比", self.r_top3_store_cum_share)
        add(
            "store_sales_share",
            r"每个门店的销售额.*?销售额占比|每个门店的销售额及其占",
            self.r_store_sales_share,
        )
        add("top_product_units_per_store", r"每个门店中销量最高的商品", self.r_top_product_units_per_store)
        add(
            "payment_count_share",
            r"各支付方式的订单数及其订单占比",
            self.r_payment_count_share,
        )

        # --- subqueries / CTEs --------------------------------------------
        add(
            "top_products_then_category",
            rf"销售额排名前(?P<n>\d+)的商品中.*?属于(?P<cat>{_CATEGORY_PATTERN})(?:品类)?",
            self.r_top_products_then_category,
        )
        add("above_avg_store_sales", r"销售额高于全部门店平均销售额的门店", self.r_above_avg_store_sales)
        add("orders_above_avg", r"订单金额高于当月平均订单金额的订单", self.r_orders_above_avg)
        add("above_avg_member_spend", r"消费金额高于当月会员平均消费金额的会员", self.r_above_avg_member_spend)
        add(
            "members_with_min_orders",
            r"至少下过(?P<n>\d+)笔订单的会员有多少人",
            self.r_members_with_min_orders,
        )
        add("members_no_orders", r"没有任何订单", self.r_members_no_orders)
        add(
            "categories_above_category",
            rf"销售额高于(?P<cat>{_CATEGORY_PATTERN})(?:品类)?销售额的品类",
            self.r_categories_above_category,
        )
        add("top_product_units_supplier", r"供应商为.*?销量最高", self.r_top_product_units_supplier)
        add("top_product_units_store", r"销量最高的商品是什么", self.r_top_product_units_store)

        # --- conditional aggregation / NULL handling ----------------------
        add("pivot_payments_total", rf"{_PAYMENT_PATTERN}支付.*?(?:和|与).*?订单金额分别是多少元", self.r_pivot_payments_total)
        add(
            "pivot_member_counts",
            r"匿名订单.*?和会员订单的数量分别是多少笔",
            self.r_pivot_member_counts,
        )
        add(
            "store_payment_sales",
            rf"各门店的销售额中有多少元来自.*?支付",
            self.r_store_payment_sales,
        )
        add("anonymous_sales_pct", r"匿名订单金额占全部订单金额的百分比", self.r_anonymous_sales_pct)
        add(
            "pivot_store_category_units",
            r"各门店售出的.*?三类商品件数",
            self.r_pivot_store_category_units,
        )
        add("level_avg_order_value", r"各会员等级的平均客单价", self.r_level_avg_order_value)
        add(
            "order_amount_threshold_count_sum",
            r"订单金额(?P<op>不低于|不少于|超过|高于|至少|不超过|不高于|低于|少于)(?P<n>\d+(?:\.\d+)?)元的订单数和金额合计",
            self.r_order_amount_threshold_count_sum,
        )
        add("member_sales_pct", r"会员订单金额占全部订单金额的百分比", self.r_member_sales_pct)
        add("member_order_pct", r"会员订单占全部订单的比例", self.r_member_order_pct)
        add("items_per_order", r"平均每笔订单包含多少件商品", self.r_items_per_order)
        add("max_order_amount", r"单笔订单金额最高是多少元", self.r_max_order_amount)
        add("avg_product_price", r"在售商品的平均单价是多少元", self.r_avg_product_price)

        # --- grouping / top-N ---------------------------------------------
        add(
            "group_category_sales_having",
            r"各品类销售额是多少.*?只保留销售额超过(?P<n>\d+)元的品类",
            self.r_group_category_sales_having,
        )
        add("group_products_units_having", r"销量超过(?P<n>\d+)件的商品", self.r_group_products_units_having)
        add("top_store_category_sales", r"哪家门店的.*?销售额最高", self.r_top_store_category_sales)
        add("top_store_avg", r"平均客单价最高的门店", self.r_top_store_avg)
        add("top_products_sales", r"销售额最高的(?P<n>\d+)个商品", self.r_top_products_sales)
        add("top_stores_orders", r"订单数最多的(?P<n>\d+)家门店", self.r_top_stores_orders)
        add("group_store_member_orders", r"各门店的会员订单数", self.r_group_store_member_orders)
        add("group_store_sales", r"按门店统计.*?销售额", self.r_group_store_sales)
        add("group_category_units", r"各品类的销量分别是多少", self.r_group_category_units)
        add("group_level_sales", r"每个会员等级的订单总金额", self.r_group_level_sales)
        add("group_payment_orders", r"各支付方式的订单数分别是多少", self.r_group_payment_orders)
        add("level_sales", r"会员贡献了多少销售额", self.r_level_sales)

        # --- joins --------------------------------------------------------
        add("supplier_units", r"供应商为.*?的商品共卖出了多少件", self.r_supplier_units)
        add("units_sold", r"(?:卖出了|售出了|售出)多少件|共卖出了多少件", self.r_units_sold)
        add("count_buyers_product", r"购买过.*?的会员(?:共有)?多少人", self.r_count_buyers_product)
        add("inventory_by_category_store", r"各品类的库存总量", self.r_inventory_by_category_store)
        add(
            "out_of_stock_products",
            r"库存为0的商品|至少有一家门店库存为0",
            self.r_out_of_stock_products,
        )
        add("list_level_orders", r"列出.*?会员.*?订单号和订单金额", self.r_list_level_orders)
        add("never_purchased_products", r"从未被购买过", self.r_never_purchased_products)

        # --- time analysis ------------------------------------------------
        add("top_month_sales", r"哪个月的销售额最高", self.r_top_month_sales)
        add("monthly_sales", r"每个月的销售额分别是多少", self.r_monthly_sales)
        add("daily_sales", r"每天的销售额分别是多少", self.r_daily_sales)
        add("top_day_sales", r"销售额最高的是哪一天", self.r_top_day_sales)
        add("evening_orders", r"订单时间在(?P<h>\d{1,2})(?::00|点)(?:及)?以后", self.r_evening_orders)
        add("monthly_new_members", r"每个月新增会员数", self.r_monthly_new_members)
        add("weekend_orders", r"周六或周日的订单有多少笔", self.r_weekend_orders)
        add("peak_hour", r"订单最多的小时是几点", self.r_peak_hour)

        # --- basic filtering / lookup ------------------------------------
        add("avg_order_value", r"平均客单价是多少元", self.r_avg_order_value)
        add("count_products_category", r"共有多少种.*?在售商品|共有多少种商品", self.r_count_products_category)
        add(
            "price_threshold_products",
            r"单价(?P<op>高于|超过|不低于|大于|低于|少于|不超过)(?P<th>\d+(?:\.\d+)?)元",
            self.r_price_threshold_products,
        )
        add("category_product_list", r"属于.*?品类.*?列出商品名称和单价|请列出商品名称和单价", self.r_category_product_list)
        add("count_members_level", r"会员.*?多少人", self.r_count_members_level)
        add("count_orders", r"多少笔订单|订单有多少笔|共有多少笔订单", self.r_count_orders)

        # --- generic total (keep last) -----------------------------------
        add(
            "total_sales",
            r"总销售额是多少元|销售额是多少元|订单金额合计是多少元|订单金额是多少元",
            self.r_total_sales,
        )

    # ------------------------------------------------------------------
    # Window / advanced handlers
    # ------------------------------------------------------------------
    def r_pivot_level_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        levels = _find_levels_ordered(q)
        if not levels:
            raise _NoMatch
        columns = [
            f"ROUND(SUM(CASE WHEN m.member_level = {_lit(level)} THEN o.total_amount ELSE 0 END), 2) "
            f"AS {_LEVEL_SALES_ALIAS[level]}"
            for level in levels
        ]
        sql = (
            "SELECT " + ",\n       ".join(columns)
            + "\nFROM orders o\nJOIN members m ON m.member_id = o.member_id\nWHERE "
            + p.sql("o.order_time")
        )
        return sql, f"用条件聚合按 {'、'.join(levels)} 会员等级分别计算订单金额（{p.label}）。"

    def r_category_monthly_mom(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
WITH category_monthly AS (
    SELECT c.category_name AS category_name,
           strftime('%Y-%m', o.order_time) AS sales_month,
           SUM(oi.quantity * oi.unit_price) AS total_sales
    FROM order_items oi
    JOIN orders o ON o.order_id = oi.order_id
    JOIN products p ON p.product_id = oi.product_id
    JOIN categories c ON c.category_id = p.category_id
    WHERE {p.sql("o.order_time")}
    GROUP BY c.category_id, c.category_name, sales_month
)
SELECT category_name, sales_month,
       ROUND(total_sales, 2) AS total_sales,
       ROUND(total_sales - LAG(total_sales) OVER (
           PARTITION BY category_name ORDER BY sales_month
       ), 2) AS mom_change
FROM category_monthly
ORDER BY category_name, sales_month
""".strip()
        return sql, f"按品类和月份汇总销售额，并用 LAG() 计算本月减上月的环比变化量（{p.label}）。"

    def r_top_orders_ranked(self, m: re.Match[str], q: str):
        p = self._p(q)
        n = int(m.group("n"))
        sql = f"""
WITH ranked AS (
    SELECT o.order_id AS order_id,
           o.total_amount AS total_amount,
           ROW_NUMBER() OVER (ORDER BY o.total_amount DESC, o.order_id) AS amount_rank
    FROM orders o
    WHERE {p.sql("o.order_time")}
)
SELECT order_id, ROUND(total_amount, 2) AS total_amount, amount_rank
FROM ranked
WHERE amount_rank <= {n}
ORDER BY amount_rank
""".strip()
        return sql, f"用 ROW_NUMBER() 按订单金额从高到低给订单排名，取前 {n} 名（{p.label}）。"

    def r_top_products_per_category(self, m: re.Match[str], q: str):
        p = self._p(q)
        n = int(m.group("n"))
        sql = _category_product_ranking_sql(p, n)
        return sql, f"用 ROW_NUMBER() 在每个品类内按销售额排名，取前 {n} 个商品（{p.label}）。"

    def r_top_product_per_category(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = _category_product_ranking_sql(p, None)
        return sql, f"用 ROW_NUMBER() 在每个品类内按销售额取第 1 个商品（{p.label}）。"

    def r_store_sales_rank(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
WITH store_sales AS (
    SELECT s.store_name AS store_name,
           SUM(o.total_amount) AS total_sales
    FROM orders o
    JOIN stores s ON s.store_id = o.store_id
    WHERE {p.sql("o.order_time")}
    GROUP BY s.store_id, s.store_name
)
SELECT store_name, ROUND(total_sales, 2) AS total_sales,
       RANK() OVER (ORDER BY total_sales DESC) AS sales_rank
FROM store_sales
ORDER BY sales_rank, store_name
""".strip()
        return sql, f"按门店汇总销售额，并用 RANK() 生成从高到低的排名（{p.label}）。"

    def r_top3_store_cum_share(self, m: re.Match[str], q: str):
        p = self._p(q)
        n = int(m.group("n"))
        sql = f"""
WITH store_sales AS (
    SELECT s.store_name AS store_name,
           SUM(o.total_amount) AS total_sales
    FROM orders o
    JOIN stores s ON s.store_id = o.store_id
    WHERE {p.sql("o.order_time")}
    GROUP BY s.store_id, s.store_name
),
ranked AS (
    SELECT store_name, total_sales,
           SUM(total_sales) OVER (
               ORDER BY total_sales DESC, store_name
               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
           ) AS running_sales,
           SUM(total_sales) OVER () AS grand_total
    FROM store_sales
)
SELECT store_name, ROUND(total_sales, 2) AS total_sales,
       ROUND(100.0 * running_sales / grand_total, 2) AS cumulative_share_pct
FROM ranked
ORDER BY total_sales DESC, store_name
LIMIT {n}
""".strip()
        return sql, f"用累计求和窗口计算销售额前 {n} 门店的累计销售额占比（{p.label}）。"

    def r_store_sales_share(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
WITH store_sales AS (
    SELECT s.store_name AS store_name,
           SUM(o.total_amount) AS total_sales
    FROM orders o
    JOIN stores s ON s.store_id = o.store_id
    WHERE {p.sql("o.order_time")}
    GROUP BY s.store_id, s.store_name
)
SELECT store_name, ROUND(total_sales, 2) AS total_sales,
       ROUND(100.0 * total_sales / SUM(total_sales) OVER (), 2) AS sales_share_pct
FROM store_sales
ORDER BY total_sales DESC, store_name
""".strip()
        return sql, f"用 SUM() OVER () 计算每个门店销售额占全部门店销售额的百分比（{p.label}）。"

    def r_top_product_units_per_store(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
WITH store_product_sales AS (
    SELECT s.store_name AS store_name,
           p.product_id AS product_id,
           p.product_name AS product_name,
           SUM(oi.quantity) AS units_sold
    FROM order_items oi
    JOIN orders o ON o.order_id = oi.order_id
    JOIN stores s ON s.store_id = o.store_id
    JOIN products p ON p.product_id = oi.product_id
    WHERE {p.sql("o.order_time")}
    GROUP BY s.store_id, s.store_name, p.product_id, p.product_name
),
ranked AS (
    SELECT store_product_sales.*,
           ROW_NUMBER() OVER (
               PARTITION BY store_name ORDER BY units_sold DESC, product_id
           ) AS rn
    FROM store_product_sales
)
SELECT store_name, product_name, units_sold
FROM ranked
WHERE rn = 1
ORDER BY store_name
""".strip()
        return sql, f"用 ROW_NUMBER() 在每个门店内按销量取销量最高的商品（{p.label}）。"

    def r_payment_count_share(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
WITH payment_orders AS (
    SELECT o.payment_method AS payment_method, COUNT(*) AS order_count
    FROM orders o
    WHERE {p.sql("o.order_time")}
    GROUP BY o.payment_method
)
SELECT payment_method, order_count,
       ROUND(100.0 * order_count / SUM(order_count) OVER (), 2) AS order_share_pct
FROM payment_orders
ORDER BY order_count DESC, payment_method
""".strip()
        return sql, f"按支付方式统计订单数，并用 SUM() OVER () 计算订单占比（{p.label}）。"

    # ------------------------------------------------------------------
    # Subquery / CTE handlers
    # ------------------------------------------------------------------
    def r_top_products_then_category(self, m: re.Match[str], q: str):
        p = self._p(q)
        n = int(m.group("n"))
        category = m.group("cat")
        sql = f"""
WITH top_products AS (
    SELECT p.product_id AS product_id,
           p.product_name AS product_name,
           p.category_id AS category_id,
           SUM(oi.quantity * oi.unit_price) AS total_sales
    FROM order_items oi
    JOIN orders o ON o.order_id = oi.order_id
    JOIN products p ON p.product_id = oi.product_id
    WHERE {p.sql("o.order_time")}
    GROUP BY p.product_id, p.product_name, p.category_id
    ORDER BY total_sales DESC, p.product_id
    LIMIT {n}
)
SELECT tp.product_name AS product_name, ROUND(tp.total_sales, 2) AS total_sales
FROM top_products tp
WHERE tp.category_id = (SELECT category_id FROM categories WHERE category_name = {_lit(category)})
ORDER BY tp.total_sales DESC, tp.product_id
""".strip()
        return (
            sql,
            f"先用 CTE 取销售额排名前 {n} 的商品，再筛出属于{category}品类的商品（{p.label}）。",
        )

    def r_above_avg_store_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
WITH store_sales AS (
    SELECT s.store_name AS store_name,
           SUM(o.total_amount) AS total_sales
    FROM orders o
    JOIN stores s ON s.store_id = o.store_id
    WHERE {p.sql("o.order_time")}
    GROUP BY s.store_id, s.store_name
)
SELECT store_name, ROUND(total_sales, 2) AS total_sales
FROM store_sales
WHERE total_sales > (SELECT AVG(total_sales) FROM store_sales)
ORDER BY total_sales DESC, store_name
""".strip()
        return sql, f"先按门店汇总销售额，再与全部门店销售额的平均值比较（{p.label}）。"

    def r_orders_above_avg(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT COUNT(*) AS order_count
FROM orders o
WHERE {p.sql("o.order_time")}
  AND o.total_amount > (
      SELECT AVG(o2.total_amount) FROM orders o2 WHERE {p.sql("o2.order_time")}
  )
""".strip()
        return sql, f"统计订单金额高于同一时期平均订单金额的订单数（{p.label}）。"

    def r_above_avg_member_spend(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
WITH member_spend AS (
    SELECT m.member_code AS member_code,
           SUM(o.total_amount) AS total_spend
    FROM orders o
    JOIN members m ON m.member_id = o.member_id
    WHERE {p.sql("o.order_time")}
    GROUP BY m.member_id, m.member_code
)
SELECT member_code, ROUND(total_spend, 2) AS total_spend
FROM member_spend
WHERE total_spend > (SELECT AVG(total_spend) FROM member_spend)
ORDER BY total_spend DESC, member_code
""".strip()
        return sql, f"先按会员汇总消费金额，再筛选高于当期会员平均消费金额的会员（{p.label}）。"

    def r_members_with_min_orders(self, m: re.Match[str], q: str):
        p = self._p(q)
        n = int(m.group("n"))
        sql = f"""
SELECT COUNT(*) AS member_count
FROM (
    SELECT o.member_id AS member_id
    FROM orders o
    WHERE o.member_id IS NOT NULL
      AND {p.sql("o.order_time")}
    GROUP BY o.member_id
    HAVING COUNT(*) >= {n}
) qualified_members
""".strip()
        return sql, f"按会员分组并用 HAVING 筛选在 {p.label} 下单至少 {n} 笔的会员，再统计人数。"

    def r_members_no_orders(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT m.member_code AS member_code
FROM members m
WHERE NOT EXISTS (
    SELECT 1
    FROM orders o
    WHERE o.member_id = m.member_id
      AND {p.sql("o.order_time")}
)
ORDER BY m.member_code
""".strip()
        return sql, f"用 NOT EXISTS 找出在 {p.label} 没有任何订单的会员，返回会员编号。"

    def r_categories_above_category(self, m: re.Match[str], q: str):
        p = self._p(q)
        category = m.group("cat")
        sql = f"""
WITH category_sales AS (
    SELECT c.category_name AS category_name,
           SUM(oi.quantity * oi.unit_price) AS total_sales
    FROM order_items oi
    JOIN orders o ON o.order_id = oi.order_id
    JOIN products p ON p.product_id = oi.product_id
    JOIN categories c ON c.category_id = p.category_id
    WHERE {p.sql("o.order_time")}
    GROUP BY c.category_id, c.category_name
)
SELECT category_name, ROUND(total_sales, 2) AS total_sales
FROM category_sales
WHERE total_sales > (SELECT total_sales FROM category_sales WHERE category_name = {_lit(category)})
ORDER BY total_sales DESC, category_name
""".strip()
        return sql, f"先按品类汇总销售额，再筛选销售额高于{category}品类的品类（{p.label}）。"

    def r_top_product_units_supplier(self, m: re.Match[str], q: str):
        p = self._p(q)
        supplier = _find_supplier(q)
        if supplier is None:
            raise _NoMatch
        sql = f"""
SELECT p.product_name AS product_name, SUM(oi.quantity) AS units_sold
FROM order_items oi
JOIN orders o ON o.order_id = oi.order_id
JOIN products p ON p.product_id = oi.product_id
WHERE {p.sql("o.order_time")}
  AND p.supplier = {_lit(supplier)}
GROUP BY p.product_id, p.product_name
ORDER BY units_sold DESC, p.product_id
LIMIT 1
""".strip()
        return sql, f"在供应商为{supplier}的商品中，按销量从高到低取第 1 个商品（{p.label}）。"

    def r_top_product_units_store(self, m: re.Match[str], q: str):
        p = self._p(q)
        store = _find_store(q)
        if store is None:
            raise _NoMatch
        sql = f"""
SELECT p.product_name AS product_name, SUM(oi.quantity) AS units_sold
FROM order_items oi
JOIN orders o ON o.order_id = oi.order_id
JOIN stores s ON s.store_id = o.store_id
JOIN products p ON p.product_id = oi.product_id
WHERE {p.sql("o.order_time")}
  AND s.store_name = {_lit(store)}
GROUP BY p.product_id, p.product_name
ORDER BY units_sold DESC, p.product_id
LIMIT 1
""".strip()
        return sql, f"在{store}中按销量从高到低取销量最高的商品（{p.label}）。"

    # ------------------------------------------------------------------
    # Conditional aggregation / NULL handling handlers
    # ------------------------------------------------------------------
    def r_pivot_payments_total(self, m: re.Match[str], q: str):
        p = self._p(q)
        payments = _find_payments(q)
        if len(payments) < 2:
            raise _NoMatch
        columns = [
            f"ROUND(SUM(CASE WHEN o.payment_method = {_lit(payment)} THEN o.total_amount ELSE 0 END), 2) "
            f"AS {_PAYMENT_ALIAS[payment]}"
            for payment in payments
        ]
        sql = (
            "SELECT " + ",\n       ".join(columns)
            + "\nFROM orders o\nWHERE " + p.sql("o.order_time")
        )
        return sql, f"用条件聚合分别统计{'、'.join(payments)}支付的订单金额（{p.label}）。"

    def r_pivot_member_counts(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT SUM(CASE WHEN o.member_id IS NULL THEN 1 ELSE 0 END) AS anonymous_orders,
       SUM(CASE WHEN o.member_id IS NOT NULL THEN 1 ELSE 0 END) AS member_orders
FROM orders o
WHERE {p.sql("o.order_time")}
""".strip()
        return sql, f"用 CASE WHEN 分别统计 member_id 为空（匿名）和非空的订单数（{p.label}）。"

    def r_store_payment_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        payments = _find_payments(q)
        if not payments:
            raise _NoMatch
        payment = payments[0]
        alias = _PAYMENT_ALIAS[payment]
        sql = f"""
SELECT s.store_name AS store_name,
       ROUND(SUM(CASE WHEN o.payment_method = {_lit(payment)} THEN o.total_amount ELSE 0 END), 2) AS {alias}
FROM orders o
JOIN stores s ON s.store_id = o.store_id
WHERE {p.sql("o.order_time")}
GROUP BY s.store_id, s.store_name
ORDER BY {alias} DESC, s.store_id
""".strip()
        return sql, f"按门店分别计算 {p.label} 中{payment}支付的销售额（条件聚合，缺失记为 0）。"

    def r_anonymous_sales_pct(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT ROUND(
    100.0 * SUM(CASE WHEN o.member_id IS NULL THEN o.total_amount ELSE 0 END)
    / SUM(o.total_amount), 2
) AS anonymous_sales_pct
FROM orders o
WHERE {p.sql("o.order_time")}
""".strip()
        return sql, f"匿名（member_id 为 NULL）订单金额占全部订单金额的百分比（{p.label}）。"

    def r_pivot_store_category_units(self, m: re.Match[str], q: str):
        p = self._p(q)
        categories = _find_categories_ordered(q)
        if not categories:
            raise _NoMatch
        columns = [
            f"SUM(CASE WHEN c.category_name = {_lit(category)} THEN oi.quantity ELSE 0 END) "
            f"AS {_CATEGORY_UNIT_ALIAS[category]}"
            for category in categories
        ]
        sql = ((
            "SELECT s.store_name AS store_name,\n       "
            + ",\n       ".join(columns)
            + f"""
FROM order_items oi
JOIN orders o ON o.order_id = oi.order_id
JOIN stores s ON s.store_id = o.store_id
JOIN products p ON p.product_id = oi.product_id
JOIN categories c ON c.category_id = p.category_id
WHERE {p.sql("o.order_time")}
GROUP BY s.store_id, s.store_name
ORDER BY s.store_id
"""
        ))
        sql = sql.strip()
        return sql, f"按门店用条件聚合分别统计{'、'.join(categories)}的销量（{p.label}）。"

    def r_level_avg_order_value(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT m.member_level AS member_level,
       ROUND(AVG(o.total_amount), 2) AS avg_order_value
FROM orders o
JOIN members m ON m.member_id = o.member_id
WHERE {p.sql("o.order_time")}
GROUP BY m.member_level
ORDER BY CASE m.member_level WHEN '普通' THEN 1 WHEN '银卡' THEN 2 WHEN '金卡' THEN 3 END
""".strip()
        return sql, f"按会员等级分组计算平均订单金额（{p.label}；内连接自动排除匿名订单）。"

    def r_order_amount_threshold_count_sum(self, m: re.Match[str], q: str):
        p = self._p(q)
        operator = m.group("op")
        number = m.group("n")
        mapping = {
            "不低于": ">=", "不少于": ">=", "至少": ">=",
            "超过": ">", "高于": ">",
            "不超过": "<=", "不高于": "<=",
            "低于": "<", "少于": "<",
        }
        comparison = mapping[operator]
        sql = f"""
SELECT SUM(CASE WHEN o.total_amount {comparison} {number} THEN 1 ELSE 0 END) AS order_count,
       ROUND(SUM(CASE WHEN o.total_amount {comparison} {number} THEN o.total_amount ELSE 0 END), 2) AS total_sales
FROM orders o
WHERE {p.sql("o.order_time")}
""".strip()
        return sql, f"用条件聚合统计订单金额 {operator} {number} 元的订单数和金额合计（{p.label}）。"

    def r_member_sales_pct(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT ROUND(
    100.0 * SUM(CASE WHEN o.member_id IS NOT NULL THEN o.total_amount ELSE 0 END)
    / SUM(o.total_amount), 2
) AS member_sales_pct
FROM orders o
WHERE {p.sql("o.order_time")}
""".strip()
        return sql, f"会员（member_id 不为 NULL）订单金额占全部订单金额的百分比（{p.label}）。"

    def r_member_order_pct(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT ROUND(
    100.0 * SUM(CASE WHEN o.member_id IS NOT NULL THEN 1 ELSE 0 END) / COUNT(*), 2
) AS member_order_pct
FROM orders o
WHERE {p.sql("o.order_time")}
""".strip()
        return sql, f"会员（member_id 不为 NULL）订单数占全部订单数的百分比（{p.label}）。"

    def r_items_per_order(self, m: re.Match[str], q: str):
        p = self._p(q)
        store = _find_store(q)
        conditions = [p.sql("o.order_time")]
        join_store = ""
        if store:
            join_store = "\nJOIN stores s ON s.store_id = o.store_id"
            conditions.append(f"s.store_name = {_lit(store)}")
        sql = f"""
SELECT ROUND(1.0 * SUM(oi.quantity) / COUNT(DISTINCT o.order_id), 2) AS avg_items_per_order
FROM orders o
JOIN order_items oi ON oi.order_id = o.order_id{join_store}
WHERE {" AND ".join(conditions)}
""".strip()
        where = f"在{store}的" if store else ""
        return sql, f"计算{where}每一笔订单平均包含的商品件数（{p.label}）。"

    def r_max_order_amount(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"SELECT ROUND(MAX(o.total_amount), 2) AS max_order_amount\nFROM orders o\nWHERE {p.sql('o.order_time')}"
        return sql, f"取{p.label}单笔订单金额的最大值。"

    def r_avg_product_price(self, m: re.Match[str], q: str):
        sql = (
            "SELECT ROUND(AVG(p.unit_price), 2) AS avg_unit_price\n"
            "FROM products p\nWHERE p.is_active = 1"
        )
        return sql, "对在售商品（is_active = 1）的当前单价求平均。"

    # ------------------------------------------------------------------
    # Grouping / top-N handlers
    # ------------------------------------------------------------------
    def r_group_category_sales_having(self, m: re.Match[str], q: str):
        p = self._p(q)
        n = int(m.group("n"))
        sql = f"""
SELECT c.category_name AS category_name,
       ROUND(SUM(oi.quantity * oi.unit_price), 2) AS total_sales
FROM order_items oi
JOIN orders o ON o.order_id = oi.order_id
JOIN products p ON p.product_id = oi.product_id
JOIN categories c ON c.category_id = p.category_id
WHERE {p.sql("o.order_time")}
GROUP BY c.category_id, c.category_name
HAVING SUM(oi.quantity * oi.unit_price) > {n}
ORDER BY total_sales DESC, c.category_id
""".strip()
        return sql, f"按品类汇总销售额并用 HAVING 只保留超过 {n} 元的品类（{p.label}）。"

    def r_group_products_units_having(self, m: re.Match[str], q: str):
        p = self._p(q)
        n = int(m.group("n"))
        sql = f"""
SELECT p.product_name AS product_name, SUM(oi.quantity) AS units_sold
FROM order_items oi
JOIN orders o ON o.order_id = oi.order_id
JOIN products p ON p.product_id = oi.product_id
WHERE {p.sql("o.order_time")}
GROUP BY p.product_id, p.product_name
HAVING SUM(oi.quantity) > {n}
ORDER BY units_sold DESC, p.product_id
""".strip()
        return sql, f"按商品汇总销量并用 HAVING 只保留销量超过 {n} 件的商品（{p.label}）。"

    def r_top_store_category_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        category = _find_category(q)
        if category is None:
            raise _NoMatch
        sql = f"""
SELECT s.store_name AS store_name,
       ROUND(SUM(oi.quantity * oi.unit_price), 2) AS total_sales
FROM orders o
JOIN stores s ON s.store_id = o.store_id
JOIN order_items oi ON oi.order_id = o.order_id
JOIN products p ON p.product_id = oi.product_id
WHERE {p.sql("o.order_time")}
  AND p.category_id = {_category_subquery(category)}
GROUP BY s.store_id, s.store_name
ORDER BY total_sales DESC, s.store_id
LIMIT 1
""".strip()
        return sql, f"按门店汇总{category}品类销售额，取最高的一家（{p.label}）。"

    def r_top_store_avg(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT s.store_name AS store_name,
       ROUND(AVG(o.total_amount), 2) AS avg_order_value
FROM orders o
JOIN stores s ON s.store_id = o.store_id
WHERE {p.sql("o.order_time")}
GROUP BY s.store_id, s.store_name
ORDER BY avg_order_value DESC, s.store_id
LIMIT 1
""".strip()
        return sql, f"按门店计算平均订单金额，取最高的一家（{p.label}）。"

    def r_top_products_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        n = int(m.group("n"))
        sql = f"""
SELECT p.product_name AS product_name,
       ROUND(SUM(oi.quantity * oi.unit_price), 2) AS total_sales
FROM order_items oi
JOIN orders o ON o.order_id = oi.order_id
JOIN products p ON p.product_id = oi.product_id
WHERE {p.sql("o.order_time")}
GROUP BY p.product_id, p.product_name
ORDER BY total_sales DESC, p.product_id
LIMIT {n}
""".strip()
        return sql, f"按商品汇总销售额并从高到低取前 {n} 个商品（{p.label}）。"

    def r_top_stores_orders(self, m: re.Match[str], q: str):
        p = self._p(q)
        n = int(m.group("n"))
        sql = f"""
SELECT s.store_name AS store_name, COUNT(*) AS order_count
FROM orders o
JOIN stores s ON s.store_id = o.store_id
WHERE {p.sql("o.order_time")}
GROUP BY s.store_id, s.store_name
ORDER BY order_count DESC, s.store_id
LIMIT {n}
""".strip()
        return sql, f"按门店统计订单数并从多到少取前 {n} 家（{p.label}）。"

    def r_group_store_member_orders(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT s.store_name AS store_name, COUNT(*) AS member_order_count
FROM orders o
JOIN stores s ON s.store_id = o.store_id
WHERE {p.sql("o.order_time")}
  AND o.member_id IS NOT NULL
GROUP BY s.store_id, s.store_name
ORDER BY member_order_count DESC, s.store_id
""".strip()
        return sql, f"仅统计 member_id 非空的订单，按门店计算会员订单数（{p.label}）。"

    def r_group_store_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT s.store_name AS store_name,
       ROUND(SUM(o.total_amount), 2) AS total_sales
FROM orders o
JOIN stores s ON s.store_id = o.store_id
WHERE {p.sql("o.order_time")}
GROUP BY s.store_id, s.store_name
ORDER BY total_sales DESC, s.store_id
""".strip()
        return sql, f"按门店汇总订单销售额，并从高到低排列（{p.label}）。"

    def r_group_category_units(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT c.category_name AS category_name, SUM(oi.quantity) AS units_sold
FROM order_items oi
JOIN orders o ON o.order_id = oi.order_id
JOIN products p ON p.product_id = oi.product_id
JOIN categories c ON c.category_id = p.category_id
WHERE {p.sql("o.order_time")}
GROUP BY c.category_id, c.category_name
ORDER BY units_sold DESC, c.category_id
""".strip()
        return sql, f"按品类汇总销售件数，并从高到低排列（{p.label}）。"

    def r_group_level_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT m.member_level AS member_level,
       ROUND(SUM(o.total_amount), 2) AS total_sales
FROM orders o
JOIN members m ON m.member_id = o.member_id
WHERE {p.sql("o.order_time")}
GROUP BY m.member_level
ORDER BY total_sales DESC, m.member_level
""".strip()
        return sql, f"按会员等级汇总订单金额（{p.label}；内连接自动排除匿名订单）。"

    def r_group_payment_orders(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT o.payment_method AS payment_method, COUNT(*) AS order_count
FROM orders o
WHERE {p.sql("o.order_time")}
GROUP BY o.payment_method
ORDER BY order_count DESC, o.payment_method
""".strip()
        return sql, f"按支付方式统计订单数，并从多到少排列（{p.label}）。"

    def r_level_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        level = _find_level(q)
        if level is None:
            raise _NoMatch
        sql = f"""
SELECT ROUND(SUM(o.total_amount), 2) AS total_sales
FROM orders o
JOIN members m ON m.member_id = o.member_id
WHERE {p.sql("o.order_time")}
  AND m.member_level = {_lit(level)}
""".strip()
        return sql, f"连接会员表，汇总{level}会员在 {p.label} 的订单金额。"

    # ------------------------------------------------------------------
    # Join / filter handlers
    # ------------------------------------------------------------------
    def r_supplier_units(self, m: re.Match[str], q: str):
        p = self._p(q)
        supplier = _find_supplier(q)
        if supplier is None:
            raise _NoMatch
        sql = f"""
SELECT SUM(oi.quantity) AS units_sold
FROM orders o
JOIN order_items oi ON oi.order_id = o.order_id
JOIN products p ON p.product_id = oi.product_id
WHERE {p.sql("o.order_time")}
  AND p.supplier = {_lit(supplier)}
""".strip()
        return sql, f"连接订单明细与商品表，汇总供应商{supplier}的商品销量（{p.label}）。"

    def r_units_sold(self, m: re.Match[str], q: str):
        p = self._p(q)
        store = _find_store(q)
        category = _find_category(q)
        product = _find_product(q)
        conditions = [p.sql("o.order_time")]
        if store:
            conditions.append(f"o.store_id = {_store_subquery(store)}")
        if product:
            conditions.append(f"p.product_id = {_product_subquery(product)}")
        if category:
            conditions.append(f"p.category_id = {_category_subquery(category)}")
        sql = f"""
SELECT SUM(oi.quantity) AS units_sold
FROM orders o
JOIN order_items oi ON oi.order_id = o.order_id
JOIN products p ON p.product_id = oi.product_id
WHERE {" AND ".join(conditions)}
""".strip()
        desc = f"按条件汇总订单明细的销售件数（{p.label}"
        if store:
            desc += f"；门店：{store}"
        if category:
            desc += f"；品类：{category}"
        if product:
            desc += f"；商品：{product}"
        desc += "）。"
        return sql, desc

    def r_count_buyers_product(self, m: re.Match[str], q: str):
        p = self._p(q)
        product = _find_product(q)
        if product is None:
            raise _NoMatch
        sql = f"""
SELECT COUNT(DISTINCT o.member_id) AS member_buyers
FROM orders o
JOIN order_items oi ON oi.order_id = o.order_id
JOIN products p ON p.product_id = oi.product_id
WHERE {p.sql("o.order_time")}
  AND p.product_id = {_product_subquery(product)}
  AND o.member_id IS NOT NULL
""".strip()
        return sql, f"统计 {p.label} 购买过「{product}」的去重会员数（COUNT(DISTINCT member_id)）。"

    def r_inventory_by_category_store(self, m: re.Match[str], q: str):
        store = _find_store(q)
        if store is None:
            raise _NoMatch
        active = "\n  AND p.is_active = 1" if "在售" in q else ""
        sql = f"""
SELECT c.category_name AS category_name, SUM(i.stock_qty) AS total_stock
FROM inventory i
JOIN products p ON p.product_id = i.product_id
JOIN categories c ON c.category_id = p.category_id
JOIN stores s ON s.store_id = i.store_id
WHERE s.store_name = {_lit(store)}{active}
GROUP BY c.category_id, c.category_name
ORDER BY total_stock DESC, c.category_id
""".strip()
        return sql, f"连接库存、商品、品类、门店四张表，按品类汇总{store}的库存件数。"

    def r_out_of_stock_products(self, m: re.Match[str], q: str):
        sql = """
SELECT DISTINCT p.product_name AS product_name
FROM inventory i
JOIN products p ON p.product_id = i.product_id
WHERE p.is_active = 1
  AND i.stock_qty = 0
ORDER BY p.product_name
""".strip()
        return sql, "在售商品中，只要有一家门店库存为 0 就列出该商品（DISTINCT 去重）。"

    def r_list_level_orders(self, m: re.Match[str], q: str):
        p = self._p(q)
        level = _find_level(q)
        if level is None:
            raise _NoMatch
        sql = f"""
SELECT o.order_id AS order_id, ROUND(o.total_amount, 2) AS total_amount
FROM orders o
JOIN members m ON m.member_id = o.member_id
WHERE {p.sql("o.order_time")}
  AND m.member_level = {_lit(level)}
ORDER BY o.total_amount DESC, o.order_id
""".strip()
        return sql, f"连接会员表，列出{level}会员在 {p.label} 的订单号和订单金额，按金额从高到低排列。"

    def r_never_purchased_products(self, m: re.Match[str], q: str):
        sql = """
SELECT p.product_name AS product_name
FROM products p
WHERE p.is_active = 1
  AND NOT EXISTS (
      SELECT 1 FROM order_items oi WHERE oi.product_id = p.product_id
  )
ORDER BY p.product_id
""".strip()
        return sql, "用在售商品左反连接（NOT EXISTS）找出从未出现在订单明细中的商品。"

    # ------------------------------------------------------------------
    # Time handlers
    # ------------------------------------------------------------------
    def r_top_month_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
WITH monthly_sales AS (
    SELECT strftime('%Y-%m', o.order_time) AS sales_month,
           SUM(o.total_amount) AS total_sales
    FROM orders o
    WHERE {p.sql("o.order_time")}
    GROUP BY sales_month
)
SELECT sales_month, ROUND(total_sales, 2) AS total_sales
FROM monthly_sales
ORDER BY total_sales DESC, sales_month
LIMIT 1
""".strip()
        return sql, f"按月份汇总销售额，取其中销售额最高的月份（{p.label}）。"

    def r_monthly_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT strftime('%Y-%m', o.order_time) AS sales_month,
       ROUND(SUM(o.total_amount), 2) AS total_sales
FROM orders o
WHERE {p.sql("o.order_time")}
GROUP BY sales_month
ORDER BY sales_month
""".strip()
        return sql, f"用 strftime 把订单时间截断到月份并汇总销售额，按月份升序排列（{p.label}）。"

    def r_daily_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT date(o.order_time) AS order_date,
       ROUND(SUM(o.total_amount), 2) AS total_sales
FROM orders o
WHERE {p.sql("o.order_time")}
GROUP BY date(o.order_time)
ORDER BY order_date
""".strip()
        return sql, f"用 date() 把订单时间截断到日期并汇总销售额，按日期升序排列（{p.label}）。"

    def r_top_day_sales(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT date(o.order_time) AS order_date,
       ROUND(SUM(o.total_amount), 2) AS total_sales
FROM orders o
WHERE {p.sql("o.order_time")}
GROUP BY date(o.order_time)
ORDER BY total_sales DESC, order_date
LIMIT 1
""".strip()
        return sql, f"按日期汇总销售额，取销售额最高的一天（{p.label}）。"

    def r_evening_orders(self, m: re.Match[str], q: str):
        p = self._p(q)
        hour = int(m.group("h"))
        if not 0 <= hour <= 23:
            raise _NoMatch
        sql = f"""
SELECT COUNT(*) AS order_count
FROM orders o
WHERE {p.sql("o.order_time")}
  AND CAST(strftime('%H', o.order_time) AS INTEGER) >= {hour}
""".strip()
        return sql, f"用 strftime('%H') 提取小时，统计 {p.label} 中 {hour}:00 及以后（含 {hour} 点）的订单数。"

    def r_monthly_new_members(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT strftime('%Y-%m', m.join_date) AS join_month, COUNT(*) AS new_members
FROM members m
WHERE {p.sql("m.join_date", date_only=True)}
GROUP BY join_month
ORDER BY join_month
""".strip()
        return sql, f"按 join_date 的月份统计新增会员数（{p.label}，日期列按 YYYY-MM-DD 比较）。"

    def r_weekend_orders(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT COUNT(*) AS order_count
FROM orders o
WHERE {p.sql("o.order_time")}
  AND strftime('%w', o.order_time) IN ('0', '6')
""".strip()
        return sql, f"用 strftime('%w') 判断周六（6）或周日（0），统计 {p.label} 的周末订单数。"

    def r_peak_hour(self, m: re.Match[str], q: str):
        p = self._p(q)
        sql = f"""
SELECT CAST(strftime('%H', o.order_time) AS INTEGER) AS order_hour,
       COUNT(*) AS order_count
FROM orders o
WHERE {p.sql("o.order_time")}
GROUP BY order_hour
ORDER BY order_count DESC, order_hour
LIMIT 1
""".strip()
        return sql, f"按小时分组统计订单数，取订单数最多的小时（{p.label}）。"

    # ------------------------------------------------------------------
    # Basic lookup / single metric handlers
    # ------------------------------------------------------------------
    def r_avg_order_value(self, m: re.Match[str], q: str):
        p = self._p(q)
        store = _find_store(q)
        conditions = [p.sql("o.order_time")]
        if store:
            conditions.append(f"o.store_id = {_store_subquery(store)}")
        sql = f"""
SELECT ROUND(AVG(o.total_amount), 2) AS avg_order_value
FROM orders o
WHERE {" AND ".join(conditions)}
""".strip()
        where = f"{store}在" if store else ""
        return sql, f"计算{where} {p.label} 所有订单的平均订单金额（AVG(total_amount)，保留两位小数）。"

    def r_count_products_category(self, m: re.Match[str], q: str):
        category = _find_category(q)
        conditions = []
        if category:
            conditions.append(f"p.category_id = {_category_subquery(category)}")
        if "在售" in q:
            conditions.append("p.is_active = 1")
        where = ("\nWHERE " + " AND ".join(conditions)) if conditions else ""
        sql = f"SELECT COUNT(*) AS product_count\nFROM products p{where}"
        desc = "统计" + (f"{category}品类" if category else "") + ("在售" if "在售" in q else "") + "商品种数。"
        return sql, desc

    def r_price_threshold_products(self, m: re.Match[str], q: str):
        operator = m.group("op")
        threshold = m.group("th")
        mapping = {
            "高于": ">", "超过": ">", "大于": ">",
            "不低于": ">=",
            "低于": "<", "少于": "<",
            "不超过": "<=",
        }
        conditions = [f"p.unit_price {mapping[operator]} {threshold}"]
        if "在售" in q:
            conditions.append("p.is_active = 1")
        order = "p.unit_price DESC, p.product_id" if "从高到低" in q else "p.unit_price ASC, p.product_id"
        sql = (
            "SELECT p.product_name AS product_name, p.unit_price AS unit_price\n"
            "FROM products p\n"
            "WHERE " + " AND ".join(conditions)
            + f"\nORDER BY {order}"
        )
        return sql, f"筛选单价{operator} {threshold} 元的商品并列出名称和单价。"

    def r_category_product_list(self, m: re.Match[str], q: str):
        category = _find_category(q)
        if category is None:
            raise _NoMatch
        active = "\n  AND p.is_active = 1" if "在售" in q else ""
        sql = f"""
SELECT p.product_name AS product_name, p.unit_price AS unit_price
FROM products p
WHERE p.category_id = {_category_subquery(category)}{active}
ORDER BY p.product_id
""".strip()
        return sql, f"通过 category_id 子查询筛选{category}品类商品，列出名称和当前单价。"

    def r_count_members_level(self, m: re.Match[str], q: str):
        level = _find_level(q)
        if level is None:
            raise _NoMatch
        sql = f"SELECT COUNT(*) AS member_count\nFROM members m\nWHERE m.member_level = {_lit(level)}"
        return sql, f"统计会员等级为{level}的会员人数。"

    def r_count_orders(self, m: re.Match[str], q: str):
        p = self._p(q)
        store = _find_store(q)
        payments = _find_payments(q)
        level = _find_level(q)
        conditions = [p.sql("o.order_time")]
        joins = []
        if store:
            conditions.append(f"o.store_id = {_store_subquery(store)}")
        if payments:
            conditions.append(f"o.payment_method = {_lit(payments[0])}")
        if level:
            joins.append("JOIN members m ON m.member_id = o.member_id")
            conditions.append(f"m.member_level = {_lit(level)}")
        sql = (
            "SELECT COUNT(*) AS order_count\nFROM orders o"
            + ("\n" + "\n".join(joins) if joins else "")
            + "\nWHERE " + " AND ".join(conditions)
        )
        desc = f"统计 {p.label} 的订单笔数"
        if store:
            desc += f"（门店：{store}）"
        if payments:
            desc += f"（支付方式：{payments[0]}）"
        if level:
            desc += f"（会员等级：{level}）"
        return sql, desc + "。"

    def r_total_sales(self, m: re.Match[str], q: str):
        period = extract_period(q)
        store = _find_store(q)
        payments = _find_payments(q)
        category = _find_category(q)
        product = _find_product(q)
        conditions: list[str] = []
        if period:
            conditions.append(period.sql("o.order_time"))
        if store:
            conditions.append(f"o.store_id = {_store_subquery(store)}")
        if payments:
            conditions.append(f"o.payment_method = {_lit(payments[0])}")
        label = period.label if period else "全部数据期间"

        if category or product:
            if product:
                conditions.append(f"p.product_id = {_product_subquery(product)}")
            if category:
                conditions.append(f"p.category_id = {_category_subquery(category)}")
            sql = (
                "SELECT ROUND(SUM(oi.quantity * oi.unit_price), 2) AS total_sales\n"
                "FROM orders o\n"
                "JOIN order_items oi ON oi.order_id = o.order_id\n"
                "JOIN products p ON p.product_id = oi.product_id\n"
                "WHERE " + " AND ".join(conditions)
            )
            desc = f"连接订单明细与商品表，汇总{label}的销售额"
            if category:
                desc += f"（品类：{category}）"
            if product:
                desc += f"（商品：{product}）"
            return sql, desc + "。"

        sql = (
            "SELECT ROUND(SUM(o.total_amount), 2) AS total_sales\nFROM orders o\nWHERE "
            + " AND ".join(conditions)
        )
        desc = f"对订单主表的 total_amount 求和，计算{label}的销售额"
        if store:
            desc += f"（门店：{store}）"
        if payments:
            desc += f"（支付方式：{payments[0]}）"
        return sql, desc + "。"
