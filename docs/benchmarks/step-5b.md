# Step 5B benchmark evidence

The [comparison CSV](step-5b-comparison.csv) preserves 78 measured operation and backend comparisons across the three catalogue sizes. It includes latency, SQL statements, connection checkouts, returned objects, and response bytes. Blank response-byte fields belong to direct repository calls. The percentage column is calculated from measured medians. Global Radar rows carry the `withdrawn_global_radar_trial` label because the final code retains the baseline coverage query. Raw plans and machine-local reports are excluded.

## Workloads and method

The baseline used the Step 5A parity implementation before Step 5B optimization, based on checkpoint `7362577395256f20e2a5f4cc486570d86956f6e0`. Both runs used PostgreSQL 17.12 and Python 3.13.2 on Windows 11, an Intel Core i5-12450H with 12 logical CPUs, and 7.71 GiB RAM. The same 13 operations per size and backend covered catalogue pages, category/brand/price filtering, detail, exact and partial search, recommendations, comparison, global and category Radar, price timing, Discoveries, and a direct repository offer page. Each scenario had two warm-ups and seven measured repeats. P95 is the nearest-ranked sample and equals the maximum at this sample size.

The driver measures local Flask test-client execution, including response serialization and client JSON decoding. The direct offer page measures the repository call. SQL counts exclude pool pre-ping and raw guarded checkout identity queries. Every sampled PostgreSQL operation used one checkout. JSON reports contain minimum, median, P95, maximum, statement and checkout counts, returned counts, response bytes, fixture setup times, process RSS on Windows, and selected query plans. SQL and checkouts are zero for memory. Returned counts and response sizes matched before and after for every case within each backend.

| Variants | Categories | Evaluations | Offers | Observations | Quarantine records |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 126 demo | 12 | 444 | 82 | 144 | 3 |
| 3,000 synthetic | 12 | 10,500 | 9,000 | 270,000 | 120 |
| 10,000 synthetic | 12 | 35,000 | 30,000 | 60,000 | 400 |

Synthetic fixtures use seed `50502`, 19 synthetic brands, three offers per variant, and category-specific specification and evaluation templates, with varied prices and availability. The two synthetic configurations use 30 and two observations per offer, respectively. Every 50th variant has separate offer and history quarantine entries. Offer availability cycles through in stock, limited stock, out of stock, and unknown. Production data, the demo seed, and existing migrations stay separate. At 3,000 variants the benchmark process reached 1,258 MiB peak working set before optimization and 355 MiB after, with about 312 MiB after fixture setup in both runs. These whole-process measurements include the in-memory fixture and cannot be used as per-request or server memory estimates.

```powershell
$report = Join-Path $env:TEMP "techwisee-step5b.json"
python -B tests/benchmark_step5b.py --sizes 126 3000 10000 --samples 7 --warmups 2 --concurrency-size 3000 --output $report
```

Run the driver separately from live tests. It validates all three test roles, checks development separation with a read-only transaction, uses guarded Alembic and repository connections, refreshes statistics on synthetic tables, and clears the disposable catalogue on exit.

The driver reproduces the workloads and measurement method against the checked-out code. The historical Step 5A baseline was measured from a working tree before the performance changes and has no standalone commit. Use the preserved comparison for those historical values.

## Performance changes

- Search prepares the query once, caches repeated fuzzy comparisons within the request, and reuses already-loaded catalogue records for category peers. The broad candidate pool, ranking, and search tiers remain intact.
- Discoveries fetches price enrichment only for selected cards and eligible exploration candidates. Both built-in repositories can count active history points in a batch. Injected repositories that expose the prior batch interface can still supply histories.
- PostgreSQL filters, orders, and pages eligible variant IDs before fetching complete offer bundles. Requested ID order, product ordering, availability filters, and quarantine rules are covered by parity tests.
- Radar scopes offer and product loads to a valid category while preserving global coverage. The global coverage query is retained.

PostgreSQL times are in milliseconds. Positive median change indicates a faster measured median.

| Operation | Variants | Median before → after | P95 before → after | SQL before → after | Median change |
| --- | ---: | ---: | ---: | ---: | ---: |
| Exact search | 126 | 60.34 → 60.11 | 63.69 → 69.18 | 7 → 5 | +0.4% |
| Partial or typo search | 126 | 67.12 → 62.97 | 69.31 → 64.29 | 7 → 5 | +6.2% |
| Category Radar | 126 | 26.64 → 15.72 | 31.24 → 19.93 | 8 → 8 | +41.0% |
| Global Radar trial | 126 | 26.68 → 20.98 | 43.76 → 28.89 | 8 → 7 | +21.4% |
| Discoveries | 126 | 55.29 → 52.17 | 58.36 → 59.10 | 6 → 6 | +5.6% |
| Offer page | 126 | 6.32 → 6.52 | 8.45 → 8.84 | 1 → 1 | −3.2% |
| Exact search | 3,000 | 1,735.58 → 1,400.45 | 1,883.53 → 1,699.28 | 7 → 5 | +19.3% |
| Partial search | 3,000 | 1,992.06 → 1,257.56 | 3,551.94 → 1,370.23 | 7 → 5 | +36.9% |
| Category Radar | 3,000 | 1,444.33 → 186.93 | 1,597.86 → 200.28 | 8 → 8 | +87.1% |
| Global Radar trial | 3,000 | 2,048.30 → 1,857.00 | 2,640.34 → 2,197.54 | 8 → 7 | +9.3% |
| Discoveries | 3,000 | 13,460.38 → 1,172.26 | 15,430.76 → 1,301.00 | 6 → 6 | +91.3% |
| Offer page | 3,000 | 238.83 → 24.98 | 352.75 → 27.73 | 1 → 1 | +89.5% |
| Exact search | 10,000 | 7,666.49 → 4,812.21 | 9,909.33 → 5,169.89 | 7 → 5 | +37.2% |
| Partial search | 10,000 | 6,142.10 → 4,525.02 | 6,992.06 → 4,824.36 | 7 → 5 | +26.3% |
| Category Radar | 10,000 | 5,198.74 → 566.49 | 5,768.46 → 722.58 | 8 → 8 | +89.1% |
| Global Radar trial | 10,000 | 7,188.70 → 6,954.93 | 7,642.43 → 10,947.42 | 8 → 7 | +3.3% |
| Discoveries | 10,000 | 9,318.39 → 4,111.19 | 10,005.31 → 4,238.42 | 6 → 6 | +55.9% |
| Offer page | 10,000 | 1,845.77 → 57.48 | 2,546.98 → 61.19 | 1 → 1 | +96.9% |

The demo offer-page offset is past the end. The synthetic offer pages each returned 30 complete bundles. At 10,000 variants, the other PostgreSQL medians after optimization were 57.13 ms for a first catalogue page, 100.16 ms for a deep catalogue page, 44.61 ms for category/brand/price filtering, 27.94 ms for detail, 537.52 ms for recommendations, 24.36 ms for comparison, and 23.51 ms for price timing. Several unchanged paths varied between runs. At 3,000 variants, memory partial search fell from 939.33 to 666.74 ms, category Radar from 429.14 to 83.74 ms, and Discoveries from 2,495.62 to 360.18 ms. At 10,000 variants the corresponding memory medians were 3,073.80 → 2,375.23 ms, 1,678.22 → 272.11 ms, and 2,272.16 → 1,404.53 ms.

The global Radar trial replaced the coverage count with the length of loaded bundles. Its 10,000-variant P95 increased in the first run. A paired repeat alternated the existing handler and the trial on the same guarded 10,000-variant fixture, with two warm-ups and ten measured repetitions each. The existing handler measured 21.02 s median and 22.86 s P95 with eight statements. The trial measured 22.63 s and 25.69 s with seven statements. The 9,800-card responses were byte-identical at 67,741,895 bytes, and both paths used one checkout. Absolute times varied across runs. The trial was dropped after the repeated higher tail and mixed median results, and the category-scoped change was retained. The global rows in the comparison record the withdrawn trial.

## PostgreSQL query plans

- At 10,000 variants the offer page returned 90 offer rows from SQL instead of 29,400. Its captured plan took 183.33 ms before and 54.05 ms after. The former external sort became an in-memory quicksort. The new plan still scans active offers in both stages and sorts variant candidates to satisfy a deep offset.
- Category Radar returned 2,400 offer rows and 3,200 evaluation rows from SQL after optimization, down from 29,400 and 34,266. This removed spilled sorts in the sampled request. Coverage counts still span the catalogue.
- Product identity and category selection used `uq_pv_id_cat` and `ix_pv_active_cat_order`. With 19 synthetic brands, a sequential brand scan was inexpensive. Plans used `ix_qr_variant_open` and `ix_po_variant_quar_date` for scoped quarantine and history checks. The synthetic timing probe used a quarantined variant, and the demo probe exercised active history. Full ranking in Python gains no direct benefit from the current JSONB GIN index.
- The 10,000-product detail plan scanned 35,000 evaluations for four rows, taking about 12 ms. First measure aligning the query predicate with the existing partial index. If the scan persists on representative data, evaluate `CREATE INDEX ix_pe_active_variant_row ON public.product_evaluations (variant_id, id) WHERE is_active IS TRUE` with approval. It could support active variant lookup and its row order at the expense of index storage and write maintenance. No index changes were made.

## Bounded PostgreSQL concurrency

The 3,000-product run used 20 requests per worker cap, with separate test clients and a mix of search, recommendations, catalogue, detail, and category Radar. The default pool allows five retained and ten overflow connections.

| Worker cap | Requests/s before → after | Median ms before → after | P95 ms before → after |
| ---: | ---: | ---: | ---: |
| 1 | 1.88 → 3.05 | 101.7 → 138.5 | 1,537.1 → 1,280.4 |
| 5 | 1.65 → 3.24 | 972.0 → 675.9 | 6,346.8 → 3,845.3 |
| 10 | 1.68 → 3.36 | 547.3 → 619.5 | 10,908.7 → 5,289.6 |
| 20 | 1.68 → 3.17 | 646.7 → 1,059.7 | 11,671.7 → 5,590.4 |

Both runs had zero request failures and timeouts, one checkout per request, and zero retained checkouts at the end of each burst. An injected SQL failure after checkout returned HTTP 503 and also released its connection. The bursts show the behavior of this local mix. They leave sustained saturation and pool wait distributions to a deployment benchmark.

## Remaining limits

- At 10,000 variants broad search and Discoveries still serialize large candidate pools. Global Radar loads and returns the full collection. Its measured 67,741,895-byte response contains 9,800 cards.
- The plan execution times and actual row counts above are measurements from the selected runs. Planner estimates are distinct from actual rows. Any benefit from adding or changing an index awaits a targeted run with representative data.
- Sample sizes are small and the concurrency bursts cover a local mix of requests. Production network latency, sustained pool saturation, concurrent ingestion, and real-source throughput remain unmeasured.
- The synthetic fixtures test repository scalability. Real-source reliability, deduplication, and retries remain Step 6 work. See the [project status](../../PROJECT_STATUS.md#step-5b-performance-and-readiness) for parity, database integrity, and the final regression result.
