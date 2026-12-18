import React from 'react';
import { BookOpen, FileText, FileSpreadsheet, FileType, BarChart3, Sheet } from 'lucide-react';
import { artifactKind } from './blocks/ReportActions';

// One colour per format, from the theme tokens (teal family for the default).
const LOOK = {
  pdf: { Icon: FileText, tone: 'danger' },
  xlsx: { Icon: FileSpreadsheet, tone: 'ok' },
  csv: { Icon: Sheet, tone: 'ok' },
  docx: { Icon: FileType, tone: 'info' },
  md: { Icon: FileText, tone: 'info' },
  chart: { Icon: BarChart3, tone: 'accent' },
};

/** Every report or chart the answers in this chat produced, newest last. */
export function sessionReports(conversation) {
  const out = [];
  (conversation || []).forEach((msg, i) => {
    if (msg?.role !== 'assistant' || msg.isStreaming) return;
    const blocks = msg.responseData?.blocks;
    if (!Array.isArray(blocks)) return;
    const canvas = blocks.find((b) => b.type === 'canvas');
    const artifacts = blocks.filter((b) => b.type === 'artifact');
    if (!canvas && !artifacts.length) return;
    const first = artifacts.find((a) => artifactKind(a) === 'pdf') || artifacts[0];
    const kind = first ? artifactKind(first) : 'chart';
    out.push({
      key: `${i}:${canvas?.spec?.generated_at || first?.id || ''}`,
      title: canvas?.spec?.title || first?.title || first?.filename || 'Report',
      kind: LOOK[kind] ? kind : 'chart',
      spec: canvas?.spec || null,
      artifact: first || null,
      artifacts,
    });
  });
  return out;
}

/**
 * Thin strip on the right of the chat, the one switch for the right-hand panel: "Books at a glance" on top, then
 * one icon per report made in this chat. Each icon shows its panel, or hides it when it is already showing.
 */
export const ReportRail = ({ reports, activeKey, glanceOpen = false, onToggleGlance, onOpen, onClose }) => (
  <aside className="report-rail" aria-label="Side panel">
    <button type="button" className={`report-rail-btn${glanceOpen ? ' is-on' : ''}`} onClick={onToggleGlance}
      aria-pressed={glanceOpen} aria-label={glanceOpen ? 'Hide books at a glance' : 'Show books at a glance'}
      title={glanceOpen ? 'Hide books at a glance' : 'Books at a glance'}>
      <BookOpen size={16} aria-hidden="true" />
    </button>
    {reports.length > 0 && (
      <>
        <span className="report-rail-sep" aria-hidden="true" />
        {reports.map((r) => {
          const { Icon, tone } = LOOK[r.kind];
          return (
            <button key={r.key} type="button" className={`report-rail-item tone-${tone}${r.key === activeKey ? ' is-active' : ''}`}
              onClick={() => (r.key === activeKey ? onClose() : onOpen(r))} aria-pressed={r.key === activeKey}
              aria-label={r.key === activeKey ? `Close ${r.title}` : `Open ${r.title}`} title={r.title}>
              <Icon size={14} aria-hidden="true" />
            </button>
          );
        })}
      </>
    )}
  </aside>
);
