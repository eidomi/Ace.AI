-- ================================================================
-- SYNC SERVICE SCHEMA (schema only — not implemented in POC)
-- ================================================================

CREATE TABLE sync_entities (
    id            CHAR(36) PRIMARY KEY,
    user_id       CHAR(36) NOT NULL,
    entity_type   ENUM('bookmark', 'password', 'history', 'tab', 'setting', 'extension') NOT NULL,
    encrypted_blob MEDIUMBLOB NOT NULL,
    iv            VARBINARY(12) NOT NULL,
    version       BIGINT UNSIGNED NOT NULL DEFAULT 1,
    created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    deleted_at    TIMESTAMP NULL,

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_sync_user_type_version (user_id, entity_type, version),
    INDEX idx_sync_user_version (user_id, version),
    INDEX idx_sync_deleted (deleted_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
