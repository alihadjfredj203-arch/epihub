(() => {
    const feedback = document.getElementById("password-match");
    const form = feedback.closest("form");
    const {password, confirmation} = form.elements;

    function checkMatch() {
        const filled = confirmation.value !== "";
        const mismatch = filled && confirmation.value !== password.value;
        const error = mismatch ? tr("Passwords did not match.") : "";
        confirmation.setCustomValidity(error);
        confirmation.setAttribute("aria-invalid", String(mismatch));
        feedback.textContent = error || (filled && password.validity.valid ? tr("Passwords match.") : "");
    }

    form.addEventListener("input", checkMatch);
    form.addEventListener("change", checkMatch);
    checkMatch();

    const card = form.elements.student_card;
    const picker = card.closest(".card-picker");
    const preview = picker.querySelector("img");
    const remove = form.querySelector("[data-remove-card]");
    card.classList.add("sr-only");
    function updatePreview() {
        if (preview.src) URL.revokeObjectURL(preview.src);
        preview.removeAttribute("src");
        preview.hidden = true;
        const file = card.files[0];
        remove.hidden = !file;
        picker.querySelector("strong span").textContent = tr(file ? "Change photo" : "Choose photo");
        card.setCustomValidity(file?.size > 4 * 1024 * 1024 ? tr("Choose an image no larger than 4 MB.") : "");
        if (!file || !card.reportValidity()) return;
        preview.src = URL.createObjectURL(file);
    }
    preview.onload = () => { preview.hidden = false; };
    preview.onerror = () => {
        if (!preview.src) return;
        card.setCustomValidity(tr("Choose a valid JPEG, PNG, or WebP image."));
        card.reportValidity();
    };
    card.addEventListener("change", updatePreview);
    remove.onclick = () => {
        card.value = "";
        card.dispatchEvent(new Event("change", {bubbles: true}));
        card.focus();
    };
    updatePreview();
})();
