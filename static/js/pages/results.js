import { getCategoryDisplayName } from '../components/product_card.js';
import { icon } from '../icons.js';
import { formatSpecValue, humanizeSpecKey } from '../specs.js';
import { escapeHtml, formatINR, store } from '../state.js';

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
    items.sort((a, b) => a.price - b.price);
  } else if (store.sortBy === 'price_desc') {
    items.sort((a, b) => b.price - a.price);
  } else if (store.sortBy === 'rating_desc') {
    items.sort((a, b) => b.rating - a.rating);
  } else {
    items.sort((a, b) => b.match_score - a.match_score);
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
          return `
            <article class="rec-card ${rank === 1 ? 'rank-1' : ''}">
              <div
                class="rec-media"
                data-action="open-product"
                data-id="${escapeHtml(p.id)}"
                role="button"
                tabindex="0"
                aria-label="View details for ${escapeHtml(p.full_name)}"
              >
                <img src="${escapeHtml(p.image)}" alt="${escapeHtml(p.full_name)}" loading="lazy" />
                <span class="rank-badge ${rank === 1 ? 'top' : ''}">
                  #${rank} ${rank === 1 ? 'Top Match' : 'Match'}
                </span>
              </div>

              <div class="rec-body">
                <div>
                  <div class="rec-meta-row">
                    <span class="rec-brand">${escapeHtml(p.brand)} &middot; ${escapeHtml(catName)}</span>
                    <span
                      class="product-card-rating"
                      title="Illustrative catalogue rating (${p.review_count} demo entries) — not verified customer reviews"
                    >
                      ${icon('star', 13)} ${p.rating} <span class="rating-demo-tag">Demo (${p.review_count})</span>
                    </span>
                  </div>
                  <h2 class="rec-title">
                    <button type="button" class="product-card-title-btn" data-action="open-product" data-id="${escapeHtml(p.id)}">
                      ${escapeHtml(p.full_name)}
                    </button>
                  </h2>
                  <p class="rec-desc">${escapeHtml(p.description)}</p>
                </div>

                <div class="spec-chips">
                  ${chips.map((c) => `<span class="spec-chip" title="${escapeHtml(c.label)}">${escapeHtml(c.text)}</span>`).join('')}
                </div>

                <div>
                  <div class="rec-reasons-heading">Why TechWisee matched this</div>
                  <ul class="reason-list">
                    ${p.reasons.map((r) => `<li><span style="color:var(--emerald); flex-shrink:0; margin-top:2px;">${icon('check', 14)}</span><span>${escapeHtml(r)}</span></li>`).join('')}
                  </ul>
                </div>
              </div>

              <div class="rec-aside">
                <div class="score-pill">
                  <div>
                    <div class="score-label">Match Score</div>
                    <div class="score-sub">Spec &amp; Vector Fit</div>
                  </div>
                  <div class="score-num">${p.match_score}%</div>
                </div>

                <div>
                  <div class="price-block">${formatINR(p.price)}</div>
                  <div class="demo-price-note">${p.reference_price_type === 'importer_estimate' ? 'Estimated Import Price (Demo)' : 'Demo Reference Price (INR)'}</div>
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
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    data-action="demo-purchase-link"
                    data-url="${escapeHtml(p.purchase_url)}"
                    data-name="${escapeHtml(p.full_name)}"
                  >
                    Retail Info (Demo) ${icon('external-link', 13)}
                  </button>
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
              Relaxing just one constraint below will immediately unlock matching demonstration products:
            </p>

            <div class="diag-grid">
              ${fallback.diagnostics
                .map(
                  (d) => `
                  <div class="diag-card">
                    <span class="tag tag-strict">${escapeHtml(d.constraint)}</span>
                    <div style="font-size:13.5px; color:var(--ink-secondary);">${escapeHtml(d.relax_hint)}</div>
                    <div style="font-size:12.5px; color:var(--emerald); font-weight:600;">
                      Unlocks ${d.unlocks_count} ${d.unlocks_count === 1 ? 'model' : 'models'}
                    </div>
                    <button
                      type="button"
                      class="btn btn-secondary btn-sm"
                      data-action="relax-constraint"
                      data-qid="${escapeHtml(d.question_id)}"
                      ${d.unlocks_count === 0 ? 'disabled' : ''}
                    >
                      Relax &amp; Re-run
                    </button>
                  </div>
                `
                )
                .join('')}
            </div>

            <h3 style="font-family:var(--font-display); font-size:18px; margin:0 0 12px;">
              Closest Near-Matches (Violated Constraints Clearly Labeled)
            </h3>
            <div class="results-list">
              ${fallback.relaxed_alternatives
                .map(
                  (p) => `
                  <div class="rec-card">
                    <div class="rec-media" data-action="open-product" data-id="${escapeHtml(p.id)}" role="button" tabindex="0">
                      <img src="${escapeHtml(p.image)}" alt="${escapeHtml(p.full_name)}" />
                      <span class="rank-badge">Near Match</span>
                    </div>
                    <div class="rec-body">
                      <div>
                        <span class="rec-brand">${escapeHtml(p.brand)} &middot; Demo Data</span>
                        <h3 class="rec-title">
                          <button type="button" class="product-card-title-btn" data-action="open-product" data-id="${escapeHtml(p.id)}">
                            ${escapeHtml(p.full_name)}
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
                        <div class="price-block">${formatINR(p.price)}</div>
                        <div class="demo-price-note">${p.reference_price_type === 'importer_estimate' ? 'Estimated Import Price (Demo)' : 'Demo Reference Price (INR)'}</div>
                      </div>
                      <button type="button" class="btn btn-primary btn-sm" data-action="open-product" data-id="${escapeHtml(p.id)}">View Details</button>
                    </div>
                  </div>
                `
                )
                .join('')}
            </div>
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
            <span class="eyebrow"><span class="dot"></span> ${escapeHtml(profile.persona.title)} &middot; ${res.matched_count} Qualified of ${res.total_catalog_count} Demo Models</span>
            <h1 class="section-title" style="margin-top:6px;">Top ${escapeHtml(profile.category_name)} Recommendations</h1>
            <div class="tag-list" style="margin-top:10px;">
              <span class="tag">${escapeHtml(profile.purpose_label)}</span>
              <span class="tag ${profile.budget_strict ? 'tag-strict' : ''}">Budget: ${escapeHtml(profile.budget_label)}</span>
              ${profile.key_priorities.slice(0, 3).map((k) => `<span class="tag tag-optimal">${escapeHtml(k)}</span>`).join('')}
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
              <option value="best_match" ${store.sortBy === 'best_match' ? 'selected' : ''}>Best Match Score</option>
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
              Demo Reference Catalog (&rupee; INR) &middot; Rule + Cosine Scoring
            </span>
          </div>
        </div>

        <div id="results-cards-container">
          ${renderResultsCards(res)}
        </div>

        <div style="margin-top:28px; padding:18px 22px; border-radius:var(--radius-md); background:var(--surface); border:1px solid var(--border); font-size:13.5px; color:var(--ink-secondary);">
          <strong>Methodology Note:</strong> ${escapeHtml(res.methodology.engine)}. Match percentages combine configurable category weights with Scikit-learn cosine similarity over min-max normalized demonstration specifications—not a trained machine learning model.
        </div>
      </div>
    </section>
  `;
}
