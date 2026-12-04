import React, { useEffect, useState } from 'react';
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

// The two "working on it" marks, shown in turn while an answer is worked out.
const LOADERS = ['swap', 'orbit'];
// How long each mark shows before the other takes over: a few loops of either animation.
const LOADER_TURN_MS = 4000;
// The orbit's three rings: one with a straight axis, one leaning forward, one leaning back.
const ORBIT_TILTS = [0, 60, -60];

/**
 * The "working on it" mark beside the steps. It starts on a random one of two
 * animations and alternates between them:
 *  - swap: four alike dots in a 2x2 grid; opposite corners take turns to swap places through the middle;
 *  - orbit: three dots, each circling on its own tilted ring, like a small atom in 3D.
 */
export function ThinkingDots() {
  const [turn, setTurn] = useState(() => Math.floor(Math.random() * LOADERS.length));
  useEffect(() => {
    const id = setInterval(() => setTurn((n) => n + 1), LOADER_TURN_MS);
    return () => clearInterval(id);
  }, []);
  const kind = LOADERS[turn % LOADERS.length];
  return (
    <span className="thinking-dots" aria-hidden="true">
      {kind === 'swap' ? (
        <span key={turn} className="thinking-swap"><span /><span /><span /><span /></span>
      ) : (
        <span key={turn} className="thinking-orbit">
          {ORBIT_TILTS.map((tilt, i) => (
            <span key={tilt} className="thinking-plane"
                  style={{ '--tilt': `${tilt}deg`, '--delay': `${-0.6 * i}s` }}>
              <span className="thinking-ring"><span className="thinking-orbit-arm"><span /></span></span>
            </span>
          ))}
        </span>
      )}
    </span>
  );
}
