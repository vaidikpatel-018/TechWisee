import { icon } from '../icons.js';
import { escapeHtml, store } from '../state.js';

export function renderProfile() {
  const profile = store.profile;
  if (!profile) {
    return `
      <div class="profile-shell">
        <div class="profile-card">
          <h2>No profile generated yet</h2>
          <p style="color:var(--ink-secondary);">Choose a category and complete a quick consultation first.</p>
          <button type="button" class="btn btn-accent" data-action="go-match">Start Find My Match</button>
        </div>
      </div>
    `;
  }

  return `
    <section class="profile-shell">
      <div class="consult-topbar" style="margin-bottom:20px;">
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
          <button type="button" class="btn btn-ghost btn-sm" data-action="edit-answers">
            ${icon('arrow-left', 15)} Back to Questionnaire
          </button>
          <button type="button" class="btn btn-ghost btn-sm" data-action="go-match">
            Change Category
          </button>
        </div>
        <span class="eyebrow"><span class="dot"></span> Step 02 · Confirm Your Tech Profile</span>
      </div>

      <div class="profile-hero">
        <div style="max-width:580px;">
          <span class="eyebrow">${escapeHtml(profile.category_name)} Profile</span>
          <h1 class="section-title" style="margin-top:8px;">
            Your Tech Profile: <span style="color:var(--accent);">${escapeHtml(profile.persona.title)}</span>
          </h1>
          <p style="color:var(--ink-secondary); margin:10px 0 0; font-size:15.5px;">
            ${escapeHtml(profile.persona.summary)}
          </p>
        </div>

        <div style="display:flex; gap:10px; flex-wrap:wrap;">
          <button type="button" class="btn btn-secondary" data-action="edit-answers">
            ${icon('edit-3', 16)} Edit Preferences
          </button>
          <button type="button" class="btn btn-accent btn-lg" data-action="generate-recommendations">
            Generate Recommendations ${icon('arrow-right', 18)}
          </button>
        </div>
      </div>

      <div class="profile-grid">
        <div class="profile-card">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <span class="eyebrow">Category &amp; Main Purpose</span>
            <button class="btn btn-ghost btn-sm" data-action="jump-question" data-qid="usage">Edit</button>
          </div>
          <div style="margin-top:12px; font-family:var(--font-display); font-size:20px; font-weight:700;">
            ${escapeHtml(profile.category_name)} · ${escapeHtml(profile.purpose_label)}
          </div>
          <p style="font-size:13.5px; color:var(--ink-secondary); margin:6px 0 0;">
            Scoring weights have been automatically tuned for this primary purpose.
          </p>
        </div>

        <div class="profile-card">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <span class="eyebrow">Budget Guardrail</span>
            <button class="btn btn-ghost btn-sm" data-action="jump-question" data-qid="budget">Edit</button>
          </div>
          <div style="margin-top:12px; display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
            <span style="font-family:var(--font-display); font-size:20px; font-weight:700;">
              ${escapeHtml(profile.budget_label)}
            </span>
            <span class="tag ${profile.budget_strict ? 'tag-strict' : ''}">
              ${profile.budget_strict ? `${icon('shield-check', 14)} Strict Ceiling` : 'Flexible Target'}
            </span>
          </div>
          <p style="font-size:13.5px; color:var(--ink-secondary); margin:6px 0 0;">
            ${
              profile.budget_strict
                ? 'Products exceeding this ceiling will never appear in primary recommendations.'
                : 'Treats this budget as a target with modest adaptive flexibility when stronger options justify it.'
            }
          </p>
        </div>

        <div class="profile-card">
          <span class="eyebrow">Mandatory Conditions (Hard Filters)</span>
          ${
            profile.mandatory_conditions.length > 0
              ? `<div class="tag-list">
                  ${profile.mandatory_conditions
                    .map((c) => `<span class="tag tag-strict">${icon('shield-check', 14)} ${escapeHtml(c)}</span>`)
                    .join('')}
                </div>`
              : `<p style="font-size:14px; color:var(--ink-muted); margin-top:12px;">No strict lock-outs enabled — maximum catalog flexibility.</p>`
          }
        </div>

        <div class="profile-card">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <span class="eyebrow">Key Scoring Priorities</span>
            <button class="btn btn-ghost btn-sm" data-action="jump-question" data-qid="${store.categoryDetail?.questionnaire?.some((q) => q.id === 'priority') ? 'priority' : 'usage'}">Adjust</button>
          </div>
          <div class="tag-list">
            ${profile.key_priorities
              .map((k) => `<span class="tag tag-optimal">${icon('sparkles', 14)} ${escapeHtml(k)}</span>`)
              .join('')}
          </div>
        </div>

        <div class="profile-card">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <span class="eyebrow">Important Preferences</span>
            <button class="btn btn-ghost btn-sm" data-action="edit-answers">Edit</button>
          </div>
          ${
            profile.important_requirements.length > 0
              ? `<div class="tag-list">
                  ${profile.important_requirements
                    .map((r) => `<span class="tag">${escapeHtml(r)}</span>`)
                    .join('')}
                </div>`
              : `<p style="font-size:14px; color:var(--ink-muted); margin-top:12px;">Using category defaults tuned for your main purpose.</p>`
          }
        </div>

        <div class="profile-card">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <span class="eyebrow">Preferred Brands</span>
            <button class="btn btn-ghost btn-sm" data-action="jump-question" data-qid="preferred_brands">Edit</button>
          </div>
          ${
            profile.preferred_brands.length > 0
              ? `<div class="tag-list">
                  ${profile.preferred_brands
                    .map((b) => `<span class="tag">${icon('badge-check', 14)} ${escapeHtml(b)}</span>`)
                    .join('')}
                </div>`
              : `<p style="font-size:14px; color:var(--ink-muted); margin-top:12px;">Brand-agnostic — evaluating every brand purely on merit.</p>`
          }
        </div>
      </div>
    </section>
  `;
}
