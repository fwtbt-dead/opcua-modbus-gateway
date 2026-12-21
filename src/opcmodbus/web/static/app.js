/* OPC UA → Modbus RTU gateway — ядро клиентской логики (vanilla JS, без сборки) */

// ------------------------------------------------------------------ утилиты

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const clone = (o) => JSON.parse(JSON.stringify(o));
const cssEsc = (s) => (window.CSS && CSS.escape ? CSS.escape(String(s)) : String(s).replace(/"/g, '\\"'));
const numVal = (sel, def) => { const v = parseFloat($(sel).value); return Number.isFinite(v) ? v : def; };
const fmtHex = (v) => '0x' + (Number(v) & 0xFFFF).toString(16).toUpperCase().padStart(4, '0');
const fmtTime = (iso) => {
  if (!iso) return '—';
  const d = new Date(iso);
  return isNaN(d.getTime()) ? String(iso) : d.toLocaleTimeString('ru-RU', { hour12: false });
};
const fmtValue = (v) => {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
};

const COUNTS = { bool: 1, int16: 1, uint16: 1, int32: 2, uint32: 2, float: 2, int64: 4, uint64: 4, double: 4 };
const AREAS = [['holding', 'Holding'], ['input', 'Input']];
const DATATYPES = [['bool', 'bool'], ['int16', 'int16'], ['uint16', 'uint16'], ['int32', 'int32'], ['uint32', 'uint32'],
  ['float', 'float'], ['int64', 'int64'], ['uint64', 'uint64'], ['double', 'double'], ['string', 'string']];
const ORDERS = [['ABCD', 'ABCD'], ['CDAB', 'CDAB'], ['BADC', 'BADC'], ['DCBA', 'DCBA']];
const ONERR = [['hold_last', 'Оставить'], ['zero', 'Нули'], ['constant', 'Константа']];
const TRANSPORTS = { rtu: 'Modbus RTU', rtu_tcp: 'Modbus RTU over TCP', tcp: 'Modbus TCP' };
const transportTitle = (mode) => TRANSPORTS[mode] || String(mode || 'Modbus RTU');

// ------------------------------------------------------------------ состояние

const S = {
  meta: null,
  config: null,
  status: null,       // engine.status()
  values: {},         // uid -> TagState
  map: null,          // серверная карта (mappings, issues, stats)
  draft: [],          // редактируемая копия карты
  mapDirty: false,
  activeTab: 'servers',
  clearPassword: false,
  wsOk: false,
  newIdCounter: 0,
  browse: { stack: [{ node_id: null, name: 'Objects' }], items: [], values: {}, loading: false },
  regBusy: false,
  monTagsPending: false,
  statusRefreshTimer: null,
};

function genId() {
  S.newIdCounter += 1;
  return 'new' + S.newIdCounter + '-' + Math.random().toString(36).slice(2, 8);
}

// ------------------------------------------------------------------ сеть

async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {} };
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (e) {
    throw new Error('нет связи с веб-сервером шлюза (' + (e && e.message ? e.message : e) + ')');
  }
  const ct = res.headers.get('content-type') || '';
  let data = null;
  if (ct.includes('json')) { try { data = await res.json(); } catch (_) { data = null; } }
  else { try { data = await res.text(); } catch (_) { data = ''; } }
  if (!res.ok) {
    let msg = data && typeof data === 'object' && data.detail !== undefined ? data.detail : null;
    if (Array.isArray(msg)) msg = msg.map((e) => `${(e.loc || []).slice(1).join('.')}: ${e.msg}`).join('; ');
    if (msg && typeof msg === 'object') msg = JSON.stringify(msg);
    throw new Error(msg || (typeof data === 'string' && data) || ('HTTP ' + res.status));
  }
  return data;
}

function toast(message, type = 'info', ms = 4500) {
  const box = $('#toasts');
  if (!box) return;
  const el = document.createElement('div');
  el.className = 'toast toast-' + type;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => {
    el.classList.add('hide');
    setTimeout(() => el.remove(), 300);
  }, ms);
}

// ------------------------------------------------------------------ WebSocket

function connectWS() {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  let ws;
  try { ws = new WebSocket(`${proto}//${location.host}/ws`); }
  catch (e) { setTimeout(connectWS, 2500); return; }
  ws.onopen = () => setWs(true);
  ws.onclose = () => { setWs(false); setTimeout(connectWS, 2500); };
  ws.onerror = () => { try { ws.close(); } catch (_) { /* ignore */ } };
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    handleEvent(msg);
  };
}

function setWs(ok) {
  S.wsOk = ok;
  const el = $('#ws-indicator');
  el.classList.toggle('on', ok);
  el.title = ok ? 'Соединение с сервером реального времени: активно'
                : 'Соединение потеряно — переподключение…';
}

function handleEvent(msg) {
  if (msg.type === 'snapshot') {
    const d = msg.data || {};
    S.status = d.engine;
    S.values = d.values || {};
    if (d.config) S.config = d.config;
    if (d.map) updateMapFromServer(d.map);
    renderHeader();
    scheduleMonitorRender();
  } else if (msg.type === 'status') {
    S.status = msg.data;
    renderHeader();
    scheduleStatusRefresh();
  } else if (msg.type === 'values') {
    const changed = msg.data || {};
    Object.assign(S.values, changed);
    updateRowStatuses(changed);
    scheduleMonitorRender();
  }
}

function scheduleStatusRefresh() {
  clearTimeout(S.statusRefreshTimer);
  S.statusRefreshTimer = setTimeout(refreshStatus, 300);
}

async function refreshStatus() {
  try {
    const d = await api('/api/status');
    S.status = d.engine;
    S.values = d.values || {};
    if (d.config) S.config = d.config;
    if (d.map) updateMapFromServer(d.map);
    if (S.meta && d.paths) S.meta.paths = d.paths;
    renderHeader();
    scheduleMonitorRender();
  } catch (e) { /* сеть временно недоступна — повторим при следующем событии */ }
}

function updateMapFromServer(map) {
  S.map = map;
  if (!S.mapDirty) {
    S.draft = clone(map.mappings || []);
    renderMapTable();
  }
}

// ------------------------------------------------------------------ вкладки

function switchTab(name) {
  S.activeTab = name;
  $$('#tabs button').forEach((b) => b.classList.toggle('active', b.dataset.tab === name));
  $$('.tab').forEach((s) => s.classList.toggle('active', s.id === 'tab-' + name));
  if (name === 'monitor') { renderMonitor(); loadRegisters(); }
  if (name === 'port') loadPorts();
  if (name === 'system') fillSystemInfo();
  if (name === 'map') { refreshMapDerived(); }
}

// ------------------------------------------------------------------ шапка и статусы

function renderHeader() {
  const st = S.status || {};
  const setPill = (sel, map, val) => {
    const el = $(sel);
    const item = map[val] || [String(val ?? '—'), 'pill-muted'];
    el.className = 'pill ' + item[1];
    el.textContent = item[0];
  };
  setPill('#pill-state', {
    stopped: ['Шлюз: остановлен', 'pill-muted'], starting: ['Шлюз: запуск…', 'pill-warn'],
    running: ['Шлюз: работает', 'pill-ok'], error: ['Шлюз: ошибка', 'pill-err'],
  }, st.state);
  setPill('#pill-opc', {
    disconnected: ['OPC: отключён', 'pill-muted'], connecting: ['OPC: подключение…', 'pill-warn'],
    connected: ['OPC: подключён', 'pill-ok'], error: ['OPC: нет связи', 'pill-err'],
  }, st.opc);
  setPill('#pill-modbus', {
    stopped: ['Modbus: остановлен', 'pill-muted'], starting: ['Modbus: запуск…', 'pill-warn'],
    running: ['Modbus: работает', 'pill-ok'], error: ['Modbus: ошибка', 'pill-err'],
  }, st.modbus);

  $('#pill-opc').title = 'OPC UA: ' + (st.endpoint || '—') + (st.opc_error ? ' · ' + st.opc_error : '');
  const mMode = st.transport || 'rtu';
  const mAddr = mMode === 'rtu'
    ? (st.serial_port || '—')
    : `${st.tcp_host || '0.0.0.0'}:${st.tcp_port ?? 502}`;
  $('#pill-modbus').title = `${transportTitle(mMode)} slave: ${mAddr}, адрес ${st.unit_id ?? '—'}`
    + (st.state === 'error' && st.last_error ? ' · ' + st.last_error : '');

  $('#btn-start').disabled = st.state === 'running' || st.state === 'starting' || !st.state;
  $('#btn-stop').disabled = st.state === 'stopped' || st.state === 'starting' || !st.state;
  $('#btn-restart').disabled = st.state === 'stopped' || st.state === 'starting' || !st.state;

  // Глобальный баннер ошибок
  const banner = $('#global-error');
  const msgs = [];
  if (st.last_error) msgs.push(st.last_error);
  if (st.opc_error && !(st.last_error || '').includes(st.opc_error)) msgs.push('OPC UA: ' + st.opc_error);
  if (msgs.length) {
    banner.className = 'banner ' + (st.state === 'error' ? 'banner-error' : 'banner-warn');
    banner.textContent = msgs.join(' · ');
  } else {
    banner.className = 'banner hidden';
    banner.textContent = '';
  }
}

function statusBadge(st) {
  if (!st) return '<span class="badge badge-muted" title="Нет данных">—</span>';
  const map = {
    good: ['good', 'ok'], uncertain: ['недостоверно', 'warn'], bad: ['bad', 'err'],
    error: ['ошибка', 'err'], stale: ['устарело', 'warn'],
    waiting: ['ожидание', 'info'], disabled: ['выкл', 'muted'], unallocated: ['нет адреса', 'warn'],
    conflict: ['конфликт', 'err'], stopped: ['остановлен', 'muted'],
  };
  const item = map[st.status] || [String(st.status || '—'), 'muted'];
  const title = st.error ? ` title="${esc(st.error)}"` : '';
  return `<span class="badge badge-${item[1]}"${title}>${esc(item[0])}</span>`;
}

const _badgeKeys = new WeakMap();

function _setStatusCell(cell, st) {
  if (!cell) return;
  const key = (st && st.status ? st.status : '') + '|' + ((st && st.error) || '');
  if (cell.dataset.key === key) return;
  cell.dataset.key = key;
  cell.innerHTML = statusBadge(st);
}

function updateAllRowStatuses() {
  const tbody = $('#map-tbody');
  if (!tbody) return;
  for (const m of S.draft) {
    const cell = tbody.querySelector(`[data-derived="status"][data-uid="${cssEsc(m.id)}"]`);
    if (!cell) continue;
    let st = S.values[m.id];
    if (!m.enabled) st = { status: 'disabled' };
    else if (m.address === null || m.address === undefined) st = { status: 'unallocated' };
    _setStatusCell(cell, st);
  }
}

function updateRowStatuses(changed) {
  const tbody = $('#map-tbody');
  if (!tbody) return;
  for (const uid of Object.keys(changed || {})) {
    const cell = tbody.querySelector(`[data-derived="status"][data-uid="${cssEsc(uid)}"]`);
    if (cell) _setStatusCell(cell, changed[uid]);
  }
}

function fillSelect(sel, pairs, value) {
  sel.innerHTML = pairs.map(([v, label]) => `<option value="${esc(v)}">${esc(label)}</option>`).join('');
  if (value !== undefined && value !== null && Array.from(sel.options).some((o) => o.value === String(value))) {
    sel.value = String(value);
  }
}

function optionsHtml(pairs, selected) {
  return pairs.map(([v, label]) => `<option value="${esc(v)}"${String(v) === String(selected) ? ' selected' : ''}>${esc(label)}</option>`).join('');
}

function setBadgeEl(el, label, cls) {
  if (!el) return;
  el.className = 'badge badge-' + cls;
  el.textContent = label;
}
