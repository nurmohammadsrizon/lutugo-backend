from app.core.password import hash_password, validate_password, verify_password


def test_password_hash_and_verify() -> None:
    password = "correct horse battery 2026"
    password_hash = hash_password(password)

    assert password_hash.startswith("$argon2")
    assert verify_password(password, password_hash)
    assert not verify_password("wrong password", password_hash)


def test_password_rejects_common_value() -> None:
    try:
        validate_password("password")
    except ValueError:
        pass
    else:
        raise AssertionError("common password was accepted")
