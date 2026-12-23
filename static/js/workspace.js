/**
 * Product Generation Workspace:
 * - Drag-and-drop & XHR upload with real progress
 * - Image Zoom / Replace / Remove
 * - Signature AI generation animation (Scanning overlay -> Skeletons -> Sequential Staggered Reveal)
 * - Inline editing, Undo stack, Copy field/all, Targeted section regeneration, Save & Export
 */
document.addEventListener("DOMContentLoaded", () => {
    const layout = document.querySelector(".workspace-layout");
    if (!layout) return;

    const state = {
        productId: layout.dataset.editProductId ? parseInt(layout.dataset.editProductId, 10) : null,
        imagePath: "",
        tags: [],
        undoStack: [],
        abortController: null,
        isGenerating: false,
        lastSavedSnapshot: null,
        researchSessionId: "",
        priceComparison: [],
        sourcesReferences: [],
        fieldSources: {},
        matchConfidence: "LOW",
    };

    const els = {
        fileInput: document.getElementById("productImageInput"),
        uploadZone: document.getElementById("uploadZone"),
        uploadZoneTitle: document.getElementById("uploadZoneTitle"),
        progressWrap: document.getElementById("uploadProgressWrap"),
        progressFill: document.getElementById("uploadProgressFill"),
        progressLabel: document.getElementById("uploadProgressLabel"),
        previewContainer: document.getElementById("previewContainer"),
        previewImage: document.getElementById("previewImage"),
        uploadFileName: document.getElementById("uploadFileName"),
        scanOverlay: document.getElementById("scanOverlay"),
        scanStatusPill: document.getElementById("scanStatusPill"),
        generateBtn: document.getElementById("generateBtn"),
        cancelGenBtn: document.getElementById("cancelGenBtn"),
        retryGenBtn: document.getElementById("retryGenBtn"),
        regenerateAllBtn: document.getElementById("regenerateAllBtn"),
        errorBox: document.getElementById("generationErrorBox"),
        errorText: document.getElementById("generationErrorText"),
        confirmBanner: document.getElementById("generatedConfirmBanner"),
        emptyState: document.getElementById("emptyWorkspaceState"),
        skeleton: document.getElementById("generationSkeleton"),
        skeletonStatusText: document.getElementById("skeletonStatusText"),
        editorSections: document.getElementById("editorSections"),
        undoBtn: document.getElementById("undoEditBtn"),
        copyAllBtn: document.getElementById("copyAllBtn"),
        saveDraftBtn: document.getElementById("saveDraftBtn"),
        saveCatalogBtn: document.getElementById("saveCatalogBtn"),
        exportBtn: document.getElementById("openExportDialogBtn"),
    };

    // =========================================================================
    // Upload & Image Preview (States 1 -> 4)
    // =========================================================================
    if (els.uploadZone) {
        els.uploadZone.addEventListener("click", () => els.fileInput?.click());
        els.uploadZone.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                els.fileInput?.click();
            }
        });
        ["dragenter", "dragover"].forEach(ev => {
            els.uploadZone.addEventListener(ev, (e) => {
                e.preventDefault();
                e.stopPropagation();
                els.uploadZone.classList.add("is-dragging");
                if (els.uploadZoneTitle) els.uploadZoneTitle.textContent = "Drop image to upload";
            });
        });
        ["dragleave", "drop"].forEach(ev => {
            els.uploadZone.addEventListener(ev, (e) => {
                e.preventDefault();
                e.stopPropagation();
                els.uploadZone.classList.remove("is-dragging");
                if (els.uploadZoneTitle) els.uploadZoneTitle.textContent = "Drop product image here, or browse";
            });
        });
        els.uploadZone.addEventListener("drop", (e) => {
            const file = e.dataTransfer?.files?.[0];
            if (file) uploadProductFile(file);
        });
    }

    if (els.fileInput) {
        els.fileInput.addEventListener("change", (e) => {
            const file = e.target.files?.[0];
            if (file) uploadProductFile(file);
            e.target.value = "";
        });
    }

    document.getElementById("replaceImageBtn")?.addEventListener("click", () => els.fileInput?.click());
    document.getElementById("removeImageBtn")?.addEventListener("click", clearImage);
    document.getElementById("zoomImageBtn")?.addEventListener("click", () => {
        const zoomImg = document.getElementById("zoomModalImg");
        if (zoomImg && state.imagePath) {
            zoomImg.src = state.imagePath;
            window.App.openModal("zoomModal");
        }
    });

    function setImagePreview(url, labelText = "Image ready") {
        state.imagePath = url || "";
        if (state.imagePath) {
            els.uploadZone.style.display = "none";
            els.previewContainer.style.display = "block";
            els.previewImage.src = state.imagePath;
            els.uploadFileName.textContent = labelText;
            els.generateBtn.disabled = false;
        } else {
            els.previewContainer.style.display = "none";
            els.previewImage.removeAttribute("src");
            els.uploadZone.style.display = "block";
            els.generateBtn.disabled = true;
        }
    }

    function clearImage() {
        setImagePreview("");
    }

    function uploadProductFile(file) {
        const allowedTypes = ["image/png", "image/jpeg", "image/jpg", "image/webp"];
        if (!allowedTypes.includes(file.type.toLowerCase())) {
            window.App.showToast("Unsupported format. Use PNG, JPG, JPEG, or WEBP.", "error");
            return;
        }
        if (file.size > 16 * 1024 * 1024) {
            window.App.showToast("File exceeds 16 MB maximum limit.", "error");
            return;
        }

        els.progressWrap.classList.add("active");
        els.progressFill.style.width = "10%";
        els.progressLabel.textContent = "Uploading image...";

        const fd = new FormData();
        fd.append("image", file);

        const xhr = new XMLHttpRequest();
        xhr.open("POST", "/api/ai/upload-image", true);
        xhr.setRequestHeader("X-CSRF-Token", window.App.getCsrfToken());
        xhr.withCredentials = true;

        xhr.upload.onprogress = (ev) => {
            if (ev.lengthComputable) {
                const pct = Math.min(95, Math.round((ev.loaded / ev.total) * 100));
                els.progressFill.style.width = `${pct}%`;
                els.progressLabel.textContent = `Uploading (${pct}%)...`;
            }
        };

        xhr.onload = () => {
            els.progressWrap.classList.remove("active");
            try {
                const data = JSON.parse(xhr.responseText || "{}");
                if (xhr.status >= 200 && xhr.status < 300 && data.success) {
                    const meta = data.image_metadata || {};
                    const dims = meta.width && meta.height ? ` (${meta.width}x${meta.height})` : "";
                    setImagePreview(data.image_path, `${file.name}${dims}`);
                    window.App.showToast("Image uploaded", "success");
                } else {
                    window.App.showToast(data.message || "Upload failed", "error");
                }
            } catch {
                window.App.showToast("Upload failed", "error");
            }
        };

        xhr.onerror = () => {
            els.progressWrap.classList.remove("active");
            window.App.showToast("Network error during upload", "error");
        };

        xhr.send(fd);
    }

    // =========================================================================
    // AI Generation & Live 10-Stage Research Animation
    // =========================================================================
    els.generateBtn?.addEventListener("click", () => runGeneration({ forceRegenerate: false }));
    els.retryGenBtn?.addEventListener("click", () => runGeneration({ forceRegenerate: true }));
    els.regenerateAllBtn?.addEventListener("click", () => runGeneration({ forceRegenerate: true }));
    els.cancelGenBtn?.addEventListener("click", () => {
        if (state.abortController) state.abortController.abort();
    });

    document.getElementById("retryWithHintsBtn")?.addEventListener("click", () => {
        runGeneration({
            forceRegenerate: true,
            brand: document.getElementById("manualBrandInput")?.value.trim() || "",
            model_number: document.getElementById("manualModelInput")?.value.trim() || "",
            barcode: document.getElementById("manualBarcodeInput")?.value.trim() || "",
            product_url: document.getElementById("manualUrlInput")?.value.trim() || "",
        });
    });

    document.getElementById("uploadPackagingBtn")?.addEventListener("click", () => els.fileInput?.click());
    document.getElementById("useGenericFallbackBtn")?.addEventListener("click", () => {
        runGeneration({ useGenericFallback: true });
    });

    async function runGeneration(opts = {}) {
        if (!state.imagePath || state.isGenerating) return;
        state.isGenerating = true;
        state.abortController = new AbortController();

        const candPanel = document.getElementById("candidateSelectionPanel");
        if (candPanel) candPanel.style.display = "none";
        const notProdPanel = document.getElementById("notProductPanel");
        if (notProdPanel) notProdPanel.style.display = "none";
        els.errorBox.style.display = "none";
        els.confirmBanner.classList.remove("active");
        els.emptyState.style.display = "none";
        els.editorSections.style.display = "none";

        const jobId = `job_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
        const progressFill = document.getElementById("researchProgressFill");
        const stageCountEl = document.getElementById("skeletonStageCount");

        els.scanOverlay.classList.add("active");
        els.scanStatusPill.textContent = "Analysing product image";
        els.skeleton.classList.add("active");
        els.skeletonStatusText.textContent = "Analysing product image";
        if (stageCountEl) stageCountEl.textContent = "Stage 1 of 10";
        if (progressFill) progressFill.style.width = "10%";
        els.generateBtn.disabled = true;
        els.cancelGenBtn.style.display = "inline-flex";

        const pollTimer = setInterval(async () => {
            if (!state.isGenerating) return;
            try {
                const pr = await window.App.apiFetch(`/api/ai/progress/${encodeURIComponent(jobId)}`);
                if (pr.ok) {
                    const pdata = await pr.json();
                    const st = Number(pdata.stage || 1);
                    const lbl = pdata.label || "Analysing product image";
                    els.scanStatusPill.textContent = lbl;
                    els.skeletonStatusText.textContent = lbl;
                    if (stageCountEl) stageCountEl.textContent = `Stage ${st} of ${pdata.total_stages || 10}`;
                    if (progressFill) progressFill.style.width = `${Math.min(100, st * 10)}%`;
                }
            } catch {}
        }, 450);

        try {
            const bodyPayload = {
                image_path: state.imagePath,
                job_id: jobId,
                instructions: document.getElementById("additionalInstructions")?.value.trim() || "",
                force_regenerate: Boolean(opts.forceRegenerate),
                brand: opts.brand || document.getElementById("manualBrandInput")?.value.trim() || "",
                model_number: opts.model_number || document.getElementById("manualModelInput")?.value.trim() || "",
                barcode: opts.barcode || document.getElementById("manualBarcodeInput")?.value.trim() || "",
                product_url: opts.product_url || document.getElementById("manualUrlInput")?.value.trim() || "",
                selected_candidate: opts.selectedCandidate || null,
                research_session_id: opts.selectedCandidate ? state.researchSessionId : "",
                use_generic_fallback: Boolean(opts.useGenericFallback),
            };

            const res = await window.App.apiFetch("/api/ai/generate", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                signal: state.abortController.signal,
                body: JSON.stringify(bodyPayload),
            });
            const data = await res.json();
            clearInterval(pollTimer);

            if (!res.ok || !data.success) {
                throw new Error(data.message || "AI generation failed.");
            }

            if (data.not_a_product) {
                els.skeleton.classList.remove("active");
                const npPanel = document.getElementById("notProductPanel");
                const npReason = document.getElementById("notProductReason");
                if (npReason) npReason.textContent = data.reason || "The uploaded image does not appear to be a product. Please upload a photo of a product.";
                if (npPanel) npPanel.style.display = "block";
                enableEditorActions(false);
                return;
            }

            if (data.needs_candidate_selection || data.needs_manual_recovery) {
                state.researchSessionId = data.research_session_id || "";
                renderCandidatePanel(data);
                return;
            }

            pushUndoSnapshot();
            populateEditorFields(data.product);
            revealSectionsSequentially();
            els.confirmBanner.classList.add("active");
            if (data.product?.fallback_notice) {
                window.App.showToast(data.product.fallback_notice, "info");
            }
            enableEditorActions(true);
        } catch (err) {
            clearInterval(pollTimer);
            els.skeleton.classList.remove("active");
            if (err.name === "AbortError") {
                window.App.showToast("Generation cancelled", "info");
                if (!els.editorSections.dataset.populated) {
                    els.emptyState.style.display = "block";
                } else {
                    els.editorSections.style.display = "flex";
                }
            } else {
                els.errorText.textContent = err.message || "Unable to generate product details.";
                els.errorBox.style.display = "block";
                if (!els.editorSections.dataset.populated) {
                    els.emptyState.style.display = "block";
                }
            }
        } finally {
            clearInterval(pollTimer);
            state.isGenerating = false;
            state.abortController = null;
            els.scanOverlay.classList.remove("active");
            els.skeleton.classList.remove("active");
            els.generateBtn.disabled = !state.imagePath;
            els.cancelGenBtn.style.display = "none";
        }
    }

    function renderCandidatePanel(data) {
        els.skeleton.classList.remove("active");
        const panel = document.getElementById("candidateSelectionPanel");
        const titleEl = document.getElementById("candidatePanelTitle");
        const subEl = document.getElementById("candidatePanelSubtitle");
        const badgeEl = document.getElementById("candidateMatchBadge");
        const listEl = document.getElementById("candidateCardsList");
        if (!panel || !listEl) return;

        const conf = data.match_confidence || "LOW";
        if (badgeEl) badgeEl.textContent = `${conf} CONFIDENCE`;
        if (titleEl) titleEl.textContent = data.needs_candidate_selection ? "Select Exact Matching Product" : "Confirm Product Identity";
        if (subEl) subEl.textContent = data.reasoning || "Select a matching product variant below or enter details manually.";

        const cands = data.candidates || [];
        listEl.innerHTML = cands.length ? cands.map((c, idx) => `
            <div class="candidate-row">
                <div>
                    <div style="font-weight:600;font-size:13.5px;">${window.App.escapeHtml(c.brand || "")} ${window.App.escapeHtml(c.product_name || "")}</div>
                    <div style="font-size:12px;color:var(--text-secondary);">
                        ${c.model_number ? `Model: ${window.App.escapeHtml(c.model_number)} &bull; ` : ""}
                        ${c.variant ? `Variant: ${window.App.escapeHtml(c.variant)} &bull; ` : ""}
                        Price: ${window.App.escapeHtml(c.price || "Price unavailable")} &bull;
                        Source: ${window.App.escapeHtml(c.source_website || "Web")}
                    </div>
                </div>
                <div style="display:flex;align-items:center;gap:8px;">
                    <span class="status-badge">${window.App.escapeHtml(c.match_confidence || "MEDIUM")}</span>
                    <button type="button" class="btn btn-primary btn-sm select-cand-btn" data-idx="${idx}">Select Product</button>
                </div>
            </div>
        `).join("") : `<div class="field-hint">No exact commercial matches were confirmed automatically. Enter brand/model/URL below or generate a generic catalog.</div>`;

        listEl.querySelectorAll(".select-cand-btn").forEach(btn => {
            btn.addEventListener("click", () => {
                const idx = parseInt(btn.getAttribute("data-idx"), 10);
                if (cands[idx]) {
                    runGeneration({ selectedCandidate: cands[idx] });
                }
            });
        });

        const ident = data.identification || {};
        if (ident.brand_name && ident.brand_name !== "Unspecified") {
            const bInp = document.getElementById("manualBrandInput");
            if (bInp && !bInp.value) bInp.value = ident.brand_name;
        }
        if (ident.model_number) {
            const mInp = document.getElementById("manualModelInput");
            if (mInp && !mInp.value) mInp.value = ident.model_number;
        }
        if (ident.barcode_gtin) {
            const bcInp = document.getElementById("manualBarcodeInput");
            if (bcInp && !bcInp.value) bcInp.value = ident.barcode_gtin;
        }

        panel.style.display = "block";
    }

    document.getElementById("uploadProductPhotoBtn")?.addEventListener("click", () => {
        const npPanel = document.getElementById("notProductPanel");
        if (npPanel) npPanel.style.display = "none";
        els.fileInput.click();
    });

    function revealSectionsSequentially() {
        els.skeleton.classList.remove("active");
        els.emptyState.style.display = "none";
        els.editorSections.style.display = "flex";
        els.editorSections.dataset.populated = "1";

        const sections = [...document.querySelectorAll(".reveal-section")];
        sections.forEach(s => s.classList.remove("is-visible"));
        sections.forEach((sec, idx) => {
            setTimeout(() => sec.classList.add("is-visible"), idx * 75);
        });
    }

    // =========================================================================
    // Targeted Section Regeneration (Preserves Manual Edits)
    // =========================================================================
    document.querySelectorAll("[data-regen-section]").forEach(btn => {
        btn.addEventListener("click", async () => {
            const section = btn.getAttribute("data-regen-section");
            const origText = btn.textContent;
            btn.disabled = true;
            btn.textContent = "Regenerating...";
            try {
                const payload = collectProductPayload("draft");
                const res = await window.App.apiFetch("/api/ai/regenerate-section", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        section,
                        product: payload,
                        image_path: state.imagePath,
                        instructions: document.getElementById("additionalInstructions")?.value.trim() || ""
                    })
                });
                const data = await res.json();
                if (!res.ok || !data.success) {
                    throw new Error(data.message || "Section regeneration failed");
                }
                pushUndoSnapshot();
                applySectionUpdate(section, data.data || {});
                window.App.showToast(`Regenerated ${section} section`, "success");
            } catch (err) {
                window.App.showToast(err.message || "Failed to regenerate section", "error");
            } finally {
                btn.disabled = false;
                btn.textContent = origText;
            }
        });
    });

    function applySectionUpdate(section, d) {
        if (section === "basic") {
            if (d.product_name) document.getElementById("fProductName").value = d.product_name;
            if (d.product_title) document.getElementById("fProductTitle").value = d.product_title;
            if (d.category) document.getElementById("fCategory").value = d.category;
            if (d.subcategory !== undefined) document.getElementById("fSubcategory").value = d.subcategory || "";
            if (d.brand) document.getElementById("fBrand").value = d.brand;
            if (d.product_type !== undefined) document.getElementById("fProductType").value = d.product_type || "";
        } else if (section === "description") {
            if (d.short_description) document.getElementById("fShortDesc").value = d.short_description;
            if (d.description) document.getElementById("fDescription").value = d.description;
            if (Array.isArray(d.features)) renderSimpleList("featuresList", d.features, "Feature...");
            if (Array.isArray(d.selling_points)) renderSimpleList("highlightsList", d.selling_points, "Highlight...");
            if (Array.isArray(d.use_cases) || Array.isArray(d.benefits)) {
                renderSimpleList("useCasesList", [...(d.benefits || []), ...(d.use_cases || [])], "Benefit or use case...");
            }
        } else if (section === "attributes") {
            ["color", "material", "pattern", "style", "shape", "finish"].forEach(k => {
                const map = { color: "fColor", material: "fMaterial", pattern: "fPattern", style: "fStyle", shape: "fShape", finish: "fFinish" };
                if (d[k] !== undefined) document.getElementById(map[k]).value = d[k] || "";
            });
            if (d.specifications && typeof d.specifications === "object") {
                renderSpecsList(d.specifications);
            }
        } else if (section === "seo") {
            if (d.seo_title) document.getElementById("fSeoTitle").value = d.seo_title;
            if (d.seo_description) document.getElementById("fSeoDesc").value = d.seo_description;
            if (d.image_alt_text) document.getElementById("fImageAlt").value = d.image_alt_text;
            if (d.url_slug) document.getElementById("fUrlSlug").value = d.url_slug;
            if (Array.isArray(d.tags)) { state.tags = d.tags; renderTags(); }
            if (Array.isArray(d.search_keywords)) document.getElementById("fSearchKeywords").value = d.search_keywords.join(", ");
        }
    }

    // =========================================================================
    // Populate, Collect, Undo & Copy
    // =========================================================================
    function populateEditorFields(p) {
        const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v || ""; };
        setVal("fProductName", p.product_name);
        setVal("fProductTitle", p.product_title || p.product_name);
        setVal("fCategory", p.category);
        setVal("fSubcategory", p.subcategory);
        setVal("fProductType", p.product_type);
        setVal("fBrand", p.brand);
        setVal("fManufacturer", p.manufacturer);
        setVal("fProductSeries", p.product_series);
        setVal("fModelName", p.model_name);
        setVal("fModel", p.model || p.model_number);
        setVal("fGtin", p.gtin);
        setVal("fVariant", p.product_variant);
        setVal("fStorage", p.storage_capacity);
        setVal("fCountry", p.country_of_origin);
        setVal("fPrice", p.selling_price || p.price);
        setVal("fMrp", p.mrp || "Price unavailable");
        setVal("fSellingPrice", p.selling_price || p.price || "Price unavailable");
        setVal("fLowestPrice", p.lowest_verified_price || p.selling_price || "Price unavailable");
        setVal("fDiscountPct", p.discount_pct);
        setVal("fAvailability", p.availability);
        setVal("fUserSellingPrice", p.user_selling_price);
        setVal("fDimensions", p.dimensions);
        setVal("fWeight", p.weight);
        setVal("fPackageContents", (p.package_contents || []).join(", "));
        setVal("fWarranty", p.warranty_info);
        setVal("fShortDesc", p.short_description);
        setVal("fDescription", p.description);
        setVal("fColor", p.color || p.color_variant);
        setVal("fMaterial", p.material);
        setVal("fPattern", p.pattern);
        setVal("fStyle", p.style);
        setVal("fShape", p.shape);
        setVal("fFinish", p.finish);
        setVal("fSeoTitle", p.seo_title);
        setVal("fUrlSlug", p.url_slug);
        setVal("fSeoDesc", p.seo_description);
        setVal("fImageAlt", p.image_alt_text);
        setVal("fSearchKeywords", (p.search_keywords || []).join(", "));

        const confBadge = document.getElementById("matchConfidenceBadge");
        state.matchConfidence = p.match_confidence || "LOW";
        if (confBadge) {
            confBadge.textContent = `${state.matchConfidence} MATCH`;
            confBadge.className = `status-badge ${state.matchConfidence === "HIGH" ? "completed" : ""}`;
        }

        const priceUpd = document.getElementById("priceUpdatedLabel");
        if (priceUpd) priceUpd.textContent = p.price_last_updated ? `Checked ${p.price_last_updated}` : "";

        state.priceComparison = Array.isArray(p.price_comparison) ? p.price_comparison : [];
        const pcWrap = document.getElementById("priceComparisonWrap");
        const pcBody = document.getElementById("priceComparisonBody");
        if (pcWrap && pcBody) {
            if (state.priceComparison.length) {
                pcWrap.style.display = "block";
                pcBody.innerHTML = state.priceComparison.map(r => `
                    <tr>
                        <td><b>${window.App.escapeHtml(r.retailer || "")}</b></td>
                        <td>${window.App.escapeHtml(r.mrp || "Unavailable")}</td>
                        <td><b>${window.App.escapeHtml(r.selling_price || "Price unavailable")}</b></td>
                        <td>${window.App.escapeHtml(r.discount || "—")}</td>
                        <td>${window.App.escapeHtml(r.availability || "—")}</td>
                        <td>${r.product_link ? `<a href="${window.App.escapeHtml(r.product_link)}" target="_blank" rel="noopener noreferrer" style="color:var(--accent);">Open</a>` : "—"}</td>
                        <td>${window.App.escapeHtml(r.last_checked || "")}</td>
                    </tr>
                `).join("");
            } else {
                pcWrap.style.display = "none";
                pcBody.innerHTML = "";
            }
        }

        state.sourcesReferences = Array.isArray(p.sources_references) ? p.sources_references : [];
        state.fieldSources = p.field_sources || {};
        const srcBox = document.getElementById("sourcesList");
        if (srcBox) {
            srcBox.innerHTML = state.sourcesReferences.length ? state.sourcesReferences.map(s => `
                <div class="source-row">
                    <div>
                        <a href="${window.App.escapeHtml(s.url)}" target="_blank" rel="noopener noreferrer" style="font-weight:500;color:var(--accent);">${window.App.escapeHtml(s.title || s.url)}</a>
                        <div style="font-size:11.5px;color:var(--text-secondary);">${window.App.escapeHtml(s.url)}</div>
                    </div>
                    <span class="status-badge">${window.App.escapeHtml(s.source_type || "Reference")}</span>
                </div>
            `).join("") : `<span class="field-hint">No external sources verified (generic visual mode).</span>`;
        }
        const confBox = document.getElementById("conflictsAlert");
        if (confBox) {
            const conflicts = p.conflicts_detected || [];
            if (conflicts.length) {
                confBox.textContent = `Source specification notes: ${conflicts.join(" | ")}`;
                confBox.style.display = "block";
            } else {
                confBox.style.display = "none";
            }
        }

        state.tags = Array.isArray(p.tags) ? [...p.tags] : [];
        renderTags();
        renderSimpleList("brandFeaturesList", p.brand_claimed_features || [], "Official brand-claimed feature...");
        renderSimpleList("featuresList", p.features || [], "Feature...");
        renderSimpleList("highlightsList", p.selling_points || [], "Highlight...");
        renderSimpleList("useCasesList", [...(p.benefits || []), ...(p.use_cases || [])], "Benefit or use case...");
        renderSpecsList(p.specifications || {});
    }

    function collectProductPayload(status = "completed") {
        const getList = (id) => [...document.querySelectorAll(`#${id} input`)].map(i => i.value.trim()).filter(Boolean);
        const getVal = (id) => document.getElementById(id)?.value.trim() || "";
        const specs = {};
        document.querySelectorAll("#specsList .repeatable-row").forEach(row => {
            const k = row.querySelector(".spec-k")?.value.trim();
            const v = row.querySelector(".spec-v")?.value.trim();
            if (k) specs[k] = v || "";
        });
        const useCasesCombined = getList("useCasesList");

        return {
            product_name: getVal("fProductName"),
            product_title: getVal("fProductTitle"),
            category: getVal("fCategory") || "General",
            subcategory: getVal("fSubcategory"),
            product_type: getVal("fProductType"),
            brand: getVal("fBrand") || "Unspecified",
            manufacturer: getVal("fManufacturer"),
            product_series: getVal("fProductSeries"),
            model_name: getVal("fModelName"),
            model: getVal("fModel") || null,
            gtin: getVal("fGtin"),
            product_variant: getVal("fVariant"),
            storage_capacity: getVal("fStorage"),
            country_of_origin: getVal("fCountry"),
            price: getVal("fUserSellingPrice") || getVal("fSellingPrice") || getVal("fPrice") || "Price unavailable",
            mrp: getVal("fMrp") || "Price unavailable",
            selling_price: getVal("fSellingPrice") || "Price unavailable",
            lowest_verified_price: getVal("fLowestPrice") || "Price unavailable",
            discount_pct: getVal("fDiscountPct"),
            availability: getVal("fAvailability"),
            user_selling_price: getVal("fUserSellingPrice"),
            dimensions: getVal("fDimensions") || "Not Available",
            weight: getVal("fWeight"),
            package_contents: getVal("fPackageContents").split(",").map(s => s.trim()).filter(Boolean),
            warranty_info: getVal("fWarranty"),
            short_description: getVal("fShortDesc"),
            description: getVal("fDescription"),
            brand_claimed_features: getList("brandFeaturesList"),
            features: getList("featuresList"),
            selling_points: getList("highlightsList"),
            use_cases: useCasesCombined,
            benefits: [],
            color: getVal("fColor"),
            material: getVal("fMaterial"),
            pattern: getVal("fPattern"),
            style: getVal("fStyle"),
            shape: getVal("fShape"),
            finish: getVal("fFinish"),
            specifications: specs,
            seo_title: getVal("fSeoTitle"),
            url_slug: getVal("fUrlSlug"),
            seo_description: getVal("fSeoDesc"),
            image_alt_text: getVal("fImageAlt"),
            tags: [...state.tags],
            search_keywords: getVal("fSearchKeywords").split(",").map(s => s.trim()).filter(Boolean),
            price_comparison: state.priceComparison,
            sources_references: state.sourcesReferences,
            field_sources: state.fieldSources,
            match_confidence: state.matchConfidence,
            image_path: state.imagePath,
            status,
        };
    }

    function pushUndoSnapshot() {
        if (!els.editorSections.dataset.populated) return;
        const snap = collectProductPayload("draft");
        state.undoStack.push(snap);
        if (state.undoStack.length > 20) state.undoStack.shift();
        els.undoBtn.disabled = state.undoStack.length === 0;
    }

    document.querySelectorAll(".track-edit").forEach(inp => {
        inp.addEventListener("focus", () => { state.lastSavedSnapshot = collectProductPayload("draft"); });
        inp.addEventListener("change", () => {
            if (state.lastSavedSnapshot) {
                state.undoStack.push(state.lastSavedSnapshot);
                if (state.undoStack.length > 20) state.undoStack.shift();
                els.undoBtn.disabled = false;
                state.lastSavedSnapshot = null;
            }
        });
    });

    els.undoBtn?.addEventListener("click", () => {
        const prev = state.undoStack.pop();
        if (prev) {
            populateEditorFields(prev);
            window.App.showToast("Reverted last edit", "info");
        }
        els.undoBtn.disabled = state.undoStack.length === 0;
    });

    function enableEditorActions(enabled) {
        els.copyAllBtn.disabled = !enabled;
        els.saveDraftBtn.disabled = !enabled;
        els.saveCatalogBtn.disabled = !enabled;
        els.exportBtn.disabled = !enabled;
    }

    // Repeatable Lists & Tags
    function renderSimpleList(containerId, items, placeholder) {
        const box = document.getElementById(containerId);
        if (!box) return;
        box.innerHTML = "";
        (items.length ? items : [""]).forEach(val => appendSimpleRow(box, val, placeholder));
    }

    function appendSimpleRow(box, val = "", placeholder = "") {
        const row = document.createElement("div");
        row.className = "repeatable-row";
        row.innerHTML = `<input type="text" class="input" value="${window.App.escapeHtml(val)}" placeholder="${window.App.escapeHtml(placeholder)}"><button type="button" class="btn btn-ghost btn-sm" title="Remove">Remove</button>`;
        row.querySelector("button").addEventListener("click", () => { pushUndoSnapshot(); row.remove(); });
        box.appendChild(row);
    }

    function renderSpecsList(specs) {
        const box = document.getElementById("specsList");
        if (!box) return;
        box.innerHTML = "";
        const entries = Object.entries(specs || {});
        (entries.length ? entries : [["", ""]]).forEach(([k, v]) => appendSpecRow(box, k, v));
    }

    function appendSpecRow(box, k = "", v = "") {
        const row = document.createElement("div");
        row.className = "repeatable-row";
        row.innerHTML = `<input type="text" class="input spec-k" style="flex:1;" value="${window.App.escapeHtml(k)}" placeholder="Attribute"><input type="text" class="input spec-v" style="flex:2;" value="${window.App.escapeHtml(v)}" placeholder="Value"><button type="button" class="btn btn-ghost btn-sm">Remove</button>`;
        row.querySelector("button").addEventListener("click", () => { pushUndoSnapshot(); row.remove(); });
        box.appendChild(row);
    }

    document.getElementById("addFeatureBtn")?.addEventListener("click", () => appendSimpleRow(document.getElementById("featuresList"), "", "Feature..."));
    document.getElementById("addHighlightBtn")?.addEventListener("click", () => appendSimpleRow(document.getElementById("highlightsList"), "", "Highlight..."));
    document.getElementById("addUseCaseBtn")?.addEventListener("click", () => appendSimpleRow(document.getElementById("useCasesList"), "", "Benefit or use case..."));
    document.getElementById("addSpecBtn")?.addEventListener("click", () => appendSpecRow(document.getElementById("specsList")));

    function renderTags() {
        const wrap = document.getElementById("tagsWrap");
        const input = document.getElementById("tagInput");
        if (!wrap || !input) return;
        wrap.querySelectorAll(".tag-pill").forEach(p => p.remove());
        state.tags.forEach((tag, idx) => {
            const pill = document.createElement("span");
            pill.className = "tag-pill";
            pill.innerHTML = `${window.App.escapeHtml(tag)} <button type="button" aria-label="Remove tag">&times;</button>`;
            pill.querySelector("button").addEventListener("click", () => {
                pushUndoSnapshot();
                state.tags.splice(idx, 1);
                renderTags();
            });
            wrap.insertBefore(pill, input);
        });
    }

    document.getElementById("tagInput")?.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === ",") {
            e.preventDefault();
            const val = e.target.value.trim().replace(/,$/, "");
            if (val && !state.tags.includes(val)) {
                pushUndoSnapshot();
                state.tags.push(val);
                renderTags();
            }
            e.target.value = "";
        }
    });

    // Copy individual & Copy All
    document.querySelectorAll("[data-copy-field]").forEach(btn => {
        btn.addEventListener("click", async () => {
            const el = document.getElementById(btn.getAttribute("data-copy-field"));
            if (!el) return;
            await navigator.clipboard.writeText(el.value || "");
            window.App.showToast("Copied to clipboard", "success");
        });
    });

    async function copyFullProductText() {
        const p = collectProductPayload("completed");
        const text = [
            `Product Name: ${p.product_name}`,
            `Title: ${p.product_title}`,
            `Category: ${p.category}${p.subcategory ? " / " + p.subcategory : ""}`,
            `Brand: ${p.brand}`,
            `Short Description: ${p.short_description}`,
            `Description:\n${p.description}`,
            `Key Features:\n${p.features.map(f => "- " + f).join("\n")}`,
            `Attributes: ${Object.entries(p.specifications).map(([k, v]) => `${k}: ${v}`).join(" | ")}`,
            `SEO Title: ${p.seo_title}`,
            `Meta Description: ${p.seo_description}`,
            `Tags: ${p.tags.join(", ")}`
        ].join("\n\n");
        await navigator.clipboard.writeText(text);
        window.App.showToast("Complete product details copied", "success");
    }

    els.copyAllBtn?.addEventListener("click", copyFullProductText);

    // =========================================================================
    // Save & Export
    // =========================================================================
    els.saveDraftBtn?.addEventListener("click", () => saveProduct("draft"));
    els.saveCatalogBtn?.addEventListener("click", () => saveProduct("completed"));

    async function saveProduct(status) {
        const payload = collectProductPayload(status);
        if (!payload.product_name) {
            window.App.showToast("Product name is required", "error");
            return false;
        }
        const btn = status === "draft" ? els.saveDraftBtn : els.saveCatalogBtn;
        const orig = btn.textContent;
        btn.disabled = true;
        btn.textContent = "Saving...";
        try {
            const url = state.productId ? `/api/products/${state.productId}` : "/api/products";
            const method = state.productId ? "PUT" : "POST";
            const res = await window.App.apiFetch(url, {
                method,
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload)
            });
            const data = await res.json();
            if (!res.ok || !data.success) throw new Error(data.message || "Save failed");
            if (data.id) state.productId = data.id;
            window.App.showToast(status === "draft" ? "Saved as draft" : "Saved to catalog", "success");
            return true;
        } catch (err) {
            window.App.showToast(err.message || "Save failed", "error");
            return false;
        } finally {
            btn.disabled = false;
            btn.textContent = orig;
        }
    }

    els.exportBtn?.addEventListener("click", () => window.App.openModal("exportModal"));
    document.getElementById("confirmExportBtn")?.addEventListener("click", async () => {
        const fmt = document.getElementById("exportFormatSelect").value;
        const fields = [...document.querySelectorAll(".export-field-chk:checked")].map(c => c.value);
        if (fmt === "clipboard") {
            await copyFullProductText();
            window.App.closeModal("exportModal");
            return;
        }
        if (!state.productId) {
            const ok = await saveProduct("completed");
            if (!ok) return;
        } else {
            await saveProduct("completed");
        }
        const qs = new URLSearchParams();
        if (fields.length) qs.set("fields", fields.join(","));
        if (fmt === "pdf") {
            window.location.href = `/api/export/pdf/${state.productId}?${qs.toString()}`;
        } else {
            qs.set("ids", String(state.productId));
            window.location.href = `/api/export/${fmt}?${qs.toString()}`;
        }
        window.App.closeModal("exportModal");
    });

    // Load existing product if opened from My Catalog -> Edit / Regenerate
    if (state.productId) {
        (async () => {
            try {
                const res = await window.App.apiFetch(`/api/products/${state.productId}`);
                const data = await res.json();
                if (res.ok && data.success && data.product) {
                    const p = data.product;
                    if (p.image_path) setImagePreview(p.image_path, "Loaded from catalog");
                    populateEditorFields(p);
                    revealSectionsSequentially();
                    enableEditorActions(true);
                }
            } catch {
                window.App.showToast("Could not load product", "error");
            }
        })();
    }
});
