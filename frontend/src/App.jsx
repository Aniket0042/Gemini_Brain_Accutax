import React, { useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback } from 'react';
import { sessionClient,tabStorage,AUTH_MODE } from './auth/session';
import { QueryInput } from './components/QueryInput';
import { ContextWindowButton } from './components/ContextWindowMeter';
import { ResponseView } from './components/ResponseView';
import { TenantLoginModal } from './components/TenantLoginModal';
import { Sidebar } from './components/Sidebar';
import { Header } from './components/Header';
import { TenantSwitcher } from './components/TenantSwitcher';
import { AiTopBar } from './components/AiTopBar';
import { IntroSuggestions } from './components/IntroSuggestions';
import { ModelHealthModal } from './components/ModelHealthModal';
import { AnswerCanvas } from './components/canvas/AnswerCanvas';
import { applySessionOrgNames } from './auth/org-names.mjs';
import { fetchQueryResponse, streamQueryResponse, fetchTenants, fetchModelCatalog, fetchSessionMessages, createChatSession, deleteChatSession, listChatSessions, renameChatSession, fetchUploadConfig, fetchPrivacyAccess, fetchUsage, fetchAgents, fetchGmailStatus, fetchOutlookStatus, fetchFileStatus, fetchGlance, fetchMyUsage, fetchLibrary } from './services/api';
import { parseMention } from './components/AgentsPanel';
import { newAgentRun, applyAgentStep } from './components/AgentRun';
import { readAgentRuns, recordAgentRun } from './services/agentRuns';
import { dismissedKeys } from './services/findings';
import { UsageModal } from './components/UsageModal';
import { worstOwner, leftTodayText } from './components/UsageMeter';
import { BotsMenu } from './components/BotsMenu';
import { IncognitoToggle } from './components/IncognitoToggle';
import { LibraryPage } from './components/LibraryPage';
import { ReportRail, sessionReports } from './components/ReportRail';
import { GlancePanel } from './components/GlancePanel';
import { TokenUse } from './components/TokenUse';
import { glanceRows, needsLook } from './components/glance';
import { PrivacySnapshotsModal } from './components/PrivacySnapshotsModal';
import { ConnectorsModal, CONNECTORS } from './components/ConnectorsModal';
import { chipsFromBlocks, kindGroup } from './services/attachments';
import { clearUploadBlobs } from './services/uploadBlobs';
import { FilePreviewPanel, ImageLightbox } from './components/FilePreview';
import { Trash2, Bot, X } from 'lucide-react';
import { isSessionId, newSessionId } from './services/sessionId';
import { mergeServerSessions } from './services/historySync';
import { dropCards } from './sensitive';
import BotCreate from './components/bots/BotCreate';
import BotBuilderPage from './components/bots/BotBuilderPage';
import BotInbox from './components/bots/BotInbox';
import BotsHome from './components/bots/BotsHome';
import BotDetail from './components/bots/BotDetail';
import {
  listBots, updateBot, deleteBot,
  fetchUserBots, deleteBotOnServer, pauseBotOnServer, resumeBotOnServer, migrateLocalBotsToServer,
  fetchBotInbox, markBotInboxSeen, dismissBotFinding, undismissBotFinding,
  fetchBotsSummary, fetchBotAgents,
  createDraftFromTemplate, createDraftFromChat
} from './services/bots';
import { setBotAgents } from './components/bots/botText';

// Minimal fallback shown only until /api/v1/tenants responds. Deliberately
// carries no figures: the previous version described specific invoice counts
// and AED totals for a dataset this deployment is not necessarily connected
// to, which read as real data while being unverifiable.
function extractCanvasPayload(conversation) {
  for (let i = (conversation || []).length - 1; i >= 0; i -= 1) {
    const msg = conversation[i];
    if (msg.role !== 'assistant' || msg.isStreaming) continue;
    const blocks = msg.responseData?.blocks;
    if (!Array.isArray(blocks)) continue;
    const canvas = blocks.find((b) => b.type === 'canvas');
    const artifact = blocks.find((b) => b.type === 'artifact');
    if (canvas || artifact) {
      const artifacts = blocks.filter((b) => b.type === 'artifact');
      return { spec: canvas?.spec || null, artifact: artifact || artifacts[0] || null, artifacts };
    }
  }
  return null;
}

const DEFAULT_ORGANIZATIONS = [];

function mapWidgetConversation(turns = []) {
  return turns.map((msg) => {
    if (msg.role === 'user') {
      return { role: 'user', content: msg.content, timestamp: msg.timestamp || Date.now() };
    }
    return {
      role: 'assistant',
      isStreaming: false,
      streamingText: msg.content || '',
      tableData: msg.tableMarkdown || '',
      responseData: {
        answer: msg.content || '',
        table_markdown: msg.tableMarkdown || '',
      },
      timestamp: msg.timestamp || Date.now(),
    };
  });
}

function mapApiTranscript(messages = [], contextWindow = null, tokenUsage = null) {
  const mapped = messages.map((msg) => {
    if (msg.role === 'user') {
      const attachments = chipsFromBlocks(msg.blocks); // the files this question carried
      return {
        role: 'user',
        content: msg.content,
        timestamp: msg.created_at ? Date.parse(msg.created_at) : Date.now(),
        ...(attachments.length ? { attachments } : {}),
      };
    }
    const blocks = Array.isArray(msg.blocks) ? msg.blocks : [];
    return {
      role: 'assistant',
      isStreaming: false,
      streamingText: msg.content || '',
      tableData: '',
      responseData: {
        answer: msg.content || '',
        table_markdown: '',
        blocks,
      },
      timestamp: msg.created_at ? Date.parse(msg.created_at) : Date.now(),
    };
  });
  // The meter reads the latest assistant turn's context_window: give a reopened thread its saved total.
  if (contextWindow) {
    const last = mapped.map((m) => m.role).lastIndexOf('assistant');
    if (last >= 0) mapped[last].responseData.context_window = contextWindow;
  }
  // "This chat" in the token popover adds up each answer's token_usage. Saved answers do not keep theirs, so the
  // chat's total so far (from the usage records) goes on the last answer; new answers then add their own.
  if (tokenUsage) {
    const last = mapped.map((m) => m.role).lastIndexOf('assistant');
    if (last >= 0) mapped[last].responseData.token_usage = tokenUsage;
  }
  return mapped;
}

const DELETED_SESSIONS_KEY = 'accutax_deleted_sessions';
const ACTIVE_SESSION_KEY = 'accutax_active_session';
// One list across every org scope, so a busy org must not evict the history
// of the others.
const HISTORY_LIMIT = 100;
// The browser copy of the sidebar is only a cache for a fast first paint; the
// server's thread list is the truth. Full transcripts are cached for the newest
// chats only, so the cache stays well inside the browser's storage quota.
const HISTORY_CACHE_TRANSCRIPTS = 20;
const HISTORY_PAGE_SIZE = 30;
// A tab that comes back into view re-reads the list at most this often.
const HISTORY_REFRESH_MS = 60_000;

function saveHistoryCache(list) {
  try {
    const trimmed = (list || []).slice(0, HISTORY_LIMIT).map((e, i) =>
      i < HISTORY_CACHE_TRANSCRIPTS || !isSessionId(e.sessionId) ? e : { ...e, conversation: undefined });
    saveHistoryCache(trimmed);
  } catch { /* quota: the server still has every chat */ }
}

const CANVAS_WIDTH_KEY = 'accutax_canvas_width';
const CANVAS_WIDTH_MIN = 360;
const CANVAS_WIDTH_MAX = 920;
const CANVAS_WIDTH_DEFAULT = 480;
const SENSITIVE_QUERY_KEYS = ['code', 'orgId', 'sessionId', 'currentPage', 'activeYear', 'contactName', 'bankAccount'];

function readCanvasWidth() {
  try {
    const n = Number(localStorage.getItem(CANVAS_WIDTH_KEY));
    if (Number.isFinite(n) && n >= CANVAS_WIDTH_MIN && n <= CANVAS_WIDTH_MAX) return n;
  } catch {
    /* ignore */
  }
  return CANVAS_WIDTH_DEFAULT;
}

function readDeletedSessions() {
  try {
    const raw = tabStorage.getItem(DELETED_SESSIONS_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(arr) ? arr : []);
  } catch {
    return new Set();
  }
}

function rememberDeletedSession(sessionId) {
  if (!sessionId) return;
  const next = readDeletedSessions();
  next.add(sessionId);
  try {
    tabStorage.setItem(DELETED_SESSIONS_KEY, JSON.stringify([...next]));
  } catch {
    /* ignore quota */
  }
}

function allowedDashboardOrigin() {
  try {
    return new URL(import.meta.env.VITE_ACCUTAX_APP_URL || 'http://localhost:5173').origin;
  } catch {
    return 'http://localhost:5173';
  }
}

function originAliases(origin) {
  try {
    const url = new URL(origin);
    const hosts = new Set([url.hostname]);
    if (url.hostname === 'localhost') hosts.add('127.0.0.1');
    if (url.hostname === '127.0.0.1') hosts.add('localhost');
    const port = url.port ? `:${url.port}` : '';
    return [...hosts].map((host) => `${url.protocol}//${host}${port}`);
  } catch {
    return [origin];
  }
}

/**
 * Consume the context-only ticket from the dashboard before the app renders.
 */
function takeHandoffCode() {
  try {
    const params = new URLSearchParams(window.location.search);
    const code = params.get('context');
    if (code === null) return null;
    params.delete('context');
    const query = params.toString();
    window.history.replaceState(null, '', window.location.pathname + (query ? `?${query}` : '') + window.location.hash);
    return /^[A-Za-z0-9_-]{43}$/.test(code) ? code : null;
  } catch {
    return null;
  }
}
const HANDOFF_CODE = takeHandoffCode();
let handoffExchangePromise = null;

function sanitizeSensitiveQueryParams({ includeHandoff = false } = {}) {
  try {
    const url = new URL(window.location.href);
    const keys = includeHandoff ? [...SENSITIVE_QUERY_KEYS, 'handoff','context'] : SENSITIVE_QUERY_KEYS;
    let changed = false;
    for (const key of keys) {
      if (url.searchParams.has(key)) {
        url.searchParams.delete(key);
        changed = true;
      }
    }
    if (!changed) return;
    const qs = url.searchParams.toString();
    window.history.replaceState({}, '', `${url.pathname}${qs ? `?${qs}` : ''}${url.hash}`);
  } catch {
    /* ignore */
  }
}

// The sorted org ids a saved chat belongs to, as a comparable key. Entries
// saved before multi-org support carry only organizationId.
function entryScopeKey(entry) {
  const ids = entry?.organizationIds?.length
    ? entry.organizationIds
    : (entry?.organizationId != null ? [entry.organizationId] : []);
  return [...new Set(ids.map(Number))].sort((a, b) => a - b).join(',');
}

function entryScopeIds(entry) {
  const key = entryScopeKey(entry);
  return key ? key.split(',').map(Number) : [];
}

const tenantIdOf = (t) => Number(t?.id ?? t?.organization_id);
const tenantNameOf = (t) =>
  t?.display_name || t?.name || t?.org_name || `Organization ${tenantIdOf(t)}`;

function readSavedOrgIds() {
  try {
    const saved = JSON.parse(tabStorage.getItem('gemini_brain_active_orgs') || '[]');
    return Array.isArray(saved) ? saved.map(String) : [];
  } catch {
    return [];
  }
}

// Multi-select is offered only when the backend enables it and allows more
// than one org per query; anything else is the single-org dropdown.
function multiOrgFlags(data) {
  const max = Number(data?.max_orgs_per_query) || 1;
  const enabled = Boolean(data?.multi_org_enabled) && max > 1;
  return { enabled, max: enabled ? max : 1 };
}

function stripSessionIdFromUrl() {
  sanitizeSensitiveQueryParams({ includeHandoff: true });
}

// Questions that name no figure, so they are always true to offer; the person's own data-driven ones come first.
const GENERIC_SUGGESTIONS = [
  'How much VAT do I owe this quarter?',
  'Who owes me money right now?',
  'What were my biggest expenses last month?',
  'Show my profit and loss for this quarter',
];

export default function App({sessionProfile,onSessionLogout,initialHandoff=null}) {
  // Current Authenticated User & Token State
  const [currentUser] = useState(()=>({user_id:sessionProfile.user.id,email:sessionProfile.user.email,name:sessionProfile.user.name,authenticated:true}));

  // Active Tenant Context State
  const [activeTenant, setActiveTenant] = useState(null);
  const [availableTenants, setAvailableTenants] = useState(DEFAULT_ORGANIZATIONS);
  // Every org the next query covers. activeTenant stays the first of them, so
  // the single-org code paths below keep working unchanged.
  const [selectedOrgIds, setSelectedOrgIds] = useState([]);
  const [multiOrg, setMultiOrg] = useState({ enabled: false, max: 1 });

  // Bots modal & list state (Phase 1 & Phase 2)
  // The builder page's starting point: {initial: draft response, botId, botStatus} (botId set when editing).
  const [builderInit, setBuilderInit] = useState(null);
  const [botsNotice, setBotsNotice] = useState('');
  const [bots, setBots] = useState([]);
  const [botInbox, setBotInbox] = useState({ unread_count: 0, bots_count: 0, runs: [], findings: [] });
  // Which page fills the main area: 'chat', 'bots' (home), 'bot' (activeBotId), 'inbox', 'new' or 'builder'.
  const [page, setPage] = useState('chat');
  const [activeBotId, setActiveBotId] = useState(null);
  const [botsSummary, setBotsSummary] = useState(null);
  // Bumped when the bot agents load, so the bot pages re-render with their words (botText keeps them).
  const [, setBotAgentsLoaded] = useState(0);

  const reloadInbox = async () => {
    const token = currentUser?.authenticated;
    if (!token) return;
    try {
      const data = await fetchBotInbox(token);
      setBotInbox(data || { unread_count: 0, bots_count: 0, runs: [], findings: [] });
    } catch (e) {
      console.warn('Failed to fetch bot inbox:', e);
    }
  };

  const reloadBots = async () => {
    const token = currentUser?.authenticated;
    if (token) {
      // The agents' words load on their own, so the bot pages have them even when the bot list does not load.
      fetchBotAgents(token).then((r) => { setBotAgents(r.agents); setBotAgentsLoaded((n) => n + 1); }).catch(() => null);
      try {
        await migrateLocalBotsToServer(token);
        const serverBots = await fetchUserBots(token);
        setBots(serverBots);
        await reloadInbox();
        fetchBotsSummary(token).then(setBotsSummary).catch(() => null);
        return;
      } catch (e) {
        console.warn('Failed to fetch server bots:', e);
      }
    }
    setBots(listBots());
  };

  const handleDismissFinding = async (botId, key, note = '', supplier = '') => {
    const token = currentUser?.authenticated;
    if (!token) return;
    try {
      await dismissBotFinding(botId, key, note, supplier, token);
      await reloadInbox();
    } catch (e) {
      console.warn('Failed to dismiss finding:', e);
    }
  };

  const handleUndismissFinding = async (botId, key) => {
    const token = currentUser?.authenticated;
    if (!token) return;
    try {
      await undismissBotFinding(botId, key, token);
      await reloadInbox();
    } catch (e) {
      console.warn('Failed to restore finding:', e);
    }
  };

  const handleMarkInboxSeen = async () => {
    const token = currentUser?.authenticated;
    if (!token) return;
    try {
      await markBotInboxSeen(token);
      await reloadInbox();
    } catch (e) {
      console.warn('Failed to mark inbox read:', e);
    }
  };

  useEffect(() => {
    reloadBots();
  }, [currentUser?.authenticated]);

  const handleOpenBots = () => {
    reloadBots();
    setPage('bots');
  };

  const handleOpenBot = (id) => {
    setActiveBotId(id);
    setPage('bot');
  };

  const handleOpenBotInbox = () => {
    reloadInbox();
    setPage('inbox');
  };

  // "Ask AccuTax" on an inbox finding: the bot's own agent (VAT, AP, AR) explains it in a chat, from what the bot found.
  const handleAskAboutFinding = (f) => {
    const bills = (f.detail?.bills || []).map((b) => [b.number, b.party, b.date].filter(Boolean).join(', ')).join('; ');
    const about = { ap: 'my payables', ar: 'my receivables and collections' }[f.agent] || 'my VAT return';
    const question = `My bot ${f.bot_name} flagged this: ${f.rule_text || f.rule}. ${f.detail?.why || ''}`
      + `${bills ? ` Documents: ${bills}.` : ''} Explain what it means for ${about} and what I should do.`;
    setPage('chat');
    handleSubmitQuery(question, { agent: ['ap', 'ar'].includes(f.agent) ? f.agent : 'vat' });
  };

  // New bot: the Create page; a template or a chat question goes straight to the builder with its draft.
  const handleStartNewBot = async (startConfig = { mode: 'blank' }) => {
    const token = currentUser?.authenticated || '';
    setBotsNotice('');
    if (startConfig.mode !== 'template' && startConfig.mode !== 'chat') {
      setPage('new');
      return;
    }
    try {
      const res = startConfig.mode === 'template'
        ? await createDraftFromTemplate(startConfig.templateId, scopeOrgIds, token)
        : await createDraftFromChat(startConfig.question, startConfig.agent || 'vat', scopeOrgIds, token);
      setBuilderInit({ initial: res, botId: null, botStatus: null, fromChat: startConfig.mode === 'chat' });
      setPage('builder');
    } catch (e) {
      setBotsNotice(e.message || 'Could not start the bot. Describe it in one sentence instead.');
      setPage('new');
    }
  };

  // Saved: an edited bot opens its page; a new bot introduces itself in chat with its first run. Made from a chat
  // answer, it joins that chat; otherwise it starts a new one.
  const handleBuilderDone = (botId, info = {}) => {
    const fromChat = builderInit?.fromChat;
    // Go to where the user lands first; the bots list reloads in the background.
    if (!info.created) {
      setActiveBotId(botId);
      setPage('bot');
    } else {
      const intro = { role: 'bot_intro', bot: info.bot, run: info.run || {}, timestamp: Date.now() };
      if (!fromChat) handleClearConversation();
      setConversation((prev) => [...(fromChat ? prev : []), intro]);
      setHistoryDirty(true);
      setPage('chat');
    }
    setBuilderInit(null);
    reloadBots();
  };

  const handleToggleBot = async (id) => {
    const target = bots.find((b) => b.id === id);
    if (!target) return;
    const token = currentUser?.authenticated;
    if (token) {
      try {
        if (target.status === 'active') {
          await pauseBotOnServer(id, token);
        } else {
          await resumeBotOnServer(id, token);
        }
        await reloadBots();
        return;
      } catch (e) {
        console.warn('Server toggle failed, falling back to local:', e);
      }
    }
    const newStatus = target.status === 'active' ? 'paused' : 'active';
    updateBot(id, { status: newStatus });
    setBots(listBots());
  };

  const handleDeleteBot = async (id) => {
    const token = currentUser?.authenticated;
    if (token) {
      try {
        await deleteBotOnServer(id, token);
        await reloadBots();
        return;
      } catch (e) {
        console.warn('Server delete failed, falling back to local:', e);
      }
    }
    deleteBot(id);
    setBots(listBots());
  };

  const handleEditBot = (bot) => {
    setBuilderInit({
      initial: { draft: bot.draft, issues: [], next_runs: [], monthly_credits: bot.monthly_credits || 0 },
      botId: bot.id,
      botStatus: bot.status,
    });
    setPage('builder');
  };

  const activeOrgId = activeTenant?.organization_id ?? activeTenant?.id ?? null;
  const scopeOrgIds = useMemo(() => {
    const ids = selectedOrgIds.length
      ? selectedOrgIds
      : (activeOrgId != null && activeOrgId !== '' ? [activeOrgId] : []);
    return [...new Set(ids.map(Number))].sort((a, b) => a - b);
  }, [selectedOrgIds, activeOrgId]);
  const scopeKey = scopeOrgIds.join(',');
  useEffect(() => {
    setAgentRuns(readAgentRuns(scopeKey));
  }, [scopeKey]);

  // activeTenant is also set outside the switcher (login, handoff, the tenant
  // modal). Any org chosen that way replaces a multi-org selection it is not
  // part of, so the two can never disagree.
  useEffect(() => {
    if (activeOrgId == null || activeOrgId === '') {
      setSelectedOrgIds((prev) => (prev.length ? [] : prev));
      return;
    }
    setSelectedOrgIds((prev) =>
      prev.map(String).includes(String(activeOrgId)) ? prev : [Number(activeOrgId)],
    );
  }, [activeOrgId]);

  // UI Modals State
  const [showAuthModal, setShowAuthModal] = useState(false);
  const [showHealthModal, setShowHealthModal] = useState(false);
  const [showPrivacy, setShowPrivacy] = useState(false);
  const [privacyAccess, setPrivacyAccess] = useState({ admin: false });
  // AI usage of the chosen organizations' buckets (null when usage tracking is off).
  const [usage, setUsage] = useState(null);
  // Gmail (read only): the popup, the status, and the result Google's sign-in came back with (?gmail=…).
  // The Connectors page (page === 'connectors'), opened from the composer's + menu. connectorFirst is the connector
  // to show first (after a sign-in returned), or '' for the list.
  const [connectorFirst, setConnectorFirst] = useState('');
  const openConnectors = (key = '') => { setConnectorFirst(key); setPage('connectors'); };
  const [gmailStatus, setGmailStatus] = useState({ available: false, connected: false });
  const [gmailNotice, setGmailNotice] = useState('');
  // Outlook: the same, for Microsoft's sign-in (?outlook=…).
  const [outlookStatus, setOutlookStatus] = useState({ available: false, connected: false });
  const [outlookNotice, setOutlookNotice] = useState('');
  // SharePoint and Google Drive (read only): one popup, a tab each, and the result the sign-in came back with
  // (?sharepoint=… / ?gdrive=…).
  const [filesStatus, setFilesStatus] = useState({
    sharepoint: { available: false, connected: false }, gdrive: { available: false, connected: false },
  });
  const [filesNotice, setFilesNotice] = useState('');
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const which = ['sharepoint', 'gdrive'].find((k) => params.get(k));
    if (!which) return;
    const label = which === 'gdrive' ? 'Google Drive' : 'SharePoint';
    const message = params.get(`${which}_message`) || '';
    setFilesNotice(params.get(which) === 'connected' ? `${label} is connected.` : message || `${label} was not connected.`);
    setConnectorFirst(which);
    setPage('connectors');
    params.delete(which);
    params.delete(`${which}_message`);
    const rest = params.toString();
    window.history.replaceState(null, '', `${window.location.pathname}${rest ? `?${rest}` : ''}${window.location.hash}`);
  }, []);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const result = params.get('outlook');
    if (!result) return;
    const message = params.get('outlook_message') || '';
    setOutlookNotice(result === 'connected' ? 'Outlook is connected.' : message || 'Outlook was not connected.');
    setConnectorFirst('outlook');
    setPage('connectors');
    params.delete('outlook');
    params.delete('outlook_message');
    const rest = params.toString();
    window.history.replaceState(null, '', `${window.location.pathname}${rest ? `?${rest}` : ''}${window.location.hash}`);
  }, []);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const result = params.get('gmail');
    if (!result) return;
    const message = params.get('gmail_message') || '';
    setGmailNotice(result === 'connected' ? 'Gmail is connected.' : message || 'Gmail was not connected.');
    setConnectorFirst('gmail');
    setPage('connectors');
    params.delete('gmail');
    params.delete('gmail_message');
    const rest = params.toString();
    window.history.replaceState(null, '', `${window.location.pathname}${rest ? `?${rest}` : ''}${window.location.hash}`);
  }, []);

  // Execution & Streaming State
  const [isLoading, setIsLoading] = useState(false);
  const [isStreaming, setIsStreaming] = useState(true);
  // Questions still being answered, one per chat, keyed by the chat's session id:
  // { controller, historyId, convo }. `convo` is that chat's own copy of the conversation, so a
  // chunk always lands in the chat that asked, even after the user has switched to another chat.
  const runsRef = useRef(new Map());
  // Session ids with an answer in progress (sidebar dot; the composer of an open running chat).
  const [runningSessions, setRunningSessions] = useState(() => new Set());
  useEffect(() => () => {
    runsRef.current.forEach((run) => run.controller?.abort());
    runsRef.current.clear();
  }, []);
  const markRunning = (sid, on) => setRunningSessions((prev) => {
    if (prev.has(sid) === on) return prev;
    const next = new Set(prev);
    if (on) next.add(sid); else next.delete(sid);
    return next;
  });
  const [responseData, setResponseData] = useState(null);
  const [streamLogs, setStreamLogs] = useState([]);
  // Incognito chat: not listed or saved in history, and deleted from the server when the person leaves it.
  const [incognito, setIncognito] = useState(false);
  const incognitoRef = useRef(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => typeof window !== 'undefined' && window.innerWidth < 760);

  // External UI context from the dashboard widget (postMessage), never the URL.
  const [uiContext, setUiContext] = useState(null);

  // Theme: 'system' follows the OS, 'light'/'dark' are explicit overrides.
  // Stamped onto <html> as data-theme so index.css's two dark-mode blocks
  // both key off the same attribute the toggle in Header.jsx writes.
  const [theme, setTheme] = useState(() => localStorage.getItem('accutax_theme') || 'system');

  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'system') {
      root.removeAttribute('data-theme');
    } else {
      root.setAttribute('data-theme', theme);
    }
    localStorage.setItem('accutax_theme', theme);
  }, [theme]);

  const cycleTheme = () => {
    setTheme((prev) => (prev === 'system' ? 'light' : prev === 'light' ? 'dark' : 'system'));
  };

  // The agent answers every chat; the user may pick which Claude model it uses
  // (GET /api/v1/models). The server checks the pick and hides the picker when
  // only one model is offered. Effort is not user-selectable.
  const [brief, setBrief] = useState(() => localStorage.getItem('accutax_brief') === '1');
  const [modelCatalog, setModelCatalog] = useState(null);
  // Specialist agents (GET /agents) and the one that answers the next question.
  const [agents, setAgents] = useState([]);
  const [activeAgent, setActiveAgent] = useState('accutax');
  // Each specialist's last run in this organization scope (this browser only), and the one working now.
  const [agentRuns, setAgentRuns] = useState({});
  const [runningAgent, setRunningAgent] = useState(null);
  // Whether this user may attach files, and the limits (GET /uploads/config). Off until the server says on.
  const [uploadConfig, setUploadConfig] = useState({ enabled: false });
  const [model, setModel] = useState(() => {
    try {
      return localStorage.getItem('accutax_model') || '';
    } catch {
      return '';
    }
  });

  // Conversation History List state
  const [conversation, setConversation] = useState([]);
  const [canvasOpen, setCanvasOpen] = useState(false);
  // A file attached in chat that is open for preview: a document beside the chat, an image over it.
  const [previewFile, setPreviewFile] = useState(null);
  const [lightboxFile, setLightboxFile] = useState(null);
  const [canvasSpec, setCanvasSpec] = useState(null);
  const [canvasArtifact, setCanvasArtifact] = useState(null);
  const [canvasArtifacts, setCanvasArtifacts] = useState([]);
  const [canvasWidth, setCanvasWidth] = useState(readCanvasWidth);

  useEffect(() => {
    try {
      localStorage.setItem(CANVAS_WIDTH_KEY, String(canvasWidth));
    } catch {
      /* ignore */
    }
  }, [canvasWidth]);
  const [widgetSessionId, setWidgetSessionId] = useState(() => {
    try {
      // Fresh widget handoff supplies the id via postMessage. Do not seed from
      // the URL (it is no longer a capability) and skip the last local id so
      // we do not flash the previous thread first.
      if (initialHandoff || new URLSearchParams(window.location.search).has('context')) return null;
      const id = tabStorage.getItem(ACTIVE_SESSION_KEY);
      if (id && readDeletedSessions().has(id)) return null;
      return isSessionId(id) ? id : null;
    } catch {
      return null;
    }
  });
  const widgetSessionIdRef = useRef(widgetSessionId);
  widgetSessionIdRef.current = widgetSessionId;
  const handoffAppliedRef = useRef(false);
  const lastHandoffSessionRef = useRef(null);
  const lastCanvasKeyRef = useRef(null);
  const [wantsAccutaxHandoff] = useState(() => HANDOFF_CODE !== null);
  const [handoffTimedOut, setHandoffTimedOut] = useState(false);
  const [handoffError, setHandoffError] = useState('');
  const [handoffSettled, setHandoffSettled] = useState(() => {
    try {
      return !HANDOFF_CODE && !initialHandoff;
    } catch {
      return true;
    }
  });

  // Persisted session history for sidebar — always sorted most-recently-active
  // first, so display order matches storage order regardless of how the
  // underlying array happened to be written.
  const [chatHistory, setChatHistory] = useState(() => {
    try {
      const saved = tabStorage.getItem('accutax_chat_history');
      const parsed = saved ? JSON.parse(saved) : [];
      return parsed.sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
    } catch { return []; }
  });

  // Which saved history entry (if any) the current conversation was loaded
  // from / already belongs to — lets us update that entry in place instead
  // of creating a duplicate "postcard" every time the session is put away.
  const [activeHistoryId, setActiveHistoryId] = useState(null);

  // True once the open conversation has real, unsaved activity (a message
  // sent) since it was loaded/created. Merely opening a saved session to look
  // at it must NOT touch its timestamp or reorder the list — only actually
  // talking in it should, exactly like every other chat app's session list.
  const [historyDirty, setHistoryDirty] = useState(false);
  const chatHistoryRef = useRef(chatHistory);
  chatHistoryRef.current = chatHistory;

  // The sidebar list comes from the server, so every device and browser shows
  // the same chats. The cached copy above paints first; this replaces it.
  const [historyPaging, setHistoryPaging] = useState({ hasMore: false, cursor: null, loading: false });
  const historySyncRef = useRef({ at: 0, busy: false });
  const syncHistoryFromServer = useCallback(async () => {
    if (!currentUser?.authenticated || historySyncRef.current.busy) return;
    historySyncRef.current = { at: Date.now(), busy: true };
    try {
      const data = await listChatSessions({ limit: HISTORY_PAGE_SIZE });
      const sessions = data?.sessions || [];
      setChatHistory((prev) => {
        const next = mergeServerSessions(prev, sessions, { prune: true, complete: !data?.has_more, deleted: readDeletedSessions() });
        saveHistoryCache(next);
        return next;
      });
      setHistoryPaging({ hasMore: Boolean(data?.has_more), cursor: data?.next_cursor || null, loading: false });
    } catch (err) {
      console.warn('Could not load chats from the server; showing the cached list:', err);
    } finally {
      historySyncRef.current.busy = false;
    }
  }, [currentUser?.authenticated]);

  const loadMoreHistory = useCallback(async () => {
    if (!historyPaging.hasMore || !historyPaging.cursor || historyPaging.loading) return;
    setHistoryPaging((p) => ({ ...p, loading: true }));
    try {
      const data = await listChatSessions({ limit: HISTORY_PAGE_SIZE, before: historyPaging.cursor });
      const sessions = data?.sessions || [];
      setChatHistory((prev) => {
        const next = mergeServerSessions(prev, sessions, { prune: true, complete: !data?.has_more, deleted: readDeletedSessions() });
        saveHistoryCache(next);
        return next;
      });
      setHistoryPaging({ hasMore: Boolean(data?.has_more), cursor: data?.next_cursor || null, loading: false });
    } catch (err) {
      console.warn('Could not load more chats:', err);
      setHistoryPaging((p) => ({ ...p, loading: false }));
    }
  }, [historyPaging]);

  useEffect(() => {
    syncHistoryFromServer();
    // Coming back to the tab picks up chats from other devices.
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return;
      if (Date.now() - historySyncRef.current.at < HISTORY_REFRESH_MS) return;
      syncHistoryFromServer();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [syncHistoryFromServer]);

  // An opened chat with no cached transcript shows a loader, not the home screen, until it arrives.
  const [threadLoading, setThreadLoading] = useState(false);
  // Never strand the reader on the loader if the transcript cannot be read.
  useEffect(() => {
    if (!threadLoading) return undefined;
    const timer = setTimeout(() => setThreadLoading(false), 10_000);
    return () => clearTimeout(timer);
  }, [threadLoading]);
  // Long chats open on their newest messages; older ones load on request.
  const [olderMessages, setOlderMessages] = useState(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const activeHistoryIdRef = useRef(activeHistoryId);
  useEffect(() => {
    activeHistoryIdRef.current = activeHistoryId;
  }, [activeHistoryId]);

  useEffect(() => {
    try {
      if (widgetSessionId) tabStorage.setItem(ACTIVE_SESSION_KEY, widgetSessionId);
      else tabStorage.removeItem(ACTIVE_SESSION_KEY);
    } catch {
      /* ignore */
    }
  }, [widgetSessionId]);

  useEffect(() => {
    sanitizeSensitiveQueryParams({ includeHandoff: false });
  }, []);

  useEffect(() => {
    const payload = extractCanvasPayload(conversation);
    if (!payload) return;
    const key = `${payload.spec?.generated_at || ''}:${payload.artifact?.id || payload.spec?.title || ''}`;
    if (key === lastCanvasKeyRef.current) return;
    lastCanvasKeyRef.current = key;
    setCanvasSpec(payload.spec);
    setCanvasArtifact(payload.artifact);
    setCanvasArtifacts(payload.artifacts || []);
    // Charts stay in the chat card. The canvas column opens only from Preview.
  }, [conversation]);

  // Auto-scroll target ref and container ref
  const scrollBottomRef = useRef(null);
  const chatScrollAreaRef = useRef(null);
  const isSwitchingSessionRef = useRef(false);

  // A context ticket transfers only the current user's authorized conversation, never login authority.
  useEffect(()=>{
    if(!HANDOFF_CODE)return;
    if(!handoffExchangePromise||handoffExchangePromise.userId!==currentUser.user_id){
      handoffExchangePromise={userId:currentUser.user_id,promise:sessionClient.json('ai/context/redeem',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ticket:HANDOFF_CODE})})};
    }
    let cancelled=false;
    handoffExchangePromise.promise.then(ctx=>{
      if(cancelled)return;
      applyWidgetHandoff({sessionId:ctx.session_id,orgId:ctx.organization_id,currentPage:ctx.current_page,conversation:ctx.conversation||[]});
      setHandoffSettled(true);stripSessionIdFromUrl();
    }).catch(reason=>{if(!cancelled){setHandoffError(reason.message);setHandoffTimedOut(true);setHandoffSettled(true);stripSessionIdFromUrl();}});
    return()=>{cancelled=true;};
  },[currentUser.user_id]);
  useEffect(()=>{loadUserTenants(undefined,currentUser);},[currentUser.user_id]);

  const notifyWidgetSessionDeleted = (sessionId) => {
    if (!sessionId) return;
    const payload = { type: 'accutax-session-deleted', sessionId };
    for (const origin of originAliases(allowedDashboardOrigin())) {
      try {
        window.opener?.postMessage(payload, origin);
      } catch {
        /* opener may be gone */
      }
    }
  };

  const applyWidgetHandoff = (data) => {
    if (!data) return;
    const incomingSessionId = data.sessionId || null;
    if (incomingSessionId && readDeletedSessions().has(incomingSessionId)) {
      handoffAppliedRef.current = true;
      setHandoffSettled(true);
      sanitizeSensitiveQueryParams({ includeHandoff: true });
      return;
    }
    const alreadyThisSession =
      handoffAppliedRef.current &&
      incomingSessionId &&
      incomingSessionId === lastHandoffSessionRef.current;
    if (alreadyThisSession) {
      sanitizeSensitiveQueryParams({ includeHandoff: true });
      return;
    }
    if (isSessionId(incomingSessionId)) setWidgetSessionId(incomingSessionId);
    lastHandoffSessionRef.current = incomingSessionId;
    if (data.orgId) {
      tabStorage.setItem('gemini_brain_active_org', String(data.orgId));
    }
    if (data.currentPage || data.activeYear || data.contactName || data.bankAccount) {
      setUiContext({
        active_year: data.activeYear || null,
        current_page: data.currentPage || null,
        contact_name: data.contactName || null,
        bank_account: data.bankAccount || null,
      });
    }
    const mapped = mapWidgetConversation(data.conversation || []);
    handoffAppliedRef.current = true;
    setHandoffSettled(true);
    sanitizeSensitiveQueryParams({ includeHandoff: true });
    if (mapped.length === 0) {
      return;
    }
    setConversation(mapped);
    setHistoryDirty(true);
    const firstUserMsg = mapped.find((m) => m.role === 'user');
    const lastAssistant = [...mapped].reverse().find((m) => m.role === 'assistant');
    setChatHistory((prev) => {
      const existingIdx = incomingSessionId
        ? prev.findIndex((e) => e.sessionId === incomingSessionId)
        : -1;
      const entryId = existingIdx !== -1 ? prev[existingIdx].id : Date.now();
      setActiveHistoryId(entryId);
      const entryData = {
        id: entryId,
        sessionId: incomingSessionId,
        title: (firstUserMsg?.content || 'Widget chat').slice(0, 50),
        preview: (lastAssistant?.streamingText || '').slice(0, 60) || 'Continued from dashboard',
        timestamp: new Date().toISOString(),
        conversation: mapped,
        organizationId: data.orgId ?? null,
      };
      const withEntry = existingIdx !== -1
        ? prev.map((e, i) => (i === existingIdx ? { ...e, ...entryData } : e))
        : [entryData, ...prev];
      const updated = withEntry
        .sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
      saveHistoryCache(updated);
      return updated;
    });
  };

  // Legacy sign-in (VM): the dashboard widget's postMessage handoff, received by LegacySessionRoot.
  useEffect(() => {
    if (!initialHandoff) return;
    applyWidgetHandoff(initialHandoff);
    setHandoffSettled(true);
    stripSessionIdFromUrl();
  }, [initialHandoff]);

  useEffect(() => {
    if (widgetSessionId) return undefined;
    if (!handoffSettled) return undefined;
    setWidgetSessionId(newSessionId());
    return undefined;
  }, [widgetSessionId, handoffSettled]);

  // Create the session row first, then load messages. Fetching a brand-new
  // UUID before POST finishes 404s; treating that 404 as "mint another id"
  // produced an unbounded create/404 loop.
  useEffect(() => {
    if (!widgetSessionId || !currentUser?.authenticated || !activeTenant?.organization_id) {
      return undefined;
    }
    let cancelled = false;
    (async () => {
      try {
        if (readDeletedSessions().has(widgetSessionId)) {
          stripSessionIdFromUrl();
          setWidgetSessionId(null);
          return;
        }
        // Read the transcript while the thread is ensured: one round trip, not two.
        const early = fetchSessionMessages(widgetSessionId, currentUser.authenticated).catch(() => null);
        await createChatSession(
          scopeOrgIds.length > 1 ? scopeOrgIds : activeTenant.organization_id,
          currentUser.authenticated,
          widgetSessionId,
        );
        if (cancelled) return;
        const data = (await early) || await fetchSessionMessages(widgetSessionId, currentUser.authenticated);
        if (cancelled) return;
        const mapped = mapApiTranscript(data.messages || [], data.context_window, data.token_usage);
        if (mapped.length === 0) return;
        // The server saves a turn when its answer ends: a chat still answering keeps its live copy.
        if (runsRef.current.has(widgetSessionId)) return;
        setOlderMessages(
          data.has_more && data.messages?.[0]?.id != null
            ? { sessionId: widgetSessionId, beforeId: data.messages[0].id }
            : null,
        );
        const inHistory = chatHistoryRef.current.some(
          (e) => e.sessionId && e.sessionId === widgetSessionId,
        );
        // Stale thread after this browser deleted it. Do not resurrect from
        // sessionStorage. Fresh widget handoff sets handoffAppliedRef first.
        if (!inHistory && !handoffAppliedRef.current) return;
        handoffAppliedRef.current = true;
        isSwitchingSessionRef.current = true; // open on the last question, as when switching chats
        setConversation(mapped);
        setHistoryDirty(false);
        const match = chatHistoryRef.current.find(
          (e) => e.sessionId && e.sessionId === widgetSessionId,
        );
        if (match) setActiveHistoryId(match.id);
      } catch (err) {
        if (!cancelled) {
          console.warn('Could not restore session transcript:', err);
        }
      } finally {
        if (!cancelled) setThreadLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [widgetSessionId, currentUser?.authenticated, activeTenant?.organization_id, scopeKey]);

  // Older sidebar entries had no org stamp. Attach them to the org that is
  // selected when they are first seen so they do not leak across tenants.
  useEffect(() => {
    const orgId = activeTenant?.organization_id ?? activeTenant?.id;
    if (orgId == null || orgId === '') return undefined;
    setChatHistory((prev) => {
      if (!prev.some((e) => e.organizationId == null)) return prev;
      const updated = prev.map((e) =>
        e.organizationId != null ? e : { ...e, organizationId: orgId },
      );
      saveHistoryCache(updated);
      return updated;
    });
    return undefined;
  }, [activeTenant?.organization_id, activeTenant?.id]);

  // An opened chat lands on the user's last question at the top, with its answer below.
  useLayoutEffect(() => {
    if (!isSwitchingSessionRef.current || conversation.length === 0) return undefined;
    isSwitchingSessionRef.current = false;
    const area = chatScrollAreaRef.current;
    if (!area) {
      scrollBottomRef.current?.scrollIntoView({ behavior: 'auto' });
      return undefined;
    }
    const pin = () => {
      const turns = area.querySelectorAll('[data-user-turn]');
      const last = turns[turns.length - 1];
      if (!last) {
        area.scrollTop = area.scrollHeight;
        return;
      }
      area.scrollTop += last.getBoundingClientRect().top - area.getBoundingClientRect().top - 16;
    };
    pin();
    // Tables and charts above may still grow as they render: pin again once they settle.
    const frame = requestAnimationFrame(pin);
    const timer = setTimeout(pin, 300);
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
    };
  }, [conversation]);

  // Smooth auto-scroll to bottom only when new response/stream chunk arrives
  useEffect(() => {
    if (isSwitchingSessionRef.current) return;
    if (isLoading || isStreaming || streamLogs.length > 0) {
      scrollBottomRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [responseData, isLoading, streamLogs, isStreaming]);

  // Load accessible tenants from API
  const loadUserTenants = async (token, user) => {
    try {
      const raw = await fetchTenants(token);
      // The AI service invents "Organization N" when it cannot read company names; the session has the real ones.
      const data = raw && raw.tenants ? { ...raw, tenants: applySessionOrgNames(raw.tenants, sessionProfile?.organizations) } : raw;
      if (data && data.tenants && data.tenants.length > 0) {
        setAvailableTenants(data.tenants);
        const flags = multiOrgFlags(data);
        setMultiOrg(flags);
        if (flags.enabled) {
          const saved = readSavedOrgIds();
          const restored = data.tenants
            .map((t) => t.id ?? t.organization_id)
            .filter((id) => saved.includes(String(id)))
            .slice(0, flags.max)
            .map(Number);
          if (restored.length > 1) {
            const primary = data.tenants.find((t) => Number(t.id ?? t.organization_id) === restored[0]);
            setActiveTenant({ ...primary, organization_id: restored[0] });
            setSelectedOrgIds(restored);
            return;
          }
        }
        const savedOrgId = tabStorage.getItem('gemini_brain_active_org');
        const matched = data.tenants.find((t) => String(t.id || t.organization_id) === String(savedOrgId)) || data.tenants[0];
        setActiveTenant({
          ...matched,
          organization_id: matched.id || matched.organization_id,
        });
        return;
      }
    } catch (e) {
      setAvailableTenants([]);
      setActiveTenant(null);
      setSelectedOrgIds([]);
      return;
    }
    setAvailableTenants([]);
    setActiveTenant(null);
    setSelectedOrgIds([]);
  };

  // Helper to initialize active tenant from logged in user claims
  const initTenantFromUser = (user) => {
    const allowed = user?.allowed_org_ids || [];
    const savedOrgId = tabStorage.getItem('gemini_brain_active_org');
    let selected = null;
    if (savedOrgId) {
      selected = DEFAULT_ORGANIZATIONS.find((o) => String(o.id) === String(savedOrgId));
    }
    if (!selected) {
      const firstOrgId = allowed.length > 0 ? allowed[0] : null;
      selected =
        DEFAULT_ORGANIZATIONS.find((o) => o.id === firstOrgId) ||
        (firstOrgId != null ? { id: firstOrgId, display_name: `Organization ${firstOrgId}` } : null);
    }
    if (!selected) {
      console.warn('No organization available for this user.');
      return;
    }
    setActiveTenant({
      ...selected,
      organization_id: selected.id || selected.organization_id,
    });
  };

  // Switch the org selection. One id is the classic single-org switch; several
  // start a multi-org chat. Either way a new selection means a new chat: the
  // backend fixes each thread to the orgs it started with.
  const handleSelectOrgs = (ids, primaryTenant = null) => {
    const next = [...new Set((ids || []).map(Number))].filter((n) => !Number.isNaN(n));
    if (next.length === 0) return;
    if ([...next].sort((a, b) => a - b).join(',') === scopeKey) return;
    persistCurrentConversation();
    if (!applyScope(next, primaryTenant)) return;
    resetToNewChat();
  };

  // Leave the open chat and clear every id that ties the next question to it.
  // The backend fixes each thread to the orgs it started with, so a question
  // under a new org selection must go out on a new session id.
  const resetToNewChat = () => {
    setConversation([]);
    setActiveHistoryId(null);
    activeHistoryIdRef.current = null;
    setHistoryDirty(false);
    stripSessionIdFromUrl();
    widgetSessionIdRef.current = null;
    setWidgetSessionId(null);
    setResponseData(null);
    setStreamLogs([]);
    setIsLoading(false);
    setRunningAgent(null);
  };

  // The org selection also changes outside handleSelectOrgs (tenant modal,
  // login, handoff). If the open chat belongs to another selection, leave it
  // rather than send its session id with the new orgs (the server answers 409).
  useEffect(() => {
    if (!scopeKey) return;
    if (!activeHistoryId) {
      // A blank chat already has a session id, created for the orgs selected at
      // that moment (on page load: the first org, before the saved multi-org
      // selection is restored). The server fixes a session to those orgs, so
      // swap in a fresh id. Nothing in a blank chat is worth keeping.
      if (widgetSessionIdRef.current && conversation.length === 0) {
        const fresh = newSessionId();
        widgetSessionIdRef.current = fresh;
        setWidgetSessionId(fresh);
      }
      return;
    }
    const openEntry = chatHistory.find((e) => e.id === activeHistoryId);
    const openKey = entryScopeKey(openEntry);
    if (openKey && openKey !== scopeKey) {
      persistCurrentConversation();
      resetToNewChat();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeKey]);

  // Point the org selection at `next` without touching the open conversation.
  // Returns false when the primary org is not one the user can access.
  const applyScope = (next, primaryTenant = null) => {
    const primary =
      primaryTenant ||
      availableTenants.find((t) => tenantIdOf(t) === next[0]);
    if (!primary) return false;
    const previousOrgId = activeOrgId;
    if (previousOrgId != null) {
      setChatHistory((prev) => {
        const updated = prev.map((e) =>
          e.organizationId != null ? e : { ...e, organizationId: previousOrgId },
        );
        saveHistoryCache(updated);
        return updated;
      });
    }
    setActiveTenant({ ...primary, organization_id: next[0] });
    setSelectedOrgIds(next);
    tabStorage.setItem('gemini_brain_active_org', String(next[0]));
    tabStorage.setItem('gemini_brain_active_orgs', JSON.stringify(next));
    return true;
  };

  // A saved chat can reopen only while the user still has every org in it,
  // and multi-org chats only while multi-org querying is on.
  const isScopeAccessible = (ids) => {
    if (ids.length === 0) return false;
    if (ids.length > 1 && (!multiOrg.enabled || ids.length > multiOrg.max)) return false;
    const allowed = new Set(availableTenants.map(tenantIdOf));
    return ids.every((id) => allowed.has(id));
  };

  // Handle Switch Tenant from Dropdown
  const handleSelectTenant = (tenantObj) => {
    handleSelectOrgs([tenantObj.id || tenantObj.organization_id], tenantObj);
  };

  const handleLogout=()=>onSessionLogout();

  // Persist the current conversation into chatHistory — either updating the
  // entry it was loaded from (activeHistoryId) or creating a new one. Pulled
  // out of handleClearConversation so it can also run before switching to a
  // different saved session, so in-progress work is never silently dropped.
  //
  // No-ops unless historyDirty — just opening a saved session to read it
  // must not touch its timestamp or shuffle the list. The whole list is
  // Helper to update active history transcript & preview without altering timestamp
  const updateActiveHistoryEntry = (updatedConvo, previewText) => {
    updateHistoryEntry(activeHistoryIdRef.current, updatedConvo, previewText);
  };

  // Apply one streamed change to the chat that asked (its session id). The open chat shows it at once;
  // a chat in the background keeps it in its run and gets it in the sidebar copy when the answer ends.
  const updateRun = (sid, fn, { persist = false, preview } = {}) => {
    const run = runsRef.current.get(sid);
    if (!run) return;
    run.convo = fn(run.convo);
    if (widgetSessionIdRef.current === sid) setConversation(run.convo);
    if (persist) updateHistoryEntry(run.historyId, run.convo, preview);
  };

  const updateHistoryEntry = (targetId, updatedConvo, previewText) => {
    if (!targetId) return;
    const firstUser = (updatedConvo || []).find((m) => m.role === 'user');
    setChatHistory((prev) => {
      const idx = prev.findIndex((e) => e.id === targetId);
      if (idx === -1) return prev;
      const existing = prev[idx];
      const updatedEntry = {
        ...existing,
        title: existing.title || (firstUser?.content || '').slice(0, 50),
        preview: previewText ? previewText.slice(0, 60) : existing.preview,
        conversation: updatedConvo,
      };
      const nextList = prev.map((e, i) => (i === idx ? updatedEntry : e));
      try {
        saveHistoryCache(nextList);
      } catch { /* ignore */ }
      return nextList;
    });
  };

  // Persist the current conversation into chatHistory — either updating the
  // entry it was loaded from (activeHistoryId) or creating a new one.
  const persistCurrentConversation = () => {
    if (!historyDirty || conversation.length === 0) return;
    const firstUserMsg = conversation.find(m => m.role === 'user');
    if (!firstUserMsg) return;

    const lastAssistant = [...conversation].reverse().find(m => m.role === 'assistant');
    const preview = lastAssistant?.streamingText?.slice(0, 60) || lastAssistant?.responseData?.answer?.slice(0, 60) || 'Processing...';
    
    const targetId = activeHistoryIdRef.current || activeHistoryId || Date.now();
    const existingEntry = chatHistoryRef.current.find((e) => e.id === targetId);

    // Keep existing timestamp if available, else first message timestamp, else now
    const sessionTimestamp =
      existingEntry?.timestamp ||
      (firstUserMsg.timestamp ? new Date(firstUserMsg.timestamp).toISOString() : new Date().toISOString());

    const entryData = {
      id: targetId,
      title: existingEntry?.title || firstUserMsg.content.slice(0, 50),
      preview,
      timestamp: sessionTimestamp,
      conversation, // full transcript, not just a title/preview snippet
      sessionId: widgetSessionId || null,
      organizationId: activeTenant?.organization_id ?? activeTenant?.id ?? null,
      organizationIds: scopeOrgIds,
    };

    setChatHistory(prev => {
      const existingIdx = prev.findIndex((e) => e.id === targetId);
      const withEntry = existingIdx !== -1
        ? prev.map((e, i) => (i === existingIdx ? { ...e, ...entryData } : e))
        : [{ id: targetId, ...entryData }, ...prev];
      const updated = withEntry
        .sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
      try {
        saveHistoryCache(updated);
      } catch { /* ignore */ }
      return updated;
    });
    if (!activeHistoryId) setActiveHistoryId(targetId);
    setHistoryDirty(false);
  };

  // A different chat (or a new one) drops the previous chat's "load earlier" cursor.
  useEffect(() => {
    setOlderMessages((cur) => (cur && cur.sessionId === widgetSessionId ? cur : null));
  }, [widgetSessionId]);

  const loadOlderMessages = async () => {
    const page = olderMessages;
    if (!page || loadingOlder || page.sessionId !== widgetSessionId) return;
    setLoadingOlder(true);
    const area = chatScrollAreaRef.current;
    const heightBefore = area?.scrollHeight || 0;
    try {
      const data = await fetchSessionMessages(page.sessionId, currentUser?.authenticated, 50, page.beforeId);
      if (page.sessionId !== widgetSessionIdRef.current) return;
      const older = mapApiTranscript(data.messages || []);
      setConversation((prev) => [...older, ...prev]);
      setOlderMessages(
        data.has_more && data.messages?.[0]?.id != null
          ? { sessionId: page.sessionId, beforeId: data.messages[0].id }
          : null,
      );
      // Keep the reader where they were instead of jumping to the top.
      requestAnimationFrame(() => {
        if (area) area.scrollTop += area.scrollHeight - heightBefore;
      });
    } catch (err) {
      console.warn('Could not load earlier messages:', err);
    } finally {
      setLoadingOlder(false);
    }
  };

  // Handle Clear Conversation (saves current session to history first)
  // Leaving an incognito chat deletes it on the server and drops it from this browser's list.
  const endIncognito = () => {
    if (!incognitoRef.current) return;
    const sid = widgetSessionIdRef.current || widgetSessionId;
    incognitoRef.current = false;
    setIncognito(false);
    if (!sid) return;
    runsRef.current.get(sid)?.controller?.abort();
    runsRef.current.delete(sid);
    markRunning(sid, false);
    rememberDeletedSession(sid);
    setChatHistory((prev) => prev.filter((e) => e.sessionId !== sid));
    deleteChatSession(sid, currentUser?.authenticated || '').catch(() => { /* the server also sweeps old ones */ });
  };

  const toggleIncognito = () => {
    const turnOn = !incognitoRef.current;
    handleClearConversation(); // leaves the current chat (and ends an incognito one)
    if (turnOn) {
      incognitoRef.current = true;
      setIncognito(true);
    }
  };

  useEffect(() => {
    const onHide = () => {
      const sid = widgetSessionIdRef.current;
      if (!incognitoRef.current || !sid) return;
      try {
        fetch(`/api/v1/sessions/${encodeURIComponent(sid)}`, { method: 'DELETE', keepalive: true, headers: { Accept: 'application/json' } });
      } catch { /* the server sweeps old incognito chats */ }
    };
    window.addEventListener('pagehide', onHide);
    return () => window.removeEventListener('pagehide', onHide);
  }, []);

  const handleClearConversation = () => {
    setPage('chat');
    if (incognitoRef.current) {
      endIncognito();
    } else {
      persistCurrentConversation();
    }
    setThreadLoading(false);
    setConversation([]);
    setActiveHistoryId(null);
    activeHistoryIdRef.current = null;
    setHistoryDirty(false);
    stripSessionIdFromUrl();
    widgetSessionIdRef.current = null;
    setWidgetSessionId(null);
    setResponseData(null);
    setStreamLogs([]);
    setIsLoading(false);
    setRunningAgent(null);
    setCanvasOpen(false);
    setCanvasSpec(null);
    setCanvasArtifact(null);
    setCanvasArtifacts([]);
    lastCanvasKeyRef.current = null;
  };

  // Handle selecting a saved session from the sidebar history list — saves
  // whatever is currently open first, then swaps in the stored transcript.
  const handleSelectHistory = (id) => {
    setPage('chat');
    if (id === activeHistoryId) return;
    if (incognitoRef.current) endIncognito();
    else persistCurrentConversation();
    const entry = chatHistory.find(e => e.id === id);
    if (!entry) return;
    // A chat from another org selection reopens with the orgs it started
    // with, since the backend fixes each thread to its scope.
    const entryKey = entryScopeKey(entry);
    if (entryKey && entryKey !== scopeKey) {
      const ids = entryScopeIds(entry);
      if (!isScopeAccessible(ids) || !applyScope(ids)) return;
    }
    isSwitchingSessionRef.current = true;
    // A chat whose answer is still coming shows its live copy, and its composer stays busy.
    const live = entry.sessionId ? runsRef.current.get(entry.sessionId) : null;
    const shown = live ? live.convo : (entry.conversation || []);
    setConversation(shown);
    setThreadLoading(!live && !shown.length && isSessionId(entry.sessionId));
    setActiveHistoryId(id);
    activeHistoryIdRef.current = id;
    setHistoryDirty(false);
    // Chats saved before ids were always UUIDs ("chat-<ms>") have no server thread; continue them on a new one.
    const nextSid = isSessionId(entry.sessionId) ? entry.sessionId : newSessionId();
    widgetSessionIdRef.current = nextSid;
    setWidgetSessionId(nextSid);
    setResponseData(null);
    setStreamLogs([]);
    setIsLoading(Boolean(live));
    if (!live) setRunningAgent(null);
  };

  // Handle deleting a saved session — removes it from state and localStorage.
  // If it's the one currently open, clear the active conversation too so a
  // deleted session doesn't keep sitting on screen (and can't be re-saved by
  // a later "New Session" click).
  const handleDeleteHistory = async (id) => {
    const entry = chatHistory.find((e) => e.id === id);
    const openFirst = conversation.find((m) => m.role === 'user')?.content;
    const deletedFirst = (entry?.conversation || []).find((m) => m.role === 'user')?.content;
    const deletedIsOpen =
      (activeHistoryId != null && String(id) === String(activeHistoryId)) ||
      (entry?.sessionId && widgetSessionId && entry.sessionId === widgetSessionId) ||
      Boolean(openFirst && deletedFirst && openFirst === deletedFirst);

    const sessionId =
      entry?.sessionId || (deletedIsOpen ? widgetSessionId : null);

    if (sessionId && currentUser?.authenticated) {
      try {
        await deleteChatSession(sessionId, currentUser.authenticated);
      } catch (err) {
        console.warn('Could not delete chat session on server:', err);
      }
    }

    if (sessionId && runsRef.current.has(sessionId)) {
      // A deleted chat's answer must not keep writing anywhere.
      runsRef.current.get(sessionId).controller?.abort();
      runsRef.current.delete(sessionId);
      markRunning(sessionId, false);
    }
    rememberDeletedSession(sessionId);
    stripSessionIdFromUrl();
    notifyWidgetSessionDeleted(sessionId);
    handoffAppliedRef.current = false;
    if (sessionId && sessionId === lastHandoffSessionRef.current) {
      lastHandoffSessionRef.current = null;
    }

    setChatHistory((prev) => {
      const updated = prev.filter((e) => e.id !== id);
      saveHistoryCache(updated);
      return updated;
    });

    if (deletedIsOpen) {
      setConversation([]);
      setActiveHistoryId(null);
      setHistoryDirty(false);
      setWidgetSessionId(null);
      setResponseData(null);
      setStreamLogs([]);
      setIsLoading(false);
    }
  };

  // Handle renaming a session
  const handleRenameHistory = (id, newTitle) => {
    if (!newTitle) return;
    const sessionId = chatHistoryRef.current.find((e) => e.id === id)?.sessionId;
    if (isSessionId(sessionId)) {
      renameChatSession(sessionId, newTitle).catch((err) => console.warn('Could not rename chat on server:', err));
    }
    setChatHistory((prev) => {
      const updated = prev.map((e) => (e.id === id ? { ...e, title: newTitle } : e));
      try {
        saveHistoryCache(updated);
      } catch { /* ignore */ }
      return updated;
    });
  };

  // Handle pinning / unpinning a session
  const handlePinHistory = (id) => {
    setChatHistory((prev) => {
      const updated = prev.map((e) => (e.id === id ? { ...e, isPinned: !e.isPinned } : e));
      try {
        saveHistoryCache(updated);
      } catch { /* ignore */ }
      return updated;
    });
  };

  // Handle Query Submission
  // Load the models this signed-in user may pick through the shared gateway.
  useEffect(() => {
    const token = currentUser?.authenticated;
    if (!token) return;
    let cancelled = false;
    fetchModelCatalog(token).then((catalog) => {
      if (cancelled || !catalog) return;
      setModelCatalog(catalog);
      // A remembered pick the server no longer offers falls back to its default.
      const keys = (catalog.models || []).map((m) => m.key);
      setModel((prev) => (keys.includes(prev) ? prev : catalog.default_model || keys[0] || ''));
    }).catch((err) => {
      if (cancelled) return;
      if (err.code === 'SESSION_EXPIRED') return; // SessionRoot receives the BFF 401.
      console.warn('Session check unavailable:', err.message);
    });
    return () => {
      cancelled = true;
    };
  }, [currentUser?.authenticated]);

  useEffect(() => {
    const token = currentUser?.authenticated;
    if (!token) return undefined;
    let cancelled = false;
    fetchAgents(token).then((data) => {
      if (cancelled || !data) return;
      setAgents(data.agents || []);
      setActiveAgent((prev) => ((data.agents || []).some((a) => a.key === prev) ? prev : data.default_agent || 'accutax'));
    }).catch((err) => {
      if (!cancelled) console.warn('Agents unavailable:', err.message);
    });
    return () => {
      cancelled = true;
    };
  }, [currentUser?.authenticated]);

  useEffect(() => {
    const token = currentUser?.authenticated;
    if (!token) {
      setUploadConfig({ enabled: false });
      return undefined;
    }
    let cancelled = false;
    fetchUploadConfig(token).then((config) => {
      if (!cancelled) setUploadConfig(config || { enabled: false });
    });
    return () => {
      cancelled = true;
    };
  }, [currentUser?.authenticated]);

  // The privacy page (PII masking snapshots) is shown only to PII_SNAPSHOT_ADMINS.
  useEffect(() => {
    const token = currentUser?.authenticated;
    if (!token) {
      setPrivacyAccess({ admin: false });
      return undefined;
    }
    let cancelled = false;
    fetchGmailStatus(token).then((g) => {
      if (!cancelled) setGmailStatus(g || { available: false, connected: false });
    });
    fetchOutlookStatus(token).then((o) => {
      if (!cancelled) setOutlookStatus(o || { available: false, connected: false });
    });
    ['sharepoint', 'gdrive'].forEach((key) => {
      fetchFileStatus(key, token).then((st) => {
        if (!cancelled) setFilesStatus((prev) => ({ ...prev, [key]: st || { available: false, connected: false } }));
      });
    });
    fetchPrivacyAccess(token).then((access) => {
      if (!cancelled) setPrivacyAccess(access || { admin: false });
    });
    return () => {
      cancelled = true;
    };
  }, [currentUser?.authenticated]);

  // AI usage: on sign-in, on a new organization selection, and after each answer (isLoading turns false).
  useEffect(() => {
    const token = currentUser?.authenticated;
    if (!token || isLoading) return undefined;
    let cancelled = false;
    fetchUsage(scopeOrgIds, token).then((u) => { if (!cancelled) setUsage(u); });
    return () => { cancelled = true; };
  }, [currentUser?.authenticated, scopeKey, isLoading, page === 'usage']);

  // "Books at a glance" for the chat home: on sign-in and on a new organization selection.
  const [glance, setGlance] = useState(null);
  const [glanceState, setGlanceState] = useState('idle'); // idle | loading | failed
  const loadGlance = useCallback((refresh = false) => {
    if (!currentUser?.authenticated || !scopeOrgIds.length) return undefined;
    let cancelled = false;
    setGlanceState('loading');
    fetchGlance(scopeOrgIds, { refresh }).then((g) => {
      if (cancelled) return;
      setGlance(g);
      setGlanceState(g ? 'idle' : 'failed');
    });
    return () => { cancelled = true; };
  }, [currentUser?.authenticated, scopeKey]);
  useEffect(() => loadGlance(false), [loadGlance]);
  const glanceList = useMemo(() => glanceRows(glance, botInbox), [glance, botInbox]);
  // How many items the "AI Artifacts" library holds (top bar badge); refreshed after each answer and on leaving it.
  const [libraryCount, setLibraryCount] = useState(0);
  useEffect(() => {
    if (!currentUser?.authenticated || isLoading) return;
    let cancelled = false;
    fetchLibrary().then((d) => { if (!cancelled) setLibraryCount(d?.counts?.all || 0); }).catch(() => {});
    return () => { cancelled = true; };
  }, [currentUser?.authenticated, isLoading, page === 'library']);
  // The panel stays beside the chat (home and running chat) until a report or file opens, which takes its place.
  // It can be collapsed to a thin rail; the choice is remembered on this device.
  const [glanceCollapsed, setGlanceCollapsed] = useState(() => {
    try { return localStorage.getItem('accutax_glance_collapsed') === '1'; } catch { return false; }
  });
  const toggleGlance = () => setGlanceCollapsed((c) => {
    try { localStorage.setItem('accutax_glance_collapsed', c ? '0' : '1'); } catch { /* private mode */ }
    return !c;
  });

  // This month's tokens (the person's own), for the "n tokens · x this month" line under the composer.
  const [monthTokens, setMonthTokens] = useState(null);
  useEffect(() => {
    const token = currentUser?.authenticated;
    if (!token || isLoading) return undefined;
    let cancelled = false;
    fetchMyUsage(token).then((d) => {
      if (!cancelled && d?.totals) {
        setMonthTokens({
          input: d.totals.input_tokens || 0, output: d.totals.output_tokens || 0,
          today: d.today ? { input: d.today.input_tokens || 0, output: d.today.output_tokens || 0 } : null,
        });
      }
    }).catch(() => {});
    return () => { cancelled = true; };
  }, [currentUser?.authenticated, isLoading]);

  // A different chat: its files are not this chat's. Close any preview and forget the files fetched for it.
  useEffect(() => {
    setPreviewFile(null);
    setLightboxFile(null);
    clearUploadBlobs();
  }, [widgetSessionId]);

  const handleBriefChange = (on) => {
    setBrief(Boolean(on));
    localStorage.setItem('accutax_brief', on ? '1' : '0');
  };

  const handleModelChange = (key) => {
    setModel(key);
    try {
      localStorage.setItem('accutax_model', key);
    } catch { /* ignore */ }
  };

  // The stores the composer's + menu lists, in the order the Connectors page shows them.
  const connectorStatuses = { gmail: gmailStatus, outlook: outlookStatus, sharepoint: filesStatus.sharepoint, gdrive: filesStatus.gdrive };
  const connectorList = Object.entries(CONNECTORS)
    .filter(([key]) => connectorStatuses[key]?.available)
    .map(([key, c]) => ({ key, name: c.name, Logo: c.Logo, connected: !!connectorStatuses[key]?.connected }));

  const handleSubmitQuery = async (typedText, overrides = {}) => {
    // A card number is removed here, so it is never shown in the chat, kept in this browser or sent.
    const { text: cleanText, cards: cardsRemoved } = dropCards(typedText);
    // "@vat ..." picks the agent for this question only: there is no agent bar to show a sticky choice.
    const mention = parseMention(cleanText, agents);
    if (mention.agentKey && !mention.text.trim()) return;
    const queryText = mention.agentKey ? mention.text : cleanText;
    const agentKey = overrides.agent || mention.agentKey || activeAgent;
    const specialist = agents.find((a) => a.key === agentKey && !a.default);
    if (activeHistoryId) {
      const openEntry = chatHistory.find((e) => e.id === activeHistoryId);
      const openKey = entryScopeKey(openEntry);
      if (openKey && openKey !== scopeKey) {
        return;
      }
    }

    // Questions in other chats keep running; each writes only into its own chat (runsRef).
    setIsLoading(true);
    setResponseData(null);
    setStreamLogs([]);
    setHistoryDirty(true); // real activity — this session now deserves its position bumped

    // 1. Add User Turn & Assistant Loading Placeholder to conversation
    const userTurn = {
      role: 'user',
      content: queryText,
      timestamp: Date.now(),
      ...(overrides.attachmentChips?.length ? { attachments: overrides.attachmentChips } : {}),
    };
    const assistantTurn = {
      role: 'assistant',
      isStreaming: true,
      streamingText: '',
      latestStatus: 'Reading your question…',
      responseData: null,
      timestamp: Date.now(),
      ...(cardsRemoved ? { sensitiveRemoved: ['CARD'] } : {}),
      ...(specialist ? { agentRun: newAgentRun(specialist, currentScopeNames.join(', ')) } : {}),
    };
    setRunningAgent(specialist ? specialist.key : null);
    const nextConversation = [...conversation, userTurn, assistantTurn];
    setConversation(nextConversation);

    // Immediately create or register the session in sidebar (just like Gemini & ChatGPT)
    let currentHistoryId = activeHistoryIdRef.current;
    let currentSessionId = widgetSessionId;
    let newChatTitle = null;

    if (!currentHistoryId) {
      // A new chat starts with its first words as the title; the server sends a short topic title with the
      // answer stream (want_title), which replaces it a moment later.
      newChatTitle = { id: Date.now(), started: queryText.trim().slice(0, 50) };
      const titleFor = newChatTitle.id;
      currentHistoryId = titleFor;
      setActiveHistoryId(currentHistoryId);
      activeHistoryIdRef.current = currentHistoryId;

      if (!currentSessionId) {
        currentSessionId = newSessionId();
        widgetSessionIdRef.current = currentSessionId;
        setWidgetSessionId(currentSessionId);
      }

      const newSessionEntry = {
        id: currentHistoryId,
        sessionId: currentSessionId,
        title: queryText.trim().slice(0, 50),
        preview: 'Thinking...',
        timestamp: new Date(userTurn.timestamp).toISOString(),
        conversation: nextConversation,
        organizationId: activeTenant?.organization_id ?? activeTenant?.id ?? null,
        organizationIds: scopeOrgIds,
        ...(incognitoRef.current ? { incognito: true } : {}),
      };

      setChatHistory((prev) => {
        const withoutOld = prev.filter((e) => e.id !== currentHistoryId);
        const updated = [newSessionEntry, ...withoutOld]
          .sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp))
          .slice(0, HISTORY_LIMIT);
        try {
          saveHistoryCache(updated);
        } catch { /* ignore */ }
        return updated;
      });
    } else {
      setChatHistory((prev) => {
        const idx = prev.findIndex((e) => e.id === currentHistoryId);
        if (idx === -1) return prev;
        const existing = prev[idx];
        const updated = prev.map((e, i) =>
          i === idx ? { ...existing, conversation: nextConversation, preview: 'Thinking...' } : e
        );
        try {
          saveHistoryCache(updated);
        } catch { /* ignore */ }
        return updated;
      });
    }

    if (!currentSessionId) {
      currentSessionId = newSessionId();
      widgetSessionIdRef.current = currentSessionId;
      setWidgetSessionId(currentSessionId);
    }
    const sid = currentSessionId;
    // A second question in the same chat replaces the first one's run (the composer normally prevents it).
    runsRef.current.get(sid)?.controller?.abort();
    runsRef.current.set(sid, { controller: null, historyId: currentHistoryId, convo: nextConversation });
    markRunning(sid, true);
    const isOpen = () => widgetSessionIdRef.current === sid;

    const payload = {
      query: queryText,
      ...(scopeOrgIds.length > 1
        ? { organization_ids: scopeOrgIds }
        : { organization_id: activeTenant?.organization_id }),
      session_id: currentSessionId,
      ui_context: uiContext,
      brief: overrides.brief ?? brief,
      ...(overrides.attachments?.length ? { attachments: overrides.attachments } : {}),
      // Without a picker, "auto": the server uses the default model.
      model: (modelCatalog && !modelCatalog.picker_hidden && model) || 'auto',
      ...(agents.length ? { agent: agentKey } : {}),
      // Review findings marked "not a problem" in this browser: the next review leaves them out.
      dismissed_findings: dismissedKeys(),
      ...(newChatTitle && !incognitoRef.current ? { want_title: true } : {}),
      ...(incognitoRef.current ? { incognito: true } : {}),
    };

    const token = currentUser?.authenticated || '';

    // Only the run that still owns this chat may end it — a stopped request's late finally must
    // not touch a newer one. The composer is freed only if this chat is the one on screen.
    const releaseQuery = (controller) => {
      const run = runsRef.current.get(sid);
      if (!run || run.controller !== controller) return;
      runsRef.current.delete(sid);
      markRunning(sid, false);
      if (isOpen()) {
        setIsLoading(false);
        setRunningAgent(null);
      }
    };

    if (isStreaming) {
      // Live Server-Sent Events (SSE) Streaming
      const controller = streamQueryResponse(
        payload,
        (chunk) => {
          if (controller.signal.aborted) return;
          if (chunk.type === 'title') {
            const smart = typeof chunk.title === 'string' ? chunk.title.trim() : '';
            if (smart && newChatTitle) {
              setChatHistory((prev) => {
                // Only while the title is still the automatic one: a rename in the meantime wins.
                const updated = prev.map((e) => (e.id === newChatTitle.id && !e.titleAi && e.title === newChatTitle.started
                  ? { ...e, title: smart, titleAi: true } : e));
                try {
                  saveHistoryCache(updated);
                } catch { /* ignore */ }
                return updated;
              });
            }
          } else if (chunk.type === 'data_table' || chunk.table) {
            const tableMarkdown = chunk.table || '';
            updateRun(sid, (prev) => {
              const updated = [...prev];
              const lastIdx = updated.length - 1;
              if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') {
                updated[lastIdx] = {
                  ...updated[lastIdx],
                  tableData: tableMarkdown,
                  latestStatus: chunk.status || 'Data table loaded',
                };
              }
              return updated;
            });
          } else if (chunk.type === 'notice' || chunk.notice) {
            const noticeObj = chunk.notice;
            updateRun(sid, (prev) => {
              const updated = [...prev];
              const lastIdx = updated.length - 1;
              if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') {
                updated[lastIdx] = {
                  ...updated[lastIdx],
                  notice: noticeObj,
                };
              }
              return updated;
            });
          } else if (chunk.token || chunk.type === 'token') {
            const tokenStr = chunk.token || '';
            updateRun(sid, (prev) => {
              const updated = [...prev];
              const lastIdx = updated.length - 1;
              if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') {
                updated[lastIdx] = {
                  ...updated[lastIdx],
                  streamingText: (updated[lastIdx].streamingText || '') + tokenStr,
                  latestStatus: chunk.status || updated[lastIdx].latestStatus,
                };
              }
              return updated;
            });
          } else if (chunk.type === 'agent_step') {
            updateRun(sid, (prev) => {
              const updated = [...prev];
              const lastIdx = updated.length - 1;
              if (lastIdx >= 0 && updated[lastIdx].role === 'assistant' && updated[lastIdx].agentRun) {
                updated[lastIdx] = { ...updated[lastIdx], agentRun: applyAgentStep(updated[lastIdx].agentRun, chunk) };
              }
              return updated;
            });
          } else if (chunk.final_result) {
            const ranAgent = chunk.final_result.agent?.key;
            if (ranAgent && chunk.final_result.agent_status && agents.some((a) => a.key === ranAgent && !a.default)) {
              setAgentRuns(recordAgentRun(scopeKey, ranAgent, {
                at: Date.now(), status: chunk.final_result.agent_status, historyId: currentHistoryId, question: queryText,
              }));
            }
            updateRun(sid, (prev) => {
              const updated = [...prev];
              const lastIdx = updated.length - 1;
              if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') {
                updated[lastIdx] = {
                  ...updated[lastIdx],
                  responseData: chunk.final_result,
                  notice: chunk.final_result.notice || updated[lastIdx].notice,
                  tableData: chunk.final_result.table_markdown || updated[lastIdx].tableData,
                  streamingText: chunk.final_result.answer || updated[lastIdx].streamingText,
                  isStreaming: false,
                  ...(updated[lastIdx].agentRun ? { agentRun: { ...updated[lastIdx].agentRun, finishedAt: Date.now() } } : {}),
                };
              }
              return updated;
            }, { persist: true, preview: chunk.final_result.answer });
            if (isOpen()) setResponseData(chunk.final_result);
          } else if (chunk.status) {
            // Multi-org per-organization progress ("Org4: done") only drives the
            // live status line; listing ten of them under Agent steps is noise.
            const isOrgProgress = chunk.type === 'multi_org' && chunk.organization_id != null;
            updateRun(sid, (prev) => {
              const updated = [...prev];
              const lastIdx = updated.length - 1;
              if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') {
                const steps = updated[lastIdx].agentSteps || [];
                const times = updated[lastIdx].agentStepTimes || [];
                // A step is added once, when it differs from the one before; its arrival time is kept
                // beside it, so each finished step can show how long it took.
                const isNew = !isOrgProgress && !!chunk.status && chunk.status !== steps[steps.length - 1];
                updated[lastIdx] = {
                  ...updated[lastIdx],
                  latestStatus: chunk.status,
                  agentSteps: isNew ? [...steps, chunk.status] : steps,
                  agentStepTimes: isNew ? [...times, Date.now()] : times,
                };
              }
              return updated;
            });
            if (isOpen()) setStreamLogs((prev) => [...prev, chunk]);
          } else if (isOpen()) {
            setStreamLogs((prev) => [...prev, chunk]);
          }
        },
        (errMessage) => {
          if (controller.signal.aborted) return;
          const fallbackNotice = {
            kind: 'failed',
            code: 'INTERNAL_ERROR',
            title: 'Request Failed',
            message: errMessage,
            suggestions: ['Try rephrasing your question', 'Try again in a moment'],
            retryable: true,
          };
          const errorRes = {
            answer: errMessage,
            error: errMessage,
            status: 'failed',
            notice: fallbackNotice,
            results: [],
            token_usage: { input_tokens: 0, output_tokens: 0, llm_calls: 0, cost_usd: 0, elapsed_seconds: 0 },
            agent_trace: [],
          };
          updateRun(sid, (prev) => {
            const updated = [...prev];
            const lastIdx = updated.length - 1;
            if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') {
              updated[lastIdx] = {
                ...updated[lastIdx],
                responseData: errorRes,
                notice: fallbackNotice,
                streamingText: errorRes.answer,
                isStreaming: false,
              };
            }
            return updated;
          }, { persist: true, preview: errMessage });
          if (isOpen()) setResponseData(errorRes);
          releaseQuery(controller);
        },
        () => {
          if (controller.signal.aborted) return;
          updateRun(sid, (prev) => {
            const updated = [...prev];
            const lastIdx = updated.length - 1;
            if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') {
              updated[lastIdx] = {
                ...updated[lastIdx],
                isStreaming: false,
              };
            }
            return updated;
          }, { persist: true });
          releaseQuery(controller);
        },
        token
      );
      const live = runsRef.current.get(sid);
      if (live) live.controller = controller;
    }
 else {
      // Synchronous API Call
      const controller = new AbortController();
      const live = runsRef.current.get(sid);
      if (live) live.controller = controller;
      try {
        const res = await fetchQueryResponse(payload, token, controller.signal);
        if (controller.signal.aborted) return;
        updateRun(sid, (prev) => {
          const updated = [...prev];
          const lastIdx = updated.length - 1;
          if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') {
            updated[lastIdx] = {
              ...updated[lastIdx],
              responseData: res,
              streamingText: res.answer,
              isStreaming: false,
            };
          }
          return updated;
        }, { persist: true, preview: res.answer });
        if (isOpen()) setResponseData(res);
      } catch (err) {
        if (controller.signal.aborted) return;
        const errorRes = {
          answer: `Error: ${err.message}`,
          error: err.message,
          token_usage: { input_tokens: 0, output_tokens: 0, llm_calls: 0, cost_usd: 0, elapsed_seconds: 0 },
          agent_trace: [],
        };
        updateRun(sid, (prev) => {
          const updated = [...prev];
          const lastIdx = updated.length - 1;
          if (lastIdx >= 0 && updated[lastIdx].role === 'assistant') {
            updated[lastIdx] = {
              ...updated[lastIdx],
              responseData: errorRes,
              streamingText: errorRes.answer,
              isStreaming: false,
            };
          }
          return updated;
        }, { persist: true, preview: errorRes.answer });
        if (isOpen()) setResponseData(errorRes);
      } finally {
        releaseQuery(controller);
      }
    }
  };

  // Stop button: cancel the query in flight and keep whatever text has
  // streamed in so far, marked as stopped.
  const handleStopQuery = () => {
    const sid = widgetSessionIdRef.current;
    const run = sid ? runsRef.current.get(sid) : null;
    if (!run) return;
    run.controller?.abort();
    updateRun(sid, (prev) => {
      const updated = [...prev];
      const lastIdx = updated.length - 1;
      if (lastIdx >= 0 && updated[lastIdx].role === 'assistant' && updated[lastIdx].isStreaming) {
        updated[lastIdx] = {
          ...updated[lastIdx],
          isStreaming: false,
          stopped: true,
        };
      }
      return updated;
    }, { persist: true, preview: 'Response stopped' });
    runsRef.current.delete(sid);
    markRunning(sid, false);
    setIsLoading(false);
    setRunningAgent(null);
  };

  // Every saved chat stays listed: those for the current org selection first,
  // the rest under "Other organizations" with a label naming their orgs.
  const historySections = useMemo(() => {
    const inScope = [];
    const otherScope = [];
    if (!scopeKey) return { inScope, otherScope };
    const names = new Map(availableTenants.map((t) => [tenantIdOf(t), tenantNameOf(t)]));
    for (const entry of chatHistory) {
      if (entry.incognito) continue;
      const key = entryScopeKey(entry);
      if (!key || key === scopeKey) {
        inScope.push(entry);
        continue;
      }
      const ids = entryScopeIds(entry);
      const orgNames = ids.map((id) => names.get(id) || `Organization ${id}`);
      const accessible = isScopeAccessible(ids);
      otherScope.push({
        ...entry,
        scopeLabel: orgNames.length > 1 ? `${orgNames[0]} +${orgNames.length - 1}` : orgNames[0],
        scopeTitle: accessible
          ? orgNames.join(', ')
          : 'You no longer have access to every organization in this chat',
        scopeAccessible: accessible,
      });
    }
    return { inScope, otherScope };
  }, [chatHistory, scopeKey, availableTenants, multiOrg.enabled, multiOrg.max]);

  const currentScopeNames = useMemo(() => {
    const names = new Map(availableTenants.map((t) => [tenantIdOf(t), tenantNameOf(t)]));
    return scopeOrgIds.map((id) => names.get(id) || `Organization ${id}`);
  }, [availableTenants, scopeOrgIds]);

  // Authentication is supplied by the shared SessionRoot.


  const hasStartedChat = conversation.length > 0;
  // Header title: the first message, unless the user renamed this chat in the
  // sidebar. An automatic title is the first 50 characters of the first
  // message, so a saved title that is not a prefix of it is a rename.
  const firstMessageTitle = hasStartedChat
    ? (conversation[0].content || (conversation[0].bot ? `${conversation[0].bot.name} turned on` : ''))
    : '';
  const activeHistoryTitle = activeHistoryId
    ? (chatHistory.find((e) => e.id === activeHistoryId)?.title || '').trim()
    : '';
  const activeHistoryIsSmart = activeHistoryId ? !!chatHistory.find((e) => e.id === activeHistoryId)?.titleAi : false;
  const sessionTitle = activeHistoryTitle && (activeHistoryIsSmart || !firstMessageTitle.startsWith(activeHistoryTitle))
    ? activeHistoryTitle
    : firstMessageTitle;
  const userName = currentUser?.email?.split('@')[0] || 'there';
  const showCanvas = canvasOpen && (canvasSpec || canvasArtifact);
  const showFilePreview = Boolean(previewFile);
  const handlePreviewFile = (item) => {
    if (kindGroup(item.kind) === 'image') setLightboxFile(item);
    else setPreviewFile(item);
  };
  // Most recent assistant turn's context_window snapshot (cumulative session
  // usage against the fixed budget) — scan from the end since not every turn
  // necessarily carries one (e.g. an error envelope built without calling run()).
  // Defaults to a zero-usage snapshot (mirrors backend SESSION_CONTEXT_WINDOW_TOKENS
  // in config/constants.py) so the meter is visible from the very first render,
  // not only after the first response comes back.
  let latestContextWindow = { used: 0, limit: 200_000, percent: 0 };
  for (let i = conversation.length - 1; i >= 0; i--) {
    const cw = conversation[i]?.responseData?.context_window;
    if (cw) { latestContextWindow = cw; break; }
  }



  const glanceShown = page === 'chat' && !threadLoading && !showCanvas && !showFilePreview;
  const reports = useMemo(() => sessionReports(conversation), [conversation]);
  const openReport = (r) => {
    if (!r) return;
    setCanvasSpec(r.spec);
    setCanvasArtifact(r.artifact);
    setCanvasArtifacts(r.artifacts);
    setCanvasOpen(true);
  };
  // "Open in split view" from the library: the item's chat opens, then its report or file beside it once loaded.
  const [pendingSplit, setPendingSplit] = useState(null);
  const openSplit = (it) => {
    const entry = chatHistory.find((e) => e.sessionId === it.session_id);
    if (!entry) return false;
    setPendingSplit(it);
    handleSelectHistory(entry.id);
    return true;
  };
  useEffect(() => {
    if (!pendingSplit || page !== 'chat' || threadLoading) return;
    const it = pendingSplit;
    setPendingSplit(null);
    if (it.type === 'file') {
      handlePreviewFile({ id: it.upload_id, name: it.title, kind: it.kind, size: it.size_bytes });
      return;
    }
    const ids = new Set((it.files || []).map((f) => f.id));
    const hit = reports.find((r) => (r.artifacts || []).some((a) => ids.has(a.id)));
    if (hit) openReport(hit);
  }, [pendingSplit, page, threadLoading, reports]);
  const activeReportKey = reports.find((r) => (r.artifact && r.artifact === canvasArtifact) || (r.spec && r.spec === canvasSpec))?.key;
  // The strip shows in a chat with reports (beside the report panel too), or to bring back a collapsed glance panel.
  // The strip is the switch for the right-hand panel; it shows on the chat screen (home and running chats).
  const railShown = page === 'chat' && !threadLoading;

  // Tokens the answers in this chat used (input and output), from each answer's own token_usage.
  const chatTokens = conversation.reduce((acc, m) => {
    const u = m?.responseData?.token_usage;
    return u ? { input: acc.input + (u.input_tokens || 0), output: acc.output + (u.output_tokens || 0) } : acc;
  }, { input: 0, output: 0 });

  // The chips in the composer's bottom row. Incognito can only be switched on before a chat starts; inside one it
  // shows only while on, so the person can see it and leave.
  const composerChips = (chatStarted) => (
    <>
      <TenantSwitcher
        placement="up"
        alwaysShow
        tenant={activeTenant}
        availableTenants={availableTenants}
        onSelectTenant={handleSelectTenant}
        selectedOrgIds={selectedOrgIds}
        onSelectOrgs={handleSelectOrgs}
        multiOrgEnabled={multiOrg.enabled}
        maxOrgs={multiOrg.max}
      />
      <BotsMenu
        bots={bots}
        onOpenBot={handleOpenBot}
        onNewBot={() => handleStartNewBot({ mode: 'blank' })}
        onManage={handleOpenBots}
      />
    </>
  );

  const renderComposer = (scopeSlot, intro = false, placeholder) => (
    <div style={styles.inputInnerWrapper}>
      {incognito && (
        <div className="incognito-note" role="status">
          <b>Incognito.</b> Not saved to your history, and deleted when you leave. Usage and admin audit records still apply.
        </div>
      )}
      <UsageBanner usage={usage} />
      <QueryInput
        onSubmitQuery={handleSubmitQuery}
        onStop={handleStopQuery}
        isLoading={isLoading}
        isStreaming={isStreaming}
        setIsStreaming={setIsStreaming}
        variant="compact"
        brief={brief}
        onBriefChange={handleBriefChange}
        catalog={modelCatalog}
        model={model}
        onModelChange={handleModelChange}
        uploadConfig={uploadConfig}
        sessionId={widgetSessionId}
        orgIds={scopeOrgIds}
        token={currentUser?.authenticated || ''}
        onPreviewFile={handlePreviewFile}
        connectors={connectorList}
        onOpenConnectors={connectorList.length ? openConnectors : undefined}
        scopeSlot={scopeSlot}
        actionsSlot={intro ? <TokenUse dial chat={chatTokens} month={monthTokens} contextWindow={latestContextWindow} /> : null}
        placeholder={placeholder}
        suggestions={intro && !hasStartedChat ? [...glanceList.filter((r) => r.suggest).map((r) => r.suggest), ...GENERIC_SUGGESTIONS] : []}
      />
      {intro ? (
        <div className="intro-composer-foot">
          {leftTodayText(usage) && <p className="intro-composer-hint">{leftTodayText(usage)}</p>}
        </div>
      ) : (
      <div style={styles.composerFooter}>
        <div style={styles.composerFooterMeter}>
          <ContextWindowButton contextWindow={latestContextWindow} />
        </div>
      </div>
      )}
    </div>
  );

  return (
    <div className="app-shell">
    <AiTopBar
      onOpenUsage={() => setPage('usage')}
      usagePage={page === 'usage'}
      showUsage={!!usage}
      usage={usage}
    />
    {/* Both side panels closed on the chat screen: the chat column and chat box get wider. */}
    <div className={`app-layout${page === 'library' ? ' is-library' : ''}${page === 'chat' && sidebarCollapsed && (!glanceShown || glanceCollapsed) && !showCanvas && !showFilePreview ? ' is-wide' : ''}`}>
      {/* Left Sidebar */}
      <div className={`sidebar ${sidebarCollapsed ? 'collapsed' : ''}`}>
        <Sidebar
          onNewSession={handleClearConversation}
          modelCatalog={modelCatalog}
          model={model}
          onModelChange={handleModelChange}
          chatHistory={historySections.inScope}
          otherScopeHistory={historySections.otherScope}
          scopeNames={currentScopeNames}
          activeHistoryId={activeHistoryId}
          runningSessions={runningSessions}
          onSelectHistory={handleSelectHistory}
          onDeleteHistory={handleDeleteHistory}
          onRenameHistory={handleRenameHistory}
          onPinHistory={handlePinHistory}
          historyHasMore={historyPaging.hasMore}
          historyLoadingMore={historyPaging.loading}
          onLoadMoreHistory={loadMoreHistory}
          bots={bots}
          page={page}
          activeBotId={activeBotId}
          onOpenChats={() => setPage('chat')}
          onOpenBots={handleOpenBots}
          onOpenBot={handleOpenBot}
          onOpenConnectors={() => openConnectors()}
          onOpenArtifacts={() => setPage('library')}
          artifactCount={libraryCount}
          botsUnread={botInbox.unread_count || 0}
        />
      </div>

      <div className={`main-content${showCanvas || showFilePreview ? ' has-canvas' : ''}${glanceShown ? (glanceCollapsed ? ' has-glance is-collapsed' : ' has-glance') : ''}`}>
        <div className="chat-column">
        {page !== 'library' && (
        <Header
          onCycleTheme={cycleTheme}
          sessionTitle={sessionTitle}
          onNewSession={handleClearConversation}
          onToggleSidebar={() => setSidebarCollapsed(prev => !prev)}
          theme={theme}
          activeTenant={activeTenant}
          availableTenants={availableTenants}
          onSelectTenant={handleSelectTenant}
          selectedOrgIds={selectedOrgIds}
          onSelectOrgs={handleSelectOrgs}
          multiOrgEnabled={multiOrg.enabled}
          maxOrgs={multiOrg.max}
          // Model health icon: VM (legacy) only; hidden on EC2 prod (bff).
          onOpenPrivacy={privacyAccess.admin ? () => setShowPrivacy(true) : undefined}
          usage={usage}
          onOpenUsage={() => setPage('usage')}
          botsUnreadCount={botInbox.unread_count || 0}
          showOrganizations={false}
          incognitoSlot={page === 'chat' ? <IncognitoToggle on={incognito} onToggle={toggleIncognito} /> : null}
          showNewChat={false}
        />
        )}
        {page !== 'chat' ? (
          <div className="main-stage">
            <div style={styles.chatScrollArea}>
              {page === 'library' ? (
                <LibraryPage
                  onBack={() => setPage('chat')}
                  onOpenChat={(it) => {
                    const entry = chatHistory.find((e) => e.sessionId === it.session_id);
                    if (entry) handleSelectHistory(entry.id);
                    else setPage('chat');
                  }}
                  onOpenInbox={handleOpenBotInbox}
                  onOpenSplit={openSplit}
                />
              ) : page === 'usage' && usage ? (
                <UsageModal
                  asPage
                  token={currentUser?.authenticated || ''}
                  usage={usage}
                  orgNames={Object.fromEntries(availableTenants.map((t) => [tenantIdOf(t), tenantNameOf(t)]))}
                  onClose={() => setPage('chat')}
                />
              ) : page === 'connectors' ? (
                <ConnectorsModal
                  asPage
                  open={connectorFirst}
                  token={currentUser?.authenticated || ''}
                  statuses={{ gmail: gmailStatus, outlook: outlookStatus, sharepoint: filesStatus.sharepoint, gdrive: filesStatus.gdrive }}
                  notice={{ gmail: gmailNotice, outlook: outlookNotice, sharepoint: filesNotice, gdrive: filesNotice }[connectorFirst] || ''}
                  onClose={() => { setPage('chat'); setConnectorFirst(''); setGmailNotice(''); setOutlookNotice(''); setFilesNotice(''); }}
                  onChange={(which, st) => {
                    if (which === 'gmail') setGmailStatus(st);
                    else if (which === 'outlook') setOutlookStatus(st);
                    else setFilesStatus((prev) => ({ ...prev, [which]: st }));
                  }}
                />
              ) : page === 'new' ? (
                <BotCreate
                  token={currentUser?.authenticated || ''}
                  orgs={availableTenants.map((t) => ({ id: tenantIdOf(t), name: tenantNameOf(t) }))}
                  orgIds={scopeOrgIds}
                  orgLabel={currentScopeNames.join(', ')}
                  notice={botsNotice}
                  onBack={() => setPage('bots')}
                  onDraft={(res) => { setBuilderInit({ initial: res, botId: null, botStatus: null }); setPage('builder'); }}
                />
              ) : page === 'builder' && builderInit ? (
                <BotBuilderPage
                  key={builderInit.botId || 'new'}
                  initial={builderInit.initial}
                  botId={builderInit.botId}
                  botStatus={builderInit.botStatus}
                  token={currentUser?.authenticated || ''}
                  orgs={availableTenants.map((t) => ({ id: tenantIdOf(t), name: tenantNameOf(t) }))}
                  onBack={() => setPage(builderInit.botId ? 'bot' : 'new')}
                  onDone={handleBuilderDone}
                />
              ) : page === 'inbox' ? (
                <BotInbox
                  inbox={botInbox}
                  orgLabel={currentScopeNames.join(', ')}
                  onBack={() => setPage('bots')}
                  onMarkRead={handleMarkInboxSeen}
                  onDismiss={(f) => handleDismissFinding(f.bot_id, f.key, '', (f.detail?.bills || [])[0]?.party || '')}
                  onRestore={(f) => handleUndismissFinding(f.bot_id, f.key)}
                  onAsk={handleAskAboutFinding}
                  onEditBot={(botId) => { const b = bots.find((x) => x.id === botId); if (b) handleEditBot(b); }}
                  onOpenBot={handleOpenBot}
                />
              ) : page === 'bots' || page === 'builder' ? (
                <BotsHome
                  bots={bots}
                  summary={botsSummary}
                  token={currentUser?.authenticated || ''}
                  inboxNew={botInbox.unread_count || 0}
                  onOpenInbox={handleOpenBotInbox}
                  onNewBot={() => handleStartNewBot({ mode: 'blank' })}
                  onUseTemplate={(templateId) => handleStartNewBot({ mode: 'template', templateId })}
                  onOpenBot={handleOpenBot}
                  onToggleBot={handleToggleBot}
                  onEditBot={handleEditBot}
                />
              ) : (
                <BotDetail
                  bot={bots.find((b) => b.id === activeBotId)}
                  token={currentUser?.authenticated || ''}
                  onBack={() => setPage('bots')}
                  onEdit={handleEditBot}
                  onToggle={handleToggleBot}
                  onDelete={async (id) => { await handleDeleteBot(id); setPage('bots'); }}
                  onChanged={reloadBots}
                />
              )}
            </div>
          </div>
        ) : (
        <>
        <div className="main-stage">
        <div ref={chatScrollAreaRef} style={styles.chatScrollArea}>
          <div style={!hasStartedChat ? styles.chatContentIntro : styles.chatContent}>
            {threadLoading && !hasStartedChat ? (
              <div className="thread-loading" role="status" aria-live="polite">
                <span className="thread-loading-dot" />
                <span className="thread-loading-dot" />
                <span className="thread-loading-dot" />
                <span className="sr-only">Opening chat…</span>
              </div>
            ) : !hasStartedChat ? (
              <>
                <IntroSuggestions
                  composer={(
                    <div className="intro-composer">
                      {renderComposer(composerChips(false), true)}
                    </div>
                  )}
                  onSelectPrompt={handleSubmitQuery}
                  needs={needsLook(glanceList)}
                  loading={glanceState === 'loading'}
                  onOpenInbox={handleOpenBotInbox}
                  footer={<p className="ai-disclaimer">AccuTax AI can make mistakes. Check important figures before filing.</p>}
                />
              </>
            ) : (
              <div style={styles.activeConvoWrapper}>
                {olderMessages && olderMessages.sessionId === widgetSessionId && (
                  <button
                    type="button"
                    className="load-older-btn"
                    onClick={loadOlderMessages}
                    disabled={loadingOlder}
                  >
                    {loadingOlder ? 'Loading earlier messages…' : 'Load earlier messages'}
                  </button>
                )}
                <ResponseView
                  conversation={conversation}
                  isLoading={isLoading}
                  streamLogs={streamLogs}
                  activeTenant={activeTenant}
                  onRegenerate={handleSubmitQuery}
                  token={currentUser?.authenticated}
                  onPreviewFile={handlePreviewFile}
                  onOpenCanvas={(block) => {
                    if (block?.spec) setCanvasSpec(block.spec);
                    setCanvasOpen(true);
                  }}
                  onMakeBot={handleStartNewBot}
                  botActions={{
                    onOpenInbox: handleOpenBotInbox,
                    onEditBot: (id) => { const b = bots.find((x) => x.id === id); if (b) handleEditBot(b); },
                    onOpenBot: handleOpenBot,
                  }}
                />
              </div>
            )}
            <div ref={scrollBottomRef} />
          </div>
        </div>
        </div>

      {hasStartedChat && (
      <div style={styles.stickyBottomBar}>
        <div className="intro-composer is-chat">
          {renderComposer(composerChips(true), true, 'Ask a follow-up…')}
          <p className="ai-disclaimer">AccuTax AI can make mistakes. Check important figures before filing.</p>
        </div>
      </div>
      )}
        </>
        )}
        </div>

        {glanceShown && !glanceCollapsed && (
          <GlancePanel
            collapsed={false}
            onToggleCollapsed={toggleGlance}
            rows={glanceList}
            loading={glanceState === 'loading'}
            failed={glanceState === 'failed'}
            orgIds={scopeOrgIds}
            onAsk={handleSubmitQuery}
            onOpenInbox={handleOpenBotInbox}
            onRefresh={() => loadGlance(true)}
          />
        )}

        {showFilePreview && (
          <FilePreviewPanel
            key={previewFile.id || previewFile.name}
            item={previewFile}
            token={currentUser?.authenticated}
            width={canvasWidth}
            onWidthChange={setCanvasWidth}
            onClose={() => setPreviewFile(null)}
          />
        )}
        {!showFilePreview && showCanvas && (
          <AnswerCanvas
            spec={canvasSpec}
            artifact={canvasArtifact}
            artifacts={canvasArtifacts}
            token={currentUser?.authenticated}
            width={canvasWidth}
            onWidthChange={setCanvasWidth}
            onClose={() => setCanvasOpen(false)}
          />
        )}
        {railShown && (
          <ReportRail
            reports={reports}
            activeKey={showCanvas ? activeReportKey : null}
            glanceOpen={glanceShown && !glanceCollapsed}
            onToggleGlance={() => {
              if (showCanvas || showFilePreview) {
                // A report or file is in the panel: put the glance back in its place.
                setCanvasOpen(false);
                setPreviewFile(null);
                if (glanceCollapsed) toggleGlance();
              } else {
                toggleGlance();
              }
            }}
            onOpen={openReport}
            onClose={() => setCanvasOpen(false)}
          />
        )}
        {lightboxFile && (
          <ImageLightbox item={lightboxFile} token={currentUser?.authenticated} onClose={() => setLightboxFile(null)} />
        )}

      {/* Tenant Authentication & Switcher Modal */}
      {showAuthModal && (
        <TenantLoginModal tenants={availableTenants}
          currentTenant={activeTenant}
          onSelectTenant={(newTenant) => setActiveTenant(newTenant)}
          onClose={() => setShowAuthModal(false)}
        />
      )}

      {showHealthModal && (
        <ModelHealthModal
          token={currentUser?.authenticated || ''}
          onClose={() => setShowHealthModal(false)}
        />
      )}

      {showPrivacy && privacyAccess.admin && (
        <PrivacySnapshotsModal
          token={currentUser?.authenticated || ''}
          access={privacyAccess}
          orgIds={scopeOrgIds}
          orgNames={Object.fromEntries(availableTenants.map((t) => [tenantIdOf(t), t?.display_name || t?.name || t?.org_name]).filter(([, n]) => n))}
          onClose={() => setShowPrivacy(false)}
        />
      )}

      </div>
    </div>
    </div>
  );
}

// A line above the question box when this month's AI is running low, on the lite model, or used up.
const UsageBanner = ({ usage }) => {
  const owner = worstOwner(usage);
  if (!usage || usage.internal || !owner || usage.enforce === 'off' || usage.enforce === 'log') return null;
  const renews = owner.resets_at ? new Date(owner.resets_at).toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) : '';
  const mine = owner.user;
  let text = '';
  if (owner.state === 'blocked') text = `This month's AI is used up for ${usage.owners.length > 1 ? 'one of these organizations' : 'this organization'}. It renews on ${renews}.`;
  else if (owner.state === 'lite') text = `This month's AI is used up, so answers come from a faster, lighter model until ${renews}.`;
  else if (mine?.disabled) text = 'The account owner has turned AI off for you for this organization.';
  else if (mine?.percent != null && mine.percent >= 100) text = "You have used today's AI. It is available again at midnight.";
  else if (owner.state === 'warn') text = `${owner.percent}% of this month's AI is used. It renews on ${renews}.`;
  else if (mine?.percent != null && mine.percent >= 80) text = `You have used ${mine.percent}% of your AI for today.`;
  if (!text) return null;
  const strong = owner.state === 'blocked' || mine?.disabled || (mine?.percent ?? 0) >= 100;
  return (
    <div role="status" style={{ fontSize: 12.5, padding: '6px 12px', marginBottom: 6, borderRadius: 8,
      background: strong ? 'var(--danger-soft)' : 'var(--warning-soft)', color: strong ? 'var(--danger-ink)' : 'var(--warning-ink)' }}>
      {text}
    </div>
  );
};

const styles = {
  chatScrollArea: {
    flex: '1',
    minHeight: 0,
    overflowY: 'auto',
    padding: '20px 20px 36px',
    display: 'flex',
    flexDirection: 'column',
    // Soft fade at the bottom edge, so a line is never sliced in half against the composer.
    WebkitMaskImage: 'linear-gradient(to bottom, #000 calc(100% - 28px), transparent)',
    maskImage: 'linear-gradient(to bottom, #000 calc(100% - 28px), transparent)',
  },
  chatContent: {
    maxWidth: 'var(--chat-width)',
    width: '100%',
    margin: '0 auto',
  },
  chatContentIntro: {
    maxWidth: 'var(--content-width)',
    width: '100%',
    margin: 'auto',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
  },
  heroCenterContainer: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    padding: '20px 0 10px',
    textAlign: 'center',
    maxHeight: 'calc(100vh - 200px)',
  },
  heroHeader: {
    marginBottom: '4px',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
  },
  heroSparkleCircle: {
    width: '40px',
    height: '40px',
    borderRadius: 'var(--radius-md)',
    backgroundColor: 'var(--accent)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: '16px',
  },
  heroGreeting: {
    fontSize: 'var(--text-2xl)',
    fontWeight: 700,
    marginBottom: '8px',
    color: 'var(--ink)',
  },
  heroSubtitle: {
    fontSize: '0.9rem',
    color: 'var(--ink-soft)',
    maxWidth: '500px',
    lineHeight: 1.4,
  },
  activeConvoWrapper: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
  },
  convoHeaderBar: {
    display: 'flex',
    justifyContent: 'flex-end',
    marginBottom: '8px',
  },
  clearBtn: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    padding: '6px 12px',
    borderRadius: 'var(--radius-sm)',
    backgroundColor: 'rgba(var(--danger-rgb), 0.05)',
    border: '1px solid rgba(var(--danger-rgb), 0.15)',
    color: 'var(--danger)',
    fontSize: '0.75rem',
    fontWeight: 600,
    cursor: 'pointer',
    transition: 'background-color var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease)',
  },
  stickyBottomBar: {
    flexShrink: 0,
    background: 'linear-gradient(180deg, transparent 0%, var(--bg) 20%)',
    padding: '30px 20px 10px',
    zIndex: 40,
  },
  inputInnerWrapper: {
    maxWidth: 'var(--chat-width)',
    width: '100%',
    margin: '0 auto',
  },
  composerFooter: {
    position: 'relative',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    minHeight: '20px',
    marginTop: '6px',
    maxWidth: 'var(--chat-width)',
    width: '100%',
    margin: '6px auto 0',
  },
  // Just above the chat box's top right corner: the person's AI for today.
  composerTopMeter: {
    display: 'flex',
    justifyContent: 'flex-end',
    maxWidth: 'var(--content-width)',
    margin: '0 auto 6px',
    padding: '0 6px',
  },
  // Right of the footer line: the context meter.
  composerFooterMeter: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    position: 'absolute',
    right: '6px',
    top: '50%',
    transform: 'translateY(-50%)',
  },
};
