const root = document.documentElement;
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
        button.setAttribute("aria-label", dark ? "Use light theme" : "Use dark theme");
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
                link.textContent = query ? `Search academic resources for “${query}”` : "Academic library";
                query ? url.searchParams.set("resource_q", query) : url.searchParams.delete("resource_q");
            } else if (link.hasAttribute("data-market-link")) {
                link.textContent = query ? `Search marketplace for “${query}”` : "Marketplace listings";
                query ? url.searchParams.set("q", query) : url.searchParams.delete("q");
            } else {
                link.parentElement.hidden = !link.textContent.toLowerCase().includes(query.toLowerCase());
            }
            link.href = url;
        }
    }
    function openSearch() {
        if (searchDialog.open) return;
        searchInput.value = "";
        filterSearch();
        searchDialog.showModal();
        searchInput.focus();
    }
    searchButton.addEventListener("click", openSearch);
    searchInput.addEventListener("input", filterSearch);
    searchDialog.addEventListener("click", event => {
        if (event.target === searchDialog || event.target.closest("a")) searchDialog.close();
    });
    document.addEventListener("keydown", event => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
            event.preventDefault();
            openSearch();
        }
    });
}

for (const form of document.querySelectorAll("form[data-confirm]")) {
    form.addEventListener("submit", event => {
        if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
}
for (const form of document.querySelectorAll('form[enctype="multipart/form-data"]')) {
    form.addEventListener("submit", () => {
        const button = form.querySelector('[type="submit"]');
        button.textContent = "Uploading…";
        button.disabled = true;
    });
    window.addEventListener("pageshow", event => {
        if (event.persisted) location.reload();
    });
}