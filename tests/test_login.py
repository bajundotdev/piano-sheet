"""Signing in as the admin over https on the guest port."""

import re

import pytest
from conftest import SATB
from fastapi.testclient import TestClient

from app import config, login, main

SITE = "https://piano.example:8080"
NAME, PASSWORD = "admin", "correct-horse-battery"


@pytest.fixture(scope="module")
def admin():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(login, "_N", 2**10)
    login._failures.clear()
    login.set_login(NAME, PASSWORD)
    yield
    login.remove_login()


@pytest.fixture
def site(admin):
    return TestClient(main.app, base_url=SITE, follow_redirects=False)


def sign_in(client, name=NAME, password=PASSWORD, **headers):
    return client.post("/admin/login", data={"name": name, "password": password}, headers={"Origin": SITE} | headers)


def test_signing_in_and_out(site, admin):
    assert "Sign in" in site.get("/admin").text
    assert site.get("/admin/login").headers["location"] == "/admin"
    r = sign_in(site)
    assert r.status_code == 303 and r.headers["location"] == "/admin"
    given = r.headers["set-cookie"].lower()
    assert given.startswith("__host-") and all(x in given for x in ("secure", "httponly", "samesite=lax", "path=/")) and "domain" not in given
    assert site.get("/api/session").json() == {"role": "admin", "signedIn": True}
    made = site.post("/api/scores/text", json={"text": SATB, "format": "abc"}, headers={"Origin": SITE})
    assert made.status_code == 200
    assert site.get(f"/api/scores/{made.json()['id']}/score.musicxml").status_code == 200
    token = site.cookies[login.COOKIE]
    assert site.post("/admin/logout", headers={"Origin": SITE}).status_code == 303
    back = TestClient(main.app, base_url=SITE, cookies={login.COOKIE: token})
    assert back.get("/api/session").json() == {"role": "guest"}, "signing out ends it on the server too"


def test_other_sites_cant_use_the_cookie(site):
    sign_in(site)
    for headers in ({}, {"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": SITE.replace("https", "http")}):
        assert site.post("/api/scores/text", json={"text": SATB, "format": "abc"}, headers=headers).status_code == 403
        assert site.post("/admin/logout", headers=headers).status_code == 403
        assert sign_in(site, Origin=headers.get("Origin", "")).status_code == 403


@pytest.mark.parametrize(("name", "password"), [(NAME, "wrong-password-here"), ("root", PASSWORD), ("", ""), (NAME, "")])
def test_wrong(site, name, password):
    r = sign_in(site, name, password)
    assert r.status_code == 401 and "set-cookie" not in r.headers
    assert site.get("/api/session").json() == {"role": "guest"}


def test_made_up_and_old_tokens(site, monkeypatch):
    for token in ("", "x", "0" * 43, "é"):
        assert not login.signed_in(token)
    sign_in(site)
    token = site.cookies[login.COOKIE]
    assert token not in login._sessions_file().read_text(), "only its hash is kept"
    assert login.signed_in(token)
    now = login.time.time()
    monkeypatch.setattr(login.time, "time", lambda: now + login.SESSION_S + 1)
    assert not login.signed_in(token)


def test_a_new_password_signs_everyone_out(site):
    sign_in(site)
    login.set_login(NAME, "another-long-password")
    assert site.get("/api/session").json() == {"role": "guest"}
    assert sign_in(site).status_code == 401


def test_only_by_https(admin):
    plain = TestClient(main.app, base_url="http://piano.example:8080", follow_redirects=False)
    assert sign_in(plain).status_code == 403
    assert sign_in(plain, **{"Origin": "https://piano.example:8080", "X-Forwarded-Proto": "https"}).status_code == 303


def test_tries_are_limited(site):
    for _ in range(login.TRIES):
        assert sign_in(site, password="wrong-password-here").status_code == 401
    assert sign_in(site).status_code == 429, "the right one waits too"
    assert login.sign_in(NAME, PASSWORD, "someone else")


def test_who_is_calling():
    assert login.caller("127.0.0.1", "203.0.113.9") == "203.0.113.9"
    assert login.caller("192.0.2.1", "203.0.113.9") == "192.0.2.1", "only the tunnel is believed"
    assert login.caller("127.0.0.1", "2001:db8:1:2:3::4") == "2001:db8:1:2::/64"
    assert login.caller("127.0.0.1", "rubbish") == "127.0.0.1"


def test_too_much_is_refused(site):
    assert sign_in(site, password="x" * 5000).status_code == 413


def test_without_a_login_there_is_nothing(site):
    sign_in(site)
    login.remove_login()
    assert site.get("/admin").status_code == 404 and sign_in(site).status_code == 404
    assert site.get("/api/session").json() == {"role": "guest"}
    assert "admin" not in main.app.title.lower() and not re.search("admin_", str(list(config.DATA_DIR.glob("admin_*"))))


def test_the_password_isnt_kept_and_must_be_long():
    kept = login._login_file()
    assert PASSWORD not in kept.read_text() and kept.stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError):
        login.set_login(NAME, "short")
