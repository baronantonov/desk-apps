(() => {
  "use strict";

  const state = {
    apps: [],
    activeLogsAppId: null,
    activeTierAppId: null,
    activeUninstallApp: null,
  };

  const els = {
    countBadge: document.getElementById("app-count-badge"),
    bridgePill: document.getElementById("bridge-status-pill"),
    bridgeText: document.getElementById("bridge-status-text"),
    doctorPill: document.getElementById("doctor-status-pill"),
    doctorText: document.getElementById("doctor-status-text"),
    refreshBtn: document.getElementById("refresh-btn"),
    errorBanner: document.getElementById("error-banner"),
    errorText: document.getElementById("error-banner-text"),
    errorClose: document.getElementById("error-banner-close"),
    loadingState: document.getElementById("loading-state"),
    emptyState: document.getElementById("empty-state"),
    appsPanel: document.getElementById("apps-panel"),
    appsTbody: document.getElementById("apps-tbody"),

    logsModal: document.getElementById("logs-modal"),
    logsSubtitle: document.getElementById("logs-modal-subtitle"),
    logsContent: document.getElementById("logs-content"),
    logsRefreshBtn: document.getElementById("logs-refresh-btn"),
    logsCloseBtn: document.getElementById("logs-close-btn"),

    tierModal: document.getElementById("tier-modal"),
    tierSubtitle: document.getElementById("tier-modal-subtitle"),
    tierCloseBtn: document.getElementById("tier-close-btn"),
    tierCancelBtn: document.getElementById("tier-cancel-btn"),
    tierConfirmBtn: document.getElementById("tier-confirm-btn"),

    uninstallModal: document.getElementById("uninstall-modal"),
    uninstallSubtitle: document.getElementById("uninstall-modal-subtitle"),
    uninstallAppLabel: document.getElementById("uninstall-app-label"),
    uninstallKeepData: document.getElementById("uninstall-keep-data"),
    uninstallCloseBtn: document.getElementById("uninstall-close-btn"),
    uninstallCancelBtn: document.getElementById("uninstall-cancel-btn"),
    uninstallConfirmBtn: document.getElementById("uninstall-confirm-btn"),
  };

  async function apiFetch(path, options = {}) {
    if (!window.DeskApp || !window.DeskApp.sidecar || typeof window.DeskApp.sidecar.fetch !== "function") {
      throw new Error("DeskApp sidecar SDK is unavailable. Launch App Shelf via desk-runtime.");
    }
    const headers = Object.assign(
      { "Content-Type": "application/json" },
      options.headers || {}
    );
    const resp = await window.DeskApp.sidecar.fetch(path, {
      ...options,
      headers,
    });

    const text = await resp.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = { detail: text };
      }
    }

    if (!resp.ok) {
      const msg = (data && (data.detail || data.error || data.message)) || `HTTP ${resp.status}`;
      throw new Error(msg);
    }
    return data;
  }

  function showError(message) {
    els.errorText.textContent = message;
    els.errorBanner.classList.remove("hidden");
  }

  function clearError() {
    els.errorText.textContent = "";
    els.errorBanner.classList.add("hidden");
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function formatTierLabel(tier) {
    if (tier === "instant") return "Tier 1 · Instant";
    if (tier === "sidecar") return "Tier 2 · Sidecar";
    if (tier === "standalone") return "Tier 3 · Standalone";
    return tier || "Unknown";
  }

  function formatHashStatus(status) {
    switch (status) {
      case "approved":
        return { text: "Hash approved", cls: "is-approved" };
      case "recorded":
        return { text: "Hash recorded", cls: "is-approved" };
      case "pending_approval":
        return { text: "Approval required", cls: "is-pending" };
      case "missing":
        return { text: "App dir missing", cls: "is-missing" };
      case "tampered":
        return { text: "Tampered (hash mismatch)", cls: "is-missing" };
      default:
        return { text: "Unverified", cls: "" };
    }
  }

  function renderBridgeStatus(bridge) {
    const dot = els.bridgePill.querySelector(".dot");
    dot.classList.remove("dot-mint", "dot-coral", "dot-muted");
    if (bridge && bridge.running) {
      let activeNames = [];
      if (Array.isArray(bridge.providers)) {
        activeNames = bridge.providers
          .filter((p) => (typeof p === "string" ? true : p && p.configured !== false))
          .map((p) => (typeof p === "string" ? p : p.name || p.id))
          .filter(Boolean);
      } else if (bridge.providers && typeof bridge.providers === "object") {
        activeNames = Object.entries(bridge.providers)
          .filter(([, info]) => info && info.configured)
          .map(([name]) => name);
      }
      dot.classList.add("dot-mint");
      els.bridgeText.textContent = activeNames.length
        ? `Bridge: ${activeNames.join(", ")}`
        : "Bridge: online";
    } else {
      dot.classList.add("dot-muted");
      els.bridgeText.textContent = "Bridge: offline";
    }
  }

  function renderDoctorStatus(doctor) {
    const dot = els.doctorPill.querySelector(".dot");
    dot.classList.remove("dot-mint", "dot-amber", "dot-coral", "dot-muted");
    const osLabel = doctor && doctor.os ? ` (${doctor.os})` : "";
    const runtimeReady = Boolean(
      doctor && (doctor.runtime_ready ?? (doctor.desk_runtime && doctor.desk_runtime.available))
    );
    if (runtimeReady) {
      dot.classList.add("dot-mint");
      els.doctorText.textContent = `Runtime: ready${osLabel}`;
    } else if (doctor && doctor.ok) {
      dot.classList.add("dot-amber");
      els.doctorText.textContent = `Runtime: binary missing${osLabel}`;
    } else {
      dot.classList.add("dot-coral");
      els.doctorText.textContent = "Runtime: check doctor";
    }
  }

  function renderApps() {
    const count = state.apps.length;
    els.countBadge.textContent = `${count} ${count === 1 ? "app" : "apps"}`;

    els.loadingState.classList.add("hidden");
    if (count === 0) {
      els.appsPanel.classList.add("hidden");
      els.emptyState.classList.remove("hidden");
      els.appsTbody.innerHTML = "";
      return;
    }

    els.emptyState.classList.add("hidden");
    els.appsPanel.classList.remove("hidden");

    const rowsHtml = state.apps
      .map((app) => {
        const id = escapeHtml(app.id);
        const name = escapeHtml(app.name || app.id);
        const version = escapeHtml(app.version || "0.1.0");
        const level = (app.permission_level || "L0").toUpperCase();
        const levelClass = level === "L2" ? "badge-l2" : level === "L1" ? "badge-l1" : "badge-l0";
        const hashInfo = formatHashStatus(app.hash_status);
        const tierLabel = escapeHtml(formatTierLabel(app.tier));
        const autostartChecked = app.autostart ? "checked" : "";
        const isSelf = app.id === "app-shelf";

        const iconHtml = app.icon_data_url
          ? `<img src="${escapeHtml(app.icon_data_url)}" alt="" />`
          : `<span class="app-icon-fallback">${escapeHtml((app.name || app.id).slice(0, 2).toUpperCase())}</span>`;

        return `
          <tr data-app-id="${id}">
            <td>
              <div class="app-cell">
                <div class="app-icon">${iconHtml}</div>
                <div class="app-meta">
                  <div class="app-name">${name}</div>
                  <div class="app-subline">
                    <code>${id}</code>
                    <span>v${version}</span>
                  </div>
                </div>
              </div>
            </td>
            <td>
              <span class="badge badge-tier">${tierLabel}</span>
            </td>
            <td>
              <div class="security-stack">
                <span class="badge ${levelClass}">${escapeHtml(level)}</span>
                <span class="hash-status ${hashInfo.cls}">${escapeHtml(hashInfo.text)}</span>
              </div>
            </td>
            <td>
              <label class="toggle" title="Toggle OS login autostart">
                <input type="checkbox" class="js-autostart" data-id="${id}" ${autostartChecked} />
                <span class="toggle-track"></span>
                <span class="toggle-label">${app.autostart ? "On" : "Off"}</span>
              </label>
            </td>
            <td>
              <div class="actions-row">
                <button type="button" class="btn btn-mint btn-sm js-launch" data-id="${id}">Launch</button>
                <button type="button" class="btn btn-secondary btn-sm js-logs" data-id="${id}">Logs</button>
                <button type="button" class="btn btn-secondary btn-sm js-tier" data-id="${id}">Tier</button>
                <button type="button" class="btn btn-coral btn-sm js-uninstall" data-id="${id}" ${isSelf ? 'disabled title="Built-in App Shelf cannot be uninstalled from itself"' : ""}>Uninstall</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");

    els.appsTbody.innerHTML = rowsHtml;
  }

  async function loadApps() {
    clearError();
    els.refreshBtn.disabled = true;
    try {
      const payload = await apiFetch("/api/apps");
      state.apps = Array.isArray(payload.apps) ? payload.apps : [];
      renderBridgeStatus(payload.bridge);
      renderDoctorStatus(payload.doctor);
      renderApps();
    } catch (err) {
      els.loadingState.classList.add("hidden");
      showError(err.message || "Failed to load installed apps.");
    } finally {
      els.refreshBtn.disabled = false;
    }
  }

  async function launchApp(appId, btn) {
    clearError();
    const prevText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Launching…";
    try {
      await apiFetch(`/api/apps/${encodeURIComponent(appId)}/launch`, {
        method: "POST",
      });
    } catch (err) {
      showError(`Launch failed for ${appId}: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = prevText;
    }
  }

  async function toggleAutostart(appId, checkbox) {
    clearError();
    const enabled = checkbox.checked;
    checkbox.disabled = true;
    try {
      await apiFetch(`/api/apps/${encodeURIComponent(appId)}/autostart`, {
        method: "POST",
        body: JSON.stringify({ enabled }),
      });
      await loadApps();
    } catch (err) {
      checkbox.checked = !enabled;
      showError(`Autostart update failed for ${appId}: ${err.message}`);
    } finally {
      checkbox.disabled = false;
    }
  }

  async function openLogsModal(appId) {
    state.activeLogsAppId = appId;
    els.logsSubtitle.textContent = `~/.desk-apps/logs/${appId}.log`;
    els.logsContent.textContent = "Loading logs…";
    els.logsModal.classList.remove("hidden");
    await reloadLogs();
  }

  async function reloadLogs() {
    const appId = state.activeLogsAppId;
    if (!appId) return;
    els.logsRefreshBtn.disabled = true;
    try {
      const data = await apiFetch(`/api/apps/${encodeURIComponent(appId)}/logs?lines=200`);
      if (!data.exists || !data.content) {
        els.logsContent.textContent = "(No log entries recorded yet.)";
      } else {
        els.logsContent.textContent = data.content;
        els.logsContent.scrollTop = els.logsContent.scrollHeight;
      }
    } catch (err) {
      els.logsContent.textContent = `Error loading logs: ${err.message}`;
    } finally {
      els.logsRefreshBtn.disabled = false;
    }
  }

  function closeLogsModal() {
    state.activeLogsAppId = null;
    els.logsModal.classList.add("hidden");
  }

  function openTierModal(appId) {
    const app = state.apps.find((a) => a.id === appId);
    if (!app) return;
    state.activeTierAppId = appId;
    els.tierSubtitle.textContent = `${app.name || app.id} (${app.id})`;
    const radios = els.tierModal.querySelectorAll('input[name="target-tier"]');
    radios.forEach((radio) => {
      radio.checked = radio.value === app.tier;
    });
    els.tierModal.classList.remove("hidden");
  }

  function closeTierModal() {
    state.activeTierAppId = null;
    els.tierModal.classList.add("hidden");
  }

  async function confirmTierUpgrade() {
    const appId = state.activeTierAppId;
    if (!appId) return;
    const selected = els.tierModal.querySelector('input[name="target-tier"]:checked');
    if (!selected) return;

    els.tierConfirmBtn.disabled = true;
    els.tierConfirmBtn.textContent = "Updating…";
    try {
      await apiFetch(`/api/apps/${encodeURIComponent(appId)}/upgrade-tier`, {
        method: "POST",
        body: JSON.stringify({ tier: selected.value }),
      });
      closeTierModal();
      await loadApps();
    } catch (err) {
      showError(`Tier change failed for ${appId}: ${err.message}`);
    } finally {
      els.tierConfirmBtn.disabled = false;
      els.tierConfirmBtn.textContent = "Apply Tier";
    }
  }

  function openUninstallModal(appId) {
    const app = state.apps.find((a) => a.id === appId);
    if (!app) return;
    state.activeUninstallApp = app;
    els.uninstallSubtitle.textContent = app.id;
    els.uninstallAppLabel.textContent = `${app.name || app.id} (${app.id})`;
    els.uninstallKeepData.checked = true;
    els.uninstallModal.classList.remove("hidden");
  }

  function closeUninstallModal() {
    state.activeUninstallApp = null;
    els.uninstallModal.classList.add("hidden");
  }

  async function confirmUninstall() {
    const app = state.activeUninstallApp;
    if (!app) return;
    const keepData = els.uninstallKeepData.checked;

    els.uninstallConfirmBtn.disabled = true;
    els.uninstallConfirmBtn.textContent = "Uninstalling…";
    try {
      await apiFetch(
        `/api/apps/${encodeURIComponent(app.id)}?keep_data=${keepData ? "true" : "false"}`,
        { method: "DELETE" }
      );
      closeUninstallModal();
      await loadApps();
    } catch (err) {
      showError(`Uninstall failed for ${app.id}: ${err.message}`);
    } finally {
      els.uninstallConfirmBtn.disabled = false;
      els.uninstallConfirmBtn.textContent = "Uninstall";
    }
  }

  function bindEvents() {
    els.refreshBtn.addEventListener("click", loadApps);
    els.errorClose.addEventListener("click", clearError);

    els.appsTbody.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      const appId = target.dataset.id;
      if (!appId) return;

      if (target.classList.contains("js-launch")) {
        launchApp(appId, target);
      } else if (target.classList.contains("js-logs")) {
        openLogsModal(appId);
      } else if (target.classList.contains("js-tier")) {
        openTierModal(appId);
      } else if (target.classList.contains("js-uninstall")) {
        openUninstallModal(appId);
      }
    });

    els.appsTbody.addEventListener("change", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLInputElement)) return;
      if (target.classList.contains("js-autostart") && target.dataset.id) {
        toggleAutostart(target.dataset.id, target);
      }
    });

    els.logsRefreshBtn.addEventListener("click", reloadLogs);
    els.logsCloseBtn.addEventListener("click", closeLogsModal);
    els.logsModal.addEventListener("click", (e) => {
      if (e.target === els.logsModal) closeLogsModal();
    });

    els.tierCloseBtn.addEventListener("click", closeTierModal);
    els.tierCancelBtn.addEventListener("click", closeTierModal);
    els.tierConfirmBtn.addEventListener("click", confirmTierUpgrade);
    els.tierModal.addEventListener("click", (e) => {
      if (e.target === els.tierModal) closeTierModal();
    });

    els.uninstallCloseBtn.addEventListener("click", closeUninstallModal);
    els.uninstallCancelBtn.addEventListener("click", closeUninstallModal);
    els.uninstallConfirmBtn.addEventListener("click", confirmUninstall);
    els.uninstallModal.addEventListener("click", (e) => {
      if (e.target === els.uninstallModal) closeUninstallModal();
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeLogsModal();
        closeTierModal();
        closeUninstallModal();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    loadApps();
  });
})();
