import { icon } from '../icons.js';
import { escapeHtml, formatINR, store } from '../state.js';

const LEFT_STREAM_ITEMS = [
  { img: '/static/images/cat-laptops.jpg', label: 'Laptops', category: 'laptops', size: 'tall' },
  { img: '/static/images/cat-headphones.jpg', label: 'Headphones', category: 'headphones', size: 'square' },
  { img: '/static/images/cat-monitors.jpg', label: 'Monitors', category: 'monitors', size: 'wide' },
  { img: '/static/images/cat-keyboards.jpg', label: 'Keyboards', category: 'keyboards', size: 'tall' },
  { img: '/static/images/cat-speakers.svg', label: 'Speakers', category: 'speakers', size: 'square' },
  { img: '/static/images/cat-microphones.jpg', label: 'Microphones', category: 'microphones', size: 'wide' },
];

const RIGHT_STREAM_ITEMS = [
  { img: '/static/images/cat-smartphones.jpg', label: 'Smartphones', category: 'smartphones', size: 'tall' },
  { img: '/static/images/cat-cameras.jpg', label: 'Cameras', category: 'cameras', size: 'wide' },
  { img: '/static/images/cat-televisions.jpg', label: 'Televisions', category: 'televisions', size: 'square' },
  { img: '/static/images/cat-mice.jpg', label: 'Mice', category: 'mice', size: 'wide' },
  { img: '/static/images/cat-tablets.svg', label: 'Tablets', category: 'tablets', size: 'tall' },
  { img: '/static/images/cat-gaming.svg', label: 'Gaming Gear', category: 'gaming', size: 'square' },
];

const SUGGESTED_SEARCHES = [
  'MacBook Air M3',
  'iPhone 16 Pro',
  'OLED TV',
  'Sony XM5',
  'RTX 4070',
  'USB-C Monitor',
  'Keychron',
];

function renderStreamTrack(items) {
  const renderSet = (isClone) =>
    items
      .map(
        (item, idx) => `
      <button
        type="button"
        class="stream-card size-${item.size} ${idx % 2 === 1 ? 'offset' : ''}"
        data-action="search-suggestion"
        data-query="${escapeHtml(item.label)}"
        ${isClone ? 'tabindex="-1" aria-hidden="true"' : `aria-label="Explore ${escapeHtml(item.label)}"`}
      >
        <img src="${escapeHtml(item.img)}" alt="${isClone ? '' : escapeHtml(item.label)}" />
        <span class="stream-caption">${escapeHtml(item.label)}</span>
      </button>
    `
      )
      .join('');

  return `${renderSet(false)}${renderSet(true)}`;
}

function getDiscoveriesList() {
  const data = store.discoveries;
  if (!data) return [];
  const tab = store.discoveryTab || 'all';
  if (tab === 'all') return data.featured_mix || [];
  return (data.buckets && data.buckets[tab]) || [];
}

export function renderDiscoveryCards() {
  if (store.featureErrors?.discoveries) {
    return `
      <div class="profile-card" style="display:flex; justify-content:space-between; align-items:center; gap:14px; flex-wrap:wrap;">
        <div>
          <strong>Unable to load Today's Tech Discoveries</strong>
          <div style="font-size:13.5px; color:var(--ink-secondary); margin-top:4px;">${escapeHtml(store.featureErrors.discoveries)}</div>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" data-action="retry-discoveries">Retry Discoveries</button>
      </div>
    `;
  }
  const items = getDiscoveriesList();
  if (!items.length) {
    return `<div class="profile-card" style="text-align:center;">Loading catalog discoveries...</div>`;
  }

  return `
    <div class="discoveries-grid">
      ${items
        .map((entry) => {
          const p = entry.product;
          const isCompared = store.compareIds.includes(p.id);
          return `
            <article class="disc-card">
              <div class="disc-media" data-action="open-product" data-id="${escapeHtml(p.id)}" role="button" tabindex="0">
                <img src="${escapeHtml(p.image)}" alt="${escapeHtml(p.full_name)}" loading="lazy" />
                <span class="disc-badge">${escapeHtml(entry.badge)}</span>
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
                <p class="disc-reason">${escapeHtml(entry.reason)}</p>

                <div class="disc-footer">
                  <div>
                    <div class="disc-price">${formatINR(p.price)}</div>
                    ${
                      entry.has_price_radar && entry.radar_lowest_price
                        ? `<div class="disc-radar-hint">
                            ${icon('trending-down', 12)} Radar from ${formatINR(entry.radar_lowest_price)}
                          </div>`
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
        })
        .join('')}
    </div>
  `;
}

function renderRadarPreviewCards() {
  if (store.featureErrors?.priceRadar) {
    return `
      <div class="profile-card" style="grid-column:1 / -1; display:flex; justify-content:space-between; align-items:center; gap:14px; flex-wrap:wrap;">
        <div>
          <strong>Price Radar preview unavailable</strong>
          <div style="font-size:13.5px; color:var(--ink-secondary); margin-top:4px;">${escapeHtml(store.featureErrors.priceRadar)}</div>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" data-action="retry-price-radar">Retry Price Radar</button>
      </div>
    `;
  }
  const items = (store.priceRadarData?.items || []).slice(0, 3);
  if (!items.length) return '';

  return items
    .map(({ product, radar }) => {
      const lowest = radar.lowest_offer;
      return `
        <div class="radar-mini-card" data-action="open-product" data-id="${escapeHtml(product.id)}" role="button" tabindex="0">
          <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:10px;">
            <div>
              <div class="mono" style="font-size:11px; color:var(--ink-muted); text-transform:uppercase;">${escapeHtml(product.brand)} · ${radar.retailer_count} retailers</div>
              <div style="font-family:var(--font-display); font-weight:700; font-size:16px; margin-top:2px;">${escapeHtml(product.full_name)}</div>
              <div style="font-size:12px; color:var(--ink-secondary); margin-top:3px;">${escapeHtml(radar.variant_label || '')}</div>
            </div>
            ${
              radar.potential_savings > 0
                ? `<span class="savings-pill">Save ${formatINR(radar.potential_savings)}</span>`
                : ''
            }
          </div>
          <div class="radar-mini-offers">
            ${radar.offers
              .slice(0, 3)
              .map(
                (o) => `
                <div class="radar-mini-row ${o.is_lowest ? 'best' : ''}">
                  <span>${escapeHtml(o.retailer)}</span>
                  <span class="mono" style="font-weight:600;">${formatINR(o.price)}</span>
                </div>
              `
              )
              .join('')}
          </div>
          ${
            lowest
              ? `<div class="mono" style="font-size:11px; color:var(--emerald); margin-top:8px;">Lowest demo offer: ${escapeHtml(lowest.retailer)} (${escapeHtml(lowest.availability)})</div>`
              : ''
          }
        </div>
      `;
    })
    .join('');
}

export function renderLanding() {
  const discoveryTabs = [
    { id: 'all', label: 'All Discoveries' },
    { id: 'popular', label: 'Popular' },
    { id: 'good_value', label: 'Good Value' },
    { id: 'discoveries', label: 'Interesting Finds' },
    { id: 'worth_exploring', label: 'Worth Exploring' },
  ];

  return `
    <section class="hero-discovery">
      <div class="hero-stream hero-stream-left" aria-hidden="true">
        <div class="stream-track stream-up">
          ${renderStreamTrack(LEFT_STREAM_ITEMS)}
        </div>
      </div>

      <div class="hero-stream hero-stream-right" aria-hidden="true">
        <div class="stream-track stream-down">
          ${renderStreamTrack(RIGHT_STREAM_ITEMS)}
        </div>
      </div>

      <div class="container hero-center-wrap">
        <div class="hero-center-box">
          <div class="hero-masthead">
            <span class="eyebrow"><span class="dot"></span> TechWisee · Electronics Discovery &amp; Price Intelligence</span>
          </div>

          <h1 class="hero-headline">Find the tech that fits your life.</h1>
          <p class="hero-lead">
            Explore electronics, compare prices and discover products that actually match your needs.
          </p>

          <form class="hero-search-form" data-action="hero-search-submit" role="search" aria-label="Search electronics">
            <span class="hero-search-icon">${icon('search', 20)}</span>
            <input
              id="hero-search-input"
              type="search"
              class="hero-search-input"
              placeholder="Search laptops, iPhone 16 Pro, OLED TV, RTX 4070, Sony XM5..."
              value="${escapeHtml(store.heroSearchQuery)}"
              data-action="hero-search-input"
              autocomplete="off"
              aria-label="Search electronics by name, brand, model, or spec"
            />
            <button type="submit" class="btn btn-accent hero-search-btn">
              Search ${icon('arrow-right', 16)}
            </button>
          </form>

          <div class="hero-suggestions" aria-label="Suggested searches">
            <span class="mono" style="font-size:11px; color:var(--ink-muted);">Popular:</span>
            ${SUGGESTED_SEARCHES.map(
              (term) => `
              <button
                type="button"
                class="suggest-chip"
                data-action="search-suggestion"
                data-query="${escapeHtml(term)}"
              >
                ${escapeHtml(term)}
              </button>
            `
            ).join('')}
          </div>

          <div class="hero-quick-links">
            <button type="button" class="btn btn-secondary btn-sm" data-action="go-match">
              ${icon('sliders', 15)} Find My Match
            </button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="go-price-radar">
              ${icon('radar', 15)} Price Radar
            </button>
            <button type="button" class="btn btn-ghost btn-sm" data-action="scroll-discoveries">
              Today's Discoveries ${icon('chevron-right', 15)}
            </button>
          </div>
        </div>
      </div>
    </section>

    <section class="section" id="todays-discoveries">
      <div class="container">
        <div class="section-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> Editorial Curation</span>
            <h2 class="section-title">Today's Tech Discoveries</h2>
          </div>
          <p class="section-desc">
            A balanced mix of popular hardware, strong-value picks, standout engineering, and models with cross-retailer Price Radar insights.
          </p>
        </div>

        <div class="filter-pills" style="margin-top:0; margin-bottom:24px;" role="tablist" aria-label="Filter discoveries">
          ${discoveryTabs
            .map(
              (t) => `
              <button
                type="button"
                class="pill-btn ${store.discoveryTab === t.id ? 'active' : ''}"
                data-action="set-discovery-tab"
                data-tab="${t.id}"
                role="tab"
                aria-selected="${store.discoveryTab === t.id}"
              >
                ${escapeHtml(t.label)}
              </button>
            `
            )
            .join('')}
        </div>

        <div id="discoveries-grid-wrap">
          ${renderDiscoveryCards()}
        </div>
      </div>
    </section>

    <section class="section" id="explore-categories">
      <div class="container">
        <div class="section-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> All ${store.categories.length} Categories</span>
            <h2 class="section-title">Explore Categories</h2>
          </div>
          <div style="display:flex; gap:12px; align-items:center; flex-wrap:wrap;">
            <p class="section-desc">Browse every hardware category—each backed by tailored specs, comparisons, and adaptive guidance.</p>
            <button type="button" class="btn btn-secondary" data-action="go-categories">
              Open Directory ${icon('chevron-right', 16)}
            </button>
          </div>
        </div>

        <div class="explore-categories-grid">
          ${
            store.featureErrors?.categories && store.categories.length === 0
              ? `<div class="profile-card" style="grid-column:1 / -1; display:flex; justify-content:space-between; align-items:center; gap:14px; flex-wrap:wrap;">
                  <div>
                    <strong>Unable to load electronics categories</strong>
                    <div style="font-size:13.5px; color:var(--ink-secondary); margin-top:4px;">${escapeHtml(store.featureErrors.categories)}</div>
                  </div>
                  <button type="button" class="btn btn-secondary btn-sm" data-action="retry-categories">Retry Categories</button>
                </div>`
              : store.categories
                  .map(
                    (cat) => `
              <button type="button" class="cat-editorial-card" data-action="start-category" data-category="${escapeHtml(cat.id)}">
                <div class="cat-editorial-media">
                  <img src="${escapeHtml(cat.image)}" alt="${escapeHtml(cat.name)}" loading="lazy" />
                </div>
                <div class="cat-editorial-body">
                  <div class="cat-tile-top">
                    <span class="cat-editorial-name">${escapeHtml(cat.name)}</span>
                    <span style="color:var(--ink-muted);">${icon(cat.icon, 17)}</span>
                  </div>
                  <div class="cat-editorial-tagline">${escapeHtml(cat.tagline)}</div>
                  <div class="cat-editorial-meta">
                    <span>${cat.question_count} guided steps</span>
                    <span class="cat-editorial-go">Explore &rarr;</span>
                  </div>
                </div>
              </button>
            `
                  )
                  .join('')
          }
        </div>
      </div>
    </section>

    <section class="section" id="find-my-match-intro">
      <div class="container">
        <div class="match-banner">
          <div class="match-banner-copy">
            <span class="eyebrow"><span class="dot"></span> Optional Guided Consultation</span>
            <h2 class="section-title" style="margin-top:10px;">Not sure what to buy?</h2>
            <p class="match-banner-text">
              Tell us what you need, and we'll help you find electronics that fit your budget and preferences.
            </p>
            <div style="display:flex; gap:12px; flex-wrap:wrap; margin-top:22px;">
              <button type="button" class="btn btn-accent btn-lg" data-action="go-match">
                Find My Match ${icon('arrow-right', 18)}
              </button>
              <button type="button" class="btn btn-secondary btn-lg" data-action="go-compare">
                ${icon('git-compare', 16)} Compare Two Models
              </button>
            </div>
          </div>

          <div class="match-pillars">
            <div class="pipe-row">
              <span><strong>01.</strong> Answer one visual question at a time (or skip any)</span>
              <span class="pipe-tag">60–90s</span>
            </div>
            <div class="pipe-row">
              <span><strong>02.</strong> Lock mandatory rules like max budget or min RAM</span>
              <span class="pipe-tag">Pandas Filter</span>
            </div>
            <div class="pipe-row">
              <span><strong>03.</strong> Inspect ranked fit scores, pros, and trade-offs</span>
              <span class="pipe-tag">Cosine Fit</span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="section" id="price-radar-intro">
      <div class="container">
        <div class="section-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> Cross-Retailer Comparison (Demo)</span>
            <h2 class="section-title">Price Radar</h2>
          </div>
          <p class="section-desc">
            Compare the exact same product, model, and configuration across Amazon India, Flipkart, Croma, and Reliance Digital to spot lower prices and verified savings.
          </p>
        </div>

        <div class="radar-intro-shell">
          <div class="radar-mini-grid">
            ${renderRadarPreviewCards()}
          </div>

          <div class="radar-intro-footer">
            <div style="font-size:13px; color:var(--ink-secondary);">
              <strong>Transparency:</strong> Price Radar currently uses clearly labelled illustrative demonstration listings—no live retail scraping is claimed.
            </div>
            <div style="display:flex; gap:10px; flex-wrap:wrap;">
              <button type="button" class="btn btn-primary" data-action="go-price-radar">
                ${icon('radar', 16)} Explore Price Radar
              </button>
              <button type="button" class="btn btn-secondary" data-action="open-search">
                ${icon('search', 15)} Search a Product
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="section" id="best-time-intro">
      <div class="container">
        <div class="section-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> Seasonal &amp; History Advisory</span>
            <h2 class="section-title">Best Time to Buy</h2>
          </div>
          <p class="section-desc">
            See whether a product's current reference price sits near its recorded low or ahead of a seasonal window—telling you whether to buy now, wait, or monitor.
          </p>
        </div>

        <div class="timing-preview-grid">
          <div class="timing-preview-card" data-action="open-product" data-id="lap-air-m3-13" role="button" tabindex="0">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
              <span class="mono" style="font-size:11px; color:var(--ink-muted);">PRODUCT HISTORY</span>
              <span class="action-badge action-buy">BUY NOW / WAIT</span>
            </div>
            <h3>Recorded Price Curve Analysis</h3>
            <p>
              When 6+ months of reference price points exist, TechWisee compares today's price to the recorded low, average, and seasonal peaks.
            </p>
            <span class="cat-editorial-go">Inspect MacBook Air 13 timing &rarr;</span>
          </div>

          <div class="timing-preview-card" data-action="open-product" data-id="tv-lg-c4-55" role="button" tabindex="0">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
              <span class="mono" style="font-size:11px; color:var(--ink-muted);">SEASONAL PATTERNS</span>
              <span class="action-badge action-monitor">MONITOR</span>
            </div>
            <h3>Category Buying Windows</h3>
            <p>
              Separates category-level Indian sale cycles (mid-year tech sales, festive Q4 events) from product-specific history—never claiming guaranteed future discounts.
            </p>
            <span class="cat-editorial-go">Inspect LG OLED C4 timing &rarr;</span>
          </div>

          <div class="timing-preview-card" data-action="open-product" data-id="kb-keychron-q1-max" role="button" tabindex="0">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
              <span class="mono" style="font-size:11px; color:var(--ink-muted);">HONEST COVERAGE</span>
              <span class="confidence-pill">Confidence: Low</span>
            </div>
            <h3>Zero Fabricated Predictions</h3>
            <p>
              If sufficient product history isn't available yet, TechWisee states <em>"Not enough price history to predict yet."</em> rather than inventing fake trends.
            </p>
            <span class="cat-editorial-go">See example on Keychron Q1 Max &rarr;</span>
          </div>
        </div>
      </div>
    </section>
  `;
}
