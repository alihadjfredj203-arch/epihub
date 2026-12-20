(() => {
    const upload = element("uploadDialog");
    const visibility = element("documentVisibility");
    const filters = element("libraryFilters");
    const results = element("catalogueResults");
    const feedback = element("libraryStatus");
    let timer;
    let pending;

    element("openUpload").onclick = () => upload.showModal();
    element("cancelUpload").onclick = () => upload.close();
    function updateVisibility() {
        const shared = visibility.value === "shared";
        element("sharingNotice").hidden = !shared;
        element("uploadDocument").textContent = tr(shared ? "Publish document" : "Save privately");
    }
    visibility.onchange = updateVisibility;
    updateVisibility();
    element("documentFile").onchange = event => {
        const input = event.target;
        input.setCustomValidity(input.files[0]?.size > 8 * 1024 * 1024 ? tr("Maximum file size is 8 MB.") : "");
    };

    function search(delay) {
        clearTimeout(timer);
        pending?.abort();
        pending = new AbortController();
        const {signal} = pending;
        timer = setTimeout(async () => {
            const params = new URLSearchParams(new FormData(filters));
            feedback.hidden = true;
            try {
                const response = await fetch(filters.dataset.results + "?" + params, {signal});
                if (!response.ok || response.redirected) throw new Error();
                const html = await response.text();
                if (signal.aborted) return;
                results.innerHTML = html;
                history.replaceState(null, "", location.pathname + "?" + params + "#library");
            } catch {
                if (signal.aborted) return;
                feedback.textContent = tr("Could not load documents. Refresh and try again.");
                feedback.hidden = false;
            }
        }, delay);
    }
    filters.onsubmit = event => {
        event.preventDefault();
        search(0);
    };
    element("searchDocument").oninput = () => search(250);
    element("filterDocument").onchange = () => search(0);

    results.addEventListener("click", async event => {
        const preview = event.target.closest("a[data-preview]");
        if (!preview) return;
        const tab = window.open("about:blank", "_blank");
        if (!tab) return;
        event.preventDefault();
        tab.opener = null;
        tab.document.body.textContent = tr("Loading document…");
        try {
            const response = await fetch(preview.href);
            if (!response.ok || response.redirected) throw new Error();
            const types = {pdf:"application/pdf", jpg:"image/jpeg", jpeg:"image/jpeg", png:"image/png", webp:"image/webp"};
            const type = types[preview.dataset.preview] || "text/plain;charset=utf-8";
            const url = URL.createObjectURL(new Blob([await response.blob()], {type}));
            tab.location.replace(url);
            setTimeout(() => URL.revokeObjectURL(url), 120000);
        } catch {
            tab.close();
            feedback.hidden = false;
            feedback.textContent = tr("Could not open this document. Try downloading it.");
        }
    });
})();
