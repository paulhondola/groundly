import socket

import pytest
from groundly_server.__main__ import _bind


def _listener(family: int, host: str) -> socket.socket:
    s = socket.socket(family, socket.SOCK_STREAM)
    s.bind((host, 0))
    s.listen()
    return s


@pytest.mark.parametrize(
    ("family", "host"), [(socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::1")]
)
def test_a_port_another_program_listens_on_is_refused(family, host):
    other = _listener(family, host)
    try:
        assert _bind(other.getsockname()[1]) is None
    finally:
        other.close()


def test_a_free_port_binds():
    probe = _listener(socket.AF_INET, "127.0.0.1")
    port = probe.getsockname()[1]
    probe.close()
    sock = _bind(port)
    assert sock is not None
    sock.close()


def test_a_port_is_held_from_the_moment_it_is_bound():
    probe = _listener(socket.AF_INET, "127.0.0.1")
    port = probe.getsockname()[1]
    probe.close()
    sock = _bind(port)
    assert sock is not None
    try:
        sock.dup().close()  # what uvicorn gets, and closes when it stops serving
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        assert _bind(port) is None
    finally:
        sock.close()
