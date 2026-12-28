import React from 'react';
import { FileWarning, Receipt, Landmark, Bot, BarChart3, FilePlus2, Clock3, PiggyBank } from 'lucide-react';

const CARD_ICONS = { ar: FileWarning, ap: Receipt, vat: Landmark, bots: Bot };

/** Quick questions in a row above the composer. */
const CHIPS = [
  { label: 'Generate P&L report', icon: BarChart3,
    prompt: 'Generate a detailed profit & loss report for this quarter with trend analysis and key insights.' },
  { label: 'Create a new invoice', icon: FilePlus2, needsDrafts: true, prompt: 'I want to create a new invoice for a client.' },
  { label: 'Invoice aging report', icon: Clock3,
    prompt: 'Show me a full invoice aging report with overdue amounts, days outstanding, and recommended follow-up actions.' },
  { label: 'Find tax savings', icon: PiggyBank,
    prompt: 'Analyze my expenses and revenue to find tax optimization opportunities and estimate potential savings.' },
];

/**
 * The chat home: heading, "Needs a look today" (real figures from the glance and the bots inbox), then at the
 * bottom the quick questions and the composer. `canDraftInvoices` (GET /models): off hides the invoice offer.
 */
export function IntroSuggestions({ onSelectPrompt, composer, needs = [], loading = false, onOpenInbox, canDraftInvoices = false, footer }) {
  const chips = CHIPS.filter((chip) => canDraftInvoices || !chip.needsDrafts);
  return (
    <div className="intro-hero intro-v3">
      <div className="intro-top">
        <h1 className="intro-hero-title">Ask about your books</h1>
        <p className="intro-hero-subtitle">
          {canDraftInvoices
            ? 'Check revenue, cash, VAT or customers, or have an invoice drafted'
            : 'Check revenue, cash, VAT, customers or suppliers'}
        </p>

        {(loading || needs.length > 0) && (
          <section className="needs" aria-label="Needs a look today">
            <h2 className="needs-title">Needs a look today</h2>
            <div className="needs-grid">
              {loading && !needs.length
                ? [0, 1].map((i) => <div key={i} className="need-card is-skeleton" />)
                : needs.map((n) => {
                  const Icon = CARD_ICONS[n.key] || FileWarning;
                  return (
                    <button
                      key={n.key}
                      type="button"
                      className={`need-card tone-${n.tone}`}
                      onClick={() => (n.openInbox ? onOpenInbox?.() : onSelectPrompt(n.prompt))}
                    >
                      <span className="need-icon" aria-hidden="true"><Icon size={16} /></span>
                      <span className="need-text">
                        <span className="need-title">{n.label}: {n.value}</span>
                        {n.sub && <span className="need-sub">{n.sub}</span>}
                      </span>
                    </button>
                  );
                })}
            </div>
          </section>
        )}
      </div>

      <div className="intro-bottom">
        <div className="intro-chips">
          {chips.map(({ label, icon: Icon, prompt }) => (
            <button key={label} type="button" className="intro-chip" onClick={() => onSelectPrompt(prompt)}>
              <Icon size={14} aria-hidden="true" />
              <span>{label}</span>
            </button>
          ))}
        </div>
        {composer}
        {footer}
      </div>
    </div>
  );
}
