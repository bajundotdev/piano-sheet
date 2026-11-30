"""Run the app on its two ports: one for guests, one for the admin. Which one a visitor came in by decides what they may do."""

import socket

import uvicorn

from . import config


def main() -> None:
    ports = dict.fromkeys(p for p in (config.ADMIN_PORT, config.GUEST_PORT) if p)
    sockets = [socket.create_server(("0.0.0.0", port), backlog=512) for port in ports]  # noqa: S104 - in a container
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
