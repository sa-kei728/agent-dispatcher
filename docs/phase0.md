# Phase 0: 実現性の確認

本体を作る前に、設計が頼っている仕組みが、開発PCの上で本当に動くかを手作業で確かめます。終わったら、結果を下の表に書き、未決事項と仮の数値を決め直します。

最初の対象リポジトリの複製の中だけで作業します。GitHubには何も書きません。

## 準備

すべてWSL2のUbuntu 24.04に入れます。

| 入れるもの | 方法 | 行う人 |
|---|---|---|
| `bubblewrap`、`socat`、`ripgrep` | `sudo apt-get install bubblewrap socat ripgrep` | 開発者。パスワードが必要なため |
| Node.js 22.12以降 | 公式の配布物を`~/.local`に展開する。Ubuntuのパッケージは18で、`srt`には古い | エージェント |
| `srt` 0.0.84([隔離に使うコマンド](requirements.md#用語)) | npmで`~/.local`に入れる。ベータ版なので、版を固定する | エージェント |
| Claude Code | 公式のインストーラー。ホームフォルダーに入る | エージェント |
| Claudeのトークン | 下の手順 | 開発者。ブラウザーでのログインが必要なため |

トークンは、次のように置きます。チャットやIssueには貼りません。

まず、PowerShellでUbuntuを開きます。`wsl`だけだと、Docker DesktopのあるPCでは、別の環境が開くことがあります。

```powershell
wsl -d Ubuntu-24.04
```

開いた端末で`echo ~`を実行し、`/home/`で始まることを確かめます。`/c/Users/`で始まるなら、WindowsのGit Bashなので、上のコマンドからやり直します。

続けて、同じ端末で実行します。`claude`を場所から書くのは、端末の開き方によっては`~/.local/bin`が`PATH`に入らず、見つからないためです。

```sh
~/.local/bin/claude setup-token
```

ログインの後、ブラウザーに認証コードが表示されたら、`setup-token`の画面の`Paste code here`に貼ります。このコードはトークンではありません。その後、同じ画面に、`sk-ant-oat`で始まるトークンが表示されます。それをコピーして、次のコマンドで保存します。

```sh
mkdir -p -m 700 ~/.config/agent-dispatcher
(umask 077; read -rsp "token: " t; case $t in sk-ant-oat*) printf '%s' "$t" > ~/.config/agent-dispatcher/claude-token; echo "保存しました";; *) echo "トークンではありません。sk-ant-oatで始まる文字列を貼ってください";; esac)
```

## 確かめること

順番に行います。1から3がだめなら、Dockerのコンテナーに変えて、最初からやり直します([D-005](decisions.md))。

| 番号 | 確かめること | 合格の条件 | 決まること | 結果 |
|---|---|---|---|---|
| 1 | 隔離が、書き込み、読み取り、通信、Windowsのプログラムを止める | F06-1とF06-2の内容が、シェルのコマンドで成り立つ | [D-005](decisions.md) | 合格。書き込み、読み取り、通信、Windowsのプログラム、systemdを止めた。Dockerは止まっていたので、動いているときは未確認([下](#項目1の結果))。`srt`の設定に条件がある([D-012](decisions.md)) |
| 2 | 隔離の中で、Zephyrのビルド、`native_sim`、QEMUが動く | Zephyrを使うテストが、省略なしで通る | F05の未決事項(`~/zephyrproject`への書き込み) | 合格。31ファイル、389件のテストが通り、Zephyrを使うテストの省略はない。`~/zephyrproject`は読むだけでよい([下](#項目2と3の結果)) |
| 3 | 2を、`systemd-run`の時間とメモリの上限の中で動かす | テストが通り、上限を超えた場合は、子のプロセスも含めて止まる | Workerのメモリの上限(REQ-049) | 合格。最大3.5 GBで通った。上限を超えると、切り離した子のプロセスまで終わる([下](#項目2と3の結果)) |
| 4 | 隔離の中で`claude -p`が動き、対象リポジトリのスキルを読み込む | 起動時の情報に、スキルが載る | Claude Codeの最低の版 | 途中。2.1.358で起動し、スキル7つがすべて載った。返事が来ることは、トークンを置いてから確かめる([下](#項目4の途中の結果)) |
| 5 | `--json-schema`と`stream-json`を一緒に使える | 決めた形式の報告を受け取れる | 報告の受け取り方 | 未実施 |
| 6 | 権限モード`auto`で、小さな変更、テスト、コミットまでできる | 拒まれた操作が、作業を妨げない | 権限モード | 未実施 |
| 7 | Claudeのトークンを、`srt`の機能でWorkerから隠せる | 隔離の中から本物の値が見えず、`claude`は動く | F06の未決事項 | 未実施 |
| 8 | 利用枠の残りを、`claude -p`の出力から取得できる | 値が出力にあるか、ないと分かる | F06の未決事項 | 未実施 |

1から3は、Claudeの利用枠を使いません。4から8は使います。

## 項目1の結果

2026-12-27に、次の設定で確かめました。作業領域は`~/p0/task`です。

```json
{
  "network": {"allowedDomains": ["registry.npmjs.org"], "deniedDomains": [], "allowAllUnixSockets": true},
  "filesystem": {
    "denyRead": ["/home", "/mnt", "/root", "/run", "/tmp"],
    "allowRead": ["~/p0/task", "~/zephyrproject", "~/zephyr-sdk-1.0.1", "~/.cmake",
                  "~/.local/lib/node_modules/@anthropic-ai/sandbox-runtime", "~/p0/srt-tmp"],
    "allowWrite": ["~/p0/task"],
    "denyWrite": []
  }
}
```

同じ操作を隔離の外でも行い、外では成功することを確かめたうえで、中で止まることを見ました。Docker Desktopは入っていますが、止まっていたので、Dockerは外でも使えない状態でした。動いているときにも止められるかは、まだ確かめていません。

## 項目2と3の結果

最初の対象リポジトリの複製で、`tests/test_*.py`の31ファイルを同時に、上限6 GBで動かしました。1回だけの計測です。

- すべて通り、約4分かかった。メモリは最大3.5 GB(ファイルのキャッシュを含む)。Claude Codeの分は含まないので、上限は項目6で測ってから決める。
- 省略は3件。zshとDebianのパッケージのテストは、隔離の外でも省略される。外からの接続を断るテスト(対象リポジトリのF08-5)は、隔離の中だけで省略される。隔離の中にはほかのネットワークがないため。GitHubのCIでは動くので、PRには未確認として載せる(F03)。
- `XDG_CACHE_HOME`と`TMPDIR`を、作業領域の中にする必要がある。そうしないと、Zephyrが`~/zephyrproject`の中にキャッシュを書こうとして失敗する。
- 時間の上限(10秒)と、メモリの上限(400 MB)を超える模擬の処理は、`setsid`で切り離した子や、終了の合図を無視する子も含めて、すべて終わった。systemdの`Result`が`timeout`と`oom-kill`になり、理由を区別できる(F04)。

## 項目4の途中の結果

項目1の設定に、`~/.local/share/claude`の読み取りを足し、通信先を`api.anthropic.com`だけにしました。Claude Codeの設定フォルダーは、作業領域の中の専用の場所です。トークンの代わりに無効な値を渡し、起動して認証が拒まれるところまで動かしました。

- 起動時の情報(`system/init`)に、対象リポジトリのスキル7つがすべて載った。権限モードは`auto`だった。
- `claude`が使った通信先は`api.anthropic.com`だけだった。ほかの通信先は、認証の後にも調べる。
- 対象リポジトリが宣言しているpstackのプラグインは、読み込まれなかった。取得元のGitHubにつながらないため。
- 認証が拒まれても、結果の`subtype`は`success`だった。`is_error`は`true`で、終了コードは1だった。
