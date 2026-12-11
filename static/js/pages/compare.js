import { icon } from '../icons.js';
import { escapeHtml, formatProductPrice, store } from '../state.js';
import { renderPhotoCredit } from '../components/product_card.js';

/**
 * Plain-English explanations shown on demand via "What does this mean?" for
 * specifications that everyday buyers commonly find technical or ambiguous.
 * Intentionally excludes self-explanatory fields (price, weight, screen size).
 */
const SPEC_HELP_TEXT = {
  laptops: {
    cpu_label: 'Handles everyday responsiveness, multitasking, and how quickly apps or large files run.',
    gpu_label: 'Affects how smoothly the laptop runs games, video editing, and 3D graphics apps.',
    ram_gb: 'Short-term memory that helps keep multiple apps and browser tabs open without slowing down.',
    storage_gb: 'Fast SSD space for apps, photos, videos, and files—larger SSDs leave breathing room over time.',
    refresh_hz: 'How many times per second the image updates; higher rates make scrolling and motion look smoother.',
    battery_wh: 'Total energy the battery can store; real battery life also depends on processor efficiency and screen brightness.',
    is_upgradeable: 'Whether memory or storage can be swapped or expanded after purchase, rather than staying fixed forever.',
  },
  smartphones: {
    chipset: 'The main processor chip powering app speed, photo processing, gaming, and efficiency.',
    ram_gb: 'Helps switch cleanly between open apps and camera tasks without reloading.',
    battery_mah: 'Shows how much energy the cell holds; real endurance still depends on chip efficiency and 5G or screen usage.',
    refresh_hz: 'Higher refresh rates make scrolling through feeds, menus, and games feel noticeably smoother.',
  },
  televisions: {
    panel_type: 'Shapes contrast and brightness—OLED excels in dark rooms, while Mini-LED gets brighter for sunlit rooms.',
    refresh_hz: 'Higher native refresh rates keep fast sports and 120 Hz console gaming clearer with less blur.',
    hdr_label: 'Expands bright highlights and shadow detail in supported movies and streaming shows.',
    hdmi_21_ports: 'High-speed ports needed for 4K 120 Hz console gaming and lossless audio to a soundbar (eARC).',
  },
  monitors: {
    panel_type: 'Affects contrast, viewing angles, and response speed—IPS is balanced, VA has deeper darks, and OLED delivers true blacks.',
    refresh_hz: 'Higher refresh rates make mouse movement, scrolling, and fast-paced games look smoother.',
    color_gamut_pct: 'Share of cinema colors the screen can show—higher percentages give more accurate tones for photo and video editing.',
    usbc_pd_watts: 'Lets a single USB-C cable send video to the screen and charge a compatible laptop at that power level.',
    brightness_nits: 'Peak screen brightness; higher numbers help cut glare in sunlit rooms and improve HDR impact.',
  },
  cameras: {
    sensor_format: 'Larger sensors gather more light for cleaner low-light shots and background blur, though lenses are typically larger.',
    megapixels: 'Controls total pixel detail for heavy cropping or large prints, though lens optics and sensor size matter just as much.',
    ibis_stops: 'Sensor-shift stabilization inside the camera reduces hand-shake blur in handheld photos and video.',
  },
  headphones: {
    form_factor: 'Closed-back and in-ear block outside sound; open-back lets sound pass through for natural home listening in quiet rooms.',
    anc_score: 'Active Noise Cancellation uses microphones to quiet steady background drone on flights, trains, or busy offices.',
    mic_score: 'Reflects how clearly callers hear your voice, especially around wind or background noise.',
  },
  microphones: {
    capsule_type: 'Dynamic mics reject nearby room echo naturally; condenser mics capture finer detail in quieter rooms.',
    polar_pattern: 'Defines which directions the mic picks up—cardioid focuses on your voice in front and rejects noise behind.',
    sample_rate: 'Audio capture precision; 48 kHz / 24-bit is broadcast standard and plenty for calls, streaming, and podcasts.',
  },
  keyboards: {
    layout: 'Describes size and key count—smaller 60%/75% layouts free up mouse space; full-size keeps number and function keys.',
    switch_type: 'Sets key feel and sound—linear is smooth, tactile has a bump, and magnetic/optical lets you tune trigger sensitivity.',
    gaming_latency_score: 'Shows how fast key presses register, mostly noticeable in competitive fast-paced games.',
  },
  mice: {
    polling_hz: 'How often the mouse updates the PC per second; 1,000 Hz+ feels more immediate during fast gaming.',
    sensor_score: 'Reflects tracking accuracy without cursor jump or spin-outs during rapid hand movements.',
  },
  speakers: {
    watts_rms: 'Continuous real audio power—higher wattage fills larger rooms cleanly without distorting.',
    bass_score: 'Indicates how deep and full low notes sound on their own without an external subwoofer.',
  },
  tablets: {
    chipset: 'Main processor driving app launch speed, split-screen multitasking, and creative workloads.',
    stylus_score: 'Captures pen tilt, palm rejection, and responsiveness for handwritten notes or drawing.',
  },
  gaming: {
    precision_score: 'Reflects stick, sensor, or capture accuracy for competitive play or smooth recording.',
    feature_score: 'Covers practical extras like remappable rear paddles, trigger stops, or pass-through support.',
  },
};

function getSpecExplanation(categoryId, specKey) {
  return SPEC_HELP_TEXT[categoryId]?.[specKey] || null;
}

function renderVerdictSection(comp) {
  const v = comp.verdict || {};
  const highlights = v.highlights || {};

  return `
    <div class="verdict-box" aria-labelledby="compare-verdict-title">
      <div class="verdict-top">
        <span class="eyebrow verdict-eyebrow"><span class="dot"></span> ${
          v.tailored_to_user ? 'Personalized Buying Verdict' : 'Buying Verdict'
        }</span>
        <h2 id="compare-verdict-title" class="verdict-headline">${escapeHtml(v.headline || '')}</h2>
        <p class="verdict-summary">${escapeHtml(v.summary || '')}</p>
      </div>

      ${
        v.insufficient_info
          ? ''
          : `
        <div class="verdict-highlights">
          ${
            highlights.performance
              ? `<div class="verdict-point">
                  <span class="verdict-point-label">Performance</span>
                  <p class="verdict-point-text">${escapeHtml(highlights.performance)}</p>
                </div>`
              : ''
          }
          ${
            highlights.value
              ? `<div class="verdict-point">
                  <span class="verdict-point-label">Value</span>
                  <p class="verdict-point-text">${escapeHtml(highlights.value)}</p>
                </div>`
              : ''
          }
          ${
            highlights.portability
              ? `<div class="verdict-point">
                  <span class="verdict-point-label">${escapeHtml(highlights.portability_label || 'Portability & Fit')}</span>
                  <p class="verdict-point-text">${escapeHtml(highlights.portability)}</p>
                </div>`
              : ''
          }
        </div>

        ${
          v.choose_a || v.choose_b
            ? `<div class="verdict-buyers">
                ${v.choose_a ? `<div class="verdict-buyer-item">${escapeHtml(v.choose_a)}</div>` : ''}
                ${v.choose_b ? `<div class="verdict-buyer-item">${escapeHtml(v.choose_b)}</div>` : ''}
              </div>`
            : ''
        }
      `
      }
    </div>
  `;
}

function renderPracticalConsiderations(comp) {
  const notesA = comp.practical_considerations?.a || [];
  const notesB = comp.practical_considerations?.b || [];
  if (notesA.length === 0 && notesB.length === 0) return '';

  return `
    <section class="compare-notes-strip" aria-label="Practical things to keep in mind">
      <h3 class="compare-notes-heading">Practical things to keep in mind</h3>
      <div class="compare-notes-cols ${notesA.length === 0 || notesB.length === 0 ? 'single-col' : ''}">
        ${
          notesA.length
            ? `<div class="compare-note-col">
                <h4>${escapeHtml(comp.product_a.model)}</h4>
                <ul>
                  ${notesA.map((n) => `<li>${escapeHtml(n)}</li>`).join('')}
                </ul>
              </div>`
            : ''
        }
        ${
          notesB.length
            ? `<div class="compare-note-col">
                <h4>${escapeHtml(comp.product_b.model)}</h4>
                <ul>
                  ${notesB.map((n) => `<li>${escapeHtml(n)}</li>`).join('')}
                </ul>
              </div>`
            : ''
        }
      </div>
    </section>
  `;
}

export function renderCompare(categoryProducts = []) {
  const comp = store.comparisonData;
  const catId = store.compareCategory || 'laptops';
  const idA = store.compareIds[0] || (categoryProducts[0] && categoryProducts[0].id) || '';
  const idB = store.compareIds[1] || (categoryProducts[1] && categoryProducts[1].id) || '';

  return `
    <section class="compare-shell">
      <div class="container">
        <div class="section-header" style="margin-bottom:24px;">
          <div>
            <span class="eyebrow"><span class="dot"></span> Side-by-Side Comparison</span>
            <h1 class="section-title">Product Comparison</h1>
          </div>
          <p class="section-desc">
            Select any two models in the same category to compare practical specs side by side, see where each leads, and decide which fits your priorities.
          </p>
        </div>

        <div class="compare-picker">
          <div>
            <label class="eyebrow" style="display:block; margin-bottom:6px;" for="comp-cat-select">Category</label>
            <select id="comp-cat-select" class="select-input" style="width:100%;" data-action="change-compare-category">
              ${store.categories
                .map(
                  (c) => `<option value="${escapeHtml(c.id)}" ${catId === c.id ? 'selected' : ''}>${escapeHtml(c.name)}</option>`
                )
                .join('')}
            </select>
          </div>
          <div>
            <label class="eyebrow" style="display:block; margin-bottom:6px;" for="comp-a-select">Product A</label>
            <select id="comp-a-select" class="select-input" style="width:100%;" data-action="change-compare-product" data-slot="0">
              ${categoryProducts
                .map(
                  (p) => `<option value="${escapeHtml(p.id)}" ${idA === p.id ? 'selected' : ''}>${escapeHtml(p.full_name)} (${formatProductPrice(p)})</option>`
                )
                .join('')}
            </select>
          </div>
          <div>
            <label class="eyebrow" style="display:block; margin-bottom:6px;" for="comp-b-select">Product B</label>
            <select id="comp-b-select" class="select-input" style="width:100%;" data-action="change-compare-product" data-slot="1">
              ${categoryProducts
                .map(
                  (p) => `<option value="${escapeHtml(p.id)}" ${idB === p.id ? 'selected' : ''}>${escapeHtml(p.full_name)} (${formatProductPrice(p)})</option>`
                )
                .join('')}
            </select>
          </div>
        </div>

        ${
          store.featureErrors?.compare
            ? `<div class="fallback-panel">
                <h3 style="margin:0 0 8px;">Unable to load product comparison</h3>
                <p style="color:var(--ink-secondary); margin:0 0 16px;">${escapeHtml(store.featureErrors.compare)}</p>
                <button type="button" class="btn btn-primary btn-sm" data-action="retry-compare">Retry Comparison</button>
              </div>`
            : !comp
              ? `<div class="profile-card">
                  <p style="color:var(--ink-secondary); margin:0;">Select two distinct products above to inspect their side-by-side comparison.</p>
                </div>`
              : `
          ${renderVerdictSection(comp)}

          <div class="compare-table-wrap">
            <div class="compare-grid-header">
              <div class="compare-cell compare-label">Specification</div>
              <div class="compare-cell compare-product-head">
                <img
                  src="${escapeHtml(comp.product_a.image)}"
                  alt="${escapeHtml(comp.product_a.full_name)}"
                  class="compare-head-img"
                  data-action="open-product"
                  data-id="${escapeHtml(comp.product_a.id)}"
                  role="button"
                  tabindex="0"
                />
                <div class="compare-head-meta">
                  <div>
                    <div class="compare-brand">${escapeHtml(comp.product_a.brand)}</div>
                    <button type="button" class="product-card-title-btn compare-model-title" data-action="open-product" data-id="${escapeHtml(comp.product_a.id)}">
                      ${escapeHtml(comp.product_a.model)}
                    </button>
                    ${renderPhotoCredit(comp.product_a)}
                  </div>
                  <button type="button" class="btn btn-secondary btn-sm" data-action="open-product" data-id="${escapeHtml(comp.product_a.id)}">Details</button>
                </div>
              </div>
              <div class="compare-cell compare-product-head">
                <img
                  src="${escapeHtml(comp.product_b.image)}"
                  alt="${escapeHtml(comp.product_b.full_name)}"
                  class="compare-head-img"
                  data-action="open-product"
                  data-id="${escapeHtml(comp.product_b.id)}"
                  role="button"
                  tabindex="0"
                />
                <div class="compare-head-meta">
                  <div>
                    <div class="compare-brand">${escapeHtml(comp.product_b.brand)}</div>
                    <button type="button" class="product-card-title-btn compare-model-title" data-action="open-product" data-id="${escapeHtml(comp.product_b.id)}">
                      ${escapeHtml(comp.product_b.model)}
                    </button>
                    ${renderPhotoCredit(comp.product_b)}
                  </div>
                  <button type="button" class="btn btn-secondary btn-sm" data-action="open-product" data-id="${escapeHtml(comp.product_b.id)}">Details</button>
                </div>
              </div>
            </div>

            ${comp.rows
              .map((r) => {
                const helpText = getSpecExplanation(comp.category_id, r.key);
                const safeKey = String(r.key || '').replace(/[^a-z0-9_-]/gi, '');
                const missingA = r.value_a === 'Not specified';
                const missingB = r.value_b === 'Not specified';
                return `
                <div class="compare-row ${r.meaningful_diff ? 'diff' : ''}">
                  <div class="compare-cell compare-label">
                    <div class="compare-label-top">
                      <span>${escapeHtml(r.label)}</span>
                      ${r.meaningful_diff ? '<span class="compare-diff-dot" title="Meaningful difference" aria-hidden="true"></span>' : ''}
                    </div>
                    ${
                      helpText
                        ? `<button
                            type="button"
                            class="spec-help-toggle"
                            data-action="toggle-spec-help"
                            data-spec-key="${escapeHtml(safeKey)}"
                            aria-expanded="false"
                            aria-controls="spec-help-${escapeHtml(safeKey)}"
                          >
                            ${icon('help-circle', 13)}
                            <span>What does this mean?</span>
                          </button>
                          <div id="spec-help-${escapeHtml(safeKey)}" class="spec-help-note hidden">
                            ${escapeHtml(helpText)}
                          </div>`
                        : ''
                    }
                  </div>
                  <div class="compare-cell ${r.winner === 'a' ? 'winner' : ''}">
                    <span class="${missingA ? 'compare-val-muted' : ''}">${escapeHtml(r.value_a)}</span>
                    ${r.winner === 'a' ? '<span class="win-badge">Better on this spec</span>' : ''}
                  </div>
                  <div class="compare-cell ${r.winner === 'b' ? 'winner' : ''}">
                    <span class="${missingB ? 'compare-val-muted' : ''}">${escapeHtml(r.value_b)}</span>
                    ${r.winner === 'b' ? '<span class="win-badge">Better on this spec</span>' : ''}
                  </div>
                </div>
              `;
              })
              .join('')}
          </div>

          ${renderPracticalConsiderations(comp)}
        `
        }
      </div>
    </section>
  `;
}
