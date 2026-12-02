import { icon } from '../icons.js';
import { escapeHtml, formatINR, store } from '../state.js';

function formatVerifiedTime(iso) {
  if (!iso) return 'Demo';
  return String(iso).replace('T', ' ').replace('+05:30', ' IST');
}

export function renderPriceRadarTable(radar, productName = '') {
  if (!radar || !radar.has_radar_data) {
    return `
      <div class="timing-card">
        <div class="timing-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> Price Radar</span>
            <div class="timing-period">${escapeHtml(radar?.status_message || 'Cross-retailer Price Radar demo coverage is not yet configured for this model.')}</div>
          </div>
          <span class="confidence-pill">Demo Coverage Pending</span>
        </div>
        <p class="timing-explanation">${escapeHtml(radar?.disclosure || 'TechWisee only compares identical configurations and never fabricates live retailer prices.')}</p>
      </div>
    `;
  }

  return `
    <div class="radar-panel">
      <div class="timing-header" style="margin-bottom:12px;">
        <div>
          <span class="eyebrow"><span class="dot"></span> Price Radar · Exact Variant Comparison (Demo)</span>
          <div class="timing-period">
            ${escapeHtml(radar.variant_label)}
          </div>
        </div>
        <div class="timing-badges">
          ${
            radar.potential_savings > 0
              ? `<span class="savings-pill">Save up to ${formatINR(radar.potential_savings)} across retailers</span>`
              : ''
          }
          <span class="confidence-pill">${radar.retailer_count} Retailers · Demo Data</span>
        </div>
      </div>

      <div class="radar-table-wrap">
        <table class="radar-table">
          <thead>
            <tr>
              <th>Retailer</th>
              <th>Demo Price</th>
              <th>Original</th>
              <th>Discount</th>
              <th>Availability</th>
              <th>Last Verified</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            ${radar.offers
              .map(
                (o) => `
                <tr class="${o.is_lowest ? 'lowest-row' : ''}">
                  <td>
                    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                      <strong>${escapeHtml(o.retailer)}</strong>
                      ${o.is_lowest ? '<span class="lowest-badge">Lowest</span>' : ''}
                    </div>
                  </td>
                  <td class="mono" style="font-weight:700;">${formatINR(o.price)}</td>
                  <td class="mono" style="color:var(--ink-muted);">
                    ${o.original_price ? `<span style="text-decoration:line-through;">${formatINR(o.original_price)}</span>` : '—'}
                  </td>
                  <td>
                    ${
                      o.discount_verified && o.discount_pct
                        ? `<span class="discount-tag">${o.discount_pct}% off (Verified Demo)</span>`
                        : `<span style="color:var(--ink-muted); font-size:12px;">Not verified</span>`
                    }
                  </td>
                  <td style="font-size:12.5px;">${escapeHtml(o.availability)}</td>
                  <td class="mono" style="font-size:11.5px; color:var(--ink-muted);">${escapeHtml(formatVerifiedTime(o.last_verified))}</td>
                  <td style="text-align:right;">
                    <button
                      type="button"
                      class="btn btn-secondary btn-sm"
                      data-action="demo-purchase-link"
                      data-url="${escapeHtml(o.listing_url)}"
                      data-name="${escapeHtml(`${productName || 'Product'} (${o.retailer})`)}"
                    >
                      Demo Link ${icon('external-link', 12)}
                    </button>
                  </td>
                </tr>
              `
              )
              .join('')}
          </tbody>
        </table>
      </div>

      <p class="timing-explanation" style="margin-top:10px; font-size:12px;">
        ${escapeHtml(radar.disclosure)}
      </p>
    </div>
  `;
}

export function renderPriceRadarPage() {
  const data = store.priceRadarData;
  const activeCat = store.radarCategory || 'all';
  const query = (store.radarQuery || '').trim().toLowerCase();

  let items = data?.items || [];
  if (activeCat !== 'all') {
    items = items.filter((entry) => entry.product.category === activeCat);
  }
  if (query) {
    items = items.filter((entry) => {
      const p = entry.product;
      const r = entry.radar;
      return (
        p.full_name.toLowerCase().includes(query) ||
        p.brand.toLowerCase().includes(query) ||
        (r.variant_label || '').toLowerCase().includes(query) ||
        r.offers.some((o) => o.retailer.toLowerCase().includes(query))
      );
    });
  }

  return `
    <section class="page-header">
      <div class="container">
        <span class="eyebrow"><span class="dot"></span> Cross-Retailer Comparison MVP</span>
        <h1 class="section-title" style="font-size:clamp(2rem,3.4vw,2.75rem);">Price Radar</h1>
        <p class="section-desc" style="margin-top:10px; max-width:680px;">
          Compare the <strong>exact same product, model, and configuration</strong> across Amazon India, Flipkart, Croma, and Reliance Digital to identify the lowest listed price and potential savings.
        </p>

        <div class="radar-disclosure-banner">
          <span style="color:var(--accent); flex-shrink:0;">${icon('info', 18)}</span>
          <div>
            <strong>Illustrative Demo Data Notice:</strong> All retailer prices, discounts, availability statuses, and listing URLs below are demonstration entries (<code>is_demo: true</code>). TechWisee does not perform unauthorized scraping or claim live store feeds.
          </div>
        </div>

        <div class="controls-bar" style="margin-top:18px; margin-bottom:0;">
          <div class="filter-pills" style="margin-top:0;">
            <button
              type="button"
              class="pill-btn ${activeCat === 'all' ? 'active' : ''}"
              data-action="radar-cat-filter"
              data-category="all"
            >
              All Covered (${(data?.items || []).length})
            </button>
            ${store.categories
              .map(
                (c) => `
                <button
                  type="button"
                  class="pill-btn ${activeCat === c.id ? 'active' : ''}"
                  data-action="radar-cat-filter"
                  data-category="${escapeHtml(c.id)}"
                >
                  ${escapeHtml(c.name)}
                </button>
              `
              )
              .join('')}
          </div>

          <input
            type="search"
            class="text-input"
            style="min-width:240px;"
            placeholder="Filter model, variant, or retailer..."
            value="${escapeHtml(store.radarQuery || '')}"
            data-action="radar-search-input"
          />
        </div>
      </div>
    </section>

    <section style="padding-bottom:84px;">
      <div class="container">
        ${
          store.featureErrors?.priceRadar
            ? `
            <div class="fallback-panel">
              <h3 style="margin:0 0 8px;">Unable to load Price Radar data</h3>
              <p style="color:var(--ink-secondary); margin:0 0 16px;">${escapeHtml(store.featureErrors.priceRadar)}</p>
              <button type="button" class="btn btn-primary btn-sm" data-action="retry-price-radar">Retry Price Radar</button>
            </div>
          `
            : items.length === 0
              ? `
            <div class="profile-card" style="text-align:center; padding:42px;">
              <h3 style="margin:0 0 8px;">No matching Price Radar entries</h3>
              <p style="color:var(--ink-secondary); margin:0 0 16px;">Try clearing your category or text filter to view all ${data?.total || 0} covered products.</p>
              <button type="button" class="btn btn-secondary" data-action="radar-reset-filters">Reset Filters</button>
            </div>
          `
              : `
            <div class="radar-list">
              ${items
                .map(({ product: p, radar }) => {
                  const lowest = radar.lowest_offer;
                  const isAlertOn = store.priceAlerts.includes(p.id);
                  return `
                    <article class="radar-item-card">
                      <div class="radar-item-head">
                        <div class="radar-item-id">
                          <img src="${escapeHtml(p.image)}" alt="${escapeHtml(p.full_name)}" class="radar-item-thumb" loading="lazy" />
                          <div>
                            <span class="mono" style="font-size:11px; color:var(--ink-muted); text-transform:uppercase;">${escapeHtml(p.brand)} · ${escapeHtml(p.category)}</span>
                            <h2 style="font-family:var(--font-display); font-size:21px; margin:2px 0 4px;">${escapeHtml(p.full_name)}</h2>
                            <div class="tag" style="font-size:12px; padding:3px 9px;">Exact Variant: ${escapeHtml(radar.variant_label)}</div>
                          </div>
                        </div>

                        <div class="radar-item-summary">
                          ${
                            lowest
                              ? `<div>
                                  <div class="mono" style="font-size:11px; color:var(--ink-muted);">LOWEST DEMO PRICE (${escapeHtml(lowest.retailer)})</div>
                                  <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-top:2px;">
                                    <span class="price-block">${formatINR(lowest.price)}</span>
                                    ${radar.potential_savings > 0 ? `<span class="savings-pill">Save ${formatINR(radar.potential_savings)}</span>` : ''}
                                  </div>
                                </div>`
                              : ''
                          }
                          <div style="display:flex; gap:8px; flex-wrap:wrap;">
                            <button type="button" class="btn btn-primary btn-sm" data-action="open-product" data-id="${escapeHtml(p.id)}">
                              Specs &amp; Best Time
                            </button>
                            <button
                              type="button"
                              class="btn ${isAlertOn ? 'btn-accent' : 'btn-secondary'} btn-sm"
                              data-action="toggle-price-alert"
                              data-id="${escapeHtml(p.id)}"
                            >
                              ${icon('bell', 14)} ${isAlertOn ? 'Alert Saved' : 'Price Alert'}
                            </button>
                          </div>
                        </div>
                      </div>

                      ${renderPriceRadarTable(radar, p.full_name)}
                    </article>
                  `;
                })
                .join('')}
            </div>
          `
        }
      </div>
    </section>
  `;
}
