# インストールと常駐

[English](../install.md)

DispatcherをUbuntu 24.04か、Windows 11のWSL2で動かし続けるための手順です。PowerShellと書いていないコマンドは、すべてUbuntuで実行します。WSL2では、`wsl -d Ubuntu-24.04`でUbuntuを開きます。

## 1. プログラムを入れる

```sh
sudo apt-get install bubblewrap socat ripgrep git
```

ほかに、Node.js 22.12以降、`srt`、Claude Code 2.1.358以降が要ります。

```sh
npm install --global --prefix ~/.local --before 2026-12-28 @anthropic-ai/sandbox-runtime@0.0.84
curl -fsSL https://claude.ai/install.sh | bash
```

次に、このリポジトリをUbuntuの中にcloneし、Dispatcherを入れます。

```sh
sh scripts/install.sh
```

コミット済みの版を、`~/.local/share/agent-dispatcher/`に複製します。更新するときは、pullしてからもう一度実行し、サービスを再起動します。

**WSL2ではないUbuntu:** 既定では、AppArmorが`bwrap`を止めます。このプログラムだけに許可します。

```sh
sudo tee /etc/apparmor.d/bwrap > /dev/null <<'PROFILE'
abi <abi/4.0>,
include <tunables/global>
profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
}
PROFILE
sudo systemctl reload apparmor
```

これで、自分のアカウントのどのプログラムも`bwrap`を使えるようになります。制限をPC全体で切るよりは、影響が小さくなります。

## 2. 対象リポジトリを加える

Dispatcherに任せるリポジトリごとに、端末で1回実行します。

```sh
~/.local/bin/agent-dispatcher add owner/name
```

足りないものを聞いてから、作るものを示します。`y`と答えるまで、何も変えません。

- **トークン。** 貼った内容は画面に出ません。トークンは、チャットやIssueに貼らないでください。
  - GitHub: このリポジトリだけのfine-grained tokenです。Contents、Issues、Pull requestsの読み書きの権限を付けます。コマンドが表示するリンクを開くと、名前、持ち主、権限、90日の期限が入力済みになります。リポジトリだけは、GitHubの仕組みで入力済みにできません。**Repository access**で**Only select repositories**を選び、対象リポジトリを選んでください。
  - Claude: 別の端末で`claude setup-token`を実行すると表示されるトークンです。`sk-ant-oat`で始まります。どのリポジトリでも同じものを使うので、聞くのは最初の1回だけです。
- **検証コマンド。** リポジトリのテストなど、Workerの変更を確かめるコマンドです。空のままにして、後で設定ファイルに書くこともできます。
- **設定ファイル。** ほかの許可者を書き加えるまでは、GitHubのトークンのアカウントが許可したIssueだけを扱います。
- **ラベル。** `agent:ready`、`priority:high`、`priority:low`、`agent:chat`、`needs:user`、`user:todo`のうち、リポジトリにないものを作ります。最後の3つは、チャットのセッションのエージェントが、[誰が何をしているか](rules.md#誰が何をしているか)のとおりに使います。

続けて`check`を行い、次に始まるタスクを表示して、サービスを起動します。ここからは、`agent:ready`の付いたIssueが始まります。確かめて問題があれば、サービスは起動しません。示されたものを直して、同じコマンドをもう一度実行してください。すでにあるファイルとラベルは残し、足りないものだけを作ります。

設定の名前は、リポジトリの名前になります。別の名前にするときは、`agent-dispatcher --config <名前> add owner/name`とします。

**トークンの作り直し:** 期限が切れる前に、`~/.config/agent-dispatcher/`にある古いトークンのファイルを消して、同じコマンドを実行します。ファイルは、設定で別のものを指定していなければ、`claude-token`と`github-token-<名前>`です。その後、手順3のとおりにサービスを起動し直します。動いているサービスは、古いGitHubのトークンを使い続けるためです。

## 3. 設定を変える

設定は`~/.config/agent-dispatcher/<名前>.toml`にあります。たとえば、次のように書きます。

```toml
repository = "owner/name"
approvers = ["your-github-account"]
github_token_file = "~/.config/agent-dispatcher/github-token-name"

[limits]
workers = 2
starts_per_day = 40

[[verify]]
name = "tests"
command = "python3 -m unittest discover tests"
not_run = "skipped="
```

`[[verify]]`のコマンドが失敗すると、同じコミットに対して1回だけやり直します。それで通ったときは、PRの先頭に示します。

すべての設定は、[設定](interfaces/configuration.md)にあります。変更は、サービスを起動し直すと効きます。初めの2つのコマンドは、GitHubを変えません。

```sh
~/.local/bin/agent-dispatcher --config <名前> check
~/.local/bin/agent-dispatcher --config <名前> plan
systemctl --user restart agent-dispatcher@<名前>
```

**対象リポジトリが2つ以上のとき:** サービスは対象リポジトリごとに動きますが、PCのメモリは全体で分け合います。すべての対象リポジトリの、作業中のタスクの`limits.memory_gb`の合計がPCのメモリの量を超えるときは、次のタスクは待ちます。上限と今の合計は、`plan`と`status`が示します。ほかのプログラムのためにメモリを残すときは、`~/.config/agent-dispatcher/common.toml`に`memory_gb = 12`のように小さい上限を書き、すべてのサービスを再起動します。詳しくは[設定](interfaces/configuration.md#共通の設定ファイル)にあります。すべてのサービスを、同じバージョンにしてください。古いバージョンのものが動いている間は、ほかのサービスも新しいタスクを始めないことがあり、そのときは理由を示します。

## 4. 動かし続ける

```sh
sudo loginctl enable-linger "$USER"
```

`enable-linger`は、ログアウトした後もサービスを続けるための設定です。記録は`journalctl --user -u agent-dispatcher@<名前>`で読めます。

**Windows 11:** WSL2は、Windowsから使われていないと止まり、中で動いているものもすべて止まります。次のタスクは、ログインしたときからWSL2を開いたままにします。PowerShellで実行します。

```powershell
$action = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless wsl.exe -d Ubuntu-24.04 --exec sleep infinity"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "Agent Dispatcher" -Action $action -Trigger $trigger -Settings $settings
Start-ScheduledTask -TaskName "Agent Dispatcher"
```

PCがスリープしている間は、何も動きません。

## 5. 使う

受け入れ条件のあるIssueに、ラベル`agent:ready`を付けます。1分以内に、Dispatcherが始めます。

| したいこと | コマンド |
|---|---|
| すべてのタスクを見る | `agent-dispatcher status` |
| 止まった理由と、次にすることを見る | `agent-dispatcher status <番号>` |
| ログを読む | `agent-dispatcher logs <番号>` |
| 1つのタスクを止める | `agent-dispatcher cancel <番号>` |
| 新しいタスクを始めず、後で再開する | `agent-dispatcher pause`、`agent-dispatcher resume` |
| Claudeのプランを変えた後に、前の使用割合を忘れさせる | `agent-dispatcher resume`(一時停止中なら2回)。同じClaudeのトークンを使うリポジトリには、1回で効く |
| 動いているタスクの後で、Dispatcherを終える | `agent-dispatcher stop` |

## 消す

```sh
systemctl --user disable --now agent-dispatcher@<名前>
rm -r ~/.local/share/agent-dispatcher ~/.local/bin/agent-dispatcher ~/.config/systemd/user/agent-dispatcher@.service
```

PowerShellでは`Unregister-ScheduledTask -TaskName "Agent Dispatcher"`を実行します。ログと作業領域は`~/.local/state/agent-dispatcher/`に、トークンは`~/.config/agent-dispatcher/`に残ります。要らなくなったら消し、トークンは取り消してください。
