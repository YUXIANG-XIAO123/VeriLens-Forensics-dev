/* ============================================================================
   VeriLens · 明鉴 — 鉴定工作台前端（Issue #140）· 共享逻辑
   调用后端接口；不自算任何分数与档位（分数 / 档位 / 结论一律取后端返回值）。
   2026-10-12：待复核改走后端队列（/api/review/queue），不再用浏览器会话存储。
   全局命名空间：window.RV
   ========================================================================= */
(function (global) {
  "use strict";

  var LAST_KEY = "verilens:last-analysis:v4";  // v4：2026-11-20 结果新增定位框坐标，旧缓存没有，作废
  /* 2026-10-12：原 LOG_KEY（sessionStorage 会话记录）已废弃 —— 待复核改走后端队列接口 */
  var KERNEL_INDEX = {};
  /* 通用模式默认展开哪一块（2026-12-31，F03）：定位证据图 —— 「改在哪」是普通人最先想看的 */
  var DEFAULT_GATE = "evidence";

  /* ------------------------------------------------------------------ 基础 */
  function esc(s) {
    var d = document.createElement("div");
    d.textContent = (s === null || s === undefined) ? "" : String(s);
    return d.innerHTML;
  }

  function fmtSize(b) {
    if (b === null || b === undefined) return "—";
    if (b < 1024) return b + " B";
    if (b < 1048576) return (b / 1024).toFixed(1) + " KB";
    return (b / 1048576).toFixed(1) + " MB";
  }

  function getJSON(url) {
    return fetch(url, { headers: { Accept: "application/json" } }).then(function (r) {
      return r.json().catch(function () { return { success: false, message: "HTTP " + r.status }; });
    });
  }

  function postForm(url, form, signal) {
    var opts = { method: "POST", body: form };
    if (signal) opts.signal = signal;
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return { success: false, message: "HTTP " + r.status }; });
    });
  }

  function postJSON(url, obj, signal) {
    var opts = {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(obj)
    };
    if (signal) opts.signal = signal;
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return { success: false, message: "HTTP " + r.status }; });
    });
  }

  /* ------------------------------------------------------------ 请求超时（F21）
     分析是同步长任务：服务还在算的时候，界面不能永远停在「分析中…」。
     180 秒没返回就按超时处理（AbortController 可用时同时把请求真的取消掉，
     不可用时只是不再等待 —— 不能让等待本身变成无解的死等）。 */
  var ANALYZE_TIMEOUT_MS = 180000;
  var ANALYZE_TIMEOUT_MSG = "分析超时（180 秒未返回）：服务可能仍在计算或已无响应，请稍后重试，"
    + "或到运行状态查看内核就绪情况";

  function withTimeout(promise, ms, msg, ctrl) {
    return new Promise(function (resolve, reject) {
      var settled = false;
      var timer = setTimeout(function () {
        if (settled) return;
        settled = true;
        if (ctrl && ctrl.abort) { try { ctrl.abort(); } catch (e) { /* 已结束的请求忽略 */ } }
        reject(new Error(msg || "请求超时"));
      }, ms);
      promise.then(function (v) {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve(v);
      }, function (e) {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        reject(e);
      });
    });
  }

  /* 后端绝对产物路径 → 可访问媒体 URL（与既有报告页口径一致） */
  function mediaUrl(p) {
    if (!p) return null;
    var parts = String(p).split(/[\\/]/);
    var kind = parts.filter(function (s) { return s === "masks" || s === "heatmaps"; })[0];
    if (!kind) return null;
    return "/media/artifacts/" + kind + "/" + encodeURIComponent(parts[parts.length - 1]);
  }

  function origUrl(image) {
    if (!image || !image.case_id || !image.filename) return null;
    return "/media/uploads/" + encodeURIComponent(image.case_id) + "/" + encodeURIComponent(image.filename);
  }

  /* 风险档 → ak-status 修饰符（低/轻度用信息色，中/高/严重逐级升级） */
  function riskModifier(level) {
    if (level === "高" || level === "严重") return "ak-status--critical";
    if (level === "中") return "ak-status--warning";
    if (level === "轻度") return "";
    return "ak-status--offline";
  }

  function typeText(typeSeg) {
    var CN = {
      copy_move: "同图复制", splice: "拼接", inpaint: "修补填充",
      insertion: "插入", replacement: "替换", recompress: "重压缩"
    };
    var t = typeSeg && typeSeg.type;
    if (!t || t === "unknown") return "无法判定类型";
    var s = CN[t] || t;
    if (typeSeg && typeof typeSeg.confidence === "number") {
      s += "，置信度 " + Math.round(typeSeg.confidence * 100) + "%";
    }
    return s;
  }

  /* 方法与图像类型的中文说法（2026-11-20：界面上不再出现 stable / ui 这类内部值） */
  function maturityText(m) {
    var CN = { stable: "方法成熟度：稳定", experimental: "方法成熟度：试验中", beta: "方法成熟度：测试中" };
    return CN[m] || "方法成熟度：—";
  }
  function domainText(d) {
    var CN = { ui: "截图", doc: "文档", photo: "自然照片", splice: "拼接图" };
    return CN[d] || d || "—";
  }

  /* ------------------------------------------------------------------ 会话 */
  function storeAnalysis(data) {
    try { sessionStorage.setItem(LAST_KEY, JSON.stringify(data)); } catch (e) { /* 忽略配额异常 */ }
  }

  /* ------------------------------------------------------------------ 运行历史（本地）
     2026-11-20：专业模式要「本次 vs 上次」。只存摘要、按 sha256 归组、最多 30 条，
     不写服务端、不参与判分，删掉浏览器数据即清空。 */
  var HIST_KEY = "verilens:run-history:v1";
  var HIST_MAX = 30;

  function readHistory() {
    try {
      var arr = JSON.parse(localStorage.getItem(HIST_KEY) || "[]");
      return Array.isArray(arr) ? arr : [];
    } catch (e) { return []; }
  }

  function prevRun(sha) {
    if (!sha) return null;
    var arr = readHistory();
    for (var i = arr.length - 1; i >= 0; i--) {
      if (arr[i] && arr[i].sha === sha) return arr[i];
    }
    return null;
  }

  function pushHistory(data) {
    var img = (data && data.image) || {};
    var f = (data && data.final) || {};
    if (!img.sha256) return;
    var arr = readHistory();
    arr.push({
      sha: img.sha256, score: f.score, band: f.risk_level,
      channel: f.final_channel, kernel: data && data.kernel_used, ts: Date.now()
    });
    if (arr.length > HIST_MAX) arr = arr.slice(arr.length - HIST_MAX);
    try { localStorage.setItem(HIST_KEY, JSON.stringify(arr)); } catch (e) { /* 忽略 */ }
  }

  /* 导出本次结果（JSON）与摘要文本（复制到剪贴板用） */
  function exportJSON(data) {
    if (!data) return false;
    var img = data.image || {};
    var name = "verilens-" + String(img.sha256 || "result").slice(0, 8) + ".json";
    var blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
    return true;
  }

  function summaryText(data) {
    if (!data) return "";
    var f = data.final || {}, img = data.image || {};
    var CH = { deep: "模型检测", fused: "综合判断", traditional: "规则检测" };
    var lines = [
      "明鉴 VeriLens · 检测摘要",
      "文件：" + (img.original_name || img.filename || "—"),
      "可疑度：" + (f.score == null ? "—" : f.score) + " / 100（" + (f.risk_level || "—") + "）",
      "结论：" + (f.conclusion || "—"),
      "检测方法：" + (CH[f.final_channel] || "—"),
      "建议：" + (f.advice || "—"),
      "SHA256：" + (img.sha256 || "—")
    ];
    return lines.join("\n");
  }

  /* 老路子（选中 + execCommand）：剪贴板 API 不可用或被拒时兜底。
     两种常见失败场景：① 用 http 打开（剪贴板 API 只在安全上下文可用）；
     ② 用户/浏览器拒绝了权限。这两种情况下 writeText 要么不存在、要么 reject，
     以前直接返回 false，用户只看到「复制失败」—— 现在再试一次老办法。 */
  function legacyCopy(text) {
    var ta = null;
    var ok = false;
    try {
      ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.top = "-1000px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { ta.setSelectionRange(0, text.length); } catch (e) { /* 个别浏览器不支持 */ }
      ok = !!document.execCommand("copy");
    } catch (e2) {
      ok = false;
    } finally {
      /* 临时节点一定要清掉，否则 body 里会攒下一堆隐藏 textarea */
      if (ta && ta.parentNode) ta.parentNode.removeChild(ta);
    }
    return ok;
  }

  function copyText(text) {
    if (!text) return Promise.resolve(false);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () {
        return legacyCopy(text);      /* 被拒（无权限 / 非安全上下文）→ 回退老办法 */
      });
    }
    return Promise.resolve(legacyCopy(text));
  }

  /* ------------------------------------------------------------ 快捷复制动作（B3）
     卡片上的「复制链接 / 复制 SHA256」共用这一对函数：只做复制与文案反馈，
     不碰任何判定逻辑。反馈写在按钮自己身上（1.2 秒后还原），同时在
     role="status" 的播报区说一句（读屏用户也能得到结果）。 */
  function announce(text) {
    var box = document.getElementById("rvCopyStatus");
    if (!box) {
      box = document.createElement("span");
      box.id = "rvCopyStatus";
      box.className = "rv-sr";
      box.setAttribute("role", "status");
      box.setAttribute("aria-live", "polite");
      document.body.appendChild(box);
    }
    box.textContent = text;
  }

  function copyButtonHtml(text, label, ariaLabel) {
    return '<button type="button" class="rv-icobtn" data-copy="' + esc(text)
      + '" data-copy-label="' + esc(label) + '" aria-label="' + esc(ariaLabel || label)
      + '">' + esc(label) + '</button>';
  }

  function bindCopy(root) {
    if (!root) return;
    Array.prototype.forEach.call(root.querySelectorAll("[data-copy]"), function (btn) {
      if (btn.dataset.bound) return;
      btn.dataset.bound = "1";
      btn.addEventListener("click", function (ev) {
        ev.stopPropagation();
        var label = btn.dataset.copyLabel || btn.textContent;
        copyText(btn.dataset.copy).then(function (ok) {
          btn.textContent = ok ? "已复制" : "复制失败";
          announce(ok ? "已复制到剪贴板" : "复制失败，请手动选择文本复制");
          setTimeout(function () { btn.textContent = label; }, 1200);
        });
      });
    });
  }

  function readAnalysis() {
    try { return JSON.parse(sessionStorage.getItem(LAST_KEY) || "null"); } catch (e) { return null; }
  }
  /* 2026-10-12：待复核改走后端队列（Issue #140 遗留项）—— 服务端持久化，
     跨会话 / 跨设备可见；收录口径（风险档 中/高/严重）与同一张图只保留一条
     均由服务端校验，前端不做过滤。
     2026-12-31（F05）：改打 /api/review/queue/sync —— 同一入口同时负责
     「档位 ≥ 中 → 入队 / 更新」与「降到中以下 → 失效处理」（服务端判）。 */
  function addReview(entry) {
    // 失败不阻塞主流程：分析已成功，仅队列记录缺失
    return postJSON("/api/review/queue/sync", entry).catch(function () { return null; });
  }
  /* 2026-12-31（F08）：返回 {ok, items, message} —— 调用方必须能区分
     「读取失败」与「确实没有记录」，不能再把两者都渲染成空列表。 */
  function listReview() {
    return getJSON("/api/review/queue").then(function (d) {
      if (d && d.success && d.data && d.data.items) {
        return { ok: true, items: d.data.items, message: "" };
      }
      return { ok: false, items: [], message: (d && d.message) || "待复核列表读取失败" };
    }).catch(function () {
      return { ok: false, items: [], message: "待复核列表读取失败" };
    });
  }
  /* 2026-11-26：人工复核结论（维持 / 推翻 / 无法判断 + 理由 + 复核人），条目保留。 */
  function reviewQueue(itemId, body) {
    return postJSON("/api/review/queue/" + encodeURIComponent(itemId) + "/review", body)
      .catch(function () { return { success: false, message: "网络异常" }; });
  }
  function removeReview(itemId) {
    return fetch("/api/review/queue/" + encodeURIComponent(itemId), { method: "DELETE" })
      .then(function (r) { return r.json().catch(function () { return { success: false }; }); });
  }

  /* ------------------------------------------------------------------ 内核清单 */
  function loadKernels() {
    return getJSON("/api/kernels").then(function (d) {
      var list = (d && d.success && d.data && d.data.kernels) || [];
      KERNEL_INDEX = {};
      list.forEach(function (k) { KERNEL_INDEX[k.provider] = k; });
      return list;
    }).catch(function () { return []; });
  }

  /* 内核未登记在 /api/kernels 时的兜底显示名（避免界面出现 traditional / ui_unet 这类代码） */
  var PROVIDER_CN = {
    traditional: "规则定位",
    open_vmunet: "VM-UNet",
    ui_unet: "手机截图（深度模型）",
    doc_unet: "文档（深度模型）",
    dfst: "自然照片（深度模型）",
    daily_image: "自然照片",
    ai_generated: "AI 生成鉴别"
  };

  function kernelLabel(provider) {
    if (!provider) return "未执行";
    var k = KERNEL_INDEX[provider];
    if (k) return k.note ? (k.label + "（" + k.note + "）") : k.label;
    return PROVIDER_CN[provider] || provider;
  }

  /* 最终分取自哪条通道（final_channel）→ 界面中文；缺失时显式「—」，不猜 */
  var CHANNEL_CN = { deep: "模型检测", fused: "综合判断", traditional: "规则检测" };
  function channelLabel(ch) {
    return CHANNEL_CN[ch] || "—";
  }

  /* 适用域声明：一律取内核自述 scope_note；未登记时如实兜底（不硬编码映射表） */
  function scopeNote(provider) {
    var k = KERNEL_INDEX[provider];
    return (k && k.scope_note) ? k.scope_note : "未登记适用范围";
  }

  /* 该内核是否吃判读参数（报告 F09）：口径来自 /api/kernels 的 accepts_params，
     前端不维护 provider 名单。未登记 / 缺字段 → 按「支持」处理（保守，不误伤可调参数的内核）。 */
  function paramsSupported(provider) {
    if (!provider) return true;
    var k = KERNEL_INDEX[provider];
    if (!k) return true;
    return k.accepts_params !== false;
  }

  /* ------------------------------------------------------------------ 四问渲染 */
  function noteBlock(kind, code, title, message) {
    return '<div class="ak-notice' + (kind ? " ak-notice--" + kind : "") + '">'
      + '<div class="ak-notice__code">' + esc(code) + '</div>'
      + '<div class="ak-notice__body"><strong class="ak-notice__title">' + esc(title) + '</strong>'
      + '<p class="ak-notice__message">' + esc(message) + '</p></div></div>';
  }

  function renderEvidenceImage(deep, trad, fin, img) {
    /* 2026-10-30（#186）：定位与判分同源 —— final 由传统分决定时，证据图取传统通道 */
    var loc = (fin && fin.localization) || null;
    /* 2026-12-31（F10）：面向用户的说法统一成「模型定位 / 规则定位」，
       不再出现「深度内核 / 传统线索」这类内部叫法。 */
    var srcName = (loc && loc.source === "traditional") ? "规则定位" : "模型定位";
    var primary = (loc && loc.source === "traditional") ? (trad || {}) : (deep || {});
    var mask = mediaUrl(primary.mask_path);
    var heat = mediaUrl(primary.heatmap_path)
      || mediaUrl(deep && deep.heatmap_path) || mediaUrl(trad && trad.heatmap_path);
    var out = '';
    /* 2026-11-20：原图上把「最可能改动的区域」框出来，普通人不用看掩膜也看得懂 */
    var boxes = (loc && loc.boxes) || [];
    var orig = origUrl(img);
    /* 宽高由后端给出，给 <img> 预留位置，图加载完不再把版面顶下去 */
    var dim = (img && img.width && img.height)
      ? ' width="' + esc(img.width) + '" height="' + esc(img.height) + '"'
      : '';
    if (orig && boxes.length) {
      /* 掩膜取框 = 改动区域；热图兜底取框 = 模型关注区域，用虚线区分，别混为一谈 */
      var byHeat = (loc.boxes_from === "heatmap");
      var rects = boxes.map(function (b) {
        return '<rect x="' + (Number(b.x) || 0) + '" y="' + (Number(b.y) || 0)
          + '" width="' + (Number(b.w) || 0) + '" height="' + (Number(b.h) || 0)
          + '" vector-effect="non-scaling-stroke"></rect>';
      }).join("");
      var origCap = "原图 · " + (byHeat
        ? "红框为热图强度最高的区域（参考，不作为改动区域认定）"
        : "红框为系统认为最可能被改动的区域（按可能性排序）");
      /* 2026-12-22：原图与红框同包一层 .rv-markwrap —— 图按视口限高后红框仍贴着图走；
         图可点开灯箱看原尺寸（data-preview 由 index.html 的 resultBox 委托绑定） */
      out += '<figure class="rv-fig--wide"><div class="rv-frame rv-frame--marked">'
        + '<div class="rv-markwrap">'
        + '<img src="' + esc(orig) + '"' + dim + ' alt="原图（标出可能改动的区域）"'
        + ' data-preview="' + esc(orig) + '" data-caption="' + esc(origCap) + '" title="点击放大">'
        + '<svg class="rv-marks' + (byHeat ? " rv-marks--ref" : "") + '" viewBox="0 0 1 1"'
        + ' preserveAspectRatio="none" aria-hidden="true">'
        + rects + '</svg></div></div>'
        + '<figcaption>' + esc(origCap) + '</figcaption></figure>';
    }
    if (mask) {
      var maskCap = esc(srcName) + ' 掩膜（改动区域定位图）';
      out += '<figure><div class="rv-frame"><img src="' + esc(mask) + '"' + dim + ' alt="掩膜定位图"'
        + ' data-preview="' + esc(mask) + '" data-caption="' + maskCap + '" title="点击放大"></div>'
        + '<figcaption>' + maskCap + '</figcaption></figure>';
    }
    if (heat) {
      var heatCap = esc(srcName) + ' 热力图（可疑度分布）';
      out += '<figure><div class="rv-frame"><img src="' + esc(heat) + '"' + dim + ' alt="热力图"'
        + ' data-preview="' + esc(heat) + '" data-caption="' + heatCap + '" title="点击放大"></div>'
        + '<figcaption>' + heatCap + '</figcaption></figure>';
    }
    if (!out) {
      out = '<div class="rv-empty">本次未产出证据图。</div>';
    }
    return '<div class="rv-figs">' + out + '</div>';
  }

  function renderMethodNote(mn) {
    if (!mn || !mn.available) {
      return '<div class="rv-empty">本次未生成篡改手法说明。</div>';
    }
    var out = '<p class="rv-headline">' + esc(mn.headline || "—") + '</p>';
    if (mn.note) out += '<p class="rv-note">' + esc(mn.note) + '</p>';
    if (mn.evidence && mn.evidence.length) {
      out += '<span class="rv-eyebrow">证据要点</span><ul class="rv-list">';
      mn.evidence.forEach(function (s, i) {
        out += '<li><span class="rv-list__no">' + String(i + 1).padStart(2, "0") + '</span><span>' + esc(s) + '</span></li>';
      });
      out += '</ul>';
    }
    if (mn.limits && mn.limits.length) {
      out += '<span class="rv-eyebrow rv-sub">本次限制</span><div class="ak-notice-stack">';
      mn.limits.forEach(function (s, i) {
        out += noteBlock(i === 0 ? "warning" : "", "L" + (i + 1), "限制 " + (i + 1), s);
      });
      out += '</div>';
    }
    if (mn.caveat) out += '<p class="rv-hint">' + esc(mn.caveat) + '</p>';
    return out;
  }

  // Q4 证据解读（2026-10-30 · Issue #188 规格 v1.2）
  //   主卡：能不能用 / 下一步 / 不能推出什么；技术依据折叠但入口常驻。
  //   文案全部来自后端 final.reading，前端不做任何推断或改写。
  function renderReading(rd) {
    if (!rd || !rd.headline) {
      return '<div class="rv-empty">本次未生成证据解读。</div>';
    }
    // #200：三档用「图标 + 文字 + 边框样式」三重区分，不单靠颜色（灰度打印亦可分辨）。
    var tier = rd.usability === "usable" ? "usable"
      : rd.usability === "unusable" ? "unusable" : "limited";
    var meta = {
      usable: { icon: "✓", label: "可用", hint: "仅供辅助筛查" },
      limited: { icon: "◐", label: "受限", hint: "需人工复核" },
      unusable: { icon: "✕", label: "不可用", hint: "不能据此判断" }
    }[tier];
    var out = '<div class="rv-read rv-read--' + tier + '">'
      + '<div class="rv-read__head">'
      + '<span class="rv-read__status">'
      + '<span class="rv-read__icon" aria-hidden="true">' + meta.icon + '</span>'
      + '<span class="rv-read__status-label">' + esc(meta.label) + '</span>'
      + '<span class="rv-read__status-hint">' + esc(meta.hint) + '</span>'
      + '</span></div>'
      + '<p class="rv-read__headline">' + esc(rd.headline) + '</p>'
      + '<p class="rv-read__next"><span class="rv-read__label">下一步</span><span>'
      + esc(rd.next_step) + '</span></p>';
    if (rd.limits && rd.limits.length) {
      out += '<div class="rv-read__limits rv-pro"><span class="rv-read__label">不能推出</span><ul>';
      rd.limits.forEach(function (s) {
        out += '<li>' + esc(s) + '</li>';
      });
      out += '</ul></div>';
    }
    if (rd.basis && rd.basis.length) {
      out += '<details class="rv-read__basis rv-pro">'
        + '<summary>技术依据（本次）<span class="rv-read__basis-hint"></span></summary>'
        + '<ul class="rv-list">';
      rd.basis.forEach(function (s, i) {
        out += '<li><span class="rv-list__no">' + String(i + 1).padStart(2, "0") + '</span><span>'
          + esc(s) + '</span></li>';
      });
      out += '</ul>';
      // Issue #204：tech 摘要串由后端拼好，与报告页、PDF 逐字一致
      if (rd.tech_text) {
        out += '<p class="rv-hint">' + esc(rd.tech_text) + '</p>';
      }
      out += '</details>';
    }
    return out + '</div>';
  }

  function renderClueBars(trad) {
    var contrib = trad && trad.meta && trad.meta.clue_contrib;
    if (!contrib) return "";
    var CN = { ela: "ELA 重存误差", noise: "噪声一致性", ghost: "JPEG-ghost", edge: "边缘梯度" };
    var keys = Object.keys(contrib);
    if (!keys.length) return "";
    keys.sort(function (a, b) { return (Number(contrib[b]) || 0) - (Number(contrib[a]) || 0); });
    var bars = keys.map(function (k) {
      var v = Number(contrib[k]) || 0;
      return '<div class="ak-progress" style="--ak-progress-value: ' + v + '%;">'
        + '<div class="ak-progress__header"><span>' + esc(CN[k] || k) + '</span>'
        + '<span class="ak-progress__value">' + v + '%</span></div>'
        + '<div class="ak-progress__track"><span class="ak-progress__fill"></span></div></div>';
    }).join("");
    return '<span class="rv-eyebrow rv-sub">线索贡献</span><div class="ak-progress-stack">' + bars + '</div>';
  }

  /* 通道明细卡片（专业模式）：一条通道的自述——内核、状态、分数、耗时、产物 */
  var MAP_CN = { ela: "ELA", noise: "噪声", ghost: "JPEG-ghost", edge: "边缘" };

  function renderChannelCard(title, role, r, extraRows) {
    var ok = !!(r && r.status === "ok");
    var rows = [
      ["状态", r && r.status ? String(r.status).toUpperCase() : "未执行"],
      ["分数", (r && r.score !== null && r.score !== undefined) ? String(r.score) : "—"],
      ["耗时", (r && r.elapsed_ms) ? (Number(r.elapsed_ms) / 1000).toFixed(2) + " s" : "—"]
    ].concat(extraRows || []);
    var dl = rows.map(function (kv) {
      return '<div class="rv-ch__row"><dt>' + esc(kv[0]) + '</dt><dd>' + esc(kv[1]) + '</dd></div>';
    }).join("");
    return '<div class="rv-ch' + (ok ? "" : " rv-ch--off") + '">'
      + '<div class="rv-ch__head"><span class="rv-ch__title">' + esc(title) + '</span>'
      + '<span class="rv-ch__role">' + esc(role) + '</span></div>'
      + '<dl class="rv-ch__rows">' + dl + '</dl></div>';
  }

  /* 线索名（与通道明细同一套中文） */
  function clueText(k) {
    return ({ ela: "压缩痕迹", ghost: "重压缩", noise: "噪声残留", edge: "边缘不一致" })[k] || k;
  }

  /* 区域证据卡（2026-11-26）：点定位框 → 该区域放大图 + 四条线索的相对强度。
     数值来自后端 clue_grid（24×12 归一化网格的框内均值），只做展示。 */
  function renderBoxCard(loc, idx, img) {
    var url = origUrl(img) || "";
    var bw = Math.max(0.02, Math.min(1, Number(loc && loc.boxes && loc.boxes[idx] && loc.boxes[idx].w) || 0.2));
    var bh = Math.max(0.02, Math.min(1, Number(loc && loc.boxes && loc.boxes[idx] && loc.boxes[idx].h) || 0.2));
    var bx = Number(loc && loc.boxes && loc.boxes[idx] && loc.boxes[idx].x) || 0;
    var by = Number(loc && loc.boxes && loc.boxes[idx] && loc.boxes[idx].y) || 0;
    var px = (bw >= 1) ? 0 : (bx / (1 - bw)) * 100;
    var py = (bh >= 1) ? 0 : (by / (1 - bh)) * 100;
    var bg = "background-image:url('" + url + "');background-size:" + (100 / bw).toFixed(1)
      + "% " + (100 / bh).toFixed(1) + "%;background-position:" + px.toFixed(1) + "% " + py.toFixed(1) + "%;"
      + "background-repeat:no-repeat;";
    var boxes = (loc && loc.boxes) || [];
    var b = boxes[idx];
    if (!b) return "";
    var ev = b.evidence || {};
    var keys = Object.keys(ev).sort(function (a, c) { return ev[c] - ev[a]; });
    var bars = keys.length ? keys.map(function (k) {
      var v = Math.max(0, Math.min(100, Number(ev[k]) || 0));
      return '<div class="rv-boxcard__bar"><span class="rv-boxcard__k">' + esc(clueText(k)) + '</span>'
        + '<span class="rv-boxcard__track"><i style="width:' + v.toFixed(0) + '%"></i></span>'
        + '<span class="rv-boxcard__v">' + v.toFixed(0) + '</span></div>';
    }).join("") : '<p class="rv-empty">该区域没有可用的线索网格。</p>';
    var pct = function (v) { return (Math.round(v * 1000) / 10) + "%"; };
    return '<div class="rv-boxcard__head"><span class="rv-eyebrow rv-sub">区域 ' + String(idx + 1).padStart(2, "0") + '</span>'
      + '<button type="button" class="rv-boxcard__close" data-boxclose>收起</button></div>'
      + '<p class="rv-boxcard__geo">位置 ' + pct(b.x) + ' · ' + pct(b.y) + '，大小 ' + pct(b.w) + ' × ' + pct(b.h) + '</p>'
      + '<div class="rv-boxcard__body">'
      + '<div class="rv-boxcard__crop" style="' + bg + '"></div>'
      + '<div class="rv-boxcard__ev">' + bars
      + '<p class="rv-param__note">数值为该区域四条线索的相对强度（0–100），用于比较区域内哪类痕迹更集中，不是概率。</p>'
      + '</div></div>';
  }

  /* 运行记录（2026-11-26）：把「这次分析怎么来的」摊开，便于复现。
     只读已有字段，不做推断；缺字段显示「—」。 */
  function renderRunRecord(f, deep, trad, used, img) {
    var dm = (deep && deep.meta) || {};
    var tm = (trad && trad.meta) || {};
    var det = (f && f.detail) || {};
    var ms = function (v) { return (typeof v === "number") ? (v + " ms") : "—"; };
    var rows = [
      ["执行内核", used || (det.kernel && det.kernel.provider) || "—"],
      ["推理设备", dm.device || "—"],
      ["图像尺寸", (dm.image_size && dm.image_size.length === 2)
        ? (dm.image_size[0] + " × " + dm.image_size[1]) : "—"],
      ["深度耗时", ms(deep && deep.elapsed_ms)],
      ["传统耗时", ms(trad && trad.elapsed_ms)],
      ["切片命中", (dm.tiles_total ? (dm.tiles_hit + " / " + dm.tiles_total) : "—")],
      ["传统门限", (tm.threshold !== undefined ? String(tm.threshold) : "—")],
      ["分档方案", (det.band_scheme || "—")],
      ["文件 SHA256", (img && img.sha256) ? String(img.sha256) : "—"]
    ];
    var dl = rows.map(function (kv) {
      return '<dt>' + esc(kv[0]) + '</dt><dd>' + esc(kv[1]) + '</dd>';
    }).join("");
    return '<details class="rv-runctx"><summary>运行记录（可复现）</summary>'
      + '<dl class="rv-kv rv-kv--side rv-runctx__dl">' + dl + '</dl>'
      + (det.domain_gate && det.domain_gate.note
        ? '<p class="rv-param__note">' + esc(det.domain_gate.note) + '</p>' : '')
      + '</details>';
  }

  /* 定位框表：把 SVG 里的红框变成可读坐标 */
  function renderBoxTable(loc) {
    var boxes = (loc && loc.boxes) || [];
    if (!boxes.length) {
      /* 2026-11-25：整图判定类内核没有区域，此时要说「该方法不定位」，
         不能说「没有达到阈值的区域」，否则会被读成「查过了，没找到」。 */
      var why = (loc && loc.region_text) ? loc.region_text : "本次没有达到阈值的定位区域。";
      return '<div class="rv-empty rv-empty--note">' + esc(why) + '</div>';
    }
    var rows = boxes.map(function (b, i) {
      var ev = b.evidence || null;
      var top = (ev && b.evidence_top) ? ('<span class="rv-boxes__top">' + esc(clueText(b.evidence_top))
        + ' ' + Math.round(ev[b.evidence_top]) + '</span>') : '';
      return '<tr class="rv-boxes__row" data-box="' + i + '"><td class="num">' + String(i + 1).padStart(2, "0") + '</td>'
        + '<td>' + (Math.round(b.x * 1000) / 10) + '% · ' + (Math.round(b.y * 1000) / 10) + '%</td>'
        + '<td>' + (Math.round(b.w * 1000) / 10) + '% × ' + (Math.round(b.h * 1000) / 10) + '%</td>'
        + '<td class="num">' + (Math.round(b.area * 1000) / 10) + '%</td>'
        + '<td>' + (top || '—') + '</td></tr>';
    }).join("");
    return '<table class="rv-table rv-boxes"><thead><tr><th class="num">#</th><th>左上角</th>'
      + '<th>宽 × 高</th><th class="num">面积占比</th><th>主导线索</th></tr></thead><tbody>' + rows + '</tbody></table>'
      + '<div class="rv-boxcard" id="boxCard" hidden></div>';
  }

  function renderChannels(deep, trad, f, interp) {
    var maps = (trad && trad.meta && trad.meta.maps) || [];
    var deepCard = renderChannelCard("深度通道", "像素级定位 · 出掩膜", deep, [
      ["内核", (deep && deep.provider) ? kernelLabel(deep.provider) : "未执行"],
      ["掩膜", (deep && deep.mask_path) ? "已产出" : "无"]
    ]);
    var tradCard = renderChannelCard("传统通道", "线索级定位 · 出热图", trad, [
      ["线索", maps.length ? maps.map(function (m) { return MAP_CN[m] || m; }).join(" / ")
        : "ELA / 噪声 / JPEG-ghost / 边缘"],
      ["判定阈值", (trad && trad.meta && trad.meta.threshold !== undefined
        && trad.meta.threshold !== null) ? String(trad.meta.threshold) : "—"]
    ]);
    var band = (f && f.detail && f.detail.band_scheme) || "";
    return '<section class="rv-panel rv-pro">'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">04 / Channels</span>'
      + '<h2>通道明细</h2><p>分数是谁给的？</p></div>'
      + '<div class="rv-chs">' + deepCard + tradCard + '</div>'
      + '<div class="rv-ch-grid">'
      + '<div class="rv-ch-col">' + renderClueBars(trad) + '</div>'
      + '<div class="rv-ch-col"><span class="rv-eyebrow rv-sub">定位区域</span>'
      + renderBoxTable(f && f.localization) + '</div>'
      + '</div>'
      + (band ? '<p class="rv-hint rv-band">分档依据：' + esc(band) + '</p>' : '')
      + '<div class="rv-method"><span class="rv-eyebrow rv-sub">手法归因（规则推断）</span>'
      + renderMethodNote(f && f.method_note) + '</div>'
      + '</section>';
  }

  /**
   * 渲染「结果四问 + 口径与声明 + 定位内核明细」到指定容器。
   * data = /api/analyze 的 data（含 image/final/deep/traditional/interpretation/kernel_used）
   * 纪律：分数、档位、结论、报告编号、SHA256 一律取后端返回值，本函数不做任何换算。
   */
  /* ---------------------------------------------------------------- 判读参数台
     2026-11-20：专业视图的交互层。拖权重 / 复核线，实时重算分数与档位，
     只改当前视图，不改归档结论（页面里明写）。
     2026-12-31（F02）：整图判定的判据改成「实际执行的内核是不是整图判定」
     （used === "ai_generated"），不再拿融合权重里传统权重是否为 0 去猜 ——
     深度权重配到 1.0 时融合权重里传统权重恰好是 0，那只是参数取值，与
     「这个方法吃不吃权重」无关。 */
  function renderParamPanel(f, deep, trad, used) {
    var w0 = 0.7;
    if (f && f.detail && f.detail.weights && f.detail.weights.deep !== undefined) {
      w0 = Number(f.detail.weights.deep);
      if (isNaN(w0)) w0 = 0.7;
    }
    var ch = f && f.final_channel;
    /* 整图判定内核（ai_generated）没有融合权重，滑块会变成「改概率」，一律不显示 */
    var noWeight = (used === "ai_generated");
    var wOn = !noWeight && (ch === "fused" || ch === "deep");
    return '<aside class="rv-params rv-pro" id="paramPanel">'
      + '<div class="rv-params__head"><span class="rv-eyebrow rv-sub">判读参数</span>'
      + '<span class="rv-params__acts">'
      + '<button type="button" class="rv-params__reset" id="paramReset">复位</button>'
      + '</span></div>'
      + '<div class="rv-params__read" id="paramRead">'
      + '<span class="rv-params__readk">预览</span>'
      + '<span class="rv-params__reads" id="paramNowBig">—</span>'
      + '<span class="rv-params__readd" id="paramDelta">与原值一致</span>'
      + '</div>'
      + (noWeight
        ? '<p class="rv-param__note">整图判定模式不涉及权重；只有复核线可调。</p>'
        : '<label class="rv-param"><span class="rv-param__k">深度权重<i class="rv-param__tag">改分数</i></span>'
          + '<span class="rv-param__v" id="paramWv">' + w0.toFixed(2) + '</span>'
          + '<input type="range" id="paramW" min="0.5" max="1" step="0.05" value="' + w0 + '"'
          + (wOn ? "" : " disabled") + '></label>'
          + '<p class="rv-param__note">'
          + (wOn ? "模型分与规则分在最终分里的占比" : "本次判定以规则分为主，权重不参与；复核线仍可拖")
          + '</p>')
      + '<label class="rv-param"><span class="rv-param__k">复核线<i class="rv-param__tag">只改档位</i></span>'
      + '<span class="rv-param__v" id="paramCv">45</span>'
      + '<input type="range" id="paramC" min="30" max="70" step="1" value="45"></label>'
      + '<p class="rv-param__note" id="paramCnote">只决定档位怎么标，不改分数、不改区域</p>'
      + '<dl class="rv-params__out"><dt>当前</dt><dd id="paramNow">—</dd>'
      + '<dt>原始</dt><dd id="paramOrig">—</dd></dl>'
      + '<p class="rv-params__hint">这里只是预览：按调整后的参数重算分数和档位，'
      + '原图和已保存的报告不受影响。</p>'
      + '</aside>';
  }

  function bandOf(score, cut) {
    if (score === null || score === undefined) return "未知";
    var v = Number(score);
    if (v <= 12) return "低";
    if (v <= 25) return "轻度";
    if (v <= cut) return "中";
    if (v <= 70) return "高";
    return "严重";
  }

  function bindParamPanel(f, deep, trad, used) {
    var panel = document.getElementById("paramPanel");
    if (!panel) return;
    /* 2026-12-31（F02）：w0 必须在本函数里自己取 —— 原来引用的是 renderParamPanel 的
       外层局部变量，那个变量在本函数作用域里根本不存在，一拖滑块就抛 ReferenceError，
       整条结果态链路被弹到「分析失败」。口径与 renderParamPanel 一致：
       取后端回的融合权重（f.detail.weights.deep），取不到 / 非数值回落 0.7。 */
    var w0 = 0.7;
    if (f && f.detail && f.detail.weights && f.detail.weights.deep !== undefined) {
      var w0n = Number(f.detail.weights.deep);
      if (!isNaN(w0n)) w0 = w0n;
    }
    var d = (deep && deep.score !== undefined && deep.score !== null) ? Number(deep.score) : null;
    var t = (trad && trad.score !== undefined && trad.score !== null) ? Number(trad.score) : null;
    var ch = f.final_channel;
    var s0 = (f.score === null || f.score === undefined) ? null : Number(f.score);
    var lv0 = f.risk_level || bandOf(s0, 45);

    function scoreOf(w) {
      if (ch === "fused" && d !== null && t !== null) {
        return Math.round((d * w + t * (1 - w)) * 10) / 10;
      }
      if (ch === "deep" && d !== null) {
        return Math.round(d * w * 10) / 10;
      }
      return s0;
    }

    function apply() {
      var wEl = document.getElementById("paramW");
      var w = wEl ? Number(wEl.value) : w0;
      var cut = Number(document.getElementById("paramC").value);
      var s = scoreOf(w);
      var lv = bandOf(s, cut);
      var wvEl = document.getElementById("paramWv");
      if (wvEl) wvEl.textContent = w.toFixed(2);
      document.getElementById("paramCv").textContent = String(cut);
      document.getElementById("paramNow").textContent = (s === null ? "—" : s) + " · " + lv;
      document.getElementById("paramOrig").textContent = (s0 === null ? "—" : s0) + " · " + lv0;

      var gv = document.getElementById("gaugeVal");
      var gw = document.getElementById("gaugeWrap");
      var kr = document.getElementById("kpiRisk");
      var rl = document.getElementById("riskLabel");
      if (gv) gv.textContent = (s === null ? "—" : s);
      if (gw) {
        gw.style.setProperty("--ak-gauge-value", (s === null ? 0 : s) + "%");
        gw.classList.toggle("ak-gauge--warning", lv === "高" || lv === "严重");
      }
      if (kr) kr.textContent = lv;
      if (rl) rl.textContent = "RISK · " + lv;

      panel.classList.toggle("is-changed", (s !== s0) || (lv !== lv0));

      /* 2026-11-26：把「改了哪里、变成什么」放在滑块正上方，不用回头看结论卡 */
      var big = document.getElementById("paramNowBig");
      if (big) big.textContent = (s === null ? "—" : s) + " · " + lv;
      var delta = document.getElementById("paramDelta");
      if (delta) {
        var dScore = (s === null || s0 === null) ? null : Math.round((s - s0) * 10) / 10;
        var parts = [];
        if (dScore !== null && dScore !== 0) parts.push((dScore > 0 ? "+" : "") + dScore);
        if (lv !== lv0) parts.push("档位 " + lv0 + " → " + lv);
        delta.textContent = parts.length ? parts.join(" · ") + "（原 " + (s0 === null ? "—" : s0) + " · " + lv0 + "）"
          : "与原值一致";
        delta.classList.toggle("is-diff", parts.length > 0);
      }
      var badge = document.getElementById("paramBadge");
      if (badge) badge.hidden = !((s !== s0) || (lv !== lv0));
      var cn = document.getElementById("paramCnote");
      if (cn) cn.textContent = "复核线 " + cut + " 分：不超过记「中」，超过记「高」";

    }

    ["paramW", "paramC"].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.addEventListener("input", apply);
    });
    var reset = document.getElementById("paramReset");
    if (reset) reset.addEventListener("click", function () {
      if (document.getElementById("paramW")) document.getElementById("paramW").value = String(
        (f.detail && f.detail.weights && f.detail.weights.deep !== undefined) ? f.detail.weights.deep : 0.7
      );
      document.getElementById("paramC").value = "45";
      apply();
    });
    apply();
  }

  function renderResult(root, data, mode) {
    if (!root) return;
    var f = (data && data.final) || {};
    var deep = (data && data.deep) || {};
    var trad = (data && data.traditional) || {};
    var img = (data && data.image) || {};
    var interp = (data && data.interpretation) || {};
    var used = data && data.kernel_used;
    var mn = f.method_note;
    var score = (typeof f.score === "number") ? f.score : null;
    var level = f.risk_level || "未知";
    // Issue #204：mode 是判定路径，final_channel 是最终分实际取自哪条通道；缺失时显式「—」
    var CHANNEL_TEXT = { deep: "模型检测", fused: "综合判断", traditional: "规则检测" };

    /* Issue #209：四类状态（域不匹配 / 实验性 / 降级 / 失败）的 label + message
       一律取后端 notices，前端不再硬编码文案。旧缓存没有 notices 时，仍只取
       interpretation 的 label/message，不在前端补文案。 */
    var interpNotices = "";
    var notices = (data && data.notices) || [];
    if (!notices.length && interp.status && interp.status !== "normal") {
      notices = [{
        kind: interp.status,
        level: interp.status === "mismatched" ? "danger" : "warning",
        label: interp.label || interp.status,
        message: interp.message || ""
      }];
    }
    notices.forEach(function (n) {
      interpNotices += noteBlock(n.level || "", n.kind || "", n.label || "", n.message || "");
    });
    if (f.evidence_conflict) {
      interpNotices += noteBlock("danger", "不一致", "两个检测结果对不上",
        "一个说有改动，另一个说没发现。系统不替你下结论，建议人工核对原图。");
    }
    /* 2026-12-08（C）：本次分析用了非默认判读参数时提示一次（报告侧另有标注） */
    if (f.params_nondefault) {
      interpNotices += noteBlock("warning", "非默认参数", "本次使用非默认参数，报告已标注",
        "判读参数只对本次分析生效；报告页会把非默认参数一并标注，复核时请按该口径解读分数。");
    }

    var html = '';

    /* —— 结论卡：第一屏只给结论，依据收在下面的按钮里 —— */
    var usedLabel = used ? kernelLabel(used) : "—";
    /* 2026-12-31：结论卡整体重排 —— 左侧放大的分数盘，右侧是结论 / 来源 / 建议；
       四项指标单独成条；状态提示（实验性 / 结果不一致等）移到指标条下方、铺满整行，
       不再和结论抢中间那一列。 */
    html += '<section class="rv-verdict-card">'
      + '<div class="rv-verdict-card__row">'
      + '<div class="ak-gauge' + (level === "高" || level === "严重" ? " ak-gauge--warning" : "") + '"'
      + ' id="gaugeWrap" style="--ak-gauge-value: ' + (score === null ? 0 : score) + '%;">'
      + '<div class="ak-gauge__content"><span class="ak-gauge__label">可疑度</span>'
      + '<span class="ak-gauge__value" id="gaugeVal">' + (score === null ? "—" : esc(score)) + '</span>'
      + '<span class="ak-gauge__unit">/ 100</span></div></div>'
      + '<div class="rv-verdict-card__body">'
      + '<div class="rv-verdict-card__verdict">'
      + '<p class="rv-verdict-card__conclusion">' + esc(f.conclusion || "无可用结论") + '</p>'
      + '<p class="rv-param-badge" id="paramBadge" hidden>当前按调整后的参数预览，未写入报告</p>'
      + '</div>'
      + '<p class="rv-verdict-card__meta">结果取自：'
      + esc(CHANNEL_TEXT[f.final_channel] || "—")
      + (mn && mn.headline
        ? '<span class="rv-pro"> · 手法：' + esc(mn.headline) + '</span>'
        : '')
      + '</p>'
      + (f.advice ? '<p class="rv-verdict-card__hint">' + esc(f.advice) + '</p>' : '')
      + '</div></div>'
      + '<div class="rv-kpis">'
      + '<span class="rv-kpi"><span class="rv-kpi__label">风险档</span>'
      + '<span class="rv-kpi__value" id="kpiRisk">' + esc(level) + '</span></span>'
      + '<span class="rv-kpi"><span class="rv-kpi__label">检测方法</span>'
      + '<span class="rv-kpi__value">' + esc(usedLabel || "—") + '</span></span>'
      + '<span class="rv-kpi"><span class="rv-kpi__label">模型分</span>'
      + '<span class="rv-kpi__value">'
      + esc(deep.score === null || deep.score === undefined ? "—" : deep.score)
      + '</span></span>'
      + '<span class="rv-kpi"><span class="rv-kpi__label">规则分</span>'
      + '<span class="rv-kpi__value">'
      + esc(trad.score === null || trad.score === undefined ? "—" : trad.score)
      + '</span></span>'
      + '</div>'
      /* 2026-12-31（F03）：状态提示从 01 块提到结论卡 —— 通用模式默认展开的是证据图，
         提示如果还留在默认折叠的结论块里，等于没提示。 */
      + (interpNotices ? '<div class="ak-notice-stack rv-verdict-card__notices">' + interpNotices + '</div>' : '')
      + (img.sha256
        ? '<p class="rv-verdict-card__hash rv-pro">文件指纹 SHA256：'
          + esc(String(img.sha256).slice(0, 16)) + '…'
          + copyButtonHtml(String(img.sha256), "复制 SHA256",
            "复制文件指纹 SHA256（完整 64 位）" + (img.filename ? "：" + img.filename : ""))
          + '</p>'
        : '')
      + '</section>';

    /* —— 主结构：三块，按用户的问题排（改没改 / 改在哪 / 能不能用）——
       2026-11-20：通用与专业共用这套结构，专业模式只在下方多展开一层技术细节。 */
    var isPro = (mode || document.body.dataset.uiMode) === "pro";

    /* 01 鉴定结论 */
    var MODE_TEXT = {
      traditional_fallback: "深度不可用 · 回退传统",
      traditional: "仅传统通道",
      fused: "双通道加权",
      deep: "深度优先",
      auto: "自动选择"
    };
    var loc0 = (f.localization) || {};
    var locSrc = loc0.source === "traditional" ? "规则定位"
      : (loc0.source === "deep" ? "模型定位" : "—");
    var locCount = (loc0.boxes || []).length;
    var weights = (f.detail && f.detail.weights) || null;
    /* 2026-12-08（C）：实际生效的判读参数（后端 data.final.params_used）。
       旧缓存 / 后端未返回时不显示该行，保持「一律取后端返回值」的纪律。 */
    var pu = f.params_used || null;
    var paramsUsedText = (function () {
      if (!pu) return "";
      var parts = [];
      if (pu.w_deep !== undefined && pu.w_deep !== null) parts.push("深度权重 " + pu.w_deep);
      if (pu.conflict_deep_max !== undefined && pu.conflict_deep_max !== null) {
        parts.push("冲突线 深度 " + pu.conflict_deep_max);
      }
      if (pu.conflict_trad_min !== undefined && pu.conflict_trad_min !== null) {
        parts.push("传统 " + pu.conflict_trad_min);
      }
      if (pu.deep_timeout !== undefined && pu.deep_timeout !== null) parts.push("超时 " + pu.deep_timeout + "s");
      return parts.length ? parts.join(" · ") : "";
    })();
    var basisRows = [
      ["判定通道", MODE_TEXT[f.mode] || f.mode || "—"],
      ["最终分取自", CHANNEL_TEXT[f.final_channel] || "—"],
      ["融合权重", weights ? ("深度 " + weights.deep + " ／ 传统 " + weights.traditional) : "—"],
      ["定位来源", locSrc + (locCount ? " · " + locCount + " 个区域" : " · 无区域")],
      ["最可疑类型", typeText(f.type)],
      ["实际执行内核", usedLabel],
      ["适用域声明", scopeNote(used)],
      ["证据冲突", f.evidence_conflict ? "是" : "否"]
    ];
    /* 紧跟在「融合权重」后面，读的是后端回传的实际生效值 */
    if (paramsUsedText) basisRows.splice(3, 0, ["生效参数", paramsUsedText]);
    var basisDl = basisRows.map(function (kv) {
      return '<dt>' + esc(kv[0]) + '</dt><dd>' + esc(kv[1]) + '</dd>';
    }).join("");

    var bConclusion = '<section class="rv-panel rv-panel--signal">'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">01 / Conclusion</span>'
      + '<h2>鉴定结论</h2><p>改没改？</p></div>'
      + '<div class="rv-concl">'
      + '<div class="rv-concl__main">'
      + '<div class="ak-status-group">'
      + '<div class="ak-status ' + riskModifier(level) + '"><span class="ak-status__signal"></span>'
      + '<span class="ak-status__label" id="riskLabel">RISK · ' + esc(level) + '</span>'
      + '<span class="ak-status__detail">' + esc(f.risk_text || f.risk_level || "—") + '</span></div>'
      + '<div class="ak-status ' + (interp.status === "normal" ? "" : "ak-status--warning") + '">'
      + '<span class="ak-status__signal"></span>'
      + '<span class="ak-status__label">RESULT · ' + esc(interp.label || interp.status || "未知") + '</span>'
      + '<span class="ak-status__detail">' + esc(maturityText(interp.kernel_maturity))
      + (interp.guess_domain ? " · 图像类型：" + esc(domainText(interp.guess_domain)) : "") + '</span></div>'
      + '</div>'
      + '</div>'
      + '<aside class="rv-concl__side rv-pro">'
      + '<span class="rv-eyebrow rv-sub">判定依据</span>'
      + '<dl class="rv-kv rv-kv--side">' + basisDl + '</dl>'
      + renderRunRecord(f, deep, trad, used, img)
      + '</aside>'
      + '</div></section>';

    /* 02 定位证据图 */
    var bEvidence = '<section class="rv-panel">'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">02 / Evidence</span>'
      + '<h2>定位证据图</h2><p>改在哪？</p></div>'
      + renderEvidenceImage(deep, trad, data.final, img)
      + '<p class="rv-legend">颜色越深，表示该区域被改动的可能性越高；没有标色表示未检出。</p>'
      + '<div class="ak-tag-group rv-pro" style="margin-top: var(--ak-space-3);">'
      + '<span class="ak-tag ak-tag--neutral">定位粒度：'
      + (deep && deep.meta && deep.meta.grid ? deep.meta.grid + "x" + deep.meta.grid + " 网格块级" : "粗粒度掩膜")
      + '</span>'
      + '<span class="ak-tag">输入 ' + esc(deep && deep.meta && deep.meta.image_size || "—") + '</span>'
      + '</div></section>';

    /* 03 证据解读 */
    var bReading = '<section class="rv-panel">'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">03 / Reading</span>'
      + '<h2>证据解读</h2><p>这次结果能不能用？</p></div>'
      + renderReading(f.reading)
      + '</section>';

    if (isPro) {
      /* 专业视图的遥测条：一眼看出「这次是谁判的、怎么判的」（2026-11-20） */
      var msTotal = (Number(deep.elapsed_ms) || 0) + (Number(trad.elapsed_ms) || 0);
      /* 本次 vs 上次：同一 sha256 的上一轮记录（本地历史） */
      var prev = prevRun(img.sha256);
      var cmpText = "首次";
      if (prev && prev.score !== null && prev.score !== undefined && score !== null) {
        var dlt = Math.round((score - Number(prev.score)) * 10) / 10;
        cmpText = prev.score + " → " + score + "（" + (dlt === 0 ? "持平" : (dlt > 0 ? "+" + dlt : String(dlt))) + "）";
      }
      var proItems = [
        ["内核", usedLabel],
        ["权重", weights ? ("深 " + weights.deep + " / 传 " + weights.traditional) : "—"],
        ["深度分", (deep.score === null || deep.score === undefined) ? "—" : deep.score],
        ["传统分", (trad.score === null || trad.score === undefined) ? "—" : trad.score],
        ["通道", CHANNEL_TEXT[f.final_channel] || "—"],
        ["定位", locSrc],
        ["上次", cmpText],
        ["耗时", msTotal ? (msTotal / 1000).toFixed(2) + " s" : "—"],
        ["SHA", img.sha256 ? String(img.sha256).slice(0, 8) : "—"]
      ];
      html += '<div class="rv-probar">' + proItems.map(function (kv) {
        return '<span class="rv-probar__item"><span class="rv-probar__k">' + esc(kv[0])
          + '</span><span class="rv-probar__v">' + esc(kv[1]) + '</span></span>';
      }).join("") + '</div>';
      /* 专业模式：三块常显 + 通道明细 */
      html += '<div class="rv-lab"><div class="rv-main">' + bConclusion + bEvidence + bReading
        + renderChannels(deep, trad, f, interp) + '</div>'
        + renderParamPanel(f, deep, trad, used) + '</div>';
    } else {
      /* 通用模式（2026-12-31，F03）：三块里默认展开「定位证据图」。
         - 只切不收：点页签是纯切换，当前那块永远开着（原来再点一次会全部收起 → 一片空白）；
         - 状态提示已提到结论卡（见上），所以默认展开证据图不会把重要提示藏起来。 */
      var gates = [["conclusion", bConclusion], ["evidence", bEvidence], ["reading", bReading]];
      var gateLabel = { conclusion: "鉴定结论", evidence: "定位证据图", reading: "证据解读" };
      html += '<div class="rv-tabbar rv-tabbar--general" role="tablist">'
        + gates.map(function (g) {
          return '<button type="button" class="rv-gtab" role="tab" id="gate-tab-' + g[0]
            + '" aria-controls="gate-' + g[0] + '" data-gate="' + g[0]
            + '" aria-selected="' + (g[0] === DEFAULT_GATE ? "true" : "false") + '">'
            + gateLabel[g[0]] + '</button>';
        }).join("")
        + '</div>'
        + '<div class="rv-main">'
        + gates.map(function (g) {
          return '<div class="rv-gate" data-gate="' + g[0] + '" id="gate-' + g[0]
            + '" role="tabpanel" aria-labelledby="gate-tab-' + g[0] + '"'
            + (g[0] === DEFAULT_GATE ? "" : " hidden") + '>' + g[1] + '</div>';
        }).join("")
        + '</div>';
    }

    root.innerHTML = html;

    /* 2026-12-31（F02）：渲染与绑定分两段，绑定段**逐块隔离** ——
       任何一块绑定抛错都只影响那一块，绝不能再把整条结果态推翻成「分析失败」。 */

    /* 2026-11-26：定位框 → 区域证据卡（只展开一个，再点收起） */
    try {
      var card = root.querySelector("#boxCard");
      var rows = root.querySelectorAll(".rv-boxes__row");
      if (card && rows.length) {
        var loc = f.localization || {};
        var openIdx = -1;
        Array.prototype.forEach.call(rows, function (row) {
          row.addEventListener("click", function () {
            var idx = Number(row.dataset.box);
            if (openIdx === idx) { card.hidden = true; openIdx = -1; return; }
            openIdx = idx;
            card.innerHTML = renderBoxCard(loc, idx, img);
            card.hidden = false;
            var close = card.querySelector("[data-boxclose]");
            if (close) close.addEventListener("click", function (ev) {
              ev.stopPropagation(); card.hidden = true; openIdx = -1;
            });
          });
        });
      }
    } catch (e) { /* 区域证据卡绑定失败不影响整条结果态 */ }

    /* 专业模式：绑定判读参数台（2026-11-20） */
    if (isPro) {
      try { bindParamPanel(f, deep, trad, used); } catch (e2) { /* 参数台异常不推翻结果 */ }
    }

    /* 通用模式：页签纯切换（至少一块常开，不再允许全部收起） */
    try {
      var gtabs = root.querySelectorAll(".rv-gtab");
      Array.prototype.forEach.call(gtabs, function (btn) {
        btn.addEventListener("click", function () {
          var key = btn.dataset.gate;
          Array.prototype.forEach.call(gtabs, function (b) {
            b.setAttribute("aria-selected", b === btn ? "true" : "false");
          });
          root.querySelectorAll(".rv-gate").forEach(function (g) {
            g.hidden = (g.dataset.gate !== key);
          });
        });
      });
    } catch (e3) { /* 页签绑定失败不影响整条结果态 */ }

    /* 快捷复制（结论卡上的「复制 SHA256」） */
    try { bindCopy(root); } catch (e4) { /* 复制绑定失败不影响结果 */ }
  }

  /* ------------------------------------------------------------ 灯箱（F04）
     2026-12-31：从 index.html 里那段「只对本页有效」的实现抽出来 —— 之前 report.html
     的三张图看起来能点，其实没有任何委托，点了没反应。现在：
       · 一个 document 级 [data-preview] 委托（不再逐元素绑定：逐元素绑定 + 委托并存会开两次灯箱）；
       · 「适应窗口 / 1:1 原尺寸」双态：长图按原尺寸时可在容器内滚动看细节；
       · 打开时记住触发元素，关闭时把焦点还回去；Tab 只在弹层内循环。 */
  var lightbox = (function () {
    var lastFocus = null;
    var started = false;

    function byId(id) { return document.getElementById(id); }

    function setActual(on) {
      var lb = byId("lightbox");
      if (!lb) return;
      lb.classList.toggle("is-actual", !!on);
      var btn = byId("lightboxZoom");
      if (btn) {
        btn.setAttribute("aria-pressed", on ? "true" : "false");
        btn.textContent = on ? "适应窗口" : "1:1 原尺寸";
      }
      var canvas = byId("lightboxCanvas");
      if (canvas) { canvas.scrollTop = 0; canvas.scrollLeft = 0; }
    }

    function open(url, caption) {
      var lb = byId("lightbox"), img = byId("lightboxImg"), cap = byId("lightboxCap");
      if (!lb || !img) return;
      lastFocus = document.activeElement;
      img.classList.remove("is-bad");
      img.src = url;
      img.alt = caption || "图片预览";
      if (cap) cap.textContent = caption || "";
      lb.hidden = false;
      document.body.classList.add("rv-noscroll");
      setActual(false);                 // 每次打开都从「适应窗口」开始
      var closeBtn = byId("lightboxClose");
      if (closeBtn) closeBtn.focus();
    }

    function close() {
      var lb = byId("lightbox"), img = byId("lightboxImg");
      if (!lb || lb.hidden) return;
      lb.hidden = true;
      lb.classList.remove("is-actual");
      if (img) img.removeAttribute("src");
      document.body.classList.remove("rv-noscroll");
      var back = lastFocus;
      lastFocus = null;
      if (back && typeof back.focus === "function") {
        try { back.focus(); } catch (e) { /* 触发元素已不在 DOM */ }
      }
    }

    /* Tab / Shift+Tab 只在弹层内的两个按钮之间循环，不跑到背后的页面 */
    function trapTab(ev) {
      var zoom = byId("lightboxZoom"), closeBtn = byId("lightboxClose");
      var ring = [zoom, closeBtn].filter(function (el) { return !!el; });
      if (!ring.length) return;
      var first = ring[0], last = ring[ring.length - 1];
      var active = document.activeElement;
      var inside = ring.indexOf(active) >= 0;
      if (ev.shiftKey && (active === first || !inside)) {
        ev.preventDefault();
        last.focus();
      } else if (!ev.shiftKey && (active === last || !inside)) {
        ev.preventDefault();
        first.focus();
      }
    }

    function init() {
      var lb = byId("lightbox");
      if (!lb || started) return;
      started = true;
      /* 全局唯一委托：任何带 data-preview 的元素（结果区、待复核卡、档案卡、同源卡、报告页原图）
         都靠它；各页不得再逐元素绑一遍。 */
      document.addEventListener("click", function (ev) {
        var t = ev.target && ev.target.closest ? ev.target.closest("[data-preview]") : null;
        if (!t) return;
        ev.preventDefault();
        open(t.getAttribute("data-preview"), t.getAttribute("data-caption"));
      });
      lb.addEventListener("click", function (ev) { if (ev.target === lb) close(); });
      var closeBtn = byId("lightboxClose");
      if (closeBtn) closeBtn.addEventListener("click", close);
      var zoomBtn = byId("lightboxZoom");
      if (zoomBtn) zoomBtn.addEventListener("click", function () {
        setActual(!lb.classList.contains("is-actual"));
      });
      var img = byId("lightboxImg");
      if (img) img.addEventListener("error", function () {
        if (!img.getAttribute("src")) return;
        img.classList.add("is-bad");
        var cap = byId("lightboxCap");
        if (cap) cap.textContent = "图片无法加载（文件可能已不在存档中）";
      });
      document.addEventListener("keydown", function (ev) {
        if (lb.hidden) return;
        if (ev.key === "Escape" || ev.key === "Esc") { close(); return; }
        if (ev.key === "Tab") trapTab(ev);
      });
    }

    return {
      open: open, close: close, init: init,
      isOpen: function () { var lb = byId("lightbox"); return !!lb && !lb.hidden; },
      setActual: setActual
    };
  })();

  /* ------------------------------------------------------------------ 上传与分析 */
  /* 2026-12-08（C）：判读参数台。params 为可选第 5/4 参：
     四项全为默认时调用方传 null，请求体不带 params 字段（默认路径与改动前完全一致）；
     任一偏离默认才带，多部分表单按 JSON 字符串放在 params 字段里，JSON 模式直接放对象。 */
  function analyzeFile(file, kernel, guess, selectionSource, params) {
    var form = new FormData();
    form.append("file", file, file.name);
    form.append("kernel", kernel || "auto");
    if (guess && guess.available) {
      form.append("guess_domain", guess.domain || "");
      form.append("guess_confidence", String(guess.confidence || ""));
    }
    form.append("selection_source", selectionSource || "default");
    if (params) form.append("params", JSON.stringify(params));
    /* F21：分析是同步长任务，180 秒没回按超时处理（不再无限等） */
    var ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    return withTimeout(postForm("/api/analyze", form, ctrl ? ctrl.signal : null),
      ANALYZE_TIMEOUT_MS, ANALYZE_TIMEOUT_MSG, ctrl);
  }

  function analyzeArchived(caseId, filename, kernel, params) {
    var body = { case_id: caseId, filename: filename, kernel: kernel || "auto" };
    if (params) body.params = params;
    var ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    return withTimeout(postJSON("/api/analyze", body, ctrl ? ctrl.signal : null),
      ANALYZE_TIMEOUT_MS, ANALYZE_TIMEOUT_MSG, ctrl);
  }

  global.RV = {
    esc: esc, fmtSize: fmtSize,
    getJSON: getJSON, postForm: postForm, postJSON: postJSON,
    withTimeout: withTimeout, ANALYZE_TIMEOUT_MS: ANALYZE_TIMEOUT_MS,
    mediaUrl: mediaUrl, origUrl: origUrl,
    riskModifier: riskModifier, typeText: typeText,
    storeAnalysis: storeAnalysis, readAnalysis: readAnalysis,
    pushHistory: pushHistory, prevRun: prevRun,
    exportJSON: exportJSON, summaryText: summaryText, copyText: copyText,
    announce: announce, copyButtonHtml: copyButtonHtml, bindCopy: bindCopy,
    addReview: addReview, listReview: listReview, removeReview: removeReview,
    reviewQueue: reviewQueue, LAST_KEY: LAST_KEY,
    loadKernels: loadKernels, kernelLabel: kernelLabel, channelLabel: channelLabel, scopeNote: scopeNote,
    paramsSupported: paramsSupported,
    lightbox: lightbox, openLightbox: lightbox.open, closeLightbox: lightbox.close,
    renderResult: renderResult, renderMethodNote: renderMethodNote,
    noteBlock: noteBlock,
    analyzeFile: analyzeFile, analyzeArchived: analyzeArchived
  };
})(window);
