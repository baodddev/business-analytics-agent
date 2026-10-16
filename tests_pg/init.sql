-- Mirrors ProfitBrain: fact_sales/datasets columns, the tenant_isolation RLS policy (RowLevelSecurity.cs),
-- the current_sales view and the agent role block from the integration spec §4.1.
CREATE ROLE profitbrain_app WITH LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'app';

CREATE TABLE datasets (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    current_version_id uuid,
    deleted_at timestamptz
);

CREATE TABLE fact_sales (
    id bigserial PRIMARY KEY,
    tenant_id uuid NOT NULL,
    dataset_version_id uuid NOT NULL,
    txn_date date NOT NULL,
    product_code varchar(100),
    product_name varchar(300),
    category varchar(200),
    region varchar(200),
    channel varchar(200),
    customer_segment varchar(200),
    quantity numeric(18, 4),
    revenue numeric(18, 2) NOT NULL,
    cost numeric(18, 2),
    discount numeric(18, 2),
    extra jsonb
);

ALTER TABLE datasets ENABLE ROW LEVEL SECURITY;
ALTER TABLE datasets FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON datasets
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE fact_sales ENABLE ROW LEVEL SECURITY;
ALTER TABLE fact_sales FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON fact_sales
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);

CREATE VIEW current_sales WITH (security_invoker = true) AS
SELECT d.id AS dataset_id, f.txn_date, f.product_code, f.product_name, f.category, f.region,
       f.channel, f.customer_segment, f.quantity, f.revenue, f.cost, f.discount
FROM fact_sales f
JOIN datasets d ON d.current_version_id = f.dataset_version_id AND d.deleted_at IS NULL;

CREATE ROLE profitbrain_agent WITH LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'agent';
GRANT CONNECT ON DATABASE agent_test TO profitbrain_agent;
GRANT USAGE ON SCHEMA public TO profitbrain_agent;
GRANT SELECT ON current_sales, fact_sales, datasets TO profitbrain_agent;
ALTER ROLE profitbrain_agent SET default_transaction_read_only = on;
ALTER ROLE profitbrain_agent SET statement_timeout = '10s';
ALTER ROLE profitbrain_agent SET idle_in_transaction_session_timeout = '15s';
REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
GRANT  EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) TO profitbrain_app;
