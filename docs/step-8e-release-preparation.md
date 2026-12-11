# Step 8E Release Preparation: Data Integrity, Publication Readiness & PostgreSQL Integration

**Date:** 2026-12-10  
**Derived Package:** `backend/data/pilot/public-beta-integration/` (Git-ignored; source exports in `public-beta/` and `public-beta-resolved/` untouched)

> [!NOTE]
> **Optional local research datasets & clean-clone testing:** The `backend/data/pilot/public-beta/`, `backend/data/pilot/public-beta-resolved/`, and `backend/data/pilot/public-beta-integration/` directories are intentionally Git-ignored. On a clean clone without those local datasets, the normal 126-product demo application and dataset-independent unit/engine/repository tests run normally, while dataset-dependent tests in `tests/test_public_beta_step8a.py`, `tests/test_recommender_step8b.py`, `tests/test_public_beta_step8d.py`, `tests/test_step8e_integration.py`, and `tests/test_postgres_step8e2_integration.py` skip explicitly when the directory is completely absent (and fail loudly if a directory contains partial or corrupted files).

## 1. Provenance & Workbook Integrity Reconciliation

Generated deterministically by `python -B -m backend.normalization.public_beta_integration`:

- **Reviewed measurement materialization (`2` records):**
  - `TW-IN-MIC-136C4761` (`Logitech M171`): `weight_g` updated from integer-rounded `71` to exact `70.5 g` (`S65dd5db3a1`, Logitech specification), keeping the prior `71 g` Croma observation archived (`selected: false`) and qualifier note in `supplemental_facts`.
  - `TW-IN-SPE-9F7CC6E2` (`Sony SRS-XB100`): `watts_rms` updated from `null` to `2.0 W RMS` (`S3ec7a7d642`, Sony FCC Reference Guide), preserving the required measurement qualifier (`minimum RMS at 4 ohms, 100 Hz-15 kHz, <= 1% THD`), setting `missing_required: []`, removing `"missing_required"` from `publication_blockers`, and raising completeness from `232/240` (`1,192/1,200`) in raw Step 8C export to `233/240` (`1,193/1,200`, `99.42%`) in runtime & integration outputs.
- **Provenance sidecar (`field_provenance.json`) reconciliation (`381` field states):**
  - Reconciled all **380** stale Step 8C `states` entries (`missing -> present` across `166` products) plus `TW-IN-SPE-9F7CC6E2` (`watts_rms`: `missing -> present` = **381** total) while preserving `not_applicable`, genuine `0`/`false`, and `missing` fields without inventing evidence.
- **Workbook repair (`techwisee_catalogue.xlsx`):**
  - Added all **148** omitted canonical source IDs across **153** rows in `Source evidence` (`sheet15.xml` + `_rels/sheet15.xml.rels`), covering `77` provenance-linked sources, `62` product `source_urls` references, and `9` unmapped canonical register rows with valid clickable `Open source` external hyperlinks (`619/619` canonical sources listed, `0` omitted, `0` unknown).
  - Updated `Dashboard`, `Master`, `Mice`, and `Speakers` static summary cells so JSON, CSV, provenance sidecar, and Excel workbook have `0` cross-check mismatches.

## 2. Source Reuse Grouping & Publication Readiness (`619` Canonical Sources, `78` Publishers)

All `619` sources currently carry `reuse_status = "unresolved"` in the research package. Public accessibility of a product webpage never grants commercial republication rights.

| Policy Group | Source Count | Example Publishers | Factual vs Protected Boundary | Clearance Required Before Public Activation |
|---|---:|---|---|---|
| `indian_retailer_listing` | 387 | `croma.com` (275), `computechstore.in` (31), `flipkart.com` (23), `bajaao.com` (20), `reliancedigital.in` (16), `elitehubs.com` (9) | Observed SKU names, dimensions and prices are facts; retailer catalogue compilations, copy and product photos are protected. | Replace scraped snapshots with authorized affiliate/retailer APIs or written feed agreements; restrict public copy to normalized objective tables. |
| `oem_brand_or_support` | 225 | `sony.co.in` (18), `in.store.asus.com` (13), `jbl.com` (13), `in.canon` (11), `razer.com` (11), `asus.com` (9), `samsung.com` (8) | Objective measurements (RAM, storage, ports, weight, RMS) come from public OEM specs; marketing text, diagrams and brand-store media remain proprietary. | Document brand-by-brand factual table separation review (`output_licence` & `redistribution`) + official press/media kit clearance for imagery. |
| `independent_or_editorial_review` | 7 | `rtings.com` (5) | Laboratory scores, methodology prose and quotes are copyrighted editorial work and remain excluded (`rating=None`, `evaluations={}`). | Formal licensing agreement before surfacing third-party evaluation scores; not needed for pure objective-spec matching. |

### Defensible Phased Release Path (Zero Automatic Activation)

- **Quarantined (`7` products):** Remain blocked from diagnostic recommendations and public release until underlying price/battery/hardware-revision conflicts resolve (`TW-IN-SMA-D2029B69`, `TW-IN-MON-BBB325FA`, `TW-IN-SPE-DB6A9AF3`, `TW-IN-SPE-13ACCE9F`, `TW-IN-SPE-BE4473D2`, `TW-IN-TAB-4D88AEC8`, `TW-IN-GAM-822FE066`).
- **Listing-reviewed (`190` products, `ambiguous` retail identity):** Require multi-source OEM/MPN cross-check before clearing for public catalogue pages.
- **Wave 1 Public Browsing & Comparison Candidates (`48` products):** Cross-checked configuration (`configuration_cross_checked`), `100%` required specs complete, non-quarantined. Eligible for public browsing and objective spec comparison once source-reuse sign-off covers factual spec extraction (and exact-variant MPN/GTIN is verified before making retail SKU claims).
- **Wave 1 Specification-Driven Recommendation Candidates (`28` of the `48`):** Also meet `>= 0.50` weighted objective evidence coverage across primary diagnostic scenarios (`recommend_diagnostic_products`), enabling honest spec-first shortlists without fabricated benchmarks or guaranteed prices.

## 3. PostgreSQL Schema Fit, Idempotency & Rollback Readiness

- **Zero schema migrations required (`schema_changes_required = 0`):**
  - `external_catalogue.py` conditionally records `market_observation` (`original_product_id`, `retailer_sku`, `price`, `price_type`, `mrp_inr`, `price_observation_date`, `price_source_id`, `price_retailer`, `price_url`, `price_conditionality`, `price_evidence_tier`, `availability`, `availability_checked`) in `candidate.snapshot` (`ingestion_runs.summary_json` JSONB), and `backend/db/external_ingestion.py` persists it in `ProductVariant.migration_meta["external_catalogue"]["market_observation"]` JSONB.
  - Because `product_variants.reference_price_type` only permits `('demo_reference', 'importer_estimate', 'official_mrp', 'unverified_list')` and `retailer_offers` enforces non-empty live `match_evidence`, seller identity and freshness timestamps, keeping research price observations in JSONB avoids polluting live offer tables and avoids an unnecessary Alembic migration.
- **Existing Step 6K/6L safeguards reused:**
  - Reserved deterministic `ext6k-<sha256>` IDs (`0` collisions against all `126` demo variants verified in SQLite ORM testing), `is_active_in_catalog=False`, `data_origin='external'`, `pg_advisory_xact_lock`, least-privilege `techwisee_ingest` staging (`SELECT/INSERT/UPDATE`), and `PostgreSQLProductRepository` read isolation (`126` demo rows returned; `0` staged external rows exposed via `/api/products`, `/api/search`, `/api/compare`, `/api/recommend`).
  - Re-running `--stage` is idempotent (`unchanged = 240`).
  - `preview_external_rollback` / `rollback_external_catalogue` (migrator role only) reverses unactivated external batches cleanly (`FieldProvenance` -> `QuarantineRecord` -> `ProductVariant` -> unreferenced `external-family-%` `ProductFamily` -> unreferenced `external-%` `Brand`), preserving all `126` demo records and retaining `IngestionRun` rows marked `rolled_back`.

## 4. Price Freshness, Availability & Image Strategy

- **Pricing & availability tiers:** Retain explicit separation across `verified_current_offer` (live API/feed checked within `budget_policy` TTL — currently `0` products), `recent_recorded_offer` (`132` research offers timestamped `2026-12-08..10`), `historical_observed_price` (older than staleness window), `official_mrp` (`24` MRP-only + `44` companion/withheld MRPs), `conditional_offer` (`bank_card`/coupon excluded from unconditional budget match), `missing` (`84` unpriced), `listing_only` (`151`), `in_stock` (`75`, unverified checkout), and `out_of_stock` (`14`). Sustainable live pricing requires authorized affiliate/marketplace APIs (Amazon Creators/PA-API, Flipkart Affiliate API, direct Croma/brand partner feeds) or scheduled signed retailer feeds—never headless scraping or CAPTCHA/bot bypass.
- **Photography (`1` active local photo, `239` category placeholders):** `TW-IN-MIC-DC066F10` (`Shure SM58-LC`, Wikimedia `CC BY-SA 4.0` by `Autom`, SHA-256 verified) renders locally with credit/license caption via `/api/preview/photo/...`. Variant mismatches (Obsidian Pixel 9a vs Peony, Astral Trail OnePlus 13R vs Nebula Noir, Jetblack S25 Ultra vs unverified Silverblue, Pale Gray MX Master 3S vs dark Graphite, rear-view Z5, body-only Z8 with mounted lens, unconfirmed R50 kit lens / Xbox cable bundle, quarantined DualSense) and `178` proprietary retailer photos remain blocked. Scale acquisition path: official OEM PR/media kits with written web license or partner feed image URLs under explicit CDN/display terms, always decoupled from spec validity.

## 5. Approval-Gated Live Verification Runbook (`techwisee_test` Only — NOT Executed)

> [!CAUTION]
> Execute ONLY against verified disposable `techwisee_test` after explicit user approval. Never target production or development `techwisee`. Set `TECHWISEE_TEST_DATABASE_URL`, `TECHWISEE_INGESTION_DATABASE_URL` (`techwisee_ingest`), `TECHWISEE_MIGRATION_DATABASE_URL` (`techwisee_migrator`), and `TECHWISEE_DATABASE_URL` (`techwisee_app_ro`) outside Git.

1. **Identity, role & pre-ingestion fingerprint check (0 writes):**
   ```powershell
   $env:PYTHONPATH = "C:\Projects learning spectro\techwisee\.venv\step6-verified-deps;C:\Projects learning spectro\techwisee"
   $env:FLASK_SKIP_DOTENV = "1"
   python -B -m backend.demo_migration.cli verify --target-db techwisee_test --database-url-env TECHWISEE_MIGRATION_DATABASE_URL
   python -B -m backend.normalization.external_ingestion_cli --public-beta backend/data/pilot/public-beta-integration --rollback-preview --target-db techwisee_test
   ```
2. **Offline dry-run check -> Transactional staging & idempotent re-run (`techwisee_ingest`):**
   ```powershell
   python -B -m backend.normalization.external_ingestion_cli --public-beta backend/data/pilot/public-beta-integration
   python -B -m backend.normalization.external_ingestion_cli --public-beta backend/data/pilot/public-beta-integration --stage --target-db techwisee_test
   # Repeat immediately -> expect inserted=0, updated=0, unchanged=240:
   python -B -m backend.normalization.external_ingestion_cli --public-beta backend/data/pilot/public-beta-integration --stage --target-db techwisee_test
   ```
3. **Staged count, API isolation (`techwisee_app_ro` must read only 126 demo rows), and activation refusal check:**
   ```powershell
   python -B -c "import os; os.environ['TECHWISEE_STORAGE_BACKEND']='postgres'; from app import create_app; c=create_app().test_client(); print(c.get('/api/health').get_json(), len(c.get('/api/products').get_json()['products']))"
   python -B -m backend.normalization.external_ingestion_cli --public-beta backend/data/pilot/public-beta-integration --activate --target-db techwisee_test
   ```
4. **Rollback preview, dependency-safe rollback (`techwisee_migrator`), and post-rollback demo verification:**
   ```powershell
   python -B -m backend.normalization.external_ingestion_cli --public-beta backend/data/pilot/public-beta-integration --rollback-preview --target-db techwisee_test
   python -B -m backend.normalization.external_ingestion_cli --public-beta backend/data/pilot/public-beta-integration --rollback --confirm-rollback --target-db techwisee_test
   python -B -m backend.demo_migration.cli verify --target-db techwisee_test --database-url-env TECHWISEE_MIGRATION_DATABASE_URL
   ```

## 6. Step 8F.2 Capability-Based Publication & `real_only` Runtime Verification (`techwisee_test` Only — NOT Executed)

Step 8F.2 implements Approach B capability separation inside existing `ProductVariant.migration_meta["external_catalogue"]` (`capability_version="step8f2_cap_v1"`) with zero schema migrations:

- **Factual listing capabilities (`search_and_discovery`, `product_detail`, `objective_specifications`, `specification_comparison`):** Require `verified_configuration` (or verified `mpn` configuration proof without requiring `gtin`), Indian market evidence (`IN`), zero quarantine, complete category required specs, and cleared `factual_spec_citation` + `first_party_catalog_display` permissions. Independent of `third_party_redistribution`, live prices, retailer offers, photos, and editorial evaluations.
- **Recommendation capabilities (`personalized_recommendations` vs `verified_budget_recommendations`):** Specification-only recommendations require cleared listing + `personalized_recommendations` + `MIN_EXTERNAL_EVIDENCE_COVERAGE >= 0.50` (only when no budget limit applies). Budget-constrained recommendations require `verified_budget_recommendations` + fresh exact-variant `RetailerOffer` (`<= 7` days).
- **Commercial, media & editorial gates:** `verified_current_prices`, `retailer_offer_matching`, `retailer_purchase_links`, `historical_price_display`, `price_movement_tracking`, `product_image`, `editorial_evaluations`, and `third_party_redistribution` fail closed until their own evidence and source permissions are cleared and unexpired.
- **Explicit `real_only` production catalogue mode:** Opt-in via `TECHWISEE_CATALOGUE_MODE=real_only` (`default` remains unchanged for the `126`-product demo catalogue). Never mixes demo rows or falls back to demo/preview data when empty.
- **Approval-gated live capability test (`techwisee_test` only):**
  ```powershell
  $env:PYTHONPATH = "C:\Projects learning spectro\techwisee\.venv\step6-verified-deps;C:\Projects learning spectro\techwisee;C:\Projects learning spectro\techwisee\tests"
  $env:FLASK_SKIP_DOTENV = "1"
  python -B -X techwisee_postgres_tests=live -m unittest tests/test_postgres_step8f2_capability_gates.py -v
  ```
