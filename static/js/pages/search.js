import { renderProductCard } from '../components/product_card.js';
import { icon } from '../icons.js';
import { escapeHtml, store } from '../state.js';

const TIER_LABELS = {
  exact: 'Exact Match',
  exact_brand: 'Brand Match',
  exact_category: 'Category Match',
  spec_match: 'Spec Match',
  partial: 'Partial Match',
  fuzzy: 'Close Match',
  popular: 'Popular Pick',
};

function renderSearchProductCard(p, showTier = true) {
  const tierLabel = showTier ? TIER_LABELS[p.match_tier] || 'Match' : '';
  return renderProductCard(p, {
    badge: tierLabel,
    summaryText: p.description,
    hasPriceRadar: p.has_price_radar,
    radarLowestPrice: p.radar_lowest_price,
  });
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

  const activeCatObj = activeCat !== 'all' ? store.categories.find((c) => c.id === activeCat) : null;
  const activeCatName = activeCatObj?.name || 'Electronics';

  return `
    <section class="page-header" style="padding-bottom:24px;">
      <div class="container">
        <span class="eyebrow"><span class="dot"></span> ${q ? 'TechWisee Product Discovery' : activeCatObj ? 'Category Catalog Browser' : 'TechWisee Product Discovery'}</span>
        <h1 class="section-title" style="margin-top:8px;">${!q && activeCatObj ? `Explore ${escapeHtml(activeCatName)}` : 'Search Electronics'}</h1>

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

    <section style="padding-bottom:84px;">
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
            <div class="profile-card" style="padding:36px; text-align:center; margin-bottom:28px;">
              <h2 style="font-family:var(--font-display); margin:0 0 8px;">No matching electronics found for "${escapeHtml(q)}"</h2>
              <p style="color:var(--ink-secondary); max-width:560px; margin:0 auto 18px;">
                Check spelling, try a shorter model token (like <code>XM5</code>, <code>M3</code>, or <code>RTX 4070</code>), or jump into one of these popular searches:
              </p>
              <div class="hero-suggestions" style="justify-content:center; margin-bottom:0;">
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
            <div class="search-tier-section">
              <div class="search-section-head">
                <div>
                  <span class="search-tier-kicker">${q ? 'Primary Results' : activeCatObj ? `${escapeHtml(activeCatName)} Directory` : 'Catalog Overview'}</span>
                  <h2 class="search-tier-title">
                    ${q ? 'Direct &amp; Exact Matches' : activeCatObj ? `All ${escapeHtml(activeCatName)}` : 'Popular Catalog Electronics'}
                    <span class="search-tier-count">${exact.length}</span>
                  </h2>
                </div>
                <span class="search-tier-note">${q ? 'Exact model, brand, and spec matches ranked first' : 'Sorted by reference rating and popularity'}</span>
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
            <div class="search-tier-section">
              <div class="search-section-head">
                <div>
                  <span class="search-tier-kicker">Peer Comparison</span>
                  <h2 class="search-tier-title">
                    Similar Products in ${escapeHtml(primaryCatName)}
                    <span class="search-tier-count">${similar.length}</span>
                  </h2>
                </div>
                <span class="search-tier-note">Comparable price bracket &amp; quality tier</span>
              </div>
              <div class="discoveries-grid">
                ${similar.map((p) => renderSearchProductCard(p, false)).join('')}
              </div>
            </div>
          `
            : ''
        }

        ${
          !searchErr && alternatives.length > 0
            ? `
            <div class="search-tier-section">
              <div class="search-section-head">
                <div>
                  <span class="search-tier-kicker">Cross-Brand Discovery</span>
                  <h2 class="search-tier-title">
                    Alternatives from Other Brands
                    <span class="search-tier-count">${alternatives.length}</span>
                  </h2>
                </div>
                <span class="search-tier-note">Competing brands worth comparing side-by-side</span>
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
            <div class="match-banner" style="padding:28px 32px; margin-top:16px;">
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
                  <span>${escapeHtml(prompt.cta_label)}</span>
                  ${icon('arrow-right', 17)}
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
