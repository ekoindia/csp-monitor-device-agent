/* Problem pop-up. Every minute this asks the server which problems are open. A problem it has not shown before pops up at once;
   problems that are still open come back after the reminder interval the person chose (default 1 minute). Shown to the
   administrator and to view-only users alike. What was shown, and when, is remembered in this browser only. */
(function () {
  var tag = document.currentScript;
  var FEED = tag && tag.getAttribute("data-feed");
  if (!FEED) return;
  var KEY = "vaidya_alerts_v1", POLL_MS = 60000, DEFAULT_MIN = 1, INTERVALS = [1, 5, 15, 30, 60, 120];
  var box = null;

  function load() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } }
  function save(st) { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (e) { /* private mode: the pop-up still works */ } }
  function el(name, cls, text) { var n = document.createElement(name); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
  function close() { if (box && box.parentNode) box.parentNode.removeChild(box); box = null; }

  function intervalText(n, L) { return n < 60 ? n + " " + L.min : (n / 60) + " " + (n === 60 ? L.hour : L.hours); }

  function render(d, mode, fresh) {
    close();
    var L = d.labels, items = d.items, isNew = {}, i;
    fresh.forEach(function (x) { isNew[x.id] = true; });
    var ordered = fresh.concat(items.filter(function (x) { return !isNew[x.id]; }));

    box = el("div", "vp-toast");
    box.setAttribute("role", "alert");
    var head = el("div", "vp-head");
    var title = mode === "new" ? (fresh.length === 1 ? L.new_one : L.new_many) : L.still;
    var t = el("div", "vp-title");
    t.appendChild(el("strong", null, title));
    t.appendChild(el("span", "vp-sub", items.length + " " + L.open));
    var x = el("button", "vp-x", "×");
    x.type = "button"; x.setAttribute("aria-label", L.close);
    x.onclick = close;
    head.appendChild(el("span", "vp-dot")); head.appendChild(t); head.appendChild(x);
    box.appendChild(head);

    var ul = el("ul", "vp-list");
    ordered.forEach(function (it) {
      var li = el("li", null);
      var top = el("div", "vp-line");
      top.appendChild(el("span", "vp-sev vp-sev-" + it.severity, it.sev_label));
      top.appendChild(el("strong", null, it.name + (it.device ? " · " + it.device : "")));
      if (isNew[it.id]) top.appendChild(el("span", "vp-new", L["new"]));
      li.appendChild(top);
      li.appendChild(el("div", "vp-what", it.title));
      ul.appendChild(li);
    });
    box.appendChild(ul);

    var act = el("div", "vp-actions");
    var view = el("a", "btn btn-primary btn-sm", L.view); view.href = d.issues_url;
    var later = el("button", "btn btn-outline btn-sm", L.later); later.type = "button"; later.onclick = close;
    act.appendChild(view); act.appendChild(later);
    box.appendChild(act);

    var rem = el("label", "vp-remind", L.remind + " ");
    var sel = el("select", null);
    var cur = load().remind || DEFAULT_MIN;
    INTERVALS.forEach(function (n) { var o = el("option", null, intervalText(n, L)); o.value = n; if (n === cur) o.selected = true; sel.appendChild(o); });
    sel.onchange = function () { var st = load(); st.remind = parseInt(sel.value, 10) || DEFAULT_MIN; save(st); };
    rem.appendChild(sel);
    box.appendChild(rem);

    if (window.Notification && Notification.permission === "default") {
      var dn = el("button", "vp-link", L.desktop); dn.type = "button";
      dn.onclick = function () { Notification.requestPermission().then(function () { dn.parentNode && dn.parentNode.removeChild(dn); }); };
      box.appendChild(dn);
    }
    document.body.appendChild(box);

    if (window.Notification && Notification.permission === "granted" && document.hidden) {     // tab is in the background
      try { new Notification(title + " (" + items.length + ")", { body: ordered[0].name + ": " + ordered[0].title, tag: "vaidya-problems" }); } catch (e) { /* ignore */ }
    }
  }

  function handle(d) {
    var st = load(), seen = st.seen || {}, now = Date.now(), items = d.items || [], ids = {}, next = {};
    items.forEach(function (it) { ids[it.id] = true; if (seen[it.id]) next[it.id] = seen[it.id]; });   // a resolved problem is forgotten
    seen = next;
    if (!items.length) { close(); st.seen = seen; save(st); return; }
    var remindMs = (st.remind || DEFAULT_MIN) * 60000;
    var fresh = items.filter(function (it) { return !seen[it.id]; });
    var due = items.some(function (it) { return seen[it.id] && now - seen[it.id] >= remindMs - 5000; });
    if ((fresh.length || due) && !(st.lastShown && now - st.lastShown < 20000)) {      // 20 s guard: another tab just showed it
      render(d, fresh.length ? "new" : "still", fresh);
      items.forEach(function (it) { seen[it.id] = now; });
      st.lastShown = now;
    }
    st.seen = seen;
    save(st);
  }

  function poll() {
    fetch(FEED, { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } })
      .then(function (r) { return r.ok && /json/.test(r.headers.get("content-type") || "") ? r.json() : null; })
      .then(function (d) { if (d && d.items) handle(d); })
      .catch(function () { /* offline or signed out: try again next time */ });
  }

  setTimeout(poll, 2500);
  setInterval(poll, POLL_MS);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });
})();
