#!/bin/bash
# Keep the public navigator link (Cloudflare tunnel job com.standup-os.nav-tunnel) alive on a laptop
# that moves between networks, sleeps, and loses phone-hotspot cover. Runs every 15s from launchd.
# The tunnel's own health port (/ready = connected to Cloudflare) is the source of truth; the public
# URL is only a cross-check, because a probe from this Mac over a hotspot can fail while the tunnel is fine.
#   - No internet / no route to Cloudflare: wait, remember the outage (restarting cannot help).
#   - Internet up and tunnel not ready: restart at once if we just came back from offline or woke from
#     sleep, otherwise after 2 runs. One restart per 45s; after 5 in a row, one per 2 min and a notification.
#   - Tunnel ready but public URL says 502/530/1033 twice: restart tunnel (stale registration).
#   - Local navigator not answering 3 runs: restart it.
HOST=${NAV_PUBLIC_HOST:-cmd-m110rk.vera.baby}
LOCAL=${NAV_LOCAL_URL:-http://127.0.0.1:8095/}
READY=${NAV_TUNNEL_READY:-http://127.0.0.1:20241/ready}
TUNNEL_JOB="gui/$(id -u)/com.standup-os.nav-tunnel"
NAV_JOB="gui/$(id -u)/com.standup-os.navigator"
S=${NAV_WD_STATE:-/tmp/nav-tunnel-watchdog}
mkdir -p "$S"
now=$(date +%s)
get() { cat "$S/$1" 2>/dev/null || echo "${2:-0}"; }
put() { echo "$2" > "$S/$1"; }
log() { echo "$(date '+%F %T') $*"; }

last_run=$(get last_run "$now"); put last_run "$now"
gap=$((now - last_run))

lc=$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$LOCAL")
if [ "$lc" = "000" ]; then
  nf=$(( $(get nav_fails) + 1 )); put nav_fails "$nf"
  if [ "$nf" -ge 3 ]; then log "navigator down, restarting it"; launchctl kickstart -k "$NAV_JOB"; put nav_fails 0; fi
else put nav_fails 0; fi

online=0
if curl -s -m 4 -o /dev/null https://1.1.1.1/cdn-cgi/trace \
   && [ -n "$(dscacheutil -q host -a name region1.v2.argotunnel.com 2>/dev/null)" ] \
   && nc -z -G 4 region1.v2.argotunnel.com 7844 2>/dev/null; then online=1; fi

if [ "$online" = 0 ]; then
  [ "$(get offline_since)" = 0 ] && { put offline_since "$now"; log "offline, waiting"; }
  put bad_runs 0
  exit 0
fi

ready=$(curl -s -m 3 -o /dev/null -w '%{http_code}' "$READY")
pub=000
if [ "$ready" = 200 ]; then
  pub=$(curl -s -m 10 -o /dev/null -w '%{http_code}' "https://$HOST/")
  case "$pub" in 502|530|1033) bad=1 ;; *) bad=0 ;; esac   # 000 = our probe failed, not the tunnel
else bad=1; fi

if [ "$bad" = 0 ]; then
  off=$(get offline_since)
  [ "$off" != 0 ] && log "link healthy again after $(( (now - off) / 60 )) min offline"
  put offline_since 0; put bad_runs 0; put restarts 0; put notified 0
  exit 0
fi

bad_runs=$(( $(get bad_runs) + 1 )); put bad_runs "$bad_runs"
restarts=$(get restarts); since=$((now - $(get last_restart)))
wait_needed=45; [ "$restarts" -ge 5 ] && wait_needed=120
[ "$since" -lt "$wait_needed" ] && exit 0

came_back=0; [ "$(get offline_since)" != 0 ] && came_back=1
if [ "$came_back" = 1 ] || [ "$gap" -gt 60 ] || [ "$bad_runs" -ge 2 ]; then
  log "tunnel not healthy (ready=$ready public=$pub came_back=$came_back gap=${gap}s runs=$bad_runs), restarting"
  launchctl kickstart -k "$TUNNEL_JOB"
  put last_restart "$now"; put restarts $((restarts + 1)); put bad_runs 0; put offline_since 0
  if [ "$((restarts + 1))" -ge 5 ] && [ "$(get notified)" = 0 ]; then
    put notified 1
    terminal-notifier -title "Navigator link" -message "Tunnel will not reconnect after 5 restarts" 2>/dev/null
  fi
fi
