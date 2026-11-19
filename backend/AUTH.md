# TTM authentication

Two ways in. Signed auth is the real one; dev auth exists only so the current app build keeps working until it speaks signed auth.

## Signed auth (recommended)

The server holds an Ed25519 key (`$TTM_DATA_DIR/auth_ed25519.pem`, created on first use, mode 0600, **back it up with the database**) and issues:

* an **access token**: a JWT (`alg=EdDSA`, `iss=ttm`, `aud=ttm-api`, `sub`=account, `did`=device), valid `TTM_ACCESS_TTL` seconds (default 1 h);
* a **refresh token**: opaque, valid `TTM_REFRESH_TTL_DAYS` (default 90), **rotates on every use**. Only hashes are stored.

### Pair a phone

```bash
docker compose exec ttm python -m ttm.pairing                    # prints XXXXX-XXXXX, valid 10 min, single use
docker compose exec ttm python -m ttm.pairing --list             # paired devices
docker compose exec ttm python -m ttm.pairing --revoke <device-id>
docker compose exec ttm python -m ttm.pairing --revoke-all
```

An existing install keeps its conversations: the code pairs into the account that already owns the data. A second phone can also be paired
from an already paired one (`POST /v1/auth/pair-code`).

### Wire contract (for the app)

| Call | Auth | Body | Result |
|---|---|---|---|
| `POST /v1/auth/pair` | none, rate-limited | `{"code","device_name"}` | `{access_token, refresh_token, token_type:"Bearer", expires_in, uid, device_id}` |
| `POST /v1/auth/refresh` | none, rate-limited | `{"refresh_token"}` | same shape; the old refresh token is spent |
| `POST /v1/auth/pair-code` | Bearer | `{"label"?}` | `{code, expires_in}` for another phone, same account |
| `GET /v1/auth/devices` | Bearer | | `[{id,name,created_at,last_seen,revoked,current}]` |
| `DELETE /v1/auth/devices/{id}` | Bearer | | revokes at once (access tokens die immediately) |
| `POST /v1/auth/logout` | Bearer | | revokes this device |

Send `Authorization: Bearer <access_token>` on HTTP and on the `/v4/listen` WebSocket. On 401, refresh once and retry; if refresh also returns 401,
the device was revoked or expired and must pair again. If a refresh response is lost, retrying the same refresh token within 60 s is accepted;
replaying an already-rotated token later revokes the device (it means the token was copied).

### Safety properties (all covered by tests)

* a token's own `alg` picks the path, so an unsigned token can never be judged as, or upgraded to, a signed one;
* only EdDSA signed by this server's key, with the right issuer/audience, unexpired, for a non-revoked device, is accepted;
* codes are 10 chars from a 31-symbol alphabet, single use, 10 min, compared by hash; wrong guesses are rate-limited (10 per 5 min per client, 60 global);
* signed tokens carry the server-issued account id, so the dev-mode pairing/allowlist rules do not apply to them.

## Dev auth (temporary)

`TTM_DEV_AUTH=1` (default) accepts the unsigned Firebase-emulator token and pins the uid (see `.env.example`). Once every device is paired,
set `TTM_DEV_AUTH=0`; signed auth keeps working and the unsigned path, plus `/v1/auth/local-dev/custom-token`, is closed.
