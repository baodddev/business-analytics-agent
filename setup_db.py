"""Generate the demo dataset of a Vietnamese electronics retail chain: python setup_db.py

Writes data/sales.csv (columns = ProfitBrain's fact_sales fields, so it can be uploaded to the backend as-is)
and business_data.db (SQLite, table fact_sales). Same seed -> same data, so eval answers stay fixed.
See README "Dataset" for the business story and the patterns planted in it.
"""
import random
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID

import pandas as pd
from sqlalchemy import create_engine, text

SEED = 42
# Fixed ids so the demo DB accepts the same `scope` the backend sends in production.
DEMO_TENANT_ID = UUID("00000000-0000-4000-8000-000000000001")
DEMO_DATASET_ID = UUID("00000000-0000-4000-8000-0000000000d1")
START, END = date(2024, 1, 1), date(2025, 12, 31)
BASE_PER_DAY = 36

# category -> (cost / list price, base weight among categories)
CATEGORIES = {
    "Tivi": (0.80, 14), "Tủ lạnh": (0.78, 12), "Máy giặt": (0.78, 10), "Điều hòa": (0.76, 9),
    "Điện thoại": (0.90, 22), "Laptop": (0.87, 13), "Gia dụng nhỏ": (0.65, 20),
}
# (code, name, category, list price VND, popularity within category)
PRODUCTS = [
    ("TV-SS55", 'Samsung Smart TV 55" 4K', "Tivi", 14_990_000, 5),
    ("TV-LG65", 'LG OLED 65"', "Tivi", 41_990_000, 1),
    ("TV-SN50", 'Sony Bravia 50" 4K', "Tivi", 16_490_000, 3),
    ("TV-TCL43", 'TCL 43" Full HD', "Tivi", 6_290_000, 4),
    ("TV-XM55", 'Xiaomi TV A Pro 55"', "Tivi", 10_490_000, 4),
    ("TV-SS43", 'Samsung 43" (đời 2023)', "Tivi", 7_990_000, 3),
    ("TL-SS380", "Tủ lạnh Samsung Inverter 380L", "Tủ lạnh", 11_490_000, 5),
    ("TL-PN420", "Tủ lạnh Panasonic 420L", "Tủ lạnh", 15_990_000, 3),
    ("TL-TS250", "Tủ lạnh Toshiba 250L", "Tủ lạnh", 6_890_000, 5),
    ("TL-HT600", "Tủ lạnh Hitachi Side by Side 600L", "Tủ lạnh", 32_990_000, 1),
    ("TL-AQ150", "Tủ lạnh Aqua 150L", "Tủ lạnh", 4_290_000, 4),
    ("MG-LG10", "Máy giặt LG AI DD 10kg", "Máy giặt", 9_990_000, 5),
    ("MG-EL9", "Máy giặt Electrolux 9kg", "Máy giặt", 8_490_000, 4),
    ("MG-TS8", "Máy giặt Toshiba 8kg lồng đứng", "Máy giặt", 5_290_000, 5),
    ("MG-SS12", "Máy giặt sấy Samsung 12kg", "Máy giặt", 18_990_000, 2),
    ("DH-DK9", "Điều hòa Daikin 9000BTU Inverter", "Điều hòa", 10_590_000, 5),
    ("DH-PN12", "Điều hòa Panasonic 12000BTU", "Điều hòa", 13_290_000, 3),
    ("DH-CS9", "Điều hòa Casper 9000BTU", "Điều hòa", 5_690_000, 4),
    ("DH-LG18", "Điều hòa LG 18000BTU", "Điều hòa", 19_490_000, 2),
    ("DT-IP16", "iPhone 16 128GB", "Điện thoại", 22_990_000, 6),
    ("DT-IP16PM", "iPhone 16 Pro Max 256GB", "Điện thoại", 34_990_000, 3),
    ("DT-IP17", "iPhone 17 256GB", "Điện thoại", 25_990_000, 6),
    ("DT-SSA55", "Samsung Galaxy A55", "Điện thoại", 9_990_000, 5),
    ("DT-SSS25", "Samsung Galaxy S25 Ultra", "Điện thoại", 33_990_000, 2),
    ("DT-OP12", "OPPO Reno12", "Điện thoại", 9_490_000, 4),
    ("DT-XMR13", "Xiaomi Redmi Note 13", "Điện thoại", 4_890_000, 6),
    ("LT-MBA13", 'MacBook Air M3 13"', "Laptop", 27_990_000, 3),
    ("LT-DLI5", "Dell Inspiron 15 i5", "Laptop", 16_990_000, 4),
    ("LT-ASV14", "Asus Vivobook 14", "Laptop", 12_490_000, 5),
    ("LT-HPV15", "HP Victus Gaming 15", "Laptop", 21_990_000, 2),
    ("LT-LNT14", "Lenovo ThinkPad E14", "Laptop", 19_490_000, 3),
    ("GD-NC18", "Nồi cơm điện Sharp 1.8L", "Gia dụng nhỏ", 1_290_000, 5),
    ("GD-NCK", "Nồi chiên không dầu Philips", "Gia dụng nhỏ", 2_790_000, 6),
    ("GD-MLK", "Máy lọc không khí Xiaomi", "Gia dụng nhỏ", 3_490_000, 3),
    ("GD-RHB", "Robot hút bụi Ecovacs", "Gia dụng nhỏ", 8_990_000, 2),
    ("GD-MXS", "Máy xay sinh tố Philips", "Gia dụng nhỏ", 1_190_000, 4),
    ("GD-LVS", "Lò vi sóng Sharp", "Gia dụng nhỏ", 2_190_000, 3),
]
REGIONS = {"Miền Bắc": 42, "Miền Trung": 18, "Miền Nam": 40}
# channel -> (discount range as share of list price, weight in 2024, weight in 2025)
CHANNELS = {"Cửa hàng": ((0.00, 0.05), 48, 40), "Website": ((0.03, 0.08), 20, 20), "Sàn TMĐT": ((0.05, 0.12), 18, 28), "Đại lý": ((0.08, 0.15), 14, 12)}
SEGMENTS = {"Cá nhân": 65, "Khách hàng thân thiết": 20, "Doanh nghiệp": 15}

TET = [date(2024, 2, 10), date(2025, 1, 29)]
SALE_DAYS = {date(2024, 11, 11), date(2024, 11, 29), date(2024, 12, 12), date(2025, 11, 11), date(2025, 11, 28), date(2025, 12, 12)}
IP17_LAUNCH = date(2025, 9, 19)
STORM = (date(2025, 10, 1), date(2025, 10, 31))  # Miền Trung sales collapse (bão lũ)
CLEARANCE = date(2025, 10, 1)  # TV-SS43 cleared at 30% off, below cost

COLUMNS = ["txn_date", "product_code", "product_name", "category", "region", "channel", "customer_segment",
           "quantity", "revenue", "cost", "discount"]


def _day_volume(d: date) -> float:
    v = BASE_PER_DAY * (1.12 if d.year == 2025 else 1.0) * (1.3 if d.weekday() >= 5 else 1.0)
    for tet in TET:
        if timedelta(0) <= tet - d <= timedelta(21):
            v *= 1.8  # Tết shopping
        elif timedelta(0) < d - tet <= timedelta(5):
            v *= 0.4  # stores closed for Tết
    if d in SALE_DAYS:
        v *= 1.6
    return v


def _category_weights(d: date) -> dict[str, float]:
    w = {c: base for c, (_, base) in CATEGORIES.items()}
    if 4 <= d.month <= 7:
        w["Điều hòa"] *= 4
        w["Tủ lạnh"] *= 1.3
    if d.month == 8:
        w["Laptop"] *= 2  # back to school
    if any(timedelta(0) <= tet - d <= timedelta(21) for tet in TET):
        w["Tivi"] *= 2.2
        w["Tủ lạnh"] *= 1.6
    return w


def _product_weights(d: date, category: str) -> tuple[list[tuple], list[float]]:
    items, weights = [], []
    for p in PRODUCTS:
        code, _, cat, _, pop = p
        if cat != category or (code == "DT-IP17" and d < IP17_LAUNCH) or (code == "TV-SS43" and d >= date(2025, 12, 1)):
            continue
        if code == "DT-IP16" and d >= IP17_LAUNCH:
            pop /= 2
        if code == "DT-IP17" and d < IP17_LAUNCH + timedelta(14):
            pop *= 3  # launch rush
        if code == "TV-SS43" and d >= CLEARANCE:
            pop *= 4  # clearance sells fast
        items.append(p)
        weights.append(pop)
    return items, weights


def generate(seed: int = SEED) -> pd.DataFrame:
    rng = random.Random(seed)
    rows = []
    d = START
    while d <= END:
        mean = _day_volume(d)
        cat_w = _category_weights(d)
        region_w = dict(REGIONS)
        if STORM[0] <= d <= STORM[1]:
            region_w["Miền Trung"] *= 0.35
            mean *= (100 - REGIONS["Miền Trung"] * 0.65) / 100  # other regions keep their volume
        chan_w = {c: (w24 if d.year == 2024 else w25) for c, (_, w24, w25) in CHANNELS.items()}
        if d in SALE_DAYS:
            chan_w["Sàn TMĐT"] *= 4
        for _ in range(max(0, round(rng.gauss(mean, mean ** 0.5)))):
            category = rng.choices(list(cat_w), list(cat_w.values()))[0]
            items, weights = _product_weights(d, category)
            code, name, _, price, _ = rng.choices(items, weights)[0]
            segment = rng.choices(list(SEGMENTS), list(SEGMENTS.values()))[0]
            channel = rng.choices(list(chan_w), list(chan_w.values()))[0]
            if segment == "Doanh nghiệp":
                qty = rng.randint(2, 10) if category in ("Laptop", "Điều hòa") else rng.randint(1, 4)
            else:
                qty = rng.choices([1, 2], [9, 1] if category == "Gia dụng nhỏ" else [97, 3])[0]

            lo, hi = CHANNELS[channel][0]
            rate = rng.uniform(lo, hi) + (0.02 if segment == "Khách hàng thân thiết" else 0)
            if d in SALE_DAYS and channel == "Sàn TMĐT":
                rate += 0.05
            if code == "TV-SS43" and d >= CLEARANCE:
                rate = 0.30
            discount = int(round(price * qty * rate, -3))
            unit_cost = int(round(price * CATEGORIES[category][0], -3))
            rows.append((d.isoformat(), code, name, category, rng.choices(list(region_w), list(region_w.values()))[0],
                         channel, segment, qty, price * qty - discount, unit_cost * qty, discount))
        d += timedelta(1)
    df = pd.DataFrame(rows, columns=COLUMNS)
    _check(df)
    return df


def _check(df: pd.DataFrame) -> None:
    """Integrity rules the dataset must always satisfy."""
    assert df.notna().all().all()
    assert (df.quantity >= 1).all() and (df.revenue > 0).all() and (df.cost > 0).all() and (df.discount >= 0).all()
    assert (df.txn_date >= START.isoformat()).all() and (df.txn_date <= END.isoformat()).all()
    assert (df.groupby("product_code")[["product_name", "category"]].nunique() == 1).all().all()
    assert (df[df.product_code == "DT-IP17"].txn_date >= IP17_LAUNCH.isoformat()).all()
    list_price = {code: price for code, _, _, price, _ in PRODUCTS}
    assert (df.revenue + df.discount == df.product_code.map(list_price) * df.quantity).all()


def build(db_path: Path, csv_path: Path | None = None, seed: int = SEED) -> pd.DataFrame:
    df = generate(seed)
    if csv_path:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(csv_path, index=False, encoding="utf-8-sig")  # BOM so Excel opens the Vietnamese text correctly
    engine = create_engine(f"sqlite:///{Path(db_path).as_posix()}")
    with engine.begin() as conn:
        conn.execute(text("DROP VIEW IF EXISTS current_sales"))
    df.to_sql("fact_sales", engine, index=False, if_exists="replace")
    with engine.begin() as conn:
        # Same shape as the backend's current_sales view, with every row in the one demo dataset.
        conn.execute(text(f"CREATE VIEW current_sales AS SELECT '{DEMO_DATASET_ID}' AS dataset_id, {', '.join(COLUMNS)} FROM fact_sales"))
    return df


if __name__ == "__main__":
    df = build(Path("business_data.db"), Path("data/sales.csv"))
    print(f"Đã tạo {len(df):,} giao dịch ({df.txn_date.min()} → {df.txn_date.max()}): data/sales.csv và bảng fact_sales trong business_data.db")
