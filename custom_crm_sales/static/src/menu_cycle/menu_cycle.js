/* Client menu cycle planner (/menu-cycle/<id>).
   Contract panel (start, rotation 2-5 weeks, headcount, month calendar of menu weeks), meal switcher,
   week tabs, add / remove / copy, repeat checks within a week and across neighbouring weeks,
   ingredient-level tailoring of any scheduled dish from its real recipe. Plain script, no module. */
(function () {
    "use strict";

    function init() {
        var root = document.querySelector(".esgc");
        if (!root || root.dataset.esgcReady) { return; }
        root.dataset.esgcReady = "1";
        var form = root.querySelector(".esgc-form");
        if (!form) { return; }

        var q = function (s) { return root.querySelector(s); };
        var qa = function (s) { return Array.prototype.slice.call(root.querySelectorAll(s)); };
        var locked = root.dataset.locked === "1";
        var DAY = 86400000;
        var cycleLength = parseInt(root.dataset.length || "1", 10) || 1;
        var displayMeal = "all";
        var book = { rec: {}, add: [] };
        try { book = JSON.parse(root.dataset.book || "{}"); } catch (e) { /* none */ }
        book.rec = book.rec || {};
        book.add = book.add || [];
        var addableById = {};
        book.add.forEach(function (l) { addableById[String(l.p)] = l; });
        var recipes = {};   // slot -> dishId -> {compId: {s, q, n}}
        try {
            var saved = JSON.parse(root.dataset.recipes || "{}");
            Object.keys(saved).forEach(function (slot) {
                recipes[slot] = {};
                Object.keys(saved[slot]).forEach(function (dish) {
                    var data = saved[slot][dish] || {};
                    recipes[slot][dish] = data.c || data;
                });
            });
        } catch (e) { /* none */ }

        var iso = function (d) { return d.toISOString().slice(0, 10); };
        var parseDate = function (t) { return new Date(t + "T00:00:00Z"); };
        var fmtDate = function (d) { return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" }); };
        var round = function (v, n) { var m = Math.pow(10, n || 1); return Math.round(v * m) / m; };
        var contract = {
            start: root.dataset.start || iso(new Date()),
            end: root.dataset.end || "",
            month: (root.dataset.start || iso(new Date())).slice(0, 7)
        };
        var spanDays = contract.end ? Math.round((+parseDate(contract.end) - +parseDate(contract.start)) / DAY) : 364;
        function workers() {
            var w = parseInt((q(".esgc-contract-workers") || {}).value || root.dataset.workers || "1", 10);
            return isNaN(w) || w < 1 ? 1 : w;
        }

        /* ---------------------------------------------------------------- weeks & contract */
        function hasFifth() {
            // A month with a fifth Monday inside the contract: that week serves menu week 5.
            var end = parseDate(contract.end || contract.start), monday = anchor();
            while (monday <= end) {
                if (monday.getUTCDate() >= 29) { return true; }
                monday = new Date(+monday + 7 * DAY);
            }
            return false;
        }
        function weekOn(w) { return w <= cycleLength || (w === 5 && cycleLength > 1 && cycleLength < 5 && hasFifth()); }
        function enabledWeeks() { return qa(".esgc-week").filter(function (w) { return weekOn(Number(w.dataset.week)); }); }
        function activeWeek() { return q(".esgc-week.is-active"); }
        function showWeek(w) {
            qa(".esgc-tab").forEach(function (t) { t.classList.toggle("is-active", t.dataset.week === String(w)); });
            qa(".esgc-week").forEach(function (s) { s.classList.toggle("is-active", s.dataset.week === String(w)); });
            renderContract();
        }
        function anchor() { var d = parseDate(contract.start); return new Date(+d - ((d.getUTCDay() + 6) % 7) * DAY); }
        function cycleFor(date) {
            // Menu weeks follow the month: the week's Monday decides; a fifth Monday serves menu week 5
            // (planned in the backend, a copy of week 1 to start with).
            if (cycleLength <= 1) { return 1; }
            var monday = new Date(+date - ((date.getUTCDay() + 6) % 7) * DAY);
            var n = Math.floor((monday.getUTCDate() - 1) / 7) + 1;
            if (n === 5 && cycleLength < 5) { return 5; }
            return (n - 1) % cycleLength + 1;
        }
        function monthWeeks(month) {
            var start = parseDate(contract.start), end = parseDate(contract.end), first = parseDate(month + "-01");
            var last = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0));
            var monday = new Date(+first - ((first.getUTCDay() + 6) % 7) * DAY), rows = [];
            while (monday <= last) {
                var sunday = new Date(+monday + 6 * DAY);
                var from = new Date(Math.max(+monday, +first, +start)), to = new Date(Math.min(+sunday, +last, +end));
                if (from <= to) { rows.push({ from: from, to: to, cycle: cycleFor(monday), days: Math.round((+to - +from) / DAY) + 1 }); }
                monday = new Date(+monday + 7 * DAY);
            }
            return rows;
        }
        function renderContract() {
            var start = parseDate(contract.start);
            contract.end = iso(new Date(+start + spanDays * DAY));
            var end = parseDate(contract.end);
            var endInput = q(".esgc-contract-end");
            if (endInput) { endInput.value = contract.end; }
            var months = Math.round((+end - +start) / DAY / 30.44);
            var badge = q(".esgc-contract-badge");
            if (badge) { badge.textContent = months + "-MONTH CONTRACT"; }
            var meta = q(".esgc-meta span");
            if (meta) { meta.innerHTML = '<i class="fa fa-calendar"></i> ' + cycleLength + "-week menu rotation"; }
            var select = q(".esgc-calendar-month");
            if (select) {
                select.textContent = "";
                var d = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth(), 1)), list = [];
                while (d <= end) {
                    var value = iso(d).slice(0, 7);
                    list.push(value);
                    var o = document.createElement("option");
                    o.value = value;
                    o.textContent = d.toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
                    select.appendChild(o);
                    d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1));
                }
                if (list.indexOf(contract.month) === -1) { contract.month = list[0]; }
                select.value = contract.month;
                var cal = q(".esgc-month-weeks");
                cal.textContent = "";
                var current = activeWeek() ? activeWeek().dataset.week : "1";
                monthWeeks(contract.month).forEach(function (row) {
                    var b = document.createElement("button");
                    b.type = "button"; b.className = "esgc-coverage-week";
                    b.setAttribute("aria-pressed", String(String(row.cycle) === current));
                    var a = document.createElement("span"); a.textContent = fmtDate(row.from) + " – " + fmtDate(row.to);
                    var t = document.createElement("strong"); t.textContent = "Menu Week " + row.cycle;
                    var s = document.createElement("small"); s.textContent = row.days + " service " + (row.days === 1 ? "day" : "days");
                    b.appendChild(a); b.appendChild(t); b.appendChild(s);
                    b.addEventListener("click", function () { showWeek(row.cycle); });
                    cal.appendChild(b);
                });
                var mini = q(".esgc-contract-mini");
            if (mini) {
                mini.textContent = fmtDate(start) + " " + start.getUTCFullYear() + " – " + fmtDate(end) + " " +
                    end.getUTCFullYear() + " · " + cycleLength + "-week rotation · " + workers() + " people";
            }
            var days = Math.round((+end - +start) / DAY) + 1;
                q(".esgc-contract-coverage").textContent = days + " calendar days · " + cycleLength +
                    "-week menu rotation · menu weeks start on Mondays and continue across month-ends.";
            }
            qa(".esgc-tab").forEach(function (t) {
                var w = Number(t.dataset.week);
                t.hidden = !weekOn(w);
                var serves = t.querySelector(".esgc-tab-serves");
                if (serves) {
                    var list = [];
                    for (var k = w; k <= 4; k += cycleLength) { list.push(k); }
                    serves.textContent = cycleLength > 1 ?
                        (w === 5 ? "5th week of a month" : "week " + list.join(" & ") + " of each month") :
                        "every week";
                }
            });
            var addWeek = q(".esgc-add-week");
            if (addWeek) {
                addWeek.hidden = cycleLength >= Math.min(qa(".esgc-tab").length, parseInt(root.dataset.max || "5", 10) || 5);
            }
            var removeWeek = q(".esgc-remove-week");
            if (removeWeek) { removeWeek.hidden = cycleLength <= 1; }
            qa(".esgc-week").forEach(function (w) { if (!weekOn(Number(w.dataset.week))) { w.classList.remove("is-active"); } });
            qa(".esgc-copy-from option").forEach(function (o) { o.disabled = !weekOn(Number(o.value)); o.hidden = o.disabled; });
            var from = q(".esgc-copy-from");
            if (from && !weekOn(Number(from.value))) { from.value = "1"; }
            if (!activeWeek()) {
                qa(".esgc-tab")[0].classList.add("is-active");
                qa(".esgc-week")[0].classList.add("is-active");
            }
            qa(".esgc-meal").forEach(function (m) { m.hidden = displayMeal !== "all" && m.dataset.meal !== displayMeal; });
            qa("[data-show-meal]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.dataset.showMeal === displayMeal)); });
        }

        /* ---------------------------------------------------------------- picks */
        function makeRemove() {
            var b = document.createElement("button");
            b.type = "button"; b.className = "esgc-remove"; b.title = "Remove"; b.textContent = "×";
            return b;
        }
        function setPicks(row, values) {
            var picks = row.querySelector(".esgc-picks");
            var items = picks.querySelectorAll(".esgc-pick");
            var add = picks.querySelector(".esgc-add");
            var want = Math.max(values.length, 1);
            for (var i = items.length; i < want; i++) {
                var clone = items[0].cloneNode(true);
                var edit = clone.querySelector(".esgc-item-edit");
                if (edit) { edit.remove(); }
                if (!clone.querySelector(".esgc-remove")) { clone.appendChild(makeRemove()); }
                picks.insertBefore(clone, add);
            }
            items = picks.querySelectorAll(".esgc-pick");
            for (var j = items.length - 1; j >= want; j--) { items[j].remove(); }
            picks.querySelectorAll(".esgc-select").forEach(function (s, k) { s.value = values[k] || ""; });
        }
        function rowValues(row) {
            var out = [];
            row.querySelectorAll(".esgc-select").forEach(function (s) { if (s.value) { out.push(s.value); } });
            return out;
        }
        function slotOf(row) { return row.querySelector("input[name='slot']").value; }
        function weekIndex(row) { return Number(row.closest(".esgc-week").dataset.week); }
        function location(select) {
            return "Week " + select.closest(".esgc-week").dataset.week + " " +
                select.closest(".esgc-day").querySelector(".esgc-day-name").textContent;
        }

        /* ---------------------------------------------------------------- recipes */
        function compsFor(dishId) { return book.rec[String(dishId)] || []; }
        function config(slot, dishId, comp) {
            recipes[slot] = recipes[slot] || {};
            var rec = recipes[slot][dishId] = recipes[slot][dishId] || {};
            var id = String(comp.id);
            if (!rec[id]) {
                var qty = {};
                comp.lines.forEach(function (l) { qty[String(l.p)] = l.q; });
                rec[id] = { s: workers(), q: qty, n: "" };
            }
            return rec[id];
        }
        function changeLines(comp, cfg) {
            var out = [], base = {};
            comp.lines.forEach(function (l) { base[String(l.p)] = l; });
            Object.keys(cfg.q).forEach(function (pid) {
                var line = base[pid] || addableById[pid];
                if (!line) { return; }
                var now = cfg.q[pid] || 0, was = base[pid] ? base[pid].q : 0;
                if (base[pid] && now <= 0) { out.push("Remove " + line.n); }
                else if (base[pid] && Math.abs(now - was) > 1e-9) { out.push(line.n + ": " + round(was * line.f) + " → " + round(now * line.f) + " " + line.u + " per serving"); }
                else if (!base[pid] && now > 0) { out.push("Add " + line.n + " · " + round(now * line.f) + " " + line.u + " per serving"); }
            });
            if (cfg.n && cfg.n.trim()) { out.push("Chef note: " + cfg.n.trim()); }
            return out;
        }
        function isTailored(slot, dishId) {
            var rec = (recipes[slot] || {})[dishId];
            if (!rec) { return false; }
            return compsFor(dishId).some(function (c) { var cfg = rec[String(c.id)]; return cfg && changeLines(c, cfg).length; });
        }
        function renderItemActions() {
            qa(".esgc-pick").forEach(function (pick) {
                var select = pick.querySelector(".esgc-select");
                var btn = pick.querySelector(".esgc-item-edit");
                var can = !!select.value && compsFor(select.value).length > 0;
                if (!btn && can) {
                    btn = document.createElement("button");
                    btn.type = "button"; btn.className = "esgc-item-edit";
                    var remove = pick.querySelector(".esgc-remove");
                    pick.insertBefore(btn, remove || null);
                }
                if (!btn) { return; }
                btn.hidden = !can;
                btn.disabled = locked;
                var tailored = can && isTailored(slotOf(pick.closest(".esgc-row")), select.value);
                btn.textContent = tailored ? "Edit customisation" : "Customise item";
                btn.classList.toggle("is-customized", tailored);
            });
        }

        var dialog = q(".esgc-recipe-dialog");
        function openItem(select) {
            var row = select.closest(".esgc-row"), slot = slotOf(row), dishId = select.value;
            var comps = compsFor(dishId);
            if (!comps.length) { return; }
            var mount = q(".esgc-deep-mount");
            mount.textContent = "";
            var host = document.createElement("div");
            host.className = "esgc esgc-combo-demo esgc-industrial-deep";
            host.appendChild(q("#esgc-deep-template").content.cloneNode(true));
            mount.appendChild(host);
            q("#esgc-deep-title").textContent = select.selectedOptions[0].textContent;
            q(".esgc-item-context").textContent = location(select) + " · " +
                select.closest(".esgc-meal").querySelector(".esgc-meal-name").textContent +
                " · Applies whenever this menu slot is served.";
            var hq = function (s) { return host.querySelector(s); };
            var hqa = function (s) { return Array.prototype.slice.call(host.querySelectorAll(s)); };
            var active = comps[0], review = false, guests = workers();
            if (comps.length > 1) { hq(".esgc-cx-review h2").textContent = "Your combo, made your way."; }
            var nav = hq(".esgc-cx-sidebar nav");
            comps.forEach(function (comp) {
                var b = document.createElement("button");
                b.type = "button"; b.dataset.component = String(comp.id);
                var icon = document.createElement("span"); icon.className = "esgc-cx-dish-icon"; icon.textContent = comp.n.charAt(0);
                var text = document.createElement("span"); text.appendChild(document.createTextNode(comp.n));
                var small = document.createElement("small"); small.textContent = "Original recipe"; text.appendChild(small);
                var arrow = document.createElement("b"); arrow.textContent = "→";
                b.appendChild(icon); b.appendChild(text); b.appendChild(arrow);
                b.addEventListener("click", function () { active = comp; review = false; render(); });
                nav.appendChild(b);
            });
            if (comps.length === 1) { host.classList.add("is-single"); hq(".esgc-cx-sidebar").hidden = true; }
            hq(".esgc-cx-servings").max = String(guests);

            function refresh() {
                var changed = 0;
                hqa("[data-component]").forEach(function (b) {
                    var comp = comps.filter(function (c) { return String(c.id) === b.dataset.component; })[0];
                    var n = changeLines(comp, config(slot, dishId, comp)).length;
                    if (n) { changed += 1; }
                    b.setAttribute("aria-pressed", String(comp === active));
                    b.querySelector("small").textContent = n ? n + (n === 1 ? " change" : " changes") + " requested" : "Original recipe";
                });
                var cfg = config(slot, dishId, active);
                var count = changeLines(active, cfg).length;
                hq(".esgc-cx-edit-count").textContent = count ? count + (count === 1 ? " change" : " changes") + " requested" : "Original recipe";
                hq(".esgc-cx-total-status").textContent = changed ? changed + " of " + comps.length + (comps.length > 1 ? " dishes customised" : " dish customised") :
                    (comps.length > 1 ? "Your original combo" : "Your original dish");
                hq(".esgc-cx-portion-note").textContent = cfg.s >= guests ? "Applied to all " + guests + " people." :
                    cfg.s + " customised servings · " + (guests - cfg.s) + " keep the original recipe.";
                if (review) { renderReview(); }
                renderItemActions();
            }
            function renderReview() {
                var list = hq(".esgc-cx-review-items");
                list.textContent = "";
                comps.forEach(function (comp) {
                    var cfg = config(slot, dishId, comp), lines = changeLines(comp, cfg);
                    var art = document.createElement("article");
                    var h = document.createElement("h3"); h.textContent = comp.n; art.appendChild(h);
                    var p = document.createElement("p");
                    p.textContent = lines.length ? cfg.s + " customised servings · " + (guests - cfg.s) + " original servings" : "Original recipe for all " + guests + " people";
                    art.appendChild(p);
                    var ul = document.createElement("ul");
                    lines.forEach(function (t) { var li = document.createElement("li"); li.textContent = t; ul.appendChild(li); });
                    art.appendChild(ul);
                    list.appendChild(art);
                });
            }
            function render() {
                var cfg = config(slot, dishId, active);
                hq(".esgc-cx-editor").hidden = review;
                hq(".esgc-cx-review").hidden = !review;
                hq(".esgc-cx-review-button").textContent = review ? "← Back to editing" : "Review my changes →";
                hq(".esgc-cx-dish-title").textContent = active.n;
                hq(".esgc-cx-servings").value = cfg.s;
                hq(".esgc-cx-notes").value = cfg.n || "";
                hq(".esgc-cx-add-status").textContent = "";
                var list = hq(".esgc-cx-ingredient-list");
                list.textContent = "";
                var base = {};
                active.lines.forEach(function (l) { base[String(l.p)] = l; });
                Object.keys(cfg.q).forEach(function (pid) {
                    var line = base[pid] || addableById[pid];
                    if (!line) { return; }
                    var keep = (cfg.q[pid] || 0) > 0;
                    var r = document.createElement("div");
                    r.className = "esgc-cx-ingredient-row";
                    r.classList.toggle("is-removed", !keep);
                    r.classList.toggle("is-added", !base[pid]);
                    var label = document.createElement("label"); label.textContent = line.n;
                    var sub = document.createElement("small");
                    sub.textContent = base[pid] ? "Original: " + round(base[pid].q * line.f) + " " + line.u + " per serving" : "Added ingredient";
                    label.appendChild(sub);
                    var amount = document.createElement("input");
                    amount.type = "number"; amount.min = "0"; amount.step = "0.1";
                    amount.id = "esgc-" + slot.replace(/:/g, "-") + "-" + active.id + "-" + pid;
                    label.htmlFor = amount.id;
                    amount.value = round((keep ? cfg.q[pid] : (base[pid] ? base[pid].q : line.q)) * line.f, 2);
                    amount.disabled = !keep || locked;
                    var keepLabel = document.createElement("label"); keepLabel.className = "esgc-cx-keep";
                    var box = document.createElement("input"); box.type = "checkbox"; box.checked = keep; box.disabled = locked;
                    box.setAttribute("aria-label", "Keep " + line.n);
                    keepLabel.appendChild(box);
                    amount.addEventListener("input", function () {
                        var v = parseFloat(amount.value);
                        if (!isNaN(v) && v >= 0) { cfg.q[pid] = v / line.f; refresh(); }
                    });
                    box.addEventListener("change", function () {
                        var v = parseFloat(amount.value);
                        cfg.q[pid] = box.checked ? (!isNaN(v) && v > 0 ? v / line.f : (base[pid] ? base[pid].q : line.q || 0.001)) : 0;
                        amount.disabled = !box.checked;
                        r.classList.toggle("is-removed", !box.checked);
                        refresh();
                    });
                    r.appendChild(label); r.appendChild(amount); r.appendChild(keepLabel);
                    list.appendChild(r);
                });
                var sel = hq(".esgc-cx-extra-select");
                sel.textContent = "";
                var ph = document.createElement("option");
                ph.value = ""; ph.textContent = book.add.length ? "Choose from approved ingredients…" : "No extra ingredients offered";
                sel.appendChild(ph);
                book.add.forEach(function (l) {
                    if (String(l.p) in cfg.q) { return; }
                    var o = document.createElement("option"); o.value = String(l.p); o.textContent = l.n; sel.appendChild(o);
                });
                refresh();
            }
            hq(".esgc-cx-servings").addEventListener("input", function (e) {
                var v = parseInt(e.target.value, 10);
                if (!isNaN(v) && v >= 1) { config(slot, dishId, active).s = Math.min(v, guests); refresh(); }
            });
            hq(".esgc-cx-notes").addEventListener("input", function (e) { config(slot, dishId, active).n = e.target.value; refresh(); });
            hq(".esgc-cx-add").addEventListener("click", function () {
                var pid = hq(".esgc-cx-extra-select").value;
                if (!pid) { hq(".esgc-cx-add-status").textContent = "Choose an ingredient to add."; return; }
                config(slot, dishId, active).q[pid] = addableById[pid].q || 0.005;
                render();
            });
            hq(".esgc-cx-review-button").addEventListener("click", function () {
                review = !review; render();
                dialog.scrollTop = 0;
            });
            hq(".esgc-cx-recipe-form").addEventListener("keydown", function (e) {
                if (e.key === "Enter" && e.target.tagName !== "TEXTAREA") { e.preventDefault(); }
            });
            render();
            if (dialog.showModal) { dialog.showModal(); } else { dialog.setAttribute("open", "open"); }
        }
        function closeItem() {
            if (dialog.open) { dialog.close(); }
            q(".esgc-deep-mount").textContent = "";
            refreshAll();
        }
        if (dialog) {
            q(".esgc-close-recipe").addEventListener("click", closeItem);
            q(".esgc-done-recipe").addEventListener("click", closeItem);
            dialog.addEventListener("cancel", function (e) { e.preventDefault(); closeItem(); });
        }

        /* ---------------------------------------------------------------- checks & progress */
        function crossWeekChecks() {
            qa(".esgc-select").forEach(function (s) {
                s.classList.remove("is-cross-repeat");
                s.removeAttribute("aria-invalid");
                Array.prototype.forEach.call(s.options, function (o) { o.disabled = false; });
            });
            var weeks = enabledWeeks();
            var maps = weeks.map(function (week) {
                var map = {};
                week.querySelectorAll(".esgc-row[data-repeat='0'] .esgc-select").forEach(function (s) {
                    if (!s.value) { return; }
                    var key = s.closest(".esgc-meal").dataset.meal + ":" + s.value;
                    (map[key] = map[key] || []).push(s);
                });
                return map;
            });
            var messages = [], edges = {};
            if (cycleLength > 1) {
                for (var i = 0; i < cycleLength; i++) {
                    var n = (i + 1) % cycleLength, edge = [Math.min(i, n), Math.max(i, n)].join(":");
                    if (edges[edge] || !maps[i] || !maps[n]) { continue; }
                    edges[edge] = true;
                    Object.keys(maps[i]).forEach(function (key) {
                        var other = maps[n][key];
                        if (!other) { return; }
                        maps[i][key].concat(other).forEach(function (s) { s.classList.add("is-cross-repeat"); s.setAttribute("aria-invalid", "true"); });
                        var s0 = maps[i][key][0];
                        messages.push(s0.selectedOptions[0].textContent + " · " + s0.closest(".esgc-meal").querySelector(".esgc-meal-name").textContent +
                            ": " + location(s0) + " ↔ " + location(other[0]));
                    });
                }
                weeks.forEach(function (week, index) {
                    week.querySelectorAll(".esgc-row[data-repeat='0'] .esgc-select").forEach(function (s) {
                        var meal = s.closest(".esgc-meal").dataset.meal;
                        var neighbours = [(index + cycleLength - 1) % cycleLength, (index + 1) % cycleLength];
                        Array.prototype.forEach.call(s.options, function (o) {
                            if (!o.value || o.value === s.value) { return; }
                            o.disabled = neighbours.some(function (k) { return k !== index && maps[k] && maps[k][meal + ":" + o.value]; });
                        });
                    });
                });
            }
            var section = q(".esgc-repeat-check");
            if (section) {
                section.hidden = !messages.length;
                var list = q(".esgc-repeat-list");
                list.textContent = "";
                messages.slice(0, 6).forEach(function (m) { var li = document.createElement("li"); li.textContent = m; list.appendChild(li); });
                if (messages.length > 6) { var li = document.createElement("li"); li.textContent = "And " + (messages.length - 6) + " more."; list.appendChild(li); }
            }
            return messages.length;
        }

        function refreshAll() {
            var filled = 0, total = 0, dups = 0;
            qa(".esgc-week").forEach(function (week) {
                var enabled = weekOn(Number(week.dataset.week));
                var wFilled = 0, wTotal = 0, seen = {};
                week.querySelectorAll(".esgc-day").forEach(function (day) {
                    var dFilled = 0, dTotal = 0;
                    day.querySelectorAll(".esgc-row").forEach(function (row) {
                        dTotal += 1;
                        var has = rowValues(row).length > 0;
                        row.classList.toggle("is-filled", has);
                        if (has) { dFilled += 1; }
                        if (row.dataset.repeat !== "1") {
                            var meal = row.closest(".esgc-meal").dataset.meal;
                            row.querySelectorAll(".esgc-select").forEach(function (s) {
                                if (s.value) { var k = meal + ":" + s.value; (seen[k] = seen[k] || []).push(s); }
                            });
                        }
                    });
                    var c = day.querySelector(".esgc-day-count");
                    if (c) { c.textContent = dFilled + "/" + dTotal; }
                    day.classList.toggle("is-complete", dTotal > 0 && dFilled === dTotal);
                    day.style.setProperty("--esgc-day-progress", (dTotal ? Math.round(dFilled / dTotal * 100) : 0) + "%");
                    wFilled += dFilled; wTotal += dTotal;
                });
                week.querySelectorAll(".esgc-select.is-dup").forEach(function (s) { s.classList.remove("is-dup"); });
                Object.keys(seen).forEach(function (k) {
                    if (seen[k].length > 1) {
                        if (enabled) { dups += seen[k].length - 1; }
                        seen[k].forEach(function (s) { s.classList.add("is-dup"); });
                    }
                });
                var tab = q(".esgc-tab[data-week='" + week.dataset.week + "'] .esgc-tab-count");
                if (tab) { tab.textContent = wFilled + "/" + wTotal; tab.closest(".esgc-tab").classList.toggle("is-complete", wTotal > 0 && wFilled === wTotal); }
                if (enabled) { filled += wFilled; total += wTotal; }
            });
            var cross = crossWeekChecks();
            var p = q(".esgc-js-progress");
            if (p) { p.textContent = filled + " of " + total + " courses planned"; }
            root.style.setProperty("--esgc-planned", (total ? filled / total * 100 : 0) + "%");
            var active = activeWeek();
            var desc = q(".esgc-roster-description");
            if (desc && active) {
                var days = active.querySelectorAll(".esgc-day");
                desc.textContent = days[0].querySelector(".esgc-day-name").textContent + " to " +
                    days[days.length - 1].querySelector(".esgc-day-name").textContent + " · " + days.length +
                    " service days · " + active.querySelectorAll(".esgc-row").length + " courses per menu week";
            }
            var warn = q(".esgc-js-warn");
            if (warn) {
                var bits = [];
                if (dups) { bits.push(dups + (dups > 1 ? " dishes repeat" : " dish repeats") + " in the same meal within a week"); }
                if (cross) { bits.push(cross + (cross > 1 ? " repeats" : " repeat") + " in neighbouring weeks"); }
                warn.textContent = bits.join(" · ");
                warn.classList.toggle("is-visible", bits.length > 0);
            }
            renderItemActions();
        }

        function serialise() {
            qa(".esgc-row").forEach(function (row) {
                var input = row.querySelector(".esgc-recipe-json");
                if (!input) { return; }
                var slot = slotOf(row), out = {};
                var enabled = weekOn(weekIndex(row));
                if (enabled) {
                    rowValues(row).forEach(function (dishId) {
                        var rec = (recipes[slot] || {})[dishId];
                        if (!rec) { return; }
                        var changed = {};
                        compsFor(dishId).forEach(function (c) {
                            var cfg = rec[String(c.id)];
                            if (cfg && changeLines(c, cfg).length) { changed[String(c.id)] = cfg; }
                        });
                        if (Object.keys(changed).length) { out[dishId] = { c: changed }; }
                    });
                }
                input.value = Object.keys(out).length ? JSON.stringify(out) : "";
            });
            // Weeks beyond the rotation are not part of the menu.
            qa(".esgc-week").forEach(function (week) {
                var off = !weekOn(Number(week.dataset.week));
                week.querySelectorAll("input, select").forEach(function (el) { if (off) { el.disabled = true; } });
            });
        }

        /* ---------------------------------------------------------------- events */
        form.addEventListener("click", function (ev) {
            var more = ev.target.closest(".esgc-add-week, .esgc-remove-week");
            if (more) {
                var limit = Math.min(qa(".esgc-tab").length, parseInt(root.dataset.max || "5", 10) || 5);
                var next = more.classList.contains("esgc-add-week") ? Math.min(cycleLength + 1, limit) : Math.max(cycleLength - 1, 1);
                cycleLength = next;
                var sel = q(".esgc-cycle-length");
                if (sel) { sel.value = String(cycleLength); }
                renderContract(); showWeek(String(cycleLength)); refreshAll();
                return;
            }
            var tab = ev.target.closest(".esgc-tab");
            if (tab) { showWeek(tab.dataset.week); refreshAll(); return; }
            var meal = ev.target.closest("[data-show-meal]");
            if (meal) { displayMeal = meal.dataset.showMeal; renderContract(); return; }
            var edit = ev.target.closest(".esgc-item-edit");
            if (edit) { openItem(edit.closest(".esgc-pick").querySelector(".esgc-select")); return; }
            var add = ev.target.closest(".esgc-add");
            if (add) {
                var row = add.closest(".esgc-row");
                var all = [];
                row.querySelectorAll(".esgc-select").forEach(function (s) { all.push(s.value); });
                all.push("");
                setPicks(row, all);
                var sels = row.querySelectorAll(".esgc-select");
                sels[sels.length - 1].focus();
                refreshAll();
                return;
            }
            var rm = ev.target.closest(".esgc-remove");
            if (rm) { rm.closest(".esgc-pick").remove(); refreshAll(); return; }
            var copy = ev.target.closest(".esgc-copy-btn");
            if (copy) {
                var from = q(".esgc-copy-from").value, target = activeWeek();
                if (!target || from === target.dataset.week) { return; }
                var source = form.querySelector(".esgc-week[data-week='" + from + "']");
                var srcDays = source.querySelectorAll(".esgc-day");
                target.querySelectorAll(".esgc-day").forEach(function (day, i) {
                    var srcRows = srcDays[i] ? srcDays[i].querySelectorAll(".esgc-row") : [];
                    day.querySelectorAll(".esgc-row").forEach(function (row, j) {
                        if (!srcRows[j]) { return; }
                        setPicks(row, rowValues(srcRows[j]));
                        var src = recipes[slotOf(srcRows[j])];
                        if (src) { recipes[slotOf(row)] = JSON.parse(JSON.stringify(src)); } else { delete recipes[slotOf(row)]; }
                    });
                });
                refreshAll();
            }
        });
        form.addEventListener("change", function (ev) {
            var t = ev.target;
            if (t.classList.contains("esgc-select")) { refreshAll(); return; }
            if (t.classList.contains("esgc-cycle-length")) {
                cycleLength = parseInt(t.value, 10) || cycleLength;
                renderContract(); refreshAll(); return;
            }
            if (t.classList.contains("esgc-contract-start") && t.value) {
                contract.start = t.value; contract.month = t.value.slice(0, 7); renderContract(); return;
            }
            if (t.classList.contains("esgc-calendar-month")) { contract.month = t.value; renderContract(); return; }
            if (t.classList.contains("esgc-contract-workers")) { renderContract(); return; }
        });
        form.addEventListener("submit", function () { serialise(); });

        displayMeal = (q("[data-show-meal]") || { dataset: { showMeal: "all" } }).dataset.showMeal;
        renderContract();
        refreshAll();
    }
    if (document.readyState === "loading") { document.addEventListener("DOMContentLoaded", init); } else { init(); }
})();
