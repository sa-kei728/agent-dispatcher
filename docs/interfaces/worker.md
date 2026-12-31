# Worker

[日本語](../ja/interfaces/worker.md)

What the Dispatcher and a Worker agree on: what the Worker gets, what it has to leave behind, and its report. A Worker is Claude Code for one task, in a sandbox. Another agent could take its place if it keeps to this document. The code is in `agent_dispatcher/worker.py` and `agent_dispatcher/loop.py`.

## What a Worker gets

It starts at the top of a clone of the target repository, on the branch `agent/issue-<number>`. The rules, settings, and skills of that repository are in force, but not those of the user.

### Files

They are in a folder that it can only read. The instructions name their places.

| File | Content |
|---|---|
| `prompt.txt` | The [instructions](#instructions) |
| `issue.md` | Title and text of the issue |
| `comments.md` | Comments of the approvers on the issue, and the number of comments from other people |
| `issues.md` | Numbers and titles of the open issues that approvers wrote |
| `review.md` | What the approvers wrote in the review of the pull request. The instructions name it only when there is something |
| `default.bundle` | Git bundle with newer commits from GitHub, when there are any. They are already fetched when the Worker starts |
| `skills/` | The instructions of [skills](#skills), when this task gets them |

### Environment

Nothing comes from the session of the user. A verification command gets the same variables, but not the token.

| Variable | Value |
|---|---|
| `HOME` | The home folder of the user. It looks empty, except for the places that the configuration allows |
| `PATH` | That of the Dispatcher, and `~/.local/bin` |
| `LANG` | `C.UTF-8` |
| `TMPDIR` | Folder for temporary files of this task |
| `XDG_CACHE_HOME` | Folder for caches of this task |
| `CLAUDE_CONFIG_DIR` | Settings of Claude Code for this task |
| `CLAUDE_CODE_OAUTH_TOKEN` | A stand-in. The sandbox puts in the token on the way to Claude |

It can reach only Claude and the [allowed hosts](configuration.md#sandbox), and change only its work folder and the allowed places. `gh` and `git push` do not work.

## Instructions

The instructions are in Japanese. They ask the Worker to:

- check the acceptance criteria before anything else, follow the rules of the repository, implement, test, and commit everything to the branch
- wait for nobody, because nobody answers: neither with a question, nor with the suggestion of a skill that starts many agents
- stop and report `needs_decision` when a requirement or an acceptance criterion would have to change its meaning, or when the developer has to decide
- change nothing under `.github/workflows/`, because GitHub refuses the push. When the acceptance criteria need such a change, report `needs_decision`, and say which file has to change and how. When they do not, finish without it, and write it into `follow_ups`
- write the pull request, what it did not check, and what else it found, into the [report](#report)
- commit before long tests, start nothing new from 10 minutes before the time limit on (with a limit below 20 minutes, from its half on), and report what is there. The instructions name the start of this run, [`limits.task_minutes`](configuration.md#limits), and the end

Some starts add to that:

| Start | What is added |
|---|---|
| The task ran before | Look at the changes that are already in the branch. The newest default branch is `origin/<default branch>`: take it in when it conflicts. Do not rewrite commits |
| The branch moved on GitHub, and the Dispatcher could not merge it | Merge `origin/agent/issue-<number>` before any other work |
| There is a pull request with a review | Add commits that answer `review.md` |
| The last commits that the Dispatcher took changed workflows | The names of the files. Remove the change before any other work, also from the commits in between. Only for this, commits that are not on GitHub may be made again. When the change is needed, merge `origin/<default branch>` if it is there, and report `needs_decision` if not |
| The Worker was interrupted | Only this: go on in the same session, with the same instructions and the same form of the report, and the times of the new run. The row about workflows holds here too |

### Skills

The setting [`skills`](configuration.md#general) decides which tasks get the instructions of two skills of [pstack-jp](https://github.com/sa-kei728/pstack-jp). They are copies in this repository, because a Worker cannot read the plugins of the user. The instructions then name each file, and when to read and follow it:

| File | When |
|---|---|
| `skills/tdd.md` | Before the Worker fixes a bug that a cheap local test can reproduce |
| `skills/benchmark-checklist.md` | Before it reports a measured value |

An interrupted Worker that goes on in the same session keeps what it got at the start, also when the setting has changed.

## What a Worker leaves behind

With the outcome `done`, the Dispatcher looks at the branch, and not only at the report. Anything else than this is the failure `変更の不備`:

- The branch has at least one new commit.
- Nothing is left that is not committed.
- The commits that were already pushed are still in it.
- No commit of the task changes a file under `.github/workflows/`, not even when a later one takes the change back. What only comes from GitHub with a merge does not count.

With another outcome, everything stays in the work folder for the next run.

## Report

The last answer is a JSON object. Claude Code gets its schema with `--json-schema`, and puts the report into the field `structured_output` of its last line. All fields are required, and no others are allowed. A report in another form is the failure `そのほかの失敗`.

| Field | Type | Meaning |
|---|---|---|
| `outcome` | text | `done` (changed something), `needs_decision` (the developer has to decide), or `failed` (could not do it) |
| `summary` | text | What was done, or why not |
| `pull_request` | object or `null` | The pull request, in the form that the target repository asks for. With `null`, the title of the issue and `summary` take its place |
| `pull_request.title` | text | Title |
| `pull_request.body` | text | Text |
| `questions` | list of texts | What the developer has to decide. They go into the comment on the issue |
| `unverified` | list of texts | What was not checked, and why. It goes to the top of the pull request |
| `follow_ups` | list of objects | Work outside of the task that the Worker found. The Dispatcher makes [issues](github.md#issues-from-a-worker) of it |
| `follow_ups[].type` | text | `Bug`, `Feature`, or `Task` |
| `follow_ups[].title` | text | Title |
| `follow_ups[].body` | text | Text, with the sections of the issue form of the target repository |
