import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowLeft, Search, LayoutGrid, List, Archive, Pin, PinOff, X, FileText, BarChart3, AlertTriangle, Bot,
  Paperclip, Download, MessageSquare, RefreshCw, ArchiveRestore, Sparkles, Info, MoreHorizontal, Columns2, Pencil, Trash2,
} from 'lucide-react';
import { fetchLibrary, setLibraryPrefs, fetchLibraryReport, deleteLibraryItem } from '../services/api';
import { AnswerCanvas } from './canvas/AnswerCanvas';
import { FilePreviewPanel, ImageLightbox } from './FilePreview';
import { kindGroup } from '../services/attachments';
import { downloadArtifact } from './blocks/ReportActions';
import { money } from './glance';

const TABS = [
  { key: 'all', label: 'All' },
  { key: 'ai', label: 'Found by AI' },
  { key: 'me', label: 'Uploaded by me' },
  { key: 'needs_you', label: 'Needs you' },
];
const TYPES = [
  { key: 'any', label: 'Any type' },
  { key: 'finding', label: 'Findings' },
  { key: 'report', label: 'Reports' },
  { key: 'analysis', label: 'Analyses' },
  { key: 'digest', label: 'Bot digests' },
  { key: 'file', label: 'Files' },
];
const LOOK = {
  finding: { Icon: AlertTriangle, label: 'Finding', tone: 'warn' },
  report: { Icon: FileText, label: 'Report', tone: 'accent' },
  analysis: { Icon: BarChart3, label: 'Analysis', tone: 'accent' },
  digest: { Icon: Bot, label: 'Bot digest', tone: 'info' },
  file: { Icon: Paperclip, label: 'File', tone: 'plain' },
};
const STATUS = {
  ready: { text: 'Ready', tone: 'ok' },
  needs_decision: { text: 'Needs a decision', tone: 'warn' },
  needs_review: { text: 'Needs review', tone: 'warn' },
  expired: { text: 'Opens from saved data · file remade on download', tone: 'plain' },
  reading: { text: 'Reading', tone: 'plain' },
  failed: { text: 'Could not read', tone: 'danger' },
  dismissed: { text: 'Dismissed', tone: 'plain' },
};

const ago = (iso) => {
  if (!iso) return '';
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 172800) return 'Yesterday';
  return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
};
const size = (b) => (!b ? '' : b < 1024 * 1024 ? `${Math.max(1, Math.round(b / 1024))} KB` : `${(b / 1048576).toFixed(1)} MB`);
const origin = (it) => (it.source === 'me' ? 'Uploaded by you' : it.bot_name ? it.bot_name : 'From a chat');
const figure = (it) => (it.amount != null ? money(it.amount, it.currency) : it.type === 'file' ? size(it.size_bytes)
  : it.files?.length ? it.files.map((f) => f.format.toUpperCase()).join(' · ') : '');

const Badge = ({ it }) => {
  const { Icon, label, tone } = LOOK[it.type] || LOOK.file;
  return (
    <span className="lib-badges">
      <span className={`lib-icon tone-${tone}`} aria-hidden="true"><Icon size={15} /></span>
      <span className="lib-type">{label}</span>
      {it.source === 'ai' && <span className="lib-ai"><Sparkles size={11} aria-hidden="true" /> AI</span>}
    </span>
  );
};

/** The card's "…" menu. Letters work while it is open: P pin, R rename, A archive, I details, Delete/Backspace delete. */
const CardMenu = ({ it, onSplit, onPin, onRename, onArchive, onDetails, onDelete }) => {
  const [open, setOpen] = useState(false);
  const ref = React.useRef(null);
  const canDelete = it.type === 'report' || it.type === 'analysis' || it.type === 'file';
  const items = [
    { key: 'split', label: it.type === 'finding' || it.type === 'digest' ? 'Open in Bots' : 'Open in split view', Icon: Columns2, run: onSplit },
    { key: 'pin', label: it.pinned ? 'Unpin' : 'Pin to top', Icon: it.pinned ? PinOff : Pin, hint: 'P', run: onPin },
    { key: 'rename', label: 'Rename', Icon: Pencil, hint: 'R', run: onRename },
    { key: 'details', label: 'Details', Icon: Info, hint: 'I', run: onDetails },
    { key: 'archive', label: it.archived ? 'Restore' : 'Archive', Icon: it.archived ? ArchiveRestore : Archive, hint: 'A', run: onArchive },
    ...(canDelete ? [{ key: 'delete', label: 'Delete', Icon: Trash2, hint: 'Backspace', run: onDelete, danger: true }] : []),
  ];
  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    const keys = (e) => {
      if (e.key === 'Escape') { setOpen(false); return; }
      const k = e.key.toLowerCase();
      const hit = items.find((x) => (x.hint && x.hint.toLowerCase() === k) || (x.key === 'delete' && (k === 'backspace' || k === 'delete')));
      if (hit) { e.preventDefault(); setOpen(false); hit.run(it); }
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', keys);
    ref.current?.querySelector('[role="menuitem"]')?.focus();
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', keys); };
  }, [open, it]);
  return (
    <span className="lib-menu" ref={ref}>
      <button type="button" className={`lib-pin lib-dots${open ? ' is-on' : ''}`} aria-haspopup="menu" aria-expanded={open}
        aria-label={`Options for ${it.title}`} title="Options" onClick={() => setOpen((o) => !o)}>
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {open && (
        <div className="lib-menu-list" role="menu" aria-label={`Options for ${it.title}`}>
          {items.map((x) => (
            <React.Fragment key={x.key}>
              {x.danger && <div className="lib-menu-sep" role="separator" />}
              <button type="button" role="menuitem" className={`lib-menu-item${x.danger ? ' is-danger' : ''}`}
                onClick={() => { setOpen(false); x.run(it); }}>
                <x.Icon size={15} aria-hidden="true" /><span>{x.label}</span>{x.hint && <kbd>{x.hint}</kbd>}
              </button>
            </React.Fragment>
          ))}
        </div>
      )}
    </span>
  );
};

/** A small centred dialog: rename (with a field) or confirm a delete. */
const Ask = ({ title, text, field, confirm, danger, busy, error, onCancel, onOk }) => {
  const [value, setValue] = useState(field ?? '');
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onCancel(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onCancel]);
  return createPortal(
    <div className="lib-drawer-wrap lib-ask-wrap" role="presentation" onClick={onCancel}>
      <form className="lib-ask" role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}
        onSubmit={(e) => { e.preventDefault(); onOk(value); }}>
        <h2>{title}</h2>
        {text && <p>{text}</p>}
        {field != null && <input autoFocus value={value} maxLength={120} onChange={(e) => setValue(e.target.value)} aria-label="Name" />}
        {error && <p className="lib-note" role="alert">{error}</p>}
        <div className="lib-ask-actions">
          <button type="button" className="lib-btn" onClick={onCancel}>Cancel</button>
          <button type="submit" autoFocus={field == null} className={`lib-btn ${danger ? 'is-danger' : 'is-primary'}`} disabled={busy}>{busy ? 'Working…' : confirm}</button>
        </div>
      </form>
    </div>, document.body);
};

const Card = ({ it, list, onOpen, menu }) => {
  const st = STATUS[it.status] || STATUS.ready;
  return (
    <article className={`lib-card${list ? ' is-row' : ''}`}>
      <button type="button" className="lib-card-hit" onClick={() => onOpen(it)} aria-label={`Open ${it.title}`} />
      <div className="lib-card-top">
        <Badge it={it} />
        <span className="lib-card-acts">
          {it.pinned && <Pin size={13} className="lib-pinned-mark" aria-label="Pinned" />}
          {menu}
        </span>
      </div>
      <h3 className="lib-title">{it.title}</h3>
      {it.summary && <p className="lib-summary">{it.summary}</p>}
      <div className="lib-meta">
        <span>{origin(it)} · {ago(it.created_at)}</span>
        <b>{figure(it)}</b>
      </div>
      <span className={`lib-status tone-${st.tone}`}>{st.text}</span>
    </article>
  );
};

const Drawer = ({ it, onClose, onOpenChat, onOpenInbox, onArchive, onPin }) => {
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  const st = STATUS[it.status] || STATUS.ready;
  const download = async (f) => {
    setBusy(f.id); setNote('');
    const got = await downloadArtifact({ id: f.id, filename: f.filename }, true);
    setBusy('');
    if (!got) setNote('That file could not be downloaded. Ask the question again in its chat to remake it.');
  };
  // Rendered on the body: a parent of the page clips fixed children, which cut off the top of the panel.
  return createPortal(
    <div className="lib-drawer-wrap" role="presentation" onClick={onClose}>
      <aside className="lib-drawer" role="dialog" aria-modal="true" aria-label={it.title} onClick={(e) => e.stopPropagation()}>
        <button type="button" className="lib-drawer-x" onClick={onClose} aria-label="Close"><X size={16} aria-hidden="true" /></button>
        <Badge it={it} />
        <h2 className="lib-drawer-title">{it.title}</h2>
        <p className="lib-drawer-sub">{origin(it)} · {ago(it.created_at)} <span className={`lib-status tone-${st.tone}`}>{st.text}</span></p>
        {it.summary && <p className="lib-drawer-text">{it.summary}</p>}
        {it.amount != null && (
          <div className="lib-amount"><span>Amount at stake</span><b>{money(it.amount, it.currency)}</b></div>
        )}
        {it.problems?.length > 0 && (
          <section className="lib-sec"><h3>Checks</h3><ul className="lib-checks">{it.problems.map((p, i) => <li key={i}>{p}</li>)}</ul></section>
        )}
        {it.type === 'file' && !it.problems?.length && it.status === 'ready' && (
          <section className="lib-sec"><h3>Checks</h3><p className="lib-ok">No problems found.</p></section>
        )}
        {it.bills?.length > 0 && (
          <section className="lib-sec"><h3>Documents</h3>
            <ul className="lib-files">{it.bills.map((b, i) => (
              <li key={i}>{b.url ? <a href={b.url} target="_blank" rel="noreferrer">{b.number || 'Open document'}</a> : (b.number || 'Document')}</li>
            ))}</ul>
          </section>
        )}
        {it.files?.length > 0 && (
          <section className="lib-sec"><h3>Files</h3>
            <ul className="lib-files">{it.files.map((f) => (
              <li key={f.id}>
                <span>{f.format.toUpperCase()} · {size(f.size_bytes) || '—'}</span>
                <button type="button" className="lib-btn" disabled={busy === f.id || (!f.available && !f.regenerable)} onClick={() => download(f)}>
                  {f.available ? <Download size={14} aria-hidden="true" /> : <RefreshCw size={14} aria-hidden="true" />}
                  {busy === f.id ? 'Working…' : f.available ? 'Download' : 'Remake and download'}
                </button>
              </li>
            ))}</ul>
          </section>
        )}
        {it.type === 'file' && (
          <a className="lib-btn" href={`/api/v1/uploads/${it.upload_id}/file`} target="_blank" rel="noreferrer"><Download size={14} aria-hidden="true" /> Open the file</a>
        )}
        {note && <p className="lib-note" role="alert">{note}</p>}
        <div className="lib-drawer-actions">
          {it.session_id && <button type="button" className="lib-btn is-primary" onClick={() => onOpenChat(it)}><MessageSquare size={14} aria-hidden="true" /> Open its chat</button>}
          {(it.type === 'finding' || it.type === 'digest') && <button type="button" className="lib-btn is-primary" onClick={onOpenInbox}><Bot size={14} aria-hidden="true" /> Open in Bots</button>}
          <button type="button" className="lib-btn" onClick={() => onPin(it)}>{it.pinned ? 'Unpin' : 'Pin'}</button>
          <button type="button" className="lib-btn" onClick={() => onArchive(it)}>
            {it.archived ? <><ArchiveRestore size={14} aria-hidden="true" /> Restore</> : <><Archive size={14} aria-hidden="true" /> Archive</>}
          </button>
        </div>
      </aside>
    </div>,
    document.body,
  );
};

/** The artifact itself, full height on the right: a report in the report viewer, a file in the file viewer. */
const Viewer = ({ it, onClose }) => {
  const [state, setState] = useState({ spec: null, error: '' });
  const width = Math.min(980, (typeof window !== 'undefined' ? window.innerWidth : 1200) - 64);
  useEffect(() => {
    if (it.type === 'file') return undefined;
    let cancelled = false;
    const first = it.files?.[0];
    if (!first) { setState({ spec: null, error: 'This report has no file to open.' }); return undefined; }
    fetchLibraryReport(first.id)
      .then((spec) => { if (!cancelled) setState({ spec, error: '' }); })
      .catch((e) => { if (!cancelled) setState({ spec: null, error: e.message }); });
    return () => { cancelled = true; };
  }, [it.key]);
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  if (it.type === 'file') {
    const item = { id: it.upload_id, name: it.title, kind: it.kind, size: it.size_bytes };
    if (kindGroup(it.kind) === 'image') return createPortal(<ImageLightbox item={item} token onClose={onClose} />, document.body);
    return createPortal(
      <div className="lib-drawer-wrap" role="presentation" onClick={onClose}>
        <div className="lib-viewer" onClick={(e) => e.stopPropagation()}>
          <FilePreviewPanel item={item} token width={width} onClose={onClose} />
        </div>
      </div>, document.body);
  }
  // Live files open as themselves; expired ones fall back to the report's summary view (and remake on download).
  const artifacts = (it.files || []).map((f) => ({ type: 'artifact', id: f.id, kind: f.format, filename: f.filename, title: it.title }));
  return createPortal(
    <div className="lib-drawer-wrap" role="presentation" onClick={onClose}>
      <div className="lib-viewer" onClick={(e) => e.stopPropagation()}>
        {state.spec ? (
          <AnswerCanvas spec={state.spec} artifact={artifacts[0]} artifacts={artifacts.filter((a, i) => it.files[i].available)}
            token width={width} onClose={onClose} />
        ) : (
          <aside className="answer-canvas lib-viewer-wait" style={{ width }}>
            <button type="button" className="lib-drawer-x" onClick={onClose} aria-label="Close"><X size={16} aria-hidden="true" /></button>
            {state.error ? <p className="lib-empty" role="alert">{state.error}</p> : <div className="glance-skeleton" aria-busy="true" style={{ height: 240, margin: 24 }} />}
          </aside>
        )}
      </div>
    </div>, document.body);
};

/** "AI Artifacts": everything the AI made or found for this person, and the files they gave it. */
export const LibraryPage = ({ onBack, onOpenChat, onOpenInbox, onOpenSplit }) => {
  const [data, setData] = useState({ items: [], counts: {}, errors: [] });
  const [state, setState] = useState('loading');
  const [tab, setTab] = useState('all');
  const [type, setType] = useState('any');
  const [q, setQ] = useState('');
  const [list, setList] = useState(() => localStorage.getItem('accutax_lib_view') === 'list');
  const [archived, setArchived] = useState(false);
  const [open, setOpen] = useState(null);
  const [viewing, setViewing] = useState(null);
  const [ask, setAsk] = useState(null); // { kind: 'rename' | 'delete', it, busy, error }

  const load = useCallback(() => {
    setState('loading');
    fetchLibrary().then((d) => { setData(d); setState('ok'); }).catch(() => setState('failed'));
  }, []);
  useEffect(() => { load(); }, [load]);

  const patch = async (it, prefs) => {
    const next = { ...it, ...prefs };
    setData((d) => ({ ...d, items: d.items.map((x) => (x.key === it.key ? next : x)) }));
    if (open?.key === it.key) setOpen(next);
    try { await setLibraryPrefs(it.key, prefs); } catch { load(); }
  };
  const onPin = (it) => patch(it, { pinned: !it.pinned });
  // A card opens the artifact itself; findings and digests live in the Bots inbox.
  // Split view: the item's chat on the left, the report or file beside it. Without its chat, the viewer here.
  const split = (it) => {
    if (it.type === 'finding' || it.type === 'digest') onOpenInbox();
    else if (!it.session_id || !onOpenSplit(it)) setViewing(it);
  };
  const rename = async (it, title) => {
    const clean = title.trim();
    const back = clean === (it.original_title || it.title) ? '' : clean;
    setAsk(null);
    if (!clean && !it.original_title) return;
    const next = { ...it, title: back ? clean : (it.original_title || it.title), original_title: back ? (it.original_title || it.title) : undefined };
    setData((d) => ({ ...d, items: d.items.map((x) => (x.key === it.key ? next : x)) }));
    try { await setLibraryPrefs(it.key, { title: back }); } catch { load(); }
  };
  const remove = async (it) => {
    setAsk((a) => ({ ...a, busy: true, error: '' }));
    try {
      await deleteLibraryItem(it.key);
      setData((d) => ({ ...d, items: d.items.filter((x) => x.key !== it.key) }));
      if (open?.key === it.key) setOpen(null);
      setAsk(null);
    } catch (e) {
      setAsk((a) => ({ ...a, busy: false, error: e.message }));
    }
  };
  const view = (it) => {
    if (it.type === 'finding' || it.type === 'digest') onOpenInbox();
    else setViewing(it);
  };
  const onArchive = (it) => { patch(it, { archived: !it.archived }); setOpen(null); };

  const shown = useMemo(() => {
    const words = q.trim().toLowerCase();
    return data.items.filter((it) => (archived ? it.archived : !it.archived)
      && (tab === 'all' || (tab === 'needs_you' ? it.needs_you : it.source === tab))
      && (type === 'any' || it.type === type)
      && (!words || `${it.title} ${it.summary} ${it.bot_name || ''} ${it.entity || ''}`.toLowerCase().includes(words)));
  }, [data.items, tab, type, q, archived]);
  const live = data.items.filter((i) => !i.archived);
  const count = (k) => (k === 'all' ? live.length : k === 'needs_you' ? live.filter((i) => i.needs_you).length : live.filter((i) => i.source === k).length);
  const pinned = shown.filter((i) => i.pinned);
  const rest = shown.filter((i) => !i.pinned);

  const grid = (items) => (
    <div className={list ? 'lib-list' : 'lib-grid'}>
      {items.map((it) => (
        <Card key={it.key} it={it} list={list} onOpen={view} menu={(
          <CardMenu it={it} onSplit={split} onPin={onPin} onDetails={setOpen} onArchive={onArchive}
            onRename={(x) => setAsk({ kind: 'rename', it: x })} onDelete={(x) => setAsk({ kind: 'delete', it: x })} />
        )} />
      ))}
    </div>
  );

  return (
    <div className="lib-page">
      <div className="lib-inner">
        <button type="button" className="glance-back" onClick={onBack}><ArrowLeft size={14} aria-hidden="true" /> Back to chat</button>
        <header className="lib-head">
          <div>
            <h1>AI Artifacts</h1>
            <p>Everything AI found or made for you, and the files you gave it to use. All in one place.</p>
          </div>
        </header>
        <div className="lib-bar">
          <div className="uz-ptabs" role="tablist" aria-label="Show">
            {TABS.map((t) => (
              <button key={t.key} type="button" role="tab" aria-selected={tab === t.key} className={`uz-ptab${tab === t.key ? ' is-on' : ''}`} onClick={() => setTab(t.key)}>
                {t.label} <span className="lib-count">{count(t.key)}</span>
              </button>
            ))}
          </div>
          <div className="lib-tools">
            <label className="lib-search">
              <Search size={14} aria-hidden="true" />
              <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search artifacts" aria-label="Search artifacts" />
            </label>
            <div className="lib-view" role="group" aria-label="View">
              <button type="button" aria-pressed={!list} className={!list ? 'is-on' : ''} onClick={() => { setList(false); localStorage.setItem('accutax_lib_view', 'grid'); }} aria-label="Grid"><LayoutGrid size={15} aria-hidden="true" /></button>
              <button type="button" aria-pressed={list} className={list ? 'is-on' : ''} onClick={() => { setList(true); localStorage.setItem('accutax_lib_view', 'list'); }} aria-label="List"><List size={15} aria-hidden="true" /></button>
            </div>
          </div>
        </div>
        <div className="lib-bar">
          <div className="lib-chips" role="group" aria-label="Type">
            {TYPES.map((t) => (
              <button key={t.key} type="button" aria-pressed={type === t.key} className={type === t.key ? 'is-on' : ''} onClick={() => setType(t.key)}>{t.label}</button>
            ))}
          </div>
          <button type="button" className={`lib-archived${archived ? ' is-on' : ''}`} aria-pressed={archived} onClick={() => setArchived((a) => !a)}>
            <Archive size={14} aria-hidden="true" /> Archived{data.counts?.archived ? ` (${data.counts.archived})` : ''}
          </button>
        </div>

        {state === 'loading' && <div className="lib-grid">{[0, 1, 2, 3, 4, 5].map((i) => <div key={i} className="lib-card lib-skel" />)}</div>}
        {state === 'failed' && <p className="lib-empty" role="alert">The library could not be loaded just now. <button type="button" className="lib-link" onClick={load}>Try again</button></p>}
        {state === 'ok' && data.errors?.length > 0 && <p className="lib-note">Some items could not be loaded just now ({data.errors.join(', ')}).</p>}
        {state === 'ok' && !shown.length && (
          <p className="lib-empty">{archived ? 'Nothing archived.' : q ? 'Nothing matches that search.' : 'Nothing here yet. Reports you ask for, files you attach and what your bots find will show up here.'}</p>
        )}
        {state === 'ok' && pinned.length > 0 && <><h2 className="lib-sec-title">Pinned</h2>{grid(pinned)}</>}
        {state === 'ok' && rest.length > 0 && <>{pinned.length > 0 && <h2 className="lib-sec-title">Everything else</h2>}{grid(rest)}</>}
      </div>
      {ask?.kind === 'rename' && (
        <Ask title="Rename" field={ask.it.title} confirm="Save" onCancel={() => setAsk(null)} onOk={(v) => rename(ask.it, v)}
          text={ask.it.original_title ? `Made as "${ask.it.original_title}". Leave empty to go back to it.` : ''} />
      )}
      {ask?.kind === 'delete' && (
        <Ask title={`Delete "${ask.it.title}"?`} danger confirm="Delete" busy={ask.busy} error={ask.error}
          text={ask.it.type === 'file'
            ? 'The file is deleted for good and is no longer attached to its chat. This cannot be undone.'
            : 'The report and all its files (PDF, Excel and others) are deleted for good. The chat answer stays, without its files. This cannot be undone.'}
          onCancel={() => setAsk(null)} onOk={() => remove(ask.it)} />
      )}
      {viewing && <Viewer it={viewing} onClose={() => setViewing(null)} />}
      {open && <Drawer it={open} onClose={() => setOpen(null)} onOpenChat={onOpenChat} onOpenInbox={onOpenInbox} onArchive={onArchive} onPin={onPin} />}
    </div>
  );
};
