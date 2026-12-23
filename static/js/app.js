/**
 * Product Catalog - Public & Authenticated Viewer Client Layer
 * Strictly zero internal admin/editor API endpoints shipped in this bundle.
 * Enforces CSRF token attachment, CSP compliance (no inline handlers), server-side pagination,
 * filtered exports, and server-authoritative pricing display.
 */

window.CatalogApp = {
    products: [],
    filteredProducts: [],
    currentView: "grid",
    activeTab: "catalogExplorer",
    role: document.body.dataset.role || "guest",
    authenticated: document.body.dataset.authenticated === "true",
    selectedCheckoutProduct: null,
    selectedPaymentMethod: "Credit Card",
    pendingDeleteId: null,
    selectedIds: new Set(),
    summaryLoaded: false,
    staffStatusFilter: "all",
    currentPage: 1,
    pageSize: 12,
    totalItems: 0,
    totalPages: 1
};

// ==============================================================================
// SECURITY HELPERS (CSRF, Escaping, Authenticated Gateway Calls)
// ==============================================================================

function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") || "" : "";
}

function setCsrfToken(token) {
    if (!token) return;
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta) meta.setAttribute("content", token);
}

async function secureFetch(url, options = {}) {
    const opts = {
        credentials: "same-origin",
        ...options,
        headers: { ...(options.headers || {}) }
    };
    const method = (opts.method || "GET").toUpperCase();
    if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
        opts.headers["X-CSRF-Token"] = getCsrfToken();
    }
    return fetch(url, opts);
}

function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

const DEFAULT_PLACEHOLDER_SVG =
    "data:image/svg+xml;utf8," +
    encodeURIComponent(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"><rect width="400" height="300" fill="#f1f5f9"/><rect x="24" y="24" width="352" height="252" rx="14" fill="#ffffff" stroke="#cbd5e1" stroke-width="2"/><text x="200" y="145" font-family="sans-serif" font-size="17" font-weight="700" fill="#475569" text-anchor="middle">PRODUCT CATALOG</text><text x="200" y="172" font-family="sans-serif" font-size="13" fill="#64748b" text-anchor="middle">No Media Uploaded</text></svg>'
    );

function sanitizeImageUrl(url) {
    if (!url || typeof url !== "string") return "";
    if (url.startsWith("/static/uploads/")) return url;
    return "";
}

function pictureMarkup(imagePath, altText, className = "") {
    const safeJpg = sanitizeImageUrl(imagePath);
    const clsAttr = className ? `class="${escapeHtml(className)}"` : "";
    if (!safeJpg) {
        return `<img src="${DEFAULT_PLACEHOLDER_SVG}" ${clsAttr} loading="lazy" alt="${escapeHtml(altText)}">`;
    }
    const webpPath = safeJpg.replace(/\.(png|jpg|jpeg)$/i, ".webp");
    return `
        <picture>
            <source srcset="${escapeHtml(webpPath)}" type="image/webp">
            <img src="${escapeHtml(safeJpg)}" ${clsAttr} loading="lazy" alt="${escapeHtml(altText)}">
        </picture>
    `;
}

function canEditRole() {
    return window.CatalogApp.role === "admin" || window.CatalogApp.role === "editor";
}

// ==============================================================================
// INITIALIZATION & EVENT BINDING
// ==============================================================================

document.addEventListener("DOMContentLoaded", () => {
    bindStaticControls();
    bindDelegatedHandlers();
    handleUrlParameters();
    loadCatalogData();
    if (window.CatalogApp.authenticated) {
        loadUserOrders();
    }
});

function handleUrlParameters() {
    const params = new URLSearchParams(window.location.search);
    const initialSearch = params.get("search");
    if (initialSearch) {
        const searchInput = document.getElementById("catalogSearchInput");
        if (searchInput) searchInput.value = initialSearch;
    }

    const hash = window.location.hash.replace("#", "");
    if (hash && document.getElementById(hash)) {
        switchTab(hash);
    } else if (hash === "contact") {
        switchTab("contactSection");
    }
}

function bindStaticControls() {
    const mobileBtn = document.getElementById("mobileMenuBtn");
    const mobileClose = document.getElementById("mobileDrawerCloseBtn");
    const mobileBackdrop = document.getElementById("mobileNavBackdrop");

    if (mobileBtn) mobileBtn.addEventListener("click", openMobileDrawer);
    if (mobileClose) mobileClose.addEventListener("click", closeMobileDrawer);
    if (mobileBackdrop) mobileBackdrop.addEventListener("click", closeMobileDrawer);

    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
            closeMobileDrawer();
            closeAllModals();
        }
    });

    document.addEventListener("error", (e) => {
        const img = e.target;
        if (img && img.tagName === "IMG" && !img.dataset.fallbackApplied) {
            img.dataset.fallbackApplied = "1";
            const pic = img.closest("picture");
            if (pic) {
                pic.querySelectorAll("source").forEach(s => s.remove());
            }
            img.src = DEFAULT_PLACEHOLDER_SVG;
        }
    }, true);

    document.querySelectorAll(".modal-overlay").forEach(overlay => {
        overlay.addEventListener("click", (e) => {
            if (e.target !== overlay) return;
            if (overlay.id === "appConfirmModal") {
                document.getElementById("appConfirmCancelBtn")?.click();
            } else if (overlay.id === "appPromptModal") {
                document.getElementById("appPromptCancelBtn")?.click();
            } else {
                overlay.classList.remove("active");
            }
        });
    });

    document.querySelectorAll("[data-tab]").forEach(el => {
        el.addEventListener("click", (e) => {
            e.preventDefault();
            const target = el.getAttribute("data-tab");
            if (target) {
                switchTab(target);
                closeMobileDrawer();
            }
        });
    });

    document.querySelectorAll('[data-action="open-security"]').forEach(el => {
        el.addEventListener("click", () => {
            const modal = document.getElementById("securityModal");
            if (modal) modal.classList.add("active");
        });
    });

    document.querySelectorAll('[data-action="open-auth"]').forEach(el => {
        el.addEventListener("click", () => {
            const mode = el.getAttribute("data-mode") || "login";
            closeMobileDrawer();
            openAuthModal(mode);
        });
    });

    document.querySelectorAll('[data-action="logout"]').forEach(el => {
        el.addEventListener("click", confirmLogout);
    });

    document.querySelectorAll('[data-action="verify-email-modal"]').forEach(el => {
        el.addEventListener("click", () => openAuthModal("verify"));
    });

    document.querySelectorAll('[data-action="resend-verification"]').forEach(el => {
        el.addEventListener("click", resendVerificationCode);
    });

    document.querySelectorAll("[data-close-modal]").forEach(btn => {
        btn.addEventListener("click", () => {
            const modalId = btn.getAttribute("data-close-modal");
            if (modalId === "appConfirmModal") {
                document.getElementById("appConfirmCancelBtn")?.click();
                return;
            }
            if (modalId === "appPromptModal") {
                document.getElementById("appPromptCancelBtn")?.click();
                return;
            }
            const m = document.getElementById(modalId);
            if (m) m.classList.remove("active");
        });
    });

    const loginForm = document.getElementById("loginForm");
    if (loginForm) loginForm.addEventListener("submit", handleLoginSubmit);

    const regForm = document.getElementById("registerForm");
    if (regForm) regForm.addEventListener("submit", handleRegisterSubmit);

    const verifyForm = document.getElementById("verifyEmailForm");
    if (verifyForm) verifyForm.addEventListener("submit", handleVerifyEmailSubmit);

    document.querySelectorAll("[data-switch-auth]").forEach(link => {
        link.addEventListener("click", (e) => {
            e.preventDefault();
            toggleAuthForm(link.getAttribute("data-switch-auth"));
        });
    });

    const searchInput = document.getElementById("catalogSearchInput");
    const catSelect = document.getElementById("categoryFilter");
    const brandSelect = document.getElementById("brandFilter");
    const sortSelect = document.getElementById("catalogSortSelect");
    const pageSizeSelect = document.getElementById("pageSizeSelect");
    const reloadBtn = document.getElementById("reloadCatalogBtn");
    const resetFiltersBtn = document.getElementById("resetCatalogFiltersBtn");

    if (searchInput) {
        searchInput.addEventListener("input", debounce(() => {
            window.CatalogApp.currentPage = 1;
            loadPagedCatalog();
        }, 260));
    }
    if (catSelect) catSelect.addEventListener("change", () => { window.CatalogApp.currentPage = 1; loadPagedCatalog(); });
    if (brandSelect) brandSelect.addEventListener("change", () => { window.CatalogApp.currentPage = 1; loadPagedCatalog(); });
    if (sortSelect) sortSelect.addEventListener("change", () => { window.CatalogApp.currentPage = 1; loadPagedCatalog(); });
    if (pageSizeSelect) {
        pageSizeSelect.addEventListener("change", () => {
            window.CatalogApp.pageSize = parseInt(pageSizeSelect.value, 10) || 12;
            window.CatalogApp.currentPage = 1;
            loadPagedCatalog();
        });
    }
    if (reloadBtn) reloadBtn.addEventListener("click", loadCatalogData);
    if (resetFiltersBtn) resetFiltersBtn.addEventListener("click", resetAllFilters);

    document.querySelectorAll("[data-status-filter]").forEach(btn => {
        btn.addEventListener("click", () => {
            window.CatalogApp.staffStatusFilter = btn.getAttribute("data-status-filter") || "all";
            document.querySelectorAll("[data-status-filter]").forEach(b => b.classList.remove("active"));
            btn.classList.add("active");
            window.CatalogApp.currentPage = 1;
            loadPagedCatalog();
        });
    });

    const gridBtn = document.getElementById("viewGridBtn");
    const tableBtn = document.getElementById("viewTableBtn");
    if (gridBtn && tableBtn) {
        gridBtn.addEventListener("click", () => {
            window.CatalogApp.currentView = "grid";
            gridBtn.classList.add("active");
            tableBtn.classList.remove("active");
            renderCatalog();
        });
        tableBtn.addEventListener("click", () => {
            window.CatalogApp.currentView = "table";
            tableBtn.classList.add("active");
            gridBtn.classList.remove("active");
            renderCatalog();
        });
    }

    // Export Builder reactive query URLs
    const expTplSel = document.getElementById("exportTemplateSelect");
    if (expTplSel && expTplSel.dataset.defaultTemplate) {
        expTplSel.value = expTplSel.dataset.defaultTemplate;
    }
    [
        "exportTemplateSelect", "exportPaperSelect",
        "exportCategorySelect", "exportBrandSelect",
        "exportStatusSelect", "exportGroupCategoryCheck"
    ].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.addEventListener("change", updateExportBuilderLinks);
    });

    const checkoutSelect = document.getElementById("checkoutProductSelect");
    const checkoutQty = document.getElementById("checkoutQuantity");
    const checkoutForm = document.getElementById("checkoutForm");
    const modalCheckoutBtn = document.getElementById("modalCheckoutBtn");
    const printReceiptBtn = document.getElementById("printReceiptBtn");
    const requestQuoteBtn = document.getElementById("checkoutRequestQuoteBtn");

    if (checkoutSelect) checkoutSelect.addEventListener("change", updateCheckoutProductSummary);
    if (checkoutQty) checkoutQty.addEventListener("input", updateCheckoutProductSummary);
    if (checkoutForm) checkoutForm.addEventListener("submit", handleCheckoutSubmit);
    if (printReceiptBtn) printReceiptBtn.addEventListener("click", () => window.print());
    if (requestQuoteBtn) {
        requestQuoteBtn.addEventListener("click", () => {
            const prod = window.CatalogApp.selectedCheckoutProduct;
            const qty = Math.max(1, parseInt(document.getElementById("checkoutQuantity")?.value || "1", 10) || 1);
            switchTab("contactSection");
            const catEl = document.getElementById("contactCategory");
            const subjEl = document.getElementById("contactSubject");
            const msgEl = document.getElementById("contactMessage");
            if (catEl) catEl.value = "Custom Product Quote";
            if (subjEl && prod) subjEl.value = `Custom Quote Request: ${prod.product_name}`;
            if (msgEl && prod && !msgEl.value.trim()) {
                msgEl.value = `Please provide a commercial quote for ${qty} unit(s) of "${prod.product_name}" (SKU #${prod.id}).`;
            }
            if (msgEl) msgEl.focus();
        });
    }
    if (modalCheckoutBtn) {
        modalCheckoutBtn.addEventListener("click", () => {
            const vm = document.getElementById("productViewModal");
            if (vm) vm.classList.remove("active");
            switchTab("checkoutSection");
        });
    }

    document.querySelectorAll("[data-payment-method]").forEach(card => {
        card.addEventListener("click", () => {
            const method = card.getAttribute("data-payment-method");
            window.CatalogApp.selectedPaymentMethod = method;
            document.querySelectorAll(".payment-option-card").forEach(c => c.classList.remove("selected"));
            card.classList.add("selected");
            const cf = document.getElementById("cardPaymentFields");
            if (cf) cf.style.display = method === "Credit Card" ? "block" : "none";
        });
    });

    const contactForm = document.getElementById("contactForm");
    if (contactForm) contactForm.addEventListener("submit", handleContactSubmit);
}

function bindDelegatedHandlers() {
    document.addEventListener("click", (e) => {
        const catBtn = e.target.closest("[data-quick-category]");
        if (catBtn) {
            const cat = catBtn.getAttribute("data-quick-category");
            const catSel = document.getElementById("categoryFilter");
            if (catSel) {
                catSel.value = cat;
                window.CatalogApp.currentPage = 1;
                loadPagedCatalog();
            }
            return;
        }

        const pageBtn = e.target.closest("[data-page-num]");
        if (pageBtn) {
            const targetPage = parseInt(pageBtn.getAttribute("data-page-num"), 10);
            if (targetPage && targetPage !== window.CatalogApp.currentPage) {
                window.CatalogApp.currentPage = targetPage;
                loadPagedCatalog();
            }
            return;
        }

        const target = e.target.closest("[data-item-action]");
        if (!target) return;
        const action = target.getAttribute("data-item-action");
        const prodId = parseInt(target.getAttribute("data-product-id"), 10);
        if (!prodId) return;

        if (action === "view") {
            openProductModal(prodId);
        } else if (action === "order") {
            const prod = window.CatalogApp.filteredProducts.find(p => p.id === prodId)
                || window.CatalogApp.products.find(p => p.id === prodId);
            if (prod) window.CatalogApp.selectedCheckoutProduct = prod;
            switchTab("checkoutSection");
        } else if (action === "edit" && typeof window.openEditorModalForId === "function") {
            window.openEditorModalForId(prodId);
        } else if (action === "delete" && typeof window.openDeleteModalForId === "function") {
            const pname = target.getAttribute("data-product-name") || "this product";
            window.openDeleteModalForId(prodId, pname);
        }
    });

    document.addEventListener("change", (e) => {
        const chk = e.target.closest(".product-select-chk");
        if (!chk) return;
        const pid = parseInt(chk.getAttribute("data-product-id"), 10);
        if (!pid) return;
        if (chk.checked) {
            window.CatalogApp.selectedIds.add(pid);
        } else {
            window.CatalogApp.selectedIds.delete(pid);
        }
        if (typeof window.syncBulkSelectionBar === "function") {
            window.syncBulkSelectionBar();
        }
        updateExportBuilderLinks();
    });
}

// ==============================================================================
// MOBILE DRAWER & SECTION ROUTING
// ==============================================================================

function openMobileDrawer() {
    const drawer = document.getElementById("mobileNavDrawer");
    const backdrop = document.getElementById("mobileNavBackdrop");
    if (drawer) drawer.classList.add("open");
    if (backdrop) backdrop.classList.add("open");
    document.body.style.overflow = "hidden";
}

function closeMobileDrawer() {
    const drawer = document.getElementById("mobileNavDrawer");
    const backdrop = document.getElementById("mobileNavBackdrop");
    if (drawer) drawer.classList.remove("open");
    if (backdrop) backdrop.classList.remove("open");
    document.body.style.overflow = "";
}

function switchTab(tabId) {
    const sec = document.getElementById(tabId);
    if (!sec) return;

    window.CatalogApp.activeTab = tabId;
    document.querySelectorAll("[data-tab]").forEach(el => {
        el.classList.toggle("active", el.getAttribute("data-tab") === tabId);
    });
    document.querySelectorAll(".content-section").forEach(el => {
        el.classList.toggle("active", el.id === tabId);
    });

    window.scrollTo({ top: 0, behavior: "smooth" });

    if (tabId === "checkoutSection") {
        populateCheckoutDropdown();
        if (window.CatalogApp.authenticated) loadUserOrders();
    } else if (tabId === "exportCenter") {
        updateExportBuilderLinks();
    } else if (tabId === "settingsSection" && typeof window.refreshAdminPanel === "function") {
        window.refreshAdminPanel();
    }
}

function closeAllModals() {
    if (document.getElementById("appConfirmModal")?.classList.contains("active")) {
        document.getElementById("appConfirmCancelBtn")?.click();
    }
    if (document.getElementById("appPromptModal")?.classList.contains("active")) {
        document.getElementById("appPromptCancelBtn")?.click();
    }
    document.querySelectorAll(".modal-overlay").forEach(m => m.classList.remove("active"));
}

function openConfirmDialog({ title = "Confirm Action", message = "", confirmLabel = "Confirm", dangerous = false } = {}) {
    const modal = document.getElementById("appConfirmModal");
    const titleEl = document.getElementById("appConfirmModalTitle");
    const msgEl = document.getElementById("appConfirmModalMessage");
    const okBtn = document.getElementById("appConfirmOkBtn");
    const cancelBtn = document.getElementById("appConfirmCancelBtn");
    if (!modal || !okBtn || !cancelBtn) {
        return Promise.resolve(false);
    }

    if (titleEl) titleEl.textContent = title;
    if (msgEl) msgEl.textContent = message;
    okBtn.textContent = confirmLabel;
    okBtn.classList.toggle("btn-danger", Boolean(dangerous));
    okBtn.classList.toggle("btn-primary", !dangerous);

    return new Promise((resolve) => {
        let settled = false;
        const cleanup = (result) => {
            if (settled) return;
            settled = true;
            modal.classList.remove("active");
            okBtn.removeEventListener("click", onOk);
            cancelBtn.removeEventListener("click", onCancel);
            resolve(result);
        };
        const onOk = () => cleanup(true);
        const onCancel = () => cleanup(false);
        okBtn.addEventListener("click", onOk);
        cancelBtn.addEventListener("click", onCancel);
        modal.classList.add("active");
        okBtn.focus();
    });
}

function openPromptDialog({ title = "Update Value", label = "Value", defaultValue = "", confirmLabel = "Apply", placeholder = "" } = {}) {
    const modal = document.getElementById("appPromptModal");
    const form = document.getElementById("appPromptModalForm");
    const titleEl = document.getElementById("appPromptModalTitle");
    const labelEl = document.getElementById("appPromptModalLabel");
    const inputEl = document.getElementById("appPromptModalInput");
    const okBtn = document.getElementById("appPromptOkBtn");
    const cancelBtn = document.getElementById("appPromptCancelBtn");
    if (!modal || !form || !inputEl || !cancelBtn) {
        return Promise.resolve(null);
    }

    if (titleEl) titleEl.textContent = title;
    if (labelEl) labelEl.textContent = label;
    if (okBtn) okBtn.textContent = confirmLabel;
    inputEl.value = defaultValue || "";
    inputEl.placeholder = placeholder || "";

    return new Promise((resolve) => {
        let settled = false;
        const cleanup = (result) => {
            if (settled) return;
            settled = true;
            modal.classList.remove("active");
            form.removeEventListener("submit", onSubmit);
            cancelBtn.removeEventListener("click", onCancel);
            resolve(result);
        };
        const onSubmit = (ev) => {
            ev.preventDefault();
            cleanup(inputEl.value.trim());
        };
        const onCancel = () => cleanup(null);
        form.addEventListener("submit", onSubmit);
        cancelBtn.addEventListener("click", onCancel);
        modal.classList.add("active");
        setTimeout(() => { inputEl.focus(); inputEl.select(); }, 30);
    });
}

function applyBrandingToUI(branding) {
    if (!branding || typeof branding !== "object") return;
    const companyName = branding.company_name || "Product Catalog";
    const tagline = branding.company_tagline || "";

    document.title = companyName;
    document.querySelectorAll(".brand-name").forEach(el => { el.textContent = companyName; });
    document.querySelectorAll(".brand-tagline").forEach(el => { el.textContent = tagline; });
    document.querySelectorAll(".footer-brand-note").forEach(el => { el.textContent = companyName; });

    if (branding.secondary_color) {
        const themeMeta = document.querySelector('meta[name="theme-color"]');
        if (themeMeta) themeMeta.setAttribute("content", branding.secondary_color);
    }

    if (Object.prototype.hasOwnProperty.call(branding, "logo_path")) {
        const cleanLogo = sanitizeImageUrl(branding.logo_path || "");
        document.querySelectorAll(".brand-wrapper").forEach(wrapper => {
            const existingImg = wrapper.querySelector(".brand-logo-img");
            const existingIcon = wrapper.querySelector(".brand-icon");
            if (cleanLogo) {
                if (existingImg) {
                    existingImg.src = cleanLogo;
                } else if (existingIcon) {
                    const img = document.createElement("img");
                    img.src = cleanLogo;
                    img.alt = "Company Logo";
                    img.className = "brand-logo-img";
                    existingIcon.replaceWith(img);
                }
            } else if (existingImg) {
                const iconDiv = document.createElement("div");
                iconDiv.className = "brand-icon";
                iconDiv.textContent = (companyName[0] || "P").toUpperCase();
                existingImg.replaceWith(iconDiv);
            }
        });
    }

    if (branding.default_pdf_template) {
        const expTpl = document.getElementById("exportTemplateSelect");
        if (expTpl) {
            expTpl.dataset.defaultTemplate = branding.default_pdf_template;
            expTpl.value = branding.default_pdf_template;
            updateExportBuilderLinks();
        }
    }
}

// ==============================================================================
// AUTHENTICATION HANDLERS
// ==============================================================================

function openAuthModal(mode = "login") {
    const modal = document.getElementById("authModal");
    if (!modal) return;
    toggleAuthForm(mode);
    modal.classList.add("active");
}

function toggleAuthForm(formName) {
    const loginForm = document.getElementById("loginForm");
    const regForm = document.getElementById("registerForm");
    const verifyForm = document.getElementById("verifyEmailForm");
    const title = document.getElementById("authModalTitle");

    if (loginForm) loginForm.style.display = "none";
    if (regForm) regForm.style.display = "none";
    if (verifyForm) verifyForm.style.display = "none";

    if (formName === "login") {
        if (loginForm) loginForm.style.display = "block";
        if (title) title.textContent = "Sign In to Product Catalog";
    } else if (formName === "register") {
        if (regForm) regForm.style.display = "block";
        if (title) title.textContent = "Create Account";
    } else if (formName === "verify") {
        if (verifyForm) verifyForm.style.display = "block";
        if (title) title.textContent = "Email Verification";
    }
}

async function handleLoginSubmit(e) {
    e.preventDefault();
    const identifier = document.getElementById("loginIdentifier").value.trim();
    const password = document.getElementById("loginPassword").value;

    try {
        const res = await secureFetch("/gw/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ identifier, password })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            if (data.csrf_token) setCsrfToken(data.csrf_token);
            showToast(data.message || "Signed in! Loading authorized workspace...", "success");
            setTimeout(() => window.location.reload(), 450);
        } else {
            showToast(data.message || "Authentication failed", "error");
        }
    } catch (err) {
        showToast("Error reaching authentication gateway", "error");
    } finally {
        const pw = document.getElementById("loginPassword");
        if (pw) pw.value = "";
    }
}

async function handleRegisterSubmit(e) {
    e.preventDefault();
    const username = document.getElementById("regUsername").value.trim();
    const email = document.getElementById("regEmail").value.trim();
    const password = document.getElementById("regPassword").value;

    try {
        const res = await secureFetch("/gw/auth/register", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username, email, password })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            if (data.csrf_token) setCsrfToken(data.csrf_token);
            showToast(data.message || "Account registered. Check your email verification inbox.", "success");
            toggleAuthForm("verify");
        } else {
            showToast(data.message || "Registration failed", "error");
        }
    } catch (err) {
        showToast("Registration error", "error");
    } finally {
        const pw = document.getElementById("regPassword");
        if (pw) pw.value = "";
    }
}

async function handleVerifyEmailSubmit(e) {
    e.preventDefault();
    const code = document.getElementById("verifyEmailCode").value.trim();
    try {
        const res = await secureFetch("/gw/auth/verify-email", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ code })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            showToast(data.message || "Email verified!", "success");
            setTimeout(() => window.location.reload(), 450);
        } else {
            showToast(data.message || "Verification failed", "error");
        }
    } catch (err) {
        showToast("Verification request error", "error");
    } finally {
        const codeEl = document.getElementById("verifyEmailCode");
        if (codeEl) codeEl.value = "";
    }
}

async function resendVerificationCode() {
    try {
        const res = await secureFetch("/gw/auth/resend-verification", { method: "POST" });
        const data = await res.json();
        showToast(data.message || "Verification email dispatched", res.ok ? "success" : "error");
    } catch (err) {
        showToast("Failed to queue verification code", "error");
    }
}

async function confirmLogout() {
    const confirmed = await openConfirmDialog({
        title: "Sign Out",
        message: "Sign out of your Product Catalog session?",
        confirmLabel: "Sign Out"
    });
    if (!confirmed) return;
    try {
        await secureFetch("/gw/auth/logout", { method: "POST" });
        window.location.href = "/";
    } catch (err) {
        showToast("Sign out failed", "error");
    }
}

// ==============================================================================
// CATALOG LOADING, PAGINATION, FILTERS & RENDERING
// ==============================================================================

async function loadCatalogData() {
    try {
        window.CatalogApp.summaryLoaded = false;
        const statsRes = await secureFetch("/gw/stats");

        if (statsRes.ok) {
            const stats = await statsRes.json();
            updateStatsUI(stats);
            populateFilterOptions(stats.categories, stats.brands);
            renderCategoryDistribution(stats.category_breakdown || []);
        }

        await loadPagedCatalog();
        updateExportBuilderLinks();
        if (window.CatalogApp.activeTab === "checkoutSection") {
            await populateCheckoutDropdown(true);
        }
    } catch (err) {
        console.error("Catalog load error:", err);
        showToast("Unable to retrieve catalog data", "error");
    }
}

async function loadPagedCatalog() {
    const skeleton = document.getElementById("catalogLoadingSkeleton");
    const grid = document.getElementById("productsGrid");
    if (skeleton && !window.CatalogApp.filteredProducts.length) {
        skeleton.style.display = "grid";
        if (grid) grid.style.display = "none";
    }

    const params = new URLSearchParams();
    params.set("paginated", "1");
    params.set("page", String(window.CatalogApp.currentPage));
    params.set("per_page", String(window.CatalogApp.pageSize));

    const searchVal = (document.getElementById("catalogSearchInput")?.value || "").trim();
    const catVal = document.getElementById("categoryFilter")?.value || "all";
    const brandVal = document.getElementById("brandFilter")?.value || "all";
    const sortVal = document.getElementById("catalogSortSelect")?.value || "newest";
    const staffFilter = window.CatalogApp.staffStatusFilter || "all";

    if (searchVal) params.set("search", searchVal);
    if (catVal !== "all") params.set("category", catVal);
    if (brandVal !== "all") params.set("brand", brandVal);
    if (sortVal) params.set("sort", sortVal);

    if (canEditRole()) {
        if (staffFilter === "needs_review") {
            params.set("verified", "needs_review");
        } else if (staffFilter !== "all") {
            params.set("status", staffFilter);
        }
    }

    try {
        const res = await secureFetch(`/gw/catalog?${params.toString()}`);
        if (res.ok) {
            const data = await res.json();
            window.CatalogApp.filteredProducts = data.items || [];
            window.CatalogApp.totalItems = data.total || 0;
            window.CatalogApp.currentPage = data.page || 1;
            window.CatalogApp.totalPages = data.total_pages || 1;
        }
    } catch (err) {
        console.error("Paged catalog fetch error:", err);
    } finally {
        if (skeleton) skeleton.style.display = "none";
        renderCatalog();
        renderPaginationBar();
    }
}

function resetAllFilters() {
    const searchInput = document.getElementById("catalogSearchInput");
    const catSelect = document.getElementById("categoryFilter");
    const brandSelect = document.getElementById("brandFilter");
    const sortSelect = document.getElementById("catalogSortSelect");
    if (searchInput) searchInput.value = "";
    if (catSelect) catSelect.value = "all";
    if (brandSelect) brandSelect.value = "all";
    if (sortSelect) sortSelect.value = "newest";
    window.CatalogApp.staffStatusFilter = "all";
    document.querySelectorAll("[data-status-filter]").forEach(b => {
        b.classList.toggle("active", b.getAttribute("data-status-filter") === "all");
    });
    window.CatalogApp.currentPage = 1;
    loadPagedCatalog();
}

window.loadCatalogData = loadCatalogData;
window.loadPagedCatalog = loadPagedCatalog;
window.switchTab = switchTab;
window.secureFetch = secureFetch;
window.showToast = showToast;
window.escapeHtml = escapeHtml;
window.updateExportBuilderLinks = updateExportBuilderLinks;
window.openConfirmDialog = openConfirmDialog;
window.openPromptDialog = openPromptDialog;
window.applyBrandingToUI = applyBrandingToUI;

function updateStatsUI(stats) {
    const map = {
        statTotalProducts: stats.total_products,
        statVerifiedCount: stats.verified_count,
        statTotalBrands: stats.total_brands,
        statTotalCategories: stats.total_categories,
        statDraftReviewCount: (stats.draft_count || 0) + (stats.needs_review_count || 0)
    };
    Object.entries(map).forEach(([id, val]) => {
        const el = document.getElementById(id);
        if (el) el.textContent = val ?? 0;
    });
}

function renderCategoryDistribution(breakdown) {
    const strip = document.getElementById("categoryDistributionStrip");
    if (!strip) return;
    if (!breakdown.length) {
        strip.style.display = "none";
        return;
    }
    const currCat = document.getElementById("categoryFilter")?.value || "all";
    const chips = [
        `<button type="button" class="category-chip-btn ${currCat === "all" ? "active" : ""}" data-quick-category="all">All Categories</button>`
    ].concat(breakdown.map(item => `
        <button type="button" class="category-chip-btn ${currCat === item.category ? "active" : ""}" data-quick-category="${escapeHtml(item.category)}">
            <span>${escapeHtml(item.category)}</span>
            <span class="category-chip-count">${Number(item.count) || 0}</span>
        </button>
    `));
    strip.innerHTML = `<div class="category-chips-wrap">${chips.join("")}</div>`;
    strip.style.display = "block";
}

function populateFilterOptions(categories, brands) {
    const fillSelect = (sel, items, defaultLabel) => {
        if (!sel) return;
        const curr = sel.value;
        sel.innerHTML = `<option value="all">${defaultLabel}</option>`;
        (items || []).forEach(v => {
            const opt = document.createElement("option");
            opt.value = v;
            opt.textContent = v;
            if (v === curr) opt.selected = true;
            sel.appendChild(opt);
        });
    };

    fillSelect(document.getElementById("categoryFilter"), categories, "All Categories");
    fillSelect(document.getElementById("brandFilter"), brands, "All Brands");
    fillSelect(document.getElementById("exportCategorySelect"), categories, "All Categories");
    fillSelect(document.getElementById("exportBrandSelect"), brands, "All Brands");
}

function renderCatalog() {
    const grid = document.getElementById("productsGrid");
    const tableWrap = document.getElementById("productsTableWrapper");
    const empty = document.getElementById("catalogEmptyState");
    if (!grid || !tableWrap || !empty) return;

    if (window.CatalogApp.filteredProducts.length === 0) {
        grid.style.display = "none";
        tableWrap.style.display = "none";
        empty.style.display = "flex";
        return;
    }

    empty.style.display = "none";
    if (window.CatalogApp.currentView === "grid") {
        grid.style.display = "grid";
        tableWrap.style.display = "none";
        renderGridView(window.CatalogApp.filteredProducts, grid);
    } else {
        grid.style.display = "none";
        tableWrap.style.display = "block";
        renderTableView(window.CatalogApp.filteredProducts, tableWrap);
    }
    if (typeof window.syncBulkSelectionBar === "function") {
        window.syncBulkSelectionBar();
    }
}

function renderPaginationBar() {
    const bar = document.getElementById("catalogPaginationBar");
    const summary = document.getElementById("paginationSummaryText");
    const btns = document.getElementById("paginationButtons");
    if (!bar || !summary || !btns) return;

    const total = window.CatalogApp.totalItems;
    const page = window.CatalogApp.currentPage;
    const perPage = window.CatalogApp.pageSize;
    const totalPages = window.CatalogApp.totalPages;

    if (total === 0) {
        bar.style.display = "none";
        return;
    }

    const start = (page - 1) * perPage + 1;
    const end = Math.min(total, page * perPage);
    summary.textContent = `Showing ${start}–${end} of ${total} product${total === 1 ? "" : "s"}`;

    if (totalPages <= 1) {
        btns.innerHTML = "";
        bar.style.display = "flex";
        return;
    }

    const parts = [];
    parts.push(`<button type="button" class="btn btn-secondary btn-sm" data-page-num="${Math.max(1, page - 1)}" ${page <= 1 ? "disabled" : ""}>← Prev</button>`);
    for (let p = 1; p <= totalPages; p++) {
        if (p === 1 || p === totalPages || Math.abs(p - page) <= 2) {
            parts.push(`<button type="button" class="btn ${p === page ? "btn-primary" : "btn-secondary"} btn-sm" data-page-num="${p}">${p}</button>`);
        } else if (Math.abs(p - page) === 3) {
            parts.push(`<span class="spec-chip">…</span>`);
        }
    }
    parts.push(`<button type="button" class="btn btn-secondary btn-sm" data-page-num="${Math.min(totalPages, page + 1)}" ${page >= totalPages ? "disabled" : ""}>Next →</button>`);
    btns.innerHTML = parts.join("");
    bar.style.display = "flex";
}

function _statusAndVerificationBadges(p) {
    const verifiedBadge = p.is_verified
        ? `<span class="badge badge-verified">✓ Verified</span>`
        : `<span class="badge badge-estimated">Needs Review</span>`;
    let statusBadge = "";
    if (canEditRole() && p.status && p.status !== "active") {
        statusBadge = p.status === "archived"
            ? `<span class="badge badge-archived">Archived</span>`
            : `<span class="badge badge-ai">Draft</span>`;
    }
    return `${statusBadge}${verifiedBadge}`;
}

function renderGridView(products, container) {
    container.innerHTML = "";
    const editable = canEditRole();

    products.forEach(p => {
        const card = document.createElement("div");
        card.className = "product-card";

        const specs = p.specifications || {};
        const specChips = Object.keys(specs).slice(0, 3)
            .map(k => `<span class="spec-chip"><b>${escapeHtml(k)}:</b> ${escapeHtml(specs[k])}</span>`)
            .join("");

        const selectCheck = editable
            ? `<label class="card-select-check" title="Select for bulk action"><input type="checkbox" class="product-select-chk" data-product-id="${p.id}" ${window.CatalogApp.selectedIds.has(p.id) ? "checked" : ""}></label>`
            : "";

        const confBadge = (editable && p.confidence_score > 0)
            ? `<span class="spec-chip" title="AI Confidence Score">${Math.round(p.confidence_score * 100)}% AI</span>`
            : "";

        const editBtns = editable
            ? `<button type="button" class="btn btn-secondary btn-sm" data-item-action="edit" data-product-id="${p.id}">Edit</button>
               <button type="button" class="btn btn-danger btn-sm" data-item-action="delete" data-product-id="${p.id}" data-product-name="${escapeHtml(p.product_name)}">Delete</button>`
            : "";

        card.innerHTML = `
            ${selectCheck}
            <div class="card-image-box">
                ${pictureMarkup(p.image_path, p.product_name)}
            </div>
            <div class="card-body">
                <div class="card-top-meta">
                    <span class="card-brand">${escapeHtml(p.brand || "Unspecified")}</span>
                    <div style="display:flex;gap:0.25rem;flex-wrap:wrap;">${_statusAndVerificationBadges(p)}</div>
                </div>
                <h3 class="card-title" title="${escapeHtml(p.product_name)}">${escapeHtml(p.product_name)}</h3>
                <div style="display:flex;gap:0.35rem;flex-wrap:wrap;margin-bottom:0.45rem;">
                    <span class="spec-chip">${escapeHtml(p.category || "General")}</span>
                    ${p.model ? `<span class="spec-chip">Model: ${escapeHtml(p.model)}</span>` : ""}
                    ${confBadge}
                </div>
                <div class="card-price-row">
                    <span class="card-price">${escapeHtml(p.price || "Custom Quote")}</span>
                </div>
                <p class="card-desc">${escapeHtml(p.short_description || p.description || "")}</p>
                <div class="card-specs-preview">${specChips}</div>
                <div class="card-footer-actions">
                    <button type="button" class="btn btn-secondary btn-sm" data-item-action="view" data-product-id="${p.id}">View</button>
                    <button type="button" class="btn btn-success btn-sm" data-item-action="order" data-product-id="${p.id}">Order</button>
                    <a href="/export/pdf/${p.id}" class="btn btn-secondary btn-sm" download>PDF</a>
                    ${editBtns}
                </div>
            </div>
        `;
        container.appendChild(card);
    });
}

function renderTableView(products, container) {
    const editable = canEditRole();
    const tbody = products.map(p => {
        const selectTd = editable
            ? `<td><input type="checkbox" class="product-select-chk" data-product-id="${p.id}" ${window.CatalogApp.selectedIds.has(p.id) ? "checked" : ""}></td>`
            : "";
        const editBtns = editable
            ? `<button type="button" class="btn btn-secondary btn-sm" data-item-action="edit" data-product-id="${p.id}">Edit</button>
               <button type="button" class="btn btn-danger btn-sm" data-item-action="delete" data-product-id="${p.id}" data-product-name="${escapeHtml(p.product_name)}">Delete</button>`
            : "";
        return `
            <tr>
                ${selectTd}
                <td style="width:60px;">${pictureMarkup(p.image_path, p.product_name, "table-thumb")}</td>
                <td>
                    <div style="font-weight:700;">${escapeHtml(p.product_name)}</div>
                    <div style="font-size:0.78rem;color:#64748b;">SKU #${p.id}${p.model ? ` • ${escapeHtml(p.model)}` : ""}</div>
                </td>
                <td><b>${escapeHtml(p.brand || "—")}</b></td>
                <td><span class="spec-chip">${escapeHtml(p.category || "General")}</span></td>
                <td><span style="font-weight:700;color:#059669;">${escapeHtml(p.price || "—")}</span></td>
                <td><div style="display:flex;gap:0.25rem;flex-wrap:wrap;">${_statusAndVerificationBadges(p)}</div></td>
                <td>
                    <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
                        <button type="button" class="btn btn-secondary btn-sm" data-item-action="view" data-product-id="${p.id}">View</button>
                        <button type="button" class="btn btn-success btn-sm" data-item-action="order" data-product-id="${p.id}">Order</button>
                        <a href="/export/pdf/${p.id}" class="btn btn-secondary btn-sm" download>PDF</a>
                        ${editBtns}
                    </div>
                </td>
            </tr>
        `;
    }).join("");

    container.innerHTML = `
        <div class="table-card">
            <div class="table-responsive">
                <table class="custom-table">
                    <thead>
                        <tr>
                            ${editable ? "<th></th>" : ""}
                            <th>Image</th><th>Product Name</th><th>Brand</th>
                            <th>Category</th><th>Price</th><th>Verification</th><th>Actions</th>
                        </tr>
                    </thead>
                    <tbody>${tbody}</tbody>
                </table>
            </div>
        </div>
    `;
}

// ==============================================================================
// EXPORT BUILDER LINKS
// ==============================================================================

function updateExportBuilderLinks() {
    const tplSel = document.getElementById("exportTemplateSelect");
    const tpl = tplSel?.value || tplSel?.dataset?.defaultTemplate || "executive";
    const paper = document.getElementById("exportPaperSelect")?.value || "letter";
    const cat = document.getElementById("exportCategorySelect")?.value || "all";
    const brand = document.getElementById("exportBrandSelect")?.value || "all";
    const statusEl = document.getElementById("exportStatusSelect");
    const statusScope = statusEl ? statusEl.value : "active";
    const groupCat = document.getElementById("exportGroupCategoryCheck")?.checked ? "true" : "false";

    const selected = [...window.CatalogApp.selectedIds];
    const common = new URLSearchParams();
    if (selected.length > 0) {
        common.set("ids", selected.join(","));
    } else {
        if (cat !== "all") common.set("category", cat);
        if (brand !== "all") common.set("brand", brand);
        if (statusEl) common.set("status", statusScope);
    }

    const pdfParams = new URLSearchParams(common);
    pdfParams.set("template", tpl);
    pdfParams.set("paper", paper);
    pdfParams.set("group_by_category", groupCat);

    const qsCommon = common.toString() ? `?${common.toString()}` : "";
    const qsPdf = `?${pdfParams.toString()}`;

    const pdfBtn = document.getElementById("downloadFilteredPdfBtn");
    const xlsxBtn = document.getElementById("downloadFilteredXlsxBtn");
    const csvBtn = document.getElementById("downloadFilteredCsvBtn");
    const jsonBtn = document.getElementById("downloadFilteredJsonBtn");
    const scopeBadge = document.getElementById("exportBuilderScopeBadge");

    if (pdfBtn) pdfBtn.href = `/export/pdf${qsPdf}`;
    if (xlsxBtn) xlsxBtn.href = `/export/xlsx${qsCommon}`;
    if (csvBtn) csvBtn.href = `/export/csv${qsCommon}`;
    if (jsonBtn) jsonBtn.href = `/export/json${qsCommon}`;
    if (scopeBadge) {
        if (selected.length > 0) {
            scopeBadge.textContent = `${selected.length} Selected SKU(s)`;
        } else {
            const statusLabels = {
                active: "Active",
                all: "All Statuses",
                draft: "Drafts",
                archived: "Archived"
            };
            const stText = statusLabels[statusScope] || "Active";
            if (cat !== "all" || brand !== "all" || (statusEl && statusScope !== "active")) {
                scopeBadge.textContent = `Scope: ${stText} (${cat !== "all" ? cat : "All"} / ${brand !== "all" ? brand : "All"})`;
            } else {
                scopeBadge.textContent = "All Active SKUs";
            }
        }
    }
}

// ==============================================================================
// PRODUCT MODAL
// ==============================================================================

async function openProductModal(productId) {
    try {
        const res = await secureFetch(`/gw/catalog/item/${productId}`);
        if (!res.ok) throw new Error("Not found");
        const p = await res.json();
        window.CatalogApp.selectedCheckoutProduct = p;

        const modal = document.getElementById("productViewModal");
        const body = document.getElementById("productViewModalBody");
        const title = document.getElementById("productViewModalTitle");
        const pdfLink = document.getElementById("modalPdfDownloadLink");

        if (title) title.textContent = p.product_name;
        if (pdfLink) pdfLink.href = `/export/pdf/${p.id}`;

        const specRows = Object.entries(p.specifications || {}).map(([k, v]) => `
            <tr>
                <td style="padding:0.4rem 0.6rem;font-weight:600;border-bottom:1px solid #edf2f7;width:35%;">${escapeHtml(k)}</td>
                <td style="padding:0.4rem 0.6rem;border-bottom:1px solid #edf2f7;">${escapeHtml(v)}</td>
            </tr>
        `).join("");

        const features = (p.features || []).map(f => `<li style="margin-bottom:0.3rem;">${escapeHtml(f)}</li>`).join("");
        const usps = (p.selling_points || []).map(u => `<div style="font-size:0.88rem;color:#059669;margin-bottom:0.25rem;">✓ <b>${escapeHtml(u)}</b></div>`).join("");

        const ocrPanel = (canEditRole() && p.ocr_text)
            ? `<div class="ocr-evidence-box" style="margin-bottom:1rem;"><div class="ocr-box-title">OCR Ground Truth (${escapeHtml(p.ocr_source || "ocr")})</div><pre class="ocr-pre">${escapeHtml(p.ocr_text)}</pre></div>`
            : "";

        body.innerHTML = `
            <div style="border-radius:8px;overflow:hidden;border:1px solid #e2e8f0;margin-bottom:1rem;aspect-ratio:4/3;max-height:310px;margin-left:auto;margin-right:auto;background:#f8fafc;">
                ${pictureMarkup(p.image_path, p.product_name)}
            </div>
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:1rem;flex-wrap:wrap;gap:0.5rem;">
                <div style="display:flex;align-items:center;gap:0.4rem;flex-wrap:wrap;">
                    <span class="badge badge-category">${escapeHtml(p.category)}</span>
                    ${_statusAndVerificationBadges(p)}
                    <span style="font-size:0.85rem;color:#64748b;">Brand: <b>${escapeHtml(p.brand)}</b></span>
                    ${p.model ? `<span style="font-size:0.85rem;color:#64748b;">&bull; Model: <b>${escapeHtml(p.model)}</b></span>` : ""}
                </div>
                <div style="font-size:1.35rem;font-weight:800;color:#059669;">${escapeHtml(p.price || "Custom Quote")}</div>
            </div>
            ${p.short_description ? `<div style="background:#f8fafc;padding:0.75rem 1rem;border-left:3px solid #2563eb;border-radius:4px;font-style:italic;margin-bottom:1rem;">${escapeHtml(p.short_description)}</div>` : ""}
            ${p.description ? `<div style="font-size:0.92rem;line-height:1.6;margin-bottom:1.15rem;color:#334155;">${escapeHtml(p.description)}</div>` : ""}
            ${usps ? `<div style="margin-bottom:1.15rem;"><b>Selling Highlights:</b><div style="margin-top:0.4rem;">${usps}</div></div>` : ""}
            ${features ? `<div style="margin-bottom:1.15rem;"><b>Key Features:</b><ul style="padding-left:1.2rem;margin-top:0.4rem;font-size:0.9rem;">${features}</ul></div>` : ""}
            ${specRows ? `<div style="margin-bottom:1.15rem;"><b>Specifications:</b><table style="width:100%;border-collapse:collapse;margin-top:0.5rem;font-size:0.88rem;"><tbody>${specRows}</tbody></table></div>` : ""}
            ${ocrPanel}
            <div style="display:flex;justify-content:space-between;font-size:0.8rem;color:#64748b;border-top:1px solid #e2e8f0;padding-top:0.75rem;flex-wrap:wrap;gap:0.5rem;">
                <span>Dimensions: ${escapeHtml(p.dimensions || "N/A")}</span>
                <span>SKU #${p.id}${p.confidence_score > 0 ? ` &bull; Confidence: ${Math.round(p.confidence_score * 100)}%` : ""}</span>
            </div>
        `;
        if (modal) modal.classList.add("active");
    } catch (err) {
        showToast("Failed to load product details", "error");
    }
}

// ==============================================================================
// CHECKOUT & CONTACT
// ==============================================================================

async function populateCheckoutDropdown(forceRefresh = false) {
    const select = document.getElementById("checkoutProductSelect");
    if (!select) return;

    if (forceRefresh || !window.CatalogApp.summaryLoaded || !window.CatalogApp.products.length) {
        try {
            const res = await secureFetch("/gw/catalog/summary");
            if (res.ok) {
                window.CatalogApp.products = await res.json();
                window.CatalogApp.summaryLoaded = true;
            }
        } catch (err) {
            console.debug("Summary load skip:", err);
        }
    }

    select.innerHTML = "";
    const list = window.CatalogApp.products || [];
    if (!list.length) {
        const emptyOpt = document.createElement("option");
        emptyOpt.value = "";
        emptyOpt.textContent = "No catalog products available";
        select.appendChild(emptyOpt);
        updateCheckoutProductSummary();
        return;
    }

    list.forEach(p => {
        const opt = document.createElement("option");
        opt.value = p.id;
        opt.textContent = `${p.product_name} (${p.price || "Quote Only"})`;
        select.appendChild(opt);
    });

    if (window.CatalogApp.selectedCheckoutProduct) {
        const targetId = String(window.CatalogApp.selectedCheckoutProduct.id);
        if (list.some(p => String(p.id) === targetId)) {
            select.value = targetId;
        }
    }
    updateCheckoutProductSummary();
}

function updateCheckoutProductSummary() {
    const select = document.getElementById("checkoutProductSelect");
    const qtyInput = document.getElementById("checkoutQuantity");
    if (!select) return;

    const prodId = parseInt(select.value, 10);
    const prod = window.CatalogApp.products.find(p => p.id === prodId) || window.CatalogApp.products[0];
    const quoteBtn = document.getElementById("checkoutRequestQuoteBtn");
    const nameEl = document.getElementById("summaryProductName");
    const baseEl = document.getElementById("summaryBasePrice");
    const taxEl = document.getElementById("summaryTaxAmount");
    const totalEl = document.getElementById("summaryTotalAmount");
    const thumbBox = document.getElementById("checkoutProductThumbnailBox");

    if (!prod) {
        if (nameEl) nameEl.textContent = "—";
        if (baseEl) baseEl.textContent = "—";
        if (taxEl) taxEl.textContent = "—";
        if (totalEl) totalEl.textContent = "—";
        if (thumbBox) thumbBox.innerHTML = pictureMarkup("", "No Media");
        if (quoteBtn) quoteBtn.style.display = "none";
        return;
    }

    window.CatalogApp.selectedCheckoutProduct = prod;
    const qty = Math.max(1, Math.min(50, parseInt(qtyInput?.value || "1", 10) || 1));

    if (nameEl) nameEl.textContent = `${prod.product_name} (x${qty})`;
    if (thumbBox) thumbBox.innerHTML = pictureMarkup(prod.image_path, prod.product_name);

    const rawPrice = (prod.price || "").trim();
    const cleaned = rawPrice.replace(/\(.*?\)/g, "");
    const match = cleaned.match(/([0-9][0-9,]*(?:\.[0-9]+)?)/);
    const unitNum = match ? parseFloat(match[1].replace(/,/g, "")) : NaN;
    const sym = rawPrice.includes("$") ? "$" : (rawPrice.includes("€") ? "€" : "₹");

    if (isNaN(unitNum) || unitNum <= 0) {
        if (baseEl) baseEl.textContent = "Custom Quote";
        if (taxEl) taxEl.textContent = "—";
        if (totalEl) totalEl.textContent = "Request via Support";
        if (quoteBtn) quoteBtn.style.display = "block";
    } else {
        const subtotal = unitNum * qty;
        const tax = subtotal * 0.18;
        const total = subtotal + tax;
        if (baseEl) baseEl.textContent = `${sym}${subtotal.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        if (taxEl) taxEl.textContent = `${sym}${tax.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        if (totalEl) totalEl.textContent = `${sym}${total.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
        if (quoteBtn) quoteBtn.style.display = "none";
    }
}

async function handleCheckoutSubmit(e) {
    e.preventDefault();
    if (!window.CatalogApp.authenticated) {
        openAuthModal("login");
        showToast("Please sign in to place a verified commercial order", "warning");
        return;
    }

    const prod = window.CatalogApp.selectedCheckoutProduct;
    if (!prod) {
        showToast("Please select a product", "warning");
        return;
    }

    const payload = {
        product_id: prod.id,
        quantity: parseInt(document.getElementById("checkoutQuantity")?.value || "1", 10) || 1,
        customer_name: document.getElementById("checkoutCustomerName").value.trim(),
        customer_email: document.getElementById("checkoutCustomerEmail").value.trim(),
        billing_address: document.getElementById("checkoutAddress").value.trim(),
        payment_method: window.CatalogApp.selectedPaymentMethod,
        card_number: document.getElementById("checkoutCardNumber")?.value || "",
        card_expiry: document.getElementById("checkoutCardExpiry")?.value || "",
        card_cvv: document.getElementById("checkoutCardCvv")?.value || ""
    };

    const btn = document.getElementById("checkoutSubmitBtn");
    if (btn) { btn.disabled = true; btn.textContent = "Verifying with Server..."; }

    try {
        const res = await secureFetch("/gw/checkout", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (res.ok && data.success) {
            openOrderConfirmationModal(data);
            showToast(data.message, "success");
            loadUserOrders();
        } else {
            showToast(data.message || "Payment authorization declined", "error");
        }
    } catch (err) {
        showToast("Error communicating with checkout service", "error");
    } finally {
        ["checkoutCardNumber", "checkoutCardExpiry", "checkoutCardCvv"].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.value = "";
        });
        if (btn) { btn.disabled = false; btn.textContent = "🔒 Complete Verified Payment"; }
    }
}

function openOrderConfirmationModal(orderData) {
    const modal = document.getElementById("orderConfirmationModal");
    const body = document.getElementById("orderConfirmationModalBody");
    if (!modal || !body) return;
    body.innerHTML = `
        <div style="text-align:center;margin-bottom:1.25rem;">
            <div style="font-size:2rem;font-weight:900;color:#059669;">${escapeHtml(orderData.amount)}</div>
            <div style="font-size:0.85rem;color:#64748b;">Order Reference: <b>${escapeHtml(orderData.order_number)}</b></div>
        </div>
        <div style="background:#f8fafc;padding:1rem;border-radius:8px;border:1px solid #e2e8f0;font-size:0.88rem;line-height:1.7;">
            <div><b>Item:</b> ${escapeHtml(orderData.product_name)} &times; ${escapeHtml(orderData.quantity)}</div>
            <div><b>Unit Price:</b> ${escapeHtml(orderData.unit_price)} &bull; <b>Tax (18%):</b> ${escapeHtml(orderData.tax_amount)}</div>
            <div><b>Payment:</b> ${escapeHtml(orderData.payment_method)} ${escapeHtml(orderData.card_last4 || "")}</div>
            <div><b>Status:</b> <span class="badge badge-verified">Server Verified</span></div>
            <div><b>Date:</b> ${escapeHtml(orderData.created_at)}</div>
        </div>
    `;
    modal.classList.add("active");
}

async function loadUserOrders() {
    const box = document.getElementById("userOrdersHistoryBox");
    if (!box || !window.CatalogApp.authenticated) return;
    try {
        const res = await secureFetch("/gw/orders");
        if (!res.ok) return;
        const orders = await res.json();
        if (!orders.length) {
            box.innerHTML = `<p style="font-size:0.85rem;color:#64748b;">No orders recorded on this account yet.</p>`;
            return;
        }
        const rows = orders.slice(0, 10).map(o => `
            <tr style="border-bottom:1px solid #e2e8f0;">
                <td style="padding:0.5rem;"><b>${escapeHtml(o.order_number)}</b></td>
                <td style="padding:0.5rem;">${escapeHtml(o.product_name)} (${o.quantity || 1})</td>
                <td style="padding:0.5rem;font-weight:700;color:#059669;">${escapeHtml(o.amount)}</td>
                <td style="padding:0.5rem;">${escapeHtml(o.payment_method)} ${o.card_last4 ? `(${escapeHtml(o.card_last4)})` : ""}</td>
                <td style="padding:0.5rem;">${escapeHtml(o.created_at)}</td>
            </tr>
        `).join("");
        box.innerHTML = `
            <div class="table-responsive">
                <table class="custom-table" style="min-width:520px;">
                    <thead><tr><th>Order #</th><th>Product</th><th>Total</th><th>Method</th><th>Date</th></tr></thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        `;
    } catch (err) {
        console.debug("Orders load skip:", err);
    }
}

async function handleContactSubmit(e) {
    e.preventDefault();
    const payload = {
        name: document.getElementById("contactName").value.trim(),
        email: document.getElementById("contactEmail").value.trim(),
        company: document.getElementById("contactCompany").value.trim(),
        category: document.getElementById("contactCategory").value,
        subject: document.getElementById("contactSubject").value.trim(),
        message: document.getElementById("contactMessage").value.trim()
    };

    const btn = document.getElementById("contactSubmitBtn");
    if (btn) { btn.disabled = true; btn.textContent = "Sending..."; }

    try {
        const res = await secureFetch("/gw/contact", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (res.ok && data.success) {
            showToast(data.message, "success");
            document.getElementById("contactForm").reset();
        } else {
            showToast(data.message || "Failed to send inquiry", "error");
        }
    } catch (err) {
        showToast("Error submitting contact form", "error");
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = "✉️ Send Inquiry"; }
    }
}

// ==============================================================================
// TOAST & DEBOUNCE UTILITIES
// ==============================================================================

function showToast(message, type = "info") {
    const container = document.getElementById("toastContainer");
    if (!container) return;

    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    const icon = type === "success" ? "✓" : (type === "error" ? "✕" : (type === "warning" ? "⚠️" : "ℹ️"));

    toast.innerHTML = `<span style="font-weight:700;">${icon}</span><div class="toast-message">${escapeHtml(message)}</div>`;
    container.appendChild(toast);

    setTimeout(() => {
        toast.style.opacity = "0";
        toast.style.transform = "translateX(-100%)";
        toast.style.transition = "all 0.3s ease";
        setTimeout(() => toast.remove(), 300);
    }, 4500);
}

function debounce(fn, wait) {
    let timer;
    return function (...args) {
        clearTimeout(timer);
        timer = setTimeout(() => fn(...args), wait);
    };
}
