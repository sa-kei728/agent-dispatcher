# 現在の状況

作業を再開するときは、最初にこのファイルを読みます。作業を終えるときは、必ずこのファイルを更新します。

最終更新: 2026-12-28

## 現在地

Phase 0(実現性の確認)、Phase 2(最小構成)、Phase 3(自律的な連続開発)が終わりました。許可したIssueを選び、隔離した中で実行し、検証してPRを作り、異常から復旧するところまで動きます。常駐の[手順書](ja/install.md)もあります。

2026-12-27に、本物のGitHubとClaude Codeで[検証シナリオ](#検証シナリオと受け入れ条件)を動かし、期待したとおりの結果になりました。VS Codeとすべての端末を閉じても動き続けること([F05-2](features/F05-operation.md#受け入れ条件))も確かめました。

開発PCでは、`agent-dispatcher-test`を見張るサービス`agent-dispatcher@test`と、WSL2を開いたままにするWindowsのタスクが動いています。

| 機能 | 内容 | 状態 |
|---|---|---|
| [F01](features/F01-task-selection.md) | タスクの選択 | 完了 |
| [F02](features/F02-worker.md) | Workerの実行 | 完了 |
| [F03](features/F03-results.md) | 検証とPull Request | 完了 |
| [F04](features/F04-state.md) | 状態と異常時の動作 | 完了 |
| [F05](features/F05-operation.md) | 設定、CLI、常駐 | 完了 |
| [F06](features/F06-security.md) | 隔離、秘密、利用量 | 完了 |

## 次の一手

Phase 4(最初の適用)の準備中です。runtime-inspector-for-zephyrに、ラベル3種類と最初のIssue 3件([#104](https://github.com/sa-kei728/runtime-inspector-for-zephyr/issues/104)、[#105](https://github.com/sa-kei728/runtime-inspector-for-zephyr/issues/105)、[#106](https://github.com/sa-kei728/runtime-inspector-for-zephyr/issues/106))を作り、開発者の許可を受けて`agent:ready`を付けました。まだ動かしていません。開発PCの設定`zephyr.toml`は、専用のトークンのファイル`github-token-zephyr`を使います。それを置くまで、`check`のGitHubの項目はNGになります。

1. runtime-inspector-for-zephyrだけのGitHubトークンを作り、`github-token-zephyr`に置く(開発者。[手順](ja/install.md#2-トークンを置く))。
2. `check`を通し、許可した3件を動かして、時間、メモリ、利用枠の増え方を測る。目安として、対象リポジトリのテスト一式は、隔離の外で1回測ると436件で9分32秒だった(2026-12-28、`f52e2e6`、省略2件)。
3. 測った結果で、[仮の数値](requirements.md)を決め直す。

## 開発計画

| 段階 | すること | 終わりの条件 |
|---|---|---|
| Phase 0 実現性の確認 | 本体を作る前に、手作業のコマンドで、`systemd-run`、`srt`、`claude -p`を組み合わせて動かす。最初の対象リポジトリの複製でテストまで行い、pushはしない | F05-5とF06-1、F06-2の内容が、手作業で確かめられる。だめなら、Dockerに変えて同じことを確かめる |
| Phase 2 最小構成 | 文書の整合性チェックとCI。設定、`check`、`plan`、タスクの選択、1つのWorker、隔離、ログ。GitHubには書かない | F01-1からF01-7、F05-3、F05-6、F05-7、F06-1、F06-2、F06-4、F06-6が、模擬のWorkerとGitHubで通る。F02-1が本物で通る |
| Phase 3 自律的な連続開発 | 検証とPR、複数のWorker、停止と復旧、利用制限、常駐 | すべての受け入れ条件が通る。テスト専用のリポジトリで、下の検証シナリオが通る |
| Phase 4 最初の適用 | runtime-inspector-for-zephyrで、許可したIssue 3件を動かす | 検証シナリオが通り、仮の数値を計測から決め直している |

元の案との違いは2つです。Phase 0を加えたことと、隔離をPhase 2に入れたことです。元の案では、隔離をどの段階で作るかが書かれていませんでした。

### 検証シナリオと受け入れ条件

| 元の案のシナリオ | 確かめる条件 |
|---|---|
| 1、2。3件のうち2件が、独立した環境で動く | F01-2、F02-2、F02-3 |
| 3、4。既存のルールに従って実装、テスト、PR作成を行う | F02-1、F03-2、F03-3 |
| 5。残りの1件に着手する | F02-4 |
| 6。VS Codeを閉じても動く | F05-2 |
| 7。再起動しても重複しない | F01-5、F03-6、F04-7 |
| 8。判断が必要なIssueだけが止まる | F03-5、F04-10 |
| 9。自動マージしない | F03-7 |

テスト専用の非公開リポジトリ`sa-kei728/agent-dispatcher-test`で、1回通しました。同時に動くのは2つまでの設定です。

| Issue | 許可 | 結果(どれも期待どおり) |
|---|---|---|
| #1 slug、#2 単語を数える(優先度が高い)、#3 折り返し | した | #2、#1の順に始まり、空くと#3が始まった。それぞれPRが1つできた。モジュールの1行目は`# Issue: #<番号>`(スキルにだけ書いたルール)で、省略したテストは未確認として先頭に出た |
| #4 題名の切り詰め | した | REQ-001と矛盾するので、PRを作らず、質問を1回コメントして判断待ちになった |
| #5 切り詰めの印 | した | #4に依存するので、始まらなかった |
| #6 大文字の割合 | していない | 始まらなかった |

- #2をPRにしている途中で、Dispatcherを強制終了した。#1のWorkerはそのまま最後まで動いた。起動し直すと続きから進み、WorkerもPRも増えなかった。
- PRのCIは3件とも通り、マージされずにレビュー待ちのままだった。
- 作業中に見つけた課題が2件、許可のないIssueとして登録された。
- 2つのトークンは、状態、ログ、作業領域のどこにもなかった。
- 1つのタスクは、開始から報告まで15秒から40秒だった。小さな題材なので、Phase 4の見積もりには使えない。

このシナリオでは、レビューの後の続き、マージの後の片付け、利用制限を、本物のGitHubとClaude Codeでは確かめていません。自動テストでは確かめています。

## 開発PCの準備

エージェントは、セッションの最初に、下のものがあるかを確かめます。足りなければ、入れるコマンドと、誰が実行するかを最初の返事に示します(`AGENTS.md`)。

WSL2のUbuntu 24.04で使います。pstackだけは、Claude Codeを使うPCに入れます。

| 要るもの | 使うとき | 入れるコマンド | 実行する人 |
|---|---|---|---|
| `bubblewrap`、`socat`、`ripgrep` | いつも | `sudo apt-get install bubblewrap socat ripgrep` | 開発者。パスワードが必要なため |
| Node.js 22.12以降、`srt` 0.0.84、Claude Code | いつも | [Phase 0の準備](phase0.md#準備) | エージェント。開発者の了解を得てから |
| Claudeのトークン | 本物のClaude Codeを動かすとき | [Phase 0の準備](phase0.md#準備) | 開発者。ブラウザーでのログインが必要なため |
| `~/zephyrproject`とZephyr SDK | F05-5のテストと、Phase 4 | [runtime-inspectorのF01](https://github.com/sa-kei728/runtime-inspector-for-zephyr/blob/main/docs/features/F01-connection.md)の手順 | 開発者 |
| GitHubのトークン | 本物のリポジトリで使うとき。`plan`だけなら読み取り、`run`には書き込みの権限 | [手順書の2](ja/install.md#2-トークンを置く) | 開発者。GitHubの画面で作るため |
| pstackのプラグイン | いつでも。なくても作業はできる | [harness.md](ja/harness.md#導入) | 開発者 |

今の開発PCには、すべてあります(2026-12-27)。GitHubのトークンは、`agent-dispatcher-test`のために作ったものです。Claudeのトークンの期限は、発行から1年です。CPUは16、WSL2のメモリは15 GBです。ログアウト後もサービスを続ける設定(linger)は有効で、Windowsの`.wslconfig`はありません。

## 未解決事項

1つの機能だけに関わるものは、各機能仕様の「未決事項」にあります。
