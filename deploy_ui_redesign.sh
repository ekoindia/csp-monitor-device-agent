#!/usr/bin/env bash
# Deploy the dashboard UI redesign to the live csp-heartbeat-v2 container - SAFELY.
#   1. stages a copy of the live source with the new files + code patches applied
#   2. renders every admin page from that copy inside a throwaway container (temp database, real image)
#   3. only if every page renders: backs up, copies the 8 files into the live source, rebuilds, checks
# If anything fails before step 3 the live dashboard is never touched.
# Usage (on the server, as kapil):  bash ~/ui-redesign/deploy_ui_redesign.sh
set -euo pipefail
NEW=~/ui-redesign
COMPOSE_DIR=~/csp-heartbeat-v2
IMAGE=csp-heartbeat-v2-app
CONTAINER=csp-heartbeat-v2
PORT=8215

APP_DIR=$(dirname "$(find "$COMPOSE_DIR" -maxdepth 4 -name registry.py -not -path '*/tests/*' | head -1)")
[ -f "$APP_DIR/app.py" ] || { echo "STOP: could not find the dashboard source under $COMPOSE_DIR"; exit 1; }

if [ "${1:-}" = "--undo" ]; then
  B=$(ls -d ~/backup-ui-* 2>/dev/null | tail -1)
  [ -n "$B" ] || { echo "STOP: no ~/backup-ui-* folder found"; exit 1; }
  echo "== restoring $B into $APP_DIR"
  cp "$B"/app.py "$B"/routes.py "$APP_DIR"/ && cp "$B"/templates/* "$APP_DIR"/templates/ && cp "$B"/static/app.js "$APP_DIR"/static/
  rm -f "$APP_DIR"/static/ui.css
  cd "$COMPOSE_DIR" && sudo docker compose up -d --build
  echo "UNDONE: the previous dashboard is back."
  exit 0
fi
for f in ui.css app.js base.html fleet.html login.html; do
  [ -f "$NEW/$f" ] || { echo "STOP: $NEW/$f is missing - copy the 5 files first (step 1)"; exit 1; }
done
echo "== live source: $APP_DIR"

STAGE=$(mktemp -d ~/ui-stage-XXXX)
cp -a "$APP_DIR"/. "$STAGE"/
cp "$NEW"/ui.css "$NEW"/app.js "$STAGE"/static/
cp "$NEW"/base.html "$NEW"/fleet.html "$NEW"/login.html "$STAGE"/templates/
mkdir -p "$STAGE"/static/img

echo "== patching the staged copy"
( cd "$STAGE" && python3 - <<'PYEOF'
import re, sys
def patch(path, edits):
    s = open(path, encoding="utf-8").read()
    for old, new, done in edits:
        if done in s:
            continue
        if old not in s:
            print("STOP: %s does not contain the expected line:\n  %s" % (path, old[:90])); sys.exit(1)
        s = s.replace(old, new, 1)
    open(path, "w", encoding="utf-8").write(s)
patch("app.py", [(
    '    app.jinja_env.globals["csrf_token"] = get_csrf_token',
    '''    app.jinja_env.globals["csrf_token"] = get_csrf_token

    def brand_logo():
        for name in ("eko-logo.svg", "eko-logo.png", "eko-logo.webp"):
            if os.path.isfile(os.path.join(app.static_folder, "img", name)):
                return url_for("static", filename="img/" + name)
        return None
    app.jinja_env.globals["brand_logo"] = brand_logo
    app.jinja_env.globals["has_endpoint"] = lambda name: name in app.view_functions''', "def brand_logo")])
s = open("app.py", encoding="utf-8").read()
if not re.search(r"^from flask import .*\burl_for\b", s, re.M):
    s = re.sub(r"^(from flask import [^\n]+)$", r"\1, url_for", s, count=1, flags=re.M)
    open("app.py", "w", encoding="utf-8").write(s)
patch("routes.py", [(
    "page=page, total_pages=total_pages, refresh=refresh,",
    "page=page, total_pages=total_pages, page_size=FLEET_PAGE_SIZE, refresh=refresh,", "page_size=FLEET_PAGE_SIZE")])
patch("templates/csp_detail.html", [(
    "{% block title %}{{ c.name or c.csp_id }} - CSP Device Monitor{% endblock %}",
    "{% block title %}{{ c.name or c.csp_id }} - CSP Device Monitor{% endblock %}\n"
    "{% block crumb %}<a href=\"{{ url_for('ui.fleet') }}\" style=\"color:inherit;text-decoration:none;font-weight:500\">Fleet</a>"
    " <span class=\"sep\">/</span> {{ c.name or c.csp_id }}{% endblock %}", "{% block crumb %}")])
print("patches applied")
PYEOF
)

echo "== rendering every page from the staged copy in a throwaway container"
cat > "$STAGE/_preflight.py" <<'PYEOF'
import os, sys
from datetime import datetime, timezone
import app as A, db
now = datetime.now(timezone.utc).isoformat(timespec="seconds")
with db.get_connection() as conn:
    conn.execute("INSERT OR IGNORE INTO csps (csp_id, name, printer_configured, printer_present, printer_ok, schema_version,"
                 " first_seen, last_seen) VALUES ('PREFLIGHT-1','Preflight CSP',1,1,0,4,?,?)", (now, now))
    conn.commit()
bad = []
anon = A.app.test_client()
r = anon.get("/login"); print("  /login", r.status_code)
if r.status_code >= 500: bad.append("/login")
c = A.app.test_client()
with c.session_transaction() as s:
    s["admin_in"] = True; s["admin_login"] = "admin"
paths = ["/", "/?problems_only=1", "/?status=ONLINE&refresh=30", "/csp/PREFLIGHT-1"]
for rule in A.app.url_map.iter_rules():
    if rule.endpoint.startswith("ui.") and "GET" in rule.methods and not rule.arguments and rule.endpoint not in ("ui.logout",):
        paths.append(rule.rule)
for p in sorted(set(paths)):
    r = c.get(p)
    print("  %-40s %s" % (p, r.status_code))
    if r.status_code >= 500:
        bad.append(p)
print("PREFLIGHT FAILED: " + ", ".join(bad) if bad else "PREFLIGHT OK")
sys.exit(1 if bad else 0)
PYEOF
if ! sudo docker run --rm -v "$STAGE":/app -w /app \
     -e CSP_MONITOR_DB_PATH=/tmp/preflight.db -e CSP_MONITOR_LOG_PATH=/tmp/preflight.log \
     -e CSP_MONITOR_SECRET_KEY=preflight-only -e CSP_MONITOR_RELEASE_DIR=/tmp/releases \
     "$IMAGE" python /app/_preflight.py; then
  echo "STOP: a page failed to render (error above). The live dashboard was NOT changed. Staged copy kept in $STAGE"
  exit 1
fi
rm -f "$STAGE/_preflight.py"

echo "== backing up the live files"
B=~/backup-ui-$(date +%Y%m%d-%H%M%S)
mkdir -p "$B/templates" "$B/static"
cp "$APP_DIR"/app.py "$APP_DIR"/routes.py "$B"/
cp "$APP_DIR"/templates/base.html "$APP_DIR"/templates/fleet.html "$APP_DIR"/templates/login.html "$APP_DIR"/templates/csp_detail.html "$B/templates"/
cp "$APP_DIR"/static/app.js "$B/static"/
echo "   backup in $B"

echo "== switching the live source to the tested files"
cp "$STAGE"/app.py "$STAGE"/routes.py "$APP_DIR"/
cp "$STAGE"/templates/base.html "$STAGE"/templates/fleet.html "$STAGE"/templates/login.html "$STAGE"/templates/csp_detail.html "$APP_DIR"/templates/
cp "$STAGE"/static/ui.css "$STAGE"/static/app.js "$APP_DIR"/static/
mkdir -p "$APP_DIR"/static/img
rm -rf "$STAGE"

echo "== rebuilding and restarting $CONTAINER"
cd "$COMPOSE_DIR" && sudo docker compose up -d --build
for i in $(seq 1 20); do
  code=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$PORT/login || true)
  [ "$code" = "200" ] && break; sleep 2
done
css=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$PORT/static/ui.css || true)
echo "   /login -> $code   /static/ui.css -> $css"
if [ "$code" = "200" ] && [ "$css" = "200" ]; then
  echo "DONE: the new dashboard is live. Open it in your browser and press Ctrl+F5 once."
else
  echo "WARNING: the dashboard did not answer as expected. Undo with:  bash ~/ui-redesign/deploy_ui_redesign.sh --undo  (or paste the output to Claude)"
fi
