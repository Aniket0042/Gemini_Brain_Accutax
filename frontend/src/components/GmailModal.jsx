import React, { useCallback, useEffect, useState } from 'react';
import { Mail, X, CheckCircle2, Loader2, Unplug, ExternalLink } from 'lucide-react';
import { fetchGmailStatus, startGmailConnect, disconnectGmail, completeGmailConnect } from '../services/api';

// Connect the person's own Gmail (read only). Google sends the browser back to one fixed address
// (GMAIL_REDIRECT_URI); a plain-HTTP server is reached through an SSH tunnel on localhost for that step,
// so the connect button only shows on the origin Google returns to.
export const GmailModal = ({ onClose, token = '', onChange, notice = '' }) => {
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // Plain-HTTP server: Google lands on localhost after sign-in; the person pastes that page's address here.
  const [started, setStarted] = useState(false);
  const [pasted, setPasted] = useState('');

  const load = useCallback(async () => {
    const s = await fetchGmailStatus(token);
    setStatus(s);
    if (onChange) onChange(s);
  }, [token, onChange]);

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
      window.location.assign(await startGmailConnect('/', token));
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };

  const connectInNewTab = async () => {
    setBusy(true);
    setError('');
    try {
      const url = await startGmailConnect('/', token);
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
      await completeGmailConnect(pasted, token);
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
      await disconnectGmail(token);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const sameOrigin = !status?.connect_origin || status.connect_origin === window.location.origin;

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-content" style={{ maxWidth: '520px' }} role="dialog" aria-modal="true"
        aria-labelledby="gmail-title" onClick={(e) => e.stopPropagation()}>
        <div style={styles.head}>
          <div style={styles.titleRow}>
            <Mail size={18} color="var(--accent)" />
            <h2 id="gmail-title" style={styles.title}>Gmail</h2>
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>

        {notice && <p style={styles.notice}>{notice}</p>}
        {!status ? (
          <p style={styles.muted}><Loader2 size={14} className="spin" /> Checking…</p>
        ) : !status.available ? (
          <p style={styles.muted}>Gmail is not set up on this server.</p>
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
                ? <>It can also prepare a draft or reply, label or archive emails, or a ZIP of receipts: each waits for
                  you to click on its card. It never sends or deletes mail.</>
                : <>The assistant can only read your mail: it never sends, deletes or changes anything.</>}
            </p>
            {status.needs_reconnect && (
              <p style={styles.note}>
                To let the assistant prepare drafts and labels, disconnect and connect Gmail again, and allow the new
                permission in Google.
              </p>
            )}
            <button className="control-btn" style={styles.secondary} onClick={disconnect} disabled={busy}>
              <Unplug size={14} /> Disconnect Gmail
            </button>
          </>
        ) : (
          <>
            <p style={styles.body}>
              {status.actions_available
                ? <>Let the assistant read your Gmail to find bills and statements, and prepare drafts, labels and
                  ZIPs of receipts that you confirm with a click. It never sends or deletes mail, and you can
                  disconnect at any time.</>
                : <>Let the assistant read your Gmail to find bills and statements. Read only: it never sends, deletes
                  or changes anything, and you can disconnect at any time.</>}
            </p>
            {sameOrigin ? (
              <button className="control-btn" style={styles.primary} onClick={connect} disabled={busy}>
                {busy ? <Loader2 size={14} className="spin" /> : <ExternalLink size={14} />} Connect Gmail
              </button>
            ) : (
              <>
                <button className="control-btn" style={styles.primary} onClick={connectInNewTab} disabled={busy}>
                  {busy && !started ? <Loader2 size={14} className="spin" /> : <ExternalLink size={14} />} Connect Gmail
                </button>
                {started && (
                  <div style={{ ...styles.note, marginTop: '14px' }}>
                    <p style={{ margin: '0 0 8px' }}>
                      In the Google tab: choose your Gmail, allow reading email. Google then opens a page that does not
                      load (<code>localhost</code>). Copy that page&apos;s full address from the address bar and paste it here.
                    </p>
                    <input
                      type="text"
                      value={pasted}
                      onChange={(e) => setPasted(e.target.value)}
                      placeholder="http://localhost:3535/api/v1/gmail/callback?state=…&code=…"
                      style={styles.input}
                      aria-label="Address of the page Google opened"
                    />
                    <button className="control-btn" style={{ ...styles.primary, marginTop: '10px' }} onClick={finish}
                      disabled={busy || !pasted.includes('code=')}>
                      {busy ? <Loader2 size={14} className="spin" /> : <CheckCircle2 size={14} />} Finish connecting
                    </button>
                  </div>
                )}
              </>
            )}
          </>
        )}
        {error && <p style={styles.error}>{error}</p>}
      </div>
    </div>
  );
};

const styles = {
  head: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '12px' },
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
