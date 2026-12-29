# Agent Instructions

<!-- Keep this file short. Add a rule only when the agent gets something wrong without it. -->

## Project

Agent Dispatcher picks approved GitHub issues of a repository, runs Claude Code on each one in isolation, checks the result, and opens a pull request. It is planned in Python 3.12 for Ubuntu 24.04 and WSL2. The code is in `agent_dispatcher/`. Run it with `python3 -m agent_dispatcher`.

## Start and end of work

- Start: read `docs/STATUS.md`, then the specification of the feature you will work on in `docs/features/`.
- On the first request of a session, run the check under [Commands](#commands). If something is missing, say so at the top of your first reply, with the command that installs it from the table in `docs/STATUS.md` (`開発PCの準備`), and say who has to run it. Then go on with the work that does not need it. If nothing is missing, do not mention it.
- Start, and before each new task: look for new rules in the template, and take them in as `docs/rules.md` says under "Rules from the template". Tell the user what you took in and what you left out. Also look for an open issue `定期点検` (monthly inspection), and tell the user when there is one.
- End: correct the current state and the next step in `docs/STATUS.md` when they changed. Keep `次の一手` a numbered list, with the next step first.

## How far to go without asking

- When the user asks to go on with `次の一手` or a phase, work in pstack's `poteto-mode`. Start it as `.claude/skills/pstack-auto/SKILL.md` says, but do not suggest it and wait: this rule means that the user already said not to ask. Do not use it for a small fix or a question.
- These rules take precedence over `poteto-mode` and its playbooks:
  - Go on without asking: take the next step that you recommend, put `agent:ready` on issues, merge pull requests, and do other work while the CI or a Worker runs. `docs/rules.md` has the conditions under "What to ask the user". Read them before the first label or merge. In short: the account of the user wrote the issue, and it has acceptance criteria within the requirements that exist. You have read the whole difference of the pull request, and its checks have passed. Merge a stack in its order, and make sure that each next pull request then points to `main`. This rule is for you: the Dispatcher and its Workers never label or merge (REQ-051, REQ-052).
  - In the hours when the user has said that they are away, do not wait for an answer. Leave for their return what you have to ask about, and go on with the rest. When they are back, report what you did, what you decided, and what waits. The hours are personal: keep them in the private instructions of the user, not in the repository.
  - Administrators can force push to `main`, push to it directly, and merge without the checks. When you work with such rights, GitHub does not stop you. Never do any of these unless the user explicitly asks for it in the conversation.
  - Rulesets protect `main`. Never switch off, loosen, or bypass one to get a change merged, and change one only when the user agreed to it in the conversation. When a check of the CI is added, renamed, or removed, tell the user that the ruleset has to change too. `docs/rules.md` says more under "Protection of `main`".
  - Stop and ask before you change what a requirement, an accepted decision, or a rule of work means, choose a new direction, release, tag, or publish something, change a setting on GitHub, update a dependency, install something, spend money, write to another repository, or do what cannot be undone. When only a part waits for the user, go on with the rest.
  - Going on does not mean that the user agreed to the direction. Stop and show a whole result as step 0 of `.claude/skills/refine-requirements/SKILL.md` says.
- End each reply with the one next step, written as a short request that the user could send as it is, such as "Phase 0の項目4を進めて". Claude Code offers it as a suggestion, and the user accepts it with Tab. If you need a decision, ask only for that instead.

## Commands

Run the first three on Linux or WSL2, in the repository.

- Check documents: `python3 scripts/check_docs.py`
- Test: `python3 scripts/run_tests.py`. It runs the tests at the same time, and takes names of files, classes, or tests.
- Check complexity, types, and format: `~/.cache/agent-dispatcher-dev/venv/bin/python scripts/check_code.py`. `docs/rules.md` says under "Maintenance of the code" how to install its tools and how to format.
- Check the setup (from Windows): `wsl -d Ubuntu-24.04 -- bash -lc "exec 2>&1; command -v bwrap socat rg node srt claude; grep -l ^sk-ant-oat ~/.config/agent-dispatcher/claude-token"`. It prints seven paths. The last one is missing when the file holds something other than a token, such as the login code from the browser. Never print what is in the token file.
- Check the plugin: `claude plugin list` shows `pstack@pstack-jp` as enabled.

## Working rules

- Keep each change small and limited to the request.
- Settle the concept before you build: who it is for, what they gain, and who judges the result by looking at what. Show the user one whole result, made by hand from real input, before you build its parts. When the user is not happy with the result as a whole, go back to the concept and do not change details. Step 0 of `.claude/skills/refine-requirements/SKILL.md` says more.
- When the user wants to freeze or give up the development, and before a frozen project goes on, follow `.claude/skills/freeze-project/SKILL.md`.
- Before you add or change a requirement, and when you review the requirements, follow `.claude/skills/refine-requirements/SKILL.md`. Keep the nine indicators in `docs/requirements.md` up to date.
- Record each bug, feature, and piece of work that you leave for later as a GitHub issue with the type `Bug`, `Feature`, or `Task`, as `.claude/skills/track-work/SKILL.md` says.
- Leave an issue with the label `agent:ready`, and the pull request from its branch `agent/issue-<number>`, to the Agent Dispatcher. It starts an agent of its own for them, so your work would be done twice. Look at the labels before you start on an issue. You may comment, review, and merge as the other rules say, but do not commit to that branch, except to bring `main` in right before the merge, or open a second pull request. Take such an issue over only when the user asks for it, and remove the label first. This rule is not for the agent that the Dispatcher started for the issue.
- Show who works on what. Before you start on an issue, read its labels and newest comments, and leave it alone when another agent has it. Put the label `agent:chat` on it, with a comment that names your session and the branch. Without an issue, do so on a draft pull request. Put `needs:user` on what waits for an answer of the user, and take it off when the answer is there. Put `user:todo` on an issue that only the user can do and that can wait, with a comment that starts with `人の作業:` and says what to do first and when it becomes possible. Do not start on such an issue. When you merge, say in a comment which session merged it, and what the user agreed to or that no question was needed. `docs/rules.md` says more under "Who works on what". This rule is not for the agent that the Dispatcher started for the issue.
- Several changes are often open at the same time, so do not make each of them add to the same place of a file. Write each decision in a file of its own, `docs/decisions/D-<number>.md`, with the number of its issue and not the next free number. Do not add new decisions to `docs/decisions.md`. `docs/rules.md` says more under "Records of changes".
- Keep the complexity of a function at 10 or less, give new functions types, and write each value in one place. The CI checks the first two and the format, but not the last. `docs/rules.md` says more under "Maintenance of the code".
- When you change what others use, such as a command, a setting, a file format, or the report of a Worker, change its document in `docs/interfaces/` in the same change. `docs/rules.md` lists the documents, and says more under "Specifications of interfaces".
- Set a feature to `完了` only when its specification lists the test files, those tests name every acceptance condition, and they have passed.
- When all open work waits for something outside the project, such as an answer, do not only report the wait. Review the requirements and propose what to do next, as step 7 of `.claude/skills/refine-requirements/SKILL.md` says.
- Use the sections of `.github/pull_request_template.md` for every pull request.
- Run the relevant checks before reporting that work is done. If something was not checked, say so.
- When the user has to fill in a web page, such as the one that creates a token, give a link that fills in as much as the site supports. Look the parameters up in the documentation of the site, and do not guess them. Say what is left to enter by hand. Never put a secret or personal data in a link.
- Never overload other sites, or they may shut us out. Send one request at a time to a site, at least 5 seconds apart, and fewer when the site asks for that. Read its `robots.txt` and its terms before the first request. When it answers 429 or 403, stop, and do not try another way. This holds for every request, also from a script that runs once, from `curl`, and from an agent that looks something up. Only a service that is made for programs, such as the API of GitHub, is used as its documentation says instead. `docs/rules.md` says more under "Load on other sites".
- Never commit secrets, credentials, or personal data.
- `docs/rules.md` lists every rule, and holds the ones for versions, releases, updates, and the settings on GitHub. Read it before you do such work. When a rule or a setting changes, update it in the same change.
- Never move or delete a tag of a release. If something fails after the tag, fix it and use the next version.
- When the user asks for a new rule of work, or changes one, also open a pull request with it in the template repository `sa-kei728/AgentDevelopment`, in words that fit every project. If a rule makes sense only here, say so instead. Do not bring it to other projects yourself: each one takes it in from the template.

## Documentation

- `docs/STATUS.md`, `docs/requirements.md`, `docs/requirements-review.md`, `docs/phase0.md`, `docs/architecture.md`, `docs/decisions.md`, `docs/decisions/`, and `docs/features/` are in Japanese only.
- For `README.md` and all other files in `docs/` and its subfolders, such as `docs/interfaces/`, English is the source of truth. Japanese translations are `README.ja.md` and the documents in `docs/ja/`, with the same subfolders and file names as the English documents.
- When you change a document that has a translation, update the translation in the same change.
- For Japanese readers, start from `README.ja.md` and `docs/ja/`.
- This file is English only.
