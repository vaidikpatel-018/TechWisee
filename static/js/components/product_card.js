import { icon } from '../icons.js';
import { getCardSpecHighlights } from '../specs.js';
import { escapeHtml, formatExternalPriceNote, formatINR, formatProductPrice, store } from '../state.js';

const CATEGORY_NAME_FALLBACK = {
  laptops: 'Laptops',
  smartphones: 'Smartphones',
  televisions: 'Televisions',
  monitors: 'Monitors',
  cameras: 'Cameras',
  headphones: 'Headphones & Earbuds',
  microphones: 'Microphones',
  keyboards: 'Keyboards',
  mice: 'Computer Mice',
  speakers: 'Speakers',
  tablets: 'Tablets',
  gaming: 'Gaming Gear',
};

export function getCategoryDisplayName(catId) {
  const found = (store.categories || []).find((c) => c.id === catId);
  if (found && found.name) return found.name;
  return CATEGORY_NAME_FALLBACK[catId] || catId;
}

export function renderPhotoCredit(product) {
  const photo = product.image_attribution;
  if (!photo) return '';
  return `<small><a href="${escapeHtml(photo.source_url)}">${escapeHtml(photo.title)}</a>
    by ${escapeHtml(photo.author)} · <a href="${escapeHtml(photo.license_url)}">${escapeHtml(photo.license)}</a>
    · ${escapeHtml(photo.changes)}</small>`;
}

/**
 * Shared editorial product card used in Today's Tech Discoveries and Search Results.
 */
export function renderProductCard(product, options = {}) {
  const { badge = '', summaryText = '' } = options;
  const isCompared = store.compareIds.includes(product.id);
  const specHighlights = getCardSpecHighlights(product, 3);
  const categoryName = getCategoryDisplayName(product.category);
  const blurb = summaryText || product.description || '';

  return `
    <article class="product-card ${isCompared ? 'is-compared' : ''}">
      <div
        class="product-card-media"
        data-action="open-product"
        data-id="${escapeHtml(product.id)}"
        role="button"
        tabindex="0"
        aria-label="Inspect details for ${escapeHtml(product.full_name)}"
      >
        <img src="${escapeHtml(product.image)}" alt="${escapeHtml(product.full_name)}" loading="lazy" />
        ${badge ? `<span class="product-card-badge">${escapeHtml(badge)}</span>` : ''}
      </div>

      <div class="product-card-body">
        ${renderPhotoCredit(product)}
        <div class="product-card-meta">
          <span class="product-card-kicker">${escapeHtml(product.brand)} &middot; ${escapeHtml(categoryName)}</span>
          ${Number.isFinite(product.rating) ? `<span
            class="product-card-rating"
            ${product.is_demo === false ? '' : `title="Illustrative catalogue rating${Number.isFinite(product.review_count) ? ` (${product.review_count} demo entries)` : ''} — not verified customer reviews"`}
            aria-label="${product.is_demo === false ? 'Catalogue' : 'Illustrative catalogue'} rating ${product.rating} out of 5"
          >
            ${icon('star', 13)} ${product.rating} ${product.is_demo === false ? '' : '<span class="rating-demo-tag">Demo</span>'}
          </span>` : ''}
        </div>

        <h3 class="product-card-title">
          <button type="button" class="product-card-title-btn" data-action="open-product" data-id="${escapeHtml(product.id)}">
            ${escapeHtml(product.full_name)}
          </button>
        </h3>

        ${
          specHighlights.length
            ? `<ul class="product-card-specs" aria-label="Key specifications">
                ${specHighlights.map((s) => `<li title="${escapeHtml(s.label)}">${escapeHtml(s.value)}</li>`).join('')}
              </ul>`
            : ''
        }

        <p class="product-card-desc">${escapeHtml(blurb)}</p>

        <div class="product-card-footer">
          <div class="product-card-pricing">
            <div class="product-card-price">${formatProductPrice(product)}</div>
            ${product.is_demo === false
              ? `<div class="product-card-price-note">${escapeHtml(formatExternalPriceNote(product))}</div>`
              : Number.isFinite(product.price)
                ? `<div class="product-card-price-note">${product.reference_price_type === 'importer_estimate' ? 'Demo import estimate' : 'Demo reference price'}</div>`
                : ''}
          </div>

          <div class="product-card-actions">
            <button
              type="button"
              class="btn btn-ghost btn-sm card-compare-btn ${isCompared ? 'is-active' : ''}"
              data-action="toggle-compare"
              data-id="${escapeHtml(product.id)}"
              data-category="${escapeHtml(product.category)}"
              aria-pressed="${isCompared}"
              title="${isCompared ? 'Remove from comparison' : 'Add to comparison'}"
            >
              ${icon(isCompared ? 'check' : 'git-compare', 14)}
              <span>${isCompared ? 'Comparing' : 'Compare'}</span>
            </button>

            <button
              type="button"
              class="btn btn-secondary btn-sm card-details-btn"
              data-action="open-product"
              data-id="${escapeHtml(product.id)}"
            >
              <span>Details</span>
              ${icon('arrow-right', 13)}
            </button>
          </div>
        </div>
      </div>
    </article>
  `;
}
