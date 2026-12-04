"""A scripted `codex app-server`: installed as an executable named `codex` by the fixture.

FAKE_CODEX_CONFIG names a JSON file with version, models, mcp_servers, startup (notifications
sent after `thread/start`), steps (played after `turn/start`), preamble, silent,
model_list_error, config_read_error, turn_start_error and thread_start (fields merged over the
applied settings `thread/start` echoes); FAKE_CODEX_CALLS is a JSONL file
every launch and every received message is recorded to."""

import json
import os
import sys
import time

with open(os.environ["FAKE_CODEX_CONFIG"]) as f:
    config = json.load(f)
calls = open(os.environ["FAKE_CODEX_CALLS"], "a")  # noqa: SIM115


def record(entry):
    calls.write(json.dumps(entry) + "\n")
    calls.flush()


def send(msg):
    sys.stdout.write((msg if isinstance(msg, str) else json.dumps(msg)) + "\n")
    sys.stdout.flush()


if sys.argv[1:] == ["--version"]:
    print(config["version"])
    sys.exit(0)

record({"launch": sys.argv, "path": os.environ.get("PATH", ""), "pid": os.getpid()})
for line in config.get("preamble", []):
    send(line)


def receive():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    msg = json.loads(line)
    record({"in": msg})
    return msg


def play(steps):
    for step in steps:
        if step == "EXIT":
            sys.stderr.write("bye")
            sys.exit(4)
        if "request" in step:
            send(step["request"])
            while receive().get("id") != step["request"]["id"]:
                pass
        else:
            send(step)


if config.get("silent"):
    while True:
        time.sleep(0.05)
        receive()

while True:
    msg = receive()
    method, mid = msg.get("method"), msg.get("id")
    if mid is None or method is None:
        continue
    if method == "model/list" and config.get("model_list_error"):
        error = config["model_list_error"]  # True, or the raw `error` value to send
        send(
            {
                "id": mid,
                "error": {"code": -32603, "message": "catalog broke"} if error is True else error,
            }
        )
        continue
    if method == "turn/start" and config.get("turn_start_error"):
        send({"id": mid, "error": {"code": -32603, "message": "turn refused"}})
        continue  # the app-server stays up, as a real one does
    if method == "config/read" and config.get("config_read_error"):
        send({"id": mid, "error": {"code": -32603, "message": "config broke"}})
        continue
    result = {
        "initialize": {"userAgent": "fake"},
        "model/list": {"data": config["models"], "nextCursor": None},
        "config/read": {"config": {"mcp_servers": config.get("mcp_servers", {})}, "origins": {}},
        "thread/start": {
            "thread": {"id": "T1"},
            "approvalPolicy": "untrusted",
            "approvalsReviewer": "user",
            "sandbox": {"type": "readOnly", "networkAccess": False},
            **config.get("thread_start", {}),
        },
        "turn/start": {"turn": {"id": "U1"}},
    }.get(method, {})
    send({"id": mid, "result": result})
    if method == "thread/start":
        play(config.get("startup", []))
    if method == "turn/start":
        play(config.get("steps", []))
