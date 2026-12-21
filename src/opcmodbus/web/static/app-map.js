/* Карта регистров: таблица, проверка, авторазмещение, импорт/экспорт */

function regCount(m) {
  if (m.datatype === 'string') return Math.max(1, Math.min(125, parseInt(m.length, 10) || 1));
  return COUNTS[m.datatype] || 1;
}

function modbusRef(m) {
  if (m.address === null || m.address === undefined || m.address === '') return '';
  const a = Number(m.address);
  if (!Number.isFinite(a)) return '';
  return String((m.area === 'holding' ? 40001 : 30001) + Math.trunc(a));
}

function mapTitle(m) { return m.name || m.node_id || 'Без имени'; }

const QUALITY_MODES = {
  good_only: 'только Good (Uncertain и Bad → маркер)',
  good_or_uncertain: 'Good и Uncertain (Bad → маркер)',
};

function fillQualityForm() {
  const mode = (S.config && S.config.quality_mode) || 'good_only';
  const sel = $('#quality-mode');
  if (sel) sel.value = mode;
  const hint = $('#quality-saved-hint');
  if (hint) hint.textContent = 'Текущий режим: ' + (QUALITY_MODES[mode] || mode);
}

async function saveQualityMode() {
  const btn = $('#btn-quality-save');
  btn.disabled = true;
  try {
    const r = await api('/api/config', {
      method: 'PUT',
      body: { quality_mode: $('#quality-mode').value },
    });
    S.config = r.config;
    S.status = r.engine;
    fillQualityForm();
    renderHeader();
    toast(r.message, 'ok');
    refreshStatus();
  } catch (e) {
    toast('Ошибка сохранения политики качества: ' + e.message, 'error', 8000);
  } finally {
    btn.disabled = false;
  }
}

function areaSizes() {
  const sl = (S.config && S.config.slave) || {};
  return { holding: Number(sl.holding_size) || 1000, input: Number(sl.input_size) || 1000 };
}

function computeIssues() {
  const sizes = areaSizes();
  const issues = [];
  const active = S.draft.filter((m) => m.enabled);
  for (const m of active) {
    const c = regCount(m);
    const title = mapTitle(m);
    if (!m.node_id || !String(m.node_id).trim()) {
      issues.push({ level: 'error', message: `«${title}»: не заполнен NodeId`, mapping_id: m.id });
    }
    if (m.address === null || m.address === undefined || m.address === '') {
      issues.push({ level: 'warning', message: `«${title}»: адрес не назначен`, mapping_id: m.id });
      continue;
    }
    const addr = Number(m.address);
    const size = sizes[m.area] || 0;
    if (!Number.isInteger(addr) || addr < 0 || addr + c > size) {
      issues.push({
        level: 'error',
        message: `«${title}»: ${c} рег. с адреса ${m.address} выходят за границу области ${m.area} (размер ${size})`,
        mapping_id: m.id,
      });
    }
  }
  for (let i = 0; i < active.length; i++) {
    const a = active[i];
    if (a.address === null || a.address === undefined || a.address === '') continue;
    const aa = Number(a.address);
    if (!Number.isFinite(aa)) continue;
    const ca = regCount(a);
    for (let j = i + 1; j < active.length; j++) {
      const b = active[j];
      if (b.address === null || b.address === undefined || b.address === '' || b.area !== a.area) continue;
      const bb = Number(b.address);
      if (!Number.isFinite(bb)) continue;
      const cb = regCount(b);
      if (aa < bb + cb && bb < aa + ca) {
        issues.push({
          level: 'error',
          message: `Пересечение адресов в ${a.area}: «${mapTitle(a)}» [${aa}..${aa + ca - 1}] и «${mapTitle(b)}» [${bb}..${bb + cb - 1}]`,
          mapping_id: a.id,
        });
        issues.push({
          level: 'error',
          message: `Пересечение адресов в ${a.area}: «${mapTitle(b)}» [${bb}..${bb + cb - 1}] и «${mapTitle(a)}» [${aa}..${aa + ca - 1}]`,
          mapping_id: b.id,
        });
      }
    }
  }
  issues.sort((x, y) => (x.level === y.level ? 0 : x.level === 'error' ? -1 : 1));
  return issues;
}

function computeStats() {
  const sizes = areaSizes();
  const out = {
    holding: { size: sizes.holding, used: 0, tags: 0 },
    input: { size: sizes.input, used: 0, tags: 0 },
  };
  for (const m of S.draft) {
    if (!m.enabled || m.address === null || m.address === undefined || m.address === '') continue;
    const st = out[m.area];
    if (!st) continue;
    const c = regCount(m);
    const addr = Number(m.address);
    if (Number.isInteger(addr) && addr >= 0 && addr + c <= st.size) {
      st.used += c;
      st.tags += 1;
    }
  }
  return out;
}

function renderMapStats() {
  const st = computeStats();
  const box = (title, s) => {
    const pct = Math.min(100, Math.round((s.used / Math.max(1, s.size)) * 100));
    return `<div class="stat-box"><div class="sb-title"><span>${title}</span>
      <span><b>${s.used}</b> / ${s.size} рег. · тегов ${s.tags}</span></div>
      <div class="progress ${s.used > s.size ? 'over' : ''}"><div style="width:${pct}%"></div></div></div>`;
  };
  $('#map-stats').innerHTML = box('Holding Registers (4xxxx, FC 03)', st.holding)
    + box('Input Registers (3xxxx, FC 04)', st.input);
}

function mapRowHtml(m) {
  const isStr = m.datatype === 'string';
  const addrVal = (m.address === null || m.address === undefined) ? '' : esc(m.address);
  return `<tr data-id="${esc(m.id)}" class="${m.enabled ? '' : 'row-off'}">
    <td><input type="checkbox" data-field="enabled" ${m.enabled ? 'checked' : ''} title="Тег активен"></td>
    <td><input type="text" class="md" data-field="name" value="${esc(m.name)}" placeholder="Название"></td>
    <td><input type="text" class="node" data-field="node_id" value="${esc(m.node_id)}" placeholder="ns=2;s=..." spellcheck="false"></td>
    <td><select class="area" data-field="area">${optionsHtml(AREAS, m.area)}</select></td>
    <td><input type="number" class="sm" data-field="address" min="0" max="65535" step="1" value="${addrVal}" placeholder="—" title="Адрес с нуля (0 → 40001 / 30001)"></td>
    <td class="c-ref" data-derived="ref"></td>
    <td><select class="dtype" data-field="datatype">${optionsHtml(DATATYPES, m.datatype)}</select></td>
    <td>${isStr
      ? `<input type="number" class="sm" data-field="length" min="1" max="125" step="1" value="${esc(m.length)}" title="Число регистров для строки">`
      : '<span class="muted">—</span>'}</td>
    <td><select class="order" data-field="word_order">${optionsHtml(ORDERS, m.word_order)}</select></td>
    <td class="c-num" data-derived="regs"></td>
    <td><input type="number" class="sm" data-field="gain" step="any" value="${esc(m.gain)}" title="Инженерное = сырое × Коэфф. + Смещение"></td>
    <td><input type="number" class="sm" data-field="offset" step="any" value="${esc(m.offset)}"></td>
    <td><input type="number" class="sm" data-field="deadband" min="0" step="any" value="${esc(m.deadband)}" title="Не обновлять регистры, пока изменение меньше этой величины (инженерные ед.)"></td>
    <td><input type="text" class="md" data-field="comment" value="${esc(m.comment)}"></td>
    <td data-derived="status" data-uid="${esc(m.id)}"></td>
    <td class="c-act"><button class="btn btn-icon" data-act="dup" title="Дублировать строку">⧉</button>
      <button class="btn btn-icon btn-danger" data-act="del" title="Удалить строку">✕</button></td>
  </tr>`;
}

function renderMapTable() {
  const tb = $('#map-tbody');
  if (!S.draft.length) {
    tb.innerHTML = '<tr><td colspan="16" class="empty">Карта пуста. Добавьте теги на вкладке «Теги» (кнопка «＋ В карту»), нажмите «＋ Добавить тег» или импортируйте CSV.</td></tr>';
  } else {
    tb.innerHTML = S.draft.map(mapRowHtml).join('');
  }
  refreshMapDerived();
}

function refreshMapDerived() {
  const tbody = $('#map-tbody');
  const sizes = areaSizes();
  for (const m of S.draft) {
    const tr = tbody.querySelector(`tr[data-id="${cssEsc(m.id)}"]`);
    if (!tr) continue;
    tr.classList.toggle('row-off', !m.enabled);
    const ref = tr.querySelector('[data-derived="ref"]');
    if (ref) {
      ref.textContent = modbusRef(m) || '—';
      ref.style.color = m.area === 'holding' ? '#93c5fd' : '#5eead4';
    }
    const regs = tr.querySelector('[data-derived="regs"]');
    if (regs) regs.textContent = regCount(m);
  }
  const issues = computeIssues();
  const box = $('#map-issues');
  if (!S.draft.length) {
    box.innerHTML = '';
  } else if (!issues.length) {
    box.innerHTML = '<div class="issues-ok">✓ Карта корректна: конфликтов и незаполненных адресов нет</div>';
  } else {
    box.innerHTML = issues.map((i) => `<div class="issue issue-${i.level}" data-uid="${esc(i.mapping_id || '')}">
      <span>${i.level === 'error' ? '✕' : '!'}</span><span>${esc(i.message)}</span></div>`).join('');
  }
  renderMapStats();
  const errors = issues.filter((i) => i.level === 'error').length;
  const badge = $('#tab-map-badge');
  badge.textContent = errors ? String(errors) : (S.draft.length ? String(S.draft.length) : '');
  badge.classList.toggle('err', errors > 0);
  badge.title = errors ? `Ошибок в карте: ${errors}` : `Тегов в карте: ${S.draft.length}`;
  const dh = $('#map-dirty-hint');
  dh.textContent = S.mapDirty ? '● есть несохранённые изменения' : (S.draft.length ? 'изменения сохранены' : '');
  dh.style.color = S.mapDirty ? '#fbbf24' : '';
  updateAllRowStatuses();
  // размеры областей для подсказки
  if (sizes.holding && sizes.input) {
    const el = $('#map-align');
    if (el) el.title = `Holding: ${sizes.holding} рег., Input: ${sizes.input} рег. (настраиваются на вкладке «Порт и slave»)`;
  }
}

function onMapFieldChange(e) {
  const tbody = $('#map-tbody');
  const el = e.target.closest ? e.target.closest('[data-field]') : null;
  if (!el || !tbody.contains(el)) return;
  const tr = el.closest('tr[data-id]');
  if (!tr) return;
  const m = S.draft.find((x) => x.id === tr.dataset.id);
  if (!m) return;
  const field = el.dataset.field;
  const tag = el.tagName.toLowerCase();
  const type = (el.type || '').toLowerCase();
  let value;
  if (type === 'checkbox') {
    value = el.checked;
  } else if (type === 'number') {
    if (el.value === '') {
      if (field === 'address') value = null;
      else if (field === 'gain') value = 1;
      else if (field === 'offset' || field === 'error_value' || field === 'deadband') value = 0;
      else if (field === 'length') value = 1;
      else value = null;
    } else {
      let n = Number(el.value);
      if (!Number.isFinite(n)) n = 0;
      if (field === 'length') n = Math.max(1, Math.min(125, Math.round(n)));
      if (field === 'address') n = Math.round(n);
      value = n;
    }
  } else {
    value = el.value;
  }
  if (field === 'node_id') value = value.trim();
  m[field] = value;
  S.mapDirty = true;

  if (tag === 'select' && field === 'datatype') {
    // меняется набор полей строки (длина для string)
    renderMapTable();
  } else if (tag === 'select' && field === 'area') {
    // пересечения считаются внутри области — перерисовываем всю таблицу, чтобы не сбить фокус с других полей
    refreshMapDerived();
  } else {
    refreshMapDerived();
  }
}

function onMapRowClick(e) {
  const btn = e.target.closest('[data-act]');
  if (!btn) return;
  const tr = btn.closest('tr[data-id]');
  if (!tr) return;
  const idx = S.draft.findIndex((x) => x.id === tr.dataset.id);
  if (idx < 0) return;
  if (btn.dataset.act === 'del') {
    S.draft.splice(idx, 1);
    S.mapDirty = true;
    renderMapTable();
  } else if (btn.dataset.act === 'dup') {
    const copy = clone(S.draft[idx]);
    copy.id = genId();
    if (copy.name) copy.name += ' (копия)';
    copy.address = null;
    S.draft.splice(idx + 1, 0, copy);
    S.mapDirty = true;
    renderMapTable();
  }
}

function addEmptyMapRow() {
  const m = {
    id: genId(), node_id: '', name: '', enabled: true, area: 'holding', address: null, datatype: 'float',
    word_order: 'ABCD', length: 1, gain: 1, offset: 0, on_error: 'hold_last', error_value: 0, deadband: 0, comment: '',
  };
  S.draft.push(m);
  S.mapDirty = true;
  renderMapTable();
  const tr = $('#map-tbody').querySelector(`tr[data-id="${cssEsc(m.id)}"]`);
  if (tr) {
    tr.scrollIntoView({ behavior: 'smooth', block: 'center' });
    const f = tr.querySelector('[data-field="node_id"]');
    if (f) f.focus({ preventScroll: true });
  }
}

function ensureUniqueDraftIds() {
  const seen = new Set();
  for (const m of S.draft) {
    if (!m.id || seen.has(m.id)) m.id = genId();
    seen.add(m.id);
  }
}

async function saveMap() {
  const errs = computeIssues().filter((i) => i.level === 'error');
  if (errs.length && !confirm(`В карте есть ошибки (${errs.length}). Конфликтующие или выходящие за границы теги не будут работать. Сохранить карту?`)) {
    return;
  }
  const btn = $('#btn-map-save');
  btn.disabled = true;
  try {
    const r = await api('/api/map', { method: 'PUT', body: { mappings: S.draft } });
    S.mapDirty = false;
    S.status = r.engine;
    updateMapFromServer(r.map);
    renderHeader();
    const errCount = (r.map.issues || []).filter((i) => i.level === 'error').length;
    toast(errCount ? `Карта сохранена, но есть ошибки: ${errCount}` : 'Карта регистров сохранена и применена', errCount ? 'info' : 'ok');
    refreshStatus();
  } catch (e) {
    toast('Не удалось сохранить карту: ' + e.message, 'error', 9000);
  } finally {
    btn.disabled = false;
  }
}

function revertMap() {
  S.mapDirty = false;
  S.draft = clone((S.map && S.map.mappings) || []);
  $('#map-import-errors').classList.add('hidden');
  renderMapTable();
  toast('Изменения карты отменены', 'info', 2000);
}

async function autoAllocate(repack) {
  if (repack && !confirm('Перепаковать карту: переназначить адреса ВСЕМ тегам плотно, начиная с адреса 0 (существующие адреса будут изменены)?')) {
    return;
  }
  const btn = repack ? $('#btn-map-repack') : $('#btn-map-auto');
  btn.disabled = true;
  try {
    const align = $('#map-align').checked;
    const r = await api('/api/map/auto', { method: 'POST', body: { repack, align, mappings: S.draft } });
    S.mapDirty = false;
    S.status = r.engine;
    updateMapFromServer(r.map);
    renderHeader();
    const issues = r.map.issues || [];
    const warns = issues.filter((i) => i.level === 'warning').length;
    const errs = issues.filter((i) => i.level === 'error').length;
    if (errs) toast(`Авторазмещение выполнено, но есть ошибки: ${errs} (не хватило места или конфликт)`, 'error', 7000);
    else if (warns) toast(`Авторазмещение выполнено. Без адреса осталось тегов: ${warns}`, 'info', 6000);
    else toast(repack ? 'Карта перепакована и сохранена' : 'Свободные теги размещены и сохранены', 'ok');
    refreshStatus();
  } catch (e) {
    toast('Ошибка авторазмещения: ' + e.message, 'error', 8000);
  } finally {
    btn.disabled = false;
  }
}

async function importMapFile(file) {
  const box = $('#map-import-errors');
  box.classList.add('hidden');
  let text;
  try { text = await file.text(); }
  catch (e) { toast('Не удалось прочитать файл: ' + e.message, 'error'); return; }
  try {
    const r = await api('/api/map/import', { method: 'POST', body: { csv: text } });
    const errs = r.errors || [];
    const mappings = r.mappings || [];
    if (errs.length) {
      box.className = 'banner banner-error';
      box.innerHTML = '<b>Ошибки импорта:</b><ul style="margin:6px 0 0;padding-left:18px">'
        + errs.slice(0, 30).map((e) => `<li>${esc(e)}</li>`).join('') + '</ul>'
        + (errs.length > 30 ? `<div>…и ещё ${errs.length - 30}</div>` : '');
    }
    if (!mappings.length) {
      if (!errs.length) toast('В файле не найдено ни одной записи', 'error');
      return;
    }
    const replace = confirm(`Импортировано записей: ${mappings.length}.\n\nОК — заменить текущую карту,\nОтмена — добавить записи в конец текущей карты.`);
    if (replace) S.draft = clone(mappings);
    else S.draft.push(...clone(mappings));
    ensureUniqueDraftIds();
    S.mapDirty = true;
    renderMapTable();
    toast(`Импортировано записей: ${mappings.length}. Проверьте карту и нажмите «Сохранить карту».`, 'ok', 6000);
  } catch (e) {
    toast('Ошибка импорта: ' + e.message, 'error', 8000);
  }
}

function bindMapEvents() {
  const tbody = $('#map-tbody');
  tbody.addEventListener('input', onMapFieldChange);
  tbody.addEventListener('change', onMapFieldChange);
  tbody.addEventListener('click', onMapRowClick);
  $('#btn-map-save').addEventListener('click', saveMap);
  $('#btn-quality-save').addEventListener('click', saveQualityMode);
  $('#btn-map-revert').addEventListener('click', revertMap);
  $('#btn-map-auto').addEventListener('click', () => autoAllocate(false));
  $('#btn-map-repack').addEventListener('click', () => autoAllocate(true));
  $('#btn-map-add').addEventListener('click', addEmptyMapRow);
  $('#btn-map-import').addEventListener('click', () => $('#map-import-file').click());
  $('#map-import-file').addEventListener('change', async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (file) await importMapFile(file);
  });
  $('#map-issues').addEventListener('click', (e) => {
    const issue = e.target.closest('.issue[data-uid]');
    if (!issue || !issue.dataset.uid) return;
    const tr = $('#map-tbody').querySelector(`tr[data-id="${cssEsc(issue.dataset.uid)}"]`);
    if (!tr) return;
    tr.scrollIntoView({ behavior: 'smooth', block: 'center' });
    tr.classList.remove('flash');
    void tr.offsetWidth;
    tr.classList.add('flash');
  });
}
