"""Postgres integration fixtures. Run: docker compose -f tests_pg/docker-compose.yml up -d --wait && pytest tests_pg"""
import os
import socket
from uuid import UUID

import pandas as pd
from sqlalchemy import Uuid, create_engine, text

import setup_db

ADMIN_URL = os.getenv("TEST_PG_ADMIN_URL", "postgresql+psycopg://postgres:postgres@localhost:55432/agent_test")
AGENT_URL = os.getenv("TEST_PG_AGENT_URL", "postgresql+psycopg://profitbrain_agent:agent@localhost:55432/agent_test")

TENANT_A, DATASET_A = UUID("aaaaaaaa-0000-4000-8000-000000000001"), UUID("aaaaaaaa-0000-4000-8000-0000000000d1")
VERSION_A, OLD_VERSION_A = UUID("aaaaaaaa-0000-4000-8000-0000000000f2"), UUID("aaaaaaaa-0000-4000-8000-0000000000f1")
TENANT_B, DATASET_B = UUID("bbbbbbbb-0000-4000-8000-000000000001"), UUID("bbbbbbbb-0000-4000-8000-0000000000d1")
VERSION_B = UUID("bbbbbbbb-0000-4000-8000-0000000000f1")

_ALL = setup_db.generate()
SEED_A = _ALL[:3000].reset_index(drop=True)


def _reachable() -> bool:
    try:
        socket.create_connection(("localhost", 55432), timeout=1).close()
        return True
    except OSError:
        return False


PG_UP = _reachable()


def _rows(df: pd.DataFrame, tenant: UUID, version: UUID) -> pd.DataFrame:
    out = df.assign(tenant_id=tenant, dataset_version_id=version)
    out["txn_date"] = pd.to_datetime(out.txn_date).dt.date
    return out


if PG_UP:
    # Seed as the superuser, which bypasses RLS.
    admin = create_engine(ADMIN_URL)
    with admin.begin() as conn:
        conn.execute(text("TRUNCATE fact_sales, datasets"))
        conn.execute(text("INSERT INTO datasets(id, tenant_id, current_version_id) VALUES (:a, :ta, :va), (:b, :tb, :vb)"),
                     {"a": DATASET_A, "ta": TENANT_A, "va": VERSION_A, "b": DATASET_B, "tb": TENANT_B, "vb": VERSION_B})
    pd.concat([
        _rows(SEED_A, TENANT_A, VERSION_A),
        _rows(_ALL[3000:3500], TENANT_A, OLD_VERSION_A),  # an older upload of dataset A: must stay invisible
        _rows(_ALL[5000:6000].assign(region="Hà Nội"), TENANT_B, VERSION_B),
    ]).to_sql("fact_sales", admin, index=False, if_exists="append", chunksize=1000,
           dtype={"tenant_id": Uuid(), "dataset_version_id": Uuid()})  # else pandas binds them as varchar
    admin.dispose()

# Must run before any `app` import: app.config reads these at import time.
os.environ.update(DATABASE_URL=AGENT_URL, ALLOWED_TABLES="fact_sales", LLM_PROVIDER="fake", AGENT_API_KEY="test-key")
