"""What runs inside the sandbox before the agent: it opens the loopback listener that is the
run's way out, hands it to the service and becomes the agent. Standard library only; its source
is given to `python -I -c`."""

import contextlib
import os
import resource
import signal
import socket
import sys


def main() -> None:
    control = socket.socket(fileno=int(sys.argv[1]))
    listener = socket.create_server(("127.0.0.1", 0), backlog=64)
    socket.send_fds(control, [b"l"], [listener.fileno()])
    # The service answers once the run's way out is served; a closed pair means it never will.
    if not control.recv(1):
        sys.exit("the service did not take the listener")
    try:
        # Exactly 1: the kernel ignores 0 where dumps go to a crash handler.
        resource.setrlimit(resource.RLIMIT_CORE, (1, 1))
    except (OSError, ValueError):
        sys.exit("the core limit could not be set")
    os.environ["HTTPS_PROXY"] = f"http://127.0.0.1:{listener.getsockname()[1]}"
    # What Python ignores would stay ignored in the agent.
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
    os.dup2(os.open(os.devnull, os.O_WRONLY), 2)
    for name in os.listdir("/proc/self/fd"):
        if int(name) > 2:
            with contextlib.suppress(OSError):  # the listing's own, closed already
                os.close(int(name))
    os.execv(sys.argv[2], sys.argv[2:])


if __name__ == "__main__":
    main()
