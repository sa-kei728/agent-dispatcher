# コマンド

[English](../../interfaces/cli.md)

`agent-dispatcher`のコマンド、終了コード、JSONを定めます。使い方の手順は、[インストールと常駐](../install.md)にあります。コードは`agent_dispatcher/cli.py`です。

```sh
agent-dispatcher [--config <名前>] <コマンド>
```

`--config`には、設定の名前か、ファイルの場所を書きます。`/`を含むか、`.toml`で終わるものを、場所とみなします。コマンドの前に書きます。[設定](configuration.md)が1つしかなければ、省けます。

質問をするのは`add`だけなので、`add`には端末が要ります。ほかのコマンドは、端末のない環境で使えます。

## コマンドの一覧

`<番号>`は、Issueの番号です。

| コマンド | 動作 |
|---|---|
| `add <所有者>/<リポジトリ>` | 対象リポジトリを加える。足りないものを聞き、作るものを示して、`y`と答えるまで何も変えない。その後、設定ファイル、トークンのファイル、ラベルのうち、ないものだけを作り、`check`を行い、次に始まるタスクを表示して、サービスを起動する。すでにあるファイルとラベルは変えない。`--config`は、新しい設定の名前になる。省くと、リポジトリの名前になる |
| `check` | 設定、プログラムとその版、systemd、隔離、GitHub、Claudeを確かめ、1つずつ`OK`か`NG`の行を表示する。プログラムかsystemdがだめなら、残りは確かめない |
| `plan [--json]` | 次に始まるタスクと、始まらないタスクの理由を表示する。何も変えない |
| `run [--once]` | `stop`するまで、Dispatcherを動かす。サービスがこれを呼ぶ。`--once`は、確認を1回だけ行って終わる。起動したWorkerは、その後も動き続ける |
| `stop [--now]` | 新しいタスクを始めず、動いているWorkerの後で終わるように伝える。`--now`は、Workerも止める。コマンドは、終わるのを待たない |
| `pause` | `resume`するまで、新しいタスクを始めない。再起動しても続く。動いているWorkerは続ける |
| `resume` | 一時停止と、Claudeの利用制限か認証エラーによる停止を解く。一時停止していなければ、記録したClaudeの使用割合も忘れる。停止と使用割合は、同じ`claude_token_file`を使うすべてのDispatcherで忘れる。一時停止を解くのは、このDispatcherだけ。[共有の記録](service.md#dispatcherのファイル)に書けなければ、何も変えずに、コード1で終わる |
| `status [番号] [--json]` | すべてのタスクか、1つのタスクの理由、次にできること、実行の記録を表示する |
| `logs <番号> [--follow]` | タスクのすべての実行のログを表示する。`--follow`は、最後の実行のWorkerだけを、終わるまで表示する |
| `cancel <番号>` | タスクのWorkerを止める。作業領域は残る |
| `retry <番号>` | `失敗`、`停止`、`要確認`のタスクを、もう一度始められるようにする。Issueの許可は、そのときも要る |
| `discard <番号>` | 動いていないタスクの作業領域と記録を捨てる。ログと、GitHubのブランチとプルリクエストは残る |

## 終了コードと出力

| コード | 意味 |
|---|---|
| `0` | 成功 |
| `1` | そのほかの失敗。プログラムがないか古い、隔離が働かない、GitHubが応答しない、`check`に`NG`がある、別のDispatcherが動いている、タスクの記録がないか状態が合わない、`add`で`y`と答えなかった、など |
| `2` | コマンド、設定、トークンのファイルの誤り。やり直しても直らない。`add`でトークンがないときも、これを返す。`check`は、トークンのファイルの誤りを`NG`として示し、`1`を返す |

- 答えは標準出力に、エラーは標準エラー出力に書きます。
- `run`は、記録を標準エラー出力に書きます。1つの出来事が1行で、PCの時刻が付きます。
- 文は日本語で、変わることがあります。プログラムからは、JSONを読みます。

## JSON

`plan`と`status`は、`--json`を付けると、JSONのオブジェクトを1つ表示します。値のない項目は、省かずに`null`とします。

`format`は、この出力の形式の番号です。2つのコマンドが、それぞれの番号を持ちます。製品のバージョンとは別です。

- 前の番号しか知らないプログラムが誤って読む変更で、番号を上げます。項目を削除したとき、項目の名前、型、単位、意味を変えたとき、[状態](#状態と理由の区分)を追加したときです。
- 項目や理由の追加と、人が読む文の変更では、番号を上げません。知らない項目は無視し、知らない理由は受け入れてください。
- 知らない番号のときは、読むのをやめ、その番号と、対応している番号を表示してください。

`tasks[].number`のような名前は、一覧`tasks`のそれぞれにある項目`number`を表します。時刻は、表に別の説明がなければ、UTCのISO 8601の文字列です。

### `plan --json`

| 項目 | 型 | 意味 |
|---|---|---|
| `format` | 整数 | この出力の形式の番号。今は1 |
| `start` | 一覧 | 今すぐ始まるタスク。始まる順 |
| `start[].number` | 整数 | Issueの番号 |
| `start[].title` | 文字列 | Issueの題名 |
| `waiting` | 一覧 | 始めてよいが、空きがないタスク |
| `waiting[].number` | 整数 | Issueの番号 |
| `waiting[].title` | 文字列 | Issueの題名 |
| `refused` | 一覧 | 許可されているが、始まらないIssue |
| `refused[].number` | 整数 | Issueの番号 |
| `refused[].title` | 文字列 | Issueの題名 |
| `refused[].reason` | 文字列 | 始まらない理由。人が読むもの |
| `hold` | 文字列か`null` | 空きがない理由。人が読むもの |
| `usage` | オブジェクト | [`status --json`](#status---json)の`usage`と同じ |
| `stop` | オブジェクトか`null` | [`status --json`](#status---json)の`hold`と同じ |
| `shared_problem` | 文字列か`null` | [`status --json`](#status---json)の`shared_problem`と同じ |
| `memory` | オブジェクト | [`status --json`](#status---json)の`memory`と同じ |
| `memory.limit_gb` | 整数 | [`status --json`](#status---json)の`memory.limit_gb`と同じ |
| `memory.used_gb` | 整数か`null` | [`status --json`](#status---json)の`memory.used_gb`と同じ |
| `memory.first` | 文字列か`null` | [`status --json`](#status---json)の`memory.first`と同じ |
| `memory.problem` | 文字列か`null` | [`status --json`](#status---json)の`memory.problem`と同じ |

### `status --json`

| 項目 | 型 | 意味 |
|---|---|---|
| `format` | 整数 | この出力の形式の番号。今は1 |
| `repository` | 文字列 | 対象リポジトリ。`所有者/名前` |
| `running` | 真偽 | Dispatcherが動いているか |
| `paused` | 真偽 | `pause`が効いているか |
| `usage` | オブジェクト | Claudeのトークンのファイルが同じ、すべてのDispatcherの中で、最後に分かった、Claudeの使用割合。名前は`5時間枠`と`週の枠`。Workerが伝えるまでは空 |
| `usage.<名前>.percent` | 数 | 使った割合(%) |
| `usage.<名前>.resets_at` | 整数 | 枠が戻る時刻。Unix時刻(秒) |
| `usage.<名前>.recorded_at` | 文字列 | Claude Codeが値を伝えた時刻 |
| `usage.<名前>.recorded_by` | 文字列 | 記録したDispatcherの対象リポジトリ。`所有者/名前` |
| `hold` | オブジェクトか`null` | Claudeのトークンのファイルが同じDispatcherのどれかで起きた、Claudeの利用制限か認証エラーで、新しいタスクが始まらない理由。終わった後も残ることがある |
| `hold.reason` | 文字列 | [理由の区分](#状態と理由の区分)の名前 |
| `hold.until` | 整数か`null` | 終わる時刻。Unix時刻(秒)。`null`なら、`resume`が要る |
| `hold.recorded_at` | 文字列 | Claude Codeが伝えた時刻 |
| `hold.recorded_by` | 文字列 | 記録したDispatcherの対象リポジトリ。`所有者/名前` |
| `shared_problem` | 文字列か`null` | `usage`と`hold`の[共有の記録](service.md#dispatcherのファイル)を使えない理由、その場所、直し方。人が読むもの。直るまで、新しいタスクは始まらない |
| `memory` | オブジェクト | このPCのすべてのDispatcherが分け合う[メモリ](configuration.md#共通の設定ファイル) |
| `memory.limit_gb` | 整数 | 合計の上限(GiB) |
| `memory.used_gb` | 整数か`null` | 今の作業中のタスクの合計(GiB)。分からなければ`null` |
| `memory.first` | 文字列か`null` | メモリの空きを待っていて、このDispatcherより先に始まるDispatcherの対象リポジトリ。`所有者/名前` |
| `memory.problem` | 文字列か`null` | 合計が分からず、新しいタスクが始まらない理由と直し方。人が読むもの |
| `chat` | 一覧 | 最後の確認で`agent:chat`が付いていた、許可されたIssueの番号。新しくは始めない |
| `tasks` | 一覧 | 記録のあるタスク。番号の順。`status <番号>`なら、その1つだけ |
| `tasks[].number` | 整数 | Issueの番号 |
| `tasks[].title` | 文字列 | Issueの題名 |
| `tasks[].state` | 文字列 | [状態](#状態と理由の区分)の名前 |
| `tasks[].kind` | 文字列か`null` | 理由の区分。名前は同じ節にある |
| `tasks[].reason` | 文字列 | 理由の詳しい説明。人が読むもの。空のこともある |
| `tasks[].next` | 文字列か`null` | 開発者が次にできること。人が読むもの |
| `tasks[].wake_at` | 時刻か`null` | タスクが自動で続きを始める時刻 |
| `tasks[].elapsed` | 数か`null` | 最後の実行の、始まりから今までか、始まりから終わりまでの秒数 |
| `tasks[].pull` | 文字列か`null` | プルリクエストのアドレス |
| `tasks[].runs` | 一覧 | Workerの実行。古い順 |
| `tasks[].runs[].run` | 整数 | 実行の番号。リポジトリの中で重ならない。[ログのフォルダー](service.md#ログ)の名前になる |
| `tasks[].runs[].started_at` | 時刻 | Workerが始まった時刻 |
| `tasks[].runs[].ended_at` | 時刻か`null` | Workerが終わった時刻。動いている間は`null` |
| `tasks[].runs[].seconds` | 数か`null` | Claude Codeが報告した実行時間 |
| `tasks[].runs[].tokens` | 整数か`null` | 入力、キャッシュ、出力を合わせたトークン数 |
| `tasks[].runs[].dollars` | 数か`null` | Claude Codeが見積もった費用。請求額ではない |
| `tasks[].runs[].report` | オブジェクトか`null` | Workerの[報告](worker.md#報告) |
| `tasks[].runs[].checks` | 一覧か`null` | 検証コマンドの結果。すべて終わるまでは`null` |
| `tasks[].runs[].checks[].name` | 文字列 | 設定にある、コマンドの名前 |
| `tasks[].runs[].checks[].result` | 文字列 | `成功`、`未確認`(通ったが、省かれたものがある)、`失敗`のどれか |
| `tasks[].runs[].checks[].detail` | 文字列 | `成功`ではない理由。空のこともある |
| `tasks[].runs[].checks[].first` | 文字列 | 2回目の結果のとき、1回目が失敗した理由。1回だけなら空 |
| `tasks[].runs[].skills` | 文字列の一覧 | Workerに渡した[スキル](worker.md#スキル)の名前。渡さなかったとき、動いている間、結果を残さずに終わったときは空 |

### 状態と理由の区分

名前は、JSONの中でも日本語です。

| 状態 | 意味 |
|---|---|
| `実行中` | Workerが動いているか、もうすぐ起動し直す |
| `検証中` | 検証コマンドが動いている |
| `公開中` | Dispatcherが、pushとプルリクエストの作成をしている |
| `レビュー待ち` | プルリクエストが、開発者を待っている |
| `判断待ち` | 開発者の答えが要る |
| `利用制限待ち` | Claudeの利用制限が終わるのを待っている |
| `失敗` | プルリクエストを作らずに終わった |
| `停止` | 開発者が止めた |
| `要確認` | 何が起きたかをDispatcherが判断できず、開発者の確認が要る |
| `完了` | プルリクエストがマージされた |

| 理由の区分 | 状態 | 意味 |
|---|---|---|
| `一時的な障害` | `失敗` | GitHubかClaudeが、`limits.retries`の回数を超えて応答しなかった。再試行の間は、`実行中`か`公開中`のまま |
| `検証の失敗` | `失敗` | 検証コマンドが失敗した |
| `時間切れ` | `失敗` | Workerが`limits.task_minutes`を超えた |
| `メモリ不足` | `失敗` | Workerが`limits.memory_gb`を超えた |
| `Workerの失敗の報告` | `失敗` | Workerが`failed`を報告した |
| `変更の不備` | `失敗` | コミットがない、コミットしていないものがある、ブランチがGitHubのものと合わない |
| `認証エラー` | `失敗` | Claudeがトークンを拒んだ |
| `そのほかの失敗` | `失敗` | 上のどれでもない |
| `開発者の判断が必要` | `判断待ち` | Workerが`needs_decision`を報告した |
| `受け入れ条件がない` | `判断待ち` | Issueに受け入れ条件がない |
| `秘密らしい文字列` | `判断待ち` | 変更か報告に、秘密に見えるものがある |
| `Claudeの利用制限` | `利用制限待ち` | 利用制限のため、Claudeが拒んだ |
| `終わり方が分からない` | `要確認` | Workerが、結果を残さずに消えた |
| `記録のないブランチかPRがある` | `要確認` | GitHubにタスクのブランチかプルリクエストがあるが、その記録がない |
| `停止の操作` | `停止` | `cancel`か`stop --now` |
| `許可の取り消し` | `停止` | ラベルが外されたか、Issueが閉じられた |
| `PRがマージされずに閉じられた` | `停止` | 開発者がプルリクエストを閉じた |

## 環境変数

次の2つは、テストで使います。ほかの人が設定する必要はありません。

| 変数 | 既定値 |
|---|---|
| `AGENT_DISPATCHER_API` | `https://api.github.com/graphql` |
| `AGENT_DISPATCHER_GIT` | `https://github.com/<所有者>/<リポジトリ>.git` |
