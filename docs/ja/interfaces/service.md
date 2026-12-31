# サービスとファイルの置き場所

[English](../../interfaces/service.md)

インストールで置くもの、サービスの動き方、Dispatcherのファイルの置き場所を定めます。手順は、[インストールと常駐](../install.md)にあります。コードは`scripts/install.sh`、`agent_dispatcher/config.py`、`agent_dispatcher/worker.py`です。

## インストール

`sh scripts/install.sh`は、複製したリポジトリの最後のコミットを、今のユーザーに、管理者の権限なしで入れます。更新するときは、もう一度実行し、サービスを再起動します。

| 場所 | 内容 |
|---|---|
| `~/.local/share/agent-dispatcher/<版>` | プログラムの複製。`<版>`は、コミットの先頭の12文字。動いているWorkerが使い続けるので、古い複製も残る |
| `~/.local/share/agent-dispatcher/current` | 今使う複製へのリンク |
| `~/.local/bin/agent-dispatcher` | [コマンド](cli.md) |
| `~/.config/systemd/user/agent-dispatcher@.service` | サービス |

## サービス

systemdのユーザーサービスです。`<名前>`は[設定](configuration.md)の名前なので、対象リポジトリごとに、別のサービス`agent-dispatcher@<名前>`になります。

| 設定 | 値 |
|---|---|
| `Environment` | `PATH=~/.local/bin:/usr/local/bin:/usr/bin:/bin` |
| `ExecStart` | `~/.local/bin/agent-dispatcher --config <名前> run` |
| `Restart` | `on-failure` |
| `RestartSec` | `60` |
| `RestartPreventExitStatus` | `2` |
| `WantedBy` | `default.target` |

- 失敗すると、60秒後に起動し直します。設定の誤りを表す終了コード2の後は、起動し直しません。
- `agent-dispatcher stop`の後は、次にサービスを起動するまで止まったままです。
- 記録はjournalにあります。`journalctl --user -u agent-dispatcher@<名前>`で読みます。

Workerと検証コマンドは、1つずつ別のユニット`agent-dispatcher-<所有者>--<リポジトリ>-issue-<番号>.service`で動きます。サービスを止めても、再起動しても、動き続けます。

## Dispatcherのファイル

設定とトークンは、[設定](configuration.md)のとおり`~/.config/agent-dispatcher`にあります。ほかはすべて`~/.local/state/agent-dispatcher`にあり、そのフォルダーは本人だけが開けます。

| `~/.local/state/agent-dispatcher`の中の場所 | 内容 |
|---|---|
| `<所有者>--<リポジトリ>/state.db` | タスクの状態。SQLite。直接ではなく、`status --json`で読む |
| `<所有者>--<リポジトリ>/lock` | Dispatcherが動いている間ロックされ、2つ目の起動を防ぐ |
| `<所有者>--<リポジトリ>/canary` | 乱数の文字列。隔離を確かめるときに、読み書きを試す |
| `<所有者>--<リポジトリ>/mirror.git` | Dispatcherが使う、対象リポジトリの複製 |
| `<所有者>--<リポジトリ>/input/<番号>` | Workerに渡すもの。[ファイル](worker.md#ファイル)と、隔離の設定 |
| `<所有者>--<リポジトリ>/work/<番号>` | タスクの作業領域。中の`repo`が、変更のある複製 |
| `<所有者>--<リポジトリ>/logs/<番号>/<実行>` | 1回の実行の[ログ](#ログ) |
| `shared.db` | このPCのすべてのDispatcherが共有するもの。SQLite。`claude_token_file`のパスごとに分けた、Claudeの使用割合と停止と、Workerが使ってよい[メモリ](configuration.md#共通の設定ファイル)の量。トークンは入っていない。直接ではなく、`status --json`で読む |
| `s/<ID>` | 隔離の通信用のソケット |

- 作業領域は、プルリクエストがマージされるか閉じられたときと、`discard`で消えます。ログは、自分で消すまで残ります。
- `state.db`の形式は2です。別の形式しか知らないDispatcherは、両方の番号を示し、何も変えずに、終了コード1で終わります。
- `shared.db`の形式は2です。形式1のファイルは、最初に書き込むDispatcherが変換し、隣にコピー`shared.db.format-1`を残します。その後、形式1しか知らないDispatcherは、更新してサービスを再起動するまで、新しいWorkerを起動しません。
- `shared.db`の形式を知らないDispatcherと、5秒以内に読めないDispatcherは、新しいWorkerを起動しません。動いているWorkerは続けます。`status`と`plan`が、両方の番号を含む理由と直し方を示し、直れば、操作なしで再開します。

### ログ

`agent-dispatcher logs <番号>`で表示します。秘密は、書く前に除きます。

| 名前 | 内容 |
|---|---|
| `output` | 標準出力。Workerでは、Claude CodeのJSONの行(`stream-json`) |
| `error` | Workerの標準エラー出力。検証コマンドは、両方を`output`に書く |
| `unit.txt` | systemdと、ログを書くプログラムのメッセージ |
| `end` | 終わり方。systemdの3つの語で、結果、終わり方の種類、終了コードの順 |
| `verify-<順番>-<ID>` | 検証コマンドの、同じファイルが入ったフォルダー。`<順番>`は、設定の中の順番で、1から数える。2回目の実行は、末尾が`-again`になる |
