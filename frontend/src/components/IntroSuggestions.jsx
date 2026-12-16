import React, { useState } from 'react';
import {
  BarChart3,
  FilePlus2,
  Clock3,
  PiggyBank,
  TrendingUp,
  PieChart,
  ShieldCheck,
  ShieldAlert,
  ArrowUpRight,
} from 'lucide-react';

/** One prompt per card. Cards repeat across tabs on purpose: "Popular" is a mix of the others. */
const PROMPTS = {
  pnl: {
    title: 'Generate P&L report',
    desc: 'A detailed profit and loss report for this quarter, with trends and key insights.',
    prompt: 'Generate a detailed profit & loss report for this quarter with trend analysis and key insights.',
    icon: BarChart3,
  },
  invoice: {
    title: 'Create a new invoice',
    desc: 'Describe the client and the lines. I draft the invoice.',
    prompt: 'I want to create a new invoice for a client.',
    icon: FilePlus2,
  },
  aging: {
    title: 'Invoice aging report',
    desc: 'Overdue amounts, days outstanding and recommended follow-up.',
    prompt: 'Show me a full invoice aging report with overdue amounts, days outstanding, and recommended follow-up actions.',
    icon: Clock3,
  },
  savings: {
    title: 'Find tax savings',
    desc: 'Look for tax optimization opportunities and estimate the savings.',
    prompt: 'Analyze my expenses and revenue to find tax optimization opportunities and estimate potential savings.',
    icon: PiggyBank,
  },
  forecast: {
    title: 'Forecast revenue',
    desc: 'Next 3 months, from current trends and seasonal patterns.',
    prompt: 'Forecast my revenue for the next 3 months based on current trends and seasonal patterns.',
    icon: TrendingUp,
  },
  expenses: {
    title: 'Break down expenses',
    desc: 'By category, against last month, with areas to cut cost.',
    prompt: 'Break down my expenses by category, compare to last month, and suggest areas to reduce costs.',
    icon: PieChart,
  },
  vat: {
    title: 'VAT compliance check',
    desc: 'VAT status, amounts owed and a filing summary.',
    prompt: 'Check my VAT compliance status, calculate amounts owed, and prepare a filing summary.',
    icon: ShieldCheck,
  },
  audit: {
    title: 'Audit risk scan',
    desc: 'Flag anomalies and compliance concerns in your books.',
    prompt: 'Run a comprehensive audit risk scan on my financial data and flag any anomalies or compliance concerns.',
    icon: ShieldAlert,
  },
};

const TABS = [
  { key: 'popular', label: 'Popular', items: ['pnl', 'invoice', 'aging', 'savings'] },
  { key: 'reports', label: 'Reports', items: ['pnl', 'aging', 'forecast', 'expenses'] },
  { key: 'tax', label: 'Tax & compliance', items: ['savings', 'vat', 'audit'] },
  { key: 'cash', label: 'Cash & receivables', items: ['invoice', 'aging', 'forecast'] },
];

export function IntroSuggestions({ onSelectPrompt, composer, children }) {
  const [tab, setTab] = useState('popular');
  const current = TABS.find((t) => t.key === tab) || TABS[0];

  return (
    <div className="intro-hero intro-v2">
      <h1 className="intro-hero-title">Ask about your books</h1>
      <p className="intro-hero-subtitle">Check revenue, cash, VAT or customers, or have an invoice drafted</p>

      {composer}

      {children}

      <div className="intro-v2-panel">
        <div className="intro-v2-tabs" role="tablist" aria-label="Suggested questions">
          {TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={tab === t.key}
              className={`intro-v2-tab${tab === t.key ? ' is-active' : ''}`}
              onClick={() => setTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <ul className="intro-v2-list" role="tabpanel">
          {current.items.map((id) => {
            const item = PROMPTS[id];
            const Icon = item.icon;
            return (
              <li key={id}>
                <button type="button" className="intro-v2-row" onClick={() => onSelectPrompt(item.prompt)}>
                  <span className="intro-v2-icon" aria-hidden="true"><Icon size={17} strokeWidth={1.8} /></span>
                  <span className="intro-v2-text">
                    <span className="intro-v2-title">{item.title}</span>
                    <span className="intro-v2-desc">{item.desc}</span>
                  </span>
                  <ArrowUpRight size={15} className="intro-v2-arrow" aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
