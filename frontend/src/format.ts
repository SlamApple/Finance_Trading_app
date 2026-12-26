// Display helpers. Money arrives as exact decimal strings; Number() is used for display only.
const eurFormat = new Intl.NumberFormat('de-DE', { style: 'currency', currency: 'EUR' });
const numFormat = new Intl.NumberFormat('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 4 });

export function eur(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '–';
  const n = Number(value);
  return Number.isFinite(n) ? eurFormat.format(n) : '–';
}

export function num(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '–';
  const n = Number(value);
  return Number.isFinite(n) ? numFormat.format(n) : '–';
}

export function pct(value: string | number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || value === '') return '–';
  const n = Number(value);
  return Number.isFinite(n) ? `${n.toFixed(digits)} %` : '–';
}

/** "2026-03-03T09:40:00+01:00" -> "2026-03-03 09:40:00 (+01:00)" */
export function ts(value: string | null | undefined): string {
  if (!value) return '–';
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?(Z|[+-]\d{2}:\d{2})?$/.exec(value);
  return m ? `${m[1]} ${m[2]}${m[3] ? ` (${m[3]})` : ''}` : value;
}

export function pnlClass(value: string | number | null | undefined): string {
  const n = Number(value);
  if (!Number.isFinite(n) || n === 0) return '';
  return n > 0 ? 'positive' : 'negative';
}

/** Plain-language version of the scanner and risk rejection reasons (the raw text stays in the tooltip). */
export function plainReason(reason: string | null | undefined): string {
  if (!reason) return 'rejected';
  if (/net expected edge after costs is not positive/.test(reason)) {
    return 'Fees and slippage would eat more than the trade is expected to earn.';
  }
  const ratio = /edge\/cost ([\d.]+) below (?:required|profile minimum) ([\d.]+)/.exec(reason);
  if (ratio) return `The expected gain is only ${ratio[1]}x the costs; this risk profile needs at least ${ratio[2]}x.`;
  if (/trading halted/.test(reason)) return 'Trading is halted (kill switch or circuit breaker).';
  if (/daily loss limit/.test(reason)) return 'The daily loss limit is reached, so no new trades are opened.';
  if (/max trades per day/.test(reason)) return 'The maximum number of trades for today is reached.';
  if (/max open positions/.test(reason)) return 'The maximum number of open positions is reached.';
  if (/already open/.test(reason)) return 'A position in this symbol is already open.';
  const notAllowed = /strategy (\w+) not allowed/.exec(reason);
  if (notAllowed) return `The risk profile does not allow the ${notAllowed[1]} strategy.`;
  return reason;
}

