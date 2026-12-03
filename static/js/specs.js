/**
 * Category-aware specification labeling, formatting, and grouping for TechWisee.
 * Preserves all original catalog values while replacing raw keys with clean,
 * human-readable labels organized into logical hardware groups.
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
  battery_hours: 'Battery Life',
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
  // Evaluation scores
  cpu_score: 'Processor Rating',
  gpu_score: 'Graphics Rating',
  display_score: 'Display Rating',
  portability_score: 'Portability Rating',
  perf_score: 'Performance Rating',
  camera_score: 'Camera Rating',
  battery_score: 'Battery Rating',
  contrast_score: 'Contrast Rating',
  brightness_score: 'Brightness Rating',
  motion_score: 'Motion Handling',
  gaming_score: 'Gaming Rating',
  sharpness_score: 'Text Sharpness',
  ergonomics_score: 'Stand & Ergonomics',
  sensor_score: 'Sensor Rating',
  autofocus_score: 'Autofocus Rating',
  video_score: 'Video Rating',
  sound_score: 'Sound Fidelity',
  anc_score: 'Noise Cancellation',
  mic_score: 'Mic & Call Clarity',
  comfort_score: 'Comfort Rating',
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

export function humanizeSpecKey(key) {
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

export function formatSpecValue(key, val, allSpecs = {}, compact = false) {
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
      if (allSpecs.is_wired && !allSpecs.is_wireless && n === 99) {
        return compact ? 'Wired' : 'No battery required (Wired · 99 ref)';
      }
      if (n === 0 && allSpecs.speaker_type) {
        return compact ? 'AC Powered' : 'AC Powered (0 hrs battery)';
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
    case 'usbc_pd_watts':
      return Number(val) > 0 ? `${val} W USB-C` : compact ? 'No USB-C PD' : 'None (0 W)';
    case 'color_gamut_pct':
      return `${val}% DCI-P3`;
    case 'brightness_nits':
      return `${Number(val).toLocaleString('en-IN')} nits`;
    case 'megapixels':
      return `${val} MP`;
    case 'ibis_stops':
      return Number(val) > 0 ? `${val} stops` : compact ? 'No IBIS' : 'None (0 stops)';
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
    let text = formatSpecValue(key, specs[key], specs, true);
    if (key === 'ram_gb') text = `${specs[key]} GB RAM`;
    if (key === 'storage_gb' && product.category === 'laptops') text = `${text} SSD`;
    if (key === 'polling_hz') text = `${Number(specs[key]).toLocaleString('en-IN')} Hz`;
    highlights.push({ key, label: humanizeSpecKey(key), value: text });
  }
  return highlights;
}

export function getGroupedSpecifications(product) {
  if (!product || !product.specs) return { groups: [], ratings: [] };
  const specs = product.specs;
  const cat = product.category;
  const groupDefs = CATEGORY_SPEC_GROUPS[cat] || [];
  const scoreKeys = CATEGORY_SCORE_KEYS[cat] || Object.keys(specs).filter((k) => k.endsWith('_score'));

  const usedKeys = new Set();
  const groups = [];

  for (const def of groupDefs) {
    const items = [];
    for (const key of def.keys) {
      if (Object.prototype.hasOwnProperty.call(specs, key) && specs[key] !== undefined && specs[key] !== null) {
        usedKeys.add(key);
        items.push({
          key,
          label: humanizeSpecKey(key),
          value: formatSpecValue(key, specs[key], specs, false),
          raw: specs[key],
        });
      }
    }
    if (items.length > 0) {
      groups.push({ title: def.title, items });
    }
  }

  const ratings = [];
  for (const key of scoreKeys) {
    if (Object.prototype.hasOwnProperty.call(specs, key) && typeof specs[key] === 'number') {
      usedKeys.add(key);
      ratings.push({
        key,
        label: humanizeSpecKey(key),
        score: specs[key],
        formatted: `${Number(specs[key]).toFixed(1)} / 10`,
        pct: Math.max(0, Math.min(100, Math.round((specs[key] / 10) * 100))),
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
        label: humanizeSpecKey(key),
        score: val,
        formatted: `${Number(val).toFixed(1)} / 10`,
        pct: Math.max(0, Math.min(100, Math.round((val / 10) * 100))),
      });
    } else {
      leftover.push({
        key,
        label: humanizeSpecKey(key),
        value: formatSpecValue(key, val, specs, false),
        raw: val,
      });
    }
  }
  if (leftover.length > 0) {
    groups.push({ title: 'Additional Specifications', items: leftover });
  }

  return { groups, ratings };
}
