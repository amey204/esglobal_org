/* Event digital menu (client page /menu-proposal/<id>).
   Three steps: experience (menu set) -> explore dishes (course by course) -> review & submit.
   Pick limits per course / combo part, quick choices, ingredient-level recipe editor (real recipes,
   selling prices only), build-your-own combo, live cost-plus price. Plain script, no module. */
(function () {
    "use strict";

    function init() {
        var root = document.querySelector(".esgm");
        if (!root || root.dataset.esgmReady) { return; }
        root.dataset.esgmReady = "1";
        var form = root.querySelector(".esgm-form");
        if (!form) { return; }

        var q = function (s) { return root.querySelector(s); };
        var qa = function (s) { return Array.prototype.slice.call(root.querySelectorAll(s)); };
        var guests = parseInt(root.dataset.guests || "0", 10) || 0;
        var currency = root.dataset.currency || "";
        var showPrices = root.dataset.showPrices !== "0";
        var base = parseFloat(root.dataset.base || "0") || 0;
        var book = { rec: {}, add: [] };
        try { book = JSON.parse(root.dataset.book || "{}"); } catch (e) { /* no recipes */ }
        book.rec = book.rec || {};
        book.add = book.add || [];
        var fmt;
        try {
            fmt = new Intl.NumberFormat(undefined, { style: "currency", currency: currency, maximumFractionDigits: 2 });
        } catch (e) {
            fmt = { format: function (v) { return currency + " " + v.toFixed(2); } };
        }
        var round = function (v, d) { var m = Math.pow(10, d || 2); return Math.round(v * m) / m; };

        var stage = 1, currentCourse = "", currentPackage = "", pageNumber = 1, selectedOnly = false;
        var pageSize = 6;
        var editorDialog = q(".esgm-recipe-dialog");
        var recipes = {};      // hidden input name -> {compId: {s, q: {pid: qty}, n}}
        var addableById = {};
        book.add.forEach(function (l) { addableById[String(l.p)] = l; });

        /* ---------------------------------------------------------------- recipes */
        function compsFor(dishId) { return book.rec[String(dishId)] || []; }

        function loadRecipe(input) {
            var data = {};
            try { data = input.value ? JSON.parse(input.value) : {}; } catch (e) { data = {}; }
            recipes[input.name] = data.c || data;
        }
        qa(".esgm-recipe-json").forEach(loadRecipe);

        function config(key, comp) {
            var rec = recipes[key] || (recipes[key] = {});
            var id = String(comp.id);
            if (!rec[id]) {
                var qty = {};
                comp.lines.forEach(function (l) { qty[String(l.p)] = l.q; });
                rec[id] = { s: guests, q: qty, n: "" };
            }
            return rec[id];
        }

        function changeLines(comp, cfg) {
            var out = [];
            var baseQty = {};
            comp.lines.forEach(function (l) { baseQty[String(l.p)] = l; });
            Object.keys(cfg.q).forEach(function (pid) {
                var line = baseQty[pid] || addableById[pid];
                if (!line) { return; }
                var now = cfg.q[pid] || 0;
                var was = baseQty[pid] ? baseQty[pid].q : 0;
                if (baseQty[pid] && now <= 0) { out.push("Remove " + line.n); }
                else if (baseQty[pid] && Math.abs(now - was) > 1e-9) {
                    out.push(line.n + ": " + round(was * line.f, 1) + " → " + round(now * line.f, 1) + " " + line.u + " per serving");
                } else if (!baseQty[pid] && now > 0) { out.push("Add " + line.n + " · " + round(now * line.f, 1) + " " + line.u + " per serving"); }
            });
            if (cfg.n && cfg.n.trim()) { out.push("Chef note: " + cfg.n.trim()); }
            return out;
        }

        function recipeDelta(key, dishId) {
            var rec = recipes[key];
            if (!rec) { return 0; }
            var delta = 0;
            compsFor(dishId).forEach(function (comp) {
                var cfg = rec[String(comp.id)];
                if (!cfg) { return; }
                var share = (comp.w || 1) * (Math.min(cfg.s || guests, guests) / Math.max(guests, 1));
                var baseQty = {};
                comp.lines.forEach(function (l) { baseQty[String(l.p)] = l; });
                Object.keys(cfg.q).forEach(function (pid) {
                    var line = baseQty[pid] || addableById[pid];
                    if (!line) { return; }
                    var was = baseQty[pid] ? baseQty[pid].q : 0;
                    delta += ((cfg.q[pid] || 0) - was) * (line.s || 0) * share;
                });
            });
            return delta;
        }

        function recipeSummary(key, dishId) {
            var rec = recipes[key];
            if (!rec) { return ""; }
            var parts = [];
            compsFor(dishId).forEach(function (comp) {
                var cfg = rec[String(comp.id)];
                if (!cfg) { return; }
                var lines = changeLines(comp, cfg);
                if (lines.length) {
                    parts.push((compsFor(dishId).length > 1 ? comp.n + " · " : "") + cfg.s + " of " + guests +
                        " servings: " + lines.join("; "));
                }
            });
            return parts.join("\n");
        }

        function serialise() {
            qa(".esgm-recipe-json").forEach(function (input) {
                var item = input.closest(".esgm-item");
                var picked = item.querySelector(".esgm-dish.is-picked");
                var rec = recipes[input.name] || {};
                var dishId = item.dataset.dish;
                var out = {};
                compsFor(dishId).forEach(function (comp) {
                    var cfg = rec[String(comp.id)];
                    if (cfg && changeLines(comp, cfg).length) { out[String(comp.id)] = cfg; }
                });
                var live = item.closest(".esgm-pkg-courses.is-active") && item.dataset.dup !== "1";
                input.value = live && picked && Object.keys(out).length ? JSON.stringify({ c: out }) : "";
                input.disabled = !(live && picked);
            });
        }

        /* ---------------------------------------------------------------- recipe editor */
        var openItem = null, openCustom = null;

        function mountEditor(item) {
            var input = item.querySelector(".esgm-recipe-json");
            var slot = q(".esgm-editor-slot");
            slot.textContent = "";
            var custom = item.querySelector(".esgm-custom");
            if (custom) {
                openCustom = { node: custom, parent: custom.parentNode, next: custom.nextSibling };
                slot.appendChild(custom);
                custom.classList.add("in-dialog");
            }
            var dishName = item.querySelector(".esgm-dish-name").textContent.trim();
            q("#esgm-editor-title").textContent = dishName;
            if (!input) { return; }
            var key = input.name;
            var comps = compsFor(item.dataset.dish);
            if (!comps.length) { return; }
            var tpl = q("#esgm-deep-template");
            var host = document.createElement("div");
            host.className = "esgm esgm-combo-demo esgm-event-deep";
            host.appendChild(tpl.content.cloneNode(true));
            slot.appendChild(host);
            var hq = function (s) { return host.querySelector(s); };
            var hqa = function (s) { return Array.prototype.slice.call(host.querySelectorAll(s)); };
            var active = comps[0], review = false;

            /* Quick choices (spice, protein, leave out...) that differ from the standard dish. */
            function quickChoices() {
                var out = [];
                if (!custom) { return out; }
                custom.querySelectorAll(".esgm-opt-group").forEach(function (group) {
                    var inputs = Array.prototype.slice.call(group.querySelectorAll("input"));
                    var radios = inputs.length && inputs[0].type === "radio";
                    var hasStandard = inputs.some(function (i) { return i.value === ""; });
                    inputs.forEach(function (i, index) {
                        if (!i.checked || i.value === "") { return; }
                        if (radios && !hasStandard && index === 0) { return; }
                        var label = i.closest(".esgm-opt").querySelector("span").firstChild.textContent.trim();
                        out.push(group.querySelector("legend").textContent.trim() + ": " + label);
                    });
                });
                return out;
            }
            if (custom) { custom.addEventListener("change", function () { refresh(); }); }

            var nav = hq(".esgm-cx-sidebar nav");
            comps.forEach(function (comp) {
                var b = document.createElement("button");
                b.type = "button";
                b.dataset.component = String(comp.id);
                var icon = document.createElement("span");
                icon.className = "esgm-cx-dish-icon";
                icon.textContent = comp.n.charAt(0);
                var text = document.createElement("span");
                text.appendChild(document.createTextNode(comp.n));
                var small = document.createElement("small");
                small.textContent = "Original recipe";
                text.appendChild(small);
                var arrow = document.createElement("b");
                arrow.textContent = "→";
                b.appendChild(icon); b.appendChild(text); b.appendChild(arrow);
                b.addEventListener("click", function () {
                    active = comp; review = false; renderEditor();
                });
                nav.appendChild(b);
            });
            hq(".esgm-cx-servings").max = String(guests);
            if (comps.length > 1) { hq(".esgm-cx-review h2").textContent = "Your combo, made your way."; }

            function refresh() {
                var changedComps = 0;
                hqa("[data-component]").forEach(function (b) {
                    var comp = comps.filter(function (c) { return String(c.id) === b.dataset.component; })[0];
                    var n = changeLines(comp, config(key, comp)).length;
                    if (n) { changedComps += 1; }
                    b.setAttribute("aria-pressed", String(comp === active));
                    b.querySelector("small").textContent = n ? n + (n === 1 ? " change" : " changes") + " requested" : "Original recipe";
                });
                var cfg = config(key, active);
                var count = changeLines(active, cfg).length;
                hq(".esgm-cx-edit-count").textContent = count ? count + (count === 1 ? " change" : " changes") + " requested" : "Original recipe";
                var quick = quickChoices();
                var status = changedComps ? changedComps + " of " + comps.length + (comps.length > 1 ? " dishes customised" : " dish customised") :
                    (quick.length ? "Your dish, with your choices" : (comps.length > 1 ? "Your original combo" : "Your original dish"));
                if (quick.length) { status += " · " + quick.length + (quick.length === 1 ? " choice" : " choices"); }
                var delta = recipeDelta(key, item.dataset.dish);
                if (showPrices && Math.abs(delta) >= 0.005) {
                    status += " · " + (delta > 0 ? "+" : "−") + fmt.format(Math.abs(delta)) + " per guest";
                }
                hq(".esgm-cx-total-status").textContent = status;
                hq(".esgm-cx-portion-note").textContent = cfg.s >= guests ? "Applied to all " + guests + " guests." :
                    cfg.s + " customised servings · " + (guests - cfg.s) + " keep the original recipe.";
                if (review) { renderReview(); }
                update();
            }

            function renderEditor() {
                var cfg = config(key, active);
                hq(".esgm-cx-editor").hidden = review;
                hq(".esgm-cx-review").hidden = !review;
                hq(".esgm-cx-review-button").textContent = review ? "← Back to editing" : "Review my changes →";
                hq(".esgm-cx-dish-title").textContent = active.n;
                hq(".esgm-cx-servings").value = cfg.s;
                hq(".esgm-cx-notes").value = cfg.n || "";
                hq(".esgm-cx-add-status").textContent = "";
                var list = hq(".esgm-cx-ingredient-list");
                list.textContent = "";
                var baseQty = {};
                active.lines.forEach(function (l) { baseQty[String(l.p)] = l; });
                Object.keys(cfg.q).forEach(function (pid) {
                    var line = baseQty[pid] || addableById[pid];
                    if (!line) { return; }
                    var keep = (cfg.q[pid] || 0) > 0;
                    var row = document.createElement("div");
                    row.className = "esgm-cx-ingredient-row";
                    row.classList.toggle("is-removed", !keep);
                    row.classList.toggle("is-added", !baseQty[pid]);
                    var label = document.createElement("label");
                    label.textContent = line.n;
                    var sub = document.createElement("small");
                    sub.textContent = baseQty[pid] ? "Original: " + round(baseQty[pid].q * line.f, 1) + " " + line.u + " per serving" : "Added ingredient";
                    label.appendChild(sub);
                    var amount = document.createElement("input");
                    amount.type = "number"; amount.min = "0"; amount.step = "0.1";
                    amount.id = "esgm-" + key + "-" + active.id + "-" + pid;
                    label.htmlFor = amount.id;
                    var lastQty = keep ? cfg.q[pid] : (line.q || 0.001);
                    amount.value = round((keep ? cfg.q[pid] : lastQty) * line.f, 2);
                    amount.disabled = !keep;
                    amount.setAttribute("aria-label", line.n + " (" + line.u + " per serving)");
                    var keepLabel = document.createElement("label");
                    keepLabel.className = "esgm-cx-keep";
                    var keepBox = document.createElement("input");
                    keepBox.type = "checkbox"; keepBox.checked = keep;
                    keepBox.setAttribute("aria-label", "Keep " + line.n);
                    keepLabel.appendChild(keepBox);
                    amount.addEventListener("input", function () {
                        var v = parseFloat(amount.value);
                        if (!isNaN(v) && v >= 0) { cfg.q[pid] = v / line.f; refresh(); }
                    });
                    keepBox.addEventListener("change", function () {
                        if (keepBox.checked) {
                            var v = parseFloat(amount.value);
                            cfg.q[pid] = (!isNaN(v) && v > 0 ? v / line.f : (baseQty[pid] ? baseQty[pid].q : line.q || 0.001));
                        } else { cfg.q[pid] = 0; }
                        amount.disabled = !keepBox.checked;
                        row.classList.toggle("is-removed", !keepBox.checked);
                        refresh();
                    });
                    row.appendChild(label); row.appendChild(amount); row.appendChild(keepLabel);
                    list.appendChild(row);
                });
                var select = hq(".esgm-cx-extra-select");
                select.textContent = "";
                var ph = document.createElement("option");
                ph.value = ""; ph.textContent = book.add.length ? "Choose from approved ingredients…" : "No extra ingredients offered";
                select.appendChild(ph);
                book.add.forEach(function (l) {
                    if (String(l.p) in cfg.q) { return; }
                    var o = document.createElement("option");
                    o.value = String(l.p); o.textContent = l.n;
                    select.appendChild(o);
                });
                refresh();
            }

            function renderReview() {
                var list = hq(".esgm-cx-review-items");
                list.textContent = "";
                var quick = quickChoices();
                if (quick.length) {
                    var qa_ = document.createElement("article");
                    var qh = document.createElement("h3"); qh.textContent = "Your choices"; qa_.appendChild(qh);
                    var qp = document.createElement("p"); qp.textContent = "For all " + guests + " guests"; qa_.appendChild(qp);
                    var qul = document.createElement("ul");
                    quick.forEach(function (t) { var li = document.createElement("li"); li.textContent = t; qul.appendChild(li); });
                    qa_.appendChild(qul);
                    list.appendChild(qa_);
                }
                comps.forEach(function (comp) {
                    var cfg = config(key, comp);
                    var lines = changeLines(comp, cfg);
                    var article = document.createElement("article");
                    var h = document.createElement("h3"); h.textContent = comp.n; article.appendChild(h);
                    var p = document.createElement("p");
                    p.textContent = lines.length ? cfg.s + " customised servings · " + (guests - cfg.s) + " original servings" :
                        "Original recipe for all " + guests + " guests";
                    article.appendChild(p);
                    var ul = document.createElement("ul");
                    lines.forEach(function (t) { var li = document.createElement("li"); li.textContent = t; ul.appendChild(li); });
                    article.appendChild(ul);
                    list.appendChild(article);
                });
            }

            hq(".esgm-cx-servings").addEventListener("input", function (e) {
                var v = parseInt(e.target.value, 10);
                if (!isNaN(v) && v >= 1) { config(key, active).s = Math.min(v, guests); refresh(); }
            });
            hq(".esgm-cx-notes").addEventListener("input", function (e) { config(key, active).n = e.target.value; refresh(); });
            hq(".esgm-cx-add").addEventListener("click", function () {
                var pid = hq(".esgm-cx-extra-select").value;
                if (!pid) { hq(".esgm-cx-add-status").textContent = "Choose an ingredient to add."; return; }
                config(key, active).q[pid] = addableById[pid].q || 0.005;
                renderEditor();
            });
            hq(".esgm-cx-review-button").addEventListener("click", function () {
                review = !review;
                renderEditor();
                editorDialog.scrollTop = 0;
                var head = hq(review ? ".esgm-cx-review" : ".esgm-cx-editor");
                if (head && head.scrollIntoView) { head.scrollIntoView({ block: "start" }); }
            });
            hq(".esgm-cx-recipe-form").addEventListener("keydown", function (e) {
                if (e.key === "Enter" && e.target.tagName !== "TEXTAREA") { e.preventDefault(); }
            });
            renderEditor();
        }

        function showEditor(item) {
            openItem = item;
            mountEditor(item);
            if (editorDialog.showModal) { editorDialog.showModal(); } else { editorDialog.setAttribute("open", "open"); }
        }

        function closeEditor() {
            if (openCustom) {
                openCustom.node.classList.remove("in-dialog");
                openCustom.parent.insertBefore(openCustom.node, openCustom.next);
                openCustom = null;
            }
            q(".esgm-editor-slot").textContent = "";
            if (editorDialog.open) { editorDialog.close(); }
            openItem = null;
            update();
        }
        q(".esgm-close-editor").addEventListener("click", closeEditor);
        q(".esgm-done-editor").addEventListener("click", closeEditor);
        editorDialog.addEventListener("cancel", function (e) { e.preventDefault(); closeEditor(); });

        /* ---------------------------------------------------------------- menu sets, courses & price */
        function pickInputs(box) { return Array.prototype.slice.call(box.querySelectorAll(".esgm-dish-hit > input[type='checkbox']")); }
        function setInputs() { return Array.prototype.slice.call(form.querySelectorAll("input[name='package_ids']")); }
        function selectedSets() { return setInputs().filter(function (b) { return b.checked; }); }
        function selectedIds() { return selectedSets().map(function (b) { return b.value; }); }
        function activeBlocks() { return qa(".esgm-pkg-courses.is-active"); }
        function liveItems(section) {
            return Array.prototype.slice.call(section.querySelectorAll(".esgm-item")).filter(function (i) { return i.dataset.dup !== "1"; });
        }

        /* Courses of the chosen sets merged: one entry per course (Starter, Main ...), dishes from every set. */
        function groups() {
            var map = {}, list = [];
            activeBlocks().forEach(function (block) {
                block.querySelectorAll(".esgm-course").forEach(function (section) {
                    var key = section.dataset.group || ("s" + section.dataset.slot);
                    var g = map[key];
                    if (!g) {
                        g = map[key] = { key: key, sections: [], seq: Number(section.dataset.seq || 0),
                            name: section.dataset.groupName || section.querySelector(".esgm-course-name").textContent,
                            kind: section.classList.contains("is-builder") ? "builder" :
                                section.classList.contains("is-fixed-course") ? "fixed" : "pick",
                            limit: 0 };
                        list.push(g);
                    }
                    g.seq = Math.min(g.seq, Number(section.dataset.seq || 0));
                    g.limit = Math.max(g.limit, Number(section.dataset.limit || 0));
                    g.sections.push(section);
                });
            });
            list.sort(function (a, b) { return a.seq - b.seq; });
            return list;
        }

        function markDuplicates(list) {
            qa(".esgm-item").forEach(function (i) { i.dataset.dup = ""; });
            list.forEach(function (g) {
                if (g.kind === "builder") { return; }
                var seen = {};
                g.sections.forEach(function (section) {
                    section.querySelectorAll(".esgm-item").forEach(function (item) {
                        if (seen[item.dataset.dish]) {
                            item.dataset.dup = "1";
                            var box = item.querySelector(".esgm-dish-hit > input");
                            if (box && box.checked) { box.checked = false; }
                        } else { seen[item.dataset.dish] = true; }
                    });
                });
            });
        }

        function refreshBox(box) {
            var max = parseInt(box.dataset.max || "0", 10);
            var inputs = pickInputs(box);
            var picked = inputs.filter(function (b) { return b.checked; }).length;
            inputs.forEach(function (b) {
                var tile = b.closest(".esgm-dish");
                tile.classList.toggle("is-picked", b.checked);
                var blocked = max > 0 && picked >= max && !b.checked;
                tile.classList.toggle("is-blocked", blocked);
                b.disabled = blocked;
                tile.querySelectorAll(".esgm-custom input").forEach(function (o) { o.disabled = !b.checked; });
            });
            var counter = box.querySelector(":scope > .esgm-part-head .esgm-count");
            if (counter) { counter.textContent = picked; }
            box.classList.toggle("is-complete", max > 0 && picked === max);
            return { picked: picked, max: max };
        }

        function refreshGroup(g) {
            if (g.kind === "fixed") { return { picked: 0, ok: true }; }
            if (g.kind === "builder") {
                var r = refreshBuilder(g.sections[0]);
                return { picked: r.picked, ok: r.picked === 0 || g.sections[0].classList.contains("is-complete"), started: r.picked > 0 };
            }
            var inputs = [];
            g.sections.forEach(function (s) {
                liveItems(s).forEach(function (i) { var b = i.querySelector(".esgm-dish-hit > input"); if (b) { inputs.push(b); } });
            });
            var picked = inputs.filter(function (b) { return b.checked; }).length;
            inputs.forEach(function (b) {
                var tile = b.closest(".esgm-dish");
                tile.classList.toggle("is-picked", b.checked);
                var blocked = g.limit > 0 && picked >= g.limit && !b.checked;
                tile.classList.toggle("is-blocked", blocked);
                b.disabled = blocked;
                tile.querySelectorAll(".esgm-custom input").forEach(function (o) { o.disabled = !b.checked; });
            });
            g.sections.forEach(function (s) {
                var c = s.querySelector(":scope > .esgm-course-head .esgm-count");
                if (c) { c.textContent = picked; }
                var of = s.querySelector(":scope > .esgm-course-head .esgm-of");
                if (of) { of.textContent = g.limit ? " of up to " + g.limit : ""; }
                s.classList.toggle("is-complete", picked > 0);
            });
            return { picked: picked, ok: true };
        }

        function refreshBuilder(course) {
            var names = [], done = true, picked = 0, max = 0;
            course.querySelectorAll(".esgm-part").forEach(function (part) {
                var r = refreshBox(part);
                picked += Math.min(r.picked, r.max); max += r.max;
                if (r.picked !== r.max) { done = false; }
                pickInputs(part).forEach(function (b) {
                    if (b.checked) { names.push(b.closest(".esgm-dish").querySelector(".esgm-dish-name").textContent.trim()); }
                });
            });
            var items = course.querySelector(".esgm-build-items");
            if (items) { items.textContent = names.length ? names.join(" + ") : "Optional: pick from each step above"; }
            course.classList.toggle("is-complete", done);
            return { picked: picked, max: max };
        }

        var state = { groups: [], picked: 0, ok: true };
        function completeMenu() { return state.picked > 0 && state.ok; }

        function update() {
            var ids = selectedIds();
            qa(".esgm-pkg").forEach(function (c) { c.classList.toggle("is-selected", ids.indexOf(c.dataset.pkg) !== -1); });
            root.classList.toggle("esgm-multi", ids.length > 1);
            qa(".esgm-pkg-courses").forEach(function (block) {
                var active = ids.indexOf(block.dataset.pkg) !== -1;
                block.classList.toggle("is-active", active);
                // Sets not chosen keep their picks on screen but send nothing.
                block.querySelectorAll("input, textarea").forEach(function (el) { if (!active) { el.disabled = true; } });
                if (active) { block.querySelectorAll(".esgm-build-name input").forEach(function (el) { el.disabled = false; }); }
            });
            var list = groups();
            markDuplicates(list);
            var picked = 0, ok = true, perGuest = 0;
            list.forEach(function (g) {
                g.sections.forEach(function (s) {
                    s.querySelectorAll(".esgm-item").forEach(function (i) {
                        var b = i.querySelector(".esgm-dish-hit > input");
                        if (b && i.dataset.dup === "1") { b.disabled = true; }
                    });
                });
                var r = refreshGroup(g);
                picked += r.picked; ok = ok && r.ok;
            });
            state = { groups: list, picked: picked, ok: ok };
            var fixedSeen = {};
            activeBlocks().forEach(function (block) {
                block.querySelectorAll(".esgm-dish-hit > input:checked").forEach(function (b) {
                    if (b.disabled && !b.closest(".esgm-dish").classList.contains("is-picked")) { return; }
                    perGuest += parseFloat(b.dataset.price || "0") || 0;
                    var item = b.closest(".esgm-item");
                    var rj = item && item.querySelector(".esgm-recipe-json");
                    if (rj) { perGuest += recipeDelta(rj.name, item.dataset.dish); }
                });
                block.querySelectorAll(".esgm-custom input:checked").forEach(function (o) {
                    if (!o.disabled) { perGuest += parseFloat(o.dataset.price || "0") || 0; }
                });
                block.querySelectorAll(".esgm-item[data-fixed-price]").forEach(function (item) {
                    if (fixedSeen[item.dataset.dish]) { return; }
                    fixedSeen[item.dataset.dish] = true;
                    perGuest += parseFloat(item.dataset.fixedPrice || "0") || 0;
                });
            });
            if (openCustom && openItem && openItem.closest(".esgm-pkg-courses.is-active")) {
                openCustom.node.querySelectorAll("input:checked").forEach(function (o) {
                    if (!o.disabled) { perGuest += parseFloat(o.dataset.price || "0") || 0; }
                });
            }
            qa("[data-switch-pkg]").forEach(function (chip) {
                var on = ids.indexOf(chip.dataset.switchPkg) !== -1;
                var block = q(".esgm-pkg-courses[data-pkg='" + chip.dataset.switchPkg + "']");
                var count = block && on ? block.querySelectorAll(".esgm-dish.is-picked").length : 0;
                chip.classList.toggle("is-active", on);
                chip.setAttribute("aria-pressed", on ? "true" : "false");
                var meta = chip.querySelector(".esgm-set-chip-meta");
                if (meta) { meta.textContent = on ? (count ? count + " chosen" : "In your menu") : "Tap to add"; }
            });
            var sets = selectedSets();
            var pkgName = q(".esgm-js-pkg"), progress = q(".esgm-js-progress");
            var total = q(".esgm-js-total"), calc = q(".esgm-js-calc");
            if (sets.length) {
                pkgName.textContent = sets.map(function (b) { return b.dataset.name; }).join(" + ");
                progress.textContent = picked + (picked === 1 ? " dish chosen" : " dishes chosen");
                if (showPrices && total) {
                    var minimum = Math.max.apply(null, sets.map(function (b) { return parseFloat(b.dataset.min || "0") || 0; }));
                    perGuest += base;
                    var price = Math.max(perGuest, minimum);
                    total.textContent = fmt.format(price * guests);
                    calc.textContent = fmt.format(price) + " per guest × " + guests + " guests" +
                        (perGuest < minimum ? " (minimum for " + (sets.length > 1 ? "these sets" : "this set") + ")" : "");
                }
            }
            repaint(completeMenu());
        }

        /* ---------------------------------------------------------------- journey */
        function groupLabel(g) {
            if (g.kind === "fixed") { return "Included"; }
            if (g.kind === "builder") { return g.sections[0].classList.contains("is-complete") ? "Built ✓" : "Optional"; }
            var n = 0;
            g.sections.forEach(function (s) { n += s.querySelectorAll(".esgm-dish.is-picked").length; });
            return n + (g.limit ? "/" + g.limit : "") + (n ? " ✓" : "");
        }

        function repaint(isComplete) {
            root.dataset.stage = String(stage);
            var key = selectedIds().join(",");
            if (currentPackage !== key) { currentPackage = key; pageNumber = 1; selectedOnly = false; q(".esgm-search input").value = ""; }
            if (isComplete === undefined) { isComplete = completeMenu(); }
            qa("[data-screen]").forEach(function (el) { el.hidden = Number(el.dataset.screen) !== stage; });
            qa("[data-go]").forEach(function (b) {
                b.setAttribute("aria-current", Number(b.dataset.go) === stage ? "step" : "false");
                b.disabled = b.dataset.go === "3" && !isComplete;
            });
            var list = state.groups;
            if (list.length && !list.some(function (g) { return g.key === currentCourse; })) { currentCourse = list[0].key; }
            var nav = q(".esgm-courses-nav");
            nav.textContent = "";
            qa(".esgm-course").forEach(function (s) { s.hidden = true; });
            list.forEach(function (g) {
                var b = document.createElement("button");
                b.type = "button"; b.className = "esgm-course-nav";
                b.setAttribute("aria-current", String(g.key === currentCourse));
                b.appendChild(document.createTextNode(g.name));
                var count = document.createElement("span");
                count.textContent = groupLabel(g);
                b.appendChild(count);
                b.addEventListener("click", function () {
                    currentCourse = g.key; pageNumber = 1; selectedOnly = false;
                    q(".esgm-search input").value = ""; repaint();
                });
                nav.appendChild(b);
            });
            var g = list.filter(function (x) { return x.key === currentCourse; })[0];
            if (g) {
                var search = q(".esgm-search input").value.trim().toLowerCase();
                var isBuilder = g.kind === "builder";
                var items = [];
                g.sections.forEach(function (s) { items = items.concat(liveItems(s)); });
                qa(".esgm-item").forEach(function (i) { if (i.dataset.dup === "1") { i.hidden = true; } });
                var matches = items.filter(function (item) {
                    return (!selectedOnly || item.querySelector(".is-picked")) &&
                        (item.dataset.search || item.textContent).toLowerCase().indexOf(search) !== -1;
                });
                var size = isBuilder ? 1000 : pageSize;
                var pages = Math.max(1, Math.ceil(matches.length / size));
                pageNumber = Math.max(1, Math.min(pageNumber, pages));
                items.forEach(function (i) { i.hidden = true; });
                matches.slice((pageNumber - 1) * size, pageNumber * size).forEach(function (i) { i.hidden = false; });
                g.sections.forEach(function (s) {
                    s.hidden = !isBuilder && !Array.prototype.some.call(s.querySelectorAll(".esgm-item"), function (i) { return !i.hidden; });
                });
                if (g.sections.every(function (s) { return s.hidden; })) { g.sections[0].hidden = false; }
                q(".esgm-empty-results").hidden = matches.length > 0;
                q(".esgm-results").textContent = matches.length + (matches.length === 1 ? " dish" : " dishes") + " · " + g.name + " · " +
                    (isBuilder ? "Build your own (optional)" : g.kind === "fixed" ? "Included in your experience" :
                        g.limit ? "Choose up to " + g.limit : "Choose as many as you like");
                q(".esgm-pagination").hidden = pages === 1;
                q(".esgm-pagination span").textContent = "Page " + pageNumber + " of " + pages;
                q("[data-page='prev']").disabled = pageNumber === 1;
                q("[data-page='next']").disabled = pageNumber === pages;
                var idx = list.indexOf(g);
                q(".esgm-next-course").textContent = idx < list.length - 1 ? "Next: " + list[idx + 1].name + " →" :
                    (isComplete ? "Review your menu →" : "Choose at least one dish →");
            }
            var activeCount = 0;
            activeBlocks().forEach(function (b) { activeCount += b.querySelectorAll(".esgm-dish.is-picked").length; });
            q(".esgm-picked-filter").setAttribute("aria-pressed", String(selectedOnly));
            q(".esgm-picked-filter span").textContent = activeCount;
            var submit = q(".esgm-submit");
            var preview = submit.dataset.preview === "1";
            submit.type = stage === 3 ? "submit" : "button";
            submit.disabled = (stage !== 1 && !isComplete) || (stage === 3 && preview);
            submit.textContent = stage === 1 ? (selectedSets().length > 1 ? "Explore these menus" : "Explore this menu") :
                stage === 2 ? (isComplete ? "Review my menu" : "Choose your dishes") : (preview ? "Preview only" : "Submit my menu");
            q(".esgm-flow-caption").textContent = stage === 1 ? "Choose one or more experiences; their dishes come together on the next screen." :
                stage === 2 ? "Pick a dish, then “Customise this dish” to tailor its recipe." :
                    "Recipe requests are confirmed by our chef.";
            if (stage === 3) { renderReview(); }
        }

        function renderReview() {
            var list = q(".esgm-review-list");
            list.textContent = "";
            state.groups.forEach(function (g) {
                var tiles = [];
                g.sections.forEach(function (s) {
                    liveItems(s).forEach(function (i) {
                        var t = i.querySelector(".esgm-dish.is-picked, .esgm-dish.is-fixed");
                        if (t) { tiles.push(t); }
                    });
                });
                if (g.kind === "builder") {
                    var course = g.sections[0];
                    if (!course.classList.contains("is-complete")) { return; }
                }
                if (!tiles.length) { return; }
                var section = document.createElement("section");
                section.className = "esgm-review-course";
                var h = document.createElement("h3");
                h.textContent = g.name;
                section.appendChild(h);
                if (g.kind === "builder") {
                    var bc = g.sections[0];
                    var row = document.createElement("div"); row.className = "esgm-review-row";
                    var text = document.createElement("div");
                    var nm = document.createElement("div"); nm.className = "esgm-review-name";
                    var named = bc.querySelector(".esgm-build-name input");
                    nm.textContent = (named && named.value.trim()) || "Your combo";
                    var req = document.createElement("p"); req.className = "esgm-review-request";
                    req.textContent = bc.querySelector(".esgm-build-items").textContent;
                    text.appendChild(nm); text.appendChild(req); row.appendChild(text); section.appendChild(row);
                    list.appendChild(section);
                    return;
                }
                tiles.forEach(function (tile) {
                    var item = tile.closest(".esgm-item");
                    var row = document.createElement("div"); row.className = "esgm-review-row";
                    var text = document.createElement("div");
                    var nm = document.createElement("div"); nm.className = "esgm-review-name";
                    nm.textContent = tile.querySelector(".esgm-dish-name").textContent;
                    text.appendChild(nm);
                    var note = document.createElement("p"); note.className = "esgm-review-request";
                    if (tile.classList.contains("is-fixed")) { note.textContent = "Included with your menu"; }
                    else {
                        var bits = [];
                        tile.querySelectorAll(".esgm-custom input:checked").forEach(function (o) {
                            if (o.value) { bits.push(o.closest(".esgm-opt").textContent.trim().replace(/\s+/g, " ")); }
                        });
                        var rj = item.querySelector(".esgm-recipe-json");
                        var summary = rj ? recipeSummary(rj.name, item.dataset.dish) : "";
                        note.textContent = (bits.length ? bits.join(" · ") + (summary ? "\n" : "") : "") +
                            (summary || (bits.length ? "" : "Original recipe · no changes"));
                    }
                    text.appendChild(note);
                    row.appendChild(text);
                    if (item.querySelector(".esgm-item-customize")) {
                        var edit = document.createElement("button");
                        edit.type = "button"; edit.className = "esgm-review-edit"; edit.textContent = "Edit ingredients";
                        edit.addEventListener("click", function () { showEditor(item); });
                        row.appendChild(edit);
                    }
                    section.appendChild(row);
                });
                list.appendChild(section);
            });
        }

        function switchStage(next) {
            stage = Number(next);
            if (stage === 3 && !completeMenu()) { stage = 2; }
            update();
            window.scrollTo({ top: Math.max(0, form.getBoundingClientRect().top + window.scrollY - 20), behavior: "smooth" });
        }

        /* ---------------------------------------------------------------- events */
        qa("[data-go]").forEach(function (b) { b.addEventListener("click", function () { switchStage(b.dataset.go); }); });
        function toggleSet(input, on) {
            if (!on && selectedSets().length <= 1) { return false; }  // keep at least one set
            input.checked = on;
            return true;
        }
        qa("[data-switch-pkg]").forEach(function (chip) {
            chip.addEventListener("click", function () {
                var box = form.querySelector("input[name='package_ids'][value='" + chip.dataset.switchPkg + "']");
                if (box && toggleSet(box, !box.checked)) { update(); }
            });
        });
        setInputs().forEach(function (box) {
            box.addEventListener("change", function () {
                if (!box.checked && !selectedSets().length) { box.checked = true; }
            });
        });
        q(".esgm-search input").addEventListener("input", function () { pageNumber = 1; repaint(); });
        q(".esgm-picked-filter").addEventListener("click", function () { selectedOnly = !selectedOnly; pageNumber = 1; repaint(); });
        qa("[data-page]").forEach(function (b) {
            b.addEventListener("click", function () { pageNumber += b.dataset.page === "next" ? 1 : -1; repaint(); });
        });
        q(".esgm-next-course").addEventListener("click", function () {
            var list = state.groups;
            var idx = list.map(function (g) { return g.key; }).indexOf(currentCourse);
            if (idx < list.length - 1) { currentCourse = list[idx + 1].key; }
            else if (completeMenu()) { switchStage(3); return; }
            else if (list.length) { currentCourse = list[0].key; }
            pageNumber = 1; selectedOnly = false; q(".esgm-search input").value = ""; repaint();
            window.scrollTo({ top: Math.max(0, form.getBoundingClientRect().top + window.scrollY - 20), behavior: "smooth" });
        });
        qa(".esgm-item-customize").forEach(function (b) {
            b.addEventListener("click", function () { showEditor(b.closest(".esgm-item")); });
        });
        form.addEventListener("change", function (ev) {
            if (ev.target.closest(".esgm-event-deep")) { return; }
            update();
        });
        form.addEventListener("click", function (ev) {
            var dish = ev.target.closest(".esgm-dish.is-blocked");
            if (dish && !ev.target.closest(".esgm-custom")) {
                ev.preventDefault();
                var box = dish.closest(".esgm-part") || dish.closest(".esgm-course");
                if (box) { box.classList.remove("esgm-shake"); void box.offsetWidth; box.classList.add("esgm-shake"); }
            }
        });
        q(".esgm-submit").addEventListener("click", function (e) {
            if (stage < 3) { e.preventDefault(); switchStage(stage + 1); }
        });
        var sending = false;
        form.addEventListener("submit", function (e) {
            if (sending || stage !== 3 || q(".esgm-submit").disabled) { e.preventDefault(); return; }
            if (openItem) { closeEditor(); }
            serialise();
            // One submission per click: the button stays disabled until the page answers.
            sending = true;
            var button = q(".esgm-submit");
            button.disabled = true;
            button.textContent = "Sending your menu…";
        });
        window.addEventListener("pageshow", function (e) {
            if (e.persisted && sending) { sending = false; update(); }  // back button after a failed send
        });

        if (!selectedSets().length && setInputs().length) { setInputs()[0].checked = true; }
        var printBtn = q(".esgm-receipt-print");
        if (printBtn) { printBtn.addEventListener("click", function () { window.print(); }); }
        var editBtn = q(".esgm-receipt-edit");
        if (editBtn) {
            editBtn.addEventListener("click", function () {
                root.dataset.submitted = "0";
                root.dataset.view = "edit";
                var receipt = q(".esgm-confirm");
                if (receipt) { receipt.hidden = true; }
                switchStage(3);
            });
        }
        update();
        if (root.dataset.done === "1") {
            var conf = q(".esgm-confirm");
            if (conf) { conf.scrollIntoView({ block: "start" }); }
        }
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
