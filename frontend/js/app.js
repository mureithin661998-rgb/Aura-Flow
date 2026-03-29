/**
 * app.js – shared utilities for all Shopkeeper Bot pages.
 * Loaded first on every page.
 */

// ── API base URL (auto-detects) ───────────────────────────────────────────────
const API_BASE = window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1"
  ? ""   // same origin
  : "";  // replace with production URL if hosting separately

// ── Secure HTML escaping ──────────────────────────────────────────────────────
function escHtml(str) {
  if (str == null) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function escAttr(str) {
  return escHtml(str);
}

// ── Auth helpers ──────────────────────────────────────────────────────────────
function getToken() {
  return localStorage.getItem("token");
}

function getUser() {
  try {
    const u = localStorage.getItem("user");
    return u ? JSON.parse(u) : null;
  } catch {
    return null;
  }
}

/** Redirects to login if not authenticated. Call at top of each protected page. */
function requireAuth() {
  if (!getToken()) {
    window.location.href = "index.html";
    throw new Error("Not authenticated");
  }
}

// ── API client ────────────────────────────────────────────────────────────────
const api = {
  async _request(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    const token = getToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;

    const opts = { method, headers };
    if (body !== undefined) opts.body = JSON.stringify(body);

    const res = await fetch(API_BASE + path, opts);

    if (res.status === 401) {
      localStorage.clear();
      window.location.href = "index.html";
      throw new Error("Session expired");
    }

    const data = await res.json().catch(() => ({}));

    if (!res.ok) {
      throw new Error(data.message || data.error || `HTTP ${res.status}`);
    }
    return data;
  },

  get(path)         { return this._request("GET",    path); },
  post(path, body)  { return this._request("POST",   path, body); },
  put(path, body)   { return this._request("PUT",    path, body); },
  delete(path)      { return this._request("DELETE", path); },
};

// ── UI helpers ────────────────────────────────────────────────────────────────
function setLoading(btn, loading) {
  if (!btn) return;
  const text    = btn.querySelector(".btn-text");
  const spinner = btn.querySelector(".btn-spinner");
  btn.disabled = loading;
  if (text)    text.classList.toggle("hidden", loading);
  if (spinner) spinner.classList.toggle("hidden", !loading);
}

function showAlert(msg, type = "info") {
  const el = document.getElementById("alert-banner");
  if (!el) return;
  el.textContent = msg;
  el.className = `alert-banner alert-${type}`;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 5000);
}

function fmtCurrency(val) {
  return "KES " + parseFloat(val || 0).toLocaleString("en-KE", { minimumFractionDigits: 2 });
}

function fmtDate(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString("en-KE", { day: "2-digit", month: "short", year: "numeric" });
}

function getReferralContextFromUrl() {
  const params = new URLSearchParams(window.location.search);
  const ref = (params.get("ref") || "").trim();
  const start = (params.get("start") || "").trim();

  if (ref) {
    return {
      referred_by_code: ref,
      ref,
      referral_platform: "web",
    };
  }

  if (start) {
    return {
      referred_by_code: start,
      start,
      referral_platform: "telegram",
    };
  }

  return {};
}

// ── Shop context (set per-page using ?shop=<id> query param) ─────────────────
function getShopId() {
  return new URLSearchParams(window.location.search).get("shop");
}

async function loadShopContext() {
  const shopId = getShopId();
  if (!shopId) { window.location.href = "dashboard.html"; return null; }
  try {
    const data = await api.get(`/api/shops/${shopId}`);
    const shop = data.shop;
    const nameNav = document.getElementById("shop-name-nav");
    if (nameNav) nameNav.textContent = shop.name;
    const badge = document.getElementById("type-badge");
    if (badge) {
      const labels = {minimart:"Mini-mart",chemist:"Chemist",hardware:"Hardware",wineandspirits:"Wine & Spirits"};
      badge.textContent = labels[shop.business_type] || shop.business_type;
      badge.className = `badge badge-${shop.business_type}`;
    }

    // Logout button wiring (present on every nav)
    const logoutBtn = document.getElementById("logout-btn");
    if (logoutBtn) {
      logoutBtn.addEventListener("click", () => {
        api.post("/api/logout").catch(() => {}).finally(() => {
          localStorage.clear();
          window.location.href = "index.html";
        });
      });
    }
    return shop;
  } catch (err) {
    showAlert("Failed to load shop: " + err.message, "error");
    return null;
  }
}
