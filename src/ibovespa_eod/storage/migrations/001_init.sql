BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS source_artifact (
    source TEXT NOT NULL,
    file_sha256 TEXT NOT NULL CHECK (length(file_sha256) = 64 AND file_sha256 NOT GLOB '*[^0-9a-f]*'),
    source_id TEXT NOT NULL,
    dataset TEXT NOT NULL,
    coverage_start TEXT NOT NULL,
    coverage_end TEXT NOT NULL CHECK (coverage_end >= coverage_start),
    published_at TEXT,
    ingested_at TEXT NOT NULL,
    local_path TEXT NOT NULL,
    PRIMARY KEY (source, file_sha256)
);

CREATE TABLE IF NOT EXISTS session (
    trade_date TEXT NOT NULL PRIMARY KEY,
    is_trading_day INTEGER NOT NULL CHECK (is_trading_day IN (0, 1)),
    opens_at TEXT,
    closes_at TEXT,
    calendar_version TEXT NOT NULL,
    published_at TEXT,
    source TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    CHECK (is_trading_day = 0 OR (opens_at IS NOT NULL AND closes_at IS NOT NULL AND opens_at < closes_at)),
    FOREIGN KEY (source, file_sha256) REFERENCES source_artifact
);

CREATE TABLE IF NOT EXISTS instrument (
    instrument_id TEXT NOT NULL PRIMARY KEY,
    asset_type TEXT NOT NULL,
    issuer TEXT NOT NULL,
    published_at TEXT,
    source TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    FOREIGN KEY (source, file_sha256) REFERENCES source_artifact
);

CREATE TABLE IF NOT EXISTS instrument_alias_version (
    instrument_id TEXT NOT NULL REFERENCES instrument,
    valid_from TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    ticker TEXT NOT NULL,
    isin TEXT NOT NULL,
    market TEXT NOT NULL,
    valid_to TEXT CHECK (valid_to >= valid_from),
    published_at TEXT,
    source TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    PRIMARY KEY (instrument_id, valid_from, revision_id),
    FOREIGN KEY (source, file_sha256) REFERENCES source_artifact
);

CREATE TABLE IF NOT EXISTS price_eod_version (
    instrument_id TEXT NOT NULL REFERENCES instrument,
    trade_date TEXT NOT NULL REFERENCES session,
    source TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    raw_close TEXT NOT NULL,
    quotation_factor INTEGER NOT NULL CHECK (quotation_factor > 0),
    unit_close TEXT NOT NULL,
    status TEXT NOT NULL,
    published_at TEXT,
    file_sha256 TEXT NOT NULL,
    PRIMARY KEY (instrument_id, trade_date, source, revision_id),
    FOREIGN KEY (source, file_sha256) REFERENCES source_artifact
);

CREATE TABLE IF NOT EXISTS portfolio_version (
    index_id TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    effective_to TEXT CHECK (effective_to >= effective_from),
    portfolio_type TEXT NOT NULL CHECK (portfolio_type IN ('preview','final','extraordinary')),
    published_at TEXT,
    source TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    PRIMARY KEY (index_id, effective_from, revision_id),
    FOREIGN KEY (source, file_sha256) REFERENCES source_artifact
);

CREATE TABLE IF NOT EXISTS portfolio_member (
    index_id TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    instrument_id TEXT NOT NULL REFERENCES instrument,
    theoretical_quantity TEXT NOT NULL,
    official_weight TEXT,
    PRIMARY KEY (index_id, effective_from, revision_id, instrument_id),
    FOREIGN KEY (index_id, effective_from, revision_id) REFERENCES portfolio_version
);

CREATE TABLE IF NOT EXISTS corporate_event_version (
    event_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    instrument_id TEXT NOT NULL REFERENCES instrument,
    event_type TEXT NOT NULL,
    ex_date TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    amount TEXT,
    ratio TEXT,
    status TEXT NOT NULL,
    published_at TEXT,
    source TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    PRIMARY KEY (event_id, revision_id),
    FOREIGN KEY (source, file_sha256) REFERENCES source_artifact
);

CREATE TABLE IF NOT EXISTS methodology_version (
    index_id TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    effective_to TEXT CHECK (effective_to >= effective_from),
    published_at TEXT,
    rules TEXT NOT NULL,
    document TEXT NOT NULL,
    source TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    PRIMARY KEY (index_id, effective_from, revision_id),
    FOREIGN KEY (source, file_sha256) REFERENCES source_artifact
);

CREATE TABLE IF NOT EXISTS index_reference_eod (
    index_id TEXT NOT NULL,
    trade_date TEXT NOT NULL REFERENCES session,
    revision_id TEXT NOT NULL,
    official_close TEXT NOT NULL,
    published_at TEXT,
    source TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    PRIMARY KEY (index_id, trade_date, revision_id),
    FOREIGN KEY (source, file_sha256) REFERENCES source_artifact
);

CREATE TABLE IF NOT EXISTS index_eod (
    index_id TEXT NOT NULL,
    view TEXT NOT NULL CHECK (view IN ('pit','revised')),
    trade_date TEXT NOT NULL REFERENCES session,
    points TEXT NOT NULL,
    daily_return TEXT,
    portfolio_value TEXT NOT NULL,
    divisor TEXT NOT NULL,
    versions TEXT NOT NULL,
    inputs_sha256 TEXT NOT NULL CHECK (length(inputs_sha256) = 64),
    as_of TEXT NOT NULL,
    PRIMARY KEY (index_id, view, trade_date)
);

CREATE TABLE IF NOT EXISTS index_position_eod (
    index_id TEXT NOT NULL,
    view TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    instrument_id TEXT NOT NULL REFERENCES instrument,
    theoretical_quantity TEXT NOT NULL,
    reference_price TEXT NOT NULL,
    PRIMARY KEY (index_id, view, trade_date, instrument_id),
    FOREIGN KEY (index_id, view, trade_date) REFERENCES index_eod
);

CREATE TABLE IF NOT EXISTS ingest_coverage (
    source TEXT NOT NULL,
    dataset TEXT NOT NULL,
    partition_key TEXT NOT NULL,
    coverage_start TEXT NOT NULL,
    coverage_end TEXT NOT NULL CHECK (coverage_end >= coverage_start),
    is_complete INTEGER NOT NULL CHECK (is_complete IN (0,1)),
    revision_cursor TEXT NOT NULL,
    PRIMARY KEY (source, dataset, partition_key),
    FOREIGN KEY (source, revision_cursor) REFERENCES source_artifact (source, file_sha256)
);

CREATE TABLE IF NOT EXISTS pipeline_state (
    index_id TEXT NOT NULL,
    view TEXT NOT NULL CHECK (view IN ('pit','revised')),
    last_contiguous_date TEXT REFERENCES session,
    as_of TEXT NOT NULL,
    state_revision INTEGER NOT NULL,
    PRIMARY KEY (index_id, view)
);

PRAGMA user_version = 1;
COMMIT;
