(() => {
    const gallery = document.querySelector(".campus-gallery");
    const slides = gallery.querySelectorAll("figure");
    const controls = gallery.querySelector(".campus-controls");
    let current = 0;

    function step(direction) {
        const next = (current + direction + slides.length) % slides.length;
        const photo = slides[next].querySelector("img");
        if (!photo.hasAttribute("src")) photo.src = photo.dataset.src;
        slides[current].hidden = true;
        slides[next].hidden = false;
        current = next;
    }
    controls.hidden = false;
    controls.firstElementChild.addEventListener("click", () => step(-1));
    controls.lastElementChild.addEventListener("click", () => step(1));
    gallery.addEventListener("keydown", event => {
        if (event.key === "ArrowLeft") step(-1);
        if (event.key === "ArrowRight") step(1);
    });
})();
