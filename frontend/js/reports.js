/**
 * reports.js – Profit reports page logic.
 */

requireAuth();

let shopId;

async function init() {
  const shop = await loadShopContext();
  if (!shop) return;
  shopId = shop.id;

  // Default: today
  const today = new Date().toISOString().slice(0, 10);
  document.getElementById("from-date").value = today;
  document.getElementById("to-date").value   = today;

  loadReport();
}

document.getElementById("load-report-btn").addEventListener("click", loadReport);

async function loadReport() {
  const from = document.getElementById("from-date").value;
  const to   = document.getElementById("to-date").value;
  const today = new Date().toISOString().slice(0, 10);
  const isTodayOnly = from === today && to === today;

  document.getElementById("lock-screen").classList.add("hidden");
  document.getElementById("report-content").classList.add("hidden");

  try {
    let url = `/api/shops/${shopId}/profit`;
    if (from || to) {
      const params = new URLSearchParams();
      if (from) params.set("from", from);
      if (to)   params.set("to", to);
      url += "?" + params.toString();
    }
    const data = await api.get(url);
    renderReport(data);
  } catch (err) {
    // 402 = locked for today
    if (err.message.includes("402") || err.message.toLowerCase().includes("locked") || err.message.toLowerCase().includes("unlock")) {
      if (isTodayOnly) {
        showLockScreen();
      } else {
        showAlert(err.message, "error");
      }
    } else {
      showAlert(err.message, "error");
    }
  }
}

function showLockScreen() {
  const user = getUser();
  document.getElementById("unlock-phone").value = user?.phone || "";
  document.getElementById("lock-screen").classList.remove("hidden");
  document.getElementById("report-content").classList.add("hidden");
}

function renderReport(data) {
  document.getElementById("lock-screen").classList.add("hidden");
  document.getElementById("report-content").classList.remove("hidden");

  const days = data.daily_summary || [];
  const totRevenue = days.reduce((s, d) => s + d.revenue, 0);
  const totProfit  = days.reduce((s, d) => s + d.profit, 0);
  const totSales   = days.reduce((s, d) => s + d.sales_count, 0);
  const avgSale    = totSales ? totRevenue / totSales : 0;

  document.getElementById("r-revenue").textContent = fmtCurrency(totRevenue);
  document.getElementById("r-profit").textContent  = fmtCurrency(totProfit);
  document.getElementById("r-sales").textContent   = totSales;
  document.getElementById("r-avg").textContent     = fmtCurrency(avgSale);

  const tbody = document.getElementById("report-tbody");
  if (!days.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="empty-state">No sales in this period.</td></tr>`;
  } else {
    tbody.innerHTML = days.map(d => `<tr>
      <td>${fmtDate(d.date)}</td>
      <td>${d.sales_count}</td>
      <td>${fmtCurrency(d.revenue)}</td>
      <td>${fmtCurrency(d.profit)}</td>
    </tr>`).join("") + `<tr class="total-row-table">
      <td><strong>Total</strong></td>
      <td><strong>${totSales}</strong></td>
      <td><strong>${fmtCurrency(totRevenue)}</strong></td>
      <td><strong>${fmtCurrency(totProfit)}</strong></td>
    </tr>`;
  }

  const topGrid = document.getElementById("top-products");
  const top = data.top_products || [];
  topGrid.innerHTML = top.length
    ? top.slice(0, 10).map(p => `<div class="top-product-item">
        <span class="tp-name">${escHtml(p.name)}</span>
        <span class="tp-qty">${p.total_qty} sold</span>
        <span class="tp-profit">${fmtCurrency(p.total_profit)}</span>
      </div>`).join("")
    : "<p class='empty-state'>No data</p>";
}

// ── Unlock via M-Pesa STK Push ────────────────────────────────────────────────
document.getElementById("unlock-btn").addEventListener("click", async () => {
  const btn = document.getElementById("unlock-btn");
  const errEl = document.getElementById("unlock-error");
  const phone = document.getElementById("unlock-phone").value.trim();
  if (!phone) { errEl.textContent = "Enter your M-Pesa phone"; errEl.classList.remove("hidden"); return; }
  setLoading(btn, true);
  errEl.classList.add("hidden");
  try {
    const data = await api.post(`/api/shops/${shopId}/profit/unlock`, { phone });
    if (data._mock) {
      // Dev mode: auto-approved
      showAlert("Dev mode: payment auto-approved", "info");
      loadReport();
    } else {
      document.getElementById("unlock-pending").classList.remove("hidden");
      btn.closest(".lock-card").querySelector("h3").textContent = "Check your phone";
    }
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    setLoading(btn, false);
  }
});

document.getElementById("check-unlock-btn").addEventListener("click", () => {
  // Re-attempt to load report – succeeds if callback already processed
  loadReport();
});

init();
