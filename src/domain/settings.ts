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

/** Stored values (a partial CreditsSettings) are laid over the defaults; invalid or missing means defaults. */
export function loadSettings(store: Store): CreditsSettings {
  const result = copyDefaults();
  let stored: unknown;
  try {
    stored = store.getSetting<unknown>('credits');
  } catch {
    return result;
  }
  if (!isObject(stored)) return result;
  const { sections, ...rest } = stored;
  Object.assign(result, rest);
  result.sections = copyDefaults().sections;
  if (Array.isArray(sections)) {
    result.sections = result.sections.map((def) => {
      const override = sections.find((s) => isObject(s) && s.key === def.key);
      return isObject(override) ? ({ ...def, ...override, key: def.key } as SectionSetting) : def;
    });
  }
  return result;
}
