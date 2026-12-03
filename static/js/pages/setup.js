import { icon } from '../icons.js';
import { formatINR } from '../state.js';

let previewBudget = 180000;

export function setSetupBudget(val) {
  previewBudget = Number(val) || 180000;
}

const SETUP_SPLITS = [
  { name: 'Laptop (Compute Core)', pct: 0.50, icon: 'laptop', note: 'USB-C PD host' },
  { name: 'Monitor (27" 4K/QHD)', pct: 0.23, icon: 'monitor', note: 'Single-cable docking' },
  { name: 'Headphones / Audio', pct: 0.12, icon: 'headphones', note: 'Multipoint Bluetooth' },
  { name: 'Mechanical Keyboard', pct: 0.08, icon: 'keyboard', note: 'Mac/Win QMK layout' },
  { name: 'Ergonomic Mouse', pct: 0.07, icon: 'mouse', note: 'Multi-host wireless' },
];

function renderSplitsHtml() {
  return SETUP_SPLITS.map((s) => {
    const alloc = Math.round(previewBudget * s.pct);
    return `
      <div class="pipe-row">
        <span style="display:flex; align-items:center; gap:10px;">
          ${icon(s.icon, 17)}
          <span><strong>${s.name}</strong> <span style="color:var(--ink-muted); font-size:12.5px;">· ${s.note}</span></span>
        </span>
        <span style="font-family:var(--font-display); font-variant-numeric:tabular-nums; font-weight:700;">~${formatINR(alloc)} (${Math.round(s.pct * 100)}%)</span>
      </div>
    `;
  }).join('');
}

export function updateSetupSplitDOM() {
  const heading = document.getElementById('setup-budget-heading');
  const list = document.getElementById('setup-splits-list');
  if (heading) heading.textContent = `Total Setup Budget: ${formatINR(previewBudget)}`;
  if (list) list.innerHTML = renderSplitsHtml();
}

export function renderSetupPreview() {
  return `
    <section class="profile-shell">
      <div class="profile-hero">
        <div>
          <span class="eyebrow"><span class="dot"></span> Roadmap Preview · Coming Soon</span>
          <h1 class="section-title" style="margin-top:8px;">Build My Setup</h1>
          <p style="color:var(--ink-secondary); max-width:600px; margin:8px 0 0;">
            Soon, TechWisee will co-optimize an entire compatible desk or creator kit—laptop, monitor, keyboard, mouse, and headphones—under one shared budget with port &amp; power-delivery verification.
          </p>
        </div>
        <span class="tag tag-strict">Coming Soon · Architecture Ready</span>
      </div>

      <div class="profile-card">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:14px; margin-bottom:20px;">
          <div>
            <span class="eyebrow">Interactive Preview · Combined Budget Allocator</span>
            <h3 id="setup-budget-heading" style="font-family:var(--font-display); margin:6px 0 0;">Total Setup Budget: ${formatINR(previewBudget)}</h3>
          </div>
          <input
            type="range"
            min="80000"
            max="400000"
            step="10000"
            value="${previewBudget}"
            data-action="setup-budget-slide"
            style="width:240px; accent-color:var(--accent);"
          />
        </div>

        <div id="setup-splits-list" class="engine-pipeline">
          ${renderSplitsHtml()}
        </div>

        <div style="margin-top:20px; display:flex; gap:12px; flex-wrap:wrap; align-items:center; justify-content:space-between;">
          <span style="font-size:13.5px; color:var(--ink-secondary);">
            Want recommendations for an individual piece right now?
          </span>
          <button class="btn btn-primary" data-action="go-categories">
            Consult Single Category ${icon('arrow-right', 16)}
          </button>
        </div>
      </div>
    </section>
  `;
}
