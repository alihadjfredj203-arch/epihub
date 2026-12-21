(() => {
    const prefix = "epihub.draft.";
    const token = document.querySelector('input[name="csrf_token"]')?.value;
    const forms = document.querySelectorAll("form[data-draft]");
    const encoder = new TextEncoder();
    let storage;
    try {
        storage = sessionStorage;
    } catch {
        // Storage can be disabled in private browsing.
    }

    function clearAll() {
        for (const key of Object.keys(storage)) {
            if (key.startsWith(prefix)) storage.removeItem(key);
        }
    }

    // Ordinary form submissions redirect on success. A validation error renders
    // directly, so leave its draft available when the user returns to the form.
    const pending = prefix + "submitted";
    if (storage) {
        const submitted = storage.getItem(pending);
        const navigation = performance.getEntriesByType("navigation")[0];
        if (submitted?.startsWith(prefix) && navigation?.redirectCount) storage.removeItem(submitted);
        storage.removeItem(pending);
        document.querySelectorAll('form[action="/logout"]').forEach(form =>
            form.addEventListener("submit", clearAll));
    }
    if (!forms.length || !token) return;

    // The random session token in the form rotates on login. Neither it nor
    // the encryption key is written to browser storage.
    const key = storage && crypto.subtle && crypto.subtle.digest("SHA-256", encoder.encode("epihub/draft/v1/" + token))
        .then(bytes => crypto.subtle.importKey("raw", bytes, "AES-GCM", false, ["encrypt", "decrypt"]));

    function attach(form) {
        const notice = document.createElement("div");
        notice.className = "draft-notice";
        notice.hidden = true;
        notice.setAttribute("role", "status");
        if (form.matches(".post-line, .market-search")) form.after(notice);
        else form.append(notice);

        let id, fields, original;
        let dirty = false;
        let revision = 0;
        const name = field => field.dataset.field || field.name || field.id;
        function read() {
            const values = {};
            for (const field of fields) {
                if (field.type !== "radio" || field.checked) values[name(field)] = field.value;
            }
            return values;
        }

        function fill(values) {
            for (const field of fields) {
                const value = values[name(field)];
                if (field.type === "radio") field.checked = field.value === value;
                else if (value !== undefined) {
                    if (field.tagName === "SELECT" && ![...field.options].some(option => option.value === value)) continue;
                    field.value = value;
                    field.dispatchEvent(new Event("input"));
                    field.dispatchEvent(new Event("change"));
                }
            }
        }

        function clear() {
            revision++;
            dirty = false;
            storage?.removeItem(id);
            notice.hidden = true;
        }

        function warning() {
            notice.textContent = tr("This draft could not be saved in this tab.");
            notice.hidden = false;
        }

        async function save() {
            const version = ++revision;
            // Never overwrite unrelated changes made in another tab.
            const values = Object.fromEntries(Object.entries(read()).filter(([field, value]) => value !== original[field]));
            if (!Object.keys(values).length) return clear();
            dirty = true;
            if (!key) return warning();
            const file = [...form.querySelectorAll('input[type="file"]')].some(field => field.files.length);
            const data = JSON.stringify({values, day: form.dataset.day, file});
            try {
                const iv = crypto.getRandomValues(new Uint8Array(12));
                const encrypted = await crypto.subtle.encrypt(
                    {name: "AES-GCM", iv, additionalData: encoder.encode(id)}, await key, encoder.encode(data)
                );
                if (revision !== version) return;
                storage.setItem(id, btoa(String.fromCharCode(...iv, ...new Uint8Array(encrypted))));
            } catch {
                warning();
            }
        }

        async function open() {
            const version = ++revision;
            dirty = false;
            notice.hidden = true;
            const path = new URL(form.action).pathname;
            id = prefix + path + ":" + (form.dataset.draftId || form.id);
            const allowed = form.dataset.draft.split(" ");
            fields = [...form.elements].filter(field =>
                field.matches("input, textarea, select") && allowed.includes(name(field)) &&
                !["file", "hidden"].includes(field.type) &&
                (name(field) === "student_id" || (field.type !== "password" && !field.closest(".secret-field"))));
            original = read();
            const saved = storage?.getItem(id);
            if (!saved || !key) return;

            let draft;
            try {
                const bytes = Uint8Array.from(atob(saved), ch => ch.charCodeAt(0));
                const decrypted = await crypto.subtle.decrypt(
                    {name: "AES-GCM", iv: bytes.slice(0, 12), additionalData: encoder.encode(id)},
                    await key, bytes.slice(12)
                );
                draft = JSON.parse(new TextDecoder().decode(decrypted));
            } catch {
                // The session has changed or this draft is no longer readable.
                if (revision === version) clear();
                return;
            }
            if (revision !== version) return;
            dirty = true;
            const details = form.closest("details");
            if (details) details.open = true;
            if (draft.values.student_id) {
                const requireId = form.querySelector('input[type="radio"][name="id_mode"][value="id"]');
                if (requireId) requireId.checked = true;
            }
            fill(draft.values);
            if (draft.day) form.dataset.day = draft.day;
            form.dispatchEvent(new Event("draft:restore"));
            const discard = document.createElement("button");
            discard.type = "button";
            discard.textContent = tr("Discard draft");
            discard.onclick = () => {
                fill(original);
                clear();
            };
            notice.replaceChildren(tr("Draft restored"), discard);
            if (draft.file) notice.append(tr("Reselect your file before submitting."));
            notice.hidden = false;
        }

        function changed(event) {
            if (fields?.includes(event.target) || event.target.type === "file") save();
        }
        form.addEventListener("input", changed);
        form.addEventListener("change", changed);
        form.addEventListener("draft:context", () => {
            if (dirty) save();
        });
        form.addEventListener("draft:clear", clear);
        form.addEventListener("reset", clear);
        form.addEventListener("submit", event => {
            if (event.defaultPrevented || !storage) return;
            if (form.method === "get") clear();
            else if (storage.getItem(id)) storage.setItem(pending, id);
        });
        if (form.hasAttribute("data-draft-dynamic")) form.addEventListener("draft:open", open);
        else open();
    }

    forms.forEach(attach);
    // Back/forward cache may otherwise resurrect submitted forms after logout.
    window.addEventListener("pageshow", event => {
        if (event.persisted) location.reload();
    });
})();
