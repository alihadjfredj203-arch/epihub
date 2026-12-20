const composer = document.querySelector(".composer");
if (composer) {
    const photos = composer.elements.photos;
    const video = composer.elements.video;
    const videoPreview = composer.querySelector("[data-video-preview]");
    const player = videoPreview.querySelector("video");
    const body = composer.elements.body;
    const preview = composer.querySelector("[data-preview]");
    const clear = composer.querySelector("[data-clear]");
    function updateValidity() {
        photos.setCustomValidity(photos.files.length > 3 || [...photos.files].some(file => file.size > 4194304)
            ? composer.querySelector("#photo-help").textContent : "");
        const file = video.files[0];
        video.setCustomValidity(file && (file.size > Number(video.dataset.limit) || !/\.mp4$/i.test(file.name))
            ? composer.querySelector("#video-help").textContent : "");
        body.setCustomValidity(!body.value.trim() && !photos.files.length && !file ? body.placeholder : "");
    }
    function showVideo() {
        updateValidity();
        if (player.src) URL.revokeObjectURL(player.src);
        player.removeAttribute("src");
        player.load();
        videoPreview.hidden = !video.files.length;
        player.hidden = !video.reportValidity();
        if (!videoPreview.hidden && !player.hidden) player.src = URL.createObjectURL(video.files[0]);
    }
    video.addEventListener("change", showVideo);
    composer.querySelector("[data-remove-video]").addEventListener("click", () => {
        video.value = "";
        showVideo();
    });
    function showPreview() {
        updateValidity();
        for (const img of preview.children) URL.revokeObjectURL(img.src);
        preview.replaceChildren();
        preview.hidden = clear.hidden = !photos.files.length;
        if (!photos.reportValidity()) return;
        for (const file of photos.files) {
            const image = new Image();
            image.src = URL.createObjectURL(file);
            image.alt = file.name;
            preview.append(image);
        }
    }
    clear.addEventListener("click", () => {
        photos.value = "";
        showPreview();
    });
    photos.addEventListener("change", showPreview);
    body.addEventListener("input", updateValidity);
    updateValidity();
}

// Update just the reaction controls so the reader keeps their place and any draft comment.
document.addEventListener("submit", async event => {
    const form = event.target;
    if (!form.matches(".reaction-bar") || !event.submitter) return;
    event.preventDefault();
    const choice = event.submitter.value;
    const data = new FormData(form);
    data.set("reaction", choice);
    for (const button of form.querySelectorAll("button")) button.disabled = true;
    try {
        const response = await fetch(form.action, {method:"POST", body:data});
        const page = new DOMParser().parseFromString(await response.text(), "text/html");
        const next = page.querySelector(".reaction-bar");
        if (!next) {
            location.assign(response.redirected ? response.url : location.href);
            return;
        }
        form.replaceWith(next);
        next.querySelector('[value="' + choice + '"]').focus({preventScroll:true});
    } catch {
        for (const button of form.querySelectorAll("button")) button.disabled = false;
        window.alert(form.dataset.error);
    }
});
