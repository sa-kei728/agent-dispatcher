# Install and Run

[日本語](ja/install.md)

How to run the Dispatcher all the time, on Ubuntu 24.04 or on Windows 11 with WSL2. Every command runs in Ubuntu unless it says PowerShell. In WSL2, open Ubuntu with `wsl -d Ubuntu-24.04`.

## 1. Install the programs

```sh
sudo apt-get install bubblewrap socat ripgrep git
```

You also need Node.js 22.12 or later, `srt`, and Claude Code 2.1.358 or later:

```sh
npm install --global --prefix ~/.local --before 2026-12-28 @anthropic-ai/sandbox-runtime@0.0.84
curl -fsSL https://claude.ai/install.sh | bash
```

Then clone this repository in Ubuntu and install the Dispatcher:

```sh
sh scripts/install.sh
```

It copies the committed version to `~/.local/share/agent-dispatcher/`. To update, pull and run it again, then restart the service.

**Ubuntu without WSL2:** AppArmor stops `bwrap` by default. Allow it for this program only:

```sh
sudo tee /etc/apparmor.d/bwrap > /dev/null <<'PROFILE'
abi <abi/4.0>,
include <tunables/global>
profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
}
PROFILE
sudo systemctl reload apparmor
```

This lets every program of your account use `bwrap`. It is less than turning the restriction off for the whole system.

## 2. Add a target repository

Run this once for each repository that the Dispatcher works on, in a terminal:

```sh
~/.local/bin/agent-dispatcher add owner/name
```

It asks for what is missing, then shows what it will make, and changes nothing before you answer `y`:

- **The tokens.** It does not show what you paste. Never paste a token into a chat or an issue.
  - GitHub: a fine-grained token for this repository only, with read and write access to Contents, Issues, and Pull requests. The command prints a link that fills in the name, the owner, the permissions, and an expiration of 90 days. GitHub cannot fill in the repository: under **Repository access**, choose **Only select repositories** and then the target repository.
  - Claude: the token that `claude setup-token` prints in another terminal. It starts with `sk-ant-oat`. All repositories use the same one, so the command asks only the first time.
- **The verification command**, which checks the changes of a Worker, such as the tests of the repository. You can leave it empty and write it into the configuration later.
- **The configuration.** Only issues that the account of the GitHub token approves are worked on, until you add other approvers.
- **The labels** that the repository does not have: `agent:ready`, `priority:high`, `priority:low`, `agent:chat`, `needs:user`, and `user:todo`. The agents in chat sessions use the last three, as [Who works on what](rules.md#who-works-on-what) says.

Then it runs `check`, shows the plan, and starts the service. From then on, issues with `agent:ready` start. When a check fails, it does not start the service. Correct what it names, and run the same command again: it keeps every file and label that exists, and makes only the rest.

The configuration has the name of the repository. To choose another one, use `agent-dispatcher --config <name> add owner/name`.

**A new token:** before the old one expires, delete its file in `~/.config/agent-dispatcher/`, and run the command again. The files are `claude-token` and `github-token-<name>`, unless the configuration names others. Then restart the service as in step 3: a running one keeps the old GitHub token.

## 3. Change the configuration

The configuration is in `~/.config/agent-dispatcher/<name>.toml`. It can look like this:

```toml
repository = "owner/name"
approvers = ["your-github-account"]
github_token_file = "~/.config/agent-dispatcher/github-token-name"

[limits]
workers = 2
starts_per_day = 40

[[verify]]
name = "tests"
command = "python3 -m unittest discover tests"
not_run = "skipped="
```

A command under `[[verify]]` that fails runs once more, on the unchanged commit. If it passes then, the pull request says so at the top.

All settings are in [Configuration](interfaces/configuration.md). A change takes effect when the service starts again. Neither of the first two commands changes anything on GitHub:

```sh
~/.local/bin/agent-dispatcher --config <name> check
~/.local/bin/agent-dispatcher --config <name> plan
systemctl --user restart agent-dispatcher@<name>
```

**More than one target repository:** each has its own service, but all share the memory of the PC. A task waits when the sum of `limits.memory_gb` of the tasks at work, over all repositories, would exceed that memory. `plan` and `status` show the limit and the sum. To keep some memory for other programs, write a lower limit into `~/.config/agent-dispatcher/common.toml`, such as `memory_gb = 12`, and restart all services. [Configuration](interfaces/configuration.md#the-common-file) has the details. Keep all services on the same version: while an older one runs, the others may start nothing, and say so.

## 4. Keep it running

```sh
sudo loginctl enable-linger "$USER"
```

`enable-linger` keeps your services running after you log out. Read the log with `journalctl --user -u agent-dispatcher@<name>`.

**Windows 11:** WSL2 stops when Windows does not use it, and then everything in it stops. This task keeps it open from the time you log in. Run it in PowerShell:

```powershell
$action = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless wsl.exe -d Ubuntu-24.04 --exec sleep infinity"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "Agent Dispatcher" -Action $action -Trigger $trigger -Settings $settings
Start-ScheduledTask -TaskName "Agent Dispatcher"
```

Nothing runs while the PC sleeps.

## 5. Use it

Add the label `agent:ready` to an issue that has acceptance criteria. The Dispatcher starts it within a minute.

| You want to | Command |
|---|---|
| See every task | `agent-dispatcher status` |
| See why a task stopped, and what to do | `agent-dispatcher status <number>` |
| Read the logs | `agent-dispatcher logs <number>` |
| Stop one task | `agent-dispatcher cancel <number>` |
| Start nothing new, and go on later | `agent-dispatcher pause`, `agent-dispatcher resume` |
| Forget the old usage after you change your Claude plan | `agent-dispatcher resume` (twice while it is paused). Once is enough for all repositories with the same Claude token |
| End the Dispatcher after the running tasks | `agent-dispatcher stop` |

## Remove it

```sh
systemctl --user disable --now agent-dispatcher@<name>
rm -r ~/.local/share/agent-dispatcher ~/.local/bin/agent-dispatcher ~/.config/systemd/user/agent-dispatcher@.service
```

In PowerShell: `Unregister-ScheduledTask -TaskName "Agent Dispatcher"`. The logs and the work folders stay in `~/.local/state/agent-dispatcher/`, and the tokens in `~/.config/agent-dispatcher/`. Delete them when you do not need them, and revoke the tokens.
