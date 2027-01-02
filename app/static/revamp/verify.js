/* 报告存证核验（/verify）交互：ES5（var / function）、无构建、无外链库。
   动态文本一律 textContent，节点一律 createElement（不拼 HTML 字符串）；
   不写浏览器存储（cookie / 本地存储都不碰），唯一状态出口是地址栏 ?report_id=。
   所有分数、风险档、证据解读、实际内核与哈希都取后端返回的存证记录：
   本文件只做展示与文案映射，不重算任何结论。 */
(function () {
'use strict';
var D = document, W = window;
var API = '/verify/api/verify';
var MAX_BYTES = 24 * 1024 * 1024;
var EXT_RE = /\bVL-\d{8}-\d{6}-(?:[0-9a-f]{8}|noimg)\b/i;
var ID_RE = /^VL-\d{8}-\d{6}-(?:[0-9a-f]{8}|noimg)$/;
var FILE_DEFAULT = '未选择文件（只核对编号，不比对文件）';

/* ── 文案（与页面契约逐字一致） ── */
var MSG = {
  emptyId: '请填写报告编号。',
  badId: '没有识别到报告编号。编号应形如 VL-20270102-153012-3efd03b4（或后缀为 noimg）；可直接粘贴含编号的文字。',
  badType: '只能上传 PDF 文件（.pdf）。',
  tooBig: '这份 PDF 超过 24MB 上限，未上传。请压缩或换一份再试。',
  zeroFile: '你上传的文件是空的（0 字节）。',
  busy: '核验中…',
  liveBusy: '正在核验…',
  netFail: '核验请求失败：{reason}。请确认服务是否在运行，再试一次。',
  apiFail: '核验失败：{msg}',
  noResult: '还没有核验结果。在上面的表单里输入报告编号，点「核验」。',
  pickIdle: '核验',
  picked: '已选：{name}（{size}）',
  found: '已找到该报告',
  infoConc: '文件一致性：未上传比对',
  infoNote: '只核对了编号在本系统存在，并读出生成时保存的存证记录。要确认你手里这份 PDF 有没有被改过，请选择文件再核验一次。',
  okTitle: '文件一致',
  okConc: '你上传的 PDF 与存证记录里的这份报告逐字节相同（SHA-256 一致）。',
  okNote: '这只能说明你手里的文件与生成时存证的那一份相同、此后没有被改过；它不说明报告结论本身为真。',
  badTitle: '文件不一致',
  badConc: '你上传的 PDF 与存证记录里的这份报告 SHA-256 不同。',
  badNote: '常见原因：这份 PDF 被重新生成、打印另存、压缩或编辑过；或者你传的不是这一份文件——先核对报告编号是否一致。',
  noneTitle: '未找到该编号的报告',
  noneConc: '系统中没有编号为 {id} 的报告存证记录，也没有对应的报告文件。',
  noneNote: '请核对编号是否完整、有没有抄错（编号形如 VL-20270102-153012-3efd03b4，后 8 位也可能是 noimg）。也可能是这份报告不在这台服务器上：换过部署环境，或报告目录被清理过。',
  bLegacy: '旧报告无存证记录：这份报告生成于存证记录上线之前，没有保存生成时的 SHA-256。下面的哈希是根据服务器现存文件现算的，比对基准也是这个现算值——只能说明你手里的文件与服务器现存文件是否相同，不能说明文件自生成起没有被改过。',
  bMissing: '存证记录还在，但服务器上找不到这份报告的 PDF 文件（可能已被删除或移走）。比对以存证记录里的 SHA-256 为准。',
  bAltered: '注意：服务器上存着的那份报告文件与存证记录不一致（文件可能被替换或损坏）。比对以存证记录里的 SHA-256 为准。',
  noImg: '无（该报告不含送检图指纹）',
  stSame: '与存证记录一致',
  stDiff: '与存证记录不一致',
  stGone: '不在服务器上',
  stLegacy: '旧报告，无记录可比',
  noUpload: '未上传文件，没有做一致性比对。',
  uploadTitle: '你上传的 PDF（{size} 字节）',
  baseLegacy: '比对基准：服务器现存文件的现算值（旧报告无存证记录）。',
  copy: '复制',
  copied: '已复制',
  copyFail: '复制失败'
};
var LBL = {
  id: '报告编号',
  generated: '生成时间',
  fileName: '送检文件',
  imageSha: '送检原图 SHA-256',
  score: '可疑度',
  risk: '风险档',
  reading: '证据解读',
  kernel: '实际内核',
  shaRecord: '报告文件 SHA-256（存证记录）',
  shaCurrent: '报告文件 SHA-256（现算）',
  sizeRecord: '报告文件大小（存证记录）',
  sizeCurrent: '报告文件大小（现算）',
  serverFile: '服务器上的报告文件',
  checked: '本次计算时间'
};
var L_SHA_RECORD = '存证记录的 SHA-256：';
var L_SHA_CURRENT = '服务器现存文件的 SHA-256：';
var L_SHA_UPLOAD = '你上传的 PDF 的 SHA-256：';

var state = { busy: false, file: null };

/* ── 基础小工具 ── */
function id(x) { return D.getElementById(x); }
function on(t, ev, fn) { if (t && t.addEventListener) { t.addEventListener(ev, fn, false); } }
function txt(el, s) { if (el) { el.textContent = (s === null || s === undefined) ? '' : String(s); } }
function el(tag, cls, text) {
  var node = D.createElement(tag);
  if (cls) { node.className = cls; }
  if (text !== undefined && text !== null) { node.textContent = String(text); }
  return node;
}
function clear(node) { while (node && node.firstChild) { node.removeChild(node.firstChild); } }
function fmt(tmpl, map) {
  var out = String(tmpl), k;
  for (k in map) {
    if (Object.prototype.hasOwnProperty.call(map, k)) {
      out = out.split('{' + k + '}').join(String(map[k]));
    }
  }
  return out;
}
/* 后端 message 自带句号：拼进句子里时先去掉收尾的句号 / 空白，避免出现两个句号 */
function stripEnd(s) { return String(s === null || s === undefined ? '' : s).replace(/[。.\s]+$/, ''); }
function fmtSize(n) {
  var b = Number(n) || 0;
  if (b < 1024) { return b + ' B'; }
  if (b < 1048576) { return (b / 1024).toFixed(1) + ' KB'; }
  return (b / 1048576).toFixed(1) + ' MB';
}

/* ── 编号规范化 / 提取（与后端同一规则；前端多做一步「整段文本取第一处」） ── */
function normalizeId(raw) {
  var s = String(raw === null || raw === undefined ? '' : raw).replace(/^\s+|\s+$/g, '');
  if (!s) { return ''; }
  if (s.slice(0, 3).toLowerCase() === 'vl-') { s = 'VL-' + s.slice(3); }
  var parts = s.split('-');
  if (parts.length !== 4) { return ''; }
  parts[3] = parts[3].toLowerCase();
  s = parts.join('-');
  return ID_RE.test(s) ? s : '';
}
function extractId(text) {
  var m = EXT_RE.exec(String(text === null || text === undefined ? '' : text));
  if (!m) { return ''; }
  return normalizeId(m[0]);
}

/* ── 错误位 ── */
function clearErrs() {
  txt(id('idErr'), '');
  txt(id('fileErr'), '');
  txt(id('verifyAlert'), '');
}
function setBusy(busy) {
  state.busy = !!busy;
  var btn = id('verifySubmit');
  if (btn) {
    btn.disabled = !!busy;
    txt(btn, busy ? MSG.busy : MSG.pickIdle);
  }
}

/* ── 选择文件（前端校验：后缀 / >24MB / 0 字节，均不发请求） ── */
function clearFile() {
  state.file = null;
  var input = id('verifyFile');
  if (input) { input.value = ''; }
  txt(id('fileName'), FILE_DEFAULT);
  var btn = id('fileClear');
  if (btn) { btn.hidden = true; }
  txt(id('fileErr'), '');
}
function setFile(file) {
  if (!file) { clearFile(); return; }
  var name = String(file.name || '');
  var low = name.toLowerCase();
  var input = id('verifyFile');
  if (low.length < 4 || low.slice(-4) !== '.pdf') {
    clearFile();
    txt(id('fileErr'), MSG.badType);
    return;
  }
  if (Number(file.size) > MAX_BYTES) {
    clearFile();
    txt(id('fileErr'), MSG.tooBig);
    return;
  }
  if (Number(file.size) === 0) {
    clearFile();
    txt(id('fileErr'), MSG.zeroFile);
    return;
  }
  state.file = file;
  txt(id('fileErr'), '');
  txt(id('fileName'), fmt(MSG.picked, { name: name, size: fmtSize(file.size) }));
  var btn = id('fileClear');
  if (btn) { btn.hidden = false; }
}

/* ── 复制（Clipboard API → execCommand 回退） ── */
function legacyCopy(text) {
  try {
    var ta = D.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', 'readonly');
    ta.style.position = 'fixed';
    ta.style.top = '-1000px';
    ta.style.opacity = '0';
    D.body.appendChild(ta);
    ta.select();
    var ok = D.execCommand('copy');
    D.body.removeChild(ta);
    return !!ok;
  } catch (err) {
    return false;
  }
}
function copyText(text, btn) {
  function done(ok) {
    txt(btn, ok ? MSG.copied : MSG.copyFail);
    setTimeout(function () { txt(btn, MSG.copy); }, 1500);
  }
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(function () { done(true); }, function () {
      done(legacyCopy(text));
    });
    return;
  }
  done(legacyCopy(text));
}

/* ── 判定与提示条（判定矩阵由后端字段直接决定，前端不另算） ── */
function verdictOf(data) {
  if (!data || data.found !== true) {
    return {
      cls: 'none', title: MSG.noneTitle,
      conc: fmt(MSG.noneConc, { id: String((data && data.report_id) || '') }),
      note: MSG.noneNote
    };
  }
  if (!data.upload) {
    return { cls: 'info', title: MSG.found, conc: MSG.infoConc, note: MSG.infoNote };
  }
  if (data.upload.matched === true) {
    return { cls: 'ok', title: MSG.okTitle, conc: MSG.okConc, note: MSG.okNote };
  }
  return { cls: 'bad', title: MSG.badTitle, conc: MSG.badConc, note: MSG.badNote };
}
function bannerOf(data) {
  if (!data || data.found !== true) { return ''; }
  if (!data.recorded) { return MSG.bLegacy; }
  if (!data.file_present) { return MSG.bMissing; }
  if (data.file_intact === false) { return MSG.bAltered; }
  return '';
}
function serverState(data) {
  if (!data.recorded) { return MSG.stLegacy; }
  if (!data.file_present) { return MSG.stGone; }
  return data.file_intact === false ? MSG.stDiff : MSG.stSame;
}

/* ── 存证信息行（只渲染有值的行；顺序固定） ── */
function kvRows(data) {
  var rows = [];
  var rec = data.record || null;
  var file = data.file || {};
  var rid = String(data.report_id || '');
  rows.push([LBL.id, rid]);
  if (rec) {
    if (rec.generated_at) { rows.push([LBL.generated, rec.generated_at]); }
    if (rec.file_name) { rows.push([LBL.fileName, rec.file_name]); }
    if (rec.image_sha256) {
      rows.push([LBL.imageSha, rec.image_sha256]);
    } else if (/-noimg$/i.test(rid)) {
      rows.push([LBL.imageSha, MSG.noImg]);
    }
    if (rec.score !== null && rec.score !== undefined) {
      rows.push([LBL.score, rec.score + ' / 100']);
    }
    if (rec.risk_level) {
      rows.push([LBL.risk, rec.risk_text ? (rec.risk_level + '（' + rec.risk_text + '）') : rec.risk_level]);
    }
    if (rec.usability_text || rec.reading_headline) {
      var rv = '';
      if (rec.usability_text && rec.reading_headline) {
        rv = rec.usability_text + ' —— ' + rec.reading_headline;
      } else {
        rv = rec.usability_text || rec.reading_headline;
      }
      rows.push([LBL.reading, rv]);
    }
    if (rec.kernel_label) { rows.push([LBL.kernel, rec.kernel_label]); }
    if (rec.sha256) { rows.push([LBL.shaRecord, rec.sha256]); }
    if (rec.size !== null && rec.size !== undefined) {
      rows.push([LBL.sizeRecord, rec.size + ' 字节']);
    }
  } else if (file && file.sha256) {
    rows.push([LBL.shaCurrent, file.sha256]);
    if (file.size !== null && file.size !== undefined) {
      rows.push([LBL.sizeCurrent, file.size + ' 字节']);
    }
  }
  rows.push([LBL.serverFile, serverState(data)]);
  if (data.checked_at) { rows.push([LBL.checked, data.checked_at]); }
  return rows;
}

/* ── 上传比对块（完整 64 位哈希 + 复制按钮） ── */
function hashRow(label, hex) {
  var row = el('div', 'vf-shaRow');
  var head = el('div', 'vf-shaRow__head');
  head.appendChild(el('span', 'vf-shaRow__label', label));
  var btn = el('button', 'vf-btn vf-btn--ghost vf-copy', MSG.copy);
  btn.type = 'button';
  btn.setAttribute('aria-label', '复制 ' + label);
  btn.__hex = String(hex || '');
  head.appendChild(btn);
  row.appendChild(head);
  row.appendChild(el('code', 'vf-sha', hex));
  return row;
}
function uploadBlock(data) {
  var wrap = el('div', 'vf-upload');
  var up = data.upload;
  if (!up) {
    wrap.appendChild(el('p', 'vf-upload__none', MSG.noUpload));
    return wrap;
  }
  var rec = data.record || {};
  var file = data.file || {};
  wrap.appendChild(el('p', 'vf-upload__title', fmt(MSG.uploadTitle, { size: up.size })));
  wrap.appendChild(el('span', up.matched === true ? 'vf-tag vf-tag--ok' : 'vf-tag vf-tag--bad',
    up.matched === true ? '一致' : '不一致'));
  var isCurrent = up.baseline === 'current';
  var baseHex = isCurrent ? String(file.sha256 || '') : String(rec.sha256 || '');
  wrap.appendChild(hashRow(isCurrent ? L_SHA_CURRENT : L_SHA_RECORD, baseHex));
  wrap.appendChild(hashRow(L_SHA_UPLOAD, up.sha256));
  if (isCurrent) {
    wrap.appendChild(el('p', 'vf-upload__base', MSG.baseLegacy));
  }
  return wrap;
}

/* ── 结果渲染（#resultBox 先清空再建） ── */
function renderResult(data) {
  var box = id('resultBox');
  if (!box) { return; }
  clear(box);
  var v = verdictOf(data);
  var vbox = el('div', 'vf-verdict vf-verdict--' + v.cls);
  vbox.appendChild(el('h3', 'vf-verdict__title', v.title));
  vbox.appendChild(el('p', 'vf-verdict__conc', v.conc));
  vbox.appendChild(el('p', 'vf-verdict__note', v.note));
  box.appendChild(vbox);

  var banner = bannerOf(data);
  if (banner) {
    var b = el('div', 'vf-banner');
    b.appendChild(el('p', 'vf-banner__txt', banner));
    box.appendChild(b);
  }

  if (data.found === true) {
    var dl = el('dl', 'vf-kv');
    var rows = kvRows(data);
    for (var i = 0; i < rows.length; i++) {
      dl.appendChild(el('dt', '', rows[i][0]));
      dl.appendChild(el('dd', '', rows[i][1]));
    }
    box.appendChild(dl);
    box.appendChild(uploadBlock(data));
  }

  var empty = id('resultEmpty');
  if (empty) { empty.hidden = true; }
  box.hidden = false;
  txt(id('verifyLive'), v.title);
  if (box.scrollIntoView) { box.scrollIntoView({ block: 'start' }); }
  try {
    W.history.replaceState(null, '', '/verify?report_id=' + encodeURIComponent(String(data.report_id || '')));
  } catch (err) { /* 忽略：地址栏回写失败不影响结果 */ }
}

/* ── 提交 ── */
function submit() {
  if (state.busy) { return; }
  clearErrs();
  var input = id('verifyId');
  var raw = input ? String(input.value || '') : '';
  if (!raw.replace(/^\s+|\s+$/g, '')) {
    txt(id('idErr'), MSG.emptyId);
    return;
  }
  var rid = extractId(raw);
  if (!rid) {
    txt(id('idErr'), MSG.badId);
    return;
  }
  if (input) { input.value = rid; }
  setBusy(true);
  txt(id('verifyLive'), MSG.liveBusy);

  var fd = new FormData();
  fd.append('report_id', rid);
  if (state.file) {
    fd.append('file', state.file, String(state.file.name || 'report.pdf'));
  }
  fetch(API, { method: 'POST', body: fd, credentials: 'same-origin' }).then(function (res) {
    return res.json().catch(function () { return {}; }).then(function (body) {
      return { status: res.status, body: body || {} };
    });
  }).then(function (out) {
    setBusy(false);
    if (out.status === 413) {
      txt(id('verifyAlert'), MSG.tooBig);
      return;
    }
    if (out.body && out.body.success === true && out.body.data) {
      renderResult(out.body.data);
      return;
    }
    if (out.body && out.body.success === false) {
      txt(id('verifyAlert'), fmt(MSG.apiFail, { msg: out.body.message || '服务暂时不可用。' }));
      return;
    }
    txt(id('verifyAlert'), fmt(MSG.netFail, { reason: 'HTTP ' + out.status }));
  }, function (err) {
    setBusy(false);
    var reason = (err && err.message) ? err.message : '网络异常';
    txt(id('verifyAlert'), fmt(MSG.netFail, { reason: stripEnd(reason) }));
  });
}

/* ── 深链：?report_id= 存在 → 预填 + 自动核验一次（不带文件） ── */
function deepLink() {
  var raw = '';
  try { raw = new URLSearchParams(W.location.search).get('report_id') || ''; } catch (err) { raw = ''; }
  if (!raw) { return; }
  var norm = normalizeId(raw) || extractId(raw);
  if (!norm) {
    var field = id('verifyId');
    if (field) { field.value = String(raw); }
    txt(id('idErr'), MSG.badId);
    return;
  }
  var box = id('verifyId');
  if (box) { box.value = norm; }
  state.file = null;
  submit();
}

/* ── 事件接线 ── */
function bindCopy(box) {
  on(box, 'click', function (ev) {
    var node = ev.target;
    while (node && node !== box) {
      if (node.className && (' ' + node.className + ' ').indexOf(' vf-copy ') >= 0) {
        copyText(node.__hex || '', node);
        return;
      }
      node = node.parentNode;
    }
  });
}
function init() {
  on(id('verifySubmit'), 'click', submit);
  on(id('verifyId'), 'keydown', function (ev) {
    if ((ev.key === 'Enter' || ev.keyCode === 13) && !ev.isComposing) {
      if (ev.preventDefault) { ev.preventDefault(); }
      submit();
    }
  });
  var input = id('verifyFile');
  on(input, 'change', function () { setFile(input.files && input.files[0]); });
  on(id('fileClear'), 'click', clearFile);
  var box = id('resultBox');
  if (box) { bindCopy(box); }
  deepLink();
}
if (D.readyState === 'loading') {
  on(D, 'DOMContentLoaded', init);
} else {
  init();
}
})();
