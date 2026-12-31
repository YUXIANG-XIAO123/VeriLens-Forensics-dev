/* API 开放平台页交互：ES5（var/function）、无构建、无外链库、无 innerHTML；每模块独立 try/catch。
   价格与文案单一数据源在 DOM：#pricePlans 的 data-*、data-name 与 #roiAssumption。 */
(function() {
'use strict';
var D = document, W = window;
function q(sel, root) { return Array.prototype.slice.call((root || D).querySelectorAll(sel)); }
function id(x) { return D.getElementById(x); }
function each(list, fn) { for (var i = 0; i < list.length; i++) { fn(list[i], i); } }
function on(t, ev, fn, cap) { if (t && t.addEventListener) { t.addEventListener(ev, fn, !!cap); } }
function txt(el, s) { if (el) { el.textContent = s; } }
function flag(el, name, val) { if (el) { el.classList.toggle(name, !!val); } }
function attr(el, name, val) {
  if (!el) { return; }
  if (val === null) { el.removeAttribute(name); } else { el.setAttribute(name, val); }
}
function safe(name, fn) {
  try { fn(); } catch (err) { if (W.console && W.console.warn) { W.console.warn('[api_docs] ' + name, err); } }
}

/* 复制：Clipboard API 优先，失败退回 textarea + execCommand */
var COPY = '复制';
function copyText(text) {
  return new Promise(function(resolve, reject) {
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
function flash(btn, label, state) {
  if (!btn) { return; }
  if (btn.__t) { clearTimeout(btn.__t); }
  btn.textContent = label;
  btn.classList.remove('is-copied', 'is-failed');
  btn.classList.add(state);
  btn.__t = setTimeout(function() {
    btn.textContent = COPY;
    btn.classList.remove('is-copied', 'is-failed');
    btn.__t = null;
  }, 1500);
}
function runCopy(btn, text) {
  copyText(text).then(
    function() { flash(btn, '已复制', 'is-copied'); },
    function() { flash(btn, '复制失败', 'is-failed'); }
  );
}
function initCopy() {
  each(q('[data-copy]'), function(el) {
    on(el, 'click', function() { runCopy(el, el.getAttribute('data-copy') || ''); });
  });
  each(q('[data-copy-code],[data-copy-target]'), function(btn) {
    on(btn, 'click', function() {
      var sel = btn.getAttribute('data-copy-target'), host = null, code = null;
      if (sel) {
        host = D.querySelector(sel);
      } else {
        host = btn;
        while (host && !/\bcode-block\b/.test(host.className || '')) { host = host.parentNode; }
      }
      code = host && host.querySelector ? host.querySelector('code') : null;
      if (code) { runCopy(btn, code.textContent); }
    });
  });
}

/* 示例代码：__BASE__ 换成当前站点地址 + 环境标签 */
function initBase() {
  var isLocal = ['localhost', '127.0.0.1', '0.0.0.0'].indexOf(location.hostname) !== -1;
  each(q('.code-block'), function(block) {
    var code = block.querySelector('code'), env = block.querySelector('.code__env');
    if (!code) { return; }
    if (env) {
      env.textContent = isLocal ? '本地' : '线上';
      flag(env, 'code__env--online', !isLocal);
      env.title = isLocal ? '当前在本机运行，示例指向本机地址' : '示例指向当前站点';
    }
    code.textContent = code.textContent.split('__BASE__').join(location.origin);
  });
}

/* 四步演示弹层：dialog 语义 / 焦点陷阱 / Esc / 焦点归还 */
function initDemo() {
  var dlg = id('demo'), card = id('demoCard'), trigger = id('demoOpen');
  var prev = id('demoPrev'), next = id('demoNext');
  if (!dlg || !card) { return; }
  var slides = q('.demo__slide', dlg), dots = q('.demo__dot', dlg);
  var idx = 0, last = null, open = false;

  function render() {
    each(slides, function(s, i) {
      var yes = i === idx;
      flag(s, 'is-on', yes);
      attr(s, 'aria-hidden', yes ? null : 'true');
    });
    each(dots, function(d, i) {
      var yes = i === idx;
      flag(d, 'is-on', yes);
      attr(d, 'aria-current', yes ? 'step' : null);
    });
    if (prev) { prev.disabled = idx === 0; }
    if (next) { next.disabled = idx === slides.length - 1; }
  }
  function goTo(t) {
    var n = Math.max(0, Math.min(slides.length - 1, t));
    if (n !== idx) { idx = n; render(); }
  }
  function trap(e) {
    var list = q('button:not([disabled]),[href],[tabindex]:not([tabindex="-1"])', card)
      .filter(function(el) { return el.offsetParent !== null || el === card; });
    if (!list.length) { e.preventDefault(); card.focus(); return; }
    var first = list[0], lastEl = list[list.length - 1], now = D.activeElement;
    if (e.shiftKey) {
      if (now === first || now === card) { e.preventDefault(); lastEl.focus(); }
    } else if (now === lastEl) { e.preventDefault(); first.focus(); }
  }
  function onKey(e) {
    if (e.key === 'Escape' || e.key === 'Esc') { e.preventDefault(); close(); return; }
    if (e.key === 'ArrowRight') { e.preventDefault(); goTo(idx + 1); return; }
    if (e.key === 'ArrowLeft') { e.preventDefault(); goTo(idx - 1); return; }
    if (e.key === 'Tab') { trap(e); }
  }
  function openIt() {
    if (open) { return; }
    open = true;
    last = D.activeElement;
    idx = 0;
    render();
    flag(dlg, 'is-open', true);
    attr(dlg, 'aria-hidden', 'false');
    flag(D.body, 'is-locked', true);
    D.addEventListener('keydown', onKey, true);
    card.focus();
  }
  function close() {
    if (!open) { return; }
    open = false;
    flag(dlg, 'is-open', false);
    attr(dlg, 'aria-hidden', 'true');
    flag(D.body, 'is-locked', false);
    D.removeEventListener('keydown', onKey, true);
    if (last && last !== D.body && last.focus) { last.focus(); } else if (trigger) { trigger.focus(); }
    last = null;
  }

  on(trigger, 'click', openIt);
  on(id('demoClose'), 'click', close);
  on(prev, 'click', function() { goTo(idx - 1); });
  on(next, 'click', function() { goTo(idx + 1); });
  each(dots, function(dot) {
    on(dot, 'click', function() { goTo(parseInt(dot.getAttribute('data-index'), 10) || 0); });
  });
  on(dlg, 'click', function(e) { if (e.target === dlg) { close(); } });
}

/* 互斥按钮组：radios / tabs 共用（←→ Home End + roving tabindex） */
function roving(items, stateAttr, onSelect) {
  var cur = 0, i;
  for (i = 0; i < items.length; i++) {
    if (items[i].getAttribute(stateAttr) === 'true') { cur = i; break; }
  }
  function select(target, focus) {
    cur = Math.max(0, Math.min(items.length - 1, target));
    for (var k = 0; k < items.length; k++) {
      var yes = k === cur;
      items[k].setAttribute(stateAttr, yes ? 'true' : 'false');
      items[k].setAttribute('tabindex', yes ? '0' : '-1');
      flag(items[k], 'is-on', yes);
    }
    if (focus) { items[cur].focus(); }
    if (onSelect) { onSelect(cur); }
  }
  function keys(e) {
    var n = items.length, next = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { next = (cur + 1) % n; }
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { next = (cur - 1 + n) % n; }
    else if (e.key === 'Home') { next = 0; }
    else if (e.key === 'End') { next = n - 1; }
    if (next === null) { return; }
    e.preventDefault();
    select(next, true);
  }
  each(items, function(item, k) {
    on(item, 'click', function() { select(k, false); });
    on(item, 'keydown', keys);
  });
  return { select: select, index: function() { return cur; } };
}

/* 场景选择器：第 1 条同时硬编码在 HTML（逐字一致） */
var SCENES = [
  { kernel: 'ui_unet（kernel=auto 时由系统推荐，最终由你确认）',
    gets: '0–100 可疑度与风险档（低/轻度/中/高/严重/未知）；可疑区域框、掩膜、热力图；一句话结论与下一步建议',
    promise: '训练分布内 94%（历史数据，当前权重下不可复跑）；跨设备 holdout 19%；128 张未篡改手机截图中「中」及以上 12 张',
    avoid: '换设备或重压缩过的图；深色主题、横屏、平板未验证；人脸换脸与整图 AI 生成不在这个内核里' },
  { kernel: 'ui_unet（截图形态）',
    gets: '上面那些，另加证据解读：可用（仅供辅助筛查）/ 受限（需人工复核）/ 不可用（不能据此判断），附解读理由与限制',
    promise: '只判图像层面有没有篡改线索；不核验交易事实、不查库、不对接工商与运营商',
    avoid: '手机翻拍屏幕、纸张拍照、复印件（属文档域或未验证）；同图复制（copy-move）不适用' },
  { kernel: 'doc_unet（实验性）',
    gets: '目前只有研究口径的分数',
    promise: '检出率 36–61%，跨风格 holdout 失效；不对外售卖，只接评测合作',
    avoid: '任何生产环境。写这句是为了让你不用再问一遍' },
  { kernel: 'traditional（拼接）+ ui_unet（截图域）',
    gets: '拼接痕迹的可疑区域热力图；截图域的可疑度与档位',
    promise: '拼接类有反应；同图复制不适用；自然照片域为能力包，实测波动，需专项评估',
    avoid: '判断「内容是否失实」——我们只看图有没有被改，不看它说了什么' },
  { kernel: 'auto（先识别域，再挂内核）',
    gets: '结论、定位、证据解读，以及可导出的 PDF 报告（标注内核；判读参数偏离默认时另附参数行）',
    promise: '输出是技术线索，不是结论；不替代内部调查程序',
    avoid: '需要「出具结论」的场合；报告不是司法鉴定意见书' }
];
var SCENE_IDS = ['sceneKernel', 'sceneGets', 'scenePromise', 'sceneAvoid'];
var SCENE_KEYS = ['kernel', 'gets', 'promise', 'avoid'];

function initScene() {
  var root = D.querySelector('[data-scene]');
  if (!root) { return; }
  var buttons = q('[role="radio"]', root);
  if (!buttons.length) { return; }
  function paint(i) {
    var item = SCENES[i];
    if (!item) { return; }
    for (var k = 0; k < SCENE_IDS.length; k++) { txt(id(SCENE_IDS[k]), item[SCENE_KEYS[k]]); }
  }
  paint(roving(buttons, 'aria-checked', paint).index());
}

/* 快速开始 Tab（JS 未跑时三段都展开） */
function initTabs() {
  var root = D.querySelector('.qs[data-tabs]');
  if (!root) { return; }
  var tabs = q('.qs__tab', root), panels = q('.qs__panel', root);
  if (!tabs.length || !panels.length) { return; }
  function show(i) {
    for (var k = 0; k < panels.length; k++) { panels[k].hidden = k !== i; }
  }
  var group = roving(tabs, 'aria-selected', show);
  flag(root, 'is-ready', true);
  show(group.index());
}

/* TOC 滚动高亮：最后一个越过阈值的目标 */
function initToc() {
  var toc = id('toc');
  if (!toc) { return; }
  var targets = [], actives = [];
  each(q('a[href^="#"]', toc), function(a) {
    var el = id(a.getAttribute('href').slice(1));
    if (el) { targets.push(el); actives.push(a); }
  });
  if (!targets.length) { return; }
  var ticking = false;
  function update() {
    var line = (toc.offsetHeight || 52) + 24, best = 0, k;
    for (k = 0; k < targets.length; k++) {
      if (targets[k].getBoundingClientRect().top <= line) { best = k; }
    }
    for (k = 0; k < actives.length; k++) {
      var yes = k === best;
      flag(actives[k], 'is-on', yes);
      attr(actives[k], 'aria-current', yes ? 'true' : null);
    }
    ticking = false;
  }
  function onScroll() {
    if (ticking) { return; }
    ticking = true;
    (W.requestAnimationFrame || function(fn) { return setTimeout(fn, 16); })(update);
  }
  if (W.addEventListener) { W.addEventListener('scroll', onScroll, { passive: true }); }
  on(W, 'resize', onScroll);
  update();
}

/* 用量估算器：cost = monthly + max(0, V - included) * overage */
var PRIVATE_BREAKEVEN = 33000, MAX_V = 1000000;
function toNumber(raw) {
  if (raw === null || raw === undefined) { return NaN; }
  var t = String(raw).replace(/,/g, '').replace(/^\s+|\s+$/g, '');
  if (t === '') { return NaN; }
  var v = parseFloat(t);
  return isFinite(v) ? v : NaN;
}
function fmtInt(v) { return String(Math.round(isFinite(v) ? v : 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
function fmtMoney(v, d) {
  var n = isFinite(v) ? v : 0;
  var p = Math.abs(n).toFixed(typeof d === 'number' ? d : 0).split('.');
  return (n < 0 ? '-' : '') + '¥' + p[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (p[1] ? '.' + p[1] : '');
}
/* 金额：整元显示整元；<100 元且有角分则到分（V=1 的 0.50 不变 ¥1） */
function money(v) {
  var n = isFinite(v) ? v : 0;
  var frac = Math.abs(n - Math.round(n)) > 1e-9;
  return fmtMoney(n, frac && Math.abs(n) < 100 ? 2 : 0);
}
function fmtUnit(v) {
  var s = fmtMoney(v, 4);
  if (s.indexOf('.') === -1) { return s + '.00'; }
  s = s.replace(/0+$/, '');
  if (/\.$/.test(s)) { return s + '00'; }
  return /\.\d$/.test(s) ? s + '0' : s;
}

function readPlans() {
  var root = id('pricePlans'), assumption = id('roiAssumption');
  if (!root) { return null; }
  var tiers = ['metered', 'team', 'business'], plans = {}, names = {}, total = 0;
  var trialInc = NaN, yearLow = NaN, yearHigh = NaN;
  each(q('.price__card', root), function(card) {
    var tier = card.getAttribute('data-tier') || '';
    var name = card.getAttribute('data-name') || '';
    if (!tier) { return; }
    if (name) { names[tier] = name; }
    if (tier === 'private') {
      yearLow = toNumber(card.getAttribute('data-year-low'));
      yearHigh = toNumber(card.getAttribute('data-year-high'));
      return;
    }
    if (tier === 'trial') { trialInc = toNumber(card.getAttribute('data-included')); return; }
    if (tiers.indexOf(tier) === -1) { return; }
    var monthly = toNumber(card.getAttribute('data-monthly'));
    var included = toNumber(card.getAttribute('data-included'));
    var overage = toNumber(card.getAttribute('data-overage'));
    if (!isFinite(monthly) || !isFinite(included) || !isFinite(overage)) { return; }
    if (monthly < 0 || included < 0 || overage < 0 || !name) { return; }
    plans[tier] = { tier: tier, name: name, monthly: monthly, included: included, overage: overage };
    total += 1;
  });
  if (total !== tiers.length || !names.trial || !names.private) { return null; }
  if (!(yearLow > 0) || !(yearHigh >= yearLow) || !(trialInc > 0)) { return null; }
  var hLow = NaN, hHigh = NaN;
  if (assumption) {
    hLow = toNumber(assumption.getAttribute('data-human-low'));
    hHigh = toNumber(assumption.getAttribute('data-human-high'));
  }
  if (!(hLow > 0) || !(hHigh >= hLow)) { return null; }
  return { plans: plans, order: tiers, names: names, trialInc: trialInc,
    yearLow: yearLow, yearHigh: yearHigh, hLow: hLow, hHigh: hHigh };
}

function cost(plan, v) { return plan.monthly + Math.max(0, v - plan.included) * plan.overage; }

/* 推荐档：月费最小者，同价优先低档（按量 → 团队 → 业务） */
function recommend(v, isPrivate, data) {
  if (isPrivate) { return { tier: 'private', name: data.names.private, cost: NaN }; }
  if (!(v > 0)) { return { tier: 'none', name: '', cost: NaN }; }
  if (v <= data.trialInc) { return { tier: 'trial', name: data.names.trial, cost: 0 }; }
  var best = null, bestCost = Infinity, i;
  for (i = 0; i < data.order.length; i++) {
    var plan = data.plans[data.order[i]];
    var c = cost(plan, v);
    if (c < bestCost - 1e-9) { bestCost = c; best = plan; }
  }
  return { tier: best.tier, name: best.name, cost: bestCost };
}

function initEstimator() {
  var root = id('estimator'), input = id('estVolume'), pBox = id('estPrivate'), resetBtn = id('estReset');
  if (!root || !input) { return; }
  var out = { plan: id('estPlan'), monthly: id('estMonthly'), unit: id('estUnit'),
    saving: id('estSaving'), human: id('estHuman'), summary: id('estSummary'), note: id('estNote') };
  var data = readPlans();
  if (!data) {
    flag(root, 'is-off', true);
    txt(out.note, '价格数据读取失败，估算器已停用（页面上的价目卡仍然有效）');
    return;
  }
  function render() {
    var raw = Math.floor(toNumber(input.value));
    var valid = isFinite(raw) && raw >= 0;
    var v = valid ? Math.min(raw, MAX_V) : 0;
    var metered = cost(data.plans.metered, v);
    var notes = [], monthly = '—', unit = '—', saving = '—', human = '—', summary = '';
    var pick, planCost, eqLow, eqHigh;

    if (!valid || v <= 0) {
      txt(out.plan, '—'); txt(out.monthly, '—'); txt(out.unit, '—');
      txt(out.saving, '—'); txt(out.human, '—');
      txt(out.note, '先填一个月调用量');
      txt(out.summary, '先填一个月调用量，这里会算出三档月费与折合单次。');
      return;
    }

    var hRange = fmtMoney(v * data.hLow) + '–' + fmtMoney(v * data.hHigh);
    /* 按量↔团队临界点由 DOM 单价推出（当前 = 3,000 次/月） */
    var crossMetered = Math.round(data.plans.team.monthly / data.plans.metered.overage);
    human = '人工 ' + hRange;
    pick = recommend(v, !!(pBox && pBox.checked), data);

    if (pick.tier === 'private') {
      eqLow = data.yearLow / 12;
      eqHigh = data.yearHigh / 12;
      planCost = eqHigh;
      var years = fmtMoney(data.yearLow) + '–' + fmtMoney(data.yearHigh);
      var eqMonths = fmtMoney(eqLow) + '–' + fmtMoney(eqHigh);
      monthly = '年 ' + years + '（等效月 ' + eqMonths + '）';
      unit = fmtMoney(data.yearLow / 12 / v, 2) + '–' + fmtMoney(data.yearHigh / 12 / v, 2);
      /* 私有化按年授权：基准取三档云套餐里最便宜的一档；比它贵就写「多」不写「省」 */
      var cloudMin = Math.min(metered, cost(data.plans.team, v), cost(data.plans.business, v));
      saving = eqHigh > cloudMin
        ? '—（比云端最低方案多 ' + fmtMoney(eqHigh - cloudMin) + ' 起）'
        : '比云端最低方案省 ' + fmtMoney(cloudMin - eqHigh) + '–' + fmtMoney(cloudMin - eqLow);
      summary = '每月 ' + fmtInt(v) + ' 次：' + pick.name + '，年授权 ' + years +
        '，等效月 ' + eqMonths + '；等效 ' + unit + '/次。';
      notes.push('年授权 ' + years + '（不含硬件与实施），等效月 ' + eqMonths + '。');
      if (v < PRIVATE_BREAKEVEN) { notes.push('这个量下私有化通常比云端套餐贵，建议先按量或套餐。'); }
    } else {
      planCost = pick.cost;
      monthly = money(pick.cost);
      unit = fmtUnit(pick.cost / v);
      saving = pick.tier === 'metered' ? '—' : money(Math.max(0, metered - pick.cost));
      if (pick.tier === 'metered') {
        notes.push(v === crossMetered
          ? '临界：与团队版同价（' + fmtMoney(cost(data.plans.team, v)) + '）；' +
            fmtInt(crossMetered) + ' 次/月是分界，高于它团队版更省。'
          : fmtInt(crossMetered) + ' 次/月是分界：高于它，团队版更省。');
      } else if (pick.tier === 'team') {
        notes.push('比按量省 ' + money(Math.max(0, metered - pick.cost)));
      } else if (pick.tier === 'business') {
        notes.push(v > 200000 ? '这个量建议年度框架或私有化，面议；单实例不适合，需评估部署方式。'
          : '超出部分 ' + fmtMoney(data.plans.business.overage, 2) + '/次');
      } else {
        notes.push('内测额度内；转正式用量再看下面三档');
      }
      summary = '每月 ' + fmtInt(v) + ' 次，按示意价最省的是' + pick.name + '：' + money(pick.cost) +
        '/月，折合 ' + fmtUnit(pick.cost / v) + '/次；同样的量人工逐张看约 ' + hRange + '。';
    }

    if (v * data.hLow - planCost <= 0) {
      human = '—';
      notes.push('这个量下 API 不比人工便宜，请核对假设');
    } else {
      human += '（比方案贵 ' + fmtMoney(v * data.hLow - planCost) + '–' +
        fmtMoney(v * data.hHigh - planCost) + '）';
    }
    if (valid && raw > MAX_V) { notes.push('已按上限 1,000,000 次/月计算'); }

    txt(out.plan, pick.name || '—');
    txt(out.monthly, monthly);
    txt(out.unit, unit);
    txt(out.saving, saving);
    txt(out.human, human);
    txt(out.summary, summary);
    txt(out.note, notes.join('；'));
  }

  on(input, 'input', render);
  on(input, 'change', render);
  on(pBox, 'change', render);
  each(q('[data-preset]', root), function(btn) {
    on(btn, 'click', function() { input.value = btn.getAttribute('data-preset') || ''; render(); });
  });
  on(resetBtn, 'click', function() {
    input.value = input.getAttribute('data-default') || '10000';
    if (pBox) { pBox.checked = false; }
    render();
  });
  render();
}

/* 横滚引导：容器真能横滚时才亮提示（竞品表 + 移动端目录） */
function initScrollHints() {
  var toc = id('toc');
  var tocList = toc ? toc.querySelector('.toc__list') : null;
  var wraps = q('.vs__wrap');
  function sync() {
    each(wraps, function (w) {
      flag(w.parentNode, 'is-scrollable', w.scrollWidth > w.clientWidth + 1);
    });
    if (toc && tocList) {
      flag(toc, 'is-scrollable', tocList.scrollWidth > tocList.clientWidth + 1);
    }
  }
  each(wraps, function (w) { on(w, 'scroll', sync); });
  on(tocList, 'scroll', sync);
  on(W, 'resize', sync);
  sync();
}
function initAll() {
  safe('initBase', initBase);
  safe('initCopy', initCopy);
  safe('initDemo', initDemo);
  safe('initScene', initScene);
  safe('initTabs', initTabs);
  safe('initToc', initToc);
  safe('initScrollHints', initScrollHints);
  safe('initEstimator', initEstimator);
}
if (D.readyState === 'loading') { D.addEventListener('DOMContentLoaded', initAll, false); } else { initAll(); }
})();
