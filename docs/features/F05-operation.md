# F05: 設定、CLI、常駐

| 項目 | 内容 |
|---|---|
| 状態 | 完了 |
| 対応する要求 | REQ-031, REQ-032, REQ-033, REQ-034, REQ-035, REQ-036, REQ-037, REQ-060 |
| テスト | `tests/test_f05_command.py`、`tests/test_f05_install.py`(F05-1、F05-2、F05-4、F05-5)、`tests/test_f06_sandbox.py`(F05-6の、動かない隔離)。F05-5は、`TARGET_REPOSITORY`に対象リポジトリの複製の場所を入れたときだけ動く |

## 目的

開発者が、設定ファイル1つとCLIだけで、どのリポジトリにも使い始められるようにします。

## 仕様

### コマンド

| コマンド | 動作 |
|---|---|
| `check` | 設定、必要なプログラムとその版、GitHubとClaudeの認証、隔離が働くことを確かめる |
| `plan` | 次に開始するタスクと、開始しないタスクの理由を表示する。何も変えない |
| `run` | Dispatcherを動かす。常駐させるときは、systemdがこれを呼ぶ。`--once`は、確認を1回だけ行って終わる |
| `stop` | 新しいタスクを始めず、動いているWorkerが終わったら終了する。`--now`はWorkerも止める |
| `pause`、`resume` | 新しいタスクの開始を止める、再び始める。`resume`は、利用制限と認証エラーによる停止も解く。一時停止していなければ、使用割合による停止も解く |
| `status [番号]` | 全体、または1つのタスクの状態 |
| `logs <番号>` | ログ。`--follow`で続きを待つ |
| `cancel <番号>` | 1つのWorkerを止める |
| `retry <番号>` | 失敗、停止、要確認のタスクを、もう一度始められるようにする |
| `discard <番号>` | 作業領域と記録を捨てる |

どのコマンドも、`--config`で設定を選びます。設定が1つしかなければ省けます。`status`と`plan`には`--json`があります。終了コードは、成功が0、設定か使い方の誤りが2、それ以外の失敗が1です。

### 設定

TOMLで書き、対象リポジトリの外に置きます。例は、最初の対象リポジトリのものです。

```toml
repository = "sa-kei728/runtime-inspector-for-zephyr"
approvers = ["sa-kei728"]
requirement_files = ["docs/requirements.md"]

[limits]
workers = 2
starts_per_day = 40
waiting_for_review = 3
task_minutes = 60
memory_gb = 6
stop_at_5h_percent = 90
stop_at_week_percent = 80

[sandbox]
read = ["~/zephyrproject", "~/zephyr-sdk-1.0.1", "~/.cmake"]  # ~/.cmakeには、SDKの場所の記録がある
write = []
hosts = ["pypi.org", "files.pythonhosted.org", "registry.npmjs.org"]

[[verify]]
name = "documents"
command = "python3 scripts/check_docs.py"

[[verify]]
name = "tests"
command = "python3 -m unittest discover tests"
not_run = "skipped="
```

Claude Codeに必要な通信先は、書かなくても許可します。

- `sandbox`の`read`と`write`には、ホームフォルダーの全体や、認証情報のあるフォルダー(`~/.ssh`など)を書けません。
- `secret_patterns`に、秘密とみなす形式を正規表現で加えられます(F06)。
- GitHubのトークンは`~/.config/agent-dispatcher/github-token`に、本人だけが読めるように置きます。対象リポジトリだけの、Contents、Issues、Pull requestsの権限が要ります。`plan`だけなら読み取り、`run`には書き込みです。対象リポジトリが2つ以上なら、`github_token_file`で、設定ごとに別のファイルを指定します。

### 常駐

WSL2ではない実機のUbuntu 24.04は、既定の設定(AppArmor)で`bwrap`を止めます。手順では、`bwrap`だけに許可を足します。CIも、手順書のコマンドをそのまま実行します。

手順は[インストールと常駐](../ja/install.md)にあります。登録は開発者が行います。

- `scripts/install.sh`が、コミット済みの版を`~/.local/share/agent-dispatcher/`に複製し、systemdのユーザーサービスを置きます。開発中の変更は、もう一度入れるまで効きません。
- サービスは、設定の誤り(終了コード2)では再起動しません。ほかの失敗では、60秒後に再起動します。

## 受け入れ条件

| 番号 | 条件 | 要求 |
|---|---|---|
| F05-1 | すべての自動テストが、Ubuntu 24.04と、Windows 11のWSL2のUbuntu 24.04で通る | REQ-031 |
| F05-2 | Windows 11で、WorkerがいるときにVS Codeとすべての端末を閉じ、10分後に開くと、その間もログが増えていて、同じWorkerが動いているか、終わっている | REQ-032 |
| F05-3 | `check`、`run`、`status`、`stop`が、端末のない環境(CI)で動き、決めた終了コードを返す | REQ-033 |
| F05-4 | 設定ファイルを変えるだけで、別のテスト用リポジトリのタスクが、別の上限、検証コマンド、許可者、許可する通信先で動く | REQ-034, REQ-036 |
| F05-5 | 隔離の中のWorkerが、`~/zephyrproject`を複製せずに使って、最初の対象リポジトリのテストを通せる。Zephyrを使うテストは1つも省略されない | REQ-035 |
| F05-6 | 知らない項目、範囲外の値、足りない項目、古いClaude Code、動かない隔離のそれぞれで、起動せず、項目か理由を示す | REQ-060 |
| F05-7 | `plan`が、開始するタスクを順番に、開始しない許可済みのタスクを理由と一緒に表示する。GitHub、状態のファイル、作業領域は変わらない | REQ-037 |

F05-1とF05-2には、自動テストだけでは確かめられない部分があります。

- **F05-1**: 自動テストは、CIがUbuntu 24.04で、隔離のテストを省略せずに全体を動かす設定であることを確かめる。WSL2では、手作業で全体を動かす。Zephyrと本物のClaude Codeを使うテストは、開発PCで別に動かす。
- **F05-2**: 自動テストは、Dispatcherを動かした端末を閉じてもWorkerが続き、結果を次の起動で1回だけ受け取ることを確かめる。Windows 11でVS Codeとすべての端末を閉じる確認は、手作業で行う。

F05-2の手作業は、2026-12-27に合格しました。

- テスト専用のリポジトリで、1分かかるコマンドを15回実行するタスクを動かした。Workerは23:38:14から23:53:52まで動いた。
- VS Codeは、23:39:14から23:58:24までの約19分閉じていた。時刻は、VS Codeが最後に書いたファイルと、起動し直したプロセスから求めた。
- その間、Workerは約1分ごとに時刻を記録し、起動は1回だけだった。Dispatcherも同じプロセスのままで、PRを作り終えた。
- 端末は、閉じた時刻の記録がない。開き直した後に、前から残っている端末のプロセスがないことを確かめた。
- その前の1回は、PowerShellの画面が1つ開いたままだったので、合格にしなかった。

## 未決事項

- 配り方。初期は、cloneからのインストールとする。
- 更新したときに、古い版の複製は残ります。動いているWorkerが使うためです。消す手順は、大きさが問題になったら決めます。
