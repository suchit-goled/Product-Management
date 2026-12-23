/**
 * Shared client utilities: CSRF-protected fetch, HTML escaping, toasts, modals, and mobile nav.
 */
(function () {
    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute("content") || "" : "";
    }

    function setCsrfToken(token) {
        if (!token) return;
        const meta = document.querySelector('meta[name="csrf-token"]');
        if (meta) meta.setAttribute("content", token);
    }

    async function apiFetch(url, options = {}) {
        const opts = {
            credentials: "same-origin",
            ...options,
            headers: { ...(options.headers || {}) }
        };
        const method = (opts.method || "GET").toUpperCase();
        if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
            opts.headers["X-CSRF-Token"] = getCsrfToken();
        }
        const res = await fetch(url, opts);
        if (res.status === 401 && !window.location.pathname.startsWith("/login")) {
            window.location.href = "/login";
        }
        return res;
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

    function showToast(message, type = "info") {
        const stack = document.getElementById("toastStack");
        if (!stack) return;
        const el = document.createElement("div");
        el.className = `toast-item ${type}`;
        el.textContent = message;
        stack.appendChild(el);
        setTimeout(() => {
            el.style.opacity = "0";
            el.style.transition = "opacity 180ms ease";
            setTimeout(() => el.remove(), 200);
        }, 3500);
    }

    function debounce(fn, wait = 250) {
        let timer = null;
        return (...args) => {
            clearTimeout(timer);
            timer = setTimeout(() => fn(...args), wait);
        };
    }

    function openModal(id) {
        const m = document.getElementById(id);
        if (m) m.classList.add("open");
    }

    function closeModal(id) {
        const m = document.getElementById(id);
        if (m) m.classList.remove("open");
    }

    document.addEventListener("DOMContentLoaded", () => {
        const menuBtn = document.getElementById("mobileMenuBtn");
        const drawer = document.getElementById("mobileDrawer");
        if (menuBtn && drawer) {
            menuBtn.addEventListener("click", () => drawer.classList.toggle("open"));
        }

        document.querySelectorAll("[data-close-modal]").forEach(btn => {
            btn.addEventListener("click", () => closeModal(btn.getAttribute("data-close-modal")));
        });

        document.querySelectorAll(".modal-backdrop").forEach(backdrop => {
            backdrop.addEventListener("click", (e) => {
                if (e.target === backdrop) backdrop.classList.remove("open");
            });
        });

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") {
                document.querySelectorAll(".modal-backdrop.open").forEach(m => m.classList.remove("open"));
                if (drawer) drawer.classList.remove("open");
            }
        });

        document.querySelectorAll('[data-action="logout"]').forEach(btn => {
            btn.addEventListener("click", async () => {
                try {
                    await apiFetch("/api/auth/logout", { method: "POST" });
                    window.location.href = "/login";
                } catch {
                    showToast("Sign out failed", "error");
                }
            });
        });
    });

    window.App = {
        getCsrfToken,
        setCsrfToken,
        apiFetch,
        escapeHtml,
        showToast,
        debounce,
        openModal,
        closeModal,
    };
})();
