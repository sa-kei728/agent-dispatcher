#!/bin/sh
# Install the committed version of this repository for the current user, and the systemd service. Needs no administrator.
# The Dispatcher runs from a copy, so that changes in this folder do not take effect before the next install.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
version=$(git -C "$repo" rev-parse --short=12 HEAD)
base="$HOME/.local/share/agent-dispatcher"
target="$base/$version"

if [ ! -d "$target" ]; then
    rm -rf "$target.new"
    mkdir -p "$target.new"
    git -C "$repo" archive "$version" agent_dispatcher | tar -x -C "$target.new"
    # Python puts the folder of this file first, and not the folder that the command is called from.
    printf 'import sys\n\nfrom agent_dispatcher.cli import main\n\nsys.exit(main())\n' > "$target.new/__main__.py"
    mv "$target.new" "$target"
fi
# Older versions stay: a Worker that they started still needs their files.
ln -sfn "$version" "$base/current"

mkdir -p "$HOME/.local/bin" "$HOME/.config/systemd/user"
printf '#!/bin/sh\nexec /usr/bin/python3 "%s/current" "$@"\n' "$base" > "$HOME/.local/bin/agent-dispatcher"
chmod +x "$HOME/.local/bin/agent-dispatcher"
cat > "$HOME/.config/systemd/user/agent-dispatcher@.service" <<'UNIT'
[Unit]
Description=Agent Dispatcher (%i)

[Service]
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=%h/.local/bin/agent-dispatcher --config %i run
Restart=on-failure
RestartSec=60
# 2 is a mistake in the configuration. Trying again does not help.
RestartPreventExitStatus=2

[Install]
WantedBy=default.target
UNIT

if [ -n "$(git -C "$repo" status --porcelain agent_dispatcher)" ]; then
    echo "Note: changes that are not committed are not installed." >&2
fi
echo "Installed $version. Try: ~/.local/bin/agent-dispatcher check"
