import React from 'react';
import { MarkdownBlock } from './MarkdownBlock';
import { TableBlock } from './TableBlock';
import { KpiGridBlock } from './KpiGridBlock';
import { CodeBlock } from './CodeBlock';
import { ChartBlock } from './ChartBlock';
import { ImageBlock } from './ImageBlock';
import { CanvasBlock } from './CanvasBlock';
import { ArtifactBlock } from './ArtifactBlock';
import { ActionButtonBlock } from './ActionButtonBlock';
import { CollapsibleGroupBlock } from './CollapsibleGroupBlock';
import { FtaSourcesBlock } from './FtaSourcesBlock';
import { DocumentCardsBlock } from './DocumentCardsBlock';
import { VatReviewBlock } from './VatReviewBlock';
import { Vat201Block } from './Vat201Block';
import { SalesDocumentDraftBlock } from './SalesDocumentDraftBlock';
import { CustomerDraftBlock } from './CustomerDraftBlock';
import { FinaliseDraftBlock } from './FinaliseDraftBlock';
import { MailActionBlock } from './MailActionBlock';

/**
 * BLOCK_REGISTRY — the one place a new block type gets wired up.
 */
const BLOCK_REGISTRY = {
  markdown: MarkdownBlock,
  table: TableBlock,
  kpi_grid: KpiGridBlock,
  code: CodeBlock,
  chart: ChartBlock,
  image: ImageBlock,
  canvas: CanvasBlock,
  artifact: ArtifactBlock,
  action_button: ActionButtonBlock,
  collapsible_group: CollapsibleGroupBlock,
  fta_sources: FtaSourcesBlock,
  documents: DocumentCardsBlock,
  vat_review: VatReviewBlock,
  vat_201: Vat201Block,
  sales_document_draft: SalesDocumentDraftBlock,
  customer_draft: CustomerDraftBlock,
  finalise_draft: FinaliseDraftBlock,
  mail_action: MailActionBlock,
};

/**
 * Renders raw text for a block type this build doesn't recognise yet,
 * instead of a blank gap or a crash — the safety net that makes it fine for
 * the backend to ship new block types ahead of the frontend that renders
 * them properly.
 */
function UnknownBlock({ block }) {
  console.warn(`BlockRenderer: unrecognised block type "${block.type}"`, block);
  // Never print a block's raw JSON: a block type this build does not know is data, not words for the reader.
  const fallbackText = [block.text, block.answer].find((v) => typeof v === 'string' && v.trim());
  if (!fallbackText) return null;
  return <p style={{ fontSize: 'var(--text-sm)', color: 'var(--ink-soft)' }}>{fallbackText}</p>;
}

export function BlockRenderer({ blocks, verification, onOpenCanvas, token, onPreviewFile, onAsk, figures }) {
  if (!Array.isArray(blocks) || blocks.length === 0) return null;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
      {blocks.map((block, i) => {
        const Component = BLOCK_REGISTRY[block?.type] || UnknownBlock;
        return (
          <Component
            key={i}
            block={block}
            verification={verification}
            figures={figures}
            onOpenCanvas={onOpenCanvas}
            token={token}
            onPreviewFile={onPreviewFile}
            onAsk={onAsk}
          />
        );
      })}
    </div>
  );
}

/** True once `blocks` contains something more than the universal markdown fallback. */
export function hasPortedBlocks(blocks) {
  return Array.isArray(blocks) && blocks.some((b) => b?.type && b.type !== 'markdown');
}

/** Chat card keeps narration, chart, and table; canvas/files become the action row. */
export function chatFacingBlocks(blocks) {
  if (!Array.isArray(blocks)) return blocks;
  const hasCanvas = blocks.some((b) => b?.type === 'canvas' || b?.type === 'artifact');
  if (!hasCanvas) return blocks;
  const hasTable = blocks.some((b) => b?.type === 'table');
  return blocks.filter((b) => {
    if (b?.type === 'canvas' || b?.type === 'artifact') return false;
    if (hasTable && b?.type === 'kpi_grid') return false;
    return ['markdown', 'chart', 'table', 'kpi_grid', 'collapsible_group', 'fta_sources', 'documents', 'sales_document_draft', 'customer_draft', 'finalise_draft', 'mail_action'].includes(b?.type);
  });
}
