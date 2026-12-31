# Command line

[日本語](../ja/interfaces/cli.md)

The commands of `agent-dispatcher`, their exit codes, and their JSON. [Install and Run](../install.md) shows how to use them. The code is in `agent_dispatcher/cli.py`.

```sh
agent-dispatcher [--config <name>] <command>
```

`--config` takes the name of a configuration, or the place of a file: a text with `/`, or one that ends with `.toml`. It stands before the command. Leave it out when there is only one [configuration](configuration.md).

Only `add` asks questions, so it needs a terminal. All others work without one.

## Commands

`<number>` is the number of an issue.

| Command | What it does |
|---|---|
| `add <owner>/<repository>` | Prepares a target repository. Asks for what is missing, shows what it will make, and changes nothing before the answer `y`. Then makes the configuration, the files of the tokens, and the labels that do not exist, runs `check`, shows the plan, and starts the service. Never changes a file or a label that exists. `--config` gives the name of a new configuration. Without it, that is the name of the repository |
| `check` | Checks the configuration, the programs and their versions, systemd, the sandbox, GitHub, and Claude. Prints a line with `OK` or `NG` for each one. When the programs or systemd fail, it does not check the rest |
| `plan [--json]` | Shows which tasks start next, and why the others do not. Changes nothing |
| `run [--once]` | Runs the Dispatcher until `stop`. The service calls it. `--once` looks once and ends, and the Workers that it started go on |
| `stop [--now]` | Tells the Dispatcher to start nothing new, and to end after the running Workers. `--now` stops the Workers too. The command does not wait for the end |
| `pause` | Starts no new tasks until `resume`, also after a restart. Running Workers go on |
| `resume` | Ends the pause, and the stop after a usage limit or a failed login of Claude. When there was no pause, it also forgets the stored usage of Claude. The stop and the usage are forgotten for all Dispatchers with the same `claude_token_file`, but the pause ends only for this one. When it cannot write the [shared record](service.md#files-of-the-dispatcher), it changes nothing and ends with the code 1 |
| `status [number] [--json]` | Shows all tasks, or one task with its reason, the next step, and its runs |
| `logs <number> [--follow]` | Prints the logs of all runs of a task. `--follow` prints only the Worker of the last run, until it ends |
| `cancel <number>` | Stops the Worker of a task. Its work folder stays |
| `retry <number>` | Lets a task start again that is in the state `失敗`, `停止`, or `要確認`. The issue still needs its approval |
| `discard <number>` | Throws away the work folder and the record of a task that is not running. The logs, and the branch and the pull request on GitHub, stay |

## Exit codes and output

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | Any other failure: a program is missing or too old, the sandbox does not hold, GitHub does not answer, a `NG` of `check`, another Dispatcher already runs, the task has no record or the wrong state, or `add` did not get the answer `y` |
| `2` | A mistake in the command, the configuration, or a token file. Trying again does not help. This is also the code of `add` when a token is missing. `check` reports a token file as `NG`, with the code `1` |

- Answers go to the standard output, and errors to the standard error.
- `run` writes its log to the standard error, one line for each event, with the local time.
- The texts are in Japanese, and may change. A program reads the JSON instead.

## JSON

`plan` and `status` print one JSON object with `--json`. A field without a value is `null`, and is not left out.

`format` is the number of the form of this output. Each of the two commands has its own, apart from the version of the product.

- It goes up when a program that knows the older number would read the output wrongly: when a field goes away, when its name, type, unit, or meaning changes, or when a [state](#states-and-reasons) is added.
- It stays the same for a new field, a new reason, or another wording of a text for a person. Ignore fields that you do not know, and accept reasons that you do not know.
- When you find a number that you do not know, stop, and show it with the numbers that you know.

A name such as `tasks[].number` means the field `number` of each entry of the list `tasks`. Times are texts in the form of ISO 8601, in UTC, unless the table says something else.

### `plan --json`

| Field | Type | Meaning |
|---|---|---|
| `format` | integer | Number of the form of this output. Now 1 |
| `start` | list | The tasks that start now, in their order |
| `start[].number` | integer | Number of the issue |
| `start[].title` | text | Title of the issue |
| `waiting` | list | The tasks that could start, but have no place |
| `waiting[].number` | integer | Number of the issue |
| `waiting[].title` | text | Title of the issue |
| `refused` | list | The approved issues that do not start |
| `refused[].number` | integer | Number of the issue |
| `refused[].title` | text | Title of the issue |
| `refused[].reason` | text | Why it does not start, for a person |
| `hold` | text or `null` | Why there is no place, for a person |
| `usage` | object | The same as `usage` of [`status --json`](#status---json) |
| `stop` | object or `null` | The same as `hold` of [`status --json`](#status---json) |
| `shared_problem` | text or `null` | The same as `shared_problem` of [`status --json`](#status---json) |
| `memory` | object | The same as `memory` of [`status --json`](#status---json) |
| `memory.limit_gb` | integer | The same as `memory.limit_gb` of [`status --json`](#status---json) |
| `memory.used_gb` | integer or `null` | The same as `memory.used_gb` of [`status --json`](#status---json) |
| `memory.first` | text or `null` | The same as `memory.first` of [`status --json`](#status---json) |
| `memory.problem` | text or `null` | The same as `memory.problem` of [`status --json`](#status---json) |

### `status --json`

| Field | Type | Meaning |
|---|---|---|
| `format` | integer | Number of the form of this output. Now 1 |
| `repository` | text | The target repository, as `owner/name` |
| `running` | true or false | Whether the Dispatcher runs |
| `paused` | true or false | Whether `pause` is in force |
| `usage` | object | The last known usage of Claude, from all Dispatchers with the same token file of Claude. The names are `5時間枠` (5 hours) and `週の枠` (week). Empty until a Worker has told it |
| `usage.<name>.percent` | number | Used part of the limit, in percent |
| `usage.<name>.resets_at` | integer | When the limit starts again, as Unix time in seconds |
| `usage.<name>.recorded_at` | text | When Claude Code told the value |
| `usage.<name>.recorded_by` | text | The target repository of the Dispatcher that recorded it, as `owner/name` |
| `hold` | object or `null` | Why nothing new starts after a usage limit or a failed login of Claude, in any Dispatcher with the same token file of Claude. It can still be there after its end |
| `hold.reason` | text | A name from the table of [reasons](#states-and-reasons) |
| `hold.until` | integer or `null` | When it ends, as Unix time in seconds. `null` means that it needs `resume` |
| `hold.recorded_at` | text | When Claude Code told it |
| `hold.recorded_by` | text | The target repository of the Dispatcher that recorded it, as `owner/name` |
| `shared_problem` | text or `null` | Why the [shared record](service.md#files-of-the-dispatcher) of `usage` and `hold` is not usable, where it is, and how to repair it, for a person. Until then nothing new starts |
| `memory` | object | The [memory](configuration.md#the-common-file) that all Dispatchers of this PC share |
| `memory.limit_gb` | integer | The limit of the sum, in GiB |
| `memory.used_gb` | integer or `null` | The sum of the tasks at work now, in GiB. `null` when it is not known |
| `memory.first` | text or `null` | The target repository, as `owner/name`, whose Dispatcher waits for memory and starts before this one |
| `memory.problem` | text or `null` | Why the sum is not known, so that nothing new starts, and how to repair it, for a person |
| `chat` | list | Numbers of the approved issues that had the label `agent:chat` at the last check. Nothing new starts for them |
| `tasks` | list | The tasks with a record, by number. With `status <number>` only that one |
| `tasks[].number` | integer | Number of the issue |
| `tasks[].title` | text | Title of the issue |
| `tasks[].state` | text | A state from the table of [states](#states-and-reasons) |
| `tasks[].kind` | text or `null` | The kind of the reason, from the same table |
| `tasks[].reason` | text | More about the reason, for a person. Can be empty |
| `tasks[].next` | text or `null` | What the developer can do next, for a person |
| `tasks[].wake_at` | time or `null` | When the task goes on by itself |
| `tasks[].elapsed` | number or `null` | Seconds since the start of the last run, or from its start to its end |
| `tasks[].pull` | text or `null` | Address of the pull request |
| `tasks[].runs` | list | The runs of the Worker, oldest first |
| `tasks[].runs[].run` | integer | Number of the run. It is unique in the repository, and names the [folder of the logs](service.md#logs) |
| `tasks[].runs[].started_at` | time | Start of the Worker |
| `tasks[].runs[].ended_at` | time or `null` | End of the Worker. `null` while it runs |
| `tasks[].runs[].seconds` | number or `null` | Duration that Claude Code reported |
| `tasks[].runs[].tokens` | integer or `null` | Tokens of the input, the cache, and the output together |
| `tasks[].runs[].dollars` | number or `null` | Cost that Claude Code estimated. It is not the bill |
| `tasks[].runs[].report` | object or `null` | The [report](worker.md#report) of the Worker |
| `tasks[].runs[].checks` | list or `null` | The results of the verification commands. `null` before all of them have run |
| `tasks[].runs[].checks[].name` | text | Name of the command in the configuration |
| `tasks[].runs[].checks[].result` | text | `成功` (passed), `未確認` (passed, but something was left out), or `失敗` (failed) |
| `tasks[].runs[].checks[].detail` | text | Why it is not `成功`. Can be empty |
| `tasks[].runs[].checks[].first` | text | Why the first run failed, when this is the result of the second. Empty when there was one run |
| `tasks[].runs[].skills` | list of texts | Names of the [skills](worker.md#skills) that the Worker got. Empty when it got none, while it runs, and when it left no result |

### States and reasons

The names are in Japanese, also in the JSON.

| State | Meaning |
|---|---|
| `実行中` | The Worker runs, or is about to start again |
| `検証中` | The verification commands run |
| `公開中` | The Dispatcher pushes and makes the pull request |
| `レビュー待ち` | The pull request waits for the developer |
| `判断待ち` | The developer has to answer something |
| `利用制限待ち` | Waits for the end of a usage limit of Claude |
| `失敗` | Ended without a pull request |
| `停止` | Stopped by the developer |
| `要確認` | The Dispatcher cannot tell what happened, so the developer has to look |
| `完了` | The pull request is merged |

| Kind of reason | State | Meaning |
|---|---|---|
| `一時的な障害` | `失敗` | GitHub or Claude did not answer, more often than `limits.retries` allows. During the retries the task keeps the state `実行中` or `公開中` |
| `検証の失敗` | `失敗` | A verification command failed |
| `時間切れ` | `失敗` | The Worker took longer than `limits.task_minutes` |
| `メモリ不足` | `失敗` | The Worker used more than `limits.memory_gb` |
| `Workerの失敗の報告` | `失敗` | The Worker reported `failed` |
| `変更の不備` | `失敗` | There is no commit, something is not committed, or the branch does not fit the one on GitHub |
| `認証エラー` | `失敗` | Claude refused the token |
| `そのほかの失敗` | `失敗` | Everything else |
| `開発者の判断が必要` | `判断待ち` | The Worker reported `needs_decision` |
| `受け入れ条件がない` | `判断待ち` | The issue has no acceptance criteria |
| `秘密らしい文字列` | `判断待ち` | The changes or the report contain something that looks like a secret |
| `Claudeの利用制限` | `利用制限待ち` | Claude refused because of a usage limit |
| `終わり方が分からない` | `要確認` | The Worker is gone and left no result |
| `記録のないブランチかPRがある` | `要確認` | GitHub has a branch or a pull request of the task, but there is no record of it |
| `停止の操作` | `停止` | `cancel` or `stop --now` |
| `許可の取り消し` | `停止` | The label was removed, or the issue was closed |
| `PRがマージされずに閉じられた` | `停止` | The developer closed the pull request |

## Environment variables

The tests use these two. Nobody else has to set them.

| Variable | Default |
|---|---|
| `AGENT_DISPATCHER_API` | `https://api.github.com/graphql` |
| `AGENT_DISPATCHER_GIT` | `https://github.com/<owner>/<repository>.git` |
