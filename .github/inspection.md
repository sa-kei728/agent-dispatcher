終わった項目だけに印を付けます。確認しなかった項目は、理由を書いてください。すぐに終わらないことは、別のissueにします。ルールは`docs/rules.md`(日本語は`docs/ja/rules.md`)にあります。

<!-- Monthly inspection. Tick only what is done, and say why something was left out. Change this list to fit the project. -->

### 依存パッケージ

- [ ] Dependabotのプルリクエストを確認し、チェックが通ったものをマージした
- [ ] 既知の脆弱性の警告が0件である
- [ ] Dependabotが見ないものを確認した(`docs/install.md`とCIの`srt`、Claude Codeの最低のバージョン、Node.js)。上げるときは、F06のテストをすべて動かした

### 対応環境

- [ ] Ubuntu、WSL2、Python、Node.jsに、新しいバージョンや、サポートの終了が近いものがないかを確認した

### issueとリリース

- [ ] 3か月動きのないissueを、続ける、待つ、閉じるのどれかに決めた
- [ ] 脆弱性の報告と、返事をしていないissueやプルリクエストがない
- [ ] ラベル`upstream:bug`の付いた開いているissueについて、相手のプロジェクトでの状況を読み、変わったことをissueに書いた(相手のプロジェクトには書き込まない)
- [ ] 前のリリースの後の変更を見て、新しいバージョンをリリースするかを決めた

### ルールと設定

- [ ] GitHubの設定が、`docs/rules.md`の表とファイルのとおりである(`python3 scripts/setup_github.py --check`)
- [ ] Claudeのトークン(期限は1年)とGitHubのトークンの期限が、1か月以上残っている
- [ ] この1か月に守れなかったルールや、不要になったルールがないかを見直した
