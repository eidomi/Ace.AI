-- ================================================================
-- USER SERVICE SCHEMA
-- ================================================================

CREATE TABLE users (
    id              CHAR(36) PRIMARY KEY,
    email           VARCHAR(255) NOT NULL UNIQUE,
    display_name    VARCHAR(100) NOT NULL DEFAULT '',
    password_hash   VARCHAR(255) NOT NULL,
    tier            ENUM('free', 'pro', 'enterprise') NOT NULL DEFAULT 'free',
    email_verified  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    INDEX idx_users_email (email),
    INDEX idx_users_tier (tier),
    INDEX idx_users_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


CREATE TABLE user_devices (
    id                CHAR(36) PRIMARY KEY,
    user_id           CHAR(36) NOT NULL,
    device_name       VARCHAR(255) NOT NULL,
    device_type       ENUM('desktop', 'mobile', 'tablet') NOT NULL,
    platform          VARCHAR(50) NOT NULL DEFAULT '',
    last_sync_version BIGINT UNSIGNED NOT NULL DEFAULT 0,
    last_seen_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_devices_user (user_id),
    INDEX idx_devices_last_seen (last_seen_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


CREATE TABLE api_keys (
    id          CHAR(36) PRIMARY KEY,
    user_id     CHAR(36) NOT NULL,
    key_hash    CHAR(64) NOT NULL UNIQUE,
    name        VARCHAR(100) NOT NULL,
    permissions JSON NOT NULL DEFAULT '["read"]',
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at  TIMESTAMP NULL,
    last_used_at TIMESTAMP NULL,
    revoked_at  TIMESTAMP NULL,

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_apikeys_user (user_id),
    INDEX idx_apikeys_hash (key_hash),
    INDEX idx_apikeys_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
