#!/usr/bin/env bash
# Deploy the English / हिंदी switch (CSP page diagnosis panels, Fleet page, sidebar) to the live csp-heartbeat-v2
# container - SAFELY.
#   1. stages a copy of the live source with the new files + small code patches applied
#   2. renders every admin page from that copy inside a throwaway container (temp database, real image),
#      in English AND in Hindi
#   3. only if every page renders: backs up, copies the files into the live source, rebuilds, checks
# If anything fails before step 3 the live dashboard is never touched. No database change, no agent change.
# Usage (on the server, as kapil):  bash ~/hindi/deploy_hindi.sh        undo:  bash ~/hindi/deploy_hindi.sh --undo
set -euo pipefail
NEW=~/hindi
COMPOSE_DIR=~/csp-heartbeat-v2
IMAGE=csp-heartbeat-v2-app
CONTAINER=csp-heartbeat-v2
PORT=8215

APP_DIR=$(dirname "$(find "$COMPOSE_DIR" -maxdepth 4 -name registry.py -not -path '*/tests/*' | head -1)")
[ -f "$APP_DIR/app.py" ] || { echo "STOP: could not find the dashboard source under $COMPOSE_DIR"; exit 1; }

if [ "${1:-}" = "--undo" ]; then
  B=$(ls -d ~/backup-hindi-* 2>/dev/null | tail -1)
  [ -n "$B" ] || { echo "STOP: no ~/backup-hindi-* folder found"; exit 1; }
  echo "== restoring $B into $APP_DIR"
  cp "$B"/app.py "$B"/routes.py "$APP_DIR"/ && cp "$B"/templates/* "$APP_DIR"/templates/ && cp "$B"/static/ui.css "$APP_DIR"/static/
  rm -f "$APP_DIR"/hindi.py
  cd "$COMPOSE_DIR" && sudo docker compose up -d --build
  echo "UNDONE: the previous dashboard is back."
  exit 0
fi
for f in hindi.py deploy_hindi_patch.py deploy_hindi_macro_orig.html deploy_hindi_macro_new.html; do
  [ -f "$NEW/$f" ] || { echo "STOP: $NEW/$f is missing - copy the files first (step 1)"; exit 1; }
done
echo "== live source: $APP_DIR"

STAGE=$(mktemp -d ~/hindi-stage-XXXX)
cp -a "$APP_DIR"/. "$STAGE"/

echo "== adding Hindi into the staged copy of the live files (their other changes are kept)"
python3 "$NEW"/deploy_hindi_patch.py "$STAGE" "$NEW" || { echo "The live dashboard was NOT changed."; sudo rm -rf "$STAGE"; exit 1; }

echo "== rendering every page from the staged copy in a throwaway container (English and Hindi)"
cat > "$STAGE/_preflight.py" <<'PYEOF'
import sys
from datetime import datetime, timezone
import app as A, db
now = datetime.now(timezone.utc).isoformat(timespec="seconds")
with db.get_connection() as conn:
    conn.execute("INSERT OR IGNORE INTO csps (csp_id, name, printer_configured, printer_present, printer_ok, schema_version,"
                 " first_seen, last_seen) VALUES ('PREFLIGHT-1','Preflight CSP',1,1,0,4,?,?)", (now, now))
    conn.commit()
bad = []
r = A.app.test_client().get("/login"); print("  /login", r.status_code)
if r.status_code >= 500: bad.append("/login")
paths = ["/", "/?problems_only=1", "/?status=ONLINE&refresh=30", "/csp/PREFLIGHT-1"]
for rule in A.app.url_map.iter_rules():
    if rule.endpoint.startswith("ui.") and "GET" in rule.methods and not rule.arguments and rule.endpoint not in ("ui.logout",):
        paths.append(rule.rule)
for lang in ("en", "hi"):
    c = A.app.test_client()
    with c.session_transaction() as s:
        s["admin_in"] = True; s["admin_login"] = "admin"
    c.get("/lang/%s?next=/" % lang)
    for p in sorted(set(paths)):
        r = c.get(p)
        print("  [%s] %-40s %s" % (lang, p, r.status_code))
        if r.status_code >= 500:
            bad.append("[%s] %s" % (lang, p))
    page = c.get("/").get_data(as_text=True)
    want = "सभी CSP का हाल" if lang == "hi" else "Fleet Overview"
    if want not in page:
        bad.append("[%s] Fleet page is not in the chosen language" % lang)
print("PREFLIGHT FAILED: " + ", ".join(bad) if bad else "PREFLIGHT OK")
sys.exit(1 if bad else 0)
PYEOF
if ! sudo docker run --rm -v "$STAGE":/app -w /app \
     -e CSP_MONITOR_DB_PATH=/tmp/preflight.db -e CSP_MONITOR_LOG_PATH=/tmp/preflight.log \
     -e CSP_MONITOR_SECRET_KEY=preflight-only -e CSP_MONITOR_RELEASE_DIR=/tmp/releases -e PYTHONDONTWRITEBYTECODE=1 \
     "$IMAGE" python /app/_preflight.py; then
  echo "STOP: a page failed to render (error above). The live dashboard was NOT changed. Staged copy kept in $STAGE"
  exit 1
fi
rm -f "$STAGE/_preflight.py"

echo "== backing up the live files"
B=~/backup-hindi-$(date +%Y%m%d-%H%M%S)
mkdir -p "$B/templates" "$B/static"
cp "$APP_DIR"/app.py "$APP_DIR"/routes.py "$B"/
cp "$APP_DIR"/templates/base.html "$APP_DIR"/templates/fleet.html "$APP_DIR"/templates/csp_detail.html "$B/templates"/
cp "$APP_DIR"/static/ui.css "$B/static"/
echo "   backup in $B"

echo "== switching the live source to the tested files"
cp "$STAGE"/app.py "$STAGE"/routes.py "$STAGE"/hindi.py "$APP_DIR"/
cp "$STAGE"/templates/base.html "$STAGE"/templates/fleet.html "$STAGE"/templates/csp_detail.html "$APP_DIR"/templates/
cp "$STAGE"/static/ui.css "$APP_DIR"/static/
rm -rf "$STAGE" 2>/dev/null || sudo rm -rf "$STAGE"     # the test container may leave root-owned files behind

echo "== rebuilding and restarting $CONTAINER"
cd "$COMPOSE_DIR" && sudo docker compose up -d --build
for i in $(seq 1 20); do
  code=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$PORT/login || true)
  [ "$code" = "200" ] && break; sleep 2
done
lang=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$PORT/lang/hi || true)
echo "   /login -> $code   /lang/hi -> $lang (302 = the Hindi switch is live)"
if [ "$code" = "200" ] && [ "$lang" = "302" ]; then
  echo "DONE: Hindi is live. Open the dashboard, press Ctrl+F5 once, and click हिंदी at the top right."
else
  echo "WARNING: the dashboard did not answer as expected. Undo with:  bash ~/hindi/deploy_hindi.sh --undo  (or paste the output to Claude)"
fi
