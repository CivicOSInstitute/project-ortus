/* ORTUS Admin — shared helpers: nav rendering, tenant persistence, API fetch,
   session auth (clerk identity), a11y widget helpers. */

const ORTUS = (() => {
  const TENANT_KEY = "ortus.municipality_id";
  const ADMIN_KEY_KEY = "ortus.admin_api_key";
  const CLERK_NAME_KEY = "ortus.clerk_name";
  const KNOWN_TENANTS = ["springfield-il", "jupiter-fl"];
  const DEFAULT_TENANT = "springfield-il";

  // Tenant preference is a workstation setting, so it lives in localStorage.
  function getTenant() {
    return localStorage.getItem(TENANT_KEY) || DEFAULT_TENANT;
  }
  function setTenant(v) {
    if (!v) return;
    localStorage.setItem(TENANT_KEY, v);
  }

  // Admin API key + clerk name are per-session credentials: sessionStorage
  // so closing the tab ends the session.
  function getAdminKey() {
    return sessionStorage.getItem(ADMIN_KEY_KEY) || "";
  }
  function setAdminKey(v) {
    if (v == null) return;
    sessionStorage.setItem(ADMIN_KEY_KEY, v);
  }
  function getClerkName() {
    return sessionStorage.getItem(CLERK_NAME_KEY) || "";
  }
  function setClerkName(v) {
    if (v == null) return;
    sessionStorage.setItem(CLERK_NAME_KEY, v);
  }
  function clearSession() {
    sessionStorage.removeItem(ADMIN_KEY_KEY);
    sessionStorage.removeItem(CLERK_NAME_KEY);
  }

  function ensureLogin(onLogin) {
    if (getAdminKey() && getClerkName()) {
      if (onLogin) onLogin();
      return;
    }
    showLoginOverlay(onLogin);
  }

  function showLoginOverlay(onLogin) {
    if (document.getElementById("ortus-login-overlay")) return;
    const overlay = document.createElement("div");
    overlay.id = "ortus-login-overlay";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-labelledby", "ortus-login-title");
    overlay.innerHTML = `
      <div class="login-card">
        <h2 id="ortus-login-title">Staff Sign-In</h2>
        <p class="muted small">Identify yourself before opening any case. Your name is written to the permanent audit trail for every action.</p>
        <form id="ortus-login-form" autocomplete="off">
          <div class="form-row">
            <label for="ortus-login-name">Clerk Name</label>
            <input type="text" id="ortus-login-name" required autocomplete="name">
          </div>
          <div class="form-row">
            <label for="ortus-login-key">Admin API Key</label>
            <input type="password" id="ortus-login-key" required autocomplete="current-password">
          </div>
          <div id="ortus-login-alert"></div>
          <button type="submit">Sign In</button>
        </form>
      </div>
    `;
    document.body.appendChild(overlay);
    const nameInput = overlay.querySelector("#ortus-login-name");
    const keyInput = overlay.querySelector("#ortus-login-key");
    nameInput.value = getClerkName();
    keyInput.value = getAdminKey();
    setTimeout(() => (nameInput.value ? keyInput : nameInput).focus(), 0);
    overlay.querySelector("#ortus-login-form").addEventListener("submit", e => {
      e.preventDefault();
      const name = nameInput.value.trim();
      const key = keyInput.value.trim();
      if (!name || !key) {
        showAlert(overlay.querySelector("#ortus-login-alert"),
          "Both fields are required.", "error");
        return;
      }
      setClerkName(name);
      setAdminKey(key);
      overlay.remove();
      if (onLogin) onLogin();
    });
  }

  function logout() {
    clearSession();
    window.location.reload();
  }

  function renderNav(activePage) {
    const navLinks = [
      { id: "law-as-code", label: "Law-as-Code", href: "law-as-code.html" },
      { id: "permits", label: "Permits", href: "permits.html" },
      { id: "open311", label: "Open311", href: "open311.html" },
      { id: "audit", label: "Audit", href: "audit.html" },
    ];
    const tenant = getTenant();
    const options = KNOWN_TENANTS.map(
      t => `<option value="${escapeHtml(t)}"${t === tenant ? " selected" : ""}>${escapeHtml(t)}</option>`
    ).join("");
    const linksHtml = navLinks.map(l =>
      `<a href="${l.href}" class="${l.id === activePage ? "active" : ""}">${l.label}</a>`
    ).join("");

    // Skip-link appears before nav so keyboard users can jump past nav.
    const skip = document.createElement("a");
    skip.href = "#main";
    skip.className = "skip-link";
    skip.textContent = "Skip to main content";
    document.body.insertBefore(skip, document.body.firstChild);

    const clerk = getClerkName();
    const nav = document.createElement("nav");
    nav.className = "nav";
    nav.innerHTML = `
      <div class="nav-brand">ORTUS <span class="tag">Admin · CivicOS Institute</span></div>
      <div class="nav-links">${linksHtml}</div>
      <div class="nav-tenant">
        <label for="nav-tenant-select">Municipality</label>
        <select id="nav-tenant-select" aria-label="Municipality">${options}</select>
        ${clerk ? `<span class="nav-clerk" title="Signed-in clerk">${escapeHtml(clerk)}</span>` : ""}
        <button type="button" id="nav-logout" class="btn-sm btn-secondary" aria-label="Sign out">Sign Out</button>
      </div>
    `;
    skip.after(nav);
    nav.querySelector("#nav-tenant-select").addEventListener("change", e => {
      setTenant(e.target.value);
      window.dispatchEvent(new CustomEvent("ortus:tenant-changed", { detail: { tenant: e.target.value } }));
    });
    nav.querySelector("#nav-logout").addEventListener("click", logout);

    // Make sure <main> gets the skip-target id.
    const main = document.querySelector("main");
    if (main && !main.id) main.id = "main";
  }

  function escapeHtml(s) {
    if (s == null) return "";
    return String(s)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  async function apiFetch(path, options = {}) {
    const opts = { ...options };
    opts.headers = { "Content-Type": "application/json", ...(options.headers || {}) };
    if (options.admin) {
      opts.headers["x-api-key"] = getAdminKey();
      delete opts.admin;
    }
    if (options.body && typeof options.body !== "string") {
      opts.body = JSON.stringify(options.body);
    }
    let resp;
    try {
      resp = await fetch(path, opts);
    } catch (err) {
      throw new ApiError("Network error — the server may be offline.", 0, null);
    }
    const text = await resp.text();
    let data = null;
    if (text) {
      try { data = JSON.parse(text); } catch { data = text; }
    }
    if (!resp.ok) {
      const msg = (data && typeof data === "object" && data.detail)
        ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail))
        : (typeof data === "string" ? data : `Request failed (${resp.status})`);
      throw new ApiError(msg, resp.status, data);
    }
    return data;
  }

  class ApiError extends Error {
    constructor(message, status, body) {
      super(message);
      this.status = status;
      this.body = body;
    }
  }

  function showAlert(container, message, type = "error") {
    if (!container) return;
    container.innerHTML = `<div class="alert alert-${type}" role="alert">${escapeHtml(message)}</div>`;
  }
  function clearAlert(container) {
    if (container) container.innerHTML = "";
  }

  function formatDate(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    return d.toLocaleString();
  }

  function daysSince(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    if (isNaN(d.getTime())) return null;
    const diffMs = Date.now() - d.getTime();
    return Math.max(0, Math.floor(diffMs / 86_400_000));
  }

  function statusBadge(status) {
    const s = String(status || "").toLowerCase();
    return `<span class="badge badge-${escapeHtml(s)}">${escapeHtml(s || "—")}</span>`;
  }

  function jsonPretty(obj) {
    try { return JSON.stringify(obj, null, 2); }
    catch { return String(obj); }
  }

  // --- Accessibility helpers -------------------------------------------------

  // Keyboard-focusable element selector used by the focus trap.
  const FOCUSABLE = [
    "a[href]", "button:not([disabled])", "input:not([disabled]):not([type='hidden'])",
    "select:not([disabled])", "textarea:not([disabled])", "[tabindex]:not([tabindex='-1'])",
  ].join(",");

  function addModalA11y(modalEl, opts = {}) {
    if (!modalEl || modalEl.__a11yWired) return;
    modalEl.__a11yWired = true;
    modalEl.setAttribute("role", "dialog");
    modalEl.setAttribute("aria-modal", "true");
    if (opts.labelledBy) modalEl.setAttribute("aria-labelledby", opts.labelledBy);

    const getOnClose = () => opts.onClose || (() => modalEl.classList.add("hidden"));

    let lastFocus = null;

    const onKey = e => {
      if (modalEl.classList.contains("hidden")) return;
      if (e.key === "Escape") {
        e.preventDefault();
        getOnClose()();
        return;
      }
      if (e.key !== "Tab") return;
      const nodes = Array.from(modalEl.querySelectorAll(FOCUSABLE))
        .filter(n => n.offsetParent !== null);
      if (!nodes.length) return;
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault(); last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault(); first.focus();
      }
    };
    document.addEventListener("keydown", onKey);

    // Observe hidden→visible transitions to manage focus save/restore.
    const observer = new MutationObserver(() => {
      const isHidden = modalEl.classList.contains("hidden");
      if (!isHidden && !modalEl.__wasOpen) {
        modalEl.__wasOpen = true;
        lastFocus = document.activeElement;
        const first = modalEl.querySelector(FOCUSABLE);
        if (first) setTimeout(() => first.focus(), 0);
      } else if (isHidden && modalEl.__wasOpen) {
        modalEl.__wasOpen = false;
        if (lastFocus && typeof lastFocus.focus === "function") {
          try { lastFocus.focus(); } catch { /* ignore */ }
        }
      }
    });
    observer.observe(modalEl, { attributes: true, attributeFilter: ["class"] });
  }

  function addTabA11y(tabContainer, opts = {}) {
    if (!tabContainer || tabContainer.__a11yWired) return;
    tabContainer.__a11yWired = true;
    tabContainer.setAttribute("role", "tablist");
    if (opts.label) tabContainer.setAttribute("aria-label", opts.label);
    const tabs = Array.from(tabContainer.querySelectorAll("[data-tab]"));
    tabs.forEach((tab, i) => {
      tab.setAttribute("role", "tab");
      const panelId = "panel-" + tab.dataset.tab;
      const tabId = "tab-" + tab.dataset.tab;
      tab.id = tabId;
      tab.setAttribute("aria-controls", panelId);
      tab.setAttribute("aria-selected", tab.classList.contains("active") ? "true" : "false");
      tab.setAttribute("tabindex", tab.classList.contains("active") ? "0" : "-1");
      const panel = document.getElementById(panelId);
      if (panel) {
        panel.setAttribute("role", "tabpanel");
        panel.setAttribute("aria-labelledby", tabId);
      }
      tab.addEventListener("keydown", e => {
        let targetIdx = null;
        if (e.key === "ArrowRight") targetIdx = (i + 1) % tabs.length;
        else if (e.key === "ArrowLeft") targetIdx = (i - 1 + tabs.length) % tabs.length;
        else if (e.key === "Home") targetIdx = 0;
        else if (e.key === "End") targetIdx = tabs.length - 1;
        if (targetIdx !== null) {
          e.preventDefault();
          tabs[targetIdx].focus();
          tabs[targetIdx].click();
        }
      });
    });
    // Hook click to keep aria-selected in sync.
    tabContainer.addEventListener("click", e => {
      const clicked = e.target.closest("[data-tab]");
      if (!clicked) return;
      tabs.forEach(t => {
        const active = t === clicked;
        t.setAttribute("aria-selected", active ? "true" : "false");
        t.setAttribute("tabindex", active ? "0" : "-1");
      });
    });
  }

  return {
    getTenant, setTenant,
    getAdminKey, setAdminKey,
    getClerkName, setClerkName,
    clearSession, logout, ensureLogin, showLoginOverlay,
    renderNav, escapeHtml, apiFetch, ApiError,
    showAlert, clearAlert, formatDate, daysSince, statusBadge, jsonPretty,
    addModalA11y, addTabA11y,
    KNOWN_TENANTS,
  };
})();
