/**
 * Product Catalog - Role-Gated Editor Module (Served ONLY to authenticated Editor & Admin sessions)
 * Handles AI Studio uploads, OCR/confidence diagnostics, duplicate alerts, draft review,
 * full catalog CRUD with history & specs editing, bulk actions, taxonomy & branding config.
 */

let studioSelectedFile = null;
let studioCurrentDraft = null;
let studioMode = "image";
let pendingDeleteId = null;

document.addEventListener("DOMContentLoaded", () => {
    initStudioDropzone();
    bindEditorControls();
});

function bindEditorControls() {
    const modeImageBtn = document.getElementById("modeImageBtn");
    const modePromptBtn = document.getElementById("modePromptBtn");
    const modeBatchBtn = document.getElementById("modeBatchBtn");
    const genPromptBtn = document.getElementById("generateFromPromptBtn");
    const startBatchBtn = document.getElementById("startBatchUploadBtn");
    const openManualCreateBtn = document.getElementById("openManualCreateBtn");
    const addFeat = document.getElementById("addFeatureRowBtn");
    const addSpec = document.getElementById("addSpecRowBtn");
    const addUsp = document.getElementById("addUspRowBtn");
    const saveDraftTop = document.getElementById("saveDraftTopBtn");
    const saveDraftAsDraftBtn = document.getElementById("saveDraftAsDraftBtn");
    const saveDraftBot = document.getElementById("saveDraftBottomBtn");
    const discardTop = document.getElementById("discardDraftTopBtn");
    const discardBot = document.getElementById("discardDraftBottomBtn");
    const editForm = document.getElementById("productEditForm");
    const editAddSpecBtn = document.getElementById("editAddSpecRowBtn");
    const editUploadImgBtn = document.getElementById("editUploadImageBtn");
    const editImageInp = document.getElementById("editImageFileInput");
    const editClearImgBtn = document.getElementById("editClearImageBtn");
    const editCheckDupBtn = document.getElementById("editCheckDuplicatesBtn");
    const confirmDeleteBtn = document.getElementById("confirmExecuteDeleteBtn");
    const selectAllChk = document.getElementById("selectAllPageCheckbox");
    const clearSelBtn = document.getElementById("clearSelectionBtn");
    const openTaxBtn = document.getElementById("openTaxonomyManagerBtn");
    const brandingForm = document.getElementById("brandingConfigForm");
    const uploadLogoBtn = document.getElementById("uploadBrandLogoBtn");
    const removeLogoBtn = document.getElementById("removeBrandLogoBtn");
    const logoFileInp = document.getElementById("brandLogoFileInput");

    if (modeImageBtn) modeImageBtn.addEventListener("click", () => switchStudioMode("image"));
    if (modePromptBtn) modePromptBtn.addEventListener("click", () => switchStudioMode("prompt"));
    if (modeBatchBtn) modeBatchBtn.addEventListener("click", () => switchStudioMode("batch"));
    if (genPromptBtn) genPromptBtn.addEventListener("click", runPromptCatalogGeneration);
    if (startBatchBtn) startBatchBtn.addEventListener("click", runBatchCatalogExtraction);
    if (openManualCreateBtn) openManualCreateBtn.addEventListener("click", openManualCreateModal);
    if (addFeat) addFeat.addEventListener("click", () => appendTextRow("dynamicFeaturesContainer", "feature-input", "New feature..."));
    if (addSpec) addSpec.addEventListener("click", () => appendSpecRow("dynamicSpecsContainer"));
    if (addUsp) addUsp.addEventListener("click", () => appendTextRow("dynamicUspContainer", "usp-input", "Commercial advantage..."));
    if (saveDraftTop) saveDraftTop.addEventListener("click", () => saveReviewedCatalogItem("active"));
    if (saveDraftAsDraftBtn) saveDraftAsDraftBtn.addEventListener("click", () => saveReviewedCatalogItem("draft"));
    if (saveDraftBot) saveDraftBot.addEventListener("click", () => saveReviewedCatalogItem());
    if (discardTop) discardTop.addEventListener("click", resetStudioUploadState);
    if (discardBot) discardBot.addEventListener("click", resetStudioUploadState);
    if (editForm) editForm.addEventListener("submit", handleUpdateProductSubmit);
    if (editAddSpecBtn) editAddSpecBtn.addEventListener("click", () => appendSpecRow("editDynamicSpecsContainer"));
    if (editUploadImgBtn && editImageInp) {
        editUploadImgBtn.addEventListener("click", () => editImageInp.click());
        editImageInp.addEventListener("change", handleEditModalImageUpload);
    }
    if (editClearImgBtn) {
        editClearImgBtn.addEventListener("click", () => {
            setEditModalImage("", "", 0, "Image cleared — save to apply.");
        });
    }
    if (editCheckDupBtn) editCheckDupBtn.addEventListener("click", checkEditModalDuplicates);
    if (confirmDeleteBtn) confirmDeleteBtn.addEventListener("click", executeProductDeletion);
    if (openTaxBtn) openTaxBtn.addEventListener("click", openTaxonomyManagerModal);
    if (brandingForm) brandingForm.addEventListener("submit", handleSaveBranding);
    if (uploadLogoBtn && logoFileInp) {
        uploadLogoBtn.addEventListener("click", () => logoFileInp.click());
        logoFileInp.addEventListener("change", handleUploadBrandLogo);
    }
    if (removeLogoBtn) removeLogoBtn.addEventListener("click", handleRemoveBrandLogo);

    if (selectAllChk) {
        selectAllChk.addEventListener("change", () => {
            const items = window.CatalogApp.filteredProducts || [];
            items.forEach(p => {
                if (selectAllChk.checked) {
                    window.CatalogApp.selectedIds.add(p.id);
                } else {
                    window.CatalogApp.selectedIds.delete(p.id);
                }
            });
            document.querySelectorAll(".product-select-chk").forEach(c => { c.checked = selectAllChk.checked; });
            syncBulkSelectionBar();
            if (typeof window.updateExportBuilderLinks === "function") window.updateExportBuilderLinks();
        });
    }

    if (clearSelBtn) {
        clearSelBtn.addEventListener("click", () => {
            window.CatalogApp.selectedIds.clear();
            document.querySelectorAll(".product-select-chk").forEach(c => { c.checked = false; });
            if (selectAllChk) selectAllChk.checked = false;
            syncBulkSelectionBar();
            if (typeof window.updateExportBuilderLinks === "function") window.updateExportBuilderLinks();
        });
    }

    document.querySelectorAll("[data-bulk-action]").forEach(btn => {
        btn.addEventListener("click", () => handleBulkAction(btn.getAttribute("data-bulk-action"), btn.getAttribute("data-bulk-value")));
    });

    document.addEventListener("click", async (e) => {
        const rmBtn = e.target.closest("[data-remove-row]");
        if (rmBtn && rmBtn.parentElement) {
            rmBtn.parentElement.remove();
            return;
        }
        const dupBtn = e.target.closest("[data-open-duplicate-id]");
        if (dupBtn) {
            const dupId = parseInt(dupBtn.getAttribute("data-open-duplicate-id"), 10);
            if (dupId && typeof window.openEditorModalForId === "function") {
                window.openEditorModalForId(dupId);
            }
            return;
        }
        const batchEditBtn = e.target.closest("[data-batch-edit-id]");
        if (batchEditBtn) {
            const pid = parseInt(batchEditBtn.getAttribute("data-batch-edit-id"), 10);
            if (pid && typeof window.openEditorModalForId === "function") {
                window.openEditorModalForId(pid);
            }
            return;
        }
        const renameBtn = e.target.closest("[data-rename-taxonomy]");
        if (renameBtn) {
            const kind = renameBtn.getAttribute("data-rename-taxonomy");
            const oldName = renameBtn.getAttribute("data-old-name");
            const newName = await window.openPromptDialog({
                title: `Rename ${kind === "brand" ? "Brand" : "Category"}`,
                label: `Rename '${oldName}' across all SKUs to:`,
                defaultValue: oldName,
                confirmLabel: "Rename"
            });
            if (newName && newName.trim() && newName.trim() !== oldName) {
                executeTaxonomyRename(kind, oldName, newName.trim());
            }
        }
    });
}

window.syncBulkSelectionBar = function () {
    const bar = document.getElementById("bulkActionsBar");
    const badge = document.getElementById("bulkSelectedCountBadge");
    if (!bar || !badge) return;
    const count = window.CatalogApp.selectedIds.size;
    bar.style.display = count > 0 ? "flex" : "none";
    badge.textContent = `${count} selected`;
};

async function handleBulkAction(action, value) {
    const ids = [...window.CatalogApp.selectedIds];
    if (!ids.length) return;

    if (action === "export_pdf") {
        window.location.href = `/export/pdf?ids=${ids.join(",")}`;
        return;
    }
    if (action === "export_xlsx") {
        window.location.href = `/export/xlsx?ids=${ids.join(",")}`;
        return;
    }

    let resolvedValue = value;
    if (action === "set_category") {
        resolvedValue = await window.openPromptDialog({
            title: "Bulk Set Category",
            label: `Assign category for ${ids.length} selected SKU(s):`,
            defaultValue: "",
            confirmLabel: "Apply Category",
            placeholder: "e.g., Industrial Sensors"
        });
        if (!resolvedValue) return;
    } else if (action === "set_brand") {
        resolvedValue = await window.openPromptDialog({
            title: "Bulk Set Brand",
            label: `Assign brand for ${ids.length} selected SKU(s):`,
            defaultValue: "",
            confirmLabel: "Apply Brand",
            placeholder: "e.g., Bosch"
        });
        if (!resolvedValue) return;
    } else if (action === "delete") {
        const ok = await window.openConfirmDialog({
            title: "Delete Selected Products",
            message: `Permanently delete ${ids.length} selected product(s)? This cannot be undone.`,
            confirmLabel: "Delete Selected",
            dangerous: true
        });
        if (!ok) return;
    }

    try {
        const res = await window.secureFetch("/gw/catalog/bulk", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ product_ids: ids, action, value: resolvedValue })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            window.showToast(data.message, "success");
            window.CatalogApp.selectedIds.clear();
            syncBulkSelectionBar();
            window.loadCatalogData();
        } else {
            window.showToast(data.message || "Bulk update failed", "error");
        }
    } catch (err) {
        window.showToast("Bulk action request failed", "error");
    }
}

function switchStudioMode(mode) {
    studioMode = (mode === "prompt" || mode === "batch") ? mode : "image";
    const imgPane = document.getElementById("imageGeneratorPane");
    const promptPane = document.getElementById("promptGeneratorPane");
    const batchPane = document.getElementById("batchGeneratorPane");
    const modeImageBtn = document.getElementById("modeImageBtn");
    const modePromptBtn = document.getElementById("modePromptBtn");
    const modeBatchBtn = document.getElementById("modeBatchBtn");
    const reviewWorkspace = document.getElementById("reviewWorkspace");

    if (reviewWorkspace) reviewWorkspace.style.display = "none";
    if (imgPane) imgPane.style.display = studioMode === "image" ? "block" : "none";
    if (promptPane) promptPane.style.display = studioMode === "prompt" ? "block" : "none";
    if (batchPane) batchPane.style.display = studioMode === "batch" ? "block" : "none";

    if (modeImageBtn) {
        modeImageBtn.classList.toggle("btn-primary", studioMode === "image");
        modeImageBtn.classList.toggle("btn-secondary", studioMode !== "image");
    }
    if (modePromptBtn) {
        modePromptBtn.classList.toggle("btn-primary", studioMode === "prompt");
        modePromptBtn.classList.toggle("btn-secondary", studioMode !== "prompt");
    }
    if (modeBatchBtn) {
        modeBatchBtn.classList.toggle("btn-primary", studioMode === "batch");
        modeBatchBtn.classList.toggle("btn-secondary", studioMode !== "batch");
    }
    setWorkflowStep(1);
}

function initStudioDropzone() {
    const dropzone = document.getElementById("uploadDropzone");
    const fileInput = document.getElementById("catalogImageInput");
    if (!dropzone || !fileInput) return;

    dropzone.addEventListener("click", () => fileInput.click());

    ["dragenter", "dragover"].forEach(ev => {
        dropzone.addEventListener(ev, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropzone.classList.add("dragover");
        });
    });

    ["dragleave", "drop"].forEach(ev => {
        dropzone.addEventListener(ev, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropzone.classList.remove("dragover");
        });
    });

    dropzone.addEventListener("drop", (e) => {
        if (e.dataTransfer.files?.length > 0) handleImageSelection(e.dataTransfer.files[0]);
    });

    fileInput.addEventListener("change", (e) => {
        if (e.target.files?.length > 0) handleImageSelection(e.target.files[0]);
    });

    const clearBtn = document.getElementById("clearSelectedImageBtn");
    const startBtn = document.getElementById("startAiAnalysisBtn");
    if (clearBtn) clearBtn.addEventListener("click", resetStudioUploadState);
    if (startBtn) startBtn.addEventListener("click", runAiCatalogExtraction);
}

function handleImageSelection(file) {
    if (!file.type.startsWith("image/")) {
        window.showToast("Please select a valid image file (PNG, JPG, WEBP)", "warning");
        return;
    }
    studioSelectedFile = file;

    const dropzone = document.getElementById("uploadDropzone");
    const previewBox = document.getElementById("uploadPreviewBox");
    const imgPreview = document.getElementById("selectedImgPreview");
    const nameEl = document.getElementById("previewFilename");
    const sizeEl = document.getElementById("previewFilesize");

    if (dropzone) dropzone.style.display = "none";
    if (previewBox) previewBox.style.display = "block";
    if (nameEl) nameEl.textContent = file.name;
    if (sizeEl) sizeEl.textContent = `${(file.size / 1024).toFixed(1)} KB`;

    const reader = new FileReader();
    reader.onload = (ev) => { if (imgPreview) imgPreview.src = ev.target.result; };
    reader.readAsDataURL(file);
    setWorkflowStep(2);
}

function resetStudioUploadState() {
    studioSelectedFile = null;
    studioCurrentDraft = null;
    const inp = document.getElementById("catalogImageInput");
    if (inp) inp.value = "";
    const promptInp = document.getElementById("promptCatalogInput");
    if (promptInp) promptInp.value = "";
    ["promptBrandInput", "promptCategoryInput", "promptPriceInput"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.value = "";
    });
    const ids = {
        uploadDropzone: "block",
        uploadPreviewBox: "none",
        aiProgressCard: "none",
        reviewWorkspace: "none"
    };
    Object.entries(ids).forEach(([id, disp]) => {
        const el = document.getElementById(id);
        if (el) el.style.display = disp;
    });
    switchStudioMode(studioMode);
}

function setWorkflowStep(stepNum) {
    ["step1Indicator", "step2Indicator", "step3Indicator", "step4Indicator"].forEach((id, idx) => {
        const el = document.getElementById(id);
        if (!el) return;
        const curr = idx + 1;
        el.classList.toggle("active", curr === stepNum);
        el.classList.toggle("completed", curr < stepNum);
    });
}

async function runAiCatalogExtraction() {
    if (!studioSelectedFile) {
        window.showToast("Please upload an image first", "warning");
        return;
    }
    const previewBox = document.getElementById("uploadPreviewBox");
    const progressCard = document.getElementById("aiProgressCard");
    const reviewWorkspace = document.getElementById("reviewWorkspace");
    const progressFill = document.getElementById("aiProgressBarFill");
    const progressStatus = document.getElementById("aiProgressStatus");

    if (previewBox) previewBox.style.display = "none";
    if (progressCard) progressCard.style.display = "block";
    if (reviewWorkspace) reviewWorkspace.style.display = "none";
    if (progressFill) progressFill.style.width = "35%";
    if (progressStatus) progressStatus.textContent = "Step 1/3: Sanitizing EXIF & analyzing quality with OpenCV...";
    setWorkflowStep(2);

    const progressTimer = setTimeout(() => {
        if (progressFill) progressFill.style.width = "70%";
        if (progressStatus) progressStatus.textContent = "Step 2/3: Extracting OCR label text & structured AI schema...";
    }, 900);

    try {
        const fd = new FormData();
        fd.append("image", studioSelectedFile);
        fd.append("save_immediately", "false");
        const modelSel = document.getElementById("aiModelSelect");
        if (modelSel) fd.append("model", modelSel.value);

        const res = await window.secureFetch("/gw/studio/upload", { method: "POST", body: fd });
        const data = await res.json();
        clearTimeout(progressTimer);
        if (!res.ok) throw new Error(data.error || "Upload failed");

        if (progressFill) progressFill.style.width = "100%";
        if (progressStatus) progressStatus.textContent = "Step 3/3: Validation & duplicate scan complete.";
        studioCurrentDraft = data.draft;
        setWorkflowStep(3);

        setTimeout(() => {
            if (progressCard) progressCard.style.display = "none";
            populateReviewWorkspace(data.draft, data.image_metadata, data.duplicate_matches || []);
            if (reviewWorkspace) reviewWorkspace.style.display = "grid";
            window.showToast(data.warning ? `Notice: ${data.warning}` : "Draft ready for verification", data.warning ? "warning" : "success");
        }, 250);
    } catch (err) {
        clearTimeout(progressTimer);
        if (progressCard) progressCard.style.display = "none";
        if (previewBox) previewBox.style.display = "block";
        window.showToast(`Extraction error: ${err.message}`, "error");
    }
}

async function runPromptCatalogGeneration() {
    const promptText = (document.getElementById("promptCatalogInput")?.value || "").trim();
    if (promptText.length < 3) {
        window.showToast("Please describe the product first (at least 3 characters)", "warning");
        return;
    }

    const promptPane = document.getElementById("promptGeneratorPane");
    const progressCard = document.getElementById("aiProgressCard");
    const reviewWorkspace = document.getElementById("reviewWorkspace");
    const progressFill = document.getElementById("aiProgressBarFill");
    const progressStatus = document.getElementById("aiProgressStatus");

    if (promptPane) promptPane.style.display = "none";
    if (progressCard) progressCard.style.display = "block";
    if (reviewWorkspace) reviewWorkspace.style.display = "none";
    if (progressFill) progressFill.style.width = "45%";
    if (progressStatus) progressStatus.textContent = "Synthesizing grounded catalog schema via server AI...";
    setWorkflowStep(2);

    try {
        const payload = {
            prompt: promptText,
            brand: document.getElementById("promptBrandInput")?.value.trim() || "",
            category: document.getElementById("promptCategoryInput")?.value.trim() || "",
            price: document.getElementById("promptPriceInput")?.value.trim() || "",
            model: document.getElementById("promptModelSelect")?.value || "gemini-4-hydrogen",
            save_immediately: false
        };

        const res = await window.secureFetch("/gw/studio/generate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Catalog generation failed");

        if (progressFill) progressFill.style.width = "100%";
        studioCurrentDraft = data.draft;
        setWorkflowStep(3);

        setTimeout(() => {
            if (progressCard) progressCard.style.display = "none";
            populateReviewWorkspace(data.draft, null, data.duplicate_matches || []);
            if (reviewWorkspace) reviewWorkspace.style.display = "grid";
            window.showToast(data.warning ? `Notice: ${data.warning}` : "Catalog draft generated for review", data.warning ? "warning" : "success");
        }, 250);
    } catch (err) {
        if (progressCard) progressCard.style.display = "none";
        if (promptPane) promptPane.style.display = "block";
        window.showToast(`Generation error: ${err.message}`, "error");
    }
}

async function runBatchCatalogExtraction() {
    const fileInput = document.getElementById("batchImagesInput");
    const modelSel = document.getElementById("batchModelSelect");
    const listBox = document.getElementById("batchJobsStatusList");
    const startBtn = document.getElementById("startBatchUploadBtn");
    const files = [...(fileInput?.files || [])];

    if (!files.length) {
        window.showToast("Please select one or more product images first", "warning");
        return;
    }
    if (files.length > 10) {
        window.showToast("Maximum 10 images per batch", "warning");
        return;
    }
    const invalid = files.find(f => !f.type.startsWith("image/"));
    if (invalid) {
        window.showToast(`Unsupported file type: ${invalid.name}`, "warning");
        return;
    }

    const fd = new FormData();
    files.forEach(f => fd.append("images", f));
    fd.append("model", modelSel?.value || "gemini-4-hydrogen");
    fd.append("save_immediately", "true");

    if (startBtn) { startBtn.disabled = true; startBtn.textContent = "Queueing Batch..."; }
    setWorkflowStep(2);

    try {
        const res = await window.secureFetch("/gw/studio/batch", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok || !data.success) {
            throw new Error(data.error || "Batch upload failed");
        }

        const tracked = (data.jobs || []).map(j => ({
            job_id: j.job_id,
            filename: j.filename,
            status: "pending",
            result: null,
            last_error: ""
        }));
        const errorRows = (data.errors || []).map(er => `
            <div class="batch-job-row">
                <span><b>${window.escapeHtml(er.filename)}</b></span>
                <span class="badge badge-estimated">Skipped: ${window.escapeHtml(er.error)}</span>
            </div>
        `);

        const renderBatchRows = () => {
            if (!listBox) return;
            listBox.style.display = "flex";
            const rows = tracked.map(j => {
                let badgeHtml = `<span class="badge badge-ai">Queued / Processing</span>`;
                let actionHtml = "";
                if (j.status === "completed") {
                    const pid = j.result?.product_id;
                    const pname = j.result?.product_name || j.filename;
                    const pstatus = j.result?.status || "draft";
                    badgeHtml = `<span class="badge badge-verified">Saved (${window.escapeHtml(pstatus)}) #${Number(pid) || "?"}</span>`;
                    if (pid) {
                        actionHtml = `<button type="button" class="btn btn-secondary btn-sm" data-batch-edit-id="${pid}">Review #${pid}</button>`;
                    }
                    return `
                        <div class="batch-job-row">
                            <div><b>${window.escapeHtml(pname)}</b> <span style="color:#64748b;font-size:0.78rem;">(${window.escapeHtml(j.filename)})</span></div>
                            <div style="display:flex;align-items:center;gap:0.5rem;">${badgeHtml}${actionHtml}</div>
                        </div>
                    `;
                }
                if (j.status === "failed") {
                    badgeHtml = `<span class="badge badge-estimated">Failed: ${window.escapeHtml(j.last_error || "Error")}</span>`;
                }
                return `
                    <div class="batch-job-row">
                        <span><b>${window.escapeHtml(j.filename)}</b> <span style="color:#64748b;">(Job #${j.job_id})</span></span>
                        ${badgeHtml}
                    </div>
                `;
            });
            listBox.innerHTML = [...rows, ...errorRows].join("");
        };

        renderBatchRows();
        window.showToast(data.message || `Queued ${tracked.length} job(s)`, "success");
        if (fileInput) fileInput.value = "";

        if (startBtn) startBtn.textContent = "Processing Queue...";

        // Poll background worker jobs until settled or timeout
        for (let attempt = 0; attempt < 60; attempt++) {
            const pendingJobs = tracked.filter(j => j.status === "pending" || j.status === "running");
            if (!pendingJobs.length) break;
            await new Promise(r => setTimeout(r, 1200));

            await Promise.all(pendingJobs.map(async (j) => {
                try {
                    const jr = await window.secureFetch(`/gw/jobs/${j.job_id}`);
                    if (jr.ok) {
                        const jobData = await jr.json();
                        j.status = jobData.status || j.status;
                        j.result = jobData.result || null;
                        j.last_error = jobData.last_error || "";
                    }
                } catch (pollErr) {
                    console.debug("Job poll skip:", pollErr);
                }
            }));
            renderBatchRows();
        }

        const doneCount = tracked.filter(j => j.status === "completed").length;
        const failCount = tracked.filter(j => j.status === "failed").length;
        if (doneCount > 0) {
            setWorkflowStep(4);
            window.loadCatalogData();
            window.showToast(`Batch extraction complete: ${doneCount} saved${failCount ? `, ${failCount} failed` : ""}.`, failCount ? "warning" : "success");
        } else if (failCount > 0) {
            window.showToast(`Batch extraction finished with ${failCount} failure(s).`, "error");
        }
    } catch (err) {
        window.showToast(`Batch error: ${err.message}`, "error");
    } finally {
        if (startBtn) { startBtn.disabled = false; startBtn.textContent = "🚀 Queue Batch Extraction"; }
    }
}

function renderDuplicateAlertBox(targetId, duplicates) {
    const dupAlert = document.getElementById(targetId);
    if (!dupAlert) return;
    if (duplicates && duplicates.length > 0) {
        const itemsHtml = duplicates.map(d => `
            <div class="dup-action-row">
                <span>• <b>#${d.id} ${window.escapeHtml(d.product_name)}</b> (${window.escapeHtml((d.reasons || []).join(", "))}, ${Math.round((d.similarity || 0) * 100)}%)</span>
                <button type="button" class="btn btn-secondary btn-sm" data-open-duplicate-id="${d.id}">Open #${d.id}</button>
            </div>
        `).join("");
        dupAlert.innerHTML = `<b>⚠️ Potential Duplicate SKU(s) Detected:</b>${itemsHtml}`;
        dupAlert.style.display = "block";
    } else {
        dupAlert.innerHTML = "";
        dupAlert.style.display = "none";
    }
}

function applyFieldConfidenceMarkers(draft) {
    const fieldMap = {
        product_name: "reviewProductName",
        brand: "reviewBrand",
        model: "reviewModel",
        category: "reviewCategory",
        price: "reviewPrice",
        dimensions: "reviewDimensions",
        short_description: "reviewShortDesc",
        description: "reviewDesc",
        tags: "reviewTags"
    };
    const verifiedSet = new Set(draft.verified_fields || []);
    const suggestedSet = new Set(draft.suggested_fields || []);

    Object.entries(fieldMap).forEach(([fieldKey, inputId]) => {
        const input = document.getElementById(inputId);
        if (!input) return;
        input.classList.remove("field-suggested", "field-verified");
        const group = input.closest(".form-group");
        const label = group?.querySelector("label");
        label?.querySelectorAll(".field-status-chip").forEach(c => c.remove());

        if (suggestedSet.has(fieldKey)) {
            input.classList.add("field-suggested");
            if (label) {
                const chip = document.createElement("span");
                chip.className = "field-status-chip suggested";
                chip.textContent = "Needs Review";
                label.appendChild(chip);
            }
        } else if (verifiedSet.has(fieldKey)) {
            input.classList.add("field-verified");
            if (label) {
                const chip = document.createElement("span");
                chip.className = "field-status-chip verified";
                chip.textContent = "Verified";
                label.appendChild(chip);
            }
        }
    });
}

function populateReviewWorkspace(draft, imgMeta, duplicates = []) {
    const img = document.getElementById("reviewLargeImage");
    const meta = document.getElementById("reviewMediaMeta");
    const confBox = document.getElementById("reviewConfidenceBox");
    const ocrBox = document.getElementById("reviewOcrBox");
    const ocrTextEl = document.getElementById("reviewOcrText");
    const idTag = document.getElementById("identityConfidenceTag");

    if (img) {
        if (draft.image_path && typeof draft.image_path === "string" && draft.image_path.startsWith("/static/uploads/")) {
            img.src = draft.image_path;
            img.style.display = "block";
        } else {
            img.removeAttribute("src");
            img.style.display = "none";
        }
    }

    if (meta) {
        if (imgMeta) {
            const notes = (imgMeta.quality_notes || []).map(n => `<div>• ${window.escapeHtml(n)}</div>`).join("");
            const barcodeLine = (draft.barcodes && draft.barcodes.length)
                ? `<div><b>Detected Barcodes / QR:</b> ${window.escapeHtml(draft.barcodes.join(", "))}</div>`
                : "";
            meta.innerHTML = `
                <div><b>Resolution:</b> ${Number(imgMeta.width) || 0} × ${Number(imgMeta.height) || 0} px (${window.escapeHtml(imgMeta.format)})</div>
                <div><b>Image Quality:</b> ${Number(imgMeta.quality_score) || 0}/100 &bull; <b>EXIF Scrubbed:</b> Yes</div>
                ${barcodeLine}
                ${notes}
            `;
        } else {
            meta.innerHTML = `<div><b>Source:</b> Text Brief Catalog Synthesis</div><div><b>Engine:</b> ${window.escapeHtml(draft.extraction_source || "AI")}</div>`;
        }
    }

    const confPct = Math.round(Number(draft.confidence_score || 0) * 100);
    const verifiedList = draft.verified_fields || [];
    const suggestedList = draft.suggested_fields || [];
    if (confBox) {
        const cls = confPct >= 80 ? "badge-verified" : "badge-estimated";
        confBox.innerHTML = `
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.35rem;">
                <b>AI Confidence Score</b>
                <span class="badge ${cls}">${confPct}%</span>
            </div>
            <div><b>Verified Fields:</b> ${window.escapeHtml(verifiedList.join(", ") || "None")}</div>
            <div><b>Needs Review:</b> ${window.escapeHtml(suggestedList.join(", ") || "None")}</div>
            <div><b>Engine:</b> ${window.escapeHtml(draft.extraction_source || "manual")}</div>
        `;
    }
    if (idTag) {
        idTag.textContent = confPct > 0 ? `${confPct}% Confidence` : "Manual Draft";
    }

    renderDuplicateAlertBox("reviewDuplicateAlert", duplicates);

    if (ocrBox && ocrTextEl) {
        if (draft.ocr_text && draft.ocr_text.trim()) {
            ocrTextEl.textContent = draft.ocr_text.trim();
            ocrBox.style.display = "block";
        } else {
            ocrBox.style.display = "none";
        }
    }

    document.getElementById("reviewProductName").value = draft.product_name || "";
    document.getElementById("reviewBrand").value = draft.brand || "";
    document.getElementById("reviewModel").value = draft.model || "";
    document.getElementById("reviewCategory").value = draft.category || "General";
    document.getElementById("reviewPrice").value = draft.price || "";
    document.getElementById("reviewDimensions").value = draft.dimensions || "";
    document.getElementById("reviewStatusSelect").value = draft.needs_verification ? "draft" : "active";
    document.getElementById("reviewIsVerifiedCheck").checked = !draft.needs_verification && confPct >= 80;
    document.getElementById("reviewShortDesc").value = draft.short_description || "";
    document.getElementById("reviewDesc").value = draft.description || "";
    document.getElementById("reviewSeoTitle").value = draft.seo_title || "";
    document.getElementById("reviewSeoDesc").value = draft.seo_description || "";
    document.getElementById("reviewTags").value = (draft.tags || []).join(", ");

    applyFieldConfidenceMarkers(draft);
    renderDynamicList("dynamicFeaturesContainer", draft.features || [], "feature-input", "Feature");
    renderDynamicSpecs("dynamicSpecsContainer", draft.specifications || {});
    renderDynamicList("dynamicUspContainer", draft.selling_points || [], "usp-input", "Selling point");
}

function renderDynamicList(containerId, items, cls, placeholder) {
    const c = document.getElementById(containerId);
    if (!c) return;
    c.innerHTML = "";
    items.forEach(item => appendTextRow(containerId, cls, placeholder, item));
}

function appendTextRow(containerId, cls, placeholder, value = "") {
    const c = document.getElementById(containerId);
    if (!c) return;
    const r = document.createElement("div");
    r.className = "dynamic-row";
    r.innerHTML = `<input type="text" class="form-control ${cls}" value="${window.escapeHtml(value)}" placeholder="${placeholder}"><button type="button" class="btn-icon" data-remove-row="1" title="Remove">&times;</button>`;
    c.appendChild(r);
}

function renderDynamicSpecs(containerId, specs) {
    const c = document.getElementById(containerId);
    if (!c) return;
    c.innerHTML = "";
    Object.entries(specs || {}).forEach(([k, v]) => appendSpecRow(containerId, k, v));
}

function appendSpecRow(containerId, key = "", val = "") {
    const c = document.getElementById(containerId);
    if (!c) return;
    const r = document.createElement("div");
    r.className = "dynamic-row";
    r.innerHTML = `<input type="text" class="form-control spec-key-input" style="flex:1;" value="${window.escapeHtml(key)}" placeholder="Attribute"><input type="text" class="form-control spec-val-input" style="flex:2;" value="${window.escapeHtml(val)}" placeholder="Value"><button type="button" class="btn-icon" data-remove-row="1" title="Remove">&times;</button>`;
    c.appendChild(r);
}

async function saveReviewedCatalogItem(forcedStatus = null) {
    const prodName = document.getElementById("reviewProductName").value.trim();
    if (!prodName) {
        window.showToast("Product title is required", "warning");
        return;
    }
    const features = [...document.querySelectorAll("#dynamicFeaturesContainer .feature-input")].map(i => i.value.trim()).filter(Boolean);
    const specifications = {};
    document.querySelectorAll("#dynamicSpecsContainer .dynamic-row").forEach(row => {
        const k = row.querySelector(".spec-key-input")?.value.trim();
        const v = row.querySelector(".spec-val-input")?.value.trim();
        if (k) specifications[k] = v || "";
    });
    const selling_points = [...document.querySelectorAll("#dynamicUspContainer .usp-input")].map(i => i.value.trim()).filter(Boolean);
    const tags = (document.getElementById("reviewTags")?.value || "").split(",").map(t => t.trim()).filter(Boolean);
    const selectedStatus = forcedStatus || document.getElementById("reviewStatusSelect")?.value || "active";
    const isVerified = Boolean(document.getElementById("reviewIsVerifiedCheck")?.checked);

    const payload = {
        product_name: prodName,
        brand: document.getElementById("reviewBrand").value.trim(),
        model: document.getElementById("reviewModel").value.trim() || null,
        category: document.getElementById("reviewCategory").value.trim() || "General",
        price: document.getElementById("reviewPrice").value.trim() || "Not Available",
        dimensions: document.getElementById("reviewDimensions").value.trim() || "Not Available",
        short_description: document.getElementById("reviewShortDesc").value.trim(),
        description: document.getElementById("reviewDesc").value.trim(),
        features, specifications, selling_points, tags,
        seo_title: document.getElementById("reviewSeoTitle").value.trim(),
        seo_description: document.getElementById("reviewSeoDesc").value.trim(),
        image_path: studioCurrentDraft?.image_path || "",
        image_hash: studioCurrentDraft?.image_hash || "",
        ocr_text: studioCurrentDraft?.ocr_text || "",
        ocr_source: studioCurrentDraft?.ocr_source || "",
        confidence_score: studioCurrentDraft?.confidence_score || 0.0,
        field_confidence: studioCurrentDraft?.field_confidence || {},
        verified_fields: studioCurrentDraft?.verified_fields || [],
        suggested_fields: studioCurrentDraft?.suggested_fields || [],
        quality_score: studioCurrentDraft?.quality_score || 0.0,
        quality_notes: studioCurrentDraft?.quality_notes || [],
        extraction_source: studioCurrentDraft?.extraction_source || "manual",
        is_verified: isVerified,
        status: selectedStatus
    };

    try {
        const res = await window.secureFetch("/gw/catalog/item", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Save failed");

        setWorkflowStep(4);
        window.showToast(`Product saved (${selectedStatus})!`, "success");
        resetStudioUploadState();
        window.loadCatalogData();
        window.switchTab("catalogExplorer");
    } catch (err) {
        window.showToast(`Save error: ${err.message}`, "error");
    }
}

function setEditModalImage(imagePath, imageHash = "", qualityScore = 0, metaText = "") {
    const pathEl = document.getElementById("editImagePath");
    const hashEl = document.getElementById("editImageHash");
    const scoreEl = document.getElementById("editQualityScore");
    const imgEl = document.getElementById("editImagePreview");
    const metaEl = document.getElementById("editMediaMetaLabel");

    const cleanPath = (imagePath && typeof imagePath === "string" && imagePath.startsWith("/static/uploads/")) ? imagePath : "";
    if (pathEl) pathEl.value = cleanPath;
    if (hashEl) hashEl.value = imageHash || "";
    if (scoreEl) scoreEl.value = qualityScore ? String(qualityScore) : "0";

    if (imgEl) {
        if (cleanPath) {
            imgEl.src = cleanPath;
            imgEl.style.display = "block";
        } else {
            imgEl.removeAttribute("src");
            imgEl.style.display = "none";
        }
    }
    if (metaEl) {
        if (metaText) {
            metaEl.textContent = metaText;
        } else if (cleanPath) {
            const qStr = qualityScore > 0 ? ` • Quality ${Math.round(Number(qualityScore))}/100` : "";
            metaEl.textContent = `Media attached (${cleanPath.split("/").pop()}${qStr})`;
        } else {
            metaEl.textContent = "No image attached";
        }
    }
}

function openManualCreateModal() {
    document.getElementById("productEditModalTitle").textContent = "Create New Product Record";
    document.getElementById("editModalSubmitBtn").textContent = "Create Product";
    document.getElementById("editProductId").value = "";
    document.getElementById("editProductName").value = "";
    document.getElementById("editBrand").value = "";
    document.getElementById("editModel").value = "";
    document.getElementById("editCategory").value = "General";
    document.getElementById("editPrice").value = "";
    document.getElementById("editDimensions").value = "";
    document.getElementById("editStatus").value = "draft";
    document.getElementById("editIsVerified").checked = false;
    document.getElementById("editShortDesc").value = "";
    document.getElementById("editDesc").value = "";
    document.getElementById("editFeatures").value = "";
    document.getElementById("editSellingPoints").value = "";
    document.getElementById("editTags").value = "";
    document.getElementById("editSeoTitle").value = "";
    document.getElementById("editSeoDesc").value = "";

    setEditModalImage("", "", 0, "No image attached — optionally upload a photo or save text-only SKU.");
    renderDuplicateAlertBox("editDuplicateAlert", []);

    const diagBox = document.getElementById("editDiagnosticsPanel");
    if (diagBox) {
        diagBox.innerHTML = "";
        diagBox.style.display = "none";
    }
    const histWrap = document.getElementById("editHistoryPanelWrapper");
    if (histWrap) histWrap.style.display = "none";

    renderDynamicSpecs("editDynamicSpecsContainer", {});
    appendSpecRow("editDynamicSpecsContainer");

    const modal = document.getElementById("productEditModal");
    if (modal) modal.classList.add("active");
}

async function handleEditModalImageUpload(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!file.type.startsWith("image/")) {
        window.showToast("Please select a valid image file (PNG, JPG, WEBP)", "warning");
        return;
    }

    const metaEl = document.getElementById("editMediaMetaLabel");
    if (metaEl) metaEl.textContent = "Sanitizing EXIF & scanning image...";

    const fd = new FormData();
    fd.append("image", file);
    const excludeId = document.getElementById("editProductId")?.value.trim();
    if (excludeId) fd.append("exclude_id", excludeId);

    try {
        const res = await window.secureFetch("/gw/studio/upload-asset", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok || !data.success) {
            throw new Error(data.error || "Image upload failed");
        }
        const meta = data.image_metadata || {};
        setEditModalImage(
            data.image_path,
            meta.image_hash || "",
            meta.quality_score || 0,
            `${Number(meta.width) || 0}×${Number(meta.height) || 0} px • Quality ${Number(meta.quality_score) || 0}/100`
        );
        renderDuplicateAlertBox("editDuplicateAlert", data.duplicate_matches || []);
        window.showToast("Product image uploaded & sanitized.", "success");
    } catch (err) {
        setEditModalImage(
            document.getElementById("editImagePath")?.value || "",
            document.getElementById("editImageHash")?.value || "",
            parseFloat(document.getElementById("editQualityScore")?.value || "0") || 0
        );
        window.showToast(err.message || "Image upload failed", "error");
    } finally {
        e.target.value = "";
    }
}

async function checkEditModalDuplicates() {
    const payload = {
        product_name: document.getElementById("editProductName")?.value.trim() || "",
        brand: document.getElementById("editBrand")?.value.trim() || "",
        model: document.getElementById("editModel")?.value.trim() || "",
        image_hash: document.getElementById("editImageHash")?.value.trim() || "",
        exclude_id: document.getElementById("editProductId")?.value.trim() || null
    };
    try {
        const res = await window.secureFetch("/gw/catalog/duplicates", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (!res.ok) throw new Error("Duplicate check failed");
        const matches = data.duplicates || [];
        renderDuplicateAlertBox("editDuplicateAlert", matches);
        if (!matches.length) {
            window.showToast("No matching duplicate SKUs found.", "success");
        } else {
            window.showToast(`Found ${matches.length} potential duplicate SKU(s).`, "warning");
        }
    } catch (err) {
        window.showToast("Unable to run duplicate check", "error");
    }
}

window.openEditorModalForId = async function (productId) {
    try {
        const [prodRes, histRes] = await Promise.all([
            window.secureFetch(`/gw/catalog/item/${productId}`),
            window.secureFetch(`/gw/catalog/item/${productId}/history`)
        ]);
        if (!prodRes.ok) throw new Error("Not found");
        const p = await prodRes.json();

        document.getElementById("productEditModalTitle").textContent = `Edit Product #${p.id}`;
        document.getElementById("editModalSubmitBtn").textContent = "Save Changes";
        document.getElementById("editProductId").value = p.id;
        document.getElementById("editProductName").value = p.product_name || "";
        document.getElementById("editBrand").value = p.brand || "";
        document.getElementById("editModel").value = p.model || "";
        document.getElementById("editCategory").value = p.category || "General";
        document.getElementById("editPrice").value = p.price || "";
        document.getElementById("editDimensions").value = p.dimensions || "";
        document.getElementById("editStatus").value = p.status || "active";
        document.getElementById("editIsVerified").checked = Boolean(p.is_verified);
        document.getElementById("editShortDesc").value = p.short_description || "";
        document.getElementById("editDesc").value = p.description || "";
        document.getElementById("editFeatures").value = (p.features || []).join("\n");
        document.getElementById("editSellingPoints").value = (p.selling_points || []).join("\n");
        document.getElementById("editTags").value = (p.tags || []).join(", ");
        document.getElementById("editSeoTitle").value = p.seo_title || "";
        document.getElementById("editSeoDesc").value = p.seo_description || "";

        setEditModalImage(p.image_path || "", p.image_hash || "", p.quality_score || 0);
        renderDuplicateAlertBox("editDuplicateAlert", []);

        const diagBox = document.getElementById("editDiagnosticsPanel");
        if (diagBox) {
            const confPct = Math.round(Number(p.confidence_score || 0) * 100);
            const suggestedStr = (p.suggested_fields || []).join(", ");
            const ocrSnippet = (p.ocr_text || "").trim();
            if (confPct > 0 || p.extraction_source || ocrSnippet) {
                diagBox.innerHTML = `
                    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;">
                        <span><b>Extraction:</b> ${window.escapeHtml(p.extraction_source || "manual")}</span>
                        ${confPct > 0 ? `<span class="badge ${confPct >= 80 ? "badge-verified" : "badge-estimated"}">${confPct}% AI Confidence</span>` : ""}
                    </div>
                    ${suggestedStr ? `<div style="margin-top:0.25rem;"><b>Suggested Fields to Verify:</b> ${window.escapeHtml(suggestedStr)}</div>` : ""}
                    ${ocrSnippet ? `<div style="margin-top:0.3rem;"><b>OCR Label Snippet:</b> <span style="font-family:monospace;font-size:0.78rem;">${window.escapeHtml(ocrSnippet.slice(0, 220))}${ocrSnippet.length > 220 ? "..." : ""}</span></div>` : ""}
                `;
                diagBox.style.display = "block";
            } else {
                diagBox.innerHTML = "";
                diagBox.style.display = "none";
            }
        }

        renderDynamicSpecs("editDynamicSpecsContainer", p.specifications || {});

        const histWrap = document.getElementById("editHistoryPanelWrapper");
        if (histWrap) histWrap.style.display = "block";
        const histBox = document.getElementById("editProductHistoryList");
        if (histBox) {
            if (histRes.ok) {
                const hist = await histRes.json();
                histBox.innerHTML = hist.length
                    ? hist.map(h => {
                        const changedKeys = h.changes && typeof h.changes === "object" ? Object.keys(h.changes) : [];
                        const diffLabel = changedKeys.length ? ` <span style="color:#2563eb;">[${window.escapeHtml(changedKeys.join(", "))}]</span>` : "";
                        return `<div style="padding:0.28rem 0;border-bottom:1px solid #e2e8f0;"><b>${window.escapeHtml(h.action)}</b> by ${window.escapeHtml(h.actor)} — ${window.escapeHtml(h.summary)}${diffLabel} <span style="color:#64748b;">(${window.escapeHtml(h.created_at)})</span></div>`;
                    }).join("")
                    : "<div>No recorded history yet.</div>";
            } else {
                histBox.innerHTML = "<div>History unavailable.</div>";
            }
        }

        const modal = document.getElementById("productEditModal");
        if (modal) modal.classList.add("active");
    } catch (err) {
        window.showToast("Unable to open product editor", "error");
    }
};

async function handleUpdateProductSubmit(e) {
    e.preventDefault();
    const id = document.getElementById("editProductId").value.trim();

    const productName = document.getElementById("editProductName").value.trim();
    if (!productName) {
        window.showToast("Product name is required", "warning");
        return;
    }

    const specifications = {};
    document.querySelectorAll("#editDynamicSpecsContainer .dynamic-row").forEach(row => {
        const k = row.querySelector(".spec-key-input")?.value.trim();
        const v = row.querySelector(".spec-val-input")?.value.trim();
        if (k) specifications[k] = v || "";
    });

    const payload = {
        product_name: productName,
        brand: document.getElementById("editBrand").value.trim(),
        model: document.getElementById("editModel").value.trim() || null,
        category: document.getElementById("editCategory").value.trim() || "General",
        price: document.getElementById("editPrice").value.trim(),
        dimensions: document.getElementById("editDimensions").value.trim(),
        status: document.getElementById("editStatus").value,
        is_verified: Boolean(document.getElementById("editIsVerified").checked),
        short_description: document.getElementById("editShortDesc").value.trim(),
        description: document.getElementById("editDesc").value.trim(),
        features: document.getElementById("editFeatures").value.split("\n").map(x => x.trim()).filter(Boolean),
        selling_points: document.getElementById("editSellingPoints").value.split("\n").map(x => x.trim()).filter(Boolean),
        specifications,
        tags: document.getElementById("editTags").value.split(",").map(x => x.trim()).filter(Boolean),
        seo_title: document.getElementById("editSeoTitle").value.trim(),
        seo_description: document.getElementById("editSeoDesc").value.trim(),
        image_path: document.getElementById("editImagePath")?.value.trim() || "",
        image_hash: document.getElementById("editImageHash")?.value.trim() || "",
        quality_score: parseFloat(document.getElementById("editQualityScore")?.value || "0") || 0
    };

    try {
        const url = id ? `/gw/catalog/item/${id}` : "/gw/catalog/item";
        const method = id ? "PUT" : "POST";
        if (!id) {
            payload.extraction_source = "manual";
        }
        const res = await window.secureFetch(url, {
            method,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Save failed");
        window.showToast(id ? "Product updated!" : "Product created!", "success");
        const modal = document.getElementById("productEditModal");
        if (modal) modal.classList.remove("active");
        window.loadCatalogData();
    } catch (err) {
        window.showToast(`Save error: ${err.message}`, "error");
    }
}

window.openDeleteModalForId = function (id, name) {
    pendingDeleteId = id;
    const el = document.getElementById("deleteProductName");
    if (el) el.textContent = name;
    const modal = document.getElementById("productDeleteModal");
    if (modal) modal.classList.add("active");
};

async function executeProductDeletion() {
    if (!pendingDeleteId) return;
    try {
        const res = await window.secureFetch(`/gw/catalog/item/${pendingDeleteId}`, { method: "DELETE" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Delete failed");
        window.showToast("Product removed from catalog", "success");
        window.CatalogApp.selectedIds.delete(pendingDeleteId);
        pendingDeleteId = null;
        const modal = document.getElementById("productDeleteModal");
        if (modal) modal.classList.remove("active");
        window.loadCatalogData();
    } catch (err) {
        window.showToast(`Delete error: ${err.message}`, "error");
    }
}

async function openTaxonomyManagerModal() {
    const modal = document.getElementById("taxonomyModal");
    const catBox = document.getElementById("taxonomyCategoriesList");
    const brandBox = document.getElementById("taxonomyBrandsList");
    if (!modal || !catBox || !brandBox) return;

    try {
        const res = await window.secureFetch("/gw/taxonomy");
        if (!res.ok) throw new Error("Failed to load taxonomy");
        const data = await res.json();

        const renderRows = (kind, items) => items.length
            ? items.map(it => `
                <div style="display:flex;align-items:center;justify-content:space-between;padding:0.45rem 0.5rem;border-bottom:1px solid #e2e8f0;font-size:0.84rem;gap:0.5rem;">
                    <span><b>${window.escapeHtml(it.name)}</b> <span style="color:#64748b;">(${Number(it.total)} SKUs)</span></span>
                    <button type="button" class="btn btn-secondary btn-sm" data-rename-taxonomy="${kind}" data-old-name="${window.escapeHtml(it.name)}">Rename</button>
                </div>
            `).join("")
            : `<div style="padding:0.5rem;color:#64748b;font-size:0.84rem;">No entries</div>`;

        catBox.innerHTML = renderRows("category", data.categories || []);
        brandBox.innerHTML = renderRows("brand", data.brands || []);
        modal.classList.add("active");
    } catch (err) {
        window.showToast("Could not load categories & brands", "error");
    }
}

async function executeTaxonomyRename(kind, oldName, newName) {
    try {
        const res = await window.secureFetch("/gw/taxonomy/rename", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ kind, old_name: oldName, new_name: newName })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            window.showToast(data.message, "success");
            openTaxonomyManagerModal();
            window.loadCatalogData();
        } else {
            window.showToast(data.message || "Rename failed", "error");
        }
    } catch (err) {
        window.showToast("Error renaming taxonomy", "error");
    }
}

async function handleSaveBranding(e) {
    e.preventDefault();
    const payload = {
        company_name: document.getElementById("brandCompanyName")?.value.trim() || "Product Catalog",
        company_tagline: document.getElementById("brandCompanyTagline")?.value.trim() || "",
        brand_color: document.getElementById("brandPrimaryColor")?.value || "#1e3a8a",
        secondary_color: document.getElementById("brandSecondaryColor")?.value || "#2563eb",
        default_pdf_template: document.getElementById("brandDefaultTemplate")?.value || "executive",
        contact_line: document.getElementById("brandContactLine")?.value.trim() || "",
        footer_text: document.getElementById("brandFooterText")?.value.trim() || ""
    };

    try {
        const res = await window.secureFetch("/gw/branding", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (res.ok && data.success) {
            window.showToast("Company branding updated! Exports & UI refreshed.", "success");
            if (typeof window.applyBrandingToUI === "function") {
                window.applyBrandingToUI(data.branding || payload);
            }
        } else {
            window.showToast(data.error || "Branding save failed", "error");
        }
    } catch (err) {
        window.showToast("Failed to save branding settings", "error");
    }
}

async function handleUploadBrandLogo(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("logo", file);
    try {
        const res = await window.secureFetch("/gw/branding/logo", { method: "POST", body: fd });
        const data = await res.json();
        if (res.ok && data.success) {
            window.showToast("Company logo uploaded!", "success");
            const previewImg = document.getElementById("brandLogoPreviewImg");
            const rmBtn = document.getElementById("removeBrandLogoBtn");
            const lbl = document.getElementById("brandLogoStatusLabel");
            if (previewImg && data.logo_path) {
                previewImg.src = data.logo_path;
                previewImg.style.display = "block";
            }
            if (rmBtn) rmBtn.style.display = "inline-flex";
            if (lbl) lbl.textContent = "Custom logo active";
            if (typeof window.applyBrandingToUI === "function") {
                window.applyBrandingToUI(data.branding || { logo_path: data.logo_path });
            }
        } else {
            window.showToast(data.error || "Logo upload failed", "error");
        }
    } catch (err) {
        window.showToast("Logo upload failed", "error");
    } finally {
        e.target.value = "";
    }
}

async function handleRemoveBrandLogo() {
    try {
        const res = await window.secureFetch("/gw/branding", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ logo_path: "" })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            const previewImg = document.getElementById("brandLogoPreviewImg");
            const rmBtn = document.getElementById("removeBrandLogoBtn");
            const lbl = document.getElementById("brandLogoStatusLabel");
            if (previewImg) {
                previewImg.removeAttribute("src");
                previewImg.style.display = "none";
            }
            if (rmBtn) rmBtn.style.display = "none";
            if (lbl) lbl.textContent = "No custom logo uploaded";
            if (typeof window.applyBrandingToUI === "function") {
                window.applyBrandingToUI(data.branding || { logo_path: "" });
            }
            window.showToast("Company logo removed.", "success");
        } else {
            window.showToast(data.error || "Failed to remove logo", "error");
        }
    } catch (err) {
        window.showToast("Failed to remove company logo", "error");
    }
}
