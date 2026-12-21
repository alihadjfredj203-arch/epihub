(() => {
    const detail = document.querySelector("#place-detail");
    if (detail) {
        detail.showModal();
        detail.addEventListener("cancel", () => location.replace(detail.querySelector("a").href));
    }

    const container = document.querySelector("#place-map");
    const form = document.querySelector("#place-form");
    const add = document.querySelector("#recommend");
    form.addEventListener("draft:restore", () => {
        if (!detail && form.hidden) add.click();
    });
    const {coordinates} = form.elements;
    const map = L.map(container, {scrollWheelZoom: false}).setView([35.8256, 10.63699], 13);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
        maxZoom: 19
    }).on("tileerror", () => document.querySelector("#tile-error").hidden = false).addTo(map);

    const pin = L.divIcon({className: "place-pin", iconSize: [28, 28], iconAnchor: [14, 28], popupAnchor: [0, -29]});
    const draft = L.marker([0, 0], {icon: pin, interactive: false, keyboard: false, opacity: 0.7});
    const cards = [...document.querySelectorAll(".place-card")];
    const markers = L.featureGroup().addTo(map);

    function showPlaces(category) {
        markers.clearLayers();
        const groups = new Map();
        for (const card of cards) {
            card.hidden = Boolean(category && category !== card.dataset.category);
            if (card.hidden) continue;
            const {lat, lng} = card.dataset;
            const key = lat + "," + lng;
            if (!groups.has(key)) groups.set(key, []);
            groups.get(key).push(card);
        }
        document.querySelector("#no-places").hidden = groups.size > 0;
        for (const group of groups.values()) {
            const {lat, lng} = group[0].dataset;
            const popup = document.createElement("div");
            const names = group.map(card => card.querySelector("h3").textContent);
            const marker = L.marker([lat, lng], {icon: pin, title: names.join(", ")}).addTo(markers);
            group.forEach((card, i) => {
                const link = card.querySelector("a").cloneNode(true);
                link.className = "popup-place";
                link.textContent = names[i] + " · " + link.textContent;
                popup.append(link, card.querySelector(".place-score").cloneNode(true));
                card.querySelector("button").onclick = () => {
                    container.scrollIntoView({block: "center"});
                    map.setView(marker.getLatLng(), 16, {animate: false});
                    marker.openPopup();
                };
            });
            marker.bindPopup(popup, {maxHeight: 180});
        }
        if (groups.size) map.fitBounds(markers.getBounds(), {padding: [40, 40], maxZoom: 14});
    }
    showPlaces("");
    const filters = document.querySelectorAll("[data-filter]");
    filters.forEach(filter => filter.addEventListener("click", () => {
        filters.forEach(button => button.setAttribute("aria-pressed", button === filter));
        showPlaces(filter.dataset.filter);
    }));

    add.addEventListener("click", () => {
        form.hidden = false;
        add.disabled = true;
        markers.remove();
        document.querySelector(".place-tabs").hidden = true;
        container.scrollIntoView();
    });
    document.querySelector("#cancel-place").addEventListener("click", () => {
        form.hidden = true;
        add.disabled = false;
        form.reset();
        coordinates.setCustomValidity("");
        draft.remove();
        markers.addTo(map);
        document.querySelector(".place-tabs").hidden = false;
        add.focus();
    });
    map.on("click", ({latlng}) => {
        if (form.hidden) return;
        const point = latlng.wrap();
        coordinates.value = point.lat.toFixed(6) + ", " + point.lng.toFixed(6);
        coordinates.setCustomValidity("");
        coordinates.dispatchEvent(new Event("input", {bubbles: true}));
        draft.setLatLng(point).addTo(map);
    });
    const dmsPattern = new RegExp("^" + coordinates.dataset.dms + "$", "i");
    function decimalDegrees(degrees, minutes, seconds, direction) {
        const angle = Number(degrees) + minutes / 60 + seconds / 3600;
        return /[SW]/i.test(direction) ? -angle : angle;
    }

    function readCoordinates() {
        const text = coordinates.value.trim();
        const dms = text.match(dmsPattern);
        const decimal = text.match(/^([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)$/);
        if (!dms && !decimal) return null;
        const [lat, lng] = dms
            ? [decimalDegrees(...dms.slice(1, 5)), decimalDegrees(...dms.slice(5))]
            : decimal.slice(1).map(Number);
        return Math.abs(lat) <= 90 && Math.abs(lng) <= 180 ? [lat, lng] : null;
    }
    coordinates.addEventListener("input", () => {
        const point = readCoordinates();
        coordinates.setCustomValidity(point ? "" : tr("Paste Google Maps coordinates or enter a decimal pair."));
        if (!point) draft.remove();
    });
    coordinates.addEventListener("change", () => {
        const point = readCoordinates();
        if (!point) return;
        draft.setLatLng(point).addTo(map);
        map.panTo(point);
    });
})();
