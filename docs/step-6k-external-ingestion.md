# Step 6K controlled external catalogue ingestion

The command defaults to a local mapping preview. It accepts a reviewed source manifest or replays an existing multi-source fusion plan and cache. A preview performs no retrieval or database access. The catalogue continues to use memory storage by default.

```powershell
python -B -m backend.normalization.external_ingestion_cli backend/data/pilot/multi-source-integration/plan.json --cache backend/data/pilot/multi-source-integration/cache-final.json
```

An authorized write requires `--stage` or `--activate` and `--target-db` with the exact target name configured by `TECHWISEE_INGESTION_DATABASE_URL`. The writer verifies the effective database and ingestion login, uses the existing schema checks, and shares the demo writer's transaction lock. A failed candidate rolls back the whole batch. The CLI reports validation, collision, and database failures without printing connection strings or driver diagnostics.

## Persistence contract

| Existing storage | Step 6K data |
| --- | --- |
| `categories`, `brands`, `product_families` | Reuse existing matching rows without edits. Create missing rows using the category registry and deterministic external keys. A family-derived label may identify a private provisional row. |
| `product_variants` | Use a reserved, deterministic ID derived from the selected source record. Store only configuration-bound objective facts in the catalogue projection. Keep missing values and unconfirmed retail identity explicit. Store latest review identity and visibility under the versioned `migration_meta.external_catalogue` object. |
| `data_sources` and `ingestion_runs` | Keep an internal source identity and an immutable snapshot per reviewed staging revision. Store complete field provenance, source revisions, permissions, configuration status and key, Indian-market evidence, alternatives, and capability decisions in `summary_json`. Activation has a separate audit row. |
| `field_provenance` | Index the current verified configuration observations with the existing field and source links. Record supersession when a revision changes or withdraws a current observation. Keep the full citations, scope, attribution, and competing observations in the corresponding immutable snapshot. |
| `quarantine_records` | Record conflicts under the existing `spec_conflict` scope. An open conflict blocks activation until resolved through a separately reviewed process. |

No migration, new table, column, role or enum value is required. An unresolved retail identity stays `ambiguous` or `provisional_spec_match`. Family and component specifications stay in the private evidence snapshot. The writer creates zero price, rating, evaluation, offer, history, or benchmark rows.

The staging key combines the source record and a digest of the checked evidence and permissions. A retrieval-time change alone leaves the key unchanged. Replaying a completed revision leaves rows and visibility in place. A new revision replaces its owned catalogue projection, preserves prior evidence, and puts that candidate back into staging. Conflicting GTINs, MPNs, model or configuration identities, unknown ownership, and attempts to reuse a source record for a different verified configuration stop the batch. The writer has no external record deletion or demo rollback path.

## Visibility and recommendation eligibility

`--activate` requires the latest stored, eligible revision. It checks Indian configuration evidence, publication and API redistribution rights, required specification evidence, and outstanding quarantine. The public repository requires both the existing active flag and the versioned approval decision for Step 6K IDs. It suppresses private staging metadata and exposes attribution for the fields approved in the public projection. Older catalogue rows retain their existing read contract.

Search, comparison, recommendations and Discoveries share that product repository boundary. Active catalogue visibility still leaves recommendation eligibility to the existing questionnaire, mandatory constraints, and 50% evidence threshold. Discovery selection continues to depend on appropriate evidence for each bucket, including price or review evidence where required.

## Saved pilot preview

All ten candidates can be represented in controlled internal staging under the saved local storage and normalization decisions. Zero require a schema change. None is approved for activation. The preview applies the stored rights decisions and does not check the database for target-specific collisions.

| Candidates | Configuration | Retail identity in storage | Activation blockers |
| --- | --- | --- | --- |
| ThinkPad E14 Gen 8, LOQ 15AHP10, Legion 5 15AHP10, Yoga Slim 7i Ultra Gen 11 | Four verified Indian configurations | Verified exact variant | Lenovo public display permission is pending. Two configurations lack checked battery capacity. |
| Pixel 10a | Verified Indian configuration | Provisional specification match | Google public display permission is pending. The stricter persistence projection excludes family-scoped specifications, leaving required configuration facts missing. |
| Pixel 8, Pixel 8a, Pixel 9, Pixel 9a, OnePlus 12 | Five family-stage candidates | Ambiguous | Verified Indian configuration and required configuration facts are missing. Applicable share-alike output requirements and field-level rights still need review. |

The ignored `backend/data/pilot/external-ingestion/preview.json` records the individual decisions. Two offline previews were identical. This assessment made no PostgreSQL connections and activated no real candidates.

The complete offline suite passed 201 tests, including 12 Step 6K regressions, and skipped three live fixture classes. Synthetic transactions use the production ORM with SQLite equivalents for PostgreSQL-specific constraints. The tests cover rollback, idempotency, collision protection, provenance supersession, source rights, activation checks, and normal public API routes. All 126 demo IDs and 16 recommendation baselines passed. PostgreSQL execution remains unverified.
