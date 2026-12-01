"""Run the app on its two ports: one for guests, one for the admin. Which one a visitor came in by decides what they may do."""

import socket

import uvicorn

from . import config


def addresses() -> list[tuple[str, int]]:
    """Where to listen. One port for both is the admin's, so it listens only where the admin may come in."""
    guests = [] if config.GUEST_PORT == config.ADMIN_PORT else [(a, config.GUEST_PORT) for a in config.GUEST_LISTEN]
    return [(a, p) for a, p in dict.fromkeys([*((a, config.ADMIN_PORT) for a in config.ADMIN_LISTEN), *guests]) if p]


def main() -> None:
    # An address that isn't there yet, such as a VPN's while the computer starts, ends this; the container starts again
    sockets = [socket.create_server(address, backlog=512) for address in addresses()]
    server = uvicorn.Server(
        uvicorn.Config(
            "app.main:app",
            proxy_headers=False,  # nobody may say they come from somewhere else
            server_header=False,
            timeout_graceful_shutdown=10,
        )
    )
    server.run(sockets=sockets)


if __name__ == "__main__":
    main()
