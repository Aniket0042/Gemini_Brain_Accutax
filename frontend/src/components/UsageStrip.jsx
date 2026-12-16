import React from 'react';
import { worstOwner, shortDate } from './UsageMeter';

/** Row under the top bar: this month's AI use from real usage data, with a way into the details. */
export const UsageStrip = ({ usage, onOpen }) => {
  if (!usage || usage.enforce === 'off' || usage.enforce === 'log') return null;
  const owner = worstOwner(usage);
  if (!owner) return null;
  const pct = owner.percent;
  const width = pct == null ? 0 : Math.min(100, pct);
  const state = owner.state === 'blocked' ? 'blocked' : owner.state === 'warn' || owner.state === 'lite' ? 'warn' : 'ok';
  const renews = shortDate(owner.resets_at);

  return (
    <div className="ai-usage-strip">
      <span className="ai-usage-label">AI this month</span>
      {usage.internal ? (
        <span className="ai-usage-text">Accutax internal, not limited</span>
      ) : (
        <>
          <span className="ai-usage-text">{pct == null ? 'No limit set' : `${pct}% used`}{renews ? ` · renews ${renews}` : ''}</span>
          {pct != null && (
            <span className="ai-usage-track" role="img" aria-label={`${pct}% of this month's AI used`}>
              <span className={`ai-usage-fill is-${state}`} style={{ width: `${width}%` }} />
            </span>
          )}
        </>
      )}
      <button type="button" className="ai-usage-btn" onClick={onOpen}>Usage details</button>
    </div>
  );
};
