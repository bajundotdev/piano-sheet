"""
The admin's login for where the admin port can't be reached: over https on the guest port, with a name and a password.
There is none until one is set:

    python -m app.login set <name>      reads the password from standard input, and signs everyone out
    python -m app.login off

Only a hash of the password and of each signed-in browser's token is kept.
"""

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import config

COOKIE = "__Host-piano-admin"  # the prefix makes browsers insist on https, this host only
SESSION_S = 7 * 24 * 3600
TRIES, TRIES_S = 5, 15 * 60.0
MIN_PASSWORD = 14
_MAX_SESSIONS, _MAX_CALLERS = 20, 2000
_N, _R, _P = 2**15, 8, 1

_lock = threading.Lock()
_hashing = threading.BoundedSemaphore(1)  # a hash takes 32 MB and a while
_failures: dict[str, list[float]] = {}


class Busy(Exception):
    """Too many tries."""


def _login_file() -> Path:
    return config.DATA_DIR / "admin_login.json"


def _sessions_file() -> Path:
    return config.DATA_DIR / "admin_sessions.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return kept if isinstance(kept, dict) else {}


def _write(path: Path, value: dict[str, Any]) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump(value, f)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=64 * 1024 * 1024, dklen=32)


def available() -> bool:
    return bool(_read(_login_file()).get("hash"))


def set_login(name: str, password: str) -> None:
    if not name.strip() or len(password) < MIN_PASSWORD:
        raise ValueError(f"A name, and a password of at least {MIN_PASSWORD} characters.")
    salt = secrets.token_bytes(16)
    _write(_login_file(), {"name": name.strip(), "salt": salt.hex(), "hash": _scrypt(password, salt).hex()})
    _sessions_file().unlink(missing_ok=True)


def remove_login() -> None:
    _login_file().unlink(missing_ok=True)
    _sessions_file().unlink(missing_ok=True)


def caller(peer: str, forwarded: str | None) -> str:
    """Who is trying. Only a proxy on this computer, as the tunnel is, is believed about where it passes on from."""
    try:
        who = ipaddress.ip_address(peer)
        if who.is_loopback and forwarded:
            who = ipaddress.ip_address(forwarded.strip())
    except ValueError:
        return peer
    return str(ipaddress.ip_network((who, 64), strict=False)) if who.version == 6 else str(who)


def sign_in(name: str, password: str, who: str) -> str | None:
    """A token for the browser, or None when the name or the password is wrong."""
    kept = _read(_login_file())
    if not kept.get("hash"):
        return None
    now = time.monotonic()
    with _lock:
        for key in [k for k, times in _failures.items() if now - times[-1] > TRIES_S]:
            del _failures[key]
        recent = [t for t in _failures.get(who, []) if now - t <= TRIES_S]
        if len(recent) >= TRIES or (who not in _failures and len(_failures) >= _MAX_CALLERS):
            raise Busy
        _failures[who] = [*recent, now]  # counted before it is known, so that tries at once count too
    if not _hashing.acquire(timeout=5):
        raise Busy
    try:
        right = hmac.compare_digest(_scrypt(password, bytes.fromhex(kept["salt"])), bytes.fromhex(kept["hash"]))
    finally:
        _hashing.release()
    # Both are always looked at, so that the time taken doesn't tell which was wrong
    if not (hmac.compare_digest(name.strip().encode(), kept["name"].encode()) & right):
        return None
    token = secrets.token_urlsafe(32)
    with _lock:
        _failures.pop(who, None)
        sessions = {k: v for k, v in _read(_sessions_file()).items() if v > time.time()}
        newest = sorted(sessions.items(), key=lambda kv: kv[1])[-(_MAX_SESSIONS - 1) :]
        _write(_sessions_file(), dict(newest) | {_digest(token): time.time() + SESSION_S})
    return token


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def signed_in(token: str | None) -> bool:
    if not token or not available():
        return False
    return _read(_sessions_file()).get(_digest(token), 0) > time.time()


def sign_out(token: str | None) -> None:
    if not token:
        return
    with _lock:
        sessions = _read(_sessions_file())
        if sessions.pop(_digest(token), None) is not None:
            _write(_sessions_file(), sessions)


def page(problem: str = "") -> str:
    note = f'<p role="alert">{problem}</p>' if problem else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Sign in · Piano Sheet</title>
<style>
:root {{ color-scheme: light dark; --bg: #f7f6fb; --panel: #fff; --ink: #1d1b29; --line: #d9d5e6; --accent: #6b4fd0; --on: #fff; --bad: #b3261e; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #16141f; --panel: #201d2b; --ink: #efedf7; --line: #3a364a; --accent: #a98bf5; --on: #16141f; --bad: #ff8a80; }} }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; min-height: 100dvh; display: grid; place-items: center; padding: 16px; background: var(--bg); color: var(--ink); font: 16px/1.5 system-ui, sans-serif; }}
main {{ width: min(100%, 22rem); }}
h1 {{ margin: 0 0 1.25rem; font-size: 1.5rem; }}
label {{ display: block; margin-bottom: 1rem; }}
input {{ display: block; width: 100%; margin-top: .25rem; padding: .65rem .75rem; border: 1px solid var(--line); border-radius: 8px; background: var(--panel); color: inherit; font: inherit; }}
button {{ width: 100%; padding: .7rem; border: 0; border-radius: 8px; background: var(--accent); color: var(--on); font: inherit; font-weight: 600; cursor: pointer; }}
:focus-visible {{ outline: 2px solid var(--accent); outline-offset: 2px; }}
[role=alert] {{ color: var(--bad); }}
a {{ color: inherit; }}
</style></head>
<body><main><h1>Sign in to Piano Sheet</h1>{note}
<form method="post" action="/admin/login">
<label>Name<input name="name" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="100" required autofocus></label>
<label>Password<input name="password" type="password" autocomplete="current-password" maxlength="200" required></label>
<button>Sign in</button></form>
<p><a href="/">Go on as a guest</a></p></main></body></html>"""


def main(args: list[str]) -> int:
    if args[:1] == ["set"] and len(args) == 2:
        try:
            set_login(args[1], sys.stdin.readline().rstrip("\r\n"))
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        print("The login is set; everyone is signed out.")
    elif args == ["off"]:
        remove_login()
        print("There is no login now.")
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
