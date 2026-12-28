# Install and Run

[日本語](ja/install.md)

How to run the Dispatcher all the time, on Ubuntu 24.04 or on Windows 11 with WSL2. Every command runs in Ubuntu unless it says PowerShell. In WSL2, open Ubuntu with `wsl -d Ubuntu-24.04`.

## 1. Install the programs

```sh
sudo apt-get install bubblewrap socat ripgrep git
```

You also need Node.js 22.12 or later, `srt`, and Claude Code 2.1.358 or later:

```sh
npm install --global --prefix ~/.local @anthropic-ai/sandbox-runtime@0.0.84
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

## 2. Store the tokens

| File in `~/.config/agent-dispatcher/` | What it is |
|---|---|
| `claude-token` | The token that `claude setup-token` prints. It starts with `sk-ant-oat` |
| `github-token` | A [fine-grained token](https://github.com/settings/personal-access-tokens/new?name=agent-dispatcher&description=Agent+Dispatcher&expires_in=90&contents=write&issues=write&pull_requests=write) for the target repository only, with read and write access to Contents, Issues, and Pull requests |

The link fills in the name, the permissions, and an expiration of 90 days. GitHub cannot fill in the repository: under **Repository access**, choose **Only select repositories** and then the target repository. Make a new token before the old one expires.

Run this once for each file. It does not show what you paste:

```sh
mkdir -p ~/.config/agent-dispatcher
(umask 077; read -rsp "token: " t; printf '%s' "$t" > ~/.config/agent-dispatcher/github-token)
```

Never paste a token into a chat or an issue.

**More than one target repository:** make a GitHub token for each one, and store it in a file of its own, such as `github-token-<name>`. Name that file in the configuration of step 3, above `[limits]`: `github_token_file = "~/.config/agent-dispatcher/github-token-<name>"`.

## 3. Write the configuration

Create `~/.config/agent-dispatcher/<name>.toml`. Only the first two lines are required:

```toml
repository = "owner/name"
approvers = ["your-github-account"]

[limits]
workers = 2
starts_per_day = 40

[[verify]]
name = "tests"
command = "python3 -m unittest discover tests"
not_run = "skipped="
```

A command under `[[verify]]` that fails runs once more, on the unchanged commit. If it passes then, the pull request says so at the top.

Create the labels in the target repository:

```sh
gh label create "agent:ready" --repo owner/name --color 0E8A16 --description "Approved for the Agent Dispatcher"
gh label create "priority:high" --repo owner/name
gh label create "priority:low" --repo owner/name
gh label create "agent:chat" --repo owner/name --color 1D76DB --description "An agent in a chat session works on it"
gh label create "needs:user" --repo owner/name --color D93F0B --description "Waits for an answer of the user"
```

The agents in chat sessions use the last two, as [Who works on what](rules.md#who-works-on-what) says. The Dispatcher starts no issue with `agent:chat`, and does not read `needs:user`.

All settings are in [Configuration](interfaces/configuration.md). Then try it. Neither command changes anything on GitHub:

```sh
~/.local/bin/agent-dispatcher check
~/.local/bin/agent-dispatcher plan
```

## 4. Keep it running

```sh
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now agent-dispatcher@<name>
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
| Forget the old usage after you change your Claude plan | `agent-dispatcher resume` (twice while it is paused) |
| End the Dispatcher after the running tasks | `agent-dispatcher stop` |

## Remove it

```sh
systemctl --user disable --now agent-dispatcher@<name>
rm -r ~/.local/share/agent-dispatcher ~/.local/bin/agent-dispatcher ~/.config/systemd/user/agent-dispatcher@.service
```

In PowerShell: `Unregister-ScheduledTask -TaskName "Agent Dispatcher"`. The logs and the work folders stay in `~/.local/state/agent-dispatcher/`, and the tokens in `~/.config/agent-dispatcher/`. Delete them when you do not need them, and revoke the tokens.
