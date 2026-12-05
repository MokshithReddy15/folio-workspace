const $ = s => document.querySelector(s);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function icon(name, cls) {
  return (window.FolioIcons && typeof window.FolioIcons.svg === 'function')
    ? window.FolioIcons.svg(name, cls)
    : '';
}

function docIconHtml(docType) {
  return (window.FolioIcons && typeof window.FolioIcons.docIcon === 'function')
    ? window.FolioIcons.docIcon(docType)
    : icon('file');
}

function providerIconName(modeCls) {
  if (modeCls === 'local') return 'cpu';
  if (modeCls === 'hosted') return 'cloud';
  if (modeCls === 'off') return 'search';
  return 'sparkles';
}

function applyTheme(nextTheme) {
  const theme = nextTheme === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', theme);
  localStorage.setItem('folio-theme', theme);
  const btn = $('#theme-toggle');
  if (btn) {
    btn.innerHTML = theme === 'dark' ? icon('sun') : icon('moon');
    btn.title = theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme';
    btn.setAttribute('aria-label', btn.title);
    btn.setAttribute('aria-pressed', theme === 'light' ? 'true' : 'false');
  }
}

function initTheme() {
  const saved = localStorage.getItem('folio-theme');
  applyTheme(saved === 'light' ? 'light' : 'dark');
  const btn = $('#theme-toggle');
  if (btn) {
    btn.onclick = () => {
      const current = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
      applyTheme(current === 'dark' ? 'light' : 'dark');
    };
  }
}

function initSidebarToggle() {
  const isMobile = () => window.matchMedia('(max-width: 900px)').matches;
  if (!isMobile() && localStorage.getItem('folio-sidebar-collapsed') === '1') {
    document.body.classList.add('sidebar-collapsed');
  }
  const toggleBtn = $('#sidebar-toggle');
  const backdrop = $('#sidebar-backdrop');
  if (toggleBtn) {
    toggleBtn.innerHTML = icon('sidebar');
    toggleBtn.onclick = () => {
      if (isMobile()) {
        document.body.classList.toggle('sidebar-open');
      } else {
        const collapsed = document.body.classList.toggle('sidebar-collapsed');
        localStorage.setItem('folio-sidebar-collapsed', collapsed ? '1' : '0');
      }
    };
  }
  if (backdrop) {
    backdrop.onclick = () => document.body.classList.remove('sidebar-open');
  }
}

function hydrateShellIcons() {
  const brandMark = $('.brand-mark');
  if (brandMark) brandMark.innerHTML = icon('logo');
  const addBtn = $('#add');
  if (addBtn) addBtn.innerHTML = icon('plus');
  const navMap = { chat: 'chat', sources: 'sources', graph: 'graph', study: 'study', settings: 'settings' };
  document.querySelectorAll('nav button[data-view]').forEach(btn => {
    const ic = btn.querySelector('.nav-icon');
    const name = navMap[btn.dataset.view];
    if (ic && name) ic.innerHTML = icon(name);
  });
  const newChatBtn = $('#new-chat');
  if (newChatBtn) newChatBtn.innerHTML = icon('plus') + ' <span>New chat</span>';
  const closeReaderBtn = $('#close');
  if (closeReaderBtn) closeReaderBtn.innerHTML = icon('close') + ' <span>Close</span>';
}

function initGlobalShortcuts() {
  window.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (tab === 'chat') {
        $('#question')?.focus();
      } else if (tab === 'graph') {
        const gInput = $('#graph-explorer input[type="search"], #graph-explorer input[type="text"], .graph-tools input');
        gInput?.focus();
      } else if (tab === 'sources') {
        const sInput = $('#content input[type="search"], #upload-category');
        sInput?.focus();
      } else {
        $('#question')?.focus();
      }
      return;
    }
    if (e.key === 'Escape') {
      const reader = $('#reader');
      if (reader?.open) {
        reader.close();
        return;
      }
      const openDialogs = [...document.querySelectorAll('dialog[open]')];
      if (openDialogs.length) {
        openDialogs[openDialogs.length - 1].close();
        return;
      }
      const fsStage = $('.graph-stage.is-fullscreen');
      if (fsStage) {
        fsStage.classList.remove('is-fullscreen');
        return;
      }
      if (document.body.classList.contains('sidebar-open')) {
        document.body.classList.remove('sidebar-open');
      }
    }
  });
}

// Prevent browser from opening dropped files outside the dropzone
window.addEventListener('dragover', e => { e.preventDefault(); });
window.addEventListener('drop', e => {
  if (!e.target?.closest?.('#upload-dropzone')) e.preventDefault();
});

const VALID_VIEWS = new Set(['chat', 'sources', 'graph', 'study', 'settings']);
const initialView = new URLSearchParams(location.search).get('view');
let tab = VALID_VIEWS.has(initialView) ? initialView : 'chat';
let works = [];
let wid = Number(localStorage.getItem('folio-workspace')) || 1;
let activeConvId = loadStoredConvId(wid);
let conversations = [];
let activeScope = loadStoredScope(wid);
let splitGraphOpen = localStorage.getItem('folio-split-graph') === '1';
let ticket = 0;
let refreshTimer;
let healthCache = null;

const PIPELINE_STAGES = ['Uploaded', 'OCR/Parsing', 'AI Tagging', 'Indexed', 'Graph Updated'];

function loadStoredConvId(workspaceId) {
  const raw = localStorage.getItem('folio-conv-' + workspaceId);
  const num = Number(raw);
  return Number.isInteger(num) && num > 0 ? num : null;
}

function saveStoredConvId(workspaceId, convId) {
  if (convId) localStorage.setItem('folio-conv-' + workspaceId, String(convId));
  else localStorage.removeItem('folio-conv-' + workspaceId);
}

function loadStoredScope(workspaceId) {
  try {
    const raw = localStorage.getItem('folio-scope-' + workspaceId);
    if (!raw) return null;
    const obj = JSON.parse(raw);
    return obj && typeof obj === 'object' ? obj : null;
  } catch (_) {
    return null;
  }
}

function saveStoredScope(workspaceId, scope) {
  if (scope) localStorage.setItem('folio-scope-' + workspaceId, JSON.stringify(scope));
  else localStorage.removeItem('folio-scope-' + workspaceId);
}

function syncUrl(view) {
  const url = new URL(location.href);
  if (url.searchParams.get('view') !== view) {
    url.searchParams.set('view', view);
    history.replaceState(null, '', url.pathname + url.search + url.hash);
  }
}

function switchTab(next) {
  tab = VALID_VIEWS.has(next) ? next : 'chat';
  document.body.classList.remove('sidebar-open');
  syncUrl(tab);
  render();
}

async function api(url, method = 'GET', payload) {
  const opt = { method, headers: { 'X-Workspace-Request': '1' } };
  if (payload instanceof FormData) opt.body = payload;
  else if (payload !== undefined) {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(payload);
  }
  const res = await fetch(url, opt);
  if (!res.ok) throw Error((await res.json().catch(() => ({}))).error || 'Request failed (' + res.status + ')');
  return res.json();
}

const path = s => '/api/w/' + wid + '/' + s;

function notice(msg) {
  $('#notice').textContent = msg;
  setTimeout(() => { if ($('#notice').textContent === msg) $('#notice').textContent = ''; }, 4500);
}
window.addEventListener('unhandledrejection', e => { notice(e.reason?.message || 'Request failed'); });

function parseJsonValue(value, fallback) {
  if (value !== null && value !== undefined && typeof value === 'object') return value;
  if (typeof value === 'string' && value.trim()) {
    try { return JSON.parse(value); } catch { return fallback; }
  }
  return fallback;
}

function parseList(value) {
  const parsed = parseJsonValue(value, []);
  return Array.isArray(parsed) ? parsed : [];
}

function parseObject(value) {
  const parsed = parseJsonValue(value, {});
  return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
}

async function fetchHealth() {
  if (healthCache) return healthCache;
  try {
    healthCache = await api('/api/health');
  } catch {
    healthCache = null;
  }
  return healthCache;
}

function describeMode(config) {
  if (!config) {
    return {
      cls: 'unknown',
      short: 'Status unavailable',
      badge: 'Model status unavailable',
      detail: 'Could not reach workspace model configuration',
    };
  }
  const mode = config.mode || 'unknown';
  const provider = config.provider || 'unknown';
  const model = config.model || '';
  const resolved = config.resolved_model || '';
  const displayModel = resolved && resolved !== model ? resolved : model;

  if (mode === 'local') {
    const label = displayModel || 'Ollama';
    return {
      cls: 'local',
      short: 'Local AI · Ollama',
      badge: 'Local Ollama · ' + label,
      detail: 'Answers generated locally with Ollama (' + label + ')',
    };
  }
  if (mode === 'hosted') {
    const providerName = provider === 'openrouter' ? 'OpenRouter' : (provider === 'openai' ? 'OpenAI' : provider);
    const label = resolved && model && resolved !== model ? resolved + ' via ' + model : (displayModel || providerName);
    return {
      cls: 'hosted',
      short: 'Hosted · ' + providerName,
      badge: 'Hosted ' + providerName + (displayModel ? ' · ' + displayModel : ''),
      detail: 'Hosted generation via ' + providerName + ' (' + label + ')' + (config.session_key ? ' · session key active' : ''),
    };
  }
  if (mode === 'off') {
    return {
      cls: 'off',
      short: 'Excerpt search',
      badge: 'Excerpt search · AI off',
      detail: 'Model generation disabled; chat returns matching source excerpts',
    };
  }
  return {
    cls: 'unknown',
    short: 'Unknown mode',
    badge: 'Unknown provider (' + provider + ')',
    detail: 'Unrecognized chat provider configuration',
  };
}

function updateStatusUi(config, health) {
  const info = describeMode(config);
  const el = $('#workspace-status');
  if (!el) return info;
  el.dataset.mode = info.cls;
  const dbName = health?.db_name || (health?.db ? String(health.db).split(/[/\\]/).pop() : '');
  const dbFull = health?.db_resolved || health?.db || '';
  const tooltipParts = [info.detail];
  if (dbFull) tooltipParts.push('DB: ' + dbFull);
  if (health?.build) tooltipParts.push('Build: ' + health.build);
  if (health?.pid) tooltipParts.push('PID: ' + health.pid);
  el.title = tooltipParts.join('\n');
  const modeSpan = $('#status-mode');
  const dbSpan = $('#status-db');
  const iconEl = el.querySelector('.status-line i');
  if (iconEl) iconEl.innerHTML = icon(providerIconName(info.cls));
  if (modeSpan) modeSpan.textContent = info.short;
  if (dbSpan) {
    const parts = [];
    if (dbName) parts.push('DB: ' + dbName);
    if (health?.build) parts.push(health.build);
    dbSpan.textContent = parts.join(' · ');
  }
  return { ...info, tooltip: tooltipParts.join('\n') };
}

async function worklist() {
  works = await api('/api/workspaces');
  if (!works.some(w => w.id === wid)) {
    wid = works[0].id;
    activeConvId = loadStoredConvId(wid);
    activeScope = loadStoredScope(wid);
  }
  $('#workspace').innerHTML = works.map(w => '<option value="' + w.id + '">' + esc(w.name) + '</option>').join('');
  $('#workspace').value = wid;
}

$('#workspace').onchange = e => {
  wid = Number(e.target.value);
  localStorage.setItem('folio-workspace', wid);
  activeConvId = loadStoredConvId(wid);
  activeScope = loadStoredScope(wid);
  conversations = [];
  render();
};

$('#add').onclick = async () => {
  const name = prompt('Workspace name');
  if (!name?.trim()) return;
  wid = (await api('/api/workspaces', 'POST', { name })).id;
  await worklist();
  localStorage.setItem('folio-workspace', wid);
  activeConvId = null;
  activeScope = null;
  conversations = [];
  render();
};

document.querySelectorAll('nav button').forEach(b => b.onclick = () => switchTab(b.dataset.view));

async function fetchConversations() {
  const ws = wid;
  let fetched = [];
  try {
    const list = await api(path('conversations'));
    fetched = Array.isArray(list) ? list : [];
  } catch {
    fetched = [];
  }
  if (ws !== wid) return conversations;
  conversations = fetched;
  if (conversations.length && (!activeConvId || !conversations.some(c => c.id === activeConvId))) {
    activeConvId = conversations[0].id;
    saveStoredConvId(wid, activeConvId);
  } else if (!conversations.length) {
    activeConvId = null;
    saveStoredConvId(wid, null);
  }
  renderConversationsSidebar();
  return conversations;
}

function renderConversationsSidebar() {
  const listEl = $('#conversation-list');
  if (!listEl) return;
  if (!conversations.length) {
    listEl.innerHTML = '<div class="conv-empty">No saved threads yet</div>';
    return;
  }
  listEl.innerHTML = conversations.map(c => {
    const isAct = c.id === activeConvId;
    const title = c.title && String(c.title).trim() ? c.title : 'Conversation #' + c.id;
    const count = c.message_count != null ? '<span class="conv-count">' + c.message_count + '</span>' : '';
    return '<div class="conv-item' + (isAct ? ' active' : '') + '" role="listitem">' +
      '<button type="button" class="conv-select" data-conv-id="' + c.id + '" title="' + esc(title) + '">' +
        '<span class="conv-title">' + esc(title) + '</span>' + count +
      '</button>' +
      '<button type="button" class="conv-del" data-del-conv="' + c.id + '" aria-label="Delete conversation" title="Delete thread">' + (icon('trash') || '×') + '</button>' +
    '</div>';
  }).join('');

  listEl.querySelectorAll('[data-conv-id]').forEach(btn => {
    btn.onclick = () => {
      activeConvId = Number(btn.dataset.convId);
      saveStoredConvId(wid, activeConvId);
      renderConversationsSidebar();
      if (tab !== 'chat') switchTab('chat');
      else render();
    };
  });

  listEl.querySelectorAll('[data-del-conv]').forEach(btn => {
    btn.onclick = async e => {
      e.stopPropagation();
      const cid = Number(btn.dataset.delConv);
      await api(path('conversations/' + cid), 'DELETE');
      if (activeConvId === cid) {
        activeConvId = null;
        saveStoredConvId(wid, null);
      }
      await fetchConversations();
      if (tab === 'chat') await render();
    };
  });
}

if ($('#new-chat')) {
  $('#new-chat').onclick = async () => {
    try {
      const created = await api(path('conversations'), 'POST', { title: 'New chat' });
      activeConvId = created?.id || null;
      saveStoredConvId(wid, activeConvId);
    } catch {
      activeConvId = null;
      saveStoredConvId(wid, null);
    }
    if (tab !== 'chat') {
      switchTab('chat');
    } else {
      await render();
      $('#question')?.focus();
    }
  };
}

let readerTicket = 0;
$('#close').onclick = () => $('#reader').close();

async function read(id, highlightQuery = '') {
  const attempt = ++readerTicket, ws = wid, view = ticket;
  const r = await api(path('evidence/' + id));
  if (ws !== wid || view !== ticket || attempt !== readerTicket) return;
  $('#rtitle').textContent = r.name;
  const locMeta = [
    r.loc,
    r.doc_type ? formatDocType(r.doc_type) : '',
    r.unit_number != null ? 'Unit ' + r.unit_number + (r.unit_title ? ' · ' + r.unit_title : '') : '',
    r.role,
    r.year,
    r.superseded ? 'superseded revision' : '',
  ].filter(Boolean).join(' · ');
  $('#rloc').textContent = locMeta;
  const formatted = r.display_body || r.body;
  $('#rbody').innerHTML = (highlightQuery && typeof window.FolioMarkdownMath.highlightPassage === 'function')
    ? window.FolioMarkdownMath.highlightPassage(formatted, highlightQuery)
    : window.FolioMarkdownMath.renderPassage(formatted);
  const original = $('#raw-passage');
  original.open = false;
  original.hidden = formatted === r.body && !$('#rbody').querySelector('[role=math]');
  original.querySelector('pre').textContent = r.body;
  $('#original').href = path('source/' + r.s);
  const old = $('#context');
  if (old) old.remove();
  const context = document.createElement('section');
  context.id = 'context';
  $('#reader').append(context);
  const links = await api(path('evidence/' + id + '/links'));
  if (ws !== wid || view !== ticket || attempt !== readerTicket) return;
  context.innerHTML =
    (r.name.toLowerCase().endsWith('.pdf')
      ? '<details><summary>View original page</summary><img alt="Original PDF page" style="width:100%" loading="lazy" src="' + path('evidence/' + id + '/page') + '"></details>'
      : '') +
    '<h2>Connections</h2><div id="related"></div><details><summary>Add a reviewed connection</summary><form id="triple">' +
    '<label class="field">Subject<input required name="subject"></label>' +
    '<label class="field">Relationship<input required name="relation"></label>' +
    '<label class="field">Object<input required name="object"></label>' +
    '<button>Save connection</button></form></details>';
  const show = arr => {
    $('#related').innerHTML = arr.length
      ? arr.map(l => '<p>' + esc(l.a || r.name) + ' <small>' + esc(l.rel) + '</small> ' + esc(l.b) + '</p>').join('')
      : '<p>No connections recorded for this passage.</p>';
  };
  show(links);
  $('#triple').onsubmit = async event => {
    event.preventDefault();
    const form = event.target;
    show(await api(path('evidence/' + id + '/links'), 'POST', Object.fromEntries(new FormData(form))));
    form.reset();
    notice('Connection saved');
    if (tab === 'graph' || splitGraphOpen) {
      $('#reader').addEventListener('close', () => {
        if (ws === wid && view === ticket) render();
      }, { once: true });
    }
  };
  if (!$('#reader').open) $('#reader').showModal();
}

function formatDocType(raw) {
  const map = {
    course_handout: 'Course Handout',
    unit_ppt: 'Unit PPT / Notes',
    practice_question: 'Practice Questions',
    practice_set: 'Practice Set',
    pyq: 'PYQ',
    pyq_paper: 'PYQ Paper',
    pyq_question: 'PYQ Question',
  };
  const key = String(raw || '').toLowerCase();
  return map[key] || (raw ? String(raw).replace(/_/g, ' ') : '');
}

function formatIntent(intent, mode) {
  const val = String(intent || '').toUpperCase();
  if (val === 'CASUAL' || val === 'RAG_STUDY' || val === 'GRAPH_QUERY') return val;
  if (String(mode || '').toLowerCase() === 'greeting') return 'CASUAL';
  return 'RAG_STUDY';
}

function intentLabelInfo(intent, mode) {
  const code = formatIntent(intent, mode);
  if (code === 'CASUAL') return { code: 'CASUAL', cls: 'intent-casual', title: 'Casual / direct response (0 documents searched)' };
  if (code === 'GRAPH_QUERY') return { code: 'GRAPH_QUERY', cls: 'intent-graph', title: 'Answered directly from Knowledge Graph structure' };
  return { code: 'RAG_STUDY', cls: 'intent-rag', title: 'Hybrid Vector + BM25 + Graph-augmented study retrieval' };
}

function formatScopeLabel(scope) {
  if (!scope || typeof scope !== 'object') return '';
  if (scope.label) return String(scope.label);
  if (scope.unit_number != null) return 'Unit ' + scope.unit_number + (scope.unit_title ? ': ' + scope.unit_title : '');
  if (scope.node_id) return String(scope.node_id);
  if (scope.source_id != null) return 'Source #' + scope.source_id;
  return '';
}

function renderScopeChipHtml(scope, removable = true) {
  const label = formatScopeLabel(scope);
  if (!label) return '';
  return '<span class="scope-chip">' +
    '<span>Scoped to: <strong>' + esc(label) + '</strong></span>' +
    (removable ? '<button type="button" class="scope-clear" id="clear-scope" aria-label="Clear scope">×</button>' : '') +
  '</span>';
}

function extractCitedNumbers(answer, maxIndex) {
  const nums = new Set();
  const text = String(answer || '');
  for (const match of text.matchAll(/\[(\d+(?:\s*,\s*\d+)*)\]/g)) {
    for (const part of match[1].split(',')) {
      const n = Number(part.trim());
      if (Number.isInteger(n) && n >= 1 && n <= maxIndex) nums.add(n);
    }
  }
  return nums;
}

function formatReason(reason, mode) {
  const r = String(reason || '').trim();
  if (!r) return '';
  if (r === 'greeting' && String(mode || '').toLowerCase() === 'greeting') {
    return 'No documents searched';
  }
  if (r.startsWith('missing_source_')) {
    return 'Missing source: ' + r.slice('missing_source_'.length);
  }
  if (!r.includes(' ') && r.includes('_')) {
    const spaced = r.replace(/_/g, ' ');
    return spaced.charAt(0).toUpperCase() + spaced.slice(1);
  }
  return r;
}

function renderRichBody(text) {
  if (window.FolioMarkdownMath && typeof window.FolioMarkdownMath.renderRichAnswer === 'function') {
    return window.FolioMarkdownMath.renderRichAnswer(text || '');
  }
  return '<p class="md-p">' + esc(text || '') + '</p>';
}

function buildExpandableCitationCard(r, num, isCandidate = false) {
  const docTypeLabel = formatDocType(r.doc_type || r.role || '');
  const dIcon = docIconHtml(r.doc_type || r.role || '');
  const unitText = r.unit_number != null
    ? 'Unit ' + r.unit_number + (r.unit_title ? ' · ' + r.unit_title : '')
    : '';
  const pageText = r.page_num != null ? 'Page/Slide ' + r.page_num : '';
  const topics = Array.isArray(r.topics) ? r.topics : parseList(r.topics);
  const sup = r.superseded ? '<span class="superseded-note">(superseded)</span>' : '';
  const pillCls = isCandidate ? 'candidate-chip' : 'cite';
  const inferredBadge = r.is_inferred ? '<span class="cite-mini-pill inferred-pill" title="Connected via inferred topic link">Inferred link</span>' : '';
  const pathText = Array.isArray(r.path_steps) && r.path_steps.length
    ? r.path_steps.map(step => [step.src || step.a || '', step.rel || '', step.dst || step.b || ''].filter(Boolean).join(' → ')).join(' | ')
    : '';

  return '<div class="cite-card citation-card' + (isCandidate ? ' is-candidate' : '') + '" data-cite-num="' + num + '">' +
    '<div class="cite-pill-row">' +
      '<button type="button" class="' + pillCls + '" data-e="' + esc(r.id) + '">' + dIcon + ' <span>[' + num + '] ' + esc(r.name) + (r.loc ? ' · ' + esc(r.loc) : '') + sup + '</span></button>' +
      (docTypeLabel ? '<span class="cite-mini-pill doc-type-pill">' + esc(docTypeLabel) + '</span>' : '') +
      (unitText ? '<span class="cite-mini-pill unit-pill">Unit ' + esc(r.unit_number) + '</span>' : '') +
      inferredBadge +
      '<button type="button" class="cite-expand-btn" data-toggle-cite="' + num + '" aria-expanded="false"><span>Details</span> ' + icon('chevron-down') + '</button>' +
    '</div>' +
    '<div class="cite-detail" hidden>' +
      '<div class="cite-detail-grid">' +
        '<div><strong>Document:</strong> ' + esc(r.name) + '</div>' +
        (docTypeLabel ? '<div><strong>Type:</strong> ' + esc(docTypeLabel) + '</div>' : '') +
        (unitText ? '<div><strong>Unit:</strong> ' + esc(unitText) + '</div>' : '') +
        (pageText || r.loc ? '<div><strong>Location:</strong> ' + esc([pageText, r.loc].filter(Boolean).join(' · ')) + '</div>' : '') +
      '</div>' +
      (r.retrieved_by?.length ? '<div class="cite-summary-tag">Found by ' + esc(r.retrieved_by.map(x => x.replaceAll('_', ' ')).join(', ')) + '</div>' : '') +
      (pathText ? '<div class="cite-summary-tag"><strong>Graph path:</strong> ' + esc(pathText) + (r.is_inferred ? ' <em>(inferred)</em>' : '') + '</div>' : '') +
      (r.graph_reason ? '<div class="cite-summary-tag">' + esc(r.graph_reason) + '</div>' : '') +
      (r.summary_tag ? '<div class="cite-summary-tag"><strong>Summary tag:</strong> ' + esc(r.summary_tag) + '</div>' : '') +
      (topics.length ? '<div class="cite-topics">' + topics.map(t => '<span class="cite-topic-tag">' + esc(t) + '</span>').join('') + '</div>' : '') +
      '<div class="cite-detail-actions"><button type="button" class="cite-open-reader" data-e="' + esc(r.id) + '">' + icon('eye') + ' <span>Open in Reader</span></button></div>' +
    '</div>' +
  '</div>';
}

function renderGraphQueryRows(rows) {
  if (!Array.isArray(rows) || !rows.length) return '';
  const keys = [...new Set(rows.slice(0, 12).flatMap(r => (r && typeof r === 'object') ? Object.keys(r) : []))].slice(0, 6);
  if (!keys.length) return '';
  return '<details class="graph-rows-drawer" open><summary>Knowledge Graph query results (' + rows.length + ')</summary>' +
    '<div class="md-table-wrap"><table class="md-table"><thead><tr>' +
      keys.map(k => '<th>' + esc(k.replace(/_/g, ' ')) + '</th>').join('') +
    '</tr></thead><tbody>' +
      rows.slice(0, 25).map(row => '<tr>' + keys.map(k => {
        const val = row?.[k];
        const text = Array.isArray(val) ? val.join(', ') : (val ?? '');
        return '<td>' + esc(text) + '</td>';
      }).join('') + '</tr>').join('') +
    '</tbody></table></div></details>';
}

function article(m) {
  const intentInfo = intentLabelInfo(m.intent, m.mode);
  const isCasual = intentInfo.code === 'CASUAL';
  const candidates = isCasual ? [] : (Array.isArray(m.candidates) ? m.candidates : parseList(m.refs));
  const trimmedAnswer = String(m.answer || '').trim();
  const isUnknown = /^UNKNOWN\b/i.test(trimmedAnswer);
  const parsedFromAnswer = extractCitedNumbers(trimmedAnswer, candidates.length);

  let citedNums;
  if (isCasual) {
    citedNums = new Set();
  } else if (Array.isArray(m.cited_ids)) {
    citedNums = new Set(m.cited_ids.map(Number).filter(n => Number.isInteger(n) && n >= 1 && n <= candidates.length));
    if (String(m.mode || '').startsWith('Evidence search') && /^Matching source excerpts/i.test(trimmedAnswer) && parsedFromAnswer.size > 0) {
      citedNums = new Set([...citedNums].filter(n => parsedFromAnswer.has(n)));
    }
  } else if (isUnknown) {
    citedNums = new Set();
  } else {
    citedNums = parsedFromAnswer;
  }

  const cited = [];
  const uncited = [];
  candidates.forEach((r, idx) => {
    const num = idx + 1;
    if (citedNums.has(num)) cited.push({ r, num });
    else uncited.push({ r, num });
  });

  const modeLine = esc(m.mode || 'Chat') + (m.resolved_model ? ' · ' + esc(m.resolved_model) : '');
  const reasonLabel = formatReason(m.reason, m.mode);
  const reasonHtml = reasonLabel ? '<span class="msg-reason">' + esc(reasonLabel) + '</span>' : '';
  const graphWarnHtml = m.graph_status === 'fallback_error'
    ? '<span class="msg-reason msg-warn" title="' + esc(m.graph_error || 'Graph retrieval failed') + '">Graph fallback (text only)</span>'
    : '';
  const scopeObj = parseObject(m.scope);
  const scopeLabel = formatScopeLabel(scopeObj);
  const scopeHtml = scopeLabel ? '<span class="msg-scope-badge">Scoped: ' + esc(scopeLabel) + '</span>' : '';

  const citedHtml = (!isCasual && cited.length)
    ? '<div class="citations">' + cited.map(({ r, num }) => buildExpandableCitationCard(r, num, false)).join('') + '</div>'
    : '';
  const uncitedHtml = (!isCasual && uncited.length)
    ? '<details class="candidates-drawer"><summary>Retrieved candidates (not cited) (' + uncited.length + ')</summary><div class="candidate-list">' +
      uncited.map(({ r, num }) => buildExpandableCitationCard(r, num, true)).join('') + '</div></details>'
    : '';
  const graphRowsHtml = (!isCasual && Array.isArray(m.graph_rows) && m.graph_rows.length)
    ? renderGraphQueryRows(m.graph_rows)
    : '';

  return '<article class="msg-turn" data-msg-turn>' +
    '<div class="q">' + esc(m.q) + '</div>' +
    '<div class="msg-meta">' +
      '<span class="intent-pill ' + intentInfo.cls + '" title="' + esc(intentInfo.title) + '">' + esc(intentInfo.code) + '</span>' +
      scopeHtml +
      '<small>' + modeLine + '</small>' +
      reasonHtml +
      graphWarnHtml +
    '</div>' +
    '<div class="answer">' + renderRichBody(m.answer || '') + '</div>' +
    graphRowsHtml +
    citedHtml +
    uncitedHtml +
  '</article>';
}

function toggleCitationDetail(articleEl, num, forceOpen = null) {
  const card = articleEl.querySelector('.cite-card[data-cite-num="' + num + '"]');
  if (!card) return;
  const drawer = card.closest('.candidates-drawer');
  if (drawer && !drawer.open) drawer.open = true;
  const detail = card.querySelector('.cite-detail');
  const btn = card.querySelector('.cite-expand-btn');
  if (!detail) return;
  const nextOpen = forceOpen !== null ? forceOpen : detail.hidden;
  detail.hidden = !nextOpen;
  card.classList.toggle('is-expanded', nextOpen);
  if (btn) {
    btn.setAttribute('aria-expanded', nextOpen ? 'true' : 'false');
    btn.innerHTML = '<span>' + (nextOpen ? 'Hide' : 'Details') + '</span> ' + icon('chevron-down');
  }
  if (nextOpen) card.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

function hydrateArticle(articleEl, msg) {
  if (!articleEl) return;
  const candidates = Array.isArray(msg?.candidates) ? msg.candidates : parseList(msg?.refs);
  const answerEl = articleEl.querySelector('.answer');
  if (answerEl && window.FolioMarkdownMath && typeof window.FolioMarkdownMath.wireRichAnswerHandlers === 'function') {
    window.FolioMarkdownMath.wireRichAnswerHandlers(answerEl);
  }
  // Wire inline [n] citation pills inside answer
  if (answerEl) {
    answerEl.querySelectorAll('.inline-cite-ref').forEach(span => {
      const rawNums = String(span.dataset.citeNums || '').split(',').map(Number);
      const validNums = rawNums.filter(n => n >= 1 && n <= candidates.length);
      if (!validNums.length) return;
      const frag = document.createDocumentFragment();
      frag.append('[');
      validNums.forEach((n, idx) => {
        if (idx > 0) frag.append(', ');
        const cand = candidates[n - 1];
        const tip = cand
          ? [cand.name, cand.unit_number != null ? 'Unit ' + cand.unit_number : '', cand.loc].filter(Boolean).join(' · ')
          : '';
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'inline-cite-pill';
        btn.textContent = String(n);
        if (tip) btn.title = tip + ' (click to expand details)';
        btn.onclick = () => toggleCitationDetail(articleEl, n);
        frag.append(btn);
      });
      frag.append(']');
      span.replaceWith(frag);
    });
  }
  articleEl.querySelectorAll('[data-e]').forEach(b => {
    b.onclick = () => read(b.dataset.e);
  });
  articleEl.querySelectorAll('[data-toggle-cite]').forEach(b => {
    b.onclick = () => toggleCitationDetail(articleEl, Number(b.dataset.toggleCite));
  });
}

function formatCoverageHtml(source) {
  const parts = [];
  if (source.edge_count !== undefined && source.edge_count !== null) {
    const totalEdges = Number(source.edge_count);
    const semanticEdges = source.semantic_edge_count !== undefined && source.semantic_edge_count !== null
      ? Number(source.semantic_edge_count)
      : null;
    if (source.status === 'Ready' && totalEdges === 0) {
      parts.push('<span class="coverage-warn">0 graph edges</span>');
    } else if (source.status === 'Ready' && semanticEdges === 0) {
      parts.push('<span class="coverage-note">' + totalEdges + ' mention' + (totalEdges === 1 ? '' : 's') + ' · 0 semantic edges</span>');
    } else {
      const semText = semanticEdges !== null ? ' (' + semanticEdges + ' semantic)' : '';
      parts.push('<span class="coverage-pill">' + totalEdges + ' graph edges' + semText + '</span>');
    }
  }
  const cov = parseObject(source.coverage);
  const totalPages = cov.total_pages ?? cov.pages ?? cov.total;
  const nativePages = cov.native_pages ?? cov.native ?? 0;
  const ocrPages = cov.ocr_pages ?? cov.ocr ?? 0;
  const failedPages = cov.failed_pages ?? cov.failed ?? 0;
  const emptyPages = cov.empty_pages ?? cov.empty ?? 0;

  if (totalPages !== undefined && totalPages !== null) {
    const details = [nativePages + ' native', ocrPages + ' OCR'];
    if (failedPages) details.push(failedPages + ' failed');
    if (emptyPages) details.push(emptyPages + ' empty');
    const cls = (failedPages > 0 || emptyPages > 0) ? 'coverage-warn' : 'coverage-pill';
    parts.push('<span class="' + cls + '">Pages: ' + esc(totalPages) + ' (' + esc(details.join(', ')) + ')</span>');
  } else {
    for (const [k, v] of Object.entries(cov)) {
      if (k === 'note' || k === 'diagnostic' || v === null || v === undefined || v === '' || typeof v === 'object') continue;
      parts.push('<span class="coverage-pill">' + esc(k.replace(/_/g, ' ')) + ': ' + esc(v) + '</span>');
    }
  }
  if (cov.note || cov.diagnostic) {
    parts.push('<span class="coverage-note">' + esc(cov.note || cov.diagnostic) + '</span>');
  }
  return parts.join('');
}

function computeStageState(source) {
  const status = String(source.status || '');
  const rawStage = String(source.stage || '').toLowerCase();
  if (status === 'Failed' || rawStage === 'failed') {
    return { activeIdx: 1, failed: true };
  }
  if (rawStage.includes('graph')) return { activeIdx: 4, failed: false };
  if (rawStage.includes('index')) return { activeIdx: 3, failed: false };
  if (rawStage.includes('tag')) return { activeIdx: 2, failed: false };
  if (rawStage.includes('ocr') || rawStage.includes('pars')) return { activeIdx: 1, failed: false };
  if (rawStage.includes('upload')) return { activeIdx: 0, failed: false };
  if (status === 'Ready') return { activeIdx: 4, failed: false };
  if (status === 'Processing') return { activeIdx: 1, failed: false };
  return { activeIdx: 0, failed: false };
}

function renderStageStepper(source) {
  const { activeIdx, failed } = computeStageState(source);
  const stageIcons = ['upload', 'eye', 'sparkles', 'search', 'graph'];
  const steps = PIPELINE_STAGES.map((label, idx) => {
    let cls = 'step-pending';
    let stIcon = stageIcons[idx] || 'file';
    let iconCls = '';
    if (failed && idx === activeIdx) {
      cls = 'step-failed';
      stIcon = 'alert';
    } else if (idx < activeIdx || (!failed && activeIdx === PIPELINE_STAGES.length - 1 && idx <= activeIdx)) {
      cls = 'step-done';
      stIcon = 'check';
    } else if (idx === activeIdx) {
      cls = 'step-active';
      iconCls = 'icon-pulse';
    }
    return '<div class="stage-step ' + cls + '"><span class="stage-dot"></span>' + icon(stIcon, iconCls) + '<span class="stage-label">' + esc(label) + '</span></div>';
  });
  return '<div class="stage-stepper pipeline-stepper" aria-label="Processing pipeline stage">' + steps.join('<span class="stage-line"></span>') + '</div>';
}

function refreshControl(source) {
  if (source.status !== 'Ready' || !source.name.toLowerCase().endsWith('.pdf')) return '';
  const busy = ['Queued', 'Processing'].includes(source.refresh_state);
  const status = source.refresh_state ? 'OCR refresh · ' + esc(source.refresh_state) + ' ' + esc(source.refresh_detail || '') : '';
  return '<div class="row"><button type="button" data-refresh="' + source.id + '" ' + (busy ? 'disabled' : '') + '>Refresh OCR</button><small>' + status + '</small></div>';
}

function sourceCard(s) {
  const statusCls = 'status-' + String(s.status || '').toLowerCase();
  const docTypeLabel = formatDocType(s.doc_type);
  const docTypePill = docTypeLabel ? '<span class="meta-pill doc-type-pill">' + esc(docTypeLabel) + '</span>' : '';
  const coursePill = s.course_name ? '<span class="meta-pill course-pill">' + esc(s.course_name) + '</span>' : '';
  const unitPill = s.unit_number != null
    ? '<span class="meta-pill unit-pill">Unit ' + esc(s.unit_number) + (s.unit_title ? ' · ' + esc(s.unit_title) : '') + '</span>'
    : '';
  const rolePill = s.role ? '<span class="meta-pill role-pill">' + esc(s.role) + '</span>' : '';
  const yearPill = s.year ? '<span class="meta-pill year-pill">' + esc(s.year) + '</span>' : '';
  const pillsHtml = [docTypePill, coursePill, unitPill, rolePill, yearPill].filter(Boolean).join('');
  const warnings = parseList(s.warnings);
  const readerMeta = [docTypeLabel, s.course_name, s.unit_number != null ? 'Unit ' + s.unit_number : '', s.role, s.year].filter(Boolean).join(' · ');
  const canInspectArtifacts = s.status === 'Ready' || Boolean(s.md_path || s.json_path);

  return '<section class="card source-card">' +
    '<div class="row"><div class="actions"><strong>' + esc(s.name) + '</strong>' + (pillsHtml ? '<span class="meta-pills">' + pillsHtml + '</span>' : '') + '</div><span class="tag ' + esc(statusCls) + '">' + esc(s.stage || s.status) + '</span></div>' +
    renderStageStepper(s) +
    (s.summary_tag ? '<div class="source-summary-tag">' + esc(s.summary_tag) + '</div>' : '') +
    '<div class="source-meta"><small>' + (s.spans ?? 0) + ' evidence passages · revision ' + s.id + '</small>' + formatCoverageHtml(s) + '</div>' +
    '<form class="meta-edit" data-meta-form="' + s.id + '">' +
      '<label>Role <input type="text" name="role" list="folio-roles" maxlength="60" placeholder="e.g. exam, lecture" value="' + esc(s.role || '') + '"></label>' +
      '<label>Year <input type="text" name="year" inputmode="numeric" maxlength="4" placeholder="YYYY" value="' + esc(s.year ?? '') + '"></label>' +
      '<button type="submit">Save metadata</button>' +
    '</form>' +
    '<div class="row"><label><input type="checkbox" data-approve="' + s.id + '" ' + (s.approved ? 'checked' : '') + '> Approved source</label>' +
    '<span class="source-actions">' +
    (canInspectArtifacts ? '<button type="button" class="art-inspect-btn" data-artifacts="' + s.id + '" data-source-name="' + esc(s.name) + '" data-source-meta="' + esc(readerMeta) + '">Inspect .md / .json</button> ' : '') +
    (s.searchable && s.spans ? '<button type="button" data-passages="' + s.id + '" data-source-name="' + esc(s.name) + '" data-source-meta="' + esc(readerMeta) + '">Browse passages</button> ' : '') +
    '<a class="link" href="' + path('source/' + s.id) + '">Original</a> ' +
    (s.status === 'Failed' ? '<button type="button" data-retry="' + s.id + '">Retry</button> ' : '') +
    '<button type="button" data-remove="' + s.id + '">Remove</button></span></div>' +
    refreshControl(s) +
    warnings.map(x => '<div class="warning">' + esc(x) + '</div>').join('') +
    '</section>';
}

async function readDroppedEntries(dataTransfer) {
  const items = dataTransfer?.items ? [...dataTransfer.items] : [];
  const entries = items.map(item => item.webkitGetAsEntry ? item.webkitGetAsEntry() : null).filter(Boolean);
  if (!entries.length) {
    return [...(dataTransfer?.files || [])].map(file => ({ file, rel: file.webkitRelativePath || file.name }));
  }

  const collected = [];
  async function walk(entry, prefix) {
    if (entry.isFile) {
      const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
      const rel = prefix ? prefix + '/' + file.name : file.name;
      collected.push({ file, rel });
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      const nextPrefix = prefix ? prefix + '/' + entry.name : entry.name;
      while (true) {
        const batch = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
        if (!batch.length) break;
        for (const child of batch) await walk(child, nextPrefix);
      }
    }
  }
  for (const entry of entries) await walk(entry, '');
  return collected;
}

async function uploadFiles(fileItems, categoryOverride = null) {
  const items = [...(fileItems || [])].map(item => {
    if (item && item.file instanceof File) return item;
    return { file: item, rel: item.webkitRelativePath || item.name || '' };
  }).filter(x => x.file);
  if (!items.length) return;

  const selectedCategory = categoryOverride || $('#upload-category')?.value || 'Auto-Detect';
  const fd = new FormData();
  for (const { file, rel } of items) {
    const norm = String(rel || file.name || '').replace(/\\/g, '/').replace(/^\/+/, '');
    fd.append('files', file, norm);
    fd.append('paths', norm);
    fd.append('categories', selectedCategory);
  }
  fd.append('category', selectedCategory);

  const result = await api(path('sources'), 'POST', fd);
  const queued = Number(result?.queued ?? items.length);
  const skipped = Number(result?.skipped ?? 0);
  const dups = Array.isArray(result?.duplicates) ? result.duplicates : [];
  if (skipped > 0 && queued === 0) {
    notice('Skipped ' + skipped + ' duplicate source' + (skipped === 1 ? '' : 's'));
  } else if (skipped > 0) {
    notice('Queued ' + queued + ' source' + (queued === 1 ? '' : 's') + ' (' + skipped + ' duplicate' + (skipped === 1 ? '' : 's') + ' skipped' + (dups.length ? ': ' + dups.slice(0, 2).join(', ') : '') + ')');
  } else {
    notice('Queued ' + queued + ' source' + (queued === 1 ? '' : 's') + (selectedCategory !== 'Auto-Detect' ? ' as ' + selectedCategory : ''));
  }
  await render();
}

function updateComposerScopeChip() {
  const slot = $('#composer-scope-slot');
  if (!slot) return;
  slot.innerHTML = renderScopeChipHtml(activeScope, true);
  const clearBtn = $('#clear-scope');
  if (clearBtn) {
    clearBtn.onclick = () => {
      activeScope = null;
      saveStoredScope(wid, null);
      updateComposerScopeChip();
    };
  }
}

function updateComposerIntentPill(intent, mode) {
  const pill = $('#composer-intent-pill');
  if (!pill) return;
  if (!intent && !mode) {
    pill.hidden = true;
    return;
  }
  const info = intentLabelInfo(intent, mode);
  pill.hidden = false;
  pill.className = 'intent-pill ' + info.cls;
  pill.textContent = info.code;
  pill.title = info.title;
}

function scopeChatFromGraph(scope) {
  activeScope = scope || null;
  saveStoredScope(wid, activeScope);
  if (tab !== 'chat') {
    switchTab('chat');
  } else {
    updateComposerScopeChip();
    $('#question')?.focus();
  }
  const label = formatScopeLabel(activeScope);
  if (label) notice('Chat scoped to ' + label);
}

function graphSearchFetcher() {
  const graphPath = path('graph');
  return (q, relation, extra) => {
    const params = new URLSearchParams({ details: '1', relation: relation || '' });
    if (extra?.source !== undefined && extra?.source !== null && extra?.source !== '') {
      params.set('source', String(extra.source));
    } else if (extra?.node_id && !extra?.node) {
      params.set('node_id', String(extra.node_id));
    } else if (extra?.node) {
      if (extra.node_id) params.set('node_id', String(extra.node_id));
      params.set('node', extra.node);
      if (extra.node_type) params.set('node_type', extra.node_type);
    } else {
      params.set('q', q || '');
    }
    if (extra?.node_type && !params.has('node_type')) params.set('node_type', String(extra.node_type));
    if (extra?.unit !== undefined && extra?.unit !== null && extra?.unit !== '') params.set('unit', String(extra.unit));
    return api(graphPath + '?' + params);
  };
}

async function relinkGraphAndRefresh() {
  try {
    await api(path('graph/relink'), 'POST', {});
    notice('Knowledge graph rebuilt and reconciled');
  } catch (err) {
    notice(err.message || 'Graph relink failed');
  }
  await render();
}

function parseSseFrames(buffer) {
  const frames = [];
  const normalized = buffer.replace(/\r\n/g, '\n');
  const parts = normalized.split('\n\n');
  const remainder = parts.pop() || '';
  for (const rawFrame of parts) {
    if (!rawFrame.trim()) continue;
    let eventName = 'message';
    const dataLines = [];
    for (const line of rawFrame.split('\n')) {
      if (line.startsWith(':')) continue;
      if (line.startsWith('event:')) eventName = line.slice(6).trim();
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart());
    }
    if (dataLines.length) {
      const rawData = dataLines.join('\n');
      let parsed = rawData;
      try { parsed = JSON.parse(rawData); } catch (_) {}
      frames.push({ event: eventName, data: parsed });
    }
  }
  return { frames, remainder };
}

async function sendChatWithStreaming(q, viewTicket) {
  const feed = $('#chat-feed');
  const intro = feed?.querySelector('.intro');
  if (intro) intro.remove();
  let turnsWrap = feed?.querySelector('.chat-turns');
  if (!turnsWrap && feed) {
    turnsWrap = document.createElement('div');
    turnsWrap.className = 'chat-turns';
    feed.append(turnsWrap);
  }

  const liveMsg = {
    q,
    answer: '',
    intent: 'RAG_STUDY',
    mode: 'Streaming…',
    scope: activeScope,
    candidates: [],
    cited_ids: [],
    reason: '',
    resolved_model: null,
    graph_rows: null,
  };

  const liveArticle = document.createElement('article');
  liveArticle.className = 'msg-turn is-streaming';
  liveArticle.innerHTML =
    '<div class="q">' + esc(q) + '</div>' +
    '<div class="msg-meta">' +
      '<span class="intent-pill intent-rag" data-live-intent>Routing…</span>' +
      (formatScopeLabel(activeScope) ? '<span class="msg-scope-badge">Scoped: ' + esc(formatScopeLabel(activeScope)) + '</span>' : '') +
      '<small data-live-mode>Connecting…</small>' +
    '</div>' +
    '<div class="stream-status" data-stream-status>' + icon('sparkles', 'icon-spin') + ' <span>Routing intent…</span></div>' +
    '<div class="answer" data-live-answer><span class="stream-cursor"></span></div>';
  turnsWrap?.append(liveArticle);
  liveArticle.scrollIntoView({ block: 'end', behavior: 'smooth' });

  const clientRequestId = (window.crypto && typeof window.crypto.randomUUID === 'function')
    ? window.crypto.randomUUID()
    : ('req-' + Date.now() + '-' + Math.random().toString(36).slice(2, 10));
  const payload = { question: q, mode: $('#chat-mode').value, client_request_id: clientRequestId };
  if (activeConvId) payload.conversation_id = activeConvId;
  if (activeScope && !['general', 'graph'].includes(payload.mode)) payload.scope = activeScope;

  let rafPending = false;
  let hasDelta = false;
  function setStreamStage(iconName, iconAnim, label) {
    const statusEl = liveArticle.querySelector('[data-stream-status]');
    if (!statusEl) return;
    statusEl.innerHTML = icon(iconName, iconAnim) + ' <span>' + esc(label) + '</span>';
  }
  function paintLiveAnswer() {
    rafPending = false;
    if (viewTicket !== ticket || !liveArticle.isConnected) return;
    const ansEl = liveArticle.querySelector('[data-live-answer]');
    if (ansEl) {
      ansEl.innerHTML = renderRichBody(liveMsg.answer) + '<span class="stream-cursor" aria-hidden="true"></span>';
      if (window.FolioMarkdownMath) window.FolioMarkdownMath.wireRichAnswerHandlers(ansEl);
      liveArticle.scrollIntoView({ block: 'end', behavior: 'smooth' });
    }
  }

  const controller = new AbortController();
  activeChatRequest = controller;
  try {
    const res = await fetch(path('chat/stream'), {
      signal: controller.signal,
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'text/event-stream',
        'X-Workspace-Request': '1',
      },
      body: JSON.stringify(payload),
    });

    const ctype = String(res.headers.get('content-type') || '').toLowerCase();
    if (!res.ok) {
      if (res.status === 404 || res.status === 405 || res.status === 501) {
        const fallbackRes = await api(path('chat'), 'POST', payload);
        return fallbackRes;
      }
      const errObj = await res.json().catch(() => ({}));
      throw Error(errObj.error || 'Chat request failed (' + res.status + ')');
    }

    if (!ctype.includes('text/event-stream') || !res.body) {
      const jsonBody = await res.json().catch(() => null);
      if (jsonBody && typeof jsonBody === 'object') return jsonBody;
      throw Error('Unexpected response. Check chat history before retrying.');
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let finalDone = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parsed = parseSseFrames(buffer);
      buffer = parsed.remainder;

      for (const frame of parsed.frames) {
        if (viewTicket !== ticket) { await reader.cancel(); return null; }
        const d = frame.data || {};
        if (frame.event === 'meta') {
          if (d.conversation_id) {
            activeConvId = d.conversation_id;
            saveStoredConvId(wid, activeConvId);
          }
          if (d.intent) liveMsg.intent = d.intent;
          if (d.mode) liveMsg.mode = d.mode;
          if (d.resolved_model) liveMsg.resolved_model = d.resolved_model;
          if (d.scope !== undefined) liveMsg.scope = d.scope;
          if (Array.isArray(d.candidates)) liveMsg.candidates = d.candidates;
          if (Array.isArray(d.graph_rows)) liveMsg.graph_rows = d.graph_rows;
          if (d.reason) liveMsg.reason = d.reason;
          if (d.graph_status) liveMsg.graph_status = d.graph_status;
          if (d.graph_error) liveMsg.graph_error = d.graph_error;

          const intentInfo = intentLabelInfo(liveMsg.intent, liveMsg.mode);
          const intentBadge = liveArticle.querySelector('[data-live-intent]');
          if (intentBadge) {
            intentBadge.className = 'intent-pill ' + intentInfo.cls;
            intentBadge.textContent = intentInfo.code;
          }
          const modeEl = liveArticle.querySelector('[data-live-mode]');
          if (modeEl) {
            modeEl.textContent = (liveMsg.mode || 'Streaming') + (liveMsg.resolved_model ? ' · ' + liveMsg.resolved_model : '');
          }
          updateComposerIntentPill(liveMsg.intent, liveMsg.mode);
          if (!hasDelta) {
            if (intentInfo.code === 'CASUAL') {
              setStreamStage('sparkles', 'icon-pulse', 'Composing response…');
            } else {
              setStreamStage('search', 'icon-pulse', 'Searching hybrid index & graph…');
            }
          }
        } else if (frame.event === 'delta') {
          if (!hasDelta) {
            hasDelta = true;
            setStreamStage('sparkles', 'icon-pulse', 'Streaming answer…');
          }
          const piece = d.text ?? d.delta ?? (typeof d === 'string' ? d : '');
          liveMsg.answer += piece;
          if (!rafPending) {
            rafPending = true;
            requestAnimationFrame(paintLiveAnswer);
          }
        } else if (frame.event === 'done') {
          finalDone = d;
        } else if (frame.event === 'error') {
          throw Error(d.error || 'Streaming failed');
        }
      }
    }

    if (buffer.trim()) {
      const tail = parseSseFrames(buffer + '\n\n');
      for (const frame of tail.frames) {
        if (frame.event === 'done') finalDone = frame.data;
        else if (frame.event === 'error') throw Error(frame.data?.error || 'Streaming failed');
      }
    }

    if (!finalDone) throw Error('Connection interrupted. Check chat history before retrying.');
    return finalDone;
  } catch (err) {
    liveArticle.remove();
    if (controller.signal.aborted) return null;
    throw err;
  } finally {
    controller.abort();
    if (activeChatRequest === controller) activeChatRequest = null;
  }
}

let disposeGraph = null;
let activeChatRequest = null;

async function render() {
  if (disposeGraph) { disposeGraph(); disposeGraph = null; }
  activeChatRequest?.abort();
  clearTimeout(refreshTimer);
  syncUrl(tab);
  const t = ++ticket, w = works.find(x => x.id === wid);
  if (!w) return;
  const names = { chat: 'Chat', sources: 'Sources', graph: 'Knowledge Graph', study: 'Study Cards', settings: 'Settings' };
  $('#crumb').textContent = w.name;
  $('#section').textContent = names[tab];
  document.querySelectorAll('nav button').forEach(b => {
    b.classList.toggle('active', b.dataset.view === tab);
    if (b.dataset.view === tab) b.setAttribute('aria-current', 'page');
    else b.removeAttribute('aria-current');
  });

  const splitBtn = $('#toggle-split-graph');
  if (splitBtn) {
    splitBtn.hidden = tab !== 'chat';
    splitBtn.classList.toggle('active', splitGraphOpen);
    splitBtn.innerHTML = splitGraphOpen
      ? icon('close') + ' <span>Hide graph</span>'
      : icon('split') + ' <span>Split graph</span>';
  }

  const panel = $('#content');
  const healthPromise = fetchHealth();
  const modelPromise = api(path('model')).catch(err => ({ _error: err }));
  let html, graphRows = null, splitGraphRows = null, studyPayload = null, modelConfig = null, loadedHistory = [];

  if (tab === 'chat') {
    await fetchConversations();
    if (t !== ticket) return;
    const chatUrl = activeConvId ? path('chat?conversation_id=' + activeConvId) : path('chat');
    const promises = [
      api(chatUrl),
      modelPromise,
      healthPromise,
      splitGraphOpen ? api(path('graph?details=1')).catch(() => null) : Promise.resolve(null),
    ];
    const [history, modelResult, health, gData] = await Promise.all(promises);
    if (t !== ticket) return;
    loadedHistory = Array.isArray(history) ? history : [];
    splitGraphRows = gData;
    modelConfig = modelResult?._error ? null : modelResult;
    const statusInfo = updateStatusUi(modelConfig, health);
    const lastTurn = loadedHistory.length ? loadedHistory[loadedHistory.length - 1] : null;
    const lastIntent = lastTurn ? intentLabelInfo(lastTurn.intent, lastTurn.mode) : null;

    const feedBody = loadedHistory.length
      ? '<div class="chat-turns">' + loadedHistory.map(article).join('') + '</div>'
      : '<div class="intro"><h1>Ask your workspace.</h1><p>Ask study questions, solve PYQs with your notes, query your syllabus graph, or chat naturally.</p>' +
        '<div class="starter-prompts">' +
          '<button type="button" class="starter-chip" data-prompt="Which units have PYQs but no practice questions?">Which units have PYQs but no practice questions?</button>' +
          '<button type="button" class="starter-chip" data-prompt="Show syllabus coverage across all units">Show syllabus coverage across all units</button>' +
          '<button type="button" class="starter-chip" data-prompt="Summarize the key concepts from Unit 1">Summarize the key concepts from Unit 1</button>' +
        '</div></div>';

    html = '<div class="chat-layout' + (splitGraphOpen ? ' is-split' : '') + '">' +
      '<section class="chat-pane">' +
        '<div id="chat-feed" class="chat-feed">' + feedBody + '</div>' +
        '<form id="ask" class="composer">' +
          '<div class="composer-meta">' +
            '<div class="composer-meta-left">' +
              '<span class="mode-badge mode-' + esc(statusInfo.cls) + '" title="' + esc(statusInfo.tooltip || statusInfo.detail) + '"><i>' + icon(providerIconName(statusInfo.cls)) + '</i> ' + esc(statusInfo.badge) + '</span>' +
              '<span id="composer-intent-pill" class="intent-pill ' + (lastIntent ? lastIntent.cls : 'intent-idle') + '" ' + (lastIntent ? '' : 'hidden') + '>' + (lastIntent ? esc(lastIntent.code) : '') + '</span>' +
              '<span id="composer-scope-slot">' + renderScopeChipHtml(activeScope, true) + '</span>' +
            '</div>' +
            '<div class="composer-meta-right">' +
              '<button type="button" class="link mode-settings-link" data-switch-view="settings">Model settings</button>' +
            '</div>' +
          '</div>' +
          '<label class="chat-mode-control">Answer with <select id="chat-mode"><option value="auto">Automatic</option><option value="general">General chat</option><option value="sources">Workspace sources</option><option value="graph">Workspace graph</option></select></label>' +
          '<textarea maxlength="4000" id="question" aria-label="Question" placeholder="Ask about your notes, PYQs, syllabus graph, or anything else…" required></textarea>' +
          '<div class="row"><button type="button" id="browse">Browse sources</button><button class="primary">Ask ↗</button></div>' +
        '</form>' +
      '</section>' +
      '<section class="split-graph-pane" id="split-graph-pane" ' + (splitGraphOpen ? '' : 'hidden') + '>' +
        '<div class="split-graph-header">' +
          '<strong>Obsidian Knowledge Graph</strong>' +
          '<div class="actions">' +
            '<button type="button" class="link" data-switch-view="graph">Full screen ⤢</button>' +
            '<button type="button" id="close-split-graph">Close</button>' +
          '</div>' +
        '</div>' +
        '<div id="split-graph-explorer"></div>' +
      '</section>' +
    '</div>';
  } else if (tab === 'sources') {
    await fetchConversations();
    if (t !== ticket) return;
    const [list, modelResult, health] = await Promise.all([api(path('sources')), modelPromise, healthPromise]);
    if (t !== ticket) return;
    modelConfig = modelResult?._error ? null : modelResult;
    updateStatusUi(modelConfig, health);
    html = '<div class="page-head-row"><h1>Sources</h1>' +
      '<button type="button" id="relink-sources-btn" title="Rebuild and reconcile the Obsidian knowledge graph">' + icon('refresh') + ' <span>Relink Graph</span></button></div>' +
      '<div class="upload upload-dropzone" id="upload-dropzone">' +
        '<div class="upload-title">' + icon('upload', 'folio-icon-upload') + ' <span>Drag &amp; drop course files or folders here, or select below</span></div>' +
        '<div class="upload-row">' +
          '<label class="upload-cat-label">Document Category ' +
            '<select id="upload-category">' +
              '<option value="Auto-Detect">Auto-Detect</option>' +
              '<option value="Course Handout">Course Handout</option>' +
              '<option value="Unit PPT / Notes">Unit PPT / Notes</option>' +
              '<option value="Practice Questions">Practice Questions</option>' +
              '<option value="PYQ">PYQ</option>' +
            '</select>' +
          '</label>' +
          '<div class="upload-controls">' +
            '<label class="upload-btn">' + icon('file') + ' <span>Select files</span><input type="file" multiple id="files" accept=".md,.markdown,.txt,.pdf,.ppt,.pptx,.jpg,.jpeg,.png,.webp,.docx,.xlsx,.csv,.tsv,.zip,.ipynb,.json,.py,.js,.ts"></label>' +
            '<label class="upload-btn">' + icon('folder') + ' <span>Select folder</span><input type="file" webkitdirectory directory multiple id="folder-files"></label>' +
          '</div>' +
        '</div>' +
        '<small>Supports .md, .pdf, .ppt, .pptx, .jpg/.jpeg/.png/.webp, .docx, .xlsx, .csv, .zip · Runs local OCR + AI tagging + dual .md/.json storage + graph linking.</small>' +
      '</div>' +
      '<datalist id="folio-roles"><option value="syllabus"><option value="lecture"><option value="tutorial"><option value="assignment"><option value="exam"><option value="handout"><option value="code"><option value="register"><option value="notes"><option value="reference"></datalist>' +
      (list.length ? '' : '<div class="empty"><p>This workspace has no sources yet.</p><button type="button" id="example">Try two sample records</button></div>') +
      list.map(sourceCard).join('');
    if (list.some(s => ['Queued', 'Processing'].includes(s.status) || ['Queued', 'Processing'].includes(s.refresh_state))) {
      refreshTimer = setTimeout(render, 1200);
    }
  } else if (tab === 'graph') {
    await fetchConversations();
    if (t !== ticket) return;
    const [gRows, modelResult, health] = await Promise.all([api(path('graph?details=1')), modelPromise, healthPromise]);
    if (t !== ticket) return;
    graphRows = gRows;
    modelConfig = modelResult?._error ? null : modelResult;
    updateStatusUi(modelConfig, health);
    html = '<div class="page-head-row"><h1>Knowledge Graph</h1></div><div id="graph-explorer"></div>';
  } else if (tab === 'study') {
    await fetchConversations();
    if (t !== ticket) return;
    const [studyData, modelResult, health] = await Promise.all([
      api(path('study-cards')),
      modelPromise,
      healthPromise,
    ]);
    if (t !== ticket) return;
    studyPayload = studyData;
    modelConfig = modelResult?._error ? null : modelResult;
    updateStatusUi(modelConfig, health);
    html = '<div id="study-shell" class="study-shell"></div>';
  } else {
    await fetchConversations();
    if (t !== ticket) return;
    const [modelResult, health, ollamaResult] = await Promise.all([
      modelPromise,
      healthPromise,
      api('/api/ollama/models').catch(() => ({ reachable: false, models: [], error: '' })),
    ]);
    if (t !== ticket) return;
    html = '<h1>Workspace settings</h1><form id="prefs" class="card"><label class="field">Answer instructions<textarea id="instructions" placeholder="Explain in simple language…">' + esc(w.instructions) + '</textarea></label><label class="field">Answer rules<textarea id="rules" placeholder="State the reporting period for each figure…">' + esc(w.rules) + '</textarea></label><small>Instructions and written rules guide answers when a chat model is configured.</small><label class="field"><input type="checkbox" id="approved" ' + (w.approved_only ? 'checked' : '') + '> Search approved sources only</label><button class="primary">Save settings</button></form>';
    if (modelResult?._error) {
      updateStatusUi(null, health);
      panel.innerHTML = '<h1>Workspace settings</h1><p>The model settings service is unavailable. If Folio was just updated, close its launcher, reopen Open_Folio.cmd and refresh this page.</p>';
      return;
    }
    modelConfig = modelResult;
    updateStatusUi(modelConfig, health);
    const help = {
      hosted: 'When you ask a question, Folio sends your question, relevant excerpts, filenames, locations and workspace instructions to this provider (except CASUAL turns which skip retrieval).',
      local: 'Answers are generated locally through Ollama on this computer.',
      off: 'Chat shows matching source excerpts. Model generation is disabled.',
      unknown: 'The configured provider is unrecognized.',
    };
    const modelLine = esc(modelConfig.provider) +
      (modelConfig.model ? ' · ' + esc(modelConfig.model) : '') +
      (modelConfig.resolved_model && modelConfig.resolved_model !== modelConfig.model ? ' (resolved: ' + esc(modelConfig.resolved_model) + ')' : '');
    const freeOnly = !modelConfig.allow_paid;
    const freeBadge = freeOnly ? '<span class="meta-pill free-only-badge">Free models only</span>' : '';
    const sourceBadge = modelConfig.source === 'workspace'
      ? '<span class="meta-pill unit-pill">Workspace override</span>'
      : '<span class="meta-pill">Server default</span>';
    const embedLabel = modelConfig.embed_model || 'local-hash-256';
    const localCostNote = '<p><small>Zero-cost local pipeline: embeddings (<code>' + esc(embedLabel) + '</code>) and OCR (<code>OCRia-nano-1</code> / Windows OCR) run locally on CPU at zero API cost.</small></p>';
    const dbLine = health?.db_resolved || health?.db
      ? '<p><small>Database: ' + esc(health.db_resolved || health.db) + (health.build ? ' · Build: ' + esc(health.build) : '') + '</small></p>'
      : '';
    const hasOverride = modelConfig.source === 'workspace' || Boolean(modelConfig.session_key);

    html += '<section class="card"><div class="row"><h2>Answer model</h2><div class="actions">' + sourceBadge + freeBadge + '</div></div>' +
      '<p><strong>Active:</strong> ' + modelLine + '</p><p>' + esc(help[modelConfig.mode] || help.unknown) + '</p>' + localCostNote + dbLine +
      '<div class="actions model-quick-actions">' +
        (['local', 'hosted'].includes(modelConfig.mode) ? '<button type="button" id="check-model">Test connection</button>' : '') +
        '<button type="button" id="mode-off-btn"' + (modelConfig.provider === 'off' ? ' disabled' : '') + '>Disable AI (Excerpt search only)</button>' +
        (hasOverride ? '<button type="button" id="remove-key">Reset to server default</button>' : '') +
      '</div>' +
      (['local', 'hosted'].includes(modelConfig.mode) ? '<div class="model-test-status"><span id="model-status" role="status">Sends one test prompt without documents.</span></div>' : '') +
      '</section>';

    const ollamaDetected = Array.isArray(ollamaResult?.models) ? ollamaResult.models.map(m => m?.name).filter(Boolean) : [];
    const ollamaDefaults = ['qwen3.5:4b', 'qwen3:8b', 'llama3.2:3b', 'gemma3:4b'];
    const mergedOllama = [...new Set([...ollamaDetected, ...ollamaDefaults])];
    const defaultOllamaModel = (modelConfig.provider === 'ollama' && modelConfig.model)
      ? modelConfig.model
      : (ollamaDetected[0] || 'qwen3.5:4b');
    const ollamaRunning = Boolean(ollamaResult?.reachable);
    const ollamaStatusText = ollamaRunning
      ? (ollamaDetected.length
          ? 'Ollama running · ' + ollamaDetected.length + ' model' + (ollamaDetected.length === 1 ? '' : 's')
          : 'Ollama running · no models pulled yet — run ollama pull qwen3.5:4b')
      : 'Ollama not detected — run ollama pull qwen3.5:4b';

    const isFreeModel = m => m === 'openrouter/free' || String(m || '').endsWith(':free');
    const defaultFreeModel = (modelConfig.provider === 'openrouter' && modelConfig.model && (!freeOnly || isFreeModel(modelConfig.model)))
      ? modelConfig.model
      : 'openrouter/free';
    const hasOpenRouterKey = Boolean(modelConfig.session_key || modelConfig.has_env_openrouter_key);
    const keyStatusHint = modelConfig.session_key
      ? 'Session API key active in memory (leave blank to reuse or enter a new key).'
      : (modelConfig.has_env_openrouter_key
          ? 'Server OPENROUTER_API_KEY configured (leave blank to reuse or enter a workspace key).'
          : 'Enter your OpenRouter API key (sk-or-…). Stored in memory only until cleared or restarted.');

    html += '<div class="provider-grid">';
    html += '<form class="card provider-card' + (modelConfig.provider === 'ollama' ? ' is-active-provider' : '') + '" id="ollama-form">' +
      '<div class="row"><h2>Local AI (Ollama)</h2><span id="ollama-status" class="meta-pill ' + (ollamaRunning ? 'ollama-up' : 'ollama-down') + '" title="' + esc(ollamaResult?.error || '') + '">' + esc(ollamaStatusText) + '</span></div>' +
      '<p>Run models completely privately on this computer with Ollama (e.g. <code>qwen3.5:4b</code>). Zero cloud requests or API costs.</p>' +
      '<label class="field">Ollama model<input id="ollama-model" type="text" list="ollama-model-list" required maxlength="200" spellcheck="false" placeholder="qwen3.5:4b" value="' + esc(defaultOllamaModel) + '"></label>' +
      '<datalist id="ollama-model-list">' + mergedOllama.map(name => '<option value="' + esc(name) + '">').join('') + '</datalist>' +
      (ollamaDetected.length ? '<div class="ollama-chips"><small>Detected:</small>' + ollamaDetected.slice(0, 6).map(name => '<button type="button" class="ollama-chip" data-pick-ollama="' + esc(name) + '">' + esc(name) + '</button>').join('') + '</div>' : '') +
      '<div class="actions"><button type="button" id="refresh-ollama">Refresh models</button><button class="primary" type="submit">Use Local Ollama</button></div>' +
    '</form>';

    html += '<form class="card provider-card' + (modelConfig.provider === 'openrouter' ? ' is-active-provider' : '') + '" id="router-form">' +
      '<div class="row"><h2>Free Cloud AI (OpenRouter)</h2>' + freeBadge + '</div>' +
      '<p>Use <code>openrouter/free</code> or any <code>:free</code> model. ' + esc(keyStatusHint) + '</p>' +
      '<label class="field">API key' + (hasOpenRouterKey ? ' (optional when key active)' : '') +
        '<input id="router-key" type="password"' + (hasOpenRouterKey ? '' : ' required') + ' maxlength="506" autocomplete="off" spellcheck="false" placeholder="' + (hasOpenRouterKey ? 'Leave blank to reuse active key, or sk-or-…' : 'sk-or-…') + '">' +
      '</label>' +
      '<label class="field">Free OpenRouter model<input id="router-model" type="text" list="free-openrouter-models" maxlength="200" spellcheck="false" placeholder="openrouter/free" value="' + esc(defaultFreeModel) + '"></label>' +
      '<datalist id="free-openrouter-models">' +
        '<option value="openrouter/free">' +
        '<option value="meta-llama/llama-3.3-70b-instruct:free">' +
        '<option value="google/gemma-3-27b-it:free">' +
        '<option value="qwen/qwen3-next-80b-a3b-instruct:free">' +
        '<option value="mistralai/mistral-small-3.1-24b-instruct:free">' +
      '</datalist>' +
      '<div class="actions"><button class="primary" type="submit">' + (modelConfig.session_key ? 'Update OpenRouter' : 'Use OpenRouter') + '</button></div>' +
    '</form>';
    html += '</div>';
  }

  if (t !== ticket) return;
  panel.innerHTML = html;
  panel.classList.toggle('graph-page', tab === 'graph');
  panel.classList.toggle('chat-page', tab === 'chat');

  if (tab === 'chat') {
    const turnEls = panel.querySelectorAll('[data-msg-turn]');
    turnEls.forEach((el, idx) => hydrateArticle(el, loadedHistory[idx]));
    updateComposerScopeChip();
    panel.querySelectorAll('.starter-chip').forEach(btn => {
      btn.onclick = () => {
        if ($('#question')) {
          $('#question').value = btn.dataset.prompt || '';
          $('#question').focus();
        }
      };
    });
    if ($('#close-split-graph')) {
      $('#close-split-graph').onclick = () => {
        splitGraphOpen = false;
        localStorage.setItem('folio-split-graph', '0');
        render();
      };
    }
    if (splitGraphOpen && splitGraphRows && $('#split-graph-explorer')) {
      disposeGraph = mountGraph(
        $('#split-graph-explorer'),
        splitGraphRows,
        read,
        graphSearchFetcher(),
        () => t === ticket && tab === 'chat' && splitGraphOpen,
        scopeChatFromGraph,
        { compact: true, onRelink: relinkGraphAndRefresh }
      );
    }
  }

  const modelEndpoint = path('model');
  if ($('#ollama-form')) {
    panel.querySelectorAll('[data-pick-ollama]').forEach(btn => {
      btn.onclick = () => {
        if ($('#ollama-model')) $('#ollama-model').value = btn.dataset.pickOllama || 'qwen3.5:4b';
      };
    });
    if ($('#refresh-ollama')) {
      $('#refresh-ollama').onclick = async () => {
        const btn = $('#refresh-ollama');
        btn.disabled = true;
        try {
          await render();
          notice('Refreshed Ollama model list.');
        } finally {
          btn.disabled = false;
        }
      };
    }
    $('#ollama-form').onsubmit = async event => {
      event.preventDefault();
      const modelInput = $('#ollama-model'), button = event.submitter;
      const selectedModel = modelInput ? modelInput.value.trim() || 'qwen3.5:4b' : 'qwen3.5:4b';
      if (button) button.disabled = true;
      try {
        await api(modelEndpoint, 'PUT', { provider: 'ollama', model: selectedModel });
        if (t === ticket) {
          await render();
          notice('Switched to Local Ollama (' + selectedModel + ').');
        }
      } finally {
        if (button) button.disabled = false;
      }
    };
  }
  if ($('#mode-off-btn')) {
    $('#mode-off-btn').onclick = async () => {
      const btn = $('#mode-off-btn');
      btn.disabled = true;
      try {
        await api(modelEndpoint, 'PUT', { provider: 'off' });
        if (t === ticket) {
          await render();
          notice('AI generation disabled (Excerpt search only).');
        }
      } finally {
        btn.disabled = false;
      }
    };
  }
  if ($('#router-form')) {
    $('#router-form').onsubmit = async event => {
      event.preventDefault();
      const input = $('#router-key'), modelInput = $('#router-model'), button = event.submitter;
      const selectedModel = modelInput ? modelInput.value.trim() || 'openrouter/free' : 'openrouter/free';
      const keyVal = input ? input.value.trim() : '';
      const payload = { provider: 'openrouter', model: selectedModel };
      if (keyVal) payload.key = keyVal;
      if (button) button.disabled = true;
      try {
        await api(modelEndpoint, 'PUT', payload);
        if (input) input.value = '';
        if (t === ticket) {
          await render();
          notice('OpenRouter (' + selectedModel + ') selected for this workspace.');
        }
      } finally {
        if (button) button.disabled = false;
      }
    };
  }
  if ($('#remove-key')) {
    $('#remove-key').onclick = async () => {
      await api(modelEndpoint, 'DELETE');
      if (t === ticket) {
        await render();
        notice('Workspace model settings reset to server default.');
      }
    };
  }
  const checkModel = $('#check-model');
  if (checkModel) {
    checkModel.onclick = async () => {
      const status = $('#model-status');
      checkModel.disabled = true;
      status.textContent = 'Waiting for the model…';
      try {
        const result = await api(modelEndpoint + '/check', 'POST');
        if (t === ticket) {
          const resolved = result.resolved_model ? ' (' + result.resolved_model + ')' : '';
          status.textContent = result.ready ? 'Model responded' + resolved + '.' : result.reason;
        }
      } catch (error) {
        if (t === ticket) status.textContent = error.message;
      } finally {
        checkModel.disabled = false;
      }
    };
  }

  if (tab === 'study' && studyPayload) {
    mountStudyDeck($('#study-shell'), studyPayload);
  }

  if (graphRows) {
    disposeGraph = mountGraph(
      $('#graph-explorer'),
      graphRows,
      read,
      graphSearchFetcher(),
      () => t === ticket,
      scopeChatFromGraph,
      { compact: false, onRelink: relinkGraphAndRefresh }
    );
  }

  panel.querySelectorAll('[data-switch-view]').forEach(b => b.onclick = () => switchTab(b.dataset.switchView));
  if ($('#browse')) $('#browse').onclick = () => switchTab('sources');
  if ($('#example')) $('#example').onclick = async () => { await api(path('example'), 'POST'); render(); };
  if ($('#files')) $('#files').onchange = async e => { try { await uploadFiles(e.target.files); } finally { e.target.value = ''; } };
  if ($('#folder-files')) $('#folder-files').onchange = async e => { try { await uploadFiles(e.target.files); } finally { e.target.value = ''; } };
  if ($('#relink-sources-btn')) $('#relink-sources-btn').onclick = relinkGraphAndRefresh;

  const dropzone = $('#upload-dropzone');
  if (dropzone) {
    dropzone.addEventListener('dragenter', e => { e.preventDefault(); dropzone.classList.add('is-dragover'); });
    dropzone.addEventListener('dragover', e => { e.preventDefault(); dropzone.classList.add('is-dragover'); });
    dropzone.addEventListener('dragleave', e => {
      if (!dropzone.contains(e.relatedTarget)) dropzone.classList.remove('is-dragover');
    });
    dropzone.addEventListener('drop', async e => {
      e.preventDefault();
      dropzone.classList.remove('is-dragover');
      const dropped = await readDroppedEntries(e.dataTransfer);
      await uploadFiles(dropped);
    });
  }

  panel.querySelectorAll('[data-meta-form]').forEach(form => {
    form.onsubmit = async event => {
      event.preventDefault();
      const sourceId = form.dataset.metaForm;
      const roleVal = form.elements.role.value.trim();
      const yearRaw = form.elements.year.value.trim();
      if (yearRaw && !/^\d{4}$/.test(yearRaw)) {
        notice('Year must be a 4-digit year (e.g. 2025) or blank.');
        return;
      }
      const btn = form.querySelector('button[type="submit"]');
      if (btn) btn.disabled = true;
      try {
        await api(path('source/' + sourceId), 'PATCH', {
          role: roleVal,
          year: yearRaw ? Number(yearRaw) : null,
        });
        notice('Source metadata updated');
        await render();
      } finally {
        if (btn) btn.disabled = false;
      }
    };
  });

  panel.querySelectorAll('[data-passages]').forEach(button => {
    button.onclick = () => browsePassages(button.dataset.passages, button.dataset.sourceName, button.dataset.sourceMeta || '');
  });
  panel.querySelectorAll('[data-artifacts]').forEach(button => {
    button.onclick = () => inspectSourceArtifacts(button.dataset.artifacts, button.dataset.sourceName, button.dataset.sourceMeta || '');
  });
  panel.querySelectorAll('[data-approve]').forEach(b => b.onchange = async () => {
    await api(path('source/' + b.dataset.approve), 'PATCH', { approved: b.checked });
    render();
  });
  panel.querySelectorAll('[data-retry]').forEach(b => b.onclick = async () => {
    await api(path('source/' + b.dataset.retry), 'PATCH', { retry: true });
    render();
  });
  panel.querySelectorAll('[data-refresh]').forEach(b => b.onclick = async () => {
    await api(path('source/' + b.dataset.refresh), 'PATCH', { refresh_ocr: true });
    render();
  });
  panel.querySelectorAll('[data-remove]').forEach(b => b.onclick = async () => {
    if (confirm('Remove this revision and its evidence?')) {
      await api(path('source/' + b.dataset.remove), 'DELETE');
      render();
    }
  });

  if ($('#ask')) {
    $('#question').onkeydown = e => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        if (!$('#ask button.primary').disabled) $('#ask').requestSubmit();
      }
    };
    const modeSelect = $('#chat-mode');
    modeSelect.value = sessionStorage.getItem('folio-mode-' + wid) || 'auto';
    modeSelect.onchange = () => sessionStorage.setItem('folio-mode-' + wid, modeSelect.value);
    $('#ask').onsubmit = async e => {
      e.preventDefault();
      const textarea = $('#question');
      const q = textarea.value.trim(), btn = $('#ask button.primary');
      if (!q || btn.disabled) return;
      btn.disabled = true;
      btn.textContent = 'Streaming…';
      textarea.value = '';
      try {
        const result = await sendChatWithStreaming(q, t);
        if (t === ticket && result) {
          if (result.conversation_id) {
            activeConvId = result.conversation_id;
            saveStoredConvId(wid, activeConvId);
          }
          await fetchConversations();
          await render();
          const turns = $('#chat-feed')?.querySelectorAll('[data-msg-turn]');
          const last = turns?.[turns.length - 1];
          if (last) last.scrollIntoView({ block: 'end' });
        }
      } catch (err) {
        textarea.value = q;
        notice(err.message || 'Failed to send question');
      } finally {
        btn.disabled = false;
        btn.textContent = 'Ask ↗';
      }
    };
  }

  if ($('#prefs')) {
    $('#prefs').onsubmit = async e => {
      e.preventDefault();
      await api(path('settings'), 'POST', {
        instructions: $('#instructions').value,
        rules: $('#rules').value,
        approved_only: $('#approved').checked,
      });
      await worklist();
      notice('Settings saved');
    };
  }
}

if ($('#toggle-split-graph')) {
  $('#toggle-split-graph').onclick = () => {
    splitGraphOpen = !splitGraphOpen;
    localStorage.setItem('folio-split-graph', splitGraphOpen ? '1' : '0');
    if (tab === 'chat') render();
  };
}

function mountStudyDeck(root, initialPayload) {
  if (!root) return;
  const storageKey = 'folio-study-mastery-' + wid;
  let mastery = {};
  try {
    mastery = JSON.parse(localStorage.getItem(storageKey) || '{}') || {};
  } catch {
    mastery = {};
  }
  const saveMastery = () => {
    try { localStorage.setItem(storageKey, JSON.stringify(mastery)); } catch {}
  };

  let allCards = Array.isArray(initialPayload?.cards) ? [...initialPayload.cards] : [];
  const units = Array.isArray(initialPayload?.units) ? initialPayload.units : [];
  let kindFilter = 'all';
  let unitFilter = '';
  let searchFilter = '';
  let currentIndex = 0;
  let flipped = false;

  const filteredCards = () => {
    const term = searchFilter.trim().toLowerCase();
    return allCards.filter(card => {
      if (kindFilter !== 'all' && card.kind !== kindFilter) return false;
      if (unitFilter && String(card.unit_number ?? '') !== unitFilter) return false;
      if (term) {
        const hay = [
          card.question, card.summary_tag, card.unit_title,
          card.source_name, ...(card.topics || []),
        ].join(' ').toLowerCase();
        if (!hay.includes(term)) return false;
      }
      return true;
    });
  };

  const renderDeck = () => {
    const deck = filteredCards();
    if (currentIndex >= deck.length) currentIndex = Math.max(0, deck.length - 1);
    const card = deck[currentIndex] || null;
    const counts = {
      mastered: deck.filter(c => mastery[c.id] === 'mastered').length,
      review: deck.filter(c => mastery[c.id] === 'review').length,
    };
    const pct = deck.length ? Math.round((counts.mastered / deck.length) * 100) : 0;

    const unitOpts = '<option value="">All units</option>' + units.map(u =>
      '<option value="' + esc(String(u.unit_number)) + '"' + (unitFilter === String(u.unit_number) ? ' selected' : '') + '>' +
        'Unit ' + esc(String(u.unit_number)) + (u.unit_title ? ' · ' + esc(u.unit_title) : '') +
      '</option>'
    ).join('');

    const headerHtml =
      '<div class="study-header">' +
        '<div><h1>' + icon('study') + ' Interactive Study Cards</h1><p>Practice flashcards &amp; self-quiz generated directly from extracted PYQs and Practice Questions.</p></div>' +
        '<div class="study-stats">' +
          '<span class="badge ok">' + counts.mastered + ' Mastered</span>' +
          '<span class="badge warn">' + counts.review + ' Needs Review</span>' +
          '<span class="badge">' + deck.length + ' Cards</span>' +
        '</div>' +
      '</div>' +
      '<div class="study-progress-track"><div class="study-progress-fill" style="width:' + pct + '%"></div></div>' +
      '<div class="study-toolbar">' +
        '<div class="study-pills" role="group" aria-label="Filter by question type">' +
          '<button type="button" data-study-kind="all"' + (kindFilter === 'all' ? ' class="active"' : '') + '>All (' + allCards.length + ')</button>' +
          '<button type="button" data-study-kind="pyq"' + (kindFilter === 'pyq' ? ' class="active"' : '') + '>PYQs (' + (initialPayload?.counts?.pyq ?? allCards.filter(c => c.kind === 'pyq').length) + ')</button>' +
          '<button type="button" data-study-kind="practice"' + (kindFilter === 'practice' ? ' class="active"' : '') + '>Practice (' + (initialPayload?.counts?.practice ?? allCards.filter(c => c.kind === 'practice').length) + ')</button>' +
        '</div>' +
        '<select id="study-unit-select" aria-label="Filter by unit">' + unitOpts + '</select>' +
        '<input id="study-search-input" type="search" placeholder="Filter by topic or keyword…" value="' + esc(searchFilter) + '">' +
        '<button type="button" id="study-shuffle-btn">' + icon('shuffle') + ' <span>Shuffle</span></button>' +
      '</div>';

    if (!card) {
      root.innerHTML = headerHtml +
        '<div class="card study-empty">' +
          '<h2>No study cards match this filter</h2>' +
          '<p>' + (allCards.length ? 'Try clearing your unit or keyword filter.' : 'Upload Practice Questions or PYQ papers in Sources to auto-generate interactive flashcards.') + '</p>' +
          (allCards.length ? '<button type="button" id="study-reset-filters">Reset filters</button>' : '<button type="button" id="study-go-sources" class="primary">Go to Sources</button>') +
        '</div>';
    } else {
      const status = mastery[card.id] || 'unseen';
      const statusBadge = status === 'mastered'
        ? '<span class="badge ok">Mastered</span>'
        : (status === 'review' ? '<span class="badge warn">Needs review</span>' : '<span class="badge">New</span>');
      const kindBadge = card.kind === 'pyq'
        ? '<span class="badge study-pyq-badge">' + icon('pyq') + ' PYQ' + (card.exam_year ? ' ' + esc(String(card.exam_year)) : '') + '</span>'
        : '<span class="badge study-practice-badge">' + icon('practice') + ' Practice</span>';
      const metaBits = [
        card.unit_number != null ? ('Unit ' + card.unit_number + (card.unit_title ? ' · ' + card.unit_title : '')) : '',
        card.question_type || '',
        card.marks != null ? (card.marks + ' marks') : '',
        card.source_name ? (card.source_name + (card.loc ? ' · ' + card.loc : '')) : '',
      ].filter(Boolean);
      const topicChips = (card.topics || []).map(tp => '<span class="topic-chip">' + esc(tp) + '</span>').join('');
      const relatedHtml = (card.related_notes || []).length
        ? '<div class="study-related"><strong>Related Unit Notes</strong>' +
            card.related_notes.map(rn =>
              '<div class="study-related-item">' +
                '<div class="study-related-head"><span>' + esc(rn.label || rn.source_name) + '</span>' +
                (rn.span_id ? '<button type="button" class="link-btn" data-study-open-span="' + rn.span_id + '">Open note</button>' : '') +
                '</div>' +
                (rn.preview ? '<p>' + esc(rn.preview) + '</p>' : '') +
              '</div>'
            ).join('') +
          '</div>'
        : '<p class="study-no-notes">No linked Unit PPT notes yet for this topic.</p>';

      root.innerHTML = headerHtml +
        '<div class="study-stage">' +
          '<div class="study-card' + (flipped ? ' is-flipped' : '') + '" id="study-card" tabindex="0" role="button" aria-label="Flip flashcard">' +
            '<div class="study-card-face study-card-front">' +
              '<div class="study-card-top">' +
                '<div class="study-card-badges">' + kindBadge + statusBadge + '</div>' +
                '<span class="study-counter">Card ' + (currentIndex + 1) + ' of ' + deck.length + '</span>' +
              '</div>' +
              '<div class="study-meta-line">' + esc(metaBits.join(' · ')) + '</div>' +
              '<div class="study-question-body">' + esc(card.question || card.label) + '</div>' +
              (topicChips ? '<div class="study-topics">' + topicChips + '</div>' : '') +
              '<div class="study-flip-hint">Click card or press <kbd>Space</kbd> to reveal focus hint &amp; linked notes</div>' +
            '</div>' +
            '<div class="study-card-face study-card-back">' +
              '<div class="study-card-top">' +
                '<div class="study-card-badges">' + kindBadge + '<span class="badge">Answer &amp; Context</span></div>' +
                '<span class="study-counter">Card ' + (currentIndex + 1) + ' of ' + deck.length + '</span>' +
              '</div>' +
              '<div class="study-hint-box"><strong>What this tests</strong><p>' + esc(card.summary_tag || 'Review the core concept and solve step-by-step using your unit notes.') + '</p></div>' +
              relatedHtml +
              '<div class="study-back-actions">' +
                (card.span_id ? '<button type="button" id="study-open-reader">' + icon('eye') + ' <span>Open in Reader</span></button>' : '') +
                '<button type="button" class="primary" id="study-ask-ai">' + icon('sparkles') + ' <span>Ask AI to Solve</span></button>' +
              '</div>' +
            '</div>' +
          '</div>' +
          '<div class="study-controls">' +
            '<button type="button" id="study-prev-btn"' + (currentIndex <= 0 ? ' disabled' : '') + '>← Prev</button>' +
            '<button type="button" id="study-flip-btn">' + (flipped ? 'Show Question' : 'Flip Card') + '</button>' +
            '<button type="button" id="study-review-btn" class="study-btn-review">Needs Review</button>' +
            '<button type="button" id="study-mastered-btn" class="study-btn-mastered">' + icon('check') + ' <span>Got It</span></button>' +
            '<button type="button" id="study-next-btn"' + (currentIndex >= deck.length - 1 ? ' disabled' : '') + '>Next →</button>' +
          '</div>' +
        '</div>';
    }

    root.querySelectorAll('[data-study-kind]').forEach(btn => {
      btn.onclick = () => {
        kindFilter = btn.dataset.studyKind;
        currentIndex = 0;
        flipped = false;
        renderDeck();
      };
    });
    const unitSel = root.querySelector('#study-unit-select');
    if (unitSel) {
      unitSel.onchange = () => {
        unitFilter = unitSel.value;
        currentIndex = 0;
        flipped = false;
        renderDeck();
      };
    }
    const searchEl = root.querySelector('#study-search-input');
    if (searchEl) {
      searchEl.oninput = () => {
        searchFilter = searchEl.value;
        currentIndex = 0;
        flipped = false;
        renderDeck();
        const nextInput = root.querySelector('#study-search-input');
        if (nextInput) {
          nextInput.focus();
          nextInput.setSelectionRange(searchFilter.length, searchFilter.length);
        }
      };
    }
    const shuffleBtn = root.querySelector('#study-shuffle-btn');
    if (shuffleBtn) {
      shuffleBtn.onclick = () => {
        for (let i = allCards.length - 1; i > 0; i--) {
          const j = Math.floor(Math.random() * (i + 1));
          [allCards[i], allCards[j]] = [allCards[j], allCards[i]];
        }
        currentIndex = 0;
        flipped = false;
        renderDeck();
      };
    }
    const resetBtn = root.querySelector('#study-reset-filters');
    if (resetBtn) {
      resetBtn.onclick = () => {
        kindFilter = 'all';
        unitFilter = '';
        searchFilter = '';
        currentIndex = 0;
        flipped = false;
        renderDeck();
      };
    }
    const goSources = root.querySelector('#study-go-sources');
    if (goSources) goSources.onclick = () => switchTab('sources');

    if (!card) return;

    const flipCard = () => { flipped = !flipped; renderDeck(); };
    const cardEl = root.querySelector('#study-card');
    if (cardEl) {
      cardEl.onclick = e => {
        if (e.target.closest('button')) return;
        flipCard();
      };
      cardEl.onkeydown = e => {
        if (e.key === ' ' || e.key === 'Enter') {
          e.preventDefault();
          flipCard();
        }
      };
    }
    const flipBtn = root.querySelector('#study-flip-btn');
    if (flipBtn) flipBtn.onclick = flipCard;
    const prevBtn = root.querySelector('#study-prev-btn');
    if (prevBtn) prevBtn.onclick = () => { if (currentIndex > 0) { currentIndex--; flipped = false; renderDeck(); } };
    const nextBtn = root.querySelector('#study-next-btn');
    if (nextBtn) nextBtn.onclick = () => { if (currentIndex < deck.length - 1) { currentIndex++; flipped = false; renderDeck(); } };

    const reviewBtn = root.querySelector('#study-review-btn');
    if (reviewBtn) {
      reviewBtn.onclick = () => {
        mastery[card.id] = 'review';
        saveMastery();
        if (currentIndex < deck.length - 1) currentIndex++;
        flipped = false;
        renderDeck();
      };
    }
    const masteredBtn = root.querySelector('#study-mastered-btn');
    if (masteredBtn) {
      masteredBtn.onclick = () => {
        mastery[card.id] = 'mastered';
        saveMastery();
        if (currentIndex < deck.length - 1) currentIndex++;
        flipped = false;
        renderDeck();
      };
    }
    const openReaderBtn = root.querySelector('#study-open-reader');
    if (openReaderBtn && card.span_id) {
      openReaderBtn.onclick = e => { e.stopPropagation(); read(card.span_id); };
    }
    root.querySelectorAll('[data-study-open-span]').forEach(btn => {
      btn.onclick = e => {
        e.stopPropagation();
        read(Number(btn.dataset.studyOpenSpan));
      };
    });
    const askAiBtn = root.querySelector('#study-ask-ai');
    if (askAiBtn) {
      askAiBtn.onclick = e => {
        e.stopPropagation();
        const prompt = 'Solve and explain this ' + (card.kind === 'pyq' ? 'PYQ' : 'practice question') +
          (card.unit_number != null ? ' (Unit ' + card.unit_number + ')' : '') + ':\n\n' + (card.question || card.label);
        tab = 'chat';
        render().then(() => {
          const qBox = $('#question');
          if (qBox) {
            qBox.value = prompt;
            qBox.focus();
          }
        });
      };
    }
  };

  renderDeck();
}

async function bootApp() {
  let me = { auth_enabled: false, authenticated: false, user: null };
  try {
    me = await api('/api/auth/me');
  } catch (_) {}

  const logoutBtn = $('#auth-logout-btn');
  const overlay = $('#auth-overlay');
  const form = $('#auth-form');
  const toggleBtn = $('#auth-toggle-mode');
  const errEl = $('#auth-error');
  const titleEl = $('#auth-title');
  const submitBtn = $('#auth-submit-btn');

  let registerMode = false;
  function syncAuthMode() {
    if (!titleEl || !submitBtn || !toggleBtn) return;
    titleEl.textContent = registerMode ? 'Create Folio account' : 'Sign in to Folio';
    submitBtn.textContent = registerMode ? 'Create account' : 'Sign in';
    toggleBtn.textContent = registerMode ? 'Already registered? Sign in' : 'Need an account? Register';
  }
  if (toggleBtn) {
    toggleBtn.onclick = () => {
      registerMode = !registerMode;
      if (errEl) errEl.hidden = true;
      syncAuthMode();
    };
  }
  if (logoutBtn) {
    logoutBtn.onclick = async () => {
      await api('/api/auth/logout', 'POST', {});
      if (overlay) overlay.hidden = false;
      logoutBtn.hidden = true;
    };
  }
  if (form) {
    form.onsubmit = async e => {
      e.preventDefault();
      if (errEl) errEl.hidden = true;
      const username = ($('#auth-username')?.value || '').trim();
      const password = $('#auth-password')?.value || '';
      try {
        const res = await api(registerMode ? '/api/auth/register' : '/api/auth/login', 'POST', { username, password });
        if (overlay) overlay.hidden = true;
        if (logoutBtn) {
          logoutBtn.hidden = false;
          logoutBtn.textContent = 'Sign out (' + esc(res.user?.username || username) + ')';
        }
        await worklist().then(render);
      } catch (err) {
        if (errEl) {
          errEl.textContent = err.message || 'Authentication failed';
          errEl.hidden = false;
        }
      }
    };
  }

  if (me.auth_enabled && !me.authenticated) {
    syncAuthMode();
    if (overlay) overlay.hidden = false;
    return;
  }
  if (me.auth_enabled && me.authenticated && logoutBtn) {
    logoutBtn.hidden = false;
    logoutBtn.textContent = 'Sign out (' + esc(me.user?.username || '') + ')';
  }
  await worklist().then(render);
}

initTheme();
initSidebarToggle();
hydrateShellIcons();
initGlobalShortcuts();
bootApp();
