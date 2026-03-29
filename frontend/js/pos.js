/**
 * pos.js – POS logic for Shopkeeper Bot.
 * Depends on app.js being loaded first.
 */

requireAuth();

let shopId, shop, products = [], cart = [];

async function init() {
  shop = await loadShopContext();
  if (!shop) return;
  shopId = shop.id;
  await loadProducts();
}

// ── Product catalog ───────────────────────────────────────────────────────────
async function loadProducts() {
  const grid = document.getElementById("product-grid");
  grid.innerHTML = "<p>Loading…</p>";
  try {
    const data = await api.get(`/api/shops/${shopId}/stock`);
    products = (data.products || []).filter(p => p.stock_quantity > 0);

    // Populate category filter
    const cats = [...new Set(products.map(p => p.category).filter(Boolean))];
    const catSel = document.getElementById("category-filter");
    cats.forEach(c => {
      const o = document.createElement("option");
      o.value = c; o.textContent = c;
      catSel.appendChild(o);
    });

    renderProducts(products);
  } catch (err) {
    grid.innerHTML = `<p class="error-text">Error: ${escHtml(err.message)}</p>`;
  }
}

function renderProducts(list) {
  const grid = document.getElementById("product-grid");
  if (!list.length) {
    grid.innerHTML = "<p class='empty-state'>No products in stock.</p>";
    return;
  }
  grid.innerHTML = list.map(p => `
    <div class="product-card ${p.stock_quantity <= p.low_stock_threshold ? 'low-stock' : ''}"
         data-id="${p.id}" role="button" tabindex="0">
      <div class="product-name">${escHtml(p.name)}</div>
      <div class="product-price">${fmtCurrency(p.selling_price)}</div>
      <div class="product-stock">Stock: ${p.stock_quantity} ${escHtml(p.unit || "")}</div>
    </div>`).join("");

  grid.querySelectorAll(".product-card").forEach(card => {
    card.addEventListener("click", () => openQtyModal(parseInt(card.dataset.id)));
    card.addEventListener("keydown", e => { if (e.key === "Enter") openQtyModal(parseInt(card.dataset.id)); });
  });
}

// Search + category filter
document.getElementById("product-search").addEventListener("input", filterProducts);
document.getElementById("category-filter").addEventListener("change", filterProducts);

function filterProducts() {
  const q = document.getElementById("product-search").value.toLowerCase();
  const cat = document.getElementById("category-filter").value;
  const filtered = products.filter(p => {
    const matchQ = !q || p.name.toLowerCase().includes(q) || (p.barcode && p.barcode.includes(q));
    const matchC = !cat || p.category === cat;
    return matchQ && matchC;
  });
  renderProducts(filtered);
}

// ── Quantity Modal ────────────────────────────────────────────────────────────
let pendingProductId = null;

function openQtyModal(productId) {
  const p = products.find(x => x.id === productId);
  if (!p) return;
  pendingProductId = productId;
  document.getElementById("qty-product-name").textContent = p.name;
  document.getElementById("qty-input").value = 1;
  document.getElementById("qty-input").max = p.stock_quantity;
  document.getElementById("qty-available").textContent = `Available: ${p.stock_quantity} ${p.unit || ""}`;
  document.getElementById("qty-modal").classList.remove("hidden");
  document.getElementById("qty-input").focus();
}

function closeQtyModal() {
  document.getElementById("qty-modal").classList.add("hidden");
  pendingProductId = null;
}

document.getElementById("qty-close").addEventListener("click", closeQtyModal);
document.getElementById("qty-cancel").addEventListener("click", closeQtyModal);
document.getElementById("qty-overlay").addEventListener("click", closeQtyModal);

document.getElementById("qty-confirm").addEventListener("click", () => {
  const qty = parseInt(document.getElementById("qty-input").value) || 1;
  if (pendingProductId) addToCart(pendingProductId, qty);
  closeQtyModal();
});

// ── Cart ──────────────────────────────────────────────────────────────────────
function addToCart(productId, qty) {
  const p = products.find(x => x.id === productId);
  if (!p) return;
  const existing = cart.find(c => c.product_id === productId);
  if (existing) {
    existing.quantity = Math.min(existing.quantity + qty, p.stock_quantity);
  } else {
    cart.push({ product_id: productId, name: p.name, quantity: qty, selling_price: p.selling_price, max: p.stock_quantity });
  }
  renderCart();
}

function renderCart() {
  const container = document.getElementById("cart-items");
  const count = cart.reduce((s, c) => s + c.quantity, 0);
  document.getElementById("cart-count").textContent = count;
  document.getElementById("checkout-btn").disabled = cart.length === 0;

  if (!cart.length) {
    container.innerHTML = "<p class='cart-empty'>No items yet</p>";
    document.getElementById("subtotal").textContent = "KES 0.00";
    document.getElementById("grand-total").textContent = "KES 0.00";
    return;
  }

  const total = cart.reduce((s, c) => s + c.quantity * c.selling_price, 0);
  document.getElementById("subtotal").textContent = fmtCurrency(total);
  document.getElementById("grand-total").textContent = fmtCurrency(total);

  container.innerHTML = cart.map((c, i) => `
    <div class="cart-row">
      <div class="cart-item-name">${escHtml(c.name)}</div>
      <div class="cart-item-controls">
        <button class="qty-btn" data-idx="${i}" data-delta="-1">−</button>
        <span>${c.quantity}</span>
        <button class="qty-btn" data-idx="${i}" data-delta="1">+</button>
      </div>
      <div class="cart-item-price">${fmtCurrency(c.quantity * c.selling_price)}</div>
      <button class="btn btn-ghost btn-xs remove-btn" data-idx="${i}">✕</button>
    </div>`).join("");

  container.querySelectorAll(".qty-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      const idx = parseInt(btn.dataset.idx);
      const delta = parseInt(btn.dataset.delta);
      cart[idx].quantity = Math.max(1, Math.min(cart[idx].quantity + delta, cart[idx].max));
      renderCart();
    });
  });
  container.querySelectorAll(".remove-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      cart.splice(parseInt(btn.dataset.idx), 1);
      renderCart();
    });
  });
}

document.getElementById("clear-cart-btn").addEventListener("click", () => { cart = []; renderCart(); });

// ── Payment method toggle ─────────────────────────────────────────────────────
document.getElementById("payment-method").addEventListener("change", function () {
  document.getElementById("mpesa-phone-row").classList.toggle("hidden", this.value !== "mpesa");
  document.getElementById("debt-customer-row").classList.toggle("hidden", this.value !== "debt");
});

// ── Checkout ──────────────────────────────────────────────────────────────────
document.getElementById("checkout-btn").addEventListener("click", async () => {
  if (!cart.length) return;
  const btn = document.getElementById("checkout-btn");
  const method = document.getElementById("payment-method").value;
  const totalAmount = cart.reduce((s, c) => s + c.quantity * c.selling_price, 0);

  const payload = {
    items: cart.map(c => ({ product_id: c.product_id, quantity: c.quantity })),
    payment_method: method,
  };

  if (method === "mpesa") {
    payload.mpesa_phone = document.getElementById("mpesa-phone").value.trim();
    if (!payload.mpesa_phone) { showAlert("Enter M-Pesa phone number", "error"); return; }
  }
  if (method === "debt") {
    payload.customer_name = document.getElementById("debt-customer").value.trim();
    if (!payload.customer_name) { showAlert("Enter customer name", "error"); return; }
  }

  setLoading(btn, true);
  try {
    if (method === "mpesa") {
      await api.post("/api/payments/stk-push", {
        phone: payload.mpesa_phone,
        amount: Math.round(totalAmount),
        account_ref: `SHOP${shopId}`,
        description: "POS checkout",
      });
    }
    const data = await api.post(`/api/shops/${shopId}/sales`, payload);
    showReceiptAndReset(data);
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    setLoading(btn, false);
  }
});

function showReceiptAndReset(data) {
  const receipt = document.getElementById("receipt");
  const text = document.getElementById("receipt-text");
  text.innerHTML = `Sale #${escHtml(String(data.sale_id))} recorded.<br/>
    Total: <strong>${fmtCurrency(data.total_amount)}</strong><br/>
    Payment: ${escHtml(data.payment_method)}`;
  receipt.classList.remove("hidden");
  cart = [];
  renderCart();
  loadProducts(); // refresh stock counts
}

document.getElementById("receipt-close").addEventListener("click", () => {
  document.getElementById("receipt").classList.add("hidden");
});

init();
