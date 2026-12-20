"""Recording stand-in for `python -m scenevoice`; the `stub_cli` fixture copies it to a tmp dir.

Reads `spec.json` beside itself, records argv, stdin bytes, cwd and the named environment
variables to `recording.json`, then replays canned output. Spec keys (all optional):
`stdout`, `stdout_hex` (raw bytes, wins over `stdout`), `stderr_lines`, `stderr_hex` (raw bytes,
wins over `stderr_lines`), `exit_code`,
`record_env` (names to record), `sleep` (seconds to wait after recording), `wait_for_file` (poll until
that path exists, after recording), `by_verb` (maps argv[1] after the group, for example `set`, to a dict
overriding the spec for that call), `record_files` (argv indices, -1 is the last item: the file named there is
read at call time and its path, bytes and mode go to `recording.json` under `files`), and a `{path}` placeholder in
`stderr_lines` replaced (plain `str.replace`, the lines are JSON text) with the last argv item.
Job-runner keys (all optional, all happen before the `start` event so `start` means ready): `sigint` (`"ignore"` or `"exit"`:
install a SIGINT handler; `"exit"` exits with `sigint_exit_code`, default 0), `sigint_marker` (a path appended to by the
handler), `spawn_grandchild` (a path that receives the pid of a same-group, SIGINT-ignoring sleeper that inherits the pipes),
`write_files` (path to text, written before `start`), `write_out_hex` (raw bytes written before `start` to the path that follows `--out` in argv, exclusively created like the CLI does), `stderr_delay` (seconds slept after each stderr line, flushed one by one),
`flood_stdout` and `flood_stderr` (byte counts written concurrently by two threads). Every call also writes a JSON file to `calls/` and writes `start` and `end`
files to `events/` (monotonic nanoseconds), so tests can order overlapping calls.
"""

import base64
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

here = Path(__file__).resolve()
spec = json.loads(here.with_name("spec.json").read_text(encoding="utf-8"))
if len(sys.argv) > 2:
    spec = {**spec, **spec.get("by_verb", {}).get(sys.argv[2], {})}
stdin_bytes = sys.stdin.buffer.read()


_seq = 0


def write_entry(folder_name, payload, stamp=None):
    global _seq
    folder = here.with_name(folder_name)
    folder.mkdir(exist_ok=True)
    _seq += 1
    stamp = time.monotonic_ns() if stamp is None else stamp
    tmp = folder / f".tmp-{os.getpid()}-{_seq}"
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, folder / f"{stamp:020d}-{os.getpid()}-{_seq}.json")


def read_file(index):
    path = sys.argv[1:][index]
    data = Path(path).read_bytes()
    return {
        "index": index,
        "path": path,
        "bytes_b64": base64.b64encode(data).decode("ascii"),
        "mode": os.stat(path).st_mode & 0o777,
    }


recording = {
    "files": [read_file(index) for index in spec.get("record_files", [])],
    "argv": sys.argv[1:],
    "stdin_b64": base64.b64encode(stdin_bytes).decode("ascii"),
    "pid": os.getpid(),
    "pgid": os.getpgrp() if hasattr(os, "getpgrp") else None,
    "cwd": os.getcwd(),
    "env": {name: os.environ.get(name) for name in spec.get("record_env", [])},
    "env_values": sorted(os.environ.values()),
}
rec_tmp = here.with_name(f".recording-{os.getpid()}.tmp")
rec_tmp.write_text(json.dumps(recording), encoding="utf-8")
for _ in range(50):
    try:
        os.replace(rec_tmp, here.with_name("recording.json"))
        break
    except PermissionError:
        time.sleep(0.01)
else:
    rec_tmp.unlink(missing_ok=True)
write_entry("calls", recording)
if "sigint" in spec:

    def on_sigint(signum, frame):
        if "sigint_marker" in spec:
            with open(spec["sigint_marker"], "a", encoding="utf-8") as marker:
                marker.write("sigint\n")
        if spec["sigint"] == "exit":
            os._exit(spec.get("sigint_exit_code", 0))

    signal.signal(signal.SIGINT, on_sigint)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, on_sigint)
if "spawn_grandchild" in spec:
    sleeper = (
        "import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(120)"
    )
    grandchild = subprocess.Popen([sys.executable, "-c", sleeper])
    Path(spec["spawn_grandchild"]).write_text(str(grandchild.pid), encoding="utf-8")
for file_path, text in spec.get("write_files", {}).items():
    Path(file_path).write_text(text, encoding="utf-8")
if "write_out_hex" in spec:
    out_path = None
    if "--out" in sys.argv:
        out_path = sys.argv[sys.argv.index("--out") + 1]
    else:
        for arg in sys.argv[1:]:
            if arg.startswith("--out="):
                out_path = arg[len("--out=") :]
                break
    if out_path is not None:
        with open(out_path, "xb") as out_file:
            out_file.write(bytes.fromhex(spec["write_out_hex"]))
if "write_out_dir_hex" in spec:
    out_dir_path = None
    if "--out-dir" in sys.argv:
        out_dir_path = sys.argv[sys.argv.index("--out-dir") + 1]
    else:
        for arg in sys.argv[1:]:
            if arg.startswith("--out-dir="):
                out_dir_path = arg[len("--out-dir=") :]
                break
    if out_dir_path is not None:
        for fname, hex_data in spec["write_out_dir_hex"].items():
            (Path(out_dir_path) / fname).write_bytes(bytes.fromhex(hex_data))
start_stamp = time.monotonic_ns()
write_entry("events", {"event": "start", "argv": sys.argv[1:], "t": start_stamp}, stamp=start_stamp)
time.sleep(spec.get("sleep", 0))
release = spec.get("wait_for_file")
deadline = time.monotonic() + 20
while release and not Path(release).exists() and time.monotonic() < deadline:
    time.sleep(0.01)
end_stamp = time.monotonic_ns()
write_entry("events", {"event": "end", "argv": sys.argv[1:], "t": end_stamp}, stamp=end_stamp)
if "stdout_hex" in spec:
    sys.stdout.buffer.write(bytes.fromhex(spec["stdout_hex"]))
else:
    sys.stdout.buffer.write(spec.get("stdout", "").encode("utf-8"))
sys.stdout.buffer.flush()
if "stderr_hex" in spec:
    sys.stderr.buffer.write(bytes.fromhex(spec["stderr_hex"]))
else:
    escaped_path = json.dumps(sys.argv[-1])[1:-1]
    for line in spec.get("stderr_lines", []):
        sys.stderr.buffer.write((line.replace("{path}", escaped_path) + "\n").encode("utf-8"))
        if "stderr_delay" in spec:
            sys.stderr.buffer.flush()
            time.sleep(spec["stderr_delay"])
sys.stderr.buffer.flush()


def flood(stream, total, line):
    for _ in range(total // len(line)):
        stream.write(line)
    stream.flush()


flooders = [
    threading.Thread(target=flood, args=(sys.stdout.buffer, spec["flood_stdout"], b"o" * 1023 + b"\n"))
    for _ in [0]
    if "flood_stdout" in spec
] + [
    threading.Thread(target=flood, args=(sys.stderr.buffer, spec["flood_stderr"], b"e" * 1023 + b"\n"))
    for _ in [0]
    if "flood_stderr" in spec
]
for flooder in flooders:
    flooder.start()
for flooder in flooders:
    flooder.join()
sys.exit(spec.get("exit_code", 0))
