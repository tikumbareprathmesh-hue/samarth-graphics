// Samarth Graphics — Administration Workspace Interactions (Phases 06 & 07)

import { initVideoPlaybackManager } from "./video_manager.js";

function initPasswordToggles() {
    const toggles = document.querySelectorAll("[data-toggle-password]");
    toggles.forEach((btn) => {
        btn.addEventListener("click", () => {
            const targetId = btn.getAttribute("data-toggle-password");
            if (!targetId) return;
            const input = document.getElementById(targetId);
            if (!input) return;

            const isHidden = input.getAttribute("type") === "password";
            input.setAttribute("type", isHidden ? "text" : "password");
            btn.setAttribute("data-visible", isHidden ? "true" : "false");
            btn.setAttribute("aria-pressed", isHidden ? "true" : "false");
            btn.setAttribute(
                "aria-label",
                isHidden ? "Hide password" : "Show password"
            );
        });
    });
}

function initAdminSidebar() {
    const shell = document.querySelector("[data-admin-shell]");
    if (!shell) return;

    const openBtn = document.querySelector("[data-admin-menu-open]");
    const closeBtn = document.querySelector("[data-admin-menu-close]");
    const backdrop = document.querySelector("[data-admin-backdrop]");
    const collapseBtn = document.querySelector("[data-sidebar-collapse]");

    const setDrawer = (open) => {
        shell.setAttribute("data-drawer-open", open ? "true" : "false");
        if (openBtn) {
            openBtn.setAttribute("aria-expanded", open ? "true" : "false");
        }
        if (!open && openBtn) {
            openBtn.focus();
        } else if (open && closeBtn) {
            closeBtn.focus();
        }
    };

    if (openBtn) {
        openBtn.addEventListener("click", () => setDrawer(true));
    }
    if (closeBtn) {
        closeBtn.addEventListener("click", () => setDrawer(false));
    }
    if (backdrop) {
        backdrop.addEventListener("click", () => setDrawer(false));
    }

    document.addEventListener("keydown", (event) => {
        if (
            event.key === "Escape" &&
            shell.getAttribute("data-drawer-open") === "true"
        ) {
            setDrawer(false);
        }
    });

    if (collapseBtn) {
        collapseBtn.addEventListener("click", () => {
            const isCollapsed =
                shell.getAttribute("data-sidebar-collapsed") === "true";
            const nextCollapsed = !isCollapsed;
            shell.setAttribute(
                "data-sidebar-collapsed",
                nextCollapsed ? "true" : "false"
            );
            collapseBtn.setAttribute(
                "aria-expanded",
                nextCollapsed ? "false" : "true"
            );
        });
    }
}

function initDashboardDateFilters() {
    const rangeSelect = document.querySelector("[data-range-select]");
    const customGroup = document.querySelector("[data-custom-dates]");
    if (!rangeSelect || !customGroup) return;

    const syncVisibility = () => {
        const isCustom = rangeSelect.value === "custom";
        customGroup.hidden = !isCustom;
    };

    rangeSelect.addEventListener("change", syncVisibility);
    syncVisibility();
}

function initConfirmForms() {
    document.querySelectorAll("form[data-confirm]").forEach((form) => {
        form.addEventListener("submit", (event) => {
            const message = form.getAttribute("data-confirm");
            if (message && !window.confirm(message)) {
                event.preventDefault();
            }
        });
    });
}

function initAutoSlug() {
    const source = document.querySelector("[data-slug-source]");
    const target = document.querySelector("[data-slug-target]");
    if (!source || !target) return;

    if (target.value.trim().length > 0) {
        target.setAttribute("data-slug-edited", "true");
    }

    target.addEventListener("input", () => {
        target.setAttribute(
            "data-slug-edited",
            target.value.trim().length > 0 ? "true" : "false"
        );
    });

    source.addEventListener("input", () => {
        if (target.getAttribute("data-slug-edited") === "true") return;
        const slug = source.value
            .toLowerCase()
            .replace(/[^a-z0-9]+/g, "-")
            .replace(/^-+|-+$/g, "")
            .slice(0, 140);
        target.value = slug;
    });
}

function initGalleryDragReorder() {
    const grid = document.querySelector("[data-gallery-list]");
    if (!grid) return;

    const reorderUrl = grid.getAttribute("data-reorder-url");
    const csrfMeta = document.querySelector('meta[name="csrf-token"]');
    const statusNote = document.querySelector("[data-reorder-status]");
    let draggedCard = null;

    const persistOrder = async () => {
        if (!reorderUrl || !csrfMeta) return;
        const ids = Array.from(grid.querySelectorAll("[data-media-id]"))
            .map((el) => parseInt(el.getAttribute("data-media-id") || "", 10))
            .filter((num) => !Number.isNaN(num));

        try {
            const res = await fetch(reorderUrl, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": csrfMeta.getAttribute("content") || "",
                },
                body: JSON.stringify({ order: ids }),
            });
            if (res.ok && statusNote) {
                statusNote.textContent = "Gallery display order saved.";
                statusNote.hidden = false;
            }
        } catch (_err) {
            if (statusNote) {
                statusNote.textContent = "Could not persist order automatically; use Move buttons.";
                statusNote.hidden = false;
            }
        }
    };

    grid.querySelectorAll("[data-media-id]").forEach((card) => {
        card.addEventListener("dragstart", () => {
            draggedCard = card;
        });
        card.addEventListener("dragend", () => {
            grid.querySelectorAll("[data-media-id]").forEach((c) => {
                c.classList.remove("is-drag-over");
            });
            draggedCard = null;
        });
        card.addEventListener("dragover", (event) => {
            event.preventDefault();
            if (draggedCard && draggedCard !== card) {
                card.classList.add("is-drag-over");
            }
        });
        card.addEventListener("dragleave", () => {
            card.classList.remove("is-drag-over");
        });
        card.addEventListener("drop", (event) => {
            event.preventDefault();
            card.classList.remove("is-drag-over");
            if (!draggedCard || draggedCard === card) return;

            const cards = Array.from(grid.querySelectorAll("[data-media-id]"));
            const fromIndex = cards.indexOf(draggedCard);
            const toIndex = cards.indexOf(card);
            if (fromIndex < toIndex) {
                card.after(draggedCard);
            } else {
                card.before(draggedCard);
            }
            persistOrder();
        });
    });
}

function initPostUpload() {
    const form = document.querySelector("[data-post-form]");
    if (!form) return;

    const zone = form.querySelector("[data-upload-zone]");
    const preview = form.querySelector("[data-upload-preview]");
    const status = form.querySelector("[data-upload-status]");
    const progress = form.querySelector("[data-upload-progress]");
    const typeValue = form.querySelector("[data-post-type-value]");
    const coverIndex = form.querySelector("[data-cover-index]");
    const browseButton = form.querySelector(".upload-post-browse");
    const titleText = zone && zone.querySelector("[data-upload-title]");
    const helpText = zone && zone.querySelector("[data-upload-help]");
    const mediaInstruction = form.querySelector("[data-media-instruction]");
    const videoInput = form.querySelector('[data-upload-input="video"]');
    const imageInput = form.querySelector('[data-upload-input="image"]');
    const thumbnailUpload = form.querySelector("[data-thumbnail-upload]");
    const thumbnailPreview = form.querySelector("[data-thumbnail-preview]");
    const videoAdvanced = form.querySelector("[data-video-advanced]");
    const formError = form.querySelector("[data-form-error]");
    const typeRadios = Array.from(form.querySelectorAll("[data-post-type-radio]"));
    if (!zone || !preview || !videoInput || !imageInput || !typeValue) return;

    let activeType = typeRadios.find((radio) => radio.checked)?.value || typeValue.value || "image";
    let activeInput = activeType === "video" ? videoInput : imageInput;
    const imageInputUnavailable = imageInput.hasAttribute("disabled");
    const acceptedExtensions = {
        image: new Set(["jpg", "jpeg", "png", "webp"]),
        video: new Set(["mp4", "webm", "mov"]),
    };

    const formatSize = (bytes) => {
        if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
        return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
    };

    const setActiveType = (type) => {
        activeType = type === "video" ? "video" : "image";
        activeInput = activeType === "video" ? videoInput : imageInput;
        typeValue.value = activeType;
        zone.dataset.uploadKind = activeType;
        zone.dataset.maxBytes = activeType === "video"
            ? zone.dataset.videoMaxBytes
            : zone.dataset.imageMaxBytes;
        videoInput.disabled = activeType !== "video";
        imageInput.disabled = imageInputUnavailable;

        const imageUnavailable = activeType === "image" && imageInput.disabled;
        const maxMegabytes = Math.round(
            (Number(activeType === "video" ? zone.dataset.videoMaxBytes : zone.dataset.imageMaxBytes) || 0) / 1048576
        );
        const maxFiles = Number(zone.dataset.maxFiles) || 10;
        if (titleText) {
            titleText.textContent = imageUnavailable
                ? "Manage this post's images"
                : activeType === "video"
                    ? "Choose a video to upload"
                    : "Choose image or images to upload";
        }
        if (helpText) {
            helpText.textContent = imageUnavailable
                ? "Use Manage media to add, replace or remove images and choose a cover."
                : activeType === "video"
                    ? `Select one MP4, WebM or MOV video, up to ${maxMegabytes} MB.`
                    : `Select up to ${maxFiles} JPG, JPEG, PNG or WebP images, up to ${maxMegabytes} MB each. The first is the cover by default; you can choose another.`;
        }
        if (mediaInstruction) {
            mediaInstruction.textContent = activeType === "video"
                ? "Upload one video. Add an optional custom cover image below."
                : "Upload a main image. You can add a gallery and choose its cover.";
        }
        if (browseButton) browseButton.hidden = imageUnavailable;
        if (browseButton) browseButton.htmlFor = activeInput.id;
        if (thumbnailUpload) thumbnailUpload.hidden = activeType !== "video" || imageInputUnavailable;
        if (videoAdvanced) videoAdvanced.hidden = activeType !== "video";
        form.querySelectorAll("[data-post-type-option]").forEach((option) => {
            const radio = option.querySelector("[data-post-type-radio]");
            option.classList.toggle("is-selected", Boolean(radio && radio.checked));
        });
        preview.replaceChildren();
        if (thumbnailPreview) thumbnailPreview.replaceChildren();
        renderFiles(activeInput, activeType, preview);
        if (activeType === "video" && thumbnailPreview) {
            renderFiles(imageInput, "image", thumbnailPreview);
        }
    };

    const renderFiles = (input = activeInput, kind = activeType, target = preview) => {
        target.replaceChildren();
        const files = Array.from(input.files || []);
        const maxBytes = Number(kind === "video" ? zone.dataset.videoMaxBytes : zone.dataset.imageMaxBytes) || 0;
        const maxFiles = Number(zone.dataset.maxFiles) || 10;
        const invalid = files.find((file) => {
            const extension = file.name.split(".").pop().toLowerCase();
            return !acceptedExtensions[kind].has(extension) || (maxBytes > 0 && file.size > maxBytes);
        });
        if (invalid || (kind === "image" && files.length > maxFiles) || (kind === "video" && files.length > 1)) {
            const message = invalid
                ? `${invalid.name}: unsupported format or file exceeds the upload limit.`
                : `Select no more than ${kind === "video" ? 1 : maxFiles} file${kind === "video" ? "" : "s"}.`;
            if (status) status.textContent = message;
            input.setAttribute("aria-invalid", "true");
        } else {
            input.removeAttribute("aria-invalid");
            if (status) status.textContent = files.length ? `${files.length} file${files.length === 1 ? "" : "s"} ready.` : "";
        }

        files.forEach((file, index) => {
            const card = document.createElement("article");
            card.className = "post-upload-file";
            const objectUrl = URL.createObjectURL(file);
            const media = document.createElement(kind === "video" ? "video" : "img");
            media.src = objectUrl;
            media.alt = kind === "image" ? file.name : "";
            if (kind === "video") {
                media.controls = true;
                media.preload = "metadata";
            }
            media.addEventListener(kind === "video" ? "loadeddata" : "load", () => URL.revokeObjectURL(objectUrl), { once: true });

            const info = document.createElement("div");
            info.className = "post-upload-file-info";
            const fileName = document.createElement("strong");
            fileName.textContent = file.name;
            const fileSize = document.createElement("span");
            fileSize.textContent = formatSize(file.size);
            const controls = document.createElement("div");
            controls.className = "post-upload-controls";
            if (kind === "image") {
                const coverLabel = document.createElement("label");
                const coverRadio = document.createElement("input");
                coverRadio.type = "radio";
                coverRadio.name = "preview_cover";
                coverRadio.checked = Number(coverIndex.value || 0) === index;
                coverRadio.addEventListener("change", () => {
                    coverIndex.value = String(index);
                });
                coverLabel.append(coverRadio, document.createTextNode("Cover"));
                controls.appendChild(coverLabel);
            }
            const removeButton = document.createElement("button");
            removeButton.type = "button";
            removeButton.textContent = "Remove";
            removeButton.addEventListener("click", () => {
                const transfer = new DataTransfer();
                files.forEach((item, itemIndex) => {
                    if (itemIndex !== index) transfer.items.add(item);
                });
                input.files = transfer.files;
                if (kind === "image" && Number(coverIndex.value || 0) >= transfer.files.length) {
                    coverIndex.value = String(Math.max(0, transfer.files.length - 1));
                } else if (kind === "image" && Number(coverIndex.value || 0) > index) {
                    coverIndex.value = String(Number(coverIndex.value) - 1);
                } else if (kind === "image" && Number(coverIndex.value || 0) === index) {
                    coverIndex.value = "0";
                }
                renderFiles(input, kind, target);
            });
            controls.appendChild(removeButton);
            info.append(fileName, fileSize, controls);
            card.append(media, info);
            preview.appendChild(card);
        });
    };

    const assignFiles = (input, incomingFiles) => {
        const transfer = new DataTransfer();
        Array.from(incomingFiles || []).forEach((file) => transfer.items.add(file));
        input.files = transfer.files;
        input.dispatchEvent(new Event("change", { bubbles: true }));
    };

    videoInput.addEventListener("change", () => renderFiles(videoInput, "video", preview));
    imageInput.addEventListener("change", () => {
        if (activeType === "video" && thumbnailPreview) {
            renderFiles(imageInput, "image", thumbnailPreview);
        } else {
            renderFiles(imageInput, "image", preview);
        }
    });
    zone.addEventListener("dragover", (event) => {
        if (activeInput.disabled) return;
        event.preventDefault();
        zone.classList.add("is-dragging");
    });
    zone.addEventListener("dragleave", (event) => {
        if (!zone.contains(event.relatedTarget)) zone.classList.remove("is-dragging");
    });
    zone.addEventListener("drop", (event) => {
        event.preventDefault();
        zone.classList.remove("is-dragging");
        if (activeInput.disabled) return;
        assignFiles(activeInput, event.dataTransfer.files);
    });

    typeRadios.forEach((radio) => {
        radio.addEventListener("change", () => {
            if (radio.checked) setActiveType(radio.value);
        });
    });

    const updateLanguageStatus = () => {
        ["en", "mr"].forEach((language) => {
            const title = form.querySelector(`[data-language-title="${language}"]`);
            const caption = form.querySelector(`[data-language-caption="${language}"]`);
            const statusNode = form.querySelector(`[data-language-status="${language}"]`);
            if (!title || !caption || !statusNode) return;
            const hasContent = Boolean(title.value.trim() || caption.value.trim());
            statusNode.textContent = language === "mr" && !hasContent
                ? "Optional"
                : title.value.trim()
                    ? "Ready"
                    : hasContent
                        ? "Incomplete"
                        : "Required";
            statusNode.classList.toggle("is-incomplete", hasContent && !title.value.trim());
        });
    };
    form.querySelectorAll("[data-language-title], [data-language-caption]").forEach((field) => {
        field.addEventListener("input", updateLanguageStatus);
    });
    updateLanguageStatus();

    form.querySelectorAll("[data-language-tab]").forEach((tab) => {
        tab.addEventListener("click", () => {
            const language = tab.dataset.languageTab;
            form.querySelectorAll("[data-language-tab]").forEach((item) => {
                const active = item === tab;
                item.classList.toggle("is-active", active);
                item.setAttribute("aria-selected", active ? "true" : "false");
            });
            form.querySelectorAll("[data-language-panel]").forEach((panel) => {
                panel.hidden = panel.dataset.languagePanel !== language;
            });
        });
    });

    setActiveType(activeType);
    form.addEventListener("submit", (event) => {
        const submitAction = event.submitter && event.submitter.value;
        const title = form.querySelector('[data-language-title="en"]');
        const category = form.querySelector("[data-required-category]");
        const imageFiles = Array.from(imageInput.files || []);
        const videoFiles = Array.from(videoInput.files || []);
        let error = "";
        if (!title || !title.value.trim()) {
            error = "Add an English post title to continue.";
            if (title) title.focus();
        } else if (!category || !category.value) {
            error = "Choose a category to continue.";
            if (category) category.focus();
        } else if (submitAction === "publish") {
            const hasExistingMedia = activeType === "video"
                ? zone.dataset.existingVideo === "true"
                : zone.dataset.existingImage === "true";
            const hasUploadedMedia = activeType === "video"
                ? videoFiles.length > 0 || Boolean(form.querySelector('[name="external_embed_url"]')?.value.trim())
                : imageFiles.length > 0;
            if (!hasUploadedMedia && !hasExistingMedia) {
                error = activeType === "video"
                    ? "Add a video before publishing this post."
                    : "Add at least one image before publishing this post.";
            }
        }
        if (!error && (activeInput.hasAttribute("aria-invalid") || (activeType === "video" && imageInput.hasAttribute("aria-invalid")))) {
            error = "Choose a supported file within the upload size limit.";
        }
        if (error) {
            event.preventDefault();
            if (formError) {
                formError.textContent = error;
                formError.hidden = false;
            }
            return;
        }
        if (formError) formError.hidden = true;
        event.preventDefault();
        const formData = new FormData(form);
        if (event.submitter && event.submitter.name) {
            formData.append(event.submitter.name, event.submitter.value);
        }
        const status = form.querySelector("[data-upload-status]");
        const progressBar = form.querySelector("[data-progress-bar]");
        if (status) status.textContent = "Preparing your post...";
        if (progress) {
            progress.classList.add("is-determinate");
            progress.setAttribute("aria-busy", "true");
            progress.setAttribute("aria-hidden", "false");
        }
        form.querySelectorAll('button[type="submit"]').forEach((button) => {
            button.disabled = true;
            button.setAttribute("aria-busy", "true");
        });

        const request = new XMLHttpRequest();
        request.open("POST", form.action || window.location.href);
        request.upload.addEventListener("progress", (uploadEvent) => {
            if (!uploadEvent.lengthComputable) {
                if (status) status.textContent = "Uploading your media...";
                return;
            }
            const percentage = Math.min(100, Math.round((uploadEvent.loaded / uploadEvent.total) * 100));
            if (progressBar) progressBar.style.width = `${percentage}%`;
            if (progress) progress.setAttribute("aria-valuenow", String(percentage));
            if (status) status.textContent = percentage < 100
                ? `Uploading media... ${percentage}%`
                : "Upload complete. Processing your post...";
        });
        request.addEventListener("load", () => {
            const responseUrl = new URL(request.responseURL || window.location.href, window.location.href);
            if (responseUrl.origin !== window.location.origin || !request.responseText) {
                if (formError) {
                    formError.textContent = "The post could not be saved. Please try again.";
                    formError.hidden = false;
                }
                return;
            }
            window.history.replaceState(null, "", responseUrl.href);
            document.open("text/html", "replace");
            document.write(request.responseText);
            document.close();
        });
        request.addEventListener("error", () => {
            if (formError) {
                formError.textContent = "The upload was interrupted. Check your connection and try again.";
                formError.hidden = false;
            }
            form.querySelectorAll('button[type="submit"]').forEach((button) => {
                button.disabled = false;
                button.removeAttribute("aria-busy");
            });
            if (progress) {
                progress.removeAttribute("aria-busy");
                progress.setAttribute("aria-hidden", "true");
                progress.classList.remove("is-determinate");
            }
        });
        request.send(formData);
    });
}

document.addEventListener("DOMContentLoaded", () => {
    initVideoPlaybackManager();
    initPasswordToggles();
    initAdminSidebar();
    initDashboardDateFilters();
    initConfirmForms();
    initAutoSlug();
    initGalleryDragReorder();
    initPostUpload();
});
