import { icon } from '../icons.js';
import { renderPriceRadarTable } from '../pages/price_radar.js';
import { buildTechWiseeVerdict, getGroupedSpecifications } from '../specs.js';
import { escapeHtml, formatINR, store } from '../state.js';
import { getCategoryDisplayName } from './product_card.js';

function getTimingMeta(action) {
  if (action === 'BUY NOW') {
    return {
      cls: 'action-buy',
      iconName: 'check',
      title: 'BUY NOW',
      subtitle: 'Near recorded reference low',
    };
  }
  if (action === 'WAIT') {
    return {
      cls: 'action-wait',
      iconName: 'clock',
      title: 'WAIT',
      subtitle: 'Seasonal dip window approaching',
    };
  }
  return {
    cls: 'action-monitor',
    iconName: 'radar',
    title: 'MONITOR',
    subtitle: 'Watch for promotional drops',
  };
}

function renderConfidenceMeter(confidence) {
  const level = confidence === 'High' ? 3 : confidence === 'Medium' ? 2 : 1;
  const dots = [1, 2, 3]
    .map((n) => `<span class="conf-dot ${n <= level ? 'filled' : ''}"></span>`)
    .join('');
  return `
    <span class="confidence-pill" title="Advisory confidence level: ${escapeHtml(confidence)}">
      <span class="conf-dots" aria-hidden="true">${dots}</span>
      <span>Confidence: ${escapeHtml(confidence)}</span>
    </span>
  `;
}

function renderBestTimeSection(product, timing) {
  const safeTiming = timing || {
    has_sufficient_history: false,
    status_message: 'Not enough price history to predict yet.',
    suggested_action: 'MONITOR',
    confidence: 'Low',
    expected_discount_period: 'Seasonal category patterns',
    explanation: 'Product price history details are currently unavailable.',
    scope_label: 'General Category Seasonal Pattern (Not product-specific)',
  };

  const meta = getTimingMeta(safeTiming.suggested_action);
  const hist = safeTiming.history_summary;

  let rangeMeterHtml = '';
  if (safeTiming.has_sufficient_history && hist) {
    const low = Number(hist.recorded_low);
    const avg = Number(hist.recorded_avg);
    const high = Number(hist.recorded_high);
    const span = Math.max(high - low, 1);
    const curPct = Math.max(0, Math.min(100, Math.round(((Number(product.price) - low) / span) * 100)));
    const avgPct = Math.max(0, Math.min(100, Math.round(((avg - low) / span) * 100)));

    rangeMeterHtml = `
      <div class="pd-history-visual">
        <div class="pd-history-bar-wrap" aria-label="Current reference price compared to recorded historical range">
          <div class="pd-history-track">
            <span class="pd-history-avg-tick" style="left:${avgPct}%;" title="Recorded average: ${formatINR(avg)}"></span>
            <span class="pd-history-cur-dot ${meta.cls}" style="left:${curPct}%;" title="Current reference price: ${formatINR(product.price)}"></span>
          </div>
          <div class="pd-history-legend">
            <span>Recorded Low: <strong>${formatINR(low)}</strong></span>
            <span>Avg (${hist.data_points} mo): <strong>${formatINR(avg)}</strong></span>
            <span>Recorded High: <strong>${formatINR(high)}</strong></span>
          </div>
        </div>
      </div>
    `;
  }

  return `
    <section class="pd-section pd-timing-section" aria-labelledby="pd-timing-heading">
      <div class="pd-section-head">
        <div>
          <span class="eyebrow"><span class="dot"></span> Best Time to Buy</span>
          <h3 id="pd-timing-heading" class="pd-section-title">
            ${
              safeTiming.has_sufficient_history
                ? `Typical dip window: ${escapeHtml(safeTiming.expected_discount_period)}`
                : escapeHtml(safeTiming.status_message)
            }
          </h3>
        </div>
        <div class="timing-badges">
          <span class="action-badge ${meta.cls}">
            ${icon(meta.iconName, 14)}
            <span>${escapeHtml(meta.title)}</span>
          </span>
          ${renderConfidenceMeter(safeTiming.confidence)}
        </div>
      </div>

      <div class="pd-timing-card">
        <div class="pd-timing-scope-row">
          <span class="pd-scope-chip">
            ${icon(safeTiming.has_sufficient_history ? 'clock' : 'info', 13)}
            <span>${escapeHtml(safeTiming.scope_label || (safeTiming.has_sufficient_history ? 'Product Price History Analysis (Demo)' : 'General Category Seasonal Pattern'))}</span>
          </span>
          ${
            !safeTiming.has_sufficient_history
              ? `<span class="pd-seasonal-window">Category seasonal window: <strong>${escapeHtml(safeTiming.expected_discount_period)}</strong></span>`
              : ''
          }
        </div>

        ${rangeMeterHtml}

        <p class="pd-timing-explanation">${escapeHtml(safeTiming.explanation)}</p>
      </div>
    </section>
  `;
}

function renderSpecsSection(product, categoryName) {
  const { groups, ratings } = getGroupedSpecifications(product);

  return `
    <section class="pd-section" aria-labelledby="pd-specs-heading">
      <div class="pd-section-head">
        <div>
          <span class="eyebrow"><span class="dot"></span> Hardware Profile</span>
          <h3 id="pd-specs-heading" class="pd-section-title">Key Specifications</h3>
        </div>
        <span class="pd-section-meta">${escapeHtml(categoryName)} &middot; Reference configuration</span>
      </div>

      <div class="pd-spec-groups">
        ${groups
          .map(
            (group) => `
          <div class="pd-spec-group">
            <h4 class="pd-spec-group-title">${escapeHtml(group.title)}</h4>
            <dl class="pd-spec-list">
              ${group.items
                .map(
                  (item) => `
                <div class="pd-spec-row">
                  <dt>${escapeHtml(item.label)}</dt>
                  <dd>${escapeHtml(item.value)}</dd>
                </div>
              `
                )
                .join('')}
            </dl>
          </div>
        `
          )
          .join('')}
      </div>

      ${
        ratings.length > 0
          ? `
        <div class="pd-ratings-box">
          <div class="pd-ratings-head">
            <span class="pd-ratings-title">Internal Catalogue Evaluation Scores</span>
            <span class="pd-ratings-note">Internal heuristic scores (out of 10) used by the matching &amp; comparison engine — not independent reviews or lab ratings</span>
          </div>
          <div class="pd-ratings-grid">
            ${ratings
              .map(
                (r) => `
              <div class="pd-rating-item">
                <div class="pd-rating-row">
                  <span class="pd-rating-label">${escapeHtml(r.label)}</span>
                  <span class="pd-rating-val">${escapeHtml(r.formatted)}</span>
                </div>
                <div class="pd-rating-track" aria-hidden="true">
                  <div class="pd-rating-fill" style="width:${r.pct}%;"></div>
                </div>
              </div>
            `
              )
              .join('')}
          </div>
        </div>
      `
          : ''
      }
    </section>
  `;
}

function renderVerdictSection(product) {
  const { bestSuitedFor, thinkTwiceIf } = buildTechWiseeVerdict(product);
  if (!bestSuitedFor && !thinkTwiceIf) return '';

  return `
    <section class="pd-section pd-verdict-section" aria-labelledby="pd-verdict-heading">
      <div class="pd-section-head" style="margin-bottom:12px;">
        <div>
          <span class="eyebrow"><span class="dot"></span> Editorial Summary</span>
          <h3 id="pd-verdict-heading" class="pd-section-title">TechWisee Verdict</h3>
        </div>
        <span class="pd-section-meta">Derived from catalogue specs &amp; trade-offs</span>
      </div>

      <div class="pd-verdict-card">
        <div class="pd-verdict-grid ${!bestSuitedFor || !thinkTwiceIf ? 'single-col' : ''}">
          ${
            bestSuitedFor
              ? `
            <div class="pd-verdict-col suited">
              <h4 class="pd-verdict-label">
                ${icon('compass', 15)}
                <span>Best suited for</span>
              </h4>
              <p class="pd-verdict-text">${escapeHtml(bestSuitedFor)}</p>
            </div>
          `
              : ''
          }
          ${
            thinkTwiceIf
              ? `
            <div class="pd-verdict-col caution">
              <h4 class="pd-verdict-label">
                ${icon('info', 15)}
                <span>Think twice if</span>
              </h4>
              <p class="pd-verdict-text">${escapeHtml(thinkTwiceIf)}</p>
            </div>
          `
              : ''
          }
        </div>
      </div>
    </section>
  `;
}

export function renderProductDetailModalHtml(product, timing, radar) {
  const categoryName = getCategoryDisplayName(product.category);
  const isFav = store.favorites.includes(product.id);
  const isAlertOn = store.priceAlerts.includes(product.id);
  const isCompared = store.compareIds.includes(product.id);
  const isSvg = String(product.image || '').endsWith('.svg');
  const lowestOffer = radar?.has_radar_data ? radar.lowest_offer : null;

  return `
    <div class="modal-card pd-modal" tabindex="-1">
      <div class="pd-topbar">
        <div class="pd-breadcrumb">
          <span>${escapeHtml(product.brand)}</span>
          <span class="pd-sep" aria-hidden="true">/</span>
          <span>${escapeHtml(categoryName)}</span>
          <span
            class="pd-rating-inline"
            title="Illustrative catalogue rating (${product.review_count} demo entries) — not verified customer reviews"
          >
            <span class="pd-rating-score">${icon('star', 13)}<span>${product.rating}</span></span>
            <span class="pd-rating-disclosure">Illustrative catalogue rating &middot; Demo data (${product.review_count} sample)</span>
          </span>
        </div>
        <button type="button" class="icon-btn pd-close-btn" data-action="close-modal" aria-label="Close product details">
          ${icon('x', 18)}
        </button>
      </div>

      <div class="pd-hero">
        <div class="pd-media-col">
          <div class="pd-media-frame">
            <img src="${escapeHtml(product.image)}" alt="${escapeHtml(product.full_name)} — representative ${escapeHtml(categoryName)} category artwork" />
          </div>
          <div class="pd-media-caption">
            ${icon('image', 13)}
            <span>
              ${
                isSvg
                  ? 'Category illustration — representative artwork, not a model-specific photo'
                  : 'Representative category artwork — not a model-specific photograph'
              }
            </span>
          </div>
        </div>

        <div class="pd-summary-col">
          <div>
            <div class="pd-brand-line">${escapeHtml(product.brand)} &middot; ${escapeHtml(categoryName)}</div>
            <h2 id="modal-dialog-title" class="pd-title">${escapeHtml(product.full_name)}</h2>

            <div class="pd-price-block">
              <div class="pd-price-main">${formatINR(product.price)}</div>
              <div class="pd-price-meta">
                ${product.reference_price_type === 'importer_estimate' ? 'Demo Import Estimate' : 'Demo Reference Price'} &middot; ${escapeHtml(product.data_source)} (Updated ${escapeHtml(product.last_updated)} &middot; Unverified)
              </div>
              ${
                lowestOffer
                  ? `
                <button
                  type="button"
                  class="pd-radar-jump"
                  data-action="scroll-modal-section"
                  data-target="pd-price-radar"
                >
                  ${icon('trending-down', 14)}
                  <span>Lowest: <strong>${formatINR(lowestOffer.price)}</strong> at ${escapeHtml(lowestOffer.retailer)}</span>
                  ${radar.potential_savings > 0 ? `<span class="pd-radar-save">Save ${formatINR(radar.potential_savings)}</span>` : ''}
                </button>
              `
                  : ''
              }
            </div>

            <p class="pd-description">${escapeHtml(product.description)}</p>
          </div>

          <div class="pd-actions-wrap">
            <div class="pd-actions-primary-row">
              <button
                type="button"
                class="btn btn-primary pd-btn-compare ${isCompared ? 'is-selected' : ''}"
                data-action="toggle-compare"
                data-id="${escapeHtml(product.id)}"
                data-category="${escapeHtml(product.category)}"
                aria-pressed="${isCompared}"
              >
                ${icon(isCompared ? 'check' : 'git-compare', 16)}
                <span>${isCompared ? 'In Compare List' : 'Compare Product'}</span>
              </button>

              ${
                isCompared
                  ? `<button type="button" class="btn btn-accent pd-btn-open-compare" data-action="go-compare">
                      <span>Open Comparison</span>
                      ${icon('arrow-right', 15)}
                    </button>`
                  : ''
              }
            </div>

            <div class="pd-actions-secondary-row">
              <button
                type="button"
                class="btn btn-secondary btn-sm ${isFav ? 'is-active' : ''}"
                data-action="toggle-favorite"
                data-id="${escapeHtml(product.id)}"
                aria-pressed="${isFav}"
              >
                ${icon('heart', 15)}
                <span>${isFav ? 'Saved' : 'Save Product'}</span>
              </button>

              <button
                type="button"
                class="btn btn-secondary btn-sm ${isAlertOn ? 'is-active' : ''}"
                data-action="toggle-price-alert"
                data-id="${escapeHtml(product.id)}"
                aria-pressed="${isAlertOn}"
              >
                ${icon('bell', 15)}
                <span>${isAlertOn ? 'Alert Active' : 'Price Alert'}</span>
              </button>

              <button
                type="button"
                class="btn btn-ghost btn-sm pd-btn-retail"
                data-action="demo-purchase-link"
                data-url="${escapeHtml(product.purchase_url)}"
                data-name="${escapeHtml(product.full_name)}"
              >
                <span>Retail Info (Demo)</span>
                ${icon('external-link', 13)}
              </button>
            </div>
          </div>
        </div>
      </div>

      ${renderSpecsSection(product, categoryName)}

      <section class="pd-section" aria-label="Strengths and considerations">
        <div class="pd-tradeoffs">
          <div class="pd-tradeoff-col pros">
            <h3 class="pd-tradeoff-title">
              <span class="pd-tradeoff-icon pros">${icon('check', 15)}</span>
              <span>Key Strengths</span>
            </h3>
            <ul class="pd-tradeoff-list">
              ${(product.highlights || [])
                .map((h) => `<li>${icon('check', 14)}<span>${escapeHtml(h)}</span></li>`)
                .join('')}
            </ul>
          </div>

          <div class="pd-tradeoff-col cons">
            <h3 class="pd-tradeoff-title">
              <span class="pd-tradeoff-icon cons">${icon('alert-triangle', 15)}</span>
              <span>Considerations</span>
            </h3>
            <ul class="pd-tradeoff-list">
              ${(product.caveats || [])
                .map((c) => `<li>${icon('alert-triangle', 14)}<span>${escapeHtml(c)}</span></li>`)
                .join('')}
            </ul>
          </div>
        </div>
      </section>

      ${renderVerdictSection(product)}

      <section id="pd-price-radar" class="pd-section" aria-label="Price Radar">
        ${renderPriceRadarTable(radar, product.full_name)}
      </section>

      ${renderBestTimeSection(product, timing)}
    </div>
  `;
}
