import socket

import pytest


@pytest.fixture(autouse=True)
def stay_on_this_computer(monkeypatch):
    """No test may reach the real server, whatever the code under test does."""
    look_up = socket.getaddrinfo

    def only_here(host, *args, **kwargs):
        if host not in ("127.0.0.1", "localhost"):
            raise OSError(f"a test tried to reach {host}")
        return look_up(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", only_here)
