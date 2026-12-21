(() => {
    const dialog = document.querySelector(".campus-tour");
    const card = dialog.querySelector(".tour-card");
    const spot = dialog.querySelector(".tour-spot");
    const launch = document.querySelector("[data-tour-open]");
    const next = card.querySelector("[data-next]");
    const back = card.querySelector("[data-back]");
    const demo = card.querySelector(".tour-demo");
    const page = dialog.dataset.page === "social.rules" ? "social.feed" : dialog.dataset.page;
    const steps = [
        {page: "dashboard", target: ".dashboard-hero", title: "Welcome to EPIHUB!",
            note: "Start here for a snapshot of your day. Follow the spotlight around campus and try the controls as you go."},
        {page: "dashboard", nav: "schedule", target: "#calendarDays", title: "Plan your week",
            note: "Try a different view below. Import a timetable or pick a date to add a class. An exam replaces all classes that day.",
            controls: "#schedule button[data-view]"},
        {page: "dashboard", nav: "wallet", target: ".balance-panel", title: "Where did my budget go?",
            note: "Record a lunch expense or a top-up in TND, then filter your history by date. QR payments and top-ups are simulations. No real money moves."},
        {page: "dashboard", nav: "library", target: ".library-campus", title: "Find notes for your next exam",
            note: "Filter the shared catalogue by level to find course materials. Add your own documents and choose whether to keep them private or share them."},
        {page: "social.feed", target: document.querySelector(".composer") ? ".composer" : ".community-heading", title: "Start a study group",
            note: document.querySelector(".community-rules")
                ? "Read the rules before joining. You can continue the tour without accepting them. Once inside, share posts, react and comment."
                : "Read the rules, then post a question with photos or a video. Signed-in members can react and comment. Use Report to alert the admins."},
        {page: "marketplace", target: ".market-heading", title: "Give a textbook a second life",
            note: "Publish a listing or send an exchange proposal. Contact details stay private until the proposal is accepted and both students agree to share."},
        {page: "places.index", target: "#place-map", title: "Take a break in Sousse",
            note: "Try a category below. Open a pin to read reviews or recommend your own favourite spot.",
            controls: ".place-tabs [data-filter]"},
        {page: "notifications.index", target: ".tabs", title: "Catch up between classes",
            note: "Open the bell to check campus announcements, academic updates and exchange requests. Filter by category or show only unread alerts."},
        {page: "users.profile", target: ".photo-editor", title: "Make EPIHUB yours",
            note: "Change your photo, contact details or password here. Your photo appears next to your posts and comments."},
        {page: "users.profile", target: ".topbar-actions", title: "Your campus shortcuts", fixed: true,
            note: "Try the theme switch below. Change language in the top bar or press Ctrl + K to search. Replay the tour from your dashboard.",
            controls: "[data-theme-toggle]"}
    ];
    const link = step => document.querySelector(`[data-nav="${step.nav || step.page}"]`);
    const label = step => link(step).getAttribute("aria-label");
    let index, target;

    // Keep both the live feature and the guide visible, even after fonts or data load.
    function position() {
        if (!dialog.open) return;
        const width = dialog.clientWidth;
        const height = dialog.clientHeight;
        const top = steps[index].fixed ? 0 : 88;
        const gap = 22;
        const available = Math.max(48, height - top - card.offsetHeight - gap - 18);
        const rect = target.getBoundingClientRect();
        const focusHeight = Math.min(available, rect.height);
        const ideal = top + Math.max(0, (available - focusHeight) / 2);
        const crop = target.id === "place-map" ? (rect.height - focusHeight) / 2 : 0;
        if (top) window.scrollBy({top: rect.top + crop - ideal, behavior: "instant"});
        const box = target.getBoundingClientRect();
        const y = Math.max(4, Math.min(box.top + crop, top + available - focusHeight));
        const x = Math.max(6, box.left - 5);
        const right = Math.min(width - 6, box.right + 5);
        const center = (x + right) / 2;
        const left = Math.max(10, Math.min(center - card.offsetWidth / 2, width - card.offsetWidth - 10));
        Object.assign(spot.style, {
            left: x + "px", top: y - 4 + "px", width: right - x + "px", height: focusHeight + 8 + "px"
        });
        card.style.left = left + "px";
        card.style.top = y + focusHeight + gap + "px";
    }

    // Use the same controls as the page, so previews reflect the student's actual data.
    function previews(selector) {
        demo.replaceChildren();
        demo.hidden = !selector;
        if (!selector) return;
        const controls = [...document.querySelectorAll(selector)];
        function sync() {
            controls.forEach((control, i) => {
                const button = demo.children[i];
                button.textContent = control.getAttribute("aria-label") || control.textContent.trim();
                button.setAttribute("aria-pressed", control.getAttribute("aria-pressed"));
            });
            position();
        }
        for (const control of controls) {
            const button = document.createElement("button");
            button.type = "button";
            button.addEventListener("click", () => {
                control.click();
                sync();
            });
            demo.append(button);
        }
        sync();
    }

    const observer = new ResizeObserver(position);
    function travel(to) {
        const step = steps[to];
        if (!step) return;
        const fragment = "#tour-" + (to + 1);
        if (step.page !== page) {
            const destination = new URL(link(step).href);
            destination.hash = fragment;
            location.replace(destination);
            return;
        }
        index = to;
        history.replaceState(history.state, "", fragment);
        target = document.querySelector(step.target) || document.querySelector("main");
        const heading = card.querySelector(".tour-head .tile-icon");
        heading.replaceChildren(link(step).querySelector("svg").cloneNode(true));
        card.querySelector("[data-topic]").textContent = (index + 1) + " / " + steps.length + " · " + label(step);
        card.querySelector(".tour-progress").style.setProperty("--progress", (index + 1) * 100 / steps.length + "%");
        card.querySelector("#tour-title").textContent = tr(step.title);
        card.querySelector("#tour-note").textContent = tr(step.note);
        back.hidden = !index;
        next.querySelector("span").textContent = steps[index + 1] ? label(steps[index + 1]) : tr("Back to dashboard");
        previews(step.controls);
        if (!dialog.open) dialog.showModal();
        observer.disconnect();
        for (const element of [target, card, dialog, document.querySelector("main")]) observer.observe(element);
        position();
        card.scrollTop = 0;
        next.focus({preventScroll: true});
    }

    function stop() {
        observer.disconnect();
        dialog.close();
        history.replaceState(history.state, "", location.pathname + location.search + link(steps[index]).hash);
        window.dispatchEvent(new Event("hashchange"));
    }

    function start() {
        travel(0);
        // Mark the introduction as seen before the tour leaves the dashboard.
        if (dialog.dataset.tourPending) {
            const data = new FormData();
            data.set("csrf_token", dialog.dataset.token);
            if (navigator.sendBeacon(dialog.dataset.tourPending, data)) delete dialog.dataset.tourPending;
        }
    }

    next.onclick = () => {
        if (index < steps.length - 1) travel(index + 1);
        else location.replace(link(steps[0]).href);
    };
    back.onclick = () => travel(index - 1);
    card.querySelector("[data-skip]").onclick = stop;
    dialog.addEventListener("cancel", event => {
        event.preventDefault();
        stop();
    });
    dialog.addEventListener("keydown", event => {
        if (event.altKey || event.ctrlKey || event.metaKey) return;
        if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
            event.preventDefault();
            travel(index + (event.key === "ArrowRight" ? 1 : -1));
        }
    });
    if (launch) {
        launch.hidden = false;
        launch.onclick = start;
    }
    const resume = Number(location.hash.match(/^#tour-(\d+)$/)?.[1]) - 1;
    if (dialog.dataset.tourPending) start();
    else if (steps[resume]?.page === page) travel(resume);
})();
