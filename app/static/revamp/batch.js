/* 批量送检（/batch）交互：ES5（var / function）、无构建、无外链库。
   动态文本一律用 textContent（不拼 HTML 字符串），节点一律 createElement 构造；
   不写浏览器存储（cookie / 本地存储都不碰），只把批次号写回地址栏（?job=）以便刷新与分享。
   分数 / 风险档 / 证据解读 / 实际内核 / SHA-256 全部取后端字段：本文件不做阈值判断、
   不建分数到档位的映射（那套口径在后端），也不算任何整批数值。 */
(function () {
'use strict';
var D = document, W = window;
var API = '/api/batch/jobs';
var MAX_FILES = 10;
var MAX_BYTES = 20 * 1024 * 1024;
var MAX_TOTAL = 24 * 1024 * 1024;
var ACCEPT = ['.png', '.jpg', '.jpeg', '.bmp', '.webp'];
var POLL_MS = 1500;
var POLL_MAX_FAILS = 3;
var NET_DOWN = '网络异常，请确认服务是否在运行';
/* 「自动」的两个展示名：下拉项说清它做什么（逐张按图像类型选模式），进度区只留短标签 */
var AUTO_LABEL = '自动（按图像类型逐张选，不可用时回落默认）';
var AUTO_TAG = '自动（按图像类型）';

/* ── 基础小工具（与 /console 同一套写法） ── */
function q(sel, root) { return Array.prototype.slice.call((root || D).querySelectorAll(sel)); }
function id(x) { return D.getElementById(x); }
function on(t, ev, fn, cap) { if (t && t.addEventListener) { t.addEventListener(ev, fn, !!cap); } }
function txt(el, s) { if (el) { el.textContent = (s === null || s === undefined) ? '' : String(s); } }
function flag(el, name, v) { if (el) { el.classList.toggle(name, !!v); } }
function attr(el, name, v) {
  if (!el) { return; }
  if (v === null || v === undefined) { el.removeAttribute(name); } else { el.setAttribute(name, v); }
}
function el(tag, cls, text) {
  var node = D.createElement(tag);
  if (cls) { node.className = cls; }
  if (text !== undefined && text !== null) { node.textContent = String(text); }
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
    if (W.console && W.console.warn) { W.console.warn('[batch] ' + name, err); }
  }
}
function fmt(tmpl, map) {
  var out = String(tmpl), k;
  for (k in map) {
    if (Object.prototype.hasOwnProperty.call(map, k)) {
      out = out.split('{' + k + '}').join(String(map[k]));
    }
  }
  return out;
}
/* 后端消息自带句号，拼进「提交失败：{原因}。…」时去掉收尾那个，避免出现两个句号 */
function stripEnd(s) { return String(s === null || s === undefined ? '' : s).replace(/[。.\s]+$/, ''); }
function extOf(name) {
  var s = String(name || ''), dot = s.lastIndexOf('.');
  return dot < 0 ? '' : s.slice(dot).toLowerCase();
}
function fmtMB(bytes) { return (Number(bytes) / 1048576).toFixed(1); }
function fmtSizeOf(bytes) {
  var RV = W.RV;
  if (RV && RV.fmtSize) { return RV.fmtSize(bytes); }
  var b = Number(bytes) || 0;
  if (b < 1024) { return b + ' B'; }
  if (b < 1048576) { return (b / 1024).toFixed(1) + ' KB'; }
  return (b / 1048576).toFixed(1) + ' MB';
}
function clear(node) { while (node && node.firstChild) { node.removeChild(node.firstChild); } }

/* ── 文案（与页面契约逐字一致） ── */
var MSG = {
  noPick: '请先选择至少 1 张图片。',
  tooMany: '每批最多 10 张，超出的 {k} 张已忽略。',
  overOne: '已忽略 {name}：超过单张 20MB 上限。',
  badExt: '已忽略 {name}：不支持的文件类型（仅支持 PNG / JPG / JPEG / BMP / WEBP）。',
  overTotal: '整批合计 {size}MB，超过单次上传 24MB 上限；请减少张数，或压缩后再送检。',
  sumEmpty: '还没有选择图片（最多 10 张，整批合计不超过 24MB）。',
  sumPicked: '已选 {n} / 10 张 · 合计 {size}MB（整批上限 24MB）',
  submitIdle: '开始送检',
  submitBusy: '提交中…',
  submitted: '已开始送检：共 {n} 张',
  submitFail: '提交失败：{reason}。没有创建批次，请调整后重试。',
  q: '排队中 · 前面还有 {k} 个批次',
  run: '处理中 · 第 {i} 张：{original_name}',
  doneHead: '已完成 · 共 {total} 张：{done} 张完成',
  doneFail: '，{failed} 张失败',
  doneSkip: '，{skipped} 张跳过',
  interrupted: '已中断 · 服务在批次处理中重启，未完成的张不会自动重跑',
  estimate: '按每张约 3–4 秒粗估，剩余 {k} 张还需约 {a}–{b} 秒（仅供参考）。',
  interruptedNote: '已完成的张与报告页链接仍然可用；未完成的张请重新选图再提交一批。',
  pollFail: '进度刷新失败：{reason}。正在重试…',
  pollStop: '进度刷新已停止：{reason}。下面是最后一次读到的状态；请确认服务在运行，再点「刷新状态」。',
  pollGone: '进度刷新已停止：{reason}（可能已被淘汰）。请从下面的批次历史重新选择，或重新提交一批。',
  exportTitleOff: '批次结束后可导出',
  exportDone: '已开始下载：VeriLens批量送检_{job_id}.csv',
  exportFail: '导出失败：{reason}。请稍后重试。',
  histLoading: '正在读取批次历史…',
  histEmpty: '还没有批量记录。选好图片开始第一批。',
  histFail: '批次历史读取失败：{reason}。请刷新重试。',
  corrupt: '批次记录读取失败：文件损坏或不可读，原文件未被改动。',
  unusable: '未执行',
  dash: '—'
};
var JOB_STATE = { queued: '排队中', running: '处理中', done: '已完成', interrupted: '已中断' };
var ITEM_STATE = {
  pending: '待处理', running: '分析中', done: '已完成',
  failed: '失败', skipped: '已跳过', interrupted: '已中断'
};
var USABILITY_TIP = { usable: '可用：仅供辅助筛查', limited: '受限：需人工复核', unusable: '不可用：不能据此判断' };
var COL_LABEL = { c1: '#', c2: '文件', c3: '状态', c4: '可疑度', c5: '风险档', c6: '证据解读', c7: '实际内核', c8: 'SHA-256' };

/* ── 状态 ── */
var state = {
  selected: [], totalBytes: 0,
  job: null, jobId: '',
  timer: null, fails: 0, inFlight: false, hidden: false,
  history: [], submitting: false, corrupt: false
};

/* ── 提示区（role 在 alert / status 之间切换：成功句用 status，错误句用 alert） ── */
function setNotice(message, asStatus) {
  var box = id('pickAlert');
  if (!box) { return; }
  box.setAttribute('role', asStatus ? 'status' : 'alert');
  txt(box, message || '');
}

/* ── 选图：校验（后缀 / 单张 20MB / 每批 10 张 / 整批 24MB） ── */
function validPick(files) {
  var accepted = [], notes = [], overflow = 0;
  var room = MAX_FILES - state.selected.length;
  for (var i = 0; i < files.length; i++) {
    var f = files[i];
    if (!f) { continue; }
    var name = String(f.name || '');
    if (ACCEPT.indexOf(extOf(name)) < 0) { notes.push(fmt(MSG.badExt, { name: name })); continue; }
    if (Number(f.size) > MAX_BYTES) { notes.push(fmt(MSG.overOne, { name: name })); continue; }
    if (accepted.length >= room) { overflow += 1; continue; }
    accepted.push(f);
  }
  if (overflow > 0) { notes.push(fmt(MSG.tooMany, { k: overflow })); }
  return { accepted: accepted, notes: notes };
}
function recomputeTotal() {
  var sum = 0;
  for (var i = 0; i < state.selected.length; i++) { sum += Number(state.selected[i].size) || 0; }
  state.totalBytes = sum;
}
function overTotal() { return state.totalBytes > MAX_TOTAL; }

function renderPick() {
  var sum = id('pickSummary'), list = id('pickList'), btn = id('pickSubmit');
  if (sum) {
    txt(sum, state.selected.length
      ? fmt(MSG.sumPicked, { n: state.selected.length, size: fmtMB(state.totalBytes) })
      : MSG.sumEmpty);
  }
  if (list) {
    clear(list);
    for (var i = 0; i < state.selected.length; i++) {
      var f = state.selected[i];
      var li = el('li', 'bt-picklist__row');
      li.appendChild(el('span', 'bt-picklist__txt', '#' + (i + 1) + ' ' + String(f.name || '') + ' · ' + fmtSizeOf(f.size)));
      var rm = el('button', 'bt-btn bt-btn--ghost bt-picklist__rm', '移除');
      rm.type = 'button';
      rm.setAttribute('data-i', String(i));
      rm.setAttribute('aria-label', '移除 ' + String(f.name || ''));
      li.appendChild(rm);
      list.appendChild(li);
    }
  }
  if (btn) {
    btn.disabled = state.submitting || state.corrupt || overTotal() || state.selected.length === 0;
    txt(btn, state.submitting ? MSG.submitBusy : MSG.submitIdle);
  }
}

function addFiles(files) {
  var res = validPick(files || []);
  for (var i = 0; i < res.accepted.length; i++) { state.selected.push(res.accepted[i]); }
  recomputeTotal();
  var notes = res.notes.slice(0);
  if (overTotal()) { notes.push(fmt(MSG.overTotal, { size: fmtMB(state.totalBytes) })); }
  setNotice(notes.join(' '), false);
  renderPick();
}

function initPick() {
  var input = id('batchFiles');
  on(input, 'change', function () {
    addFiles(input.files || []);
    input.value = '';
  });
  var zone = q('.bt-drop')[0];
  if (zone) {
    on(zone, 'dragover', function (ev) { ev.preventDefault(); flag(zone, 'is-over', true); });
    on(zone, 'dragleave', function () { flag(zone, 'is-over', false); });
    on(zone, 'drop', function (ev) {
      ev.preventDefault();
      flag(zone, 'is-over', false);
      var dropped = (ev.dataTransfer && ev.dataTransfer.files) || [];
      addFiles(dropped);
    });
  }
  on(id('pickList'), 'click', function (ev) {
    var btn = closest(ev.target, 'button');
    if (!btn) { return; }
    var idx = Number(btn.getAttribute('data-i'));
    if (isNaN(idx) || idx < 0 || idx >= state.selected.length) { return; }
    state.selected.splice(idx, 1);
    recomputeTotal();
    setNotice(overTotal() ? fmt(MSG.overTotal, { size: fmtMB(state.totalBytes) }) : '', false);
    renderPick();
  });
  renderPick();
}

/* ── 检测模式：选项来自 /api/kernels（文案用接口返回的 label，不硬编码中文名） ── */
function fillKernels() {
  var RV = W.RV;
  if (!RV || !RV.loadKernels) { return; }
  RV.loadKernels().then(function (list) {
    var sel = id('batchKernel');
    if (!sel) { return; }
    var keep = sel.value || 'auto';
    clear(sel);
    var auto = el('option', '', AUTO_LABEL);
    auto.value = 'auto';
    sel.appendChild(auto);
    for (var i = 0; i < list.length; i++) {
      var k = list[i];
      if (!k || k.selectable === false) { continue; }
      var label = String(k.label || k.provider || '');
      if (k.note) { label += '（' + String(k.note) + '）'; }
      if (k.available === false) { label += '（未就绪）'; }
      var opt = el('option', '', label);
      opt.value = String(k.provider || '');
      if (k.available === false) { opt.disabled = true; }
      sel.appendChild(opt);
    }
    sel.value = keep;
    if (sel.value !== keep) { sel.value = 'auto'; }
  });
}
function kernelValue() {
  var sel = id('batchKernel');
  return (sel && sel.value) ? String(sel.value) : 'auto';
}
function kernelLabelOf(provider) {
  var key = String(provider || '');
  if (!key) { return MSG.dash; }
  if (key === 'auto') { return AUTO_TAG; }
  var RV = W.RV;
  if (RV && RV.kernelLabel) {
    var s = RV.kernelLabel(key);
    if (s) { return s; }
  }
  return key;
}

/* ── 接口小工具 ── */
function toResult(res) {
  return res.json().catch(function () { return {}; }).then(function (body) {
    return { status: res.status, ok: !!res.ok, body: body || {} };
  });
}
function msgOf(res, fallback) {
  var m = res && res.body && res.body.message;
  return m ? String(m) : (fallback || '服务暂时不可用');
}

/* ── 提交 ── */
function onSubmit() {
  if (state.submitting || state.corrupt) { return; }
  if (state.selected.length === 0) { setNotice(MSG.noPick, false); return; }
  if (overTotal()) {
    setNotice(fmt(MSG.overTotal, { size: fmtMB(state.totalBytes) }), false);
    return;
  }
  var count = state.selected.length;
  var fd = new FormData();
  for (var i = 0; i < state.selected.length; i++) {
    fd.append('files', state.selected[i], String(state.selected[i].name || ('file' + (i + 1))));
  }
  fd.append('kernel', kernelValue());
  state.submitting = true;
  renderPick();
  fetch(API, { method: 'POST', body: fd, credentials: 'same-origin' }).then(toResult).then(function (res) {
    state.submitting = false;
    if (res.status === 202 && res.body && res.body.success) {
      var job = (res.body.data || {}).job || {};
      state.selected = [];
      recomputeTotal();
      renderPick();
      setNotice(fmt(MSG.submitted, { n: count }), true);
      if (job.job_id) { activate(String(job.job_id), job); }
      var sec = id('progress');
      if (sec && sec.scrollIntoView) { sec.scrollIntoView({ block: 'start' }); }
      return;
    }
    renderPick();
    if (res.status === 503) {
      state.corrupt = true;
      setNotice(MSG.corrupt, false);
      renderPick();
      return;
    }
    setNotice(fmt(MSG.submitFail, { reason: stripEnd(msgOf(res)) }), false);
  }, function () {
    state.submitting = false;
    renderPick();
    setNotice(fmt(MSG.submitFail, { reason: NET_DOWN }), false);
  });
}

/* ── 进度：轮询（1500ms，隐藏时暂停，上一次回来才发下一次，连续 3 次失败停表） ── */
function stopPoll() {
  if (state.timer) { clearTimeout(state.timer); state.timer = null; }
}
function isActive(job) {
  return !!job && (job.state === 'queued' || job.state === 'running');
}
/* 排下一拍：只要还有批次号、页面可见、且（还没读到 job 或 job 仍在排队/处理中）就继续。
   ★ 2027-01-02（QA I-02）：原来写的是 if (!isActive(state.job)) return; —— 首查失败时
   state.job 是 null，于是既不再重试、也永远走不到「连续 3 次失败 → 停表」的终态句。 */
function schedulePoll() {
  stopPoll();
  if (!state.jobId || state.hidden) { return; }
  if (state.job && !isActive(state.job)) { return; }
  state.timer = setTimeout(tick, POLL_MS);
}
function fetchJob() {
  var url = API + '/' + encodeURIComponent(state.jobId);
  return fetch(url, { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
    .then(toResult).then(function (res) {
      if (res.status === 200 && res.body && res.body.success) {
        return { ok: true, job: (res.body.data || {}).job || {} };
      }
      return { ok: false, status: res.status, message: msgOf(res) };
    }, function () {
      return { ok: false, status: 0, message: NET_DOWN };
    });
}
function onPollFail(status, message) {
  state.fails += 1;
  if (status === 503) {
    state.corrupt = true;
    setNotice(MSG.corrupt, false);
    renderPick();
  }
  /* 404 / 410：这条 ?job= 对应的批次已不在服务端记录里（不存在或被 20 条上限淘汰）——
     重试没有意义，直接停表并给终态句（网络类失败仍按 3 次上限重试）。 */
  if (status === 404 || status === 410) {
    stopPoll();
    txt(id('pollMsg'), fmt(MSG.pollGone, { reason: stripEnd(message) }));
    return;
  }
  if (state.fails >= POLL_MAX_FAILS) {
    stopPoll();
    txt(id('pollMsg'), fmt(MSG.pollStop, { reason: stripEnd(message) }));
    return;
  }
  txt(id('pollMsg'), fmt(MSG.pollFail, { reason: stripEnd(message) }));
  schedulePoll();
}
function pollOnce(reset) {
  state.timer = null;
  if (!state.jobId || state.hidden) { return; }
  if (state.inFlight) { schedulePoll(); return; }
  if (reset) { state.fails = 0; txt(id('pollMsg'), ''); }
  state.inFlight = true;
  fetchJob().then(function (out) {
    state.inFlight = false;
    if (!out.ok) { onPollFail(out.status, out.message); return; }
    state.fails = 0;
    txt(id('pollMsg'), '');
    renderJob(out.job);
    schedulePoll();
  });
}
function tick() { pollOnce(false); }
function pollNow() { stopPoll(); pollOnce(true); }

function activate(jobId, job) {
  state.jobId = String(jobId);
  state.fails = 0;
  txt(id('pollMsg'), '');
  try { W.history.replaceState(null, '', '?job=' + encodeURIComponent(state.jobId)); } catch (err) { /* 忽略 */ }
  renderHistory(state.history);
  if (job) { renderJob(job); schedulePoll(); } else { pollNow(); }
}

/* ── 进度渲染 ── */
function parseTime(s) {
  var m = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})$/.exec(String(s || ''));
  if (!m) { return null; }
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]),
    Number(m[4]), Number(m[5]), Number(m[6])).getTime();
}
function pad2(n) { return n < 10 ? ('0' + n) : String(n); }
function elapsedText(job) {
  var a = parseTime(job.started_at);
  if (a === null) { return ''; }
  var b = parseTime(job.finished_at);
  if (b === null) { b = (new Date()).getTime(); }
  var sec = Math.max(0, Math.round((b - a) / 1000));
  return pad2(Math.floor(sec / 60)) + ':' + pad2(sec % 60);
}
function countsText(job) {
  var c = job.counts || {}, st = String(job.state || '');
  if (st === 'queued') { return fmt(MSG.q, { k: Number(job.queue_position) || 0 }); }
  if (st === 'running') {
    var items = job.items || [], idx = 0, name = '';
    for (var i = 0; i < items.length; i++) {
      if (items[i].state === 'running') {
        idx = Number(items[i].index) || 0;
        name = String(items[i].original_name || '');
        break;
      }
    }
    if (!idx) { return ''; }
    return fmt(MSG.run, { i: idx, original_name: name });
  }
  if (st === 'done') {
    var s = fmt(MSG.doneHead, { total: Number(c.total) || 0, done: Number(c.done) || 0 });
    if (Number(c.failed) > 0) { s += fmt(MSG.doneFail, { failed: Number(c.failed) }); }
    if (Number(c.skipped) > 0) { s += fmt(MSG.doneSkip, { skipped: Number(c.skipped) }); }
    return s;
  }
  if (st === 'interrupted') { return MSG.interrupted; }
  return '';
}
function renderJob(job) {
  if (!job) { return; }
  state.job = job;
  var st = String(job.state || '');
  var panel = id('jobPanel');
  if (panel) { panel.hidden = false; }
  var empty = id('progressEmpty');
  if (empty) { empty.hidden = true; }
  txt(id('jobTitle'), '批次 ' + String(job.job_id || ''));
  var tag = id('jobTag');
  txt(tag, JOB_STATE[st] || st);
  attr(tag, 'data-state', st);

  var c = job.counts || {};
  var total = Number(c.total) || 0;
  var settled = (Number(c.done) || 0) + (Number(c.failed) || 0) +
    (Number(c.skipped) || 0) + (Number(c.interrupted) || 0);
  var bar = id('jobBar');
  if (bar) {
    attr(bar, 'aria-valuemin', '0');
    attr(bar, 'aria-valuemax', String(total));
    attr(bar, 'aria-valuenow', String(settled));
  }
  var fill = id('jobBarFill');
  if (fill) { fill.style.width = (total > 0 ? Math.round(settled / total * 100) : 0) + '%'; }

  txt(id('jobCounts'), countsText(job));

  var meta = '检测模式：' + kernelLabelOf(job.kernel) + ' · 提交于 ' + String(job.created_at || '');
  if (job.started_at) { meta += ' · 开始于 ' + String(job.started_at); }
  if (job.started_at && (st === 'running' || st === 'done')) {
    meta += ' · 已用时 ' + elapsedText(job);
  }
  txt(id('jobMeta'), meta);

  if (st === 'running') {
    var left = Math.max(0, total - settled);
    txt(id('estimate'), fmt(MSG.estimate, { k: left, a: left * 3, b: left * 4 }));
  } else {
    txt(id('estimate'), '');
  }
  txt(id('jobExtra'), st === 'interrupted' ? MSG.interruptedNote : '');

  var canExport = (st === 'done' || st === 'interrupted');
  var btn = id('exportCsv');
  if (btn) {
    btn.disabled = !canExport;
    attr(btn, 'title', canExport ? null : MSG.exportTitleOff);
  }
  renderTable(job.items || [], String(job.case_id || 'default'));
  renderHistory(state.history);
}

/* ── 结果表（8 列；done 行给「报告页」链接） ── */
function cell(cls) {
  var td = el('td', cls);
  td.setAttribute('data-label', COL_LABEL[cls] || '');
  return td;
}
function rowOf(item, caseId) {
  var tr = el('tr');
  var st = String(item.state || '');

  tr.appendChild((function () {
    var td = cell('c1');
    td.appendChild(el('span', '', String(item.index === undefined ? '' : item.index)));
    return td;
  })());

  var c2 = cell('c2');
  var name = el('span', 'bt-name', String(item.original_name || ''));
  attr(name, 'title', String(item.original_name || ''));
  c2.appendChild(name);
  tr.appendChild(c2);

  var c3 = cell('c3');
  c3.appendChild(el('span', 'bt-state', ITEM_STATE[st] || st));
  if (item.reason) { c3.appendChild(el('span', 'bt-reason', String(item.reason))); }
  if (st === 'done' && item.filename) {
    var link = el('a', 'bt-report', '报告页');
    link.setAttribute('href', '/report?case_id=' + encodeURIComponent(caseId) +
      '&filename=' + encodeURIComponent(String(item.filename)));
    link.setAttribute('target', '_blank');
    link.setAttribute('rel', 'noopener');
    c3.appendChild(link);
  }
  tr.appendChild(c3);

  var c4 = cell('c4');
  c4.appendChild(item.score === null || item.score === undefined
    ? el('span', 'bt-dash', MSG.dash)
    : el('span', 'bt-score', String(item.score)));
  tr.appendChild(c4);

  var c5 = cell('c5');
  c5.appendChild(el('span', '', item.risk_level ? String(item.risk_level) : MSG.dash));
  tr.appendChild(c5);

  var c6 = cell('c6');
  var usa = el('span', '', item.usability_text ? String(item.usability_text) : MSG.dash);
  if (item.usability && USABILITY_TIP[item.usability]) {
    attr(usa, 'title', USABILITY_TIP[item.usability]);
  }
  c6.appendChild(usa);
  tr.appendChild(c6);

  var c7 = cell('c7');
  c7.appendChild(el('span', '', item.kernel_used ? kernelLabelOf(item.kernel_used) : MSG.dash));
  tr.appendChild(c7);

  var c8 = cell('c8');
  if (item.sha256) {
    var full = String(item.sha256);
    var code = el('code', 'bt-sha', full.slice(0, 12) + '…');
    attr(code, 'title', full);
    c8.appendChild(code);
  } else {
    c8.appendChild(el('span', 'bt-dash', MSG.dash));
  }
  tr.appendChild(c8);
  return tr;
}
function renderTable(items, caseId) {
  var body = id('resultBody');
  if (!body) { return; }
  clear(body);
  var list = items || [];
  for (var i = 0; i < list.length; i++) { body.appendChild(rowOf(list[i], caseId)); }
  var wrap = id('resultWrap');
  if (wrap) { wrap.hidden = list.length === 0; }
  var empty = id('resultEmpty');
  if (empty) { empty.hidden = list.length !== 0; }
}

/* ── 批次历史（最近 10 条） ── */
function isTerminal(job) {
  var st = String((job || {}).state || '');
  return st === 'done' || st === 'interrupted';
}
function renderHistory(jobs) {
  state.history = jobs || [];
  var list = id('historyList');
  if (!list) { return; }
  clear(list);
  if (state.history.length === 0) {
    list.appendChild(el('li', 'bt-history__empty', MSG.histEmpty));
    return;
  }
  for (var i = 0; i < state.history.length; i++) {
    var job = state.history[i];
    var jid = String(job.job_id || '');
    var st = String(job.state || '');
    var total = Number((job.counts || {}).total) || 0;
    var li = el('li', 'bt-history__row');
    li.appendChild(el('span', 'bt-history__meta',
      String(job.created_at || '') + ' · ' + total + ' 张 · ' + (JOB_STATE[st] || st)));
    if (jid && jid === state.jobId) {
      li.appendChild(el('span', 'bt-history__cur', '当前'));
    }
    var acts = el('div', 'bt-history__acts');
    var view = el('button', 'bt-btn bt-btn--ghost', '查看');
    view.type = 'button';
    view.setAttribute('data-act', 'view');
    view.setAttribute('data-job', jid);
    acts.appendChild(view);
    if (isTerminal(job)) {
      var exp = el('button', 'bt-btn bt-btn--ghost', '导出');
      exp.type = 'button';
      exp.setAttribute('data-act', 'export');
      exp.setAttribute('data-job', jid);
      acts.appendChild(exp);
    }
    li.appendChild(acts);
    list.appendChild(li);
  }
}
function historyFailed(reason) {
  var list = id('historyList');
  if (!list) { return; }
  clear(list);
  list.appendChild(el('li', 'bt-history__empty', fmt(MSG.histFail, { reason: stripEnd(reason) })));
}
function autoPick(jobs) {
  var i, pick = null;
  for (i = 0; i < jobs.length; i++) {
    if (jobs[i].state === 'queued' || jobs[i].state === 'running') { pick = jobs[i]; break; }
  }
  if (!pick) { pick = jobs.length ? jobs[0] : null; }
  if (pick && pick.job_id) { activate(String(pick.job_id)); }
}
function loadHistory() {
  var list = id('historyList');
  if (list) {
    clear(list);
    list.appendChild(el('li', 'bt-history__empty', MSG.histLoading));
  }
  fetch(API, { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
    .then(toResult).then(function (res) {
      if (res.status === 200 && res.body && res.body.success) {
        var jobs = (res.body.data || {}).jobs || [];
        renderHistory(jobs);
        if (!state.jobId) { autoPick(jobs); }
        return;
      }
      if (res.status === 503) {
        state.corrupt = true;
        setNotice(MSG.corrupt, false);
        renderPick();
        historyFailed(MSG.corrupt);
        return;
      }
      historyFailed(msgOf(res));
    }, function () {
      historyFailed(NET_DOWN);
    });
}

/* ── 导出 CSV（fetch → Blob 下载） ── */
function onExport(jobId) {
  var target = String(jobId || state.jobId || '');
  if (!target) { return; }
  var url = API + '/' + encodeURIComponent(target) + '/export.csv';
  fetch(url, { credentials: 'same-origin' }).then(function (res) {
    if (!res.ok) {
      return res.json().catch(function () { return {}; }).then(function (body) {
        var m = (body && body.message) ? body.message : ('HTTP ' + res.status);
        txt(id('historyLive'), fmt(MSG.exportFail, { reason: stripEnd(m) }));
      });
    }
    var filename = 'VeriLens批量送检_' + target + '.csv';
    return res.blob().then(function (blob) {
      var href = W.URL.createObjectURL(blob);
      var a = D.createElement('a');
      a.href = href;
      a.download = filename;
      a.style.display = 'none';
      D.body.appendChild(a);
      a.click();
      D.body.removeChild(a);
      setTimeout(function () { W.URL.revokeObjectURL(href); }, 1000);
      txt(id('historyLive'), fmt(MSG.exportDone, { job_id: target }));
    });
  }, function () {
    txt(id('historyLive'), fmt(MSG.exportFail, { reason: NET_DOWN }));
  });
}

/* ── 事件接线 ── */
function initSubmit() {
  on(id('pickSubmit'), 'click', onSubmit);
}
function initProgress() {
  on(id('refreshJob'), 'click', function () {
    if (!state.jobId) { loadHistory(); return; }
    pollNow();
  });
  on(D, 'visibilitychange', function () {
    state.hidden = (D.visibilityState === 'hidden');
    if (state.hidden) { stopPoll(); return; }
    if (state.jobId) { pollNow(); }
  });
}
function initHistory() {
  on(id('exportCsv'), 'click', function () { onExport(state.jobId); });
  on(id('historyList'), 'click', function (ev) {
    var btn = closest(ev.target, 'button');
    if (!btn) { return; }
    var act = btn.getAttribute('data-act');
    var jid = btn.getAttribute('data-job') || '';
    if (!jid) { return; }
    if (act === 'view') { activate(jid); } else if (act === 'export') { onExport(jid); }
  });
}

/* ── 启动：?job= 优先进详情；否则读列表，自动接上排队/处理中的批次 ── */
function queryJob() {
  var qs = String((W.location && W.location.search) || '').replace(/^\?/, '');
  var parts = qs.split('&');
  for (var i = 0; i < parts.length; i++) {
    var kv = parts[i].split('=');
    if (kv[0] === 'job' && kv[1]) {
      try { return decodeURIComponent(kv[1]); } catch (err) { return ''; }
    }
  }
  return '';
}
function boot() {
  safe('kernels', fillKernels);
  safe('pick', initPick);
  safe('submit', initSubmit);
  safe('progress', initProgress);
  safe('history', initHistory);
  var jid = queryJob();
  if (jid) { state.jobId = jid; pollNow(); }
  safe('list', loadHistory);
}
if (D.readyState === 'loading') {
  on(D, 'DOMContentLoaded', boot);
} else {
  boot();
}
})();
