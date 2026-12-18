/* OPC UA: поиск серверов, параметры подключения, дерево узлов (вкладки «Серверы», «Теги») */

// ------------------------------------------------------------------ форма OPC

function policyLabel(p) { return p === 'None' ? 'None (без защиты)' : p; }
function modeLabel(m) {
  if (m === 'None') return 'None (без защиты)';
  if (m === 'Sign') return 'Sign (подпись)';
  return 'SignAndEncrypt (подпись + шифрование)';
}

function updatePasswordHint() {
  const hint = $('#opc-password-hint');
  if (!S.config || !S.config.opc) { hint.textContent = ''; return; }
  if (S.clearPassword) hint.textContent = 'Сохранённый пароль будет удалён при сохранении';
  else if (S.config.opc.password_set) hint.textContent = 'Пароль сохранён (зашифрован). Оставьте поле пустым, чтобы не менять.';
  else hint.textContent = 'Пароль не задан';
}

function syncSecurityMode() {
  const policy = $('#opc-policy').value;
  const modeSel = $('#opc-mode');
  for (const opt of Array.from(modeSel.options)) {
    opt.disabled = (policy === 'None' && opt.value !== 'None') || (policy !== 'None' && opt.value === 'None');
  }
  if (policy === 'None') modeSel.value = 'None';
  else if (modeSel.value === 'None' || !modeSel.value) modeSel.value = 'SignAndEncrypt';
}

function fillOpcForm() {
  const o = S.config.opc;
  $('#opc-endpoint').value = o.endpoint || '';
  fillSelect($('#opc-policy'), S.meta.security_policies.map((p) => [p, policyLabel(p)]), o.security_policy);
  fillSelect($('#opc-mode'), S.meta.security_modes.map((m) => [m, modeLabel(m)]), o.security_mode);
  $('#opc-username').value = o.username || '';
  $('#opc-password').value = '';
  S.clearPassword = false;
  $('#opc-timeout').value = o.timeout;
  $('#opc-pub').value = o.publishing_interval;
  $('#opc-samp').value = o.sampling_interval;
  $('#opc-queue').value = o.queue_size;
  updatePasswordHint();
  syncSecurityMode();
  $('#opc-saved-hint').textContent = 'сохранено: ' + (o.endpoint || '—');
  $('#opc-test-result').innerHTML = '';
  $('#opc-probe-result').innerHTML = '';
}

function collectOpcForm() {
  const payload = {
    endpoint: $('#opc-endpoint').value.trim(),
    security_policy: $('#opc-policy').value,
    security_mode: $('#opc-mode').value,
    username: $('#opc-username').value.trim(),
    timeout: numVal('#opc-timeout', 10),
    publishing_interval: Math.round(numVal('#opc-pub', 250)),
    sampling_interval: Math.round(numVal('#opc-samp', 250)),
    queue_size: Math.round(numVal('#opc-queue', 10)),
  };
  const pw = $('#opc-password').value;
  if (pw !== '') payload.password = pw;
  else if (S.clearPassword) payload.password = '';
  return payload;
}

/** Настройки подключения из формы для разовых операций (browse/read/test). null — использовать сохранённые. */
function connFromForm() {
  const endpoint = $('#opc-endpoint').value.trim();
  if (!endpoint) return null;
  const c = {
    endpoint,
    security_policy: $('#opc-policy').value,
    security_mode: $('#opc-mode').value,
    username: $('#opc-username').value.trim(),
    timeout: numVal('#opc-timeout', 10),
  };
  const pw = $('#opc-password').value;
  if (pw !== '') c.password = pw;
  else if (S.clearPassword) c.password = '';
  return c;
}

async function saveOpc() {
  const payload = collectOpcForm();
  if (!payload.endpoint) { toast('Укажите адрес OPC UA сервера', 'error'); return; }
  try {
    const r = await api('/api/config', { method: 'PUT', body: { opc: payload } });
    S.config = r.config;
    S.status = r.engine;
    fillOpcForm();
    renderHeader();
    toast(r.message, 'ok');
    refreshStatus();
  } catch (e) {
    toast('Ошибка сохранения: ' + e.message, 'error', 8000);
  }
}

async function testOpc() {
  const box = $('#opc-test-result');
  const endpoint = $('#opc-endpoint').value.trim();
  if (!endpoint) { toast('Укажите адрес OPC UA сервера', 'error'); return; }
  const btn = $('#btn-opc-test');
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Проверка…';
  box.innerHTML = '';
  try {
    const r = await api('/api/opc/test', { method: 'POST', body: collectOpcForm() });
    const info = r.info || {};
    const rootCount = (r.root || []).length;
    box.innerHTML = `<div class="result-box result-ok"><b>✓ Подключение успешно</b><ul>
      <li>Сервер: <span class="mono">${esc(info.endpoint || endpoint)}</span></li>
      <li>Состояние сервера: ${esc(info.server_status ?? '—')}${info.server_time ? ' · время сервера: ' + esc(info.server_time) : ''}</li>
      <li>Пространства имён: <span class="mono">${esc((info.namespaces || []).join(', ') || '—')}</span></li>
      <li>Корневых узлов в Objects: ${rootCount}</li></ul></div>`;
    toast('Подключение успешно', 'ok', 2500);
  } catch (e) {
    box.innerHTML = `<div class="result-box result-err"><b>✕ Не удалось подключиться</b><div>${esc(e.message)}</div></div>`;
    toast('Ошибка подключения', 'error', 3000);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

// ------------------------------------------------------------------ endpoints

function renderEndpointsTable(endpoints) {
  if (!endpoints || !endpoints.length) return '<div class="muted">endpoint\'ы не возвращены</div>';
  return '<table class="srv-ep-table"><tbody>' + endpoints.map((ep) => `<tr>
    <td class="url">${esc(ep.url)}</td>
    <td><span class="badge ${ep.security_policy === 'None' ? 'badge-muted' : 'badge-info'}">${esc(ep.security_policy)} / ${esc(ep.security_mode)}</span></td>
    <td class="muted">${esc((ep.user_tokens || []).join(', '))}</td>
    <td><button class="btn btn-small" data-ep-url="${esc(ep.url)}" data-ep-policy="${esc(ep.security_policy)}" data-ep-mode="${esc(ep.security_mode)}">Выбрать</button></td>
  </tr>`).join('') + '</tbody></table>';
}

function chooseEndpoint(url, policy, mode) {
  $('#opc-endpoint').value = url;
  if (S.meta.security_policies.includes(policy)) $('#opc-policy').value = policy;
  else $('#opc-policy').value = 'None';
  policy = $('#opc-policy').value;
  syncSecurityMode();
  if (S.meta.security_modes.includes(mode)) {
    const compatible = !((policy === 'None' && mode !== 'None') || (policy !== 'None' && mode === 'None'));
    $('#opc-mode').value = compatible ? mode : (policy === 'None' ? 'None' : 'SignAndEncrypt');
  }
  $('#opc-password-hint').textContent = '';
  updatePasswordHint();
  toast('Endpoint выбран. Нажмите «Проверить подключение», затем «Сохранить настройки OPC».', 'ok', 4000);
  const el = $('#opc-endpoint');
  el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  try { el.focus({ preventScroll: true }); } catch (_) { el.focus(); }
}

async function probeCurrent() {
  const box = $('#opc-probe-result');
  const endpoint = $('#opc-endpoint').value.trim();
  if (!endpoint) { toast('Укажите адрес OPC UA сервера', 'error'); return; }
  const btn = $('#btn-opc-probe');
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Запрос…';
  try {
    const r = await api('/api/discovery/probe', { method: 'POST', body: { target: endpoint, timeout: 3 } });
    const srv = r.server || {};
    box.innerHTML = `<div class="result-box result-ok">
      <b>Сервер: ${esc(srv.application_name || '—')}</b>
      <div class="muted mono">${esc(srv.application_uri || '')}</div>
      ${renderEndpointsTable(srv.endpoints || [])}</div>`;
  } catch (e) {
    box.innerHTML = `<div class="result-box result-err">${esc(e.message)}</div>`;
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

// ------------------------------------------------------------------ сканирование сети

async function doScan() {
  const target = $('#scan-target').value.trim();
  if (!target) { toast('Укажите адрес, хост или подсеть', 'error'); return; }
  const btn = $('#btn-scan');
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Поиск…';
  const box = $('#scan-results');
  box.innerHTML = '<div class="discovery-summary">Сканирование… Это может занять несколько секунд.</div>';
  try {
    const portRaw = $('#scan-port').value.trim();
    const port = portRaw ? Number(portRaw) : null;
    const timeout = numVal('#scan-timeout', 1.5);
    const res = await api('/api/discovery/scan', { method: 'POST', body: { target, port, timeout } });
    renderScanResults(res);
  } catch (e) {
    box.innerHTML = `<div class="result-box result-err">${esc(e.message)}</div>`;
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

function renderScanResults(res) {
  const box = $('#scan-results');
  const found = res.found || [];
  let html = `<div class="discovery-summary">Просканировано хостов: <b>${res.scanned ?? 0}</b> · найдено серверов: <b>${found.length}</b></div>`;
  if (!found.length) {
    html += '<div class="result-box result-err">OPC UA серверы не найдены. Проверьте адрес/подсеть, порт и брандмауэр.</div>';
  }
  found.forEach((srv) => {
    html += `<div class="srv-card">
      <div class="srv-head"><span class="srv-name">${esc(srv.application_name || srv.discovery_url || 'Без имени')}</span>
      <span class="srv-uri">${esc(srv.application_uri || '')}</span></div>
      ${renderEndpointsTable(srv.endpoints || [])}</div>`;
  });
  if ((res.errors || []).length) {
    html += `<details><summary class="muted" style="cursor:pointer;margin-top:8px">Ошибки (${res.errors.length})</summary>
      <ul class="err-list">${res.errors.map((e) => `<li>${esc(e)}</li>`).join('')}</ul></details>`;
  }
  box.innerHTML = html;
}

// ------------------------------------------------------------------ дерево узлов

function setTagsStatus(text, isErr) {
  const el = $('#tags-status');
  if (!text) { el.classList.add('hidden'); el.textContent = ''; return; }
  el.classList.remove('hidden');
  el.textContent = text;
  el.style.color = isErr ? '#fca5a5' : '';
}

function currentBrowseStack() { return S.browse.stack[S.browse.stack.length - 1]; }

async function loadBrowse(nodeId) {
  const B = S.browse;
  B.loading = true;
  B.items = [];
  B.values = {};
  renderTags();
  setTagsStatus('Загрузка списка узлов…');
  try {
    const r = await api('/api/opc/browse', { method: 'POST', body: { node_id: nodeId, connection: connFromForm() } });
    B.items = r.items || [];
    B.loading = false;
    renderTags();
    setTagsStatus('');
    const vars = B.items.filter((it) => it.node_class === 'Variable').slice(0, 200).map((it) => it.node_id);
    if (vars.length) readTagValues(vars);
  } catch (e) {
    B.items = [];
    B.loading = false;
    renderTags();
    setTagsStatus('Не удалось получить список узлов: ' + e.message, true);
  }
}

async function refreshBrowse() { await loadBrowse(currentBrowseStack().node_id); }

async function enterFolder(item) {
  if (S.browse.loading) return;
  S.browse.stack.push({ node_id: item.node_id, name: item.name || item.display_name || item.node_id });
  await loadBrowse(item.node_id);
}

async function browseUp() {
  if (S.browse.loading || S.browse.stack.length <= 1) return;
  S.browse.stack.pop();
  await loadBrowse(currentBrowseStack().node_id);
}

async function readTagValues(nodeIds) {
  if (!nodeIds || !nodeIds.length) return;
  try {
    const r = await api('/api/opc/read', { method: 'POST', body: { node_ids: nodeIds, connection: connFromForm() } });
    Object.assign(S.browse.values, r.values || {});
    renderTags();
  } catch (e) {
    setTagsStatus('Не удалось прочитать значения: ' + e.message, true);
  }
}

function renderTags() {
  const B = S.browse;
  $('#tags-path').textContent = B.stack.map((s) => s.name).join(' / ');
  $('#btn-browse-up').disabled = B.stack.length <= 1 || B.loading;
  const tb = $('#tags-tbody');
  if (B.loading) {
    tb.innerHTML = '<tr><td colspan="7" class="empty">Загрузка…</td></tr>';
    return;
  }
  if (!B.items.length) {
    tb.innerHTML = '<tr><td colspan="7" class="empty">Узел пуст или список ещё не загружен. Нажмите «⟳ Обновить».</td></tr>';
    return;
  }
  tb.innerHTML = B.items.map((it) => {
    if (it.expandable) {
      return `<tr class="folder-row" data-folder="${esc(it.node_id)}" data-folder-name="${esc(it.name || it.display_name || '')}">
        <td class="folder-name">📁 ${esc(it.display_name || it.name)}</td>
        <td class="mono">${esc(it.node_id)}</td>
        <td>${esc(it.node_class)}</td><td>—</td><td>—</td><td>—</td><td></td></tr>`;
    }
    const isVar = it.node_class === 'Variable';
    const v = B.values[it.node_id];
    let valHtml = '—';
    if (v) {
      valHtml = v.error ? `<span class="badge badge-err" title="${esc(v.error)}">ошибка</span>`
                         : `<span class="mono">${esc(fmtValue(v.value))}</span>`;
    } else if (isVar) valHtml = '<span class="muted">…</span>';
    let qual = '—';
    if (v && !v.error) qual = `<span class="badge ${v.good ? 'badge-ok' : 'badge-err'}">${esc(v.status || (v.good ? 'Good' : 'Bad'))}</span>`;
    const addBtn = isVar ? `<button class="btn btn-small" data-add-node="${esc(it.node_id)}">＋ В карту</button>` : '';
    const rw = it.writable ? ' <span class="badge badge-muted" title="Узел доступен на запись на сервере (шлюз только читает)">R/W</span>' : '';
    return `<tr data-node="${esc(it.node_id)}">
      <td>${isVar ? '●' : '•'} ${esc(it.display_name || it.name)}${rw}</td>
      <td class="mono">${esc(it.node_id)}</td>
      <td>${esc(it.opc_type || '—')}</td>
      <td>${it.suggested ? `<span class="badge badge-info">${esc(it.suggested)}</span>` : '<span class="muted">—</span>'}</td>
      <td>${valHtml}</td>
      <td>${qual}</td>
      <td>${addBtn}</td></tr>`;
  }).join('');
}

function addToMap(item) {
  const nodeId = item.node_id;
  if (S.draft.some((m) => m.node_id === nodeId)) {
    toast('Этот узел уже есть в карте регистров', 'info', 2500);
    return;
  }
  const m = {
    id: genId(), node_id: nodeId, name: item.display_name || item.name || nodeId, enabled: true,
    area: 'holding', address: null, datatype: (item.suggested && COUNTS[item.suggested] !== undefined) || item.suggested === 'string' ? item.suggested : 'float',
    word_order: 'ABCD', length: 1, gain: 1, offset: 0, on_error: 'hold_last', error_value: 0, deadband: 0, comment: '',
  };
  S.draft.push(m);
  S.mapDirty = true;
  renderMapTable();
  toast(`«${m.name}» добавлен в карту регистров. Назначьте адрес на вкладке «Карта регистров» или нажмите «Авторазмещение».`, 'ok', 5500);
}
