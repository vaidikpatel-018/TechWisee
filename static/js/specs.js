/**
 * Category-aware specification labeling, formatting, grouping, and factual
 * TechWisee Verdict synthesis. Preserves all original catalog values while
 * ensuring sentinel placeholders are never exposed as real specifications.
 */

const SPEC_LABELS = {
  cpu_label: 'Processor',
  gpu_label: 'Graphics',
  ram_gb: 'RAM',
  storage_gb: 'Storage',
  display_label: 'Display',
  screen_in: 'Screen Size',
  size_in: 'Screen Size',
  refresh_hz: 'Refresh Rate',
  battery_wh: 'Battery Capacity',
  battery_hours: 'Battery Life',
  is_battery_powered: 'Battery Powered',
  has_microphone: 'Built-in Microphone',
  power_source: 'Power Source',
  battery_mah: 'Battery Capacity',
  weight_kg: 'Weight',
  weight_g: 'Weight',
  is_oled_or_wide_gamut: 'OLED / Wide Gamut',
  is_quiet: 'Quiet / Fanless',
  is_upgradeable: 'User Upgradeable',
  chipset: 'Processor / SoC',
  camera_label: 'Camera System',
  has_telephoto: 'Optical Telephoto',
  software_years: 'OS Update Support',
  panel_type: 'Panel Type',
  resolution: 'Resolution',
  resolution_label: 'Resolution',
  hdr_label: 'HDR Support',
  audio_watts: 'Built-in Audio',
  hdmi_21_ports: 'HDMI 2.1 Ports',
  color_gamut_pct: 'Color Coverage (DCI-P3)',
  brightness_nits: 'Peak Brightness',
  usbc_pd_watts: 'USB-C Power Delivery',
  sensor_format: 'Sensor Format',
  megapixels: 'Resolution',
  video_label: 'Video Recording',
  ibis_stops: 'In-Body Stabilization',
  form_factor: 'Form Factor',
  connectivity: 'Connectivity',
  sound_profile: 'Sound Signature',
  is_wireless: 'Wireless Support',
  is_wired: 'Wired Support',
  capsule_type: 'Capsule Type',
  connection_type: 'Connectivity',
  polar_pattern: 'Polar Pattern',
  sample_rate: 'Sample Rate',
  supports_usb: 'USB Output',
  supports_xlr: 'XLR Output',
  layout: 'Layout',
  switch_type: 'Switch Type',
  hot_swappable: 'Hot-Swappable',
  mount_style: 'Mounting Style',
  shape_style: 'Shape & Ergonomics',
  sensor_dpi: 'Max Sensor DPI',
  polling_hz: 'Polling Rate',
  speaker_type: 'Speaker Type',
  watts_rms: 'Output Power',
  frequency_low_hz: 'Low-End Response',
  stylus_support: 'Stylus Support',
  accessory_type: 'Accessory Type',
  platform: 'Platform Compatibility',
  special_feature: 'Standout Feature',
  // Internal evaluation scores (clearly distinguished from customer reviews)
  cpu_score: 'Processor Score',
  gpu_score: 'Graphics Score',
  display_score: 'Display Score',
  portability_score: 'Portability Score',
  perf_score: 'Performance Score',
  camera_score: 'Camera Score',
  battery_score: 'Battery Score',
  contrast_score: 'Contrast Score',
  brightness_score: 'Brightness Score',
  motion_score: 'Motion Handling',
  gaming_score: 'Gaming Score',
  sharpness_score: 'Text Sharpness',
  ergonomics_score: 'Stand & Ergonomics',
  sensor_score: 'Sensor Score',
  autofocus_score: 'Autofocus Score',
  video_score: 'Video Score',
  sound_score: 'Sound Fidelity',
  anc_score: 'Noise Cancellation',
  mic_score: 'Mic & Call Clarity',
  comfort_score: 'Comfort Score',
  voice_clarity_score: 'Vocal Clarity',
  noise_rejection_score: 'Room Noise Rejection',
  build_score: 'Build Quality',
  ease_of_use_score: 'Ease of Use',
  typing_feel_score: 'Typing Feel & Acoustics',
  gaming_latency_score: 'Gaming Speed',
  ergo_score: 'All-Day Comfort',
  clarity_score: 'Sound Clarity',
  bass_score: 'Bass Depth',
  stylus_score: 'Stylus Precision',
  precision_score: 'Input Precision',
  durability_score: 'Durability',
  feature_score: 'Pro Features',
};

const CATEGORY_SPEC_GROUPS = {
  laptops: [
    { title: 'Performance & Memory', keys: ['cpu_label', 'gpu_label', 'ram_gb', 'storage_gb'] },
    { title: 'Display', keys: ['display_label', 'screen_in', 'refresh_hz', 'is_oled_or_wide_gamut'] },
    { title: 'Battery & Portability', keys: ['battery_hours', 'weight_kg', 'is_quiet', 'is_upgradeable'] },
  ],
  smartphones: [
    { title: 'Performance & Storage', keys: ['chipset', 'ram_gb', 'storage_gb', 'software_years'] },
    { title: 'Display & Cameras', keys: ['display_label', 'screen_in', 'refresh_hz', 'camera_label', 'has_telephoto'] },
    { title: 'Battery & Build', keys: ['battery_mah', 'weight_g'] },
  ],
  televisions: [
    { title: 'Picture & Panel', keys: ['size_in', 'panel_type', 'resolution', 'refresh_hz', 'hdr_label'] },
    { title: 'Audio & Connectivity', keys: ['audio_watts', 'hdmi_21_ports'] },
  ],
  monitors: [
    { title: 'Panel & Color', keys: ['size_in', 'resolution_label', 'panel_type', 'refresh_hz', 'color_gamut_pct', 'brightness_nits'] },
    { title: 'Connectivity & Power', keys: ['usbc_pd_watts'] },
  ],
  cameras: [
    { title: 'Sensor & Video', keys: ['sensor_format', 'megapixels', 'video_label'] },
    { title: 'Stabilization & Body', keys: ['ibis_stops', 'weight_g'] },
  ],
  headphones: [
    { title: 'Acoustic Design', keys: ['form_factor', 'sound_profile'] },
    { title: 'Connectivity & Power', keys: ['connectivity', 'is_wireless', 'is_wired', 'battery_hours'] },
  ],
  microphones: [
    { title: 'Capsule & Audio', keys: ['capsule_type', 'polar_pattern', 'sample_rate'] },
    { title: 'Connectivity', keys: ['connection_type', 'supports_usb', 'supports_xlr'] },
  ],
  keyboards: [
    { title: 'Layout & Switches', keys: ['layout', 'switch_type', 'hot_swappable'] },
    { title: 'Chassis & Connectivity', keys: ['mount_style', 'connectivity'] },
  ],
  mice: [
    { title: 'Tracking & Speed', keys: ['sensor_dpi', 'polling_hz'] },
    { title: 'Ergonomics & Connectivity', keys: ['shape_style', 'weight_g', 'connectivity', 'battery_hours'] },
  ],
  speakers: [
    { title: 'Audio Architecture', keys: ['speaker_type', 'watts_rms', 'frequency_low_hz'] },
    { title: 'Connectivity & Power', keys: ['connectivity', 'battery_hours'] },
  ],
  tablets: [
    { title: 'Performance & Storage', keys: ['chipset', 'ram_gb', 'storage_gb'] },
    { title: 'Display & Stylus', keys: ['screen_in', 'stylus_support'] },
    { title: 'Battery & Weight', keys: ['battery_hours', 'weight_g'] },
  ],
  gaming: [
    { title: 'Hardware & Compatibility', keys: ['accessory_type', 'platform', 'special_feature'] },
    { title: 'Connectivity & Speed', keys: ['connectivity', 'polling_hz'] },
  ],
};

const CATEGORY_SCORE_KEYS = {
  laptops: ['cpu_score', 'gpu_score', 'display_score', 'portability_score'],
  smartphones: ['perf_score', 'camera_score', 'display_score', 'battery_score'],
  televisions: ['contrast_score', 'brightness_score', 'motion_score', 'gaming_score'],
  monitors: ['sharpness_score', 'ergonomics_score'],
  cameras: ['sensor_score', 'autofocus_score', 'video_score', 'portability_score'],
  headphones: ['sound_score', 'anc_score', 'mic_score', 'comfort_score'],
  microphones: ['voice_clarity_score', 'noise_rejection_score', 'build_score', 'ease_of_use_score'],
  keyboards: ['typing_feel_score', 'gaming_latency_score', 'build_score', 'portability_score'],
  mice: ['sensor_score', 'ergo_score'],
  speakers: ['clarity_score', 'bass_score', 'portability_score'],
  tablets: ['perf_score', 'display_score', 'stylus_score', 'portability_score'],
  gaming: ['precision_score', 'durability_score', 'feature_score'],
};

const CARD_HIGHLIGHT_KEYS = {
  laptops: ['cpu_label', 'ram_gb', 'storage_gb'],
  smartphones: ['chipset', 'storage_gb', 'battery_mah'],
  televisions: ['size_in', 'panel_type', 'refresh_hz'],
  monitors: ['size_in', 'resolution_label', 'refresh_hz'],
  cameras: ['sensor_format', 'video_label', 'weight_g'],
  headphones: ['form_factor', 'connectivity', 'battery_hours'],
  microphones: ['capsule_type', 'connection_type', 'polar_pattern'],
  keyboards: ['layout', 'switch_type', 'connectivity'],
  mice: ['shape_style', 'weight_g', 'polling_hz'],
  speakers: ['speaker_type', 'watts_rms', 'connectivity'],
  tablets: ['screen_in', 'chipset', 'stylus_support'],
  gaming: ['accessory_type', 'platform', 'connectivity'],
};

function isWiredOnlyHeadphone(allSpecs = {}, product = null) {
  const caps = product?.capabilities || {};
  if (Object.prototype.hasOwnProperty.call(caps, 'is_wired') || Object.prototype.hasOwnProperty.call(caps, 'is_wireless')) {
    return Boolean(caps.is_wired && !caps.is_wireless);
  }
  return Boolean(allSpecs.is_wired && !allSpecs.is_wireless);
}

function isAcPoweredSpeaker(allSpecs = {}, product = null) {
  const caps = product?.capabilities || {};
  if (Object.prototype.hasOwnProperty.call(caps, 'is_battery_powered') && product?.category === 'speakers') {
    return caps.is_battery_powered === false;
  }
  return Boolean(
    allSpecs.speaker_type &&
      !String(allSpecs.speaker_type).toLowerCase().includes('portable') &&
      (allSpecs.battery_hours === null || Number(allSpecs.battery_hours) === 0)
  );
}

export function humanizeSpecKey(key, allSpecs = {}, product = null) {
  if (key === 'battery_hours' && isAcPoweredSpeaker(allSpecs, product)) {
    return 'Power Source';
  }
  if (SPEC_LABELS[key]) return SPEC_LABELS[key];
  return String(key)
    .split('_')
    .map((part) => {
      const upper = part.toUpperCase();
      if (['RAM', 'GPU', 'CPU', 'HDR', 'HDMI', 'USB', 'XLR', 'DPI', 'OLED', 'IBIS'].includes(upper)) {
        return upper;
      }
      return part.charAt(0).toUpperCase() + part.slice(1);
    })
    .join(' ');
}

export function formatSpecValue(key, val, allSpecs = {}, compact = false, product = null) {
  if (key === 'battery_hours' && (val === undefined || val === null || val === '')) {
    if (isWiredOnlyHeadphone(allSpecs, product)) {
      return compact ? 'Wired (no battery)' : 'Wired — no battery required';
    }
    if (isAcPoweredSpeaker(allSpecs, product)) {
      return compact ? 'AC powered' : 'AC powered — no internal battery';
    }
  }
  if (key === 'mic_score' && (val === undefined || val === null || val === '') && isWiredOnlyHeadphone(allSpecs, product)) {
    return 'None (wired audio only)';
  }
  if (val === undefined || val === null || val === '') return '—';
  if (typeof val === 'boolean') return val ? 'Yes' : 'No';

  switch (key) {
    case 'ram_gb':
      return `${val} GB`;
    case 'storage_gb': {
      const n = Number(val);
      if (n >= 1024 && n % 1024 === 0) {
        return compact ? `${n / 1024} TB` : `${n / 1024} TB (${n.toLocaleString('en-IN')} GB)`;
      }
      return `${n.toLocaleString('en-IN')} GB`;
    }
    case 'screen_in':
    case 'size_in':
      return `${val}"`;
    case 'refresh_hz':
    case 'polling_hz':
      return `${Number(val).toLocaleString('en-IN')} Hz`;
    case 'battery_hours': {
      const n = Number(val);
      if (isWiredOnlyHeadphone(allSpecs, product) && n === 99) {
        return 'Wired — no battery required';
      }
      if (n === 0 && isAcPoweredSpeaker(allSpecs, product)) {
        return compact ? 'AC powered' : 'AC powered — no internal battery';
      }
      if (n === 0) {
        return 'No internal battery';
      }
      return compact ? `${val}h battery` : `${val} hrs`;
    }
    case 'battery_mah':
      return `${Number(val).toLocaleString('en-IN')} mAh`;
    case 'weight_kg':
      return `${val} kg`;
    case 'weight_g':
      return `${Number(val).toLocaleString('en-IN')} g`;
    case 'audio_watts':
      return `${val} W`;
    case 'hdmi_21_ports':
      return Number(val) === 0 ? 'None' : String(val);
    case 'usbc_pd_watts':
      return Number(val) > 0 ? `${val} W USB-C` : compact ? 'No USB-C PD' : 'Not supported';
    case 'color_gamut_pct':
      return `${val}% DCI-P3`;
    case 'brightness_nits':
      return `${Number(val).toLocaleString('en-IN')} nits`;
    case 'megapixels':
      return `${val} MP`;
    case 'ibis_stops':
      return Number(val) > 0 ? `${val} stops` : compact ? 'No IBIS' : 'Not equipped';
    case 'software_years':
      return `${val} years`;
    case 'sensor_dpi':
      return `${Number(val).toLocaleString('en-IN')} DPI`;
    case 'watts_rms':
      return `${val} W RMS`;
    case 'frequency_low_hz':
      return compact ? `${val} Hz low` : `Down to ${val} Hz`;
    default:
      if (key.endsWith('_score')) {
        return `${Number(val).toFixed(1)} / 10`;
      }
      return String(val);
  }
}

export function getCardSpecHighlights(product, limit = 3) {
  if (!product || !product.specs) return [];
  const keys = CARD_HIGHLIGHT_KEYS[product.category] || Object.keys(product.specs).filter((k) => !k.endsWith('_score'));
  const specs = product.specs;
  const highlights = [];

  for (const key of keys) {
    if (highlights.length >= limit) break;
    if (specs[key] === undefined || specs[key] === null || specs[key] === '') continue;
    if (typeof specs[key] === 'boolean') continue;
    let text = formatSpecValue(key, specs[key], specs, true, product);
    if (key === 'ram_gb') text = `${specs[key]} GB RAM`;
    if (key === 'storage_gb' && product.category === 'laptops') text = `${text} SSD`;
    if (key === 'polling_hz') text = `${Number(specs[key]).toLocaleString('en-IN')} Hz`;
    highlights.push({ key, label: humanizeSpecKey(key, specs, product), value: text });
  }
  return highlights;
}

export function getGroupedSpecifications(product) {
  if (!product || (!product.specs && !product.objective_specs)) return { groups: [], ratings: [] };
  const specs = product.specs || product.objective_specs || {};
  const evalScores = product.evaluations?.scores || specs;
  const fieldStates = product.spec_field_states || {};
  const cat = product.category;
  const groupDefs = CATEGORY_SPEC_GROUPS[cat] || [];
  const scoreKeys = CATEGORY_SCORE_KEYS[cat] || Object.keys(evalScores).filter((k) => k.endsWith('_score'));

  const usedKeys = new Set();
  const groups = [];

  for (const def of groupDefs) {
    const items = [];
    for (const key of def.keys) {
      const hasRawVal = Object.prototype.hasOwnProperty.call(specs, key) && specs[key] !== undefined && specs[key] !== null;
      const isInapplicableAudioBattery =
        key === 'battery_hours' &&
        (fieldStates[key] === 'not_applicable' || isWiredOnlyHeadphone(specs, product) || isAcPoweredSpeaker(specs, product));
      const isExternalMissing = product.is_demo === false && fieldStates[key] === 'missing';

      if (hasRawVal || isInapplicableAudioBattery || isExternalMissing) {
        usedKeys.add(key);
        const rawVal = hasRawVal ? specs[key] : null;
        items.push({
          key,
          label: humanizeSpecKey(key, specs, product),
          value: isExternalMissing && !hasRawVal ? 'Not specified' : formatSpecValue(key, rawVal, specs, false, product),
          raw: rawVal,
        });
      }
    }
    if (keyGroupNeedsMicNote(cat, def.title, specs, product)) {
      usedKeys.add('mic_score');
      items.push({
        key: 'mic_score',
        label: 'Built-in Microphone',
        value: 'None (wired audio only)',
        raw: null,
      });
    }
    if (items.length > 0) {
      groups.push({ title: def.title, items });
    }
  }

  const ratings = [];
  for (const key of scoreKeys) {
    if (usedKeys.has(key)) continue;
    const scoreVal = evalScores[key];
    if (typeof scoreVal === 'number') {
      usedKeys.add(key);
      ratings.push({
        key,
        label: humanizeSpecKey(key, specs, product),
        score: scoreVal,
        formatted: `${Number(scoreVal).toFixed(1)} / 10`,
        pct: Math.max(0, Math.min(100, Math.round((scoreVal / 10) * 100))),
      });
    }
  }

  // Defensive fallback: never drop any unexpected specification key
  const leftover = [];
  for (const [key, val] of Object.entries(specs)) {
    if (usedKeys.has(key) || val === undefined || val === null) continue;
    if (key.endsWith('_score') && typeof val === 'number') {
      ratings.push({
        key,
        label: humanizeSpecKey(key, specs, product),
        score: val,
        formatted: `${Number(val).toFixed(1)} / 10`,
        pct: Math.max(0, Math.min(100, Math.round((val / 10) * 100))),
      });
    } else {
      leftover.push({
        key,
        label: humanizeSpecKey(key, specs, product),
        value: formatSpecValue(key, val, specs, false, product),
        raw: val,
      });
    }
  }
  if (leftover.length > 0) {
    groups.push({ title: 'Additional Specifications', items: leftover });
  }

  return { groups, ratings };
}

function keyGroupNeedsMicNote(category, groupTitle, specs, product = null) {
  const caps = product?.capabilities || {};
  const micMissing = caps.has_microphone === false || specs.has_microphone === false || specs.mic_score === null || Number(specs.mic_score) === 0;
  return (
    category === 'headphones' &&
    groupTitle === 'Connectivity & Power' &&
    isWiredOnlyHeadphone(specs, product) &&
    micMissing
  );
}

function lowerFirst(str) {
  const s = String(str || '').trim();
  if (!s) return '';
  // Preserve leading acronyms or numbers like "16GB", "4K", "OLED", "USB-C", "IP67", "32-bit"
  if (/^([A-Z0-9]{2,}|iOS|macOS|iPadOS)/.test(s)) return s;
  return s.charAt(0).toLowerCase() + s.slice(1);
}

function joinClauses(parts) {
  const clean = parts.map((p) => String(p || '').trim()).filter(Boolean);
  if (clean.length === 0) return null;
  if (clean.length === 1) return clean[0];
  if (clean.length === 2) return `${clean[0]} and ${clean[1]}`;
  return `${clean.slice(0, -1).join(', ')}, and ${clean[clean.length - 1]}`;
}

function formatVerdictEvidence(items) {
  const list = items.filter(Boolean);
  if (!list.length) return '';
  const joined = list.join(', ');
  return /[()]/.test(joined) ? ` — ${joined}` : ` (${joined})`;
}

function synthesizeBestSuitedFor(product) {
  const s = product.specs || {};
  const cat = product.category;
  const desc = String(product.description || '').trim();
  const hl = Array.isArray(product.highlights) ? product.highlights : [];

  if (!Object.keys(s).length && hl.length === 0) return null;

  switch (cat) {
    case 'laptops': {
      const hasDedicatedRtx = /RTX/i.test(String(s.gpu_label || ''));
      const roles = [];
      if (s.is_quiet && Number(s.weight_kg) <= 1.35 && Number(s.battery_hours) >= 10) {
        roles.push('unplugged travel, classes, and quiet library or office work');
      } else if (hasDedicatedRtx && Number(s.weight_kg) <= 1.65) {
        roles.push('portable 3D creation, video timelines, and compact gaming');
      } else if (hasDedicatedRtx) {
        roles.push('plugged-in AAA gaming, GPU-accelerated rendering, and heavy compute');
      } else if (s.is_upgradeable) {
        roles.push('repairable, upgrade-friendly coding and Linux/workstation setups');
      } else if (Number(s.screen_in) >= 15 && s.is_oled_or_wide_gamut) {
        roles.push('multi-window productivity and color-sensitive creative timelines');
      } else {
        roles.push('everyday productivity, study, and steady multitasking');
      }
      const evidence = [
        s.cpu_label,
        s.ram_gb ? `${s.ram_gb} GB RAM` : null,
        hasDedicatedRtx ? s.gpu_label : null,
        s.battery_hours ? `${s.battery_hours} hrs rated battery` : null,
        s.weight_kg ? `${s.weight_kg} kg` : null,
      ].filter(Boolean);
      return `${roles[0].charAt(0).toUpperCase() + roles[0].slice(1)}${formatVerdictEvidence(evidence.slice(0, 4))}.`;
    }

    case 'smartphones': {
      const traits = [];
      if (s.has_telephoto) traits.push('versatile zoom photography');
      if (Number(s.battery_mah) >= 5000) traits.push(`multi-day endurance (${Number(s.battery_mah).toLocaleString('en-IN')} mAh)`);
      if (Number(s.screen_in) <= 6.36) traits.push(`one-handed compact carry (${s.screen_in}")`);
      if (Number(s.software_years) >= 6) traits.push(`${s.software_years}-year OS longevity`);
      if (traits.length === 0 && s.chipset) traits.push(`everyday Android/mobile performance (${s.chipset})`);
      const specAnchor = [s.chipset, s.camera_label].filter(Boolean).join(' · ');
      return `${joinClauses(traits.slice(0, 3)).replace(/^./, (c) => c.toUpperCase())}${specAnchor ? ` — backed by ${specAnchor}` : ''}.`;
    }

    case 'televisions': {
      const isOled = /OLED/i.test(String(s.panel_type || ''));
      const gamingReady = Number(s.refresh_hz) >= 120 && Number(s.hdmi_21_ports) >= 2;
      const roomRole = isOled
        ? 'dim-room cinema and high-contrast HDR viewing'
        : Number(s.brightness_score) >= 8.5
          ? 'bright living rooms and daytime sports'
          : 'everyday 4K streaming in bedrooms or apartments';
      const extras = [];
      if (gamingReady) extras.push(`120Hz+ console/PC gaming (${s.hdmi_21_ports} HDMI 2.1 ports)`);
      const details = [`${s.size_in}" ${s.panel_type}`, `${s.refresh_hz} Hz`, s.hdr_label].filter(Boolean);
      return `${roomRole.charAt(0).toUpperCase() + roomRole.slice(1)}${extras.length ? ` alongside ${extras[0]}` : ''}${formatVerdictEvidence(details)}.`;
    }

    case 'monitors': {
      const roles = [];
      if (Number(s.usbc_pd_watts) >= 65) roles.push(`single-cable laptop docking (${s.usbc_pd_watts} W USB-C PD)`);
      if (Number(s.refresh_hz) >= 144) roles.push(`high-refresh gaming (${s.refresh_hz} Hz)`);
      if (Number(s.size_in) >= 34) roles.push('side-by-side ultrawide multitasking');
      if (Number(s.color_gamut_pct) >= 95 && Number(s.sharpness_score) >= 9) {
        roles.push(`sharp text clarity and wide-gamut design (${s.color_gamut_pct}% DCI-P3)`);
      }
      if (roles.length === 0) roles.push('everyday office and desk ergonomics');
      return `${joinClauses(roles.slice(0, 2)).replace(/^./, (c) => c.toUpperCase())} on a ${s.size_in}" ${s.resolution_label} ${s.panel_type} panel.`;
    }

    case 'cameras': {
      const hybrid = Number(s.video_score) >= 8.5 && Number(s.sensor_score) >= 8.0;
      const role = hybrid
        ? 'hybrid stills and creator video workflows'
        : Number(s.video_score) >= 8.5
          ? 'dedicated video production and vlogging'
          : 'focused photography and stills';
      const specsList = [
        s.sensor_format,
        s.video_label,
        Number(s.ibis_stops) > 0 ? `${s.ibis_stops}-stop IBIS` : null,
        s.weight_g ? `${s.weight_g} g body` : null,
      ].filter(Boolean);
      return `${role.charAt(0).toUpperCase() + role.slice(1)}${formatVerdictEvidence(specsList)}.`;
    }

    case 'headphones': {
      if (isWiredOnlyHeadphone(s, product)) {
        return `Studio tracking, mixing, and zero-latency wired listening${formatVerdictEvidence([s.form_factor, s.sound_profile ? `${s.sound_profile} tuning` : null])}.`;
      }
      const traits = [];
      if (Number(s.anc_score) >= 9.0) traits.push('flights, commutes, and noise-heavy offices');
      else if (Number(s.mic_score) >= 8.5) traits.push('frequent voice calls and hybrid work');
      else traits.push('everyday wireless listening');
      if (Number(s.battery_hours) >= 40) traits.push(`multi-week travel (${s.battery_hours} hrs rated battery)`);
      return `${joinClauses(traits).replace(/^./, (c) => c.toUpperCase())} with ${s.form_factor} design and ${s.sound_profile} tuning — ${s.connectivity}.`;
    }

    case 'microphones': {
      const isDynamic = /Dynamic/i.test(String(s.capsule_type || ''));
      const roomFit = isDynamic
        ? 'untreated or noisier desks needing keyboard and fan rejection'
        : 'quieter spaces capturing detailed vocals or acoustic nuance';
      const routing = [s.connection_type, s.polar_pattern, s.sample_rate];
      return `${roomFit.charAt(0).toUpperCase() + roomFit.slice(1)}${formatVerdictEvidence(routing)}.`;
    }

    case 'keyboards': {
      const fastGaming = /Magnetic|Optical/i.test(String(s.switch_type || ''));
      const focus = fastGaming
        ? 'competitive gaming requiring rapid-trigger actuation'
        : Number(s.portability_score) >= 8.5
          ? 'portable multi-device typing and clean wireless desks'
          : 'long programming and typing sessions';
      return `${focus.charAt(0).toUpperCase() + focus.slice(1)}${formatVerdictEvidence([s.layout, s.switch_type, s.connectivity])}.`;
    }

    case 'mice': {
      const esports = Number(s.weight_g) <= 70 && Number(s.polling_hz) >= 1000;
      const focus = esports
        ? 'fast FPS flicks and lightweight wireless agility'
        : /Vertical|Sculpted/i.test(String(s.shape_style || ''))
          ? 'all-day office ergonomics and comfortable wrist posture'
          : 'general desk work and casual wireless play';
      return `${focus.charAt(0).toUpperCase() + focus.slice(1)}${formatVerdictEvidence([`${s.weight_g} g`, s.shape_style, `${Number(s.polling_hz).toLocaleString('en-IN')} Hz`, s.connectivity])}.`;
    }

    case 'speakers': {
      const type = String(s.speaker_type || '');
      const focus = /Studio/i.test(type)
        ? 'near-field desk monitoring, mixing, and audio production'
        : /Portable/i.test(type)
          ? `outdoor and grab-and-go listening (${s.battery_hours} hrs rated battery)`
          : 'living room or desktop listening with AC-powered output';
      return `${focus.charAt(0).toUpperCase() + focus.slice(1)}${formatVerdictEvidence([type, `${s.watts_rms} W RMS`, s.connectivity])}.`;
    }

    case 'tablets': {
      const traits = [];
      if (Number(s.weight_g) <= 350) traits.push(`jacket-pocket reading and travel (${s.weight_g} g)`);
      else if (Number(s.screen_in) >= 12) traits.push(`spacious split-screen PDFs and laptop-alternative work (${s.screen_in}")`);
      else traits.push(`note-taking, streaming, and everyday portability (${s.screen_in}")`);
      if (s.stylus_support) traits.push(s.stylus_support);
      return `${traits[0].charAt(0).toUpperCase() + traits[0].slice(1)} powered by ${s.chipset} with ${s.stylus_support || 'touch input'}.`;
    }

    case 'gaming': {
      return `${s.platform} setups seeking a ${s.accessory_type} with ${s.special_feature} — ${s.connectivity}.`;
    }

    default:
      return hl.length > 0 ? hl[0] : desc || null;
  }
}

function synthesizeThinkTwiceIf(product) {
  const s = product.specs || {};
  const caveats = Array.isArray(product.caveats) ? product.caveats.filter(Boolean) : [];
  if (caveats.length === 0) return null;

  // Build concise, factual limitation summary strictly from recorded caveats
  const clauses = caveats.slice(0, 2).map((c) => lowerFirst(String(c).replace(/\.$/, '')));
  if (clauses.length === 0) return null;

  // Add concrete spec note only when directly factual and not already stated in caveats
  const combinedText = clauses.join(' ').toLowerCase();
  if (product.category === 'laptops' && s.is_upgradeable === false && !combinedText.includes('upgrade') && !combinedText.includes('soldered')) {
    clauses.push('RAM and internal storage are non-upgradeable');
  } else if (product.category === 'monitors' && Number(s.usbc_pd_watts) === 0 && !combinedText.includes('usb-c')) {
    clauses.push('single-cable USB-C laptop charging is not supported');
  } else if (product.category === 'cameras' && Number(s.ibis_stops) === 0 && !combinedText.includes('ibis') && !combinedText.includes('stabiliz')) {
    clauses.push('there is no in-body image stabilization');
  }

  const joined = joinClauses(clauses.slice(0, 3));
  return joined ? `${joined.charAt(0).toUpperCase() + joined.slice(1)}.` : null;
}

export function buildTechWiseeVerdict(product) {
  if (!product) return { bestSuitedFor: null, thinkTwiceIf: null };
  return {
    bestSuitedFor: synthesizeBestSuitedFor(product),
    thinkTwiceIf: synthesizeThinkTwiceIf(product),
  };
}
