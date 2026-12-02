import { icon } from '../icons.js';
import { escapeHtml, formatINR, store } from '../state.js';

const TIER_LABELS = {
  exact: 'Exact Match',
  exact_brand: 'Brand Match',
  exact_category: 'Category Match',
  spec_match: 'Spec Match',
  partial: 'Partial Match',
  fuzzy: 'Spelling / Close Match',
  popular: 'Popular Pick',
};

function renderSearchProductCard(p, showTier = true) {
  const isCompared = store.compareIds.includes(p.id);
  const tierLabel = TIER_LABELS[p.match_tier] || 'Match';
  return `
    <article class="disc-card">
      <div class="disc-media" data-action="open-product" data-id="${escapeHtml(p.id)}" role="button" tabindex="0">
        <img src="${escapeHtml(p.image)}" alt="${escapeHtml(p.full_name)}" loading="lazy" />
        ${showTier ? `<span class="disc-badge">${escapeHtml(tierLabel)}</span>` : ''}
      </div>
      <div class="disc-body">
        <div class="disc-meta-row">
          <span class="mono" style="text-transform:uppercase;">${escapeHtml(p.brand)} · ${escapeHtml(p.category)}</span>
          <span class="mono" style="display:inline-flex; align-items:center; gap:4px; color:var(--ink-secondary);">
            ${icon('star', 12)} ${p.rating}
          </span>
        </div>
        <h3 class="disc-title">
          <button type="button" class="disc-title-btn" data-action="open-product" data-id="${escapeHtml(p.id)}">
            ${escapeHtml(p.full_name)}
          </button>
        </h3>
        <p class="disc-reason">${escapeHtml(p.description)}</p>
        <div class="disc-footer">
          <div>
            <div class="disc-price">${formatINR(p.price)}</div>
            ${
              p.has_price_radar && p.radar_lowest_price
                ? `<div class="disc-radar-hint">${icon('trending-down', 12)} Radar from ${formatINR(p.radar_lowest_price)}</div>`
                : `<div class="mono" style="font-size:11px; color:var(--ink-muted);">Reference price (Demo)</div>`
            }
          </div>
          <div style="display:flex; gap:6px; align-items:center;">
            <button
              type="button"
              class="icon-btn"
              style="width:32px; height:32px;"
              data-action="toggle-compare"
              data-id="${escapeHtml(p.id)}"
              data-category="${escapeHtml(p.category)}"
              title="${isCompared ? 'Remove from compare' : 'Add to compare'}"
              aria-label="${isCompared ? 'Remove from compare' : 'Add to compare'}"
            >
              ${icon('git-compare', 14)}
            </button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="open-product" data-id="${escapeHtml(p.id)}">
              Details
            </button>
          </div>
        </div>
      </div>
    </article>
  `;
}

export function renderSearchPage() {
  const data = store.searchPageData;
  const q = store.searchPageQuery || '';
  const activeCat = store.searchPageCategory || 'all';
  const suggestions = data?.suggested_queries || [
    { query: 'MacBook Air M3', label: 'MacBook Air M3' },
    { query: 'iPhone 16 Pro', label: 'iPhone 16 Pro' },
    { query: 'OLED TV', label: 'OLED TV' },
    { query: 'Sony XM5', label: 'Sony XM5' },
    { query: 'RTX 4070', label: 'RTX 4070' },
  ];

  const exact = data?.exact_matches || [];
  const similar = data?.similar_in_category || [];
  const alternatives = data?.cross_brand_alternatives || [];
  const prompt = data?.personalization_prompt;
  const searchErr = store.featureErrors?.search || '';
  const primaryCatName =
    store.categories.find((c) => c.id === data?.primary_category)?.name ||
    data?.primary_category ||
    'Category';

  return `
    <section class="page-header" style="padding-bottom:24px;">
      <div class="container">
        <span class="eyebrow"><span class="dot"></span> TechWisee Product Discovery</span>
        <h1 class="section-title" style="margin-top:8px;">Search Electronics</h1>

        <form class="hero-search-form" style="margin:18px 0 14px; max-width:780px;" data-action="search-page-submit" role="search">
          <span class="hero-search-icon">${icon('search', 19)}</span>
          <input
            id="search-page-input"
            type="search"
            class="hero-search-input"
            placeholder="Search by product, brand, model number (e.g. xm5, rtx4070), or spec..."
            value="${escapeHtml(q)}"
            data-action="search-page-input"
            autocomplete="off"
          />
          <button type="submit" class="btn btn-accent">Search</button>
        </form>

        <div class="filter-pills" style="margin-top:10px;">
          <button
            type="button"
            class="pill-btn ${activeCat === 'all' ? 'active' : ''}"
            data-action="search-page-cat"
            data-category="all"
          >
            All Categories
          </button>
          ${store.categories
            .map(
              (c) => `
              <button
                type="button"
                class="pill-btn ${activeCat === c.id ? 'active' : ''}"
                data-action="search-page-cat"
                data-category="${escapeHtml(c.id)}"
              >
                ${escapeHtml(c.name)}
              </button>
            `
            )
            .join('')}
        </div>
      </div>
    </section>

    <section style="padding-bottom:76px;">
      <div class="container">
        ${
          data?.did_you_mean && q
            ? `<div class="search-hint-bar">
                <span>Showing close matches for <strong>"${escapeHtml(q)}"</strong> — try:</span>
                <button type="button" class="suggest-chip" data-action="search-suggestion" data-query="${escapeHtml(data.did_you_mean)}">
                  ${escapeHtml(data.did_you_mean)}
                </button>
              </div>`
            : ''
        }

        ${
          searchErr
            ? `
            <div class="fallback-panel" style="margin-bottom:24px;">
              <h2 style="margin:0 0 6px; font-size:19px;">Search temporarily unavailable</h2>
              <p style="color:var(--ink-secondary); margin:0 0 14px;">${escapeHtml(searchErr)}</p>
              <button type="button" class="btn btn-primary btn-sm" data-action="retry-search-page">Retry Search</button>
            </div>
          `
            : exact.length === 0
              ? `
            <div class="profile-card" style="padding:36px; text-align:center; margin-bottom:24px;">
              <h2 style="font-family:var(--font-display); margin:0 0 8px;">No matching electronics found for "${escapeHtml(q)}"</h2>
              <p style="color:var(--ink-secondary); max-width:560px; margin:0 auto 18px;">
                Check spelling, try a shorter model token (like <code>XM5</code>, <code>M3</code>, or <code>RTX 4070</code>), or jump into one of these popular searches:
              </p>
              <div class="hero-suggestions" style="justify-content:center;">
                ${suggestions
                  .map(
                    (s) => `
                    <button type="button" class="suggest-chip" data-action="search-suggestion" data-query="${escapeHtml(s.query)}">
                      ${escapeHtml(s.label)}
                    </button>
                  `
                  )
                  .join('')}
              </div>
            </div>
          `
              : `
            <div style="margin-bottom:40px;">
              <div class="search-section-head">
                <h2 style="font-family:var(--font-display); font-size:21px; margin:0;">
                  ${q ? `Direct &amp; Exact Matches (${exact.length})` : 'Popular Catalog Electronics'}
                </h2>
                <span class="mono" style="font-size:12px; color:var(--ink-muted);">Exact matches ranked first</span>
              </div>
              <div class="discoveries-grid">
                ${exact.map((p) => renderSearchProductCard(p, Boolean(q))).join('')}
              </div>
            </div>
          `
        }

        ${
          !searchErr && similar.length > 0
            ? `
            <div style="margin-bottom:40px;">
              <div class="search-section-head">
                <h2 style="font-family:var(--font-display); font-size:20px; margin:0;">
                  Similar Products in ${escapeHtml(primaryCatName)}
                </h2>
                <span class="mono" style="font-size:12px; color:var(--ink-muted);">Comparable price &amp; quality tier</span>
              </div>
              <div class="discoveries-grid">
                ${similar.map((p) => renderSearchProductCard(p, false)).join('')}
              </div>
            </div>
          `
            : ''
        }

        ${
          alternatives.length > 0
            ? `
            <div style="margin-bottom:40px;">
              <div class="search-section-head">
                <h2 style="font-family:var(--font-display); font-size:20px; margin:0;">
                  Alternatives from Other Brands
                </h2>
                <span class="mono" style="font-size:12px; color:var(--ink-muted);">Cross-brand options worth comparing</span>
              </div>
              <div class="discoveries-grid">
                ${alternatives.map((p) => renderSearchProductCard(p, false)).join('')}
              </div>
            </div>
          `
            : ''
        }

        ${
          prompt
            ? `
            <div class="match-banner" style="padding:28px 32px;">
              <div>
                <span class="eyebrow"><span class="dot"></span> Optional Personalization</span>
                <h3 style="font-family:var(--font-display); font-size:22px; margin:8px 0 6px;">${escapeHtml(prompt.title)}</h3>
                <p style="margin:0; color:var(--ink-secondary); max-width:580px; font-size:14.5px;">${escapeHtml(prompt.description)}</p>
              </div>
              <div>
                <button
                  type="button"
                  class="btn btn-accent btn-lg"
                  data-action="${prompt.category_id ? 'start-category' : 'go-match'}"
                  ${prompt.category_id ? `data-category="${escapeHtml(prompt.category_id)}"` : ''}
                >
                  ${escapeHtml(prompt.cta_label)} ${icon('arrow-right', 17)}
                </button>
              </div>
            </div>
          `
            : ''
        }
      </div>
    </section>
  `;
}
