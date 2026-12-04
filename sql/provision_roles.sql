-- TechWisee Least-Privilege PostgreSQL Role Provisioning Template (Step 4B)
-- Run ONCE as a PostgreSQL superuser / cluster admin (e.g., `postgres`) using psql variables
-- so NO passwords are ever stored inside version-controlled SQL files:
--
--   psql -h 127.0.0.1 -U postgres -d postgres ^
--        -v db_name=techwisee ^
--        -v migrator_password=CHANGE_ME_MIGRATOR ^
--        -v app_ro_password=CHANGE_ME_APP_RO ^
--        -v ingest_password=CHANGE_ME_INGEST ^
--        -v analytics_password=CHANGE_ME_ANALYTICS ^
--        -f sql/provision_roles.sql
--
-- Do NOT nest extra single quotes around variable values; `:'var'` quotes literals cleanly.
-- Re-run grants AFTER `alembic upgrade head` against each target DB (`techwisee`, `techwisee_test`).

\set ON_ERROR_STOP on

-- 1. Create non-superuser roles if missing (using psql top-level \gexec because $$ blocks ignore :vars)
SELECT format(
    'CREATE ROLE techwisee_migrator LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION',
    :'migrator_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'techwisee_migrator') \gexec

SELECT format(
    'CREATE ROLE techwisee_app_ro LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION',
    :'app_ro_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'techwisee_app_ro') \gexec

SELECT format(
    'CREATE ROLE techwisee_ingest LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION',
    :'ingest_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'techwisee_ingest') \gexec

SELECT format(
    'CREATE ROLE techwisee_analytics LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION',
    :'analytics_password'
) WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'techwisee_analytics') \gexec

-- Lock search_path & read-only session defaults
ALTER ROLE techwisee_migrator SET search_path = public;
ALTER ROLE techwisee_app_ro SET search_path = public;
ALTER ROLE techwisee_app_ro SET default_transaction_read_only = on;
ALTER ROLE techwisee_ingest SET search_path = public;
ALTER ROLE techwisee_analytics SET search_path = public;
ALTER ROLE techwisee_analytics SET default_transaction_read_only = on;
ALTER ROLE techwisee_analytics SET statement_timeout = '5000';

-- 2. Create target database owned by techwisee_migrator if not already present
SELECT format('CREATE DATABASE %I OWNER techwisee_migrator ENCODING ''UTF8''', :'db_name')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db_name') \gexec

-- Strip default PUBLIC CONNECT/TEMP inheritance at cluster database level
REVOKE ALL ON DATABASE :"db_name" FROM PUBLIC;
GRANT ALL ON DATABASE :"db_name" TO techwisee_migrator;
GRANT CONNECT ON DATABASE :"db_name" TO techwisee_app_ro, techwisee_ingest, techwisee_analytics;

\connect :db_name

-- Harden schema & default privileges: eliminate unintended PUBLIC inheritance
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;

GRANT USAGE, CREATE ON SCHEMA public TO techwisee_migrator;
GRANT USAGE ON SCHEMA public TO techwisee_app_ro, techwisee_ingest, techwisee_analytics;

ALTER DEFAULT PRIVILEGES FOR ROLE techwisee_migrator IN SCHEMA public
    REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE techwisee_migrator IN SCHEMA public
    REVOKE ALL ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE techwisee_migrator IN SCHEMA public
    REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

ALTER DEFAULT PRIVILEGES FOR ROLE techwisee_migrator IN SCHEMA public
    GRANT SELECT ON TABLES TO techwisee_app_ro, techwisee_analytics;
ALTER DEFAULT PRIVILEGES FOR ROLE techwisee_migrator IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO techwisee_app_ro, techwisee_ingest, techwisee_analytics;

-- 3. Explicit table, sequence, and function grants after `alembic upgrade head`
DO $$
BEGIN
    IF to_regclass('public.alembic_version') IS NOT NULL THEN
        REVOKE ALL ON TABLE public.alembic_version
            FROM PUBLIC, techwisee_app_ro, techwisee_ingest, techwisee_analytics;
    END IF;

    IF to_regclass('public.product_variants') IS NOT NULL THEN
        -- Revoke PUBLIC everywhere first
        REVOKE ALL ON TABLE
            categories,
            brands,
            product_families,
            product_variants,
            product_evaluations,
            retailers,
            retailer_offers,
            price_observations,
            data_sources,
            ingestion_runs,
            field_provenance,
            quarantine_records
        FROM PUBLIC;

        -- Ensure read-only roles hold zero write privileges
        REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON TABLE
            categories,
            brands,
            product_families,
            product_variants,
            product_evaluations,
            retailers,
            retailer_offers,
            price_observations,
            data_sources,
            ingestion_runs,
            field_provenance,
            quarantine_records
        FROM techwisee_app_ro, techwisee_analytics;

        GRANT SELECT ON TABLE
            categories,
            brands,
            product_families,
            product_variants,
            product_evaluations,
            retailers,
            retailer_offers,
            price_observations,
            data_sources,
            ingestion_runs,
            field_provenance,
            quarantine_records
        TO techwisee_app_ro, techwisee_analytics;

        -- Authorized ingestion role: upsert domain records, NO unrestricted DELETE/TRUNCATE/DDL
        REVOKE ALL ON TABLE
            categories,
            brands,
            product_families,
            product_variants,
            product_evaluations,
            retailers,
            retailer_offers,
            price_observations,
            data_sources,
            ingestion_runs,
            field_provenance,
            quarantine_records
        FROM techwisee_ingest;

        GRANT SELECT, INSERT, UPDATE ON TABLE
            categories,
            brands,
            product_families,
            product_variants,
            product_evaluations,
            retailers,
            retailer_offers,
            data_sources,
            ingestion_runs,
            field_provenance,
            quarantine_records
        TO techwisee_ingest;

        -- Historical price observations stay strictly append-only (SELECT + INSERT only)
        GRANT SELECT, INSERT ON TABLE price_observations TO techwisee_ingest;

        -- Sequences: usage/select only for ingestion; none for read-only roles
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, techwisee_app_ro, techwisee_analytics;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO techwisee_ingest;

        IF to_regprocedure('public.fn_is_valid_gs1_gtin14(character)') IS NOT NULL THEN
            REVOKE ALL ON FUNCTION public.fn_is_valid_gs1_gtin14(CHAR(14)) FROM PUBLIC;
            GRANT EXECUTE ON FUNCTION public.fn_is_valid_gs1_gtin14(CHAR(14))
                TO techwisee_migrator, techwisee_app_ro, techwisee_ingest, techwisee_analytics;
        END IF;
    END IF;
END
$$;
