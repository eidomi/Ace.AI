-- ================================================================
-- AI CONVERSATION SCHEMA
-- ================================================================

CREATE TABLE ai_conversations (
    id           CHAR(36) PRIMARY KEY,
    user_id      CHAR(36) NOT NULL,
    title        VARCHAR(255) NOT NULL DEFAULT 'New conversation',
    model        VARCHAR(100) NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    total_tokens INT UNSIGNED NOT NULL DEFAULT 0,

    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    INDEX idx_conversations_user_updated (user_id, updated_at DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


CREATE TABLE ai_messages (
    id              CHAR(36) PRIMARY KEY,
    conversation_id CHAR(36) NOT NULL,
    role            ENUM('user', 'assistant', 'system') NOT NULL,
    content         MEDIUMTEXT NOT NULL,
    token_count     INT UNSIGNED NOT NULL DEFAULT 0,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (conversation_id) REFERENCES ai_conversations(id) ON DELETE CASCADE,
    INDEX idx_messages_conversation_created (conversation_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
