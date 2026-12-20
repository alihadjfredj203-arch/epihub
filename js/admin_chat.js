(() => {
    const form = document.getElementById("chatForm");
    const stream = document.getElementById("chatStream");
    const log = document.getElementById("chatLog");
    const older = document.getElementById("olderMessages");
    const jump = document.getElementById("jumpChat");
    const badge = document.getElementById("chatUnread");
    const status = document.getElementById("chatStatus");
    const input = form.elements.body;
    const send = form.querySelector("button");
    const dates = new Intl.DateTimeFormat(document.documentElement.lang, {dateStyle:"medium", timeStyle:"short"});
    let loading = false, repeat = false, expired = false, reading = false, read = 0;

    function notice(message) {
        status.textContent = tr(message);
        status.hidden = false;
    }

    async function request(url, options) {
        const response = await fetch(url, options);
        if (response.redirected || [401, 403].includes(response.status)) {
            expired = true;
            send.disabled = older.disabled = true;
            log.replaceChildren();
            notice("Sign in again to continue chatting.");
            throw new Error();
        }
        if (!response.ok || expired) throw new Error();
        return response;
    }

    function post(url, fields) {
        return request(url, {method:"POST", body:new URLSearchParams({
            csrf_token:form.elements.csrf_token.value, ...fields
        })});
    }

    function render(message) {
        const row = document.createElement("article");
        row.dataset.id = message.id;
        row.className = message.mine ? "chat-message mine" : "chat-message";
        const author = document.createElement("strong");
        author.textContent = message.mine ? tr("You") : message.first_name + " " + message.last_name;
        const body = document.createElement("p");
        body.textContent = message.body;
        const time = document.createElement("time");
        time.dateTime = message.created_at.replace(" ", "T") + "Z";
        time.textContent = dates.format(new Date(time.dateTime));
        row.append(author, body, time);
        return row;
    }

    function atBottom() {
        return stream.scrollHeight - stream.scrollTop - stream.clientHeight < 36;
    }

    async function markRead() {
        if (document.hidden || expired || !atBottom()) return;
        jump.hidden = true;
        const last = Number(log.lastElementChild?.dataset.id);
        if (!last || last <= read || reading) return;
        reading = true;
        try {
            await post(form.dataset.read, {last});
            read = last;
            badge.hidden = true;
            badge.textContent = "0";
        } catch {
            // Retry at the next refresh.
        } finally {
            reading = false;
        }
    }

    async function refresh() {
        if (document.hidden || expired) return;
        if (loading) {
            repeat = true;
            return;
        }
        loading = true;
        try {
            const last = log.lastElementChild?.dataset.id;
            const response = await request(form.action + (last ? "?after=" + last : ""));
            const {messages, more} = await response.json();
            const follow = !last || atBottom();
            if (!last) older.hidden = !more;
            log.append(...messages.map(render));
            document.getElementById("chatEmpty").hidden = !!log.childElementCount;
            if (follow) stream.scrollTop = stream.scrollHeight;
            else if (messages.length) jump.hidden = false;
            if (last && more) repeat = true;
            else markRead();
            if (status.textContent === tr("Unable to load messages. Retrying…")) status.hidden = true;
        } catch {
            if (!expired) notice("Unable to load messages. Retrying…");
        } finally {
            loading = false;
            if (repeat) {
                repeat = false;
                refresh();
            }
        }
    }

    older.onclick = async () => {
        older.disabled = true;
        try {
            const first = log.firstElementChild;
            const response = await request(form.action + "?before=" + first.dataset.id);
            const {messages, more} = await response.json();
            const top = first.getBoundingClientRect().top;
            log.prepend(...messages.map(render));
            older.hidden = !more;
            stream.scrollTop += first.getBoundingClientRect().top - top;
        } catch {
            if (!expired) notice("Unable to load messages. Retrying…");
        } finally {
            older.disabled = expired;
        }
    };
    jump.onclick = () => { stream.scrollTop = stream.scrollHeight; };
    stream.addEventListener("scroll", markRead);
    form.onsubmit = async event => {
        event.preventDefault();
        const draft = input.value;
        if (!draft.trim() || send.disabled) return;
        send.disabled = true;
        try {
            await post(form.action, {body:draft});
            if (input.value === draft) input.value = "";
            status.hidden = true;
            stream.scrollTop = stream.scrollHeight;
            refresh();
        } catch {
            if (!expired) notice("Message not sent. Please try again.");
        } finally {
            send.disabled = expired;
            input.focus();
        }
    };
    input.onkeydown = event => {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
            event.preventDefault();
            form.requestSubmit();
        }
    };
    document.addEventListener("visibilitychange", refresh);
    setInterval(refresh, 4000);
    refresh();
})();
