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
            <p class="section-desc" style="margin-top:10px; max-width:620px;">
              Pick a category below to start a short, one-question-at-a-time consultation tailored to how you actually use your gear.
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
            : `<div class="categories-grid match-categories-grid">
          ${store.categories
            .map((cat) => {
              const estSeconds = Math.max(30, Number(cat.question_count || 4) * 10);
              return `
                <button
                  type="button"
                  class="cat-tile match-cat-card"
                  data-action="start-category"
                  data-category="${escapeHtml(cat.id)}"
                >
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
                      <span>${cat.question_count} quick questions &middot; ~${estSeconds}s</span>
                      <span class="cat-editorial-go">Start Guide ${icon('arrow-right', 13)}</span>
                    </div>
                  </div>
                </button>
              `;
            })
            .join('')}
        </div>`
        }
      </div>
    </section>
  `;
}
