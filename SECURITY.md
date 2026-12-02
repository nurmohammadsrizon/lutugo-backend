# Security

## Threat model

LutuGo stores account credentials, phone identities, location data, user-generated
content, orders, disputes, and sensitive verification documents. Primary threats
include account takeover, object-level authorization abuse, NoSQL injection,
business-logic abuse, data leakage, malicious uploads, and automated abuse.

## Controls

- Strict Pydantic input models with forbidden extra fields and operator-key rejection.
- Async MongoDB and Redis connections with bounded pools.
- Request IDs, security headers, HSTS, explicit CORS, trusted hosts, and body limits.
- Consistent JSON error responses without internal exception details.
- Production startup rejects missing Ed25519 keys and placeholder application secrets.
- OpenAPI documentation is disabled outside development.
- Sensitive field encryption support uses an environment-derived Fernet key.
- Password and OTP implementations must use Argon2id and hashed/short-lived OTP records;
  legacy prototype authentication must not be deployed.

## Known limitations

- RSA/Ed25519 key generation and refresh-token family storage require the auth phase.
- S3 malware scanning and image EXIF stripping require the upload phase.
- Testcontainers and the full security suite require the later phases.
- The app must run behind TLS; HSTS does not provide TLS termination itself.
