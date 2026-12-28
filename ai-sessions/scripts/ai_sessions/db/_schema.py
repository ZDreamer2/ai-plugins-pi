"""SQLite schema definitions, FTS5 indexes, and analytical views for ai-sessions."""

from __future__ import annotations

import sqlite3

SESSIONS_SCHEMA_VERSION = 1
RETRO_SCHEMA_VERSION = 1

_SUPPORTS_STRICT = sqlite3.sqlite_version_info >= (3, 37, 0)
_STRICT = " STRICT" if _SUPPORTS_STRICT else ""

SESSIONS_DDL = f"""
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
){_STRICT};

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    harness TEXT NOT NULL,
    kind TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    real_path TEXT,
    size_bytes INTEGER,
    mtime_ns INTEGER,
    committed_offset INTEGER NOT NULL DEFAULT 0,
    committed_line INTEGER NOT NULL DEFAULT 0,
    checkpoint_hash TEXT,
    adapter_version TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ok',
    error_text TEXT,
    last_synced_at INTEGER NOT NULL
){_STRICT};

CREATE TABLE IF NOT EXISTS workspaces (
    id INTEGER PRIMARY KEY,
    machine TEXT NOT NULL DEFAULT 'local',
    root_path TEXT NOT NULL,
    project_key TEXT,
    label TEXT,
    metadata_json TEXT,
    UNIQUE (machine, root_path)
){_STRICT};

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL UNIQUE,
    harness TEXT NOT NULL,
    namespace TEXT NOT NULL DEFAULT 'local',
    native_id TEXT NOT NULL,
    workspace_id INTEGER REFERENCES workspaces(id),
    cwd TEXT,
    title TEXT,
    started_at INTEGER,
    last_event_at INTEGER,
    ended_at INTEGER,
    native_status TEXT,
    is_stub INTEGER NOT NULL DEFAULT 0,
    source_id INTEGER REFERENCES sources(id),
    metadata_json TEXT,
    UNIQUE (harness, namespace, native_id)
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_sessions_workspace_start ON sessions(workspace_id, started_at);
CREATE INDEX IF NOT EXISTS idx_sessions_harness_start ON sessions(harness, started_at);
CREATE INDEX IF NOT EXISTS idx_sessions_last_event ON sessions(last_event_at);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL UNIQUE,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    native_id TEXT,
    parent_event_id INTEGER REFERENCES events(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,
    native_kind TEXT,
    occurred_at INTEGER,
    tz_offset_min INTEGER,
    duration_ms INTEGER,
    source_id INTEGER REFERENCES sources(id),
    line_no INTEGER,
    step_index INTEGER,
    byte_offset INTEGER,
    byte_length INTEGER,
    metadata_json TEXT,
    UNIQUE (session_id, seq)
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_events_session_time ON events(session_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_events_parent ON events(parent_event_id) WHERE parent_event_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_events_session_native ON events(session_id, native_id) WHERE native_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL DEFAULT 0,
    role TEXT NOT NULL,
    body TEXT,
    body_chars INTEGER NOT NULL DEFAULT 0,
    body_hash TEXT,
    is_truncated INTEGER NOT NULL DEFAULT 0,
    thinking_present INTEGER NOT NULL DEFAULT 0,
    thinking_chars INTEGER,
    model TEXT,
    provider TEXT,
    thinking_level TEXT,
    stop_reason TEXT,
    metadata_json TEXT,
    UNIQUE (event_id, ordinal)
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_messages_session_role ON messages(session_id, role, id);

CREATE TABLE IF NOT EXISTS prompt_texts (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    clean_text TEXT NOT NULL,
    normalized_text TEXT NOT NULL,
    normalized_hash TEXT NOT NULL,
    template_text TEXT,
    template_hash TEXT,
    removed_chars INTEGER NOT NULL DEFAULT 0,
    extraction_method TEXT NOT NULL,
    normalizer_version TEXT NOT NULL
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_prompt_texts_norm_hash ON prompt_texts(normalized_hash);
CREATE INDEX IF NOT EXISTS idx_prompt_texts_tmpl_hash ON prompt_texts(template_hash) WHERE template_hash IS NOT NULL;

CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL UNIQUE,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL DEFAULT 0,
    native_call_id TEXT,
    tool_name TEXT NOT NULL,
    tool_namespace TEXT,
    canonical_name TEXT NOT NULL,
    capability TEXT NOT NULL,
    started_at INTEGER,
    args_json TEXT,
    args_hash TEXT,
    args_bytes INTEGER,
    UNIQUE (event_id, ordinal)
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id, id);
CREATE INDEX IF NOT EXISTS idx_tool_calls_cap ON tool_calls(capability, canonical_name);
CREATE INDEX IF NOT EXISTS idx_tool_calls_native ON tool_calls(session_id, native_call_id) WHERE native_call_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS tool_results (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL DEFAULT 0,
    tool_call_id INTEGER REFERENCES tool_calls(id) ON DELETE SET NULL,
    native_call_id TEXT,
    tool_name TEXT,
    native_status TEXT,
    is_error INTEGER,
    exit_code INTEGER,
    duration_ms INTEGER,
    output_bytes INTEGER,
    summary TEXT,
    error_text TEXT,
    match_method TEXT,
    match_confidence REAL,
    UNIQUE (event_id, ordinal)
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_tool_results_call ON tool_results(tool_call_id) WHERE tool_call_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tool_results_errors ON tool_results(session_id, id) WHERE is_error = 1 OR (exit_code IS NOT NULL AND exit_code != 0);

CREATE TABLE IF NOT EXISTS file_accesses (
    id INTEGER PRIMARY KEY,
    tool_call_id INTEGER NOT NULL REFERENCES tool_calls(id) ON DELETE CASCADE,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL DEFAULT 0,
    operation TEXT NOT NULL,
    raw_path TEXT NOT NULL,
    absolute_path TEXT,
    workspace_id INTEGER REFERENCES workspaces(id),
    relative_path TEXT,
    start_line INTEGER,
    end_line INTEGER,
    method TEXT NOT NULL DEFAULT 'tool_arg',
    UNIQUE (tool_call_id, ordinal)
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_file_accesses_path ON file_accesses(workspace_id, relative_path, operation);
CREATE INDEX IF NOT EXISTS idx_file_accesses_session ON file_accesses(session_id, operation);

CREATE TABLE IF NOT EXISTS shell_commands (
    id INTEGER PRIMARY KEY,
    tool_call_id INTEGER NOT NULL UNIQUE REFERENCES tool_calls(id) ON DELETE CASCADE,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    command TEXT NOT NULL,
    cwd TEXT,
    executable TEXT,
    command_head TEXT,
    normalized_command TEXT,
    command_hash TEXT NOT NULL,
    background INTEGER
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_shell_commands_head ON shell_commands(command_head);
CREATE INDEX IF NOT EXISTS idx_shell_commands_session ON shell_commands(session_id);

CREATE TABLE IF NOT EXISTS skill_invocations (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
    tool_call_id INTEGER REFERENCES tool_calls(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    subcommand TEXT,
    raw_name TEXT,
    arguments TEXT,
    source_path TEXT,
    content_hash TEXT,
    method TEXT NOT NULL
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_skill_invocations_name ON skill_invocations(name, subcommand);
CREATE INDEX IF NOT EXISTS idx_skill_invocations_session ON skill_invocations(session_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_skill_invocations_dedup ON skill_invocations(event_id, kind, name, method, COALESCE(tool_call_id, -1));

CREATE TABLE IF NOT EXISTS model_usage (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL DEFAULT 0,
    provider TEXT,
    model TEXT,
    thinking_level TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cache_read_tokens INTEGER,
    cache_write_tokens INTEGER,
    reasoning_tokens INTEGER,
    total_tokens INTEGER,
    reported_cost_micros INTEGER,
    duration_ms INTEGER,
    usage_semantics TEXT NOT NULL,
    metadata_json TEXT,
    UNIQUE (event_id, ordinal)
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_model_usage_session ON model_usage(session_id);
CREATE INDEX IF NOT EXISTS idx_model_usage_model ON model_usage(model);

CREATE TABLE IF NOT EXISTS session_links (
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL UNIQUE,
    from_session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    to_session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    channel TEXT NOT NULL,
    trigger_event_id INTEGER REFERENCES events(id) ON DELETE SET NULL,
    tool_call_id INTEGER REFERENCES tool_calls(id) ON DELETE SET NULL,
    occurred_at INTEGER,
    resolution TEXT NOT NULL DEFAULT 'confirmed',
    confidence REAL,
    metadata_json TEXT
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_session_links_from ON session_links(from_session_id, kind, occurred_at);
CREATE INDEX IF NOT EXISTS idx_session_links_to ON session_links(to_session_id, kind, occurred_at);
CREATE INDEX IF NOT EXISTS idx_session_links_tool_call ON session_links(tool_call_id) WHERE tool_call_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS session_link_evidence (
    id INTEGER PRIMARY KEY,
    link_id INTEGER NOT NULL REFERENCES session_links(id) ON DELETE CASCADE,
    event_id INTEGER REFERENCES events(id) ON DELETE SET NULL,
    source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
    evidence_kind TEXT NOT NULL,
    method TEXT NOT NULL,
    confidence REAL,
    details_json TEXT
){_STRICT};

CREATE UNIQUE INDEX IF NOT EXISTS idx_link_evidence_dedup
    ON session_link_evidence(link_id, evidence_kind, COALESCE(event_id, -1), COALESCE(source_id, -1));

CREATE TABLE IF NOT EXISTS link_observations (
    id INTEGER PRIMARY KEY,
    source_session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    event_id INTEGER REFERENCES events(id) ON DELETE CASCADE,
    tool_call_id INTEGER REFERENCES tool_calls(id) ON DELETE CASCADE,
    channel TEXT NOT NULL,
    obs_kind TEXT NOT NULL,
    target_harness TEXT,
    target_native_id TEXT,
    target_path TEXT,
    alias TEXT,
    occurred_at INTEGER,
    payload_json TEXT
){_STRICT};

CREATE UNIQUE INDEX IF NOT EXISTS idx_link_obs_dedup
    ON link_observations(
        source_session_id,
        channel,
        obs_kind,
        COALESCE(event_id, -1),
        COALESCE(tool_call_id, -1),
        COALESCE(target_native_id, ''),
        COALESCE(target_path, ''),
        COALESCE(alias, '')
    );
CREATE INDEX IF NOT EXISTS idx_link_obs_channel ON link_observations(channel, obs_kind);

CREATE TABLE IF NOT EXISTS human_history (
    id INTEGER PRIMARY KEY,
    harness TEXT NOT NULL,
    conversation_native_id TEXT,
    workspace TEXT,
    occurred_at INTEGER,
    normalized_hash TEXT NOT NULL,
    clean_text TEXT NOT NULL,
    entry_type TEXT,
    source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
    line_no INTEGER NOT NULL,
    UNIQUE (source_id, line_no)
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_human_history_conv ON human_history(harness, conversation_native_id, normalized_hash);

CREATE TABLE IF NOT EXISTS prompt_attributions (
    id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    sender_kind TEXT NOT NULL,
    sender_session_id INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
    link_id INTEGER REFERENCES session_links(id) ON DELETE SET NULL,
    channel TEXT,
    method TEXT NOT NULL,
    confidence REAL,
    status TEXT NOT NULL DEFAULT 'accepted',
    evidence_json TEXT
){_STRICT};

CREATE UNIQUE INDEX IF NOT EXISTS idx_prompt_attr_accepted
    ON prompt_attributions(message_id) WHERE status = 'accepted';
CREATE INDEX IF NOT EXISTS idx_prompt_attr_sender ON prompt_attributions(sender_kind, status);

CREATE VIRTUAL TABLE IF NOT EXISTS message_fts USING fts5(
    user_body,
    agent_body,
    tokenize = 'unicode61 remove_diacritics 2',
    prefix = '1 2 3'
);

CREATE VIRTUAL TABLE IF NOT EXISTS command_fts USING fts5(
    command,
    tokenize = 'unicode61 remove_diacritics 2',
    prefix = '1 2 3'
);

CREATE VIRTUAL TABLE IF NOT EXISTS error_fts USING fts5(
    error_text,
    tokenize = 'unicode61 remove_diacritics 2',
    prefix = '1 2 3'
);
"""

SESSIONS_VIEWS_DDL = """
DROP VIEW IF EXISTS v_sessions_summary;
CREATE VIEW v_sessions_summary AS
WITH msg_agg AS (
    SELECT
        session_id,
        SUM(CASE WHEN role = 'user' THEN 1 ELSE 0 END) AS user_messages,
        SUM(CASE WHEN role = 'assistant' THEN 1 ELSE 0 END) AS assistant_messages
    FROM messages
    GROUP BY session_id
),
tc_agg AS (
    SELECT session_id, COUNT(*) AS tool_calls
    FROM tool_calls
    GROUP BY session_id
),
tr_agg AS (
    SELECT
        session_id,
        SUM(CASE WHEN is_error = 1 OR (exit_code IS NOT NULL AND exit_code != 0) THEN 1 ELSE 0 END) AS tool_errors
    FROM tool_results
    GROUP BY session_id
),
usage_agg AS (
    SELECT
        session_id,
        SUM(input_tokens) AS input_tokens,
        SUM(output_tokens) AS output_tokens,
        SUM(cache_read_tokens) AS cache_read_tokens,
        SUM(cache_write_tokens) AS cache_write_tokens,
        SUM(reasoning_tokens) AS reasoning_tokens,
        SUM(reported_cost_micros) AS cost_micros,
        MAX(model) AS last_model
    FROM model_usage
    GROUP BY session_id
),
comp_agg AS (
    SELECT session_id, COUNT(*) AS compactions
    FROM events
    WHERE kind = 'compaction'
    GROUP BY session_id
),
inbound_spawn AS (
    SELECT
        to_session_id AS session_id,
        COUNT(*) AS inbound_spawn_count,
        MIN(channel) AS spawn_channel
    FROM session_links
    WHERE kind IN ('spawn', 'parent', 'delegate', 'coordinate') AND resolution != 'rejected'
    GROUP BY to_session_id
),
first_attr AS (
    SELECT m.session_id, pa.sender_kind, pa.channel AS attr_channel
    FROM messages m
    JOIN events e ON e.id = m.event_id
    JOIN prompt_attributions pa ON pa.message_id = m.id AND pa.status = 'accepted'
    WHERE m.role = 'user'
      AND e.seq = (
          SELECT MIN(e2.seq)
          FROM messages m2
          JOIN events e2 ON e2.id = m2.event_id
          WHERE m2.session_id = m.session_id AND m2.role = 'user'
      )
)
SELECT
    s.id,
    s.uid,
    s.harness,
    s.namespace,
    s.native_id,
    s.title,
    s.cwd,
    w.root_path AS workspace_path,
    w.project_key,
    w.label AS workspace_label,
    s.started_at,
    s.last_event_at,
    s.ended_at,
    CASE
        WHEN s.started_at IS NOT NULL AND COALESCE(s.ended_at, s.last_event_at) IS NOT NULL
        THEN COALESCE(s.ended_at, s.last_event_at) - s.started_at
        ELSE NULL
    END AS duration_ms,
    s.native_status,
    s.is_stub,
    COALESCE(fa.sender_kind, CASE WHEN COALESCE(ins.inbound_spawn_count, 0) > 0 THEN 'session' ELSE 'unknown' END) AS initiator,
    ins.spawn_channel,
    COALESCE(ma.user_messages, 0) AS user_messages,
    COALESCE(ma.assistant_messages, 0) AS assistant_messages,
    COALESCE(tc.tool_calls, 0) AS tool_calls,
    COALESCE(tr.tool_errors, 0) AS tool_errors,
    COALESCE(ca.compactions, 0) AS compactions,
    ua.last_model AS primary_model,
    ua.input_tokens,
    ua.output_tokens,
    ua.cache_read_tokens,
    ua.cache_write_tokens,
    ua.reasoning_tokens,
    ua.cost_micros
FROM sessions s
LEFT JOIN workspaces w ON w.id = s.workspace_id
LEFT JOIN msg_agg ma ON ma.session_id = s.id
LEFT JOIN tc_agg tc ON tc.session_id = s.id
LEFT JOIN tr_agg tr ON tr.session_id = s.id
LEFT JOIN usage_agg ua ON ua.session_id = s.id
LEFT JOIN comp_agg ca ON ca.session_id = s.id
LEFT JOIN inbound_spawn ins ON ins.session_id = s.id
LEFT JOIN first_attr fa ON fa.session_id = s.id;

DROP VIEW IF EXISTS v_human_prompts;
CREATE VIEW v_human_prompts AS
SELECT
    m.id AS message_id,
    s.id AS session_id,
    s.uid AS session_uid,
    s.harness,
    s.title AS session_title,
    s.cwd,
    w.project_key,
    w.label AS workspace_label,
    e.id AS event_id,
    e.uid AS event_uid,
    e.seq,
    e.occurred_at,
    e.tz_offset_min,
    e.line_no,
    e.step_index,
    ROW_NUMBER() OVER (PARTITION BY m.session_id ORDER BY e.seq, m.ordinal) - 1 AS turn_index,
    pt.clean_text,
    pt.normalized_text,
    pt.normalized_hash,
    pt.template_text,
    pt.template_hash,
    pt.removed_chars,
    pa.sender_kind,
    pa.channel AS attribution_channel,
    pa.method AS attribution_method,
    pa.confidence AS attribution_confidence,
    m.metadata_json
FROM messages m
JOIN events e ON e.id = m.event_id
JOIN sessions s ON s.id = m.session_id
LEFT JOIN workspaces w ON w.id = s.workspace_id
JOIN prompt_texts pt ON pt.message_id = m.id
LEFT JOIN prompt_attributions pa ON pa.message_id = m.id AND pa.status = 'accepted'
WHERE m.role = 'user';

DROP VIEW IF EXISTS v_session_graph;
CREATE VIEW v_session_graph AS
SELECT
    sl.id AS link_id,
    sl.uid AS link_uid,
    sl.kind,
    sl.channel,
    sl.occurred_at,
    sl.resolution,
    sl.confidence,
    sf.uid AS from_uid,
    sf.harness AS from_harness,
    sf.title AS from_title,
    sf.cwd AS from_cwd,
    st.uid AS to_uid,
    st.harness AS to_harness,
    st.title AS to_title,
    st.cwd AS to_cwd,
    st.is_stub AS to_is_stub,
    sl.metadata_json
FROM session_links sl
JOIN sessions sf ON sf.id = sl.from_session_id
JOIN sessions st ON st.id = sl.to_session_id;

DROP VIEW IF EXISTS v_tool_errors;
CREATE VIEW v_tool_errors AS
SELECT
    tr.id AS tool_result_id,
    s.uid AS session_uid,
    s.harness,
    w.project_key,
    e.occurred_at,
    e.seq,
    e.line_no,
    e.step_index,
    tc.uid AS tool_call_uid,
    COALESCE(tc.tool_name, tr.tool_name) AS tool_name,
    tc.canonical_name,
    tc.capability,
    sc.command_head,
    sc.command,
    tr.is_error,
    tr.exit_code,
    tr.duration_ms,
    tr.error_text,
    tr.summary
FROM tool_results tr
JOIN events e ON e.id = tr.event_id
JOIN sessions s ON s.id = tr.session_id
LEFT JOIN workspaces w ON w.id = s.workspace_id
LEFT JOIN tool_calls tc ON tc.id = tr.tool_call_id
LEFT JOIN shell_commands sc ON sc.tool_call_id = tc.id
WHERE tr.is_error = 1 OR (tr.exit_code IS NOT NULL AND tr.exit_code != 0);
"""

RETRO_DDL = f"""
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
){_STRICT};

CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    model TEXT,
    prompt_version TEXT,
    window_start INTEGER,
    window_end INTEGER,
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    status TEXT NOT NULL DEFAULT 'running',
    summary_md TEXT,
    metadata_json TEXT
){_STRICT};

CREATE TABLE IF NOT EXISTS annotations (
    id INTEGER PRIMARY KEY,
    run_id INTEGER REFERENCES analysis_runs(id) ON DELETE SET NULL,
    target_kind TEXT NOT NULL,
    target_uid TEXT NOT NULL,
    facet TEXT NOT NULL,
    value_json TEXT NOT NULL,
    confidence REAL,
    explanation TEXT,
    target_content_hash TEXT,
    created_at INTEGER NOT NULL
){_STRICT};

CREATE INDEX IF NOT EXISTS idx_annotations_target ON annotations(target_kind, target_uid, facet);

CREATE TABLE IF NOT EXISTS patterns (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    recommendation TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
){_STRICT};

CREATE TABLE IF NOT EXISTS pattern_occurrences (
    id INTEGER PRIMARY KEY,
    pattern_id INTEGER NOT NULL REFERENCES patterns(id) ON DELETE CASCADE,
    run_id INTEGER REFERENCES analysis_runs(id) ON DELETE SET NULL,
    target_kind TEXT NOT NULL,
    target_uid TEXT NOT NULL,
    confidence REAL,
    quote TEXT,
    evidence_json TEXT,
    created_at INTEGER NOT NULL,
    UNIQUE (pattern_id, target_kind, target_uid)
){_STRICT};

CREATE TABLE IF NOT EXISTS manual_overrides (
    id INTEGER PRIMARY KEY,
    target_kind TEXT NOT NULL,
    target_uid TEXT NOT NULL,
    facet TEXT NOT NULL,
    value_json TEXT NOT NULL,
    reason TEXT,
    created_at INTEGER NOT NULL,
    UNIQUE (target_kind, target_uid, facet)
){_STRICT};
"""


def ensure_sessions_schema(conn: sqlite3.Connection) -> None:
    """Create or migrate tables, FTS5 indexes, and views in sessions.db."""
    conn.executescript(SESSIONS_DDL)
    conn.executescript(SESSIONS_VIEWS_DDL)
    conn.execute(f"PRAGMA user_version = {SESSIONS_SCHEMA_VERSION}")
    conn.execute(
        "INSERT INTO meta(key, value) VALUES ('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(SESSIONS_SCHEMA_VERSION),),
    )
    conn.commit()


def ensure_retro_schema(conn: sqlite3.Connection) -> None:
    """Create or migrate tables in retrospectives.db."""
    conn.executescript(RETRO_DDL)
    conn.execute(f"PRAGMA user_version = {RETRO_SCHEMA_VERSION}")
    conn.execute(
        "INSERT INTO meta(key, value) VALUES ('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(RETRO_SCHEMA_VERSION),),
    )
    conn.commit()
