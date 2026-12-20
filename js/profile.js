(() => {
    const upload = document.getElementById("upload-photo");
    const picker = upload.elements.photo;
    const preview = document.getElementById("photo-preview");
    const current = document.querySelector(".photo-portrait .avatar");
    const remove = document.getElementById("remove-photo");
    function showPhoto(file) {
        if (preview.src) URL.revokeObjectURL(preview.src);
        preview.removeAttribute("src");
        picker.setCustomValidity(file && file.size > 4 * 1024 * 1024
            ? document.getElementById("photo-help").textContent : "");
        const ready = Boolean(file && picker.validity.valid);
        if (ready) preview.src = URL.createObjectURL(file);
        preview.hidden = !ready;
        current.hidden = ready;
        if (remove) remove.hidden = ready;
        upload.querySelector('[type="submit"]').hidden = !ready;
        upload.querySelector('[type="reset"]').hidden = !file;
        if (file && !ready) picker.reportValidity();
    }
    picker.addEventListener("change", () => showPhoto(picker.files[0]));
    upload.addEventListener("reset", () => showPhoto(null));
    showPhoto(picker.files[0]);

    const form = document.getElementById("editProfile");
    const email = form.elements.email;
    const dialog = document.getElementById("confirmEmail");
    const password = form.elements.current_password;
    form.addEventListener("submit", event => {
        if (dialog.open || email.value.trim().toLowerCase() === email.defaultValue.toLowerCase()) return;
        event.preventDefault();
        password.disabled = false;
        dialog.showModal();
    });
    dialog.onclose = () => {
        password.value = "";
        password.disabled = true;
    };
    const deletion = document.getElementById("deleteSelf");
    if (deletion) {
        document.getElementById("openDeleteSelf").onclick = () => deletion.showModal();
        deletion.onclose = () => deletion.querySelector("form").reset();
    }
    for (const button of document.querySelectorAll("dialog [data-cancel]")) {
        button.onclick = () => button.closest("dialog").close();
    }
})();
