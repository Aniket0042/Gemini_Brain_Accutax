import React, { useCallback, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  X, ArrowLeft, Loader2, Unplug, ExternalLink, ShieldCheck, Check, Settings2,
} from 'lucide-react';
import { GmailIcon, OutlookIcon, SharePointIcon, DriveIcon } from './MailIcons';
import {
  fetchGmailStatus, startGmailConnect, disconnectGmail, completeGmailConnect,
  fetchOutlookStatus, startOutlookConnect, disconnectOutlook, completeOutlookConnect,
  fetchFileStatus, startFileConnect, disconnectFiles, completeFileConnect,
} from '../services/api';
import './connectors.css';

// One connectors screen for all four stores (Gmail, Outlook, SharePoint / OneDrive, Google Drive): a searchable
// list, and a detail page per connector with the connect flow. The calls are the same ones the old two popups made:
// status / start / complete / disconnect per provider. Nothing on the server changed.
export const CONNECTORS = {
  gmail: {
    name: 'Gmail', company: 'Google', category: 'Email', Logo: GmailIcon, group: 'mail',
    tagline: 'Find bills and statements in your inbox, and prepare drafts',
    about: 'Connect Gmail so the assistant can search your mail, read messages and their attachments, and check bills or statements against your books.',
    tries: ['Which bills came in by email this week?', 'Read the DEWA bill and tell me if it is in the books'],
    can: 'Search and read mail and attachments. With the extra permission it also prepares drafts, applies labels, archives and zips receipts: each waits for your click on a card.',
    never: 'It never sends or deletes mail.',
    labels: 'labels',
    writeLabel: 'Create drafts and labels',
    status: fetchGmailStatus, start: startGmailConnect, disconnect: disconnectGmail, complete: completeGmailConnect,
    callback: 'http://localhost:3535/api/v1/gmail/callback?state=…&code=…',
  },
  outlook: {
    name: 'Outlook', company: 'Microsoft', category: 'Email', Logo: OutlookIcon, group: 'mail',
    tagline: 'Find bills and statements in your Microsoft mailbox, and prepare drafts',
    about: 'Connect Outlook so the assistant can search your mail, read messages and their attachments, and check bills or statements against your books.',
    tries: ['Find the supplier statement from Falcon in my email', 'Which invoices arrived this month?'],
    can: 'Search and read mail and attachments. With the extra permission it also prepares drafts, applies categories, moves mail and zips receipts: each waits for your click on a card.',
    never: 'It never sends or deletes mail.',
    labels: 'categories, folders',
    writeLabel: 'Create drafts and sort mail',
    status: fetchOutlookStatus, start: startOutlookConnect, disconnect: disconnectOutlook, complete: completeOutlookConnect,
    callback: 'http://localhost:3535/api/v1/outlook/callback?code=…&state=…',
  },
  sharepoint: {
    name: 'SharePoint / OneDrive', company: 'Microsoft', category: 'Files & documents', Logo: SharePointIcon, group: 'files',
    tagline: 'Search, read and check files in SharePoint sites and OneDrive',
    about: 'Connect SharePoint and OneDrive so the assistant can find contracts, bills and statements, read them, and compare them with the books.',
    tries: ['Find the Desert Line contract in SharePoint', 'Read the November statement and compare it with the bills'],
    can: 'Search, list and read files. It can check a folder of bills against the books, reconcile a supplier statement, prepare a draft bill, and save a report to a folder named Accutax AI Reports: each waits for your click.',
    never: 'It never moves, shares or deletes your files.',
    note: 'Needs a work or school Microsoft account. Your administrator may have to approve file access once.',
    status: (t) => fetchFileStatus('sharepoint', t), start: (r, t) => startFileConnect('sharepoint', r, t),
    disconnect: (t) => disconnectFiles('sharepoint', t), complete: (p, t) => completeFileConnect('sharepoint', p, t),
    callback: 'http://localhost:3535/api/v1/sharepoint/callback?code=…&state=…',
  },
  gdrive: {
    name: 'Google Drive', company: 'Google', category: 'Files & documents', Logo: DriveIcon, group: 'files',
    tagline: 'Search, read and check files in Google Drive',
    about: 'Connect Google Drive so the assistant can find invoices and statements, read them, and compare them with the books.',
    tries: ['Find the Falcon invoice in Drive', 'Check the bills in my Drive folder Bills against the books'],
    can: 'Search and read files. Google Docs, Sheets and Slides are read as PDF or Excel. It can check bills, reconcile a statement, prepare a draft bill, and save a report to a folder named Accutax AI Reports: each waits for your click.',
    never: 'It never moves, shares or deletes your files.',
    status: (t) => fetchFileStatus('gdrive', t), start: (r, t) => startFileConnect('gdrive', r, t),
    disconnect: (t) => disconnectFiles('gdrive', t), complete: (p, t) => completeFileConnect('gdrive', p, t),
    callback: 'http://localhost:3535/api/v1/gdrive/callback?state=…&code=…',
  },
};

// What the Connect dialog's first step lists. Read rows are needed to use the connector, so they stay on. The mail
// write row is a real switch: off asks Google or Microsoft for read-only access (POST /connect {write:false}).
const PERMS = {
  mail: (C) => [
    { key: 'search', label: 'Search emails', hint: 'Find messages by sender, subject or date', kind: 'Read' },
    { key: 'read', label: 'Read messages and attachments', hint: 'Open invoices, bills and receipts you received', kind: 'Read' },
    { key: 'write', label: C.writeLabel, hint: 'Write a draft for you to review. Nothing is sent', kind: 'Write', optional: true },
  ],
  files: () => [
    { key: 'search', label: 'Search files', hint: 'Find files by name or what is in them', kind: 'Read' },
    { key: 'read', label: 'Read files', hint: 'Open statements, contracts and spreadsheets', kind: 'Read' },
    { key: 'save', label: 'Save reports', hint: 'Into a folder named Accutax AI Reports, only when you click', kind: 'Write' },
  ],
};
const STEPS = ['Access', 'Account', 'Done'];

// `statuses`: { gmail, outlook, sharepoint, gdrive } each { available, connected, ... } held by the page.
// `onChange(key, status)` reports a fresh status. `open` is the connector to show first (after a sign-in
// returned), or '' for the list. `notice` is the sign-in result text for that connector.
export const ConnectorsModal = ({ onClose, token = '', statuses = {}, onChange, open = '', notice = '', asPage = false }) => {
  // Manage dialog for a connected connector (opening one from elsewhere lands here too).
  const [manage, setManage] = useState(open && CONNECTORS[open] && !notice ? open : '');
  // The Connect dialog: { id, step }. A sign-in that came back reopens it on Done (or on Account with the error).
  const [dialog, setDialog] = useState(() => (open && CONNECTORS[open] && notice ? { id: open, step: 2, back: true } : null));

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape' || dialog || manage) return;
      if (!asPage) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, asPage, dialog, manage]);

  const visible = Object.entries(CONNECTORS).filter(([key]) => statuses[key]?.available !== false);
  const connectedCount = visible.filter(([k]) => statuses[k]?.connected).length;

  return (
    <div className={asPage ? 'cx-page' : 'modal-overlay'} onClick={asPage ? undefined : onClose}>
      <div className={asPage ? 'cx-panel page' : 'cx-panel'} role={asPage ? undefined : 'dialog'} aria-modal={asPage ? undefined : 'true'}
        aria-label="Connectors" onClick={(e) => e.stopPropagation()}>
        {asPage
          ? <button type="button" className="cx-back cx-pageback" onClick={onClose}><ArrowLeft size={15} /> Back to chat</button>
          : <button className="icon-btn cx-close" onClick={onClose} aria-label="Close"><X size={16} /></button>}
        {(
          <>
            <div className="cx-head">
              <h2 className="cx-title">Connectors</h2>
              <p className="cx-sub">
                Let the assistant look through your email and files when you ask · {connectedCount} of {visible.length} connected
              </p>
            </div>
            {visible.length === 0 ? (
              <p className="cx-empty">No connectors are set up on this server.</p>
            ) : (
              <ul className="cx-grid">
                {visible.map(([key, c]) => {
                  const st = statuses[key] || {};
                  return (
                    <li key={key} className="cx-tile">
                      <div className="cx-tile-top">
                        <span className="cx-logo"><c.Logo size={24} /></span>
                        <span className="cx-text">
                          <span className="cx-name">{c.name}</span>
                          <span className="cx-line">{c.tagline}</span>
                        </span>
                      </div>
                      <div className="cx-tile-foot">
                        <span className={`cx-status${st.connected ? ' ok' : ''}`}>
                          <span className="cx-dot" />{st.connected ? `Connected${st.email ? ` · ${st.email}` : ''}` : 'Not connected'}
                        </span>
                        {st.connected ? (
                          <button type="button" className="cx-btn ghost sm" onClick={() => setManage(key)}><Settings2 size={14} /> Manage</button>
                        ) : (
                          <button type="button" className="cx-btn sm" onClick={() => setDialog({ id: key, step: 0 })}>Connect</button>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
            <p className="cx-foot"><ShieldCheck size={13} /> The assistant only looks things up when you ask. Anything that writes waits for your click. Disconnect at any time.</p>
          </>
        )}
      </div>
      {dialog && (
        <ConnectDialog
          id={dialog.id} first={dialog.step} returned={dialog.back} token={token} status={statuses[dialog.id]}
          notice={dialog.back ? notice : ''} onChange={onChange}
          onClose={() => setDialog(null)} onManage={() => { setManage(dialog.id); setDialog(null); }}
        />
      )}
      {manage && (
        <ManageDialog id={manage} token={token} status={statuses[manage]} onChange={onChange} onClose={() => setManage('')} />
      )}
    </div>
  );
};

/** The permission rows. A row the connector cannot work without is marked "Always on" (no switch); the mail write
 *  row is a switch. */
const PermList = ({ perms, write, onWrite, name }) => (
  <ul className="cxd-perms">
    {perms.map((p) => (
      <li key={p.key}>
        <span className="cxd-perm">
          <span className="cxd-perm-name">{p.label} <span className={`cxd-tag${p.kind === 'Write' ? ' is-write' : ''}`}>{p.kind}</span></span>
          <span className="cxd-perm-hint">{p.hint}</span>
        </span>
        {p.optional ? (
          <button type="button" role="switch" aria-checked={write} aria-label={p.label}
            className={`cxd-switch${write ? ' is-on' : ''}`} onClick={() => onWrite(!write)}>
            <span />
          </button>
        ) : (
          <span className="cxd-always" role="img"
            aria-label={p.kind === 'Read' ? `Included: needed to use ${name}` : 'Included with the sign-in. Each save waits for your click'}
            title={p.kind === 'Read' ? `Included: needed to use ${name}` : 'Included with the sign-in. Each save waits for your click'}>
            <Check size={18} strokeWidth={2.5} aria-hidden="true" />
          </span>
        )}
      </li>
    ))}
  </ul>
);

const fmtDate = (v) => {
  // The server sends seconds since 1970 (or an ISO date).
  const n = typeof v === 'number' || /^\d+(\.\d+)?$/.test(String(v || '')) ? Number(v) : null;
  const d = v ? new Date(n != null ? (n < 1e12 ? n * 1000 : n) : v) : null;
  return d && !Number.isNaN(d.getTime()) ? d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '';
};

/** Manage a connected connector: what it may do, change the mail write permission (a new sign-in), disconnect. */
const ManageDialog = ({ id, token, status: given, onChange, onClose }) => {
  const C = CONNECTORS[id];
  const [status, setStatus] = useState(given || null);
  const [write, setWrite] = useState(!!given?.actions);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [manageUrl, setManageUrl] = useState('');
  const [started, setStarted] = useState(false);
  const [pasted, setPasted] = useState('');

  const load = useCallback(async () => {
    const s = await C.status(token);
    setStatus(s);
    setWrite(!!s?.actions);
    if (onChange) onChange(id, s);
    return s;
  }, [C, token, onChange, id]);
  useEffect(() => { load().catch((e) => setError(e.message)); }, [load]);
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const mail = id === 'gmail' || id === 'outlook';
  const perms = PERMS[C.group](C).filter((p) => !p.optional || (mail && status?.actions_available));
  const changed = mail && status?.connected && status?.actions_available && write !== !!status?.actions;
  const sameOrigin = !status?.connect_origin || status.direct || status.connect_origin === window.location.origin;
  const run = async (what, fn) => {
    setBusy(what);
    setError('');
    try { await fn(); } catch (e) { setError(e.message); }
    setBusy('');
  };
  const reconnect = () => run('signin', async () => {
    const url = await C.start('/', token, write);
    if (sameOrigin) { window.location.assign(url); return; }
    window.open(url, '_blank', 'noopener');
    setStarted(true);
  });
  const finish = () => run('signin', async () => { await C.complete(pasted, token); setPasted(''); setStarted(false); await load(); });
  const disconnect = () => run('disconnect', async () => {
    const out = await C.disconnect(token);
    if (out?.manage_url) setManageUrl(out.manage_url);
    const s = await load();
    if (!s?.connected && !out?.manage_url) onClose();
  });
  const since = fmtDate(status?.connected_at);

  return createPortal(
    <div className="cxd-wrap" role="presentation" onClick={onClose}>
      <div className="cxd" role="dialog" aria-modal="true" aria-label={`Manage ${C.name}`} onClick={(e) => e.stopPropagation()}>
        <div className="cxd-head">
          <span className="cx-logo"><C.Logo size={24} /></span>
          <div className="cxd-title">
            <h2>{C.name}</h2>
            <p>{status?.connected
              ? [status.email, since && `connected ${since}`].filter(Boolean).join(' · ') || 'Connected'
              : status ? 'Not connected' : 'Checking…'}</p>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>
        <div className="cxd-body">
          {status?.connected ? (
            <>
              <p className="cxd-lead">What the assistant may do</p>
              <PermList perms={perms} write={write} onWrite={setWrite} name={C.name} />
              {changed && (
                <div className="cxd-change">
                  <p>{write
                    ? `To let the assistant prepare drafts and sort mail (${C.labels}), sign in again with ${C.company} and allow the extra permission.`
                    : `To make ${C.name} read only, sign in again with ${C.company}.`}</p>
                  {started && !sameOrigin ? (
                    <>
                      <input type="text" className="cx-input" value={pasted} onChange={(e) => setPasted(e.target.value)}
                        placeholder={C.callback} aria-label={`Address of the page ${C.company} opened`} />
                      <button type="button" className="cx-btn sm" onClick={finish} disabled={!!busy || !pasted.includes('code=')}>Finish</button>
                    </>
                  ) : (
                    <button type="button" className="cx-btn sm" onClick={reconnect} disabled={!!busy}>
                      {busy === 'signin' ? <Loader2 size={14} className="spin" /> : <ExternalLink size={14} />} Sign in again
                    </button>
                  )}
                </div>
              )}
              <p className="cxd-note"><ShieldCheck size={13} /> {C.never} Anything that writes waits for your click.</p>
            </>
          ) : manageUrl ? (
            <p className="cxd-lead">
              Disconnected. To remove Accutax AI from your Microsoft account as well, open{' '}
              <a href={manageUrl} target="_blank" rel="noopener noreferrer">your app permissions</a>.
            </p>
          ) : (
            <p className="cxd-lead">{status ? `${C.name} is not connected.` : <Loader2 size={14} className="spin" />}</p>
          )}
          {error && <p className="cx-error" role="alert">{error}</p>}
        </div>
        <div className="cxd-foot is-split">
          {status?.connected
            ? <button type="button" className="cxd-danger" onClick={disconnect} disabled={!!busy}>
                {busy === 'disconnect' ? <Loader2 size={14} className="spin" /> : <Unplug size={14} />} Disconnect
              </button>
            : <span />}
          <button type="button" className="cx-btn" onClick={onClose}>Done</button>
        </div>
      </div>
    </div>,
    document.body,
  );
};

/** "Connect Gmail": Access (what it may do) → Account (sign in with the provider) → Done. */
const ConnectDialog = ({ id, first = 0, returned = false, token, status: given, notice, onChange, onClose, onManage }) => {
  const C = CONNECTORS[id];
  const [status, setStatus] = useState(given || null);
  const [step, setStep] = useState(first);
  const [write, setWrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(returned && notice && !given?.connected ? notice : '');
  const [started, setStarted] = useState(false);
  const [pasted, setPasted] = useState('');

  const load = useCallback(async () => {
    const s = await C.status(token);
    setStatus(s);
    if (onChange) onChange(id, s);
    return s;
  }, [C, token, onChange, id]);

  // Back from the provider: Done when it is connected, else the Account step with what went wrong.
  useEffect(() => {
    load().then((s) => { if (returned) setStep(s?.connected ? 2 : 1); }).catch((e) => setError(e.message));
  }, [load, returned]);

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const perms = PERMS[C.group](C).filter((p) => !p.optional || (id === 'gmail' || id === 'outlook') && status?.actions_available);
  const sameOrigin = !status?.connect_origin || status.direct || status.connect_origin === window.location.origin;
  const run = async (fn) => {
    setBusy(true);
    setError('');
    try { await fn(); } catch (e) { setError(e.message); setBusy(false); return; }
    setBusy(false);
  };
  const start = (rt) => (C.group === 'mail' ? C.start(rt, token, write) : C.start(rt, token));
  const signIn = () => run(async () => {
    if (sameOrigin) { window.location.assign(await start('/')); return; }
    window.open(await start('/'), '_blank', 'noopener');
    setStarted(true);
  });
  const finish = () => run(async () => {
    await C.complete(pasted, token);
    setPasted('');
    const s = await load();
    if (s?.connected) setStep(2);
  });

  return createPortal(
    <div className="cxd-wrap" role="presentation" onClick={onClose}>
      <div className="cxd" role="dialog" aria-modal="true" aria-label={`Connect ${C.name}`} onClick={(e) => e.stopPropagation()}>
        <div className="cxd-head">
          <span className="cx-logo"><C.Logo size={24} /></span>
          <div className="cxd-title"><h2>Connect {C.name}</h2><p>{C.company} · {C.category}</p></div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>
        <ol className="cxd-steps" aria-label="Steps">
          {STEPS.map((label, i) => (
            <li key={label} className={i < step ? 'is-done' : i === step ? 'is-on' : ''} aria-current={i === step ? 'step' : undefined}>
              <span className="cxd-bar" /><span>{label}</span>
            </li>
          ))}
        </ol>

        {step === 0 && (
          <div className="cxd-body">
            <p className="cxd-lead">Choose what the assistant may do. Writing is off to start.</p>
            <PermList perms={perms} write={write} onWrite={setWrite} name={C.name} />
            <p className="cxd-note"><ShieldCheck size={13} /> The assistant only looks things up when you ask. {C.never} You can disconnect at any time.</p>
          </div>
        )}

        {step === 1 && (
          <div className="cxd-body">
            <p className="cxd-lead">Sign in with the {C.company} account you want to use.</p>
            <button type="button" className="cxd-account" onClick={signIn} disabled={busy}>
              <span className="cx-logo"><C.Logo size={20} /></span>
              <span>Sign in with {C.company}</span>
              {busy ? <Loader2 size={15} className="spin" /> : <ExternalLink size={15} />}
            </button>
            {C.note && <p className="cxd-note">{C.note}</p>}
            {started && !sameOrigin && (
              <div className="cxd-paste">
                <p>In the {C.company} tab, choose your account and allow access. {C.company} then opens a page that does not load. Copy its full address and paste it here.</p>
                <input type="text" className="cx-input" value={pasted} onChange={(e) => setPasted(e.target.value)}
                  placeholder={C.callback} aria-label={`Address of the page ${C.company} opened`} />
              </div>
            )}
            <p className="cxd-note"><ShieldCheck size={13} /> You sign in on {C.company}&apos;s own page, so Accutax never sees your password.</p>
            {error && <p className="cx-error" role="alert">{error}</p>}
          </div>
        )}

        {step === 2 && (
          <div className="cxd-body cxd-done">
            <span className="cxd-done-icon"><Check size={22} /></span>
            <h3>{C.name} is connected</h3>
            {status?.email && <p className="cxd-lead">{status.email}</p>}
            <p className="cxd-lead">Try asking:</p>
            <ul className="cxd-tries">{C.tries.map((t) => <li key={t}>“{t}”</li>)}</ul>
          </div>
        )}

        <div className="cxd-foot">
          {step === 0 && <><button type="button" className="cx-btn ghost" onClick={onClose}>Cancel</button>
            <button type="button" className="cx-btn" onClick={() => setStep(1)}>Continue</button></>}
          {step === 1 && <><button type="button" className="cx-btn ghost" onClick={() => setStep(0)} disabled={busy}>Back</button>
            {started && !sameOrigin
              ? <button type="button" className="cx-btn" onClick={finish} disabled={busy || !pasted.includes('code=')}>Finish connecting</button>
              : <button type="button" className="cx-btn" onClick={signIn} disabled={busy}>Connect</button>}</>}
          {step === 2 && <><button type="button" className="cx-btn ghost" onClick={onManage}>Manage</button>
            <button type="button" className="cx-btn" onClick={onClose}>Done</button></>}
        </div>
      </div>
    </div>,
    document.body,
  );
};

export default ConnectorsModal;
