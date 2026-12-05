const state = {
  guides: { cookie: "", uuid: "" },
  mode: "all",
  mdPathType: "relative",
  filters: { auto: false, smart: false, manual: false },
  batch: { items: [], selected: new Set(), page: 1, pageSize: 25, query: "" },
  mig: { items: [], selected: new Set(), page: 1, pageSize: 25, query: "" },
  archive: { items: [], categories: ["单串归档"], selected: new Set(), category: "all", query: "", dedupe: false },
  outputDir: ".tmp",
  outputDirAbs: "",
  review: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("#toast-root").appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `请求失败 (${res.status})`);
  return data;
}

function appendLog(ts, message) {
  const box = $("#log-box");
  box.textContent += `[${ts}] ${message}\n`;
  box.scrollTop = box.scrollHeight;
}

function updateCookieDot() {
  const ok = $("#cookie-input").value.trim().length > 0;
  $("#cookie-dot").className = `dot ${ok ? "ok" : "warn"}`;
}

// ==================== 主题与导航 ====================

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("xdnmb_theme", theme);
  $$("#theme-seg button").forEach((b) => b.classList.toggle("active", b.dataset.val === theme));
}

function initNavAndTheme() {
  $$(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.page;
      $$(".nav-item").forEach((b) => b.classList.toggle("active", b === btn));
      $$(".page").forEach((p) => p.classList.toggle("active", p.id === `page-${target}`));
      if (target === "archive") loadArchiveShelf(false);
    });
  });

  const savedTheme = localStorage.getItem("xdnmb_theme") || "system";
  applyTheme(savedTheme);
  $$("#theme-seg button").forEach((b) =>
    b.addEventListener("click", () => applyTheme(b.dataset.val))
  );

  $("#btn-open-output").addEventListener("click", async () => {
    try {
      await api("/api/open-output", { method: "POST" });
    } catch (e) {
      toast(e.message, "err");
    }
  });
}

// ==================== 同步单串与批量选项 ====================

function syncFormats(sourceId, targetId) {
  const srcInputs = $$(`#${sourceId} input[type="checkbox"]`);
  const dstInputs = $$(`#${targetId} input[type="checkbox"]`);
  srcInputs.forEach((inp) => {
    inp.addEventListener("change", () => {
      const match = dstInputs.find((d) => d.value === inp.value);
      if (match) match.checked = inp.checked;
    });
  });
}

function getSelectedFormats(containerId) {
  return $$(`#${containerId} input:checked`).map((i) => i.value);
}

function initSyncedControls() {
  syncFormats("single-formats", "batch-formats");
  syncFormats("batch-formats", "single-formats");

  $$('[data-sync="mode"]').forEach((seg) => {
    seg.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.mode = btn.dataset.val;
        $$('[data-sync="mode"] button').forEach((b) =>
          b.classList.toggle("active", b.dataset.val === state.mode)
        );
      });
    });
  });

  $$('[data-sync="md-path"]').forEach((seg) => {
    seg.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.mdPathType = btn.dataset.val;
        $$('[data-sync="md-path"] button').forEach((b) =>
          b.classList.toggle("active", b.dataset.val === state.mdPathType)
        );
      });
    });
  });

  ["filter-auto", "filter-smart", "filter-manual"].forEach((key) => {
    const prop = key.split("-")[1];
    $$(`[data-sync-check="${key}"]`).forEach((cb) => {
      cb.addEventListener("change", () => {
        state.filters[prop] = cb.checked;
        $$(`[data-sync-check="${key}"]`).forEach((other) => (other.checked = cb.checked));
      });
    });
  });
}

// ==================== 通用分页列表渲染 ====================

function getFilteredItems(bucket) {
  const q = bucket.query.trim().toLowerCase();
  if (!q) return bucket.items;
  return bucket.items.filter(
    (it) =>
      String(it.id).includes(q) ||
      (it.title || "").toLowerCase().includes(q) ||
      (it.content_preview || "").toLowerCase().includes(q)
  );
}

function renderList(kind) {
  const bucket = state[kind];
  const listEl = $(`#${kind}-list`);
  const infoEl = $(`#${kind}-page-info`);
  const startBtn = $(`#btn-${kind}-start`);

  const filtered = getFilteredItems(bucket);
  const totalPages = Math.max(1, Math.ceil(filtered.length / bucket.pageSize));
  bucket.page = Math.min(Math.max(1, bucket.page), totalPages);
  infoEl.textContent = `第 ${bucket.page} / ${totalPages} 页 · 共 ${filtered.length} 条`;

  const actionLabel = kind === "batch" ? "开始批量下载" : "开始迁移";
  startBtn.textContent = `${actionLabel} (${bucket.selected.size})`;

  if (!filtered.length) {
    listEl.innerHTML = `<div class="empty-state">${bucket.items.length ? "没有匹配筛选条件的串" : "暂无订阅数据"}</div>`;
    return;
  }

  const start = (bucket.page - 1) * bucket.pageSize;
  const pageItems = filtered.slice(start, start + bucket.pageSize);
  listEl.innerHTML = "";

  pageItems.forEach((item) => {
    const id = Number(item.id);
    const checked = bucket.selected.has(id);
    const row = document.createElement("div");
    row.className = `thread-item ${checked ? "selected" : ""}`;
    row.innerHTML = `
      <input type="checkbox" ${checked ? "checked" : ""} />
      <div class="thread-body">
        <div class="thread-top">
          <div class="thread-title"><span class="thread-id">No.${id}</span>${escapeHtml(item.title || "[无标题]")}</div>
          <div class="thread-time">${escapeHtml(item.time || "")}</div>
        </div>
        <div class="thread-preview">${escapeHtml(item.content_preview || "(无正文预览)")}</div>
      </div>
    `;
    const cb = row.querySelector("input");
    const toggle = (val) => {
      if (val) bucket.selected.add(id);
      else bucket.selected.delete(id);
      cb.checked = val;
      row.classList.toggle("selected", val);
      startBtn.textContent = `${actionLabel} (${bucket.selected.size})`;
    };
    row.addEventListener("click", (e) => {
      if (e.target !== cb) toggle(!cb.checked);
    });
    cb.addEventListener("change", () => toggle(cb.checked));
    listEl.appendChild(row);
  });
}

function escapeHtml(str) {
  return String(str).replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
}

function htmlToPlainText(raw) {
  const normalized = String(raw || "").replace(/<br\s*\/?>\n?/gi, "\n");
  try {
    const doc = new DOMParser().parseFromString(normalized, "text/html");
    return (doc.body && doc.body.textContent) || "";
  } catch (_) {
    return normalized.replace(/<[^>]+>/g, "");
  }
}

function bindListControls(kind) {
  const bucket = state[kind];
  $$(`#${kind}-ps button`).forEach((b) =>
    b.addEventListener("click", () => {
      bucket.pageSize = Number(b.dataset.val);
      bucket.page = 1;
      $$(`#${kind}-ps button`).forEach((x) => x.classList.toggle("active", x === b));
      renderList(kind);
    })
  );
  $(`#${kind}-prev`).addEventListener("click", () => {
    if (bucket.page > 1) { bucket.page--; renderList(kind); }
  });
  $(`#${kind}-next`).addEventListener("click", () => {
    const totalPages = Math.max(1, Math.ceil(getFilteredItems(bucket).length / bucket.pageSize));
    if (bucket.page < totalPages) { bucket.page++; renderList(kind); }
  });
  $(`#${kind}-search`).addEventListener("input", (e) => {
    bucket.query = e.target.value;
    bucket.page = 1;
    renderList(kind);
  });
  $(`#${kind}-sel-page`).addEventListener("click", () => {
    const filtered = getFilteredItems(bucket);
    const start = (bucket.page - 1) * bucket.pageSize;
    filtered.slice(start, start + bucket.pageSize).forEach((it) => bucket.selected.add(Number(it.id)));
    renderList(kind);
  });
  $(`#${kind}-sel-all`).addEventListener("click", () => {
    getFilteredItems(bucket).forEach((it) => bucket.selected.add(Number(it.id)));
    renderList(kind);
  });
  $(`#${kind}-sel-inv`).addEventListener("click", () => {
    getFilteredItems(bucket).forEach((it) => {
      const id = Number(it.id);
      if (bucket.selected.has(id)) bucket.selected.delete(id);
      else bucket.selected.add(id);
    });
    renderList(kind);
  });
  $(`#${kind}-sel-clr`).addEventListener("click", () => {
    bucket.selected.clear();
    renderList(kind);
  });
}

// ==================== 模态框与手动审核 ====================

function openTextModal(title, body) {
  $("#modal-text-title").textContent = title;
  $("#modal-text-body").textContent = body;
  $("#modal-text").classList.remove("hidden");
}

function initModals() {
  $$("[data-close]").forEach((el) =>
    el.addEventListener("click", () => $(`#${el.dataset.close}`).classList.add("hidden"))
  );

  $("#btn-cookie-help").addEventListener("click", () => openTextModal("Cookie 获取帮助", state.guides.cookie));
  $("#btn-uuid-help").addEventListener("click", () => openTextModal("订阅 UUID 获取教程", state.guides.uuid));

  $("#btn-words").addEventListener("click", async () => {
    try {
      const data = await api("/api/words");
      $("#words-textarea").value = (data.words || []).join("\n");
      $("#modal-words").classList.remove("hidden");
    } catch (e) {
      toast(e.message, "err");
    }
  });

  $("#btn-words-save").addEventListener("click", async () => {
    const words = $("#words-textarea").value.split("\n").map((s) => s.trim()).filter(Boolean);
    try {
      const res = await api("/api/words", { method: "POST", body: JSON.stringify({ words }) });
      toast(`词汇表已保存（共 ${res.words.length} 条）`, "ok");
      $("#modal-words").classList.add("hidden");
    } catch (e) {
      toast(e.message, "err");
    }
  });

  $("#btn-words-reset").addEventListener("click", async () => {
    try {
      const res = await api("/api/words/reset", { method: "POST" });
      $("#words-textarea").value = res.words.join("\n");
      toast("词汇表已恢复默认", "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  });

  // 手动审核交互
  $("#btn-review-del").addEventListener("click", () => reviewStep(true));
  $("#btn-review-keep").addEventListener("click", () => reviewStep(false));
  $("#btn-review-skip").addEventListener("click", finishReview);
  $("#btn-review-skip-x").addEventListener("click", finishReview);

  document.addEventListener("keydown", (e) => {
    if (!state.review) return;
    const tag = (e.target && e.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (e.key === "d" || e.key === "D") reviewStep(true);
    else if (e.key === "k" || e.key === "K") reviewStep(false);
    else if (e.key === "Escape") finishReview();
  });
}

function startManualReview(reviewId, candidates) {
  state.review = { id: reviewId, candidates, idx: 0, toDelete: [] };
  renderReviewCurrent();
  $("#modal-review").classList.remove("hidden");
}

function renderReviewCurrent() {
  const rv = state.review;
  if (!rv || rv.idx >= rv.candidates.length) {
    finishReview();
    return;
  }
  const cand = rv.candidates[rv.idx];
  const r = cand.reply || {};
  $("#review-title").textContent = `手动审核 · 第 ${rv.idx + 1} / ${rv.candidates.length} 条`;
  $("#review-reason").textContent = cand.reason === "short" ? "命中规则：短回复（≤25字且无图）" : "命中规则：无意义回复";
  let text = `标题：${r.title || "无标题"}\n\n${htmlToPlainText(r.content || "").trim()}`;
  if (r.img) text += `\n\n[图片] ${r.img}${r.ext || ""}`;
  $("#review-body").textContent = text;
}

function reviewStep(shouldDelete) {
  const rv = state.review;
  if (!rv) return;
  if (shouldDelete) rv.toDelete.push(rv.candidates[rv.idx].index);
  rv.idx++;
  renderReviewCurrent();
}

async function finishReview() {
  const rv = state.review;
  if (!rv) return;
  state.review = null;
  $("#modal-review").classList.add("hidden");
  try {
    await api("/api/review/submit", {
      method: "POST",
      body: JSON.stringify({ review_id: rv.id, delete_indices: rv.toDelete }),
    });
  } catch (e) {
    toast(e.message, "err");
  }
}

// ==================== 核心业务按钮 ====================

async function refreshSingleCacheBadge() {
  const badge = $("#single-cache-badge");
  if (!badge) return;
  const tid = ($("#single-id")?.value || "").trim();
  if (!tid) {
    badge.textContent = "";
    return;
  }
  try {
    const params = new URLSearchParams({
      thread_id: tid,
      mode: state.mode,
      extra_po: ($("#single-extra-po")?.value || "").trim(),
    });
    const res = await api(`/api/cache-status?${params.toString()}`);
    if (!res.valid) {
      badge.textContent = "";
    } else if (res.exists) {
      badge.textContent = `（已缓存 ${res.pages} 页 · ${res.replies} 回复）`;
      badge.style.color = "var(--accent)";
    } else {
      badge.textContent = "（暂无本地分页缓存）";
      badge.style.color = "";
    }
  } catch (_) {
    badge.textContent = "";
  }
}

function initActions() {
  $("#cookie-input").addEventListener("input", updateCookieDot);
  $("#btn-save-cookie").addEventListener("click", async () => {
    try {
      const res = await api("/api/cookie", {
        method: "POST",
        body: JSON.stringify({ cookie: $("#cookie-input").value }),
      });
      $("#cookie-input").value = res.cookie;
      updateCookieDot();
      toast("Cookie 已保存", "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  });

  $("#btn-open-archive")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/open-archive", { method: "POST" });
      toast(`离线书架已刷新（共 ${res.count} 串）`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  });

  $("#btn-clear-log").addEventListener("click", () => ($("#log-box").textContent = ""));

  let cacheTimer = null;
  const scheduleCacheCheck = () => {
    clearTimeout(cacheTimer);
    cacheTimer = setTimeout(refreshSingleCacheBadge, 320);
  };
  $("#single-id")?.addEventListener("input", scheduleCacheCheck);
  $("#single-extra-po")?.addEventListener("input", scheduleCacheCheck);
  $$('[data-sync="mode"] button').forEach((b) => b.addEventListener("click", scheduleCacheCheck));

  $("#btn-single-start").addEventListener("click", async () => {
    const formats = getSelectedFormats("single-formats");
    try {
      await api("/api/download/single", {
        method: "POST",
        body: JSON.stringify({
          cookie: $("#cookie-input").value.trim(),
          thread_id: $("#single-id").value.trim(),
          custom_title: $("#single-title").value.trim(),
          extra_po: $("#single-extra-po").value.trim(),
          formats,
          mode: state.mode,
          md_path_type: state.mdPathType,
          filter_auto: state.filters.auto,
          filter_smart: state.filters.smart,
          filter_manual: state.filters.manual,
          build_index: Boolean($("#single-build-index")?.checked),
          force_refresh: Boolean($("#single-force-refresh")?.checked),
        }),
      });
    } catch (e) {
      toast(e.message, "err");
    }
  });

  $("#btn-batch-fetch").addEventListener("click", async () => {
    const btn = $("#btn-batch-fetch");
    btn.disabled = true;
    btn.textContent = "获取中...";
    $("#batch-status").textContent = "正在拉取最新订阅列表...";
    $("#batch-progress").classList.add("indeterminate");
    try {
      const res = await api("/api/subscriptions", {
        method: "POST",
        body: JSON.stringify({
          cookie: $("#cookie-input").value.trim(),
          uuid: $("#batch-uuid").value.trim(),
          save_uuid: true,
        }),
      });
      state.batch.items = res.items || [];
      state.batch.selected.clear();
      state.batch.page = 1;
      renderList("batch");
      $("#batch-status").textContent = `已获取 ${state.batch.items.length} 个订阅串`;
      toast(`已获取 ${state.batch.items.length} 个订阅串`, "ok");
    } catch (e) {
      $("#batch-status").textContent = `获取失败: ${e.message}`;
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "获取订阅列表";
      $("#batch-progress").classList.remove("indeterminate");
      $("#batch-progress").style.width = "0%";
    }
  });

  $("#btn-batch-start").addEventListener("click", async () => {
    const selectedThreads = state.batch.items.filter((it) => state.batch.selected.has(Number(it.id)));
    if (!selectedThreads.length) return toast("请至少选择一个订阅串", "err");
    try {
      await api("/api/download/batch", {
        method: "POST",
        body: JSON.stringify({
          cookie: $("#cookie-input").value.trim(),
          threads: selectedThreads,
          formats: getSelectedFormats("batch-formats"),
          mode: state.mode,
          md_path_type: state.mdPathType,
          filter_auto: state.filters.auto,
          filter_smart: state.filters.smart,
          filter_manual: state.filters.manual,
          build_index: Boolean($("#batch-build-index")?.checked),
          force_refresh: Boolean($("#batch-force-refresh")?.checked),
        }),
      });
    } catch (e) {
      toast(e.message, "err");
    }
  });

  $("#btn-mig-fetch").addEventListener("click", async () => {
    const btn = $("#btn-mig-fetch");
    btn.disabled = true;
    btn.textContent = "获取中...";
    $("#mig-status").textContent = "正在拉取源订阅列表...";
    $("#mig-progress").classList.add("indeterminate");
    try {
      const res = await api("/api/subscriptions", {
        method: "POST",
        body: JSON.stringify({
          cookie: $("#cookie-input").value.trim(),
          uuid: $("#mig-source").value.trim(),
          save_uuid: false,
        }),
      });
      state.mig.items = res.items || [];
      state.mig.selected.clear();
      state.mig.page = 1;
      renderList("mig");
      $("#mig-status").textContent = `已获取源订阅 ${state.mig.items.length} 条`;
      toast(`已获取源订阅 ${state.mig.items.length} 条`, "ok");
    } catch (e) {
      $("#mig-status").textContent = `获取失败: ${e.message}`;
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "获取源列表";
      $("#mig-progress").classList.remove("indeterminate");
      $("#mig-progress").style.width = "0%";
    }
  });

  $("#btn-mig-start").addEventListener("click", async () => {
    const ids = Array.from(state.mig.selected);
    if (!ids.length) return toast("请至少选择一个要迁移的串", "err");
    try {
      await api("/api/migrate", {
        method: "POST",
        body: JSON.stringify({
          cookie: $("#cookie-input").value.trim(),
          source_uuid: $("#mig-source").value.trim(),
          target_uuid: $("#mig-target").value.trim(),
          thread_ids: ids,
        }),
      });
    } catch (e) {
      toast(e.message, "err");
    }
  });
}

// ==================== SSE 事件流与心跳 ====================

function initSSE() {
  const es = new EventSource("/api/events");
  es.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "log") {
      appendLog(msg.ts, msg.message);
    } else if (msg.type === "task_state") {
      if (msg.task === "single") {
        $("#btn-single-start").disabled = msg.running;
        $("#btn-single-start").textContent = msg.running ? "下载中..." : "开始下载";
        $("#single-progress").classList.toggle("indeterminate", msg.running);
        if (!msg.running) $("#single-progress").style.width = "0%";
      } else if (msg.task === "batch") {
        $("#btn-batch-start").disabled = msg.running;
        $("#btn-batch-start").textContent = msg.running ? "批量下载中..." : `开始批量下载 (${state.batch.selected.size})`;
      } else if (msg.task === "migrate") {
        $("#btn-mig-start").disabled = msg.running;
        $("#btn-mig-start").textContent = msg.running ? "迁移中..." : `开始迁移 (${state.mig.selected.size})`;
      }
    } else if (msg.type === "progress") {
      const pct = msg.total ? Math.round((msg.current / msg.total) * 100) : 0;
      if (msg.task === "batch") {
        $("#batch-status").textContent = msg.message;
        $("#batch-progress").style.width = `${pct}%`;
      } else if (msg.task === "migrate") {
        $("#mig-status").textContent = msg.message;
        $("#mig-progress").style.width = `${pct}%`;
      }
    } else if (msg.type === "task_done") {
      if (msg.ok) {
        if (msg.task === "single") {
          toast(`下载完成：${msg.result.title}`, "ok");
          refreshSingleCacheBadge();
        } else if (msg.task === "batch") {
          toast(`批量完成：成功 ${msg.result.success} / 失败 ${msg.result.failed.length}`, "ok");
        } else if (msg.task === "migrate") {
          toast(`迁移完成：成功 ${msg.result.success} / 跳过 ${msg.result.skipped}`, "ok");
        }
      } else {
        toast(msg.error || "任务失败", "err");
      }
    } else if (msg.type === "review_request") {
      startManualReview(msg.review_id, msg.candidates || []);
    }
  };
}

function bindPywebviewBridge() {
  if (!window.pywebview || !window.pywebview.api) return;
  document.body.classList.add("desktop-shell");

  $("#win-min").onclick = () => window.pywebview.api.minimize();
  $("#win-max").onclick = () => window.pywebview.api.toggle_maximize();
  $("#win-close").onclick = () => window.pywebview.api.close();

  [$(".brand"), $("#titlebar-drag")].forEach((zone) => {
    if (!zone) return;
    zone.ondblclick = (e) => {
      if (e.target.closest("input, button, a, textarea, select")) return;
      window.pywebview.api.toggle_maximize();
    };
  });
}

function initDesktopWindowControls() {
  $("#btn-open-xdao").addEventListener("click", () => {
    const url = "https://www.nmbxd1.com";
    if (window.pywebview && window.pywebview.api) {
      window.pywebview.api.open_external(url);
    } else {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  });

  if (window.pywebview) {
    bindPywebviewBridge();
  } else {
    window.addEventListener("pywebviewready", bindPywebviewBridge);
  }
}

// ==================== 离线书架管理 ====================

function applyArchiveShelfData(data) {
  state.archive.items = data.items || [];
  state.archive.categories = data.categories || ["单串归档"];
  const validPaths = new Set(state.archive.items.map((it) => it.relPath));
  state.archive.selected.forEach((p) => {
    if (!validPaths.has(p)) state.archive.selected.delete(p);
  });

  const filterSel = $("#archive-cat-filter");
  if (filterSel) {
    const prev = state.archive.category;
    filterSel.innerHTML =
      `<option value="all">全部分类 (${state.archive.items.length})</option>` +
      state.archive.categories
        .map((c) => {
          const cnt = state.archive.items.filter((i) => i.group === c).length;
          return `<option value="${escapeHtml(c)}">${escapeHtml(c)} (${cnt})</option>`;
        })
        .join("");
    filterSel.value = prev === "all" || state.archive.categories.includes(prev) ? prev : "all";
    state.archive.category = filterSel.value;
  }

  const moveSel = $("#archive-move-target");
  if (moveSel) {
    const prevMove = moveSel.value;
    const movableCats = state.archive.categories.filter((c) => !c.startsWith("订阅_"));
    moveSel.innerHTML = movableCats
      .map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`)
      .join("");
    if (prevMove && movableCats.includes(prevMove)) moveSel.value = prevMove;
  }

  renderArchiveList();
}

function updateOutputDirUI(dir, absPath) {
  state.outputDir = dir || ".tmp";
  state.outputDirAbs = absPath || "";
  const badge = $("#sidebar-output-dir");
  if (badge) {
    const shortName = state.outputDir === ".tmp"
      ? ".tmp"
      : state.outputDir.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || state.outputDir;
    badge.textContent = shortName;
    const btn = $("#btn-open-output");
    if (btn && state.outputDirAbs) btn.title = state.outputDirAbs;
  }
  const inp = $("#output-dir-input");
  if (inp) {
    inp.value = state.outputDir;
    if (state.outputDirAbs) inp.title = state.outputDirAbs;
  }
}

function getFilteredArchiveItems() {
  const q = state.archive.query.trim().toLowerCase();
  const cat = state.archive.category;
  const matched = state.archive.items.filter((it) => {
    if (cat !== "all" && it.group !== cat) return false;
    if (q) {
      const hay = `${it.title || ""} No.${it.threadId} ${it.uid || ""} ${it.preview || ""} ${it.group || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const latestByThread = new Map();
  const countByThread = new Map();
  matched.forEach((it) => {
    const key = String(it.threadId || it.relPath);
    countByThread.set(key, (countByThread.get(key) || 0) + 1);
    const cur = latestByThread.get(key);
    if (
      !cur ||
      (it.mtime || 0) > (cur.mtime || 0) ||
      ((it.mtime || 0) === (cur.mtime || 0) && (it.replyCount || 0) > (cur.replyCount || 0))
    ) {
      latestByThread.set(key, it);
    }
  });

  const annotated = matched.map((it) => {
    const key = String(it.threadId || it.relPath);
    const isLatest = latestByThread.get(key) === it;
    const dupTotal = countByThread.get(key) || 1;
    return { ...it, _isOlder: !isLatest, _olderCount: isLatest ? dupTotal - 1 : 0 };
  });

  return state.archive.dedupe ? annotated.filter((it) => !it._isOlder) : annotated;
}

function renderArchiveList() {
  const listEl = $("#archive-list");
  const moveBtn = $("#btn-archive-move");
  const filtered = getFilteredArchiveItems();
  const collapsed = state.archive.dedupe
    ? filtered.reduce((sum, it) => sum + (it._olderCount || 0), 0)
    : 0;
  const statusText = `共收录 ${state.archive.items.length} 串 · 当前显示 ${filtered.length} 串`
    + (collapsed > 0 ? `（已折叠 ${collapsed} 份旧快照）` : "")
    + ` · 已选 ${state.archive.selected.size} 串`;
  $("#archive-status").textContent = statusText;
  moveBtn.textContent = `移动选中 (${state.archive.selected.size})`;

  if (!filtered.length) {
    listEl.innerHTML = `<div class="empty-state">${
      state.archive.items.length ? "没有匹配的离线归档串" : "暂无离线 HTML 归档，可先在单串或批量页勾选导出 HTML"
    }</div>`;
    return;
  }

  listEl.innerHTML = "";
  filtered.forEach((item) => {
    const rp = item.relPath;
    const checked = state.archive.selected.has(rp);
    const modeTag = item.mode === "local" ? "本地图" : "在线图";
    const dupBadge = item._isOlder
      ? ' · <span style="color:#c44536;font-weight:600;">旧快照</span>'
      : (state.archive.dedupe && item._olderCount > 0
        ? ` · 折叠 ${item._olderCount} 旧快照`
        : "");
    const row = document.createElement("div");
    row.className = `thread-item ${checked ? "selected" : ""}`;
    row.innerHTML = `
      <input type="checkbox" ${checked ? "checked" : ""} />
      <div class="thread-body">
        <div class="thread-top">
          <div class="thread-title"><span class="thread-id">No.${item.threadId}</span>${escapeHtml(item.title || "无标题")}</div>
          <div class="thread-time">${escapeHtml(item.group)} · ${modeTag} · ${item.replyCount} 回复${dupBadge}</div>
        </div>
        <div class="thread-preview">${escapeHtml(item.preview || "(无正文摘要)")}</div>
      </div>
    `;
    const cb = row.querySelector("input");
    const toggle = (val) => {
      if (val) state.archive.selected.add(rp);
      else state.archive.selected.delete(rp);
      cb.checked = val;
      row.classList.toggle("selected", val);
      $("#archive-status").textContent = `共收录 ${state.archive.items.length} 串 · 当前显示 ${filtered.length} 串`
        + (collapsed > 0 ? `（已折叠 ${collapsed} 份旧快照）` : "")
        + ` · 已选 ${state.archive.selected.size} 串`;
      moveBtn.textContent = `移动选中 (${state.archive.selected.size})`;
    };
    row.addEventListener("click", (e) => {
      if (e.target !== cb) toggle(!cb.checked);
    });
    cb.addEventListener("change", () => toggle(cb.checked));
    listEl.appendChild(row);
  });
}

async function loadArchiveShelf(showToast = false) {
  try {
    const res = await api("/api/archive/list");
    if (res.output_dir) updateOutputDirUI(res.output_dir, res.output_dir_abs);
    applyArchiveShelfData(res);
    if (showToast) toast(`书架已刷新（共 ${res.count} 串）`, "ok");
  } catch (e) {
    toast("加载书架失败：" + e.message, "err");
  }
}

async function saveOutputDirAndRefresh(targetPath) {
  try {
    const res = await api("/api/output-dir", {
      method: "POST",
      body: JSON.stringify({ output_dir: targetPath }),
    });
    updateOutputDirUI(res.output_dir, res.output_dir_abs);
    state.archive.selected.clear();
    await loadArchiveShelf(false);
    toast(`输出与书架根目录已切换为：${res.output_dir_abs}`, "ok");
  } catch (e) {
    toast(e.message, "err");
  }
}

function initArchivePage() {
  $("#btn-output-browse")?.addEventListener("click", async () => {
    const bridge = window.pywebview && window.pywebview.api;
    if (bridge && typeof bridge.choose_output_dir === "function") {
      try {
        const picked = await bridge.choose_output_dir();
        if (picked) {
          $("#output-dir-input").value = picked;
          await saveOutputDirAndRefresh(picked);
        }
      } catch (e) {
        toast("选择目录失败：" + e.message, "err");
      }
    } else {
      toast("浏览器调试模式请直接输入或粘贴目录路径后点击「应用路径」", "ok");
      $("#output-dir-input")?.focus();
    }
  });

  $("#btn-output-save")?.addEventListener("click", async () => {
    const val = ($("#output-dir-input")?.value || "").trim();
    await saveOutputDirAndRefresh(val || ".tmp");
  });

  $("#btn-output-reset")?.addEventListener("click", async () => {
    await saveOutputDirAndRefresh(".tmp");
  });

  $("#archive-dedupe")?.addEventListener("change", (e) => {
    state.archive.dedupe = !!e.target.checked;
    renderArchiveList();
  });

  $("#btn-archive-refresh")?.addEventListener("click", () => loadArchiveShelf(true));
  $("#btn-archive-open")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/open-archive", { method: "POST" });
      toast(`已在浏览器打开离线书架（共 ${res.count} 串）`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  });

  $("#btn-archive-new-cat")?.addEventListener("click", async () => {
    const inp = $("#archive-new-cat");
    const name = inp.value.trim();
    if (!name) return toast("请输入新分类名称", "err");
    try {
      const res = await api("/api/archive/category", {
        method: "POST",
        body: JSON.stringify({ name }),
      });
      inp.value = "";
      applyArchiveShelfData(res.shelf);
      $("#archive-move-target").value = res.category;
      toast(`已创建分类「${res.category}」`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  });

  $("#archive-cat-filter")?.addEventListener("change", (e) => {
    state.archive.category = e.target.value;
    renderArchiveList();
  });

  $("#archive-search")?.addEventListener("input", (e) => {
    state.archive.query = e.target.value;
    renderArchiveList();
  });

  $("#archive-sel-all")?.addEventListener("click", () => {
    getFilteredArchiveItems().forEach((it) => state.archive.selected.add(it.relPath));
    renderArchiveList();
  });
  $("#archive-sel-inv")?.addEventListener("click", () => {
    getFilteredArchiveItems().forEach((it) => {
      if (state.archive.selected.has(it.relPath)) state.archive.selected.delete(it.relPath);
      else state.archive.selected.add(it.relPath);
    });
    renderArchiveList();
  });
  $("#archive-sel-clr")?.addEventListener("click", () => {
    state.archive.selected.clear();
    renderArchiveList();
  });

  $("#btn-archive-move")?.addEventListener("click", async () => {
    const rel_paths = Array.from(state.archive.selected);
    if (!rel_paths.length) return toast("请先勾选要移动的串", "err");
    const target_category = $("#archive-move-target").value || "单串归档";
    try {
      const res = await api("/api/archive/move", {
        method: "POST",
        body: JSON.stringify({ rel_paths, target_category }),
      });
      state.archive.selected.clear();
      applyArchiveShelfData(res.shelf);
      const errCnt = (res.errors || []).length;
      if (errCnt > 0) {
        toast(`移动完成：成功 ${res.moved}，失败 ${errCnt}（${res.errors[0].error || "请检查文件占用"}）`, "err");
      } else {
        toast(`已移动 ${res.moved} 串到「${target_category}」` + (res.skipped ? `（跳过 ${res.skipped}）` : ""), "ok");
      }
    } catch (e) {
      toast(e.message, "err");
    }
  });

  $("#btn-archive-delete")?.addEventListener("click", async () => {
    const rel_paths = Array.from(state.archive.selected);
    if (!rel_paths.length) return toast("请先勾选要删除的串", "err");
    if (!window.confirm(`确定删除选中的 ${rel_paths.length} 个离线串及其本地配图吗？此操作不可撤销。`)) {
      return;
    }
    try {
      const res = await api("/api/archive/delete", {
        method: "POST",
        body: JSON.stringify({ rel_paths }),
      });
      state.archive.selected.clear();
      applyArchiveShelfData(res.shelf);
      const errCnt = (res.errors || []).length;
      if (errCnt > 0) {
        toast(`删除完成：成功 ${res.deleted}，失败 ${errCnt}（${res.errors[0].error || "请检查文件占用"}）`, "err");
      } else {
        toast(`已删除 ${res.deleted} 串并同步刷新书架`, "ok");
      }
    } catch (e) {
      toast(e.message, "err");
    }
  });
}

// ==================== 启动初始化 ====================

async function boot() {
  initDesktopWindowControls();
  initNavAndTheme();
  initSyncedControls();
  bindListControls("batch");
  bindListControls("mig");
  initArchivePage();
  initModals();
  initActions();
  initSSE();

  try {
    const data = await api("/api/state");
    state.guides = data.guides || state.guides;
    if (data.cookie) {
      $("#cookie-input").value = data.cookie;
      appendLog(new Date().toTimeString().slice(0, 8), "已加载保存的 Cookie");
    } else {
      appendLog(new Date().toTimeString().slice(0, 8), "未检测到保存的 Cookie，请在顶部配置");
    }
    updateCookieDot();
    if (data.uuid) $("#batch-uuid").value = data.uuid;
    updateOutputDirUI(data.output_dir || ".tmp", data.output_dir_abs || "");
    if (data.busy) {
      if (data.busy.single) {
        $("#btn-single-start").disabled = true;
        $("#btn-single-start").textContent = "下载中...";
        $("#single-progress").classList.add("indeterminate");
      }
      if (data.busy.batch) {
        $("#btn-batch-start").disabled = true;
        $("#btn-batch-start").textContent = "批量下载中...";
      }
      if (data.busy.migrate) {
        $("#btn-mig-start").disabled = true;
        $("#btn-mig-start").textContent = "迁移中...";
      }
    }
    if (data.pending_review && data.pending_review.review_id) {
      startManualReview(data.pending_review.review_id, data.pending_review.candidates || []);
    }
  } catch (e) {
    toast("初始化状态失败：" + e.message, "err");
  }
}

boot();
