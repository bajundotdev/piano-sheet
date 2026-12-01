"""Where the app listens."""

from app import config, serve


def _set(monkeypatch, **kw):
    for name, value in kw.items():
        monkeypatch.setattr(config, name, value)


def test_the_admin_listens_only_on_the_addresses_named(monkeypatch):
    _set(monkeypatch, ADMIN_PORT=8100, GUEST_PORT=8101, ADMIN_LISTEN=["127.0.0.1", "100.64.0.1"], GUEST_LISTEN=["0.0.0.0"])
    assert serve.addresses() == [("127.0.0.1", 8100), ("100.64.0.1", 8100), ("0.0.0.0", 8101)]


def test_no_guests_and_one_port_for_both(monkeypatch):
    _set(monkeypatch, ADMIN_PORT=8100, GUEST_PORT=0, ADMIN_LISTEN=["127.0.0.1"], GUEST_LISTEN=["0.0.0.0"])
    assert serve.addresses() == [("127.0.0.1", 8100)]
    _set(monkeypatch, GUEST_PORT=8100)
    assert serve.addresses() == [("127.0.0.1", 8100)], "guests' addresses must not open the admin's port"


def test_addresses_from_the_environment(monkeypatch):
    monkeypatch.setenv("X_LISTEN", " 127.0.0.1, 100.64.0.1 ,")
    assert config._addresses("X_LISTEN") == ["127.0.0.1", "100.64.0.1"]
    monkeypatch.setenv("X_LISTEN", "")
    assert config._addresses("X_LISTEN") == ["0.0.0.0"]
