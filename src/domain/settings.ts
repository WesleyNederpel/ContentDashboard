import type { Store } from '../db/store.ts';

export type SectionKey = 'chatters' | 'subs' | 'giftsubs' | 'bits' | 'donations';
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
  extraExcluded: string[];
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

/** Stored values (a partial CreditsSettings) are laid over the defaults, field by field; invalid fields keep the default. */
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
  if (Array.isArray(stored.extraExcluded)) {
    result.extraExcluded = stored.extraExcluded.filter((x): x is string => typeof x === 'string');
  }
  const storedSections: unknown = stored.sections;
  if (Array.isArray(storedSections)) {
    result.sections = result.sections.map((def) => {
      const override = storedSections.find((s: unknown) => isObject(s) && s.key === def.key);
      if (!isObject(override)) return def;
      return {
        key: def.key,
        enabled: bool(override.enabled) ?? def.enabled,
        limit: limitNum(override.limit) ?? def.limit,
        title: str(override.title) ?? def.title,
      };
    });
  }
  return result;
}
