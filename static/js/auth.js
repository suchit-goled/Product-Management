/**
 * Authentication page handler: Sign In, Create Account, Forgot Password, Reset Password.
 */
document.addEventListener("DOMContentLoaded", () => {
    const alertBox = document.getElementById("authAlert");

    function showAlert(msg, kind = "error") {
        if (!alertBox) return;
        alertBox.className = `inline-alert ${kind}`;
        alertBox.textContent = msg;
        alertBox.style.display = "block";
    }

    const loginForm = document.getElementById("loginForm");
    if (loginForm) {
        loginForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const btn = document.getElementById("authSubmitBtn");
            if (btn) { btn.disabled = true; btn.textContent = "Signing in..."; }
            try {
                const res = await window.App.apiFetch("/api/auth/login", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        identifier: document.getElementById("loginIdentifier").value.trim(),
                        password: document.getElementById("loginPassword").value
                    })
                });
                const data = await res.json();
                if (!res.ok || !data.success) {
                    showAlert(data.message || "Sign in failed.", "error");
                    return;
                }
                window.App.setCsrfToken(data.csrf_token);
                window.location.href = data.redirect || "/";
            } catch {
                showAlert("Unable to reach server.", "error");
            } finally {
                if (btn) { btn.disabled = false; btn.textContent = "Sign in"; }
            }
        });
    }

    const registerForm = document.getElementById("registerForm");
    if (registerForm) {
        registerForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const btn = document.getElementById("authSubmitBtn");
            if (btn) { btn.disabled = true; btn.textContent = "Creating account..."; }
            try {
                const res = await window.App.apiFetch("/api/auth/register", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        username: document.getElementById("regUsername").value.trim(),
                        email: document.getElementById("regEmail").value.trim(),
                        password: document.getElementById("regPassword").value
                    })
                });
                const data = await res.json();
                if (!res.ok || !data.success) {
                    showAlert(data.message || "Registration failed.", "error");
                    return;
                }
                window.App.setCsrfToken(data.csrf_token);
                window.location.href = data.redirect || "/";
            } catch {
                showAlert("Unable to reach server.", "error");
            } finally {
                if (btn) { btn.disabled = false; btn.textContent = "Create account"; }
            }
        });
    }

    const forgotForm = document.getElementById("forgotForm");
    if (forgotForm) {
        forgotForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const btn = document.getElementById("authSubmitBtn");
            if (btn) { btn.disabled = true; btn.textContent = "Generating..."; }
            try {
                const res = await window.App.apiFetch("/api/auth/forgot-password", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ email: document.getElementById("forgotEmail").value.trim() })
                });
                const data = await res.json();
                if (!res.ok || !data.success) {
                    showAlert(data.message || "Request failed.", "error");
                    return;
                }
                showAlert(data.message, "success");
                if (data.reset_url) {
                    const box = document.getElementById("resetLinkContainer");
                    if (box) {
                        box.style.display = "block";
                        box.innerHTML = `<a class="btn btn-secondary" style="width:100%;" href="${window.App.escapeHtml(data.reset_url)}">Continue to Reset Password</a>`;
                    }
                }
            } catch {
                showAlert("Unable to reach server.", "error");
            } finally {
                if (btn) { btn.disabled = false; btn.textContent = "Send reset link"; }
            }
        });
    }

    const resetForm = document.getElementById("resetForm");
    if (resetForm) {
        resetForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const btn = document.getElementById("authSubmitBtn");
            if (btn) { btn.disabled = true; btn.textContent = "Updating..."; }
            try {
                const res = await window.App.apiFetch("/api/auth/reset-password", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        email: document.getElementById("resetEmail").value.trim(),
                        token: document.getElementById("resetToken").value.trim(),
                        new_password: document.getElementById("resetNewPassword").value
                    })
                });
                const data = await res.json();
                if (!res.ok || !data.success) {
                    showAlert(data.message || "Reset failed.", "error");
                    return;
                }
                showAlert(data.message, "success");
                setTimeout(() => { window.location.href = "/login"; }, 1200);
            } catch {
                showAlert("Unable to reach server.", "error");
            } finally {
                if (btn) { btn.disabled = false; btn.textContent = "Reset password"; }
            }
        });
    }
});
