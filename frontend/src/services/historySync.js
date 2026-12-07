// The sidebar's chat list: the server's thread list is the truth, the
// browser's copy only a cache. Kept free of React and storage so it runs
// under node tests (historySync.node.test.mjs).
import { isSessionId } from './sessionId.js';

// A chat sent from this tab this recently may not be on the server list yet.
const JUST_SENT_MS = 2 * 60_000;

// The thread's server title, unless it is still the default.
export function serverTitle(s) {
  const name = (s?.name || '').trim();
  return name && name !== 'New Chat' ? name : '';
}

// Merge one page of the server's thread list into the sidebar list.
// `prune` drops cached chats the server no longer has (deleted on another
// device): only those that would have been on this page, i.e. newer than its
// oldest row, or every one when the page is the last.
export function mergeServerSessions(prev, sessions, { prune = false, complete = false, deleted = new Set(), now = Date.now() } = {}) {
  const bySession = new Map();
  for (const e of prev) if (isSessionId(e.sessionId)) bySession.set(e.sessionId, e);
  const seen = new Set();
  const merged = [];
  for (const s of sessions || []) {
    if (!isSessionId(s.id) || deleted.has(s.id)) continue;
    seen.add(s.id);
    const local = bySession.get(s.id);
    const ids = Array.isArray(s.organization_ids) && s.organization_ids.length
      ? s.organization_ids.map(Number)
      : (s.organization_id != null ? [Number(s.organization_id)] : (local?.organizationIds || []));
    const serverTs = s.updated_at || s.created_at;
    const localTs = local?.timestamp;
    const title = serverTitle(s);
    merged.push({
      ...(local || {}),
      id: local?.id ?? s.id,
      sessionId: s.id,
      title: title || local?.title || (s.first_question || '').trim().slice(0, 50) || 'New chat',
      titleAi: local?.titleAi || Boolean(title),
      preview: local?.preview || '',
      timestamp: localTs && new Date(localTs) > new Date(serverTs) ? localTs : serverTs,
      organizationId: ids[0] ?? local?.organizationId ?? null,
      organizationIds: ids,
      messageCount: s.message_count,
    });
  }
  const oldest = sessions?.length ? new Date(sessions[sessions.length - 1].updated_at || 0) : null;
  for (const e of prev) {
    if (isSessionId(e.sessionId) && seen.has(e.sessionId)) continue;
    const onServerPage = isSessionId(e.sessionId) && (complete || (oldest && new Date(e.timestamp) > oldest));
    // A chat sent from this tab in the last moments may not be listed yet.
    const justNow = now - new Date(e.timestamp).getTime() < JUST_SENT_MS;
    if (prune && onServerPage && !justNow) continue;
    merged.push(e);
  }
  return merged.sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
}
