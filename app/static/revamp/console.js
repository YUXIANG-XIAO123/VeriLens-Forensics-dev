/* API 控制台（/console）交互：ES5（var/function）、无构建、无外链库，不拼 HTML 字符串
   （一切节点用 createElement + textContent 构造）。明文只活在 JS 内存变量 secretOnce 里，
   不落任何存储。金额与额度以后端返回为准（后端算 est_cost），前端只做格式化。 */
(function () {
'use strict';
var D = document, W = window;
var API = '/api/console/keys';

function q(sel, root) { return Array.prototype.slice.call((root || D).querySelectorAll(sel)); }
function id(x) { return D.getElementById(x); }
function on(t, ev, fn, cap) { if (t && t.addEventListener) { t.addEventListener(ev, fn, !!cap); } }
function txt(el, s) { if (el) { el.textContent = s; } }
function flag(el, name, val) { if (el) { el.classList.toggle(name, !!val); } }
function attr(el, name, val) {
  if (!el) { return; }
  if (val === null) { el.removeAttribute(name); } else { el.setAttribute(name, val); }
}
function el(tag, cls, text) {
  var node = D.createElement(tag);
  if (cls) { node.className = cls; }
  if (text !== undefined && text !== null) { node.textContent = text; }
  return node;
}
function closest(node, tagName, clsName) {
  var want = String(tagName || '').toUpperCase();
  while (node && node !== D) {
    if (node.nodeType === 1 && node.tagName === want) {
      if (!clsName || (' ' + node.className + ' ').indexOf(' ' + clsName + ' ') >= 0) { return node; }
    }
    node = node.parentNode;
  }
  return null;
}
function safe(name, fn) {
  try { fn(); } catch (err) {
    if (W.console && W.console.warn) { W.console.warn('[console] ' + name, err); }
  }
}

/* 文案（与接口/页面契约逐字一致） */
var MSG = {
  plan: '请先选择套餐。',
  nameEmpty: '请填写密钥名称（1–32 个字符）。',
  dupName: '已有同名的启用密钥，换个名称，或先撤销旧的。',
  tooMany: '启用中的密钥最多 10 把；请先撤销不用的再创建。',
  corrupt: '密钥存储读取失败：文件损坏或不可读。原文件没有被改动，请联系维护者检查；在此之前无法创建、撤销或删除密钥。',
  stored: '已收起明文：明文不会再显示，服务端只保存哈希。',
  copied: '已复制',
  copyFail: '复制失败，请手动选中文本复制',
  revoked: '已撤销：这把密钥立即失效，后续调用返回 401。',
  deleted: '已删除：这条记录与它的当月用量已移除，不可恢复。',
  never: '从未使用',
  expDoneHead: '已导出：',
  expDoneTail: ' 把密钥（示意数据，非账单）。',
  expTitle: '导出当前列表与本月用量（示意，非账单）',
  expEmpty: '还没有可导出的密钥',
  expCorrupt: '密钥存储不可用，暂时不能导出'
};

/* ── 复制：Clipboard API 优先，失败退回 textarea + execCommand ── */
function copyText(text) {
  return new Promise(function (resolve, reject) {
    function legacy() {
      var area = D.createElement('textarea'), ok = false;
      try {
        area.value = text;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.top = '-2000px';
        area.style.opacity = '0';
        D.body.appendChild(area);
        area.select();
        area.setSelectionRange(0, text.length);
        ok = D.execCommand('copy');
      } catch (err) { ok = false; } finally {
        if (area.parentNode) { area.parentNode.removeChild(area); }
      }
      if (ok) { resolve(); } else { reject(new Error('execCommand rejected')); }
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(resolve, legacy);
      return;
    }
    legacy();
  });
}
function flash(btn, label, cls, restore) {
  if (!btn) { return; }
  if (btn.__t) { clearTimeout(btn.__t); }
  btn.textContent = label;
  btn.classList.remove('is-copied', 'is-failed');
  if (cls) { btn.classList.add(cls); }
  btn.__t = setTimeout(function () {
    btn.textContent = restore || '复制';
    btn.classList.remove('is-copied', 'is-failed');
    btn.__t = null;
  }, 1500);
}
function runCopy(btn, text, restore) {
  copyText(text).then(function () {
    flash(btn, MSG.copied, 'is-copied', restore);
  }, function () {
    flash(btn, MSG.copyFail, 'is-failed', restore);
  });
}

/* ── 数字格式（千分位 / 固定两位小数；金额只格式化，不重算） ── */
function fmtInt(v) {
  var n = Number(v);
  if (!isFinite(n)) { n = 0; }
  n = Math.round(n);
  var neg = n < 0;
  var s = String(Math.abs(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return (neg ? '-' : '') + s;
}
function fmtMoney2(v) {
  var n = Number(v);
  if (!isFinite(n)) { n = 0; }
  var neg = n < 0;
  var fixed = Math.abs(n).toFixed(2);
  var parts = String(fixed).split('.');
  var head = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  var tail = parts[1] || '00';
  return (neg ? '-¥' : '¥') + head + '.' + tail;
}

/* ── 接口 ── */
function toResult(res) {
  return res.json().catch(function () { return {}; }).then(function (body) {
    return { status: res.status, ok: !!res.ok, body: body || {} };
  });
}
function apiGet(url) {
  return fetch(url, {
    credentials: 'same-origin',
    headers: { 'Accept': 'application/json' }
  }).then(toResult);
}
function apiPost(url, data) {
  var init = {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Accept': 'application/json' }
  };
  if (data !== undefined && data !== null) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(data);
  }
  return fetch(url, init).then(toResult);
}
function apiDelete(url) {
  return fetch(url, {
    method: 'DELETE',
    credentials: 'same-origin',
    headers: { 'Accept': 'application/json' }
  }).then(toResult);
}
function msgOf(res, fallback) {
  var m = res && res.body && res.body.message;
  if (m) { return String(m); }
  return fallback || '服务暂时不可用';
}
/* 后端 message 自带句号（如「密钥不存在（可能已被删除）。」），模板里再补一个句号
   就会变成「。。」。统一先剥掉尾部的句读/空白，再由模板补上唯一的「。」。 */
function stripEnd(s) {
  return String(s === null || s === undefined ? '' : s).replace(/[。.！!；;，,、\s]+$/, '');
}
function failText(prefix, res, tail) {
  var reason = stripEnd(msgOf(res, '服务暂时不可用')) || '服务暂时不可用';
  return prefix + reason + '。' + tail;
}
/* 失败提示两路同时给：可见的 #actionMsg（视力用户）+ #actionLive（aria-live 播报）。
   成功后由 clearActionError()（及 refreshAll）清掉可见的那行，播报不丢。 */
function showActionError(text) {
  txt(id('actionMsg'), text);
  txt(id('actionLive'), text);
}
function clearActionError() {
  txt(id('actionMsg'), '');
}

/* ── 状态 ──
   pendingId / busyId 是撤销的二态确认与在途 id；delPendingId / delBusyId 是删除的 ——
   两组分开，避免「正在撤销 A」时把 B 行的删除确认态冲掉。 */
var state = {
  keys: [], period: '', summary: null,
  pendingId: null, busyId: null,
  delPendingId: null, delBusyId: null,
  corrupt: false, loaded: false
};
var secretOnce = null;
var planHintDefault = '';

/* ── 1. 示例里的 __BASE__ → 当前站点 origin ── */
function initBase() {
  var origin = (W.location && W.location.origin) || '';
  var codes = q('.code__pre code');
  for (var i = 0; i < codes.length; i++) {
    var text = codes[i].textContent || '';
    if (text.indexOf('__BASE__') >= 0) { codes[i].textContent = text.split('__BASE__').join(origin); }
  }
}

/* ── 2. 复制按钮（代码块） ── */
function initCopy() {
  on(D, 'click', function (ev) {
    var btn = closest(ev.target, 'button');
    if (!btn) { return; }
    if (!btn.hasAttribute('data-copy-code') && (' ' + btn.className + ' ').indexOf(' code__copy ') < 0) { return; }
    var block = closest(btn, 'div', 'code-block');
    if (!block) { return; }
    var pre = block.querySelector('.code__pre');
    if (!pre || !pre.textContent) { return; }
    runCopy(btn, pre.textContent, '复制');
  });
}

/* ── 3. 套餐 hint ── */
function hintOf(sel) {
  var opt = sel && sel.options ? sel.options[sel.selectedIndex] : null;
  return (opt && opt.getAttribute('data-hint')) || '';
}
function initPlanHint() {
  var sel = id('keyPlan'), hint = id('planHint');
  if (!sel || !hint) { return; }
  planHintDefault = hint.textContent || '';
  on(sel, 'change', function () { txt(hint, hintOf(sel) || planHintDefault); });
}

/* ── 4. 创建密钥 ── */
function fieldError(field, errId, message) {
  var box = id(errId);
  txt(box, message);
  if (field) {
    flag(field, 'is-invalid', true);
    attr(field, 'aria-invalid', 'true');
  }
}
function clearCreateErrors() {
  var pairs = [['keyName', 'errName'], ['keyNote', 'errNote'], ['keyPlan', 'errPlan']];
  for (var i = 0; i < pairs.length; i++) {
    var field = id(pairs[i][0]), box = id(pairs[i][1]);
    txt(box, '');
    if (field) { flag(field, 'is-invalid', false); attr(field, 'aria-invalid', null); }
  }
  txt(id('createAlert'), '');
}
function nameTooLong(n) { return '名称最多 32 个字符，现在是 ' + n + ' 个。'; }
function noteTooLong(n) { return '用途最多 60 个字符，现在是 ' + n + ' 个。'; }

function showOnce(data) {
  var item = data.item || {};
  secretOnce = data.key;
  txt(id('onceMeta'), '名称：' + (item.name || '') + ' ｜ 套餐：' + (item.plan_name || '') +
    ' ｜ 前缀：' + (item.prefix || '') + '…');
  txt(id('onceSecret'), secretOnce);
  txt(id('onceMsg'), '');
  var copyBtn = id('onceCopy');
  if (copyBtn) { copyBtn.disabled = false; copyBtn.textContent = '复制密钥'; }
  var panel = id('oncePanel');
  if (panel) { panel.hidden = false; }
  var title = id('onceTitle');
  if (title && title.focus) { title.focus(); }
}
function closeOnce() {
  secretOnce = null;
  txt(id('onceSecret'), '');
  txt(id('onceMsg'), '');
  var panel = id('oncePanel');
  if (panel) { panel.hidden = true; }
  var copyBtn = id('onceCopy');
  if (copyBtn) { copyBtn.textContent = '复制密钥'; copyBtn.disabled = false; }
  txt(id('actionLive'), MSG.stored);
}
function resetForm() {
  var name = id('keyName'), note = id('keyNote'), plan = id('keyPlan');
  if (name) { name.value = ''; }
  if (note) { note.value = ''; }
  if (plan) { plan.selectedIndex = 0; }
  txt(id('planHint'), planHintDefault);
}
function createFailText(res) {
  return failText('创建失败：', res, '密钥没有生成，请重试。');
}
function handleCreateFail(res) {
  var message = String((res && res.body && res.body.message) || '');
  if (res && res.status === 503) { setCorrupt(); txt(id('createAlert'), MSG.corrupt); return; }
  if (res && res.status === 409 && message.indexOf('同名') >= 0) {
    fieldError(id('keyName'), 'errName', MSG.dupName);
    var nameEl = id('keyName');
    if (nameEl && nameEl.focus) { nameEl.focus(); }
    return;
  }
  if (res && res.status === 409 && message.indexOf('10 把') >= 0) {
    txt(id('createAlert'), MSG.tooMany);
    return;
  }
  txt(id('createAlert'), createFailText(res));
}
function submitCreate(ev) {
  if (ev && ev.preventDefault) { ev.preventDefault(); }
  if (state.corrupt) { return; }
  clearCreateErrors();

  var nameEl = id('keyName'), noteEl = id('keyNote'), planEl = id('keyPlan'), btn = id('createSubmit');
  var name = String((nameEl && nameEl.value) || '').replace(/^\s+|\s+$/g, '');
  var note = String((noteEl && noteEl.value) || '').replace(/^\s+|\s+$/g, '');
  var plan = (planEl && planEl.value) || '';

  var bad = null;
  if (!name) { fieldError(nameEl, 'errName', MSG.nameEmpty); bad = nameEl; }
  else if (name.length > 32) { fieldError(nameEl, 'errName', nameTooLong(name.length)); bad = nameEl; }
  if (!bad && note.length > 60) { fieldError(noteEl, 'errNote', noteTooLong(note.length)); bad = noteEl; }
  if (!bad && !plan) { fieldError(planEl, 'errPlan', MSG.plan); bad = planEl; }
  if (bad) { if (bad.focus) { bad.focus(); } return; }

  if (btn) { btn.disabled = true; btn.textContent = '创建中…'; }
  apiPost(API, { name: name, note: note, plan: plan }).then(function (res) {
    if (btn) { btn.disabled = false; btn.textContent = '创建密钥'; }
    if (res.status === 201 && res.body && res.body.success) {
      var data = res.body.data || {};
      if (!data.key) {
        txt(id('createAlert'), '创建失败：返回内容异常。请到列表确认是否已生成，不要重复提交。');
        return;
      }
      secretOnce = data.key;
      showOnce(data);
      resetForm();
      refreshAll();
      return;
    }
    handleCreateFail(res);
  }, function () {
    if (btn) { btn.disabled = false; btn.textContent = '创建密钥'; }
    txt(id('createAlert'), '创建失败：服务暂时不可用。密钥没有生成，请重试。');
  });
}
function initCreate() {
  var form = id('createForm');
  if (form) { on(form, 'submit', submitCreate); }
  on(id('onceCopy'), 'click', function () {
    if (!secretOnce) { return; }
    var btn = id('onceCopy');
    txt(id('onceMsg'), '');
    copyText(secretOnce).then(function () {
      flash(btn, MSG.copied, 'is-copied', '复制密钥');
    }, function () {
      txt(id('onceMsg'), MSG.copyFail);
      flash(btn, '复制失败', 'is-failed', '复制密钥');
    });
  });
  on(id('onceClose'), 'click', function () { safe('closeOnce', closeOnce); });
}

/* ── 5. 列表、撤销与删除（二态确认） ── */
function cell(cls, label) {
  var td = el('td', cls);
  td.setAttribute('data-label', label);
  return td;
}
function deleteButtons(item, wrap) {
  var busy = state.delBusyId === item.id;
  if (state.delPendingId === item.id) {
    var ok = el('button', 'btn-ghost is-danger', busy ? '删除中…' : '确认删除');
    ok.type = 'button';
    ok.setAttribute('data-act', 'del-confirm');
    ok.setAttribute('data-id', item.id);
    ok.disabled = busy;
    var cancel = el('button', 'btn-ghost', '取消');
    cancel.type = 'button';
    cancel.setAttribute('data-act', 'del-cancel');
    cancel.setAttribute('data-id', item.id);
    cancel.disabled = busy;
    wrap.appendChild(ok);
    wrap.appendChild(cancel);
    return wrap;
  }
  var ask = el('button', 'btn-ghost', '删除');
  ask.type = 'button';
  ask.setAttribute('data-act', 'del-ask');
  ask.setAttribute('data-id', item.id);
  ask.setAttribute('aria-label', '删除已撤销的密钥记录 ' + (item.name || ''));
  wrap.appendChild(ask);
  return wrap;
}
function actionButtons(item) {
  var wrap = el('div', 'rowacts');
  if (item.state !== 'active') { return deleteButtons(item, wrap); }
  var busy = state.busyId === item.id;
  if (state.pendingId === item.id) {
    var ok = el('button', 'btn-ghost is-danger', busy ? '撤销中…' : '确认撤销');
    ok.type = 'button';
    ok.setAttribute('data-act', 'confirm');
    ok.setAttribute('data-id', item.id);
    ok.disabled = busy;
    var cancel = el('button', 'btn-ghost', '取消');
    cancel.type = 'button';
    cancel.setAttribute('data-act', 'cancel');
    cancel.setAttribute('data-id', item.id);
    cancel.disabled = busy;
    wrap.appendChild(ok);
    wrap.appendChild(cancel);
    return wrap;
  }
  var ask = el('button', 'btn-ghost', '撤销');
  ask.type = 'button';
  ask.setAttribute('data-act', 'ask');
  ask.setAttribute('data-id', item.id);
  wrap.appendChild(ask);
  return wrap;
}
function rowOf(item) {
  var tr = el('tr');
  if (item.state === 'revoked') { tr.className = 'is-revoked'; }

  var c1 = cell('c1', '名称');
  var name = el('span', 'key__name', item.name || '');
  name.setAttribute('title', item.name || '');
  c1.appendChild(name);
  if (item.note) {
    var note = el('span', 'key__note', item.note);
    note.setAttribute('title', item.note);
    c1.appendChild(note);
  }
  tr.appendChild(c1);

  var c2 = cell('c2', '密钥');
  var code = el('code', '', (item.prefix || '') + '…');
  code.setAttribute('title', '只显示前 8 位');
  c2.appendChild(code);
  tr.appendChild(c2);

  var c3 = cell('c3', '套餐');
  c3.appendChild(el('span', 'tag', item.plan_name || ''));
  tr.appendChild(c3);

  var c4 = cell('c4', '本月用量');
  var used = Number(item.used) || 0;
  var quota = Number(item.quota) || 0;
  var hard = Number(item.hard_cap) || quota;
  var usageText;
  if (item.quota_kind === 'guardrail') {
    usageText = fmtInt(used) + ' / ' + fmtInt(quota) + '（演示护栏）';
  } else if (item.overage_allowed && used > quota) {
    usageText = fmtInt(used) + ' / ' + fmtInt(quota) + '（超出 ' + fmtInt(used - quota) + '）';
  } else {
    usageText = fmtInt(used) + ' / ' + fmtInt(quota);
  }
  c4.appendChild(el('span', 'usage', usageText));
  var bar = el('div', 'bar');
  bar.setAttribute('role', 'progressbar');
  bar.setAttribute('aria-valuemin', '0');
  bar.setAttribute('aria-valuemax', String(quota));
  bar.setAttribute('aria-valuenow', String(Math.min(used, quota)));
  bar.setAttribute('aria-label', (item.name || '密钥') + ' 本月用量');
  var pct = quota > 0 ? Math.round((Math.min(used, quota) / quota) * 100) : 0;
  var fill = el('span', 'bar__fill');
  fill.style.width = pct + '%';
  bar.appendChild(fill);
  if (used >= hard) { flag(bar, 'is-full', true); }
  c4.appendChild(bar);
  if (used >= hard) { c4.appendChild(el('span', 'usage__full', '已到上限')); }
  tr.appendChild(c4);

  var c5 = cell('c5', '状态');
  var active = item.state === 'active';
  var line = el('span', 'state');
  line.appendChild(el('span', 'dot ' + (active ? 'dot--on' : 'dot--off')));
  line.appendChild(D.createTextNode(active ? '启用' : '已撤销'));
  c5.appendChild(line);
  if (!active && item.revoked_at) {
    c5.appendChild(el('span', 'state__at', String(item.revoked_at).slice(0, 16)));
  }
  tr.appendChild(c5);

  var c6 = cell('c6', '最近使用');
  c6.appendChild(el('span', 'usage', item.last_used_at ? String(item.last_used_at).slice(0, 16) : MSG.never));
  tr.appendChild(c6);

  var c7 = cell('c7', '操作');
  c7.appendChild(actionButtons(item));
  tr.appendChild(c7);

  return tr;
}
function renderList() {
  var body = id('keysBody');
  if (!body) { return; }
  while (body.firstChild) { body.removeChild(body.firstChild); }
  var keys = state.keys || [];
  for (var i = 0; i < keys.length; i++) { body.appendChild(rowOf(keys[i])); }

  var wrap = id('keysWrap'), empty = id('keysEmpty'), count = id('keysCount');
  if (wrap) { wrap.hidden = keys.length === 0; }
  if (empty) { empty.hidden = keys.length !== 0; }
  if (count) {
    var activeCount = 0;
    for (var j = 0; j < keys.length; j++) { if (keys[j].state === 'active') { activeCount++; } }
    txt(count, keys.length
      ? ('共 ' + fmtInt(keys.length) + ' 把 · 启用 ' + fmtInt(activeCount) + ' 把')
      : '');
  }
  syncExportButton();
}
function focusAct(keyId, act) {
  var btns = q('#keysBody button');
  for (var i = 0; i < btns.length; i++) {
    if (btns[i].getAttribute('data-id') === keyId && btns[i].getAttribute('data-act') === act) {
      if (btns[i].focus) { btns[i].focus(); }
      return;
    }
  }
}
function doRevoke(keyId) {
  if (state.busyId) { return; }
  state.busyId = keyId;
  state.pendingId = keyId;
  renderList();
  apiPost(API + '/' + encodeURIComponent(keyId) + '/revoke').then(function (res) {
    state.busyId = null;
    state.pendingId = null;
    if (res.status === 200 && res.body && res.body.success) {
      clearActionError();
      txt(id('actionLive'), MSG.revoked);
      renderList();
      refreshAll();
      return;
    }
    showActionError(failText('撤销失败：', res, '这把密钥仍是启用状态，请重试。'));
    renderList();
  }, function () {
    state.busyId = null;
    state.pendingId = null;
    showActionError('撤销失败：服务暂时不可用。这把密钥仍是启用状态，请重试。');
    renderList();
  });
}
function doDelete(keyId) {
  if (state.delBusyId) { return; }
  state.delBusyId = keyId;
  state.delPendingId = keyId;
  renderList();
  apiDelete(API + '/' + encodeURIComponent(keyId)).then(function (res) {
    state.delBusyId = null;
    state.delPendingId = null;
    if (res.status === 200 && res.body && res.body.success) {
      /* 先就地剔除该行（概览与合计随后由 refreshAll 用后端快照覆盖） */
      var kept = [];
      for (var i = 0; i < state.keys.length; i++) {
        if (state.keys[i].id !== keyId) { kept.push(state.keys[i]); }
      }
      state.keys = kept;
      clearActionError();
      txt(id('actionLive'), MSG.deleted);
      renderList();
      refreshAll();
      return;
    }
    showActionError(failText('删除失败：', res, '这条记录仍在列表里，请重试。'));
    renderList();
  }, function () {
    state.delBusyId = null;
    state.delPendingId = null;
    showActionError('删除失败：服务暂时不可用。这条记录仍在列表里，请重试。');
    renderList();
  });
}
function initList() {
  on(id('keysBody'), 'click', function (ev) {
    var btn = closest(ev.target, 'button');
    if (!btn) { return; }
    var act = btn.getAttribute('data-act'), keyId = btn.getAttribute('data-id');
    if (!keyId) { return; }
    if (act === 'ask') {
      state.pendingId = keyId;
      state.delPendingId = null;
      clearActionError();
      renderList();
      focusAct(keyId, 'confirm');
    } else if (act === 'cancel') {
      state.pendingId = null;
      renderList();
      focusAct(keyId, 'ask');
    } else if (act === 'confirm') {
      doRevoke(keyId);
    } else if (act === 'del-ask') {
      state.delPendingId = keyId;
      state.pendingId = null;
      clearActionError();
      renderList();
      focusAct(keyId, 'del-confirm');
    } else if (act === 'del-cancel') {
      state.delPendingId = null;
      renderList();
      focusAct(keyId, 'del-ask');
    } else if (act === 'del-confirm') {
      doDelete(keyId);
    }
  });
  on(D, 'keydown', function (ev) {
    if (ev.key !== 'Escape' && ev.keyCode !== 27) { return; }
    if (state.pendingId) {
      var back = state.pendingId;
      state.pendingId = null;
      renderList();
      focusAct(back, 'ask');
      return;
    }
    if (state.delPendingId) {
      var backDel = state.delPendingId;
      state.delPendingId = null;
      renderList();
      focusAct(backDel, 'del-ask');
    }
  });
  on(id('keysRetry'), 'click', function () { refreshAll(); });
}

/* ── 6. 快速接入 Tab ── */
function initTabs() {
  var bars = q('.qs__tabs');
  for (var b = 0; b < bars.length; b++) {
    (function (bar) {
      var tabs = q('.qs__tab', bar);
      function pick(index) {
        for (var i = 0; i < tabs.length; i++) {
          var tab = tabs[i], on_ = i === index;
          tab.setAttribute('aria-selected', on_ ? 'true' : 'false');
          tab.setAttribute('tabindex', on_ ? '0' : '-1');
          var panel = id(tab.getAttribute('aria-controls'));
          if (panel) { panel.hidden = !on_; }
        }
      }
      for (var i = 0; i < tabs.length; i++) {
        (function (index) {
          on(tabs[index], 'click', function () { pick(index); });
          on(tabs[index], 'keydown', function (ev) {
            var dir = ev.key === 'ArrowRight' ? 1 : (ev.key === 'ArrowLeft' ? -1 : 0);
            if (!dir) { return; }
            var next = (index + dir + tabs.length) % tabs.length;
            pick(next);
            if (tabs[next].focus) { tabs[next].focus(); }
          });
        })(i);
      }
    })(bars[b]);
  }
}

/* ── 7. 概览渲染 ── */
function renderOverview() {
  var s = state.summary;
  if (!s) { return; }
  txt(id('ovPeriod'), state.period || '—');
  txt(id('ovActive'), fmtInt(s.active_keys) + ' 把');
  txt(id('ovActiveNote'), (Number(s.revoked_keys) > 0)
    ? ('另有 ' + fmtInt(s.revoked_keys) + ' 把已撤销')
    : ('共 ' + fmtInt(s.total_keys) + ' 把'));
  txt(id('ovUsed'), fmtInt(s.total_used) + ' 次');
  txt(id('ovCost'), fmtMoney2(s.total_est_cost));
}
function enableCreate() {
  var submit = id('createSubmit');
  if (submit) { submit.disabled = false; submit.removeAttribute('title'); }
}
function setCorrupt() {
  state.corrupt = true;
  txt(id('keysAlert'), MSG.corrupt);
  clearActionError();
  txt(id('keysLive'), '');
  txt(id('keysCount'), '');
  var wrap = id('keysWrap');
  if (wrap) { wrap.hidden = true; }
  var empty = id('keysEmpty');
  if (empty) { empty.hidden = true; }
  var submit = id('createSubmit');
  if (submit) {
    submit.disabled = true;
    submit.setAttribute('title', '密钥存储不可用：文件损坏或不可读');
  }
  var retry = id('keysRetry');
  if (retry) { retry.hidden = false; }
  syncExportButton();
}
function loadFailed(reason) {
  var why = stripEnd(reason) || '服务暂时不可用';
  txt(id('ovLive'), '用量读取失败：' + why + '。请刷新重试。');
  txt(id('keysLive'), '密钥列表读取失败：' + why + '。请刷新重试；存储文件不会被改动。');
  var retry = id('keysRetry');
  if (retry) { retry.hidden = false; }
  syncExportButton();
}

/* ── 7.5 导出本月用量 CSV（2027-01-02 最后一轮） ──
   纯前端：把当前已载入的 key 列表与本月用量拼成 CSV（UTF-8 BOM + CRLF），Blob 下载。
   不改后端、不请求接口、不拼 HTML；金额只做 toFixed(2) 展示，费率仍在后端。
   转义与批量导出的 CSV 同口径：逗号/引号/换行/CR 用双引号包起来、引号翻倍；
   以 = + - @ Tab CR 开头的字段前置单引号防表格公式注入。构建段可被测试原样提取单测。 */
var CSV_BOM = '\uFEFF';
var CSV_MIME = 'text/csv;charset=utf-8';
var CSV_CRLF = '\r\n';
var CSV_HEAD = ['账期', '密钥名称', '密钥前缀', '套餐', '状态', '本月已计次数',
  '本月额度', '放行上限', '最近使用', '预估费用（示意，非账单）'].join(',');
var CSV_NEED_QUOTE = /[",\r\n]/;
var CSV_FORMULA_HEAD = /^[=+\-@\t\r]/;

function csvCell(value) {
  var text = (value === null || value === undefined) ? '' : String(value);
  if (CSV_FORMULA_HEAD.test(text)) { text = "'" + text; }
  if (CSV_NEED_QUOTE.test(text)) { text = '"' + text.split('"').join('""') + '"'; }
  return text;
}
function csvStateLabel(stateName) {
  return stateName === 'active' ? '启用' : '已撤销';
}
function buildUsageCsv(keys, period) {
  var list = keys || [];
  var label = String(period || '');
  if (!label) { label = '当月'; }
  var lines = [CSV_HEAD];
  var i, item, quota, hard;
  for (i = 0; i < list.length; i++) {
    item = list[i] || {};
    quota = Number(item.quota) || 0;
    hard = Number(item.hard_cap) || quota;
    lines.push([
      csvCell(label),
      csvCell(item.name || ''),
      csvCell(item.prefix || ''),
      csvCell(item.plan_name || ''),
      csvCell(csvStateLabel(item.state)),
      csvCell(Number(item.used) || 0),
      csvCell(quota),
      csvCell(hard),
      csvCell(item.last_used_at ? String(item.last_used_at) : MSG.never),
      csvCell((Number(item.est_cost) || 0).toFixed(2))
    ].join(','));
  }
  return lines.join(CSV_CRLF) + CSV_CRLF;
}
function csvFileName(period) {
  var label = String(period || '');
  if (!label) { label = '当月'; }
  return 'verilens-用量-示意非账单-' + label + '.csv';
}
function canExportCsv() {
  return !!(state.loaded && !state.corrupt && state.keys && state.keys.length > 0);
}
function syncExportButton() {
  var btn = id('exportCsv');
  if (!btn) { return; }
  var ok = canExportCsv();
  btn.disabled = !ok;
  btn.setAttribute('title', ok ? MSG.expTitle : (state.corrupt ? MSG.expCorrupt : MSG.expEmpty));
}
function csvBlob(text) {
  return new Blob([CSV_BOM + text], { type: CSV_MIME });
}
function triggerDownload(blob, filename) {
  var href = W.URL.createObjectURL(blob);
  var a = D.createElement('a');
  a.href = href;
  a.download = filename;
  a.style.display = 'none';
  D.body.appendChild(a);
  a.click();
  D.body.removeChild(a);
  setTimeout(function () { W.URL.revokeObjectURL(href); }, 1000);
}
function onExportCsv() {
  if (!canExportCsv()) { syncExportButton(); return; }
  var count = state.keys.length;
  triggerDownload(csvBlob(buildUsageCsv(state.keys, state.period)), csvFileName(state.period));
  txt(id('exportLive'), MSG.expDoneHead + fmtInt(count) + MSG.expDoneTail);
}
function initExport() {
  on(id('exportCsv'), 'click', function () { safe('exportCsv', onExportCsv); });
  syncExportButton();
}

/* ── 8. 拉取列表 + 概览（一次请求拿同一份快照） ── */
function refreshAll() {
  txt(id('ovLive'), '正在读取本月用量…');
  txt(id('keysLive'), '正在读取密钥列表…');
  txt(id('keysAlert'), '');
  clearActionError();
  var retry = id('keysRetry');
  if (retry) { retry.hidden = true; }

  apiGet(API).then(function (res) {
    if (res.status === 200 && res.body && res.body.success) {
      var data = res.body.data || {};
      state.keys = data.keys || [];
      state.period = data.period || '';
      state.summary = data.summary || null;
      state.corrupt = false;
      state.loaded = true;
      enableCreate();
      txt(id('ovLive'), '');
      txt(id('keysLive'), '');
      renderOverview();
      renderList();
      return;
    }
    if (res.status === 503) { setCorrupt(); return; }
    loadFailed(msgOf(res, '服务暂时不可用'));
  }, function () {
    loadFailed('服务暂时不可用');
  });
}

/* ── 入口 ── */
function boot() {
  safe('base', initBase);
  safe('copy', initCopy);
  safe('planHint', initPlanHint);
  safe('create', initCreate);
  safe('list', initList);
  safe('tabs', initTabs);
  safe('exportCsv', initExport);
  safe('refresh', refreshAll);
}
if (D.readyState === 'loading') {
  on(D, 'DOMContentLoaded', boot);
} else {
  boot();
}
})();
