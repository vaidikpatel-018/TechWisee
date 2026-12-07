# Step 6J bounded benchmark pilot

The pilot stages seven public observations and evaluates them against the ten existing candidates. A fresh retrieval reproduced all five cached payloads. The pilot adds zero recommendation features. The existing questionnaire, weighting, 50% evidence threshold, and publication gates continue to apply.

## Source terms and evidence

| Source | Bounded sample | Evidence and conditions |
| --- | --- | --- |
| Blender Open Data | Three scene readings from one desktop RTX 5050 submission, plus one Windows OptiX cohort median for the RTX 5050 Laptop GPU in Blender 4.3.0. The cohort contains two submissions. | The scene readings retain the Blender build, benchmark script and scene identifiers, backend, OS, timing, original unit, and submission locator. The cohort returns a suite median with an unspecified scene set, script version and power profile. |
| MLCommons Mobile Inference v4.0, Closed | Samsung's Galaxy S24 with Exynos 2400, covering MobileNetV4-Conv-L SingleStream and MobileNetEdgeTPU Offline. Qualcomm Innovation Center's vivo iQOO 12 with Snapdragon 8 Gen 3, covering MobileNetV4-Conv-L SingleStream. | The pinned LoadGen summaries supply p90 latency in nanoseconds or Offline throughput in samples per second. The adapter converts latency to milliseconds and retains the raw measurement, scenario, run settings, system description, SDK, submitter and source file. The files identify the submitted system. Retail model codes, market and storage capacity are missing. |

Blender dedicates the public benchmark data to the public domain under CC0. Attribution is optional under CC0. The adapter keeps the Blender Foundation and contributor attribution, source links, retrieval timestamp, and a content digest of the selected observations. Blender defines the suite score as the sum of estimated scene samples per minute. The adapter keeps the cohort median separate from individual scene throughput. [Blender Open Data licence](https://opendata.blender.org/download/) · [Blender scoring methodology](https://opendata.blender.org/about/) · [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)

The pinned Mobile Inference results repository carries Apache-2.0. Redistribution of covered material requires the licence, applicable notices, and marking modified material. The licence does not grant trademark rights. MLCommons also requires a published result claim to identify the submitter, benchmark, version and system, with a legible footnote covering the division, scenario, retrieval date and source, official result ID and trademark notice. MLCommons restricts comparisons to compatible workloads, scenarios and versions. The selected files include a `VALID` LoadGen result and a stable source path. The official leaderboard ID remains unknown, so the local replay stages the measurements with their citations and contains no public display path or public result comparison. [Pinned repository licence](https://github.com/mlcommons/mobile_results_v4.0/blob/5a937a58465ebf4b38201fdf68ede35e99c29852/LICENSE.md) · [MLCommons messaging guidelines](https://github.com/mlcommons/policies/blob/master/MLPerf_Results_Messaging_Guidelines.adoc) · [Mobile v4.0 workloads](https://mlcommons.org/2024/05/mlperf-mobile-v4-0-release/)

## Candidate matching and coverage

| Outcome | Observation–candidate pairs |
| --- | ---: |
| Valid component match | 0 |
| Valid device configuration match | 0 |
| Ambiguous | 2 |
| Rejected | 32 |

The laptop median matches the advertised RTX 5050 Laptop GPU name for the LOQ and Legion. Both pairs remain ambiguous because the measurements lack a verified power limit and profile that can be linked to those configurations. Six pairs used the desktop RTX 5050, eight paired other GPU models, and 18 paired different phone models. Those pairs were rejected. Each benchmark was evaluated against candidates in its applicable category.

| Questionnaire coverage | Before | After |
| --- | ---: | ---: |
| Four laptops, default | 31.70% | 31.70% |
| Four laptops, programming plus multitasking | 55.34% | 55.34% |
| Pixel 10a, default | 26.70% | 26.70% |
| Pixel 10a, gaming with a large-display preference | 44.50% | 44.50% |
| Five family-stage phones, verified configuration | 0.00% | 0.00% |

All 122 candidate–scenario pairs retain their Step 6I coverage, and zero candidates clear publication or final recommendation eligibility. The laptop questionnaire mentions Blender and heavy rendering within broader options. A rendering contribution would require measurements for the relevant Cycles scene, version and backend with verified component identity, power profile, and comparable test conditions. The smartphone questionnaire has no option specific to either of the sampled inference workloads. The pilot still lacks suitable CPU throughput, laptop rendering and sustained graphics measurements, and workload-specific smartphone performance for the existing candidates.

## Replay

Run these commands from the repository root with the existing pilot cache and Step 6I reports present.

```powershell
python -B tests/audit_step6j.py
python -B tests/run_offline.py -p "test_benchmark_integration_step6j.py" -v
```

The default audit replays the saved cache offline and writes the matches and coverage comparison under the ignored `backend/data/pilot/benchmark-integration/` directory. The optional `--capture` mode retrieves only the curated result pages and pinned summary and system files into a fresh cache. The batch accepts at most 30 observations. The adapter bounds response size, timeout and retries and validates redirect hosts before following them. The comparison policy requires matching scope, source, benchmark version, workload, scenario, metric, unit, backend and pertinent test conditions. Blender comparisons also require matching build, OS and scene and script checksum, with a verified GPU power profile or CPU thread count. Mobile comparisons require the same repository revision, software, scenario settings and division.

The Step 6J replay produced byte-identical reports. The full offline suite passed 189 tests, including 14 benchmark regressions, and skipped three live fixture classes. The 126 demo IDs and 16 recommendation baselines passed their existing regressions.
