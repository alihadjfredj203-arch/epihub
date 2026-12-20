const digits = [...document.querySelectorAll('.code-boxes input')];

function fillDigits(index, text) {
    const numbers = text.replace(/\D/g, '').slice(0, 6);
    if (numbers.length === 6) index = 0;
    for (const number of numbers) {
        if (index === digits.length) break;
        digits[index++].value = number;
    }
    digits[Math.min(index, 5)].focus();
}

digits.forEach((field, i) => {
    field.addEventListener('focus', () => field.select());
    field.addEventListener('paste', event => {
        event.preventDefault();
        fillDigits(i, event.clipboardData.getData('text'));
    });
    field.addEventListener('input', () => {
        const value = field.value;
        field.value = '';
        fillDigits(i, value);
    });
    field.addEventListener('keydown', event => {
        const erase = event.key === 'Backspace' && !field.value;
        const next = erase || event.key === 'ArrowLeft' ? i - 1 :
            event.key === 'ArrowRight' ? i + 1 : null;
        if (digits[next]) {
            event.preventDefault();
            if (erase) digits[next].value = '';
            digits[next].focus();
        }
    });
});

const resend = document.querySelector('[data-wait]');
if (resend) {
    const end = Date.now() + Number(resend.dataset.wait) * 1000;
    function countdown() {
        const left = Math.ceil((end - Date.now()) / 1000);
        resend.disabled = left > 0;
        resend.textContent = left > 0 ? `${tr("Resend code")} (${left}s)` : tr("Resend code");
        if (left > 0) setTimeout(countdown, 1000);
    }
    countdown();
}

document.querySelectorAll('.password-row button').forEach(button => {
    const field = document.getElementById(button.getAttribute('aria-controls'));
    button.hidden = false;
    button.addEventListener('click', () => {
        const reveal = field.type === 'password';
        field.type = reveal ? 'text' : 'password';
        button.textContent = reveal ? tr("Hide") : tr("Show");
    });
});
