# インストールと常駐

[English](../install.md)

DispatcherをUbuntu 24.04か、Windows 11のWSL2で動かし続けるための手順です。PowerShellと書いていないコマンドは、すべてUbuntuで実行します。WSL2では、`wsl -d Ubuntu-24.04`でUbuntuを開きます。

## 1. プログラムを入れる

```sh
sudo apt-get install bubblewrap socat ripgrep git
```

ほかに、Node.js 22.12以降、`srt`、Claude Code 2.1.358以降が要ります。

```sh
npm install --global --prefix ~/.local @anthropic-ai/sandbox-runtime@0.0.84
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

## 2. トークンを置く

| `~/.config/agent-dispatcher/`のファイル | 内容 |
|---|---|
| `claude-token` | `claude setup-token`が表示するトークン。`sk-ant-oat`で始まる |
| `github-token` | 対象リポジトリだけの[fine-grained token](https://github.com/settings/personal-access-tokens/new?name=agent-dispatcher&description=Agent+Dispatcher&expires_in=90&contents=write&issues=write&pull_requests=write)。Contents、Issues、Pull requestsの読み書きの権限を付ける |

リンクを開くと、名前、権限、90日の期限が入力済みになります。リポジトリだけは、GitHubの仕組みで入力済みにできません。**Repository access**で**Only select repositories**を選び、対象リポジトリを選んでください。期限が切れる前に、新しいトークンを作ります。

ファイルごとに1回実行します。貼った内容は画面に出ません。

```sh
mkdir -p ~/.config/agent-dispatcher
(umask 077; read -rsp "token: " t; printf '%s' "$t" > ~/.config/agent-dispatcher/github-token)
```

トークンは、チャットやIssueに貼らないでください。

**対象リポジトリが2つ以上のとき:** GitHubのトークンをリポジトリごとに作り、`github-token-<名前>`のような別のファイルに置きます。手順3の設定で、`[limits]`より上に`github_token_file = "~/.config/agent-dispatcher/github-token-<名前>"`と書きます。

## 3. 設定を書く

`~/.config/agent-dispatcher/<名前>.toml`を作ります。必ず要るのは、最初の2行だけです。

```toml
repository = "owner/name"
approvers = ["your-github-account"]

[limits]
workers = 2
starts_per_day = 40

[[verify]]
name = "tests"
command = "python3 -m unittest discover tests"
not_run = "skipped="
```

`[[verify]]`のコマンドが失敗すると、同じコミットに対して1回だけやり直します。それで通ったときは、PRの先頭に示します。

対象リポジトリに、ラベルを作ります。

```sh
gh label create "agent:ready" --repo owner/name --color 0E8A16 --description "Approved for the Agent Dispatcher"
gh label create "priority:high" --repo owner/name
gh label create "priority:low" --repo owner/name
gh label create "agent:chat" --repo owner/name --color 1D76DB --description "An agent in a chat session works on it"
gh label create "needs:user" --repo owner/name --color D93F0B --description "Waits for an answer of the user"
```

最後の2つは、チャットのセッションのエージェントが、[誰が何をしているか](rules.md#誰が何をしているか)のとおりに使います。Dispatcherは、`agent:chat`の付いたIssueを始めません。`needs:user`は読みません。

すべての設定は、[設定](interfaces/configuration.md)にあります。書いたら試します。どちらのコマンドも、GitHubを変えません。

```sh
~/.local/bin/agent-dispatcher check
~/.local/bin/agent-dispatcher plan
```

## 4. 動かし続ける

```sh
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now agent-dispatcher@<名前>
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
| Claudeのプランを変えた後に、前の使用割合を忘れさせる | `agent-dispatcher resume`(一時停止中なら2回) |
| 動いているタスクの後で、Dispatcherを終える | `agent-dispatcher stop` |

## 消す

```sh
systemctl --user disable --now agent-dispatcher@<名前>
rm -r ~/.local/share/agent-dispatcher ~/.local/bin/agent-dispatcher ~/.config/systemd/user/agent-dispatcher@.service
```

PowerShellでは`Unregister-ScheduledTask -TaskName "Agent Dispatcher"`を実行します。ログと作業領域は`~/.local/state/agent-dispatcher/`に、トークンは`~/.config/agent-dispatcher/`に残ります。要らなくなったら消し、トークンは取り消してください。
