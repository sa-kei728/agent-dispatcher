"""Find secrets in a text, and take them out."""

import re
from pathlib import Path

PATTERNS = {
    "GitHubのトークン": r"gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{36,}",
    "Anthropicのキー": r"sk-ant-[A-Za-z0-9_-]{24,}",
    "OpenAIのキー": r"sk-(?:proj|svcacct)-[A-Za-z0-9_-]{24,}|sk-[A-Za-z0-9]{40,}",
    "AWSのアクセスキー": r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "GoogleのAPIキー": r"AIza[A-Za-z0-9_-]{35}",
    "Slackのトークン": r"xox[abeoprs]-[A-Za-z0-9-]{20,}|https://hooks\.slack\.com/services/[A-Za-z0-9/]{30,}",
    "npmのトークン": r"npm_[A-Za-z0-9]{36,}",
    "PyPIのトークン": r"pypi-[A-Za-z0-9_-]{50,}",
    "Stripeのキー": r"[rs]k_live_[A-Za-z0-9]{20,}",
    "秘密鍵": r"-----BEGIN [A-Z ]*PRIVATE KEY-----[A-Za-z0-9+/=\s]*(?:-----END [A-Z ]*PRIVATE KEY-----)?",
}
MARK = "[伏せた文字列: {}]"


class Rules:
    """What counts as a secret: the content of token files, well-known forms, and the patterns of the configuration."""

    def __init__(self, token_files, patterns=()):
        known = [Path(path).read_text(encoding="utf-8").strip() for path in token_files if Path(path).is_file()]
        self.rules = [("Dispatcherの認証情報", re.compile(re.escape(value))) for value in known if value]
        self.rules += [(f"設定の形式{place}", re.compile(pattern)) for place, pattern in enumerate(patterns, 1)]
        self.rules += [(kind, re.compile(pattern)) for kind, pattern in PATTERNS.items()]

    def find(self, text):
        """Return the kinds of the secrets in a text."""
        return [kind for kind, rule in self.rules if rule.search(text)]

    @staticmethod
    def hidden(text):
        """Return the kinds of the secrets that hide() took out of a text."""
        return re.findall(re.escape(MARK).replace(r"\{\}", r"([^\]]*)"), text)

    def hide(self, text):
        for kind, rule in self.rules:
            text = rule.sub(MARK.format(kind), text)
        return text

    def hide_all(self, value):
        """Hide the secrets in every string of a JSON value."""
        if isinstance(value, str):
            return self.hide(value)
        if isinstance(value, list):
            return [self.hide_all(item) for item in value]
        if isinstance(value, dict):
            return {self.hide(name): self.hide_all(item) for name, item in value.items()}
        return value
