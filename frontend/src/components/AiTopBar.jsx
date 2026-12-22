import React from 'react';
import { Gauge, Layers, Sparkles } from 'lucide-react';
import { worstOwner } from './UsageMeter';

/**
 * Top bar of the redesigned AI portal: product mark on the left, Usage and Artifacts on the right.
 * Bots and Connectors live in the sidebar. Usage shows "AI n%" when the account has limits,
 * otherwise a plain Usage button; both open the usage dialog.
 */
export const AiTopBar = ({
  onOpenUsage,
  usagePage = false,
  showUsage = true,
  artifactCount = 0,
  artifactsPage = false,
  onOpenArtifacts,
  usage = null,
}) => {
  const owner = usage && usage.enforce !== 'off' && usage.enforce !== 'log' && !usage.internal ? worstOwner(usage) : null;
  const pct = owner?.percent;

  return (
    <div className="ai-topbar">
      <div className="ai-topbar-brand">
        <span className="ai-topbar-mark" aria-hidden="true"><Sparkles size={16} /></span>
        <span className="ai-topbar-brand-text">
          <span className="ai-topbar-name">AccuTax AI</span>
          <span className="ai-topbar-tag">Your finance assistant</span>
        </span>
      </div>
      <div className="ai-topbar-right">
        {showUsage && (pct != null ? (
          <button type="button" className={`ai-usage-pill is-${owner.state || 'ok'}${usagePage ? ' is-current' : ''}`} onClick={onOpenUsage} aria-current={usagePage ? 'page' : undefined}
            title={`${pct}% of this month's AI used. Click for details.`}>
            <span className="ai-usage-ring" style={{ '--pct': Math.min(100, pct) }} aria-hidden="true" />
            <span>AI {pct}%</span>
          </button>
        ) : (
          <button type="button" className={`ai-artifacts-btn${usagePage ? ' is-current' : ''}`} onClick={onOpenUsage} aria-current={usagePage ? 'page' : undefined} title="See your AI usage">
            <Gauge size={15} aria-hidden="true" />
            <span>Usage</span>
          </button>
        ))}
        {onOpenArtifacts && (
        <button
          type="button"
          className={`ai-artifacts-btn${artifactsPage ? ' is-current' : ''}`}
          onClick={onOpenArtifacts}
          aria-current={artifactsPage ? 'page' : undefined}
          title="Everything AI made or found for you, and the files you gave it"
        >
          <Layers size={15} aria-hidden="true" />
          <span>Artifacts</span>
          {artifactCount > 0 && <span className="ai-artifacts-count">{artifactCount}</span>}
        </button>
        )}
      </div>
    </div>
  );
};
