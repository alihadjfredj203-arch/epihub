(() => {
    const upload = element("uploadDialog");
    const visibility = element("documentVisibility");
    const filters = element("libraryFilters");
    const results = element("catalogueResults");
    const levelDialog = element("levelDialog");
    element("cancelLevel").onclick = () => levelDialog.close();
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

    function search(delay, page = 1) {
        clearTimeout(timer);
        pending?.abort();
        pending = new AbortController();
        const {signal} = pending;
        timer = setTimeout(async () => {
            const params = new URLSearchParams(new FormData(filters));
            if (page > 1) params.set("resource_page", page);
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
    element("filterLevel").oninput = () => search(250);
    filters.onchange = event => {
        if (event.target.type !== "search") search(0);
    };
    document.querySelector(".library-sort").onchange = () => search(0);
    const mobile = matchMedia("(max-width: 760px)");
    function fitFilters() {
        element("filterPanel").open = !mobile.matches;
    }
    fitFilters();
    mobile.addEventListener("change", fitFilters);

    results.addEventListener("click", async event => {
        const edit = event.target.closest(".edit-level");
        if (edit) {
            const form = levelDialog.querySelector("form");
            form.action = edit.dataset.url;
            form.elements.level.value = edit.dataset.level;
            element("levelTitle").textContent = edit.closest(".resource-card").querySelector("h3").textContent;
            form.dispatchEvent(new Event("draft:open"));
            levelDialog.showModal();
            return;
        }
        const favourite = event.target.closest(".favourite");
        if (favourite) {
            const saved = favourite.getAttribute("aria-pressed") !== "true";
            feedback.hidden = true;
            favourite.disabled = true;
            try {
                const response = await fetch(favourite.dataset.url, {
                    method: "POST",
                    body: new URLSearchParams({
                        csrf_token: upload.querySelector("[name=csrf_token]").value,
                        saved: saved ? "1" : "0",
                    }),
                });
                if (response.status !== 204) throw new Error();
                favourite.setAttribute("aria-pressed", String(saved));
                if (filters.elements.favourites.checked || !favourite.isConnected) {
                    const page = Number(new URLSearchParams(location.search).get("resource_page")) || 1;
                    search(0, page);
                }
            } catch {
                feedback.hidden = false;
                feedback.textContent = tr("Could not update favourites. Try again.");
            } finally {
                favourite.disabled = false;
            }
            return;
        }
        const preview = event.target.closest("a[data-preview]");
        if (!preview) return;
        event.preventDefault();
        openReader(preview);
    });

    const reader = element("documentReader");
    const canvas = reader.querySelector(".reader-canvas");
    const picture = element("readerImage");
    const text = element("readerText");
    const status = element("readerStatus");
    const previous = element("readerPrev");
    const next = element("readerNext");
    const download = element("readerDownload");
    let request, objectUrl, format, page, total, zoom;

    function clearPage() {
        request?.abort();
        picture.hidden = text.hidden = true;
        picture.removeAttribute("src");
        text.textContent = "";
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        objectUrl = null;
    }

    function setZoom(value) {
        zoom = Math.max(50, Math.min(250, value));
        element("readerMinus").disabled = zoom === 50;
        element("readerPlus").disabled = zoom === 250;
        element("readerZoom").textContent = zoom + "%";
        picture.style.width = zoom + "%";
        text.style.fontSize = zoom + "%";
    }

    function openReader(link) {
        format = link.dataset.preview;
        total = 1;
        download.href = link.href;
        picture.alt = element("readerTitle").textContent = link.closest(".resource-card").querySelector("h3").textContent;
        element("readerCaption").textContent = link.dataset.caption;
        element("readerFormat").textContent = format.toUpperCase();
        element("readerPages").hidden = format !== "pdf";
        setZoom(100);
        reader.showModal();
        showPage(1);
    }

    async function showPage(number) {
        clearPage();
        request = new AbortController();
        const {signal} = request;
        page = number;
        previous.disabled = next.disabled = true;
        const count = element("readerCount");
        count.textContent = "";
        status.hidden = false;
        status.textContent = tr("Loading...");
        const pdf = format === "pdf";
        try {
            const url = pdf ? download.href + "/preview/" + number : download.href;
            const response = await fetch(url, {signal});
            if (!response.ok || response.redirected) throw new Error();
            const types = {pdf:"image/jpeg", jpg:"image/jpeg", jpeg:"image/jpeg", png:"image/png", webp:"image/webp"};
            if (types[format]) {
                const blob = await response.blob();
                if (signal.aborted) return;
                if (pdf) total = Number(response.headers.get("X-Page-Count"));
                objectUrl = URL.createObjectURL(blob.slice(0, blob.size, types[format]));
                picture.src = objectUrl;
                await picture.decode();
                if (signal.aborted) return;
                picture.hidden = false;
            } else {
                const content = await response.text();
                if (signal.aborted) return;
                text.textContent = content;
                text.hidden = false;
            }
            status.hidden = true;
            canvas.scrollTo(0, 0);
        } catch {
            if (!signal.aborted) status.textContent = tr("Could not open this document. Try downloading it.");
        } finally {
            if (!signal.aborted && pdf) {
                count.textContent = page + " / " + total;
                previous.disabled = page <= 1;
                next.disabled = page >= total;
            }
        }
    }

    previous.onclick = () => showPage(page - 1);
    next.onclick = () => showPage(page + 1);
    element("readerMinus").onclick = () => setZoom(zoom - 25);
    element("readerPlus").onclick = () => setZoom(zoom + 25);
    element("readerZoom").onclick = () => setZoom(100);
    element("readerClose").onclick = () => reader.close();
    reader.onclose = clearPage;
    reader.onkeydown = event => {
        if (format !== "pdf" || canvas.scrollWidth > canvas.clientWidth) return;
        if (event.key === "ArrowLeft") previous.click();
        if (event.key === "ArrowRight") next.click();
    };
})();
