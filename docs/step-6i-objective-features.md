# Step 6I objective recommendation evidence

The existing weighted utility scorer uses a questionnaire-dependent allocation for external laptops and smartphones. Its demo allocation, catalog and seed manifest retain the existing contract. The external policy keeps the provisional 50% coverage threshold.

## Objective inputs

Every input used in a configuration assessment must be present and valid, and come from a selected observation bound to the reviewed configuration. The dry run retains the source, revision, locator, scope, licence and attribution in field provenance. The audit links each usable feature to its input observations. An independent review can explicitly bind an applicable family fact to a configuration. Family-stage assessments use family observations for diagnostic purposes and cannot satisfy configuration constraints or confer publication eligibility.

| Feature | Input and calculation | Interpretation and missing behavior |
| --- | --- | --- |
| RAM and storage suitability | Use `ram_gb` and `storage_gb` separately. An explicit target scores `min(1, capacity / target)`. Without a target, use the existing workload-specific saturating curves. External storage uses decimal GB, so the 1 TB option is 1000 GB for utility and mandatory checks. | Documented installed capacity. It cannot establish compute speed, memory throughput or storage I/O. `storage_type` records the technology as a cited fact and carries no separate speed weight. |
| Display size | Use `display_size_in` and the questionnaire's existing soft-fit band. Utility is 1 inside the band and falls linearly to 0 outside it over 2.5 inches for laptops or 0.65 inches for phones. | Fit for the selected size preference. The separate hard check uses the questionnaire's mandatory range. |
| Pixel density | Divide `hypot(resolution_width_px, resolution_height_px)` by `display_size_in`. | Native pixels per diagonal inch. Missing, invalid or conflicting dimensions make it unknown. This does not measure color, brightness, subpixel layout or perceptual sharpness. |
| Native resolution | Use the two documented native pixel axes. Resolution utility uses `width × height / 1,000,000`. A parsed `resolution_label` supplies the axes with the original citation. | Native pixel count, used for workspace or media detail. Missing, invalid or contradictory axes make it unknown. Each scenario weights at most one of native pixel count and pixel density. |
| Refresh rate | Apply the existing bounded gaming or everyday curve to `refresh_hz`. | Documented panel rate. It does not establish rendered frame rate, motion clarity or response time. |
| Panel technology and OLED capability | Preserve `display_panel_or_finish`. An unambiguous OLED panel type or explicit checked `is_oled_or_wide_gamut` can satisfy the laptop preference. Conflicting values leave the capability unknown. | IPS or an ambiguous OLED/IPS option leaves the combined OLED-or-wide-gamut claim unknown without explicit gamut or capability evidence. OLED branding provides no color-accuracy, gamut or brightness measurement. |
| Device weight | Use `weight_kg` for laptops or `weight_g` for phones. Where selected, the laptop lightweight preference scores 1 through 1.5 kg and falls linearly to 0 at 2.5 kg. Other weight curves use the category anchors below. | Device mass for portability. An unverified starting weight, screen diagonal or loose family claim cannot stand in for configuration weight. |
| Body dimensions | Require `width_mm`, `length_mm` and `thickness_mm`. Multiply and divide by 1000 to express the bounding box in cm³. | Rough space occupied by the device. Missing any dimension makes the volume unknown. Actual shape, folded state and carry comfort require their own evidence. |
| Dedicated GPU memory | Use `gpu_vram_gb` or a single explicit capacity such as `8 GB GDDR7` in the bound laptop GPU description. Shared memory, options and conflicts do not supply a capacity. The matched GPU component can corroborate the same amount with its own citations. | Capacity for graphics assets or workloads. Component power ranges, branding, VRAM and memory bandwidth cannot establish laptop power limits, gaming FPS, cooling or performance. |
| Other capabilities and software support | Reuse the existing explicit flags for optical telephoto and documented upgradeability or quiet/fanless capability. Use `software_years` with the existing support-duration curve when the manufacturer documents that commitment for the device. | A verified false flag gives known zero fit. No performance or image-quality score follows from a hardware capability. Support duration describes the original commitment. It does not measure remaining time or update cadence. |

Missing objective inputs carry unknown utility and leave their weights in the coverage denominator. Continuous curves interpolate linearly between listed anchors and clamp to the values at the endpoints.

| Curve | Laptop anchors (input, utility) | Smartphone anchors (input, utility) |
| --- | --- | --- |
| Pixels per inch | (100, .25), (140, .65), (200, .90), (240, 1) | (250, .25), (330, .65), (420, .90), (500, 1) |
| Native megapixels | (1, .20), (2, .60), (4, .90), (8.3, 1) | (1, .20), (2.5, .70), (3.5, .92), (4.6, 1) |
| Mass in category units | (1.1, 1), (1.5, .80), (2, .45), (3, 0) | (150, 1), (180, .80), (220, .40), (270, 0) |
| Bounding-box volume in cm³ | (800, 1), (1500, .70), (2400, .30), (3200, 0) | (75, 1), (95, .75), (125, .40), (160, 0) |
| Dedicated VRAM in GB | (2, .15), (4, .40), (8, .75), (12, .95), (16, 1) | — |

Battery capacity stays separate from unplugged endurance. The smartphone's explicit mAh constraint evaluates capacity only. CPU throughput, sustained graphics and phone performance, image quality, color and luminance, thermals and measured endurance still require appropriate comparisons or test protocols.

## Weight allocation

The original policy applies the category and usage weights and questionnaire refinements, then normalizes. Step 6I reallocates the following fractions of the indicated original weights before the same normalization. Every candidate in a questionnaire uses the same allocation, including when a candidate is missing an input.

| Category and requirement | Allocation |
| --- | --- |
| Laptop programming, college, office, business or general | From CPU evaluation weight, allocate 25% to installed RAM and 10% to local storage capacity. The CPU evaluation retains 65%. |
| Laptop gaming, creative or heavy graphics | From GPU evaluation weight, allocate 25% to dedicated VRAM capacity. The GPU evaluation retains 75%. |
| Laptop portability | From portability evaluation weight, allocate 50% to mass and 20% to device volume. If lightweight is selected, its fit already measures mass and receives the same allocation. Split the original refinements weight evenly among the selected capabilities. |
| Laptop display | From display evaluation weight, allocate 40% to refresh and 10% to density for gaming, 45% to resolution and 5% to refresh for creative/display priority, or 45% to density and 10% to refresh otherwise. Explicit screen-size fit retains its original role. |
| Phone gaming, everyday or default | From device performance evaluation weight, allocate 30% to RAM and 10% to storage. Capacity answers those device resource requirements while the residual evaluation covers measured performance. |
| Phone display | From display evaluation weight, allocate 45% to refresh and 10% to density for gaming. For other large-display profiles, allocate 35% to resolution and 25% to refresh. Compact profiles receive 20% density, 20% mass and 10% volume. Other profiles receive 25% density and 20% refresh, with an additional 10% mass and 5% volume for everyday/default. |
| Battery, phone camera and software support | Keep the original weighting and checks. Missing runtime, camera measurements and explicit OS commitments remain missing. |

For laptop programming plus multitasking, RAM moves from 20.69% to 27.16%, storage from 11.21% to 13.79%, and the CPU evaluation from 25.86% to 16.81%. The 12.07% original display evaluation divides into 5.43% display evaluation, 5.43% density and 1.21% refresh. For phone gaming with a large-display preference, the performance evaluation goes from 34.23% to 20.54%, RAM from 0% to 10.27%, storage from 10.81% to 14.23%, and refresh from 0% to 9.73%. The full original and revised weight matrix is generated alongside the scenario results.

Known suitability uses the weighted utility among observed features. Coverage divides observed weight by total active weight. The existing coverage adjustment applies to the internal suitability score. A measured capability that fails a preference can contribute its weight to coverage with zero utility. Strict budget still requires an available price within the selected limit. Evidence-only eligibility can coexist with failed constraints or a blocked publication decision.

## Reproduce the pilot

Run from the repository root with dependencies installed and the existing 6G/6H cache, plan and reports in place.

```powershell
python -B tests/audit_step6i.py
```

The driver reads the saved cache, 6G/6H measurement CSV and the prior questionnaire scenarios. It writes the 122 candidate-scenario comparisons, 136 constraint decisions, full weight matrix, per-feature contributions and evidence citations under the ignored `backend/data/pilot/objective-feature-engineering/` directory. The comparison uses the old coverage measured after 6H enrichment. Configuration-only coverage is zero for the five family-level candidates in both runs. The audit has no network retrieval or persistence path.

The four reviewed laptops reach 55.34% for programming plus multitasking, up from 39.66%. None meets all three hard requirements when 32 GB RAM, 512 GB storage and a medium display are all mandatory. The best phone result is 44.50% for the Pixel 10a in the large-display gaming scenario. No candidate cleared the final recommendation gates. The four laptops and Pixel 10a require verified display permissions. The other five phones also require checked Indian configuration identity. Exact listing linkage, verified usable prices, comparable price history and transactional external ingestion remain open.
