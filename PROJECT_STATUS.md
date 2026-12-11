# TechWisee project status

## Completed milestones

| Milestone | Status |
| --- | --- |
| Phase 2.1a–b | Product trust and variant quarantine, category schemas, and workbook normalization committed. |
| Phase 2.1c–d | Canonical demo catalog, structured evaluations, and capability-aware weighted utility recommender committed. The catalog has 12 categories and 126 products. |
| Phase 2.2 Step 3 | Typed repository interfaces, memory adapters, and dependency injection committed in `171c15d`. |
| Phase 2.2 Step 4B | PostgreSQL 17 schema, Alembic migration, roles, read repositories, and integration coverage committed in `52d673473cbe3219e01ea3de977b707c07b0edad`. |
| Phase 2.2 Step 4C | Transactional demo migration, seed integrity, and final live PostgreSQL verification complete. |
| Step 5A | Comprehensive backend parity and deterministic ordering complete and verified on PostgreSQL 17.12. |
| Step 5B | Performance optimization and scalability verification complete at 126, 3,000, and 10,000 variants. The final suite passed 148 of 148 tests. |
| Step 6A | Retired the pricing dashboards and related UI controls. Verified with 122 offline tests and desktop and mobile browser smoke checks. |
| Step 6B | Completed a bounded source feasibility review. Manufacturer evidence is the proposed basis for Indian retail identity. |
| Step 6C | Local-only multi-source intake and sparse external catalogue compatibility verified with 133 offline tests. |

## Step 4C checkpoint

- The checkpoint builds on Step 4B commit `52d673473cbe3219e01ea3de977b707c07b0edad` and includes the Step 4C migration package, test safeguards, regression coverage, and project documentation.
- Step 4C uses seed version `step4c_demo_seed_v1`. The code builds a deterministic manifest from canonical data, preserves product IDs and catalog order, and implements locked transactional seeding, idempotent reapply, read-only verification and rollback preview, and seed-specific rollback with audit retention.
- Memory remains the default backend. The development seed passed read-only verification, and the Step 4C full suite passed 136 tests.

## Interrupted corrections

- The latest pre-onboarding edits by file modification time were to [README.md](README.md) and [.gitignore](.gitignore). The README adds Step 4C seed counts, command and role guidance, test instructions, and the brand-ordering caveat. The ignore rules cover the local `Book.xlsx` and generated pilot outputs. Both pilot artifacts are present.
- The migration package and the two Step 4C test files have earlier modification times. The Step 4B commit has none of these files, so their individual edits cannot be attributed to the interrupted session from the available Git history.
- The brand ordering difference identified during onboarding was resolved in Step 5A.

## Step 4C database test safety

- Step 4B and Step 4C require `TECHWISEE_TEST_DATABASE_URL` to identify the exact `techwisee_test` database on a direct PostgreSQL TCP endpoint with the migrator role. An unset URL skips the class. Invalid or unreachable configured targets fail setup, and the legacy reset override has no effect. The README documents these guards and the focused offline commands.
- Step 4C also checks the runtime and ingestion role endpoints against the migrator endpoint and connects those roles only to `techwisee_test`. A read-only identity query checks the database name, login and effective roles, server address and port, server start time, and database OID before setup can write. Guarded engines recheck identity on checkout, including Step 4C pipeline and worker connections. Alembic uses an already guarded connection.
- Live verification confirmed the same PostgreSQL server and disposable database across all three roles, separate development and test database identities, guarded Alembic checkout, and restored role grants. Continue to verify the configured disposable target before each live run.

## Step 4C CLI and rollback corrections

- The demo migration CLI reports configuration, connection, and SQL failures as sanitized JSON on stderr with exit code `1`. Completed checks that report conflicts, discrepancies, or rollback blockers retain exit code `2` and their stdout report. New failure audit records omit driver exception details.
- Both rollback selectors require a run of type `demo_seed` with status `completed` or `completed_with_warnings` and a demo source. The shared check applies to preview and rollback.
- Earlier offline runs covered CLI error handling and rollback selection. Final live checks exercised both through the CLI against the disposable database.

## Step 4C seed integrity and shared retailers

- Dry-run and apply now verify an existing seed's mapped fields and ingestion lineage before reporting `already_seeded`. Verification checks both run IDs on variants and all five child record types, along with source linkage, evaluation activation, offer archival and scope, quarantine links, and provenance supersession. Drift blocks apply before any writes.
- Shared retailer checks allow domain and integration metadata enrichment. Slug, display name, country, and currency still have to match the retailer's seed identity.
- The focused offline runs passed 8 integrity regressions and 12 existing Step 4C tests. The regressions confirmed the original product ID and manifest checksums. Neither PostgreSQL database was contacted or modified.

## Step 4C rollback dependencies, fixture independence, and smoke coverage

- Rollback checks both directions of provenance supersession before deleting rows. The same-field foreign key and per-ingestion-run uniqueness mean linked rows cannot both qualify as unchanged provenance owned by a single seed. Rollback refuses those dependencies, locks the planned provenance and parent variants before scanning dependents, and restricts their deletion to the locked IDs in one transaction. Shared-reference preservation and ingestion audit retention still apply.
- Both live suites restore least-privilege grants on the guarded migrator connection after each schema upgrade. This includes table and sequence access, and GTIN function execution. Step 4C no longer owns the only grant setup.
- Prepared live coverage for provenance dependencies and locks, post-recreation grants, and the CLI. The CLI tests check exit codes, parsed output, row-content equality after read-only commands, and write targeting on `techwisee_test`. The parity smoke tests compare canonical product data and representative API responses, explicitly validate PostgreSQL's additive metadata, and compare offer timestamps by instant.
- The six targeted offline modules passed 62 tests before the final live run. The prepared provenance, role-grant, CLI, and parity coverage passed on the disposable database during final verification.

## Final live verification

| Run on PostgreSQL 17.12 | Passed | Failures | Errors | Skips | Time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Step 4B independently | 4 | 0 | 0 | 0 | 8.209 s |
| Step 4C independently, after correcting the audit assertion | 10 | 0 | 0 | 0 | 116.317 s |
| Step 4B then Step 4C, explicit order | 14 | 0 | 0 | 0 | 103.739 s |
| Step 4C then Step 4B, explicit order | 14 | 0 | 0 | 0 | 36.829 s |
| Full `python -B -m unittest discover -s tests -v` | 136 | 0 | 0 | 0 | 34.828 s |

- The first Step 4C run passed 8 of 9 tests. Its failure-injection test expected the original exception text in the audit row. The corrected test verifies the exact sanitized audit message, the isolated audit transaction, and the original exception cause separately. Live coverage also exercises altered seed lineage, retailer enrichment, CLI exit code `2`, and an injected disconnect on a guarded test connection.
- All three effective test roles resolved to `techwisee_test` (OID 16396) on the same PostgreSQL server. Development `techwisee` had OID 16393. Schema recreation and all test mutations used the disposable target. The post-run check found zero remaining sessions on that target, confirmed the restricted role attributes, and found no schema creation access for the read-only or ingestion role.
- Read-only repeatable-read snapshots of all 12 development tables matched before and after. The combined SHA-256 was `2ed94ec2521cfc88e63966a47c1cda0f3346ee762449eac4ab316f20fe68b474`. Alembic revision `0001_initial_postgresql_schema` and the completed `step4c_demo_seed_v1` run were unchanged. The read-only development CLI verification returned `ok: true` and confirmed the manifest and product ID checksums, seed lineage, evaluation round-trip, and quarantine isolation. There were no development writes.
- `Book.xlsx` matched SHA-256 `2AE19E686326041E38174F08C9003C0D31C6B36BFFCAEB8E6B773C9948CC48E5`. The generated pilot outputs and `.env` matched their preflight fingerprints. All protected local files remain ignored and unstaged.

## Step 5A backend parity and ordering

- The test suite starts from Step 4C commit `7362577395256f20e2a5f4cc486570d86956f6e0` and seeds once through the existing guarded test infrastructure. It compared all product details, all categories, both serializers, filters, pagination, the 16 survey baselines, mandatory wireless and budget relaxation, search and comparison, price intelligence, Discoveries, and HTTP 400/404/503 behavior. Synthetic fixtures exercised Unicode names, NULL catalogue positions, equal-price and equal-score ties, and mixed-granularity history.
- PostgreSQL now orders brand display names and product ID ties with explicit `C` collation. Memory offer pages now use catalogue order. Batch offers and history retain first requested ID order, including when active and quarantined offers are mixed. Filtered history batches omit empty matches, chronological sorting handles exact dates and timestamp offsets, and opted-in quarantined points use the same currency and trust defaults. The repository availability filter excludes explicit unknown stock on both backends. This leaves the existing Price Radar presentation and recommendation scoring intact.
- Expected PostgreSQL additions include variant identity, INR currency and trust metadata, listing IDs, structured stock state, and observation granularity and provenance. Tests validate these additions before comparing payloads. Ordering is independent of database locale, while Unicode case folding outside the exercised brand names still depends on the persisted PostgreSQL normalized brand key. Eligibility for future records lacking rating, review count, or reference price needs an explicit search and Discoveries contract before external ingestion.
- The guarded Step 5A suite passed 10 tests in 8.179 s. Full discovery (`python -B -m unittest discover -s tests -v`) passed 146 tests in 36.059 s. Both had zero failures, errors, and skips. Development and test OIDs were verified separately, and the development fingerprint `2ed94ec2521cfc88e63966a47c1cda0f3346ee762449eac4ab316f20fe68b474` matched before and after across all 12 tables. The Alembic fingerprint, workbook, generated pilot outputs, and `.env` also matched.

### Preliminary performance

Local Flask test client, 126 seeded products, median of three requests after one warm-up per backend and route. SQL counts come from SQLAlchemy cursor events and exclude pool pre-ping and the raw test checkout identity query. Each PostgreSQL request used one checkout, with zero connections left checked out after each response. These measurements cover local request execution and do not establish production latency or scalability.

| Request | PostgreSQL SQL statements | Memory median (ms) | PostgreSQL median (ms) |
| --- | ---: | ---: | ---: |
| Catalogue, limit 10 | 4 | 1.29 | 16.06 |
| MacBook Air detail | 4 | 0.96 | 6.43 |
| Typo search | 7 | 27.53 | 64.05 |
| Laptop recommendations | 3 | 1.81 | 8.19 |
| Price Radar highlights | 8 | 3.44 | 18.12 |
| Discoveries | 6 | 16.58 | 50.67 |

- The typed repositories and injected read-only request session keep evaluations, offers, and history batched. The sampled query counts showed no per-product query fan-out. At the Step 5A checkpoint, search ranked a fully serialized pool and could reload its anchor category. Discoveries loaded all candidate offers and histories, and Radar issued a separate coverage count. Unfiltered listings serialized the SQL page. Ranked listings and offer-bundle pagination sliced after loading candidates.
- Existing indexes support active category listing, category/brand selection, active offers by variant, and active history by variant/date. Cross-category ordering with `C` ID ties, deep offsets, aggregate metadata, and brand/price combinations need execution plans at higher volumes before evaluating index changes.

## Step 5B performance and readiness

The completed Step 5B benchmark compared memory and PostgreSQL on 126 demo variants and synthetic workloads of 3,000 and 10,000 variants. The larger workloads included 9,000 and 30,000 offers, with up to 270,000 historical observations. The benchmark evidence records measured before-and-after results, sample sizes, workload distributions, query plans, and bounded concurrency behavior. [Benchmark methodology and findings](docs/benchmarks/step-5b.md) · [Full comparison CSV](docs/benchmarks/step-5b-comparison.csv)

Search now reuses its loaded candidate pool and caches repeated fuzzy comparisons. Discoveries enriches only eligible candidates and counts active observations in batches. PostgreSQL pages variant IDs before loading offers, and category Radar uses scoped reads. At 10,000 variants, median PostgreSQL offer paging fell from 1,846 ms to 57 ms and category Radar from 5.20 s to 0.57 s. At 3,000 variants with 270,000 historical observations, Discoveries fell from 13.46 s to 1.17 s. A global Radar coverage-count trial was withdrawn after a paired retest measured higher P95.

### Verification and readiness

| Command | Passed | Failures | Errors | Skips | Time |
| --- | ---: | ---: | ---: | ---: | ---: |
| `python -B -m unittest discover -s tests -p test_repositories_step3.py -q` | 8 | 0 | 0 | 0 | 0.387 s |
| `python -B -m unittest discover -s tests -p test_postgres_parity_step5a.py -v` | 12 | 0 | 0 | 0 | 34.583 s |
| `python -B -m unittest discover -s tests -v` | 148 | 0 | 0 | 0 | 164.417 s |

Live runs verified all three roles on `techwisee_test` (OID 16396), with `techwisee` (OID 16393) separate on the same server. Both guarded database suites ran without skips. The disposable database had zero residual synthetic records and zero other sessions after testing. Step 5A comparisons still cover all 126 IDs and both serializers, search tiers, scores and recommendations, comparison, price intelligence, Discoveries, quarantine, and additive PostgreSQL metadata. Added coverage exercises selection of complete offer bundles after paging, active history counts, search candidate reuse, eligible Discovery enrichment, and global coverage reporting on category Radar.

Read-only snapshots of all 12 development tables and Alembic matched before and after. The combined table fingerprint was `2ed94ec2521cfc88e63966a47c1cda0f3346ee762449eac4ab316f20fe68b474`. Read-only CLI verification passed for the existing seed, manifest SHA-256 `afe53383cac528faaa8383b3cc69f2bd7889108e747d7495347f9438621da4f8`, and product ID SHA-256 `81753beeb937e913b4f5278d2893e00dc377aec560589b56d1d322901ae6f850`. `Book.xlsx` retained SHA-256 `2AE19E686326041E38174F08C9003C0D31C6B36BFFCAEB8E6B773C9948CC48E5`. The three generated pilot outputs and `.env` matched their initial fingerprints. All protected files remain ignored and unstaged. Memory remains the default runtime backend.

The guarded repository and schema are ready to support a controlled Step 6 ingestion pilot after approval. The test fixture exercised 10,000 variants and 30,000 offers, including bounded paging, and a separate 3,000-variant fixture exercised 270,000 history rows. External ingestion still needs validation of source trust and lineage, deduplication and retry policy, and eligibility for unrated products or products without reference prices. The benchmark used bulk-generated synthetic rows, so it does not establish real ingestion throughput or reliability. Broad search and Discoveries still serialize the catalogue, and global Radar returned 9,800 complete cards at 10,000 variants. Establish acceptable payloads and sustained latency under representative production traffic before a wider rollout.

### Outstanding technical debt

- Bound large global Price Radar responses and measure broad search and Discoveries latency against representative catalogue data.
- Investigate whether the active evaluation queries can use the existing partial index before considering a new one.
- Measure sustained concurrency, pool wait and recovery, and concurrent read and ingestion workloads.
- Validate real-source reliability, trust and lineage, deduplication, and retries in the pilot.

## Step 6A website simplification

The main site now focuses on intelligent search, Find My Match, product details, comparison, Explore Categories, and Today's Tech Discoveries. Price Radar, Best Time to Buy, historical price visualizations, and price-alert controls were retired from the active UI. The historic bookmark opens the homepage. Labeled demo reference prices and saved favorites remain available.

The existing pricing APIs, engines, tables, and demo catalogue were preserved. All 122 offline regressions passed. A headless Edge check exercised desktop and mobile navigation, search, product details, comparison, Discoveries, and the Find My Match questionnaire. The browser made zero dedicated pricing requests, and direct memory-backed requests to all three pricing APIs returned HTTP 200. Neither database was accessed.

## Step 6B source feasibility

- TechAPI's software is MIT and its dataset and generated JSON API are CC BY-SA 4.0. The 15-laptop and 15-smartphone sample contained no GTINs or independently established exact Indian retail SKUs. Four smartphone records named India in market metadata. The review found overlapping Galaxy A57 family records and an ASUS processor conflict. The provider's verification flag and upstream citations are evidence to review. PhoneDB redistribution permission remains unresolved, and media rights are file-specific. [TechAPI dataset license](https://github.com/GetTechAPI/TechAPI/blob/main/data/LICENSE.md) · [TechAPI documentation](https://gettechapi.github.io/TechAPI/)
- CoreInfo documents public JSON and attributed citation. The scope of permission for persistent normalization and catalogue publication remains open. The review covered documentation and retrieved zero product records. [CoreInfo](https://www.coreinfos.in/) · [Terms](https://www.coreinfos.in/terms)
- Icecat remains paused after misses on the tested Indian SKUs and unresolved display and redistribution questions.

## Step 6C ingestion foundation

- The source adapter and local CLI review up to 10 laptop and smartphone records. They report normalized field states, field-level provenance, stable idempotency keys, exact and provisional identity, ambiguous records, duplicates, conflicts for quarantine, and publication blockers. Publication requires exact evidence for selected fields, cleared source rights, and any applicable share-alike output licence.
- Price, rating, review count, and evaluations stay unset in specification intake. Catalogue search and comparison support missing facts. External recommendations and relaxed previews require verified specifications and at least 50% weighted evidence coverage. That threshold is a provisional engineering heuristic and has yet to be empirically calibrated.
- The 133 offline regressions preserved all 126 demo products, all 16 recommendation baselines, and the memory backend default. The local dry run has no database or publishing operation. Transactional external ingestion remains pending.

## Step 6E configuration eligibility and pilot reassessment

- Ten saved Step 6D candidates were reassessed. Five laptops retain exact Indian retail identity. The five phones now have individually reviewed Indian configuration identity based on their regulatory model designation and OEM configuration evidence. Their retail identity remains ambiguous. The two missing laptop battery capacities and the Yoga's family-scope figure stay out of configuration-backed battery evidence.
- Capability-specific decisions cover catalogue discovery, detail, comparison, recommendations, retail listing matching, and price movement. All ten remain staged. Public display rights are unresolved for Lenovo and Google. Weighted coverage for the default questionnaire is 24% for the laptops and 8% for the phones, below the provisional 50% heuristic. The batch has no checked listing links or comparable price series. The two revised dry runs produced identical JSON, and the original Step 6D reports, workbook, and workbook outputs retained their fingerprints.
- Final verification passed all 144 offline tests, including checks for the 126 demo product IDs, 16 recommendation baselines, and suppression of battery claims when the external field state is missing. Memory remains the default backend.
- The new configuration status and key are staging metadata. PostgreSQL's `variant_identity_status` still uses its existing retail-oriented enum check. A future external mapper can keep the existing manufacturer model, MPN, GTIN, market and field provenance columns. Before activating external cards, define durable storage and read contracts for the configuration key, market review, and source-use decisions. A dedicated indexed field or a versioned metadata structure can be evaluated when transactional mapping is designed. Existing `spec_verification` and retail identity values do not encode those decisions by themselves.

## Steps 6G and 6H multi-source integration pilot

- The ingestion CLI stages cached evidence from LineageOS, Wikidata, gpu-specs and TechAPI. It retains source revisions, field citations, rights, qualified statements, and conflicting observations. Family, verified configuration, retail variant, and component matching use different evidence. Family facts and GPU subsystem measurements retain their scopes.
- The pilot processed 11 public records and five saved manufacturer records for four laptops and six phone candidates. Three staged Pixel families gained 24 objective schema slots from LineageOS, including 21 required slots. Two exact Lenovo laptops gained cited RTX 5050 Laptop GPU component data. The TechAPI record served discovery only. Five Indian configurations and four exact retail variants carried forward from reviewed evidence. Zero products cleared publication.
- Default recommendation coverage was unchanged. The three enriched Pixel families gained 7.44 percentage points in the everyday media scenario and 8.11 in the gaming scenario with a large-display preference. These are staging diagnostics. The provisional 50% threshold stays in force.
- Two offline replays were byte-identical and matched the saved report. Final adapter review added pre-request redirect validation and preserved invalid configuration fields when family observations were available. The 161 offline tests include the 126 demo IDs and 16 recommendation baselines. The memory backend remains the default. The cache and reports are ignored local artifacts. Transactional external persistence and a decision on applicable share-alike outputs remain pending.

## Step 6I objective recommendation evidence

- Steps 6G and 6H were pushed to origin/main in `218f017cecc257eccdc3b39858eef79630a85f31`.
- The offline replay covered 10 candidates, 25 prior questionnaire scenarios, 122 candidate-scenario pairs and 136 requirement outcomes. Default configuration coverage increased from 24% to 31.70% for all four laptops and from 8% to 26.70% for the Pixel 10a. The five family-stage phones retain zero configuration coverage.
- All four reviewed laptops crossed the unchanged 50% threshold for programming plus multitasking at 55.34%, up from 39.66%. No laptop passed the combined mandatory RAM, storage and screen-size probe. Phone gaming with a large-display preference reached 44.50%. No candidate cleared publication or final recommendation eligibility.
- The objective audit produced byte-identical results. The explicit offline runner passed 175 Step 6I and existing regressions and skipped all three live test classes. The demo seed fingerprint, all 126 demo IDs and 16 recommendation baselines were preserved. [Objective feature rules and audit](docs/step-6i-objective-features.md)

### Interrupted live-test run

- The previous incident report recorded Alembic fixture activity after PowerShell removed the empty test URL from the child environment. The code confirms that importing the application during discovery could reload that URL from `.env`, and the old fixture treated the URL as opt-in. The existing fixture checked the exact disposable database, effective roles and endpoint before writes and on checkout. Alembic and the Step 4C pipeline used guarded connections. The prior transcript was unavailable for independent inspection, and the local server log directory was inaccessible.
- Approved read-only checks verified all three test roles on `techwisee_test` (OID 16396). The database had no other sessions, all expected relations, the expected Alembic revision and role grants, and row counts consistent with the demo fixture, including 126 variants and one ingestion run. Fixture teardown disposes connections and patches, so a committed seed can remain. No cleanup, migration or database mutation was performed during the investigation.
- The development runtime role independently verified `techwisee` (OID 16393) and passed the canonical seed integrity comparison. The historical all-table fingerprint algorithm was unavailable, and the read-only runtime role could not read the development Alembic table. The current sorted-row JSON fingerprint across the 12 application tables is `e110439ca7e092b144a05eb13b88ecb82fcbecdd98b3663c34edb35c4697822d`. The protected workbook and normalization outputs retained their fingerprints.
- `python -B tests/run_offline.py -v` forces the memory runtime and blocks synchronous and asynchronous Psycopg connection entry points before discovery. All live fixtures require the interpreter opt-in `-X techwisee_postgres_tests=live` before reading the test URL. The existing preflight and checkout identity guards still apply.

## Steps 6J and 6K catalogue evidence

- Step 6J was published on `origin/main` in `34c4d14b7b99d857e6b3a3122f5b3e62378ef8b0`. The seven benchmark observations added zero recommendation features. [Benchmark pilot](docs/step-6j-benchmark-pilot.md)
- Step 6K maps reviewed data into inactive catalogue rows, versioned evidence snapshots and existing provenance and quarantine records. Its offline preview can represent and provisionally stage all ten saved candidates with the current schema. Five have verified configurations, four have exact retail identity, and zero can activate. The implementation awaits review and live PostgreSQL verification. [External ingestion design and readiness](docs/step-6k-external-ingestion.md)

## Step 8A real product catalogue integration and private preview

- Validated the local 240-product Indian market research package under the gitignored `backend/data/pilot/public-beta/` directory (`240` unique IDs, `20` per category across all `12` categories including `gaming`, `100%` JSON/CSV agreement, `447` source URLs, `108` recorded prices [`43` MRP, `65` `current_offer`, `132` missing], `0` publication-approved products).
- Updated camera `megapixels` schema (`backend/categories/spec_schemas.py`) from `int` to `float` (`min_val=8.0, max_val=200.0`) and added `parse_megapixels()` (`backend/normalization/parsers.py`, `backend/normalization/ingestion.py`) preserving decimal values (`24.2 MP`) and integer backward compatibility (`26 MP`). Promoted the `15` provenance-backed camera decimal measurements in-memory during conversion without altering the original files or weakening `watts_rms` (`10` missing), `polling_hz` (`7` missing), `battery_wh` (`5` missing), `weight_g` (`3` missing), or `switch_type` (`2` missing). Required spec completeness increased from `200/240` (`1,158/1,200`, `96.5%`) to `215/240` (`1,173/1,200`, `97.75%`).
- Added `backend/normalization/public_beta_adapter.py` to map the research export into Step 6K format and run `map_catalogue` / `mapping_preview` offline (`240/240` representable and privately stageable, `223` provisional staged-only, `17` with conflict/ambiguity quarantine findings, `0` rejected, `0` cleared for public activation).
- Added explicitly opted-in private local preview mode via `TECHWISEE_CATALOGUE_PREVIEW=public-beta` (`backend/repositories/provider.py`, `backend/repositories/in_memory.py`, `app.py`, and non-intrusive preview banner/price-type labeling in `static/js/`). Default mode (`126` demo products) remains unchanged, demo and real records never mix, MRP vs. observed offer vs. missing prices remain strictly distinguished, generic category placeholders are used, and no database or PostgreSQL state was touched.
- Verified recommendation behavior across all `12` categories: strict production gates exclude all `240` inactive/unverified records (`0` recommended); independently, programming laptops reach `54%` objective weighted coverage (`>= 50%`), while gaming laptops (`33%–44%`), smartphones (`16%–18%`), and the remaining 10 editorial-score-weighted categories remain below `50%` coverage without fabricating scores.
- Complete offline test suite (`python -B tests/run_offline.py -v`) passed `211` tests (`0` failures, `0` errors, `4` live PostgreSQL tests skipped).

## Step 8B specification-driven recommendation intelligence and diagnostics

- Extended deterministic objective feature extractors, constraints, and weighted suitability curves across all `12` categories (`laptops`, `smartphones`, `televisions`, `monitors`, `cameras`, `headphones`, `microphones`, `mice`, `keyboards`, `speakers`, `tablets`, `gaming`) in `backend/engine/objective_features.py`, `backend/engine/constraints.py`, and `backend/engine/utility_model.py`.
- Preserved unmeasured editorial weights (`cpu_score`, `gpu_score`, `sound_score`, `anc_score`, `sensor_score`, `autofocus_score`, `ergo_score`, `durability_score`, `clarity_score`, `typing_feel_score`, `precision_score`), conservative unknown-data penalties, and `MIN_EXTERNAL_EVIDENCE_COVERAGE = 0.50` without fabricating benchmarks, FPS, battery hours, or match percentages.
- Implemented `recommend_diagnostic_products()` (`backend/engine/recommender.py`) and local loopback memory-only endpoint `POST /api/diagnostic/recommend` (`app.py`) to inspect spec suitability, indicative compatibility against `observed_offer` / `official_mrp` prices, `confirmed_budget_eligible_count` (`0`), unknown-price records, and excluded quarantined items (`17` of `240`) while keeping production `recommend_products()` and publication gates unchanged (`0` publicly eligible records).
- Updated speaker continuous RMS wattage schema and parser (`backend/categories/spec_schemas.py`, `backend/normalization/parsers.py`, `backend/normalization/ingestion.py`, `backend/normalization/public_beta_adapter.py`) to accept valid decimals with integer backward compatibility and promoted `JBL Go 4` (`TW-IN-SPE-158B4922`, `4.2W RMS`) from verified JBL specsheet provenance in memory without altering original research files, raising complete required specs to `216/240` (`1,174/1,200`, `97.83%`).
- Updated `backend/engine/explanations.py` across all `12` categories to surface factual documented specs (including decimal RMS output), remove external `"demo"` labels, and avoid false positive budget text above budget.
- Added `tests/test_recommender_step8b.py` and updated `tests/test_public_beta_step8a.py` for Step 8B objective weights; complete offline test suite (`python -B tests/run_offline.py -v`) passed `222` tests (`0` failures, `0` errors, `4` live PostgreSQL tests skipped), preserving all `126` demo products and `16` recommendation baselines.

## Steps 8C and 8D private catalogue checkpoint

Step 8C supplied the resolved, Git-ignored research export. Step 8D reused the existing Step 8A adapter and preview, Step 8B scoring, and the loopback diagnostic endpoint. The resolved dataset is selected with `TECHWISEE_CATALOGUE_PREVIEW=public-beta-resolved` on the memory backend. The original preview uses `public-beta`. With preview disabled, normal application configuration applies.

| Raw research export | Original | Resolved |
| --- | ---: | ---: |
| Unique Indian products and category distribution | 240, 20 per category | Same 240 IDs in the same order |
| Complete required specifications | 200 / 240 | 232 / 240 |
| Required fields populated | 1,158 / 1,200 | 1,192 / 1,200 |
| Schema optional fields populated | 250 / 1,140 | 596 / 1,140 |
| Recorded unconditional offers, MRP-only records, missing selected price | 65 / 43 / 132 | 132 / 24 / 84 |
| Canonical source IDs and unique URLs | 447 | 619 |
| Quarantined products | 17 | 7 |
| Publicly active or approved | 0 | 0 |

- Polling rates rose from 13 to 17 of 20 mice. G502 X, G309, DeathAdder Essential and Basilisk V3 gained values. Superlight 2 already had 8,000 Hz, and its conflict was resolved. The three Logitech office mouse polling rates remain unknown. The fourth incomplete mouse, Orochi V2, lacks a comparable weight.
- The 346 optional fields and 34 required fields added in Step 8C account for all 380 stale field states across 166 resolved provenance-sidecar records. The sidecar's objective observations agree with the catalogue after normalizing its single-observation objects to lists. Every non-null objective value has a matching selected observation, and all audited source IDs and catalogue source URLs resolve. The workbook source tab contains 471 of 619 canonical IDs. The canonical JSON source register supplies the other 148. The CSV and workbook agree with the catalogue on checked shared values and selected prices. The additional resolved price metadata comes from JSON.
- The preview retains the M171 Grey/Black measurement at 70.5 g and adds the Sony SRS-XB100 amplifier's rated minimum of 2.0 W RMS at 4 Ω, 100 Hz–15 kHz and up to 1% THD. The speaker schema minimum is 2.0 W RMS and the mouse schema accepts fractional grams. The resolved preview has 233 complete products and 1,193/1,200 populated required fields. The earlier 15 decimal camera values and JBL Go 4's 4.2 W were already materialized in the resolved export and were not re-promoted. [Croma M171 listing](https://www.croma.com/logitech-m171-wireless-mouse-grey-/p/220756) · [Logitech technical specifications](https://support.logi.com/hc/hu/articles/360023301754-Wireless-Mouse-M171-Technical-Specifications) · [Sony reference guide filed with the FCC](https://fccid.io/m/f11cc8ba87ae42c9eff60a09ffd095d70ff22af511578e90938bc67b67d24f4b.pdf#page=1)
- Preview price labels distinguish observation, MRP, conditional offer and unavailable prices. Prices retain retailer, date, evidence tier and conditionality. There are 117 indexed retailer offers, 15 brand-store offers, 41 observed offers with a separate MRP and 3 additional companion MRPs with unverified selling-price ranges withheld. Comparison avoids savings claims from recorded prices. The offer and history repositories stay empty for both previews.
- One of ten reported open-license candidates is displayed. The unmodified Shure SM58 photograph by Autom is served locally with its CC BY-SA 4.0 credit, source and license. Shure confirms that SM58-LC is the same microphone supplied without a cable. OnePlus and Pixel show different finishes, the MX Master 3S photo is dark rather than Pale Gray, the Canon kit lens is unconfirmed, the Z5 kit lens is out of view, the body-only Z8 photo shows an attached lens, the Xbox cable bundle is unconfirmed, and the DualSense revision remains ambiguous. Wikimedia returned HTTP 429 for the Samsung original, and the exact finish could not be verified. The other 239 products use category placeholders. [Shure photograph and license](https://commons.wikimedia.org/wiki/File:Shure_SM58-1708032215.jpg) · [Shure configuration evidence](https://content-files.shure.com/KnowledgeBaseFiles/cjrhnpk380syn0189omkw3mwc/1981_20Microphone_20and_20Circuitry_20Products.pdf#page=12)

### Diagnostic replay on 2026-12-10

The Step 8C report supplied category results and budget probes but no standalone 17-case fixture. The replay uses 12 category probes including gaming at ₹70,000 and the five other documented budget probes. The audit also replays the 16 checked-in questionnaire fixtures plus the ₹70,000 case against each catalogue. Coverage is internal weighted evidence, and the threshold remains 0.50.

| Scenario | Spec hard passes | Spec suitability | Maximum coverage | Indicative price passes / spec matches | Quarantine exclusions |
| --- | ---: | ---: | ---: | ---: | ---: |
| Smartphones | 19 → 19 | 0 → 18 | .485 → .574 | — | 1 → 1 |
| Televisions | 20 → 20 | 20 → 20 | .582 → .582 | — | 0 → 0 |
| Monitors | 18 → 19 | 18 → 19 | .587 → .837 | — | 2 → 1 |
| Cameras | 19 → 20 | 0 → 20 | .361 → .501 | — | 1 → 0 |
| Headphones | 19 → 20 | 0 → 0 | .225 → .225 | — | 1 → 0 |
| Microphones | 20 → 20 | 0 → 0 | .419 → .419 | — | 0 → 0 |
| Keyboards | 19 → 20 | 0 → 0 | .438 → .438 | — | 1 → 0 |
| Mice | 17 → 20 | 10 → 16 | .508 → .508 | — | 3 → 0 |
| Speakers | 16 → 17 | 6 → 13 | .533 → .533 | — | 4 → 3 |
| Tablets | 18 → 19 | 0 → 7 | .434 → .594 | — | 2 → 1 |
| Gaming accessories | 18 → 19 | 0 → 0 | .287 → .287 | — | 2 → 1 |
| Gaming laptop ₹70,000 | 8 → 8 | 8 → 8 | .649 → .649 | 0 / 0 → 1 / 1 | 0 → 0 |
| Television ₹40,000 | 20 → 20 | 20 → 20 | .582 → .582 | 0 / 0 → 5 / 5 | 0 → 0 |
| Headphones ₹5,000 | 19 → 20 | 0 → 0 | .225 → .225 | 4 / 0 → 6 / 0 | 1 → 0 |
| Keyboard ₹5,000 | 19 → 20 | 0 → 0 | .438 → .438 | 5 / 0 → 9 / 0 | 1 → 0 |
| Mouse ₹1,000 | 17 → 20 | 10 → 16 | .508 → .508 | 0 / 0 → 2 / 1 | 3 → 0 |
| USB microphone ₹15,000 | 6 → 6 | 0 → 0 | .4904 → .4904 | 0 / 0 → 2 / 0 | 0 → 0 |

- Across both catalogues, the budget probes have zero passes for all hard constraints when verified price is required. Every scenario has zero confirmed budget matches and zero production recommendations. The resolved ₹40,000 TV lead is the Toshiba 55M550MP, and the ₹1,000 mouse lead is the Logitech G102 Lightsync. Resolved category probes above the evidence threshold include the OPPO Reno 14 5G, Sony Alpha 7R V and OnePlus Pad 3. The local report includes full ranked IDs, coverage ranges and partial evidence results.
- Removing the demanding-gaming graphics guard reproduces the old original result of Dell Inspiron 15 3530 leading two indicative matches at ₹70,000 with tolerance. With the guard, the original has zero indicative matches. The resolved HP Victus 15-fa0208TX (`8R1L9PA`, Croma SKU `275633`, Core i5-12500H, 8 GB RAM, 512 GB SSD, RTX 3050 with 4 GB VRAM) is the single indicative match. Its ₹59,990 offer was recorded on December 10 and stock was listing-only. The diagnostic applies the graphics guard before price, excludes unknown or ambiguous dedicated capability for demanding use, and permits integrated graphics for an explicitly light graphics query. [Croma configuration and GPU](https://www.croma.com/hp-victus-15-fa0208tx-intel-core-i5-12th-gen-15-6-inch-8gb-512gb-windows-11-home-ms-office-2021-nvidia-geforce-rtx-3050-full-hd-ips-display-mica-silver-8r1l9pa-/p/275633)

### Readiness and local operation

- All 240 product-level assessments are in the ignored `backend/data/pilot/step8d-audit/review.json`. Of these, 50 are marked configuration-cross-checked by the adapter, 190 have unresolved configuration review and zero have verified exact retail identity. Across the 17 primary probes, 121 distinct resolved products clear weighted evidence and their scenario's spec constraints. All 240 are available for private browsing and specification comparison. Seven quarantined products remain outside diagnostics. Zero are eligible for public browsing, comparison, recommendations or activation. Public source reuse remains unresolved for every canonical source. Release also needs configuration review, conflict resolution where applicable, and verified exact-variant price and stock for buying claims. Photograph availability is independent of specification completeness.
- Regenerate the read-only catalogue and scenario audit with `python -B tests/audit_step8d.py --output backend/data/pilot/step8d-audit/review.json`. The audit records SHA-256 for all 12 research files. They match the Step 8D preflight and both source directories remain Git-ignored.
- The full offline runner reported 230 tests, zero failures and errors, and four live PostgreSQL classes skipped. All 126 demo IDs and 16 frozen recommendation baselines passed. Loopback HTTP smoke checks covered the resolved homepage, health, diagnostic recommendation, and authorized photo. Offline JavaScript checks covered price copy and attribution. Neither PostgreSQL database was contacted, and Git HEAD remained at `c4f3acea06862407b8733420913af508d7738e59`.

```powershell
Set-Location -LiteralPath 'C:\Projects learning spectro\techwisee'
$env:PYTHONPATH = Join-Path $PWD '.venv/step6-verified-deps'
$env:TECHWISEE_STORAGE_BACKEND = 'memory'
$env:TECHWISEE_CATALOGUE_PREVIEW = 'public-beta-resolved'
$env:FLASK_SKIP_DOTENV = '1'
python -B -m flask --app app run --host 127.0.0.1 --port 5000
```

## Step 8E data integrity, publication readiness and PostgreSQL preparation

- Built the derived, Git-ignored integration package in `backend/data/pilot/public-beta-integration/` via `backend/normalization/public_beta_integration.py` without touching the original `public-beta/` (`5` files) or `public-beta-resolved/` (`7` files) exports.
- Reconciled all `380` stale provenance-sidecar field states across `166` products plus `TW-IN-SPE-9F7CC6E2` (`watts_rms: missing -> present`, total `381` states), materialized `TW-IN-MIC-136C4761` (`70.5 g`) and `TW-IN-SPE-9F7CC6E2` (`2.0 W` minimum RMS at 4 ohms, 100 Hz-15 kHz, <= 1% THD with explicit measurement qualifier), raising integration completeness to `233/240` (`1,193/1,200`, `99.42%`) with `0` sidecar mismatches and `0` CSV/workbook parity mismatches.
- Repaired `techwisee_catalogue.xlsx` `Source evidence` (`sheet15.xml` + hyperlinks) by adding all `148` previously omitted canonical source IDs across `153` rows (`619/619` canonical sources listed, `0` omitted, `0` unknown), alongside updated `Dashboard`, `Master`, `Mice`, and `Speakers` summary cells and a `531`-entry `catalogue_changelog.csv`.
- Grouped all `619` canonical sources (`78` publishers, all `reuse_status="unresolved"`) into `indian_retailer_listing` (`387`), `oem_brand_or_support` (`225`), and `independent_or_editorial_review` (`7`), identifying `48` cross-checked non-quarantined public browsing/comparison candidates and `28` first-wave specification recommendation candidates pending source-reuse clearance (`0` products publicly activated).
- Reused Step 6K/6L external ingestion (`backend/normalization/external_catalogue.py`, `backend/normalization/external_ingestion_cli.py`, `backend/db/external_ingestion.py`) with `0` schema migrations required: `market_observation` JSONB preserves retailer, observed price, MRP, observation date, conditionality, evidence tier, and availability; dry-run stages `240/240` (`233` provisional, `7` quarantined, `0` public activation); SQLite ORM verification passed clean transactional staging on top of `126` demo records (`0` collisions, `240` inserted, `240` unchanged on idempotent reapply, `0` external records leaked via `PostgreSQLProductRepository` / public APIs, dependency-safe external rollback restoring exact `126` demo variants). [Release preparation & live verification runbook](docs/step-8e-release-preparation.md)

## Step 8E.2 approval-gated live PostgreSQL verification

- Verified safety preflight and baseline strictly against disposable `techwisee_test` (`OID 16396`, PostgreSQL `17.12`, Alembic `0001_initial_postgresql_schema`, `127.0.0.1:5432`) across `techwisee_migrator`, `techwisee_app_ro`, and `techwisee_ingest` with `FLASK_SKIP_DOTENV=1` and process-scoped `techwisee_test` URLs so `.env` could not restore development `techwisee`. Development `techwisee` was never contacted.
- Pre-ingestion baseline verified `126` demo variants (`product_ids_sha256` `81753beeb937e913b4f5278d2893e00dc377aec560589b56d1d322901ae6f850`, `demo_manifest_sha256` `afe53383cac528faaa8383b3cc69f2bd7889108e747d7495347f9438621da4f8`), `0` external variants, `1` `demo_seed` run, and canonical 12-table SHA-256 `00d34d86b45dd3ab5538d768fbc0bc001ad88a4416666d372d9ba9c08669a07a`.
- Transactional CLI staging (`--public-beta backend/data/pilot/public-beta-integration --stage --target-db techwisee_test`) inserted `240` inactive external variants (`ingestion_runs` IDs `14..253`), `737` `FieldProvenance` rows, `7` `QuarantineRecord` rows, `240` `external-family-%` families, `19` `external-%` brands, and `548` `external-source:*` sources (`0` demo collisions, `0` `retailer_offers`/`price_observations`/`product_evaluations` created, exact decimal specs and `market_observation` JSONB preserved for `132` `current_offer`, `24` `MRP`, and `84` `missing` records). Immediate CLI reapply returned `inserted=0, updated=0, activated=0, unchanged=240` with identical 12-table SHA-256 `c70038da4909f13ed197d7a3899346d3bc8d3ac1bc624288c73e6c8a9660f10d`.
- Read-only `techwisee_app_ro` Flask isolation confirmed `126` demo products on `/api/health`, `/api/products`, `/api/categories/*`, `/api/search`, `/api/discoveries`, and `/api/recommend`, returned HTTP `404`/`400` on direct staged external IDs, returned HTTP `403` on `/api/diagnostic/recommend`, and blocked `TECHWISEE_CATALOGUE_PREVIEW` in PostgreSQL mode. Activation refused via CLI `--activate` (exit code `2`) and `write_catalogue(..., mode="activate")` (`ExternalIngestionError`), leaving `0` active external rows.
- Dependency-safe CLI rollback (`--rollback --confirm-rollback --target-db techwisee_test`) removed all `240` external variants, `737` `FieldProvenance`, `7` `QuarantineRecord`, `240` families, and `19` external brands, restored exact baseline counts across all 10 business tables (`demo_seed` verified `ok: true`), and retained `240` `rolled_back` `catalog_sync` runs plus `548` referenced `external-source:*` rows (`data_sources`) and advanced sequences. Fixed `backend/db/external_ingestion.py` so re-staging the same package revision after a `rolled_back` audit run allocates a `:r<N>` run key rather than colliding on the retained audit `run_key`.
- Resolved the remaining Step 6L live regression in `tests/test_postgres_external_ingestion_step6l.py` (`test_approved_products_use_public_repositories_and_questionnaire_gates`): Step 8A/8B added `battery_wh` weight allocation (`0.45 * 0.16 = 0.072`), raising the required-only `sparse` laptop fixture from `0.482` to `0.554` under bare `{"usage": "programming"}` while keeping `strong` at `0.684`. Updated the test scenario to `{"usage": "programming", "priority": "portability"}` (`strong: 0.6867 >= 0.50`, `sparse: 0.4617 < 0.50`) and retained/expanded assertions for unapproved rich products, hard-constraint failures, and missing-data penalties without weakening recommendation gates or weights.
- Verified restaging after rollback (`:r2` revision keys, idempotency, refusal to activate on `rolled_back` runs, targeted rollback of only `:r2` runs) in `tests/test_step8e_integration.py` and strengthened `tests/test_postgres_step8e2_integration.py` with matching pre-staging and post-rollback 10-table business-data SHA-256 fingerprints (`6e41f5223576d918b95f4896e8f6664fe07b2eeac67827deeac9c53c401ec06a`, excluding retained `ingestion_runs` and `data_sources` audit rows).
- Combined live suites on `techwisee_test` passed `9/9` (`tests/test_postgres_external_ingestion_step6l.py`: `7/7`, `tests/test_postgres_step8e2_integration.py`: `2/2`, `0` failures, `0` errors) with unchanged before/after 12-table SHA-256 `a89e16fa144d30c558c9306c70763338c6c6078f45314a5c94226f612949fe83`. Complete offline suite (`python -B tests/run_offline.py -v`) after Step 8E.2 closure + clean-clone compatibility updates ran `240` tests (`235` passed, `5` live PostgreSQL classes skipped, `0` failures, `0` errors), preserving all `126` demo IDs, `16` recommendation baselines, and all original/resolved research checksums.

## Phase 2.5 Git checkpoint and clean-clone verification

- Separated dataset-independent unit checks from optional private-research dataset classes across `tests/test_public_beta_step8a.py`, `tests/test_recommender_step8b.py`, `tests/test_public_beta_step8d.py`, `tests/test_step8e_integration.py`, and `tests/test_postgres_step8e2_integration.py`, skipping only when an optional `backend/data/pilot/public-beta*` directory is completely absent while failing clearly if present and incomplete or corrupted.
- Verified an isolated clean-clone simulation without `.env` or `backend/data/pilot/` passed `211` offline tests (`202` passed, `9` explicitly skipped for live PostgreSQL / absent private datasets, `0` failures, `0` errors), reproduced the `126`-product demo catalogue and `8` programming laptop recommendations, and failed clearly when a partial/corrupted dataset file was injected.
- Verified `.env`, `.venv/`, `.vscode/`, `__pycache__/`, and `backend/data/pilot/` remain ignored and untracked, while `backend/data/preview_images/TW-IN-MIC-DC066F10.jpg` (`CC BY-SA 4.0`, `Autom`, SHA-256 `5392f865bd4d8fec4611e2fe7094e75905c4dce07a9803138ef30a0c089df3bb`) and its attribution `manifest.json` remain gated behind private preview mode.
- **Remaining deployment blockers:** `619/619` canonical sources retain `reuse_status="unresolved"`; `190` products remain `configuration_status="unresolved"` (`0` verified Indian retail SKUs); `7` products remain quarantined (`7` missing required spec slots); and `0` live verified `retailer_offers` exist (`132` research offers and `24` MRPs remain `market_observation` JSONB snapshots). Development `techwisee` staging remains gated on separate approval.
