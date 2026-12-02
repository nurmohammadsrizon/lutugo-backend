import bcrypt


def validate_password(password: str) -> str:
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password must not exceed 72 UTF-8 bytes")
    return password


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    password = validate_password(password)
    return bcrypt.hashpw(
        password.encode("utf-8"),
        bcrypt.gensalt(),
    ).decode("utf-8")


def verify_password(password: str, hashed_password: str) -> bool:
    """Return whether a plaintext password matches a bcrypt hash."""
    password = validate_password(password)
    return bcrypt.checkpw(
        password.encode("utf-8"),
        hashed_password.encode("utf-8"),
    )
