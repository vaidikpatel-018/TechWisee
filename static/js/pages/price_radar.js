import { getCategoryDisplayName } from '../components/product_card.js';
import { icon } from '../icons.js';
import { escapeHtml, formatINR, store } from '../state.js';

function formatVerifiedTime(iso) {
  if (!iso) return 'Demo';
  const str = String(iso).replace('T', ' ').replace('+05:30', '');
  return str.slice(0, 16);
}

export function renderPriceRadarTable(radar, productName = '') {
  if (!radar || !radar.has_radar_data) {
    return `
      <div class="radar-panel radar-panel-empty">
        <div class="timing-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> Price Radar</span>
            <h3 class="pd-section-title" style="margin-top:6px;">
              ${escapeHtml(radar?.status_message || 'Cross-retailer Price Radar demo coverage is not yet configured for this model.')}
            </h3>
          </div>
          <span class="confidence-pill">${radar?.is_quarantined ? 'Variant Conflict &middot; Quarantined' : 'Demo Coverage Pending'}</span>
        </div>
        <p class="radar-disclosure-note">
          ${icon('info', 14)}
          <span>${escapeHtml(radar?.disclosure || 'TechWisee only compares identical configurations and never fabricates live retailer prices.')}</span>
        </p>
      </div>
    `;
  }

  const lowest = radar.lowest_offer;

  return `
    <div class="radar-panel">
      <div class="timing-header" style="margin-bottom:14px;">
        <div>
          <span class="eyebrow"><span class="dot"></span> Price Radar &middot; Exact Variant Comparison</span>
          <h3 class="pd-section-title" style="margin-top:6px;">
            ${escapeHtml(radar.variant_label)}
          </h3>
        </div>
        <div class="timing-badges">
          ${
            radar.potential_savings > 0
              ? `<span class="savings-pill">Save up to ${formatINR(radar.potential_savings)} across retailers</span>`
              : ''
          }
          <span class="confidence-pill">${radar.retailer_count} Retailers &middot; Demo Data</span>
        </div>
      </div>

      ${
        lowest
          ? `
        <div class="radar-lowest-callout">
          <div class="radar-lowest-main">
            <span class="lowest-badge">Lowest Demo Offer</span>
            <span class="radar-lowest-retailer">${escapeHtml(lowest.retailer)}</span>
            <span class="radar-lowest-avail">&middot; ${escapeHtml(lowest.availability)}</span>
          </div>
          <div class="radar-lowest-price-wrap">
            <span class="radar-lowest-price">${formatINR(lowest.price)}</span>
            ${
              lowest.original_price && lowest.discount_verified
                ? `<span class="radar-lowest-orig">${formatINR(lowest.original_price)}</span>`
                : ''
            }
          </div>
        </div>
      `
          : ''
      }

      <div class="radar-table-wrap">
        <table class="radar-table">
          <thead>
            <tr>
              <th>Retailer</th>
              <th>Demo Price</th>
              <th>Original</th>
              <th>Discount</th>
              <th>Availability</th>
              <th>${radar.is_demo_data ? 'Demo Timestamp (IST)' : 'Verified (IST)'}</th>
              <th class="radar-col-action"><span class="sr-only">Retail Link</span></th>
            </tr>
          </thead>
          <tbody>
            ${radar.offers
              .map(
                (o) => `
                <tr class="${o.is_lowest ? 'lowest-row' : ''}">
                  <td data-label="Retailer">
                    <div class="radar-cell-retailer">
                      <strong>${escapeHtml(o.retailer)}</strong>
                      ${o.is_lowest ? '<span class="lowest-badge">Lowest</span>' : ''}
                    </div>
                  </td>
                  <td data-label="Demo Price" class="radar-cell-price">${formatINR(o.price)}</td>
                  <td data-label="Original" class="radar-cell-orig">
                    ${o.original_price ? `<span class="radar-strike">${formatINR(o.original_price)}</span>` : '<span class="radar-muted">&mdash;</span>'}
                  </td>
                  <td data-label="Discount">
                    ${
                      o.discount_verified && o.discount_pct
                        ? `<span class="discount-tag">${o.discount_pct}% off (Demo)</span>`
                        : `<span class="radar-muted">Not verified</span>`
                    }
                  </td>
                  <td data-label="Availability" class="radar-cell-avail">${escapeHtml(o.availability)}</td>
                  <td data-label="${radar.is_demo_data ? 'Timestamp' : 'Verified'}" class="radar-cell-time mono">${escapeHtml(formatVerifiedTime(o.last_verified))}</td>
                  <td data-label="Action" class="radar-cell-action">
                    <button
                      type="button"
                      class="btn btn-ghost btn-sm"
                      data-action="demo-purchase-link"
                      data-url="${escapeHtml(o.listing_url)}"
                      data-name="${escapeHtml(`${productName || 'Product'} (${o.retailer})`)}"
                    >
                      <span>Demo Link</span>
                      ${icon('external-link', 13)}
                    </button>
                  </td>
                </tr>
              `
              )
              .join('')}
          </tbody>
        </table>
      </div>

      <p class="radar-disclosure-note">
        ${icon('info', 14)}
        <span>${escapeHtml(radar.disclosure)}</span>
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
            aria-label="Filter Price Radar entries"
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
                  const categoryName = getCategoryDisplayName(p.category);
                  return `
                    <article class="radar-item-card">
                      <div class="radar-item-head">
                        <div class="radar-item-id">
                          <img
                            src="${escapeHtml(p.image)}"
                            alt="${escapeHtml(p.full_name)}"
                            class="radar-item-thumb"
                            loading="lazy"
                            data-action="open-product"
                            data-id="${escapeHtml(p.id)}"
                            role="button"
                            tabindex="0"
                          />
                          <div>
                            <div class="product-card-kicker">${escapeHtml(p.brand)} &middot; ${escapeHtml(categoryName)}</div>
                            <h2 class="radar-item-title">
                              <button type="button" class="product-card-title-btn" data-action="open-product" data-id="${escapeHtml(p.id)}">
                                ${escapeHtml(p.full_name)}
                              </button>
                            </h2>
                            <div class="tag" style="font-size:12.5px; padding:3px 10px;">Exact Variant: ${escapeHtml(radar.variant_label)}</div>
                          </div>
                        </div>

                        <div class="radar-item-summary">
                          ${
                            lowest
                              ? `<div>
                                  <div class="radar-summary-label">Lowest demo price (${escapeHtml(lowest.retailer)})</div>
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
                              class="btn btn-secondary btn-sm ${isAlertOn ? 'is-active' : ''}"
                              data-action="toggle-price-alert"
                              data-id="${escapeHtml(p.id)}"
                              aria-pressed="${isAlertOn}"
                            >
                              ${icon('bell', 14)} ${isAlertOn ? 'Alert Active' : 'Price Alert'}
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
