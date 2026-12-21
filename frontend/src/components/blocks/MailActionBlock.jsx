import React, { useEffect, useState } from 'react';
import { AlertTriangle, Archive, Check, Download, ExternalLink, FileArchive, FolderUp, Loader2, Mail, X } from 'lucide-react';
import { discardDraft, fetchDraft, saveDraft } from '../../services/salesDrafts';
import { safeHref } from '../../services/safeUrl';

/**
 * MailActionBlock — a Gmail or Outlook action the assistant prepared (backend gmail/actions.py, outlook/actions.py):
 * a draft or reply, a change to emails (labels or categories, folders, archive, read), or a ZIP of attachments.
 * Nothing changes in the mailbox until the person clicks the button; the server then runs it once, as them. A draft
 * is only saved to Drafts, never sent. view.provider is 'outlook' for Outlook; absent means Gmail.
 */
const labelsFor = (M, S) => ({
  save: { title: `Save to ${S}`, button: `Save to ${S}`, busy: 'Saving…', done: `Saved to ${S}`, icon: FolderUp },
  draft: { title: `${M} draft`, button: `Save to ${M} Drafts`, busy: 'Saving…', done: 'Saved to Drafts', icon: Mail },
  organize: { title: 'Change emails', button: `Apply in ${M}`, busy: 'Applying…', done: 'Applied', icon: Archive },
  export: { title: 'ZIP of attachments', button: 'Download ZIP', busy: 'Preparing…', done: 'Downloaded', icon: FileArchive },
});

function size(bytes) {
  const n = Number(bytes) || 0;
  if (n >= 1048576) return `${(n / 1048576).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(n / 1024))} KB`;
}

async function downloadZip(path, token) {
  const res = await fetch(path, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.detail || 'The ZIP could not be downloaded.');
  }
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = 'mail-attachments.zip';
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

export function MailActionBlock({ block, token }) {
  const [card, setCard] = useState(block);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let live = true;
    if (!block?.action_id) return undefined;
    fetchDraft(block.action_id, token)
      .then((data) => { if (live && data?.block) setCard(data.block); })
      .catch((e) => { if (live && e.status === 404) setCard((c) => ({ ...c, status: 'expired' })); });
    return () => { live = false; };
  }, [block?.action_id, token]);

  if (!card?.view) return null;
  const v = card.view;
  const M = v.provider === 'outlook' ? 'Outlook' : 'Gmail';
  const LABELS = labelsFor(M, v.store_label || 'your files');
  const kind = LABELS[v.kind] ? v.kind : 'draft';
  const L = LABELS[kind];
  const Icon = L.icon;
  const status = card.status || 'pending';
  const open = status === 'pending';
  const result = card.result || {};
  const lastError = card.error?.message;
  const badge = { confirming: L.busy, done: L.done, failed: 'Not done', discarded: 'Withdrawn', expired: 'Expired' }[status];

  const run = async (fn) => {
    setBusy(true);
    setError('');
    try {
      const data = await fn();
      if (data?.block) setCard(data.block);
      // One click for a ZIP: the server builds it on confirm, then it downloads straight away.
      const path = data?.block?.status === 'done' && data.block.view?.kind === 'export' && data.block.result?.download_path;
      if (path) await downloadZip(path, token);
    } catch (e) {
      setError(e.message);
      if (e.status === 409 || e.status === 410) fetchDraft(card.action_id, token).then((d) => d?.block && setCard(d.block)).catch(() => {});
    } finally {
      setBusy(false);
    }
  };

  const zipLive = kind === 'export' && status === 'done' && result.download_path
    && (!result.download_until || result.download_until * 1000 > Date.now());

  return (
    <section className={`sd-card sd-status-${status}`} aria-label={L.title}>
      <header className="sd-head">
        <h3 className="sd-title"><Icon size={15} aria-hidden="true" />{kind === 'draft' && v.reply ? `${M} reply (draft)` : L.title}</h3>
        {badge && <span className={`sd-badge sd-badge-${status}`}>{status === 'done' && <Check size={12} aria-hidden="true" />}{badge}</span>}
      </header>

      {kind === 'draft' && (
        <>
          <dl className="sd-meta">
            <div><dt>To</dt><dd>{(v.to || []).join(', ')}</dd></div>
            {(v.cc || []).length > 0 && <div><dt>Cc</dt><dd>{v.cc.join(', ')}</dd></div>}
            <div><dt>Subject</dt><dd>{v.subject}</dd></div>
          </dl>
          <p className="sd-notes mail-body">{v.body}</p>
        </>
      )}

      {kind === 'save' && (
        <dl className="sd-meta">
          <div><dt>File</dt><dd>{v.file_name} ({size(v.size_bytes)})</dd></div>
          <div><dt>Folder</dt><dd>{v.folder}</dd></div>
        </dl>
      )}

      {kind === 'organize' && (
        <>
          {v.query && <p className="sd-faint">{M} search: <code>{v.query}</code></p>}
          <ul className="mail-changes">{(v.changes || []).map((c, i) => <li key={i}>{c}</li>)}</ul>
          <table className="sd-lines">
            <thead><tr><th>Date</th><th>From</th><th>Subject</th></tr></thead>
            <tbody>
              {(v.emails || []).slice(0, 10).map((e) => (
                <tr key={e.message_id}><td>{e.date}</td><td>{e.from}</td><td>{e.subject}</td></tr>
              ))}
            </tbody>
          </table>
          {(v.emails || []).length > 10 && <p className="sd-faint">and {v.emails.length - 10} more</p>}
        </>
      )}

      {kind === 'export' && (
        <>
          <p className="sd-sub">{(v.files || []).length} file(s) from {v.emails} email(s), about {size(v.total_bytes)}</p>
          {v.query && <p className="sd-faint">{M} search: <code>{v.query}</code>{(v.extensions || []).length > 0 && <> · only {v.extensions.join(', ')}</>}</p>}
          <table className="sd-lines">
            <thead><tr><th>File</th><th className="sd-num">Size</th></tr></thead>
            <tbody>
              {(v.files || []).slice(0, 10).map((f) => (
                <tr key={f.name}><td>{f.name}</td><td className="sd-num">{size(f.size_bytes)}</td></tr>
              ))}
            </tbody>
          </table>
          {(v.files || []).length > 10 && <p className="sd-faint">and {v.files.length - 10} more</p>}
        </>
      )}

      {open && (v.warnings || []).map((w, i) => (
        <p key={i} className="sd-warning"><AlertTriangle size={14} aria-hidden="true" />{w}</p>
      ))}
      {(error || (lastError && status !== 'done')) && <p className="sd-error" role="alert">{error || lastError}</p>}

      {open && (
        <div className="report-actions sd-actions">
          <button type="button" className="report-action sd-primary" disabled={busy}
            onClick={() => run(() => saveDraft(card.action_id, card.version, token))}>
            {busy ? <Loader2 size={14} className="spin" aria-hidden="true" /> : <Check size={14} aria-hidden="true" />}
            {L.button}
          </button>
          <button type="button" className="report-action" disabled={busy}
            onClick={() => run(() => discardDraft(card.action_id, token))}>
            <X size={14} aria-hidden="true" />Discard
          </button>
        </div>
      )}

      {kind !== 'export' && status === 'done' && result.open_url && (
        <div className="report-actions sd-actions">
          <a className="report-action" href={safeHref(result.open_url)} target="_blank" rel="noreferrer">
            <ExternalLink size={14} aria-hidden="true" />{kind === 'save' ? `Open in ${v.store_label}` : kind === 'draft' ? `Open ${M} Drafts` : `Open in ${M}`}
          </a>
        </div>
      )}
      {zipLive && (
        <div className="report-actions sd-actions">
          <button type="button" className="report-action sd-primary" disabled={busy}
            onClick={() => { setError(''); downloadZip(result.download_path, token).catch((e) => setError(e.message)); }}>
            <Download size={14} aria-hidden="true" />Download again
          </button>
        </div>
      )}
      {kind === 'export' && status === 'done' && !zipLive && <p className="sd-faint sd-foot">The download link expired. Ask again for a new ZIP.</p>}
      {open && (
        <p className="sd-faint sd-foot">
          {kind === 'save' ? 'A new file is added. Nothing is replaced or deleted.'
            : kind === 'draft' ? `Nothing is sent. The draft waits in ${M} Drafts until you send it yourself.`
            : kind === 'organize' ? `Nothing changes in ${M} until you click Apply.`
              : 'Click Download ZIP to get the files. You can download it again for one hour.'}
        </p>
      )}
    </section>
  );
}
