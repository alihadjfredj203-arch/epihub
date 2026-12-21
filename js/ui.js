const root = document.documentElement;
const translations = JSON.parse(document.getElementById("translations")?.textContent || "{}");
function tr(message, values) {
    const text = Object.hasOwn(translations, message) ? translations[message] : message;
    return values ? text.replace(/\{(\w+)\}/g, (_, key) => values[key]) : text;
}

const languageMenu = document.querySelector(".language-menu");
if (languageMenu) {
    const url = new URL(location.href);
    if (url.searchParams.has("lang")) {
        url.searchParams.delete("lang");
        history.replaceState(history.state, "", url);
    }
    languageMenu.addEventListener("click", event => {
        const link = event.target.closest("a");
        if (link) link.hash = location.hash;
    });
    document.addEventListener("click", event => {
        if (!languageMenu.contains(event.target)) languageMenu.open = false;
    });
    languageMenu.addEventListener("keydown", event => {
        if (event.key === "Escape") {
            languageMenu.open = false;
            languageMenu.querySelector("summary").focus();
        }
    });
}
const themePreference = "epihub.theme";
const darkMode = window.matchMedia("(prefers-color-scheme: dark)");

function readPreference(key) {
    try {
        return localStorage.getItem(key);
    } catch {
        return null;
    }
}

function savePreference(key, value) {
    try {
        localStorage.setItem(key, value);
    } catch {
        return false;
    }
    return true;
}

const theme = readPreference(themePreference);
if (theme === "light" || theme === "dark") {
    root.dataset.theme = theme;
}
function updateThemeControls() {
    const dark = (root.dataset.theme || (darkMode.matches ? "dark" : "light")) === "dark";
    for (const button of document.querySelectorAll("[data-theme-toggle]")) {
        button.setAttribute("aria-pressed", String(dark));
        button.setAttribute("aria-label", dark ? tr("Use light theme") : tr("Use dark theme"));
    }
}
for (const button of document.querySelectorAll("[data-theme-toggle]")) {
    button.addEventListener("click", () => {
        const current = root.dataset.theme || (darkMode.matches ? "dark" : "light");
        root.dataset.theme = current === "dark" ? "light" : "dark";
        savePreference(themePreference, root.dataset.theme);
        updateThemeControls();
    });
}
darkMode.addEventListener("change", updateThemeControls);
updateThemeControls();

const shell = document.querySelector("[data-shell]");
const adminBell = document.querySelector(".admin-bell");
if (adminBell) {
    const badge = adminBell.querySelector("b");
    let checking = false;
    async function refreshAdminBell() {
        if (document.hidden || checking) return;
        checking = true;
        try {
            const response = await fetch(adminBell.dataset.countUrl);
            if (!response.ok || response.redirected) return;
            const {admin_unread: count, chat_unread: unread, reports} = await response.json();
            const reportBadge = document.getElementById("reportUnread");
            if (reportBadge) {
                reportBadge.hidden = !reports;
                reportBadge.textContent = reports;
            }
            const chat = document.getElementById("chatUnread");
            if (chat) {
                chat.hidden = unread === 0;
                chat.textContent = unread;
            }
            if (badge.textContent === String(count)) return;
            badge.hidden = count === 0;
            badge.textContent = String(count);
            adminBell.setAttribute("aria-label", adminBell.title + " (" + count + ")");
        } catch {
            // Keep the last known count while offline.
        } finally {
            checking = false;
        }
    }
    document.addEventListener("visibilitychange", refreshAdminBell);
    setInterval(refreshAdminBell, 15000);
}
if (shell) {
    const toggle = document.querySelector("[data-sidebar-toggle]");
    const mobile = window.matchMedia("(max-width: 760px)");
    function updateSidebar() {
        const expanded = mobile.matches ? shell.hasAttribute("data-menu-open") : !shell.hasAttribute("data-collapsed");
        toggle.setAttribute("aria-expanded", String(expanded));
    }
    if (readPreference("epihub.sidebar") === "collapsed") {
        shell.setAttribute("data-collapsed", "");
    }
    toggle.addEventListener("click", () => {
        if (mobile.matches) {
            shell.toggleAttribute("data-menu-open");
        } else {
            const collapsed = shell.toggleAttribute("data-collapsed");
            savePreference("epihub.sidebar", collapsed ? "collapsed" : "expanded");
        }
        updateSidebar();
    });
    function closeSidebar() {
        shell.removeAttribute("data-menu-open");
        updateSidebar();
    }
    mobile.addEventListener("change", closeSidebar);
    document.querySelector("#sidebar").addEventListener("click", event => {
        if (event.target.closest("a")) closeSidebar();
    });
    document.addEventListener("click", event => {
        if (shell.hasAttribute("data-menu-open") && !event.target.closest("#sidebar, [data-sidebar-toggle]")) {
            closeSidebar();
        }
        const profile = document.querySelector(".profile-menu");
        if (profile.open && !profile.contains(event.target)) profile.open = false;
    });
    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && shell.hasAttribute("data-menu-open")) {
            closeSidebar();
            toggle.focus();
        }
    });
    updateSidebar();

    const dashboardLink = document.querySelector('[data-nav="dashboard"]');
    if (dashboardLink?.hasAttribute("aria-current")) {
        function updateActiveSection() {
            const hash = location.hash.slice(1);
            for (const link of document.querySelectorAll("[data-nav]")) {
                const active = hash ? link.dataset.nav === hash : link === dashboardLink;
                link.classList.toggle("is-current", active);
                if (active) {
                    link.setAttribute("aria-current", "location");
                } else {
                    link.removeAttribute("aria-current");
                }
            }
        }
        window.addEventListener("hashchange", updateActiveSection);
        updateActiveSection();
    }
}

const searchDialog = document.querySelector("[data-search-dialog]");
if (searchDialog) {
    const searchButton = document.querySelector("[data-search-open]");
    const searchInput = searchDialog.querySelector("[data-search-input]");
    const links = searchDialog.querySelectorAll(".search-results a");
    function filterSearch() {
        const query = searchInput.value.trim();
        for (const link of links) {
            const url = new URL(link.getAttribute("href"), location.origin);
            if (link.hasAttribute("data-library-link")) {
                link.textContent = query ? tr("Search academic resources for “{query}”", {query}) : tr("Academic library");
                query ? url.searchParams.set("resource_q", query) : url.searchParams.delete("resource_q");
            } else if (link.hasAttribute("data-market-link")) {
                link.textContent = query ? tr("Search marketplace for “{query}”", {query}) : tr("Marketplace listings");
                query ? url.searchParams.set("q", query) : url.searchParams.delete("q");
            } else {
                link.parentElement.hidden = !link.textContent.toLowerCase().includes(query.toLowerCase());
            }
            link.href = url;
        }
    }
    function openSearch() {
        if (searchDialog.open) return;
        filterSearch();
        searchDialog.showModal();
        searchInput.focus();
        searchInput.select();
    }
    searchButton.addEventListener("click", openSearch);
    searchInput.form.addEventListener("submit", event => event.preventDefault());
    searchInput.addEventListener("input", filterSearch);
    searchDialog.addEventListener("click", event => {
        if (event.target.closest("a")) searchInput.form.reset();
        if (event.target === searchDialog || event.target.closest("a")) searchDialog.close();
    });
    document.addEventListener("keydown", event => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
            event.preventDefault();
            openSearch();
        }
    });
}

document.addEventListener("submit", event => {
    const message = event.target.dataset.confirm;
    if (message && !window.confirm(message)) event.preventDefault();
});
for (const form of document.querySelectorAll('form[enctype="multipart/form-data"]')) {
    form.addEventListener("submit", () => {
        const button = form.querySelector('[type="submit"]');
        button.textContent = tr("Uploading…");
        button.disabled = true;
    });
    window.addEventListener("pageshow", event => {
        if (event.persisted) location.reload();
    });
}

for (const field of document.querySelectorAll(".access-hint [name=student_id]")) {
    const form = field.form;
    function syncStudentId() {
        const admin = form.elements.portal?.value === "admin";
        for (const option of form.querySelectorAll("#loginIdChoice input")) {
            option.disabled = admin;
            option.required = !admin;
        }
        field.required = !admin && form.elements.id_mode.value === "id";
        field.disabled = !field.required;
        if (field.disabled) field.value = "";
    }
    form.addEventListener("change", syncStudentId);
    window.addEventListener("pageshow", syncStudentId);
    syncStudentId();
}

// Keep the original input and its autofill attributes. The toggle sits outside its label.
document.querySelectorAll('input[type="password"]').forEach((input, index) => {
    const label = input.closest("label");
    const field = document.createElement("span");
    field.className = "secret-field";
    input.id ||= "secret-" + index;
    if (label) {
        label.htmlFor = input.id;
        const group = document.createElement("div");
        group.className = label.className;
        label.className = "";
        label.before(group);
        group.append(label, field);
        group.classList.add("secret-group");
    } else {
        input.before(field);
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "secret-toggle";
    button.setAttribute("aria-controls", input.id);
    button.innerHTML = `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
        <path d="M2 12Q12 -3 22 12Q12 27 2 12Z"/><circle cx="12" cy="12" r="3"/>
        <path d="M3 3L21 21"/></svg>`;
    field.append(input, button);

    function reveal(visible) {
        input.type = visible ? "text" : "password";
        button.setAttribute("aria-pressed", String(visible));
        button.title = tr(visible ? "Hide" : "Show");
        const name = input.labels[0]?.textContent.trim() || input.getAttribute("aria-label");
        button.setAttribute("aria-label", button.title + " · " + name);
    }
    button.addEventListener("click", () => reveal(input.type === "password"));
    input.form.addEventListener("reset", () => reveal(false));
    input.closest("dialog")?.addEventListener("close", () => reveal(false));
    window.addEventListener("pagehide", () => reveal(false));
    reveal(false);
});
