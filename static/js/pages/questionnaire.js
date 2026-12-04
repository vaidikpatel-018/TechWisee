import { icon } from '../icons.js';
import { escapeHtml, store } from '../state.js';

/**
 * Evaluate adaptive question visibility based on prior answers.
 */
export function getVisibleQuestions(categoryDetail, answers) {
  if (!categoryDetail || !categoryDetail.questionnaire) return [];
  return categoryDetail.questionnaire.filter((q) => {
    if (!q.condition) return true;
    const val = answers[q.condition.field];
    if (q.condition.not_in && q.condition.not_in.includes(val)) {
      return false;
    }
    if (q.condition.in && !q.condition.in.includes(val)) {
      return false;
    }
    return true;
  });
}

export function renderQuestionnaire() {
  const cat = store.categoryDetail;
  if (!cat) {
    return `<div class="consult-shell"><p>Loading consultation...</p></div>`;
  }

  const questions = getVisibleQuestions(cat, store.answers);
  const idx = Math.min(store.questionIndex, Math.max(0, questions.length - 1));
  store.questionIndex = idx;
  const q = questions[idx];
  if (!q) {
    return `<div class="consult-shell"><p>No questions found.</p></div>`;
  }

  const currentVal = store.answers[q.id];
  const isMulti = q.type === 'multi';
  const selectedList = Array.isArray(currentVal) ? currentVal : currentVal ? [currentVal] : [];
  const pct = Math.round(((idx + 1) / questions.length) * 100);
  const remainingSecs = Math.max(10, (questions.length - idx) * 10);

  // Determine contextual feedback based on the most recently selected option
  let feedbackText = '';
  if (selectedList.length > 0) {
    const lastId = selectedList[selectedList.length - 1];
    const opt = q.options.find((o) => o.id === lastId);
    if (opt && opt.feedback) feedbackText = opt.feedback;
  }

  const isNoPrefSelected =
    selectedList.length === 0 ||
    selectedList.every((id) => ['no_preference', 'not_sure', 'none'].includes(id));

  const isMandatoryOn =
    store.mandatoryFlags[q.id] !== undefined
      ? Boolean(store.mandatoryFlags[q.id])
      : Boolean(q.mandatory_default);

  const canProceed = q.optional || selectedList.length > 0;
  const isLast = idx === questions.length - 1;

  return `
    <section class="consult-shell">
      <div class="consult-topbar">
        <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
          <button type="button" class="btn btn-ghost btn-sm" data-action="go-match">
            ${icon('arrow-left', 15)} Change Category
          </button>
          <span class="eyebrow"><span class="dot"></span> ${escapeHtml(cat.name)} Consultation</span>
        </div>
        <div class="mono" style="font-size:12px; color:var(--ink-muted);">
          Q${String(idx + 1).padStart(2, '0')} / ${String(questions.length).padStart(2, '0')} · ~${remainingSecs}s left
        </div>
      </div>

      <div class="progress-track" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100">
        <div class="progress-fill" style="width:${pct}%;"></div>
      </div>

      <div class="question-stage" key="${escapeHtml(q.id)}">
        <span class="eyebrow">${escapeHtml(q.step_label)}${q.optional ? ' · Optional' : ''}</span>
        <h1 class="question-title">${escapeHtml(q.prompt)}</h1>
        <p class="question-subtitle">${escapeHtml(q.subtitle)}</p>

        <div class="choice-grid">
          ${q.options
            .map((opt, optIdx) => {
              const isSelected = selectedList.includes(opt.id);
              return `
                <button
                  type="button"
                  class="choice-card ${isSelected ? 'selected' : ''}"
                  data-action="select-option"
                  data-qid="${escapeHtml(q.id)}"
                  data-optid="${escapeHtml(opt.id)}"
                  data-type="${escapeHtml(q.type)}"
                >
                  <span class="choice-icon">${icon(opt.icon || 'sparkles', 19)}</span>
                  <div>
                    <div class="choice-title">${escapeHtml(opt.label)}</div>
                    <div class="choice-desc">${escapeHtml(opt.description || '')}</div>
                  </div>
                  ${optIdx < 9 ? `<span class="choice-key">${optIdx + 1}</span>` : ''}
                </button>
              `;
            })
            .join('')}
        </div>

        ${
          q.supports_mandatory_toggle
            ? `
          <div class="mandatory-box">
            <div>
              <div style="font-weight:600; font-size:14px; display:flex; align-items:center; gap:7px;">
                ${icon('shield-check', 16)} ${escapeHtml(q.mandatory_label || 'Enforce as strict requirement')}
              </div>
              <div style="font-size:12.5px; color:var(--ink-muted); margin-top:2px;">
                ${
                  q.id === 'budget'
                    ? isMandatoryOn
                      ? 'Strict limit active — zero flexibility above this price.'
                      : 'Flexible target active — allows modest adaptive flexibility when suitability improves meaningfully.'
                    : isNoPrefSelected
                      ? 'Select a specific requirement above for this strict filter to take effect.'
                      : 'When enabled, products outside this condition are strictly excluded.'
                }
              </div>
            </div>
            <button
              type="button"
              class="toggle-switch ${isMandatoryOn ? 'on' : ''}"
              role="switch"
              aria-checked="${isMandatoryOn}"
              data-action="toggle-mandatory"
              data-qid="${escapeHtml(q.id)}"
            >
              <span class="toggle-knob"></span>
            </button>
          </div>
        `
            : ''
        }

        ${
          feedbackText
            ? `
          <div class="consultant-feedback">
            <span style="color:var(--accent); flex-shrink:0; margin-top:2px;">${icon('info', 17)}</span>
            <div><strong>Consultant note:</strong> ${escapeHtml(feedbackText)}</div>
          </div>
        `
            : ''
        }

        <div class="consult-nav">
          <button
            type="button"
            class="btn btn-secondary"
            data-action="prev-question"
            ${idx === 0 ? 'disabled' : ''}
          >
            ${icon('arrow-left', 16)} Back
          </button>

          <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
            ${
              store.profile && !isLast
                ? `<button type="button" class="btn btn-secondary btn-sm" data-action="finish-questionnaire">Return to Profile</button>`
                : ''
            }
            ${
              q.optional && !isLast
                ? `<button type="button" class="btn btn-ghost" data-action="skip-question" data-qid="${escapeHtml(q.id)}">Skip</button>`
                : ''
            }
            <button
              type="button"
              class="btn ${isLast ? 'btn-accent' : 'btn-primary'}"
              data-action="${isLast ? 'finish-questionnaire' : 'next-question'}"
              ${canProceed ? '' : 'disabled'}
            >
              ${isLast ? 'Review My Tech Profile' : 'Continue'} ${icon('arrow-right', 16)}
            </button>
          </div>
        </div>
      </div>
    </section>
  `;
}
