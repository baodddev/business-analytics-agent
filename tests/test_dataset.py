"""The planted business patterns the eval set and the demo rely on."""
import sqlite3

import setup_db
from app import db
from tests.conftest import SALES

df = SALES.assign(month=SALES.txn_date.str[:7], year=SALES.txn_date.str[:4], gp=SALES.revenue - SALES.cost)


def test_deterministic():
    assert setup_db.generate().equals(SALES)


def test_columns_match_backend_fact_sales():
    assert list(SALES.columns) == setup_db.COLUMNS


def test_revenue_grows_in_2025():
    by_year = df.groupby("year").revenue.sum()
    assert by_year["2025"] > by_year["2024"] * 1.05


def test_storm_collapses_central_region_in_october_2025():
    central = df[df.region == "Miền Trung"].groupby("month").revenue.sum()
    assert central["2025-10"] < 0.5 * central["2025-09"]
    assert central["2025-10"] < 0.5 * central["2024-10"]


def test_clearance_tv_sold_below_cost():
    tv = df[df.product_code == "TV-SS43"]
    assert tv[tv.txn_date >= "2025-10-01"].gp.sum() < 0 < tv[tv.txn_date < "2025-10-01"].gp.sum()
    assert tv.txn_date.max() < "2025-12-01"


def test_air_conditioners_peak_in_summer():
    ac = df[df.category == "Điều hòa"].groupby(df.txn_date.str[5:7]).revenue.sum()
    assert ac[["04", "05", "06", "07"]].min() > 2 * ac.drop(["04", "05", "06", "07"]).max()


def test_marketplace_share_grows():
    share = df.groupby(["year", "channel"]).revenue.sum() / df.groupby("year").revenue.sum()
    assert share["2025", "Sàn TMĐT"] > share["2024", "Sàn TMĐT"] + 0.05


def test_tet_month_is_the_peak():
    assert df.groupby("month").revenue.sum().idxmax() == "2025-01"


def test_demo_view_exposes_scoped_columns(tmp_path):
    setup_db.build(tmp_path / "x.db")
    cols = [r[1] for r in sqlite3.connect(tmp_path / "x.db").execute("PRAGMA table_info(current_sales)")]
    assert cols == ["dataset_id", *db.SCOPED_COLUMNS]
