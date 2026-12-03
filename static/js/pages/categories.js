import { icon } from '../icons.js';
import { escapeHtml, store } from '../state.js';

const CATEGORY_GROUPS = {
  all: null,
  popular: (c) => c.popular,
  computing: (c) => ['laptops', 'monitors', 'tablets', 'keyboards', 'mice'].includes(c.id),
  audio_video: (c) => ['televisions', 'cameras', 'headphones', 'microphones', 'speakers'].includes(c.id),
  gaming_gear: (c) => ['laptops', 'monitors', 'mice', 'keyboards', 'gaming'].includes(c.id),
};

let activeGroup = 'all';

export function setCategoryGroup(group) {
  activeGroup = group;
}

export function renderCategories() {
  const pred = CATEGORY_GROUPS[activeGroup];
  const filtered = pred ? store.categories.filter(pred) : store.categories;

  const pills = [
    { id: 'all', label: `All Categories (${store.categories.length})` },
    { id: 'popular', label: 'Most Popular' },
    { id: 'computing', label: 'Computing & Desk' },
    { id: 'audio_video', label: 'Audio, TV & Cameras' },
    { id: 'gaming_gear', label: 'Gaming & Peripherals' },
  ];

  return `
    <section class="page-header">
      <div class="container">
        <span class="eyebrow"><span class="dot"></span> Hardware Directory &middot; ${store.categories.length} Categories</span>
        <h1 class="section-title" style="font-size:clamp(2rem,3.4vw,2.8rem);">Explore Electronics Categories</h1>
        <p class="section-desc" style="margin-top:10px; max-width:620px;">
          Browse every product category openly—inspect specifications, compare models side by side, and check illustrative Price Radar listings.
        </p>

        <div style="margin-top:14px; display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
          <button type="button" class="btn btn-accent btn-sm" data-action="go-match">
            ${icon('sliders', 14)} Not sure what to pick? Start Find My Match
          </button>
        </div>

        <div class="filter-pills">
          ${pills
            .map(
              (p) => `
              <button type="button" class="pill-btn ${activeGroup === p.id ? 'active' : ''}" data-action="filter-cat-group" data-group="${p.id}">
                ${escapeHtml(p.label)}
              </button>
            `
            )
            .join('')}
        </div>
      </div>
    </section>

    <section>
      <div class="container">
        ${
          store.featureErrors?.categories && store.categories.length === 0
            ? `<div class="fallback-panel" style="margin-bottom:48px;">
                <h3 style="margin:0 0 8px;">Unable to load electronics categories</h3>
                <p style="color:var(--ink-secondary); margin:0 0 16px;">${escapeHtml(store.featureErrors.categories)}</p>
                <button type="button" class="btn btn-primary btn-sm" data-action="retry-categories">Retry Categories</button>
              </div>`
            : `<div class="categories-grid">
          ${filtered
            .map(
              (cat) => `
              <button type="button" class="cat-tile" data-action="browse-category" data-category="${escapeHtml(cat.id)}">
                <div class="cat-tile-media">
                  <img src="${escapeHtml(cat.image)}" alt="${escapeHtml(cat.name)}" loading="lazy" />
                </div>
                <div class="cat-tile-body">
                  <div class="cat-tile-top">
                    <span class="cat-tile-name">${escapeHtml(cat.name)}</span>
                    <span style="color:var(--ink-muted);">${icon(cat.icon, 18)}</span>
                  </div>
                  <div style="font-size:13px; font-weight:600; color:var(--accent);">${escapeHtml(cat.tagline)}</div>
                  <span class="cat-tile-tagline">${escapeHtml(cat.description)}</span>
                  <div class="cat-tile-meta">
                    <span>Specs &amp; Price Radar</span>
                    <span class="cat-editorial-go">Browse Models ${icon('arrow-right', 13)}</span>
                  </div>
                </div>
              </button>
            `
            )
            .join('')}
        </div>`
        }
      </div>
    </section>
  `;
}
