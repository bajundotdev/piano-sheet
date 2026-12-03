"""
Who may do what. Whoever comes in by the admin port, which is published on this computer only, is the admin, and so is
who signed in (app/login.py); everyone else is a guest, who looks, listens and plays. A guest is refused whatever isn't listed
here, so a new route is closed to guests until it is put on the list.
"""

import asyncio
import contextlib
import json
import re
from collections.abc import Callable
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import login

ADMIN, GUEST = "admin", "guest"
_ID = r"(?P<id>[0-9a-f]{32})"
# What a guest may ask for. Routes of one score also need that score not to be hidden.
_GUEST = [
    (method, re.compile(pattern))
    for method, pattern in (
        ("GET", r"/api/(session|health|samples|scores)"),
        ("POST", r"/api/samples/[^/]+"),  # opens the one shared copy of a sample
        ("GET", rf"/api/scores/{_ID}"),
        ("GET", rf"/api/scores/{_ID}/(render|info|thumb\.svg|audio\.wav|stems\.wav)"),
        ("GET", r"/api/note/\d{1,3}\.wav"),
    )
]
# Seconds of work each, so guests do only a few of them at a time
_HEAVY = re.compile(rf"/api/scores/{_ID}/(render|info|thumb\.svg|audio\.wav|stems\.wav)")
_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"x-frame-options", b"DENY"),
    (b"permissions-policy", b"microphone=(self), camera=(self), geolocation=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
)


_SIGNING = ("/admin", "/admin/login", "/admin/logout")


def cookie(scope: Scope) -> str | None:
    """The token of who signed in, as far as it can be read."""
    jar: SimpleCookie = SimpleCookie()
    for name, value in scope["headers"]:
        if name.lower() == b"cookie":
            with contextlib.suppress(CookieError):
                jar.load(value.decode("latin-1"))
    return jar[login.COOKIE].value if login.COOKIE in jar else None


def _same_site(headers: dict[str, str]) -> bool:
    origin, host = urlsplit(headers.get("origin", "")), headers.get("host", "").lower()
    return bool(host) and origin.scheme == "https" and origin.netloc.lower() == host


def _hostname(host: str) -> str:
    try:
        return (urlsplit(f"//{host}").hostname or "").lower()
    except ValueError:
        return ""


class AccessMiddleware:
    """Sets scope["role"] and refuses what that role may not do."""

    def __init__(
        self,
        app: ASGIApp,
        admin_port: int,
        admin_hosts: frozenset[str],
        shared: Callable[[str], bool],
        page_policy: str = "",
        jobs: int = 2,
        waiting: int = 24,
        patience_s: float = 120,
    ) -> None:
        self.app = app
        self.admin_port = admin_port
        self.admin_hosts = admin_hosts
        self.shared = shared
        self.page_policy = page_policy.encode()
        self.jobs = jobs
        self.waiting_max = waiting
        self.patience_s = patience_s
        self._gate: tuple[asyncio.AbstractEventLoop, asyncio.Semaphore] | None = None
        self._waiting = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return
        server = scope.get("server")
        # The port it came in by, which a client can't make up as it can a header
        own_port = bool(server and server[1] == self.admin_port)
        signed_in = not own_port and login.signed_in(cookie(scope))
        role = ADMIN if own_port or signed_in else GUEST
        scope["role"], scope["signed_in"] = role, signed_in

        async def send_safely(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.get("headers", [])
                if scope["path"].startswith("/api/scores/"):
                    # A proxy on the way (Cloudflare keeps .svg) must not go on showing a score hidden since
                    kept = next((v for k, v in headers if k.lower() == b"cache-control"), b"no-cache")
                    if kept == b"no-cache":
                        headers = [(k, v) for k, v in headers if k.lower() != b"cache-control"]
                        headers.append((b"cache-control", b"private, no-cache"))
                there = {k.lower() for k, _ in headers}
                extra = [h for h in _HEADERS if h[0] not in there]
                if self.page_policy and b"content-security-policy" not in there:
                    extra.append((b"content-security-policy", self.page_policy))
                message = {**message, "headers": [*headers, *extra]}
            await send(message)

        problem = self._refusal(scope, role)
        if problem is not None:
            await _answer(send_safely, *problem)
        elif role == GUEST and _HEAVY.fullmatch(scope["path"]):
            await self._in_turn(scope, receive, send_safely)
        else:
            await self.app(scope, receive, send_safely)

    def _refusal(self, scope: Scope, role: str) -> tuple[int, str] | None:
        method, path = scope["method"], scope["path"]
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if scope.get("signed_in") or (path in _SIGNING and role == GUEST):
            # The browser sends the cookie along whoever asks it to, so whose page asks is looked at
            if method not in ("GET", "HEAD") and not _same_site(headers):
                return 403, "Changes are only made from the app's own page."
            return None
        if role == ADMIN:
            # Another site in the same browser could reach this port: it comes under its own name, or says where from
            if _hostname(headers.get("host", "")) not in self.admin_hosts:
                return 421, "This name isn't known here. Add it to ADMIN_HOSTS."
            origin = headers.get("origin")
            if method not in ("GET", "HEAD", "OPTIONS") and origin is not None:
                if _hostname(urlsplit(origin).netloc if "://" in origin else "") not in self.admin_hosts:
                    return 403, "Changes are only made from the app's own page."
            return None
        if not path.startswith("/api/") and path != "/api":
            return None if method in ("GET", "HEAD") else (405, "Method Not Allowed")
        rule = next((m for wanted, p in _GUEST if wanted == method and (m := p.fullmatch(path))), None)
        if rule is None or (path.endswith("/audio.wav") and "download" in parse_qs(scope["query_string"].decode("latin-1"))):
            return 403, "Only the admin can do this."
        score = rule.groupdict().get("id")
        if score and not self.shared(score):
            return 404, "Unknown score"
        return None

    async def _in_turn(self, scope: Scope, receive: Receive, send: Send) -> None:
        loop = asyncio.get_running_loop()
        if self._gate is None or self._gate[0] is not loop:
            self._gate = (loop, asyncio.Semaphore(self.jobs))
            self._waiting = 0
        gate = self._gate[1]
        if self._waiting >= self.waiting_max:
            await _answer(send, 503, "Many people are here at the moment. Try again shortly.")
            return
        self._waiting += 1
        try:
            async with asyncio.timeout(self.patience_s):
                await gate.acquire()
        except TimeoutError:
            await _answer(send, 503, "Many people are here at the moment. Try again shortly.")
            return
        finally:
            self._waiting -= 1
        held = True

        def give_back() -> None:
            nonlocal held
            if held:
                held = False
                gate.release()

        async def send_and_go(message: Message) -> None:
            if message["type"] == "http.response.start":
                give_back()  # the work is done; a slow download needn't keep others waiting
            await send(message)

        try:
            await self.app(scope, receive, send_and_go)
        finally:
            give_back()


async def _answer(send: Send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store")]
    if status == 503:
        headers.append((b"retry-after", b"10"))
    with contextlib.suppress(OSError):  # whoever waited may have left
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def page_policy(index_html: str) -> str:
    """The Content-Security-Policy of the page; its one inline script is allowed by its hash."""
    import base64
    import hashlib

    inline = re.findall(r"<script>(.*?)</script>", index_html, re.S)
    hashes = [f"'sha256-{base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()}'" for s in inline]
    return "; ".join(
        (
            "default-src 'self'",
            " ".join(("script-src 'self'", *hashes)),
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
            "font-src 'self' data: https://fonts.gstatic.com",
            "img-src 'self' data: blob:",
            "media-src 'self' blob:",
            "worker-src 'self' blob:",
            "object-src 'none'",
            "base-uri 'none'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        )
    )
