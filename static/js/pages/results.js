import { getCategoryDisplayName } from '../components/product_card.js';
import { icon } from '../icons.js';
import { formatSpecValue, humanizeSpecKey } from '../specs.js';
import {
  escapeHtml,
  formatCollectorPriceState,
  formatExternalPriceNote,
  formatINR,
  formatProductPrice,
  getProductTitle,
  store,
} from '../state.js';

function getSpecChips(product, catDetail) {
  const keys = (catDetail && catDetail.spec_highlights) || Object.keys(product.specs).slice(0, 5);
  return keys
    .map((k) => {
      const raw = product.specs[k];
      if (raw === undefined || raw === null || raw === '') return null;
      let text = formatSpecValue(k, raw, product.specs, true);
      if (k === 'ram_gb') text = `${raw} GB RAM`;
      if (k === 'storage_gb' && product.category === 'laptops') text = `${text} SSD`;
      if (k === 'anc_score') text = `ANC ${raw}/10`;
      if (k === 'noise_rejection_score') text = `Noise Rej ${raw}/10`;
      if (k === 'hot_swappable') text = `Hot-swap: ${raw}`;
      return { label: humanizeSpecKey(k), text };
    })
    .filter(Boolean)
    .slice(0, 5);
}

function sortKnownNumbers(a, b, direction) {
  if (!Number.isFinite(a)) return Number.isFinite(b) ? 1 : 0;
  if (!Number.isFinite(b)) return -1;
  return direction * (a - b);
}

function filterAndSortItems(res) {
  let items = (res.recommendations || []).map((p, idx) => ({
    ...p,
    _matchRank: idx + 1,
  }));

  if (store.brandFilter !== 'all') {
    items = items.filter((p) => p.brand === store.brandFilter);
  }
  if (store.searchQuery.trim()) {
    const q = store.searchQuery.trim().toLowerCase();
    items = items.filter((p) => {
      if (
        p.full_name.toLowerCase().includes(q) ||
        p.brand.toLowerCase().includes(q) ||
        p.description.toLowerCase().includes(q)
      ) {
        return true;
      }
      if (p.specs && Object.values(p.specs).some((v) => v !== null && v !== undefined && String(v).toLowerCase().includes(q))) {
        return true;
      }
      if (p.highlights && p.highlights.some((h) => h.toLowerCase().includes(q))) {
        return true;
      }
      return false;
    });
  }

  if (store.sortBy === 'price_asc') {
    items.sort((a, b) => sortKnownNumbers(a.effective_price ?? a.price, b.effective_price ?? b.price, 1));
  } else if (store.sortBy === 'price_desc') {
    items.sort((a, b) => sortKnownNumbers(a.effective_price ?? a.price, b.effective_price ?? b.price, -1));
  } else if (store.sortBy === 'rating_desc') {
    items.sort((a, b) => sortKnownNumbers(a.rating, b.rating, -1));
  } else {
    items.sort((a, b) => (a.rank || a._matchRank) - (b.rank || b._matchRank));
  }

  return items;
}

export function renderResultsCards(res) {
  const items = filterAndSortItems(res);
  if (items.length === 0) {
    return `
      <div class="profile-card" style="text-align:center; padding:42px;">
        <h3 style="margin:0 0 8px;">No matches for current filter</h3>
        <p style="color:var(--ink-secondary); margin:0 0 16px;">Clear your brand or keyword filter to see all ${res.recommendations.length} recommendations.</p>
        <button type="button" class="btn btn-secondary" data-action="clear-result-filters">Reset Filters</button>
      </div>
    `;
  }

  return `
    <div class="results-list">
      ${items
        .map((p) => {
          const isCompared = store.compareIds.includes(p.id);
          const chips = getSpecChips(p, store.categoryDetail);
          const rank = p._matchRank;
          const catName = getCategoryDisplayName(p.category);
          const title = getProductTitle(p);
          return `
            <article class="rec-card ${rank === 1 ? 'rank-1' : ''}">
              <div
                class="rec-media"
                data-action="open-product"
                data-id="${escapeHtml(p.id)}"
                role="button"
                tabindex="0"
                aria-label="View details for ${escapeHtml(title)}"
              >
                <img src="${escapeHtml(p.image)}" alt="${escapeHtml(title)}" loading="lazy" />
                <span class="rank-badge ${rank === 1 ? 'top' : ''}">
                  #${rank} ${rank === 1 ? 'Top Match' : 'Match'}
                </span>
              </div>

              <div class="rec-body">
                <div>
                  <div class="rec-meta-row">
                    <span class="rec-brand">${escapeHtml(p.brand)} &middot; ${escapeHtml(catName)}</span>
                    ${Number.isFinite(p.rating) ? `<span class="product-card-rating"
                      ${p.is_demo === false ? '' : 'title="Illustrative catalogue rating — not verified customer reviews"'}>
                      ${icon('star', 13)} ${p.rating}${p.is_demo === false ? '' : ` <span class="rating-demo-tag">Demo${Number.isFinite(p.review_count) ? ` (${p.review_count})` : ''}</span>`}
                    </span>` : ''}
                  </div>
                  <h2 class="rec-title">
                    <button type="button" class="product-card-title-btn" data-action="open-product" data-id="${escapeHtml(p.id)}">
                      ${escapeHtml(title)}
                    </button>
                  </h2>
                  <p class="rec-desc">${escapeHtml(p.description)}</p>
                </div>

                <div class="spec-chips">
                  ${chips.map((c) => `<span class="spec-chip" title="${escapeHtml(c.label)}">${escapeHtml(c.text)}</span>`).join('')}
                </div>

                <div>
                  <div class="rec-reasons-heading">Why TechWisee recommended this</div>
                  <ul class="reason-list">
                    ${(p.reasons || []).slice(0, 3).map((r) => `<li><span style="color:var(--emerald); flex-shrink:0; margin-top:2px;">${icon('check', 14)}</span><span>${escapeHtml(r)}</span></li>`).join('')}
                  </ul>
                  ${
                    p.compromise_note
                      ? `<div class="rec-compromise">${icon('info', 14)}<span>${escapeHtml(p.compromise_note)}</span></div>`
                      : ''
                  }
                </div>
              </div>

              <div class="rec-aside">
                <div>
                  <div class="price-block">${formatProductPrice(p)}</div>
                  ${p.collector_price
                    ? (() => {
                        const cs = formatCollectorPriceState(p.collector_price);
                        return `<div class="demo-price-note">${escapeHtml([cs.badge, cs.note, cs.refreshNote, cs.movementNote].filter(Boolean).join(' · '))}</div>`;
                      })()
                    : p.price_resolution?.is_verified_offer
                      ? `<div class="demo-price-note">Verified Retailer Listing (${escapeHtml(p.price_resolution.retailer || 'External')}${p.price_resolution.last_verified ? ` &middot; Verified ${escapeHtml(p.price_resolution.last_verified)}` : ''})</div>`
                      : p.is_demo === false
                        ? `<div class="demo-price-note">${escapeHtml(formatExternalPriceNote(p))}</div>`
                        : Number.isFinite(p.effective_price ?? p.price) ? `<div class="demo-price-note">${
                          p.price_resolution?.is_stale_fallback
                            ? `Demo Reference Price (prior external quote${p.price_resolution.last_verified ? ` dated ${escapeHtml(p.price_resolution.last_verified)}` : ''} stale)`
                            : p.reference_price_type === 'importer_estimate'
                              ? 'Estimated Import Price (Demo)'
                              : 'Demo Reference Price (INR)'
                        }</div>` : ''}
                </div>

                <div class="rec-actions">
                  <button type="button" class="btn btn-primary btn-sm" data-action="open-product" data-id="${escapeHtml(p.id)}">
                    View Details
                  </button>
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm ${isCompared ? 'is-active' : ''}"
                    data-action="toggle-compare"
                    data-id="${escapeHtml(p.id)}"
                    data-category="${escapeHtml(p.category)}"
                    aria-pressed="${isCompared}"
                  >
                    ${icon(isCompared ? 'check' : 'git-compare', 14)} ${isCompared ? 'In Compare List' : 'Add to Compare'}
                  </button>
                  ${p.collector_price && formatCollectorPriceState(p.collector_price).purchaseLink ? `<a
                    class="btn btn-ghost btn-sm"
                    href="${escapeHtml(formatCollectorPriceState(p.collector_price).purchaseLink)}"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    View Retailer Listing ${icon('external-link', 13)}
                  </a>` : p.purchase_url && p.is_demo !== false ? `<button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    data-action="demo-purchase-link"
                    data-url="${escapeHtml(p.purchase_url)}"
                    data-name="${escapeHtml(title)}"
                  >
                    Retail Info (Demo) ${icon('external-link', 13)}
                  </button>` : ''}
                </div>
              </div>
            </article>
          `;
        })
        .join('')}
    </div>
  `;
}

export function renderResults() {
  const res = store.results;
  if (!res) {
    return `
      <div class="container" style="padding:60px 24px;">
        <div class="profile-card">
          <h2>No recommendations generated yet</h2>
          <p style="color:var(--ink-secondary);">Start a guided Find My Match consultation to receive tailored hardware matches.</p>
          <button type="button" class="btn btn-accent" data-action="go-match">Start Find My Match</button>
        </div>
      </div>
    `;
  }

  const profile = res.profile;
  const fallback = res.fallback || { triggered: false };

  if (fallback.reason === 'insufficient_evidence') {
    return `
      <section class="results-shell">
        <div class="container">
          <div class="profile-card">
            <h1 class="section-title">No reliable matches yet</h1>
            <p>${escapeHtml(fallback.message)}</p>
            <button type="button" class="btn btn-secondary" data-action="browse-category" data-category="${escapeHtml(res.category_id)}">Browse products</button>
          </div>
        </div>
      </section>
    `;
  }

  if (fallback.triggered) {
    return `
      <section class="results-shell">
        <div class="container">
          <div class="results-banner">
            <div>
              <span class="eyebrow"><span class="dot"></span> Constraint Conflict Detected</span>
              <h1 class="section-title" style="margin-top:6px;">No ${escapeHtml(profile.category_name)} matched all strict rules</h1>
              <p style="color:var(--ink-secondary); margin:6px 0 0;">
                Instead of sneaking in products that break your requirements, here is exactly what restricted the catalog.
              </p>
            </div>
            <div style="display:flex; gap:10px; flex-wrap:wrap;">
              <button type="button" class="btn btn-secondary" data-action="edit-answers">${icon('edit-3', 15)} Edit Preferences</button>
              <button type="button" class="btn btn-ghost" data-action="retake-consult">${icon('rotate-ccw', 15)} Start Over</button>
              <button type="button" class="btn btn-ghost" data-action="go-match">Change Category</button>
            </div>
          </div>

          <div class="fallback-panel">
            <div style="display:flex; align-items:center; gap:10px; color:var(--amber); font-weight:700; font-size:17px;">
              ${icon('alert-triangle', 20)} Active Mandatory Constraints (${fallback.active_constraints.length})
            </div>
            <p style="color:var(--ink-secondary); margin:8px 0 0;">
              No constraints have been relaxed automatically. Approve relaxing a specific requirement below to change your active filter and re-run:
            </p>

            <div class="diag-grid">
              ${fallback.diagnostics
                .map(
                  (d) => `
                  <div class="diag-card">
                    <span class="tag tag-strict">${escapeHtml(d.constraint)}</span>
                    <div style="font-size:13.5px; color:var(--ink-secondary);">${escapeHtml(d.relax_hint)}</div>
                    <div style="font-size:12px; color:var(--ink-muted);">
                      Changes your filter: relaxes <strong>${escapeHtml(d.constraint)}</strong>
                    </div>
                    <div style="font-size:12.5px; color:var(--emerald); font-weight:600;">
                      Unlocks ${d.unlocks_count} ${d.unlocks_count === 1 ? 'model' : 'models'}
                    </div>
                    <button
                      type="button"
                      class="btn btn-secondary btn-sm"
                      data-action="relax-constraint"
                      data-qid="${escapeHtml(d.question_id)}"
                      data-label="${escapeHtml(d.constraint)}"
                      ${d.unlocks_count === 0 ? 'disabled' : ''}
                    >
                      Approve: Relax &amp; Re-run
                    </button>
                  </div>
                `
                )
                .join('')}
            </div>

            ${
              fallback.relaxed_alternatives && fallback.relaxed_alternatives.length > 0
                ? `
            <h3 style="font-family:var(--font-display); font-size:18px; margin:16px 0 6px;">
              Read-Only Near-Match Preview (Active Filter Rules Unchanged)
            </h3>
            <p style="font-size:13px; color:var(--ink-secondary); margin:0 0 12px;">
              Preview only &mdash; your active constraints remain enforced${fallback.strict_budget_enforced_in_preview ? ' and strict budget exclusions still apply' : ''}. Each unmet requirement is labeled below.
            </p>
            <div class="results-list">
              ${fallback.relaxed_alternatives
                .map(
                  (p) => `
                  <div class="rec-card">
                    <div class="rec-media" data-action="open-product" data-id="${escapeHtml(p.id)}" role="button" tabindex="0">
                      <img src="${escapeHtml(p.image)}" alt="${escapeHtml(getProductTitle(p))}" />
                      <span class="rank-badge">Preview Only</span>
                    </div>
                    <div class="rec-body">
                      <div>
                        <span class="rec-brand">${escapeHtml(p.brand)}${p.is_demo === false ? '' : ' &middot; Demo Data'}</span>
                        <h3 class="rec-title">
                          <button type="button" class="product-card-title-btn" data-action="open-product" data-id="${escapeHtml(p.id)}">
                            ${escapeHtml(getProductTitle(p))}
                          </button>
                        </h3>
                        <p class="rec-desc">${escapeHtml(p.description)}</p>
                      </div>
                      <div class="tag-list">
                        ${p.violated_constraints
                          .map((v) => `<span class="tag tag-strict">${icon('alert-triangle', 13)} ${escapeHtml(v)}</span>`)
                          .join('')}
                      </div>
                    </div>
                    <div class="rec-aside">
                      <div>
                        <div class="price-block">${formatProductPrice(p)}</div>
                        ${p.is_demo === false
                          ? `<div class="demo-price-note">${escapeHtml(formatExternalPriceNote(p))}</div>`
                          : Number.isFinite(p.price) ? `<div class="demo-price-note">${p.reference_price_type === 'importer_estimate' ? 'Estimated Import Price (Demo)' : 'Demo Reference Price (INR)'}</div>` : ''}
                      </div>
                      <button type="button" class="btn btn-primary btn-sm" data-action="open-product" data-id="${escapeHtml(p.id)}">View Details</button>
                    </div>
                  </div>
                `
                )
                .join('')}
            </div>
            `
                : fallback.near_match_count > 0 || fallback.budget_excluded_near_match_count > 0
                  ? `
            <div style="margin-top:16px; display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; padding-top:14px; border-top:1px solid var(--border);">
              <span style="font-size:13.5px; color:var(--ink-secondary);">
                ${
                  fallback.near_match_count > 0
                    ? `${fallback.near_match_count} within-budget model${fallback.near_match_count === 1 ? '' : 's'} fall outside another requirement (hidden by default).`
                    : `No models fit inside your strict budget ceiling.`
                }${
                  fallback.budget_excluded_near_match_count > 0
                    ? ` ${fallback.budget_excluded_near_match_count} model${fallback.budget_excluded_near_match_count === 1 ? '' : 's'} exceeding your strict budget stay excluded unless you explicitly approve relaxing the budget constraint above.`
                    : ''
                }
              </span>
              ${
                fallback.near_match_count > 0
                  ? `<button type="button" class="btn btn-secondary btn-sm" data-action="preview-relaxed-alternatives">
                      Preview Near-Matches (Read-Only)
                    </button>`
                  : ''
              }
            </div>
            `
                  : ''
            }
          </div>
        </div>
      </section>
    `;
  }

  const allBrands = [...new Set((res.recommendations || []).map((p) => p.brand))];

  return `
    <section class="results-shell">
      <div class="container">
        <div class="results-banner">
          <div>
            <span class="eyebrow"><span class="dot"></span> ${res.synthetic ? 'Synthetic Collector Preview · Shortlist limited to 5 candidates' : `${escapeHtml(profile.persona.title)} &middot; ${res.matched_count} qualified of ${res.total_catalog_count} models`}</span>
            <h1 class="section-title" style="margin-top:6px;">Top ${escapeHtml(profile.category_name)} Recommendations</h1>
            ${res.synthetic && res.budget_note ? `<p style="color:var(--ink-secondary); margin:6px 0 0;">${escapeHtml(res.budget_note)}</p>` : ''}
            <div class="tag-list" style="margin-top:10px;">
              ${profile.purpose_label ? `<span class="tag">${escapeHtml(profile.purpose_label)}</span>` : ''}
              <span class="tag ${profile.budget_strict ? 'tag-strict' : ''}">Budget: ${escapeHtml(profile.budget_label)} (${profile.budget_strict ? 'Strict' : 'Flexible'})</span>
              ${profile.key_priorities.slice(0, 3).map((k) => `<span class="tag tag-optimal">${escapeHtml(k)}</span>`).join('')}
              ${
                Array.isArray(store.explicitRelaxations) && store.explicitRelaxations.length > 0
                  ? store.explicitRelaxations
                      .map(
                        (rel) => `<button type="button" class="tag" style="cursor:pointer; border-style:dashed;" data-action="restore-constraint" data-qid="${escapeHtml(rel.qid)}" title="Click to restore strict constraint">Relaxed by permission: ${escapeHtml(rel.label)} &times;</button>`
                      )
                      .join('')
                  : ''
              }
            </div>
          </div>
          <div style="display:flex; gap:10px; flex-wrap:wrap;">
            <button type="button" class="btn btn-secondary" data-action="go-profile">${icon('sliders', 15)} Edit Profile</button>
            <button type="button" class="btn btn-ghost" data-action="retake-consult">${icon('rotate-ccw', 15)} New Consult</button>
            <button type="button" class="btn btn-ghost" data-action="go-match">Change Category</button>
          </div>
        </div>

        <div class="controls-bar">
          <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
            <label style="font-size:13px; color:var(--ink-muted);" for="sort-select">Sort:</label>
            <select id="sort-select" class="select-input" data-action="change-sort">
              <option value="best_match" ${store.sortBy === 'best_match' ? 'selected' : ''}>Best Overall Fit</option>
              <option value="price_asc" ${store.sortBy === 'price_asc' ? 'selected' : ''}>Price: Low to High</option>
              <option value="price_desc" ${store.sortBy === 'price_desc' ? 'selected' : ''}>Price: High to Low</option>
              <option value="rating_desc" ${store.sortBy === 'rating_desc' ? 'selected' : ''}>Illustrative Catalogue Rating (Demo)</option>
            </select>

            <label style="font-size:13px; color:var(--ink-muted); margin-left:6px;" for="brand-select">Brand:</label>
            <select id="brand-select" class="select-input" data-action="change-brand-filter">
              <option value="all" ${store.brandFilter === 'all' ? 'selected' : ''}>All Qualified Brands</option>
              ${allBrands
                .map(
                  (b) => `<option value="${escapeHtml(b)}" ${store.brandFilter === b ? 'selected' : ''}>${escapeHtml(b)}</option>`
                )
                .join('')}
            </select>
          </div>

          <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
            <input
              type="search"
              class="text-input"
              placeholder="Filter models or specs..."
              value="${escapeHtml(store.searchQuery)}"
              data-action="search-results"
              aria-label="Filter recommendations"
            />
            <span style="font-size:12px; color:var(--ink-muted);">
              Demo Reference Catalog (&rupee; INR) &middot; Weighted Utility Ranking
            </span>
          </div>
        </div>

        <div id="results-cards-container">
          ${renderResultsCards(res)}
        </div>

        <div style="margin-top:28px; padding:18px 22px; border-radius:var(--radius-md); background:var(--surface); border:1px solid var(--border); font-size:13.5px; color:var(--ink-secondary);">
          <strong>Methodology Note:</strong> ${escapeHtml(res.methodology.engine)}. Rankings combine configurable category preference weights with domain-anchored diminishing-returns curves and explicit specification coverage over demonstration reference data—not a trained machine learning model.
        </div>
      </div>
    </section>
  `;
}
