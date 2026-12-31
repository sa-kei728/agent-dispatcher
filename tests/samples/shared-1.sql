BEGIN TRANSACTION;
CREATE TABLE latest (token_file TEXT, name TEXT, value TEXT NOT NULL, recorded_at TEXT NOT NULL, recorded_by TEXT NOT NULL,
                     PRIMARY KEY (token_file, name));
INSERT INTO "latest" VALUES('<claude_token_file>','5時間枠','{"percent": 42.5, "resets_at": 1799157600}','2026-12-30T09:00:00+00:00','owner/sample');
INSERT INTO "latest" VALUES('<claude_token_file>','週の枠','{"percent": 17, "resets_at": 1799244000}','2026-12-30T09:00:00+00:00','owner/sample');
INSERT INTO "latest" VALUES('<claude_token_file>','停止','{"reason": "Claudeの利用制限", "until": 1799157600}','2026-12-30T09:30:00+00:00','owner/sample');
COMMIT;
PRAGMA user_version = 1;
