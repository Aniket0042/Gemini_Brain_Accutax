import { aiEndpoint,xhrAuthHeaders } from '../auth/session';
/**
 * api.js — API client service for communicating with the Gemini Brain FastAPI backend.
 * Calls the authenticated Nest AI gateway for queries, streams and files.
 */

import { uploadErrorMessage } from './attachments';

export const fetchQueryResponse = async (payload, token = '', signal = undefined) => {
  const headers = {
    'Content-Type': 'application/json',
    'Accept': 'application/json',
  };

  const response = await fetch('/api/v1/query', {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
    signal,
  });

  const responseData = await response.json().catch(() => null);

  if (!response.ok) {
    if (responseData && responseData.notice) {
      return responseData;
    }
    throw new Error((responseData && responseData.detail) || `Server returned status ${response.status}`);
  }

  return responseData;
};

export const fetchModelHealth = async (token = '') => {
  const headers = { 'Accept': 'application/json' };

  const response = await fetch('/api/v1/health/models', {
    method: 'GET',
    headers,
  });

  if (!response.ok) {
    throw new Error(`Failed to fetch model health diagnostics: ${response.statusText}`);
  }

  return await response.json();
};

export const streamQueryResponse = (payload, onChunk, onError, onComplete, token = '') => {
  const controller = new AbortController();

  const headers = {
    'Content-Type': 'application/json',
    'Accept': 'text/event-stream',
  };

  fetch('/api/v1/query/stream', {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
    signal: controller.signal,
  })
    .then(async (response) => {
      if (!response.ok) {
        // Read the body once: a second read of a used body fails.
        const raw = await response.text().catch(() => '');
        let errorData = null;
        try { errorData = JSON.parse(raw); } catch { /* not JSON */ }
        if (errorData && errorData.notice) {
          onChunk({ final_result: errorData });
          if (onComplete) onComplete();
          return;
        }
        // A refused attachment (404, 409, 422 ...) comes with a plain message for the user.
        const detail = errorData && errorData.detail;
        if (typeof detail === 'string' && detail) throw new Error(detail);
        if (detail && typeof detail === 'object' && detail.message) throw new Error(String(detail.message));
        throw new Error(`Streaming failed (${response.status})`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split('\n\n');
        buffer = parts.pop() || '';

        for (const part of parts) {
          const lines = part.split('\n');
          for (const line of lines) {
            const trimmed = line.trim();
            if (trimmed.startsWith('data: ')) {
              const jsonStr = trimmed.slice(6);
              if (jsonStr === '[DONE]') {
                continue;
              }
              try {
                const data = JSON.parse(jsonStr);
                onChunk(data);
              } catch (e) {
                console.warn('Could not parse an AI stream chunk');
              }
            }
          }
        }
      }
      if (onComplete) onComplete();
    })
    .catch((err) => {
      if (err.name !== 'AbortError' && onError) {
        onError(err.message || 'Stream connection error');
      }
    });

  return controller;
};

// GET /models lists the one answering model; the app only uses the call to
// spot an expired session (see App.jsx).
/** The specialist agents (GET /api/v1/agents): name, job, tools, and the question "Run now" sends. */
export const fetchAgents = async (token = '') => {
  const headers = { 'Accept': 'application/json' };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  const response = await fetch('/api/v1/agents', { method: 'GET', headers });
  if (!response.ok) {
    throw new Error(`Failed to load the agents: ${response.statusText}`);
  }
  return await response.json();
};

export const fetchModelCatalog = async (token = '') => {
  const headers = { 'Accept': 'application/json' };

  const response = await fetch('/api/v1/models', {
    method: 'GET',
    headers,
  });

  if (response.status === 401) {
    // The shared session was rejected; SessionRoot handles the 401.
    const err = new Error('Your session has expired. Please sign in again.');
    err.code = 'SESSION_EXPIRED';
    throw err;
  }

  if (!response.ok) {
    throw new Error(`Failed to load the model catalog: ${response.statusText}`);
  }

  return await response.json();
};

export const fetchTenants = async (token = '') => {
  const headers = { 'Accept': 'application/json' };

  const response = await fetch('/api/v1/tenants', {
    method: 'GET',
    headers,
  });

  if (!response.ok) {
    throw new Error(`Failed to fetch accessible tenants: ${response.statusText}`);
  }

  return await response.json();
};

export const fetchChatSessions = async (organizationId, token = '') => {
  const headers = { Accept: 'application/json' };
  const params = new URLSearchParams();
  if (organizationId != null && organizationId !== '') {
    params.set('organization_id', String(organizationId));
  }
  const qs = params.toString();
  const response = await fetch(`/api/v1/sessions${qs ? `?${qs}` : ''}`, { headers });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error((data && data.detail) || 'Failed to list chat sessions');
  }
  return data;
};

// Every chat thread of the signed-in user across all their organizations,
// newest first, one page at a time. Pass the previous page's next_cursor as `before`.
export const listChatSessions = async ({ limit = 30, before = null } = {}) => {
  const params = new URLSearchParams({ limit: String(limit) });
  if (before) params.set('before', before);
  const response = await fetch(`/api/v1/sessions?${params}`, { headers: { Accept: 'application/json' } });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error((data && data.detail) || 'Failed to list chat sessions');
  }
  return data;
};

// Saves a chat's title on the server so every device shows it.
export const renameChatSession = async (sessionId, name) => {
  const response = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ name }),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error((data && data.detail) || 'Failed to rename chat session');
  }
  return data;
};

export const fetchSessionMessages = async (sessionId, token = '', limit = 50, beforeId = null) => {
  const headers = { Accept: 'application/json' };
  const params = new URLSearchParams({ limit: String(limit) });
  if (beforeId != null) params.set('before_id', String(beforeId));
  const response = await fetch(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/messages?${params}`,
    { headers }
  );
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error((data && data.detail) || 'Failed to load chat messages');
  }
  return data;
};

// `organizationId` may be one id or an array of ids. A multi-org thread is
// created with its whole selection, which the backend then fixes for the
// thread's lifetime.
export const createChatSession = async (organizationId, token = '', sessionId) => {
  const headers = { 'Content-Type': 'application/json', Accept: 'application/json' };
  const ids = (Array.isArray(organizationId) ? organizationId : [organizationId])
    .filter((o) => o != null && o !== '')
    .map(Number);
  const body = ids.length > 1
    ? { organization_ids: ids }
    : { organization_id: ids.length === 1 ? ids[0] : undefined };
  if (sessionId) body.session_id = sessionId;
  const response = await fetch('/api/v1/sessions', {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error((data && data.detail) || 'Failed to create chat session');
  }
  return data;
};

export const deleteChatSession = async (sessionId, token = '') => {
  const headers = { Accept: 'application/json' };
  const response = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
    method: 'DELETE',
    headers,
  });
  if (response.status === 204 || response.ok) return true;
  const data = await response.json().catch(() => null);
  throw new Error((data && data.detail) || 'Failed to delete chat session');
};

// ── Files attached in chat (docs/DOCUMENT_UPLOAD_PLAN.md) ────────────────────

const authHeaders = () => ({});

// What the composer needs: whether this user may attach files, and the limits. A failure means "off".
export const fetchUploadConfig = async (token = '') => {
  try {
    const response = await fetch('/api/v1/uploads/config', { headers: { Accept: 'application/json', ...authHeaders(token) } });
    if (!response.ok) return { enabled: false };
    return await response.json();
  } catch {
    return { enabled: false };
  }
};

const failure = (status, body) => {
  const err = new Error(uploadErrorMessage(status, body));
  err.status = status;
  err.code = body && body.detail && body.detail.code ? body.detail.code : '';
  return err;
};

// Upload one file with progress (fetch has none). Returns { promise, abort }; the promise resolves to the
// server's UploadInfo and rejects with an Error whose message is for the user.
export const uploadFile = (file, { sessionId, organizationIds = [], token = '', onProgress } = {}) => {
  const xhr = new XMLHttpRequest();
  const promise = new Promise((resolve, reject) => {
    xhr.open('POST', aiEndpoint('/api/v1/uploads'));
    xhr.withCredentials=true;
    const auth=xhrAuthHeaders();
    if(!auth){reject(new Error('Your session must be verified before uploading.'));return;}
    for(const [key,value] of Object.entries(auth))xhr.setRequestHeader(key,value);
    xhr.setRequestHeader('Accept', 'application/json');
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      let body = null;
      try { body = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body);
      else reject(failure(xhr.status, body));
    };
    xhr.onerror = () => reject(failure(0, null));
    xhr.onabort = () => reject(Object.assign(new Error('Upload cancelled.'), { aborted: true }));
    const form = new FormData();
    form.append('file', file, file.name);
    form.append('session_id', sessionId);
    form.append('organization_ids', (organizationIds || []).join(','));
    xhr.send(form);
  });
  return { promise, abort: () => xhr.abort() };
};

export const fetchUpload = async (uploadId, token = '') => {
  const response = await fetch(`/api/v1/uploads/${encodeURIComponent(uploadId)}`, {
    headers: { Accept: 'application/json', ...authHeaders(token) },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw failure(response.status, body);
  return body;
};

// Removes a file that was not sent yet. Best effort: a draft the server keeps expires after a day.
export const deleteUpload = async (uploadId, token = '') => {
  try {
    await fetch(`/api/v1/uploads/${encodeURIComponent(uploadId)}`, { method: 'DELETE', headers: authHeaders(token) });
  } catch { /* ignore */ }
};

// ── Privacy snapshots (PII masking proof; admins in PII_SNAPSHOT_ADMINS only) ──
export const fetchPrivacyAccess = async (token = '') => {
  try {
    const response = await fetch('/api/v1/privacy/access', { headers: { Accept: 'application/json', ...authHeaders(token) } });
    return response.ok ? await response.json() : { admin: false };
  } catch {
    return { admin: false };
  }
};

export const fetchPrivacySnapshots = async (token = '', limit = 100, includeTest = false) => {
  const response = await fetch(`/api/v1/privacy/snapshots?limit=${limit}${includeTest ? '&include_test=true' : ''}`, {
    headers: { Accept: 'application/json', ...authHeaders(token) },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw failure(response.status, body);
  return body?.snapshots || [];
};

export const fetchPrivacySnapshot = async (id, token = '') => {
  const response = await fetch(`/api/v1/privacy/snapshots/${encodeURIComponent(id)}`, {
    headers: { Accept: 'application/json', ...authHeaders(token) },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw failure(response.status, body);
  return body;
};

// The snapshot as a self-contained HTML page, saved as a file (open it and print to PDF to share).
export const downloadPrivacySnapshot = async (id, token = '') => {
  const response = await fetch(`/api/v1/privacy/snapshots/${encodeURIComponent(id)}/export`, { headers: authHeaders(token) });
  if (!response.ok) throw failure(response.status, await response.json().catch(() => null));
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = `privacy-snapshot-${id}.html`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
};

// Live before/after demo: one question with masking on; the reply has the same shape as a snapshot.
export const runPrivacyDemo = async (question, organizationIds = [], token = '') => {
  const response = await fetch('/api/v1/privacy/demo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json', ...authHeaders(token) },
    body: JSON.stringify({ question, organization_ids: organizationIds }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw failure(response.status, body);
  return body;
};

// ── AI usage (docs/ORG_TOKEN_LIMITS_STRATEGY.md): bars for everyone, the owner page, the admin page ──
const usageJson = async (path, token, init = {}) => {
  const response = await fetch(`/api/v1/usage${path}`, {
    ...init,
    headers: { Accept: 'application/json', ...(init.body ? { 'Content-Type': 'application/json' } : {}), ...authHeaders(token) },
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try { detail = (await response.json()).detail || detail; } catch { /* keep the status */ }
    throw new Error(typeof detail === 'string' ? detail : detail.message || 'Request failed');
  }
  return response.json();
};

// null when usage tracking is off or the call fails: the app then shows no meter.
export const fetchUsage = async (orgIds = [], token = '') => {
  try {
    const qs = orgIds.length ? `?org_ids=${orgIds.map(Number).join(',')}` : '';
    return await usageJson(qs, token);
  } catch {
    return null;
  }
};
export const fetchOwnerUsage = (token = '') => usageJson('/owner', token);
export const fetchMyUsage = (token = '') => usageJson('/me', token);
export const setMemberCap = (userId, dailyCredits, disabled, token = '') =>
  usageJson(`/owner/members/${encodeURIComponent(userId)}`, token, {
    method: 'PUT', body: JSON.stringify({ daily_credits: dailyCredits, disabled }),
  });
export const fetchUsageAdmin = (token = '') => usageJson('/admin', token);
// One person's use of a bucket this month; ownerId null: the caller's own bucket (owner page).
export const fetchMemberUsage = (userId, ownerId = null, token = '') => usageJson(
  ownerId == null
    ? `/owner/members/${encodeURIComponent(userId)}/events`
    : `/admin/owners/${encodeURIComponent(ownerId)}/members/${encodeURIComponent(userId)}/events`,
  token,
);
export const searchUsageOwners = (text, token = '') => usageJson(`/admin/owners?q=${encodeURIComponent(text)}`, token);
export const fetchUsageAdminOwner = (ownerId, token = '') => usageJson(`/admin/owners/${encodeURIComponent(ownerId)}`, token);
export const setOwnerPlan = (ownerId, plan, monthlyCredits, userDailyCredits, token = '') =>
  usageJson(`/admin/owners/${encodeURIComponent(ownerId)}/plan`, token, {
    method: 'PUT', body: JSON.stringify({ plan, monthly_credits: monthlyCredits, user_daily_credits: userDailyCredits }),
  });
export const addOwnerTopup = (ownerId, credits, reason, expiresDays, token = '') =>
  usageJson(`/admin/owners/${encodeURIComponent(ownerId)}/topups`, token, {
    method: 'POST', body: JSON.stringify({ credits, reason, expires_days: expiresDays }),
  });

// ── Gmail connector (read only; backend gmail/) ──────────────────────────────
const gmailHeaders = (token, json = false) => ({
  Accept: 'application/json',
  ...(json ? { 'Content-Type': 'application/json' } : {}),
  ...(token ? { Authorization: `Bearer ${token}` } : {}),
});

export const fetchGmailStatus = async (token = '') => {
  try {
    const response = await fetch('/api/v1/gmail/status', { headers: gmailHeaders(token) });
    return response.ok ? await response.json() : { available: false, connected: false };
  } catch {
    return { available: false, connected: false };
  }
};

export const startGmailConnect = async (returnTo = '/', token = '', write = true) => {
  const response = await fetch('/api/v1/gmail/connect', {
    method: 'POST',
    headers: gmailHeaders(token, true),
    body: JSON.stringify({ return_to: returnTo, write }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok || !body?.url) throw new Error((body && body.detail) || 'Gmail could not be connected');
  return body.url;
};

export const disconnectGmail = async (token = '') => {
  const response = await fetch('/api/v1/gmail/disconnect', { method: 'POST', headers: gmailHeaders(token) });
  if (!response.ok) throw new Error('Gmail could not be disconnected');
  return response.json();
};

// ── Outlook connector (backend outlook/): same routes under /api/v1/outlook ──────────
export const fetchOutlookStatus = async (token = '') => {
  try {
    const response = await fetch('/api/v1/outlook/status', { headers: gmailHeaders(token) });
    return response.ok ? await response.json() : { available: false, connected: false };
  } catch {
    return { available: false, connected: false };
  }
};

export const startOutlookConnect = async (returnTo = '/', token = '', write = true) => {
  const response = await fetch('/api/v1/outlook/connect', {
    method: 'POST',
    headers: gmailHeaders(token, true),
    body: JSON.stringify({ return_to: returnTo, write }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok || !body?.url) throw new Error((body && body.detail) || 'Outlook could not be connected');
  return body.url;
};

export const disconnectOutlook = async (token = '') => {
  const response = await fetch('/api/v1/outlook/disconnect', { method: 'POST', headers: gmailHeaders(token) });
  if (!response.ok) throw new Error('Outlook could not be disconnected');
  return response.json();
};

export const completeOutlookConnect = async (url, token = '') => {
  const response = await fetch('/api/v1/outlook/complete', {
    method: 'POST',
    headers: gmailHeaders(token, true),
    body: JSON.stringify({ url }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error((body && body.detail) || 'Outlook could not be connected');
  return body;
};

// ── File connectors (backend sharepoint/, gdrive/): /api/v1/sharepoint and /api/v1/gdrive, read only ──────
const FILE_NONE = { available: false, connected: false };

export const fetchFileStatus = async (provider, token = '') => {
  try {
    const response = await fetch(`/api/v1/${provider}/status`, { headers: gmailHeaders(token) });
    return response.ok ? await response.json() : FILE_NONE;
  } catch {
    return FILE_NONE;
  }
};

export const startFileConnect = async (provider, returnTo = '/', token = '') => {
  const response = await fetch(`/api/v1/${provider}/connect`, {
    method: 'POST',
    headers: gmailHeaders(token, true),
    body: JSON.stringify({ return_to: returnTo }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok || !body?.url) throw new Error((body && body.detail) || 'Could not start the sign-in');
  return body.url;
};

export const disconnectFiles = async (provider, token = '') => {
  const response = await fetch(`/api/v1/${provider}/disconnect`, { method: 'POST', headers: gmailHeaders(token) });
  if (!response.ok) throw new Error('Could not disconnect');
  return response.json();
};

export const completeFileConnect = async (provider, url, token = '') => {
  const response = await fetch(`/api/v1/${provider}/complete`, {
    method: 'POST',
    headers: gmailHeaders(token, true),
    body: JSON.stringify({ url }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error((body && body.detail) || 'Could not finish connecting');
  return body;
};

export const completeGmailConnect = async (url, token = '') => {
  const response = await fetch('/api/v1/gmail/complete', {
    method: 'POST',
    headers: gmailHeaders(token, true),
    body: JSON.stringify({ url }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error((body && body.detail) || 'Gmail could not be connected');
  return body;
};

// "Books at a glance" on the chat home: cash, overdue invoices and bills, last VAT return. null when it failed.
export const fetchGlance = async (orgIds = [], { refresh = false } = {}) => {
  try {
    const qs = new URLSearchParams();
    orgIds.map(Number).filter(Number.isFinite).forEach((id) => qs.append('organization_ids', String(id)));
    if (refresh) qs.set('refresh', 'true');
    const response = await fetch(`/api/v1/glance${qs.toString() ? `?${qs}` : ''}`, { headers: { Accept: 'application/json' } });
    if (!response.ok) return null;
    return await response.json();
  } catch {
    return null;
  }
};

// The records behind one figure of the chat home ("Behind this answer"). Throws with the server's words on failure.
export const fetchGlanceDetail = async (kind, orgIds = []) => {
  const qs = new URLSearchParams({ kind });
  orgIds.map(Number).filter(Number.isFinite).forEach((id) => qs.append('organization_ids', String(id)));
  const response = await fetch(`/api/v1/glance/detail?${qs}`, { headers: { Accept: 'application/json' } });
  if (!response.ok) {
    let detail = '';
    try { detail = (await response.json()).detail || ''; } catch { /* no body */ }
    throw new Error(detail || 'The records could not be loaded just now.');
  }
  return response.json();
};

// The "AI Artifacts" library: reports, attached files, bot findings and digests of this person.
export const fetchLibrary = async () => {
  const response = await fetch('/api/v1/library', { headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error('The library could not be loaded just now.');
  return response.json();
};

export const setLibraryPrefs = async (key, prefs) => {
  const response = await fetch('/api/v1/library/prefs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ key, ...prefs }),
  });
  if (!response.ok) throw new Error('That change could not be saved.');
  return response.json();
};

// The report behind a library card (its validated spec), for the preview.
export const fetchLibraryReport = async (artifactId) => {
  const response = await fetch(`/api/v1/library/reports/${encodeURIComponent(artifactId)}`, { headers: { Accept: 'application/json' } });
  if (!response.ok) {
    let detail = '';
    try { detail = (await response.json()).detail || ''; } catch { /* no body */ }
    throw new Error(typeof detail === 'string' && detail ? detail : 'This report could not be opened.');
  }
  return response.json();
};

// Delete one library item for good: a report with all its files, or an attached file.
export const deleteLibraryItem = async (key) => {
  const response = await fetch(`/api/v1/library/items?key=${encodeURIComponent(key)}`, { method: 'DELETE', headers: { Accept: 'application/json' } });
  if (!response.ok) {
    let detail = '';
    try { detail = (await response.json()).detail || ''; } catch { /* no body */ }
    throw new Error(typeof detail === 'string' && detail ? detail : 'That item could not be deleted.');
  }
  return response.json();
};
