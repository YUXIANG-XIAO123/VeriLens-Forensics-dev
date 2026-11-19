/* ============================================================================
   VeriLens · 明鉴 — 鉴定工作台前端（Issue #140）· 共享逻辑
   调用后端接口；不自算任何分数与档位（分数 / 档位 / 结论一律取后端返回值）。
   2026-10-12：待复核改走后端队列（/api/review/queue），不再用浏览器会话存储。
   全局命名空间：window.RV
   ========================================================================= */
(function (global) {
  "use strict";

  var LAST_KEY = "verilens:last-analysis:v2";  // v2：2026-11-19 结论句改版，旧缓存作废
  /* 2026-10-12：原 LOG_KEY（sessionStorage 会话记录）已废弃 —— 待复核改走后端队列接口 */
  var KERNEL_INDEX = {};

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

  function postForm(url, form) {
    return fetch(url, { method: "POST", body: form }).then(function (r) {
      return r.json().catch(function () { return { success: false, message: "HTTP " + r.status }; });
    });
  }

  function postJSON(url, obj) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(obj)
    }).then(function (r) {
      return r.json().catch(function () { return { success: false, message: "HTTP " + r.status }; });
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

  /* ------------------------------------------------------------------ 会话 */
  function storeAnalysis(data) {
    try { sessionStorage.setItem(LAST_KEY, JSON.stringify(data)); } catch (e) { /* 忽略配额异常 */ }
  }
  function readAnalysis() {
    try { return JSON.parse(sessionStorage.getItem(LAST_KEY) || "null"); } catch (e) { return null; }
  }
  /* 2026-10-12：待复核改走后端队列（Issue #140 遗留项）—— 服务端持久化，
     跨会话 / 跨设备可见；收录口径（风险档 中/高/严重）与 (case_id, filename) 去重
     均由服务端校验，前端不做过滤。 */
  function addReview(entry) {
    // 失败不阻塞主流程：分析已成功，仅队列记录缺失
    return postJSON("/api/review/queue", entry).catch(function () { return null; });
  }
  function listReview() {
    return getJSON("/api/review/queue").then(function (d) {
      return (d && d.success && d.data && d.data.items) || [];
    }).catch(function () { return []; });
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

  function kernelLabel(provider) {
    if (!provider) return "未执行";
    var k = KERNEL_INDEX[provider];
    return k ? (k.note ? k.label + "（" + k.note + "）" : k.label) : provider;
  }

  /* 适用域声明：一律取内核自述 scope_note；未登记时如实兜底（不硬编码映射表） */
  function scopeNote(provider) {
    var k = KERNEL_INDEX[provider];
    return (k && k.scope_note) ? k.scope_note : "未登记适用范围";
  }

  /* ------------------------------------------------------------------ 四问渲染 */
  function noteBlock(kind, code, title, message) {
    return '<div class="ak-notice' + (kind ? " ak-notice--" + kind : "") + '">'
      + '<div class="ak-notice__code">' + esc(code) + '</div>'
      + '<div class="ak-notice__body"><strong class="ak-notice__title">' + esc(title) + '</strong>'
      + '<p class="ak-notice__message">' + esc(message) + '</p></div></div>';
  }

  function renderEvidenceImage(deep, trad, fin) {
    /* 2026-10-30（#186）：定位与判分同源 —— final 由传统分决定时，证据图取传统通道 */
    var loc = (fin && fin.localization) || null;
    var srcName = (loc && loc.source === "traditional") ? "传统线索" : "深度内核";
    var primary = (loc && loc.source === "traditional") ? (trad || {}) : (deep || {});
    var mask = mediaUrl(primary.mask_path);
    var heat = mediaUrl(primary.heatmap_path)
      || mediaUrl(deep && deep.heatmap_path) || mediaUrl(trad && trad.heatmap_path);
    var out = '';
    if (mask) {
      out += '<figure><div class="rv-frame"><img src="' + esc(mask) + '" alt="掩膜定位图"></div>'
        + '<figcaption>' + esc(srcName) + ' 掩膜（Q2 · 定位证据）</figcaption></figure>';
    }
    if (heat) {
      out += '<figure><div class="rv-frame"><img src="' + esc(heat) + '" alt="热力图"></div>'
        + '<figcaption>' + esc(srcName) + ' 热力图（可疑度分布）</figcaption></figure>';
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
      out += '<div class="rv-read__limits"><span class="rv-read__label">不能推出</span><ul>';
      rd.limits.forEach(function (s) {
        out += '<li>' + esc(s) + '</li>';
      });
      out += '</ul></div>';
    }
    if (rd.basis && rd.basis.length) {
      out += '<details class="rv-read__basis">'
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
    var bars = keys.map(function (k) {
      var v = Number(contrib[k]) || 0;
      return '<div class="ak-progress" style="--ak-progress-value: ' + v + '%;">'
        + '<div class="ak-progress__header"><span>' + esc(CN[k] || k) + '</span>'
        + '<span class="ak-progress__value">' + v + '%</span></div>'
        + '<div class="ak-progress__track"><span class="ak-progress__fill"></span></div></div>';
    }).join("");
    return '<span class="rv-eyebrow rv-sub">线索贡献</span><div class="ak-progress-stack">' + bars + '</div>';
  }

  function renderKernelTable(deep, trad) {
    function row(name, r) {
      if (!r || !r.status) {
        return '<tr><td>' + esc(name) + '</td><td><span class="ak-tag ak-tag--neutral">未执行</span></td>'
          + '<td class="num">—</td><td>—</td></tr>';
      }
      var mod = r.status === "ok" ? "ak-tag--advanced" : "ak-tag--danger";
      return '<tr><td>' + esc(name) + '</td>'
        + '<td><span class="ak-tag ' + mod + '">' + esc(String(r.status).toUpperCase()) + '</span></td>'
        + '<td class="num">' + (r.score === null || r.score === undefined ? "—" : esc(r.score)) + '</td>'
        + '<td>' + esc(r.source || "—") + '</td></tr>';
    }
    return '<table class="rv-table"><thead><tr><th>内核 / 通道</th><th>状态</th>'
      + '<th class="num">可疑度分数</th><th>结果来源</th></tr></thead><tbody>'
      + row(kernelLabel(deep && deep.provider), deep)
      + row("传统（ELA / 噪声 / JPEG-ghost / 边缘）", trad)
      + '</tbody></table>';
  }

  /**
   * 渲染「结果四问 + 口径与声明 + 定位内核明细」到指定容器。
   * data = /api/analyze 的 data（含 image/final/deep/traditional/interpretation/kernel_used）
   * 纪律：分数、档位、结论、报告编号、SHA256 一律取后端返回值，本函数不做任何换算。
   */
  function renderResult(root, data) {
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
    var CHANNEL_TEXT = { deep: "深度通道", fused: "双通道加权", traditional: "传统线索" };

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
      interpNotices += noteBlock("danger", "冲突", "两通道结论不同向", "需要人工复核。");
    }

    var html = '';

    /* —— 结论卡：第一屏只给结论，依据收在下面的按钮里 —— */
    var usedLabel = used ? kernelLabel(used) : "—";
    html += '<section class="rv-verdict-card">'
      + '<div class="rv-verdict-card__row">'
      + '<div class="ak-gauge' + (level === "高" || level === "严重" ? " ak-gauge--warning" : "") + '"'
      + ' style="--ak-gauge-value: ' + (score === null ? 0 : score) + '%;">'
      + '<div class="ak-gauge__content"><span class="ak-gauge__label">可疑度</span>'
      + '<span class="ak-gauge__value">' + (score === null ? "—" : esc(score)) + '</span>'
      + '<span class="ak-gauge__unit">/ 100</span></div></div>'
      + '<div>'
      + '<p class="rv-verdict-card__conclusion">' + esc(f.conclusion || "无可用结论") + '</p>'
      + '<p class="rv-verdict-card__meta">' + esc(level)
      + (usedLabel && usedLabel !== "—" ? '<span class="rv-pro"> · ' + esc(usedLabel) + '</span>' : '')
      + '</p>'
      + '</div></div>'
      + (f.advice ? '<p class="rv-verdict-card__hint">' + esc(f.advice) + '</p>' : '')
      + '</section>';

    var TABS = [
      ["overview", "总览"],
      ["conclusion", "鉴定结论"],
      ["evidence", "定位证据图"],
      ["method", "篡改手法"],
      ["reading", "证据解读"],
      ["kernels", "检测方法"],
      ["policy", "口径与声明"]
    ];
    html += '<div class="rv-tabbar" role="tablist">'
      + TABS.map(function (t) {
        var on = t[0] === "overview";
        return '<button type="button" class="rv-tab" role="tab" data-tab="' + t[0] + '"'
          + ' aria-selected="' + (on ? "true" : "false") + '">' + t[1] + '</button>';
      }).join("") + '</div>';

    html += '<div class="rv-details">';

    /* —— 01 鉴定结论（专业版） —— */
    html += '<section class="rv-panel rv-panel--signal rv-detail" data-detail="conclusion" hidden>'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">01 / Conclusion</span>'
      + '<h2>鉴定结论</h2><p>Q1 · 改没改？</p></div>'
      + (interpNotices ? '<div class="ak-notice-stack">' + interpNotices + '</div>' : '')
      + '<div class="ak-status-group">'
      + '<div class="ak-status ' + riskModifier(level) + '"><span class="ak-status__signal"></span>'
      + '<span class="ak-status__label">RISK · ' + esc(level) + '</span>'
      + '<span class="ak-status__detail">' + esc(f.risk_text || f.risk_level || "—") + '</span></div>'
      + '<div class="ak-status ' + (interp.status === "normal" ? "" : "ak-status--warning") + '">'
      + '<span class="ak-status__signal"></span>'
      + '<span class="ak-status__label">RESULT · ' + esc(interp.label || interp.status || "未知") + '</span>'
      + '<span class="ak-status__detail">内核成熟度 ' + esc(interp.kernel_maturity || "—")
      + (interp.guess_domain ? " · 域识别 " + esc(interp.guess_domain) : "") + '</span></div>'
      + '</div>'
      + '<dl class="rv-kv rv-pro" style="margin-top: var(--ak-space-4);">'
      + '<dt>判定通道</dt><dd>' + esc(f.mode || "—") + '</dd>'
      + '<dt>最终分取自</dt><dd>' + esc(CHANNEL_TEXT[f.final_channel] || "—") + '</dd>'
      + '<dt>结果来源</dt><dd>' + esc(f.source || "—") + '</dd>'
      + '<dt>最可疑类型</dt><dd>' + esc(typeText(f.type)) + '</dd>'
      + '<dt>实际执行内核</dt><dd>' + esc(usedLabel) + '</dd>'
      + '<dt>适用域声明</dt><dd>' + esc(scopeNote(used)) + '</dd>'
      + '</dl></section>';

    /* —— 02 定位证据图 —— */
    html += '<section class="rv-panel rv-detail" data-detail="evidence" hidden>'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">02 / Evidence</span>'
      + '<h2>定位证据图</h2><p>Q2 · 改在哪？</p></div>'
      + renderEvidenceImage(deep, trad, data.final)
      + '<div class="ak-tag-group rv-pro" style="margin-top: var(--ak-space-4);">'
      + '<span class="ak-tag ak-tag--neutral">定位粒度：'
      + (deep && deep.meta && deep.meta.grid ? deep.meta.grid + "x" + deep.meta.grid + " 网格块级" : "粗粒度掩膜")
      + '</span>'
      + '<span class="ak-tag">输入 ' + esc(deep && deep.meta && deep.meta.image_size || "—") + '</span>'
      + '</div></section>';

    /* —— 03 篡改手法 —— */
    html += '<section class="rv-panel rv-panel--action rv-detail" data-detail="method" hidden>'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">03 / Attribution</span>'
      + '<h2>篡改手法</h2><p>Q3 · 怎么改的？</p></div>'
      + renderMethodNote(mn) + renderClueBars(trad)
      + '</section>';

    /* —— 04 证据解读 —— */
    html += '<section class="rv-panel rv-detail" data-detail="reading" hidden>'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">04 / Reading</span>'
      + '<h2>证据解读</h2><p>Q4 · 这次结果能不能用？</p></div>'
      + renderReading(f.reading)
      + '</section>';

    /* —— 05 定位内核明细 —— */
    html += '<section class="rv-panel rv-panel--muted rv-detail" data-detail="kernels" hidden>'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">05 / Kernels</span>'
      + '<h2>检测方法</h2><p class="rv-pro">实际执行的内核与两路通道状态</p></div>'
      + renderKernelTable(deep, trad)
      + '<span class="rv-eyebrow rv-sub">通道分</span>'
      + '<div class="ak-progress-stack">'
      + '<div class="ak-progress" style="--ak-progress-value: ' + (deep.score || 0) + '%;">'
      + '<div class="ak-progress__header"><span>DEPTH · ' + esc(deep.provider || "未执行") + '</span>'
      + '<span class="ak-progress__value">' + esc(deep.score === null || deep.score === undefined ? "—" : deep.score) + '</span></div>'
      + '<div class="ak-progress__track"><span class="ak-progress__fill"></span></div></div>'
      + '<div class="ak-progress" style="--ak-progress-value: ' + (trad.score || 0) + '%;">'
      + '<div class="ak-progress__header"><span>TRADITIONAL</span>'
      + '<span class="ak-progress__value">' + esc(trad.score === null || trad.score === undefined ? "—" : trad.score) + '</span></div>'
      + '<div class="ak-progress__track"><span class="ak-progress__fill"></span></div></div></div>'
      + '</section>';

    /* —— 口径与声明 —— */
    html += '<section class="rv-panel rv-detail" data-detail="policy" hidden>'
      + '<div class="rv-panel__head"><span class="rv-eyebrow">Notes</span><h2>口径与声明</h2></div>'
      + '<div class="ak-notice-stack">'
      + noteBlock("", "口径", "风险分档（五档）", "≤12 低 / ≤25 轻度 / ≤45 中 / ≤70 高 / >70 严重。")
      + noteBlock("success", "存证", "SHA256 已固证", img.sha256 || "—")
      + '</div></section>';

    html += '</div>';

    root.innerHTML = html;

    /* 总览 + 六个按钮：点「总览」或再点已展开项即全部收起 */
    root.querySelectorAll(".rv-tab").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var key = btn.dataset.tab;
        var wasOpen = btn.getAttribute("aria-selected") === "true";
        // 点「总览」或再点已展开项 → 全部收起，回到总览
        var showKey = (key === "overview" || wasOpen) ? "" : key;
        root.querySelectorAll(".rv-tab").forEach(function (b) {
          b.setAttribute("aria-selected", b.dataset.tab === (showKey || "overview") ? "true" : "false");
        });
        root.querySelectorAll(".rv-detail").forEach(function (d) {
          d.hidden = d.dataset.detail !== showKey;
        });
      });
    });
  }

  /* ------------------------------------------------------------------ 上传与分析 */
  function analyzeFile(file, kernel, guess, selectionSource) {
    var form = new FormData();
    form.append("file", file, file.name);
    form.append("kernel", kernel || "auto");
    if (guess && guess.available) {
      form.append("guess_domain", guess.domain || "");
      form.append("guess_confidence", String(guess.confidence || ""));
    }
    form.append("selection_source", selectionSource || "default");
    return postForm("/api/analyze", form);
  }

  function analyzeArchived(caseId, filename, kernel) {
    return postJSON("/api/analyze", { case_id: caseId, filename: filename, kernel: kernel || "auto" });
  }

  global.RV = {
    esc: esc, fmtSize: fmtSize,
    getJSON: getJSON, postForm: postForm, postJSON: postJSON,
    mediaUrl: mediaUrl, origUrl: origUrl,
    riskModifier: riskModifier, typeText: typeText,
    storeAnalysis: storeAnalysis, readAnalysis: readAnalysis,
    addReview: addReview, listReview: listReview, removeReview: removeReview, LAST_KEY: LAST_KEY,
    loadKernels: loadKernels, kernelLabel: kernelLabel, scopeNote: scopeNote,
    renderResult: renderResult, renderMethodNote: renderMethodNote,
    noteBlock: noteBlock,
    analyzeFile: analyzeFile, analyzeArchived: analyzeArchived
  };
})(window);
