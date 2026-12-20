(() => {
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
