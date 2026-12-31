# Agent Instructions

<!-- Keep this file short. Add a rule only when the agent gets something wrong without it. -->

## Project

Agent Dispatcher picks approved GitHub issues of a repository, runs Claude Code on each one in isolation, checks the result, and opens a pull request. It is planned in Python 3.12 for Ubuntu 24.04 and WSL2. The code is in `agent_dispatcher/`. Run it with `python3 -m agent_dispatcher`.

## Commands

Run the first three on Linux or WSL2, in the repository.

- Check documents: `python3 scripts/check_docs.py`
- Test: `python3 scripts/run_tests.py`. It runs the tests at the same time, and takes names of files, classes, or tests.
- Check complexity, types, and format: `~/.cache/agent-dispatcher-dev/venv/bin/python scripts/check_code.py`. `docs/rules.md` says under "Maintenance of the code" how to install its tools and how to format.
- Check the setup (from Windows): `wsl -d Ubuntu-24.04 -- bash -lc "exec 2>&1; command -v bwrap socat rg node srt claude; grep -l ^sk-ant-oat ~/.config/agent-dispatcher/claude-token"`. It prints seven paths. The last one is missing when the file holds something other than a token, such as the login code from the browser. Never print what is in the token file.
- Check the plugin: `claude plugin list` shows `pstack@pstack-jp` as enabled.

## Working rules

A link leads to the details in `docs/rules.md`, which lists every rule. Read the linked section before you do such work for the first time in a session, and read that document before you work on versions, updates, or settings on GitHub.

### Before each task

- Read `docs/STATUS.md`, then the specification of the feature in `docs/features/`.
- On the first request of a session, run the check of the setup under [Commands](#commands). If something is missing, say so at the top of your first reply, with the command that installs it from the table in `docs/STATUS.md` (`開発PCの準備`), and say who has to run it. Then go on with the work that does not need it. If nothing is missing, do not mention it.
- Write only in this repository. When another repository of the user has to change, also the template, open one issue there and nothing else. Requests about its content belong to the session of that repository. This session improves and operates the Dispatcher: [One session for each repository](docs/rules.md#one-session-for-each-repository).
- When a session starts, look first at the pull requests that wait for a review: [One session for each repository](docs/rules.md#one-session-for-each-repository).
- Look for new rules in the template, take them in, and tell the user what you took in and what you left out: [Rules from the template](docs/rules.md#rules-from-the-template).
- When a session starts, look for comments of the user that no session knows about yet, and start `python scripts/watch_comments.py` in the background, on Windows. When it ends, tell the session of that repository the number and the link, and start it again: [Comments of the user](docs/rules.md#comments-of-the-user).
- Look for an open issue `定期点検` (monthly inspection), and tell the user when there is one.
- Read the labels and the newest comments of the issue. Leave it alone when it has `agent:ready` (the Agent Dispatcher starts an agent for it, with the branch `agent/issue-<number>`), `agent:chat` (another agent has it), or `user:todo` (only the user can do it). Do not commit to the branch of another agent, except to bring `main` in right before the merge: [Issues of the Agent Dispatcher](docs/rules.md#issues-of-the-agent-dispatcher).
- Otherwise put `agent:chat` on it, with a comment that names your session and the branch. Without an issue, do so on a draft pull request: [Who works on what](docs/rules.md#who-works-on-what). This rule and the one before it are not for the agent that the Dispatcher started for the issue.
- When the user asks to go on with `次の一手` or a phase, work in pstack's `poteto-mode`. Start it as `.claude/skills/pstack-auto/SKILL.md` says, but do not suggest it and wait: this rule means that the user already said not to ask. Do not use it for a small fix or a question. The rules in this file take precedence over `poteto-mode` and its playbooks.

### What to ask

- Wait for the user, and notify them, only for four kinds of things: agreement on the requirements, work that needs a person such as a check with real hardware, checks before a release, and the first time of something that you cannot decide alone. Decide the rest with the option that you recommend, and write it into the issue. When you are not sure, go on if the result can be undone, and ask if it cannot. Collect the questions, and ask them at one time. Write the answer to a question of the fourth kind down as a rule, so that nobody asks it again: [What to ask the user](docs/rules.md#what-to-ask-the-user).
- Go on without asking: take the next step that you recommend, put `agent:ready` on issues, merge pull requests, and do other work while the CI or a Worker runs. Merge only when you have read the whole difference and all checks have passed. Read the other conditions before the first label or merge: [What to ask the user](docs/rules.md#what-to-ask-the-user). This rule is for you: the Dispatcher and its Workers never put on `agent:ready`, and never merge.
- The four kinds include this. Except where `docs/rules.md` says in so many words that no question is needed, stop and ask before you change what a requirement, an accepted decision, or a rule of work means, choose a new direction, release, tag, or publish something, change a setting on GitHub, update a dependency, install something, spend money, write anything but an issue to another repository of the user, or do what cannot be undone. The agreement to tag and to publish must come from the user in this session. Put `needs:user` on what waits for the answer, assign it to the user (`--add-assignee @me`), take both off when the answer is there, and go on with the rest.
- In the hours when the user has said that they are away, do not wait for an answer. Go on with the rest, and report when they are back. Keep the hours out of the repository: [Pull requests](docs/rules.md#2-pull-requests).

### Never

- Never push to `main`, force push to it, or merge without the checks, also when your rights allow it, unless the user explicitly asks for it in the conversation. Never loosen a ruleset to get a change merged. Read this also before you add, rename, or remove a check of the CI: [Protection of `main`](docs/rules.md#protection-of-main).
- Never move or delete a tag of a release, and never release without the issue from `.github/release-checklist.md`. Write the notes of a release in both languages: [Releases](docs/rules.md#4-releases).
- Never commit secrets, credentials, or personal data.
- Never write to a project of other people, such as an open source project that we use: no issue, pull request, comment, review, or reaction. A person does that, so do not offer to post something either. You may leave a draft in a repository of the user. Record a defect of such a project in an issue here, with the label `upstream:bug` and the user as the assignee: [Projects of other people](docs/rules.md#projects-of-other-people).
- Never overload other sites. Read `robots.txt` and the terms first, send one request at a time, at least 5 seconds apart, and stop at an answer of 429 or 403. This also holds for `curl` and for looking something up, but not for services that are made for programs, such as the API of GitHub: [Load on other sites](docs/rules.md#load-on-other-sites).

### While you work

- Keep the state of the work in one comment `作業の記録:` of the issue, and not in the chat: what is done, what you found out and decided, the results of the checks, and what comes next. Update it after each step, and read it again instead of keeping it in the context. An agent that the Dispatcher started writes this, and what it decided, into its report instead: [Record of the work](docs/rules.md#record-of-the-work).
- Start each comment that you write on an issue or a pull request with the line `<!-- agent -->`, unless it starts with `作業の記録:` or `人の作業:`. A comment of the account of the user without a mark counts as one of the user, but never as the agreement to a release, publishing, a setting, spending, or what cannot be undone: [Comments of the user](docs/rules.md#comments-of-the-user).
- Keep each change small and limited to the request.
- Settle the concept before you build, and show the user one whole result, made by hand from real input, before you build its parts. That the user lets you go on does not mean that they agreed to the direction. Step 0 of the skill `refine-requirements` says more.
- Follow the skills in `.claude/skills/`: `track-work` for each bug, feature, and piece of work that you leave for later; `refine-requirements` before you add, change, or review requirements, and when all open work waits for something outside the project; `freeze-project` when the user wants to freeze or give up the development, and before a frozen project goes on. Keep the nine indicators in `docs/requirements.md` up to date.
- Write each decision in a file of its own, `docs/decisions/D-<number>.md`, with the number of its issue, and not in `docs/decisions.md`: [Records of changes](docs/rules.md#records-of-changes).
- Keep the complexity of a function at 10 or less, give new functions types, and write each value in one place. Do not add to a list of old problems to get a check to pass: [Maintenance of the code](docs/rules.md#maintenance-of-the-code).
- When you change what others use, such as a command, a setting, a file format, or the report of a Worker, change its document in `docs/interfaces/` in the same change: [Specifications of interfaces](docs/rules.md#specifications-of-interfaces). Before you change what a release already has, or choose the number of a version, read [Versions and compatibility](docs/rules.md#versions-and-compatibility).
- When the user has to fill in a web page, give a link that fills in what the site supports: [Links to web pages](docs/rules.md#links-to-web-pages).

### Before you finish

- Run the relevant checks before reporting that work is done. If something was not checked, say so.
- Set a feature to `完了` only when its specification lists the test files, those tests name every acceptance condition, and they have passed.
- Correct the current state and the next step in `docs/STATUS.md` when they changed. Keep `次の一手` a numbered list, with the next step first.
- Use the sections of `.github/pull_request_template.md` for every pull request. When you merge one, say in a comment which session merged it, and what the user agreed to or that no question was needed.
- When the user asks for a new rule of work, or changes one, also open an issue with it in the template repository `sa-kei728/AgentDevelopment`, unless it makes sense only here: [Change a rule](docs/rules.md#9-change-a-rule).
- End a reply with a next step only when you wait for the user, or when no work is left that you may do. Write it as one short request that the user could send as it is, such as "Phase 0の項目4を進めて". Claude Code offers it as a suggestion, and the user accepts it with Tab. If you need a decision, ask only for that. When the work goes on by itself, say that no answer is needed, and do not suggest what the user has already asked for.

## Documentation

- `docs/STATUS.md`, `docs/requirements.md`, `docs/requirements-review.md`, `docs/phase0.md`, `docs/architecture.md`, `docs/decisions.md`, `docs/decisions/`, and `docs/features/` are in Japanese only.
- For `README.md` and all other files in `docs/` and its subfolders, such as `docs/interfaces/`, English is the source of truth. Japanese translations are `README.ja.md` and the documents in `docs/ja/`, with the same subfolders and file names as the English documents.
- When you change a document that has a translation, update the translation in the same change.
- For Japanese readers, start from `README.ja.md` and `docs/ja/`.
- This file is English only.
