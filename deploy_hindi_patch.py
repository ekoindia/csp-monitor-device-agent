"""Add the English / हिंदी switch to the LIVE dashboard files IN PLACE (keeps any other change already in them).

Usage:  python3 deploy_hindi_patch.py <dashboard source dir> <folder holding hindi.py and the two macro files>
Every edit is checked first: if a file does not contain the text it expects, NOTHING is written and it says which.
Running it twice is harmless (a file that already has Hindi is left alone).
"""
import os
import shutil
import sys

APP, NEW = sys.argv[1], sys.argv[2]
problems, out = [], {}


def norm(s):
    return " ".join(s.split())


def edit(path, reps, done_marker):
    s = out.get(path) or open(os.path.join(APP, path), encoding="utf-8").read()
    if done_marker in s:
        print("  %-28s already has Hindi - left as it is" % path)
        return
    for old, new, n in reps:
        c = s.count(old)
        if c != n:
            problems.append("%s: expected %d x %r, found %d" % (path, n, old[:80], c))
            continue
        s = s.replace(old, new)
    out[path] = s


def T(text):
    q = "'" + text + "'" if "'" not in text else '"' + text + '"'
    return "{{ " + q + " | tr }}"


def HI(hi, en):
    return "{% if ui_lang() == 'hi' %}" + hi + "{% else %}" + en + "{% endif %}"


UNVER_TIP = ("Plugged in, but it could not be confirmed to be the right device (a generic entry was picked). "
             "Ask the CSP to use Find my device on the agent page.")
R = [
    # diag badge
    ('title="{{ dg.summary }}"><span class="dot"></span>{{ dg.label }}</span>',
     'title="{{ dg.summary | tr }}"><span class="dot"></span>{{ dg.label | tr }}</span>', 1),
    ('<span class="sev sev-{{ dg.severity }}">{{ dg.severity }}</span>', '<span class="sev sev-{{ dg.severity }}">{{ dg.severity | tr }}</span>', 1),
    ('<div class="sub">Recovery verified</div>', '<div class="sub">' + T("Recovery verified") + '</div>', 1),
    ('<div class="sub">{{ dg.summary }}</div>', '<div class="sub">{{ dg.summary | tr }}</div>', 1),
    # device cells (macro + printer/micro-ATM copies)
    ("<span class=\"note\" title=\"This CSP's agent is an older version that doesn't report this device yet - update the agent\">",
     '<span class="note" title="' + T("This CSP's agent is an older version that doesn't report this device yet - update the agent") + '">', 1),
    ("title=\"CSP is offline - last reported: {{ 'OK' if ok else 'Problem' }}\"",
     "title=\"{{ 'CSP is offline - last reported:' | tr }} {{ ('OK' if ok else 'Problem') | tr }}\"", 1),
    ("title=\"CSP is offline - last reported: {{ 'OK' if c.printer_ok else 'Problem' }}\"",
     "title=\"{{ 'CSP is offline - last reported:' | tr }} {{ ('OK' if c.printer_ok else 'Problem') | tr }}\"", 1),
    ("title=\"CSP is offline - last reported: {{ 'OK' if c.microatm_ok else 'Problem' }}\"",
     "title=\"{{ 'CSP is offline - last reported:' | tr }} {{ ('OK' if c.microatm_ok else 'Problem') | tr }}\"", 1),
    ('<span class="dot"></span>Disconnected</span><div class="sub">CSP offline</div>',
     '<span class="dot"></span>' + T("Disconnected") + '</span><div class="sub">' + T("CSP offline") + '</div>', 3),
    ('<span class="dot"></span>Not set up</span>', '<span class="dot"></span>' + T("Not set up") + '</span>', 3),
    ('title="' + UNVER_TIP + '"><span class="dot"></span>Unverified</span>',
     'title="' + T(UNVER_TIP) + '"><span class="dot"></span>' + T("Unverified") + '</span>', 3),
    ('<span class="dot"></span>OK</span>', '<span class="dot"></span>' + T("OK") + '</span>', 3),
    ('<span class="dot"></span>Problem</span>', '<span class="dot"></span>' + T("Problem") + '</span>', 3),
    ('<div class="sub">Test print: {% if c.printer_test_ok %}ok{% else %}problem{% endif %}</div>',
     '<div class="sub">' + T("Test print:") + ' {{ ("OK" if c.printer_test_ok else "Problem") | tr }}</div>', 1),
    # header
    ("{% block crumb %}Fleet Overview{% endblock %}", "{% block crumb %}" + T("Fleet Overview") + "{% endblock %}", 1),
    ("<h1>Fleet Overview</h1>", "<h1>" + T("Fleet Overview") + "</h1>", 1),
    ('<p class="sub">Monitor CSP devices, connectivity, and operational issues from one place.</p>',
     '<p class="sub">' + T("Monitor CSP devices, connectivity, and operational issues from one place.") + '</p>', 1),
    ("Updated {{ updated_at | relative_time }}</span>",
     HI("अपडेट: {{ updated_at | relative_time | tr }}", "Updated {{ updated_at | relative_time }}") + "</span>", 1),
    ('aria-current="true"{% endif %}>Off</a>', 'aria-current="true"{% endif %}>' + T("Off") + '</a>', 1),
    ("{{ ico('refresh', 15) }}Refresh</button>", "{{ ico('refresh', 15) }}" + T("Refresh") + "</button>", 1),
    # connectivity
    ("<h2>Connectivity</h2>", "<h2>" + T("Connectivity") + "</h2>", 1),
    ('<span class="hint">Online = reported in the last {{ window }} min &middot; Stale = within the hour &middot; Offline = longer, or never</span>',
     '<span class="hint">' + HI("ऑनलाइन = पिछले {{ window }} मिनट में रिपोर्ट किया &middot; देर से = एक घंटे के अंदर &middot; ऑफ़लाइन = उससे ज़्यादा, या कभी नहीं",
                               "Online = reported in the last {{ window }} min &middot; Stale = within the hour &middot; Offline = longer, or never") + '</span>', 1),
    ('title="Registered but never reported">{{ never_reported }} never reported</span>',
     'title="' + T("Registered but never reported") + '">{{ never_reported }} ' + T("never reported") + '</span>', 1),
    ('<div class="kpi-label">Total CSPs</div>', '<div class="kpi-label">' + T("Total CSPs") + '</div>', 1),
    ('<div class="kpi-label">Online</div>', '<div class="kpi-label">' + T("Online") + '</div>', 1),
    ('<div class="kpi-label">Stale</div>', '<div class="kpi-label">' + T("Stale") + '</div>', 1),
    ('<div class="kpi-label">Offline</div>', '<div class="kpi-label">' + T("Offline") + '</div>', 1),
    # device health
    ("<h2>Device Health &amp; Operational Issues</h2>", "<h2>" + T("Device Health & Operational Issues") + "</h2>", 1),
    ('<span class="hint">Live problems on CSPs that are not offline</span>',
     '<span class="hint">' + T("Live problems on CSPs that are not offline") + '</span>', 1),
    ('title="Show CSPs with open problems">', 'title="' + T("Show CSPs with open problems") + '">', 1),
    ('<span class="kpi-pct">clear</span>', '<span class="kpi-pct">' + T("clear") + '</span>', 1),
    ('<div class="kpi-label">{{ label }}</div>', '<div class="kpi-label">{{ label | tr }}</div>', 1),
    # distribution
    ('<h2 id="dist-h">Connectivity distribution</h2>', '<h2 id="dist-h">' + T("Connectivity distribution") + '</h2>', 1),
    ('<span class="dot ok"></span>Online <b>', '<span class="dot ok"></span>' + T("Online") + ' <b>', 1),
    ('<span class="dot amber"></span>Stale <b>', '<span class="dot amber"></span>' + T("Stale") + ' <b>', 1),
    ('<span class="dot bad"></span>Offline <b>', '<span class="dot bad"></span>' + T("Offline") + ' <b>', 1),
    ('<span class="dot gray"></span>Never reported <b>', '<span class="dot gray"></span>' + T("Never reported") + ' <b>', 1),
    ('<p class="note" style="margin:0">No CSP is registered yet. Approve an enrollment or issue an API key to start monitoring.</p>',
     '<p class="note" style="margin:0">' + T("No CSP is registered yet. Approve an enrollment or issue an API key to start monitoring.") + '</p>', 1),
    ("{{ ico('info', 14) }}How statuses are decided</summary>", "{{ ico('info', 14) }}" + T("How statuses are decided") + "</summary>", 1),
    # needs attention
    ('<h2 id="att-h">Needs attention</h2>', '<h2 id="att-h">' + T("Needs attention") + '</h2>', 1),
    ('<span class="name">{{ name }}<small>{{ hint }}</small></span>', '<span class="name">{{ name | tr }}<small>{{ hint | tr }}</small></span>', 1),
    ('title="{{ n }} of {{ total }} CSPs"', 'title="' + HI("{{ total }} में से {{ n }} CSP", "{{ n }} of {{ total }} CSPs") + '"', 1),
    ('<p class="note" style="margin:10px 0 0">Click a row to list the affected CSPs; open a CSP for the evidence and recommended steps.</p>',
     '<p class="note" style="margin:10px 0 0">' + T("Click a row to list the affected CSPs; open a CSP for the evidence and recommended steps.") + '</p>', 1),
    ("{{ ico('check', 18) }}No open device problems on CSPs that are reporting.</div>",
     "{{ ico('check', 18) }}" + T("No open device problems on CSPs that are reporting.") + "</div>", 1),
    # table
    ("<h2>CSPs</h2>", "<h2>" + T("CSPs") + "</h2>", 1),
    ('<span class="hint">{{ matched }} of {{ total }} shown{% if problems_only %} &middot; problems only{% endif %}</span>',
     '<span class="hint">' + HI("{{ total }} में से {{ matched }} दिखाए गए{% if problems_only %} &middot; सिर्फ़ समस्या वाले{% endif %}",
                               "{{ matched }} of {{ total }} shown{% if problems_only %} &middot; problems only{% endif %}") + '</span>', 1),
    ('<label for="fleet-q" class="sr-only">Search CSPs</label>', '<label for="fleet-q" class="sr-only">' + T("Search CSPs") + '</label>', 1),
    ('placeholder="Search by name or code&hellip;"', 'placeholder="' + T("Search by name or code…") + '"', 1),
    ('<label for="fleet-status" class="sr-only">Status</label>', '<label for="fleet-status" class="sr-only">' + T("Status") + '</label>', 1),
    ("{{ 'selected' if not status_filter }}>All statuses</option>", "{{ 'selected' if not status_filter }}>" + T("All statuses") + "</option>", 1),
    ("{{ 'selected' if status_filter == 'ONLINE' }}>Online</option>", "{{ 'selected' if status_filter == 'ONLINE' }}>" + T("Online") + "</option>", 1),
    ("{{ 'selected' if status_filter == 'STALE' }}>Stale</option>", "{{ 'selected' if status_filter == 'STALE' }}>" + T("Stale") + "</option>", 1),
    ("{{ 'selected' if status_filter == 'OFFLINE' }}>Offline</option>", "{{ 'selected' if status_filter == 'OFFLINE' }}>" + T("Offline") + "</option>", 1),
    ("{{ 'selected' if status_filter == 'NEVER_REPORTED' }}>Never reported</option>",
     "{{ 'selected' if status_filter == 'NEVER_REPORTED' }}>" + T("Never reported") + "</option>", 1),
    ("      </span>\n      Problems only\n", "      </span>\n      " + T("Problems only") + "\n", 1),
    ('<button type="submit" class="btn btn-primary">Filter</button>', '<button type="submit" class="btn btn-primary">' + T("Filter") + '</button>', 1),
    ('class="btn btn-ghost">Clear</a>', 'class="btn btn-ghost">' + T("Clear") + '</a>', 1),
    ("      Export CSV{% if", "      " + T("Export CSV") + "{% if", 1),
    ("<th>CSP ID</th>", "<th>" + T("CSP ID") + "</th>", 1),
    ('">Name{% if sort', '">' + T("Name") + '{% if sort', 1),
    ('">Status{% if sort', '">' + T("Status") + '{% if sort', 1),
    ('">Last report{% if sort', '">' + T("Last report") + '{% if sort', 1),
    ("<th>Printer status</th><th>Micro-ATM status</th><th>Biometric status</th><th>GPS status</th>",
     "<th>" + T("Printer status") + "</th><th>" + T("Micro-ATM status") + "</th><th>" + T("Biometric status") + "</th><th>" + T("GPS status") + "</th>", 1),
    ('<span class="sr-only">Open</span>', '<span class="sr-only">' + T("Open") + '</span>', 1),
    ('<span class="badge badge-green"><span class="dot"></span>Online</span>', '<span class="badge badge-green"><span class="dot"></span>' + T("Online") + '</span>', 1),
    ('<span class="badge badge-amber"><span class="dot"></span>Stale</span>', '<span class="badge badge-amber"><span class="dot"></span>' + T("Stale") + '</span>', 1),
    ('<span class="badge badge-gray"><span class="dot"></span>Never reported</span>', '<span class="badge badge-gray"><span class="dot"></span>' + T("Never reported") + '</span>', 1),
    ('<span class="badge badge-red"><span class="dot"></span>Offline</span>', '<span class="badge badge-red"><span class="dot"></span>' + T("Offline") + '</span>', 1),
    ('style="white-space:nowrap">{{ c.last_seen | relative_time }}</td>', 'style="white-space:nowrap">{{ c.last_seen | relative_time | tr }}</td>', 1),
    ('aria-label="Open {{ c.csp_id }}"', 'aria-label="' + T("Open") + ' {{ c.csp_id }}"', 1),
    ("{% if problems_only %}No open problems right now.\n        {% elif q or status_filter %}No CSP matches this filter.\n        {% else %}No CSP has reported yet.{% endif %}",
     "{% if problems_only %}" + T("No open problems right now.") + "\n        {% elif q or status_filter %}" + T("No CSP matches this filter.")
     + "\n        {% else %}" + T("No CSP has reported yet.") + "{% endif %}", 1),
    ("<span>{% if matched %}Showing {{ (page - 1) * page_size + 1 }}&ndash;{{ [page * page_size, matched] | min }} of {{ matched }}{% else %}No results{% endif %}</span>",
     "<span>{% if matched %}" + HI("{{ matched }} में से {{ (page - 1) * page_size + 1 }}&ndash;{{ [page * page_size, matched] | min }}",
                                    "Showing {{ (page - 1) * page_size + 1 }}&ndash;{{ [page * page_size, matched] | min }} of {{ matched }}")
     + "{% else %}" + T("No results") + "{% endif %}</span>", 1),
]
hi_body = '''      <div class="help-body">
        <p><strong>ऑनलाइन</strong> = पिछले {{ window }} मिनट में रिपोर्ट किया; <strong>देर से</strong> = पिछले एक घंटे में रिपोर्ट किया, पर हाल में नहीं; <strong>ऑफ़लाइन</strong> = उससे ज़्यादा समय से, या कभी नहीं।</p>
        <p>डिवाइस वाले खाने में <strong>असली कारण की जाँच</strong> दिखती है (एजेंट 2.0+): <em>सॉफ्टवेयर की समस्या</em>, <em>ड्राइवर की समस्या</em>, <em>हार्डवेयर खराब होने का शक</em> और <em>सर्विस बंद है</em> पहचानी गई खराबियाँ हैं; <em>ठीक से काम नहीं कर रहा</em> का मतलब है कि डिवाइस चलता है पर किसी कमी के साथ (जैसे कागज़ कम); <em>जाँच ज़रूरी</em> का मतलब है कि अभी सबूत काफ़ी नहीं हैं। रंगीन टैग (अति गंभीर / गंभीर / मध्यम / कम) बताता है कि कारोबार पर कितना असर है; सबूत, रुकने वाले काम और क्या करें - यह देखने के लिए CSP खोलें।</p>
        <p><strong>पुष्टि नहीं हुई</strong> (पीला) = डिवाइस लगा है, पर एजेंट पक्का नहीं कर पाया कि यह सही डिवाइस है (कोई आम एंट्री जैसे "USB Input Device" चुनी गई थी) - जब तक CSP एजेंट पेज पर <em>Find my device</em> इस्तेमाल न करे, इसे ठीक नहीं दिखाया जाता। डिवाइस के नीचे <strong>संपर्क नहीं</strong> का मतलब है कि CSP का PC ऑफ़लाइन है, इसलिए डिवाइस की अभी की स्थिति नहीं जाँची जा सकती। डैश (&ndash;) का मतलब है कि उस CSP का एजेंट इतना पुराना है कि वह डिवाइस रिपोर्ट नहीं करता।</p>
'''

# ---------------------------------------------------------------- app.py / routes.py / ui.css
edit("app.py", [
    ("from db import setup\n", "from db import setup\nimport hindi\n", 1),
    ('    app.jinja_env.globals["has_endpoint"] = lambda name: name in app.view_functions\n',
     '    app.jinja_env.globals["has_endpoint"] = lambda name: name in app.view_functions\n'
     '    # Hindi for the diagnosis panels (relationship managers who do not read English) - see hindi.py\n'
     '    app.jinja_env.filters["tr"] = hindi.tr\n'
     '    app.jinja_env.globals["ui_lang"] = hindi.current\n', 1),
], 'filters["tr"]')
edit("routes.py", [
    ("import diagnosis\n", "import diagnosis\nimport hindi\n", 1),
    ('@ui_bp.route("/logout")\ndef logout():\n    session.clear()\n    return redirect(url_for("ui.login"))\n',
     '@ui_bp.route("/logout")\ndef logout():\n    session.clear()\n    return redirect(url_for("ui.login"))\n\n\n'
     '@ui_bp.route("/lang/<code>")\n'
     'def set_language(code):\n'
     '    """The English / हिंदी switch in the top bar: remembered in a cookie, then back to the same page."""\n'
     '    nxt = request.args.get("next", "")\n'
     '    if not nxt.startswith("/") or nxt.startswith("//") or "\\\\" in nxt:\n'
     '        nxt = None                                   # only a path on this site - never an outside redirect\n'
     '    resp = redirect(request.script_root + nxt if nxt else url_for("ui.fleet"))\n'
     '    resp.set_cookie(hindi.COOKIE, "hi" if code == "hi" else "en", max_age=365 * 86400, samesite="Lax",\n'
     '                    secure=request.is_secure, httponly=True)\n'
     '    return resp\n', 1),
], "def set_language")
edit("static/ui.css", [
    (".topbar-right { margin-left: auto; display: flex; align-items: center; gap: 12px; }\n",
     ".topbar-right { margin-left: auto; display: flex; align-items: center; gap: 12px; }\n"
     ".lang-switch { display: inline-flex; gap: 4px; }\n", 1),
], ".lang-switch")

# ---------------------------------------------------------------- base.html (switch + sidebar / top bar)
SWITCH = """      <div class="topbar-right">
        {% if ui_lang is defined %}
        <div class="lang-switch" role="group" aria-label="Language / भाषा">
          <a href="{{ url_for('ui.set_language', code='en', next=request.path) }}" class="btn btn-sm {{ 'btn-primary' if ui_lang() == 'en' else 'btn-outline' }}" lang="en" {% if ui_lang() == 'en' %}aria-current="true"{% endif %}>English</a>
          <a href="{{ url_for('ui.set_language', code='hi', next=request.path) }}" class="btn btn-sm {{ 'btn-primary' if ui_lang() == 'hi' else 'btn-outline' }}" lang="hi" {% if ui_lang() == 'hi' %}aria-current="true"{% endif %}>हिंदी</a>
        </div>
        {% endif %}
        {% if session.get('admin_login') %}"""
edit("templates/base.html", [
    ("      <div class=\"topbar-right\">\n        {% if session.get('admin_login') %}", SWITCH, 1),
    ("<span>Operations console</span>", "<span>{{ 'Operations console' | tr }}</span>", 1),
    ('<div class="nav-label">Monitor</div>', "<div class=\"nav-label\">{{ 'Monitor' | tr }}</div>", 1),
    ('<div class="nav-label">Manage</div>', "<div class=\"nav-label\">{{ 'Manage' | tr }}</div>", 1),
    ('data-tip="{{ label }}"', 'data-tip="{{ label | tr }}"', 1),
    ('<span class="label">{{ label }}</span>', '<span class="label">{{ label | tr }}</span>', 1),
    ('<span class="label">Collapse</span>', "<span class=\"label\">{{ 'Collapse' | tr }}</span>", 1),
    ("<span>Console</span>", "<span>{{ 'Console' | tr }}</span>", 1),
    ("{{ current[1] if current else 'CSP Device Monitor' }}", "{{ (current[1] if current else 'CSP Device Monitor') | tr }}", 1),
    ("<span>Logout</span>", "<span>{{ 'Logout' | tr }}</span>", 1),
], "lang-switch")

# ---------------------------------------------------------------- csp_detail.html
path = "templates/csp_detail.html"
s = open(os.path.join(APP, path), encoding="utf-8").read()
if "| tr" in s:
    print("  %-28s already has Hindi - left as it is" % path)
else:
    a = s.find("{% macro diag_panel")
    b = s.find("{% endmacro %}", a)
    orig = open(os.path.join(NEW, "deploy_hindi_macro_orig.html"), encoding="utf-8").read()
    if a < 0 or b < 0 or norm(s[a:b + len("{% endmacro %}")]) != norm(orig):
        problems.append(path + ": the diagnosis panel is not the version this deploy was written for")
    else:
        s = s[:a] + open(os.path.join(NEW, "deploy_hindi_macro_new.html"), encoding="utf-8").read().rstrip("\n") + s[b + len("{% endmacro %}"):]
        for old, new in (('<h2 style="font-size:1.05rem">{{ sw_titles[dev] }}</h2>', '<h2 style="font-size:1.05rem">{{ sw_titles[dev] | tr }}</h2>'),
                         ('<span class="dot"></span>{{ sw_labels[p.verdict][0] }}</span>', '<span class="dot"></span>{{ sw_labels[p.verdict][0] | tr }}</span>'),
                         ('font-weight:500">Fleet</a>', "font-weight:500\">{{ 'Fleet' | tr }}</a>")):
            if s.count(old) != 1:
                problems.append("%s: expected 1 x %r, found %d" % (path, old[:80], s.count(old)))
            s = s.replace(old, new)
        out[path] = s

# ---------------------------------------------------------------- fleet.html
R += [('title="Online: {{ online }}"', 'title="{{ \'Online\' | tr }}: {{ online }}"', 1),
      ('title="Stale: {{ stale }}"', 'title="{{ \'Stale\' | tr }}: {{ stale }}"', 1),
      ('title="Offline: {{ offline }}"', 'title="{{ \'Offline\' | tr }}: {{ offline }}"', 1),
      ('title="Never reported: {{ never_reported }}"', 'title="{{ \'Never reported\' | tr }}: {{ never_reported }}"', 1)]
edit("templates/fleet.html", R, "| tr")
if "templates/fleet.html" in out:
    s = out["templates/fleet.html"]
    start = s.find('      <div class="help-body">')
    end = s.find("      </div>\n    </details>", start)
    if start < 0 or end < 0:
        problems.append("templates/fleet.html: the 'How statuses are decided' box was not found")
    else:
        s = s[:start] + "{% if ui_lang() == 'hi' %}\n" + hi_body + "{% else %}\n" + s[start:end].rstrip("\n") + "\n{% endif %}\n" + s[end:]
        out["templates/fleet.html"] = s

# ---------------------------------------------------------------- write only if everything matched
if problems:
    print("STOP - nothing was changed. These live files are not what the Hindi deploy expects:")
    for p in problems:
        print("  - " + p)
    sys.exit(1)
shutil.copy(os.path.join(NEW, "hindi.py"), os.path.join(APP, "hindi.py"))
for path, s in out.items():
    open(os.path.join(APP, path), "w", encoding="utf-8").write(s)
    print("  %-28s Hindi added" % path)
print("patches applied")
