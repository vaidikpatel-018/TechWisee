import { api } from './api.js';
import { icon } from './icons.js';
import {
  escapeHtml,
  formatINR,
  persistState,
  resetConsultation,
  sanitizeAnswersForCategory,
  store,
} from './state.js';
import { renderDiscoveryCards, renderLanding } from './pages/landing.js';
import { renderCategories, setCategoryGroup } from './pages/categories.js';
import { getVisibleQuestions, renderQuestionnaire } from './pages/questionnaire.js';
import { renderProfile } from './pages/profile.js';
import { renderResults, renderResultsCards } from './pages/results.js';
import { renderCompare } from './pages/compare.js';
import { renderPriceRadarPage, renderPriceRadarTable } from './pages/price_radar.js';
import { renderSearchPage } from './pages/search.js';
import { renderSetupPreview, setSetupBudget, updateSetupSplitDOM } from './pages/setup.js';

const headerEl = document.getElementById('site-header');
const errorBannerEl = document.getElementById('error-banner-root');
const mainEl = document.getElementById('main-view');
const dockEl = document.getElementById('compare-dock');
const modalEl = document.getElementById('modal-root');
const searchEl = document.getElementById('search-root');
const footerEl = document.getElementById('site-footer');

let compareCategoryProducts = [];
let cachedProductsById = {};
let allCatalogProducts = [];
let searchState = {
  open: false,
  query: '',
  category: 'all',
  results: [],
  didYouMean: null,
  error: '',
  activeIdx: 0,
  loading: false,
};
let searchDebounceTimer = null;
let searchPageDebounceTimer = null;
let suppressingHashEvent = false;
let lastRetryFn = null;

function clearErrorBanner() {
  lastRetryFn = null;
  if (errorBannerEl) {
    errorBannerEl.innerHTML = '';
  }
}

function handleError(err, options = {}) {
  const feature = options.feature || 'TechWisee';
  const title = options.title || `${feature} request failed`;
  const message = err?.message || 'Unable to complete the request.';
  console.error(`[TechWisee] ${title}:`, err);

  lastRetryFn = typeof options.retryFn === 'function' ? options.retryFn : null;
  if (!errorBannerEl) return;

  errorBannerEl.innerHTML = `
    <div class="error-banner-bar" role="alert">
      <div class="container error-banner-inner">
        <div class="error-banner-copy">
          <span style="color:var(--amber); flex-shrink:0; margin-top:2px;">${icon('alert-triangle', 17)}</span>
          <div>
            <strong>${escapeHtml(title)}:</strong>
            <span style="color:var(--ink-secondary);"> ${escapeHtml(message)}</span>
          </div>
        </div>
        <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
          ${lastRetryFn ? `<button type="button" class="btn btn-primary btn-sm" data-action="retry-last-error">Retry</button>` : ''}
          <button type="button" class="btn btn-ghost btn-sm" data-action="dismiss-error-banner">Dismiss</button>
        </div>
      </div>
    </div>
  `;
}

function brandMarkSvg() {
  return `
    <svg class="brand-mark" viewBox="0 0 36 36" fill="none" aria-hidden="true">
      <rect x="2" y="2" width="32" height="32" rx="8" fill="currentColor" opacity="0.08" stroke="currentColor" stroke-width="1.6"/>
      <path d="M9 12H21M15 12V24" stroke="currentColor" stroke-width="2.4" stroke-linecap="square"/>
      <circle cx="24.5" cy="21.5" r="3.5" fill="var(--accent)"/>
    </svg>
  `;
}

function applyTheme() {
  document.documentElement.setAttribute('data-theme', store.theme);
}

function syncUrlHash() {
  let targetHash = `#${store.route}`;
  if (store.route === 'consult' && store.activeCategory) {
    targetHash = `#consult/${store.activeCategory}`;
  } else if (store.route === 'search' && store.searchPageQuery) {
    targetHash = `#search/${encodeURIComponent(store.searchPageQuery)}`;
  }
  if (window.location.hash !== targetHash) {
    suppressingHashEvent = true;
    window.location.hash = targetHash;
    setTimeout(() => {
      suppressingHashEvent = false;
    }, 0);
  }
}

function renderHeader() {
  const count = store.compareIds.length;
  const isMatchActive = ['consult', 'profile', 'results'].includes(store.route);
  const isExploreActive = ['categories', 'search'].includes(store.route);
  const accountLabel = store.userAccount?.signedIn
    ? store.userAccount.name || 'Profile'
    : 'Sign in';

  headerEl.innerHTML = `
    <div class="container nav-inner">
      <button type="button" class="brand-link" style="background:none; border:none; padding:0;" data-action="go-home">
        ${brandMarkSvg()}
        <span>TechWisee</span>
      </button>

      <nav class="nav-links" aria-label="Primary navigation">
        <button type="button" class="nav-item ${store.route === 'home' ? 'active' : ''}" data-action="go-home">Home</button>
        <button type="button" class="nav-item ${isExploreActive ? 'active' : ''}" data-action="go-categories">Explore</button>
        <button type="button" class="nav-item ${isMatchActive ? 'active' : ''}" data-action="go-match">
          Find My Match
        </button>
        <button type="button" class="nav-item ${store.route === 'compare' ? 'active' : ''}" data-action="go-compare">
          Compare ${count > 0 ? `<span class="nav-count">${count}</span>` : ''}
        </button>
        <button type="button" class="nav-item ${store.route === 'price-radar' ? 'active' : ''}" data-action="go-price-radar">
          Price Radar
        </button>
      </nav>

      <div class="nav-actions">
        <button type="button" class="search-trigger" data-action="open-search" title="Quick search (Ctrl+K)">
          ${icon('search', 15)}
          <span>Search products...</span>
          <span class="search-kbd">Ctrl K</span>
        </button>
        <button type="button" class="icon-btn mobile-search-btn" data-action="open-search" aria-label="Search products">
          ${icon('search', 17)}
        </button>
        <button type="button" class="icon-btn" data-action="toggle-theme" title="Toggle light/dark theme" aria-label="Toggle theme">
          ${icon(store.theme === 'dark' ? 'sun' : 'moon', 17)}
        </button>
        <button
          type="button"
          class="btn ${store.userAccount?.signedIn ? 'btn-secondary' : 'btn-ghost'} btn-sm nav-account-btn"
          data-action="open-account-modal"
          title="Optional local profile, favorites & price alerts"
        >
          ${icon('user', 15)}
          <span>${escapeHtml(accountLabel)}</span>
        </button>
        <button type="button" class="icon-btn mobile-menu-btn" data-action="toggle-mobile-menu" aria-label="Menu">
          ${icon(store.mobileMenuOpen ? 'x' : 'menu', 18)}
        </button>
      </div>
    </div>
    ${
      store.mobileMenuOpen
        ? `
      <div class="mobile-drawer">
        <button type="button" class="nav-item ${store.route === 'home' ? 'active' : ''}" data-action="go-home">Home</button>
        <button type="button" class="nav-item ${isExploreActive ? 'active' : ''}" data-action="go-categories">Explore</button>
        <button type="button" class="nav-item ${isMatchActive ? 'active' : ''}" data-action="go-match">Find My Match</button>
        ${store.results ? `<button type="button" class="nav-item ${store.route === 'results' ? 'active' : ''}" data-action="go-results">My Results</button>` : ''}
        <button type="button" class="nav-item ${store.route === 'compare' ? 'active' : ''}" data-action="go-compare">Compare (${count})</button>
        <button type="button" class="nav-item ${store.route === 'price-radar' ? 'active' : ''}" data-action="go-price-radar">Price Radar</button>
        <button type="button" class="btn btn-secondary btn-sm" style="margin-top:6px;" data-action="open-account-modal">
          ${icon('user', 15)} ${escapeHtml(store.userAccount?.signedIn ? `Signed in: ${accountLabel}` : 'Optional Sign In / Saved')}
        </button>
      </div>
    `
        : ''
    }
  `;
}

function renderFooter() {
  footerEl.innerHTML = `
    <div class="container footer-grid">
      <div>
        <div class="brand-link" style="margin-bottom:10px;">
          ${brandMarkSvg()}
          <span>TechWisee</span>
        </div>
        <p style="font-size:13.5px; color:var(--ink-secondary); max-width:340px; margin:0 0 10px;">
          An electronics discovery and decision-support platform helping buyers explore hardware, compare prices, and match products to real-world needs.
        </p>
        <p class="mono" style="font-size:11px; color:var(--ink-muted); margin:0;">
          Not an e-commerce store · Illustrative India reference pricing (₹ INR).
        </p>
      </div>

      <div>
        <div class="eyebrow" style="margin-bottom:12px;">Popular Consultations</div>
        <div style="display:flex; flex-direction:column; gap:8px; font-size:14px;">
          <a href="#consult/laptops" data-action="start-category" data-category="laptops">Laptops</a>
          <a href="#consult/smartphones" data-action="start-category" data-category="smartphones">Smartphones</a>
          <a href="#consult/televisions" data-action="start-category" data-category="televisions">Televisions</a>
          <a href="#consult/headphones" data-action="start-category" data-category="headphones">Headphones &amp; Earbuds</a>
        </div>
      </div>

      <div>
        <div class="eyebrow" style="margin-bottom:12px;">Platform Tools</div>
        <div style="display:flex; flex-direction:column; gap:8px; font-size:14px;">
          <a href="#categories" data-action="go-categories">Explore All 12 Categories</a>
          <a href="#price-radar" data-action="go-price-radar">Price Radar (Demo)</a>
          <a href="#compare" data-action="go-compare">Side-by-Side Comparison</a>
          <a href="#search" data-action="go-search-page">Product Discovery Search</a>
          <a href="#setup" data-action="go-setup">Build My Setup (Roadmap)</a>
        </div>
      </div>
    </div>
  `;
}

function renderCompareDock() {
  if (store.compareIds.length === 0 || store.route === 'compare') {
    dockEl.classList.add('hidden');
    return;
  }
  dockEl.classList.remove('hidden');
  dockEl.innerHTML = `
    <div class="dock-items">
      <span class="mono" style="font-size:11.5px; opacity:0.75;">COMPARE (${store.compareIds.length}/2):</span>
      ${store.compareIds
        .map((id) => {
          const p = cachedProductsById[id];
          const label = p ? p.model : id;
          return `
            <span class="dock-chip">
              <span>${escapeHtml(label)}</span>
              <button type="button" data-action="remove-compare" data-id="${escapeHtml(id)}" aria-label="Remove">${icon('x', 13)}</button>
            </span>
          `;
        })
        .join('')}
    </div>
    <button
      type="button"
      class="btn btn-accent btn-sm"
      data-action="go-compare"
    >
      ${store.compareIds.length < 2 ? 'Compare with Alternative' : 'Compare Side-by-Side'}
    </button>
  `;
}

function renderMain(updateHash = true) {
  renderHeader();
  renderCompareDock();
  if (updateHash) syncUrlHash();

  if (store.route === 'home') {
    mainEl.innerHTML = renderLanding();
  } else if (store.route === 'categories') {
    mainEl.innerHTML = renderCategories();
  } else if (store.route === 'search') {
    mainEl.innerHTML = renderSearchPage();
  } else if (store.route === 'price-radar') {
    mainEl.innerHTML = renderPriceRadarPage();
  } else if (store.route === 'consult') {
    mainEl.innerHTML = renderQuestionnaire();
  } else if (store.route === 'profile') {
    mainEl.innerHTML = renderProfile();
  } else if (store.route === 'results') {
    mainEl.innerHTML = renderResults();
  } else if (store.route === 'compare') {
    mainEl.innerHTML = renderCompare(compareCategoryProducts);
  } else if (store.route === 'setup') {
    mainEl.innerHTML = renderSetupPreview();
  }
}

async function loadCategoriesData() {
  try {
    const catRes = await api.getCategories();
    store.categories = catRes.categories || [];
    delete store.featureErrors.categories;
    return true;
  } catch (err) {
    console.error('[TechWisee] Failed to load categories:', err);
    store.featureErrors.categories = err.message || 'Unable to load categories.';
    return false;
  }
}

async function loadProductsData() {
  try {
    const prodRes = await api.getProducts();
    allCatalogProducts = prodRes.products || [];
    allCatalogProducts.forEach((p) => {
      cachedProductsById[p.id] = p;
    });
    const pickIds = ['lap-zenbook-14', 'ph-pixel-9-pro', 'tv-lg-c4-55', 'hp-sony-xm5'];
    store.featuredProducts = pickIds.map((id) => cachedProductsById[id]).filter(Boolean);
    delete store.featureErrors.products;
    return true;
  } catch (err) {
    console.error('[TechWisee] Failed to load product catalog:', err);
    store.featureErrors.products = err.message || 'Unable to load product catalog.';
    return false;
  }
}

async function loadDiscoveriesData() {
  try {
    store.discoveries = await api.getDiscoveries();
    delete store.featureErrors.discoveries;
    return true;
  } catch (err) {
    console.error('[TechWisee] Failed to load discoveries:', err);
    store.featureErrors.discoveries = err.message || 'Unable to load Today\'s Tech Discoveries.';
    return false;
  }
}

async function loadPriceRadarData() {
  try {
    const radarRes = await api.getPriceRadar();
    store.priceRadarData = radarRes;
    (radarRes.items || []).forEach(({ product }) => {
      cachedProductsById[product.id] = product;
    });
    delete store.featureErrors.priceRadar;
    return true;
  } catch (err) {
    console.error('[TechWisee] Failed to load Price Radar:', err);
    store.featureErrors.priceRadar = err.message || 'Unable to load Price Radar listings.';
    return false;
  }
}

async function openSearchPage(query = '', category = 'all', scrollTop = true) {
  store.mobileMenuOpen = false;
  store.searchPageQuery = query;
  store.searchPageCategory = category || 'all';
  clearErrorBanner();

  try {
    const res = await api.searchCatalog({
      q: query,
      category: store.searchPageCategory === 'all' ? '' : store.searchPageCategory,
    });
    store.searchPageData = res;
    delete store.featureErrors.search;
    [...(res.exact_matches || []), ...(res.similar_in_category || []), ...(res.cross_brand_alternatives || [])].forEach(
      (p) => {
        cachedProductsById[p.id] = p;
      }
    );
  } catch (err) {
    console.error('[TechWisee] Product search failed:', err);
    store.featureErrors.search = err.message || 'Unable to search catalog right now.';
  }

  store.route = 'search';
  renderMain();
  if (scrollTop) {
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }
}

async function openPriceRadarPage(forceReload = false) {
  store.mobileMenuOpen = false;
  clearErrorBanner();
  if (!store.priceRadarData || forceReload) {
    await loadPriceRadarData();
  }
  store.route = 'price-radar';
  renderMain();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

async function startCategoryConsult(categoryId) {
  store.mobileMenuOpen = false;
  clearErrorBanner();
  try {
    const res = await api.getCategoryDetail(categoryId);
    if (store.activeCategory !== categoryId) {
      resetConsultation();
      store.activeCategory = categoryId;
    }
    store.categoryDetail = res.category;
    sanitizeAnswersForCategory(store.categoryDetail);
    store.route = 'consult';
    persistState();
    renderMain();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  } catch (err) {
    handleError(err, {
      feature: 'Find My Match',
      title: `Could not open ${categoryId} consultation`,
      retryFn: () => startCategoryConsult(categoryId),
    });
  }
}

async function openFindMyMatch() {
  store.mobileMenuOpen = false;
  clearErrorBanner();
  if (store.categories.length === 0) {
    await loadCategoriesData();
  }
  store.route = 'categories';
  renderMain();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

async function loadProfileView() {
  clearErrorBanner();
  if (!store.activeCategory) {
    store.route = 'categories';
    renderMain();
    return;
  }
  try {
    if (!store.categoryDetail) {
      const catRes = await api.getCategoryDetail(store.activeCategory);
      store.categoryDetail = catRes.category;
    }
    const payload = {
      category_id: store.activeCategory,
      answers: store.answers,
      mandatory_flags: store.mandatoryFlags,
    };
    const res = await api.buildProfile(payload);
    store.profile = res.profile;
    store.route = 'profile';
    renderMain();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  } catch (err) {
    handleError(err, {
      feature: 'Tech Profile',
      title: 'Could not build your preference profile',
      retryFn: () => loadProfileView(),
    });
  }
}

async function runRecommendations() {
  clearErrorBanner();
  if (!store.activeCategory) {
    store.route = 'categories';
    renderMain();
    return;
  }
  try {
    if (!store.categoryDetail) {
      const catRes = await api.getCategoryDetail(store.activeCategory);
      store.categoryDetail = catRes.category;
    }
    const payload = {
      category_id: store.activeCategory,
      answers: store.answers,
      mandatory_flags: store.mandatoryFlags,
      limit: 8,
    };
    const res = await api.recommend(payload);
    store.results = res;
    store.profile = res.profile;
    (res.recommendations || []).forEach((p) => {
      cachedProductsById[p.id] = p;
    });
    store.route = 'results';
    renderMain();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  } catch (err) {
    handleError(err, {
      feature: 'Recommendations',
      title: 'Could not generate recommendations',
      retryFn: () => runRecommendations(),
    });
  }
}

async function runActiveComparison() {
  if (store.compareIds.length === 2 && store.compareIds[0] !== store.compareIds[1]) {
    const answers = store.activeCategory === store.compareCategory ? store.answers : {};
    store.comparisonData = await api.compare({
      product_a_id: store.compareIds[0],
      product_b_id: store.compareIds[1],
      answers,
    });
  } else {
    store.comparisonData = null;
  }
}

async function openComparePage() {
  store.mobileMenuOpen = false;
  clearErrorBanner();
  const catId = store.compareCategory || store.activeCategory || 'laptops';
  store.compareCategory = catId;

  try {
    const prodRes = await api.getProducts({ category: catId });
    compareCategoryProducts = prodRes.products || [];
    compareCategoryProducts.forEach((p) => {
      cachedProductsById[p.id] = p;
    });

    const validIds = store.compareIds.filter((id) => compareCategoryProducts.some((p) => p.id === id));
    if (validIds.length === 1 && compareCategoryProducts.length >= 2) {
      const firstOther = compareCategoryProducts.find((p) => p.id !== validIds[0]);
      store.compareIds = firstOther ? [validIds[0], firstOther.id] : validIds;
    } else if (validIds.length === 0 && compareCategoryProducts.length >= 2) {
      store.compareIds = [compareCategoryProducts[0].id, compareCategoryProducts[1].id];
    } else {
      store.compareIds = validIds.slice(0, 2);
    }

    await runActiveComparison();
    delete store.featureErrors.compare;
  } catch (err) {
    console.error('[TechWisee] Failed to load comparison:', err);
    store.featureErrors.compare = err.message || 'Unable to load product comparison.';
  }

  store.route = 'compare';
  persistState();
  renderMain();
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

async function openProductModal(productId) {
  let p = cachedProductsById[productId];
  let timing = p?.best_time_to_buy || null;
  let radar = p?.price_radar || null;

  if (!p || !timing || !radar) {
    try {
      const res = await api.getProduct(productId);
      p = res.product;
      timing = res.best_time_to_buy;
      radar = res.price_radar;
      cachedProductsById[productId] = { ...p, best_time_to_buy: timing, price_radar: radar };
    } catch (err) {
      console.error(`[TechWisee] Failed to load product "${productId}":`, err);
      modalEl.classList.remove('hidden');
      modalEl.innerHTML = `
        <div class="modal-card" style="max-width:500px;">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
            <span class="eyebrow">Product Details Unavailable</span>
            <button type="button" class="icon-btn" data-action="close-modal" aria-label="Close">${icon('x', 18)}</button>
          </div>
          <h3 style="font-family:var(--font-display); margin:0 0 8px;">Could not load product details</h3>
          <p style="font-size:14px; color:var(--ink-secondary); margin:0 0 18px;">${escapeHtml(err.message || 'Unable to fetch product specifications.')}</p>
          <div style="display:flex; gap:10px; flex-wrap:wrap;">
            <button type="button" class="btn btn-primary btn-sm" data-action="retry-product-modal" data-id="${escapeHtml(productId)}">Retry</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="close-modal">Close</button>
          </div>
        </div>
      `;
      return;
    }
  }

  const isFav = store.favorites.includes(p.id);
  const isAlertOn = store.priceAlerts.includes(p.id);
  const safeTiming = timing || {
    has_sufficient_history: false,
    status_message: 'Not enough price history to predict yet.',
    suggested_action: 'MONITOR',
    confidence: 'Low',
    expected_discount_period: 'Seasonal category patterns',
    explanation: 'Product price history details are currently unavailable.',
  };

  const actionClass =
    safeTiming.suggested_action === 'BUY NOW'
      ? 'action-buy'
      : safeTiming.suggested_action === 'WAIT'
        ? 'action-wait'
        : 'action-monitor';

  const timingHtml = `
    <div class="timing-card best-time-card">
      <div class="timing-header">
        <div>
          <span class="eyebrow"><span class="dot"></span> Best Time to Buy</span>
          <div class="timing-period">
            ${
              safeTiming.has_sufficient_history
                ? `Best time to buy: ${escapeHtml(safeTiming.expected_discount_period)}`
                : escapeHtml(safeTiming.status_message)
            }
          </div>
        </div>
        <div class="timing-badges">
          <span class="action-badge ${actionClass}">${escapeHtml(safeTiming.suggested_action)}</span>
          <span class="mono confidence-pill">Confidence: ${escapeHtml(safeTiming.confidence)}</span>
        </div>
      </div>

      ${
        !safeTiming.has_sufficient_history
          ? `<div class="timing-seasonal-note">
              <strong>General Category Seasonal Pattern:</strong> ${escapeHtml(safeTiming.expected_discount_period)}
            </div>`
          : `<div class="timing-scope-note">
              <span>${escapeHtml(safeTiming.scope_label || '')}</span>
              ${
                safeTiming.history_summary
                  ? `<span class="mono">Low ${formatINR(safeTiming.history_summary.recorded_low)} · Avg ${formatINR(safeTiming.history_summary.recorded_avg)} · High ${formatINR(safeTiming.history_summary.recorded_high)} (${safeTiming.history_summary.data_points} mo)</span>`
                  : ''
              }
            </div>`
      }

      <p class="timing-explanation">${escapeHtml(safeTiming.explanation)}</p>
    </div>
  `;

  const radarHtml = renderPriceRadarTable(radar, p.full_name);

  const specRows = Object.entries(p.specs || {})
    .filter(([, v]) => typeof v !== 'boolean')
    .map(
      ([k, v]) => `
      <div style="display:flex; justify-content:space-between; padding:8px 0; border-bottom:1px solid var(--border); font-size:13.5px; gap:12px;">
        <span class="mono" style="color:var(--ink-muted);">${escapeHtml(k.replaceAll('_', ' '))}</span>
        <strong style="text-align:right;">${escapeHtml(v)}</strong>
      </div>
    `
    )
    .join('');

  modalEl.classList.remove('hidden');
  modalEl.innerHTML = `
    <div class="modal-card">
      <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:16px; margin-bottom:18px;">
        <div>
          <span class="eyebrow">${escapeHtml(p.brand)} · ${escapeHtml(p.category)} · Demo Catalog</span>
          <h2 style="font-family:var(--font-display); font-size:24px; margin:6px 0 0;">${escapeHtml(p.full_name)}</h2>
        </div>
        <button type="button" class="icon-btn" data-action="close-modal" aria-label="Close">${icon('x', 18)}</button>
      </div>

      <div class="modal-hero-grid">
        <div>
          <img src="${escapeHtml(p.image)}" alt="${escapeHtml(p.full_name)}" style="width:100%; border-radius:12px; aspect-ratio:4/3; object-fit:cover; background:var(--bg-subtle);" />
          <div class="mono" style="font-size:10.5px; color:var(--ink-muted); margin-top:6px;">
            ${
              String(p.image || '').endsWith('.svg')
                ? 'Category illustration · not a model-specific photo'
                : 'Illustrative category studio visual · not model-specific'
            }
          </div>
        </div>
        <div style="display:flex; flex-direction:column; justify-content:space-between; gap:12px;">
          <div>
            <div class="price-block">${formatINR(p.price)}</div>
            <div class="demo-price-note">India Reference Price · ${escapeHtml(p.data_source)} (${escapeHtml(p.last_updated)})</div>
            <p style="font-size:14px; color:var(--ink-secondary); margin:12px 0;">${escapeHtml(p.description)}</p>
          </div>
          <div style="display:flex; gap:8px; flex-wrap:wrap;">
            <button type="button" class="btn btn-primary btn-sm" data-action="toggle-compare" data-id="${escapeHtml(p.id)}" data-category="${escapeHtml(p.category)}">
              ${icon('git-compare', 15)} ${store.compareIds.includes(p.id) ? 'In Compare List' : 'Add to Compare'}
            </button>
            <button type="button" class="btn ${isFav ? 'btn-accent' : 'btn-secondary'} btn-sm" data-action="toggle-favorite" data-id="${escapeHtml(p.id)}">
              ${icon('heart', 14)} ${isFav ? 'Saved' : 'Save'}
            </button>
            <button type="button" class="btn ${isAlertOn ? 'btn-accent' : 'btn-secondary'} btn-sm" data-action="toggle-price-alert" data-id="${escapeHtml(p.id)}">
              ${icon('bell', 14)} ${isAlertOn ? 'Alert Active' : 'Price Alert'}
            </button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="demo-purchase-link" data-url="${escapeHtml(p.purchase_url)}" data-name="${escapeHtml(p.full_name)}">
              Retail Placeholder ${icon('external-link', 14)}
            </button>
          </div>
        </div>
      </div>

      <div class="pros-cons-grid" style="margin-bottom:18px;">
        <div>
          <div class="eyebrow" style="margin-bottom:8px;">Key Strengths</div>
          <ul class="reason-list">
            ${(p.highlights || []).map((h) => `<li><span style="color:var(--emerald);">${icon('check', 14)}</span><span>${escapeHtml(h)}</span></li>`).join('')}
          </ul>
        </div>
        <div>
          <div class="eyebrow" style="margin-bottom:8px;">Considerations</div>
          <ul class="reason-list">
            ${(p.caveats || []).map((c) => `<li><span style="color:var(--amber);">${icon('alert-triangle', 14)}</span><span>${escapeHtml(c)}</span></li>`).join('')}
          </ul>
        </div>
      </div>

      ${radarHtml}

      ${timingHtml}

      <div>
        <div class="eyebrow" style="margin-bottom:8px;">Full Demonstration Specifications</div>
        ${specRows}
      </div>
    </div>
  `;
}

function openAccountModal() {
  const signedIn = Boolean(store.userAccount?.signedIn);
  const favItems = store.favorites.map((id) => cachedProductsById[id]).filter(Boolean);
  const alertItems = store.priceAlerts.map((id) => cachedProductsById[id]).filter(Boolean);

  modalEl.classList.remove('hidden');
  modalEl.innerHTML = `
    <div class="modal-card" style="max-width:560px;">
      <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:12px; margin-bottom:14px;">
        <div>
          <span class="eyebrow"><span class="dot"></span> Optional Account &amp; Saved Items</span>
          <h2 style="font-family:var(--font-display); font-size:22px; margin:6px 0 0;">
            ${signedIn ? `Welcome, ${escapeHtml(store.userAccount.name || 'TechWisee Member')}` : 'Guest Mode Active'}
          </h2>
        </div>
        <button type="button" class="icon-btn" data-action="close-modal" aria-label="Close">${icon('x', 18)}</button>
      </div>

      <p style="font-size:14px; color:var(--ink-secondary); margin:0 0 16px;">
        Sign-in is completely optional—you can search, browse, compare, run Find My Match, and use Price Radar as a guest. Saving a lightweight profile stores your favorites, preferences, and price alert watchlist locally in this browser.
      </p>

      ${
        signedIn
          ? `
        <div class="profile-card" style="margin-bottom:16px; background:var(--bg);">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
            <div>
              <strong>${escapeHtml(store.userAccount.name)}</strong>
              ${store.userAccount.email ? `<div class="mono" style="font-size:12px; color:var(--ink-muted);">${escapeHtml(store.userAccount.email)}</div>` : ''}
            </div>
            <button type="button" class="btn btn-secondary btn-sm" data-action="account-sign-out">Sign Out</button>
          </div>
        </div>
      `
          : `
        <form class="profile-card" style="margin-bottom:16px; background:var(--bg);" data-action="account-sign-in-submit">
          <div style="display:flex; flex-direction:column; gap:10px;">
            <div>
              <label class="eyebrow" style="display:block; margin-bottom:5px;" for="acc-name-input">Display Name</label>
              <input id="acc-name-input" type="text" class="text-input" style="width:100%;" placeholder="e.g. Vaidik" required />
            </div>
            <div>
              <label class="eyebrow" style="display:block; margin-bottom:5px;" for="acc-email-input">Email (Optional, stored locally only)</label>
              <input id="acc-email-input" type="email" class="text-input" style="width:100%;" placeholder="you@example.com" />
            </div>
            <div style="display:flex; gap:10px; justify-content:flex-end; margin-top:4px;">
              <button type="button" class="btn btn-ghost btn-sm" data-action="close-modal">Continue as Guest</button>
              <button type="submit" class="btn btn-primary btn-sm">Save Local Profile</button>
            </div>
          </div>
        </form>
      `
      }

      <div style="display:grid; grid-template-columns:1fr 1fr; gap:12px;">
        <div class="profile-card" style="padding:14px;">
          <div class="eyebrow" style="margin-bottom:8px;">${icon('heart', 13)} Favorites (${store.favorites.length})</div>
          ${
            favItems.length
              ? `<div style="display:flex; flex-direction:column; gap:6px;">
                  ${favItems
                    .slice(0, 4)
                    .map(
                      (p) => `<button type="button" class="btn btn-ghost btn-sm" style="justify-content:flex-start; padding:4px 6px;" data-action="open-product" data-id="${escapeHtml(p.id)}">${escapeHtml(p.model)}</button>`
                    )
                    .join('')}
                </div>`
              : `<div style="font-size:12.5px; color:var(--ink-muted);">Use Save on any product modal.</div>`
          }
        </div>
        <div class="profile-card" style="padding:14px;">
          <div class="eyebrow" style="margin-bottom:8px;">${icon('bell', 13)} Price Alerts (${store.priceAlerts.length})</div>
          ${
            alertItems.length
              ? `<div style="display:flex; flex-direction:column; gap:6px;">
                  ${alertItems
                    .slice(0, 4)
                    .map(
                      (p) => `<button type="button" class="btn btn-ghost btn-sm" style="justify-content:flex-start; padding:4px 6px;" data-action="open-product" data-id="${escapeHtml(p.id)}">${escapeHtml(p.model)}</button>`
                    )
                    .join('')}
                </div>`
              : `<div style="font-size:12.5px; color:var(--ink-muted);">Toggle Price Alert on any item.</div>`
          }
        </div>
      </div>
    </div>
  `;
}

function renderSearchShell() {
  searchEl.innerHTML = `
    <div class="search-panel">
      <div class="search-input-bar">
        <span style="color:var(--ink-muted); display:inline-flex;">${icon('search', 18)}</span>
        <input
          id="global-search-input"
          type="search"
          placeholder="Search laptops, phones, OLED TVs, Sony, RTX 4070, USB-C..."
          value="${escapeHtml(searchState.query)}"
          data-action="global-search-input"
          autocomplete="off"
        />
        <button type="button" class="icon-btn" style="width:32px; height:32px;" data-action="close-search" aria-label="Close search">
          ${icon('x', 16)}
        </button>
      </div>
      <div id="search-cat-strip" class="search-cat-strip"></div>
      <div id="search-results-list" class="search-results-list"></div>
      <div id="search-footer" class="search-footer"></div>
    </div>
  `;
}

function updateSearchBody() {
  if (!searchState.open) return;
  const catStrip = document.getElementById('search-cat-strip');
  const listEl = document.getElementById('search-results-list');
  const footEl = document.getElementById('search-footer');
  if (!catStrip || !listEl || !footEl) return;

  const cats = [{ id: 'all', name: 'All' }, ...store.categories];
  const items = searchState.results;

  catStrip.innerHTML = cats
    .map(
      (c) => `
      <button
        type="button"
        class="pill-btn ${searchState.category === c.id ? 'active' : ''}"
        style="padding:4px 10px; font-size:12px; white-space:nowrap;"
        data-action="search-cat-filter"
        data-category="${escapeHtml(c.id)}"
      >
        ${escapeHtml(c.name)}
      </button>
    `
    )
    .join('');

  if (searchState.loading) {
    listEl.innerHTML = `<div style="padding:28px; text-align:center; color:var(--ink-muted); font-size:14px;">Searching catalog...</div>`;
  } else if (searchState.error) {
    listEl.innerHTML = `
      <div style="padding:28px 20px; text-align:center;">
        <div style="font-weight:600; margin-bottom:6px; color:var(--amber);">Search request failed</div>
        <div style="font-size:13px; color:var(--ink-secondary); margin-bottom:14px;">${escapeHtml(searchState.error)}</div>
        <button type="button" class="btn btn-primary btn-sm" data-action="retry-global-search">Retry Search</button>
      </div>
    `;
  } else if (items.length === 0) {
    listEl.innerHTML = `
      <div style="padding:32px 20px; text-align:center;">
        <div style="font-weight:600; margin-bottom:4px;">No matching electronics found</div>
        <div style="font-size:13px; color:var(--ink-muted); margin-bottom:14px;">Try searching by brand, model, or spec (e.g. "OLED", "32GB", "XM5", "RTX 4070").</div>
        <button type="button" class="btn btn-secondary btn-sm" data-action="search-open-full">Open Full Discovery Search</button>
      </div>
    `;
  } else {
    listEl.innerHTML = items
      .slice(0, 18)
      .map((p, i) => {
        const isCompared = store.compareIds.includes(p.id);
        return `
          <div class="search-row ${i === searchState.activeIdx ? 'active' : ''}" data-action="search-pick" data-id="${escapeHtml(p.id)}">
            <img class="search-thumb" src="${escapeHtml(p.image)}" alt="${escapeHtml(p.full_name)}" />
            <div class="search-row-meta">
              <div class="search-row-title">${escapeHtml(p.full_name)}</div>
              <div class="search-row-sub">
                <span class="mono" style="text-transform:uppercase; font-size:11px;">${escapeHtml(p.category)}</span> · ${escapeHtml(p.description)}
              </div>
            </div>
            <div class="search-row-actions">
              <span class="mono" style="font-weight:600; font-size:13.5px;">${formatINR(p.price)}</span>
              <button
                type="button"
                class="btn ${isCompared ? 'btn-accent' : 'btn-secondary'} btn-sm"
                style="padding:5px 9px; font-size:12px;"
                data-action="toggle-compare"
                data-id="${escapeHtml(p.id)}"
                data-category="${escapeHtml(p.category)}"
              >
                ${isCompared ? 'Added' : 'Compare'}
              </button>
            </div>
          </div>
        `;
      })
      .join('');
    const activeRow = listEl.querySelector('.search-row.active');
    activeRow?.scrollIntoView({ block: 'nearest' });
  }

  footEl.innerHTML = `
    <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
      <span>${items.length} ${items.length === 1 ? 'result' : 'results'}${searchState.query ? ` for "${escapeHtml(searchState.query)}"` : ' · Popular catalog items'}</span>
      <button type="button" class="btn btn-ghost btn-sm" style="padding:2px 8px; font-size:11.5px;" data-action="search-open-full">
        See similar &amp; alternatives &rarr;
      </button>
    </div>
    <span class="mono">↑↓ Navigate · Enter Open · Esc Close</span>
  `;
}

async function runGlobalSearch() {
  const q = searchState.query.trim();
  const cat = searchState.category === 'all' ? '' : searchState.category;

  if (!q && !cat) {
    searchState.results = allCatalogProducts.slice(0, 12);
    searchState.didYouMean = null;
    searchState.error = '';
    searchState.activeIdx = 0;
    searchState.loading = false;
    updateSearchBody();
    return;
  }

  searchState.loading = true;
  searchState.error = '';
  updateSearchBody();
  try {
    const res = await api.searchCatalog({ q, category: cat });
    if (searchState.query.trim() !== q) return;
    searchState.results = res.exact_matches || [];
    searchState.didYouMean = res.did_you_mean || null;
    searchState.results.forEach((p) => {
      cachedProductsById[p.id] = p;
    });
    searchState.activeIdx = 0;
  } catch (err) {
    console.error('[TechWisee] Global overlay search failed:', err);
    searchState.error = err.message || 'Unable to complete search.';
    searchState.results = [];
  } finally {
    searchState.loading = false;
    updateSearchBody();
  }
}

function openSearchMenu() {
  searchState.open = true;
  searchState.error = '';
  searchState.activeIdx = 0;
  if (!searchState.query.trim() && searchState.category === 'all') {
    searchState.results = allCatalogProducts.slice(0, 12);
  }
  searchEl.classList.remove('hidden');
  renderSearchShell();
  updateSearchBody();
  const inp = document.getElementById('global-search-input');
  if (inp) {
    inp.focus();
    inp.setSelectionRange(inp.value.length, inp.value.length);
  }
}

function closeSearchMenu() {
  searchState.open = false;
  searchEl.classList.add('hidden');
}

function openDemoPurchaseNotice(name, url) {
  modalEl.classList.remove('hidden');
  modalEl.innerHTML = `
    <div class="modal-card" style="max-width:520px;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
        <span class="eyebrow">Advisory Disclosure</span>
        <button type="button" class="icon-btn" data-action="close-modal" aria-label="Close">${icon('x', 18)}</button>
      </div>
      <h3 style="font-family:var(--font-display); margin:0 0 10px;">Sample Retail Link Placeholder</h3>
      <p style="font-size:14.5px; color:var(--ink-secondary); margin:0 0 14px;">
        TechWisee is an independent discovery and advisory platform—it does not sell products directly or scrape live retail stores. In a live deployment, this link routes to verified retail listings for <strong>${escapeHtml(name)}</strong>.
      </p>
      <div class="mono" style="padding:10px 12px; background:var(--bg); border:1px solid var(--border); border-radius:8px; font-size:12px; word-break:break-all; margin-bottom:16px;">
        ${escapeHtml(url)}
      </div>
      <button type="button" class="btn btn-primary" data-action="close-modal">Got it</button>
    </div>
  `;
}

async function applyHashRoute() {
  if (suppressingHashEvent) return;
  const raw = window.location.hash.replace(/^#/, '');
  if (!raw || raw === 'home') {
    store.route = 'home';
    renderMain(false);
  } else if (raw === 'categories') {
    store.route = 'categories';
    renderMain(false);
  } else if (raw === 'price-radar') {
    await openPriceRadarPage();
  } else if (raw === 'search' || raw.startsWith('search/')) {
    const q = raw.startsWith('search/') ? decodeURIComponent(raw.slice(7)) : '';
    await openSearchPage(q, store.searchPageCategory || 'all', false);
  } else if (raw.startsWith('consult/')) {
    const cat = raw.split('/')[1];
    if (cat) {
      await startCategoryConsult(cat);
    } else {
      store.route = 'categories';
      renderMain(false);
    }
  } else if (raw === 'compare') {
    await openComparePage();
  } else if (raw === 'setup') {
    store.route = 'setup';
    renderMain(false);
  } else if (raw === 'profile') {
    if (store.profile) {
      store.route = 'profile';
      renderMain(false);
    } else if (store.activeCategory) {
      await loadProfileView();
    } else {
      store.route = 'profile';
      renderMain(false);
    }
  } else if (raw === 'results') {
    if (store.results) {
      store.route = 'results';
      renderMain(false);
    } else if (store.activeCategory) {
      await runRecommendations();
    } else {
      store.route = 'results';
      renderMain(false);
    }
  } else {
    store.route = 'home';
    renderMain(false);
  }
}

window.addEventListener('hashchange', () => {
  applyHashRoute().catch((err) =>
    handleError(err, {
      feature: 'Navigation',
      title: 'Failed to load requested route',
      retryFn: () => applyHashRoute(),
    })
  );
});

// Form submissions (Hero search, Search page, Optional local profile sign-in)
document.addEventListener('submit', async (e) => {
  const form = e.target.closest('[data-action]');
  if (!form) return;
  const action = form.dataset.action;

  try {
    if (action === 'hero-search-submit') {
      e.preventDefault();
      const val = document.getElementById('hero-search-input')?.value ?? store.heroSearchQuery;
      store.heroSearchQuery = val;
      await openSearchPage(val.trim(), 'all');
    } else if (action === 'search-page-submit') {
      e.preventDefault();
      const val = document.getElementById('search-page-input')?.value ?? store.searchPageQuery;
      await openSearchPage(val.trim(), store.searchPageCategory || 'all');
    } else if (action === 'account-sign-in-submit') {
      e.preventDefault();
      const name = (document.getElementById('acc-name-input')?.value || '').trim();
      const email = (document.getElementById('acc-email-input')?.value || '').trim();
      if (!name) return;
      store.userAccount = { signedIn: true, name, email };
      persistState();
      renderHeader();
      openAccountModal();
    }
  } catch (err) {
    handleError(err, {
      feature: 'Form Submission',
      title: 'Could not submit request',
    });
  }
});

// Central event delegation
document.addEventListener('click', async (e) => {
  if (e.target === modalEl) {
    modalEl.classList.add('hidden');
    return;
  }
  if (e.target === searchEl) {
    closeSearchMenu();
    return;
  }
  const target = e.target.closest('[data-action]');
  if (!target || target.disabled) return;
  const action = target.dataset.action;

  if (target.tagName === 'A') {
    e.preventDefault();
  }

  try {
    if (action === 'dismiss-error-banner') {
      clearErrorBanner();
    } else if (action === 'retry-last-error') {
      const fn = lastRetryFn;
      clearErrorBanner();
      if (fn) await fn();
    } else if (action === 'retry-categories') {
      await loadCategoriesData();
      renderMain(false);
    } else if (action === 'retry-discoveries') {
      await loadDiscoveriesData();
      const wrap = document.getElementById('discoveries-grid-wrap');
      if (wrap) wrap.innerHTML = renderDiscoveryCards();
      else renderMain(false);
    } else if (action === 'retry-price-radar') {
      await loadPriceRadarData();
      renderMain(false);
    } else if (action === 'retry-search-page') {
      await openSearchPage(store.searchPageQuery || '', store.searchPageCategory || 'all', false);
    } else if (action === 'retry-global-search') {
      await runGlobalSearch();
    } else if (action === 'retry-compare') {
      await openComparePage();
    } else if (action === 'retry-product-modal') {
      await openProductModal(target.dataset.id);
    } else if (action === 'open-search') {
      openSearchMenu();
    } else if (action === 'close-search') {
      closeSearchMenu();
    } else if (action === 'search-open-full') {
      const q = searchState.query;
      const cat = searchState.category;
      closeSearchMenu();
      await openSearchPage(q, cat);
    } else if (action === 'search-suggestion') {
      const query = target.dataset.query || '';
      store.heroSearchQuery = query;
      await openSearchPage(query, 'all');
    } else if (action === 'search-page-cat') {
      await openSearchPage(store.searchPageQuery, target.dataset.category || 'all', false);
    } else if (action === 'go-search-page') {
      await openSearchPage(store.searchPageQuery || '', 'all');
    } else if (action === 'search-cat-filter') {
      searchState.category = target.dataset.category;
      await runGlobalSearch();
      document.getElementById('global-search-input')?.focus();
    } else if (action === 'search-pick') {
      const id = target.dataset.id;
      closeSearchMenu();
      await openProductModal(id);
    } else if (action === 'set-discovery-tab') {
      store.discoveryTab = target.dataset.tab || 'all';
      const wrap = document.getElementById('discoveries-grid-wrap');
      document.querySelectorAll('[data-action="set-discovery-tab"]').forEach((btn) => {
        const active = btn.dataset.tab === store.discoveryTab;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-selected', String(active));
      });
      if (wrap) {
        wrap.innerHTML = renderDiscoveryCards();
      } else {
        renderMain(false);
      }
    } else if (action === 'go-home') {
      clearErrorBanner();
      store.route = 'home';
      store.mobileMenuOpen = false;
      renderMain();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } else if (action === 'go-categories') {
      clearErrorBanner();
      store.route = 'categories';
      store.mobileMenuOpen = false;
      renderMain();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } else if (action === 'go-match') {
      await openFindMyMatch();
    } else if (action === 'go-price-radar') {
      await openPriceRadarPage();
    } else if (action === 'radar-cat-filter') {
      store.radarCategory = target.dataset.category || 'all';
      renderMain(false);
    } else if (action === 'radar-reset-filters') {
      store.radarCategory = 'all';
      store.radarQuery = '';
      renderMain(false);
    } else if (action === 'scroll-discoveries') {
      document.getElementById('todays-discoveries')?.scrollIntoView({ behavior: 'smooth' });
    } else if (action === 'scroll-popular') {
      document.getElementById('explore-categories')?.scrollIntoView({ behavior: 'smooth' });
    } else if (action === 'go-results') {
      clearErrorBanner();
      store.route = 'results';
      store.mobileMenuOpen = false;
      renderMain();
    } else if (action === 'go-profile') {
      await loadProfileView();
    } else if (action === 'go-compare') {
      await openComparePage();
    } else if (action === 'go-setup') {
      clearErrorBanner();
      store.route = 'setup';
      store.mobileMenuOpen = false;
      renderMain();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } else if (action === 'toggle-theme') {
      store.theme = store.theme === 'dark' ? 'light' : 'dark';
      applyTheme();
      persistState();
      renderHeader();
    } else if (action === 'toggle-mobile-menu') {
      store.mobileMenuOpen = !store.mobileMenuOpen;
      renderHeader();
    } else if (action === 'open-account-modal') {
      store.mobileMenuOpen = false;
      openAccountModal();
    } else if (action === 'account-sign-out') {
      store.userAccount = { signedIn: false, name: '', email: '' };
      persistState();
      renderHeader();
      openAccountModal();
    } else if (action === 'toggle-favorite') {
      const id = target.dataset.id;
      if (store.favorites.includes(id)) {
        store.favorites = store.favorites.filter((x) => x !== id);
      } else {
        store.favorites = [...store.favorites, id];
      }
      persistState();
      if (!modalEl.classList.contains('hidden')) {
        await openProductModal(id);
      }
    } else if (action === 'toggle-price-alert') {
      const id = target.dataset.id;
      if (store.priceAlerts.includes(id)) {
        store.priceAlerts = store.priceAlerts.filter((x) => x !== id);
      } else {
        store.priceAlerts = [...store.priceAlerts, id];
      }
      persistState();
      if (store.route === 'price-radar') {
        renderMain(false);
      }
      if (!modalEl.classList.contains('hidden')) {
        await openProductModal(id);
      }
    } else if (action === 'filter-cat-group') {
      setCategoryGroup(target.dataset.group);
      renderMain(false);
    } else if (action === 'start-category') {
      await startCategoryConsult(target.dataset.category);
    } else if (action === 'select-option') {
      const qid = target.dataset.qid;
      const optId = target.dataset.optid;
      const qType = target.dataset.type;

      if (qType === 'multi') {
        let cur = Array.isArray(store.answers[qid]) ? [...store.answers[qid]] : [];
        if (optId === 'no_preference' || optId === 'none') {
          cur = [optId];
        } else {
          cur = cur.filter((x) => x !== 'no_preference' && x !== 'none');
          if (cur.includes(optId)) {
            cur = cur.filter((x) => x !== optId);
          } else {
            cur.push(optId);
          }
        }
        store.answers[qid] = cur;
      } else {
        store.answers[qid] = optId;
      }
      sanitizeAnswersForCategory(store.categoryDetail);
      persistState();
      renderMain(false);
    } else if (action === 'toggle-mandatory') {
      const qid = target.dataset.qid;
      const q = store.categoryDetail?.questionnaire?.find((item) => item.id === qid);
      const current =
        store.mandatoryFlags[qid] !== undefined
          ? Boolean(store.mandatoryFlags[qid])
          : Boolean(q?.mandatory_default);
      store.mandatoryFlags[qid] = !current;
      persistState();
      renderMain(false);
    } else if (action === 'next-question') {
      const questions = getVisibleQuestions(store.categoryDetail, store.answers);
      if (store.questionIndex < questions.length - 1) {
        store.questionIndex += 1;
        renderMain(false);
      }
    } else if (action === 'prev-question') {
      if (store.questionIndex > 0) {
        store.questionIndex -= 1;
        renderMain(false);
      }
    } else if (action === 'skip-question') {
      const qid = target.dataset.qid;
      delete store.answers[qid];
      const questions = getVisibleQuestions(store.categoryDetail, store.answers);
      if (store.questionIndex < questions.length - 1) {
        store.questionIndex += 1;
        persistState();
        renderMain(false);
      } else {
        await loadProfileView();
      }
    } else if (action === 'finish-questionnaire') {
      await loadProfileView();
    } else if (action === 'edit-answers') {
      if (!store.categoryDetail && store.activeCategory) {
        const res = await api.getCategoryDetail(store.activeCategory);
        store.categoryDetail = res.category;
      }
      store.route = 'consult';
      renderMain();
    } else if (action === 'jump-question') {
      if (!store.categoryDetail && store.activeCategory) {
        const res = await api.getCategoryDetail(store.activeCategory);
        store.categoryDetail = res.category;
      }
      const questions = getVisibleQuestions(store.categoryDetail, store.answers);
      const targetIdx = questions.findIndex((q) => q.id === target.dataset.qid);
      store.questionIndex = targetIdx >= 0 ? targetIdx : 0;
      store.route = 'consult';
      renderMain();
    } else if (action === 'generate-recommendations') {
      await runRecommendations();
    } else if (action === 'retake-consult') {
      const cat = store.activeCategory || 'laptops';
      resetConsultation();
      await startCategoryConsult(cat);
    } else if (action === 'relax-constraint') {
      const qid = target.dataset.qid;
      store.mandatoryFlags[qid] = false;
      persistState();
      await runRecommendations();
    } else if (action === 'clear-result-filters') {
      store.brandFilter = 'all';
      store.searchQuery = '';
      renderMain(false);
    } else if (action === 'open-product') {
      await openProductModal(target.dataset.id);
    } else if (action === 'close-modal') {
      modalEl.classList.add('hidden');
    } else if (action === 'demo-purchase-link') {
      openDemoPurchaseNotice(target.dataset.name, target.dataset.url);
    } else if (action === 'toggle-compare') {
      const id = target.dataset.id;
      const cat = target.dataset.category;
      if (store.compareCategory !== cat) {
        store.compareIds = [];
        store.compareCategory = cat;
      }
      if (store.compareIds.includes(id)) {
        store.compareIds = store.compareIds.filter((x) => x !== id);
      } else {
        if (store.compareIds.length >= 2) {
          store.compareIds.shift();
        }
        store.compareIds.push(id);
      }
      persistState();
      if (store.route === 'compare') {
        await openComparePage();
      } else {
        renderHeader();
        renderCompareDock();
        if (store.route === 'results' && store.results) {
          const wrap = document.getElementById('results-cards-container');
          if (wrap) wrap.innerHTML = renderResultsCards(store.results);
        }
      }
      if (!modalEl.classList.contains('hidden')) {
        await openProductModal(id);
      }
      if (searchState.open) {
        updateSearchBody();
      }
    } else if (action === 'remove-compare') {
      store.compareIds = store.compareIds.filter((x) => x !== target.dataset.id);
      persistState();
      if (store.route === 'results' && store.results) {
        renderHeader();
        renderCompareDock();
        const wrap = document.getElementById('results-cards-container');
        if (wrap) wrap.innerHTML = renderResultsCards(store.results);
      } else {
        renderMain(false);
      }
    }
  } catch (err) {
    handleError(err, {
      feature: 'Action',
      title: `Unable to complete action (${action})`,
      retryFn: () => target.click(),
    });
  }
});

// Input & Select change handlers
document.addEventListener('change', async (e) => {
  const target = e.target;
  const action = target.dataset?.action;
  if (!action) return;

  try {
    if (action === 'change-sort') {
      store.sortBy = target.value;
      const wrap = document.getElementById('results-cards-container');
      if (wrap && store.results) {
        wrap.innerHTML = renderResultsCards(store.results);
      } else {
        renderMain(false);
      }
    } else if (action === 'change-brand-filter') {
      store.brandFilter = target.value;
      const wrap = document.getElementById('results-cards-container');
      if (wrap && store.results) {
        wrap.innerHTML = renderResultsCards(store.results);
      } else {
        renderMain(false);
      }
    } else if (action === 'change-compare-category') {
      store.compareCategory = target.value;
      store.compareIds = [];
      await openComparePage();
    } else if (action === 'change-compare-product') {
      const slot = Number(target.dataset.slot);
      const otherSlot = slot === 0 ? 1 : 0;
      const prevVal = store.compareIds[slot];
      const nextVal = target.value;

      if (store.compareIds[otherSlot] === nextVal && prevVal && prevVal !== nextVal) {
        store.compareIds[otherSlot] = prevVal;
      }
      store.compareIds[slot] = nextVal;

      try {
        await runActiveComparison();
        delete store.featureErrors.compare;
      } catch (compErr) {
        console.error('[TechWisee] Failed to compare selected products:', compErr);
        store.featureErrors.compare = compErr.message || 'Unable to compare these models.';
        store.comparisonData = null;
      }
      persistState();
      renderMain(false);
    }
  } catch (err) {
    handleError(err, {
      feature: 'Selection',
      title: 'Could not update selection',
    });
  }
});

document.addEventListener('input', (e) => {
  const target = e.target;
  const action = target.dataset?.action;
  if (action === 'global-search-input') {
    searchState.query = target.value;
    clearTimeout(searchDebounceTimer);
    searchDebounceTimer = setTimeout(() => {
      runGlobalSearch();
    }, 110);
  } else if (action === 'hero-search-input') {
    store.heroSearchQuery = target.value;
  } else if (action === 'search-page-input') {
    store.searchPageQuery = target.value;
    clearTimeout(searchPageDebounceTimer);
    searchPageDebounceTimer = setTimeout(async () => {
      try {
        const pos = target.selectionStart;
        await openSearchPage(store.searchPageQuery, store.searchPageCategory || 'all', false);
        const inp = document.getElementById('search-page-input');
        if (inp) {
          inp.focus();
          if (typeof pos === 'number') inp.setSelectionRange(pos, pos);
        }
      } catch (err) {
        handleError(err, {
          feature: 'Search',
          title: 'Live search failed',
          retryFn: () => openSearchPage(store.searchPageQuery, store.searchPageCategory || 'all', false),
        });
      }
    }, 220);
  } else if (action === 'radar-search-input') {
    const pos = target.selectionStart;
    store.radarQuery = target.value;
    renderMain(false);
    const inp = document.querySelector('[data-action="radar-search-input"]');
    if (inp) {
      inp.focus();
      if (typeof pos === 'number') inp.setSelectionRange(pos, pos);
    }
  } else if (action === 'search-results') {
    store.searchQuery = target.value;
    const wrap = document.getElementById('results-cards-container');
    if (wrap && store.results) {
      wrap.innerHTML = renderResultsCards(store.results);
    }
  } else if (action === 'setup-budget-slide') {
    setSetupBudget(target.value);
    updateSetupSplitDOM();
  }
});

// Global shortcuts & keyboard support for role="button" cards
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    if (searchState.open) {
      closeSearchMenu();
    } else {
      openSearchMenu();
    }
    return;
  }

  if (e.key === 'Escape') {
    if (searchState.open) {
      closeSearchMenu();
      return;
    }
    if (!modalEl.classList.contains('hidden')) {
      modalEl.classList.add('hidden');
      return;
    }
  }

  if (searchState.open) {
    const maxIdx = Math.min(searchState.results.length, 18) - 1;
    if (e.key === 'ArrowDown' && maxIdx >= 0) {
      e.preventDefault();
      searchState.activeIdx = Math.min(maxIdx, searchState.activeIdx + 1);
      updateSearchBody();
    } else if (e.key === 'ArrowUp' && maxIdx >= 0) {
      e.preventDefault();
      searchState.activeIdx = Math.max(0, searchState.activeIdx - 1);
      updateSearchBody();
    } else if (e.key === 'Enter' && maxIdx >= 0) {
      e.preventDefault();
      const picked = searchState.results[searchState.activeIdx];
      if (picked) {
        closeSearchMenu();
        openProductModal(picked.id).catch((err) =>
          handleError(err, {
            feature: 'Product Details',
            title: 'Could not open selected product',
            retryFn: () => openProductModal(picked.id),
          })
        );
      }
    }
    return;
  }

  if (
    (e.key === 'Enter' || e.key === ' ') &&
    e.target.getAttribute &&
    e.target.getAttribute('role') === 'button' &&
    e.target.dataset?.action
  ) {
    e.preventDefault();
    e.target.click();
    return;
  }

  if (e.key === '/' && e.target.tagName !== 'INPUT' && e.target.tagName !== 'SELECT' && modalEl.classList.contains('hidden')) {
    e.preventDefault();
    openSearchMenu();
    return;
  }

  if (store.route !== 'consult' || !modalEl.classList.contains('hidden')) return;
  if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT') return;

  const num = Number(e.key);
  if (num >= 1 && num <= 9) {
    const cards = mainEl.querySelectorAll('.choice-card');
    if (cards[num - 1]) {
      cards[num - 1].click();
    }
  } else if (e.key === 'Enter') {
    const nextBtn = mainEl.querySelector('[data-action="next-question"], [data-action="finish-questionnaire"]');
    if (nextBtn && !nextBtn.disabled) {
      nextBtn.click();
    }
  }
});

async function init() {
  applyTheme();
  renderFooter();

  await Promise.allSettled([
    loadCategoriesData(),
    loadProductsData(),
    loadDiscoveriesData(),
    loadPriceRadarData(),
  ]);

  if (window.location.hash && window.location.hash !== '#home') {
    try {
      await applyHashRoute();
    } catch (err) {
      handleError(err, {
        feature: 'Navigation',
        title: 'Unable to load requested view',
        retryFn: () => applyHashRoute(),
      });
      renderMain(false);
    }
  } else {
    renderMain(false);
  }
}

// Graceful local fallback for any missing or broken product/category image
document.addEventListener(
  'error',
  (e) => {
    const el = e.target;
    if (el && el.tagName === 'IMG' && !el.dataset.fallbackApplied) {
      el.dataset.fallbackApplied = '1';
      el.src = '/static/images/placeholder-product.svg';
    }
  },
  true
);

init();
