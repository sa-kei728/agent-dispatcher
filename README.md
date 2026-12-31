# Agent Dispatcher

[日本語](README.ja.md)

> Picks the GitHub issues that you approved, lets Claude Code work on each one in isolation, checks the result, and opens a pull request.

## Overview

For developers who use Claude Code and want to decide on requirements and reviews, not start every task by hand.

- **You decide.** Only issues with your label `agent:ready` start. It never adds the label or merges by itself.
- **It checks.** The Dispatcher runs your tests itself and does not trust the report of the agent. What was not checked is at the top of the pull request.
- **It isolates.** Each agent sees only its own copy of the repository. It gets no GitHub credentials, and only the hosts that you allow.
- **It stops when it should:** at a question, a failed check, a time or memory limit, or a limit of Claude. Then it says on the issue what you can do.

**Status:** under development. Its pull requests for more than 70 issues of real development have been merged, so far only for its own developer.

## Getting Started

You need Ubuntu 24.04, or Windows 11 with WSL2, and a Claude subscription. Follow [Install and Run](docs/install.md).

## Development

Run these on Linux or WSL2:

```sh
python3 scripts/run_tests.py    # all tests, at the same time
python3 scripts/check_docs.py   # links and consistency of the documents
```

Instructions for coding agents are in [AGENTS.md](AGENTS.md).

## Documentation

- [Install and run](docs/install.md)
- Specifications: [command line](docs/interfaces/cli.md), [configuration](docs/interfaces/configuration.md), [service and files](docs/interfaces/service.md), [Worker](docs/interfaces/worker.md), [GitHub](docs/interfaces/github.md)
- [Rules of development and maintenance](docs/rules.md), [reporting a vulnerability](SECURITY.md)
- [Development tools](docs/tools.md)
- [Agent harness](docs/harness.md)
- In Japanese only: [status](docs/STATUS.md), [requirements](docs/requirements.md), [architecture](docs/architecture.md), [decisions](docs/decisions.md)

## License

Not decided yet. Until then, no license to reuse this project is given. The files in `agent_dispatcher/skills/` are copies from [pstack-jp](https://github.com/sa-kei728/pstack-jp), under the [MIT license](agent_dispatcher/skills/LICENSE).
