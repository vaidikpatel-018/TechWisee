import { icon } from '../icons.js';
import { escapeHtml, store } from '../state.js';

/**
 * Step 1 of the Find My Match guided buying journey.
 * Reuses existing category metadata and artwork from store.categories and
 * launches the existing category-specific questionnaire via startCategoryConsult().
 */
export function renderFindMyMatch() {
  const resumeCategory =
    store.activeCategory && store.categoryDetail ? store.categoryDetail : null;

  return `
    <section class="page-header match-journey-header">
      <div class="container">
        <div class="match-journey-top">
          <button type="button" class="btn btn-ghost btn-sm" data-action="go-home">
            ${icon('arrow-left', 15)} Home
          </button>
          <ol class="match-steps-bar" aria-label="Find My Match steps">
            <li class="match-step current">
              <span class="match-step-num">1</span>
              <span>Choose category</span>
            </li>
            <li class="match-step">
              <span class="match-step-num">2</span>
              <span>Answer quick questions</span>
            </li>
            <li class="match-step">
              <span class="match-step-num">3</span>
              <span>Review tailored matches</span>
            </li>
          </ol>
        </div>

        <div class="match-hero-intro">
          <div>
            <span class="eyebrow"><span class="dot"></span> Guided Buying Journey</span>
            <h1 class="section-title" style="font-size:clamp(2rem,3.4vw,2.75rem);">
              What are you looking to buy?
            </h1>
            <p class="section-desc" style="margin-top:8px; max-width:620px;">
              Choose a category to find your perfect match.
            </p>
          </div>
          <div class="match-hero-aside">
            <button type="button" class="btn btn-secondary btn-sm" data-action="go-categories">
              Prefer open browsing? Explore catalog
            </button>
          </div>
        </div>

        ${
          resumeCategory
            ? `<div class="match-resume-bar">
                <div class="match-resume-copy">
                  <span class="eyebrow">In Progress</span>
                  <span>Continue your <strong>${escapeHtml(resumeCategory.name)}</strong> consultation or jump back to your tailored picks.</span>
                </div>
                <div style="display:flex; gap:10px; flex-wrap:wrap;">
                  <button type="button" class="btn btn-secondary btn-sm" data-action="start-category" data-category="${escapeHtml(resumeCategory.id)}">
                    ${icon('arrow-right', 14)} Resume ${escapeHtml(resumeCategory.name)} Q&amp;A
                  </button>
                  ${
                    store.results && store.results.profile?.category_id === resumeCategory.id
                      ? `<button type="button" class="btn btn-accent btn-sm" data-action="go-results">
                          View Recommendations
                        </button>`
                      : ''
                  }
                </div>
              </div>`
            : ''
        }
      </div>
    </section>

    <section class="match-categories-section">
      <div class="container">
        ${
          store.featureErrors?.categories && store.categories.length === 0
            ? `<div class="fallback-panel" style="margin-bottom:48px;">
                <h3 style="margin:0 0 8px;">Unable to load electronics categories</h3>
                <p style="color:var(--ink-secondary); margin:0 0 16px;">${escapeHtml(store.featureErrors.categories)}</p>
                <button type="button" class="btn btn-primary btn-sm" data-action="retry-categories">Retry Categories</button>
              </div>`
            : `<div class="match-categories-grid">
          ${store.categories
            .map(
              (cat) => `
                <button
                  type="button"
                  class="match-category-tile"
                  data-action="start-category"
                  data-category="${escapeHtml(cat.id)}"
                >
                  <span class="match-category-name">${escapeHtml(cat.name)}</span>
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
