const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const compactCurrency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 1 });
const dateFormat = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
const dateTimeFormat = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' });

export function money(cents: number | string | null | undefined): string {
  const value = cents === null || cents === undefined ? 0 : Number(cents);
  return Number.isFinite(value) ? currency.format(value / 100) : '—';
}

export function moneyCompact(cents: number | string | null | undefined): string {
  const value = cents === null || cents === undefined ? 0 : Number(cents);
  return Number.isFinite(value) ? compactCurrency.format(value / 100) : '—';
}
export const date = (value: string | null | undefined) => (value ? dateFormat.format(new Date(value)) : '—');
export const dateTime = (value: string | null | undefined) => (value ? dateTimeFormat.format(new Date(value)) : '—');

export function relative(value: string | null | undefined): string {
  if (!value) return 'never';
  const seconds = Math.round((Date.now() - new Date(value).getTime()) / 1000);
  if (seconds < 60) return 'just now';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days} d ago`;
  return date(value);
}

export function initials(name: string | null | undefined): string {
  return (name ?? '?')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]!.toUpperCase())
    .join('');
}

export const STATUS: Record<string, { label: string; tone: 'success' | 'warning' | 'danger' | 'info' | 'neutral' }> = {
  draft: { label: 'Draft', tone: 'neutral' },
  submitted: { label: 'Awaiting approval', tone: 'warning' },
  changes_requested: { label: 'Changes requested', tone: 'info' },
  approved: { label: 'Approved', tone: 'success' },
  rejected: { label: 'Rejected', tone: 'danger' },
  ordered: { label: 'Ordered', tone: 'info' },
  received: { label: 'Received', tone: 'success' },
  cancelled: { label: 'Cancelled', tone: 'neutral' },
};

export const VENDOR_STATUS: Record<string, { label: string; tone: 'success' | 'warning' | 'danger' }> = {
  active: { label: 'Active', tone: 'success' },
  pending_review: { label: 'Pending review', tone: 'warning' },
  blocked: { label: 'Blocked', tone: 'danger' },
};

export const ACTIONS: Record<string, string> = {
  'request.created': 'created the request',
  'request.submitted': 'submitted for approval',
  'request.updated': 'edited the request',
  'request.approved': 'approved',
  'request.rejected': 'rejected',
  'request.changes_requested': 'requested changes',
  'request.ordered': 'marked as ordered',
  'request.received': 'marked as received',
  'request.cancelled': 'cancelled the request',
  'request.commented': 'commented',
  'request.attachment_added': 'attached a file',
};

export function actionLabel(action: string): string {
  return ACTIONS[action] ?? action.replace(/[._]/g, ' ');
}

export function centsFromInput(value: string): number {
  const trimmed = value.trim();
  if (!trimmed) return 0;
  const cleaned = trimmed.replace(/^\$\s*/, '').replace(/,/g, '');
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(cleaned)) return NaN;
  const cents = Math.round(Number(cleaned) * 100);
  return Number.isSafeInteger(cents) ? cents : NaN;
}
export const inputFromCents = (cents: number | null | undefined) => (cents === null || cents === undefined ? '' : (cents / 100).toFixed(2));
