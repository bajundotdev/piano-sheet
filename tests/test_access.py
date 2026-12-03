"""Guests look, listen and play; everything else is for the admin."""

import asyncio
import re

import pytest
from conftest import SATB
from fastapi.testclient import TestClient

from app import access, main

GUEST = "http://testserver:8080"


@pytest.fixture(scope="module")
def admin():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(scope="module")
def guest(admin):
    return TestClient(main.app, base_url=GUEST)


@pytest.fixture
def sid(admin):
    return admin.post("/api/scores/text", json={"text": SATB, "format": "abc", "name": "Chorale"}).json()["id"]


@pytest.fixture
def shared(admin, sid):
    assert admin.put(f"/api/scores/{sid}/shared", json={"shared": True}).json()["shared"] is True
    return sid


def test_who_is_who(admin, guest):
    assert admin.get("/api/session").json() == {"role": "admin"}
    r = guest.get("/api/session")
    assert r.json() == {"role": "guest"} and r.headers["cache-control"] == "no-store"


def test_what_belongs_to_a_score_isnt_kept_by_proxies(guest, shared):
    for part in ("", "/info", "/thumb.svg"):
        r = guest.get(f"/api/scores/{shared}{part}")
        assert r.status_code == 200 and r.headers["cache-control"] == "private, no-cache", part


def test_headers_dont_make_an_admin(guest):
    for name, value in (("Host", "testserver"), ("Host", "testserver:80"), ("X-Forwarded-Port", "80"), ("X-Forwarded-Host", "localhost:80"), ("Forwarded", "host=localhost:80")):
        assert guest.get("/api/session", headers={name: value}).json() == {"role": "guest"}


def test_a_guest_has_every_score_of_the_admin_but_the_hidden(admin, guest, sid):
    paths = ("", "/render", "/info", "/thumb.svg", "/audio.wav")
    assert {guest.get(f"/api/scores/{sid}{p}").status_code for p in paths[:4]} == {200}
    row = next(r for r in guest.get("/api/scores").json() if r["id"] == sid)
    assert set(row) <= {"id", "name", "format", "origin", "created", "status"}
    assert next(r for r in admin.get("/api/scores").json() if r["id"] == sid)["shared"] is True
    admin.put(f"/api/scores/{sid}/shared", json={"shared": False})
    assert all(r["id"] != sid for r in guest.get("/api/scores").json())
    assert {guest.get(f"/api/scores/{sid}{p}").status_code for p in paths} == {404}
    assert next(r for r in admin.get("/api/scores").json() if r["id"] == sid)["shared"] is False
    admin.put(f"/api/scores/{sid}/shared", json={"shared": True})
    assert guest.get(f"/api/scores/{sid}/render").status_code == 200


def test_a_scan_that_isnt_read_isnt_for_guests(admin, guest, sid):
    d = main.SCORES_DIR / sid
    main._write_meta(d, {**main._meta(d), "unread": True})
    assert guest.get(f"/api/scores/{sid}").status_code == 404
    assert all(r["id"] != sid for r in guest.get("/api/scores").json())
    assert admin.put(f"/api/scores/{sid}/shared", json={"shared": True}).status_code == 409


# All routes of the app as they are, so that a new one can't be open by mistake
ROUTES = sorted(
    (method, route.path)
    for route in main.app.routes
    if str(getattr(route, "path", "")).startswith("/api/")
    for method in route.methods - {"HEAD", "OPTIONS"}
)
OPEN = {
    ("GET", "/api/session"), ("GET", "/api/health"), ("GET", "/api/samples"), ("POST", "/api/samples/{file}"),
    ("GET", "/api/scores"), ("GET", "/api/scores/{score_id}"), ("GET", "/api/scores/{score_id}/render"),
    ("GET", "/api/scores/{score_id}/info"), ("GET", "/api/scores/{score_id}/thumb.svg"),
    ("GET", "/api/scores/{score_id}/audio.wav"), ("GET", "/api/scores/{score_id}/stems.wav"),
    ("GET", "/api/note/{pitch}.wav"),
}  # fmt: skip


def test_the_open_routes_are_there():
    assert OPEN <= set(ROUTES) and len(ROUTES) > 25


@pytest.mark.parametrize(("method", "path"), [r for r in ROUTES if r not in OPEN])
def test_everything_else_is_closed_even_for_a_shared_score(guest, shared, method, path):
    url = path.replace("{score_id}", shared).replace("{scan_id}", "0" * 32).replace("{direction}", "undo")
    url = re.sub(r"\{(index|page)\}", "0", url)
    assert "{" not in url
    r = guest.request(method, url)
    assert r.status_code == 403 and r.json()["detail"] == "Only the admin can do this."
    assert main._meta(main.SCORES_DIR / shared)["name"] == "Chorale"


@pytest.mark.parametrize("trick", ["//api/scores/text", "/api/../api/scores/text", "/api/scores/text/", "/API/scores/text", "/api%2Fscores%2Ftext"])
def test_spelling_it_otherwise_doesnt_help(guest, trick):
    before = len(list(main.SCORES_DIR.glob("*")))
    r = guest.post(trick, json={"text": SATB, "format": "abc"}, follow_redirects=False)
    assert r.status_code in (403, 404, 405, 307) and len(list(main.SCORES_DIR.glob("*"))) == before


def test_no_downloads(guest, shared):
    for end in ("audio.wav?download=true", "audio.wav?download=false", "score.mid", "score.musicxml", "scan", "text"):
        assert guest.get(f"/api/scores/{shared}/{end}").status_code == 403


def test_stems_are_heavy_work_that_guests_wait_for(guest, shared):
    assert access._HEAVY.fullmatch(f"/api/scores/{shared}/stems.wav")
    assert guest.get(f"/api/scores/{'0' * 32}/stems.wav").status_code == 404


def test_what_a_guest_is_told(admin, guest, shared):
    assert set(guest.get("/api/health").json()) == {"ok", "soundfont", "expressive"}
    assert set(guest.get(f"/api/scores/{shared}").json()) <= {"id", "name", "format", "origin", "renamed", "created", "source"}
    assert "checkBars" not in guest.get(f"/api/scores/{shared}/info").json()
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert "swagger" not in guest.get(path).text.lower() and '"openapi"' not in guest.get(path).text


def test_guests_share_one_copy_of_a_sample(admin, guest):
    file = guest.get("/api/samples").json()[0]["file"]
    first = guest.post(f"/api/samples/{file}").json()
    count = len(list(main.SCORES_DIR.glob("*")))
    assert guest.post(f"/api/samples/{file}").json() == first
    assert len(list(main.SCORES_DIR.glob("*"))) == count
    assert guest.get(f"/api/scores/{first['id']}/render").status_code == 200
    assert all(r["id"] != first["id"] for r in guest.get("/api/scores").json())
    assert admin.post(f"/api/samples/{file}").json()["id"] != first["id"], "the admin's copy can be changed"
    assert guest.post("/api/samples/..%2Fpyproject.toml").status_code in (403, 404)


# ---------- other sites in the admin's browser ----------


def test_another_name_for_this_computer_is_refused():
    with TestClient(main.app, base_url="http://evil.example") as c:
        assert c.get("/api/scores").status_code == 421


@pytest.mark.parametrize(("origin", "status"), [("http://evil.example", 403), ("null", 403), ("http://localhost:5173", 200), ("http://testserver", 200)])
def test_changes_come_from_the_apps_own_page(admin, sid, origin, status):
    r = admin.patch(f"/api/scores/{sid}", json={"name": "New"}, headers={"Origin": origin})
    assert r.status_code == status


# ---------- headers and load ----------


def test_safe_headers(admin, guest):
    for c in (admin, guest):
        h = c.get("/api/session").headers
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY" and "microphone=(self)" in h["permissions-policy"]


def test_the_policy_allows_the_inline_script_by_its_hash():
    policy = access.page_policy("<script>\n let a = 1;\n</script><script type='module' src='/x.js'></script>")
    assert policy.count("'sha256-") == 1
    assert "'unsafe-inline'" not in policy.split("script-src")[1].split(";")[0]


def test_a_crowd_waits_its_turn():
    running, most = 0, 0

    async def slow(scope, receive, send):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.02)
        running -= 1
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    mw = access.AccessMiddleware(slow, 8000, frozenset(), lambda _: True, jobs=2, waiting=5)

    async def ask():
        sent = []

        async def send(m):
            sent.append(m)

        scope = {"type": "http", "method": "GET", "path": f"/api/scores/{'a' * 32}/render", "query_string": b"", "headers": [], "server": ("x", 8080)}
        await mw(scope, None, send)
        return sent[0]["status"]

    async def crowd():
        return await asyncio.gather(*(ask() for _ in range(12)))

    statuses = asyncio.run(crowd())
    assert most == 2 and statuses.count(503) == 5 and statuses.count(200) == 7
    assert asyncio.run(crowd()).count(200) == 7, "nothing is left held"


def test_mixes_dont_pile_up(admin, shared):
    d = main.SCORES_DIR / shared
    for t in range(-10, 10):
        assert admin.get(f"/api/scores/{shared}/score.mid?transpose={t}").status_code == 200
    kept = list(d.glob("cache_t*.mid"))
    assert len(kept) == main.KEPT_MIXES + 1 and (d / "cache_t0.mid") in kept


def test_only_the_guest_port_is_published_beyond_this_computer():
    from pathlib import Path

    compose = (Path(__file__).resolve().parent.parent / "compose.yaml").read_text(encoding="utf-8")
    assert '"${ADMIN_BIND:-127.0.0.1}:${PORT:-8000}:8000"' in compose
    assert "read_only: true" in compose and 'cap_drop: ["ALL"]' in compose
