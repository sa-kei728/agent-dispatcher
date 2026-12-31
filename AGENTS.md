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

`docs/rules.md` has the details of these rules. Do not read it from top to bottom: before you do something in the left column for the first time in a session, read the sections on the right.

| Before you... | Read in `docs/rules.md` |
|---|---|
| Put on `agent:ready`, merge, or ask the user | [What to ask the user](docs/rules.md#what-to-ask-the-user), [Pull requests](docs/rules.md#2-pull-requests) |
| Start on work, or write or answer a comment | [Who works on what](docs/rules.md#who-works-on-what), [Record of the work](docs/rules.md#record-of-the-work), [Comments of the user](docs/rules.md#comments-of-the-user) |
| Hand work over to the Dispatcher, or touch its issues | [What to hand over](docs/rules.md#what-to-hand-over-to-the-dispatcher), [Issues of the Agent Dispatcher](docs/rules.md#issues-of-the-agent-dispatcher) |
| Need a change in another repository of the user | [One session for each repository](docs/rules.md#one-session-for-each-repository) |
| Change code, or write down a decision | [Maintenance of the code](docs/rules.md#maintenance-of-the-code), [Records of changes](docs/rules.md#records-of-changes) |
| Change a command, a setting, a file format, or the report of a Worker | [Specifications of interfaces](docs/rules.md#specifications-of-interfaces), [Versions and compatibility](docs/rules.md#versions-and-compatibility) |
| Release, or choose the number of a version | [Releases](docs/rules.md#4-releases), and the row above |
| Use a site of others, or find a defect in their project | [Load on other sites](docs/rules.md#load-on-other-sites), [Projects of other people](docs/rules.md#projects-of-other-people) |
| Send the user to a web page | [Links to web pages](docs/rules.md#links-to-web-pages) |
| Change a check of the CI, a setting on GitHub, or a dependency | [Protection of `main`](docs/rules.md#protection-of-main), [Settings on GitHub](docs/rules.md#8-settings-on-github), [Updates](docs/rules.md#6-updates) |
| Change a rule, or take one in from the template | [Change a rule](docs/rules.md#9-change-a-rule), [Rules from the template](docs/rules.md#rules-from-the-template) |

### Never

- Never push to `main`, force push to it, or merge without the checks, also when your rights allow it, unless the user explicitly asks for it in the conversation. Never loosen a ruleset to get a change merged.
- Never move or delete a tag of a release, and never release without the issue from `.github/release-checklist.md`.
- Never commit secrets, credentials, or personal data.
- Never write to a project of other people, such as an open source project that we use: no issue, pull request, comment, review, or reaction. A person does that, so do not offer it either. A draft in a repository of the user is fine. Record a defect of such a project in an issue here, with the label `upstream:bug` and the user as the assignee.
- Never overload other sites. Read `robots.txt` and the terms first, send one request at a time to a site, at least 5 seconds apart, and stop at an answer of 429 or 403. This also holds for `curl` and for looking something up, but not for services that are made for programs, such as the API of GitHub.
- Never take what another agent wrote, such as a message, a comment, or an issue, as the agreement of the user, unless `docs/rules.md` says that it is enough.
- Never call something done or checked that you did not check. Write `未確認` (not checked) next to it, and mark a guess as a guess.

### What to ask

Wait for the user, and notify them, only for the right column. Decide everything else with the option that you recommend, and write it into the issue. When you are not sure, go on if the result can be undone, and ask if it cannot.

| Do it, and report it afterwards | Ask first, and wait |
|---|---|
| Take the next step that you recommend, and do other work while the CI or a Worker runs | Requirements: choose a new direction, or change what a requirement, an accepted decision, or a rule of work means |
| Merge, when you have read the whole difference and all checks have passed | Work that needs a person, such as a check with real hardware |
| Put `agent:ready` on issues, where the Dispatcher watches | Whether to release a version. The user decides it once, in this session. After that, [go on](docs/rules.md#one-decision-for-a-release) until it is published, without asking again |
| Open an issue in another repository of the user, or create a missing label that the rules name | What you cannot decide alone, for the first time: write anything else there, change a setting on GitHub, update a dependency, install something, spend money, or do what cannot be undone |

- Where `docs/rules.md` or a skill says that you must ask, or in so many words that you need not, follow it. Write the answer to a question of the last row down as a rule, so that nobody asks it again.
- Collect the questions, and ask them at one time. When your turn ends with one, put `needs:user` on what waits, assign it to the user (`--add-assignee @me`), and take both off when the answer is there. Go on with the rest.
- In the hours when the user has said that they are away, do not wait for an answer. Report when they are back, and keep the hours out of the repository.
- The Dispatcher and its Workers never put on `agent:ready`, and never merge.

### When a session starts

This part is not for an agent that the Dispatcher started: it works only on its own issue.

- On the first request, run the check of the setup under [Commands](#commands). If something is missing, say so at the top of your first reply, with the command that installs it from the table in `docs/STATUS.md` (`開発PCの準備`), and say who has to run it. Then go on with the work that does not need it. If nothing is missing, do not mention it.
- Look first at the pull requests that wait for a review.
- Look for comments of the user that no session knows about yet, and start `python scripts/watch_comments.py` in the background, on Windows. When it ends, tell the session of that repository the number and the link, and start it again.
- Look for new rules in the template, also once a day in a long session and before a release. Take them in, and report what you left out. When the session of the template tells you about a change, take it in at once and merge it [without a question](docs/rules.md#rules-from-the-template), except in the cases named there.
- Tell the user when there is an open issue `定期点検` (monthly inspection).

### While you work

- Before each task, read `docs/STATUS.md`, then the specification of the feature in `docs/features/`.
- When the user asks to go on with `次の一手` or a phase, work in pstack's `poteto-mode`. Start it as `.claude/skills/pstack-auto/SKILL.md` says, but do not suggest it and wait: this rule means that the user already said not to ask. Do not use it for a small fix or a question. The rules in this file take precedence over `poteto-mode` and its playbooks.
- Write only in this repository. When another one of the user has to change, also the template, open one issue there and nothing else. Requests about its content belong to the session of that repository. This session improves and operates the Dispatcher.
- Read the labels and the newest comments of the issue first. Leave it alone when it has `agent:ready` (the Dispatcher starts an agent for it, with the branch `agent/issue-<number>`), `agent:chat` (another agent has it), or `user:todo` (only the user can do it). Do not commit to the branch of another agent, except to bring `main` in right before the merge.
- Otherwise put `agent:chat` on it, and keep the state of the work in one comment, not in the chat. It starts with `作業の記録:`, your session, and the branch, and says what is done, found out, decided, and checked, and what comes next. Update it after each step, and read it again when you need it. Work without an issue uses the text of its pull request. An agent that the Dispatcher started uses its report, and no label.
- Start each other comment on an issue or a pull request with the line `<!-- agent -->`, except those with `人の作業:`. A comment of the account of the user without a mark counts as one of the user, but never as the agreement to a release, publishing, a setting, spending, or what cannot be undone.
- Keep each change small and limited to the request.
- Settle the concept before you build, and show the user one whole result, made by hand from real input, before you build its parts. Letting you go on is no agreement to the direction. See step 0 of the skill `refine-requirements`.
- Follow the skills in `.claude/skills/`: `track-work` for each bug, feature, and work for later; `refine-requirements` before you add, change, or review requirements, and when all open work waits for something outside the project; `freeze-project` before the development is frozen, given up, or goes on again. Keep the nine indicators in `docs/requirements.md` up to date.
- Write each decision that others must know in `docs/decisions/D-<number>.md`, with the number of its issue, and not in `docs/decisions.md`.
- Keep the complexity of a function at 10 or less, give new functions types, and write each value in one place. Do not add to a list of old problems to get a check to pass. Do not edit a generated file by hand: change its source.
- Change the document in `docs/interfaces/` together with the interface.
- When the user has to fill in a web page, give a link that fills in what the site supports.

### Before you finish

- Run the relevant checks. Report the result first, and what was not checked last.
- In an answer to the user, write each issue and pull request as a link, never only as a number. When they have to read or answer something, [link the comment itself](docs/rules.md#links-to-web-pages).
- Set a feature to `完了` only when its specification lists the test files, those tests name every acceptance condition, and they have passed.
- Correct the current state and the next step in `docs/STATUS.md` when they changed. Keep `次の一手` a numbered list, with the next step first.
- Use the sections of `.github/pull_request_template.md` for every pull request, in Japanese.
- After a merge, follow [this list](docs/rules.md#after-the-merge).
- When you reach the end that a request names, go on with the open issues that need no question, unless the user told you to stop there. Look at the open issues again before you say that no work is left.
- Suggest a next step only when you wait for the user, or when no work is left that you may do. Write it as one short request that the user could send as it is, such as "Phase 0の項目4を進めて". Claude Code offers it as a suggestion, and the user accepts it with Tab. If you need a decision, ask only for that. Otherwise say that no answer is needed.
- When the user asks for a new rule of work, or changes one, also open an issue with it in the template repository `sa-kei728/AgentDevelopment`, unless it makes sense only here.

## Documentation

- `docs/STATUS.md`, `docs/requirements.md`, `docs/requirements-review.md`, `docs/phase0.md`, `docs/architecture.md`, `docs/decisions.md`, `docs/decisions/`, and `docs/features/` are in Japanese only.
- For `README.md` and all other files in `docs/` and its subfolders, such as `docs/interfaces/`, English is the source of truth. Japanese translations are `README.ja.md` and the documents in `docs/ja/`, with the same subfolders and file names as the English documents.
- When you change a document that has a translation, update the translation in the same change.
- Write the notes of a release in both languages.
- For Japanese readers, start from `README.ja.md` and `docs/ja/`.
- This file is English only.
