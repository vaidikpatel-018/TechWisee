# TechWisee project status

## Completed milestones

| Milestone | Status |
| --- | --- |
| Phase 2.1a–b | Product trust and variant quarantine, category schemas, and workbook normalization committed. |
| Phase 2.1c–d | Canonical demo catalog, structured evaluations, and capability-aware weighted utility recommender committed. The catalog has 12 categories and 126 products. |
| Phase 2.2 Step 3 | Typed repository interfaces, memory adapters, and dependency injection committed in `171c15d`. |
| Phase 2.2 Step 4B | PostgreSQL 17 schema, Alembic migration, roles, read repositories, and integration coverage committed in `52d673473cbe3219e01ea3de977b707c07b0edad`. |
| Phase 2.2 Step 4C | Transactional demo migration, seed integrity, and final live PostgreSQL verification complete. |

## Step 4C checkpoint

- The checkpoint builds on Step 4B commit `52d673473cbe3219e01ea3de977b707c07b0edad` and includes the Step 4C migration package, test safeguards, regression coverage, and project documentation.
- Step 4C uses seed version `step4c_demo_seed_v1`. The code builds a deterministic manifest from canonical data, preserves product IDs and catalog order, and implements locked transactional seeding, idempotent reapply, read-only verification and rollback preview, and seed-specific rollback with audit retention.
- Memory remains the default backend. The development seed passed read-only verification, and the current complete suite passed 136 tests.

## Interrupted corrections

- The latest pre-onboarding edits by file modification time were to [README.md](README.md) and [.gitignore](.gitignore). The README adds Step 4C seed counts, command and role guidance, test instructions, and the brand-ordering caveat. The ignore rules cover the local `Book.xlsx` and generated pilot outputs. Both pilot artifacts are present.
- The migration package and the two Step 4C test files have earlier modification times. The Step 4B commit has none of these files, so their individual edits cannot be attributed to the interrupted session from the available Git history.
- A backend parity item is already visible in source. Memory sorts brand names with Python, and PostgreSQL orders them using database collation. Review whether the order matters to the API in Step 5.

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

## Next checkpoint

Step 5 covers comprehensive memory and PostgreSQL parity, ordering and collation behavior, and performance verification. Step 4C completed representative live smoke coverage.
