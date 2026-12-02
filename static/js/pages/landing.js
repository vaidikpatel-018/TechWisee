import { icon } from '../icons.js';
import { escapeHtml, formatINR, store } from '../state.js';

export function renderLanding() {
  const popularCats = store.categories.filter((c) => c.popular).slice(0, 6);
  const featured = store.featuredProducts.slice(0, 4);

  const bentoSpans = ['span-6', 'span-6', 'span-4', 'span-4', 'span-4', 'span-6'];

  return `
    <section class="hero-section">
      <div class="container hero-grid">
        <div>
          <span class="eyebrow"><span class="dot"></span> TechWise Hardware Advisory</span>
          <h1 class="hero-title">Find the tech that's right for you.</h1>
          <p class="hero-subtitle">
            Tell us what you need. We'll help you discover electronics that actually fit your lifestyle, requirements and budget.
          </p>
          <div class="hero-cta-row">
            <button class="btn btn-accent btn-lg" data-action="go-categories">
              Find my perfect product ${icon('arrow-right', 18)}
            </button>
            <button class="btn btn-secondary btn-lg" data-action="scroll-popular">
              Explore categories
            </button>
          </div>
          <div class="hero-metrics">
            <div>
              <div class="metric-val">12 Categories</div>
              <div class="metric-label">Laptops to studio mics</div>
            </div>
            <div>
              <div class="metric-val">60–90 sec</div>
              <div class="metric-label">Conversational guidance</div>
            </div>
            <div>
              <div class="metric-val">Zero Bias</div>
              <div class="metric-label">Strict constraint protection</div>
            </div>
          </div>
        </div>

        <div class="hero-visual-frame">
          <img src="/static/images/hero-showcase.jpg" alt="Curated minimalist laptop, smartphone, studio headphones, and mirrorless camera on an architectural studio surface" />
          <div class="hero-index-bar">
            <button class="hero-index-item" data-action="start-category" data-category="laptops">
              <span class="hero-index-num">01 / COMPUTE</span>
              <span class="hero-index-name">Laptops</span>
            </button>
            <button class="hero-index-item" data-action="start-category" data-category="smartphones">
              <span class="hero-index-num">02 / MOBILE</span>
              <span class="hero-index-name">Smartphones</span>
            </button>
            <button class="hero-index-item" data-action="start-category" data-category="headphones">
              <span class="hero-index-num">03 / AUDIO</span>
              <span class="hero-index-name">Headphones</span>
            </button>
            <button class="hero-index-item" data-action="start-category" data-category="cameras">
              <span class="hero-index-num">04 / OPTICS</span>
              <span class="hero-index-name">Cameras</span>
            </button>
          </div>
        </div>
      </div>
    </section>

    <section class="section" id="popular-categories">
      <div class="container">
        <div class="section-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> Category Discovery</span>
            <h2 class="section-title">Popular Electronics Categories</h2>
          </div>
          <div style="display:flex; gap:12px; align-items:center; flex-wrap:wrap;">
            <p class="section-desc">Each category uses its own domain-tuned questionnaire and scoring weights.</p>
            <button class="btn btn-secondary" data-action="go-categories">
              View all 12 ${icon('chevron-right', 16)}
            </button>
          </div>
        </div>

        <div class="bento-categories">
          ${popularCats
            .map((cat, idx) => {
              const span = bentoSpans[idx] || 'span-4';
              return `
                <button class="cat-tile ${span}" data-action="start-category" data-category="${escapeHtml(cat.id)}">
                  <div class="cat-tile-media">
                    <img src="${escapeHtml(cat.image)}" alt="${escapeHtml(cat.name)}" loading="lazy" />
                  </div>
                  <div class="cat-tile-body">
                    <div class="cat-tile-top">
                      <span class="cat-tile-name">${escapeHtml(cat.name)}</span>
                      ${icon(cat.icon, 18)}
                    </div>
                    <span class="cat-tile-tagline">${escapeHtml(cat.description)}</span>
                    <div class="cat-tile-meta">
                      <span>${cat.question_count} adaptive steps</span>
                      <span>Consult &rarr;</span>
                    </div>
                  </div>
                </button>
              `;
            })
            .join('')}
        </div>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <div class="section-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> Methodology</span>
            <h2 class="section-title">How TechWise Works</h2>
          </div>
          <p class="section-desc">No account required. Move from everyday needs to a transparent shortlist in under two minutes.</p>
        </div>

        <div class="process-strip">
          <div class="process-step">
            <span class="process-num">STEP 01 · CONSULTATION</span>
            <h3>Conversational requirement capture</h3>
            <p>Answer one visual question at a time—focused on your workflow, room or carry style, and real deal-breakers rather than raw jargon.</p>
          </div>
          <div class="process-step">
            <span class="process-num">STEP 02 · HARD CONSTRAINTS</span>
            <h3>Strict filtering before scoring</h3>
            <p>Mandatory rules like your maximum budget or minimum RAM are enforced first via Pandas boolean filters—so high-priced flagships never sneak in.</p>
          </div>
          <div class="process-step">
            <span class="process-num">STEP 03 · VERDICT</span>
            <h3>Weighted match &amp; side-by-side comparison</h3>
            <p>Review personalized explanations, shortlist any two contenders, and inspect meaningful spec leads tailored to your priorities.</p>
          </div>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <div class="section-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> Consultant Standard</span>
            <h2 class="section-title">Why use TechWise?</h2>
          </div>
          <p class="section-desc">Built as an honest advisor—not an affiliate storefront chasing commissions.</p>
        </div>

        <div class="why-split">
          <div class="why-panel">
            <span class="eyebrow">Typical E-Commerce Grids</span>
            <h3 style="font-family:var(--font-display); font-size:21px; margin:12px 0 8px;">Overwhelming &amp; Pay-to-Play</h3>
            <ul class="why-list" style="color:var(--ink-secondary);">
              <li>${icon('x', 16)} <span>Sponsored listings crowd the top regardless of fit.</span></li>
              <li>${icon('x', 16)} <span>Raw checkbox sidebars assume you already know GPU wattages or panel tech.</span></li>
              <li>${icon('x', 16)} <span>"Recommended" upsells push you ₹25,000 past your actual budget.</span></li>
              <li>${icon('x', 16)} <span>Spec tables dump 40 numbers without explaining real-world trade-offs.</span></li>
            </ul>
          </div>

          <div class="why-panel dark-accent">
            <span class="eyebrow" style="color:var(--accent);"><span class="dot"></span> TechWise Advisory</span>
            <h3 style="font-family:var(--font-display); font-size:21px; margin:12px 0 8px;">Requirement-First Engineering</h3>
            <ul class="why-list">
              <li>${icon('check', 16)} <span>Mandatory constraints are strictly honored—or clearly diagnosed if 0 items qualify.</span></li>
              <li>${icon('check', 16)} <span>Category-specific weights: camera metrics for phones, room light for TVs, capsule rejection for mics.</span></li>
              <li>${icon('check', 16)} <span>Balanced pros, caveats, and context-aware comparison verdicts.</span></li>
              <li>${icon('check', 16)} <span>Transparent demonstration catalog with zero fake live-price claims.</span></li>
            </ul>
          </div>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <div class="section-header">
          <div>
            <span class="eyebrow"><span class="dot"></span> Demonstration Catalog Preview</span>
            <h2 class="section-title">Featured Electronics</h2>
          </div>
          <p class="section-desc">Hardware entries across categories with verified Indian market reference pricing (INR ₹).</p>
        </div>

        <div class="featured-grid">
          ${featured
            .map(
              (p) => `
              <div class="mini-prod-card">
                <div class="mini-prod-img">
                  <img src="${escapeHtml(p.image)}" alt="${escapeHtml(p.full_name)}" loading="lazy" />
                </div>
                <div class="mini-prod-body">
                  <span class="mini-prod-cat">${escapeHtml(p.category)} · Demo Data</span>
                  <div class="mini-prod-title">${escapeHtml(p.full_name)}</div>
                  <p style="margin:0; font-size:13px; color:var(--ink-secondary); line-height:1.45;">${escapeHtml(p.description)}</p>
                  <div class="mini-prod-price" style="display:flex; justify-content:space-between; align-items:center;">
                    <span>${formatINR(p.price)} <span style="font-size:10.5px; font-weight:400; color:var(--ink-muted);">INR</span></span>
                    <button class="btn btn-secondary btn-sm" data-action="open-product" data-id="${escapeHtml(p.id)}">Specs</button>
                  </div>
                </div>
              </div>
            `
            )
            .join('')}
        </div>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <div class="engine-card">
          <div>
            <span class="eyebrow"><span class="dot"></span> Python Recommendation Architecture</span>
            <h2 class="section-title" style="margin-bottom:14px;">Personalized Scoring, Explained Honestly</h2>
            <p style="color:var(--ink-secondary); margin:0 0 20px;">
              Under the hood, TechWise runs a structured Python pipeline powered by <strong>Pandas</strong>, <strong>NumPy</strong>, and <strong>Scikit-learn</strong>. Instead of claiming black-box AI magic, every score is derived from strict constraint filtering, min-max normalized specs, configurable category weights, and cosine similarity alignment.
            </p>
            <div style="display:flex; gap:10px; flex-wrap:wrap;">
              <button class="btn btn-primary" data-action="go-categories">Start Consultation</button>
              <button class="btn btn-secondary" data-action="go-setup">Preview "Build My Setup"</button>
            </div>
          </div>

          <div class="engine-pipeline">
            <div class="pipe-row">
              <span><strong>1.</strong> Separate strict rules vs. soft preferences</span>
              <span class="pipe-tag">Profiler</span>
            </div>
            <div class="pipe-row">
              <span><strong>2.</strong> Filter out budget &amp; spec violations</span>
              <span class="pipe-tag">Pandas Mask</span>
            </div>
            <div class="pipe-row">
              <span><strong>3.</strong> Normalize category-specific metrics</span>
              <span class="pipe-tag">MinMaxScaler</span>
            </div>
            <div class="pipe-row">
              <span><strong>4.</strong> Weighted score + cosine vector fit</span>
              <span class="pipe-tag">Scikit-learn</span>
            </div>
            <div class="pipe-row">
              <span><strong>5.</strong> Generate factual reasons &amp; trade-offs</span>
              <span class="pipe-tag">Explainer</span>
            </div>
          </div>
        </div>
      </div>
    </section>
  `;
}
