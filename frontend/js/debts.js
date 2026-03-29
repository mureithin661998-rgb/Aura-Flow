/**
 * debts.js – Debt tracker page logic.
 */

requireAuth();

let shopId, allDebts = [];

async function init() {
  const shop = await loadShopContext();
  if (!shop) return;
  shopId = shop.id;
  loadDebts();
}

async function loadDebts() {
  const tbody = document.getElementById("debts-tbody");
  try {
    const data = await api.get(`/api/shops/${shopId}/debts`);
    allDebts = data.debts || [];
    document.getElementById("total-outstanding").textContent = fmtCurrency(data.total_outstanding || 0);
    document.getElementById("active-debts").textContent = allDebts.filter(d => !d.is_paid).length;
    renderMadeniDashboard(data.dashboard || {}, data.risk_flags || []);
    filterAndRender();
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="8" class="error-text">${escHtml(err.message)}</td></tr>`;
  }
}

function renderMadeniDashboard(dashboard, riskFlags) {
  const groups = dashboard.groups || {};
  const g0 = groups["0_7_days"] || { amount: 0 };
  const g1 = groups["8_30_days"] || { amount: 0 };
  const g2 = groups["30_plus_days"] || { amount: 0 };
  document.getElementById("bucket-0-7").textContent = fmtCurrency(g0.amount || 0);
  document.getElementById("bucket-8-30").textContent = fmtCurrency(g1.amount || 0);
  document.getElementById("bucket-30-plus").textContent = fmtCurrency(g2.amount || 0);

  const remindersEl = document.getElementById("madeni-reminders");
  const reminders = dashboard.reminders || [];
  remindersEl.innerHTML = reminders.length
    ? reminders.map(r => `<li>${escHtml(r.message || "Reminder")}</li>`).join("")
    : `<li class="text-muted">No reminders.</li>`;

  const riskEl = document.getElementById("madeni-risks");
  riskEl.innerHTML = riskFlags.length
    ? riskFlags.map(r => `<li class="text-danger">${escHtml(r.warning || "Risk detected")}</li>`).join("")
    : `<li class="text-muted">No active risks.</li>`;

  const overdueEl = document.getElementById("madeni-overdue");
  const overdue = dashboard.overdue_customers || [];
  overdueEl.innerHTML = overdue.length
    ? overdue.map(c => `<li>${escHtml(c.customer_name)} - <strong>${fmtCurrency(c.balance)}</strong></li>`).join("")
    : `<li class="text-muted">No overdue debts.</li>`;
}

function filterAndRender() {
  const q = document.getElementById("debt-search").value.toLowerCase();
  const f = document.getElementById("debt-filter").value;
  const list = allDebts.filter(d => {
    const matchQ = !q || d.customer_name.toLowerCase().includes(q);
    const matchF = !f || (f === "unpaid" ? !d.is_paid : d.is_paid);
    return matchQ && matchF;
  });
  renderDebts(list);
}

function renderDebts(list) {
  const tbody = document.getElementById("debts-tbody");
  if (!list.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty-state">No debts found.</td></tr>`;
    return;
  }
  tbody.innerHTML = list.map(d => {
    const balance = d.balance ?? (d.amount - d.amount_paid);
    const statusBadge = d.is_paid
      ? `<span class="badge badge-success">Paid</span>`
      : d.status === "late"
        ? `<span class="badge badge-warning">Late</span>`
        : `<span class="badge badge-danger">Unpaid</span>`;
    const overdueClass = !d.is_paid && d.due_date && d.due_date < new Date().toISOString().slice(0,10)
      ? "text-danger" : "";
    return `<tr>
      <td><strong>${escHtml(d.customer_name)}</strong>
          ${d.customer_phone ? `<br/><small>${escHtml(d.customer_phone)}</small>` : ""}</td>
      <td>${escHtml(d.description || "—")}</td>
      <td>${fmtCurrency(d.amount)}</td>
      <td>${fmtCurrency(d.amount_paid)}</td>
      <td><strong>${fmtCurrency(balance)}</strong></td>
      <td class="${overdueClass}">${d.due_date ? fmtDate(d.due_date) : "—"}</td>
      <td>${statusBadge}</td>
      <td class="action-cell">
        ${!d.is_paid ? `<button class="btn btn-primary btn-xs" onclick="openPayModal(${d.id},'${escAttr(d.customer_name)}',${balance})">Pay</button>` : ""}
        <button class="btn btn-danger btn-xs" onclick="deleteDebt(${d.id})">Remove</button>
      </td>
    </tr>`;
  }).join("");
}

document.getElementById("debt-search").addEventListener("input", filterAndRender);
document.getElementById("debt-filter").addEventListener("change", filterAndRender);

// ── New Debt Modal ────────────────────────────────────────────────────────────
function openDebtModal() { document.getElementById("debt-modal").classList.remove("hidden"); }
function closeDebtModal() {
  document.getElementById("debt-modal").classList.add("hidden");
  document.getElementById("debt-form").reset();
  document.getElementById("debt-form-error").classList.add("hidden");
}

document.getElementById("new-debt-btn").addEventListener("click", openDebtModal);
document.getElementById("debt-close").addEventListener("click", closeDebtModal);
document.getElementById("debt-cancel").addEventListener("click", closeDebtModal);
document.getElementById("debt-modal-overlay").addEventListener("click", closeDebtModal);

document.getElementById("debt-form").addEventListener("submit", async e => {
  e.preventDefault();
  const btn = document.getElementById("debt-submit-btn");
  const errEl = document.getElementById("debt-form-error");
  setLoading(btn, true);
  errEl.classList.add("hidden");
  try {
    await api.post(`/api/shops/${shopId}/debts`, {
      customer_name:  document.getElementById("debt-customer").value.trim(),
      customer_phone: document.getElementById("debt-phone").value.trim(),
      description:    document.getElementById("debt-desc").value.trim(),
      amount:         parseFloat(document.getElementById("debt-amount").value),
      due_date:       document.getElementById("debt-due").value || null,
    });
    closeDebtModal();
    loadDebts();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    setLoading(btn, false);
  }
});

// ── Payment Modal ─────────────────────────────────────────────────────────────
function openPayModal(debtId, customerName, balance) {
  document.getElementById("pay-debt-id").value = debtId;
  document.getElementById("pay-customer-name").textContent = customerName;
  document.getElementById("pay-balance").textContent = fmtCurrency(balance);
  document.getElementById("pay-amount").value = balance;
  document.getElementById("pay-error").classList.add("hidden");
  document.getElementById("pay-modal").classList.remove("hidden");
}
function closePayModal() { document.getElementById("pay-modal").classList.add("hidden"); }

document.getElementById("pay-close").addEventListener("click", closePayModal);
document.getElementById("pay-cancel").addEventListener("click", closePayModal);
document.getElementById("pay-overlay").addEventListener("click", closePayModal);

document.getElementById("pay-confirm").addEventListener("click", async () => {
  const btn = document.getElementById("pay-confirm");
  const errEl = document.getElementById("pay-error");
  const debtId = document.getElementById("pay-debt-id").value;
  const amount = parseFloat(document.getElementById("pay-amount").value);
  setLoading(btn, true);
  errEl.classList.add("hidden");
  try {
    await api.post(`/api/shops/${shopId}/debts/${debtId}/pay`, { amount });
    closePayModal();
    loadDebts();
    showAlert("Payment recorded", "success");
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    setLoading(btn, false);
  }
});

// ── Delete ────────────────────────────────────────────────────────────────────
async function deleteDebt(debtId) {
  if (!confirm("Remove this debt record?")) return;
  try {
    await api.delete(`/api/shops/${shopId}/debts/${debtId}`);
    loadDebts();
  } catch (err) {
    showAlert(err.message, "error");
  }
}

init();
