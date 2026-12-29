# GitHub

[日本語](../ja/interfaces/github.md)

What the Dispatcher reads and writes in the target repository. People, other agents, and scripts that work in the same repository can rely on it. The code is in `agent_dispatcher/tasks.py`, `agent_dispatcher/publish.py`, `agent_dispatcher/github.py`, and `agent_dispatcher/add.py`.

## Permissions

The token is a fine-grained token for the target repository only.

| Permission | For `check` and `plan` | For `run` |
|---|---|---|
| Contents | read | write |
| Issues | read | write |
| Pull requests | read | write |

`add` reads the labels of the repository, and needs write access to Issues to create the missing ones.

## Labels

The Dispatcher reads these labels of an issue. It never puts a label on an issue, or takes one off. Only the command `add` creates labels in the repository: those of the table, `needs:user`, and `user:todo`, as far as they are missing, after the developer agreed. It never changes one that exists.

| Label | Meaning |
|---|---|
| `agent:ready` | An approver allows the Dispatcher to work on the issue, with its title and text as they are now |
| `priority:high` | Starts before issues without a label for the priority |
| `priority:low` | Starts after them |
| `agent:chat` | An agent in a chat session works on the issue. The Dispatcher starts no Worker for it until the label is gone. A Worker that runs already goes on |

[F01](../features/F01-task-selection.md) (Japanese) has all conditions for a start. The agents in chat sessions set `agent:chat`, as [Who works on what](../rules.md#who-works-on-what) says. The Dispatcher ignores their other labels, such as `needs:user`.

## What people can do

Only what an approver does or writes counts for the first two.

- **Add `agent:ready`:** the task starts when its conditions are met.
- **Take `agent:ready` off and add it again:** a task that waits for a review or an answer, failed, or was stopped goes on from its last changes. The Worker gets the comments of the approvers on the issue and on the pull request. After a change of the title or the text, this is needed too.
- **Take `agent:ready` off, or close the issue, while the Worker runs:** the Worker stops.
- **Set another issue as "blocked by":** the task starts only when that issue is closed as completed. One that was closed as not planned or as a duplicate still blocks it. `agent:ready` can be on both from the start.
- **Merge the pull request:** the task is done. The Dispatcher never merges.
- **Close the pull request:** the task stops.
- **Push to the branch, or press "Update branch":** allowed. The next run takes the commits in. Never force push there: the task then fails.

## Branch

Each task has the branch `agent/issue-<number>`. The Dispatcher pushes only to such branches, and never overwrites one. When it finds one that it has no record of, it does not start the task.

## Pull request

A task has one pull request, from its branch to the default branch. A later run adds commits to the same one.

- **Title:** from the [report](worker.md#report). The Dispatcher does not change it later.
- **Text:** a section of the Dispatcher, then the text from the report. A text of more than 50,000 characters is cut. When that text does not close the issue, `Closes #<number>` is added at its end.

The section stands between `<!-- agent-dispatcher:begin -->` and `<!-- agent-dispatcher:end -->`. An update writes only this section again, so people can edit the rest. It has these parts, in this order, and leaves out the ones without content:

| Part | Content |
|---|---|
| `要求を定めたファイルを変えています` | The changed files of `requirement_files` |
| `未確認` | Verification commands that did not pass completely, and what the Worker did not check |
| `1回目に失敗し、やり直しで通った検証` | Verification commands that passed only in the second run, and why the first one failed |
| `Dispatcherが、隔離の中で実行した結果です。` | Table with the result of each verification command |
| `登録していない課題` | Work that the Worker found, beyond the first 5 |

## Comments

The Dispatcher writes one comment on the issue each time that a task gets the state `判断待ち`, `失敗`, or `要確認`:

```text
<!-- agent-dispatcher <time> -->
**<state>**: <kind of reason>

> <reason>

次にできること: <what the developer can do next>
```

- [States and reasons](cli.md#states-and-reasons) lists the names. The part with the reason is left out when there is none.
- `<!-- agent-dispatcher` at the start marks a comment of the Dispatcher, because it writes with the account of the token.

## Issues from a Worker

The Dispatcher makes an issue of each entry of `follow_ups` in the report, up to 5 for each run that ends with a pull request.

- It has the type, the title, and the text from the report. The end of the text names the task that it was found in, and says that an AI found it.
- It has no label. An approver decides whether to add `agent:ready`.
- When an open issue has the same title, no second one is made.

## What never goes to GitHub

- Logs, and the places of folders on this computer. The Dispatcher takes them out of the texts.
- Secrets. When the changes or the texts contain something that looks like one, nothing is sent, and the task gets the state `判断待ち`. The comment names only the kind and the place.
