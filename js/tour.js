(() => {
    const dialog = document.querySelector(".campus-tour");
    const launch = document.querySelector("[data-tour-open]");
    const stops = dialog.querySelectorAll(".tour-route button");
    const pages = dialog.querySelectorAll("section");
    const next = dialog.querySelector("[data-next]");
    const back = dialog.querySelector("[data-back]");
    let current = 0;

    function show(index) {
        current = index;
        pages.forEach((page, i) => {
            page.hidden = i !== current;
            stops[i].setAttribute("aria-pressed", String(i === current));
        });
        if (!current && document.activeElement === back) next.focus();
        back.disabled = current === 0;
        next.textContent = current === pages.length - 1 ? tr("Finish tour") : tr("Next");
    }

    function openTour() {
        show(0);
        dialog.showModal();
        dialog.scrollTop = 0;
    }

    function dismiss() {
        dialog.close();
        if (!dialog.dataset.tourPending) return;
        const data = new FormData();
        data.set("csrf_token", dialog.dataset.token);
        if (navigator.sendBeacon(dialog.dataset.tourPending, data)) {
            delete dialog.dataset.tourPending;
        }
    }

    stops.forEach((button, i) => button.addEventListener("click", () => show(i)));
    next.addEventListener("click", () => current === pages.length - 1 ? dismiss() : show(current + 1));
    back.addEventListener("click", () => show(current - 1));
    dialog.querySelector("[data-skip]").addEventListener("click", dismiss);
    dialog.querySelectorAll("a").forEach(link => link.addEventListener("click", dismiss));
    dialog.addEventListener("cancel", event => {
        event.preventDefault();
        dismiss();
    });
    dialog.addEventListener("keydown", event => {
        if (event.altKey || event.metaKey || event.ctrlKey) return;
        if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
        event.preventDefault();
        const index = current + (event.key === "ArrowRight" ? 1 : -1);
        if (!pages[index]) return;
        show(index);
        if (event.target.closest(".tour-route, a")) stops[current].focus();
    });
    launch.hidden = false;
    launch.addEventListener("click", openTour);
    if (dialog.dataset.tourPending) openTour();
})();
