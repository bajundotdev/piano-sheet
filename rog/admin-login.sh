#!/usr/bin/env bash
# Make (or replace) the admin's login for https://pianosheet.bajun.dev/admin. Replacing it signs everyone out.
# The password is made here and kept in a file only you can read; the ROG gets a hash of it and nothing else.
#
#   ./rog/admin-login.sh [name]    default name: admin
#   ./rog/admin-login.sh --off     no login: the admin only on Tailscale again
set -euo pipefail
HOST="${ROG_HOST:-rog-ai}"
FILE="${ADMIN_LOGIN_FILE:-$HOME/.config/piano-sheet/admin-login.txt}"
if [[ "${1:-}" == "--off" ]]; then
  exec ssh "$HOST" docker exec sheet-piano python -m app.login off
fi
NAME="${1:-admin}"
[[ "$NAME" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "The name: letters, digits, . _ - only." >&2; exit 2; }
PASSWORD="$(python3 -c 'import secrets; a="abcdefghjkmnpqrstuvwxyz23456789"; print("-".join("".join(secrets.choice(a) for _ in range(5)) for _ in range(5)))')"
printf '%s\n' "$PASSWORD" | ssh "$HOST" docker exec -i sheet-piano python -m app.login set "$NAME"
umask 077
mkdir -p "$(dirname "$FILE")"
rm -f "$FILE"
printf 'https://pianosheet.bajun.dev/admin\nName:     %s\nPassword: %s\n' "$NAME" "$PASSWORD" > "$FILE"
echo "Your name and password are in $FILE"
