# 設定

[English](../../interfaces/configuration.md)

Dispatcherがどのリポジトリを、どの上限の中で扱うかを決めるファイルです。最初のファイルは、[インストールと常駐](../install.md#2-対象リポジトリを加える)のとおりに、`add`が作ります。コードは`agent_dispatcher/config.py`です。

## ファイル

- 対象リポジトリごとに、`~/.config/agent-dispatcher/<名前>.toml`を1つ置きます。形式は[TOML](https://toml.io/ja/v1.0.0)です。`<名前>`を`--config`に渡します。`common`は[共通の設定ファイル](#共通の設定ファイル)なので、名前に使えません。
- Dispatcherは、起動したときに読みます。変えたら、サービスを再起動します。
- ここにない項目は誤りです。型の違う値と、範囲の外の値も誤りです。コマンドは、すべての誤りを項目の名前と一緒に示し、何もせずに、[終了コード](cli.md#終了コードと出力)2で終わります。

```toml
repository = "owner/name"
approvers = ["your-github-account"]
requirement_files = ["docs/requirements.md"]

[limits]
workers = 2
task_minutes = 60

[sandbox]
read = ["~/sdk"]
hosts = ["pypi.org", "files.pythonhosted.org"]

[[verify]]
name = "documents"
command = "python3 scripts/check_docs.py"

[[verify]]
name = "tests"
command = "python3 -m unittest discover tests"
not_run = "skipped="
```

## 項目

`limits.workers`のような名前は、表`[limits]`の項目`workers`を表します。`verify[].name`は、それぞれの`[[verify]]`にある項目`name`です。

### 全体

| 項目 | 型 | 既定値 | 意味 |
|---|---|---|---|
| `repository` | 文字列 | 必須 | GitHubの対象リポジトリ。`所有者/名前` |
| `approvers` | 文字列の一覧。1つ以上 | 必須 | Issueを許可できる、GitHubのアカウント。この人たちのコメントだけがWorkerに渡る |
| `requirement_files` | 文字列の一覧 | `[]` | 要求を定めたファイル。リポジトリの先頭からのパスで書く。変わったものがあれば、プルリクエストの先頭に示す |
| `acceptance_headings` | 文字列の表 | `{ Feature = "Acceptance Criteria", Bug = "期待した動作", Task = "完了の条件" }` | Issueの型ごとの、受け入れ条件を書く見出し。型がないか、ほかの型のIssueには、このどれかが要る。書くと、既定値の全体が置き換わる |
| `secret_patterns` | 文字列の一覧 | `[]` | 秘密とみなす形式の追加。Pythonの正規表現で書く。空の文字列に合うものは誤り |
| `skills` | 文字列 | `"none"` | スキル`tdd`と`benchmark-checklist`の[手順](worker.md#スキル)を渡すタスク。`none`(渡さない)、`half`(番号が奇数のIssue)、`all`(すべて)のどれか |
| `github_token_file` | 文字列 | `"~/.config/agent-dispatcher/github-token"` | GitHubのトークンのファイル。対象リポジトリごとに、別のものを使う |
| `claude_token_file` | 文字列 | `"~/.config/agent-dispatcher/claude-token"` | Claude Codeのトークンのファイル。同じファイルを使うDispatcherは、Claudeの利用枠について分かったことを共有する。リンクは、その先のファイルとして扱う |

### 上限

どれも整数です。

| 項目 | 範囲 | 既定値 | 意味 |
|---|---|---|---|
| `limits.workers` | 1から16 | `2` | 同時に進めるタスクの数。検証中のものも数える |
| `limits.starts_per_day` | 1から100 | `40` | 24時間にWorkerを起動する回数。再試行もすべて数える |
| `limits.waiting_for_review` | 1から100 | `3` | レビューを待つプルリクエストの数。この数になると、新しいタスクを始めない |
| `limits.task_minutes` | 1から1440 | `60` | Workerの1回の実行と、検証コマンドの1回の実行の、それぞれの分数 |
| `limits.memory_gb` | 1から1024 | `6` | 同じものの、それぞれのメモリ(GiB) |
| `limits.check_seconds` | 10から3600 | `60` | GitHubを確認する間隔(秒) |
| `limits.retries` | 0から10 | `2` | GitHubかClaudeが応答しないとき、自動でやり直す回数 |
| `limits.stop_at_5h_percent` | 1から100 | `90` | Claudeの5時間枠の使用割合(%)。これ以上なら、新しいタスクを始めない |
| `limits.stop_at_week_percent` | 1から100 | `80` | 週の枠について、同じもの |

### 隔離

| 項目 | 型 | 既定値 | 意味 |
|---|---|---|---|
| `sandbox.read` | 文字列の一覧 | `[]` | Workerが読んでよい場所の追加 |
| `sandbox.write` | 文字列の一覧 | `[]` | Workerが読み書きしてよい場所の追加 |
| `sandbox.hosts` | 文字列の一覧 | `[]` | Workerが接続してよいホストの追加。`example.com`か`*.example.com`と書く。Claudeのホストは、いつも許可する |

- 場所は`/`か`~`で始め、`*?[]`の文字は使えません。
- ホームフォルダーの全体と、認証情報のあるフォルダーは誤りです。`~/.config/agent-dispatcher`、`~/.local/state/agent-dispatcher`、`~/.ssh`、`~/.claude`、`~/.config/gh`、`~/.gnupg`と、これらを含む場所、これらの中の場所が当たります。

### 検証コマンド

Workerが`done`を報告するたびに、Dispatcherが、ファイルに書いた順に実行します。1つもなければ、何も検証していないとプルリクエストに書きます。

| 項目 | 型 | 既定値 | 意味 |
|---|---|---|---|
| `verify[].name` | 文字列 | 必須 | プルリクエストとログに出る名前 |
| `verify[].command` | 文字列 | 必須 | `bash`のコマンド。隔離の中の、リポジトリの先頭で、認証情報なしで動く。終了コードが0なら成功 |
| `verify[].not_run` | 文字列 | なし | 出力のどこかの行にこの文字列があれば、省かれたものがあるとみなす。結果は`成功`ではなく`未確認`になり、プルリクエストの先頭に示す |

失敗したコマンドは、変更していないコミットで、もう1回だけ実行します。時間切れとメモリ不足の後は、やり直しません。

## トークンのファイル

- トークンだけを書きます。前後の空白と改行は、あっても構いません。
- 本人だけが読めるようにします(`chmod 600`)。そうでなければ、コマンドは終了コード2で終わり、中身は表示しません。
- 要る権限は、[GitHub](github.md#権限)にあります。

## 共通の設定ファイル

`~/.config/agent-dispatcher/common.toml`には、PCのすべてのDispatcherに共通する値を書きます。既定値を変えるときだけ必要です。[ファイル](#ファイル)のルールは、このファイルにも当てはまります。変えたら、すべてのサービスを再起動します。

```toml
memory_gb = 12
```

| 項目 | 範囲 | 既定値 | 意味 |
|---|---|---|---|
| `memory_gb` | 1から1024 | PCのメモリの量(1 GiB未満は切り捨て) | すべての対象リポジトリの、作業中のタスクの`limits.memory_gb`の合計(GiB) |

- 合計を超えることになるタスクは待ちます。ほかに作業中のタスクがなければ、上限より大きくても始まります。
- 待つDispatcherが2つ以上あるときは、先に待ち始めたものから始まります。
- WSL2では、WSL2のメモリの量をPCのメモリの量とします。Windowsのメモリの量より少なくなります。
