import { icon } from '../icons.js';
import { escapeHtml, formatINR, store } from '../state.js';

export function renderCompare(categoryProducts = []) {
  const comp = store.comparisonData;
  const catId = store.compareCategory || 'laptops';
  const idA = store.compareIds[0] || (categoryProducts[0] && categoryProducts[0].id) || '';
  const idB = store.compareIds[1] || (categoryProducts[1] && categoryProducts[1].id) || '';

  return `
    <section class="compare-shell">
      <div class="container">
        <div class="section-header" style="margin-bottom:24px;">
          <div>
            <span class="eyebrow"><span class="dot"></span> Side-by-Side Hardware Lab</span>
            <h1 class="section-title">Product Comparison</h1>
          </div>
          <p class="section-desc">
            Select any two products in the same category. Objective leads are highlighted without assuming one metric fits everyone.
          </p>
        </div>

        <div class="compare-picker">
          <div>
            <label class="eyebrow" style="display:block; margin-bottom:6px;" for="comp-cat-select">Category</label>
            <select id="comp-cat-select" class="select-input" style="width:100%;" data-action="change-compare-category">
              ${store.categories
                .map(
                  (c) => `<option value="${escapeHtml(c.id)}" ${catId === c.id ? 'selected' : ''}>${escapeHtml(c.name)}</option>`
                )
                .join('')}
            </select>
          </div>
          <div>
            <label class="eyebrow" style="display:block; margin-bottom:6px;" for="comp-a-select">Contender A</label>
            <select id="comp-a-select" class="select-input" style="width:100%;" data-action="change-compare-product" data-slot="0">
              ${categoryProducts
                .map(
                  (p) => `<option value="${escapeHtml(p.id)}" ${idA === p.id ? 'selected' : ''}>${escapeHtml(p.full_name)} (${formatINR(p.price)})</option>`
                )
                .join('')}
            </select>
          </div>
          <div>
            <label class="eyebrow" style="display:block; margin-bottom:6px;" for="comp-b-select">Contender B</label>
            <select id="comp-b-select" class="select-input" style="width:100%;" data-action="change-compare-product" data-slot="1">
              ${categoryProducts
                .map(
                  (p) => `<option value="${escapeHtml(p.id)}" ${idB === p.id ? 'selected' : ''}>${escapeHtml(p.full_name)} (${formatINR(p.price)})</option>`
                )
                .join('')}
            </select>
          </div>
        </div>

        ${
          store.featureErrors?.compare
            ? `<div class="fallback-panel">
                <h3 style="margin:0 0 8px;">Unable to load product comparison</h3>
                <p style="color:var(--ink-secondary); margin:0 0 16px;">${escapeHtml(store.featureErrors.compare)}</p>
                <button type="button" class="btn btn-primary btn-sm" data-action="retry-compare">Retry Comparison</button>
              </div>`
            : !comp
              ? `<div class="profile-card">
                  <p style="color:var(--ink-secondary); margin:0;">Select two distinct products above to inspect their side-by-side comparison.</p>
                </div>`
              : `
          <div class="verdict-box">
            <span class="eyebrow" style="color:var(--accent);"><span class="dot"></span> ${
              comp.verdict.tailored_to_user ? 'Personalized Consultant Verdict' : 'Balanced Consultant Verdict'
            }</span>
            <h2 style="font-family:var(--font-display); font-size:clamp(1.35rem,2.4vw,1.9rem); margin:10px 0 8px;">
              ${escapeHtml(comp.verdict.headline)}
            </h2>
            <p style="margin:0; opacity:0.86; font-size:15px; max-width:820px;">
              ${escapeHtml(comp.verdict.summary)}
            </p>
          </div>

          <div class="compare-table-wrap">
            <div class="compare-grid-header">
              <div class="compare-cell compare-label">Specification</div>
              <div class="compare-cell compare-product-head">
                <img
                  src="${escapeHtml(comp.product_a.image)}"
                  alt="${escapeHtml(comp.product_a.full_name)}"
                  class="compare-head-img"
                  data-action="open-product"
                  data-id="${escapeHtml(comp.product_a.id)}"
                  role="button"
                  tabindex="0"
                />
                <div class="compare-head-meta">
                  <div>
                    <div class="compare-brand">${escapeHtml(comp.product_a.brand)}</div>
                    <button type="button" class="product-card-title-btn compare-model-title" data-action="open-product" data-id="${escapeHtml(comp.product_a.id)}">
                      ${escapeHtml(comp.product_a.model)}
                    </button>
                  </div>
                  <button type="button" class="btn btn-secondary btn-sm" data-action="open-product" data-id="${escapeHtml(comp.product_a.id)}">Details</button>
                </div>
              </div>
              <div class="compare-cell compare-product-head">
                <img
                  src="${escapeHtml(comp.product_b.image)}"
                  alt="${escapeHtml(comp.product_b.full_name)}"
                  class="compare-head-img"
                  data-action="open-product"
                  data-id="${escapeHtml(comp.product_b.id)}"
                  role="button"
                  tabindex="0"
                />
                <div class="compare-head-meta">
                  <div>
                    <div class="compare-brand">${escapeHtml(comp.product_b.brand)}</div>
                    <button type="button" class="product-card-title-btn compare-model-title" data-action="open-product" data-id="${escapeHtml(comp.product_b.id)}">
                      ${escapeHtml(comp.product_b.model)}
                    </button>
                  </div>
                  <button type="button" class="btn btn-secondary btn-sm" data-action="open-product" data-id="${escapeHtml(comp.product_b.id)}">Details</button>
                </div>
              </div>
            </div>

            ${comp.rows
              .map(
                (r) => `
                <div class="compare-row ${r.meaningful_diff ? 'diff' : ''}">
                  <div class="compare-cell compare-label">
                    <span>${escapeHtml(r.label)}</span>
                    ${r.meaningful_diff ? '<span style="width:6px;height:6px;border-radius:50%;background:var(--accent);"></span>' : ''}
                  </div>
                  <div class="compare-cell ${r.winner === 'a' ? 'winner' : ''}">
                    <span>${escapeHtml(r.value_a)}</span>
                    ${r.winner === 'a' ? '<span class="win-badge">Advantage</span>' : ''}
                  </div>
                  <div class="compare-cell ${r.winner === 'b' ? 'winner' : ''}">
                    <span>${escapeHtml(r.value_b)}</span>
                    ${r.winner === 'b' ? '<span class="win-badge">Advantage</span>' : ''}
                  </div>
                </div>
              `
              )
              .join('')}
          </div>

          <div class="pros-cons-grid">
            <div class="profile-card">
              <span class="eyebrow">${escapeHtml(comp.product_a.full_name)}</span>
              <h3 style="font-family:var(--font-display); margin:8px 0 12px;">Advantages &amp; Trade-offs</h3>
              <ul class="reason-list" style="margin-bottom:14px;">
                ${comp.advantages.a.pros.map((p) => `<li><span style="color:var(--emerald);">${icon('check', 15)}</span><span>${escapeHtml(p)}</span></li>`).join('')}
              </ul>
              <ul class="reason-list">
                ${comp.advantages.a.cons.map((c) => `<li><span style="color:var(--amber);">${icon('alert-triangle', 15)}</span><span>${escapeHtml(c)}</span></li>`).join('')}
              </ul>
            </div>

            <div class="profile-card">
              <span class="eyebrow">${escapeHtml(comp.product_b.full_name)}</span>
              <h3 style="font-family:var(--font-display); margin:8px 0 12px;">Advantages &amp; Trade-offs</h3>
              <ul class="reason-list" style="margin-bottom:14px;">
                ${comp.advantages.b.pros.map((p) => `<li><span style="color:var(--emerald);">${icon('check', 15)}</span><span>${escapeHtml(p)}</span></li>`).join('')}
              </ul>
              <ul class="reason-list">
                ${comp.advantages.b.cons.map((c) => `<li><span style="color:var(--amber);">${icon('alert-triangle', 15)}</span><span>${escapeHtml(c)}</span></li>`).join('')}
              </ul>
            </div>
          </div>
        `
        }
      </div>
    </section>
  `;
}
