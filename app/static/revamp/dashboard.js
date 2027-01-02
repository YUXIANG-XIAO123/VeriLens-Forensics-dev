/* 运营看板（/dashboard）交互：ES5（var / function）、无构建、无外链库。
   唯一请求：GET /dashboard/api/overview（同源相对路径）。
   渲染规则：只用 createElement + textContent 按固定白名单字段取值；
   不拼 HTML 串、不读浏览器存储、不做定时轮询（点「刷新」取一次快照）。 */
(function () {
'use strict';
var D = document;
var API = '/dashboard/api/overview';
/* ── 文案与固定定义 ── */
var MSG_ERR_BLOCK = '该数据暂不可用。可点「刷新」重试。';
var MSG_UNAVAILABLE = '该数据暂不可用';
var MSG_BUSY = '正在读取本机数据…';
var MSG_READING = '读取中…';
var MSG_DASH = '—';
var MSG_NET = '网络错误';
var MSG_BACKEND = '接口返回失败';
var MSG_STAMP_HEAD = '数据时点：';
var MSG_STAMP_TAIL = '（服务器本地时间）';
var MSG_LIVE_OK_HEAD = '数据已更新（';
var MSG_LIVE_OK_TAIL = '）。';
var MSG_LIVE_FAIL_HEAD = '刷新失败：';
var MSG_LIVE_FAIL_TAIL = '。请确认服务是否在运行，再点「刷新」。';
var MSG_ALERT_HEAD = '读取看板数据失败：';
var MSG_RANGE_HEAD = '区间：';
var MSG_RANGE_MID = ' 至 ';
var MSG_RANGE_TAIL_HEAD = '（';
var MSG_RANGE_TAIL = ' 天，含今天）';
var MSG_RANGE_EMPTY = '区间：—';
var MSG_TOTAL_HEAD = '区间内共 ';
var MSG_TOTAL_TAIL = ' 条 analyze 事件。';
var MSG_UNRATED_HEAD = '另有 ';
var MSG_UNRATED_TAIL = ' 条未落档（不在五档内），不计入本图。';

var KPI_CASES = '案例';
var KPI_CASES_HEAD = '存证文件 ';
var KPI_CASES_UNIT = ' 个';
var KPI_ANALYZED = '已分析文件';
var KPI_ANALYZED_SUB = '同一文件重复分析只算最近一次';
var KPI_REVIEW = '待复核';
var KPI_REVIEW_HEAD = '严重 ';
var KPI_REVIEW_MID = ' 条 · 已人工复核 ';
var KPI_REVIEW_UNIT = ' 条';
var KPI_REPORTS = '报告';
var KPI_REPORTS_HEAD = '含存证记录 ';
var KPI_REPORTS_UNIT = ' 份';
var KPI_API = '本月带密钥分析';
var KPI_API_HEAD = '账期 ';
var KPI_COST = 'API 预估费用（示意）';
var KPI_COST_SUB = '示意，非账单';

var CARD_REVIEW_HEAD = '严重 ';
var CARD_REVIEW_MID = ' · 高 ';
var CARD_REVIEW_MID2 = ' · 中 ';
var CARD_REVIEW_DONE_HEAD = '已人工复核 ';
var CARD_REVIEW_DONE_MID = ' 条 · 已标失效 ';
var CARD_REVIEW_UNIT = ' 条';
var CARD_REPORTS_HEAD = '含存证记录 ';
var CARD_REPORTS_MID = ' 份 · 旧报告（无存证记录）';
var CARD_REPORTS_UNIT = ' 份';
var CARD_API_HEAD = '启用 ';
var CARD_API_MID = ' · 已撤销 ';
var CARD_API_USED_HEAD = '本月已计分析 ';
var CARD_API_USED_MID = ' 次（账期 ';
var CARD_API_USED_TAIL = '）';
var CARD_API_COST_HEAD = '预估费用 ';
var CARD_API_COST_TAIL = '（示意，非账单）';
var CARD_BATCH_HEAD = '进行中 ';
var CARD_BATCH_MID = ' · 已完成 ';
var CARD_BATCH_MID2 = ' · 已中断 ';
var CARD_BATCH_JOBS_HEAD = '最近 ';
var CARD_BATCH_JOBS_MID = ' 个批次记录 · 单张失败 ';
var CARD_BATCH_JOBS_TAIL = ' 张';
var CARD_RUNTIME_HEAD = '已就绪 ';
var CARD_RUNTIME_MID = ' / ';
var CARD_RUNTIME_DETAIL = '完整运行环境自检（目录、权重、PyTorch / CUDA、缓存）见工作台「运行状态」分区。';

var ZERO_KPIS = '还没有可汇总的数据：分析、复核、报告或密钥用量产生后会在这里出现。';
var ZERO_RISK = '还没有已记录风险档的分析：先在工作台分析一张图片，这里才会出现分布。';
var ZERO_TREND = '近 14 天没有 analyze 事件记录（审计日志可能尚未生成，或事件已随轮转移出）。';
var ZERO_KERNELS = '还没有带内核记录的分析：分析过图片后这里会按实际使用的内核计数。';
var ZERO_RECENT = '还没有操作记录：上传、分析、复核或生成报告后，这里会列出最近 8 条。';
var ZERO_REVIEW = '待复核队列为空。';
var ZERO_REPORTS = '还没有生成过报告。';
var ZERO_API = '还没有 API 密钥记录。';
var ZERO_BATCH = '还没有批量送检记录。';
var ZERO_RUNTIME = '暂未读到内核清单。';

/* ── 工具 ── */
function byId(id) {
  return D.getElementById(id);
}

function setText(node, text) {
  if (!node) { return; }
  node.textContent = String(text);
}

function clearNode(node) {
  if (!node) { return; }
  while (node.firstChild) { node.removeChild(node.firstChild); }
}

function make(tag, cls, text) {
  var node = D.createElement(tag);
  if (cls) { node.className = cls; }
  if (text !== undefined && text !== null) { node.textContent = String(text); }
  return node;
}

function fmtInt(value) {
  var n = Number(value);
  if (!isFinite(n)) { n = 0; }
  return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

function fmtMoney(value) {
  var n = Number(value);
  if (!isFinite(n)) { n = 0; }
  return '¥' + n.toFixed(2);
}

function pctOf(count, max) {
  var c = Number(count);
  var m = Number(max);
  if (!isFinite(c) || !isFinite(m) || m <= 0 || c <= 0) { return '0'; }
  var ratio = (c / m) * 100;
  if (ratio > 100) { ratio = 100; }
  return ratio.toFixed(1);
}

function isOk(block) {
  return !!block && block.ok === true;
}

function levelCls(level) {
  if (level === '低') { return 'l1'; }
  if (level === '轻度') { return 'l2'; }
  if (level === '中') { return 'l3'; }
  if (level === '高') { return 'l4'; }
  if (level === '严重') { return 'l5'; }
  return 'l1';
}

/* ── 渲染（只按白名单字段取值） ── */
function kpiCells(data) {
  var archive = data.archive;
  var review = data.review;
  var reports = data.reports;
  var api = data.api;
  var aOk = isOk(archive);
  var rOk = isOk(review);
  var pOk = isOk(reports);
  var kOk = isOk(api);
  var cells = [];
  cells.push({
    label: KPI_CASES,
    main: aOk ? fmtInt(archive.cases) : MSG_DASH,
    sub: aOk ? (KPI_CASES_HEAD + fmtInt(archive.files) + KPI_CASES_UNIT) : MSG_UNAVAILABLE,
    ok: aOk
  });
  cells.push({
    label: KPI_ANALYZED,
    main: aOk ? fmtInt(archive.analyzed) : MSG_DASH,
    sub: aOk ? KPI_ANALYZED_SUB : MSG_UNAVAILABLE,
    ok: aOk
  });
  cells.push({
    label: KPI_REVIEW,
    main: rOk ? fmtInt(review.total) : MSG_DASH,
    sub: rOk ? (KPI_REVIEW_HEAD + fmtInt(review.severe) + KPI_REVIEW_MID
      + fmtInt(review.reviewed) + KPI_REVIEW_UNIT) : MSG_UNAVAILABLE,
    ok: rOk
  });
  cells.push({
    label: KPI_REPORTS,
    main: pOk ? fmtInt(reports.pdfs) : MSG_DASH,
    sub: pOk ? (KPI_REPORTS_HEAD + fmtInt(reports.attested) + KPI_REPORTS_UNIT) : MSG_UNAVAILABLE,
    ok: pOk
  });
  cells.push({
    label: KPI_API,
    main: kOk ? fmtInt(api.used) : MSG_DASH,
    sub: kOk ? (KPI_API_HEAD + String(api.period || '')) : MSG_UNAVAILABLE,
    ok: kOk
  });
  cells.push({
    label: KPI_COST,
    main: kOk ? fmtMoney(api.est_cost) : MSG_DASH,
    sub: kOk ? KPI_COST_SUB : MSG_UNAVAILABLE,
    ok: kOk
  });
  return cells;
}

function renderKpis(data) {
  var host = byId('dbKpis');
  var empty = byId('dbKpisEmpty');
  var archive = data.archive;
  var review = data.review;
  var reports = data.reports;
  var api = data.api;
  var cells = kpiCells(data);
  var i, cell, item;
  clearNode(host);
  for (i = 0; i < cells.length; i++) {
    cell = cells[i];
    item = make('li', cell.ok ? 'db-kpi' : 'db-kpi db-kpi--off');
    item.appendChild(make('span', 'db-kpi__t', cell.label));
    item.appendChild(make('strong', 'db-kpi__v', cell.main));
    item.appendChild(make('span', 'db-kpi__s', cell.sub));
    if (host) { host.appendChild(item); }
  }
  var anyOk = isOk(archive) || isOk(review) || isOk(reports) || isOk(api);
  var allZero = isOk(archive) && isOk(review) && isOk(reports) && isOk(api)
    && Number(archive.cases) === 0 && Number(archive.analyzed) === 0
    && Number(review.total) === 0 && Number(reports.pdfs) === 0
    && Number(api.used) === 0;
  setText(empty, ZERO_KPIS);
  if (empty) { empty.hidden = !(anyOk && allZero); }
}

function rowNode(label, count, max, fillCls) {
  var row = make('li', 'db-row');
  row.appendChild(make('span', 'db-row__l', label));
  var track = make('span', 'db-row__track');
  var fill = make('i', 'db-row__fill db-row__fill--' + fillCls);
  fill.style.width = pctOf(count, max) + '%';
  track.appendChild(fill);
  row.appendChild(track);
  row.appendChild(make('span', 'db-row__c', fmtInt(count) + ' 条'));
  return row;
}

function renderRisk(risk) {
  var bars = byId('riskBars');
  var empty = byId('riskBarsEmpty');
  var unratedNode = byId('riskUnrated');
  var i, b, count, max = 0, buckets;
  clearNode(bars);
  if (unratedNode) { unratedNode.hidden = true; }
  if (!isOk(risk)) {
    setText(empty, MSG_ERR_BLOCK);
    if (empty) { empty.hidden = false; }
    return;
  }
  var total = Number(risk.total) || 0;
  var unrated = Number(risk.unrated) || 0;
  if (total + unrated <= 0) {
    setText(empty, ZERO_RISK);
    if (empty) { empty.hidden = false; }
    return;
  }
  setText(empty, '');
  if (empty) { empty.hidden = true; }
  buckets = risk.buckets || [];
  for (i = 0; i < buckets.length; i++) {
    b = buckets[i];
    count = Number(b.count) || 0;
    if (count > max) { max = count; }
  }
  for (i = 0; i < buckets.length; i++) {
    b = buckets[i];
    count = Number(b.count) || 0;
    if (bars) { bars.appendChild(rowNode(b.level, count, max, levelCls(b.level))); }
  }
  if (unrated > 0) {
    setText(unratedNode, MSG_UNRATED_HEAD + fmtInt(unrated) + MSG_UNRATED_TAIL);
    if (unratedNode) { unratedNode.hidden = false; }
  }
}

function colNode(date, count, max) {
  var text = String(date || '');
  var label = text + ' 共 ' + fmtInt(count) + ' 条';
  var col = make('div', 'db-col');
  col.setAttribute('title', label);
  col.setAttribute('aria-label', label);
  col.appendChild(make('span', 'db-col__v', fmtInt(count)));
  var track = make('span', 'db-col__track');
  var fill = make('i', 'db-col__fill');
  fill.style.height = pctOf(count, max) + '%';
  track.appendChild(fill);
  col.appendChild(track);
  col.appendChild(make('span', 'db-col__d', text.slice(5)));
  return col;
}

function renderTrend(trend) {
  var bars = byId('trendBars');
  var empty = byId('trendBarsEmpty');
  var range = byId('trendRange');
  var totalNode = byId('trendTotal');
  var i, b, count, max = 0, buckets;
  clearNode(bars);
  if (!isOk(trend)) {
    setText(empty, MSG_ERR_BLOCK);
    if (empty) { empty.hidden = false; }
    setText(range, MSG_RANGE_EMPTY);
    setText(totalNode, '');
    return;
  }
  buckets = trend.buckets || [];
  for (i = 0; i < buckets.length; i++) {
    b = buckets[i];
    count = Number(b.count) || 0;
    if (count > max) { max = count; }
  }
  for (i = 0; i < buckets.length; i++) {
    b = buckets[i];
    count = Number(b.count) || 0;
    if (bars) { bars.appendChild(colNode(b.date, count, max)); }
  }
  setText(range, MSG_RANGE_HEAD + String(trend.start || '') + MSG_RANGE_MID
    + String(trend.end || '') + MSG_RANGE_TAIL_HEAD + fmtInt(trend.window_days) + MSG_RANGE_TAIL);
  setText(totalNode, MSG_TOTAL_HEAD + fmtInt(trend.total) + MSG_TOTAL_TAIL);
  if ((Number(trend.total) || 0) <= 0) {
    setText(empty, ZERO_TREND);
    if (empty) { empty.hidden = false; }
  } else {
    setText(empty, '');
    if (empty) { empty.hidden = true; }
  }
}

function renderKernels(kernels) {
  var bars = byId('kernelBars');
  var empty = byId('kernelBarsEmpty');
  var i, b, count, max = 0, buckets;
  clearNode(bars);
  if (!isOk(kernels)) {
    setText(empty, MSG_ERR_BLOCK);
    if (empty) { empty.hidden = false; }
    return;
  }
  buckets = kernels.buckets || [];
  for (i = 0; i < buckets.length; i++) {
    b = buckets[i];
    count = Number(b.count) || 0;
    if (count > max) { max = count; }
  }
  for (i = 0; i < buckets.length; i++) {
    b = buckets[i];
    count = Number(b.count) || 0;
    if (count <= 0) { continue; }
    if (bars) { bars.appendChild(rowNode(b.label, count, max, 'k')); }
  }
  if ((Number(kernels.total) || 0) <= 0) {
    setText(empty, ZERO_KERNELS);
    if (empty) { empty.hidden = false; }
  } else {
    setText(empty, '');
    if (empty) { empty.hidden = true; }
  }
}

function cardOff(body, err) {
  clearNode(body);
  if (body) { body.appendChild(make('p', 'db-card__v', MSG_DASH)); }
  setText(err, MSG_ERR_BLOCK);
}

function renderCardReview(review) {
  var body = byId('cardReview');
  var err = byId('cardReviewErr');
  clearNode(body);
  setText(err, '');
  if (!isOk(review)) { cardOff(body, err); return; }
  if ((Number(review.total) || 0) <= 0) {
    if (body) { body.appendChild(make('p', 'db-card__v', ZERO_REVIEW)); }
    return;
  }
  if (!body) { return; }
  body.appendChild(make('p', 'db-card__v', fmtInt(review.total) + ' 条'));
  body.appendChild(make('p', 'db-card__d', CARD_REVIEW_HEAD + fmtInt(review.severe)
    + CARD_REVIEW_MID + fmtInt(review.high) + CARD_REVIEW_MID2 + fmtInt(review.medium)));
  body.appendChild(make('p', 'db-card__d', CARD_REVIEW_DONE_HEAD + fmtInt(review.reviewed)
    + CARD_REVIEW_DONE_MID + fmtInt(review.stale) + CARD_REVIEW_UNIT));
}

function renderCardReports(reports) {
  var body = byId('cardReports');
  var err = byId('cardReportsErr');
  clearNode(body);
  setText(err, '');
  if (!isOk(reports)) { cardOff(body, err); return; }
  if ((Number(reports.pdfs) || 0) <= 0 && (Number(reports.attested) || 0) <= 0) {
    if (body) { body.appendChild(make('p', 'db-card__v', ZERO_REPORTS)); }
    return;
  }
  if (!body) { return; }
  body.appendChild(make('p', 'db-card__v', fmtInt(reports.pdfs) + ' 份报告'));
  body.appendChild(make('p', 'db-card__d', CARD_REPORTS_HEAD + fmtInt(reports.attested)
    + CARD_REPORTS_MID + fmtInt(reports.legacy) + CARD_REPORTS_UNIT));
}

function renderCardApi(api) {
  var body = byId('cardApi');
  var err = byId('cardApiErr');
  clearNode(body);
  setText(err, '');
  if (!isOk(api)) { cardOff(body, err); return; }
  var active = Number(api.active) || 0;
  var revoked = Number(api.revoked) || 0;
  if (active + revoked <= 0) {
    if (body) { body.appendChild(make('p', 'db-card__v', ZERO_API)); }
    return;
  }
  if (!body) { return; }
  body.appendChild(make('p', 'db-card__v', CARD_API_HEAD + fmtInt(active)
    + CARD_API_MID + fmtInt(revoked)));
  body.appendChild(make('p', 'db-card__d', CARD_API_USED_HEAD + fmtInt(api.used)
    + CARD_API_USED_MID + String(api.period || '') + CARD_API_USED_TAIL));
  body.appendChild(make('p', 'db-card__d', CARD_API_COST_HEAD + fmtMoney(api.est_cost)
    + CARD_API_COST_TAIL));
}

function renderCardBatch(batch) {
  var body = byId('cardBatch');
  var err = byId('cardBatchErr');
  clearNode(body);
  setText(err, '');
  if (!isOk(batch)) { cardOff(body, err); return; }
  if ((Number(batch.jobs) || 0) <= 0) {
    if (body) { body.appendChild(make('p', 'db-card__v', ZERO_BATCH)); }
    return;
  }
  if (!body) { return; }
  body.appendChild(make('p', 'db-card__v', CARD_BATCH_HEAD + fmtInt(batch.active)
    + CARD_BATCH_MID + fmtInt(batch.done) + CARD_BATCH_MID2 + fmtInt(batch.interrupted)));
  body.appendChild(make('p', 'db-card__d', CARD_BATCH_JOBS_HEAD + fmtInt(batch.jobs)
    + CARD_BATCH_JOBS_MID + fmtInt(batch.failed_items) + CARD_BATCH_JOBS_TAIL));
}

function renderCardRuntime(runtime) {
  var body = byId('cardRuntime');
  var err = byId('cardRuntimeErr');
  clearNode(body);
  setText(err, '');
  if (!isOk(runtime)) { cardOff(body, err); return; }
  if ((Number(runtime.total) || 0) <= 0) {
    if (body) { body.appendChild(make('p', 'db-card__v', ZERO_RUNTIME)); }
    return;
  }
  if (!body) { return; }
  body.appendChild(make('p', 'db-card__v', CARD_RUNTIME_HEAD + fmtInt(runtime.ready)
    + CARD_RUNTIME_MID + fmtInt(runtime.total)));
  body.appendChild(make('p', 'db-card__d', CARD_RUNTIME_DETAIL));
}

function renderCards(data) {
  renderCardReview(data.review);
  renderCardReports(data.reports);
  renderCardApi(data.api);
  renderCardBatch(data.batch);
  renderCardRuntime(data.runtime);
}

function recentNode(it) {
  var item = make('li', 'db-ev');
  item.appendChild(make('span', 'db-ev__ts', String(it.ts || '').slice(5, 19)));
  item.appendChild(make('span', 'db-ev__ev', String(it.event || '')));
  var resCls = 'db-ev__res';
  if (it.result === '成功') { resCls = 'db-ev__res db-ev__res--ok'; }
  if (it.result === '失败') { resCls = 'db-ev__res db-ev__res--bad'; }
  item.appendChild(make('span', resCls, String(it.result || '')));
  var target = String(it.target || '');
  var caseId = String(it.case || '');
  item.appendChild(make('span', 'db-ev__tg', caseId ? (target + ' · 案例 ' + caseId) : target));
  return item;
}

function renderRecent(recent) {
  var rows = byId('recentRows');
  var empty = byId('recentEmpty');
  var err = byId('recentErr');
  var i, it, items;
  clearNode(rows);
  setText(err, '');
  if (!isOk(recent)) {
    setText(empty, MSG_ERR_BLOCK);
    if (empty) { empty.hidden = false; }
    return;
  }
  items = recent.items || [];
  for (i = 0; i < items.length; i++) {
    it = items[i];
    if (rows) { rows.appendChild(recentNode(it)); }
  }
  if (items.length <= 0) {
    setText(empty, ZERO_RECENT);
    if (empty) { empty.hidden = false; }
  } else {
    setText(empty, '');
    if (empty) { empty.hidden = true; }
  }
}

function renderOverview(data) {
  if (!data || typeof data !== 'object') { return; }
  renderKpis(data);
  renderRisk(data.risk);
  renderTrend(data.trend);
  renderKernels(data.kernels);
  renderCards(data);
  renderRecent(data.recent);
}

/* ── 请求与事件 ── */
var rendered = false;

function markBusy(on) {
  var btn = byId('dbRefresh');
  if (btn) { btn.disabled = !!on; }
}

function applyUnavailable() {
  var blanks = ['riskBarsEmpty', 'trendBarsEmpty', 'kernelBarsEmpty', 'recentEmpty'];
  var bodies = ['cardReview', 'cardReports', 'cardApi', 'cardBatch', 'cardRuntime'];
  var errors = ['cardReviewErr', 'cardReportsErr', 'cardApiErr', 'cardBatchErr', 'cardRuntimeErr'];
  var i, node;
  renderKpis({});
  for (i = 0; i < blanks.length; i++) {
    node = byId(blanks[i]);
    setText(node, MSG_ERR_BLOCK);
    if (node) { node.hidden = false; }
  }
  for (i = 0; i < bodies.length; i++) {
    node = byId(bodies[i]);
    clearNode(node);
    if (node) { node.appendChild(make('p', 'db-card__v', MSG_DASH)); }
  }
  for (i = 0; i < errors.length; i++) {
    setText(byId(errors[i]), MSG_ERR_BLOCK);
  }
  setText(byId('trendRange'), MSG_RANGE_EMPTY);
  setText(byId('trendTotal'), '');
  node = byId('riskUnrated');
  if (node) { node.hidden = true; }
  clearNode(byId('riskBars'));
  clearNode(byId('trendBars'));
  clearNode(byId('kernelBars'));
  clearNode(byId('recentRows'));
}

function failAll(reason) {
  setText(byId('dbLive'), MSG_LIVE_FAIL_HEAD + String(reason) + MSG_LIVE_FAIL_TAIL);
  if (!rendered) { applyUnavailable(); }
}

function markIdle() {
  markBusy(false);
}

function load() {
  markBusy(true);
  setText(byId('dbAlert'), '');
  setText(byId('dbLive'), MSG_BUSY);
  fetch(API, { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
    .then(function (res) {
      if (!res.ok) { return { __http: res.status }; }
      return res.json().catch(function () { return {}; });
    })
    .then(function (body) {
      if (body && body.__http) {
        setText(byId('dbAlert'), MSG_ALERT_HEAD + 'HTTP ' + String(body.__http));
        failAll('HTTP ' + String(body.__http));
        return;
      }
      if (!body || body.success !== true) {
        var msg = (body && body.message) ? String(body.message) : MSG_NET;
        setText(byId('dbAlert'), MSG_ALERT_HEAD + msg);
        failAll(MSG_BACKEND);
        return;
      }
      var data = body.data || {};
      var stamp = String(data.generated_at || '');
      renderOverview(data);
      rendered = true;
      setText(byId('dbStamp'), MSG_STAMP_HEAD + stamp + MSG_STAMP_TAIL);
      setText(byId('dbLive'), MSG_LIVE_OK_HEAD + stamp + MSG_LIVE_OK_TAIL);
    })
    .catch(function () {
      setText(byId('dbAlert'), MSG_ALERT_HEAD + MSG_NET);
      failAll(MSG_NET);
    })
    .then(markIdle, markIdle);
}

function init() {
  var btn = byId('dbRefresh');
  if (btn && btn.addEventListener) {
    btn.addEventListener('click', function () { load(); }, false);
  }
  load();
}

init();
})();
