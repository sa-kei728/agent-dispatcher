"""Run a command and keep its output in files, without the secrets. Runs outside the sandbox, as the main program of a unit.

Usage: record.py FOLDER RULES COMMAND... where RULES is JSON: {"token_files": [...], "patterns": [...]}
"""

import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_dispatcher.redact import Rules  # noqa: E402

LINE = 16 << 20  # a longer line is cut into parts, so that it does not fill the memory


def clean(line, rules):
    if line.startswith("{"):
        try:  # inside of JSON a secret can contain escapes, and the line must stay valid
            return json.dumps(rules.hide_all(json.loads(line)), ensure_ascii=False) + "\n"
        except ValueError:
            pass
    return rules.hide(line)


def keep(stream, path, rules):
    with open(path, "w", encoding="utf-8") as file:
        while line := stream.readline(LINE):
            file.write(clean(line.decode(errors="replace"), rules))
            file.flush()


def main():
    folder, rules, command = Path(sys.argv[1]), Rules(**json.loads(sys.argv[2])), sys.argv[3:]
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # systemd also sends it to the command. Its last lines still count.
    # The command must not inherit that.
    child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             preexec_fn=lambda: signal.signal(signal.SIGTERM, signal.SIG_DFL))  # fmt: skip
    streams = ((child.stdout, "output"), (child.stderr, "error"))
    threads = [
        threading.Thread(target=keep, args=(stream, folder / name, rules), daemon=True) for stream, name in streams
    ]
    for thread in threads:
        thread.start()
    code = child.wait()
    for thread in threads:
        thread.join(5)  # a program that is left behind can keep the stream open. systemd ends it after this one.
    os._exit(code if code >= 0 else 128 - code)


if __name__ == "__main__":
    main()
