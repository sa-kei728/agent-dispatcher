"""The command line."""

import argparse
import contextlib
import json
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from typing import Any

from agent_dispatcher import config as configuration
from agent_dispatcher import github as remote
from agent_dispatcher.add import AddError, prepare, start_service
from agent_dispatcher.github import GitHubError
from agent_dispatcher.lock import Lock
from agent_dispatcher.loop import Dispatcher, say
from agent_dispatcher.memory import Memory
from agent_dispatcher.shared import STOP, WINDOWS, Known, Shared
from agent_dispatcher.store import Store, StoreError
from agent_dispatcher.tasks import CHAT, READY, Plan, Room, make_plan
from agent_dispatcher.worker import PROGRAMS, Check, IsolationError, Workers, program, read_events, version
from agent_dispatcher.workspace import Workspaces

CHECK = 0  # no issue has this number, so check can use its folders
# The forms of the JSON. Each command has its own, so that a change of one leaves the readers of the other alone.
# docs/interfaces/cli.md says when a number goes up.
PLAN_FORMAT = 1
STATUS_FORMAT = 1
FAILURES = (AddError, GitHubError, StoreError, IsolationError, OSError, subprocess.SubprocessError)


@contextlib.contextmanager
def opened(config, read_only=False):
    store = Store(config.state_dir / "state.db", read_only)
    try:
        yield store
    finally:
        store.close()


def connect(config):
    return remote.connect(configuration.read_token(config.github_token_file), config.repository)


def show_json(answer):
    print(json.dumps(answer, ensure_ascii=False, indent=2))


# plan


def local_time(value: float | str) -> str:
    at = datetime.fromisoformat(value) if isinstance(value, str) else datetime.fromtimestamp(value)
    return f"{at.astimezone():%m-%d %H:%M}"


def show_known(known: Known) -> None:
    """Print what all Dispatchers with the same token know about the limits of Claude."""

    def source(entry: dict[str, Any]) -> str:
        return f"{local_time(entry['recorded_at'])}に{entry['recorded_by']}が記録"

    for name, used in known.usage.items():
        print(f"  Claudeの{name}: {used['percent']:.0f}%({local_time(used['resets_at'])}に解除、{source(used)})")
    if known.hold:
        print(f"  新しい起動を止めている理由: {known.hold['reason']}({source(known.hold)})。直ったら`resume`する")
    if known.problem:
        print(f"  新しい起動を止めている理由: {known.problem}")


def look_at_memory(config: configuration.Config, shared: Shared) -> Room:
    return Memory(config, configuration.load_common().memory_gb, shared).look()


def described_room(room: Room) -> dict[str, Any]:
    """Return the memory of the PC for the JSON."""
    return {"limit_gb": room.limit, "used_gb": room.used, "first": room.first, "problem": room.problem}


def show_room(room: Room, known: Known) -> None:
    """Print the memory that all Dispatchers of the PC share."""
    print(f"  全体のメモリ: {'不明' if room.used is None else room.used}/{room.limit} GB")
    if room.first:
        print(f"  全体のメモリの空きを先に待っている対象リポジトリ: {room.first}")
    if room.problem and room.problem != known.problem:
        print(f"  新しい起動を止めている理由: {room.problem}")


def show_plan(plan: Plan, known: Known, room: Room) -> None:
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
    show_known(known)
    show_room(room, known)


def current_plan(config: configuration.Config) -> tuple[Plan, Known, Room]:
    with opened(config, read_only=True) as store:
        shared = Shared(config, store)
        snapshot, known, room = connect(config).snapshot(), shared.known(), look_at_memory(config, shared)
        plan = make_plan(
            snapshot,
            store.records(),
            config,
            datetime.now(UTC),
            store.start_times(),
            known,
            store.fact("paused", False),
            room,
        )
        return plan, known, room


def plan_command(config, args):
    plan, known, room = current_plan(config)
    if args.json:

        def brief(issue):
            return {"number": issue.number, "title": issue.title}

        show_json({
            "format": PLAN_FORMAT,
            "start": [brief(issue) for issue in plan.start],
            "waiting": [brief(issue) for issue in plan.waiting],
            "refused": [brief(issue) | {"reason": reason} for issue, reason in plan.refused],
            "hold": plan.hold, "usage": known.usage, "stop": known.hold, "shared_problem": known.problem,
            "memory": described_room(room),
        })  # fmt: skip
    else:
        show_plan(plan, known, room)
    return 0


# check


@contextlib.contextmanager
def check_folder(config):
    """An empty work folder with the same rules as the one of a task."""
    work = config.state_dir / "work" / str(CHECK)
    shutil.rmtree(work, ignore_errors=True)
    for name in ("repo", "tmp", "cache", "claude"):
        (work / name).mkdir(mode=0o700, parents=True)
    try:
        yield work
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_programs(config):
    for name in PROGRAMS:
        program(name)
    return f"Claude Code {version('claude')}、srt {version('srt')}"


def check_systemd(config):
    Workers(config).running(CHECK)
    return "ユーザーのsystemdが動いている"


def check_isolation(config):
    with check_folder(config) as work:
        Workers(config).probe(CHECK, work)
    return "禁止した操作が、中からできない"


def check_github(config):
    snapshot = connect(config).snapshot()
    return f"{config.repository}の開いているIssue {len(snapshot.issues)}件を読めた"


def check_claude(config):
    """Ask Claude for one word, in the sandbox, with the masked token."""
    workers = Workers(config)
    with check_folder(config) as work:
        prompt = workers.input(CHECK) / "prompt.txt"
        prompt.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        prompt.write_text("Reply with the word OK and nothing else.", encoding="utf-8")
        inside = f"cd repo && {workers.claude(prompt, '--model', 'haiku')}"
        output = work / "tmp" / "answer"
        with open(output, "w", encoding="utf-8") as file:
            subprocess.run(
                workers.command(CHECK, work, inside), cwd=work, stdout=file, stderr=subprocess.DEVNULL, timeout=120
            )
        results = [event for event in read_events(output) if event.get("type") == "result"]
    if not results or results[-1].get("is_error"):
        raise OSError(str(results[-1].get("result")) if results else "Claude Codeが返事をしませんでした")
    return "隔離の中のClaude Codeから返事が来た"


CHECKS = (("プログラム", check_programs), ("systemd", check_systemd), ("隔離", check_isolation),
          ("GitHub", check_github), ("Claude", check_claude))  # fmt: skip


def failed_checks(config, checks, show):
    """Run the checks in order. The later ones need the first two."""
    failed = 0
    for number, (name, check) in enumerate(checks):
        try:
            show(f"OK {name}: {check(config)}")
        except (configuration.ConfigError, *FAILURES) as error:
            failed += 1
            show(f"NG {name}: {error}")
            if number < 2:
                show("残りは確かめていません")
                break
    return failed


def check_command(config, args):
    print(f"OK 設定: {config.repository}")
    return 1 if failed_checks(config, CHECKS, print) else 0


# add


def add_command(config: None, args: argparse.Namespace) -> int:
    """Prepare a repository, and start its service only when every check passed."""
    name, made = prepare(args.repository, args.config)
    if check_command(made, args):
        print("サービスは起動していません。NGを直してから、同じコマンドをもう一度実行してください")
        return 1
    show_plan(*current_plan(made))
    start_service(name)
    return 0


# run, stop, and the other operations


def run_command(config, args):
    with Lock(config.state_dir) as lock:
        if not lock.take():
            raise StoreError(f"{config.repository}のDispatcherは、もう動いています")
        github = connect(config)
        configuration.read_token(config.claude_token_file)
        memory_gb = configuration.load_common().memory_gb
        # Without network the Dispatcher still starts and waits, so it does not check GitHub and Claude here.
        if failed_checks(config, CHECKS[:3], say):
            return 1
        with opened(config) as store:
            say(f"{config.repository}のDispatcherを始めます")
            workspaces, workers = Workspaces(config, github.token), Workers(config)
            Dispatcher(config, store, github, workspaces, workers, memory_gb).run(args.once)
            say("Dispatcherを終わります")
    return 0


def is_running(config):
    if not config.state_dir.exists():
        return False
    with Lock(config.state_dir) as lock:
        return not lock.is_free()


def stop_command(config, args):
    with opened(config) as store:
        if args.now:
            stopped = Dispatcher.request_stop(store, Workers(config))
            print(f"停止するWorker: {'、'.join(f'#{number}' for number in stopped) or 'なし'}")
        if is_running(config):
            store.set_fact("stopping", True)
            print("新しいタスクを始めません。動いているWorkerが終わると、Dispatcherも終わります")
        else:
            print("Dispatcherは動いていません")
    return 0


def pause_command(config, args):
    with opened(config) as store:
        if args.command == "resume":
            # The developer has looked at the limit or the login of Claude. The usage may be of an earlier plan, and only a new
            # Worker can tell (F06-10). First of all, because nothing may change when the shared file is not usable.
            Shared(config, store).forget([STOP] if store.fact("paused", False) else [STOP, *WINDOWS])
        store.set_fact("paused", args.command == "pause")
    print("新しいタスクの開始を止めました" if args.command == "pause" else "新しいタスクの開始を再開しました")
    return 0


def cancel_command(config, args):
    with opened(config) as store:
        if not Dispatcher.request_stop(store, Workers(config), args.number):
            raise StoreError(f"#{args.number}のWorkerは動いていません")
    print(f"#{args.number}のWorkerを止めます。変更は{config.state_dir / 'work' / str(args.number)}に残ります")
    return 0


def retry_command(config, args):
    with opened(config) as store:
        store.retry(args.number, datetime.now(UTC))
    print(f"#{args.number}を、次の確認で始めます。Issueに{READY}が付いていて、許可の後に変わっていないことが条件です")
    return 0


def discard_command(config, args):
    with opened(config) as store:
        store.discard(args.number)
    # A Dispatcher that starts the task again at this moment makes a new folder or fails, but never loses work.
    Workspaces(config, None).remove(args.number)
    shutil.rmtree(Workers(config).input(args.number), ignore_errors=True)
    print(f"#{args.number}の作業領域と記録を捨てました。ログと、GitHubのブランチとPRは残ります")
    return 0


# status and logs


def describe_run(row):
    number, started, ended, result = row
    result = result or {}
    tokens = result.get("tokens") or {}
    counts = [value for name, value in tokens.items() if name.endswith("input_tokens") or name == "output_tokens"]
    return {
        "run": number, "started_at": started, "ended_at": ended, "seconds": result.get("seconds"),
        "tokens": sum(counts) if counts else None, "dollars": result.get("dollars"), "report": result.get("report"),
        "checks": result.get("checks"), "skills": result.get("skills") or [],
    }  # fmt: skip


def describe_task(config, record, rows):
    elapsed = None
    if rows:
        started, ended = (datetime.fromisoformat(value) if value else None for value in rows[-1][1:3])
        elapsed = ((ended or datetime.now(UTC)) - started).total_seconds()
    return {
        "number": record.issue, "title": record.title, "state": record.state,
        "kind": record.kind and record.kind.label, "reason": record.reason,
        "next": record.kind and record.kind.next_step, "wake_at": record.wake_at and record.wake_at.isoformat(),
        "elapsed": elapsed, "pull": record.pull and f"https://github.com/{config.repository}/pull/{record.pull}",
        "runs": [describe_run(row) for row in rows],
    }  # fmt: skip


def shown(value, pattern):
    return "不明" if value is None else pattern.format(value)


def show_summary(answer: dict[str, Any], known: Known, room: Room) -> None:
    """Print what `status` tells about the Dispatcher as a whole."""
    paused = "(一時停止中)" if answer["paused"] else ""
    print(f"{answer['repository']}: {'動いています' if answer['running'] else '動いていません'}{paused}")
    show_known(known)
    show_room(room, known)
    if answer["chat"]:
        print(
            f"  {CHAT}が付いている(新しく始めない。動いているものは続ける): {'、'.join(f'#{number}' for number in answer['chat'])}"
        )


def status_command(config, args):
    with opened(config, read_only=True) as store:
        records = store.records()
        if args.number is not None and args.number not in records:
            raise StoreError(f"#{args.number}の記録はありません")
        chosen = [record for number, record in sorted(records.items()) if args.number in (None, number)]
        shared = Shared(config, store)
        known, room = shared.known(), look_at_memory(config, shared)
        answer = {
            "format": STATUS_FORMAT,
            "repository": config.repository, "running": is_running(config), "paused": store.fact("paused", False),
            "usage": known.usage, "hold": known.hold, "shared_problem": known.problem, "chat": store.fact("chat", []),
            "memory": described_room(room),
            "tasks": [describe_task(config, record, store.results(record.issue)) for record in chosen],
        }  # fmt: skip
    if args.json:
        show_json(answer)
        return 0
    show_summary(answer, known, room)
    for task in answer["tasks"]:
        minutes = shown(task["elapsed"] and task["elapsed"] / 60, "{:.0f}分")
        print(f"#{task['number']} {task['title']}\n  {task['state']}、経過{minutes}、PR: {task['pull'] or 'なし'}")
        if task["kind"]:
            print(f"  理由: {task['kind']}")
        if args.number is not None and task["reason"]:
            print("\n".join(f"    {line}" for line in task["reason"].splitlines()))
        if args.number is not None and task["next"]:
            print(f"  次にできること: {task['next']}")
        for run in task["runs"] if args.number is not None else ():
            print(f"  {run['run']}回目: {run['started_at'][:19]}開始、{shown(run['seconds'], '{:.0f}秒')}、"
                  f"{shown(run['tokens'], '{:,}トークン')}、推定{shown(run['dollars'], '{:.2f}ドル')}")  # fmt: skip
            for check in run["checks"] or ():
                if check.get("first") and check["result"] != Check.FAILED:  # the reason of a failure is already above
                    print(f"    検証「{check['name']}」: やり直しで{check['result']}、1回目は{check['first']}")
    return 0


def logs_command(config, args):
    with opened(config, read_only=True) as store:
        runs = store.results(args.number)
    if not runs:
        raise StoreError(f"#{args.number}の記録はありません")
    base = config.state_dir / "logs" / str(args.number)
    paths = [path for run in runs for path in log_files(base / str(run[0]))]
    if args.follow:
        follow(base / str(runs[-1][0]))
        return 0
    for path in paths:
        print(f"== {path}")
        with open(path, encoding="utf-8", errors="replace") as file:
            shutil.copyfileobj(file, sys.stdout)
    return 0


def log_files(folder):
    """Return the files of a run with content: first the Worker, then the verification commands."""
    folders = [folder, *sorted(folder.glob("verify-*"))]
    return [
        path
        for each in folders
        for name in ("unit.txt", "error", "output")
        if (path := each / name).exists() and path.stat().st_size
    ]


def follow(folder):
    """Show the output of a Worker until it ends."""
    while not (folder / "output").exists() and not (folder / "end").exists():
        time.sleep(0.5)
    with open(folder / "output", encoding="utf-8", errors="replace") as file:
        ended = False
        while not ended:
            ended = (folder / "end").exists()  # looked at first, so that nothing after it is missed
            shutil.copyfileobj(file, sys.stdout)
            sys.stdout.flush()
            time.sleep(0 if ended else 0.5)


def parser():
    top = argparse.ArgumentParser(prog="agent-dispatcher", description="許可したGitHubのIssueを、Claude Codeに任せる")
    top.add_argument("--config", help="設定の名前か、ファイルの場所")
    commands = top.add_subparsers(dest="command", required=True)

    def add(name, run, text):
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(run=run)
        return command

    new = add(
        "add",
        add_command,
        "対象リポジトリを加える。設定、トークン、ラベルのうち、ないものだけを作り、サービスを起動する",
    )
    new.add_argument("repository", metavar="<owner>/<repository>", help="対象リポジトリの名前")
    add("check", check_command, "設定、プログラム、隔離、GitHubとClaudeの認証を確かめる")
    plan = add("plan", plan_command, "次に始めるタスクと、始めないタスクの理由を表示する。何も変えない")
    run = add("run", run_command, "Dispatcherを動かす")
    run.add_argument("--once", action="store_true", help="確認を1回だけ行って終わる。始めたWorkerは動き続ける")
    stop = add("stop", stop_command, "動いているWorkerが終わったら、Dispatcherを終わらせる")
    stop.add_argument("--now", action="store_true", help="動いているWorkerも止める")
    add("pause", pause_command, "新しいタスクの開始を止める")
    add("resume", pause_command, "新しいタスクの開始を再開する")
    status = add("status", status_command, "全体か、1つのタスクの状態を表示する")
    status.add_argument("number", type=int, nargs="?", help="Issueの番号")
    logs = add("logs", logs_command, "Workerと検証コマンドのログを、すべての回について表示する")
    logs.add_argument("number", type=int, help="Issueの番号")
    logs.add_argument("--follow", action="store_true", help="最後の回のWorkerのログだけを、終わるまで表示し続ける")
    add("cancel", cancel_command, "1つのWorkerを止める").add_argument("number", type=int, help="Issueの番号")
    add("retry", retry_command, "失敗、停止、要確認のタスクを、もう一度始められるようにする").add_argument(
        "number", type=int
    )
    add("discard", discard_command, "タスクの作業領域と記録を捨てる").add_argument("number", type=int)
    for command in (plan, status):
        command.add_argument("--json", action="store_true", help="JSONで表示する")
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        config = None if args.run is add_command else configuration.load(configuration.find(args.config))
        return args.run(config, args)
    except configuration.ConfigError as error:
        print(error, file=sys.stderr)
        return 2
    except FAILURES as error:
        print(error, file=sys.stderr)
        return 1
