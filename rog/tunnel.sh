#!/usr/bin/env bash
# Put the guest page on the internet through a Cloudflare tunnel run on the ROG. The admin page stays on Tailscale.
#
# Once, beforehand, on the ROG (the files it writes are secrets and stay there, in ~/.cloudflared):
#   cloudflared tunnel login && cloudflared tunnel create pianosheet
#   cloudflared tunnel route dns pianosheet pianosheet.bajun.dev
#
#   ./rog/tunnel.sh            start, or start again with changed settings
#   ./rog/tunnel.sh --stop     take the public page offline
set -euo pipefail

HOST="${ROG_HOST:-rog-ai}"
NAME="${TUNNEL_HOSTNAME:-pianosheet.bajun.dev}"
TUNNEL="${TUNNEL_NAME:-pianosheet}"
PORT="${GUEST_PORT:-8101}"
IMAGE="cloudflare/cloudflared:${CLOUDFLARED_VERSION:-2026.11.2}"
CONTAINER=pianosheet-tunnel

if [[ "${1:-}" == "--stop" ]]; then
  ssh "$HOST" "docker rm -f $CONTAINER"
  exit
fi

ssh "$HOST" bash -s -- "$NAME" "$TUNNEL" "$PORT" "$IMAGE" "$CONTAINER" <<'REMOTE'
set -euo pipefail
name=$1 tunnel=$2 port=$3 image=$4 container=$5
shopt -s nullglob
creds=("$HOME"/.cloudflared/*-*-*-*-*.json)
[[ ${#creds[@]} == 1 ]] || { echo "Expected one tunnel credentials file in ~/.cloudflared, found ${#creds[@]}." >&2; exit 1; }
dir="$HOME/pianosheet-tunnel"
mkdir -p "$dir"
cat > "$dir/config.yml" <<YML
tunnel: $(basename "${creds[0]}" .json)
credentials-file: /tunnel/credentials.json
ingress:
  - hostname: $name
    service: http://127.0.0.1:$port
  - service: http_status:404
YML
docker rm -f "$container" >/dev/null 2>&1 || true
# Host network: the app listens on the host, and ufw drops what comes from Docker's own networks.
# Only this tunnel's credentials are mounted, not the account's certificate.
docker run -d --name "$container" --restart unless-stopped --network host --user "$(id -u)" \
  --read-only --cap-drop ALL --security-opt no-new-privileges --memory 256m \
  -v "$dir/config.yml:/tunnel/config.yml:ro" -v "${creds[0]}:/tunnel/credentials.json:ro" \
  "$image" tunnel --no-autoupdate --metrics 127.0.0.1:20241 --config /tunnel/config.yml run "$tunnel" >/dev/null
for _ in $(seq 1 30); do
  curl -fsS -m 3 http://127.0.0.1:20241/ready >/dev/null 2>&1 && { echo "Tunnel connected: https://$name"; exit 0; }
  sleep 1
done
docker logs --tail 20 "$container"
echo "The tunnel did not connect." >&2
exit 1
REMOTE
