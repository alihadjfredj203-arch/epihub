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
})();
