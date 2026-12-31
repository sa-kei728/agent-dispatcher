# Configuration

[日本語](../ja/interfaces/configuration.md)

The file that says which repository the Dispatcher works on, and within which limits. [Install and Run](../install.md#2-add-a-target-repository) shows how `add` writes the first one. The code is in `agent_dispatcher/config.py`.

## File

- Each target repository has a file of its own, `~/.config/agent-dispatcher/<name>.toml`, in [TOML](https://toml.io/en/v1.0.0). `<name>` is what `--config` takes. It cannot be `common`, which is [the common file](#the-common-file).
- The Dispatcher reads it at its start. Restart the service after a change.
- A key that is not listed here is an error, and so is a value of the wrong type or outside the limits. The command then lists all problems, each with its key, does nothing, and ends with the [exit code](cli.md#exit-codes-and-output) 2.

```toml
repository = "owner/name"
approvers = ["your-github-account"]
requirement_files = ["docs/requirements.md"]

[limits]
workers = 2
task_minutes = 60

[sandbox]
read = ["~/sdk"]
hosts = ["pypi.org", "files.pythonhosted.org"]

[[verify]]
name = "documents"
command = "python3 scripts/check_docs.py"

[[verify]]
name = "tests"
command = "python3 -m unittest discover tests"
not_run = "skipped="
```

## Keys

A name such as `limits.workers` means the key `workers` in the table `[limits]`, and `verify[].name` the key `name` in each `[[verify]]`.

### General

| Key | Type | Default | Meaning |
|---|---|---|---|
| `repository` | text | required | The target repository on GitHub, as `owner/name` |
| `approvers` | list of texts, at least one | required | The GitHub accounts that may approve an issue. Only their comments reach a Worker |
| `requirement_files` | list of texts | `[]` | Files that define requirements, as paths from the top of the repository. The pull request says at the top when one of them changed |
| `acceptance_headings` | table of texts | `{ Feature = "Acceptance Criteria", Bug = "期待した動作", Task = "完了の条件" }` | For each type of issue, the heading that must have acceptance criteria below it. An issue with another type, or none, needs one of these headings. Your table replaces the whole default |
| `secret_patterns` | list of texts | `[]` | More forms of secrets, as regular expressions of Python. A pattern that matches the empty text is an error |
| `skills` | text | `"none"` | Which tasks get the [instructions of the skills](worker.md#skills) `tdd` and `benchmark-checklist`: `none`, `half` (issues with an odd number), or `all` |
| `github_token_file` | text | `"~/.config/agent-dispatcher/github-token"` | File with the token for GitHub. Use another one for each target repository |
| `claude_token_file` | text | `"~/.config/agent-dispatcher/claude-token"` | File with the token for Claude Code. Dispatchers with the same file share what they know about the usage limits of Claude. Links count as the file they point to |

### Limits

All of them are integers.

| Key | Range | Default | Meaning |
|---|---|---|---|
| `limits.workers` | 1 to 16 | `2` | Tasks at the same time. One in verification counts too |
| `limits.starts_per_day` | 1 to 100 | `40` | Starts of a Worker in 24 hours, with every retry |
| `limits.waiting_for_review` | 1 to 100 | `3` | Pull requests that wait for a review. With this many, nothing new starts |
| `limits.task_minutes` | 1 to 1440 | `60` | Minutes for one run of a Worker, and for one run of a verification command |
| `limits.memory_gb` | 1 to 1024 | `6` | Memory for the same, in GiB |
| `limits.check_seconds` | 10 to 3600 | `60` | Seconds between two looks at GitHub |
| `limits.retries` | 0 to 10 | `2` | How often the Dispatcher tries again by itself when GitHub or Claude does not answer |
| `limits.stop_at_5h_percent` | 1 to 100 | `90` | Used part of the 5-hour limit of Claude, in percent, from which on nothing new starts |
| `limits.stop_at_week_percent` | 1 to 100 | `80` | The same for the weekly limit |

### Sandbox

| Key | Type | Default | Meaning |
|---|---|---|---|
| `sandbox.read` | list of texts | `[]` | More places that a Worker may read |
| `sandbox.write` | list of texts | `[]` | More places that a Worker may read and change |
| `sandbox.hosts` | list of texts | `[]` | More hosts that a Worker may connect to, as `example.com` or `*.example.com`. The host of Claude is always allowed |

- A place starts with `/` or `~`, and has none of the characters `*?[]`.
- The whole home folder, and folders with credentials, are errors: `~/.config/agent-dispatcher`, `~/.local/state/agent-dispatcher`, `~/.ssh`, `~/.claude`, `~/.config/gh`, `~/.gnupg`, and every place that contains one of them or is inside of one.

### Verification commands

The Dispatcher runs them in the order of the file, after each Worker that reports `done`. Without any, the pull request says that nothing was verified.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `verify[].name` | text | required | Name in the pull request and in the logs |
| `verify[].command` | text | required | Command for `bash`. It runs at the top of the repository, in the sandbox, without credentials. The exit code 0 means that it passed |
| `verify[].not_run` | text | none | When a line of the output contains this text, something was left out. The result is then `未確認` instead of `成功`, and the pull request says so at the top |

A command that fails runs once more on the unchanged commit, but not after it ran out of time or memory.

## Token files

- A token file contains the token and nothing else. Blanks and line ends around it do not matter.
- Only its owner may read it (`chmod 600`). Otherwise the command ends with the exit code 2, and does not show the content.
- [GitHub](github.md#permissions) says which permissions the token needs.

## The common file

`~/.config/agent-dispatcher/common.toml` holds what applies to all Dispatchers of the PC together. You need it only to change a default. The rules under [File](#file) hold for it too. After a change, restart all services.

```toml
memory_gb = 12
```

| Key | Limits | Default | Meaning |
|---|---|---|---|
| `memory_gb` | 1 to 1024 | Memory of the PC, rounded down | Sum of `limits.memory_gb` of all tasks at work, in GiB, over all target repositories |

- A task that would exceed the sum waits. When nothing else is at work, it starts even if it is larger than the limit.
- When more than one Dispatcher waits, the one that has waited longest starts first.
- The memory of WSL2 is the memory of the PC here. It is less than that of Windows.
