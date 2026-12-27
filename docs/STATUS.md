# 現在の状況

作業を再開するときは、最初にこのファイルを読みます。作業を終えるときは、必ずこのファイルを更新します。

最終更新: 2026-12-27

## 現在地

Phase 1(要求分析と設計)が終わり、開発者が要求と設計を承認しました。Phase 0(実現性の確認)も終わり、8項目すべてが合格しました([結果](phase0.md#確かめること))。設計は`srt`のまま進めます。Phase 2では、`plan`と、隔離したWorkerの起動、停止、ログまで動きます。検証とPRの作成はまだないので、終わったWorkerは`検証中`のまま止まります。

| 機能 | 内容 | 状態 |
|---|---|---|
| [F01](features/F01-task-selection.md) | タスクの選択 | 作業中 |
| [F02](features/F02-worker.md) | Workerの実行 | 作業中 |
| [F03](features/F03-results.md) | 検証とPull Request | 未着手 |
| [F04](features/F04-state.md) | 状態と異常時の動作 | 未着手 |
| [F05](features/F05-operation.md) | 設定、CLI、常駐 | 作業中 |
| [F06](features/F06-security.md) | 隔離、秘密、利用量 | 作業中 |

## 次の一手

1. 開発者が、[D-013とD-014](decisions.md)を確認し、[PR #1](https://github.com/sa-kei728/agent-dispatcher/pull/1)、[#9](https://github.com/sa-kei728/agent-dispatcher/pull/9)、[#10](https://github.com/sa-kei728/agent-dispatcher/pull/10)、[#11](https://github.com/sa-kei728/agent-dispatcher/pull/11)を、この順にマージする。
2. 開発者が、GitHubの読み取りだけのトークンを置く([F05の設定](features/F05-operation.md#設定))。その後、本物のリポジトリで`check`と`plan`を試す。
3. Phase 3として、検証とPRの作成(F03)を作る。機能ごとの進み具合は、issue #3(F01)から#8(F06)に書く。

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

## 開発PCの準備

エージェントは、セッションの最初に、下のものがあるかを確かめます。足りなければ、入れるコマンドと、誰が実行するかを最初の返事に示します(`AGENTS.md`)。

WSL2のUbuntu 24.04で使います。pstackだけは、Claude Codeを使うPCに入れます。

| 要るもの | 使うとき | 入れるコマンド | 実行する人 |
|---|---|---|---|
| `bubblewrap`、`socat`、`ripgrep` | Phase 0から | `sudo apt-get install bubblewrap socat ripgrep` | 開発者。パスワードが必要なため |
| Node.js 22.12以降、`srt` 0.0.84、Claude Code | Phase 0から | [Phase 0の準備](phase0.md#準備) | エージェント。開発者の了解を得てから |
| Claudeのトークン | Phase 0の項目4から | [Phase 0の準備](phase0.md#準備) | 開発者。ブラウザーでのログインが必要なため |
| `~/zephyrproject`とZephyr SDK | Phase 0の項目2、3と、Phase 4 | [runtime-inspectorのF01](https://github.com/sa-kei728/runtime-inspector-for-zephyr/blob/main/docs/features/F01-connection.md)の手順 | 開発者 |
| GitHubのトークン | Phase 2の終わりに、本物のリポジトリで`plan`を試すとき | [F05の設定](features/F05-operation.md#設定)の場所に置く | 開発者。GitHubの画面で作るため |
| pstackのプラグイン | いつでも。なくても作業はできる | [harness.md](ja/harness.md#導入) | 開発者 |

今の開発PCには、GitHubのトークンのほかはすべてあります(2026-12-27)。Claudeのトークンの期限は、発行から1年です。CPUは16、WSL2のメモリは15 GBです。ログアウト後もサービスを続ける設定(linger)は無効で、Windowsの`.wslconfig`はありません。

## 未解決事項

1つの機能だけに関わるものは、各機能仕様の「未決事項」にあります。
