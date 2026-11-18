const numberFormat = new Intl.NumberFormat('nl-NL');
const euroFormat = new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' });

export const NEW_SUB_DETAIL = 'Nieuwe Sub';
export const GIFTED_SUB_DETAIL = 'Giftsub ontvangen';

export function formatCount(n: number): string {
  return numberFormat.format(n);
}

/** Formats an amount in euro cents, e.g. 2500 -> '€ 25,00'. */
export function formatEuro(cents: number): string {
  return euroFormat.format(cents / 100);
}

export function chatDetail(n: number): string {
  return `${formatCount(n)} ${n === 1 ? 'bericht' : 'berichten'}`;
}

export function resubDetail(months: number): string {
  return `${formatCount(months)} ${months === 1 ? 'maand' : 'maanden'}`;
}

export function giftsubDetail(n: number): string {
  return `${formatCount(n)} ${n === 1 ? 'Giftsub' : 'Giftsubs'}`;
}

export function bitsDetail(n: number): string {
  return `${formatCount(n)} ${n === 1 ? 'Bit' : 'Bits'}`;
}
