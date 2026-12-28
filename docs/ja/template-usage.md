# テンプレートの使い方

[English](../template-usage.md)

このテンプレートは、言語やフレームワークを問わず、エージェントを活用した開発を始めるための土台です。新しいリポジトリの設定が終わったら、このファイルと英語版を削除してください。

## 含まれるもの

| パス | 用途 |
|---|---|
| `README.md`、`README.ja.md` | プロジェクト用 README のひな形 |
| `AGENTS.md` | すべてのコーディングエージェントに共通の指示 |
| `CLAUDE.md` | Claude Code に `AGENTS.md` を読み込ませる |
| `.claude/settings.json` | [pstack プラグイン](harness.md)の宣言と、そのファイルの読み取り許可 |
| `.claude/skills/pstack-auto/` | Claude Code が [pstack のスキルを選ぶ](harness.md#使い方)ための指示 |
| `.claude/skills/freeze-project/` | [開発を凍結し](#開発の凍結)、次に生かす手順 |
| `.claude/skills/refine-requirements/` | コンセプトを決め、[要求を見直す](#要求の見直し)手順と、どのプロジェクトでも共通の9つの指標 |
| `.claude/skills/track-work/` | [作業をissueに記録する](#作業をissueに記録する)ルール |
| `.github/ISSUE_TEMPLATE/`、`.github/pull_request_template.md` | issueとプルリクエストのひな形(日本語。英語の短い説明付き) |
| `docs/` | 英語の文書 |
| `docs/ja/` | 日本語訳(英語版と同じファイル名) |
| `scripts/` | [開発ツール](tools.md)の導入スクリプト |
| `.editorconfig`、`.gitattributes`、`.gitignore` | 言語に依存しない既定の設定 |

## リポジトリを作成する

GitHub で **Use this template** > **Create a new repository** を選びます。GitHub CLI では次のとおりです。

```sh
gh repo create <new-repo> --template <owner>/AgentDevelopment --private --clone
```

テンプレートの管理者は、事前に **Settings > General > Template repository** を有効にしてください。

## 新しいリポジトリのチェックリスト

- [ ] `README.md` と `README.ja.md` を記入する。
- [ ] `AGENTS.md` にプロジェクトの概要とコマンドを記入する。
- [ ] 何かを作る前に、エージェントとコンセプトを決め、全体の見本を1つ見る。その後で、最初の要求を `docs/requirements.md` に書く。エージェントに、スキル `refine-requirements` に従うよう頼む。要求を書かないプロジェクトでは、`AGENTS.md` にある要求についてのルール2つと、`docs/rules.md` とその日本語版の対応する2行を削除する。スキルは残す。コンセプトのルールとスキル `freeze-project` が、その手順0を使う。
- [ ] リポジトリの設定で **Issues** が有効か確かめる。issueを使わないプロジェクトでは、`.github/ISSUE_TEMPLATE/`、スキル `track-work`、`AGENTS.md` のルールを削除する。
- [ ] 必要なら `LICENSE` を追加する。テンプレートには含まれていない。
- [ ] 使用する言語に合わせて `.gitignore` に除外設定を追加する。
- [ ] pstack を使い続けるか決める。外す手順は [harness.md](harness.md#取り外し) を参照。
- [ ] 日英併記が不要なら、`README.ja.md` と `docs/ja/`、それらへのリンク、`AGENTS.md` の翻訳ルールを削除する。
- [ ] `docs/template-usage.md` と `docs/ja/template-usage.md`、README からのリンクを削除する。

## 要求の見直し

最初の要求を書く前に、エージェントは、コンセプトの7つの点を利用者と決めます。使う人と受け取る人、価値、良い例と悪い例、分野の知識、素材、判断する人、いちばん大きなリスクです。次に、本物の入力から手で作った全体の見本を1つ見せます。下の指標は、この代わりになりません。コンセプトが誤っていても、すべて満点になることがあります。

スキル [`refine-requirements`](../../.claude/skills/refine-requirements/SKILL.md) は、要求の書き方、漏れと矛盾の探し方、次の9つの指標の数え方をエージェントに指示します。

1. 理由がある要求
2. 内容が1つだけの要求
3. 意見に頼らず合否を決められる要求
4. 完了した機能の要求のうち、受け入れ条件がすべて確かめるもの
5. 通ったテストに書かれている受け入れ条件
6. 決める場所が書かれている仮の数値
7. 要求か、ない理由がある品質特性(ISO/IEC 25010:2023)
8. 答えのある、インターフェースごとの異常な場合
9. 解決していない矛盾

1つのプロジェクトだけで数え方を変えないでください。結果を比べられなくなります。変えるときは、テンプレートのスキルを直します。各プロジェクトは、[テンプレートのルールを取り込む](rules.md#テンプレートのルールを取り込む)の節のとおりに、変更を自分で取り込みます。

実例は [runtime-inspector-for-zephyr](https://github.com/sa-kei728/runtime-inspector-for-zephyr/blob/main/docs/requirements.md) にあります。指標の一部を検査するスクリプトもあります。

## 開発の凍結

プロジェクトを止めるとき、エージェントはスキル [`freeze-project`](../../.claude/skills/freeze-project/SKILL.md) に従います。作業と、定期点検と、Dependabotのプルリクエストを止め、リポジトリにそう書き、経過を振り返ります。続けて、そのプロジェクトや似たプロジェクトを始める前に、はっきりさせることを書き、どのプロジェクトにも役立つことをこのテンプレートに届けます。凍結を終えるのは、利用者だけです。

## 作業をissueに記録する

人はひな形を使い、エージェントはスキル [`track-work`](../../.claude/skills/track-work/SKILL.md) に従います。どちらも同じ項目を求めるので、変えるときは両方を直してください。

| 型 | 使うとき | 主な項目 |
|---|---|---|
| Bug | 文書のとおりに動かない | 起きたこと、期待した動作、再現手順、環境 |
| Feature | 新しい動作、または動作の変更 | 対応事項、機能に紐づく要求、Acceptance Criteria |
| Task | 作業中に見つかり、後でやること | やること、理由ときっかけ、完了の条件 |

型は、ひな形からGitHubが自動で付けます。組織でも個人のアカウントでも使えます。

## 言語の方針

英語版を正本とします。日本語で読む場合は `README.ja.md` から始めると、ほかの文書は `docs/ja/` にまとまっています。変更するときは、両方の言語を同時に更新してください。
