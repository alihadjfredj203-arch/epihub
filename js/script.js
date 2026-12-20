const dashboard = document.querySelector("[data-dashboard]");
const element = id => document.getElementById(id);
const storageKey = `epihub.dashboard.${dashboard.dataset.account}`;
const money = new Intl.NumberFormat(root.lang === "fr" ? "fr-TN" : "en-TN", {style: "currency", currency: "TND"});
const fullDate = new Intl.DateTimeFormat(root.lang, {weekday: "long", month: "long", day: "numeric", year: "numeric"});
const shortDate = new Intl.DateTimeFormat(root.lang, {month: "short", day: "numeric"});
const weekday = new Intl.DateTimeFormat(root.lang, {weekday: "short"});
const monthTitle = new Intl.DateTimeFormat(root.lang, {month: "long", year: "numeric"});

function readJSON(key, fallback) {
    try {
        return JSON.parse(localStorage.getItem(key)) ?? fallback;
    } catch {
        return fallback;
    }
}

function dateKey(date) {
    return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
}

function asDate(key) {
    return new Date(`${key}T12:00:00`);
}

function addDays(date, days) {
    return new Date(date.getFullYear(), date.getMonth(), date.getDate() + days, 12);
}

function list(value) {
    return Array.isArray(value) ? value : [];
}

function create(tag, content, className) {
    const node = document.createElement(tag);
    if (content) node.textContent = content;
    if (className) node.className = className;
    return node;
}

const data = readJSON(storageKey, {});
let events = [];

function saveData() {
    try {
        // Retain browser wallet records until SQLite confirms the import.
        localStorage.setItem(storageKey, JSON.stringify(data));
        return true;
    } catch {
        return false;
    }
}

const walletForm = element("walletForm");
const period = element("historyPeriod");
const fromDate = element("historyFrom");
const toDate = element("historyTo");
const pageBar = element("historyPages");
const historyStatus = element("historyStatus");
const historyDate = new Intl.DateTimeFormat(root.lang === "fr" ? "fr-FR" : "en-GB", {day: "numeric", month: "short", year: "numeric"});
let historyRequest;
let requestId = crypto.randomUUID();

const amountToggle = element("amountToggle");
const amountPanel = element("amountPanel");
const amountLow = element("amountLow");
const amountHigh = element("amountHigh");
const amountFormat = new Intl.NumberFormat(root.lang, {maximumFractionDigits: 3});
const entrySlider = element("transactionSlider");
let amountFilter = null;
let amountMaximum = 0;

function bindAmountRange(low, high, output, scale) {
    function render() {
        const start = amountFormat.format(low.valueAsNumber / scale);
        const end = amountFormat.format(high.valueAsNumber / scale);
        output.value = `${start} – ${end} TND`;
        low.setAttribute("aria-valuetext", `${start} TND`);
        high.setAttribute("aria-valuetext", `${end} TND`);
        // Reserve a thumb width for each handle so equal values stay draggable.
        const offset = fraction => `calc(12px + (100% - 48px) * ${fraction})`;
        low.parentElement.style.setProperty("--start", offset(low.valueAsNumber / low.max));
        low.parentElement.style.setProperty("--end", offset(1 - high.valueAsNumber / high.max));
    }
    low.addEventListener("input", () => {
        low.value = Math.min(low.valueAsNumber, high.valueAsNumber);
        render();
    });
    high.addEventListener("input", () => {
        high.value = Math.max(high.valueAsNumber, low.valueAsNumber);
        render();
    });
    return render;
}

const renderAmountRange = bindAmountRange(amountLow, amountHigh, element("amountRange"), 1000);

function bindAmountPicker(slider, output) {
    function render() {
        const label = `${slider.value} TND`;
        output.value = label;
        slider.setAttribute("aria-valuetext", label);
        const remaining = 1 - slider.valueAsNumber / slider.max;
        slider.parentElement.style.setProperty("--end", `calc(12px + (100% - 24px) * ${remaining})`);
        slider.setCustomValidity(slider.valueAsNumber === 0 ? tr("Choose an amount above 0 TND.") : "");
    }
    slider.addEventListener("input", render);
    slider.form.addEventListener("reset", () => queueMicrotask(render));
    render();
}

bindAmountPicker(entrySlider, element("transactionValue"));
bindAmountPicker(element("paymentAmount"), element("paymentValue"));

function showAmountPanel(open) {
    amountPanel.hidden = !open;
    amountToggle.setAttribute("aria-expanded", String(open));
    if (!open) return;
    amountLow.max = amountHigh.max = amountMaximum;
    amountLow.value = amountFilter?.low ?? 0;
    amountHigh.value = amountFilter?.high ?? amountMaximum;
    renderAmountRange();
    amountLow.focus();
}

function setAmountFilter(filter) {
    amountFilter = filter;
    amountToggle.textContent = filter ? element("amountRange").value : tr("All amounts");
    showAmountPanel(false);
    amountToggle.focus();
    loadHistory();
}

amountToggle.addEventListener("click", () => showAmountPanel(amountPanel.hidden));
element("applyAmount").addEventListener("click", () => {
    const low = amountLow.valueAsNumber;
    const high = amountHigh.valueAsNumber;
    setAmountFilter(low === 0 && high === amountMaximum ? null : {low, high});
});
element("resetAmount").addEventListener("click", () => setAmountFilter(null));
document.addEventListener("click", event => {
    if (!amountPanel.hidden && !event.target.closest(".amount-filter")) showAmountPanel(false);
});
amountToggle.parentElement.addEventListener("keydown", event => {
    if (event.key === "Escape") {
        showAmountPanel(false);
        amountToggle.focus();
    }
});

function updateSummary(summary) {
    const balance = money.format(summary.balance / 1000);
    element("balance").textContent = balance;
    element("walletPreview").textContent = tr("{balance} tracked balance", {balance});
    element("expenses").textContent = money.format(summary.expenses / 1000);
    element("recharges").textContent = money.format(summary.recharges / 1000);
    element("transactionCount").textContent = summary.count;
    element("clearHistory").hidden = !summary.count;
    for (const [id, amount] of [["spendingMeter", summary.expenses], ["rechargeMeter", summary.recharges]]) {
        const meter = element(id);
        meter.max = Math.max(summary.expenses, summary.recharges, 1);
        meter.value = amount;
    }
}

function displayHistory(result) {
    const {transactions, total, page, pages, page_size: size} = result;
    const rows = transactions.map(record => {
        const row = document.createElement("tr");
        row.insertCell().textContent = record.description;
        row.insertCell().textContent = record.recorded_on ? historyDate.format(asDate(record.recorded_on)) : tr("Undated");
        row.insertCell().textContent = record.amount_millimes < 0 ? tr("Expense") : tr("Recharge");
        row.insertCell().textContent = money.format(record.amount_millimes / 1000);
        return row;
    });
    element("transactionList").replaceChildren(...rows);
    pageBar.replaceChildren();
    pageBar.hidden = !total;
    if (!total) {
        historyStatus.textContent = amountFilter ? tr("No transactions match these filters.")
            : period.value === "all" ? tr("No transactions recorded yet.") : tr("No transactions match these dates.");
        return;
    }
    const first = (page - 1) * size + 1;
    historyStatus.textContent = tr("Showing {first}–{last} of {total}", {first, last:first + rows.length - 1, total})
        + (total === 1 ? " transaction" : " transactions");
    function addPage(label, target, disabled = false) {
        const button = create("button", String(label), "button-outline");
        button.type = "button";
        button.disabled = disabled;
        if (typeof label === "number") {
            button.setAttribute("aria-label", `Page ${label}`);
            if (label === page) button.setAttribute("aria-current", "page");
        }
        button.addEventListener("click", () => loadHistory(target));
        pageBar.append(button);
    }
    addPage(tr("Previous"), page - 1, page === 1);
    const start = Math.max(1, Math.min(page - 4, pages - 9));
    for (let number = start; number <= Math.min(pages, start + 9); number++) {
        addPage(number, number);
    }
    addPage(tr("Next"), page + 1, page === pages);
}

async function loadHistory(page = 1) {
    historyRequest?.abort();
    historyRequest = new AbortController();
    const url = new URL(walletForm.action);
    const custom = period.value === "custom";
    element("historyDates").hidden = !custom;
    const incomplete = custom && (!fromDate.value || !toDate.value);
    const reversed = custom && fromDate.value > toDate.value;
    const invalid = incomplete || reversed;
    url.searchParams.set("period", invalid ? "all" : period.value);
    url.searchParams.set("page", page);
    if (amountFilter) {
        url.searchParams.set("min_amount", amountFilter.low);
        url.searchParams.set("max_amount", amountFilter.high);
    }
    if (custom && !invalid) {
        url.searchParams.set("from", fromDate.value);
        url.searchParams.set("to", toDate.value);
    }
    const restoreFocus = pageBar.contains(document.activeElement);
    pageBar.hidden = true;
    element("transactionList").replaceChildren();
    historyStatus.textContent = tr("Loading transactions…");
    try {
        const response = await fetch(url, {signal: historyRequest.signal});
        if (response.redirected) throw new Error(tr("Please sign in again to view your wallet."));
        if (!response.ok) throw new Error(tr("Could not load transactions. Reset filters to retry."));
        const result = await response.json();
        updateSummary(result.summary);
        amountMaximum = result.max_millimes;
        amountToggle.disabled = !amountMaximum;
        if (invalid) {
            historyStatus.textContent = incomplete ? tr("Choose both dates.") : tr("From must be on or before To.");
            return;
        }
        displayHistory(result);
        if (restoreFocus) pageBar.querySelector("[aria-current]")?.focus({preventScroll: true});
    } catch (error) {
        if (error.name !== "AbortError") historyStatus.textContent = error.message;
    }
}

for (const field of [period, fromDate, toDate]) {
    field.addEventListener("change", () => loadHistory());
}
function resetHistoryFilters() {
    period.value = "all";
    fromDate.value = toDate.value = "";
    setAmountFilter(null);
}
element("resetHistory").addEventListener("click", resetHistoryFilters);

const clearDialog = element("clearHistoryDialog");
const clearButton = element("clearHistory");
const clearFeedback = element("clearFeedback");
clearButton.addEventListener("click", () => {
    clearFeedback.hidden = true;
    clearDialog.dataset.count = element("transactionCount").textContent;
    clearDialog.showModal();
});
element("cancelClear").addEventListener("click", () => clearDialog.close());
element("confirmClear").addEventListener("click", async () => {
    clearDialog.close();
    clearButton.disabled = true;
    clearFeedback.hidden = false;
    clearFeedback.textContent = tr("Deleting transactions…");
    try {
        await walletPost(element("confirmClear").dataset.url, {confirm: "delete", count: clearDialog.dataset.count});
        clearFeedback.textContent = tr("Transaction history deleted. Your balance is unchanged.");
        element("walletFeedback").hidden = true;
        resetHistoryFilters();
        period.focus({preventScroll: true});
    } catch (error) {
        clearFeedback.textContent = error.message;
    } finally {
        clearButton.disabled = false;
    }
});

async function walletPost(url, fields) {
    const body = new FormData();
    body.set("csrf_token", walletForm.elements.csrf_token.value);
    for (const [key, value] of Object.entries(fields)) body.set(key, value);
    const response = await fetch(url, {method: "POST", body});
    if (response.status === 403 || response.redirected) throw new Error(tr("Please sign in again."));
    if (!response.ok) {
        const details = await response.json().catch(() => ({}));
        throw new Error(tr(details.error) || tr("Could not update your wallet. Refresh and try again."));
    }
    return response;
}

const demoDialog = element("demoDialog");
const demoForm = element("demoForm");
const demoAmount = element("demoAmount");
const demoStatus = element("demoStatus");
const submitDemo = element("submitDemo");
const closeDemo = element("closeDemo");
const demoPresets = element("demoPresets").querySelectorAll("button");
const demoSetup = element("demoSetup");
let demoCard;
let demoRequest;

const savedCards = element("savedCards");
const deleteCardDialog = element("deleteCardDialog");
let editingCard;

function showCardSetup(edit = false) {
    editingCard = edit ? demoCard.card : null;
    element("cardPicker").hidden = element("cardActions").hidden = true;
    element("editDemo").hidden = !demoCard.cards.length;
    demoForm.reset();
    element("demoNote").hidden = false;
    element("demoTitle").textContent = edit ? tr("Edit card") : tr("Add a card");
    element("demoCard").hidden = element("demoChoice").hidden = true;
    demoSetup.disabled = demoSetup.hidden = false;
    const year = Number(demoCard.today.slice(0, 4));
    const years = element("demoYear");
    years.replaceChildren(new Option(tr("YYYY"), ""));
    for (let i = year; i <= year + 10; i++) years.add(new Option(String(i)));
    submitDemo.hidden = false;
    submitDemo.textContent = tr("Save card");
    demoStatus.textContent = "";
    if (edit) {
        element("demoDigits").value = editingCard.demo_number.slice(5);
        element("demoAlias").value = editingCard.alias;
        element("demoMonth").value = editingCard.expiry.slice(5);
        years.value = editingCard.expiry.slice(0, 4);
    }
    element("randomDemo").focus();
}

element("addCard").addEventListener("click", () => showCardSetup());
element("replaceDemo").addEventListener("click", () => showCardSetup(true));
element("randomDemo").addEventListener("click", () => {
    const random = max => Math.floor(Math.random() * max);
    element("demoDigits").value = String(random(100000000)).padStart(8, "0");
    element("demoAlias").value = ["Alex", "Sam", "Noor", "Lina"][random(4)] + " Campus";
    element("demoMonth").selectedIndex = 1 + random(12);
    element("demoYear").selectedIndex = 2 + random(10);
    element("demoCode").value = String(random(1000)).padStart(3, "0");
    demoStatus.textContent = "";
});

function cardLabel(card) {
    return card.alias + " XXXX " + card.demo_number.slice(-4);
}

async function loadDemoCard(preferredNumber) {
    const {signal} = demoRequest;
    const response = await fetch(demoForm.action, {signal});
    if (!response.ok || response.redirected) throw new Error(tr("Could not load your cards. Refresh and try again."));
    demoCard = await response.json();
    const {cards, today} = demoCard;
    savedCards.replaceChildren(...cards.map(card => new Option(
        cardLabel(card) + (card.expiry < today.slice(0, 7) ? " (expired)" : ""), card.id
    )));
    if (!cards.length) return showCardSetup();
    const preferred = cards.find(card => card.demo_number === preferredNumber)
        || cards.find(card => card.expiry >= today.slice(0, 7)) || cards[0];
    selectCard(preferred);
}

function selectCard(card) {
    demoCard.card = card;
    savedCards.value = card.id;
    demoSetup.hidden = demoSetup.disabled = true;
    element("demoNote").hidden = true;
    element("demoTitle").textContent = tr("Top up wallet");
    element("demoCard").hidden = false;
    element("demoNumber").textContent = "XXXX XXXX " + card.demo_number.slice(-4);
    element("demoHolder").textContent = card.alias;
    element("demoExpiry").textContent = "EXP " + card.expiry.slice(5) + "/" + card.expiry.slice(2, 4);
    demoAmount.value = 50;
    updateDemoAmount();
    showDemoStep(false);
}

savedCards.addEventListener("change", () => selectCard(demoCard.cards[savedCards.selectedIndex]));
element("deleteCard").addEventListener("click", () => {
    element("deleteCardName").textContent = cardLabel(demoCard.card);
    deleteCardDialog.showModal();
});
element("cancelDeleteCard").addEventListener("click", () => deleteCardDialog.close());
element("confirmDeleteCard").addEventListener("click", async event => {
    const {id, revision} = demoCard.card;
    deleteCardDialog.close();
    element("cardActions").hidden = element("cardPicker").hidden = true;
    element("demoChoice").hidden = submitDemo.hidden = true;
    closeDemo.disabled = submitDemo.disabled = true;
    demoStatus.textContent = tr("Deleting card…");
    try {
        await walletPost(event.currentTarget.dataset.url, {card_id: id, revision, confirm: "delete"});
        element("demoCard").hidden = true;
        await loadDemoCard();
        demoStatus.textContent = tr("Card deleted.") + " " + demoStatus.textContent;
    } catch (error) {
        demoStatus.textContent = error.message;
    } finally {
        closeDemo.disabled = submitDemo.disabled = false;
    }
});

async function registerDemoCard() {
    const fields = {
        demo_number: "DEMO-" + element("demoDigits").value,
        alias: element("demoAlias").value.trim(),
        expiry: element("demoYear").value + "-" + element("demoMonth").value,
        ...(editingCard ? {card_id: editingCard.id, revision: editingCard.revision} : {})
    };
    element("demoCode").value = "";
    demoSetup.disabled = submitDemo.disabled = closeDemo.disabled = true;
    element("editDemo").hidden = true;
    demoStatus.textContent = tr("Saving card...");
    try {
        await walletPost(demoForm.dataset.register, fields);
        demoSetup.hidden = submitDemo.hidden = true;
        demoForm.reset();
        await loadDemoCard(fields.demo_number);
    } catch (error) {
        element("editDemo").hidden = demoSetup.hidden || !demoCard.cards.length;
        demoSetup.disabled = demoSetup.hidden;
        demoStatus.textContent = error.message;
    } finally {
        submitDemo.disabled = closeDemo.disabled = false;
    }
}

function updateDemoAmount() {
    const label = `${demoAmount.value} TND`;
    element("demoValue").value = label;
    demoAmount.setAttribute("aria-valuetext", label);
    for (const button of demoPresets) {
        button.disabled = Number(button.value) > Number(demoAmount.max);
        button.setAttribute("aria-pressed", String(button.value === demoAmount.value));
    }
}

function showDemoStep(review) {
    element("cardActions").hidden = review;
    element("cardPicker").hidden = review || demoCard.cards.length < 2;
    if (demoCard.card.expiry < demoCard.today.slice(0, 7)) {
        element("demoChoice").hidden = submitDemo.hidden = element("editDemo").hidden = true;
        demoStatus.textContent = tr("This card has expired. Edit it or choose another card.");
        return;
    }
    element("demoChoice").hidden = review;
    element("demoReview").hidden = !review;
    element("editDemo").hidden = !review;
    submitDemo.hidden = false;
    submitDemo.textContent = review ? tr("Confirm top-up") : tr("Review top-up");
    demoStatus.textContent = review ? tr("Only your Campus Wallet balance will change.")
        : tr("Choose an amount from 1 to 500 TND.");
    if (review) {
        element("demoTotal").textContent = element("demoValue").value;
        element("demoBefore").textContent = money.format(demoCard.balance / 1000);
        element("demoAfter").textContent = money.format(demoCard.balance / 1000 + demoAmount.valueAsNumber);
        element("editDemo").focus();
    } else {
        demoAmount.focus();
    }
}

element("openDemo").addEventListener("click", async () => {
    demoRequest = new AbortController();
    const {signal} = demoRequest;
    demoForm.reset();
    demoSetup.hidden = demoSetup.disabled = true;
    element("demoNote").hidden = true;
    element("demoTitle").textContent = tr("Top up wallet");
    for (const id of ["cardActions", "cardPicker", "demoCard", "demoChoice", "demoReview", "editDemo", "submitDemo"]) element(id).hidden = true;
    closeDemo.textContent = tr("Cancel");
    demoStatus.textContent = tr("Loading your card...");
    demoDialog.showModal();
    try {
        await loadDemoCard();
    } catch (error) {
        if (!signal.aborted) demoStatus.textContent = error.message;
    }
});
demoAmount.addEventListener("input", updateDemoAmount);
for (const button of demoPresets) {
    button.addEventListener("click", () => {
        demoAmount.value = button.value;
        updateDemoAmount();
    });
}
element("editDemo").addEventListener("click", () => {
    if (demoSetup.hidden) return showDemoStep(false);
    demoForm.reset();
    selectCard(demoCard.card);
});
closeDemo.addEventListener("click", () => demoDialog.close());
demoDialog.addEventListener("close", () => {
    demoRequest.abort();
    demoForm.reset();
});
demoDialog.addEventListener("cancel", event => {
    if (submitDemo.disabled) event.preventDefault();
});
demoForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (submitDemo.hidden || submitDemo.disabled) return;
    if (!demoSetup.hidden) return registerDemoCard();
    if (element("demoReview").hidden) {
        showDemoStep(true);
        return;
    }
    const amount = demoAmount.valueAsNumber;
    submitDemo.disabled = closeDemo.disabled = true;
    element("editDemo").hidden = true;
    demoStatus.textContent = tr("Updating wallet…");
    try {
        await walletPost(demoForm.action, {
            card_id: demoCard.card.id, revision: demoCard.card.revision, balance: demoCard.balance, amount, confirm: "yes"
        });
        element("demoReview").hidden = true;
        demoStatus.textContent = tr("Added {amount} TND to your Campus Wallet.", {amount});
        clearFeedback.hidden = true;
    } catch (error) {
        demoStatus.textContent = error.message;
    } finally {
        submitDemo.hidden = true;
        submitDemo.disabled = closeDemo.disabled = false;
        closeDemo.textContent = tr("Close");
        closeDemo.focus();
        loadHistory();
    }
});

walletForm.addEventListener("input", () => { requestId = crypto.randomUUID(); });
walletForm.addEventListener("submit", async event => {
    event.preventDefault();
    const feedback = element("walletFeedback");
    feedback.hidden = false;
    const description = element("description").value.trim();
    if (!description) {
        feedback.textContent = tr("Enter a transaction description.");
        return;
    }
    const controls = [...walletForm.querySelectorAll("button, select, input:not([type=hidden])")];
    controls.forEach(control => { control.disabled = true; });
    feedback.textContent = tr("Recording…");
    try {
        await walletPost(walletForm.action, {
            description, amount: entrySlider.value, type: element("type").value, request_id: requestId
        });
        requestId = crypto.randomUUID();
        walletForm.reset();
        clearFeedback.hidden = true;
        feedback.textContent = tr("Transaction recorded.");
        await loadHistory();
    } catch (error) {
        feedback.textContent = error.message;
    } finally {
        controls.forEach(control => { control.disabled = false; });
    }
});

async function importWallet(source) {
    const transactions = list(source.transactions);
    if (!transactions.length && !Number.isFinite(source.balance)) return;
    const balance = Number.isFinite(source.balance) ? source.balance : 0;
    await walletPost(walletForm.dataset.import, {wallet: JSON.stringify({transactions, balance})});
}

async function initializeWallet() {
    try {
        await importWallet(data);
        if ("transactions" in data || "balance" in data) {
            delete data.transactions;
            delete data.balance;
            saveData();
        }
    } catch {
        element("walletFeedback").hidden = false;
        element("walletFeedback").textContent = tr("Earlier wallet records are still on this browser. Reload to retry importing them.");
    }
    await loadHistory();
    element("addTransaction").disabled = false;
    element("openDemo").disabled = false;
    element("openPayment").disabled = false;
}

const viewButtons = Array.from(document.querySelectorAll("[data-view]")).filter(button => button.tagName === "BUTTON");
let view = "week";
let selected = new Date();
const todayKey = dateKey(selected);

function eventsOn(key) {
    return events.filter(event => event.date === key).sort((a, b) => a.time.localeCompare(b.time));
}

function showUpcoming() {
    const now = new Date();
    const currentTime = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
    const upcoming = events.filter(event => event.date > todayKey || (event.date === todayKey && event.time >= currentTime))
        .sort((a, b) => `${a.date}${a.time}`.localeCompare(`${b.date}${b.time}`));
    const entries = upcoming.slice(0, 4).map(event => {
        const label = create("span", event.subject);
        label.append(create("small", `${shortDate.format(asDate(event.date))} · ${event.time}${event.room ? ` · ${event.room}` : ""}`));
        const row = create("li");
        row.append(label);
        return row;
    });
    element("upcoming").replaceChildren(...(entries.length ? entries : [create("li", tr("No upcoming events."))]));
    element("schedulePreview").textContent = upcoming.length
        ? upcoming.length + " " + tr(upcoming.length === 1 ? "upcoming event" : "upcoming events")
        : tr("No upcoming events");
}

function updateCalendar(focusDay = false) {
    const grid = element("calendarDays");
    const currentKey = dateKey(selected);
    const weekStart = addDays(selected, -(selected.getDay() + 6) % 7);
    const first = new Date(selected.getFullYear(), selected.getMonth(), 1, 12);
    const last = new Date(selected.getFullYear(), selected.getMonth() + 1, 0, 12);
    grid.dataset.view = view;
    grid.replaceChildren();
    let focusTarget;
    let days = [selected];
    if (view === "week") {
        days = Array.from({length: 7}, (_, index) => addDays(weekStart, index));
    } else if (view === "month") {
        const offset = (first.getDay() + 6) % 7;
        days = Array.from({length: last.getDate() + offset}, (_, index) => index < offset ? null : addDays(first, index - offset));
    }
    if (view !== "day") {
        for (let index = 0; index < 7; index++) {
            grid.append(create("span", weekday.format(addDays(weekStart, index)), "calendar-label"));
        }
    }
    for (const date of days) {
        if (!date) {
            grid.append(create("span"));
            continue;
        }
        const key = dateKey(date);
        const items = eventsOn(key);
        const cell = create("div", null, "calendar-day");
        const button = create("button", null, "date-number");
        button.type = "button";
        button.setAttribute("aria-label", `${fullDate.format(date)}, ${items.length} ${tr("events")}`);
        button.setAttribute("aria-pressed", String(key === currentKey));
        if (key === todayKey) button.setAttribute("aria-current", "date");
        button.textContent = date.getDate();
        cell.append(button);
        if (key === currentKey) cell.classList.add("selected-date");
        for (const event of items) {
            const chip = create("button", `${event.time}${event.end ? "–" + event.end : ""} ${event.subject}`, "calendar-chip");
            chip.type = "button";
            chip.dataset.kind = event.type === "Exam" ? "exam" : /^(TP|TD)$/i.test(event.session) ? "practical" : "class";
            chip.title = chip.textContent;
            chip.addEventListener("click", () => openEvent(event));
            cell.append(chip);
        }
        cell.addEventListener("click", e => {
            if (e.target.closest(".calendar-chip")) return;
            selected = date;
            updateCalendar(true);
        });
        if (key === currentKey) focusTarget = button;
        grid.append(cell);
    }
    const title = view === "day" ? fullDate.format(selected)
        : view === "month" ? monthTitle.format(selected)
        : `${shortDate.format(weekStart)} – ${shortDate.format(addDays(weekStart, 6))}, ${weekStart.getFullYear()}`;
    element("monthYear").textContent = title;
    element("selectedDate").textContent = fullDate.format(selected);

    const entries = eventsOn(currentKey).map(event => {
        const card = create("article", null, "day-event");
        const details = create("div", event.subject);
        details.append(create("small", [event.time, event.end, event.session || tr(event.type), event.room].filter(Boolean).join(" · ")));
        const edit = create("button", tr("Details"), "button button-outline");
        edit.type = "button";
        edit.addEventListener("click", () => openEvent(event));
        card.append(details, edit);
        return card;
    });
    element("dayEvents").replaceChildren(...(entries.length ? entries : [create("p", tr("No classes or exams scheduled."), "muted")]));
    showUpcoming();
    if (focusDay) focusTarget?.focus();
}

function stepPeriod(delta) {
    if (view === "month") {
        const end = new Date(selected.getFullYear(), selected.getMonth() + delta + 1, 0).getDate();
        selected = new Date(selected.getFullYear(), selected.getMonth() + delta, Math.min(selected.getDate(), end), 12);
    } else {
        selected = addDays(selected, delta * (view === "week" ? 7 : 1));
    }
    updateCalendar();
}

element("prevMonth").addEventListener("click", () => stepPeriod(-1));
element("nextMonth").addEventListener("click", () => stepPeriod(1));
element("today").addEventListener("click", () => {
    selected = new Date();
    updateCalendar();
});
for (const button of viewButtons) {
    button.addEventListener("click", () => {
        view = button.dataset.view;
        for (const option of viewButtons) option.setAttribute("aria-pressed", String(option === button));
        updateCalendar();
    });
}
element("scheduleForm").addEventListener("submit", async event => {
    event.preventDefault();
    const subject = element("subject").value.trim();
    if (!subject) {
        element("subject").focus();
        return;
    }
    const item = {date: dateKey(selected), subject, room: element("room").value.trim(),
        type: element("eventType").value, time: element("eventTime").value};
    element("addEvent").disabled = true;
    try {
        await persist({action:"personal", events:[item]});
        element("scheduleForm").reset();
        element("scheduleStatus").textContent = tr("Event added.");
    } catch (error) {
        element("scheduleStatus").textContent = error.message;
    } finally {
        element("addEvent").disabled = false;
    }
});

const legacy = {events: list(readJSON("events", [])), transactions: list(readJSON("transactions", [])), balance: readJSON("balance", null)};
const legacyPanel = element("legacyPanel");
if (!readJSON("epihub.legacyImported", false) && (legacy.events.length || legacy.transactions.length || Number.isFinite(legacy.balance))) {
    legacyPanel.hidden = false;
    element("importLegacy").addEventListener("click", async () => {
        const button = element("importLegacy");
        if (readJSON("epihub.legacyImported", false)) {
            legacyPanel.hidden = true;
            return;
        }
        button.disabled = true;
        try {
            await importWallet(legacy);
            if (legacy.events.length) await persist({action:"migrate", events:legacy.events});
            localStorage.setItem("epihub.legacyImported", "true");
            legacyPanel.hidden = true;
            updateCalendar();
            await loadHistory();
        } catch (error) {
            element("legacyStatus").textContent = error.message;
        } finally {
            button.disabled = false;
        }
    });
}

const resourceSearch = element("searchDocument");
const resourceFilter = element("filterDocument");
resourceSearch.value = new URLSearchParams(location.search).get("resource_q") || "";
function updateResources() {
    const query = resourceSearch.value.trim().toLowerCase();
    const kind = resourceFilter.value;
    let visible = 0;
    for (const resource of document.querySelectorAll("[data-resource]")) {
        resource.hidden = !resource.dataset.keywords.toLowerCase().includes(query) || (kind && resource.dataset.kind !== kind);
        if (!resource.hidden) visible++;
    }
    element("libraryEmpty").hidden = visible !== 0;
}
resourceSearch.addEventListener("input", updateResources);
resourceFilter.addEventListener("change", updateResources);

for (const preview of document.querySelectorAll("[data-preview]")) {
    preview.addEventListener("click", async event => {
        const tab = window.open("about:blank", "_blank");
        if (!tab) return;
        event.preventDefault();
        tab.opener = null;
        tab.document.body.textContent = tr("Loading PDF…");
        const feedback = element("libraryStatus");
        try {
            const response = await fetch(preview.href);
            if (!response.ok || response.headers.get("Content-Type") !== "application/pdf") throw new Error(tr("PDF unavailable"));
            const documentUrl = URL.createObjectURL(await response.blob());
            tab.location.replace(documentUrl);
            window.setTimeout(() => URL.revokeObjectURL(documentUrl), 120_000);
        } catch {
            tab.close();
            feedback.hidden = false;
            feedback.textContent = tr("The PDF could not be opened. Try downloading it instead.");
        }
    });
}
updateCalendar();
initializeWallet();
updateResources();
