(() => {
    const dialog = document.querySelector(".card-review");
    const frame = dialog.querySelector(".card-frame");
    const image = frame.querySelector("img");
    const error = dialog.querySelector('[role="alert"]');
    const zoom = dialog.querySelector("[data-zoom]");
    const slot = dialog.querySelector("[data-approval]");
    const marker = document.createComment("approval form");

    function magnify(enabled) {
        frame.classList.toggle("magnified", enabled);
        zoom.textContent = tr(enabled ? "Zoom out" : "Zoom in");
    }
    zoom.onclick = () => magnify(!frame.classList.contains("magnified"));
    image.onload = () => { zoom.hidden = false; };
    image.onerror = () => {
        if (!image.src) return;
        frame.hidden = true;
        error.hidden = false;
    };
    for (const link of document.querySelectorAll(".view-card")) {
        link.addEventListener("click", event => {
            event.preventDefault();
            // Move the existing row form so its CSRF token, draft and user stay together.
            const form = link.closest("tr").querySelector(".registration-approval");
            form.replaceWith(marker);
            slot.append(form);
            dialog.querySelector("#card-owner").textContent = link.dataset.student;
            error.hidden = zoom.hidden = true;
            frame.hidden = false;
            magnify(false);
            image.src = link.href;
            dialog.showModal();
            dialog.scrollTop = 0;
        });
    }
    dialog.querySelector("[data-close]").onclick = () => dialog.close();
    dialog.addEventListener("close", () => {
        image.removeAttribute("src");
        const form = slot.querySelector("form");
        form.querySelector('.secret-toggle[aria-pressed="true"]')?.click();
        marker.replaceWith(form);
    });
})();
