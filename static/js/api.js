/**
 * Typed JSON API client for TechWisee Python/Flask backend.
 */

async function requestJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

export const api = {
  getCategories: () => requestJson('/api/categories'),
  getCategoryDetail: (categoryId) => requestJson(`/api/categories/${encodeURIComponent(categoryId)}`),
  getProducts: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, v);
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson(`/api/products${suffix}`);
  },
  searchCatalog: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, v);
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson(`/api/search${suffix}`);
  },
  getDiscoveries: () => requestJson('/api/discoveries'),
  getPriceRadar: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, v);
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson(`/api/price-radar${suffix}`);
  },
  getProduct: (id) => requestJson(`/api/products/${encodeURIComponent(id)}`),
  getBestTimeToBuy: (id) => requestJson(`/api/products/${encodeURIComponent(id)}/best-time-to-buy`),
  getProductPriceRadar: (id) => requestJson(`/api/products/${encodeURIComponent(id)}/price-radar`),
  buildProfile: (payload) =>
    requestJson('/api/profile', { method: 'POST', body: JSON.stringify(payload) }),
  recommend: (payload) =>
    requestJson('/api/recommend', { method: 'POST', body: JSON.stringify(payload) }),
  compare: (payload) =>
    requestJson('/api/compare', { method: 'POST', body: JSON.stringify(payload) }),
};
