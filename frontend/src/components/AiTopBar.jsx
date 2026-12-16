import React from 'react';
import { MessageSquare, Bot, Plug, Gauge, Layers, Sparkles } from 'lucide-react';

/**
 * Top bar of the redesigned AI portal: product mark on the left, section tabs in the middle
 * (Chat, Bots, Connectors, Usage) and the Artifacts button on the right.
 * Usage opens the existing usage dialog, so it is a button and never the current page.
 */
const BOT_PAGES = ['bots', 'bot', 'new', 'builder', 'inbox'];

export const AiTopBar = ({
  page,
  onOpenChats,
  onOpenBots,
  onOpenConnectors,
  onOpenUsage,
  showUsage = true,
  botsUnread = 0,
  artifactCount = 0,
  onOpenArtifacts,
}) => {
  const active = page === 'chat' ? 'chat' : page === 'connectors' ? 'connectors' : BOT_PAGES.includes(page) ? 'bots' : '';
  const tabs = [
    { key: 'chat', label: 'Chat', icon: MessageSquare, onClick: onOpenChats },
    { key: 'bots', label: 'Bots', icon: Bot, onClick: onOpenBots, badge: botsUnread },
    { key: 'connectors', label: 'Connectors', icon: Plug, onClick: onOpenConnectors },
    ...(showUsage ? [{ key: 'usage', label: 'Usage', icon: Gauge, onClick: onOpenUsage }] : []),
  ];

  return (
    <div className="ai-topbar">
      <div className="ai-topbar-brand">
        <span className="ai-topbar-mark" aria-hidden="true"><Sparkles size={16} /></span>
        <span className="ai-topbar-brand-text">
          <span className="ai-topbar-name">AccuTax AI</span>
          <span className="ai-topbar-tag">Your finance assistant</span>
        </span>
      </div>

      <div className="ai-tabs" role="tablist" aria-label="AI Assistant sections">
        {tabs.map(({ key, label, icon: Icon, onClick, badge }) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={active === key}
            className={`ai-tab${active === key ? ' is-active' : ''}`}
            onClick={onClick}
          >
            <Icon size={15} aria-hidden="true" />
            <span>{label}</span>
            {badge > 0 && <span className="ai-tab-badge">{badge > 9 ? '9+' : badge}</span>}
          </button>
        ))}
      </div>

      <div className="ai-topbar-right">
        <button
          type="button"
          className="ai-artifacts-btn"
          onClick={onOpenArtifacts}
          disabled={!artifactCount}
          title={artifactCount ? 'Open the files and charts from this chat' : 'Nothing created in this chat yet'}
        >
          <Layers size={15} aria-hidden="true" />
          <span>Artifacts</span>
          {artifactCount > 0 && <span className="ai-artifacts-count">{artifactCount}</span>}
        </button>
      </div>
    </div>
  );
};
