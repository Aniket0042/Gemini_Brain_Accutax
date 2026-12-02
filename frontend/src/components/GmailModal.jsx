import React, { useCallback, useEffect, useState } from 'react';
import { X, CheckCircle2, Loader2, Unplug, ExternalLink } from 'lucide-react';
import { GmailIcon, OutlookIcon } from './MailIcons';
import {
  fetchGmailStatus, startGmailConnect, disconnectGmail, completeGmailConnect,
  fetchOutlookStatus, startOutlookConnect, disconnectOutlook, completeOutlookConnect,
} from '../services/api';

// What differs between the two mail connectors: the calls, the names, and the words for labels.
const PROVIDERS = {
  gmail: {
    name: 'Gmail', company: 'Google', status: fetchGmailStatus, start: startGmailConnect,
    disconnect: disconnectGmail, complete: completeGmailConnect, labels: 'labels',
    callback: 'http://localhost:3535/api/v1/gmail/callback?state=…&code=…',
  },
  outlook: {
    name: 'Outlook', company: 'Microsoft', status: fetchOutlookStatus, start: startOutlookConnect,
    disconnect: disconnectOutlook, complete: completeOutlookConnect, labels: 'categories, folders',
    callback: 'http://localhost:3535/api/v1/outlook/callback?code=…&state=…',
  },
};

// One popup for both mail connectors, a tab each (Gmail, Outlook). The provider sends the browser back to one
// fixed address (GMAIL_REDIRECT_URI / OUTLOOK_REDIRECT_URI); a plain-HTTP server is reached through an SSH tunnel
// on localhost for that step, so the direct connect button only shows on the origin the provider returns to.
// `available` and `connected` say which tabs exist and which show a green dot; onChange(provider, status) reports
// a fresh status. `provider` is the tab to open first.
export const GmailModal = ({
  onClose, token = '', onChange, notice = '', provider: first = 'gmail',
  available = { gmail: true, outlook: true }, connected = {},
}) => {
  const [provider, setProvider] = useState(first);
  const P = PROVIDERS[provider] || PROVIDERS.gmail;
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // Plain-HTTP server: Google lands on localhost after sign-in; the person pastes that page's address here.
  const [started, setStarted] = useState(false);
  const [pasted, setPasted] = useState('');
  // Microsoft has no revoke call: after disconnect, a link to remove the app from the account.
  const [manageUrl, setManageUrl] = useState('');

  const load = useCallback(async () => {
    const s = await P.status(token);
    setStatus(s);
    if (onChange) onChange(provider, s);
  }, [token, onChange, P, provider]);

  const switchTo = (key) => {
    if (key === provider) return;
    setStatus(null);
    setError('');
    setStarted(false);
    setPasted('');
    setManageUrl('');
    setProvider(key);
  };

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const connect = async () => {
    setBusy(true);
    setError('');
    try {
      window.location.assign(await P.start('/', token));
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };

  const connectInNewTab = async () => {
    setBusy(true);
    setError('');
    try {
      const url = await P.start('/', token);
      window.open(url, '_blank', 'noopener');
      setStarted(true);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const finish = async () => {
    setBusy(true);
    setError('');
    try {
      await P.complete(pasted, token);
      setPasted('');
      setStarted(false);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async () => {
    setBusy(true);
    setError('');
    try {
      const out = await P.disconnect(token);
      if (out?.manage_url) setManageUrl(out.manage_url);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const sameOrigin = !status?.connect_origin || status.direct || status.connect_origin === window.location.origin;

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-content" style={{ maxWidth: '520px' }} role="dialog" aria-modal="true"
        aria-labelledby="gmail-title" onClick={(e) => e.stopPropagation()}>
        <div style={styles.head}>
          <h2 id="gmail-title" style={styles.title}>Connect your email</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>

        <div style={styles.tabs} role="tablist">
          {Object.entries(PROVIDERS).filter(([key]) => available[key] !== false).map(([key, item]) => {
            const Logo = key === 'outlook' ? OutlookIcon : GmailIcon;
            const on = key === provider;
            return (
              <button key={key} type="button" role="tab" aria-selected={on}
                style={{ ...styles.tab, ...(on ? styles.tabOn : null) }} onClick={() => switchTo(key)}>
                <Logo size={18} />
                <span>{item.name}</span>
                {connected[key] && <span style={styles.dot} aria-label="connected" />}
              </button>
            );
          })}
        </div>

        {notice && provider === first && <p style={styles.notice}>{notice}</p>}
        {!status ? (
          <p style={styles.muted}><Loader2 size={14} className="spin" /> Checking…</p>
        ) : !status.available ? (
          <p style={styles.muted}>{P.name} is not set up on this server.</p>
        ) : status.connected ? (
          <>
            <div style={styles.okRow}>
              <CheckCircle2 size={16} color="var(--success)" />
              <span>Connected{status.email ? <> to <strong>{status.email}</strong></> : ''}</span>
            </div>
            <p style={styles.body}>
              Ask things like &ldquo;which bills came in by email this week?&rdquo; or &ldquo;read the DEWA bill and
              tell me if it is in the books&rdquo;.{' '}
              {status.actions
                ? <>It can also prepare a draft or reply, organize emails ({P.labels}, archive, read), or a ZIP of receipts: each waits for
                  you to click on its card. It never sends or deletes mail.</>
                : <>The assistant can only read your mail: it never sends, deletes or changes anything.</>}
            </p>
            {status.needs_reconnect && (
              <p style={styles.note}>
                To let the assistant prepare drafts and {P.labels}, disconnect and connect {P.name} again, and allow the
                new permission in {P.company}.
              </p>
            )}
            <button type="button" className="report-action" onClick={disconnect} disabled={busy}>
              <Unplug size={14} /> Disconnect {P.name}
            </button>
          </>
        ) : (
          <>
            <p style={styles.body}>
              {status.actions_available
                ? <>Let the assistant read your {P.name} to find bills and statements, and prepare drafts, {P.labels} and
                  ZIPs of receipts that you confirm with a click. It never sends or deletes mail, and you can
                  disconnect at any time.</>
                : <>Let the assistant read your {P.name} to find bills and statements. Read only: it never sends, deletes
                  or changes anything, and you can disconnect at any time.</>}
            </p>
            {sameOrigin ? (
              <button type="button" className="report-action sd-primary" onClick={connect} disabled={busy}>
                {busy ? <Loader2 size={14} className="spin" /> : <ExternalLink size={14} />} Connect {P.name}
              </button>
            ) : (
              <>
                <button type="button" className="report-action sd-primary" onClick={connectInNewTab} disabled={busy}>
                  {busy && !started ? <Loader2 size={14} className="spin" /> : <ExternalLink size={14} />} Connect {P.name}
                </button>
                {started && (
                  <div style={{ ...styles.note, marginTop: '14px' }}>
                    <p style={{ margin: '0 0 8px' }}>
                      In the {P.company} tab: choose your {P.name} account and allow access. {P.company} then opens a page that does not
                      load (<code>localhost</code>). Copy that page&apos;s full address from the address bar and paste it here.
                    </p>
                    <input
                      type="text"
                      value={pasted}
                      onChange={(e) => setPasted(e.target.value)}
                      placeholder={P.callback}
                      style={styles.input}
                      aria-label={`Address of the page ${P.company} opened`}
                    />
                    <button type="button" className="report-action sd-primary" style={{ marginTop: '10px' }} onClick={finish}
                      disabled={busy || !pasted.includes('code=')}>
                      {busy ? <Loader2 size={14} className="spin" /> : <CheckCircle2 size={14} />} Finish connecting
                    </button>
                  </div>
                )}
              </>
            )}
          </>
        )}
        {manageUrl && !status?.connected && (
          <p style={styles.note}>
            Disconnected here. To remove Accutax AI from your Microsoft account as well, open{' '}
            <a href={manageUrl} target="_blank" rel="noopener noreferrer">your app permissions</a>.
          </p>
        )}
        {error && <p style={styles.error}>{error}</p>}
      </div>
    </div>
  );
};

const styles = {
  head: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '12px' },
  tabs: { display: 'flex', gap: '8px', margin: '0 0 14px' },
  tab: { display: 'inline-flex', alignItems: 'center', gap: '8px', padding: '8px 14px', borderRadius: '8px', border: '1px solid var(--border)', background: 'transparent', color: 'var(--ink-soft)', fontSize: '14px', cursor: 'pointer' },
  tabOn: { background: 'var(--bg-secondary)', color: 'var(--ink)', borderColor: 'var(--accent)' },
  dot: { width: '7px', height: '7px', borderRadius: '50%', background: 'var(--success)' },
  titleRow: { display: 'flex', alignItems: 'center', gap: '8px' },
  title: { margin: 0, fontSize: '17px', fontWeight: 600, color: 'var(--ink)' },
  muted: { color: 'var(--ink-soft)', fontSize: '14px', display: 'flex', alignItems: 'center', gap: '6px' },
  body: { color: 'var(--ink-soft)', fontSize: '14px', lineHeight: 1.5, margin: '8px 0 16px' },
  okRow: { display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--ink)', fontSize: '14px' },
  primary: { display: 'inline-flex', alignItems: 'center', gap: '6px', background: 'var(--accent)', color: 'var(--auth-on-accent, #fff)', border: 'none' },
  secondary: { display: 'inline-flex', alignItems: 'center', gap: '6px' },
  note: { fontSize: '13px', lineHeight: 1.5, color: 'var(--ink-soft)', background: 'var(--bg-secondary)', border: '1px solid var(--border)', borderRadius: '8px', padding: '10px 12px' },
  error: { color: 'var(--danger)', fontSize: '13px', marginTop: '10px' },
  input: { width: '100%', boxSizing: 'border-box', padding: '8px 10px', borderRadius: '8px', border: '1px solid var(--border)', background: 'var(--bg)', color: 'var(--ink)', fontSize: '12px', fontFamily: 'var(--font-mono)' },
  notice: { fontSize: '13px', color: 'var(--ink)', background: 'var(--accent-soft)', borderRadius: '8px', padding: '8px 12px', margin: '0 0 12px' },
};
