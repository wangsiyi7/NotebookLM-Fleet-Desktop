PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 1. Accounts (6 Ultra + expandable Pro/Plus/Free)
CREATE TABLE IF NOT EXISTS accounts (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    alias                 TEXT NOT NULL UNIQUE,
    email                 TEXT NOT NULL UNIQUE,
    tier                  TEXT NOT NULL DEFAULT 'ultra'
                          CHECK (tier IN ('ultra', 'pro', 'plus', 'free')),
    nlm_profile           TEXT NOT NULL UNIQUE,
    chrome_profile_dir    TEXT NOT NULL,
    cdp_port              INTEGER,
    source_browser        TEXT NOT NULL DEFAULT 'manual',
    preferred_browser     TEXT,
    authuser_slot         INTEGER,
    last_cookie_sync_at   TEXT,
    last_discovered_at    TEXT,
    tier_verified_at      TEXT,
    is_hub_master         INTEGER NOT NULL DEFAULT 0,
    drive_shared_ready    INTEGER NOT NULL DEFAULT 0,
    nlm_auth_status       TEXT NOT NULL DEFAULT 'unauthenticated'
                          CHECK (nlm_auth_status IN ('ok', 'expiring', 'expired', 'unauthenticated', 'error')),
    official_oauth_status TEXT NOT NULL DEFAULT 'not_configured'
                          CHECK (official_oauth_status IN ('ok', 'expired', 'not_configured', 'error')),
    notebook_limit        INTEGER DEFAULT 500,
    source_limit          INTEGER DEFAULT 600,
    expire_date           TEXT,
    enabled               INTEGER NOT NULL DEFAULT 1,
    note                  TEXT NOT NULL DEFAULT '',
    created_at            TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at            TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 2. Quota Snapshots (5h & weekly compute limits + per-action costs)
CREATE TABLE IF NOT EXISTS quota_snapshots (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id              INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    status                  TEXT NOT NULL,
    five_hour_used_pct      REAL,
    five_hour_remaining_pct REAL,
    five_hour_resets_at     TEXT,
    weekly_used_pct         REAL,
    weekly_remaining_pct    REAL,
    weekly_resets_at        TEXT,
    is_exhausted            INTEGER NOT NULL DEFAULT 0,
    active_window           TEXT,
    actions_json            TEXT NOT NULL DEFAULT '[]',
    error_msg               TEXT,
    captured_at             TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_quota_account_time
    ON quota_snapshots(account_id, captured_at DESC, id DESC);

-- 3. Unified Topics (decoupled from individual accounts via Drive Hub)
CREATE TABLE IF NOT EXISTS topics (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    name              TEXT NOT NULL UNIQUE,
    drive_folder_path TEXT NOT NULL,
    drive_folder_id   TEXT,
    master_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    coupling_mode     TEXT NOT NULL DEFAULT 'shared_with_drive_fallback'
                      CHECK (coupling_mode IN ('shared', 'drive_mirror', 'shared_with_drive_fallback')),
    note              TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at        TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 4. Notebooks inventory across accounts
CREATE TABLE IF NOT EXISTS notebooks (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id              INTEGER REFERENCES topics(id) ON DELETE SET NULL,
    account_id            INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    remote_notebook_id    TEXT NOT NULL,
    title                 TEXT NOT NULL,
    is_master             INTEGER NOT NULL DEFAULT 0,
    role                  TEXT NOT NULL DEFAULT 'owner',
    source_count          INTEGER NOT NULL DEFAULT 0,
    artifact_count        INTEGER NOT NULL DEFAULT 0,
    is_public             INTEGER,
    sharing_synced_at     TEXT,
    shared_emails_json    TEXT NOT NULL DEFAULT '[]',
    studio_stats_json     TEXT NOT NULL DEFAULT '{}',
    remote_artifacts_json TEXT NOT NULL DEFAULT '[]',
    remote_sources_json   TEXT NOT NULL DEFAULT '[]',
    studio_synced_at      TEXT,
    synced_at             TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE(account_id, remote_notebook_id)
);

-- 5. Scheduled & Batch Tasks
CREATE TABLE IF NOT EXISTS tasks (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id             TEXT,
    topic_id             INTEGER REFERENCES topics(id) ON DELETE SET NULL,
    notebook_id          INTEGER REFERENCES notebooks(id) ON DELETE SET NULL,
    task_type            TEXT NOT NULL,
    payload_json         TEXT NOT NULL DEFAULT '{}',
    preferred_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    borrowed_from_owner_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    before_remaining_pct REAL,
    after_remaining_pct  REAL,
    assigned_account_id  INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    tier_requirement     TEXT NOT NULL DEFAULT 'any'
                         CHECK (tier_requirement IN ('any', 'ultra', 'pro_plus', 'free_ok')),
    priority             INTEGER NOT NULL DEFAULT 50,
    status               TEXT NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending', 'waiting_quota', 'running', 'deferred_later', 'done', 'failed', 'canceled')),
    scheduled_after      TEXT,
    est_cost_pct         REAL,
    actual_delta_5h_pct  REAL,
    remote_task_id       TEXT,
    channel_used         TEXT,
    result_artifact_path TEXT,
    result_text          TEXT,
    error_msg            TEXT,
    created_at           TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    started_at           TEXT,
    finished_at          TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_queue
    ON tasks(status, priority, created_at, id);

-- 跟踪一组协作请求，重复提交相同请求标识只读取已有结果。
CREATE TABLE IF NOT EXISTS studio_batches (
    batch_id           TEXT PRIMARY KEY,
    request_id         TEXT NOT NULL UNIQUE,
    request_hash       TEXT NOT NULL,
    notebook_id        INTEGER REFERENCES notebooks(id) ON DELETE SET NULL,
    owner_id           INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    executor_id        INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    policy             TEXT NOT NULL,
    editor_check       TEXT NOT NULL,
    source_count       INTEGER NOT NULL,
    estimated_cost_pct REAL,
    created_at         TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_studio_batch ON tasks(batch_id);

-- 6. Collected Artifacts archived back to Google Drive Hub
CREATE TABLE IF NOT EXISTS artifacts (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id           INTEGER REFERENCES topics(id) ON DELETE SET NULL,
    task_id            INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    account_id         INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    notebook_id        INTEGER REFERENCES notebooks(id) ON DELETE SET NULL,
    remote_artifact_id TEXT,
    kind               TEXT NOT NULL,
    title              TEXT NOT NULL,
    local_drive_path   TEXT,
    created_at         TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 7. Key-value Application Settings
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 8. Bidirectional Cloud Bridge Jobs (Baidu Netdisk <-> Google Drive)
CREATE TABLE IF NOT EXISTS cloud_bridge_jobs (
    job_id                TEXT PRIMARY KEY,
    direction             TEXT NOT NULL CHECK (direction IN ('baidu_to_gdrive', 'gdrive_to_baidu')),
    status                TEXT NOT NULL,
    source_paths_json     TEXT NOT NULL,
    target_dir            TEXT NOT NULL,
    preserve_tree         INTEGER NOT NULL DEFAULT 1,
    skip_existing         INTEGER NOT NULL DEFAULT 1,
    delete_after_sync     INTEGER NOT NULL DEFAULT 0,
    auto_ingest_topic_id  INTEGER REFERENCES topics(id) ON DELETE SET NULL,
    total_files           INTEGER NOT NULL DEFAULT 0,
    completed_files       INTEGER NOT NULL DEFAULT 0,
    skipped_files         INTEGER NOT NULL DEFAULT 0,
    failed_files          INTEGER NOT NULL DEFAULT 0,
    total_bytes           INTEGER NOT NULL DEFAULT 0,
    transferred_bytes     INTEGER NOT NULL DEFAULT 0,
    error_message         TEXT NOT NULL DEFAULT '',
    created_at            REAL NOT NULL,
    updated_at            REAL NOT NULL,
    finished_at           REAL
);

-- 9. Individual File Transfer Items for Cloud Bridge Jobs
CREATE TABLE IF NOT EXISTS cloud_bridge_items (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id            TEXT NOT NULL REFERENCES cloud_bridge_jobs(job_id) ON DELETE CASCADE,
    source_path       TEXT NOT NULL,
    target_path       TEXT NOT NULL,
    fs_id             INTEGER NOT NULL DEFAULT 0,
    file_size         INTEGER NOT NULL DEFAULT 0,
    remote_md5        TEXT NOT NULL DEFAULT '',
    status            TEXT NOT NULL DEFAULT 'pending',
    transferred_bytes INTEGER NOT NULL DEFAULT 0,
    error_message     TEXT NOT NULL DEFAULT '',
    updated_at        REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_bridge_items_job_id
    ON cloud_bridge_items(job_id);

-- 10. Standalone Google Colab Ultra Cloud Transfer Jobs
CREATE TABLE IF NOT EXISTS colab_jobs (
    job_id              TEXT PRIMARY KEY,
    title               TEXT NOT NULL DEFAULT '',
    direction           TEXT NOT NULL CHECK (direction IN ('baidu_to_gdrive', 'gdrive_to_baidu')),
    status              TEXT NOT NULL DEFAULT 'generated',
    source_paths_json   TEXT NOT NULL,
    target_dir          TEXT NOT NULL,
    preserve_tree       INTEGER NOT NULL DEFAULT 1,
    skip_existing       INTEGER NOT NULL DEFAULT 1,
    workers             INTEGER NOT NULL DEFAULT 4,
    parallel_ranges     INTEGER NOT NULL DEFAULT 4,
    daily_limit_gb      INTEGER NOT NULL DEFAULT 700,
    filename            TEXT NOT NULL DEFAULT '',
    saved_path          TEXT NOT NULL DEFAULT '',
    drive_relative_path TEXT NOT NULL DEFAULT '',
    manifest_json       TEXT NOT NULL DEFAULT '{}',
    completed_files     INTEGER NOT NULL DEFAULT 0,
    skipped_files       INTEGER NOT NULL DEFAULT 0,
    failed_files        INTEGER NOT NULL DEFAULT 0,
    transferred_bytes   INTEGER NOT NULL DEFAULT 0,
    elapsed_sec         REAL NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_colab_jobs_created
    ON colab_jobs(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_notebooks_topic_id
    ON notebooks(topic_id);

CREATE INDEX IF NOT EXISTS idx_tasks_assigned_status
    ON tasks(status, assigned_account_id);

CREATE INDEX IF NOT EXISTS idx_tasks_topic_id
    ON tasks(topic_id);

CREATE INDEX IF NOT EXISTS idx_artifacts_topic_nb
    ON artifacts(topic_id, notebook_id);

CREATE INDEX IF NOT EXISTS idx_bridge_jobs_status_created
    ON cloud_bridge_jobs(status, created_at DESC);

-- One entry per paired browser profile. No account secrets are stored here.
CREATE TABLE IF NOT EXISTS browser_bridges (
    browser_kind   TEXT NOT NULL CHECK (browser_kind IN ('edge','chrome')),
    instance_id    TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    detected_count INTEGER NOT NULL,
    PRIMARY KEY (browser_kind, instance_id)
);

-- Browser observations are separate from API authorizations and dispatchable quotas.
CREATE TABLE IF NOT EXISTS browser_usage_samples (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    browser_kind    TEXT NOT NULL CHECK (browser_kind IN ('edge','chrome')),
    authuser        INTEGER NOT NULL CHECK (authuser BETWEEN 0 AND 15),
    observed_at     TEXT NOT NULL,
    ok              INTEGER NOT NULL CHECK (ok IN (0,1)),
    five_used       REAL CHECK (five_used BETWEEN 0 AND 100),
    weekly_used     REAL CHECK (weekly_used BETWEEN 0 AND 100),
    five_reset      TEXT,
    weekly_reset    TEXT,
    reason          TEXT CHECK (reason IN ('signed_out','identity_mismatch','wrong_page',
                         'unavailable','timeout','unsupported','ambiguous','browser_closed','scan_failed')),
    CHECK ((ok=1 AND five_used IS NOT NULL AND weekly_used IS NOT NULL AND reason IS NULL)
        OR (ok=0 AND five_used IS NULL AND weekly_used IS NULL AND five_reset IS NULL
                  AND weekly_reset IS NULL AND reason IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS idx_browser_usage_account_id
    ON browser_usage_samples(account_id, id DESC);

-- A renamed account must not inherit the previous identity's browser readings.
CREATE TRIGGER IF NOT EXISTS browser_usage_identity_change
AFTER UPDATE OF email ON accounts
WHEN lower(trim(OLD.email)) <> lower(trim(NEW.email))
BEGIN
    DELETE FROM browser_usage_samples WHERE account_id = OLD.id;
END;
