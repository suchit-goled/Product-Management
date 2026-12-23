/**
 * Administrator Console: Overview + Chart, User Management, Product Catalogs,
 * AI Generation Logs, and System Settings.
 */
document.addEventListener("DOMContentLoaded", () => {
    const tabBtns = document.querySelectorAll("[data-admin-tab]");
    if (!tabBtns.length) return;

    let chartDays = 7;

    tabBtns.forEach(btn => {
        btn.addEventListener("click", () => {
            const target = btn.getAttribute("data-admin-tab");
            tabBtns.forEach(b => b.classList.toggle("active", b === btn));
            document.querySelectorAll(".admin-pane").forEach(p => {
                p.style.display = p.id === `adminTab-${target}` ? "block" : "none";
            });
            if (target === "overview") loadOverview();
            else if (target === "users") loadUsers();
            else if (target === "products") loadAdminProducts();
            else if (target === "logs") loadLogs();
            else if (target === "settings") loadSettings();
        });
    });

    async function loadOverview(customRange = null) {
        const qs = new URLSearchParams();
        if (customRange?.start && customRange?.end) {
            qs.set("start", customRange.start);
            qs.set("end", customRange.end);
        } else {
            qs.set("days", String(chartDays));
        }
        const res = await window.App.apiFetch(`/api/admin/overview?${qs.toString()}`);
        const data = await res.json();
        if (!res.ok || !data.success) return;
        const s = data.stats || {};
        document.getElementById("kpiTotalUsers").textContent = s.total_users ?? 0;
        document.getElementById("kpiTotalProducts").textContent = s.total_products ?? 0;
        document.getElementById("kpiSuccessGens").textContent = s.successful_generations ?? 0;
        document.getElementById("kpiFailedGens").textContent = s.failed_generations ?? 0;
        document.getElementById("kpiTodayGens").textContent = s.generations_today ?? 0;
        document.getElementById("kpiTotalTokens").textContent = (s.total_tokens ?? 0).toLocaleString();
        renderChart(data.chart || []);
    }

    function renderChart(series) {
        const barsEl = document.getElementById("activityChartBars");
        const labelsEl = document.getElementById("activityChartLabels");
        if (!barsEl || !labelsEl) return;
        const maxVal = Math.max(1, ...series.map(d => d.success + d.failed));
        barsEl.innerHTML = series.map(d => {
            const sh = Math.round((d.success / maxVal) * 140);
            const fh = Math.round((d.failed / maxVal) * 140);
            return `
                <div class="chart-col" title="${window.App.escapeHtml(d.date)}: ${d.success} ok, ${d.failed} failed">
                    ${fh > 0 ? `<div class="chart-bar-fail" style="height:${fh}px;"></div>` : ""}
                    <div class="chart-bar-success" style="height:${Math.max(sh, d.success ? 4 : 2)}px;opacity:${d.success ? 1 : 0.15};"></div>
                </div>
            `;
        }).join("");
        const first = series[0]?.date || "";
        const last = series[series.length - 1]?.date || "";
        labelsEl.innerHTML = `<span>${window.App.escapeHtml(first)}</span><span>${window.App.escapeHtml(last)}</span>`;
    }

    document.querySelectorAll("[data-chart-days]").forEach(btn => {
        btn.addEventListener("click", () => {
            chartDays = parseInt(btn.getAttribute("data-chart-days"), 10) || 7;
            document.querySelectorAll("[data-chart-days]").forEach(b => {
                b.className = b === btn ? "btn btn-secondary btn-sm" : "btn btn-ghost btn-sm";
            });
            loadOverview();
        });
    });

    document.getElementById("applyChartRangeBtn")?.addEventListener("click", () => {
        const start = document.getElementById("chartStartDate")?.value;
        const end = document.getElementById("chartEndDate")?.value;
        if (start && end) loadOverview({ start, end });
    });

    async function loadUsers() {
        const q = document.getElementById("adminUserSearch")?.value.trim() || "";
        const res = await window.App.apiFetch(`/api/admin/users?search=${encodeURIComponent(q)}`);
        const data = await res.json();
        const tbody = document.getElementById("adminUsersBody");
        if (!res.ok || !tbody) return;
        tbody.innerHTML = (data.users || []).map(u => `
            <tr>
                <td>
                    <div style="font-weight:500;">${window.App.escapeHtml(u.username)}</div>
                    <div style="font-size:12px;color:var(--text-secondary);">${window.App.escapeHtml(u.email)}</div>
                </td>
                <td>
                    <select class="select admin-user-role" data-uid="${u.id}" style="width:auto;padding:4px 8px;">
                        <option value="user" ${u.role === "user" ? "selected" : ""}>user</option>
                        <option value="admin" ${u.role === "admin" ? "selected" : ""}>admin</option>
                    </select>
                </td>
                <td>${u.generations_used}</td>
                <td><input type="number" class="input admin-user-limit" data-uid="${u.id}" value="${u.generation_limit}" style="width:90px;padding:4px 8px;"></td>
                <td>${u.product_count}</td>
                <td><span class="status-badge ${u.is_active ? "completed" : "failed"}">${u.is_active ? "Active" : "Inactive"}</span></td>
                <td>
                    <button type="button" class="btn btn-secondary btn-sm admin-toggle-user" data-uid="${u.id}" data-next="${!u.is_active}">${u.is_active ? "Deactivate" : "Activate"}</button>
                </td>
            </tr>
        `).join("");
    }

    document.getElementById("adminUserSearch")?.addEventListener("input", window.App.debounce(loadUsers, 250));

    document.addEventListener("change", async (e) => {
        const roleSel = e.target.closest(".admin-user-role");
        if (roleSel) {
            const uid = roleSel.getAttribute("data-uid");
            const res = await window.App.apiFetch(`/api/admin/users/${uid}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ role: roleSel.value })
            });
            const data = await res.json();
            window.App.showToast(data.message || "Updated", res.ok ? "success" : "error");
            loadUsers();
            return;
        }
        const limInp = e.target.closest(".admin-user-limit");
        if (limInp) {
            const uid = limInp.getAttribute("data-uid");
            const res = await window.App.apiFetch(`/api/admin/users/${uid}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ generation_limit: parseInt(limInp.value, 10) })
            });
            const data = await res.json();
            window.App.showToast(data.message || "Updated", res.ok ? "success" : "error");
        }
    });

    document.addEventListener("click", async (e) => {
        const toggleBtn = e.target.closest(".admin-toggle-user");
        if (toggleBtn) {
            const uid = toggleBtn.getAttribute("data-uid");
            const next = toggleBtn.getAttribute("data-next") === "true";
            const res = await window.App.apiFetch(`/api/admin/users/${uid}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ is_active: next })
            });
            const data = await res.json();
            window.App.showToast(data.message || "Updated", res.ok ? "success" : "error");
            loadUsers();
            return;
        }
        const delProd = e.target.closest(".admin-del-prod");
        if (delProd) {
            const pid = delProd.getAttribute("data-pid");
            const res = await window.App.apiFetch(`/api/admin/products/${pid}`, { method: "DELETE" });
            if (res.ok) {
                window.App.showToast("Product removed", "success");
                loadAdminProducts();
            }
        }
    });

    async function loadAdminProducts() {
        const params = new URLSearchParams();
        const q = document.getElementById("adminProdSearch")?.value.trim();
        const cat = document.getElementById("adminProdCategory")?.value;
        const st = document.getElementById("adminProdStatus")?.value;
        if (q) params.set("search", q);
        if (cat && cat !== "all") params.set("category", cat);
        if (st && st !== "all") params.set("status", st);

        const res = await window.App.apiFetch(`/api/admin/products?${params.toString()}`);
        const data = await res.json();
        const catSel = document.getElementById("adminProdCategory");
        if (catSel && catSel.options.length <= 1) {
            (data.categories || []).forEach(c => {
                const o = document.createElement("option");
                o.value = c;
                o.textContent = c;
                catSel.appendChild(o);
            });
        }
        const tbody = document.getElementById("adminProductsBody");
        if (!tbody) return;
        tbody.innerHTML = (data.items || []).map(p => `
            <tr>
                <td>
                    <div style="display:flex;align-items:center;gap:10px;">
                        ${p.image_path ? `<img src="${window.App.escapeHtml(p.image_path)}" class="thumb-sm" alt="">` : `<div class="thumb-sm"></div>`}
                        <div>
                            <div style="font-weight:500;">${window.App.escapeHtml(p.product_name)}</div>
                            <div style="font-size:12px;color:var(--text-secondary);">ID #${p.id}</div>
                        </div>
                    </div>
                </td>
                <td>${window.App.escapeHtml(p.owner_username || "user")}</td>
                <td>${window.App.escapeHtml(p.category || "General")}</td>
                <td><span class="status-badge ${window.App.escapeHtml(p.status)}">${window.App.escapeHtml(p.status)}</span></td>
                <td>${window.App.escapeHtml((p.updated_at || p.created_at || "").slice(0, 10))}</td>
                <td>
                    <div style="display:flex;gap:6px;">
                        <a href="/?product_id=${p.id}" class="btn btn-secondary btn-sm">Open</a>
                        <button type="button" class="btn btn-danger btn-sm admin-del-prod" data-pid="${p.id}">Delete</button>
                    </div>
                </td>
            </tr>
        `).join("");
    }

    document.getElementById("adminProdSearch")?.addEventListener("input", window.App.debounce(loadAdminProducts, 250));
    document.getElementById("adminProdCategory")?.addEventListener("change", loadAdminProducts);
    document.getElementById("adminProdStatus")?.addEventListener("change", loadAdminProducts);

    async function loadLogs() {
        const st = document.getElementById("adminLogsStatus")?.value || "all";
        const res = await window.App.apiFetch(`/api/admin/logs?status=${encodeURIComponent(st)}`);
        const data = await res.json();
        const tbody = document.getElementById("adminLogsBody");
        if (!tbody) return;
        const rows = data.items || [];
        tbody.innerHTML = rows.length ? rows.map(l => `
            <tr>
                <td>${window.App.escapeHtml(l.created_at)}</td>
                <td>${window.App.escapeHtml(l.username || `user:${l.user_id}`)}</td>
                <td><span class="status-badge ${window.App.escapeHtml(l.status)}">${window.App.escapeHtml(l.status)}</span></td>
                <td>${window.App.escapeHtml(l.ai_model || "—")}</td>
                <td>${Number(l.duration_ms || 0)} ms</td>
                <td>${Number(l.total_tokens || 0)}</td>
                <td style="max-width:240px;color:var(--text-secondary);">${window.App.escapeHtml(l.error_message || "Completed")}</td>
            </tr>
        `).join("") : `<tr><td colspan="7" style="text-align:center;color:var(--text-secondary);">No generation logs recorded yet.</td></tr>`;
    }

    document.getElementById("adminLogsStatus")?.addEventListener("change", loadLogs);

    async function loadSettings() {
        const res = await window.App.apiFetch("/api/admin/settings");
        const data = await res.json();
        if (!res.ok || !data.success) return;
        const s = data.settings || {};
        const modelSel = document.getElementById("setDefaultModel");
        if (modelSel) {
            modelSel.innerHTML = (data.allowed_models || []).map(m => `<option value="${window.App.escapeHtml(m)}">${window.App.escapeHtml(m)}</option>`).join("");
            modelSel.value = s.default_model || "";
        }
        document.getElementById("setAppName").value = s.app_name || "Catalog Studio";
        document.getElementById("setSupportedFormats").value = s.supported_formats || "PNG, JPG, JPEG, WEBP";
        document.getElementById("setMaxUploadMb").value = s.max_upload_mb || "16";
        document.getElementById("setDefaultLimit").value = s.default_user_limit || "100";
        document.getElementById("setDefaultTone").value = s.default_tone || "Editorial & Factual";
    }

    document.getElementById("adminSettingsForm")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const res = await window.App.apiFetch("/api/admin/settings", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                app_name: document.getElementById("setAppName").value.trim(),
                default_model: document.getElementById("setDefaultModel").value,
                supported_formats: document.getElementById("setSupportedFormats").value.trim(),
                max_upload_mb: document.getElementById("setMaxUploadMb").value,
                default_user_limit: document.getElementById("setDefaultLimit").value,
                default_tone: document.getElementById("setDefaultTone").value.trim(),
            })
        });
        const data = await res.json();
        window.App.showToast(data.message || "Settings saved", res.ok ? "success" : "error");
    });

    loadOverview();
});
