import { icon } from '../icons.js';
import { buildTechWiseeVerdict, getGroupedSpecifications } from '../specs.js';
import {
  escapeHtml,
  formatCollectorPriceState,
  formatExternalPriceNote,
  formatINR,
  formatProductPrice,
  getProductTitle,
  store,
} from '../state.js';
import { getCategoryDisplayName, renderPhotoCredit } from './product_card.js';

function renderSpecsSection(product, categoryName) {
  const { groups, ratings } = getGroupedSpecifications(product);

  return `
    <section class="pd-section" aria-labelledby="pd-specs-heading">
      <div class="pd-section-head">
        <div>
          <span class="eyebrow"><span class="dot"></span> Hardware Profile</span>
          <h3 id="pd-specs-heading" class="pd-section-title">Key Specifications</h3>
        </div>
        <span class="pd-section-meta">${escapeHtml(categoryName)} &middot; Reference configuration</span>
      </div>

      <div class="pd-spec-groups">
        ${groups
          .map(
            (group) => `
          <div class="pd-spec-group">
            <h4 class="pd-spec-group-title">${escapeHtml(group.title)}</h4>
            <dl class="pd-spec-list">
              ${group.items
                .map(
                  (item) => `
                <div class="pd-spec-row">
                  <dt>${escapeHtml(item.label)}</dt>
                  <dd>${escapeHtml(item.value)}</dd>
                </div>
              `
                )
                .join('')}
            </dl>
          </div>
        `
          )
          .join('')}
      </div>

      ${
        ratings.length > 0
          ? `
        <div class="pd-ratings-box">
          <div class="pd-ratings-head">
            <span class="pd-ratings-title">Internal Catalogue Evaluation Scores</span>
            <span class="pd-ratings-note">Internal heuristic scores (out of 10) used by the matching &amp; comparison engine — not independent reviews or lab ratings</span>
          </div>
          <div class="pd-ratings-grid">
            ${ratings
              .map(
                (r) => `
              <div class="pd-rating-item">
                <div class="pd-rating-row">
                  <span class="pd-rating-label">${escapeHtml(r.label)}</span>
                  <span class="pd-rating-val">${escapeHtml(r.formatted)}</span>
                </div>
                <div class="pd-rating-track" aria-hidden="true">
                  <div class="pd-rating-fill" style="width:${r.pct}%;"></div>
                </div>
              </div>
            `
              )
              .join('')}
          </div>
        </div>
      `
          : ''
      }
    </section>
  `;
}

function renderVerdictSection(product) {
  const { bestSuitedFor, thinkTwiceIf } = buildTechWiseeVerdict(product);
  if (!bestSuitedFor && !thinkTwiceIf) return '';

  return `
    <section class="pd-section pd-verdict-section" aria-labelledby="pd-verdict-heading">
      <div class="pd-section-head" style="margin-bottom:12px;">
        <div>
          <span class="eyebrow"><span class="dot"></span> Editorial Summary</span>
          <h3 id="pd-verdict-heading" class="pd-section-title">TechWisee Verdict</h3>
        </div>
        <span class="pd-section-meta">Derived from catalogue specs &amp; trade-offs</span>
      </div>

      <div class="pd-verdict-card">
        <div class="pd-verdict-grid ${!bestSuitedFor || !thinkTwiceIf ? 'single-col' : ''}">
          ${
            bestSuitedFor
              ? `
            <div class="pd-verdict-col suited">
              <h4 class="pd-verdict-label">
                ${icon('compass', 15)}
                <span>Best suited for</span>
              </h4>
              <p class="pd-verdict-text">${escapeHtml(bestSuitedFor)}</p>
            </div>
          `
              : ''
          }
          ${
            thinkTwiceIf
              ? `
            <div class="pd-verdict-col caution">
              <h4 class="pd-verdict-label">
                ${icon('info', 15)}
                <span>Think twice if</span>
              </h4>
              <p class="pd-verdict-text">${escapeHtml(thinkTwiceIf)}</p>
            </div>
          `
              : ''
          }
        </div>
      </div>
    </section>
  `;
}

export function renderProductDetailModalHtml(product) {
  const categoryName = getCategoryDisplayName(product.category);
  const isFav = store.favorites.includes(product.id);
  const isCompared = store.compareIds.includes(product.id);
  const isSvg = String(product.image || '').endsWith('.svg');
  const imageSrc = product.image || '/static/images/placeholder-product.svg';
  const collectorState = product.collector_price ? formatCollectorPriceState(product.collector_price) : null;

  return `
    <div class="modal-card pd-modal" tabindex="-1">
      <div class="pd-topbar">
        <div class="pd-breadcrumb">
          <span>${escapeHtml(product.brand)}</span>
          <span class="pd-sep" aria-hidden="true">/</span>
          <span>${escapeHtml(categoryName)}</span>
          ${collectorState ? `<span class="pd-rating-inline"><span class="pd-rating-disclosure">${escapeHtml(collectorState.badge)}</span></span>` : ''}
          ${Number.isFinite(product.rating) ? `<span class="pd-rating-inline"
            ${product.is_demo === false ? '' : 'title="Illustrative catalogue rating — not verified customer reviews"'}>
            <span class="pd-rating-score">${icon('star', 13)}<span>${product.rating}</span></span>
            <span class="pd-rating-disclosure">${product.is_demo === false ? 'Catalogue rating' : 'Illustrative catalogue rating &middot; Demo data'}${Number.isFinite(product.review_count) ? ` (${product.review_count} ${product.is_demo === false ? 'reviews' : 'sample'})` : ''}</span>
          </span>` : ''}
        </div>
        <button type="button" class="icon-btn pd-close-btn" data-action="close-modal" aria-label="Close product details">
          ${icon('x', 18)}
        </button>
      </div>

      <div class="pd-hero">
        <div class="pd-media-col">
          <div class="pd-media-frame">
            <img src="${escapeHtml(imageSrc)}" alt="${escapeHtml(product.image_attribution?.caption || `${product.full_name} — representative ${categoryName} category artwork`)}" />
          </div>
          <div class="pd-media-caption">
            ${icon('image', 13)}
            <span>
              ${
                product.image_attribution
                  ? `${escapeHtml(product.image_attribution.caption)} ${renderPhotoCredit(product)}`
                  : isSvg
                  ? 'Category illustration — representative artwork, not a model-specific photo'
                  : 'Representative category artwork — not a model-specific photograph'
              }
            </span>
          </div>
        </div>

        <div class="pd-summary-col">
          <div>
            <div class="pd-brand-line">${escapeHtml(product.brand)} &middot; ${escapeHtml(categoryName)}</div>
            <h2 id="modal-dialog-title" class="pd-title">${escapeHtml(getProductTitle(product))}</h2>

            <div class="pd-price-block">
              <div class="pd-price-main">${formatProductPrice(product)}</div>
              ${collectorState
                ? `<div class="pd-price-meta">${escapeHtml([collectorState.note, collectorState.refreshNote, collectorState.movementNote].filter(Boolean).join(' · '))}</div>`
                : product.is_demo === false
                  ? `<div class="pd-price-meta">${escapeHtml(formatExternalPriceNote(product))} &middot; ${escapeHtml(product.data_source || 'External')}</div>`
                  : Number.isFinite(product.price) ? `<div class="pd-price-meta">
                ${product.reference_price_type === 'importer_estimate' ? 'Demo Import Estimate' : 'Demo Reference Price'}
                &middot; ${escapeHtml(product.data_source)}${product.last_updated ? ` (Updated ${escapeHtml(product.last_updated)}${product.reference_price_verification === 'verified' ? '' : ' &middot; Unverified'})` : ''}
              </div>` : ''}
            </div>

            <p class="pd-description">${escapeHtml(product.description)}</p>
          </div>

          <div class="pd-actions-wrap">
            <div class="pd-actions-primary-row">
              <button
                type="button"
                class="btn btn-primary pd-btn-compare ${isCompared ? 'is-selected' : ''}"
                data-action="toggle-compare"
                data-id="${escapeHtml(product.id)}"
                data-category="${escapeHtml(product.category)}"
                aria-pressed="${isCompared}"
              >
                ${icon(isCompared ? 'check' : 'git-compare', 16)}
                <span>${isCompared ? 'In Compare List' : 'Compare Product'}</span>
              </button>

              ${
                isCompared
                  ? `<button type="button" class="btn btn-accent pd-btn-open-compare" data-action="go-compare">
                      <span>Open Comparison</span>
                      ${icon('arrow-right', 15)}
                    </button>`
                  : ''
              }
            </div>

            <div class="pd-actions-secondary-row">
              <button
                type="button"
                class="btn btn-secondary btn-sm ${isFav ? 'is-active' : ''}"
                data-action="toggle-favorite"
                data-id="${escapeHtml(product.id)}"
                aria-pressed="${isFav}"
              >
                ${icon('heart', 15)}
                <span>${isFav ? 'Saved' : 'Save Product'}</span>
              </button>

              ${collectorState?.purchaseLink ? `<a
                class="btn btn-ghost btn-sm pd-btn-retail"
                href="${escapeHtml(collectorState.purchaseLink)}"
                target="_blank"
                rel="noopener noreferrer"
              >
                <span>View Retailer Listing</span>
                ${icon('external-link', 13)}
              </a>` : product.purchase_url && product.is_demo !== false ? `<button
                type="button"
                class="btn btn-ghost btn-sm pd-btn-retail"
                data-action="demo-purchase-link"
                data-url="${escapeHtml(product.purchase_url)}"
                data-name="${escapeHtml(getProductTitle(product))}"
              >
                <span>Retail Info (Demo)</span>
                ${icon('external-link', 13)}
              </button>` : ''}
            </div>
          </div>
        </div>
      </div>

      ${renderSpecsSection(product, categoryName)}

      ${
        (product.highlights || []).length > 0 || (product.caveats || []).length > 0
          ? `<section class="pd-section" aria-label="Strengths and considerations">
        <div class="pd-tradeoffs">
          <div class="pd-tradeoff-col pros">
            <h3 class="pd-tradeoff-title">
              <span class="pd-tradeoff-icon pros">${icon('check', 15)}</span>
              <span>Key Strengths</span>
            </h3>
            <ul class="pd-tradeoff-list">
              ${(product.highlights || [])
                .map((h) => `<li>${icon('check', 14)}<span>${escapeHtml(h)}</span></li>`)
                .join('')}
            </ul>
          </div>

          <div class="pd-tradeoff-col cons">
            <h3 class="pd-tradeoff-title">
              <span class="pd-tradeoff-icon cons">${icon('alert-triangle', 15)}</span>
              <span>Considerations</span>
            </h3>
            <ul class="pd-tradeoff-list">
              ${(product.caveats || [])
                .map((c) => `<li>${icon('alert-triangle', 14)}<span>${escapeHtml(c)}</span></li>`)
                .join('')}
            </ul>
          </div>
        </div>
      </section>`
          : ''
      }

      ${product.is_demo === false ? '' : renderVerdictSection(product)}
    </div>
  `;
}
