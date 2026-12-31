# Agent Dispatcher

[English](README.md)

> 許可したGitHubのIssueを選び、1つずつ隔離した中でClaude Codeに実行させ、結果を確かめてPRを作ります。

## 概要

Claude Codeを使っていて、タスクを毎回手で始める代わりに、要求の決定とレビューに集中したい開発者のためのものです。

- **決めるのは開発者です。** 始めるのは、開発者のラベル`agent:ready`が付いたIssueだけです。このツールが、ラベルを付けたりマージしたりすることはありません。
- **自分で確かめます。** テストはDispatcherが動かし、エージェントの報告を信じません。確かめていないことは、PRの先頭に示します。
- **隔離します。** エージェントから見えるのは、自分用のリポジトリの複製だけです。GitHubの認証情報は渡さず、通信先も許可したものに限ります。
- **止まるべきときに止まります。** 質問、検証の失敗、時間とメモリの上限、Claudeの利用制限で止まり、次にできることをIssueに書きます。

**状態:** 開発中です。実際の開発で、70件を超えるIssueのPRがマージされました。使っているのは、まだ開発者1人です。

## はじめに

Ubuntu 24.04か、Windows 11のWSL2と、Claudeのサブスクリプションが要ります。[インストールと常駐](docs/ja/install.md)の手順で始めます。

## 開発

LinuxかWSL2で実行します。

```sh
python3 scripts/run_tests.py    # すべてのテストを同時に動かす
python3 scripts/check_docs.py   # 文書のリンクと整合性を確かめる
```

コーディングエージェントへの指示は [AGENTS.md](AGENTS.md)(英語)にあります。

## ドキュメント

- [インストールと常駐](docs/ja/install.md)
- 仕様: [コマンド](docs/ja/interfaces/cli.md)、[設定](docs/ja/interfaces/configuration.md)、[サービスとファイル](docs/ja/interfaces/service.md)、[Worker](docs/ja/interfaces/worker.md)、[GitHub](docs/ja/interfaces/github.md)
- [開発と保守のルール](docs/ja/rules.md)、[脆弱性の報告](SECURITY.md)
- [開発ツール](docs/ja/tools.md)
- [エージェントハーネス](docs/ja/harness.md)
- [状況](docs/STATUS.md)、[要求](docs/requirements.md)、[全体仕様](docs/architecture.md)、[決定記録](docs/decisions.md)

## ライセンス

まだ決めていません。決めるまで、再利用は許諾していません。`agent_dispatcher/skills/`のファイルは[pstack-jp](https://github.com/sa-kei728/pstack-jp)のコピーで、[MITライセンス](agent_dispatcher/skills/LICENSE)です。
