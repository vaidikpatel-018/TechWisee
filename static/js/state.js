/**
 * Client-side state store with localStorage persistence for preferences,
 * theme, and side-by-side comparison selections.
 */

const STORAGE_KEY = 'techwisee_state_v3';
const LEGACY_STORAGE_KEY = 'techwise_state_v2';

const defaultState = {
  theme: 'light',
  route: 'home',
  categories: [],
  featuredProducts: [],
  discoveries: null,
  discoveryTab: 'all',
  heroSearchQuery: '',
  searchPageQuery: '',
  searchPageCategory: 'all',
  searchPageData: null,
  activeCategory: null,
  categoryDetail: null,
  questionIndex: 0,
  answers: {},
  mandatoryFlags: { budget: false },
  profile: null,
  results: null,
  previewRelaxed: false,
  explicitRelaxations: [],
  sortBy: 'best_match',
  brandFilter: 'all',
  searchQuery: '',
  compareIds: [],
  compareCategory: 'laptops',
  comparisonData: null,
  mobileMenuOpen: false,
  userAccount: { signedIn: false, name: '', email: '' },
  favorites: [],
  featureErrors: {},
  previewMode: false,
  previewLabel: '',
};

function loadSaved() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY) || localStorage.getItem(LEGACY_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

const saved = loadSaved();

export const store = {
  ...defaultState,
  theme: saved.theme === 'dark' ? 'dark' : 'light',
  activeCategory: typeof saved.activeCategory === 'string' ? saved.activeCategory : null,
  answers: saved.answers && typeof saved.answers === 'object' && !Array.isArray(saved.answers) ? saved.answers : {},
  mandatoryFlags:
    saved.mandatoryFlags && typeof saved.mandatoryFlags === 'object' && !Array.isArray(saved.mandatoryFlags)
      ? saved.mandatoryFlags
      : { budget: false },
  compareIds: Array.isArray(saved.compareIds) ? saved.compareIds.filter((x) => typeof x === 'string') : [],
  compareCategory: typeof saved.compareCategory === 'string' ? saved.compareCategory : 'laptops',
  userAccount:
    saved.userAccount && typeof saved.userAccount === 'object'
      ? {
          signedIn: Boolean(saved.userAccount.signedIn),
          name: typeof saved.userAccount.name === 'string' ? saved.userAccount.name : '',
          email: typeof saved.userAccount.email === 'string' ? saved.userAccount.email : '',
        }
      : { signedIn: false, name: '', email: '' },
  favorites: Array.isArray(saved.favorites) ? saved.favorites.filter((x) => typeof x === 'string') : [],
  featureErrors: {},
};

export function persistState() {
  try {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        theme: store.theme,
        activeCategory: store.activeCategory,
        answers: store.answers,
        mandatoryFlags: store.mandatoryFlags,
        compareIds: store.compareIds,
        compareCategory: store.compareCategory,
        userAccount: store.userAccount,
        favorites: store.favorites,
        // Preserve the existing local watchlist while its controls are hidden.
        priceAlerts: saved.priceAlerts,
      })
    );
  } catch {
    // Ignore storage quota errors cleanly
  }
}

export function resetConsultation() {
  store.questionIndex = 0;
  store.answers = {};
  store.mandatoryFlags = { budget: false };
  store.profile = null;
  store.results = null;
  store.previewRelaxed = false;
  store.explicitRelaxations = [];
  store.brandFilter = 'all';
  store.searchQuery = '';
  persistState();
}

export function escapeHtml(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

export function formatINR(amount) {
  if (!Number.isFinite(amount)) return 'Price unavailable';
  const num = Math.round(amount);
  return `₹${num.toLocaleString('en-IN')}`;
}

export function formatProductPrice(product) {
  if (product.is_preview_only) return formatINR(product.price);
  if (product.is_demo === false) {
    const caps = product.publication?.capabilities || {};
    const priceAllowed = caps.verified_current_prices !== false;
    if (priceAllowed && product.price_resolution?.is_verified_offer && Number.isFinite(product.effective_price)) {
      return formatINR(product.effective_price);
    }
    return 'Live price unavailable.';
  }
  return formatINR(product.effective_price ?? product.price);
}

export function formatExternalPriceNote(product) {
  if (!product || product.is_demo !== false) return '';
  if (product.is_preview_only) {
    const parts = [];
    const mrpOnly = product.price_type === 'MRP';
    if (Number.isFinite(product.price)) {
      const conditional = product.price_conditionality && product.price_conditionality !== 'unconditional';
      const type = mrpOnly ? 'Manufacturer MRP' : conditional ? 'Conditional offer' : 'Observed selling price';
      const retailer = product.price_retailer || product.price_source_publisher;
      const date = product.price_observation_date;
      parts.push([type, retailer, date && `recorded ${date}`].filter(Boolean).join(' · '));
    }
    if (!mrpOnly && Number.isFinite(product.mrp_inr)) parts.push(`Manufacturer MRP ${formatINR(product.mrp_inr)}`);
    if (mrpOnly || !Number.isFinite(product.price)) parts.push('Selling price unavailable');
    const stock = { in_stock: 'In stock at observation', out_of_stock: 'Out of stock at observation' }[product.availability];
    if (stock && product.availability_checked) parts.push(`${stock} (${product.availability_checked})`);
    parts.push('Current price and availability unverified');
    return parts.join(' · ');
  }
  const caps = product.publication?.capabilities || {};
  if (caps.verified_current_prices === false || !Number.isFinite(product.price)) {
    return 'Verified factual specs only — purchase links unavailable';
  }
  const dateSuffix = product.price_observation_date ? ` (${product.price_observation_date})` : '';
  if (product.price_type === 'MRP' || product.reference_price_type === 'official_mrp') {
    return `Manufacturer MRP ${formatINR(product.price)}${dateSuffix} — not a verified selling price`;
  }
  if (product.price_type === 'current_offer' || product.reference_price_type === 'observed_offer') {
    const pub = product.price_source_publisher ? ` on ${product.price_source_publisher}` : '';
    return `Observed offer ${formatINR(product.price)}${pub}${dateSuffix} — unverified`;
  }
  return `Reference price ${formatINR(product.price)}`;
}

export function sanitizeAnswersForCategory(categoryDetail) {
  if (!categoryDetail || !categoryDetail.questionnaire) return;
  const visibleQuestions = categoryDetail.questionnaire.filter((q) => {
    if (!q.condition) return true;
    const val = store.answers[q.condition.field];
    if (q.condition.not_in && q.condition.not_in.includes(val)) return false;
    if (q.condition.in && !q.condition.in.includes(val)) return false;
    return true;
  });
  const visibleMap = new Map(visibleQuestions.map((q) => [q.id, q]));

  for (const key of Object.keys(store.answers)) {
    const q = visibleMap.get(key);
    if (!q) {
      delete store.answers[key];
      continue;
    }
    const validIds = new Set(q.options.map((o) => o.id));
    const cur = store.answers[key];
    if (Array.isArray(cur)) {
      const cleaned = cur.filter((id) => validIds.has(id));
      if (cleaned.length > 0) {
        store.answers[key] = cleaned;
      } else {
        delete store.answers[key];
      }
    } else if (!validIds.has(cur)) {
      delete store.answers[key];
    }
  }
}
