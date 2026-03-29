const ADMIN_TOKEN_KEY = "admin_token";
const ADMIN_USER_KEY = "admin_user";

const COLUMN_LABELS = {
  id: "ID",
  name: "Name",
  email: "Email",
  phone: "Phone",
  role: "Role",
  referral_code: "Referral Code",
  referred_by_name: "Referred By",
  created_at: "Created",
  user_name: "User",
  user_phone: "Phone",
  amount: "Amount",
  status: "Status",
  transaction_id: "Transaction ID",
  referrer_name: "Referrer",
  referred_name: "Referred User",
  referrer_role: "Referrer Role",
  reward_type: "Reward Type",
  reward_status: "Reward Status",
  referred_via: "Platform",
  referral_count: "Total Referrals",
  paid_referrals: "Paid Referrals",
  unpaid_referrals: "Not Paid",
  rewards_issued: "Rewards Issued",
  funnel_action: "Funnel",
  joined_status: "Joined",
  joined_at: "Joined At",
  lifecycle_status: "Lifecycle",
  payment_status: "Payment Status",
  first_valid_payment: "First Valid 20 KSH",
  first_valid_payment_amount: "First Valid Amount",
  first_valid_payment_at: "First Valid Paid At",
  depth: "Depth",
  path: "Chain Path",
  source: "Source",
};

const VIEW_FILTERS = {
  dashboard: { search: false, payment: false, reward: false },
  users: { search: true, payment: false, reward: false },
  payments: { search: true, payment: true, reward: false },
  referrals: { search: true, payment: true, reward: true },
  earnings: { search: true, payment: false, reward: false },
  chain: { search: false, payment: false, reward: false },
};

const activeFilters = {
  search: "",
  payment_status: "",
  reward_status: "",
  referrer_id: "",
  referrer_name: "",
  chain_root_id: "",
  chain_root_name: "",
};

let activeViewKey = "dashboard";

function fmtKES(value) {
  return `KES ${Number(value || 0).toLocaleString("en-KE", { minimumFractionDigits: 2 })}`;
}

function fmtDate(iso) {
  if (!iso) return "-";
  return new Date(iso).toLocaleString("en-KE", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function getAdminToken() {
  return localStorage.getItem(ADMIN_TOKEN_KEY);
}

function getAdminUser() {
  try {
    return JSON.parse(localStorage.getItem(ADMIN_USER_KEY) || "null");
  } catch {
    return null;
  }
}

async function adminRequest(path) {
  const token = getAdminToken();
  const res = await fetch(path, {
    headers: {
      Authorization: `Bearer ${token}`,
    },
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || data.message || `HTTP ${res.status}`);
  }
  return data;
}

async function loginAdmin(email, password) {
  const res = await fetch("/admin/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || data.message || "Login failed");
  }
  localStorage.setItem(ADMIN_TOKEN_KEY, data.token);
  localStorage.setItem(ADMIN_USER_KEY, JSON.stringify(data.admin));
}

function logoutAdmin() {
  localStorage.removeItem(ADMIN_TOKEN_KEY);
  localStorage.removeItem(ADMIN_USER_KEY);
  window.location.href = "admin-login.html";
}

async function handleLoginPage() {
  const form = document.getElementById("admin-login-form");
  if (!form) return;

  if (getAdminToken()) {
    window.location.href = "admin-dashboard.html";
    return;
  }

  const errorEl = document.getElementById("login-error");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    errorEl.textContent = "";

    const email = document.getElementById("email").value.trim();
    const password = document.getElementById("password").value;

    try {
      await loginAdmin(email, password);
      window.location.href = "admin-dashboard.html";
    } catch (error) {
      errorEl.textContent = error.message;
    }
  });
}

const VIEWS = {
  dashboard: {
    title: "Dashboard",
    tableTitle: "Platform Snapshot",
    endpoint: "/admin/users",
    columns: ["id", "name", "role", "phone", "referral_code", "created_at"],
  },
  users: {
    title: "Users",
    tableTitle: "Users",
    endpoint: "/admin/users",
    columns: [
      "id",
      "name",
      "email",
      "phone",
      "role",
      "referral_code",
      "referred_by_name",
      "referred_via",
      "referral_count",
      "paid_referrals",
      "unpaid_referrals",
      "rewards_issued",
      "funnel_action",
      "created_at",
    ],
  },
  payments: {
    title: "Payments",
    tableTitle: "Referral Payments",
    endpoint: "/admin/payments",
    columns: ["id", "user_name", "user_phone", "amount", "status", "is_first_valid_payment", "transaction_id", "created_at"],
  },
  referrals: {
    title: "Referrals",
    tableTitle: "Referrals",
    endpoint: "/admin/referrals",
    columns: [
      "id",
      "referrer_name",
      "referred_name",
      "referred_via",
      "joined_status",
      "lifecycle_status",
      "payment_status",
      "first_valid_payment",
      "first_valid_payment_amount",
      "reward_type",
      "reward_status",
      "joined_at",
    ],
  },
  earnings: {
    title: "Earnings",
    tableTitle: "Distributor Earnings",
    endpoint: "/admin/earnings",
    columns: ["id", "user_name", "user_phone", "amount", "source", "status", "created_at"],
  },
  chain: {
    title: "Referral Chain",
    tableTitle: "Referral Chain",
    endpoint: "/admin/referrals/chain",
    columns: ["id", "name", "role", "phone", "referred_via", "depth", "lifecycle_status", "reward_type", "reward_status", "path", "created_at"],
  },
};

function statusChip(value) {
  const normalized = String(value == null || value === "" ? "-" : value).toLowerCase();
  return `<span class="status-chip status-${normalized}">${normalized}</span>`;
}

function humanLabel(column) {
  return COLUMN_LABELS[column] || column.replaceAll("_", " ");
}

function clearActiveFilters() {
  activeFilters.search = "";
  activeFilters.payment_status = "";
  activeFilters.reward_status = "";
  activeFilters.referrer_id = "";
  activeFilters.referrer_name = "";
  activeFilters.chain_root_id = "";
  activeFilters.chain_root_name = "";
}

function syncFilterInputs() {
  document.getElementById("table-search").value = activeFilters.search;
  document.getElementById("payment-status-filter").value = activeFilters.payment_status;
  document.getElementById("reward-status-filter").value = activeFilters.reward_status;
}

function updateFilterControls(viewKey) {
  const config = VIEW_FILTERS[viewKey] || VIEW_FILTERS.dashboard;
  const filterBar = document.getElementById("filter-bar");
  const search = document.getElementById("table-search");
  const payment = document.getElementById("payment-status-filter");
  const reward = document.getElementById("reward-status-filter");
  const context = document.getElementById("filter-context");

  filterBar.style.display = config.search || config.payment || config.reward ? "grid" : "none";
  search.style.display = config.search ? "block" : "none";
  payment.style.display = config.payment ? "block" : "none";
  reward.style.display = config.reward ? "block" : "none";

  if (viewKey === "users") {
    search.placeholder = "Search users, phone, email, referral code, or referrer";
  } else if (viewKey === "payments") {
    search.placeholder = "Search user, phone, transaction, or checkout ID";
  } else if (viewKey === "referrals") {
    search.placeholder = "Search referrer, referred user, phone, or referral code";
  } else if (viewKey === "earnings") {
    search.placeholder = "Search earnings by user, phone, or source";
  }

  context.textContent = activeFilters.referrer_id && viewKey === "referrals"
    ? `Showing referral funnel for ${activeFilters.referrer_name || `user ${activeFilters.referrer_id}`}`
    : activeFilters.chain_root_id && viewKey === "chain"
      ? `Showing referral chain from ${activeFilters.chain_root_name || `user ${activeFilters.chain_root_id}`}`
      : "";
}

function buildEndpoint(viewKey) {
  const view = VIEWS[viewKey];
  const params = new URLSearchParams({ page_size: viewKey === "dashboard" ? "10" : "100" });

  if (VIEW_FILTERS[viewKey]?.search && activeFilters.search) {
    params.set("search", activeFilters.search);
  }
  if (VIEW_FILTERS[viewKey]?.payment && activeFilters.payment_status) {
    params.set("payment_status", activeFilters.payment_status);
  }
  if (VIEW_FILTERS[viewKey]?.reward && activeFilters.reward_status) {
    params.set("reward_status", activeFilters.reward_status);
  }
  if (viewKey === "referrals" && activeFilters.referrer_id) {
    params.set("referrer_id", activeFilters.referrer_id);
  }
  if (viewKey === "chain") {
    params.set("root_user_id", activeFilters.chain_root_id || activeFilters.referrer_id || "");
    params.set("depth", "5");
  }

  return `${view.endpoint}?${params.toString()}`;
}

function renderCards(metrics) {
  const cards = [
    ["Today Earnings", fmtKES(metrics.daily_earnings)],
    ["Weekly Earnings", fmtKES(metrics.weekly_earnings)],
    ["Monthly Earnings", fmtKES(metrics.monthly_earnings)],
    ["Total Users", Number(metrics.total_users || 0).toLocaleString("en-KE")],
    ["Total Referrals", Number(metrics.total_referrals || 0).toLocaleString("en-KE")],
    ["Total Commissions", fmtKES(metrics.total_commissions_paid)],
  ];

  const section = document.getElementById("cards-section");
  section.innerHTML = cards
    .map(
      ([label, value]) => `
        <article class="metric-card">
          <h4>${label}</h4>
          <p>${value}</p>
        </article>
      `
    )
    .join("");
}

function renderTable(viewKey, columns, rows) {
  const head = document.getElementById("table-head");
  const body = document.getElementById("table-body");

  head.innerHTML = `<tr>${columns.map((c) => `<th>${humanLabel(c)}</th>`).join("")}</tr>`;

  body.innerHTML = rows
    .map((row) => {
      const cells = columns.map((column) => {
        const value = row[column];

        if (column === "funnel_action") {
          const safeName = String(row.name || "User").replaceAll('"', "&quot;");
          return `<td>
            <button class="table-action-btn" data-action="funnel" data-referrer-id="${row.id}" data-referrer-name="${safeName}">View Funnel</button>
            <button class="table-action-btn" data-action="chain" data-root-user-id="${row.id}" data-root-user-name="${safeName}">View Chain</button>
          </td>`;
        }

        if (column === "amount") {
          return `<td>${fmtKES(value)}</td>`;
        }

        if (column === "first_valid_payment_amount") {
          return `<td>${value ? fmtKES(value) : "-"}</td>`;
        }

        if (column.endsWith("_at")) {
          return `<td>${fmtDate(value)}</td>`;
        }

        if (["status", "reward_status", "payment_status", "joined_status", "lifecycle_status"].includes(column)) {
          return `<td>${statusChip(value)}</td>`;
        }

        if (column === "first_valid_payment" || column === "is_first_valid_payment") {
          return `<td>${statusChip(Number(value) ? "yes" : "no")}</td>`;
        }

        return `<td>${value == null || value === "" ? "-" : value}</td>`;
      });

      return `<tr>${cells.join("")}</tr>`;
    })
    .join("");
}

async function loadView(viewKey) {
  const view = VIEWS[viewKey];
  if (!view) return;
  activeViewKey = viewKey;

  document.getElementById("view-title").textContent = view.title;
  document.getElementById("table-title").textContent = activeFilters.referrer_id && viewKey === "referrals"
    ? `${view.tableTitle} - ${activeFilters.referrer_name || "Selected User"}`
    : view.tableTitle;

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewKey);
  });

  updateFilterControls(viewKey);
  syncFilterInputs();

  if (viewKey === "chain" && !activeFilters.chain_root_id) {
    renderTable(viewKey, view.columns, []);
    return;
  }

  const rowsResp = await adminRequest(buildEndpoint(viewKey));
  if (viewKey === "chain") {
    const chainRows = rowsResp.items || [];
    const context = document.getElementById("filter-context");
    if (context) {
        const capped = rowsResp.is_depth_capped ? "Requested depth exceeded safe limit." : "";
        const truncated = rowsResp.has_more ? `Showing depth ${rowsResp.max_depth}. Deeper referrals exist.` : "";
        context.textContent = [
          activeFilters.chain_root_id
            ? `Showing referral chain from ${activeFilters.chain_root_name || `user ${activeFilters.chain_root_id}`}`
            : "",
          capped,
          truncated,
        ].filter(Boolean).join(" ");
    }
    renderTable(viewKey, view.columns, chainRows);
    return;
  }
  renderTable(viewKey, view.columns, rowsResp.items || []);
}

async function handleDashboardPage() {
  if (!document.body.classList.contains("admin-body")) return;

  if (!getAdminToken()) {
    window.location.href = "admin-login.html";
    return;
  }

  const admin = getAdminUser();
  if (admin) {
    document.getElementById("admin-name").textContent = `Signed in as ${admin.name}`;
  }

  document.getElementById("logout-btn").addEventListener("click", logoutAdmin);

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      clearActiveFilters();
      loadView(btn.dataset.view).catch((error) => {
        alert(error.message);
      });
    });
  });

  document.getElementById("apply-filters-btn").addEventListener("click", async () => {
    activeFilters.search = document.getElementById("table-search").value.trim();
    activeFilters.payment_status = document.getElementById("payment-status-filter").value;
    activeFilters.reward_status = document.getElementById("reward-status-filter").value;
    try {
      await loadView(activeViewKey);
    } catch (error) {
      alert(error.message);
    }
  });

  document.getElementById("clear-filters-btn").addEventListener("click", async () => {
    clearActiveFilters();
    syncFilterInputs();
    try {
      await loadView(activeViewKey);
    } catch (error) {
      alert(error.message);
    }
  });

  document.getElementById("table-search").addEventListener("keydown", async (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    document.getElementById("apply-filters-btn").click();
  });

  document.getElementById("table-body").addEventListener("click", async (event) => {
    const button = event.target.closest(".table-action-btn");
    if (!button) return;

    const action = button.dataset.action || "funnel";
    if (action === "chain") {
      activeFilters.chain_root_id = button.dataset.rootUserId || button.dataset.referrerId || "";
      activeFilters.chain_root_name = button.dataset.rootUserName || button.dataset.referrerName || "Selected User";
      activeFilters.search = "";
      activeFilters.payment_status = "";
      activeFilters.reward_status = "";
      activeFilters.referrer_id = "";
      activeFilters.referrer_name = "";

      try {
        await loadView("chain");
      } catch (error) {
        alert(error.message);
      }
      return;
    }

    activeFilters.referrer_id = button.dataset.referrerId || "";
    activeFilters.referrer_name = button.dataset.referrerName || "Selected User";
    activeFilters.chain_root_id = "";
    activeFilters.chain_root_name = "";
    activeFilters.search = "";
    activeFilters.payment_status = "";
    activeFilters.reward_status = "";

    try {
      await loadView("referrals");
    } catch (error) {
      alert(error.message);
    }
  });

  document.getElementById("refresh-btn").addEventListener("click", async () => {
    const active = document.querySelector(".nav-btn.active")?.dataset.view || activeViewKey || "dashboard";
    try {
      const metrics = await adminRequest("/admin/dashboard");
      renderCards(metrics);
      await loadView(active);
    } catch (error) {
      alert(error.message);
    }
  });

  try {
    const metrics = await adminRequest("/admin/dashboard");
    renderCards(metrics);
    await loadView("dashboard");
  } catch (error) {
    if (String(error.message).includes("401") || String(error.message).includes("403")) {
      logoutAdmin();
      return;
    }
    alert(error.message);
  }
}

handleLoginPage();
handleDashboardPage();
