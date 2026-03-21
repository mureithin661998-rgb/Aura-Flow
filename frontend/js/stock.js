/**
 * stock.js – Stock management page logic.
 */

requireAuth();

let shopId, allProducts = [];

async function init() {
  const shop = await loadShopContext();
  if (!shop) return;
  shopId = shop.id;
  await loadStock();
}

async function loadStock() {
  const tbody = document.getElementById("stock-tbody");
  try {
    const lowOnly = document.getElementById("low-stock-only").checked;
    const search  = document.getElementById("stock-search").value.trim();
    const cat     = document.getElementById("stock-category").value;
    let url = `/api/shops/${shopId}/stock?`;
    if (search)  url += `search=${encodeURIComponent(search)}&`;
    if (cat)     url += `category=${encodeURIComponent(cat)}&`;
    if (lowOnly) url += `low_only=1`;

    const data = await api.get(url);
    allProducts = data.products || [];
    renderTable(allProducts);

    // Populate category filter once
    const cats = [...new Set(allProducts.map(p => p.category).filter(Boolean))];
    const sel = document.getElementById("stock-category");
    if (sel.options.length <= 1) {
      cats.forEach(c => {
        const o = document.createElement("option");
        o.value = c; o.textContent = c;
        sel.appendChild(o);
      });
    }

    // Alerts
    showAlerts(data);
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="7" class="error-text">${escHtml(err.message)}</td></tr>`;
  }
}

function renderTable(products) {
  const tbody = document.getElementById("stock-tbody");
  if (!products.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">No products found.</td></tr>`;
    return;
  }
  tbody.innerHTML = products.map(p => {
    const expiryClass = p.is_expired ? "text-danger" : p.expiry_warning ? "text-warning" : "";
    const stockClass  = p.stock_quantity <= 0 ? "text-danger" : p.is_low_stock ? "text-warning" : "";
    return `<tr>
      <td><strong>${escHtml(p.name)}</strong>${p.barcode ? `<br/><small>${escHtml(p.barcode)}</small>` : ""}</td>
      <td>${escHtml(p.category || "—")}</td>
      <td>${fmtCurrency(p.buying_price)}</td>
      <td>${fmtCurrency(p.selling_price)}</td>
      <td class="${stockClass}">${p.stock_quantity} ${escHtml(p.unit || "")}</td>
      <td class="${expiryClass}">${p.expiry_date ? fmtDate(p.expiry_date) : "—"}</td>
      <td class="action-cell">
        <button class="btn btn-ghost btn-xs" onclick="openEdit(${p.id})">Edit</button>
        <button class="btn btn-outline btn-xs" onclick="openRestock(${p.id}, '${escAttr(p.name)}')">Restock</button>
        <button class="btn btn-danger btn-xs" onclick="deleteProduct(${p.id})">Delete</button>
      </td>
    </tr>`;
  }).join("");
}

function showAlerts(data) {
  const section = document.getElementById("stock-alerts");
  const alerts = [];
  if (data.alerts?.out_of_stock?.length)  alerts.push(`<span class="badge badge-danger">${data.alerts.out_of_stock.length} out of stock</span>`);
  if (data.alerts?.low_stock?.length)     alerts.push(`<span class="badge badge-warning">${data.alerts.low_stock.length} low stock</span>`);
  if (data.alerts?.expired?.length)       alerts.push(`<span class="badge badge-danger">${data.alerts.expired.length} expired</span>`);
  if (data.alerts?.expiry_soon?.length)   alerts.push(`<span class="badge badge-warning">${data.alerts.expiry_soon.length} expiring in 30 days</span>`);
  if (alerts.length) {
    section.innerHTML = alerts.join(" ");
    section.classList.remove("hidden");
  } else {
    section.classList.add("hidden");
  }
}

// ── Filters ───────────────────────────────────────────────────────────────────
document.getElementById("stock-search").addEventListener("input", loadStock);
document.getElementById("stock-category").addEventListener("change", loadStock);
document.getElementById("low-stock-only").addEventListener("change", loadStock);

// ── Add/Edit Modal ────────────────────────────────────────────────────────────
function openModal(product = null) {
  const form = document.getElementById("product-form");
  form.reset();
  document.getElementById("product-id").value = product?.id || "";
  document.getElementById("product-modal-title").textContent = product ? "Edit Product" : "Add Product";
  document.getElementById("product-submit-btn").querySelector(".btn-text").textContent = product ? "Save Changes" : "Add Product";

  if (product) {
    document.getElementById("p-name").value      = product.name || "";
    document.getElementById("p-category").value  = product.category || "";
    document.getElementById("p-buying").value    = product.buying_price || "";
    document.getElementById("p-selling").value   = product.selling_price || "";
    document.getElementById("p-stock").value     = product.stock_quantity || 0;
    document.getElementById("p-unit").value      = product.unit || "";
    document.getElementById("p-threshold").value = product.low_stock_threshold || 5;
    document.getElementById("p-barcode").value   = product.barcode || "";
    document.getElementById("p-expiry").value    = product.expiry_date || "";
  }

  document.getElementById("product-modal").classList.remove("hidden");
}

function openEdit(productId) {
  const p = allProducts.find(x => x.id === productId);
  if (p) openModal(p);
}

function closeProductModal() {
  document.getElementById("product-modal").classList.add("hidden");
  document.getElementById("product-form-error").classList.add("hidden");
}

document.getElementById("new-product-btn").addEventListener("click", () => openModal());
document.getElementById("product-close").addEventListener("click", closeProductModal);
document.getElementById("product-cancel").addEventListener("click", closeProductModal);
document.getElementById("product-modal-overlay").addEventListener("click", closeProductModal);

document.getElementById("product-form").addEventListener("submit", async e => {
  e.preventDefault();
  const btn = document.getElementById("product-submit-btn");
  const errEl = document.getElementById("product-form-error");
  const productId = document.getElementById("product-id").value;
  setLoading(btn, true);
  errEl.classList.add("hidden");

  const body = {
    name:                document.getElementById("p-name").value.trim(),
    category:            document.getElementById("p-category").value.trim(),
    buying_price:        parseFloat(document.getElementById("p-buying").value),
    selling_price:       parseFloat(document.getElementById("p-selling").value),
    stock_quantity:      parseInt(document.getElementById("p-stock").value),
    unit:                document.getElementById("p-unit").value.trim(),
    low_stock_threshold: parseInt(document.getElementById("p-threshold").value) || 5,
    barcode:             document.getElementById("p-barcode").value.trim(),
    expiry_date:         document.getElementById("p-expiry").value || null,
  };

  try {
    if (productId) {
      await api.put(`/api/shops/${shopId}/stock/${productId}`, body);
    } else {
      await api.post(`/api/shops/${shopId}/stock`, body);
    }
    closeProductModal();
    loadStock();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    setLoading(btn, false);
  }
});

// ── Delete ────────────────────────────────────────────────────────────────────
async function deleteProduct(productId) {
  if (!confirm("Delete this product? This cannot be undone.")) return;
  try {
    await api.delete(`/api/shops/${shopId}/stock/${productId}`);
    loadStock();
  } catch (err) {
    showAlert(err.message, "error");
  }
}

// ── Restock Modal ─────────────────────────────────────────────────────────────
let restockId = null;

function openRestock(productId, name) {
  restockId = productId;
  document.getElementById("restock-product-name").textContent = name;
  document.getElementById("restock-qty").value = 1;
  document.getElementById("restock-cost").value = "";
  document.getElementById("restock-error").classList.add("hidden");
  document.getElementById("restock-modal").classList.remove("hidden");
}

function closeRestockModal() {
  document.getElementById("restock-modal").classList.add("hidden");
  restockId = null;
}

document.getElementById("restock-close").addEventListener("click", closeRestockModal);
document.getElementById("restock-cancel").addEventListener("click", closeRestockModal);
document.getElementById("restock-overlay").addEventListener("click", closeRestockModal);

document.getElementById("restock-confirm").addEventListener("click", async () => {
  const btn = document.getElementById("restock-confirm");
  const errEl = document.getElementById("restock-error");
  const qty = parseInt(document.getElementById("restock-qty").value) || 0;
  const costVal = document.getElementById("restock-cost").value;
  const body = { quantity: qty };
  if (costVal) body.buying_price = parseFloat(costVal);

  setLoading(btn, true);
  errEl.classList.add("hidden");
  try {
    await api.post(`/api/shops/${shopId}/stock/${restockId}/restock`, body);
    closeRestockModal();
    loadStock();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove("hidden");
  } finally {
    setLoading(btn, false);
  }
});

init();
