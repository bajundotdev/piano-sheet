#!/usr/bin/env bash
# Host the app itself on the ROG laptop, next to the AI worker (rog/deploy.sh), for now.
#
#   ./rog/host-app.sh          build here for the ROG, send it there and (re)start it
#   ./rog/host-app.sh --stop   take it down there; its scores are kept
#
# The ROG's firewall lets only the tailnet in, and the container shares the ROG's network so the firewall counts for it
# (ports Docker publishes go around it). The admin's page listens on the Tailscale address and the laptop itself only.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

HOST="${ROG_HOST:-rog-ai}"
ADMIN="${ROG_APP_ADMIN_PORT:-8100}"
GUEST="${ROG_APP_GUEST_PORT:-8101}"
NAME=sheet-piano
run() { ssh -o BatchMode=yes -o ConnectTimeout=10 "$HOST" "$@"; }

if [[ "${1:-}" == "--stop" ]]; then
  run "docker rm -f $NAME"
  exit 0
fi

IP="$(run tailscale ip -4 | head -1)"
run "docker ps -q -f name=^$NAME\$ | grep -q . || ! ss -ltn | grep -E ':($ADMIN|$GUEST) '" \
  || { echo "Port $ADMIN or $GUEST is taken on $HOST; set ROG_APP_ADMIN_PORT and ROG_APP_GUEST_PORT." >&2; exit 1; }

echo "==> Building for linux/amd64"
docker build --platform linux/amd64 --target runtime --build-arg WITH_OMR=0 -t sheet-piano:rog .
echo "==> Sending it to $HOST"
docker save sheet-piano:rog | gzip -1 | run 'gunzip | docker load'
run 'mkdir -p ~/sheet-piano-app/soundfonts'
rsync -a --partial soundfonts/SalamanderGrandPiano.sf2 "$HOST:sheet-piano-app/soundfonts/"

echo "==> Starting it"
run "docker rm -f $NAME >/dev/null 2>&1 || true
docker run -d --name $NAME --init --network host --restart unless-stopped \
  --read-only --tmpfs /tmp:size=1g --tmpfs /home/piano:uid=1000,gid=1000,size=64m \
  --cap-drop ALL --security-opt no-new-privileges:true --pids-limit 512 --memory 4g \
  --log-opt max-size=10m --log-opt max-file=3 \
  -e ADMIN_PORT=$ADMIN -e ADMIN_LISTEN=127.0.0.1,$IP -e ADMIN_HOSTS=localhost,127.0.0.1,$IP,rog-ai \
  -e GUEST_PORT=$GUEST -e GUEST_LISTEN=127.0.0.1,$IP -e GUEST_JOBS=2 \
  -e ROG_AI_URL=http://127.0.0.1:8090 -e ROG_AI_TOKEN='${ROG_AI_TOKEN:-}' \
  -v \$HOME/sheet-piano-app/soundfonts:/soundfonts:ro -v sheet-piano-scores:/data \
  sheet-piano:rog >/dev/null"

for _ in {1..30}; do
  if curl -fsS --max-time 3 "http://$IP:$GUEST/api/health" >/dev/null 2>&1; then
    echo "Admin:  http://$HOST:$ADMIN"
    echo "Guests: http://$HOST:$GUEST"
    exit 0
  fi
  sleep 2
done
echo "It didn't answer; see: ssh $HOST docker logs $NAME" >&2
exit 1
