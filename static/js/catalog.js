/**
 * My Catalog controller: Grid/List views, Search, Category/Status filters, Sort, Pagination,
 * Multi-select Export, View Modal, Duplicate, Regenerate/Edit, and Delete.
 */
document.addEventListener("DOMContentLoaded", () => {
    const gridEl = document.getElementById("catalogGrid");
    if (!gridEl) return;

    const state = {
        view: "grid",
        page: 1,
        perPage: 12,
        totalPages: 1,
        selectedIds: new Set(),
        exportTargetIds: null,
    };

    const searchInput = document.getElementById("catalogSearch");
    const catSelect = document.getElementById("catalogCategoryFilter");
    const statusSelect = document.getElementById("catalogStatusFilter");
    const sortSelect = document.getElementById("catalogSortSelect");
    const gridBtn = document.getElementById("gridViewBtn");
    const listBtn = document.getElementById("listViewBtn");

    async function loadCategories() {
        try {
            const res = await window.App.apiFetch("/api/products/categories");
            const data = await res.json();
            if (res.ok && data.success && catSelect) {
                const curr = catSelect.value;
                catSelect.innerHTML = `<option value="all">All categories</option>`;
                (data.categories || []).forEach(c => {
                    const opt = document.createElement("option");
                    opt.value = c;
                    opt.textContent = c;
                    if (c === curr) opt.selected = true;
                    catSelect.appendChild(opt);
                });
            }
        } catch {}
    }

    async function loadProducts() {
        const params = new URLSearchParams({
            page: String(state.page),
            per_page: String(state.perPage),
            sort: sortSelect?.value || "newest",
        });
        if (searchInput?.value.trim()) params.set("search", searchInput.value.trim());
        if (catSelect?.value && catSelect.value !== "all") params.set("category", catSelect.value);
        if (statusSelect?.value && statusSelect.value !== "all") params.set("status", statusSelect.value);

        try {
            const res = await window.App.apiFetch(`/api/products?${params.toString()}`);
            const data = await res.json();
            if (!res.ok || !data.success) throw new Error("Load failed");
            state.totalPages = data.total_pages || 1;
            renderProducts(data.items || [], data.total || 0);
        } catch {
            window.App.showToast("Failed to load catalog", "error");
        }
    }

    function renderProducts(items, total) {
        const listEl = document.getElementById("catalogList");
        const emptyEl = document.getElementById("catalogEmpty");
        const pagEl = document.getElementById("catalogPagination");

        if (!items.length) {
            gridEl.style.display = "none";
            listEl.style.display = "none";
            emptyEl.style.display = "block";
            pagEl.style.display = "none";
            return;
        }

        emptyEl.style.display = "none";
        if (state.view === "grid") {
            listEl.style.display = "none";
            gridEl.style.display = "grid";
            gridEl.innerHTML = items.map(p => `
                <article class="surface product-card">
                    <div class="product-card-media">
                        <input type="checkbox" class="card-checkbox item-chk" data-id="${p.id}" ${state.selectedIds.has(p.id) ? "checked" : ""} aria-label="Select ${window.App.escapeHtml(p.product_name)}">
                        ${p.image_path ? `<img src="${window.App.escapeHtml(p.image_path)}" loading="lazy" alt="${window.App.escapeHtml(p.product_name)}">` : `<div style="height:100%;display:flex;align-items:center;justify-content:center;color:var(--text-tertiary);font-size:12px;">No image</div>`}
                    </div>
                    <div class="product-card-body">
                        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
                            <span class="product-card-meta">${window.App.escapeHtml(p.category || "General")}</span>
                            <span class="status-badge ${window.App.escapeHtml(p.status)}">${window.App.escapeHtml(p.status)}</span>
                        </div>
                        <h3 class="product-card-title">${window.App.escapeHtml(p.product_name)}</h3>
                        <div class="product-card-meta">Updated ${window.App.escapeHtml((p.updated_at || p.created_at || "").slice(0, 10))}</div>
                        <div class="product-card-actions">
                            <button type="button" class="btn btn-secondary btn-sm" data-act="view" data-id="${p.id}">View</button>
                            <a href="/?product_id=${p.id}" class="btn btn-secondary btn-sm">Edit</a>
                            <button type="button" class="btn btn-ghost btn-sm" data-act="duplicate" data-id="${p.id}">Duplicate</button>
                            <button type="button" class="btn btn-ghost btn-sm" data-act="export" data-id="${p.id}">Export</button>
                            <button type="button" class="btn btn-danger btn-sm" data-act="delete" data-id="${p.id}">Delete</button>
                        </div>
                    </div>
                </article>
            `).join("");
        } else {
            gridEl.style.display = "none";
            listEl.style.display = "block";
            listEl.innerHTML = `
                <table class="data-table">
                    <thead>
                        <tr>
                            <th></th>
                            <th>Product</th>
                            <th>Category</th>
                            <th>Status</th>
                            <th>Created</th>
                            <th>Updated</th>
                            <th>Actions</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${items.map(p => `
                            <tr>
                                <td><input type="checkbox" class="item-chk" data-id="${p.id}" ${state.selectedIds.has(p.id) ? "checked" : ""}></td>
                                <td>
                                    <div style="display:flex;align-items:center;gap:10px;">
                                        ${p.image_path ? `<img src="${window.App.escapeHtml(p.image_path)}" class="thumb-sm" loading="lazy" alt="">` : `<div class="thumb-sm"></div>`}
                                        <span style="font-weight:500;">${window.App.escapeHtml(p.product_name)}</span>
                                    </div>
                                </td>
                                <td>${window.App.escapeHtml(p.category || "General")}</td>
                                <td><span class="status-badge ${window.App.escapeHtml(p.status)}">${window.App.escapeHtml(p.status)}</span></td>
                                <td>${window.App.escapeHtml((p.created_at || "").slice(0, 10))}</td>
                                <td>${window.App.escapeHtml((p.updated_at || p.created_at || "").slice(0, 10))}</td>
                                <td>
                                    <div style="display:flex;gap:6px;">
                                        <button type="button" class="btn btn-secondary btn-sm" data-act="view" data-id="${p.id}">View</button>
                                        <a href="/?product_id=${p.id}" class="btn btn-secondary btn-sm">Edit</a>
                                        <button type="button" class="btn btn-ghost btn-sm" data-act="duplicate" data-id="${p.id}">Duplicate</button>
                                        <button type="button" class="btn btn-ghost btn-sm" data-act="export" data-id="${p.id}">Export</button>
                                        <button type="button" class="btn btn-danger btn-sm" data-act="delete" data-id="${p.id}">Delete</button>
                                    </div>
                                </td>
                            </tr>
                        `).join("")}
                    </tbody>
                </table>
            `;
        }

        pagEl.style.display = "flex";
        document.getElementById("paginationInfo").textContent = `Page ${state.page} of ${state.totalPages} (${total} products)`;
        const ctrl = document.getElementById("paginationControls");
        ctrl.innerHTML = `
            <button type="button" class="btn btn-secondary btn-sm" id="prevPageBtn" ${state.page <= 1 ? "disabled" : ""}>Previous</button>
            <button type="button" class="btn btn-secondary btn-sm" id="nextPageBtn" ${state.page >= state.totalPages ? "disabled" : ""}>Next</button>
        `;
        document.getElementById("prevPageBtn")?.addEventListener("click", () => { state.page--; loadProducts(); });
        document.getElementById("nextPageBtn")?.addEventListener("click", () => { state.page++; loadProducts(); });
    }

    function syncSelectionUI() {
        const bulkBtn = document.getElementById("bulkExportBtn");
        const cntEl = document.getElementById("selectedCountLabel");
        const count = state.selectedIds.size;
        if (bulkBtn) bulkBtn.style.display = count > 0 ? "inline-flex" : "none";
        if (cntEl) cntEl.textContent = String(count);
    }

    document.addEventListener("change", (e) => {
        const chk = e.target.closest(".item-chk");
        if (!chk) return;
        const pid = parseInt(chk.getAttribute("data-id"), 10);
        if (chk.checked) state.selectedIds.add(pid);
        else state.selectedIds.delete(pid);
        syncSelectionUI();
    });

    document.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-act]");
        if (!btn) return;
        const act = btn.getAttribute("data-act");
        const pid = parseInt(btn.getAttribute("data-id"), 10);

        if (act === "view") {
            const res = await window.App.apiFetch(`/api/products/${pid}`);
            const data = await res.json();
            if (res.ok && data.success) {
                const p = data.product;
                document.getElementById("viewModalTitle").textContent = p.product_name;
                document.getElementById("viewModalEditLink").href = `/?product_id=${p.id}`;
                document.getElementById("viewModalExportBtn").onclick = () => {
                    window.App.closeModal("viewProductModal");
                    state.exportTargetIds = [p.id];
                    window.App.openModal("catalogExportModal");
                };
                document.getElementById("viewModalBody").innerHTML = `
                    ${p.image_path ? `<div style="margin-bottom:16px;text-align:center;background:var(--bg-secondary);padding:12px;border-radius:8px;"><img src="${window.App.escapeHtml(p.image_path)}" style="max-height:220px;object-fit:contain;" alt=""></div>` : ""}
                    <div style="font-size:13px;color:var(--text-secondary);margin-bottom:8px;">${window.App.escapeHtml(p.category || "General")} &bull; Brand: ${window.App.escapeHtml(p.brand || "Unspecified")}</div>
                    ${p.short_description ? `<p style="font-weight:500;margin-bottom:10px;">${window.App.escapeHtml(p.short_description)}</p>` : ""}
                    ${p.description ? `<p style="font-size:13.5px;color:var(--text-secondary);white-space:pre-line;margin-bottom:12px;">${window.App.escapeHtml(p.description)}</p>` : ""}
                    ${(p.features || []).length ? `<div style="font-weight:600;margin-bottom:6px;">Key Features</div><ul style="padding-left:18px;font-size:13px;margin-bottom:12px;">${p.features.map(f => `<li>${window.App.escapeHtml(f)}</li>`).join("")}</ul>` : ""}
                `;
                window.App.openModal("viewProductModal");
            }
        } else if (act === "duplicate") {
            const res = await window.App.apiFetch(`/api/products/${pid}/duplicate`, { method: "POST" });
            if (res.ok) {
                window.App.showToast("Product duplicated as draft", "success");
                loadProducts();
            }
        } else if (act === "export") {
            state.exportTargetIds = [pid];
            window.App.openModal("catalogExportModal");
        } else if (act === "delete") {
            const card = btn.closest(".product-card, tr");
            const res = await window.App.apiFetch(`/api/products/${pid}`, { method: "DELETE" });
            if (res.ok) {
                if (card) {
                    card.style.opacity = "0";
                    card.style.transition = "opacity 180ms ease";
                    setTimeout(() => loadProducts(), 180);
                } else {
                    loadProducts();
                }
                state.selectedIds.delete(pid);
                syncSelectionUI();
                window.App.showToast("Product deleted", "success");
            }
        }
    });

    document.getElementById("bulkExportBtn")?.addEventListener("click", () => {
        state.exportTargetIds = [...state.selectedIds];
        window.App.openModal("catalogExportModal");
    });

    document.getElementById("confirmCatExportBtn")?.addEventListener("click", () => {
        const fmt = document.getElementById("catExportFormat").value;
        const fields = [...document.querySelectorAll(".cat-export-field:checked")].map(c => c.value);
        const ids = state.exportTargetIds || [];
        const qs = new URLSearchParams();
        if (ids.length) qs.set("ids", ids.join(","));
        if (fields.length) qs.set("fields", fields.join(","));
        if (fmt === "pdf" && ids.length === 1) {
            window.location.href = `/api/export/pdf/${ids[0]}?${qs.toString()}`;
        } else {
            window.location.href = `/api/export/${fmt}?${qs.toString()}`;
        }
        window.App.closeModal("catalogExportModal");
    });

    searchInput?.addEventListener("input", window.App.debounce(() => { state.page = 1; loadProducts(); }, 260));
    catSelect?.addEventListener("change", () => { state.page = 1; loadProducts(); });
    statusSelect?.addEventListener("change", () => { state.page = 1; loadProducts(); });
    sortSelect?.addEventListener("change", () => { state.page = 1; loadProducts(); });
    gridBtn?.addEventListener("click", () => {
        state.view = "grid";
        gridBtn.className = "btn btn-secondary btn-sm";
        listBtn.className = "btn btn-ghost btn-sm";
        loadProducts();
    });
    listBtn?.addEventListener("click", () => {
        state.view = "list";
        listBtn.className = "btn btn-secondary btn-sm";
        gridBtn.className = "btn btn-ghost btn-sm";
        loadProducts();
    });

    loadCategories();
    loadProducts();
});
