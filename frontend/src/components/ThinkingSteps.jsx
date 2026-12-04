import React, { useState } from 'react';
import { Check } from 'lucide-react';

// How many finished steps stay visible; older ones fold into an "N earlier steps" line.
const SHOW_DONE = 3;

/**
 * The live "thinking" trail shown while an answer is being worked out.
 * Finished steps are faint with a small check; the current step shimmers.
 * Every step keeps its index as its key, so when a new step arrives only the
 * new line animates in, and the previous one quietly turns into a finished step.
 */
export function ThinkingSteps({ steps, fallback = 'Reading your question' }) {
  const [expanded, setExpanded] = useState(false);
  const list = (steps && steps.length ? steps : [fallback])
    .filter(Boolean)
    .map((s) => String(s).replace(/(…|\.\.\.)\s*$/, '').trim());
  if (!list.length) return null;

  const last = list.length - 1;
  const hidden = expanded ? 0 : Math.max(0, last - SHOW_DONE);

  return (
    <div className="thinking-steps" role="status" aria-live="polite" aria-label={list[last]}>
      {hidden > 0 && (
        <button type="button" className="thinking-more" onClick={() => setExpanded(true)}>
          {hidden} earlier step{hidden > 1 ? 's' : ''}
        </button>
      )}
      {list.map((step, i) => {
        if (i < hidden) return null;
        const current = i === last;
        return (
          <div key={`step-${i}`} className={`thinking-step ${current ? 'is-current' : 'is-done'}`}>
            <span className="thinking-mark" aria-hidden="true">
              {current ? <span className="thinking-pulse" /> : <Check size={11} strokeWidth={2.25} />}
            </span>
            <span className={current ? 'thinking-shimmer' : undefined}>{step}</span>
          </div>
        );
      })}
    </div>
  );
}

/** Four dots that swap corners diagonally: the "working on it" mark beside the steps. */
export function ThinkingDots() {
  return (
    <span className="thinking-dots" aria-hidden="true">
      <span /><span /><span /><span />
    </span>
  );
}
