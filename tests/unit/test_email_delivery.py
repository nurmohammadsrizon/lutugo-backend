import smtplib
from email.message import EmailMessage
from typing import Self

import pytest

from app.core.config import Settings
from app.services.email import send_password_reset_email, send_verification_email


class FakeSMTP:
    def __init__(self) -> None:
        self.started_tls = False
        self.credentials: tuple[str, str] | None = None
        self.message: EmailMessage | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def starttls(self) -> None:
        self.started_tls = True

    def login(self, username: str, password: str) -> None:
        self.credentials = (username, password)

    def send_message(self, message: EmailMessage) -> None:
        self.message = message


def test_verification_email_uses_starttls_and_configured_credentials(monkeypatch) -> None:
    smtp = FakeSMTP()
    monkeypatch.setattr("app.services.email.smtplib.SMTP", lambda *_args, **_kwargs: smtp)
    settings = Settings(
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        smtp_username="sender@example.test",
        smtp_password="app password",
        mail_from="sender@example.test",
    )

    send_verification_email(settings, "worker@example.test", "123456")

    assert smtp.started_tls
    assert smtp.credentials == ("sender@example.test", "apppassword")
    assert smtp.message is not None
    assert smtp.message["From"] == "LutuGO <sender@example.test>"
    assert smtp.message["To"] == "worker@example.test"
    assert "123456" in smtp.message.get_content()


def test_password_reset_email_has_distinct_subject_and_code(monkeypatch) -> None:
    smtp = FakeSMTP()
    monkeypatch.setattr("app.services.email.smtplib.SMTP", lambda *_args, **_kwargs: smtp)

    send_password_reset_email(
        Settings(
            smtp_host="localhost",
            smtp_username=None,
            smtp_password=None,
            mail_from="sender@example.test",
        ),
        "worker@example.test",
        "654321",
    )

    assert smtp.message is not None
    assert smtp.message["Subject"] == "Reset your LutuGo password"
    assert smtp.message["From"] == "LutuGO <sender@example.test>"
    assert smtp.message["To"] == "worker@example.test"
    assert "654321" in smtp.message.get_content()


def test_smtp_username_without_password_fails_before_connecting(monkeypatch) -> None:
    def unexpected_smtp(*_args, **_kwargs):
        raise AssertionError("SMTP should not be contacted without a password")

    monkeypatch.setattr("app.services.email.smtplib.SMTP", unexpected_smtp)

    with pytest.raises(smtplib.SMTPAuthenticationError, match="SMTP_PASSWORD is required"):
        send_verification_email(
            Settings(smtp_username="sender@example.test", smtp_password=""),
            "worker@example.test",
            "123456",
        )
