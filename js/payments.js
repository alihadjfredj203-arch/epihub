(() => {
    const dialog = element("paymentDialog");
    const form = element("paymentForm");
    const close = element("closePayment");
    const pending = element("paymentPending");
    const status = element("paymentStatus");
    const canvas = element("paymentQr");
    let current;
    let timer;

    function drawQr(link) {
        const qr = qrcode(0, "M");
        qr.addData(link);
        qr.make();
        // Keep a four-module white border on all sides, including in dark mode.
        const scale = 8;
        canvas.width = canvas.height = (qr.getModuleCount() + 8) * scale;
        const context = canvas.getContext("2d");
        context.fillStyle = "white";
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.translate(4 * scale, 4 * scale);
        qr.renderTo2dContext(context, scale);
    }

    element("openPayment").addEventListener("click", () => {
        form.reset();
        form.hidden = false;
        pending.hidden = true;
        close.textContent = tr("Cancel");
        status.textContent = "";
        dialog.showModal();
    });

    function finish(state) {
        clearTimeout(timer);
        current = null;
        pending.hidden = true;
        canvas.width = 0;
        element("paymentCode").textContent = "";
        element("paymentLink").removeAttribute("href");
        element("paymentLink").textContent = "";
        status.textContent = {
            paid: tr("Payment confirmed. Your wallet has been updated."),
            declined: tr("Payment declined. No funds were deducted."),
            cancelled: tr("Payment cancelled. No funds were deducted."),
            expired: tr("Payment expired. Check your wallet before trying again.")
        }[state];
        close.textContent = tr("Done");
        close.focus();
        if (state === "paid") clearFeedback.hidden = true;
        loadHistory();
    }

    async function checkPayment(payment, cancel = false) {
        try {
            const response = cancel
                ? await walletPost(payment.status, {action: "cancel"})
                : await fetch(payment.status);
            if (current !== payment) return;
            if (response.status === 404) return finish("expired");
            if (!response.ok || response.redirected) throw new Error();
            const {state} = await response.json();
            if (current !== payment) return;
            if (state !== "pending") return finish(state);
            status.textContent = tr("Waiting for confirmation…");
        } catch {
            if (current !== payment) return;
            status.textContent = cancel ? tr("Could not verify cancellation. Try again.") : tr("Connection interrupted. Retrying…");
        }
        if (current !== payment) return;
        const seconds = Math.max(0, Math.ceil((payment.deadline - Date.now()) / 1000));
        if (!seconds) return finish("expired");
        element("paymentTimer").textContent = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
        clearTimeout(timer);
        timer = setTimeout(() => checkPayment(payment), 1500);
    }

    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (current || close.disabled) return;
        const amount = element("paymentAmount").value;
        const method = event.submitter?.value || "qr";
        if (method === "qr" && typeof qrcode !== "function") {
            status.textContent = tr("The QR tool did not load. Refresh the page or choose the 4-digit code.");
            return;
        }
        close.disabled = true;
        form.hidden = true;
        status.textContent = tr("Preparing payment…");
        try {
            const response = await walletPost(form.action, {amount, method});
            current = await response.json();
            current.deadline = Date.now() + current.seconds * 1000;
            element("paymentTotal").textContent = money.format(Number(amount));
            canvas.hidden = method !== "qr";
            if (!canvas.hidden) drawQr(current.link);
            element("paymentCode").hidden = !current.code;
            element("paymentCode").textContent = current.code || "";
            const link = element("paymentLink");
            link.href = link.textContent = current.link;
            const local = ["127.0.0.1", "localhost"].includes(link.hostname);
            const phone = tr(link.protocol === "https:" ? "your phone" : "your phone on the same Wi-Fi");
            element("paymentInstructions").textContent = local
                ? tr("Local preview. Open the link on this computer. Phone access requires the Wi-Fi launcher.")
                : method === "qr" ? tr("Scan with {phone} to review the payment.", {phone})
                    : tr("Open this link on {phone}, then enter the four digits above.", {phone});
            pending.hidden = false;
            close.textContent = tr("Cancel payment");
            element("paymentTimer").textContent = "5:00";
            checkPayment(current);
        } catch (error) {
            form.hidden = false;
            status.textContent = error.message;
        } finally {
            close.disabled = false;
        }
    });

    close.addEventListener("click", async () => {
        if (!current) return dialog.close();
        close.disabled = true;
        clearTimeout(timer);
        await checkPayment(current, true);
        close.disabled = false;
    });
    dialog.addEventListener("cancel", event => {
        event.preventDefault();
        close.click();
    });
})();
