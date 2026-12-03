// Colour palette from the Accutax dashboard (its "Colours" dialog), applied to the AI app.
//
// The dashboard and this app run on different origins, so localStorage is not shared. The dashboard adds the saved palette
// to the link it opens (`?palette=<base64url JSON>`, see openFullChat.js there). takePaletteFromUrl() reads it once, removes it
// from the address bar, and keeps it in this browser under 'acx-palette'. `?palette=default` clears a saved palette.
//
// The default palette (Accutax teal) sets nothing, so the app looks as it always did. Any other palette sets inline CSS
// variables on <html>, which win over the tokens in index.css for both light and dark.

export const STORAGE_KEY = 'acx-palette';
const KEYS = ['bg', 'surface', 'ink', 'primary', 'secondary', 'pos', 'neg'];

// Same values as the dashboard's DEFAULT_LIGHT / DEFAULT_DARK (src/theme/palette.js there).
const DEFAULT_LIGHT = { bg: '#F7F8FA', surface: '#FFFFFF', ink: '#0F172A', primary: '#109383', secondary: '#64748B', pos: '#15803D', neg: '#B91C1C' };
const DEFAULT_DARK = { bg: '#0B0E11', surface: '#13181D', ink: '#E6EAF0', primary: '#109383', secondary: '#8A95A5', pos: '#4ADE80', neg: '#F87171' };

export const isHex = (value) => /^#[0-9a-f]{6}$/i.test(String(value || ''));
const toRgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const toHex = (rgb) => '#' + rgb.map((v) => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, '0')).join('');
const lum = (hex) => {
  const [r, g, b] = toRgb(hex).map((v) => v / 255).map((v) => (v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
export const contrast = (a, b) => {
  const x = lum(a);
  const y = lum(b);
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
};
const mixHex = (a, b, share) => toHex(toRgb(a).map((v, i) => v * share + toRgb(b)[i] * (1 - share)));
const mix = (colour, percent, base) => `color-mix(in srgb, ${colour} ${percent}%, ${base})`;
const rgbTriplet = (hex) => toRgb(hex).join(', ');

/** The colour itself when it reads on this background, otherwise nudged towards black or white until it does. */
export function readableOn(color, background, minimum = 4.5) {
  if (contrast(color, background) >= minimum) return color.toUpperCase();
  const target = lum(background) > 0.4 ? '#000000' : '#FFFFFF';
  for (let share = 0.92; share >= 0; share -= 0.08) {
    const next = mixHex(color, target, share);
    if (contrast(next, background) >= minimum) return next.toUpperCase();
  }
  return target;
}

const valid = (palette) =>
  !!palette && typeof palette.id === 'string' && !!palette.light && !!palette.dark
  && KEYS.every((key) => isHex(palette.light[key]) && isHex(palette.dark[key]));

const clone = (p) => ({ id: p.id, light: { ...p.light }, dark: { ...p.dark } });

const sameValues = (a, b) => KEYS.every((key) => String(a[key]).toLowerCase() === String(b[key]).toLowerCase());
const DEFAULTS = { light: DEFAULT_LIGHT, dark: DEFAULT_DARK };
export const isDefaultFor = (palette, theme) => palette.id === 'accutax' && sameValues(palette[theme], DEFAULTS[theme]);

/** The AI app's CSS variables (index.css tokens) for one theme. */
export function paletteVariables(values, theme) {
  const { bg, surface, ink, primary, secondary, pos, neg } = values;
  const dark = theme === 'dark';
  const primaryText = readableOn(primary, surface);
  const posText = readableOn(pos, surface);
  const negText = readableOn(neg, surface);
  const infoText = readableOn(secondary, surface);
  return {
    '--bg': bg,
    '--sidebar-bg': surface,
    '--header-bg': dark ? bg : surface,
    '--surface': surface,
    '--surface-2': mix(ink, 6, surface),
    '--surface-hover': mix(ink, 9, surface),

    '--ink': ink,
    '--ink-soft': mix(ink, 72, surface),
    '--ink-faint': mix(ink, 52, surface),
    '--ink-rgb': rgbTriplet(ink),

    '--accent': primary,
    '--accent-ink': primaryText,
    '--accent-strong': mix(primary, 85, '#ffffff'),
    '--accent-soft': mix(primary, 12, surface),
    '--accent-glow': `rgba(${rgbTriplet(primary)}, ${dark ? 0.22 : 0.18})`,
    '--accent-rgb': rgbTriplet(primary),
    '--accent-ink-rgb': rgbTriplet(primaryText),

    '--success': pos,
    '--success-ink': posText,
    '--success-soft': mix(pos, 14, surface),
    '--success-rgb': rgbTriplet(pos),
    '--danger': neg,
    '--danger-ink': negText,
    '--danger-soft': mix(neg, 14, surface),
    '--danger-rgb': rgbTriplet(neg),
    '--info': secondary,
    '--info-ink': infoText,
    '--info-soft': mix(secondary, 14, surface),

    // brand colours written as fixed hex before palettes existed (user bubble, New Session button)
    '--brand': primary,
    '--brand-deep': mix(primary, 68, '#000000'),
    '--brand-rgb': rgbTriplet(primary),
  };
}

// Chart colours arrive as hex strings (the backend resolves them per chart), so CSS variables cannot reach them.
// While a palette is on, the brand teal becomes Primary, the second hue (blue) Secondary and the red Negative,
// the same roles the dashboard uses. Other hues stay as they are, so series remain distinguishable.
const CHART_ROLES = {
  '#0e8a75': 'primary',
  '#109383': 'primary',
  '#2a78d6': 'secondary',
  '#e34948': 'neg',
};
let activeValues = null;

/** The colour to paint for a chart colour, given the palette now on the page. */
export function chartColor(color) {
  if (!activeValues || typeof color !== 'string') return color;
  const role = CHART_ROLES[color.toLowerCase()];
  return role ? activeValues[role] : color;
}

export function loadPalette() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (valid(parsed)) return clone(parsed);
    }
  } catch {
    /* a broken saved palette is ignored */
  }
  return null;
}

/** The theme in effect: the explicit data-theme, else the operating system's choice. */
export function currentTheme() {
  const explicit = document.documentElement.getAttribute('data-theme');
  if (explicit === 'dark' || explicit === 'light') return explicit;
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

let applied = [];

export function applyPalette(palette, theme = currentTheme()) {
  const root = document.documentElement;
  for (const name of applied) root.style.removeProperty(name);
  applied = [];
  const before = activeValues;
  if (!palette || isDefaultFor(palette, theme)) {
    root.removeAttribute('data-palette');
    activeValues = null;
  } else {
    for (const [name, value] of Object.entries(paletteVariables(palette[theme], theme))) {
      root.style.setProperty(name, value);
      applied.push(name);
    }
    root.setAttribute('data-palette', palette.id);
    activeValues = { ...palette[theme] };
  }
  if (JSON.stringify(before) !== JSON.stringify(activeValues)) {
    paletteVersion += 1;
    window.dispatchEvent(new CustomEvent('palettechange'));
  }
}

let paletteVersion = 0;
/** For useSyncExternalStore: changes whenever the colours on the page change. */
export const getPaletteVersion = () => paletteVersion;
export function subscribePalette(callback) {
  window.addEventListener('palettechange', callback);
  return () => window.removeEventListener('palettechange', callback);
}

const decode = (text) => {
  const b64 = String(text).replace(/-/g, '+').replace(/_/g, '/');
  const bytes = Uint8Array.from(atob(b64.padEnd(b64.length + ((4 - (b64.length % 4)) % 4), '=')), (c) => c.charCodeAt(0));
  return JSON.parse(new TextDecoder().decode(bytes));
};

/** Reads `?palette=` from the address once, saves it, and removes it from the address bar. */
export function takePaletteFromUrl() {
  try {
    const url = new URL(window.location.href);
    const param = url.searchParams.get('palette');
    if (param === null) return;
    url.searchParams.delete('palette');
    window.history.replaceState(window.history.state, '', url.pathname + (url.search || '') + url.hash);
    if (param === 'default') {
      localStorage.removeItem(STORAGE_KEY);
      return;
    }
    const parsed = decode(param);
    if (valid(parsed)) localStorage.setItem(STORAGE_KEY, JSON.stringify(clone(parsed)));
  } catch {
    /* a bad value is ignored; the saved palette stays */
  }
}

/** Call once before the first render. Follows light / dark changes afterwards. */
export function initPalette() {
  takePaletteFromUrl();
  const apply = () => applyPalette(loadPalette());
  apply();
  new MutationObserver(apply).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  window.matchMedia?.('(prefers-color-scheme: dark)').addEventListener?.('change', apply);
}
