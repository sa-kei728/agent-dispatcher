"""The command line."""

import argparse
import json
import os
import sys
from datetime import UTC, datetime

from agent_dispatcher import config as configuration
from agent_dispatcher.github import API, GitHub, GitHubError
from agent_dispatcher.store import Store, StoreError
from agent_dispatcher.tasks import make_plan


def connect(config):
    return GitHub(configuration.read_token(config.github_token_file), config.repository,
                  os.environ.get("AGENT_DISPATCHER_API", API))  # fmt: skip


def show_plan(plan):
    print("次に始めるタスク" if plan.start else "いま始めるタスクはありません")
    for place, issue in enumerate(plan.start, 1):
        print(f"  {place}. #{issue.number} {issue.title}")
    if plan.waiting or plan.hold:
        print(f"空きを待つタスク({plan.hold})")
        for issue in plan.waiting:
            print(f"  #{issue.number} {issue.title}")
    if plan.refused:
        print("始めないタスク")
        for issue, reason in plan.refused:
            print(f"  #{issue.number} {issue.title}\n      {reason}")


def plan_command(config, args):
    store = Store(config.state_dir / "state.db", read_only=True)
    try:
        plan = make_plan(
            connect(config).snapshot(), store.records(), config, datetime.now(UTC),
            store.start_times(), store.fact("usage", {}), store.fact("paused", False),
        )  # fmt: skip
    finally:
        store.close()
    if args.json:
        brief = lambda issue: {"number": issue.number, "title": issue.title}  # noqa: E731
        answer = {
            "start": [brief(issue) for issue in plan.start],
            "waiting": [brief(issue) for issue in plan.waiting],
            "refused": [brief(issue) | {"reason": reason} for issue, reason in plan.refused],
            "hold": plan.hold,
        }
        print(json.dumps(answer, ensure_ascii=False, indent=2))
    else:
        show_plan(plan)
    return 0


def parser():
    top = argparse.ArgumentParser(prog="agent-dispatcher", description="許可したGitHubのIssueを、Claude Codeに任せる")
    top.add_argument("--config", help="設定の名前か、ファイルの場所")
    commands = top.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="次に始めるタスクと、始めないタスクの理由を表示する。何も変えない")
    plan.add_argument("--json", action="store_true", help="JSONで表示する")
    plan.set_defaults(run=plan_command)
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.run(configuration.load(configuration.find(args.config)), args)
    except configuration.ConfigError as error:
        print(error, file=sys.stderr)
        return 2
    except (GitHubError, StoreError) as error:
        print(error, file=sys.stderr)
        return 1
