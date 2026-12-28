-- PostgreSQL 17 首次部署基线，需在独立空库执行。重复执行会回滚，禁止覆盖已有表。

BEGIN;

CREATE TABLE atlas_accounts (
    id VARCHAR(64) NOT NULL,
    username VARCHAR(100) NOT NULL,
    name VARCHAR(120) NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    role VARCHAR(24) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    enabled BOOLEAN NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (username)
);

CREATE TABLE atlas_audit (
    id VARCHAR(40) NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    user_id VARCHAR(128) NOT NULL,
    action VARCHAR(160) NOT NULL,
    resource VARCHAR(512) NOT NULL,
    detail JSON NOT NULL,
    created_at BIGINT NOT NULL,
    PRIMARY KEY (id)
);

CREATE INDEX ix_atlas_audit_shop_id ON atlas_audit (shop_id);

CREATE TABLE atlas_login_rate (
    key VARCHAR(64) NOT NULL,
    hits INTEGER NOT NULL,
    until BIGINT NOT NULL,
    PRIMARY KEY (key)
);

CREATE INDEX ix_atlas_login_rate_until ON atlas_login_rate (until);

CREATE TABLE advisor_product (
    shop_id VARCHAR NOT NULL,
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    price_cents INTEGER NOT NULL,
    currency VARCHAR NOT NULL,
    available BOOLEAN NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (shop_id, id)
);

CREATE TABLE advisor_article (
    product_id VARCHAR NOT NULL,
    question VARCHAR NOT NULL,
    text VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    reviewer VARCHAR NOT NULL,
    draft VARCHAR,
    editor VARCHAR,
    version INTEGER NOT NULL,
    published INTEGER NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id)
);

CREATE INDEX ix_advisor_article_shop_id ON advisor_article (shop_id);

CREATE TABLE advisor_media (
    product_id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    text VARCHAR NOT NULL,
    start_seconds INTEGER NOT NULL,
    active BOOLEAN NOT NULL,
    version INTEGER NOT NULL,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id)
);

CREATE INDEX ix_advisor_media_shop_id ON advisor_media (shop_id);

CREATE TABLE advisor_conversation (
    owner VARCHAR NOT NULL,
    product_id VARCHAR NOT NULL,
    generation INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    deleted BOOLEAN NOT NULL,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id)
);

CREATE INDEX ix_advisor_conversation_shop_id ON advisor_conversation (shop_id);

CREATE TABLE advisor_turn (
    owner VARCHAR NOT NULL,
    request_id VARCHAR NOT NULL,
    fingerprint VARCHAR NOT NULL,
    session_id VARCHAR NOT NULL,
    trace_id VARCHAR NOT NULL,
    product_id VARCHAR NOT NULL,
    generation INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    channel VARCHAR NOT NULL,
    message VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    lease VARCHAR NOT NULL,
    deadline DOUBLE PRECISION NOT NULL,
    result JSON NOT NULL,
    metrics JSON NOT NULL,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (shop_id, owner, request_id),
    UNIQUE (trace_id)
);

CREATE INDEX ix_advisor_turn_session_id ON advisor_turn (session_id);

CREATE INDEX ix_advisor_turn_shop_id ON advisor_turn (shop_id);

CREATE TABLE advisor_quote (
    owner VARCHAR NOT NULL,
    session_id VARCHAR NOT NULL,
    generation INTEGER NOT NULL,
    product_id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    price_cents INTEGER NOT NULL,
    currency VARCHAR NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    trace_id VARCHAR NOT NULL,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id)
);

CREATE INDEX ix_advisor_quote_shop_id ON advisor_quote (shop_id);

CREATE TABLE advisor_intent (
    owner VARCHAR NOT NULL,
    quote_id VARCHAR NOT NULL,
    product_id VARCHAR NOT NULL,
    price_cents INTEGER NOT NULL,
    currency VARCHAR NOT NULL,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (quote_id)
);

CREATE INDEX ix_advisor_intent_shop_id ON advisor_intent (shop_id);

CREATE TABLE advisor_decision (
    owner VARCHAR NOT NULL,
    request_id VARCHAR NOT NULL,
    quote_id VARCHAR NOT NULL,
    order_id VARCHAR,
    replacement_id VARCHAR,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (shop_id, owner, request_id)
);

CREATE INDEX ix_advisor_decision_shop_id ON advisor_decision (shop_id);

CREATE TABLE advisor_ticket (
    trace_id VARCHAR NOT NULL,
    owner VARCHAR NOT NULL,
    question VARCHAR NOT NULL,
    product_id VARCHAR NOT NULL,
    reason VARCHAR NOT NULL,
    handler VARCHAR,
    lease_until DOUBLE PRECISION,
    answer VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (trace_id)
);

CREATE INDEX ix_advisor_ticket_shop_id ON advisor_ticket (shop_id);

CREATE TABLE advisor_feedback (
    message_id VARCHAR NOT NULL,
    rating VARCHAR NOT NULL,
    comment VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    external_id VARCHAR,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (message_id)
);

CREATE INDEX ix_advisor_feedback_shop_id ON advisor_feedback (shop_id);

CREATE TABLE advisor_prompt (
    version INTEGER NOT NULL,
    instruction VARCHAR NOT NULL,
    model VARCHAR NOT NULL,
    author VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    feedback_id VARCHAR,
    evaluation JSON NOT NULL,
    id VARCHAR NOT NULL,
    shop_id VARCHAR NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (shop_id, version)
);

CREATE INDEX ix_advisor_prompt_shop_id ON advisor_prompt (shop_id);

CREATE TABLE advisor_release (
    shop_id VARCHAR NOT NULL,
    prompt_id VARCHAR NOT NULL,
    latest INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY (shop_id)
);

CREATE TABLE atlas_sessions (
    digest VARCHAR(64) NOT NULL,
    user_id VARCHAR(64) NOT NULL,
    expires BIGINT NOT NULL,
    PRIMARY KEY (digest),
    FOREIGN KEY(user_id) REFERENCES atlas_accounts (id) ON DELETE CASCADE
);

CREATE INDEX ix_atlas_sessions_user_id ON atlas_sessions (user_id);

CREATE INDEX ix_atlas_sessions_expires ON atlas_sessions (expires);

COMMIT;
