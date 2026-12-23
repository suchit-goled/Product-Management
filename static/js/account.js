/**
 * Account Settings handler: change password.
 */
document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("changePasswordForm");
    const alertBox = document.getElementById("accountAlert");
    if (!form) return;

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
            const res = await window.App.apiFetch("/api/auth/change-password", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    current_password: document.getElementById("currentPassword").value,
                    new_password: document.getElementById("newPassword").value
                })
            });
            const data = await res.json();
            if (alertBox) {
                alertBox.className = `inline-alert ${res.ok && data.success ? "success" : "error"}`;
                alertBox.textContent = data.message || "Update processed.";
                alertBox.style.display = "block";
            }
            if (res.ok && data.success) form.reset();
        } catch {
            window.App.showToast("Failed to update password", "error");
        }
    });
});
