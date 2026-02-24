---
name: sync-service
description: >-
  User data and cross-device sync patterns including MySQL schema, optimistic
  concurrency sync protocol, entity-specific conflict resolution, and zero-knowledge
  client-side encryption. Use when working with user-service, sync-service, or
  authentication flows.
---

# Sync Service Skill

## Instructions

When users work with user data, cross-device sync, authentication, or encryption:

1. Reference the architecture document Sections 3 and 7 for detailed implementations
2. Follow the Go patterns for sync-service and user-service
3. Ensure zero-knowledge encryption -- server NEVER sees plaintext user data
4. Use optimistic concurrency with `SELECT ... FOR UPDATE` for sync commits
5. Apply entity-specific conflict resolution strategies

## Service Overview

### user-service
**Language**: Go 1.22 / chi
**Resources**: 3-12 pods, 1 vCPU / 1 GiB
**Responsibility**: Auth (JWT + OAuth2), profiles, API keys, tier enforcement
**Store**: Cloud SQL (MySQL 8.0), Memorystore (session cache)

### sync-service
**Language**: Go 1.22 / chi
**Resources**: 3-10 pods, 1 vCPU / 2 GiB
**Responsibility**: Cross-device sync (bookmarks, passwords, history, tabs, settings), conflict resolution
**Store**: Cloud SQL (MySQL 8.0), Memorystore (version cache)

## MySQL Schema

### User Service Tables

- `users` -- PK: UUIDv7 (k-sortable), Argon2id password hash, tier (free/pro/enterprise)
- `user_devices` -- FK: user_id, device_type (desktop/mobile/tablet), last_sync_version
- `api_keys` -- SHA-256 key_hash (UNIQUE), permissions JSON, soft-delete via revoked_at

### Sync Service Tables

- `sync_entities` -- user_id + entity_type + encrypted_blob (MEDIUMBLOB) + IV (12 bytes) + version (monotonic)
- `ai_conversations` -- user_id, title, model, total_tokens
- `ai_messages` -- conversation_id, role (user/assistant/system), content_encrypted (AES-256-GCM)

**Key indexes:**
- `(user_id, entity_type, version)` -- primary sync query
- `(user_id, version)` -- changes-since query
- `deleted_at` -- tombstone cleanup

## Sync Protocol

Simplified Chromium Sync pattern. Server stores encrypted blobs, manages version ordering.

**Endpoints:**
```
GET  /v1/sync/changes?since_version={X}&entity_types=bookmark,tab
POST /v1/sync/commit
```

**Commit flow:**
1. Client sends `base_version: 42` + entities with encrypted blobs + IVs
2. Server: `SELECT ... FOR UPDATE` to lock version counter
3. If `base_version == current_version`: accept, increment to v43
4. If mismatch: reject with 409 (Conflict)
5. Upsert entities via `ON DUPLICATE KEY UPDATE`

**Critical patterns:**
- Transaction isolation: READ COMMITTED (not SERIALIZABLE -- would deadlock with gap locks)
- `SELECT ... FOR UPDATE` prevents concurrent commits reading same version
- Device's `last_sync_version` updated best-effort (outside transaction, via goroutine)

## Conflict Resolution

| Entity Type | Strategy | Rationale |
|-------------|----------|-----------|
| `bookmark` | **Merge (keep both)** | Append-friendly; deduplicate by URL |
| `password` | **Prompt user** | Never auto-merge credentials |
| `history` | **Append-only** | Immutable; just merge sets |
| `tab` | **Last-write-wins** | Ephemeral; latest state is correct |
| `setting` | **Last-write-wins** | Latest change = user's intent |
| `extension` | **Last-write-wins** | Binary (install/remove); recent action wins |

**Important:** Server cannot inspect encrypted contents. Merge and prompt strategies
return metadata to the client, which performs actual merge with decrypted data.

## Zero-Knowledge Encryption

Server NEVER sees plaintext user data. All sensitive data encrypted client-side.

**Key derivation chain:**
```
User Password
  -> Argon2id(password, salt=16B, t=3, m=65536, p=4) -> 256-bit Master Key
  -> HKDF-SHA256(info="bookmark") -> Bookmark Key (256 bits)
  -> HKDF-SHA256(info="password") -> Password Key (256 bits)
  -> HKDF-SHA256(info="ai_message") -> AI Message Key (256 bits)
```

**Per-entity-type subkeys via HKDF because:**
- Compromise of one subkey doesn't expose other entity types
- Keys can be rotated per entity type independently
- Principle of least privilege

**Encryption flow (client-side, in browser):**
1. Derive master key from password (Argon2id via WASM)
2. Derive subkey via HKDF(master, entity_type)
3. Generate random 96-bit IV
4. AES-256-GCM encrypt -> ciphertext || auth tag (128-bit)
5. POST to server: `{encrypted_blob, iv, ...}`
6. Server stores opaque bytes -- CANNOT decrypt

**Security properties:**
- Server compromise: attacker gets encrypted blobs only
- Database leak: no plaintext exists server-side
- Tamper detection: GCM auth tag (128-bit) detects modifications
- Cross-entity isolation: compromise of bookmark subkey != password exposure
- Password change: new Argon2id -> new master key -> re-encrypt all entities

## Authentication Flow

**Token lifecycle:**
- Access token: 15 min TTL, signed RS256, stateless
- Refresh token: 7 day TTL, stored hashed in Redis, device-bound

**Refresh token rotation:**
- Every refresh invalidates old token, issues new pair
- Stolen token replayed after rotation -> entire token family invalidated
- Device binding: mismatch between request device_id and stored value -> reject + invalidate family

**JWKS key cache:**
- Fetches from auth service, caches for 1 hour
- Cache miss triggers single background refresh (handles key rotation)

## Key Files (Architecture)

| Module | Path Pattern | Purpose |
|--------|-------------|---------|
| Commit handler | `sync-service/handler_commit.go` | Sync commit with optimistic concurrency |
| Conflict resolver | `sync-service/conflict.go` | Entity-specific conflict strategies |
| Sync encryption | `browser/src/crypto/sync-encryption.ts` | Client-side ZK encryption (TypeScript) |
| Auth middleware | `auth/middleware.py` | JWT verification + JWKS cache |

## Debugging

### Sync Commit Returning 409 Conflict
- Client's `base_version` is stale -- needs to pull changes first
- Check if concurrent device is committing simultaneously
- Verify conflict resolution strategy returns correct action for entity type

### Encryption Errors on New Device
- Verify sync passphrase is entered correctly (Argon2id derivation)
- Check that salt matches the one stored on server
- Confirm HKDF info string matches entity type exactly

### Token Family Invalidated Unexpectedly
- Check for refresh token reuse (indicator of token theft)
- Verify device_id consistency across requests from same device
- Check Redis TTL -- expired family records cause false invalidation
