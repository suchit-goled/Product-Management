/**
 * Product Catalog - Role-Gated Administrator Console Module (Served ONLY to verified Admin sessions)
 * Privacy-safe operational telemetry, user governance, audit activity, and server-side snapshots.
 * Strictly zero API keys, zero raw credentials, zero PII, and zero DB downloads shipped to frontend.
 */

document.addEventListener("DOMContentLoaded", () => {
    bindAdminControls();
});

function bindAdminControls() {
    const createBackupBtn = document.getElementById("createBackupBtn");
    if (createBackupBtn) createBackupBtn.addEventListener("click", triggerCreateBackup);

    const refreshBtn = document.getElementById("refreshAdminPanelBtn");
    if (refreshBtn) {
        refreshBtn.addEventListener("click", () => {
            window.refreshAdminPanel();
            if (typeof window.showToast === "function") {
                window.showToast("Diagnostics & audit logs refreshed", "info");
            }
        });
    }

    document.addEventListener("change", (e) => {
        const sel = e.target.closest("[data-admin-user-role]");
        if (sel) {
            const uid = parseInt(sel.getAttribute("data-admin-user-role"), 10);
            updateAdminUserAccess(uid, { role: sel.value });
        }
    });

    document.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-admin-toggle-user]");
        if (btn) {
            const uid = parseInt(btn.getAttribute("data-admin-toggle-user"), 10);
            const nextState = btn.getAttribute("data-next-active") === "true";
            updateAdminUserAccess(uid, { is_active: nextState });
        }
    });
}

window.refreshAdminPanel = function () {
    loadAdminDiagnostics();
    loadBackupsList();
    loadAdminOutboxAndInquiries();
    loadAdminUsersAndActivity();
};

async function loadAdminDiagnostics() {
    const display = document.getElementById("aiEngineStatusDisplay");
    try {
        const res = await window.secureFetch("/gw/admin/diagnostics");
        if (!res.ok) return;
        const h = await res.json();
        if (display) {
            const geminiOk = Boolean(h.gemini?.configured);
            const groqOk = Boolean(h.groq?.configured);
            const cvOk = Boolean(h.ocr?.opencv_enabled);
            const visionOk = Boolean(h.ocr?.google_vision_configured);
            const badges = [
                geminiOk
                    ? `<span style="color:#059669;font-weight:600;">✓ Gemini AI: Server-Configured (${window.escapeHtml(h.gemini?.model || "")})</span>`
                    : `<span style="color:#d97706;font-weight:600;">⚠️ Gemini AI: Set GEMINI_API_KEY in server .env</span>`,
                groqOk
                    ? `<span style="color:#059669;font-weight:600;">✓ Groq AI: Server-Configured</span>`
                    : `<span style="color:#64748b;font-weight:500;">• Groq AI: Optional Fallback Unconfigured</span>`,
                cvOk
                    ? `<span style="color:#059669;font-weight:600;">✓ OpenCV Quality &amp; OCR Preprocessing: Active</span>`
                    : `<span style="color:#64748b;">• OpenCV: Fallback Mode</span>`,
                visionOk
                    ? `<span style="color:#059669;font-weight:600;">✓ Google Cloud Vision OCR: Server-Configured</span>`
                    : `<span style="color:#64748b;">• Google Cloud Vision OCR: Multimodal Vision OCR Active</span>`
            ];
            display.innerHTML = `<div style="display:flex;flex-direction:column;gap:0.25rem;">${badges.join("")}</div>`;
        }
        const queueBox = document.getElementById("adminQueueMetricsBox");
        if (queueBox && h.queue) {
            queueBox.innerHTML = `
                <span class="spec-chip"><b>DB:</b> ${window.escapeHtml(h.database?.mode)} (${window.escapeHtml(h.database?.size_formatted || "")})</span>
                <span class="spec-chip"><b>Cache:</b> Active (${Number(h.cache?.catalog_ttl_seconds) || 0}s TTL)</span>
                <span class="spec-chip"><b>Queue Pending:</b> ${Number(h.queue.pending) || 0}</span>
                <span class="spec-chip"><b>Emails Dispatched:</b> ${Number(h.queue.outbox_total) || 0}</span>
                <span class="spec-chip"><b>Snapshots:</b> ${Number(h.backups?.count) || 0}</span>
            `;
        }
    } catch (err) {
        console.debug("Diagnostics load error:", err);
    }
}

async function loadBackupsList() {
    const container = document.getElementById("backupsListContainer");
    if (!container) return;
    try {
        const res = await window.secureFetch("/gw/admin/backups");
        if (!res.ok) return;
        const backups = await res.json();
        if (!backups.length) {
            container.innerHTML = `<div style="padding:0.75rem;text-align:center;color:#64748b;font-size:0.85rem;">No snapshots created yet.</div>`;
            return;
        }
        const rows = backups.map(b => `
            <tr style="border-bottom:1px solid #e2e8f0;">
                <td style="padding:0.5rem 0.65rem;">
                    <b>Snapshot (${window.escapeHtml(b.created_at)})</b><br>
                    <span style="color:#64748b;">${window.escapeHtml(b.size_formatted)} &bull; ${Number(b.product_count) || 0} SKUs</span>
                </td>
                <td style="padding:0.5rem 0.65rem;text-align:right;white-space:nowrap;">
                    <span class="badge badge-verified">Server Stored</span>
                </td>
            </tr>
        `).join("");
        container.innerHTML = `<table style="width:100%;border-collapse:collapse;font-size:0.82rem;"><tbody>${rows}</tbody></table>`;
    } catch (err) {
        container.innerHTML = `<div style="padding:0.75rem;color:#dc2626;">Error loading backups</div>`;
    }
}

async function triggerCreateBackup() {
    try {
        const res = await window.secureFetch("/gw/admin/backups/create", { method: "POST" });
        const data = await res.json();
        if (res.ok && data.success) {
            window.showToast("Server-side ACID snapshot created!", "success");
            loadBackupsList();
            loadAdminDiagnostics();
        } else {
            window.showToast(data.message || "Backup failed", "error");
        }
    } catch (err) {
        window.showToast("Backup error", "error");
    }
}

async function loadAdminUsersAndActivity() {
    const usersEl = document.getElementById("adminUsersList");
    const actEl = document.getElementById("adminActivityList");
    try {
        const [uRes, aRes] = await Promise.all([
            window.secureFetch("/gw/admin/users"),
            window.secureFetch("/gw/admin/activity")
        ]);

        if (usersEl && uRes.ok) {
            const users = await uRes.json();
            usersEl.innerHTML = users.length
                ? users.map(u => `
                    <div style="display:flex;align-items:center;justify-content:space-between;gap:0.5rem;padding:0.45rem 0;border-bottom:1px solid #e2e8f0;font-size:0.82rem;flex-wrap:wrap;">
                        <div>
                            <b>${window.escapeHtml(u.username)}</b> <span style="color:#64748b;">(${window.escapeHtml(u.email_masked)})</span>
                        </div>
                        <div style="display:flex;align-items:center;gap:0.35rem;">
                            <select class="filter-select" style="padding:0.2rem 0.4rem;font-size:0.78rem;" data-admin-user-role="${u.id}">
                                <option value="viewer" ${u.role === "viewer" ? "selected" : ""}>viewer</option>
                                <option value="editor" ${u.role === "editor" ? "selected" : ""}>editor</option>
                                <option value="admin" ${u.role === "admin" ? "selected" : ""}>admin</option>
                            </select>
                            <button type="button" class="btn btn-secondary btn-sm" data-admin-toggle-user="${u.id}" data-next-active="${!u.is_active}">
                                ${u.is_active ? "Active" : "Suspended"}
                            </button>
                        </div>
                    </div>
                `).join("")
                : `<span class="muted-subtitle">No accounts registered.</span>`;
        }

        if (actEl && aRes.ok) {
            const logs = (await aRes.json()).slice(0, 12);
            actEl.innerHTML = logs.length
                ? logs.map(l => `<div style="padding:0.4rem 0;border-bottom:1px solid #e2e8f0;font-size:0.8rem;"><b>${window.escapeHtml(l.action)}</b> #${l.product_id} by ${window.escapeHtml(l.actor)} — ${window.escapeHtml(l.summary)} <span style="color:#64748b;">(${window.escapeHtml(l.created_at)})</span></div>`).join("")
                : `<span class="muted-subtitle">No catalog edits recorded yet.</span>`;
        }
    } catch (err) {
        console.debug("Admin users/activity load skip:", err);
    }
}

async function updateAdminUserAccess(userId, payload) {
    try {
        const res = await window.secureFetch(`/gw/admin/users/${userId}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        window.showToast(data.message || "Updated", res.ok && data.success ? "success" : "error");
        loadAdminUsersAndActivity();
    } catch (err) {
        window.showToast("Failed to update user permissions", "error");
    }
}

async function loadAdminOutboxAndInquiries() {
    const outboxEl = document.getElementById("adminOutboxList");
    const inqEl = document.getElementById("adminInquiriesList");

    try {
        const [outRes, inqRes] = await Promise.all([
            window.secureFetch("/gw/admin/outbox"),
            window.secureFetch("/gw/admin/inquiries")
        ]);

        if (outboxEl && outRes.ok) {
            const d = await outRes.json();
            const items = (d.outbox || []).slice(0, 8);
            outboxEl.innerHTML = items.length
                ? items.map(m => `<div style="padding:0.45rem 0;border-bottom:1px solid #e2e8f0;font-size:0.8rem;"><b>${window.escapeHtml(m.event_id)}</b> &bull; ${window.escapeHtml(m.created_at)} <span class="badge badge-verified">${window.escapeHtml(m.status)}</span></div>`).join("")
                : `<span style="font-size:0.82rem;color:#64748b;">No queued deliveries logged yet.</span>`;
        }

        if (inqEl && inqRes.ok) {
            const list = (await inqRes.json()).slice(0, 8);
            inqEl.innerHTML = list.length
                ? list.map(q => `<div style="padding:0.45rem 0;border-bottom:1px solid #e2e8f0;font-size:0.8rem;"><b>${window.escapeHtml(q.reference_code)}</b> &bull; ${window.escapeHtml(q.category)} <span class="badge badge-verified">${window.escapeHtml(q.status)}</span></div>`).join("")
                : `<span style="font-size:0.82rem;color:#64748b;">No customer inquiries yet.</span>`;
        }
    } catch (err) {
        console.debug("Admin outbox/inquiries load error:", err);
    }
}
