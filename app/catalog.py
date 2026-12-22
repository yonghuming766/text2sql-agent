"""Fixed, synthetic business catalog used by the seed script and offline rules.

All names, prices and dates are invented for a self-contained demo database.
Nothing in this module is fetched from the network.
"""

from __future__ import annotations

# (store_id, store_name, campus_zone, opened_date)
STORES = [
    (1, "东区店", "东区", "2023-03-01"),
    (2, "西区店", "西区", "2023-09-01"),
    (3, "南苑店", "南苑", "2024-02-20"),
    (4, "图书馆店", "图书馆", "2024-08-15"),
    (5, "体育馆店", "体育馆", "2024-09-01"),
]
STORE_NAMES = [row[1] for row in STORES]

# (category_id, category_name)
CATEGORIES = [
    (1, "饮料"),
    (2, "零食"),
    (3, "乳品"),
    (4, "方便食品"),
    (5, "日用品"),
    (6, "文具"),
    (7, "水果"),
]
CATEGORY_NAMES = [row[1] for row in CATEGORIES]

MEMBER_LEVELS = ["普通", "银卡", "金卡"]
PAYMENT_METHODS = ["微信", "支付宝", "校园卡", "现金"]

# product_id, product_name, category_name, unit_price, unit_cost, supplier,
# shelf_life_days, is_active
_RAW_PRODUCTS = [
    ("冰露饮用水550ml", "饮料", 1.5, 0.9, "华润饮料", 365, 1),
    ("农夫山泉饮用天然水550ml", "饮料", 2.0, 1.2, "农夫山泉", 365, 1),
    ("可口可乐汽水330ml", "饮料", 3.0, 2.0, "太古可口可乐", 270, 1),
    ("东方树叶茉莉花茶500ml", "饮料", 5.0, 3.2, "农夫山泉", 270, 1),
    ("元气森林白桃气泡水480ml", "饮料", 5.5, 3.5, "元气森林", 240, 1),
    ("雀巢丝滑拿铁268ml", "饮料", 6.0, 4.0, "雀巢", 180, 1),
    ("乐事原味薯片70g", "零食", 6.5, 4.1, "百事食品", 180, 1),
    ("奥利奥原味夹心饼干116g", "零食", 7.5, 4.8, "亿滋", 270, 1),
    ("卫龙大面筋辣条106g", "零食", 3.5, 1.9, "卫龙", 150, 1),
    ("洽洽香瓜子160g", "零食", 6.0, 3.7, "洽洽", 240, 1),
    ("德芙丝滑牛奶巧克力43g", "零食", 8.0, 5.2, "玛氏", 300, 1),
    ("好丽友派6枚装", "零食", 12.0, 8.0, "好丽友", 180, 0),
    ("伊利纯牛奶250ml", "乳品", 3.2, 2.4, "伊利", 180, 1),
    ("蒙牛风味酸奶200g", "乳品", 4.5, 3.1, "蒙牛", 21, 1),
    ("光明鲜牛奶950ml", "乳品", 12.8, 9.6, "光明", 7, 1),
    ("味全活性乳酸菌435ml", "乳品", 6.5, 4.3, "味全", 30, 1),
    ("安慕希原味酸奶205g", "乳品", 6.0, 4.2, "伊利", 150, 1),
    ("旺仔牛奶245ml", "乳品", 5.0, 3.5, "旺旺", 270, 1),
    ("康师傅红烧牛肉面", "方便食品", 5.0, 3.4, "顶益", 180, 1),
    ("统一老坛酸菜牛肉面", "方便食品", 5.0, 3.3, "统一", 180, 1),
    ("自嗨锅煲仔饭", "方便食品", 19.9, 13.5, "自嗨锅", 270, 1),
    ("双汇王中王火腿肠", "方便食品", 2.5, 1.6, "双汇", 180, 1),
    ("乌江涪陵榨菜80g", "方便食品", 2.5, 1.4, "乌江", 365, 1),
    ("桃李酵母面包", "方便食品", 5.5, 3.6, "桃李", 30, 1),
    ("清风原木纯品抽纸", "日用品", 7.9, 5.2, "清风", 720, 1),
    ("心相印单片湿巾", "日用品", 1.5, 0.8, "心相印", 540, 1),
    ("云南白药牙膏", "日用品", 22.0, 15.0, "云南白药", 720, 1),
    ("舒肤佳柠檬香皂", "日用品", 6.5, 4.0, "宝洁", 720, 1),
    ("海飞丝去屑洗发水", "日用品", 39.9, 27.0, "宝洁", 1080, 0),
    ("南孚5号电池2粒", "日用品", 5.0, 2.8, "南孚", 1800, 1),
    ("晨光黑色中性笔", "文具", 2.0, 0.9, "晨光", 1800, 1),
    ("得力A5笔记本", "文具", 6.0, 3.2, "得力", 1800, 1),
    ("中华2B铅笔", "文具", 1.5, 0.7, "中华", 1800, 1),
    ("晨光4B橡皮", "文具", 1.0, 0.4, "晨光", 1800, 1),
    ("得力20cm直尺", "文具", 2.5, 1.1, "得力", 1800, 1),
    ("齐心A4文件夹", "文具", 4.5, 2.4, "齐心", 1800, 1),
    ("香蕉500g", "水果", 5.5, 3.6, "本地果商", 5, 1),
    ("红富士苹果500g", "水果", 7.5, 4.8, "本地果商", 10, 1),
    ("赣南脐橙500g", "水果", 6.8, 3.7, "本地果商", 15, 1),
    ("麒麟西瓜切盒350g", "水果", 9.9, 6.0, "本地果商", 2, 1),
    ("千禧圣女果250g", "水果", 6.5, 3.9, "本地果商", 5, 1),
    ("徐香猕猴桃2个", "水果", 8.8, 5.2, "本地果商", 10, 1),
]

PRODUCTS = [
    (idx, name, category, price, cost, supplier, shelf_life, active)
    for idx, (name, category, price, cost, supplier, shelf_life, active) in enumerate(
        _RAW_PRODUCTS, start=1
    )
]
PRODUCT_NAMES = [row[1] for row in PRODUCTS]
SUPPLIERS = sorted({row[5] for row in PRODUCTS})

# Product 35 (得力20cm直尺) is a newly listed item with no historical sales.
# This keeps the "never purchased" analytical question interesting.
NEVER_SOLD_PRODUCT_IDS = frozenset({35})

# Relative demand weights, index 0 is category 1.  These only shape the
# deterministic synthetic data; they are not used by the SQL rules.
CATEGORY_DEMAND_WEIGHTS = [0.29, 0.20, 0.13, 0.15, 0.06, 0.09, 0.08]
_PRODUCT_POPULARITY = [
    1.6, 1.7, 1.2, 1.5, 1.0, 1.0,       # 饮料
    1.5, 1.3, 1.6, 1.1, 1.2, 0.6,       # 零食
    1.6, 1.2, 0.8, 1.1, 1.2, 1.0,       # 乳品
    1.8, 1.6, 0.7, 1.6, 1.2, 1.2,       # 方便食品
    1.2, 1.0, 0.7, 1.0, 0.5, 1.0,       # 日用品
    1.6, 1.3, 1.8, 1.3, 1.0, 1.0,       # 文具
    1.2, 1.2, 1.1, 0.9, 1.1, 0.9,       # 水果
]


def product_demand_weights() -> dict[int, float]:
    """Return positive sampling weights for every product except never-sold ones."""
    category_weight = {
        row[0]: CATEGORY_DEMAND_WEIGHTS[i] for i, row in enumerate(CATEGORIES)
    }
    category_of = {row[1]: row[0] for row in CATEGORIES}
    result: dict[int, float] = {}
    for product in PRODUCTS:
        pid = product[0]
        if pid in NEVER_SOLD_PRODUCT_IDS:
            continue
        result[pid] = category_weight[category_of[product[2]]] * _PRODUCT_POPULARITY[pid - 1]
    return result
