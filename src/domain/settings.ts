import type { Store } from '../db/store.ts';

export type SectionKey = 'chatters' | 'followers' | 'subs' | 'giftsubs' | 'bits' | 'donations';
export interface SectionSetting {
  key: SectionKey;
  enabled: boolean;
  limit: number;
  title: string;
}
export interface CreditsSettings {
  sections: SectionSetting[];
  openingTitle: string;
  openingSubtitle: string;
  closingTitle: string;
  closingSubtitle: string;
  accent: string;
  speedPxPerSec: number;
  widthPct: number;
  side: 'left' | 'right';
  backdropOpacity: number;
  sectionGapPx: number;
  includeGiftedInSubs: boolean;
  extraExcluded: string[];
}
export interface CreditsStyle {
  accent: string;
  speedPxPerSec: number;
  widthPct: number;
  side: 'left' | 'right';
  backdropOpacity: number;
  sectionGapPx: number;
}

export const DEFAULT_BOTS: readonly string[] = [
  'streamelements',
  'nightbot',
  'streamlabs',
  'moobot',
  'fossabot',
  'wizebot',
  'sery_bot',
  'donolinknl',
  'soundalerts',
];

export const DEFAULT_SETTINGS: CreditsSettings = {
  sections: [
    { key: 'chatters', enabled: true, limit: 5, title: 'ACTIEFSTE CHATTERS' },
    { key: 'followers', enabled: true, limit: 0, title: 'NIEUWE VOLGERS' },
    { key: 'subs', enabled: true, limit: 5, title: 'NIEUWSTE SUBS' },
    { key: 'giftsubs', enabled: true, limit: 3, title: 'TOP 3 GIFTSUB-SUPPORTERS' },
    { key: 'bits', enabled: true, limit: 3, title: 'TOP 3 BITS-DONATEURS' },
    { key: 'donations', enabled: false, limit: 3, title: 'TOP 3 DONATEURS' },
  ],
  openingTitle: 'BEDANKT VOOR HET KIJKEN!',
  openingSubtitle: 'Fijn dat je erbij was.',
  closingTitle: 'TOT DE VOLGENDE STREAM!',
  closingSubtitle: 'twitch.tv/wesleynederpel',
  accent: '#F2711C',
  speedPxPerSec: 55,
  widthPct: 38,
  side: 'right',
  backdropOpacity: 0.78,
  sectionGapPx: 120,
  includeGiftedInSubs: false,
  extraExcluded: [],
};

function copyDefaults(): CreditsSettings {
  return {
    ...DEFAULT_SETTINGS,
    sections: DEFAULT_SETTINGS.sections.map((s) => ({ ...s })),
    extraExcluded: [...DEFAULT_SETTINGS.extraExcluded],
  };
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

const str = (v: unknown): string | undefined => (typeof v === 'string' ? v : undefined);
const bool = (v: unknown): boolean | undefined => (typeof v === 'boolean' ? v : undefined);
const posNum = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : undefined);
const limitNum = (v: unknown): number | undefined =>
  typeof v === 'number' && Number.isInteger(v) && v >= 0 ? v : undefined;
const unitNum = (v: unknown): number | undefined =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0 && v <= 1 ? v : undefined;

/**
 * Stored values (a partial CreditsSettings) are laid over the defaults, field by field; invalid fields keep the default.
 * Stored section order is kept; a missing followers section is inserted right after chatters (first when chatters
 * is absent), other missing sections are appended in default order.
 */
export function loadSettings(store: Store): CreditsSettings {
  const result = copyDefaults();
  let stored: unknown;
  try {
    stored = store.getSetting<unknown>('credits');
  } catch {
    return result;
  }
  if (!isObject(stored)) return result;
  result.openingTitle = str(stored.openingTitle) ?? result.openingTitle;
  result.openingSubtitle = str(stored.openingSubtitle) ?? result.openingSubtitle;
  result.closingTitle = str(stored.closingTitle) ?? result.closingTitle;
  result.closingSubtitle = str(stored.closingSubtitle) ?? result.closingSubtitle;
  result.accent = str(stored.accent) ?? result.accent;
  result.speedPxPerSec = posNum(stored.speedPxPerSec) ?? result.speedPxPerSec;
  result.widthPct = posNum(stored.widthPct) ?? result.widthPct;
  result.side = stored.side === 'left' || stored.side === 'right' ? stored.side : result.side;
  result.backdropOpacity = unitNum(stored.backdropOpacity) ?? result.backdropOpacity;
  result.sectionGapPx = posNum(stored.sectionGapPx) ?? result.sectionGapPx;
  result.includeGiftedInSubs = bool(stored.includeGiftedInSubs) ?? result.includeGiftedInSubs;
  if (Array.isArray(stored.extraExcluded)) {
    result.extraExcluded = stored.extraExcluded.filter((x): x is string => typeof x === 'string');
  }
  const storedSections: unknown = stored.sections;
  if (Array.isArray(storedSections)) {
    const defs = result.sections;
    const storedKeys: SectionKey[] = [];
    for (const s of storedSections) {
      if (!isObject(s)) continue;
      const def = defs.find((d) => d.key === s.key);
      if (def && !storedKeys.includes(def.key)) storedKeys.push(def.key);
    }
    if (!storedKeys.includes('followers')) {
      const at = storedKeys.indexOf('chatters');
      storedKeys.splice(at + 1, 0, 'followers');
    }
    const order = [...storedKeys, ...defs.map((d) => d.key).filter((k) => !storedKeys.includes(k))];
    result.sections = order.map((key) => {
      const def = defs.find((d) => d.key === key)!;
      const override = storedSections.find((s: unknown) => isObject(s) && s.key === key);
      if (!isObject(override)) return def;
      return {
        key,
        enabled: bool(override.enabled) ?? def.enabled,
        limit: limitNum(override.limit) ?? def.limit,
        title: str(override.title) ?? def.title,
      };
    });
  }
  return result;
}

/** Trim, strip one leading `@`, lowercase. */
export function normalizeLogin(raw: string): string {
  const t = raw.trim();
  return (t.startsWith('@') ? t.slice(1) : t).toLowerCase();
}

const SECTION_KEYS: readonly SectionKey[] = ['chatters', 'followers', 'subs', 'giftsubs', 'bits', 'donations'];
/** User-facing section names: the panel shows them and the validation messages use them. */
export const SECTION_LABELS: Record<SectionKey, string> = {
  chatters: 'Actiefste chatters',
  followers: 'Nieuwe volgers',
  subs: 'Nieuwste Subs',
  giftsubs: 'Giftsub-supporters',
  bits: 'Bits-donateurs',
  donations: 'Donateurs (DonoLink)',
};
/** User-facing field names: the panel labels and the validation messages share them. */
export const FIELD_LABELS = {
  openingTitle: 'Openingstitel',
  openingSubtitle: 'Openingsondertitel',
  closingTitle: 'Sluitingstitel',
  closingSubtitle: 'Sluitingsondertitel',
  accent: 'Accentkleur',
  speedPxPerSec: 'Scrollsnelheid',
  widthPct: 'Breedte van de kolom',
  side: 'Kant van het scherm',
  backdropOpacity: 'Achtergrond donkerte',
  sectionGapPx: 'Ruimte tussen secties',
  includeGiftedInSubs: 'Giftsub-ontvangers in de Subs-lijst',
  extraExcluded: 'Extra uitgesloten accounts',
} as const;
const LOGIN_RE = /^[a-z0-9_]{1,25}$/;
const ACCENT_RE = /^#[0-9a-fA-F]{6}$/;

/** Validates a full settings object (panel input). Every failure adds one Dutch message naming the field. */
export function validateSettings(
  input: unknown,
): { ok: true; settings: CreditsSettings } | { ok: false; errors: string[] } {
  const errors: string[] = [];
  if (!isObject(input)) return { ok: false, errors: ['Instellingen moeten een object zijn.'] };
  const out = copyDefaults();

  const text = (value: unknown, label: string, min: number, max: number): string | undefined => {
    if (typeof value !== 'string') {
      errors.push(`${label} moet tekst zijn.`);
      return undefined;
    }
    const t = value.trim();
    if (t.length < min || t.length > max) {
      errors.push(
        min === 0 ? `${label} mag maximaal ${max} tekens zijn.` : `${label} moet tussen ${min} en ${max} tekens zijn.`,
      );
      return undefined;
    }
    return t;
  };
  const range = (value: unknown, label: string, min: number, max: number, integer: boolean): number | undefined => {
    if (
      typeof value !== 'number' ||
      !Number.isFinite(value) ||
      (integer && !Number.isInteger(value)) ||
      value < min ||
      value > max
    ) {
      errors.push(`${label} moet ${integer ? 'een geheel getal' : 'een getal'} van ${min} tot ${max} zijn.`);
      return undefined;
    }
    return value;
  };

  if (!Array.isArray(input.sections)) {
    errors.push('Secties moet een lijst zijn.');
  } else {
    const seen = new Set<string>();
    const list: SectionSetting[] = [];
    let structural = false;
    for (const raw of input.sections) {
      const key = isObject(raw) ? raw.key : undefined;
      if (!isObject(raw) || typeof key !== 'string' || !SECTION_KEYS.includes(key as SectionKey) || seen.has(key)) {
        structural = true;
        continue;
      }
      seen.add(key);
      const label = SECTION_LABELS[key as SectionKey];
      const def = DEFAULT_SETTINGS.sections.find((d) => d.key === key)!;
      let enabled = def.enabled;
      if (typeof raw.enabled === 'boolean') enabled = raw.enabled;
      else errors.push(`Sectie ${label}: aan/uit moet ja of nee zijn.`);
      const limit =
        key === 'followers' ? def.limit : range(raw.limit, `Sectie ${label}: aantal`, 1, 10, true);
      const title = text(raw.title, `Sectie ${label}: titel`, 1, 60);
      list.push({ key: key as SectionKey, enabled, limit: limit ?? def.limit, title: title ?? def.title });
    }
    if (!structural && !seen.has('followers') && seen.size === SECTION_KEYS.length - 1) {
      const def = DEFAULT_SETTINGS.sections.find((d) => d.key === 'followers')!;
      const at = list.findIndex((x) => x.key === 'chatters');
      list.splice(at + 1, 0, { ...def });
      seen.add('followers');
    }
    if (structural || seen.size !== SECTION_KEYS.length) {
      errors.push(`Secties moet elk van de ${SECTION_KEYS.length} onderdelen precies een keer bevatten.`);
    }
    out.sections = list;
  }

  out.openingTitle = text(input.openingTitle, FIELD_LABELS.openingTitle, 1, 60) ?? out.openingTitle;
  out.openingSubtitle = text(input.openingSubtitle, FIELD_LABELS.openingSubtitle, 0, 80) ?? out.openingSubtitle;
  out.closingTitle = text(input.closingTitle, FIELD_LABELS.closingTitle, 1, 60) ?? out.closingTitle;
  out.closingSubtitle = text(input.closingSubtitle, FIELD_LABELS.closingSubtitle, 0, 80) ?? out.closingSubtitle;

  if (typeof input.accent === 'string' && ACCENT_RE.test(input.accent)) out.accent = input.accent;
  else errors.push(`${FIELD_LABELS.accent} moet een hexkleur zijn zoals #F2711C.`);
  out.speedPxPerSec = range(input.speedPxPerSec, FIELD_LABELS.speedPxPerSec, 10, 200, false) ?? out.speedPxPerSec;
  out.widthPct = range(input.widthPct, FIELD_LABELS.widthPct, 20, 60, false) ?? out.widthPct;
  if (input.side === 'left' || input.side === 'right') out.side = input.side;
  else errors.push(`${FIELD_LABELS.side} moet links of rechts zijn.`);
  out.backdropOpacity = range(input.backdropOpacity, FIELD_LABELS.backdropOpacity, 0, 1, false) ?? out.backdropOpacity;
  out.sectionGapPx = range(input.sectionGapPx, FIELD_LABELS.sectionGapPx, 40, 300, true) ?? out.sectionGapPx;
  if (typeof input.includeGiftedInSubs === 'boolean') out.includeGiftedInSubs = input.includeGiftedInSubs;
  else errors.push(`${FIELD_LABELS.includeGiftedInSubs} moet ja of nee zijn.`);

  if (!Array.isArray(input.extraExcluded)) {
    errors.push(`${FIELD_LABELS.extraExcluded} moet een lijst zijn.`);
  } else if (input.extraExcluded.length > 100) {
    errors.push(`${FIELD_LABELS.extraExcluded} mag maximaal 100 items bevatten.`);
  } else {
    const logins: string[] = [];
    let bad = false;
    for (const raw of input.extraExcluded) {
      if (typeof raw !== 'string') {
        bad = true;
        continue;
      }
      const login = normalizeLogin(raw);
      if (login === '') continue;
      if (!LOGIN_RE.test(login)) bad = true;
      else if (!logins.includes(login)) logins.push(login);
    }
    if (bad) {
      errors.push(`${FIELD_LABELS.extraExcluded} mag alleen geldige Twitch-namen bevatten (letters, cijfers en _, maximaal 25 tekens).`);
    }
    out.extraExcluded = logins;
  }

  return errors.length > 0 ? { ok: false, errors } : { ok: true, settings: out };
}
