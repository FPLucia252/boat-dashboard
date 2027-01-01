#!/usr/bin/env bash
# deploy-weather.sh - deploy ONLY the Weather tab files (PassageBot-owned) to the Pi.
#   static/weather.js   static/weather.css   weather_ext.py
# Run on the box from boat-dashboard-app:
#   ./deploy-weather.sh              deploy the three files
#   ./deploy-weather.sh --dry-run    show md5 box vs Pi for the three files, change nothing
#   ./deploy-weather.sh --rollback   put the Pi copies back to how they were before the last deploy
# Never copies index.html, server.py or any other file, and restarts only boat-dashboard-app.service.
set -uo pipefail

BOX_DIR="$(cd "$(dirname "$0")" && pwd)"
PI="${BOAT_SSH_TARGET:-pi@boat-pi}"
PI_DIR="${BOAT_SSH_DIR:-boat-dashboard-app}"                       # relative to the Pi home
FILES=(static/weather.js static/weather.css weather_ext.py)
SSH_EXTRA=()
if [ -n "${BOAT_SSH_PROXY_COMMAND:-}" ]; then
  SSH_EXTRA=(-o "ProxyCommand=${BOAT_SSH_PROXY_COMMAND}")
fi
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=25 ${SSH_EXTRA[@]+"${SSH_EXTRA[@]}"} "$PI")
SCP=(scp -q -o BatchMode=yes -o ConnectTimeout=25 ${SSH_EXTRA[@]+"${SSH_EXTRA[@]}"})
# The box reaches the Pi app through the local SSH tunnel on 18088 when it is up, otherwise by
# running curl on the Pi itself over SSH (the Pi's Tailscale IP is not reachable directly from the box).
TUNNEL_URL="http://127.0.0.1:18088"
PI_URL="http://127.0.0.1:8088"
STATE_DIR="$BOX_DIR/.deploy-weather"
mkdir -p "$STATE_DIR"

pi() {  # run a command on the Pi, retry up to 3 times on connection failure (ssh exit 255)
  local n out rc
  for n in 1 2 3; do
    out="$("${SSH[@]}" "$@")"; rc=$?
    if [ $rc -ne 255 ]; then printf '%s' "$out"; return $rc; fi
    sleep 3
  done
  printf '%s' "$out"; return 255
}
push() { local n; for n in 1 2 3; do "${SCP[@]}" "$1" "$PI:$2" && return 0; sleep 3; done; return 1; }

md5_local() { md5sum "$BOX_DIR/$1" | cut -d' ' -f1; }
md5_pi() { pi "cd ~/$PI_DIR && if [ -f '$1' ]; then md5sum '$1' | cut -d' ' -f1; else echo missing; fi"; }

show_md5() {
  local f
  for f in "${FILES[@]}"; do printf '  %-20s box %s  Pi %s\n' "$f" "$(md5_local "$f")" "$(md5_pi "$f")"; done
}

hcode() {  # HTTP status of a path on the app
  if [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$TUNNEL_URL/healthz" 2>/dev/null)" = "200" ]; then
    curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$TUNNEL_URL$1" || true
  else
    pi "curl -s -o /dev/null -w '%{http_code}' --max-time 10 '$PI_URL$1'" || true
  fi
}
hbody() {  # body of a path on the app
  if [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$TUNNEL_URL/healthz" 2>/dev/null)" = "200" ]; then
    curl -s --max-time 15 "$TUNNEL_URL$1" || true
  else
    pi "curl -s --max-time 15 '$PI_URL$1'" || true
  fi
}

health_ok() {
  local i code="" f
  for i in 1 2 3 4 5 6 7 8; do
    code="$(hcode /healthz)"
    [ "$code" = "200" ] && break
    sleep 2
  done
  [ "$code" = "200" ] || { echo "  /healthz -> HTTP $code"; return 1; }
  echo "  /healthz -> 200"
  local svc; svc="$(pi 'systemctl --user is-active boat-dashboard-app.service')"
  [ "$svc" = "active" ] || { echo "  boat-dashboard-app.service is $svc"; return 1; }
  echo "  boat-dashboard-app.service active"
  for f in weather.js weather.css; do
    code="$(hcode /$f)"
    [ "$code" = "200" ] || { echo "  /$f -> HTTP $code"; return 1; }
    echo "  /$f -> 200"
  done
  local body
  body="$(hbody /api/weather)"
  if ! printf '%s' "$body" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("ok") is True else 1)'; then
    echo "  /api/weather not ok: $(printf '%s' "$body" | head -c 200)"; return 1
  fi
  echo "  /api/weather -> ok ($(printf '%s' "$body" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("feed available, issued " + str(d.get("issued_et")) if d.get("available") else "no feed file on the Pi (not an error)")'))"
  hbody /weather.js | grep -q 'BoatWeather' || { echo "  /weather.js does not define BoatWeather"; return 1; }
  return 0
}

restart_app() { pi 'systemctl --user restart boat-dashboard-app.service' >/dev/null; }

restore_from() {  # $1 = stamp; restores files that existed then, removes ones that did not
  local stamp="$1" f tag
  for f in "${FILES[@]}"; do
    tag="${f//\//_}"
    if pi "test -f ~/$PI_DIR/'$f'.bak-weatherdeploy-$stamp"; then
      pi "cp -p ~/$PI_DIR/'$f'.bak-weatherdeploy-$stamp ~/$PI_DIR/'$f'" && echo "  restored $f" || echo "  RESTORE FAILED $f"
    elif pi "test -f ~/$PI_DIR/.weatherdeploy-$stamp.none-$tag"; then
      pi "rm -f ~/$PI_DIR/'$f'" && echo "  removed $f (it did not exist before that deploy)"
    else
      echo "  no backup of $f for $stamp"
    fi
  done
  restart_app; sleep 3
  echo "  boat-dashboard-app.service: $(pi 'systemctl --user is-active boat-dashboard-app.service')"
}

MODE="${1:-deploy}"

case "$MODE" in
  --dry-run)
    echo "Dry run: nothing is copied. Files this script deploys:"; show_md5; exit 0 ;;
  --rollback)
    stamp="$(cat "$STATE_DIR/last-deploy-stamp" 2>/dev/null || true)"
    [ -n "$stamp" ] || { echo "No deploy stamp recorded in $STATE_DIR; nothing to roll back."; exit 1; }
    echo "Rolling back the Pi Weather files to before deploy $stamp"
    restore_from "$stamp"
    echo "After rollback:"; show_md5
    echo "Note: --rollback changes only the Pi. Copy the Pi versions back to the box if you want them to match."
    health_ok && echo "Rollback OK" || { echo "Rollback done, but health checks failed"; exit 1; }
    exit 0 ;;
  deploy) ;;
  *) echo "usage: $0 [--dry-run|--rollback]"; exit 2 ;;
esac

for f in "${FILES[@]}"; do [ -f "$BOX_DIR/$f" ] || { echo "missing on box: $f"; exit 1; }; done

echo "1. Syntax checks on the box"
python3 -m py_compile "$BOX_DIR/weather_ext.py" || { echo "weather_ext.py does not compile; nothing deployed"; exit 1; }
if command -v node >/dev/null; then node --check "$BOX_DIR/static/weather.js" || { echo "weather.js has a syntax error; nothing deployed"; exit 1; }; fi
echo "   ok"

STAMP="$(date +%Y%m%d-%H%M%S)"
echo "2. Backing up the Pi copies (suffix .bak-weatherdeploy-$STAMP)"
for f in "${FILES[@]}"; do
  tag="${f//\//_}"
  if pi "test -f ~/$PI_DIR/'$f'"; then
    pi "cp -p ~/$PI_DIR/'$f' ~/$PI_DIR/'$f'.bak-weatherdeploy-$STAMP" || { echo "backup failed for $f; nothing deployed"; exit 1; }
  else
    pi "touch ~/$PI_DIR/.weatherdeploy-$STAMP.none-$tag" || { echo "backup marker failed; nothing deployed"; exit 1; }
  fi
done
echo "$STAMP" > "$STATE_DIR/last-deploy-stamp"

fail() {
  echo "FAILED: $1"
  echo "Restoring the Pi copies from before this deploy"
  restore_from "$STAMP"
  health_ok && echo "Restored; app healthy again." || echo "Restored, but health checks still fail; check the app."
  exit 1
}

echo "3. Copying the three Weather files"
for f in "${FILES[@]}"; do push "$BOX_DIR/$f" "~/$PI_DIR/$f" || fail "copy of $f failed"; done

echo "4. py_compile weather_ext.py on the Pi (before restart)"
pi "cd ~/$PI_DIR && python3 -c \"import py_compile; py_compile.compile('weather_ext.py', cfile='/tmp/weather_ext_check.pyc', doraise=True)\" && rm -f /tmp/weather_ext_check.pyc" \
  || fail "weather_ext.py does not compile on the Pi"

echo "5. md5 check box vs Pi"
bad=0
for f in "${FILES[@]}"; do
  a="$(md5_local "$f")"; b="$(md5_pi "$f")"
  if [ "$a" = "$b" ]; then echo "   $f $a match"; else echo "   $f box $a Pi $b MISMATCH"; bad=1; fi
done
[ $bad -eq 0 ] || fail "md5 mismatch"

echo "6. Restarting boat-dashboard-app.service"
restart_app || fail "restart failed"
sleep 3

echo "7. Health checks"
health_ok || fail "health check failed"
echo "Deploy $STAMP OK"
