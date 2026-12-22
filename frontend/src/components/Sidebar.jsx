import React, { useState, useMemo, useRef, useEffect } from 'react';
import { Sparkles, Zap, Check, Plus, ArrowLeft, Trash2, ChevronDown, MoreVertical, Pin, PinOff, Pencil, Building2, Lock, Bot, Search, Plug, Layers } from 'lucide-react';
import { initials } from './bots/botText';
import './bots/bots-pages.css';

/**
 * Groups chat history entries into time-based sections (Today, Yesterday, This Week, Earlier).
 */
function groupByTime(entries) {
  const now = new Date();
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const yesterdayStart = new Date(todayStart);
  yesterdayStart.setDate(yesterdayStart.getDate() - 1);
  const weekStart = new Date(todayStart);
  weekStart.setDate(weekStart.getDate() - 7);

  const pinned = [];
  const groups = { TODAY: [], YESTERDAY: [], 'THIS WEEK': [], EARLIER: [] };

  for (const entry of entries) {
    if (entry.isPinned) {
      pinned.push(entry);
      continue;
    }
    const ts = new Date(entry.timestamp);
    if (ts >= todayStart) {
      groups.TODAY.push(entry);
    } else if (ts >= yesterdayStart) {
      groups.YESTERDAY.push(entry);
    } else if (ts >= weekStart) {
      groups['THIS WEEK'].push(entry);
    } else {
      groups.EARLIER.push(entry);
    }
  }

  const result = [];
  if (pinned.length > 0) {
    result.push({ section: 'PINNED', items: pinned });
  }

  for (const [section, items] of Object.entries(groups)) {
    if (items.length > 0) {
      result.push({ section, items });
    }
  }

  return result;
}

const HISTORY_FILTER_KEY = 'accutax_history_filter';

function readHistoryFilter() {
  try {
    return localStorage.getItem(HISTORY_FILTER_KEY) === 'scope' ? 'scope' : 'all';
  } catch {
    return 'all';
  }
}

const MODE_MODELS = [
  { key: 'sonnet-5', title: 'AccuTax Pro', desc: 'Best for financial analysis & tax' },
  { key: 'haiku-4.5', title: 'AccuTax Fast', desc: 'Instant answers & lookups' },
];

function describeScope(names) {
  if (names.length === 0) return 'this selection';
  if (names.length <= 2) return names.join(' and ');
  return `${names[0]} and ${names.length - 1} more`;
}

export const Sidebar = ({
  onNewSession,
  chatHistory = [],
  otherScopeHistory = [],
  historyHasMore = false,
  historyLoadingMore = false,
  onLoadMoreHistory,
  scopeNames = [],
  activeHistoryId = null,
  // Session ids whose answer is still coming: a small dot beside the chat's title.
  runningSessions = null,
  onSelectHistory,
  onDeleteHistory,
  onRenameHistory,
  onPinHistory,
  // Bots pages: page is 'chat', 'bots' (home) or 'bot' (one bot, activeBotId).
  bots = [],
  page = 'chat',
  activeBotId = null,
  onOpenChats,
  onOpenBots,
  onOpenConnectors,
  onOpenArtifacts,
  artifactCount = 0,
  botsUnread = 0,
  onOpenBot,
  // Which model answers: the server's catalog (GET /models) and the current pick.
  modelCatalog = null,
  model = '',
  onModelChange,
}) => {
  // Pro answers with Sonnet 5 and Fast with Haiku 4.5. A mode shows only when the
  // server offers its model, so a deployment with one model lists one mode.
  const offered = ((modelCatalog && modelCatalog.models) || []).map((m) => m.key);
  const modes = MODE_MODELS.filter((m) => m.key === MODE_MODELS[0].key || offered.includes(m.key));
  const activeMode = modes.find((m) => m.key === model) || modes[0];
  const handlePickMode = (mode) => {
    setDropdownOpen(false);
    if (onModelChange && mode.key !== activeMode.key) onModelChange(mode.key);
  };
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [pendingDelete, setPendingDelete] = useState(null);
  const [menuOpenSessionId, setMenuOpenSessionId] = useState(null);
  const [editingSessionId, setEditingSessionId] = useState(null);
  const [editingTitle, setEditingTitle] = useState('');
  // 'all' lists chats from other org selections too; 'scope' hides them.
  const [historyFilter, setHistoryFilter] = useState(readHistoryFilter);
  const [otherCollapsed, setOtherCollapsed] = useState(false);
  const [chatSearch, setChatSearch] = useState('');
  const dropdownRef = useRef(null);
  const menuRef = useRef(null);

  useEffect(() => {
    function handleClickOutside(event) {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target)) {
        setDropdownOpen(false);
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  useEffect(() => {
    function handleMenuClickOutside(event) {
      if (menuRef.current && !menuRef.current.contains(event.target)) {
        setMenuOpenSessionId(null);
      }
    }
    if (menuOpenSessionId) {
      document.addEventListener('mousedown', handleMenuClickOutside);
      return () => document.removeEventListener('mousedown', handleMenuClickOutside);
    }
  }, [menuOpenSessionId]);

  const handleStartRename = (item) => {
    setEditingSessionId(item.id);
    setEditingTitle(item.title);
    setMenuOpenSessionId(null);
  };

  const handleSaveRename = (id) => {
    if (editingTitle && editingTitle.trim() && onRenameHistory) {
      onRenameHistory(id, editingTitle.trim());
    }
    setEditingSessionId(null);
  };

  const handleTogglePin = (item) => {
    if (onPinHistory) {
      onPinHistory(item.id);
    }
    setMenuOpenSessionId(null);
  };

  const handleDeleteClick = (item) => {
    setPendingDelete(item);
    setMenuOpenSessionId(null);
  };

  const changeHistoryFilter = (next) => {
    setHistoryFilter(next);
    try {
      localStorage.setItem(HISTORY_FILTER_KEY, next);
    } catch { /* ignore */ }
  };

  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        onNewSession?.();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onNewSession]);

  const searchTerm = chatSearch.trim().toLowerCase();
  const groupedHistory = useMemo(
    () => groupByTime(searchTerm ? chatHistory.filter((e) => String(e.title || '').toLowerCase().includes(searchTerm)) : chatHistory),
    [chatHistory, searchTerm],
  );
  const showOther = historyFilter === 'all' && otherScopeHistory.length > 0;
  const scopeDescription = describeScope(scopeNames);

  const renderHistoryItem = (item, { showScope = false } = {}) => {
    const isEditing = editingSessionId === item.id;
    const isMenuOpen = menuOpenSessionId === item.id;
    const isActive = item.id === activeHistoryId;
    const isLocked = showScope && item.scopeAccessible === false;

    return (
      <div
        key={item.id}
        className={`history-item ${isActive ? 'active' : ''} ${isMenuOpen ? 'menu-open' : ''}`}
        style={{
          ...styles.historyItem,
          ...(showScope ? styles.historyItemWithScope : {}),
          ...(isLocked ? styles.historyItemLocked : {}),
        }}
        aria-disabled={isLocked || undefined}
        onClick={() => {
          if (!isEditing && !isLocked && onSelectHistory) {
            onSelectHistory(item.id);
          }
        }}
      >
        {item.isPinned && (
          <Pin size={12} style={styles.pinnedIndicator} />
        )}
        {isEditing ? (
          <input
            type="text"
            className="history-rename-input"
            value={editingTitle}
            autoFocus
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => setEditingTitle(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                handleSaveRename(item.id);
              } else if (e.key === 'Escape') {
                setEditingSessionId(null);
              }
            }}
            onBlur={() => handleSaveRename(item.id)}
          />
        ) : (
          <div style={styles.historyText}>
            <span
              className="history-title"
              style={{
                ...styles.historyTitle,
                ...(isActive ? styles.historyTitleActive : {}),
              }}
              title={item.title}
            >
              {item.title}
            </span>
            {showScope && item.scopeLabel && (
              <span style={styles.scopeLabel} title={item.scopeTitle}>
                {isLocked ? <Lock size={10} style={{ flexShrink: 0 }} /> : <Building2 size={10} style={{ flexShrink: 0 }} />}
                <span style={styles.scopeLabelText}>{item.scopeLabel}</span>
              </span>
            )}
          </div>
        )}

        {runningSessions && item.sessionId && runningSessions.has(item.sessionId) && (
          <span className="history-running-dot" role="status" aria-label="Still answering" title="Still answering" />
        )}

        {/* Three dots menu button & dropdown */}
        {!isEditing && (
          <div style={{ position: 'relative' }} onClick={(e) => e.stopPropagation()}>
            <button
              className={`history-menu-btn ${isMenuOpen ? 'active' : ''}`}
              title="Options"
              aria-label="Session options"
              onClick={(e) => {
                e.stopPropagation();
                setMenuOpenSessionId((prev) => (prev === item.id ? null : item.id));
              }}
            >
              <MoreVertical size={16} strokeWidth={2} />
            </button>

            {isMenuOpen && (
              <div ref={menuRef} className="session-context-menu">
                <button
                  type="button"
                  className="context-menu-item"
                  onClick={() => handleTogglePin(item)}
                >
                  {item.isPinned ? <PinOff size={15} /> : <Pin size={15} />}
                  <span>{item.isPinned ? 'Unpin' : 'Pin'}</span>
                </button>
                <button
                  type="button"
                  className="context-menu-item"
                  onClick={() => handleStartRename(item)}
                >
                  <Pencil size={15} />
                  <span>Rename</span>
                </button>
                <div style={styles.menuDivider} />
                <button
                  type="button"
                  className="context-menu-item danger"
                  onClick={() => handleDeleteClick(item)}
                >
                  <Trash2 size={15} />
                  <span>Delete</span>
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <div style={styles.sidebar}>
      <div style={styles.topSection}>
        {/* New chat + search (the AI brand now lives in the top bar) */}
        <button className="control-btn sb-new-chat" onClick={onNewSession}>
          <Plus size={16} />
          <span>New chat</span>
          <kbd className="sb-kbd">Ctrl K</kbd>
        </button>

        <label className="sb-search">
          <Search size={14} aria-hidden="true" />
          <input
            type="search"
            value={chatSearch}
            onChange={(e) => setChatSearch(e.target.value)}
            placeholder="Search chats"
            aria-label="Search chats"
          />
        </label>

        {/* Model Selector Dropdown (matches screenshot design) */}
        <div style={styles.dropdownContainer} ref={dropdownRef}>
          <button
            className="control-btn"
            style={styles.tenantBtn}
            onClick={() => setDropdownOpen(!dropdownOpen)}
          >
            <Sparkles size={16} color="var(--accent)" />
            <span style={styles.tenantName}>{activeMode.title}</span>
            {activeMode.key === MODE_MODELS[0].key && <span style={styles.recommendedBadge}>Recommended</span>}
            <ChevronDown 
              size={14} 
              color="var(--ink-soft)" 
              style={{ flexShrink: 0, transform: dropdownOpen ? 'rotate(180deg)' : 'none', transition: 'transform 0.2s' }} 
            />
          </button>

          {dropdownOpen && (
            <div style={styles.dropdownMenu}>
              {modes.map((mode) => {
                const selected = mode.key === activeMode.key;
                return (
                  <button
                    key={mode.key}
                    type="button"
                    role="option"
                    aria-selected={selected}
                    style={{ ...styles.modelItem, ...(selected ? styles.modelItemSelected : {}) }}
                    onClick={() => handlePickMode(mode)}
                  >
                    <div style={styles.modelIconWrapper}>
                      {mode.key === 'sonnet-5'
                        ? <Sparkles size={14} color="var(--accent)" />
                        : <Zap size={14} color="var(--ink-soft)" />}
                    </div>
                    <div style={styles.modelTextGroup}>
                      <div style={styles.modelTitle}>{mode.title}</div>
                      <div style={styles.modelDesc}>{mode.desc}</div>
                    </div>
                    {selected && <Check size={14} color="var(--accent)" style={{ marginLeft: 'auto', flexShrink: 0 }} />}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Chats and Bots, then the user's bots: the bots pages live beside the chat. */}
      {onOpenBots && (
        <nav className="sb-nav" aria-label="Sections">
          <button
            type="button"
            className={`sb-nav-item${['bots', 'bot', 'new', 'builder', 'inbox'].includes(page) ? ' active' : ''}`}
            onClick={onOpenBots}
            aria-current={['bots', 'bot', 'new', 'builder', 'inbox'].includes(page) ? 'page' : undefined}
          >
            <Bot size={16} aria-hidden="true" />
            <span>Bots</span>
            {botsUnread > 0 && <span className="sb-nav-count is-unread">{botsUnread > 9 ? '9+' : botsUnread}</span>}
          </button>
          {onOpenConnectors && (
            <button
              type="button"
              className={`sb-nav-item${page === 'connectors' ? ' active' : ''}`}
              onClick={onOpenConnectors}
              aria-current={page === 'connectors' ? 'page' : undefined}
            >
              <Plug size={16} aria-hidden="true" />
              <span>Connectors</span>
            </button>
          )}
          {onOpenArtifacts && (
            <button
              type="button"
              className={`sb-nav-item${page === 'library' ? ' active' : ''}`}
              onClick={onOpenArtifacts}
              aria-current={page === 'library' ? 'page' : undefined}
              title="Everything AI made or found for you, and the files you gave it"
            >
              <Layers size={16} aria-hidden="true" />
              <span>Artifacts</span>
              {artifactCount > 0 && <span className="sb-nav-count">{artifactCount > 99 ? '99+' : artifactCount}</span>}
            </button>
          )}
          {bots.length > 0 && (
            <div className="sb-bots">
              <h2 className="sb-section-title">Your bots</h2>
              {bots.map((b) => (
                <button
                  key={b.id}
                  type="button"
                  className={`sb-bot${page === 'bot' && activeBotId === b.id ? ' active' : ''}`}
                  onClick={() => onOpenBot(b.id)}
                  title={b.status === 'paused' ? `${b.name} (paused)` : b.status === 'error' ? `${b.name} (needs attention)` : b.name}
                >
                  <span className="sb-bot-initials">{initials(b.name)}</span>
                  <span className="sb-bot-name">{b.name}</span>
                  <span className={`sb-bot-dot is-${b.status}`} aria-hidden="true" />
                </button>
              ))}
            </div>
          )}
        </nav>
      )}

      {/* Chat history. Chats for the current org selection come first; chats
          from other selections follow under "Other organizations", labelled
          with their orgs, so switching orgs never makes history vanish. */}
      <div style={styles.historyList}>
        <div style={styles.recentHeaderRow}>
          <h2 style={styles.recentHeading}>Recent chats</h2>
          {otherScopeHistory.length > 0 && (
            <div style={styles.filterToggle} role="group" aria-label="Filter chats">
              <button
                type="button"
                style={{ ...styles.filterBtn, ...(historyFilter === 'scope' ? styles.filterBtnActive : {}) }}
                aria-pressed={historyFilter === 'scope'}
                title="Only chats for the organizations selected now"
                onClick={() => changeHistoryFilter('scope')}
              >
                Selected
              </button>
              <button
                type="button"
                style={{ ...styles.filterBtn, ...(historyFilter === 'all' ? styles.filterBtnActive : {}) }}
                aria-pressed={historyFilter === 'all'}
                title="Chats for every organization"
                onClick={() => changeHistoryFilter('all')}
              >
                All
              </button>
            </div>
          )}
        </div>

        {groupedHistory.length === 0 ? (
          <div style={styles.emptyHistory}>
            {otherScopeHistory.length === 0 ? (
              <span>No conversations yet</span>
            ) : (
              <>
                <span>No chats for {scopeDescription} yet.</span>
                {historyFilter === 'scope' && (
                  <button
                    type="button"
                    style={styles.emptyLink}
                    onClick={() => changeHistoryFilter('all')}
                  >
                    Show {otherScopeHistory.length} from other organizations
                  </button>
                )}
              </>
            )}
          </div>
        ) : (
          groupedHistory.map((group) => (
            <div key={group.section} style={styles.historyGroup}>
              <h3 style={styles.groupTitle}>{group.section}</h3>
              {group.items.map((item) => renderHistoryItem(item))}
            </div>
          ))
        )}

        {showOther && (
          <div style={styles.historyGroup}>
            <button
              type="button"
              style={styles.otherHeader}
              aria-expanded={!otherCollapsed}
              onClick={() => setOtherCollapsed((v) => !v)}
            >
              <span>Other organizations</span>
              <span style={styles.otherCount}>{otherScopeHistory.length}</span>
              <ChevronDown
                size={13}
                style={{ marginLeft: 'auto', transform: otherCollapsed ? 'rotate(-90deg)' : 'none', transition: 'transform 0.2s' }}
              />
            </button>
            {!otherCollapsed && otherScopeHistory.map((item) => renderHistoryItem(item, { showScope: true }))}
          </div>
        )}

        {historyHasMore && onLoadMoreHistory && (
          <button
            type="button"
            style={{ ...styles.emptyLink, padding: '8px 12px' }}
            onClick={onLoadMoreHistory}
            disabled={historyLoadingMore}
          >
            {historyLoadingMore ? 'Loading…' : 'Load older chats'}
          </button>
        )}
      </div>

      {/* Bottom Action */}
      <div style={styles.bottomSection}>
        <button
          className="control-btn"
          style={styles.backBtn}
          onClick={() => {
            const appUrl = (import.meta.env.VITE_ACCUTAX_APP_URL || 'http://localhost:5173').replace(/\/$/, '');
            window.location.href = `${appUrl}/`;
          }}
        >
          <ArrowLeft size={13} />
          Back to Dashboard
        </button>
      </div>

      {pendingDelete && (
        <div
          className="modal-overlay"
          onClick={() => setPendingDelete(null)}
          role="presentation"
        >
          <div
            className="modal-content"
            style={styles.deleteModal}
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-chat-title"
          >
            <h3 id="delete-chat-title" style={styles.deleteTitle}>Delete this chat?</h3>
            <p style={styles.deleteBody}>
              “{pendingDelete.title || 'This conversation'}” will be removed from Recent chats. This cannot be undone.
            </p>
            <div style={styles.deleteActions}>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setPendingDelete(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn"
                style={styles.deleteConfirm}
                onClick={() => {
                  const id = pendingDelete.id;
                  setPendingDelete(null);
                  if (onDeleteHistory) onDeleteHistory(id);
                }}
              >
                Delete
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

const styles = {
  sidebar: {
    width: '100%',
    height: '100%',
    display: 'flex',
    flexDirection: 'column',
    backgroundColor: 'var(--sidebar-bg, var(--surface-2))',
  },
  topSection: {
    padding: '14px 10px 10px',
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
  },
  brandRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
    padding: '4px 4px',
    marginBottom: '12px',
  },
  brandIcon: {
    width: '30px',
    height: '30px',
    backgroundColor: 'var(--accent-ink)',
    borderRadius: '50%',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  brandTextGroup: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
  },
  brandTitle: {
    fontSize: '0.875rem',
    fontWeight: 700,
    color: 'var(--ink)',
    lineHeight: 1,
  },
  brandSubtitle: {
    fontSize: '0.65rem',
    color: 'var(--ink-soft)',
    lineHeight: 1,
  },
  newSessionBtn: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'flex-start',
    gap: '10px',
    width: '100%',
    height: '36px',
    padding: '0 12px',
    background: 'linear-gradient(115deg, var(--brand-deep, #0A5C52) 60%, var(--brand, #109383))',
    color: 'var(--surface)',
    border: 'none',
    borderRadius: '18px',
    fontWeight: 600,
    fontSize: '0.8125rem',
    cursor: 'pointer',
    marginBottom: '8px',
    boxShadow: '0 2px 4px rgba(10, 92, 82, 0.2)',
  },
  tenantBtn: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    width: '100%',
    height: '36px',
    padding: '0 12px',
    backgroundColor: 'var(--surface-2)',
    border: '1px solid var(--border-soft)',
    borderRadius: 'var(--radius-md)',
    cursor: 'pointer',
  },
  tenantName: {
    fontSize: '0.8125rem',
    fontWeight: 500,
    color: 'var(--ink)',
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
  },
  dropdownContainer: {
    position: 'relative',
    width: '100%',
  },
  dropdownMenu: {
    position: 'absolute',
    top: '100%',
    left: 0,
    width: '100%',
    backgroundColor: 'var(--surface)',
    border: '1px solid var(--border)',
    borderRadius: 'var(--radius-md)',
    marginTop: '6px',
    zIndex: 50,
    overflow: 'hidden',
    animation: 'menuIn var(--dur-base) var(--ease)',
    transformOrigin: 'top left',
  },
  recommendedBadge: {
    fontSize: '0.65rem',
    color: 'var(--accent)',
    fontWeight: 600,
    marginLeft: 'auto',
    marginRight: '6px',
    alignSelf: 'center',
  },
  modelItemSelected: {
    background: 'var(--surface-2, rgba(127,127,127,0.12))',
  },
  modelItem: {
    width: '100%',
    border: 'none',
    background: 'transparent',
    textAlign: 'left',
    font: 'inherit',
    color: 'inherit',
    padding: '8px 10px',
    display: 'flex',
    alignItems: 'flex-start',
    gap: '10px',
    cursor: 'pointer',
    transition: 'background-color var(--dur-fast) var(--ease)',
  },
  modelIconWrapper: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
    marginTop: '2px',
    width: '16px',
  },
  modelIcon: {
    marginTop: '2px',
    flexShrink: 0,
  },
  modelTextGroup: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    minWidth: 0,
  },
  modelTitle: {
    fontSize: '0.8125rem',
    fontWeight: 500,
    color: 'var(--ink)',
  },
  modelDesc: {
    fontSize: '0.6875rem',
    color: 'var(--ink-soft)',
    lineHeight: 1.3,
  },
  historyList: {
    flex: 1,
    overflowY: 'auto',
    padding: '6px 8px',
  },
  recentHeaderRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '8px',
    margin: '6px 8px 10px',
  },
  recentHeading: {
    fontSize: '0.875rem',
    fontWeight: 500,
    color: 'var(--ink)',
    margin: 0,
    letterSpacing: '-0.01em',
  },
  filterToggle: {
    display: 'flex',
    padding: '2px',
    gap: '2px',
    borderRadius: '999px',
    border: '1px solid var(--border-soft)',
    backgroundColor: 'var(--surface-2)',
  },
  filterBtn: {
    border: 'none',
    background: 'none',
    cursor: 'pointer',
    padding: '2px 8px',
    borderRadius: '999px',
    fontSize: '0.6875rem',
    fontWeight: 500,
    color: 'var(--ink-soft)',
    lineHeight: 1.5,
  },
  filterBtnActive: {
    backgroundColor: 'var(--surface)',
    color: 'var(--ink)',
    boxShadow: '0 0 0 1px var(--border)',
  },
  emptyHistory: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    gap: '6px',
    padding: '28px 12px',
    color: 'var(--ink-faint)',
    fontSize: 'var(--text-sm)',
    textAlign: 'center',
    lineHeight: 1.4,
  },
  emptyLink: {
    border: 'none',
    background: 'none',
    cursor: 'pointer',
    padding: 0,
    color: 'var(--accent)',
    fontSize: 'var(--text-sm)',
    fontWeight: 500,
  },
  otherHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    width: 'calc(100% - 8px)',
    margin: '14px 4px 6px',
    padding: '4px',
    border: 'none',
    borderTop: '1px solid var(--border-soft)',
    paddingTop: '12px',
    background: 'none',
    cursor: 'pointer',
    fontSize: '0.75rem',
    fontWeight: 650,
    color: 'var(--ink-soft)',
    letterSpacing: '0.04em',
    textTransform: 'uppercase',
  },
  otherCount: {
    fontSize: '0.6875rem',
    fontWeight: 500,
    color: 'var(--ink-faint)',
    letterSpacing: 0,
  },
  historyText: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    flex: 1,
    minWidth: 0,
  },
  historyItemWithScope: {
    minHeight: '44px',
    padding: '6px 10px',
  },
  historyItemLocked: {
    opacity: 0.5,
    cursor: 'not-allowed',
  },
  scopeLabel: {
    display: 'flex',
    alignItems: 'center',
    gap: '4px',
    minWidth: 0,
    fontSize: '0.6875rem',
    color: 'var(--ink-faint)',
    lineHeight: 1.2,
  },
  scopeLabelText: {
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
  },
  historyGroup: {
    marginBottom: '10px',
  },
  groupTitle: {
    fontSize: '0.75rem',
    fontWeight: 650,
    color: 'var(--ink-soft)',
    margin: '10px 8px 6px',
    letterSpacing: '0.04em',
    textTransform: 'uppercase',
  },
  // Rounded rectangle row, matching modern chat apps (ChatGPT/Gemini).
  historyItem: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    cursor: 'pointer',
    padding: '7px 10px',
    minHeight: '34px',
    boxSizing: 'border-box',
    borderRadius: 'var(--radius-sm, 8px)',
  },
  pinnedIndicator: {
    color: 'var(--ink-soft)',
    transform: 'rotate(45deg)',
    flexShrink: 0,
  },
  menuDivider: {
    height: '1px',
    backgroundColor: 'var(--border)',
    margin: '4px 0',
  },
  historyTitleActive: {
    color: 'var(--ink)',
    fontWeight: 500,
  },
  historyDeleteBtn: {
    background: 'none',
    border: 'none',
    cursor: 'pointer',
    padding: 0,
    width: '24px',
    height: '24px',
    marginLeft: 'auto',
    flexShrink: 0,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    borderRadius: 'var(--radius-sm)',
  },
  historyTitle: {
    fontSize: '0.875rem',
    fontWeight: 400,
    color: 'var(--ink-soft)',
    lineHeight: 1.3,
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    flex: 1,
    minWidth: 0,
  },
  deleteModal: {
    maxWidth: '420px',
    padding: '24px',
  },
  deleteTitle: {
    margin: '0 0 8px',
    fontSize: '1.05rem',
    fontWeight: 700,
    color: 'var(--ink)',
  },
  deleteBody: {
    margin: '0 0 20px',
    fontSize: '0.875rem',
    lineHeight: 1.45,
    color: 'var(--ink-soft)',
  },
  deleteActions: {
    display: 'flex',
    justifyContent: 'flex-end',
    gap: '10px',
  },
  deleteConfirm: {
    backgroundColor: '#dc2626',
    color: '#fff',
  },
  bottomSection: {
    padding: '8px',
    borderTop: '1px solid var(--border-soft)',
  },
  backBtn: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '10px',
    width: '100%',
    height: '38px',
    padding: '0 16px',
    backgroundColor: 'var(--surface-2)',
    border: '1px solid var(--border-soft)',
    borderRadius: 'var(--radius-md)',
    color: 'var(--ink-soft)',
    fontSize: 'var(--text-sm)',
    fontWeight: 500,
    cursor: 'pointer',
  }
};
