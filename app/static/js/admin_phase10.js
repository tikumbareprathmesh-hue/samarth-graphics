// Samarth Graphics — Admin Phase 10 (Settings Tabs, Unsaved Guard & Media Picker Helpers)

function initSectionTabs() {
    document.querySelectorAll("[data-tabs-root]").forEach((root) => {
        const tabs = Array.from(root.querySelectorAll("[data-tab-target]"));
        const panels = Array.from(root.querySelectorAll("[data-tab-panel]"));
        if (!tabs.length || !panels.length) return;

        const activate = (targetId) => {
            tabs.forEach((btn) => {
                const match = btn.getAttribute("data-tab-target") === targetId;
                btn.classList.toggle("is-active", match);
                btn.setAttribute("aria-selected", match ? "true" : "false");
            });
            panels.forEach((panel) => {
                const match = panel.getAttribute("data-tab-panel") === targetId;
                panel.hidden = !match;
            });
        };

        tabs.forEach((btn) => {
            btn.addEventListener("click", () => {
                const target = btn.getAttribute("data-tab-target");
                if (target) activate(target);
            });
        });

        // If any panel contains server validation errors, focus that tab cleanly
        const panelWithErr = panels.find((p) => p.querySelector(".adm-field-error"));
        if (panelWithErr) {
            const target = panelWithErr.getAttribute("data-tab-panel");
            if (target) activate(target);
        }
    });
}

function initUnsavedChangeGuard() {
    document.querySelectorAll("form[data-unsaved-guard]").forEach((form) => {
        let isDirty = false;
        let isSubmitting = false;

        form.querySelectorAll("input, textarea, select").forEach((el) => {
            el.addEventListener("change", () => {
                isDirty = true;
            });
            el.addEventListener("input", () => {
                isDirty = true;
            });
        });

        form.addEventListener("submit", () => {
            isSubmitting = true;
            isDirty = false;
        });

        window.addEventListener("beforeunload", (event) => {
            if (isDirty && !isSubmitting) {
                event.preventDefault();
                event.returnValue = "";
            }
        });
    });
}

function initCmsSectionPresets() {
    const pageSelect = document.querySelector("[data-cms-page-select]");
    const presetButtons = document.querySelectorAll("[data-cms-preset-btn]");
    const sectionInput = document.querySelector("[data-cms-section-input]");
    if (!sectionInput) return;

    const filterPresets = () => {
        if (!pageSelect) return;
        const page = pageSelect.value;
        document.querySelectorAll("[data-preset-group]").forEach((grp) => {
            grp.hidden = grp.getAttribute("data-preset-group") !== page;
        });
    };

    if (pageSelect) {
        pageSelect.addEventListener("change", filterPresets);
        filterPresets();
    }

    presetButtons.forEach((btn) => {
        btn.addEventListener("click", () => {
            const key = btn.getAttribute("data-section-key");
            if (key) {
                sectionInput.value = key;
                sectionInput.dispatchEvent(new Event("input", { bubbles: true }));
            }
        });
    });
}

function initDecorativeAltToggle() {
    document.querySelectorAll("[data-decorative-toggle]").forEach((checkbox) => {
        const form = checkbox.closest("form");
        if (!form) return;
        const altFields = form.querySelectorAll("[data-alt-text-field]");
        const sync = () => {
            const off = checkbox.checked;
            altFields.forEach((f) => {
                f.disabled = off;
                f.closest(".adm-field")?.classList.toggle("is-dimmed", off);
            });
        };
        checkbox.addEventListener("change", sync);
        sync();
    });
}

document.addEventListener("DOMContentLoaded", () => {
    initSectionTabs();
    initUnsavedChangeGuard();
    initCmsSectionPresets();
    initDecorativeAltToggle();
});
