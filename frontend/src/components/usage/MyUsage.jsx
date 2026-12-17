import React, { useEffect, useMemo, useState } from 'react';
import { fetchMyUsage } from '../../services/api';
import {
  Bar, ErrorBox, IconBulb, IconInfo, Loading, Pill, Stat, longDate, modelsLabel,
  num, questions, RESULT, sizeOf, timeUntil, toneOfState, whenLabel, notOk, KIND,
} from './ui';

// "My usage": every role's own page. Today against the daily limit, how full the organizations' monthly AI is, this
// month's questions, and the newest questions with their size. No question text: the usage tables never keep it.

const scopeLabel = (ids, orgNames) => {
  if (!ids?.length) return '—';
  if (ids.length === 1) return orgNames[ids[0]] || `Organization ${ids[0]}`;
  const all = Object.keys(orgNames).length;
  return ids.length === all && all > 1 ? `All ${all} organizations` : `${ids.length} organizations`;
};

// The design's three cards: Today (against the daily limit), This week and This month (against the allowance).
const PeriodCard = ({ label, percent, tone, big, sub, foot }) => (
  <div className={`uz-card uz-period${tone === 'bad' ? ' is-bad' : ''}`}>
    <h3 className="uz-period-label">{label}</h3>
    <div className="uz-period-big">{big}</div>
    {percent != null && <Bar pct={percent} tone={tone} label={`${Math.round(percent)}% used`} />}
    <p className="uz-period-foot">{percent == null && sub ? sub : foot}</p>
  </div>
);

const Summary = ({ b, typical, week }) => {
  const cap = b.daily_cap;
  const used = Number(b.used_today || 0);
  const dayPct = b.disabled ? null : cap ? Math.min(100, (100 * used) / cap) : null;
  const dayTone = b.disabled || (cap && used >= cap) ? 'bad' : dayPct != null && dayPct >= 80 ? 'warn' : 'good';
  const weekCredits = Number(week?.credits || 0);
  const weekPct = cap ? Math.min(100, (100 * weekCredits) / (cap * 7)) : null;
  const monthTone = toneOfState(b.state);
  return (
    <div className="uz-periods">
      <PeriodCard
        label="Today"
        tone={dayTone}
        percent={dayPct}
        big={b.disabled ? 'Off' : dayPct != null ? `${Math.round(dayPct)}%` : num(questions(used, typical))}
        sub={b.disabled ? 'AI is turned off for you here' : `questions so far today · no daily limit`}
        foot={`Resets ${timeUntil(b.day_resets_at) ? `in ${timeUntil(b.day_resets_at)}` : 'at midnight'}`}
      />
      <PeriodCard
        label="This week"
        tone={weekPct != null && weekPct >= 80 ? 'warn' : 'good'}
        percent={weekPct}
        big={weekPct != null ? `${Math.round(weekPct)}%` : num(questions(weekCredits, typical))}
        sub="questions this week"
        foot={week?.resets_at ? `Resets ${new Date(week.resets_at).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })}` : ''}
      />
      <PeriodCard
        label="This month"
        tone={monthTone}
        percent={b.percent}
        big={b.percent == null ? 'No limit' : `${b.percent}%`}
        sub="Shared by everyone in your organizations"
        foot={`Resets ${longDate(b.resets_at)}`}
      />
    </div>
  );
};

// The last 30 days, one bar a day: the share of the daily limit when there is one, else questions.
const History = ({ daily, cap, typical }) => {
  const days = daily || [];
  const byCap = !!cap;
  const value = (d) => (byCap ? (100 * d.credits) / cap : questions(d.credits, typical) || (d.credits ? 1 : 0));
  const values = days.map(value);
  const max = byCap ? Math.max(100, ...values) : Math.max(4, ...values);
  const ticks = byCap ? [0, 25, 50, 75, 100].filter((t) => t <= max) : [0, Math.ceil(max / 2), max];
  const last = days.length - 1;
  return (
    <section className="uz-card uz-history" aria-labelledby="uz-hist">
      <div>
        <h3 id="uz-hist" className="uz-h">Last 30 days</h3>
        <p className="uz-muted uz-small" style={{ margin: '2px 0 0' }}>
          {byCap ? 'How much of your daily allowance you used each day.' : 'Questions per day. A long question counts as several, the same way as in the cards above.'}
        </p>
      </div>
      <div className="uz-chart">
        <div className="uz-chart-axis" aria-hidden="true">
          {[...ticks].reverse().map((t) => <span key={t} style={{ bottom: `${(100 * t) / max}%` }}>{byCap ? `${t}%` : t}</span>)}
        </div>
        <div className="uz-chart-plot" role="img" aria-label="Daily use over the last 30 days">
          {ticks.map((t) => <i key={t} className="uz-chart-line" style={{ bottom: `${(100 * t) / max}%` }} />)}
          {days.map((d, i) => {
            const v = values[i];
            const date = new Date(`${d.day}T00:00:00`);
            const tip = `${date.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })}: ${
              d.credits ? (byCap ? `${Math.round(v)}% of the daily limit` : `${num(v)} questions`) + ` · ${num(d.credits, 1)} credits` : 'no use'}`;
            return (
              <div key={d.day} className="uz-chart-col" title={tip}>
                {v > 0 && (
                  <span className={`uz-chart-bar${i === last ? ' is-today' : ''}${byCap && v >= 100 ? ' is-full' : ''}`}
                    style={{ height: `${Math.max(1.5, (100 * v) / max)}%` }} />
                )}
              </div>
            );
          })}
        </div>
        <div className="uz-chart-x" aria-hidden="true">
          {days.map((d, i) => (
            <span key={d.day}>{i % 5 === 0 || i === last
              ? new Date(`${d.day}T00:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) : ''}</span>
          ))}
        </div>
      </div>
    </section>
  );
};

export const MyUsage = ({ token, orgNames = {} }) => {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [org, setOrg] = useState('all');
  const [shown, setShown] = useState(8);
  useEffect(() => { fetchMyUsage(token).then(setData).catch((e) => setError(e.message)); }, [token]);

  const events = data?.events || [];
  const typical = data?.typical_question_credits || 20;
  const orgsSeen = useMemo(() => [...new Set(events.flatMap((e) => (e.organization_ids?.length === 1 ? e.organization_ids : [])))], [events]);
  const filtered = org === 'all' ? events : events.filter((e) => e.organization_ids?.length === 1 && String(e.organization_ids[0]) === org);
  // What a question over several organizations costs next to one inside a single organization.
  const ratio = useMemo(() => {
    const avg = (list) => (list.length ? list.reduce((a, e) => a + e.credits, 0) / list.length : 0);
    const q = events.filter((e) => e.kind === 'agent_answer' && e.status === 'ok' && e.mode === 'full');
    const one = avg(q.filter((e) => e.organization_ids?.length === 1));
    const many = avg(q.filter((e) => e.organization_ids?.length > 1));
    return one && many ? many / one : null;
  }, [events]);

  if (error) return <ErrorBox message={error} />;
  if (!data) return <Loading />;
  const t = data.totals;
  const questionsAsked = events.filter((e) => e.kind === 'agent_answer').length;
  return (
    <div className="uz-stack">
      {data.internal && (
        <div className="uz-callout"><IconInfo /><span>Your AI use is Accutax's own and has no limit. It is still listed below.</span></div>
      )}
      {data.buckets.map((b) => (
        <section key={b.owner_user_id} aria-label="Allowance" className="uz-stack" style={{ gap: 10 }}>
          {data.buckets.length > 1 && (
            <h3 className="uz-h-sm">{b.you_own_it ? 'Your organizations' : `Organizations of ${b.owner_email || `owner ${b.owner_user_id}`}`}</h3>
          )}
          <Summary b={b} typical={typical} week={data.week} />
          {b.disabled && (
            <div className="uz-callout"><IconInfo /><span>The account owner has turned AI off for you in these organizations. Ask them to switch it back on.</span></div>
          )}
          {!b.disabled && b.daily_cap != null && !b.you_own_it && b.owner_email && Number(b.used_today || 0) >= b.daily_cap && (
            <div className="uz-callout"><IconInfo /><span>You reached today's limit.{' '}
              <a href={`mailto:${b.owner_email}?subject=${encodeURIComponent('More AI for today, please')}`}>Ask the owner for more</a>.</span></div>
          )}
        </section>
      ))}
      {!!data.daily?.length && <History daily={data.daily} cap={data.buckets.find((x) => x.daily_cap)?.daily_cap || null} typical={typical} />}

      <details className="uz-details">
        <summary><IconInfo />What happens when a limit is reached?</summary>
        <div className="uz-details-body">
          <p style={{ margin: 0 }}><b>Your daily limit:</b> the assistant pauses for you until midnight. Others on your team are not affected.</p>
          <p style={{ margin: 0 }}><b>The organization allowance:</b> answers come from a lighter, faster model for a short while, then pause for everyone until it renews.</p>
          <p style={{ margin: 0 }}><b>A question that is stopped by a limit</b> is never sent to the AI and costs nothing.</p>
        </div>
      </details>

      <section aria-labelledby="uz-month" className="uz-stack" style={{ gap: 14 }}>
        <div className="uz-section-head">
          <h3 id="uz-month" className="uz-h">This month</h3>
          <span className="uz-muted uz-small">{data.buckets[0] ? `Renews ${longDate(data.buckets[0].resets_at)}` : ''}</span>
        </div>
        <div className="uz-grid" style={{ '--min': '170px' }}>
          <Stat label="Questions asked" value={num(questionsAsked)} sub={t.events > questionsAsked ? `+ ${t.events - questionsAsked} file reads` : null} />
          <Stat label="Answered by the lighter model" value={num(t.lite_events)} />
          <Stat label="Not fully answered" value={num(t.not_ok)} tone={t.not_ok ? 'warn' : ''} sub="timed out, failed or partial" />
          <Stat label="Credits used" value={num(t.credits, 1)} sub={`≈ ${num(questions(t.credits, typical))} typical questions`} />
        </div>
        {ratio && ratio > 1.4 && (
          <div className="uz-callout">
            <IconBulb />
            <span><b>Tip:</b> your questions across several organizations cost about {ratio.toFixed(1)}× more than one asked
              inside a single organization. Pick one organization first to stretch your daily limit.</span>
          </div>
        )}
      </section>

      <section aria-labelledby="uz-recent" className="uz-stack" style={{ gap: 14 }}>
        <div className="uz-section-head" style={{ alignItems: 'center' }}>
          <h3 id="uz-recent" className="uz-h">Recent questions</h3>
          {orgsSeen.length > 1 && (
            <label className="uz-small uz-muted" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>Show
              <select className="uz-select" style={{ width: 'auto' }} value={org} onChange={(e) => { setOrg(e.target.value); setShown(8); }}>
                <option value="all">All organizations</option>
                {orgsSeen.map((o) => <option key={o} value={String(o)}>{orgNames[o] || `Organization ${o}`}</option>)}
              </select>
            </label>
          )}
        </div>
        <div className="uz-card is-flush">
          {filtered.length ? (
            <div className="uz-table-wrap">
              <table className="uz-table" style={{ minWidth: 640 }}>
                <thead><tr><th>Asked in</th><th>When</th><th>Model</th><th className="is-right">Size</th></tr></thead>
                <tbody>
                  {filtered.slice(0, shown).map((e) => {
                    const size = sizeOf(e.credits, typical);
                    return (
                      <tr key={e.id}>
                        <td>
                          <div>{scopeLabel(e.organization_ids, orgNames)}</div>
                          <div className="uz-muted uz-small">{KIND[e.kind] || e.kind}
                            {notOk(e.status) && <span style={{ color: 'var(--danger-ink)' }}> · {(RESULT[e.status] || {}).label || e.status}</span>}
                          </div>
                        </td>
                        <td className="uz-muted" style={{ whiteSpace: 'nowrap' }}>{whenLabel(e.at)}</td>
                        <td>{modelsLabel(e)}{e.mode === 'lite' && <span className="uz-muted"> · lite</span>}</td>
                        <td className="is-right"><Pill tone={size.tone}>{size.label}</Pill></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : <div className="uz-empty">No questions this month yet.</div>}
          {filtered.length > shown && (
            <div className="uz-table-foot">
              <button type="button" className="uz-btn is-ghost is-wide" onClick={() => setShown(filtered.length)}>
                Show all {filtered.length} {filtered.length >= 50 ? 'newest ' : ''}questions
              </button>
            </div>
          )}
        </div>
      </section>

      <details className="uz-plain-details" style={{ borderTop: '1px solid var(--border)', paddingTop: 6 }}>
        <summary>Technical details (tokens and credits)</summary>
        <div className="uz-grid uz-mono" style={{ '--min': '190px', paddingTop: 8, fontSize: 13 }}>
          <div><div className="uz-muted uz-small">Tokens in / out</div>{num(t.input_tokens)} / {num(t.output_tokens)}</div>
          <div><div className="uz-muted uz-small">Cached tokens</div>{num(t.cached_tokens)}</div>
          <div><div className="uz-muted uz-small">Credits used</div>{num(t.credits, 1)} (${num(t.cost_usd, 4)})</div>
          <div><div className="uz-muted uz-small">1 question ≈</div>{typical} credits</div>
        </div>
      </details>
    </div>
  );
};
