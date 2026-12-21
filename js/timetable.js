const importDialog = element("timetableDialog");
const analyzeForm = element("analyzeForm");
const review = element("reviewForm");
const editor = element("eventDialog");
const detected = element("detectedClass");
const subgroup = element("mySubgroup");
const examStart = element("examStart");
const examEnd = element("examEnd");
const drop = element("timetableDrop");
const weekdays = [tr("Monday"), tr("Tuesday"), tr("Wednesday"), tr("Thursday"), tr("Friday"), tr("Saturday"), tr("Sunday")];
let batches = [];
let candidates = [];
let analysis;
let currentEvent;
let busy = false;
let calendarVersion = 0;

function statusText(id, text) {
    element(id).textContent = text;
    element(id).hidden = !text;
}

async function calendarRequest(url, options) {
    const response = await fetch(url, options);
    if (response.redirected || response.status === 403) throw new Error(tr("Sign in again to access your schedule."));
    if (response.status === 413) throw new Error(tr("This document is too large."));
    const result = await response.json().catch(() => null);
    if (!response.ok || !result) throw new Error(tr(result?.error) || tr("Could not complete this calendar request."));
    return result;
}

async function refreshSchedule() {
    const version = ++calendarVersion;
    const result = await calendarRequest(review.action);
    if (version !== calendarVersion) return;
    events = result.events;
    batches = result.batches;
    element("deleteTimetable").hidden = !batches.length;
    updateCalendar();
}

async function persist(payload) {
    const body = new FormData();
    body.set("csrf_token", analyzeForm.elements.csrf_token.value);
    body.set("payload", JSON.stringify(payload));
    const result = await calendarRequest(review.action, {method: "POST", body});
    await refreshSchedule();
    return result;
}

const deleteDialog = element("deleteTimetableDialog");
const timetableChoice = element("timetableToDelete");
const confirmDelete = element("confirmTimetableDelete");
const cancelDelete = element("cancelTimetableDelete");

function updateDeleteWarning() {
    const batch = batches.find(item => item.id === Number(timetableChoice.value));
    confirmDelete.disabled = !batch;
    statusText("deleteTimetableError", "");
    statusText("timetableWarning", batch
        ? tr("Are you sure you want to delete “{label}”? This removes {count} calendar {entries}, including any edits.",
            {label:batch.label, count:batch.entries, entries:tr(batch.entries === 1 ? "entry" : "entries")})
        : tr("Choose the timetable you want to delete."));
}

element("deleteTimetable").onclick = () => {
    timetableChoice.replaceChildren(...batches.map(batch => new Option(`${batch.label} (#${batch.id})`, batch.id)));
    if (batches.length > 1) {
        timetableChoice.prepend(new Option(tr("Select a timetable"), ""));
        timetableChoice.value = "";
    }
    updateDeleteWarning();
    deleteDialog.showModal();
};
timetableChoice.onchange = updateDeleteWarning;
cancelDelete.onclick = () => deleteDialog.close();
deleteDialog.oncancel = event => {
    if (timetableChoice.disabled) event.preventDefault();
};
confirmDelete.onclick = async () => {
    const batch = batches.find(item => item.id === Number(timetableChoice.value));
    if (!batch) return;
    confirmDelete.disabled = cancelDelete.disabled = timetableChoice.disabled = true;
    try {
        await persist({action:"delete_timetable", id:batch.id, entries:batch.entries, confirmed:true});
        deleteDialog.close();
        statusText("importNotice", tr("Deleted timetable “{label}”.", {label:batch.label}));
        if (!batches.length) element("openTimetable").focus();
    } catch (error) {
        statusText("deleteTimetableError", error.message);
    } finally {
        confirmDelete.disabled = cancelDelete.disabled = timetableChoice.disabled = false;
    }
};

function field(container, item, key, title, type = "text", required = false) {
    const label = create("label", title);
    const control = create(Array.isArray(type) ? "select" : "input");
    if (Array.isArray(type)) {
        for (const [value, name] of type) control.add(new Option(name, value));
    } else {
        control.type = type;
        control.maxLength = 160;
    }
    control.value = item[key] ?? "";
    control.required = required;
    control.dataset.field = key;
    const mark = () => {
        control.classList.toggle("needs-review", !control.value && (required || key !== "subgroup"));
    };
    control.addEventListener("input", () => {
        item[key] = ["interval", "phase", "weekday"].includes(key) ? Number(control.value) : control.value;
        mark();
    });
    mark();
    label.append(control);
    container.append(label);
    return control;
}

function eventFields(container, item, preview) {
    const recurring = preview && item.type === "Class";
    field(container, item, "subject", tr("Subject"), "text", true);
    if (recurring) {
        field(container, item, "weekday", tr("Day"), weekdays.map((name, index) => [index, name]), true);
    } else {
        field(container, item, "date", "Date", "date", true);
    }
    field(container, item, "time", tr("Start"), "time", true);
    field(container, item, "end", tr("End"), "time", preview || item.interval !== undefined);
    field(container, item, "room", tr("Room or lab"));
    field(container, item, "session", tr("Session type"));
    if (item.type === "Class") {
        field(container, item, "teacher", tr("Teacher"));
        field(container, item, "floor", tr("Floor"));
    }
    if (!preview) field(container, item, "group", "Class");
    const groupField = field(container, item, "subgroup", tr("Subgroup(s)"));
    if (item.ambiguous) groupField.classList.add("needs-review");
    if (recurring) {
        const repeat = field(container, item, "interval", tr("Frequency"), [["", "Check frequency"], [1, "Weekly"], [2, "Every two weeks"]], true);
        const phase = field(container, item, "phase", tr("Starts in"), [["", "Choose week"], [1, "Week 1"], [2, "Week 2"]]);
        function togglePhase() {
            phase.required = repeat.value === "2";
            phase.parentElement.hidden = !phase.required;
        }
        repeat.addEventListener("change", togglePhase);
        togglePhase();
    }
}

function groupsFor(item) {
    return item.subgroup.split("/").map(part => part.trim().toUpperCase()).filter(Boolean);
}

function activeRows() {
    return candidates.filter(item => item.group === detected.value);
}

function eligible(item) {
    const groups = groupsFor(item);
    return !groups.length || groups.includes(subgroup.value.trim().toUpperCase());
}

function updateSelection() {
    let count = 0;
    let outsideRange = false;
    for (const item of activeRows()) {
        const allowed = eligible(item);
        item.checkbox.disabled = !allowed;
        item.checkbox.checked = allowed && item.selected;
        for (const control of item.fields.querySelectorAll("input, select")) {
            control.disabled = !item.checkbox.checked && control.dataset.field !== "subgroup";
        }
        item.card.classList.toggle("excluded", !item.checkbox.checked);
        if (item.checkbox.checked) {
            count++;
            if (item.type === "Exam" && examStart.value && examEnd.value &&
                (item.date < examStart.value || item.date > examEnd.value)) outsideRange = true;
        }
    }
    element("previewCount").textContent = tr("{count} of {total} selected for this group", {count, total:activeRows().length});
    statusText("examRangeError", outsideRange ? tr("Some selected exams fall outside the range. Adjust the range or correct their dates.") : "");
    review.querySelector("button[type=submit]").disabled = !count || busy || outsideRange;
}

function applyExamRange(shiftDates) {
    examEnd.min = examStart.value;
    for (const item of activeRows()) {
        const control = item.fields.querySelector('[data-field="date"]');
        control.min = examStart.value;
        control.max = examEnd.value;
        if (shiftDates && examStart.value) {
            item.date = dateKey(addDays(asDate(examStart.value), item.dayOffset));
            control.value = item.date;
            control.classList.toggle("needs-review", !control.value);
        }
    }
    review.querySelector('input[type="checkbox"][required]').checked = false;
    updateSelection();
}

examStart.addEventListener("input", () => applyExamRange(true));
examEnd.addEventListener("input", () => applyExamRange(false));

function showRows() {
    const list = element("previewRows");
    list.replaceChildren();
    for (const item of activeRows()) {
        const card = create("article", null, "preview-event");
        const header = create("div", null, "section-head");
        const label = create("label");
        const checkbox = create("input");
        checkbox.type = "checkbox";
        label.append(checkbox, document.createTextNode(tr("Include event")));
        const remove = create("button", tr("Remove"), "button-outline");
        remove.type = "button";
        const fields = create("fieldset", null, "event-fields");
        eventFields(fields, item, true);
        checkbox.addEventListener("change", () => {
            item.selected = checkbox.checked;
            updateSelection();
        });
        remove.addEventListener("click", () => {
            candidates = candidates.filter(other => other !== item);
            card.remove();
            updateSelection();
        });
        fields.querySelector('[data-field="subgroup"]').addEventListener("change", updateSelection);
        if (item.type === "Exam") fields.querySelector('[data-field="date"]').addEventListener("input", updateSelection);
        header.append(label, create("small", tr("Check recognition")), remove);
        card.append(header, fields);
        list.append(card);
        Object.assign(item, {card, checkbox, fields});
    }
    updateSelection();
}

function chooseGroup() {
    element("importGroup").value = detected.value;
    const groups = [...new Set(activeRows().flatMap(groupsFor))];
    element("subgroups").replaceChildren(...groups.map(group => new Option(group, group)));
    subgroup.value = groups.length === 1 ? groups[0] : "";
    subgroup.required = groups.length > 1;
    subgroup.placeholder = groups.join(" or ") || tr("Optional");
    element("firstPhase").value = "";
    showRows();
    const rows = activeRows();
    if (rows[0]?.type === "Exam") {
        const anchor = rows.find(item => item.sourceDate);
        examStart.value = anchor ? dateKey(addDays(asDate(anchor.sourceDate), -anchor.dayOffset)) : "";
        examEnd.value = anchor ? dateKey(addDays(asDate(examStart.value), rows.at(-1).dayOffset)) : "";
        applyExamRange(true);
    }
}

detected.addEventListener("change", chooseGroup);
subgroup.addEventListener("input", updateSelection);
element("firstPhase").addEventListener("change", event => {
    const slots = new Map();
    for (const item of activeRows()) {
        if (item.interval !== 2 || !eligible(item)) continue;
        const key = item.weekday + "-" + item.time;
        const index = slots.get(key) || 0;
        slots.set(key, index + 1);
        const first = Number(event.target.value);
        item.phase = first ? (index % 2 ? 3 - first : first) : "";
    }
    showRows();
});

element("openTimetable").onclick = () => {
    analyzeForm.reset();
    review.reset();
    analyzeForm.hidden = false;
    review.hidden = true;
    statusText("analysisStatus", "");
    statusText("reviewError", "");
    importDialog.showModal();
};
element("cancelTimetable").onclick = () => importDialog.close();
importDialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
importDialog.addEventListener("close", () => analysis?.abort());
drop.addEventListener("dragover", event => {
    event.preventDefault();
    drop.classList.add("dragging");
});
drop.addEventListener("dragleave", () => drop.classList.remove("dragging"));
drop.addEventListener("drop", event => {
    event.preventDefault();
    drop.classList.remove("dragging");
    if (event.dataTransfer.files.length === 1) analyzeForm.elements.file.files = event.dataTransfer.files;
    else statusText("analysisStatus", tr("Choose one file at a time."));
});

analyzeForm.onsubmit = async event => {
    event.preventDefault();
    const body = new FormData(analyzeForm);
    const kind = body.get("kind");
    const submit = analyzeForm.querySelector("button");
    submit.disabled = true;
    analyzeForm.elements.kind.disabled = true;
    analysis = new AbortController();
    statusText("analysisStatus", tr("Analyzing document…"));
    try {
        const result = await calendarRequest(analyzeForm.action, {method:"POST", body, signal:analysis.signal});
        candidates = result.events.map(item => ({...item, sourceDate:item.date, selected:true}));
        const groups = [...new Set(candidates.map(item => item.group))];
        detected.replaceChildren(...groups.map(group => new Option(group || tr("Unrecognized group"), group)));
        element("semesterOptions").hidden = kind === "Exam";
        element("examOptions").hidden = kind !== "Exam";
        examStart.required = examEnd.required = kind === "Exam";
        examStart.disabled = examEnd.disabled = kind !== "Exam";
        element("semesterStart").required = element("semesterEnd").required = kind === "Class";
        element("replaceBatch").replaceChildren(new Option(tr("New timetable"), ""),
            ...batches.filter(batch => batch.kind === kind).map(batch => new Option(tr("Replace") + " " + batch.label + " (#" + batch.id + ")", batch.id)));
        chooseGroup();
        analyzeForm.hidden = true;
        review.hidden = false;
        statusText("analysisStatus", tr("Timetable detected. {count} events across {groups} group(s).", {count:candidates.length, groups:groups.length}));
    } catch (error) {
        if (error.name !== "AbortError") statusText("analysisStatus", error.message);
    } finally {
        submit.disabled = false;
        analyzeForm.elements.kind.disabled = false;
    }
};

review.onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    const group = element("importGroup").value.trim();
    const kind = candidates[0].type;
    const first = element("semesterStart").value;
    const last = element("semesterEnd").value;
    const replace = Number(element("replaceBatch").value);
    if (replace && !confirm(tr("Replace the selected timetable and its edited occurrences?"))) return;
    const selectedRows = activeRows().filter(item => item.selected && eligible(item));
    if (!selectedRows.length) return;
    const knownGroups = activeRows().flatMap(groupsFor);
    if (knownGroups.length && !knownGroups.includes(subgroup.value.trim().toUpperCase())) {
        statusText("reviewError", tr("Choose a detected subgroup or correct the subgroup labels first."));
        return;
    }
    const examRange = kind === "Exam" ? {first:examStart.value, last:examEnd.value} : undefined;
    const events = selectedRows.map(({fields, checkbox, card, sourceDate, ...item}) => {
        // ISO date-only strings use UTC, so daylight saving cannot change the day count.
        if (examRange) item.dayOffset = (Date.parse(item.date) - Date.parse(examRange.first)) / 86400000;
        return {...item, group};
    });
    const label = [group, subgroup.value, kind, first || events[0].date].filter(Boolean).join(" · ");
    busy = true;
    element("cancelTimetable").disabled = true;
    updateSelection();
    statusText("reviewError", tr("Saving…"));
    try {
        const result = await persist({action:"import", kind, group, subgroup:subgroup.value, first, last, examRange, replace, events, label});
        selected = asDate(first && kind === "Class" ? first : events[0].date);
        updateCalendar();
        importDialog.close();
        const summary = result.count
            ? tr("Import successful. {count} {kind} added ({slots} calendar entries).",
                {count:result.count, kind:tr(kind === "Exam" ? "exams" : "classes"), slots:result.slots})
            : result.skipped ? tr("No new classes to add.") : tr("These events are already in your calendar.");
        const skipped = result.skipped
            ? " " + tr("Skipped {count} sessions on exam days, holidays or university breaks.", {count:result.skipped})
            : "";
        statusText("importNotice", summary + skipped);
        element("importNotice").scrollIntoView({block:"center"});
    } catch (error) {
        statusText("reviewError", error.message);
    } finally {
        busy = false;
        element("cancelTimetable").disabled = false;
        updateSelection();
    }
};

function openEvent(event) {
    currentEvent = event;
    const fields = element("eventFields");
    fields.replaceChildren();
    element("eventTitle").textContent = tr(event.type) + (event.interval ? " · " + tr(event.interval === 2 ? "Every two weeks" : "Weekly") : "");
    element("editScope").hidden = !event.series;
    element("editScope").querySelector("select").value = "one";
    eventFields(fields, {...event}, false);
    statusText("eventError", "");
    const form = element("editEvent");
    form.dataset.draftId = event.id;
    form.dispatchEvent(new Event("draft:open"));
    editor.showModal();
}

async function editOccurrence(action) {
    if (busy) return;
    const series = Boolean(currentEvent.series) && element("editScope").querySelector("select").value === "series";
    if (action === "delete" && !confirm(series ? tr("Delete this entire series?") : tr("Delete this event?"))) return;
    const item = {...currentEvent};
    for (const field of element("eventFields").querySelectorAll("input")) item[field.dataset.field] = field.value.trim();
    busy = true;
    try {
        await persist({action, id:currentEvent.id, series, event:item});
        if (action === "edit") selected = asDate(item.date);
        updateCalendar();
        element("editEvent").dispatchEvent(new Event("draft:clear"));
        editor.close();
    } catch (error) {
        statusText("eventError", error.message);
    } finally {
        busy = false;
    }
}
element("editEvent").onsubmit = event => {
    event.preventDefault();
    editOccurrence("edit");
};
element("deleteEvent").onclick = () => editOccurrence("delete");
element("closeEvent").onclick = () => editor.close();
async function initializeSchedule() {
    if (list(data.events).length) {
        try {
            await persist({action:"migrate", events:data.events});
            delete data.events;
            saveData();
            return;
        } catch {
            statusText("importNotice", tr("Earlier events are still on this browser. Reload to retry migration."));
        }
    }
    await refreshSchedule();
}
initializeSchedule().catch(error => statusText("importNotice", error.message));
