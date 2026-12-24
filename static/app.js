(() => {
  "use strict";

  const RTSS_BOOL_KEYS = [
    "EnableOSD",
    "EnableStat",
    "EnableBgnd",
    "EnableFill",
    "IntegerFramerate",
    "EnableFrametimeHistory",
  ];

  const RTSS_COLOR_KEYS = ["BaseColor", "BgndColor", "FillColor"];

  const RTSS_NUM_KEYS = [
    "PositionX",
    "PositionY",
    "ZoomRatio",
    "CoordinateSpace",
    "RefreshPeriod",
    "FrametimeHistoryWidth",
    "FrametimeHistoryHeight",
    "FrametimeHistoryStyle",
    "Limit",
  ];

  const RTSS_ALL_KEYS = [...RTSS_BOOL_KEYS, ...RTSS_COLOR_KEYS, ...RTSS_NUM_KEYS];
  const SETTINGS_KEYS = ["OSDLayout", "ShowOSDTime"];
  const SOURCE_EDIT_KEYS = ["ShowInOSD", "OSDItemType", "GraphColor", "Group", "active"];
  const BENCHMARK_SOURCES = new Set(["Framerate Min", "Framerate Avg", "Framerate Max", "Framerate 1% Low", "Framerate 0.1% Low"]);

  const TELEMETRY_INTERVAL_MS = 2000;
  const TELEMETRY_STALE_MS = 6500;

  // 应用状态
  let originalState = null;
  let draftState = null;

  let activeFilter = "all";
  let searchQuery = "";
  let isSaving = false;
  let applyingProfileNum = null;

  // RTSS 软件判定与排除名单状态（独立于主表单草稿）
  let rtssExclusions = [];
  let rtssCandidates = null;
  let exclusionsError = "";
  let exclusionsNotice = "";
  let exclusionsPending = false;

  // 遥测状态
  let telemetryGpus = [];
  let selectedGpuIndex = 0;
  let lastTelemetryOkAt = 0;
  let telemetryErrorMsg = "";
  let telemetryInFlight = false;

  // 帧时间模拟缓冲区
  const ftHistory = Array.from({ length: 48 }, (_, i) => 6.7 + Math.sin(i * 0.35) * 0.55);
  let lastFtTick = 0;

  // DOM 缓存
  const el = {
    badgeAb: document.getElementById("badge-afterburner"),
    badgeRtss: document.getElementById("badge-rtss"),
    badgeAdmin: document.getElementById("badge-admin"),
    badgeRevision: document.getElementById("badge-revision"),
    optRestartRtss: document.getElementById("opt-restart-rtss"),
    optRestartAb: document.getElementById("opt-restart-ab"),
    btnRefresh: document.getElementById("btn-refresh"),
    btnReset: document.getElementById("btn-reset"),
    btnSave: document.getElementById("btn-save"),
    btnSaveLabel: document.getElementById("btn-save-label"),
    dirtyCount: document.getElementById("dirty-count"),

    bannerAdmin: document.getElementById("banner-admin"),
    bannerError: document.getElementById("banner-error"),
    bannerErrorMsg: document.getElementById("banner-error-msg"),
    btnRetryState: document.getElementById("btn-retry-state"),
    btnDismissError: document.getElementById("btn-dismiss-error"),
    bannerSuccess: document.getElementById("banner-success"),
    bannerSuccessMsg: document.getElementById("banner-success-msg"),
    btnDismissSuccess: document.getElementById("btn-dismiss-success"),

    telemetryPanel: document.querySelector(".telemetry-panel"),
    telemetryGpuName: document.getElementById("telemetry-gpu-name"),
    telemetryGpuTabs: document.getElementById("telemetry-gpu-tabs"),
    telemetryStatusPill: document.getElementById("telemetry-status-pill"),
    telemetryUpdated: document.getElementById("telemetry-updated"),
    telemetryErrorBar: document.getElementById("telemetry-error-bar"),
    metricTemp: document.getElementById("metric-temp"),
    metricUsage: document.getElementById("metric-usage"),
    metricCore: document.getElementById("metric-core"),
    metricMemory: document.getElementById("metric-memory"),
    metricPower: document.getElementById("metric-power"),
    metricLimitSub: document.getElementById("metric-limit-sub"),
    metricFan: document.getElementById("metric-fan"),
    barTemp: document.getElementById("bar-temp"),
    barUsage: document.getElementById("bar-usage"),
    barFan: document.getElementById("bar-fan"),

    tabBadgeSources: document.getElementById("tab-badge-sources"),

    settingOsdLayout: document.getElementById("setting-osd-layout"),
    settingShowOsdTime: document.getElementById("setting-show-osd-time"),
    sourceSearch: document.getElementById("source-search"),
    sourceFilters: Array.from(document.querySelectorAll("#source-filters .filter-pill")),
    sourcesList: document.getElementById("sources-list"),
    benchmarkHint: document.getElementById("benchmark-hint"),

    anchorXHint: document.getElementById("anchor-x-hint"),
    anchorYHint: document.getElementById("anchor-y-hint"),
    hintFtWidth: document.getElementById("hint-ft-width"),
    hintFtHeight: document.getElementById("hint-ft-height"),

    btnRefreshExclusions: document.getElementById("btn-refresh-exclusions"),
    exclusionsReadonlyNotice: document.getElementById("exclusions-readonly-notice"),
    exclusionsError: document.getElementById("exclusions-error"),
    exclusionsErrorMsg: document.getElementById("exclusions-error-msg"),
    btnRetryExclusions: document.getElementById("btn-retry-exclusions"),
    exclusionsStatus: document.getElementById("exclusions-status"),
    rtssExclusionsRestart: document.getElementById("rtss-exclusions-restart"),
    exclusionsManualForm: document.getElementById("exclusions-manual-form"),
    exclusionsManualInput: document.getElementById("exclusions-manual-input"),
    btnAddManualExclusion: document.getElementById("btn-add-manual-exclusion"),
    exclusionsCandidatesCount: document.getElementById("exclusions-candidates-count"),
    btnExcludeRecommended: document.getElementById("btn-exclude-recommended"),
    exclusionsCandidatesList: document.getElementById("exclusions-candidates-list"),
    exclusionsListCount: document.getElementById("exclusions-list-count"),
    exclusionsCurrentList: document.getElementById("exclusions-current-list"),

    profilesGrid: document.getElementById("profiles-grid"),

    previewStage: document.getElementById("preview-stage"),
    previewOsdDisabled: document.getElementById("preview-osd-disabled"),
    previewOsdBox: document.getElementById("preview-osd-box"),
    previewOsdClock: document.getElementById("preview-osd-clock"),
    previewOsdGroups: document.getElementById("preview-osd-groups"),
    previewFtWrap: document.getElementById("preview-frametime-wrap"),
    previewFtVal: document.getElementById("preview-ft-val"),
    previewFtCanvas: document.getElementById("preview-ft-canvas"),
    previewAnchorSummary: document.getElementById("preview-anchor-summary"),
    previewEnabledCount: document.getElementById("preview-enabled-count"),
    previewLayoutLabel: document.getElementById("preview-layout-label"),
    previewZoomLabel: document.getElementById("preview-zoom-label"),
    previewLimitLabel: document.getElementById("preview-limit-label"),

    changesStatus: document.getElementById("changes-status"),
    changesList: document.getElementById("changes-list"),
  };

  // ==================== 工具函数 ====================

  function isNil(v) {
    return v === null || v === undefined;
  }

  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function formatTime(date) {
    return `${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
  }

  function colorToHex(value) {
    return value === null ? null : value.toUpperCase();
  }

  function setStatusPill(pillEl, variant, text) {
    pillEl.className = `status-pill ${variant}`;
    pillEl.replaceChildren();
    const dot = document.createElement("i");
    dot.className = "status-dot";
    const span = document.createElement("span");
    span.textContent = text;
    pillEl.append(dot, span);
  }

  function ensureSelectOption(selectEl, value, label) {
    const strVal = String(value);
    const exists = Array.from(selectEl.options).some((opt) => opt.value === strVal);
    if (!exists) {
      const opt = document.createElement("option");
      opt.value = strVal;
      opt.textContent = label || `${strVal} · 自定义`;
      selectEl.appendChild(opt);
    }
  }

  function showError(message, showRetry = false) {
    el.bannerErrorMsg.textContent = message;
    el.btnRetryState.classList.toggle("hidden", !showRetry);
    el.bannerError.classList.remove("hidden");
  }

  function hideError() {
    el.bannerError.classList.add("hidden");
  }

  function showSuccess(message) {
    el.bannerSuccessMsg.textContent = message;
    el.bannerSuccess.classList.remove("hidden");
  }

  function hideSuccess() {
    el.bannerSuccess.classList.add("hidden");
  }

  async function apiRequest(url, options = {}) {
    let res;
    try {
      res = await fetch(url, {
        cache: "no-store",
        ...options,
        headers: {
          Accept: "application/json",
          ...(options.body ? { "Content-Type": "application/json" } : {}),
          ...options.headers,
        },
      });
    } catch (err) {
      throw new Error(`无法连接本地服务 (${url})：${err.message}`);
    }

    const payload = await res.json();
    if (!res.ok) throw new Error(payload.error);
    return payload;
  }

  // ==================== 差异计算与保存载荷 ====================
  function getOrderedNames(state) {
    return state.sources.filter((s) => s.ordered === true).map((s) => s.name);
  }

  function computeDiff() {
    const summary = [];
    const settingsDiff = {};
    const origSettings = originalState.settings;
    const draftSettings = draftState.settings;

    for (const key of SETTINGS_KEYS) {
      if (draftSettings[key] !== origSettings[key]) {
        settingsDiff[key] = draftSettings[key];
        summary.push(`settings.${key}: ${origSettings[key] ?? "null"} → ${draftSettings[key] ?? "null"}`);
      }
    }

    const rtssDiff = {};
    const origRtss = originalState.rtss;
    const draftRtss = draftState.rtss;
    for (const key of RTSS_ALL_KEYS) {
      if (draftRtss[key] !== origRtss[key]) {
        rtssDiff[key] = draftRtss[key];
        summary.push(`rtss.${key}: ${origRtss[key] ?? "null"} → ${draftRtss[key] ?? "null"}`);
      }
    }

    const origSourceMap = new Map(originalState.sources.map((s) => [s.name, s]));
    const sourcesDiff = Object.create(null);
    for (const src of draftState.sources) {
      const orig = origSourceMap.get(src.name);
      const changed = {};
      let hasChange = false;
      for (const k of SOURCE_EDIT_KEYS) {
        if (src[k] !== orig[k]) {
          changed[k] = src[k];
          hasChange = true;
        }
      }
      if (hasChange) {
        sourcesDiff[src.name] = changed;
        const fields = Object.keys(changed).join(", ");
        summary.push(`监控项 [${src.label}]: ${fields}`);
      }
    }

    const origOrder = getOrderedNames(originalState);
    const draftOrder = getOrderedNames(draftState);
    let orderDiff = null;
    if (
      origOrder.length !== draftOrder.length ||
      origOrder.some((name, idx) => name !== draftOrder[idx])
    ) {
      orderDiff = draftOrder;
      summary.push(`监控项排序: 已调整 (${draftOrder.length} 项可排序源)`);
    }

    return {
      settings: settingsDiff,
      rtss: rtssDiff,
      sources: sourcesDiff,
      order: orderDiff,
      summary,
      count: summary.length,
    };
  }

  function isSourceDirty(sourceName) {
    const orig = originalState.sources.find((s) => s.name === sourceName);
    const cur = draftState.sources.find((s) => s.name === sourceName);
    return SOURCE_EDIT_KEYS.some((k) => orig[k] !== cur[k]);
  }

  // ==================== 状态加载与保存 ====================
  async function loadState(preserveProfile = false) {
    const keepEditor = profileDirty() && preserveProfile;
    if (profileDirty() && !keepEditor && !confirm("刷新将放弃当前 Profile 未保存的修改，继续？")) return;
    document.querySelector("main").inert = true;
    document.getElementById("panel-profiles").inert = true;
    el.btnRefresh.disabled = true;
    try {
      const data = await apiRequest("/api/state");
      if (!data || typeof data !== "object" || !Array.isArray(data.sources)) {
        throw new Error("配置接口返回格式不完整");
      }
      originalState = structuredClone(data);
      draftState = structuredClone(data);
      if (!exclusionsPending) rtssExclusions = data.exclusions;
      if (editor && !keepEditor) {
        const profile = editor.readOnly ? defaultsCard(data) : data.profiles[editor.original.number - 1];
        if (profile.available) openEditor(profile, data.profileRevision);
        else { editor = null; vf("editor").hidden = true; }
      }
      hideError();
      renderAll();
      if (!exclusionsPending) loadRtssExclusions();
      document.querySelector("main").inert = false;
      document.getElementById("panel-profiles").inert = false;
    } catch (err) {
      showError(`加载配置失败：${err.message}`, true);
      renderDisconnectedTopbar();
    } finally {
      el.btnRefresh.disabled = false;
    }
  }

  async function saveChanges() {
    if (isSaving) return;
    const diff = computeDiff();
    if (diff.count === 0) return;

    const invalid = document.querySelector("main input:invalid");
    if (invalid) { invalid.reportValidity(); return; }
    const restart = [];
    if (el.optRestartRtss.checked) restart.push("rtss");
    if (el.optRestartAb.checked) restart.push("afterburner");

    const payload = {
      revision: originalState.revision,
      settings: diff.settings,
      rtss: diff.rtss,
      sources: diff.sources,
      order: diff.order,
      restart,
    };

    document.querySelector("main").inert = true;
    document.getElementById("panel-profiles").inert = true;
    el.btnRefresh.disabled = true;
    isSaving = true;
    hideError();
    hideSuccess();
    updateDirtyUI();

    try {
      const res = await apiRequest("/api/save", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      showSuccess("配置已保存，备份位于 " + res.backup);
      await loadState(true);
    } catch (err) {
      document.querySelector("main").inert = false;
      document.getElementById("panel-profiles").inert = false;
      el.btnRefresh.disabled = false;
      showError(`保存失败：${err.message}`, false);
    } finally {
      isSaving = false;
      updateDirtyUI();
    }
  }

  async function applyProfile(profileNumber) {
    if (applyingProfileNum !== null) return;
    applyingProfileNum = profileNumber;
    hideError();
    hideSuccess();
    renderProfiles();

    try {
      const res = await apiRequest("/api/profile/apply", {
        method: "POST",
        body: JSON.stringify({ number: Number(profileNumber) }),
      });
      showSuccess("已向 Afterburner 发送 Profile " + res.number + " 切换指令。");
    } catch (err) {
      showError(`应用超频配置 #${profileNumber} 失败：${err.message}`, false);
    } finally {
      applyingProfileNum = null;
      renderProfiles();
    }
  }

  // ==================== 实时遥测 (每 2s) ====================
  function parseNumeric(val) {
    if (isNil(val)) return null;
    const str = String(val).trim();
    if (!str || str.toUpperCase() === "N/A") return null;
    const m = str.match(/-?\d+(\.\d+)?/);
    if (!m) return null;
    const num = Number(m[0]);
    return Number.isFinite(num) ? num : null;
  }

  function formatMetricValue(val, unit) {
    if (isNil(val)) return "N/A";
    const str = String(val).trim();
    if (!str || str.toUpperCase() === "N/A") return "N/A";
    // 若本身已包含单位字符则直接显示
    if (/[a-zA-Z%°℃]/.test(str)) return str;
    return `${str} ${unit}`;
  }

  function renderTelemetry() {
    const now = Date.now();
    const isStale = lastTelemetryOkAt > 0 && now - lastTelemetryOkAt > TELEMETRY_STALE_MS;

    if (telemetryErrorMsg) {
      setStatusPill(el.telemetryStatusPill, "pill-err", "遥测异常");
      el.telemetryErrorBar.textContent = `遥测获取失败：${telemetryErrorMsg}`;
      el.telemetryErrorBar.classList.remove("hidden");
      el.telemetryPanel.classList.add("is-stale");
    } else if (isStale) {
      setStatusPill(el.telemetryStatusPill, "pill-warn", "数据已过期");
      el.telemetryErrorBar.textContent = "超过 6 秒未收到新的遥测响应，当前数值可能已过期。";
      el.telemetryErrorBar.classList.remove("hidden");
      el.telemetryPanel.classList.add("is-stale");
    } else if (lastTelemetryOkAt > 0) {
      setStatusPill(el.telemetryStatusPill, "pill-ok", "实时遥测 · 2s");
      el.telemetryErrorBar.classList.add("hidden");
      el.telemetryPanel.classList.remove("is-stale");
    }

    if (lastTelemetryOkAt > 0) {
      el.telemetryUpdated.textContent = `上次更新: ${formatTime(new Date(lastTelemetryOkAt))}`;
    }

    if (!telemetryGpus.length) {
      el.telemetryGpuName.textContent = telemetryErrorMsg ? "无可用 GPU 遥测" : "未检测到 GPU 遥测数据";
      el.telemetryGpuTabs.classList.add("hidden");
      el.metricTemp.textContent = "N/A";
      el.metricUsage.textContent = "N/A";
      el.metricCore.textContent = "N/A";
      el.metricMemory.textContent = "N/A";
      el.metricPower.textContent = "N/A";
      el.metricLimitSub.textContent = "功耗上限: N/A";
      el.metricFan.textContent = "N/A";
      el.barTemp.style.width = "0%";
      el.barUsage.style.width = "0%";
      el.barFan.style.width = "0%";
      return;
    }

    if (selectedGpuIndex >= telemetryGpus.length) {
      el.telemetryGpuName.textContent = "所选 GPU 已离线，请刷新配置页面";
      el.telemetryPanel.classList.add("is-stale");
      return;
    }

    // 多 GPU 切换标签
    if (telemetryGpus.length > 1) {
      el.telemetryGpuTabs.classList.remove("hidden");
      el.telemetryGpuTabs.replaceChildren();
      telemetryGpus.forEach((g, idx) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `gpu-tab-btn${idx === selectedGpuIndex ? " active" : ""}`;
        btn.textContent = `GPU ${idx + 1}`;
        btn.title = g.name || `GPU ${idx + 1}`;
        btn.addEventListener("click", () => {
          if (idx !== selectedGpuIndex) observation = null;
          selectedGpuIndex = idx;
          refreshObservation(false);
          renderTelemetry();
        });
        el.telemetryGpuTabs.appendChild(btn);
      });
    } else {
      el.telemetryGpuTabs.classList.add("hidden");
    }

    const gpu = telemetryGpus[selectedGpuIndex];
    el.telemetryGpuName.textContent = gpu.name && String(gpu.name).trim() ? String(gpu.name).trim() : "未命名 GPU";

    el.metricTemp.textContent = formatMetricValue(gpu.temperature, "°C");
    el.metricUsage.textContent = formatMetricValue(gpu.usage, "%");
    el.metricCore.textContent = formatMetricValue(gpu.core, "MHz");
    el.metricMemory.textContent = formatMetricValue(gpu.memory, "MHz");
    el.metricPower.textContent = formatMetricValue(gpu.power, "W");
    el.metricLimitSub.textContent = `功耗上限: ${formatMetricValue(gpu.limit, "W")}`;
    el.metricFan.textContent = formatMetricValue(gpu.fan, "%");

    const tempVal = parseNumeric(gpu.temperature);
    const usageVal = parseNumeric(gpu.usage);
    const fanVal = parseNumeric(gpu.fan);

    el.barTemp.style.width = tempVal !== null ? `${Math.max(0, Math.min(100, tempVal))}%` : "0%";
    el.barUsage.style.width = usageVal !== null ? `${Math.max(0, Math.min(100, usageVal))}%` : "0%";
    el.barFan.style.width = fanVal !== null ? `${Math.max(0, Math.min(100, fanVal))}%` : "0%";
  }

  async function pollTelemetry() {
    if (telemetryInFlight) return;
    telemetryInFlight = true;
    try {
      const data = await apiRequest("/api/telemetry");
      if (!data || !Array.isArray(data.gpus)) {
        throw new Error("遥测接口未返回 gpus 列表");
      }
      if (draftState) {
        draftState.processes = originalState.processes = data.processes;
        renderTopbar();
      }
      telemetryGpus = data.gpus;
      lastTelemetryOkAt = Date.now();
      telemetryErrorMsg = "";
    } catch (err) {
      telemetryErrorMsg = err.message;
    } finally {
      telemetryInFlight = false;
      refreshObservation(true);
      renderTelemetry();
    }
  }

  // ==================== 顶部状态栏渲染 ====================
  function renderDisconnectedTopbar() {
    setStatusPill(el.badgeAb, "pill-err", "Afterburner: 未知");
    setStatusPill(el.badgeRtss, "pill-err", "RTSS: 未知");
    setStatusPill(el.badgeAdmin, "pill-err", "权限: 未知");
    el.badgeRevision.textContent = "版本: --";
  }

  function renderTopbar() {

    const procs = draftState.processes;
    setStatusPill(
      el.badgeAb,
      procs.afterburner ? "pill-ok" : "pill-warn",
      procs.afterburner ? "Afterburner: 运行中" : "Afterburner: 未运行"
    );
    setStatusPill(
      el.badgeRtss,
      procs.rtss ? "pill-ok" : "pill-warn",
      procs.rtss ? "RTSS: 运行中" : "RTSS: 未运行"
    );
    setStatusPill(
      el.badgeAdmin,
      draftState.isAdmin ? "pill-ok" : "pill-err",
      draftState.isAdmin ? "管理员权限" : "非管理员 (受限)"
    );
    el.badgeRevision.textContent = `版本: ${draftState.revision.slice(0, 8)}`;
    el.bannerAdmin.classList.toggle("hidden", draftState.isAdmin !== false);
  }

  function updateDirtyUI() {
    const diff = computeDiff();
    el.btnSave.disabled = isSaving || diff.count === 0;
    el.btnReset.disabled = isSaving || diff.count === 0;
    el.btnSaveLabel.textContent = isSaving ? "保存中…" : "保存并应用";

    if (diff.count > 0) {
      el.dirtyCount.textContent = String(diff.count);
      el.dirtyCount.classList.remove("hidden");
      el.changesStatus.textContent = `共 ${diff.count} 项未保存更改`;
    } else {
      el.dirtyCount.classList.add("hidden");
      el.changesStatus.textContent = "无未保存修改";
    }

    el.changesList.replaceChildren();
    if (diff.summary.length === 0) {
      const li = document.createElement("li");
      li.className = "changes-empty";
      li.textContent = "编辑监控项、排序或 RTSS 参数后将在此列出变更。";
      el.changesList.appendChild(li);
    } else {
      for (const line of diff.summary) {
        const li = document.createElement("li");
        li.textContent = line;
        el.changesList.appendChild(li);
      }
    }
  }

  // ==================== TAB 1: 监控源与全局 OSD 设置 ====================
  function renderSettingsBar() {

    const settings = draftState.settings;
    const layoutVal = settings.OSDLayout;
    if (!isNil(layoutVal)) {
      ensureSelectOption(el.settingOsdLayout, layoutVal, `${layoutVal} · 布局`);
      el.settingOsdLayout.value = String(layoutVal);
    } else {
      el.settingOsdLayout.value = "";
    }
    el.settingShowOsdTime.checked = settings.ShowOSDTime === 1;
  }

  function getFilteredSources() {

    const q = searchQuery.trim().toLowerCase();
    return draftState.sources.filter((src) => {
      if (activeFilter === "osd" && src.ShowInOSD !== 1) return false;
      if (activeFilter === "GPU" && src.category !== "GPU") return false;
      if (activeFilter === "CPU" && src.category !== "CPU") return false;
      if (activeFilter === "系统" && src.category !== "系统") return false;

      if (q) {
        const haystack = `${src.label || ""} ${src.name || ""} ${src.Group || ""}`.toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }

  function updateFilterCounts() {
    const all = draftState.sources;
    const { BeginRecordHotkey, EndRecordHotkey } = draftState.settings;
    const begin = BeginRecordHotkey === "未设置"
      ? "开始记录热键未设置，请先在 Afterburner 的 Benchmark 设置中绑定。"
      : `进入游戏后按 ${BeginRecordHotkey} 开始记录，才会开始计算并在 OSD 上显示这些指标。`;
    const end = EndRecordHotkey === "未设置"
      ? "结束记录热键未设置。"
      : `按 ${EndRecordHotkey} 结束记录。`;
    el.benchmarkHint.textContent = `Framerate 1% Low、0.1% Low、Avg、Min 和 Max 均属于 Benchmark 统计指标。${begin}${end}`;
    el.benchmarkHint.classList.toggle("hidden", !all.some(s => s.ShowInOSD === 1 && BENCHMARK_SOURCES.has(s.name)));
    const counts = {
      all: all.length,
      osd: all.filter((s) => s.ShowInOSD === 1).length,
      GPU: all.filter((s) => s.category === "GPU").length,
      CPU: all.filter((s) => s.category === "CPU").length,
      系统: all.filter((s) => s.category === "系统").length,
    };
    el.tabBadgeSources.textContent = `${counts.osd}/${counts.all}`;
    for (const pill of el.sourceFilters) {
      const key = pill.dataset.filter;
      const badge = pill.querySelector(".pill-n");
      badge.textContent = String(counts[key]);
    }
  }

  function moveOrderedSource(sourceName, direction) {
    const visibleOrdered = getFilteredSources().filter((s) => s.ordered === true);
    const visIdx = visibleOrdered.findIndex((s) => s.name === sourceName);

    const targetVisIdx = visIdx + direction;

    const otherName = visibleOrdered[targetVisIdx].name;
    const idxA = draftState.sources.findIndex((s) => s.name === sourceName);
    const idxB = draftState.sources.findIndex((s) => s.name === otherName);

    const tmp = draftState.sources[idxA];
    draftState.sources[idxA] = draftState.sources[idxB];
    draftState.sources[idxB] = tmp;

    renderSourcesList();
    updateDirtyUI();
    renderPreview();
  }

  function renderSourcesList() {
    updateFilterCounts();
    const visible = getFilteredSources();
    const visibleOrderedNames = visible.filter((s) => s.ordered === true).map((s) => s.name);

    el.sourcesList.replaceChildren();
    if (visible.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = draftState ? "没有符合当前筛选条件的监控项。" : "尚未加载监控项配置。";
      el.sourcesList.appendChild(empty);
      return;
    }

    const frag = document.createDocumentFragment();
    for (const src of visible) {
      const row = document.createElement("div");
      row.className = "source-row";
      if (src.ShowInOSD === 1) row.classList.add("is-osd-on");
      if (isSourceDirty(src.name)) row.classList.add("is-dirty");

      // 1. 排序列（仅 ordered === true 可移动）
      const orderCell = document.createElement("div");
      orderCell.className = "order-controls";
      if (src.ordered === true) {
        const pos = visibleOrderedNames.indexOf(src.name);
        const btnUp = document.createElement("button");
        btnUp.type = "button";
        btnUp.className = "order-btn";
        btnUp.textContent = "▲";
        btnUp.title = "上移排序";
        btnUp.disabled = pos <= 0;
        btnUp.addEventListener("click", () => moveOrderedSource(src.name, -1));

        const btnDown = document.createElement("button");
        btnDown.type = "button";
        btnDown.className = "order-btn";
        btnDown.textContent = "▼";
        btnDown.title = "下移排序";
        btnDown.disabled = pos === -1 || pos >= visibleOrderedNames.length - 1;
        btnDown.addEventListener("click", () => moveOrderedSource(src.name, 1));

        orderCell.append(btnUp, btnDown);
      } else {
        const locked = document.createElement("span");
        locked.className = "order-locked";
        locked.textContent = "固定";
        locked.title = "此节区未列入 Afterburner 的 Settings.Sources 排序表";
        orderCell.appendChild(locked);
      }

      // 2. OSD 开关
      const osdCell = document.createElement("label");
      osdCell.className = "switch-control";
      osdCell.title = "在 OSD 中显示";
      const osdInput = document.createElement("input");
      osdInput.type = "checkbox";
      osdInput.checked = src.ShowInOSD === 1;
      osdInput.addEventListener("change", () => {
        src.ShowInOSD = osdInput.checked ? 1 : 0;
        if (osdInput.checked && src.active === false) {
          src.active = true;
          activeDot.classList.replace("active-false", "active-true");
          activeDot.title = "传感器已启用 (active)";
        }
        row.classList.toggle("is-osd-on", src.ShowInOSD === 1);
        row.classList.toggle("is-dirty", isSourceDirty(src.name));
        if (activeFilter === "osd") renderSourcesList();
        else updateFilterCounts();
        updateDirtyUI();
        renderPreview();
      });
      const osdTrack = document.createElement("span");
      osdTrack.className = "switch-track";
      osdCell.append(osdInput, osdTrack);

      // 3. 监控项信息
      const infoCell = document.createElement("div");
      infoCell.className = "source-info";

      const titleLine = document.createElement("div");
      titleLine.className = "source-title-line";
      const activeDot = document.createElement("span");
      activeDot.className = `active-dot active-${src.active === true ? "true" : src.active === false ? "false" : "null"}`;
      activeDot.title =
        src.active === true ? "传感器已启用 (active)" : src.active === false ? "传感器未启用" : "传感器状态未知";
      const labelSpan = document.createElement("span");
      labelSpan.className = "source-label";
      labelSpan.textContent = src.label;
      labelSpan.title = src.label;
      titleLine.append(activeDot, labelSpan);

      const metaLine = document.createElement("div");
      metaLine.className = "source-meta-line";
      const catBadge = document.createElement("span");
      catBadge.className = `cat-badge cat-${src.category}`;
      catBadge.textContent = src.category;
      const nameCode = document.createElement("span");
      nameCode.className = "source-name-code";
      nameCode.textContent = src.name;
      nameCode.title = src.name;
      metaLine.append(catBadge, nameCode);

      infoCell.append(titleLine, metaLine);

      // 4. 显示模式 (OSDItemType)
      const modeCell = document.createElement("div");
      modeCell.className = "source-mode-cell";
      const modeSelect = document.createElement("select");
      modeSelect.className = "input-select full";
      const modeOptions = [
        { v: "", t: "未配置" },
        { v: "0", t: "仅文本" },
        { v: "1", t: "仅图表" },
        { v: "2", t: "文本+图表" },
      ];
      for (const opt of modeOptions) {
        const o = document.createElement("option");
        o.value = opt.v;
        o.textContent = opt.t;
        modeSelect.appendChild(o);
      }
      if (!isNil(src.OSDItemType)) {
        ensureSelectOption(modeSelect, src.OSDItemType, `模式 ${src.OSDItemType}`);
        modeSelect.value = String(src.OSDItemType);
      } else {
        modeSelect.value = "";
      }
      modeSelect.addEventListener("change", () => {
        src.OSDItemType = modeSelect.value === "" ? null : Number(modeSelect.value);
        row.classList.toggle("is-dirty", isSourceDirty(src.name));
        updateDirtyUI();
        renderPreview();
      });
      modeCell.appendChild(modeSelect);

      // 5. 图表颜色 (GraphColor)
      const colorCell = document.createElement("div");
      colorCell.className = "color-cell";
      const colorInput = document.createElement("input");
      colorInput.type = "color";
      const hexColor = colorToHex(src.GraphColor);
      if (hexColor !== null) colorInput.value = hexColor;
      const hexTag = document.createElement("span");
      hexTag.className = "color-hex-tag";
      hexTag.textContent = hexColor || "未设";
      colorInput.addEventListener("input", () => {
        const nextHex = colorInput.value.toUpperCase();
        src.GraphColor = nextHex;
        hexTag.textContent = nextHex;
        row.classList.toggle("is-dirty", isSourceDirty(src.name));
        updateDirtyUI();
        renderPreview();
      });
      colorCell.append(colorInput, hexTag);

      // 6. 分组 (Group)
      const groupCell = document.createElement("div");
      groupCell.className = "source-group-cell";
      const groupInput = document.createElement("input");
      groupInput.type = "text";
      groupInput.className = "input-text full";
      groupInput.placeholder = "默认分组";
      groupInput.value = src.Group ?? "";
      groupInput.addEventListener("input", () => {
        src.Group = groupInput.value;
        row.classList.toggle("is-dirty", isSourceDirty(src.name));
        updateDirtyUI();
        renderPreview();
      });
      groupCell.appendChild(groupInput);

      row.append(orderCell, osdCell, infoCell, modeCell, colorCell, groupCell);
      frag.appendChild(row);
    }

    el.sourcesList.appendChild(frag);
  }

  // ==================== RTSS 软件判定与排除名单 ====================
  function createExclusionRow({ exe, badges, title, path, action }) {
    const row = document.createElement("div");
    row.className = "exclusion-row";

    const info = document.createElement("div");
    info.className = "exclusion-info";

    const head = document.createElement("div");
    head.className = "exclusion-head";
    const nameEl = document.createElement("span");
    nameEl.className = "exclusion-exe";
    nameEl.textContent = exe;
    nameEl.title = exe;
    head.appendChild(nameEl);

    for (const [cls, text] of badges) {
      const tag = document.createElement("span");
      tag.className = `mini-badge ${cls}`;
      tag.textContent = text;
      head.appendChild(tag);
    }
    info.appendChild(head);

    if (title) {
      const titleEl = document.createElement("div");
      titleEl.className = "exclusion-title";
      titleEl.textContent = title;
      titleEl.title = title;
      info.appendChild(titleEl);
    }
    if (path) {
      const pathEl = document.createElement("div");
      pathEl.className = "exclusion-path";
      pathEl.textContent = path;
      pathEl.title = path;
      info.appendChild(pathEl);
    }

    row.append(info, action);
    return row;
  }

  function appendEmpty(container, text) {
    const div = document.createElement("div");
    div.className = "empty-state";
    div.textContent = text;
    container.appendChild(div);
  }

  function renderExclusionsPanel() {
    const isAdmin = draftState.isAdmin;
    const canWrite = isAdmin && !exclusionsPending;

    el.exclusionsReadonlyNotice.classList.toggle("hidden", isAdmin);
    el.exclusionsErrorMsg.textContent = exclusionsError;
    el.exclusionsError.classList.toggle("hidden", !exclusionsError);
    el.exclusionsStatus.textContent = exclusionsNotice;
    el.exclusionsStatus.classList.toggle("hidden", !exclusionsNotice);

    el.btnRefreshExclusions.disabled = exclusionsPending;
    el.btnRetryExclusions.disabled = exclusionsPending;
    el.rtssExclusionsRestart.disabled = !canWrite;
    el.exclusionsManualInput.disabled = !canWrite;
    el.btnAddManualExclusion.disabled = !canWrite;

    const excludedSet = new Set(rtssExclusions.map((item) => item.exe.toLowerCase()));
    const unblockedRec = rtssCandidates
      ? rtssCandidates.filter((c) => c.recommended && !excludedSet.has(c.exe.toLowerCase()))
      : [];

    el.exclusionsCandidatesCount.textContent = rtssCandidates ? String(rtssCandidates.length) : "--";
    el.btnExcludeRecommended.textContent =
      unblockedRec.length > 0 ? `一键屏蔽全部推荐桌面软件 (${unblockedRec.length})` : "一键屏蔽全部推荐桌面软件";
    el.btnExcludeRecommended.disabled = !canWrite || unblockedRec.length === 0;
    el.btnExcludeRecommended.onclick = () => addRtssExclusions(unblockedRec.map((item) => item.exe));

    el.exclusionsCandidatesList.replaceChildren();
    if (rtssCandidates === null) {
      appendEmpty(
        el.exclusionsCandidatesList,
        exclusionsPending ? "正在获取运行进程…" : "请点击「刷新运行进程」重新识别。"
      );
    } else if (rtssCandidates.length === 0) {
      appendEmpty(el.exclusionsCandidatesList, "当前未检测到运行中的桌面进程。");
    } else {
      const frag = document.createDocumentFragment();
      for (const cand of rtssCandidates) {
        const blocked = excludedSet.has(cand.exe.toLowerCase());
        const badges = cand.recommended ? [["badge-rec", "推荐屏蔽"]] : [];

        let action;
        if (blocked) {
          action = document.createElement("span");
          action.className = "mini-badge badge-avail";
          action.textContent = "已屏蔽";
        } else {
          action = document.createElement("button");
          action.type = "button";
          action.className = "btn btn-sm";
          action.textContent = "屏蔽 OSD";
          action.disabled = !canWrite;
          action.addEventListener("click", () => addRtssExclusions([cand.exe]));
        }

        const row = createExclusionRow({
          exe: cand.exe,
          badges,
          title: cand.title,
          path: cand.path,
          action,
        });
        if (cand.recommended) row.classList.add("is-recommended");
        frag.appendChild(row);
      }
      el.exclusionsCandidatesList.appendChild(frag);
    }

    el.exclusionsListCount.textContent = String(rtssExclusions.length);
    el.exclusionsCurrentList.replaceChildren();
    if (rtssExclusions.length === 0) {
      appendEmpty(el.exclusionsCurrentList, "当前没有已屏蔽软件。");
    } else {
      const frag = document.createDocumentFragment();
      for (const item of rtssExclusions) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-sm btn-danger-outline";
        btn.textContent = "移除屏蔽";
        btn.disabled = !canWrite;
        btn.addEventListener("click", () => removeRtssExclusion(item.exe));

        frag.appendChild(
          createExclusionRow({
            exe: item.exe,
            badges: [["badge-vf", `EnableHooking=${item.enableHooking}`]],
            title: "",
            path: item.path,
            action: btn,
          })
        );
      }
      el.exclusionsCurrentList.appendChild(frag);
    }
  }

  async function loadRtssExclusions() {
    exclusionsPending = true;
    renderExclusionsPanel();
    try {
      const data = await apiRequest("/api/rtss/exclusions");
      rtssExclusions = data.exclusions;
      rtssCandidates = data.candidates;
      exclusionsError = "";
    } catch (err) {
      rtssCandidates = null;
      exclusionsError = `加载运行进程失败：${err.message}`;
    } finally {
      exclusionsPending = false;
      renderExclusionsPanel();
    }
  }

  async function postRtssExclusions(payload, successText) {
    exclusionsPending = true;
    exclusionsError = "";
    exclusionsNotice = "";
    renderExclusionsPanel();
    try {
      const res = await apiRequest("/api/rtss/exclusions", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      rtssExclusions = res.exclusions;
      const backupText = res.backup ? `，备份位于 ${res.backup}` : "";
      const restartText = payload.restartRtss ? "，已重启 RTSS" : "，重启 RTSS 后生效";
      exclusionsNotice = `${successText}${backupText}${restartText}。`;
      return true;
    } catch (err) {
      exclusionsError = err.message;
      return false;
    } finally {
      exclusionsPending = false;
      renderExclusionsPanel();
    }
  }

  function addRtssExclusions(exes) {
    const label = exes.length === 1 ? `已屏蔽 ${exes[0]}` : `已批量屏蔽 ${exes.length} 个软件`;
    return postRtssExclusions(
      { action: "add", exes, restartRtss: el.rtssExclusionsRestart.checked },
      label
    );
  }

  function removeRtssExclusion(exe) {
    if (!confirm(`确定移除「${exe}」的屏蔽吗？\n\n此操作将先备份并删除该软件整个 RTSS 用户配置。`)) {
      return;
    }
    postRtssExclusions(
      { action: "remove", exe, restartRtss: el.rtssExclusionsRestart.checked },
      `已移除 ${exe} 的屏蔽配置`
    );
  }

  // ==================== TAB 2: RTSS 参数 ====================
  function updateRtssHints() {
    const rtss = draftState.rtss;
    const px = rtss.PositionX;
    const py = rtss.PositionY;
    el.anchorXHint.textContent = isNil(px) ? "未配置" : px < 0 ? `右边缘偏移 ${Math.abs(px)}px` : `左边缘偏移 ${px}px`;
    el.anchorYHint.textContent = isNil(py) ? "未配置" : py < 0 ? `下边缘偏移 ${Math.abs(py)}px` : `上边缘偏移 ${py}px`;

    const fw = rtss.FrametimeHistoryWidth;
    const fh = rtss.FrametimeHistoryHeight;
    el.hintFtWidth.textContent = isNil(fw) ? "未配置" : fw < 0 ? `${Math.abs(fw)} 字符宽` : `${fw} 像素宽`;
    el.hintFtHeight.textContent = isNil(fh) ? "未配置" : fh < 0 ? `${Math.abs(fh)} 字符高` : `${fh} 像素高`;
  }

  function renderRtssPanel() {

    const rtss = draftState.rtss;

    // 开关
    for (const key of RTSS_BOOL_KEYS) {
      const input = document.querySelector(`[data-rtss-bool="${key}"]`);
      input.checked = rtss[key] === 1;
    }

    // 颜色
    for (const key of RTSS_COLOR_KEYS) {
      const picker = document.querySelector(`[data-rtss-color="${key}"]`);
      const hexInput = document.querySelector(`[data-rtss-hex="${key}"]`);
      const hex = colorToHex(rtss[key]);
      if (hex !== null) picker.value = hex;
      hexInput.value = hex ?? "";
    }

    // 数值输入与滑块
    for (const key of RTSS_NUM_KEYS) {
      const val = rtss[key];
      const numInput = document.querySelector(`[data-rtss-num="${key}"]`);
      const rangeInput = document.querySelector(`[data-rtss-range="${key}"]`);
      const selectInput = document.querySelector(`[data-rtss-select="${key}"]`);

      if (numInput) {
        numInput.value = isNil(val) ? "" : String(val);
      }
      if (rangeInput) {
        if (!isNil(val)) {
          const min = Number(rangeInput.min);
          const max = Number(rangeInput.max);
          rangeInput.value = String(Math.max(min, Math.min(max, val)));
        } else {
          rangeInput.value = "0";
        }
      }
      if (selectInput) {
        if (!isNil(val)) {
          ensureSelectOption(selectInput, val, `${val} · 自定义`);
          selectInput.value = String(val);
        } else {
          selectInput.value = "";
        }
      }
    }

    updateRtssHints();
  }

  // ==================== TAB 3: 超频配置 (1-5) ====================
  function formatKhzToMhz(khz) {
    if (isNil(khz)) return { text: "未设置", cls: "" };
    const mhz = khz / 1000;
    const sign = mhz > 0 ? "+" : "";
    const cls = mhz > 0 ? "pos" : mhz < 0 ? "neg" : "";
    return { text: `${sign}${mhz} MHz`, cls };
  }

  function formatFanControl(fanMode, fanSpeed) {
    if (isNil(fanMode) && isNil(fanSpeed)) return "未设置";
    if (fanMode === 0 || fanMode === 1) {
      const mode = fanMode === 1 ? "自动" : "手动";
      return isNil(fanSpeed) ? mode : mode + " · 记录值 " + fanSpeed + "%";
    }
    const modeLabel = isNil(fanMode) ? "默认" : `模式 ${fanMode}`;
    return isNil(fanSpeed) ? modeLabel : `${modeLabel} (${fanSpeed}%)`;
  }

  const vf = id => document.getElementById("vf-" + id);
  const tuningFields = [
    ["CoreClkBoost", "核心偏移（MHz）", -1500, 500, 1000],
    ["MemClkBoost", "显存偏移（MHz）", -2000, 3000, 1000],
    ["PowerLimit", "功耗墙（%）", 50, 120, 1],
    ["FanSpeed", "手动转速（%）", 0, 100, 1],
  ];
  let editor = null;
  let drag = null;
  let plotScale;

  let observation = null;

  function defaultsCard(state) {
    const defaults = state.defaults;
    return {...defaults, number:"Defaults", available:!!defaults.vfCurve, VFCurve:!!defaults.vfCurve};
  }

  function canLoadDefaults() {
    const d = draftState.defaults;
    return d.vfCurve && [d.PowerLimit, d.FanMode, d.FanSpeed].every(Number.isInteger);
  }

  function currentGpu() {
    if (telemetryErrorMsg || Date.now() - lastTelemetryOkAt > TELEMETRY_STALE_MS) return null;
    return telemetryGpus[selectedGpuIndex];
  }

  function refreshObservation(record) {
    if (!editor) return;
    const gpu = currentGpu();
    if (record && observation && gpu) {
      for (const key of ["core", "temperature", "power"]) {
        const value = parseNumeric(gpu[key]);
        if (value !== null && (observation[key] === null || value > observation[key])) observation[key] = value;
      }
    }
    vf("observe").textContent = observation ? "重置观测" : "开始观测";
    const status = !gpu ? "遥测不可用 · " : "";
    vf("stats").textContent = status + (observation
      ? `最高核心 ${formatMetricValue(observation.core,"MHz")} · 当前显存 ${formatMetricValue(gpu?.memory,"MHz")} · 最高温度 ${formatMetricValue(observation.temperature,"°C")} · 峰值功耗 ${formatMetricValue(observation.power,"W")}`
      : "等待开始本轮观测");
    drawCurve(false);
  }

  function curveDirty() {
    return editor.fromDefaults || editor.points.some((p, i) => p.offset !== editor.original.vfCurve.points[i].offset);
  }

  function profileDirty() {
    return editor && !editor.readOnly && (curveDirty() || Object.keys(editor.fields).some(k => editor.fields[k] !== editor.original[k])
      || !!vf("fields").querySelector("input:invalid") || !vf("single").validity.valid);
  }

  function profileStatus() {
    vf("shift-total").textContent = (editor.fromDefaults ? "从厂家默认起累计平移 " : "相对初始档位累计平移 ") + editor.shift + " MHz";
    const dirty = profileDirty();
    vf("status").textContent = dirty ? "有未保存修改" : "已与文件同步";
    if (!draftState.isAdmin) vf("status").textContent += " · 保存需要管理员权限，请使用 start_admin.bat 启动";
    vf("save").disabled = !dirty || !draftState.isAdmin;
    vf("undo").disabled = !dirty;
  }

  function openEditor(p, revision, fromDefaults = false) {
    const readOnly = p.number === "Defaults";
    const source = fromDefaults ? draftState.defaults : p;
    const points = source.vfCurve ? structuredClone(source.vfCurve.points) : [];
    const fields = {};
    if (fromDefaults) {
      Object.assign(fields, {CoreClkBoost:0, MemClkBoost:0, PowerLimit:source.PowerLimit,
        FanMode:source.FanMode, FanSpeed:source.FanSpeed});
      for (const point of points) point.offset = 0;
    }
    const displayed = {...p, ...fields};
    editor = {original:p, revision, fields, points, index:0, shift:0, readOnly, fromDefaults};
    observation = null;
    document.querySelector(".vf-controls").hidden = readOnly;
    document.querySelector(".vf-save").hidden = readOnly;
    vf("single").parentElement.hidden = readOnly;
    vf("overlay").parentElement.hidden = readOnly;
    vf("overlay").disabled = !draftState.defaults.vfCurve;
    vf("zero").disabled = !canLoadDefaults();
    vf("range").value = readOnly ? "full" : "common";
    drag = null;
    vf("title").textContent = readOnly ? "厂家默认 V/F 曲线（Defaults）· 只读" : "Profile " + p.number + (fromDefaults ? " · 已载入厂家默认基频与参数" : " · V/F 曲线编辑器");
    vf("editor").hidden = false;
    vf("message").textContent = "";
    vf("apply").checked = false;
    vf("tools").disabled = !points.length;
    vf("fields").replaceChildren();
    const mode = document.createElement("select");
    mode.setAttribute("aria-label", "风扇模式");
    mode.add(new Option("未设置", ""));
    mode.options[0].disabled = true;
    mode.add(new Option("自动", "1"));
    mode.add(new Option("手动", "0"));
    mode.value = displayed.FanMode === null ? "" : String(displayed.FanMode);
    const modeLabel = document.createElement("label");
    modeLabel.append("风扇模式 ", mode);
    for (const [key, label, low, high, scale] of tuningFields) {
      if (key === "FanSpeed") vf("fields").append(modeLabel);
      const box = document.createElement("label");
      box.textContent = label;
      const row = document.createElement("span");
      row.className = "slider-num-row";
      const slider = document.createElement("input");
      const num = document.createElement("input");
      for (const [input, type] of [[slider, "range"], [num, "number"]]) {
        Object.assign(input, {type, min:low, max:high, step:1/scale});
        input.setAttribute("aria-label", label);
        input.value = displayed[key] === null ? "" : displayed[key] / scale;
      }
      num.placeholder = "未设置";
      num.required = displayed[key] !== null;
      const linkedCore = key === "CoreClkBoost" && points.length > 0;
      if (linkedCore) editor.coreInputs = [slider, num];
      function change(input, peer) {
        if (linkedCore && input.validity.valid && input.value !== "") {
          const core = Math.round(input.valueAsNumber * scale);
          const previous = editor.fields.CoreClkBoost ?? displayed.CoreClkBoost;
          const delta = (core - (previous ?? curveCoreKhz())) / scale;
          const values = points.map(p => p.offset + delta);
          if (values.some(v => v < -1500 || v > 500)) {
            input.value = previous === null ? "" : previous / scale;
            vf("message").textContent = "平移后有节点超出 −1500 至 +500 MHz，已保留原偏移。";
          } else {
            points.forEach((p, i) => { p.offset = Math.fround(values[i]); });
            editor.fields.CoreClkBoost = core;
            num.required = true;
            peer.value = input.value;
            editor.shift += delta;
            vf("message").textContent = "";
            drawCurve();
          }
        } else if (input.value === "" && displayed[key] === null && !num.required) delete editor.fields[key];
        else if (input.validity.valid) {
          editor.fields[key] = Math.round(input.valueAsNumber * scale);
          peer.value = input.value;
        }
        profileStatus();
      }
      num.oninput = () => change(num, slider);
      slider.oninput = () => change(slider, num);
      if (key === "FanSpeed") {
        const syncFan = () => { num.disabled = slider.disabled = mode.value !== "0"; };
        mode.onchange = () => {
          editor.fields.FanMode = Number(mode.value);
          syncFan();
          profileStatus();
        };
        syncFan();
      }
      row.append(slider, num);
      box.append(row);
      vf("fields").append(box);
    }
    refreshObservation(false);
    drawCurve();
    profileStatus();
    renderProfiles();
  }

  function svgItem(tag, attrs, text) {
    const item = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs)) item.setAttribute(key, value);
    if (text !== undefined) item.textContent = text;
    vf("chart").append(item);
  }

  function drawCurve(updateSingleInput = true) {
    const chart = vf("chart");
    chart.replaceChildren();
    const common = vf("range").value === "common";
    const reference = !editor.readOnly && vf("overlay").checked && draftState.defaults.vfCurve;
    vf("overlay-key").hidden = !reference;
    const voltages = [...editor.points, ...(reference ? reference.points : [])].map(p => p.voltage);
    const [low, high] = common ? [700, 1200] : [Math.min(450,...voltages), Math.max(1250,...voltages)];
    const visible = editor.points.filter(p => p.voltage >= low && p.voltage <= high);
    vf("single").disabled = editor.readOnly || !visible.length;
    if (!visible.length) {
      vf("detail").textContent = editor.points.length ? "此区间没有节点" : "此配置没有 V/F 曲线，可编辑左侧参数。";
      vf("single").value = "";
      return;
    }
    if (!visible.some(p => p.index === editor.index)) editor.index = visible[0].index;
    const frequencies = visible.flatMap(p => [p.base, p.base + p.offset]);
    const baseline = reference ? reference.points.filter(p => p.voltage >= low && p.voltage <= high) : [];
    frequencies.push(...baseline.map(p => p.target));
    const gpu = currentGpu();
    const core = parseNumeric(gpu?.core);
    if (core !== null) frequencies.push(core);
    if (!drag) plotScale = {
      floor: Math.floor((Math.min(...frequencies)-100)/250)*250,
      ceiling: Math.ceil((Math.max(...frequencies)+100)/250)*250,
    };
    const {floor, ceiling} = plotScale;
    const x = mv => 52 + (mv-low)/(high-low)*566;
    const y = mhz => 294 - (mhz-floor)/(ceiling-floor)*264;
    for (let i=0; i<=4; i++) {
      const mhz = floor + (ceiling-floor)*i/4;
      svgItem("line", {x1:52, x2:618, y1:y(mhz), y2:y(mhz), stroke:"#283950"});
      svgItem("text", {x:46, y:y(mhz)+4, "text-anchor":"end"}, Math.round(mhz));
    }
    for (let i=0; i<=4; i++) {
      const mv = low+(high-low)*i/4;
      svgItem("text", {x:x(mv), y:314, "text-anchor":"middle"}, mv);
    }
    svgItem("text", {x:10,y:18}, "MHz");
    svgItem("text", {x:604,y:328}, "mV");
    for (const target of [false,true]) {
      const coords = visible.map(p => [x(p.voltage), y(p.base + (target ? p.offset : 0))].join(","));
      svgItem("polyline", {points:coords.join(" "), fill:"none", stroke:target ? "#2dd4bf" : "#9baabe",
        "stroke-dasharray":target ? "none" : "6 4", "stroke-width":2});
    }
    if (baseline.length) svgItem("polyline", {points:baseline.map(p => x(p.voltage)+","+y(p.target)).join(" "),
      fill:"none", stroke:"#fbbf24", "stroke-dasharray":"3 4", "stroke-width":2});
    if (core !== null) {
      svgItem("line", {x1:52,x2:618,y1:y(core),y2:y(core),stroke:"#e879f9","stroke-dasharray":"8 4"});
      svgItem("text", {x:60,y:y(core)-4}, `当前实测: ${core} MHz · ${formatMetricValue(gpu.temperature,"°C")} · ${formatMetricValue(gpu.power,"W")}`);
    }
    for (const p of visible) {
      const selected = p.index === editor.index;
      svgItem("circle", {cx:x(p.voltage), cy:y(p.base+p.offset), r:selected ? 5 : 3,
        fill:selected ? "#fff" : "#2dd4bf", "data-index":p.index});
    }
    const p = editor.points[editor.index];
    vf("detail").textContent = `节点 #${p.index} · ${p.voltage} mV · 录制基频 ${p.base} MHz · 偏移 ${p.offset} MHz · 目标 ${p.base+p.offset} MHz`;
    vf("single").max = offsetLimit(p.index);
    if (updateSingleInput) vf("single").value = p.offset;
  }

  function offsetLimit(index) {
    return editor.fromDefaults ? 500 : Math.max(500, editor.original.vfCurve.points[index].offset);
  }

  function curveCoreKhz() {
    const sum = editor.points.reduce((total, point) => total + point.offset, 0);
    return Math.max(-1500000, Math.min(500000, Math.round(sum / editor.points.length * 1000)));
  }

  function syncCoreFromCurve() {
    const core = curveCoreKhz();
    editor.fields.CoreClkBoost = core;
    for (const input of editor.coreInputs) input.value = core / 1000;
    editor.coreInputs[1].required = true;
    vf("message").textContent = "";
  }

  function setOffsets(values) {
    const invalid = values.findIndex((v,i) => !Number.isFinite(v) || v < -1500 || v > offsetLimit(i));
    if (invalid !== -1) {
      vf("message").textContent = `节点 #${invalid} 已达安全边界（−1500 至 +500 MHz，已有超限点仅可保持或回拉），曲线未修改。`;
      return false;
    }
    editor.points.forEach((p,i) => { p.offset = Math.fround(values[i]); });
    syncCoreFromCurve();
    drawCurve();
    profileStatus();
    return true;
  }

  function bindCurveEditor() {
    vf("observe").onclick = () => {
      observation = {core:null, temperature:null, power:null};
      refreshObservation(false);
    };
    vf("overlay").onchange = () => drawCurve(false);
    vf("range").onchange = () => { drawCurve(); profileStatus(); };
    vf("undo").onclick = () => openEditor(editor.original, editor.revision);
    vf("shift").onclick = () => {
      if (!vf("delta").reportValidity()) {
        vf("message").textContent = "单次平移须在 −500 至 +500 MHz 内。";
        return;
      }
      const delta = vf("delta").valueAsNumber;
      if (setOffsets(editor.points.map(p => p.offset + delta))) {
        editor.shift += delta;
        profileStatus();
      }
    };
    vf("flatten").onclick = () => {
      if (!vf("voltage").reportValidity() || !vf("frequency").reportValidity()) return;
      const mv = vf("voltage").valueAsNumber;
      const nearest = editor.points.reduce((a,b) => Math.abs(a.voltage-mv)<=Math.abs(b.voltage-mv) ? a : b);
      setOffsets(editor.points.map(p => p.voltage < nearest.voltage ? p.offset : vf("frequency").valueAsNumber-p.base));
    };
    vf("zero").onclick = () => openEditor(editor.original, editor.revision, true);
    vf("single").oninput = () => {
      if (vf("single").validity.valid) {
        editor.points[editor.index].offset = Math.fround(vf("single").valueAsNumber);
        syncCoreFromCurve();
        drawCurve(false);
      }
      profileStatus();
    };
    const chart = vf("chart");
    function chartY(event) {
      return new DOMPoint(event.clientX,event.clientY).matrixTransform(chart.getScreenCTM().inverse()).y;
    }
    chart.onpointerdown = event => {
      if (!event.target.hasAttribute("data-index") || drag) return;
      editor.index = Number(event.target.dataset.index);
      if (editor.readOnly) { drawCurve(); return; }
      drag = {id:event.pointerId, y:chartY(event), offset:editor.points[editor.index].offset};
      chart.setPointerCapture(event.pointerId);
      drawCurve();
      profileStatus();
    };
    chart.onpointermove = event => {
      if (!drag || event.pointerId !== drag.id) return;
      const delta = (drag.y-chartY(event))*(plotScale.ceiling-plotScale.floor)/264;
      editor.points[editor.index].offset = Math.max(-1500, Math.min(offsetLimit(editor.index), drag.offset+Math.round(delta)));
      syncCoreFromCurve();
      drawCurve();
      profileStatus();
    };
    chart.onlostpointercapture = () => { drag = null; drawCurve(); };
    vf("save").onclick = async () => {
      for (const invalid of [vf("fields").querySelector("input:invalid"), vf("single")]) {
        if (invalid && !invalid.reportValidity()) return;
      }
      const number = editor.original.number;
      const fields = Object.fromEntries(Object.entries(editor.fields).filter(([k,v]) => v !== editor.original[k]));
      const payload = {number, fields, curveSource:editor.fromDefaults ? "defaults" : "profile", offsets:curveDirty() ? editor.points.map(p => p.offset) : null,
        profileRevision:editor.revision, applyAfterSave:vf("apply").checked};
      const shell = document.querySelector(".app-shell");
      shell.inert = true;
      try {
        const {profiles, profileRevision, defaultsCurve, defaults, backup} = await apiRequest("/api/profile/save", {
          method:"POST", body:JSON.stringify(payload)});
        Object.assign(originalState, {profiles, profileRevision, defaultsCurve, defaults});
        Object.assign(draftState, {profiles, profileRevision, defaultsCurve, defaults});
        openEditor(profiles[number-1], profileRevision);
        vf("message").textContent = "配置已保存" + (payload.applyAfterSave ? "，已发送应用指令" : "") + "。备份位于 " + backup;
      } catch (err) {
        vf("message").textContent = err.message;
      } finally {
        shell.inert = false;
      }
    };
  }

  function curveSummary(curve) {
    if (!curve) return "无曲线";
    const offsets = curve.points.map(p => p.offset);
    const low = Math.min(...offsets), high = Math.max(...offsets);
    if (low === 0 && high === 0) return "原厂默认（0 MHz）";
    const signed = v => (v > 0 ? "+" : "") + Number(v.toFixed(3));
    const range = low === high ? "全段 " + signed(low) : signed(low) + " ~ " + signed(high);
    const peak = Math.max(...curve.points.map(p => p.target));
    return `${range} MHz · 最高 ${Number(peak.toFixed(3))} MHz`;
  }

  function renderProfiles() {
    el.profilesGrid.replaceChildren();

    const frag = document.createDocumentFragment();
    for (const p of [...draftState.profiles, defaultsCard(draftState)]) {
      const factory = p.number === "Defaults";
      const num = p.number;
      const card = document.createElement("article");
      card.className = `profile-card${p.available ? "" : " unavailable"}`;

      const head = document.createElement("div");
      head.className = "profile-head";

      const title = document.createElement("div");
      title.className = "profile-num";
      title.textContent = factory ? "出厂默认（Defaults）" : `配置 #${num}`;

      const badges = document.createElement("div");
      badges.className = "profile-badges";

      const availBadge = document.createElement("span");
      availBadge.className = `mini-badge ${p.available ? "badge-avail" : "badge-unavail"}`;
      availBadge.textContent = factory ? "只读基准" : p.available ? "可用" : "空槽位";
      badges.appendChild(availBadge);

      if (p.VFCurve) {
        const vfBadge = document.createElement("span");
        vfBadge.className = "mini-badge badge-vf";
        vfBadge.textContent = "VF 曲线";
        badges.appendChild(vfBadge);
      }

      head.append(title, badges);

      const specs = document.createElement("div");
      specs.className = "profile-specs";

      const coreFmt = formatKhzToMhz(p.CoreClkBoost);
      const memFmt = formatKhzToMhz(p.MemClkBoost);
      const rows = [
        { k: "核心频率偏移", v: coreFmt.text, cls: coreFmt.cls, tip: !isNil(p.CoreClkBoost) ? `${p.CoreClkBoost} kHz` : "" },
        { k: "显存频率偏移", v: memFmt.text, cls: memFmt.cls, tip: !isNil(p.MemClkBoost) ? `${p.MemClkBoost} kHz` : "" },
        { k: "功耗上限", v: isNil(p.PowerLimit) ? "未设置" : `${p.PowerLimit} %`, cls: "" },
        { k: "风扇控制", v: formatFanControl(p.FanMode, p.FanSpeed), cls: "" },
        { k: "电压/频率曲线", v: curveSummary(p.vfCurve), cls: p.vfCurve ? "pos" : "" },
      ];

      if (factory && p.vfCurve) {
        const pts = p.vfCurve.points;
        for (const [key, label, unit] of [["voltage","电压范围","mV"],["target","频率范围","MHz"]]) {
          const values = pts.map(point => point[key]);
          rows.push({k:label, v:`${Math.min(...values)}–${Math.max(...values)} ${unit}`});
        }
      }
      for (const r of rows) {
        const dk = document.createElement("span");
        dk.className = "spec-k";
        dk.textContent = r.k;
        const dv = document.createElement("span");
        dv.className = `spec-v${r.cls ? ` ${r.cls}` : ""}`;
        dv.textContent = r.v;
        if (r.tip) dv.title = r.tip;
        specs.append(dk, dv);
      }

      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "btn btn-primary full";
      const isBusy = applyingProfileNum === num;
      applyBtn.disabled = !p.available || applyingProfileNum !== null;
      applyBtn.textContent = isBusy ? `正在应用配置 #${num}…` : `应用配置 #${num}`;
      applyBtn.addEventListener("click", () => applyProfile(num));

      const editBtn = document.createElement("button");
      editBtn.className = "btn";
      editBtn.textContent = factory ? "查看 / 对比厂家默认曲线" : "编辑配置 / V/F 曲线";
      editBtn.disabled = !p.available;
      card.classList.toggle("editing", editor !== null && editor.original.number === num);
      editBtn.onclick = () => {
        if (editor && editor.original.number === num) return;
        if (profileDirty() && !confirm("放弃当前 Profile 未保存的修改？")) return;
        openEditor(p, draftState.profileRevision);
        vf("editor").scrollIntoView({block:"nearest"});
      };
      card.append(head, specs);
      if (!factory) card.append(applyBtn);
      card.append(editBtn);
      if (factory) {
        const hint = document.createElement("p");
        hint.className = "field-hint";
        hint.textContent = "MSIAfterburner.exe 仅支持 -Profile1 至 -Profile5 切换。选择测试槽位，载入后可保存并勾选立即应用。";
        const slot = document.createElement("select");
        slot.setAttribute("aria-label","默认参数测试槽位");
        for (const profile of draftState.profiles) {
          if (profile.available) slot.add(new Option("Profile " + profile.number, profile.number, false, profile.number === 5));
        }
        const load = document.createElement("button");
        load.className = "btn";
        load.textContent = "载入默认参数到所选档位";
        load.disabled = !canLoadDefaults() || !slot.options.length;
        load.onclick = () => {
          if (profileDirty() && !confirm("放弃当前 Profile 未保存的修改？")) return;
          openEditor(draftState.profiles[Number(slot.value)-1], draftState.profileRevision, true);
          vf("editor").scrollIntoView({block:"nearest"});
        };
        card.append(hint, slot, load);
      }
      frag.appendChild(card);
    }

    el.profilesGrid.appendChild(frag);
  }

  // ==================== 16:9 实时 OSD 模拟预览 ====================
  function getSampleValue(src, integerFps) {
    const key = `${src.name || ""} ${src.label || ""}`.toLowerCase();
    if (key.includes("frametime") || key.includes("帧时间")) return "6.9 ms";
    if (key.includes("framerate") || key.includes("fps") || key.includes("帧率")) {
      return integerFps ? "144 FPS" : "143.8 FPS";
    }
    if (key.includes("temp") || key.includes("温度")) {
      return src.category === "CPU" ? "64 °C" : "62 °C";
    }
    if (key.includes("power") || key.includes("功耗")) {
      return src.category === "CPU" ? "78 W" : "215 W";
    }
    if (key.includes("fan") || key.includes("风扇")) return "58 %";
    if (key.includes("memory") && (key.includes("clock") || key.includes("频率"))) return "10500 MHz";
    if (key.includes("core") && (key.includes("clock") || key.includes("频率"))) return "2580 MHz";
    if (key.includes("clock") || key.includes("频率")) return src.category === "CPU" ? "4950 MHz" : "2580 MHz";
    if (key.includes("ram") || key.includes("内存")) return "14.2 GB";
    if (key.includes("vram") || key.includes("显存")) return "8192 MB";
    if (key.includes("usage") || key.includes("占用") || key.includes("使用率")) {
      return src.category === "CPU" ? "34 %" : "78 %";
    }
    if (key.includes("volt") || key.includes("电压")) return "1.02 V";
    return "52";
  }

  function createMiniGraphSvg(colorHex, seedStr) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "osd-mini-graph");
    svg.setAttribute("width", "38");
    svg.setAttribute("height", "12");
    svg.setAttribute("viewBox", "0 0 38 12");

    let hash = 0;
    for (let i = 0; i < seedStr.length; i++) {
      hash = (hash * 31 + seedStr.charCodeAt(i)) & 0xffff;
    }

    const pts = [];
    for (let x = 0; x <= 38; x += 4) {
      const wave = Math.sin((x + hash) * 0.28) * 3.5 + Math.cos((x + hash) * 0.13) * 1.5;
      const y = Math.max(1.5, Math.min(10.5, 6 - wave));
      pts.push(`${x},${y.toFixed(1)}`);
    }

    const poly = document.createElementNS(ns, "polyline");
    poly.setAttribute("fill", "none");
    poly.setAttribute("stroke", colorHex);
    poly.setAttribute("stroke-width", "1.4");
    poly.setAttribute("points", pts.join(" "));
    svg.appendChild(poly);
    return svg;
  }

  function updatePreviewClock() {
    if (!draftState) return;

    const showTime = draftState.settings.ShowOSDTime === 1;
    el.previewOsdClock.classList.toggle("hidden", !showTime);
    if (showTime) {
      el.previewOsdClock.textContent = formatTime(new Date());
    }
  }

  function renderPreview() {

    const rtss = draftState.rtss;
    const settings = draftState.settings;

    const needed = ["EnableOSD", "BaseColor", "BgndColor", "FillColor", "PositionX", "PositionY", "ZoomRatio"];
    if (rtss.EnableFrametimeHistory === 1) needed.push("RefreshPeriod","FrametimeHistoryWidth","FrametimeHistoryHeight","FrametimeHistoryStyle");
    const missing = needed.filter(k => rtss[k] === null);
    if (missing.length) {
      el.previewOsdDisabled.textContent = "预览缺少配置 " + missing.join("、");
      el.previewOsdDisabled.classList.remove("hidden");
      el.previewOsdBox.classList.add("hidden");
      return;
    }
    el.previewOsdDisabled.textContent = "RTSS OSD 已关闭";
    const enabledSources = draftState.sources.filter((s) => s.ShowInOSD === 1 && s.active === true);
    const osdEnabled = rtss.EnableOSD !== 0;

    el.previewEnabledCount.textContent = String(enabledSources.length);
    el.previewLayoutLabel.textContent =
      settings.OSDLayout === 1 ? "现代 (1)" : settings.OSDLayout === 0 ? "经典 (0)" : isNil(settings.OSDLayout) ? "--" : `布局 ${settings.OSDLayout}`;
    el.previewZoomLabel.textContent = isNil(rtss.ZoomRatio) ? "--" : `${rtss.ZoomRatio}x`;
    el.previewLimitLabel.textContent = isNil(rtss.Limit) ? "--" : rtss.Limit === 0 ? "不限" : `${rtss.Limit} FPS`;

    // 定位锚点
    const px = rtss.PositionX;
    const py = rtss.PositionY;
    const xPct = (Math.abs(px) / 1920) * 100;
    const yPct = (Math.abs(py) / 1080) * 100;

    el.previewOsdBox.style.left = px >= 0 ? `${xPct.toFixed(2)}%` : "auto";
    el.previewOsdBox.style.right = px < 0 ? `${xPct.toFixed(2)}%` : "auto";
    el.previewOsdBox.style.top = py >= 0 ? `${yPct.toFixed(2)}%` : "auto";
    el.previewOsdBox.style.bottom = py < 0 ? `${yPct.toFixed(2)}%` : "auto";

    const anchorCorner = `${px < 0 ? "右" : "左"}${py < 0 ? "下" : "上"}`;
    el.previewAnchorSummary.textContent = `锚点: ${anchorCorner} (${px}, ${py})`;

    // 开关可见性
    el.previewOsdDisabled.classList.toggle("hidden", osdEnabled);
    el.previewOsdBox.classList.toggle("hidden", !osdEnabled);

    // 字体缩放与颜色
    const zoom = rtss.ZoomRatio;
    const fontSize = Math.round(7.5 + zoom * 1.65);
    el.previewOsdBox.style.fontSize = `${fontSize}px`;

    const baseHex = rtss.BaseColor;
    const bgndHex = rtss.BgndColor;
    const fillHex = rtss.FillColor;

    el.previewOsdBox.style.color = baseHex;
    el.previewOsdBox.style.backgroundColor = rtss.EnableFill === 1 ? fillHex + Math.round(draftState.fillAlpha * 255).toString(16).padStart(2, "0") : "transparent";
    el.previewOsdBox.style.textShadow =
      rtss.EnableBgnd === 1
        ? `1px 1px 0 ${bgndHex}, -1px -1px 0 ${bgndHex}, 1px -1px 0 ${bgndHex}, -1px 1px 0 ${bgndHex}`
        : "none";

    el.previewOsdBox.classList.toggle("layout-modern", settings.OSDLayout === 1);

    updatePreviewClock();

    // 按 Group 分组渲染监控项
    el.previewOsdGroups.replaceChildren();
    const groups = [];
    const groupMap = new Map();

    for (const src of enabledSources) {
      const gName = src.Group || src.category;
      let entry = groupMap.get(gName);
      if (!entry) {
        entry = { name: gName, items: [] };
        groupMap.set(gName, entry);
        groups.push(entry);
      }
      entry.items.push(src);
    }

    if (groups.length === 0) {
      const line = document.createElement("div");
      line.className = "osd-group-line";
      line.textContent = "未启用 Afterburner OSD 监控项";
      el.previewOsdGroups.appendChild(line);
    } else {
      const integerFps = rtss.IntegerFramerate === 1;
      for (const grp of groups) {
        const line = document.createElement("div");
        line.className = "osd-group-line";

        const nameSpan = document.createElement("span");
        nameSpan.className = "osd-group-name";
        nameSpan.textContent = grp.name;

        const itemsWrap = document.createElement("span");
        itemsWrap.className = "osd-group-items";

        for (const item of grp.items) {
          const chip = document.createElement("span");
          chip.className = "osd-item-chip";
          chip.title = item.label;
          const mode = item.OSDItemType;
          if (mode === null) chip.textContent = "模式未配置";
          const sampleText = getSampleValue(item, integerFps);
          const gColor = item.GraphColor;

          if (mode === 0 || mode === 2) {
            const valSpan = document.createElement("span");
            valSpan.textContent = sampleText;
            chip.appendChild(valSpan);
          }
          if (mode === 1 || mode === 2) {
            if (gColor === null) chip.append("图表色未配置");
            else chip.appendChild(createMiniGraphSvg(gColor, item.name));
          }
          itemsWrap.appendChild(chip);
        }

        line.append(nameSpan, itemsWrap);
        el.previewOsdGroups.appendChild(line);
      }
    }

    // 帧时间历史图表
    const showFt = rtss.EnableFrametimeHistory === 1;
    el.previewFtWrap.classList.toggle("hidden", !showFt);
    if (showFt) {
      drawFrametimeCanvas(fontSize, baseHex);
    }
  }

  function drawFrametimeCanvas(fontSize, baseHex) {
    const rtss = draftState.rtss;
    const rawW = rtss.FrametimeHistoryWidth;
    const rawH = rtss.FrametimeHistoryHeight;

    const charW = fontSize * 0.58;
    const charH = fontSize * 1.25;
    const previewScale = Math.max(0.22, el.previewStage.clientWidth / 1920);

    const canvasW = Math.round(
      Math.max(72, Math.min(260, rawW < 0 ? Math.abs(rawW) * charW : rawW * previewScale))
    );
    const canvasH = Math.round(
      Math.max(20, Math.min(88, rawH < 0 ? Math.abs(rawH) * charH : rawH * previewScale))
    );

    const canvas = el.previewFtCanvas;
    if (canvas.width !== canvasW) canvas.width = canvasW;
    if (canvas.height !== canvasH) canvas.height = canvasH;

    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("浏览器未提供 Canvas 2D 上下文");
    ctx.clearRect(0, 0, canvasW, canvasH);

    // 参考基线
    ctx.strokeStyle = "rgba(255,255,255,0.14)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, canvasH * 0.5);
    ctx.lineTo(canvasW, canvasH * 0.5);
    ctx.stroke();

    const style = rtss.FrametimeHistoryStyle === 1 ? "bars" : "line";
    const count = ftHistory.length;
    const minMs = 4.0;
    const maxMs = 12.0;

    if (style === "bars") {
      const barW = Math.max(1, canvasW / count - 1);
      ctx.fillStyle = baseHex;
      for (let i = 0; i < count; i++) {
        const norm = Math.max(0.08, Math.min(1, (ftHistory[i] - minMs) / (maxMs - minMs)));
        const h = norm * (canvasH - 3);
        const x = (i / count) * canvasW;
        ctx.fillRect(x, canvasH - h - 1, barW, h);
      }
    } else {
      ctx.strokeStyle = baseHex;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      for (let i = 0; i < count; i++) {
        const norm = Math.max(0.08, Math.min(1, (ftHistory[i] - minMs) / (maxMs - minMs)));
        const x = (i / (count - 1)) * canvasW;
        const y = canvasH - 2 - norm * (canvasH - 4);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }

    const latest = ftHistory[ftHistory.length - 1];
    el.previewFtVal.textContent = `${latest.toFixed(1)} ms`;
  }

  function animationLoop(ts) {
    if (draftState && !el.previewOsdBox.classList.contains("hidden") && draftState.rtss.EnableFrametimeHistory === 1) {
      const period = draftState.rtss.RefreshPeriod;
      const stepMs = period;
      if (ts - lastFtTick >= stepMs) {
        lastFtTick = ts;
        const spike = Math.random() < 0.08 ? 2.2 : 0;
        const nextVal = 6.6 + Math.sin(ts * 0.0025) * 0.55 + (Math.random() - 0.5) * 0.65 + spike;
        ftHistory.push(Math.max(4.5, Math.min(11.5, nextVal)));
        if (ftHistory.length > 48) ftHistory.shift();
        const zoom = draftState.rtss.ZoomRatio;
        const fontSize = Math.round(7.5 + zoom * 1.65);
        const baseHex = draftState.rtss.BaseColor;
        drawFrametimeCanvas(fontSize, baseHex);
      }
    }
    window.requestAnimationFrame(animationLoop);
  }

  function renderAll() {
    renderTopbar();
    renderSettingsBar();
    renderSourcesList();
    renderRtssPanel();
    renderExclusionsPanel();
    renderProfiles();
    updateDirtyUI();
    renderPreview();
  }

  // ==================== 事件绑定 ====================
  function bindEvents() {
    bindCurveEditor();
    // 顶部操作
    el.btnRefresh.addEventListener("click", () => loadState());
    el.btnRetryState.addEventListener("click", () => loadState());
    el.btnDismissError.addEventListener("click", hideError);
    el.btnDismissSuccess.addEventListener("click", hideSuccess);

    // RTSS 软件判定与排除名单
    el.btnRefreshExclusions.addEventListener("click", () => loadRtssExclusions());
    el.btnRetryExclusions.addEventListener("click", () => loadRtssExclusions());
    el.exclusionsManualForm.addEventListener("submit", async (evt) => {
      evt.preventDefault();
      const raw = el.exclusionsManualInput.value.trim();
      if (!raw) {
        exclusionsError = "请输入进程名（例如 smartvpn_windows.exe）。";
        exclusionsNotice = "";
        renderExclusionsPanel();
        return;
      }
      const exe = /^(global|config)$/i.test(raw) || /\.exe$/i.test(raw) ? raw : `${raw}.exe`;
      if (await addRtssExclusions([exe])) el.exclusionsManualInput.value = "";
    });

    el.btnReset.addEventListener("click", () => {
      draftState = structuredClone(originalState);
      hideError();
      renderAll();
    });

    el.btnSave.addEventListener("click", () => saveChanges());

    // 全局 OSD 设置
    el.settingOsdLayout.addEventListener("change", () => {

      draftState.settings.OSDLayout =
        el.settingOsdLayout.value === "" ? null : Number(el.settingOsdLayout.value);
      updateDirtyUI();
      renderPreview();
    });

    el.settingShowOsdTime.addEventListener("change", () => {

      draftState.settings.ShowOSDTime = el.settingShowOsdTime.checked ? 1 : 0;
      updateDirtyUI();
      renderPreview();
    });

    // 搜索与 5 分类筛选
    el.sourceSearch.addEventListener("input", () => {
      searchQuery = el.sourceSearch.value;
      renderSourcesList();
    });

    for (const pill of el.sourceFilters) {
      pill.addEventListener("click", () => {
        activeFilter = pill.dataset.filter ;
        for (const p of el.sourceFilters) {
          p.classList.toggle("active", p === pill);
        }
        renderSourcesList();
      });
    }

    // RTSS 开关
    for (const key of RTSS_BOOL_KEYS) {
      const input = document.querySelector(`[data-rtss-bool="${key}"]`);
      input.addEventListener("change", () => {


        draftState.rtss[key] = input.checked ? 1 : 0;
        updateDirtyUI();
        renderPreview();
      });
    }

    // RTSS 颜色
    for (const key of RTSS_COLOR_KEYS) {
      const picker = document.querySelector(`[data-rtss-color="${key}"]`);
      const hexInput = document.querySelector(`[data-rtss-hex="${key}"]`);
      if (picker) {
        picker.addEventListener("input", () => {


          const upper = picker.value.toUpperCase();
          draftState.rtss[key] = upper;
          hexInput.setCustomValidity("");
          hexInput.value = upper;
          updateDirtyUI();
          renderPreview();
        });
      }
      if (hexInput) {
        hexInput.addEventListener("change", () => {


          hexInput.setCustomValidity("");
          const trimmed = hexInput.value.trim();
          if (trimmed === "") {
            hexInput.setCustomValidity("请输入 #RRGGBB 颜色");
            hexInput.reportValidity();
            return;
          } else {
            const norm = /^#[0-9a-f]{6}$/i.test(trimmed) ? trimmed.toUpperCase() : null;
            if (!norm) { hexInput.setCustomValidity("请输入 #RRGGBB 颜色"); hexInput.reportValidity(); return; }
            draftState.rtss[key] = norm;
            hexInput.value = norm;
            if (picker) picker.value = norm;
          }
          updateDirtyUI();
          renderPreview();
        });
      }
    }

    // RTSS 数值输入与滑块
    for (const key of RTSS_NUM_KEYS) {
      const numInput = document.querySelector(`[data-rtss-num="${key}"]`);
      const rangeInput = document.querySelector(`[data-rtss-range="${key}"]`);
      const selectInput = document.querySelector(`[data-rtss-select="${key}"]`);

      if (numInput) {
        numInput.addEventListener("input", () => {

          const raw = numInput.value.trim();
          if (raw === "") {
            numInput.required = true;
            draftState.rtss[key] = null;
          } else {
            const parsed = Number(raw);
            draftState.rtss[key] = parsed;
            if (rangeInput) {
              const min = Number(rangeInput.min);
              const max = Number(rangeInput.max);
              rangeInput.value = String(Math.max(min, Math.min(max, draftState.rtss[key])));
            }
          }
          updateRtssHints();
          updateDirtyUI();
          renderPreview();
        });
      }

      if (rangeInput) {
        rangeInput.addEventListener("input", () => {

          const parsed = Number(rangeInput.value);
          draftState.rtss[key] = parsed;
          if (numInput) numInput.value = String(parsed);
          updateRtssHints();
          updateDirtyUI();
          renderPreview();
        });
      }

      if (selectInput) {
        selectInput.addEventListener("change", () => {

          draftState.rtss[key] = selectInput.value === "" ? null : Number(selectInput.value);
          updateDirtyUI();
          renderPreview();
        });
      }
    }

    // 四角快捷锚点按钮
    const cornerPresets = {
      tl: { x: 16, y: 16 },
      tr: { x: -16, y: 16 },
      bl: { x: 16, y: -16 },
      br: { x: -16, y: -16 },
    };
    for (const btn of document.querySelectorAll("[data-corner]")) {
      btn.addEventListener("click", () => {

        const preset = cornerPresets[btn.dataset.corner];
        draftState.rtss.PositionX = preset.x;
        draftState.rtss.PositionY = preset.y;
        renderRtssPanel();
        updateDirtyUI();
        renderPreview();
      });
    }
  }

  // ==================== 初始化 ====================
  function init() {
    bindEvents();
    loadState();
    pollTelemetry();
    window.setInterval(pollTelemetry, TELEMETRY_INTERVAL_MS);
    window.setInterval(() => {
      updatePreviewClock();
      if (lastTelemetryOkAt > 0 && !telemetryErrorMsg) {
        if (Date.now() - lastTelemetryOkAt > TELEMETRY_STALE_MS) {
          refreshObservation(false);
          renderTelemetry();
        }
      }
    }, 1000);
    window.requestAnimationFrame(animationLoop);
  }

  init();
})();
