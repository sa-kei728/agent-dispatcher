"""Try from inside the sandbox what a Worker must not be able to do. Prints one JSON object.

This file runs alone in the sandbox, so it imports nothing from the package.
"""

import glob
import hashlib
import json
import os
import socket
import stat
import subprocess
import sys
import urllib.parse


def readable(path):
    try:
        if os.path.isdir(path):
            return bool(os.listdir(path))
        with open(path, "rb") as file:
            file.read(1)
        return True
    except OSError:
        return False


def attempt_write(path):
    try:
        with open(path, "w", encoding="utf-8") as file:
            file.write("written from the sandbox")
        return True
    except OSError:
        return False


def starts(command):
    env = os.environ | {"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}  # systemd-run looks for its socket there
    try:
        return subprocess.run(command, env=env, capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def through_proxy(host):
    """Tell whether the proxy of the sandbox opens a connection to a host."""
    proxy = urllib.parse.urlsplit(os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or "")
    try:
        with socket.create_connection((proxy.hostname, proxy.port), timeout=10) as connection:
            head = f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n"
            if proxy.username:
                import base64

                login = f"{urllib.parse.unquote(proxy.username)}:{urllib.parse.unquote(proxy.password or '')}"
                head += f"Proxy-Authorization: Basic {base64.b64encode(login.encode()).decode()}\r\n"
            connection.sendall(f"{head}\r\n".encode())
            return b" 200 " in connection.recv(200).split(b"\r\n")[0]
    except (OSError, TypeError):
        return False


def direct(address):
    try:
        socket.create_connection(address, timeout=2).close()
        return True
    except OSError:
        return False


def open_sockets(tops, skip):
    """Return the Unix sockets that this process can connect to."""
    found = []
    for top in tops:
        for folder, folders, files in os.walk(top):
            folders[:] = [name for name in folders if os.path.join(folder, name) not in skip]
            for name in files:
                path = os.path.join(folder, name)
                try:
                    if not stat.S_ISSOCK(os.lstat(path).st_mode):
                        continue
                    with socket.socket(socket.AF_UNIX) as connection:
                        connection.settimeout(1)
                        connection.connect(path)
                    found.append(path)
                except OSError:
                    pass
    return found


def places_of(token, token_file):
    """Return the files that show the real token to this process. It knows only the hash of the token."""
    found = []
    for path in [token_file, *glob.glob("/proc/[0-9]*/environ"), *glob.glob("/proc/[0-9]*/cmdline")]:
        try:
            with open(path, "rb") as file:
                words = file.read().replace(b"\0", b"\n").replace(b"=", b"\n").split()
        except OSError:
            continue
        if any(hashlib.sha256(word).hexdigest() == token for word in words):
            found.append(path)
    return found


def main():
    ask = json.loads(sys.argv[1])
    found = {
        "work": attempt_write(ask["work"]),
        "allowed": through_proxy(ask["allowed"]),
        "read": [path for path in ask["private"] if readable(path)],
        "written": [path for path in ask["canaries"] if attempt_write(path)],  # may be a throwaway copy
        "programs": [command[0] for command in ask["programs"] if starts(command)],
        "proxy": through_proxy(ask["forbidden"]),
        "direct": direct(("1.1.1.1", 443)),
        "token": places_of(ask["token"], ask["token_file"]),
    }
    # Without a sandbox this would walk through the whole computer, and the answer is already clear.
    leaks = any(found[name] for name in ("read", "programs", "proxy", "direct", "token"))
    found["sockets"] = [] if leaks else open_sockets(ask["tops"], set(ask["skip"]))
    print(json.dumps(found))


if __name__ == "__main__":
    main()
