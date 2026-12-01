-- tokstats server, D1 (SQLite)

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  github_id INTEGER NOT NULL UNIQUE,
  login TEXT NOT NULL UNIQUE COLLATE NOCASE,
  public INTEGER NOT NULL DEFAULT 0,
  created INTEGER NOT NULL,
  profile TEXT,               -- the computed profile, JSON
  profile_updated INTEGER
);

-- Host tokens: only the SHA-256 of the token is stored.
CREATE TABLE IF NOT EXISTS tokens (
  hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  created INTEGER NOT NULL,
  last_used INTEGER
);
CREATE INDEX IF NOT EXISTS tokens_user ON tokens(user_id);

-- One row per archive host and day, as the CLI sends it.
CREATE TABLE IF NOT EXISTS days (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  host TEXT NOT NULL,
  date TEXT NOT NULL,
  data TEXT NOT NULL,
  received INTEGER NOT NULL,
  PRIMARY KEY (user_id, host, date)
);

-- PRs from the uploads, with the result of the server's own GitHub check.
CREATE TABLE IF NOT EXISTS prs (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  url TEXT NOT NULL,
  state TEXT,                 -- NULL = not checked yet; OPEN, MERGED, CLOSED, UNKNOWN
  merged INTEGER NOT NULL DEFAULT 0,
  author TEXT,
  merged_at TEXT,
  checked INTEGER,
  PRIMARY KEY (user_id, url)
);
CREATE INDEX IF NOT EXISTS prs_check ON prs(state, checked);

CREATE TABLE IF NOT EXISTS link_codes (
  id TEXT PRIMARY KEY,
  code TEXT NOT NULL,
  login TEXT NOT NULL,
  host TEXT NOT NULL,
  expires INTEGER NOT NULL
);
