# Service and places of files

[日本語](../ja/interfaces/service.md)

What the installation puts on the computer, how the service runs, and where the Dispatcher keeps its files. [Install and Run](../install.md) has the steps. The code is in `scripts/install.sh`, `agent_dispatcher/config.py`, and `agent_dispatcher/worker.py`.

## Installation

`sh scripts/install.sh` installs the last commit of the clone, for the current user and without administrator rights. Run it again to update, and then restart the service.

| Place | Content |
|---|---|
| `~/.local/share/agent-dispatcher/<version>` | Copy of the program. `<version>` is the first 12 characters of the commit. Older copies stay, because a running Worker still needs its own |
| `~/.local/share/agent-dispatcher/current` | Link to the copy that is in use |
| `~/.local/bin/agent-dispatcher` | The [command](cli.md) |
| `~/.config/systemd/user/agent-dispatcher@.service` | The service |

## Service

The service is a user service of systemd. `<name>` is the name of a [configuration](configuration.md), so each target repository has a service of its own: `agent-dispatcher@<name>`.

| Setting | Value |
|---|---|
| `Environment` | `PATH=~/.local/bin:/usr/local/bin:/usr/bin:/bin` |
| `ExecStart` | `~/.local/bin/agent-dispatcher --config <name> run` |
| `Restart` | `on-failure` |
| `RestartSec` | `60` |
| `RestartPreventExitStatus` | `2` |
| `WantedBy` | `default.target` |

- After a failure it starts again after 60 seconds, but not after the exit code 2, a mistake in the configuration.
- After `agent-dispatcher stop` it stays off until the next start of the service.
- Its log is in the journal: `journalctl --user -u agent-dispatcher@<name>`.

Each Worker, and each verification command, is a unit of its own, `agent-dispatcher-<owner>--<repository>-issue-<number>.service`. It goes on when the service stops or restarts.

## Files of the Dispatcher

The configuration and the tokens are in `~/.config/agent-dispatcher`, as [Configuration](configuration.md) says. Everything else is in `~/.local/state/agent-dispatcher`. Only the user can open the folders there.

| Place in `~/.local/state/agent-dispatcher` | Content |
|---|---|
| `<owner>--<repository>/state.db` | State of the tasks, in SQLite. Read it with `status --json`, and not directly |
| `<owner>--<repository>/lock` | Locked while the Dispatcher runs, so that a second one does not start |
| `<owner>--<repository>/canary` | A random text. The check of the sandbox tries to read and to change it |
| `<owner>--<repository>/mirror.git` | Copy of the target repository for the Dispatcher |
| `<owner>--<repository>/input/<number>` | What a Worker gets: the [files](worker.md#files) and the settings of its sandbox |
| `<owner>--<repository>/work/<number>` | Work folder of a task. `repo` in it is the clone with the changes |
| `<owner>--<repository>/logs/<number>/<run>` | [Logs](#logs) of one run |
| `shared.db` | What all Dispatchers of this PC share, in SQLite: usage and stops of Claude, separated by the path of their `claude_token_file`, and the [memory](configuration.md#the-common-file) that their Workers may use. It holds no token. Read it with `status --json`, and not directly |
| `s/<id>` | Sockets of the sandbox |

- The work folder goes away when the pull request is merged or closed, and with `discard`. The logs stay until you delete them.
- `state.db` has the format 2. A Dispatcher that knows another format ends with the exit code 1, shows both numbers, and changes nothing.
- `shared.db` has the format 2. The first Dispatcher that writes to a file with the format 1 converts it, and leaves a copy next to it, `shared.db.format-1`. From then on, a Dispatcher that knows only the format 1 starts no new Worker until you update it and restart its service.
- A Dispatcher that does not know the format of `shared.db`, or cannot read the file within 5 seconds, starts no new Worker. The running ones go on. `status` and `plan` show the reason, with both numbers, and the repair, and it goes on by itself after the repair.

### Logs

`agent-dispatcher logs <number>` prints them. Secrets are taken out before they are written.

| Name | Content |
|---|---|
| `output` | Standard output. For a Worker, these are the lines of JSON of Claude Code (`stream-json`) |
| `error` | Standard error of a Worker. The verification commands write both into `output` |
| `unit.txt` | Messages of systemd and of the program that writes the logs |
| `end` | How it ended, in three words from systemd: the result, the kind of the exit, and the exit code |
| `verify-<place>-<id>` | Folder with the same files for a verification command. `<place>` is its place in the configuration, from 1. The second run ends with `-again` |
