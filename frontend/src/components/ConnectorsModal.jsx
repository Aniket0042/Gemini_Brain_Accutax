import React, { useCallback, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  X, ArrowLeft, CheckCircle2, Loader2, Unplug, ExternalLink, ShieldCheck, ChevronDown, Check, Settings2,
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
    tools: ['search_mail', 'read_mail', 'read_mail_attachment', 'draft_email', 'organize_mail'],
    can: 'Search and read mail and attachments. With the extra permission it also prepares drafts, applies labels, archives and zips receipts: each waits for your click on a card.',
    never: 'It never sends or deletes mail.',
    labels: 'labels',
    status: fetchGmailStatus, start: startGmailConnect, disconnect: disconnectGmail, complete: completeGmailConnect,
    callback: 'http://localhost:3535/api/v1/gmail/callback?state=…&code=…',
  },
  outlook: {
    name: 'Outlook', company: 'Microsoft', category: 'Email', Logo: OutlookIcon, group: 'mail',
    tagline: 'Find bills and statements in your Microsoft mailbox, and prepare drafts',
    about: 'Connect Outlook so the assistant can search your mail, read messages and their attachments, and check bills or statements against your books.',
    tries: ['Find the supplier statement from Falcon in my email', 'Which invoices arrived this month?'],
    tools: ['search_mail', 'read_mail', 'read_mail_attachment', 'draft_email', 'organize_mail'],
    can: 'Search and read mail and attachments. With the extra permission it also prepares drafts, applies categories, moves mail and zips receipts: each waits for your click on a card.',
    never: 'It never sends or deletes mail.',
    labels: 'categories, folders',
    status: fetchOutlookStatus, start: startOutlookConnect, disconnect: disconnectOutlook, complete: completeOutlookConnect,
    callback: 'http://localhost:3535/api/v1/outlook/callback?code=…&state=…',
  },
  sharepoint: {
    name: 'SharePoint / OneDrive', company: 'Microsoft', category: 'Files & documents', Logo: SharePointIcon, group: 'files',
    tagline: 'Search, read and check files in SharePoint sites and OneDrive',
    about: 'Connect SharePoint and OneDrive so the assistant can find contracts, bills and statements, read them, and compare them with the books.',
    tries: ['Find the Desert Line contract in SharePoint', 'Read the November statement and compare it with the bills'],
    tools: ['sharepoint_search_files', 'sharepoint_list_folder', 'sharepoint_read_file', 'files_check_bills',
      'files_reconcile_statement', 'files_draft_bill', 'files_save_report'],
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
    tools: ['drive_search_files', 'drive_read_file', 'files_check_bills', 'files_reconcile_statement',
      'files_draft_bill', 'files_save_report'],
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
    { key: 'write', label: `Create drafts and ${C.labels}`, hint: 'Write a draft for you to review. Nothing is sent', kind: 'Write', optional: true },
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
  const [view, setView] = useState(open && CONNECTORS[open] && !notice ? open : '');
  // The Connect dialog: { id, step }. A sign-in that came back reopens it on Done (or on Account with the error).
  const [dialog, setDialog] = useState(() => (open && CONNECTORS[open] && notice ? { id: open, step: 2, back: true } : null));

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape' || dialog) return;
      if (view) setView('');
      else if (!asPage) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, view, asPage, dialog]);

  const visible = Object.entries(CONNECTORS).filter(([key]) => statuses[key]?.available !== false);
  const connectedCount = visible.filter(([k]) => statuses[k]?.connected).length;

  return (
    <div className={asPage ? 'cx-page' : 'modal-overlay'} onClick={asPage ? undefined : onClose}>
      <div className={asPage ? 'cx-panel page' : 'cx-panel'} role={asPage ? undefined : 'dialog'} aria-modal={asPage ? undefined : 'true'}
        aria-label="Connectors" onClick={(e) => e.stopPropagation()}>
        {asPage
          ? !view && <button type="button" className="cx-back cx-pageback" onClick={onClose}><ArrowLeft size={15} /> Back to chat</button>
          : <button className="icon-btn cx-close" onClick={onClose} aria-label="Close"><X size={16} /></button>}
        {view ? (
          <Detail id={view} token={token} status={statuses[view]} notice="" onBack={() => setView('')} onChange={onChange} />
        ) : (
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
                          <button type="button" className="cx-btn ghost sm" onClick={() => setView(key)}><Settings2 size={14} /> Manage</button>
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
          onClose={() => setDialog(null)} onManage={() => { setView(dialog.id); setDialog(null); }}
        />
      )}
    </div>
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
            <ul className="cxd-perms">
              {perms.map((p) => {
                const on = p.kind === 'Read' || !p.optional || write;
                const locked = !p.optional;
                return (
                  <li key={p.key}>
                    <span className="cxd-perm">
                      <span className="cxd-perm-name">{p.label} <span className={`cxd-tag${p.kind === 'Write' ? ' is-write' : ''}`}>{p.kind}</span></span>
                      <span className="cxd-perm-hint">{p.hint}</span>
                    </span>
                    <button type="button" role="switch" aria-checked={on} disabled={locked}
                      aria-label={p.label} title={locked ? (p.kind === 'Read' ? `Needed to use ${C.name}` : 'Part of the sign-in. Each save waits for your click') : undefined}
                      className={`cxd-switch${on ? ' is-on' : ''}`} onClick={() => setWrite((v) => !v)}>
                      <span />
                    </button>
                  </li>
                );
              })}
            </ul>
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

const Detail = ({ id, token, status: first, notice, onBack, onChange }) => {
  const C = CONNECTORS[id];
  const [status, setStatus] = useState(first && first.connected !== undefined ? first : null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [started, setStarted] = useState(false);
  const [pasted, setPasted] = useState('');
  const [manageUrl, setManageUrl] = useState('');
  const [allTools, setAllTools] = useState(false);

  const load = useCallback(async () => {
    const s = await C.status(token);
    setStatus(s);
    if (onChange) onChange(id, s);
  }, [C, token, onChange, id]);

  useEffect(() => { load().catch((e) => setError(e.message)); }, [load]);

  const run = async (fn) => {
    setBusy(true);
    setError('');
    try { await fn(); } catch (e) { setError(e.message); } finally { setBusy(false); }
  };

  const connect = () => run(async () => { window.location.assign(await C.start('/', token)); });
  const connectInNewTab = () => run(async () => {
    window.open(await C.start('/', token), '_blank', 'noopener');
    setStarted(true);
  });
  const finish = () => run(async () => {
    await C.complete(pasted, token);
    setPasted('');
    setStarted(false);
    await load();
  });
  const disconnect = () => run(async () => {
    const out = await C.disconnect(token);
    if (out?.manage_url) setManageUrl(out.manage_url);
    await load();
  });

  const sameOrigin = !status?.connect_origin || status.direct || status.connect_origin === window.location.origin;
  const connected = !!status?.connected;
  const tools = allTools ? C.tools : C.tools.slice(0, 4);
  const writes = id === 'gmail' || id === 'outlook' ? status?.actions : true;

  return (
    <div className="cx-detail">
      <button type="button" className="cx-back" onClick={onBack}><ArrowLeft size={15} /> Connectors</button>
      <div className="cx-dhead">
        <span className="cx-logo big"><C.Logo size={34} /></span>
        <div className="cx-dtitle">
          <h2>{C.name}</h2>
          <p>By {C.company} · {C.tagline}</p>
        </div>
        {status && status.available !== false && (
          connected
            ? <button type="button" className="cx-btn ghost" onClick={disconnect} disabled={busy}>
                {busy ? <Loader2 size={14} className="spin" /> : <Unplug size={14} />} Disconnect
              </button>
            : <button type="button" className="cx-btn" onClick={sameOrigin ? connect : connectInNewTab} disabled={busy}>
                {busy && !started ? <Loader2 size={14} className="spin" /> : <ExternalLink size={14} />} Connect
              </button>
        )}
      </div>

      {notice && <p className="cx-notice">{notice}</p>}
      <p className="cx-about">{C.about}</p>

      <div className="cx-cols">
        <div className="cx-main">
          <h3 className="cx-h">Connection</h3>
          <div className="cx-card">
            <div className="cx-crow">
              <span className="cx-logo"><C.Logo size={20} /></span>
              <span className="cx-cname">{C.name}</span>
              <span className={`cx-state${connected ? ' ok' : ''}`}>
                {!status ? <><Loader2 size={13} className="spin" /> Checking…</>
                  : status.available === false ? 'Not set up on this server'
                    : connected ? <><CheckCircle2 size={13} /> Connected{status.email ? ` · ${status.email}` : ''}</>
                      : 'Not connected'}
              </span>
            </div>
            <dl className="cx-dl">
              <dt>Can do</dt><dd>{C.can}</dd>
              <dt>Never</dt><dd>{C.never}</dd>
              <dt>Sign-in</dt><dd>Required, with your {C.company} account. Disconnect here at any time.</dd>
            </dl>
            {connected && id !== 'gmail' && id !== 'outlook' && status?.needs_reconnect && (
              <p className="cx-note">To let the assistant save reports, disconnect and connect {C.name} again, and allow the new permission.</p>
            )}
            {connected && (id === 'gmail' || id === 'outlook') && status?.needs_reconnect && (
              <p className="cx-note">
                To let the assistant prepare drafts and {C.labels}, disconnect and connect {C.name} again, and allow the new
                permission in {C.company}.
              </p>
            )}
            {C.note && !connected && <p className="cx-note">{C.note}</p>}
            {!connected && started && !sameOrigin && (
              <div className="cx-note">
                <p style={{ margin: '0 0 8px' }}>
                  In the {C.company} tab: choose your account and allow access. {C.company} then opens a page that does not load
                  (<code>localhost</code>). Copy that page&apos;s full address from the address bar and paste it here.
                </p>
                <input type="text" className="cx-input" value={pasted} onChange={(e) => setPasted(e.target.value)}
                  placeholder={C.callback} aria-label={`Address of the page ${C.company} opened`} />
                <button type="button" className="cx-btn" style={{ marginTop: 10 }} onClick={finish}
                  disabled={busy || !pasted.includes('code=')}>
                  {busy ? <Loader2 size={14} className="spin" /> : <CheckCircle2 size={14} />} Finish connecting
                </button>
              </div>
            )}
            {manageUrl && !connected && (
              <p className="cx-note">
                Disconnected here. To remove Accutax AI from your Microsoft account as well, open{' '}
                <a href={manageUrl} target="_blank" rel="noopener noreferrer">your app permissions</a>.
              </p>
            )}
            {error && <p className="cx-error">{error}</p>}
          </div>

          <h3 className="cx-h">Tools</h3>
          <div className="cx-card">
            <ul className="cx-tools-list">
              {tools.map((t) => <li key={t}><code>{t}</code></li>)}
            </ul>
            {C.tools.length > 4 && (
              <button type="button" className="cx-more" onClick={() => setAllTools((v) => !v)}>
                {allTools ? 'Show fewer' : `Show all ${C.tools.length}`} <ChevronDown size={13} style={{ transform: allTools ? 'rotate(180deg)' : 'none' }} />
              </button>
            )}
            {!writes && <p className="cx-note" style={{ marginTop: 10 }}>Read only until you reconnect with the extra permission.</p>}
          </div>

          <h3 className="cx-h">Try it</h3>
          <div className="cx-tries">
            {C.tries.map((t) => <span key={t} className="cx-try">“{t}”</span>)}
          </div>
        </div>

        <aside className="cx-side">
          <div><span className="cx-k">Developer</span><span className="cx-v">Accutax AI, using {C.company}&apos;s sign-in</span></div>
          <div><span className="cx-k">Safety and access</span><span className="cx-v">Can read data from {C.company}. Anything that writes needs a click on a card.</span></div>
          <div><span className="cx-k">Authorization</span><span className="cx-v">Sign-in required</span></div>
          <div><span className="cx-k">Category</span><span className="cx-v"><span className="cx-chip">{C.category}</span></span></div>
        </aside>
      </div>
    </div>
  );
};

export default ConnectorsModal;
