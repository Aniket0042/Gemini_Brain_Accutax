// Words and numbers shared by the chat home's "Needs a look today" cards and the "Books at a glance" panel.

export const money = (amount, currency) => {
  const n = Number(amount);
  if (amount == null || !Number.isFinite(n)) return '—';
  try {
    return new Intl.NumberFormat(undefined, { style: 'currency', currency: currency || 'AED', maximumFractionDigits: 0 }).format(n);
  } catch {
    return `${currency || ''} ${Math.round(n).toLocaleString()}`.trim();
  }
};

export const shortDay = (iso) => {
  const d = iso ? new Date(`${iso}T00:00:00`) : null;
  return d && !Number.isNaN(d.getTime()) ? d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) : '';
};

const periodWords = (period) => (period?.start && period?.end ? `${shortDay(period.start)} to ${shortDay(period.end)}` : '');

/** Open findings in the bots inbox (new and seen, not fixed or dismissed), and the amount at stake. */
const openCount = (inbox) => Number(inbox?.counts?.all ?? 0);
const stakeWords = (inbox) => (inbox?.at_stake || []).map((s) => money(s.amount, s.currency)).join(' + ');

/** The glance as rows: {key, label, value, sub, tone, prompt | onOpen}. Only rows with real figures. */
export function glanceRows(glance, inbox) {
  const rows = [];
  const cash = glance?.cash;
  if (cash && !cash.mixed_currencies && cash.cash != null && Math.abs(Number(cash.cash)) >= 0.005) {
    const n = cash.organizations?.length || 0;
    rows.push({ key: 'cash', kind: 'cash', label: 'Cash in bank', value: money(cash.cash, cash.currency),
      sub: n > 1 ? `${n} organizations` : 'Cash and bank accounts', tone: 'ok',
      prompt: 'What is our current cash and bank balance across all accounts?',
      suggest: 'What is my cash and bank balance today?' });
  }
  if (cash && !cash.mixed_currencies && Number(cash.overdue_receivables) > 0) {
    rows.push({ key: 'ar', kind: 'ar', label: 'Overdue invoices', value: money(cash.overdue_receivables, cash.currency),
      sub: 'Customers past due', tone: 'warn',
      prompt: 'Show me a full invoice aging report with overdue amounts, days outstanding, and recommended follow-up actions.',
      suggest: 'Which customers are overdue, and how much do they owe?' });
  }
  if (cash && !cash.mixed_currencies && Number(cash.overdue_payables) > 0) {
    rows.push({ key: 'ap', kind: 'ap', label: 'Overdue bills', value: money(cash.overdue_payables, cash.currency),
      sub: 'Suppliers past due', tone: 'warn',
      prompt: 'Which supplier bills are overdue, who are they owed to, and what is still outstanding?',
      suggest: 'Which supplier bills are overdue?' });
  }
  const vat = glance?.vat;
  if (vat && vat.net_vat_payable != null && Math.abs(Number(vat.net_vat_payable)) >= 0.005) {
    const net = Number(vat.net_vat_payable);
    rows.push({ key: 'vat', kind: 'vat', label: net >= 0 ? 'VAT payable, last period' : 'VAT refundable, last period',
      value: money(Math.abs(net), cash?.currency || 'AED'),
      sub: [periodWords(vat.period), vat.due_date ? `due ${shortDay(vat.due_date)}` : ''].filter(Boolean).join(' · '),
      tone: net > 0 && vat.days_to_due != null && vat.days_to_due <= 14 ? 'danger' : 'info',
      prompt: 'Check my VAT position for the last return period: amounts owed, the due date, and a filing summary.',
      suggest: 'How does my VAT look for the last period?' });
  }
  const rec = glance?.reconcile;
  if (rec && rec.count > 0) {
    rows.push({ key: 'reconcile', kind: 'reconcile', label: 'To reconcile', value: rec.count.toLocaleString(),
      sub: rec.bank || (rec.accounts > 1 ? `${rec.accounts} bank accounts` : 'Bank transactions to categorize'), tone: 'warn',
      prompt: 'Which bank transactions are not categorized or booked yet, and what do they add up to?',
      suggest: 'Which bank transactions still need categorizing?' });
  }
  const open = openCount(inbox);
  if (open > 0) {
    rows.push({ key: 'bots', label: 'Bots found', value: open ? `${open} to review` : 'Nothing to review',
      sub: (open && stakeWords(inbox)) || (inbox?.unread_count ? `${inbox.unread_count} new` : 'From your bots'),
      tone: open ? 'warn' : 'ok', openInbox: true, suggest: open ? 'What did my bots flag this week?' : null });
  }
  return rows;
}

/** The cards above the composer: only things that need action. */
export const needsLook = (rows) => rows.filter((r) => r.key !== 'cash' && (r.tone === 'warn' || r.tone === 'danger'));
