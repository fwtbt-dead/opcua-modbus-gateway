/* Монитор, порт/slave, система, инициализация и обработчики */

// ------------------------------------------------------------------ монитор

function scheduleMonitorRender() {
  if (S.activeTab !== 'monitor') return;
  if (S.monTagsPending) return;
  S.monTagsPending = true;
  setTimeout(() => {
    S.monTagsPending = false;
    if (S.activeTab === 'monitor') renderMonitor();
  }, 150);
}

function uptimeText(st) {
  if (!st || st.state !== 'running' || !st.started_at) return 'не запущен';
  const started = Date.parse(st.started_at);
  if (!Number.isFinite(started)) return '—';
  const sec = Math.max(0, Math.floor((Date.now() - started) / 1000));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return 'работает ' + [h, m, s].map((x) => String(x).padStart(2, '0')).join(':');
}

function tickUptime() {
  if (S.activeTab === 'monitor' && S.status) $('#mon-uptime').textContent = uptimeText(S.status);
}

function renderMonitor() {
  const st = S.status;
  if (!st) return;
  const sm = { running: ['Работает', 'ok'], stopped: ['Остановлен', 'muted'], starting: ['Запуск…', 'warn'], error: ['Ошибка', 'err'] };
  const om = { connected: ['Подключён', 'ok'], connecting: ['Подключение…', 'warn'], error: ['Нет связи', 'err'], disconnected: ['Отключён', 'muted'] };
  const mm = { running: ['Работает', 'ok'], stopped: ['Остановлен', 'muted'], starting: ['Запуск…', 'warn'], error: ['Ошибка', 'err'] };
  const a = sm[st.state] || [st.state || '—', 'muted'];
  const b = om[st.opc] || [st.opc || '—', 'muted'];
  const c = mm[st.modbus] || [st.modbus || '—', 'muted'];
  setBadgeEl($('#mon-state'), a[0], a[1]);
  setBadgeEl($('#mon-opc'), b[0], b[1]);
  setBadgeEl($('#mon-modbus'), c[0], c[1]);
  $('#mon-endpoint').textContent = st.endpoint || '—';
  $('#mon-endpoint').title = st.endpoint || '';
  const mMode = st.transport || 'rtu';
  const mWhere = mMode === 'rtu'
    ? `${st.serial_port || '—'} · ${st.baudrate ?? '—'} бод`
    : `${transportTitle(mMode)} · ${st.tcp_host || '0.0.0.0'}:${st.tcp_port ?? 502}`;
  $('#mon-serial').textContent = `${mWhere} · slave ${st.unit_id ?? '—'}`;
  $('#mon-serial').title = $('#mon-serial').textContent;
  $('#mon-tags-count').textContent = `${st.active_tags ?? 0} акт. / ${st.tags ?? 0} всего`;
  $('#mon-nodes-count').textContent = `Узлов в подписке: ${st.mapped_nodes ?? 0}`;
  $('#mon-uptime').textContent = uptimeText(st);

  const banner = $('#mon-errors');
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
  renderMonitorTags();
}

function renderMonitorTags() {
  const tb = $('#mon-tags-tbody');
  const maps = (S.map && S.map.mappings) || [];
  if (!maps.length) {
    tb.innerHTML = '<tr><td colspan="9" class="empty">Карта регистров пуста — добавьте теги на вкладках «Теги» или «Карта регистров».</td></tr>';
    return;
  }
  const keyOf = (m) => {
    const addr = (m.address === null || m.address === undefined) ? 1e9 : Number(m.address);
    return (m.area === 'holding' ? 0 : 1) * 1e6 + (Number.isFinite(addr) ? addr : 1e9);
  };
  const sorted = maps.slice().sort((x, y) => keyOf(x) - keyOf(y));
  tb.innerHTML = sorted.map((m) => {
    const v = S.values[m.id];
    const allocated = m.address !== null && m.address !== undefined;
    let badge;
    if (!m.enabled) badge = '<span class="badge badge-muted">выключен</span>';
    else if (!allocated) badge = '<span class="badge badge-warn">нет адреса</span>';
    else badge = statusBadge(v || { status: 'waiting' });
    const regStr = v && v.registers && v.registers.length ? v.registers.map(fmtHex).join(' ') : '—';
    const addrHtml = allocated
      ? `${esc(modbusRef(m))} <span class="muted">(${m.area === 'holding' ? 'HR' : 'IR'} ${esc(m.address)})</span>`
      : '—';
    return `<tr>
      <td>${badge}</td>
      <td><div>${esc(m.name || '—')}</div><div class="mono muted">${esc(m.node_id)}</div></td>
      <td class="mono">${addrHtml}</td>
      <td class="mono">${esc(m.datatype)} · ${esc(m.word_order)}</td>
      <td class="mono">${v ? esc(fmtValue(v.value)) : '—'}</td>
      <td class="mono">${v ? esc(fmtValue(v.raw)) : '—'}</td>
      <td class="mono">${esc(regStr)}</td>
      <td class="mono">${v && v.updated ? esc(fmtTime(v.updated)) : '—'}</td>
      <td class="mono" style="color:#fca5a5">${esc((v && v.error) || '')}</td>
    </tr>`;
  }).join('');
}

// ------------------------------------------------------------------ регистры

async function loadRegisters() {
  if (S.regBusy) return;
  S.regBusy = true;
  const area = $('#reg-area').value;
  const start = Math.max(0, Math.round(parseInt($('#reg-start').value, 10) || 0));
  const count = parseInt($('#reg-count').value, 10) || 32;
  try {
    const r = await api(`/api/registers?area=${area}&start=${start}&count=${count}`);
    renderRegisters(r);
  } catch (e) {
    $('#mon-reg-hint').textContent = '';
    $('#reg-grid').innerHTML = `<div class="regs-empty">Ошибка чтения регистров: ${esc(e.message)}</div>`;
  } finally {
    S.regBusy = false;
  }
}

function renderRegisters(r) {
  const grid = $('#reg-grid');
  const hint = $('#mon-reg-hint');
  if (!r.available) {
    hint.textContent = '';
    grid.innerHTML = '<div class="regs-empty">Шлюз не запущен — регистры недоступны. Нажмите «▶ Старт» в верхней панели.</div>';
    return;
  }
  const vals = r.values || [];
  if (!vals.length) {
    hint.textContent = '';
    grid.innerHTML = '<div class="regs-empty">В выбранном диапазоне нет регистров (начальный адрес больше размера области).</div>';
    return;
  }
  const base = r.area === 'holding' ? 40001 : 30001;
  const cover = {};
  const startTag = {};
  for (const m of ((S.map && S.map.mappings) || [])) {
    if (!m.enabled || m.area !== r.area || m.address === null || m.address === undefined) continue;
    const c = regCount(m);
    const a0 = Number(m.address);
    if (!Number.isFinite(a0)) continue;
    for (let i = 0; i < c; i++) {
      const a = a0 + i;
      (cover[a] = cover[a] || []).push(m.name || m.node_id);
    }
    startTag[a0] = m.name || m.node_id;
  }
  hint.textContent = `${r.area === 'holding' ? 'Holding' : 'Input'} · адреса ${r.start}–${r.start + r.count - 1} · размер области ${r.size}`;
  grid.innerHTML = vals.map((v, i) => {
    const addr = r.start + i;
    const tags = cover[addr] || [];
    const title = tags.length ? 'Теги: ' + tags.join(', ') : 'Свободный регистр';
    const tag = startTag[addr]
      ? `<div class="rc-tag" title="${esc(tags.join(', '))}">${esc(startTag[addr])}</div>` : '';
    const signed = v > 32767 ? v - 65536 : v;
    return `<div class="reg-cell${tags.length ? ' mapped' : ''}" title="${esc(title)}">
      <div class="rc-top"><span class="rc-ref">${base + addr}</span><span>#${addr}</span></div>
      <div class="rc-val">${v}</div>
      <div class="rc-hex">${fmtHex(v)} · ${signed}</div>
      ${tag}</div>`;
  }).join('');
}

// ------------------------------------------------------------------ порт и slave

function syncTransportFields() {
  const isRtu = $('#modbus-transport').value === 'rtu';
  $('#serial-settings').classList.toggle('hidden', !isRtu);
  $('#serial-hint').classList.toggle('hidden', !isRtu);
  $('#tcp-settings').classList.toggle('hidden', isRtu);
}

function fillPortForm() {
  const t = S.config.transport || { mode: 'rtu', host: '0.0.0.0', port: 502 };
  const s = S.config.serial, v = S.config.slave;
  $('#modbus-transport').value = t.mode || 'rtu';
  $('#tcp-host').value = t.host || '0.0.0.0';
  $('#tcp-port').value = t.port ?? 502;
  $('#serial-port').value = s.port;
  $('#serial-baudrate').value = s.baudrate;
  $('#serial-bytesize').value = String(s.bytesize);
  $('#serial-parity').value = s.parity;
  $('#serial-stopbits').value = String(s.stopbits);
  $('#serial-timeout').value = s.timeout;
  $('#slave-unit').value = v.unit_id;
  $('#slave-holding').value = v.holding_size;
  $('#slave-input').value = v.input_size;
  syncTransportFields();
  const where = (t.mode || 'rtu') === 'rtu'
    ? `<code>${esc(s.port)}</code>, ${s.baudrate} бод, ${s.bytesize}${esc(s.parity)}${esc(s.stopbits)}`
    : `${esc(transportTitle(t.mode))}, <code>${esc(t.host)}:${esc(t.port)}</code>`;
  $('#port-saved-summary').innerHTML = 'Сохранено: ' + where + ' · slave <b>' + v.unit_id + '</b>, HR ' + v.holding_size + ', IR ' + v.input_size;
}

async function loadPorts() {
  try {
    const r = await api('/api/serial/ports');
    const ports = r.ports || [];
    $('#dl-ports').innerHTML = ports.map((p) => `<option value="${esc(p.device)}">${esc(p.description || p.device)}</option>`).join('');
    $('#ports-hint').textContent = ports.length
      ? `Найдено портов: ${ports.length} (${ports.map((p) => p.device).join(', ')})`
      : 'COM-порты не найдены — введите имя вручную (например, COM3) или виртуальный socket://host:port';
  } catch (e) {
    $('#ports-hint').textContent = 'Не удалось получить список портов: ' + e.message;
  }
}

async function savePort() {
  const mode = $('#modbus-transport').value;
  const tcpHost = $('#tcp-host').value.trim();
  const tcpPort = parseInt($('#tcp-port').value, 10);
  const serialPort = $('#serial-port').value.trim();
  if (mode === 'rtu') {
    if (!serialPort) { toast('Укажите COM-порт', 'error'); return; }
  } else {
    if (!tcpHost) { toast('Укажите адрес прослушивания TCP', 'error'); return; }
    if (!Number.isInteger(tcpPort) || tcpPort < 1 || tcpPort > 65535) {
      toast('Порт TCP должен быть целым числом 1…65535', 'error');
      return;
    }
  }
  const payload = {
    transport: {
      mode,
      host: tcpHost || '0.0.0.0',
      port: Number.isInteger(tcpPort) ? tcpPort : 502,
    },
    serial: {
      port: serialPort,
      baudrate: Math.round(numVal('#serial-baudrate', 9600)),
      bytesize: parseInt($('#serial-bytesize').value, 10),
      parity: $('#serial-parity').value,
      stopbits: parseFloat($('#serial-stopbits').value),
      timeout: numVal('#serial-timeout', 0.2),
    },
    slave: {
      unit_id: Math.round(numVal('#slave-unit', 1)),
      holding_size: Math.round(numVal('#slave-holding', 1000)),
      input_size: Math.round(numVal('#slave-input', 1000)),
    },
  };
  const btn = $('#btn-port-save');
  btn.disabled = true;
  try {
    const r = await api('/api/config', { method: 'PUT', body: payload });
    S.config = r.config;
    S.status = r.engine;
    fillPortForm();
    fillSystemForm();
    renderHeader();
    toast(r.message, 'ok');
    refreshStatus();
  } catch (e) {
    toast('Ошибка сохранения: ' + e.message, 'error', 8000);
  } finally {
    btn.disabled = false;
  }
}

// ------------------------------------------------------------------ система

function fillSystemForm() {
  $('#web-host').value = S.config.web.host;
  $('#web-port').value = S.config.web.port;
  $('#general-autostart').checked = !!S.config.general.autostart;
  $('#general-log-level').value = S.config.general.log_level;
}

function fillSystemInfo() {
  const p = (S.meta && S.meta.paths) || {};
  const set = (sel, val) => { const el = $(sel); if (el) el.textContent = val || '—'; };
  set('#sys-config-path', p.config);
  set('#sys-data-path', p.data);
  set('#sys-logs-path', p.logs);
  set('#sys-certs-path', p.certs);
  set('#sys-log-dir', p.logs);
  set('#sys-version', S.meta && S.meta.version);
  set('#hdr-version', S.meta && S.meta.version ? 'v' + S.meta.version : '');
}

async function saveWeb() {
  try {
    const r = await api('/api/config', { method: 'PUT', body: { web: { host: $('#web-host').value.trim(), port: Math.round(numVal('#web-port', 8080)) } } });
    S.config = r.config;
    fillSystemForm();
    toast(r.message, 'ok', 6000);
  } catch (e) { toast('Ошибка сохранения: ' + e.message, 'error', 7000); }
}

async function saveGeneral() {
  try {
    const r = await api('/api/config', {
      method: 'PUT',
      body: { general: { autostart: $('#general-autostart').checked, log_level: $('#general-log-level').value } },
    });
    S.config = r.config;
    fillSystemForm();
    toast(r.message, 'ok');
  } catch (e) { toast('Ошибка сохранения: ' + e.message, 'error', 7000); }
}

// ------------------------------------------------------------------ управление движком

async function engineAction(action) {
  try {
    const r = await api(`/api/engine/${action}`, { method: 'POST' });
    S.status = r.engine;
    const labels = { start: 'Запуск', stop: 'Остановка', restart: 'Перезапуск' };
    if (r.engine.state === 'error') {
      toast(`${labels[action]}: ошибка — ${r.engine.last_error || 'см. журнал'}`, 'error', 8000);
    } else {
      toast(`${labels[action]} выполнен`, 'ok', 2500);
    }
    refreshStatus();
    if (S.activeTab === 'monitor') loadRegisters();
  } catch (e) {
    toast('Ошибка: ' + e.message, 'error', 6000);
  } finally {
    renderHeader();
  }
}

// ------------------------------------------------------------------ инициализация

function bindEvents() {
  $('#tabs').addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-tab]');
    if (btn) switchTab(btn.dataset.tab);
  });
  $('#btn-start').addEventListener('click', () => engineAction('start'));
  $('#btn-stop').addEventListener('click', () => engineAction('stop'));
  $('#btn-restart').addEventListener('click', () => engineAction('restart'));

  // OPC: серверы
  $('#btn-scan').addEventListener('click', doScan);
  $('#btn-opc-test').addEventListener('click', testOpc);
  $('#btn-opc-probe').addEventListener('click', probeCurrent);
  $('#btn-opc-save').addEventListener('click', saveOpc);
  $('#opc-policy').addEventListener('change', syncSecurityMode);
  $('#opc-password').addEventListener('input', () => {
    if ($('#opc-password').value !== '') S.clearPassword = false;
    updatePasswordHint();
  });
  $('#btn-clear-password').addEventListener('click', () => {
    const field = $('#opc-password');
    if (field.value !== '') { field.value = ''; updatePasswordHint(); return; }
    if (!S.config.opc.password_set) { toast('Сохранённого пароля нет', 'info', 2000); return; }
    S.clearPassword = true;
    updatePasswordHint();
    toast('Пароль будет удалён после нажатия «Сохранить настройки OPC»', 'info', 3500);
  });
  document.addEventListener('click', (e) => {
    const btn = e.target.closest ? e.target.closest('[data-ep-url]') : null;
    if (!btn) return;
    chooseEndpoint(btn.dataset.epUrl, btn.dataset.epPolicy, btn.dataset.epMode);
  });

  // OPC: теги
  $('#btn-browse-up').addEventListener('click', browseUp);
  $('#btn-browse-refresh').addEventListener('click', refreshBrowse);
  $('#btn-read-values').addEventListener('click', () => {
    const vars = S.browse.items.filter((it) => it.node_class === 'Variable').map((it) => it.node_id);
    if (!vars.length) { toast('В текущем узле нет переменных для чтения', 'info', 2500); return; }
    readTagValues(vars);
  });
  $('#tags-tbody').addEventListener('click', (e) => {
    const add = e.target.closest('[data-add-node]');
    if (add) {
      const it = S.browse.items.find((x) => x.node_id === add.dataset.addNode);
      if (it) addToMap(it);
      return;
    }
    const row = e.target.closest('tr[data-folder]');
    if (row) enterFolder({ node_id: row.dataset.folder, name: row.dataset.folderName });
  });

  // Карта регистров
  bindMapEvents();

  // Порт и slave
  $('#modbus-transport').addEventListener('change', syncTransportFields);
  $('#btn-port-save').addEventListener('click', savePort);
  $('#btn-refresh-ports').addEventListener('click', loadPorts);

  // Монитор
  $('#btn-reg-refresh').addEventListener('click', loadRegisters);
  $('#reg-area').addEventListener('change', loadRegisters);
  $('#reg-start').addEventListener('change', loadRegisters);
  $('#reg-count').addEventListener('change', loadRegisters);

  // Система
  $('#btn-web-save').addEventListener('click', saveWeb);
  $('#btn-general-save').addEventListener('click', saveGeneral);

  setInterval(() => {
    tickUptime();
    if (S.activeTab === 'monitor' && S.status && S.status.state === 'running') loadRegisters();
  }, 1000);
}

async function init() {
  bindEvents();
  try {
    S.meta = await api('/api/meta');
    const d = await api('/api/status');
    S.status = d.engine;
    S.config = d.config;
    S.values = d.values || {};
    S.map = d.map;
    S.draft = clone((d.map && d.map.mappings) || []);
    if (S.meta && d.paths) S.meta.paths = d.paths;
  } catch (e) {
    toast('Не удалось загрузить состояние шлюза: ' + e.message, 'error', 10000);
  }
  fillSystemInfo();
  if (S.config && S.meta) {
    fillOpcForm();
    fillPortForm();
    fillSystemForm();
    fillQualityForm();
  }
  renderMapTable();
  renderHeader();
  loadPorts();
  connectWS();
}

document.addEventListener('DOMContentLoaded', init);
