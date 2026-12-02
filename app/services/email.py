import smtplib
from email.message import EmailMessage
from email.utils import formataddr

from app.core.config import Settings


def _send_email(settings: Settings, message: EmailMessage) -> None:
    if settings.smtp_username and not settings.smtp_password:
        raise smtplib.SMTPAuthenticationError(
            535, b"SMTP_PASSWORD is required when SMTP_USERNAME is configured"
        )

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        smtp.starttls()
        if settings.smtp_username and settings.smtp_password:
            password = settings.smtp_password
            if settings.smtp_host.lower() == "smtp.gmail.com":
                password = password.replace(" ", "")
            smtp.login(settings.smtp_username, password)
        smtp.send_message(message)


def send_verification_email(settings: Settings, recipient: str, code: str) -> None:
    message = EmailMessage()
    message["Subject"] = "Verify your LutuGo account"
    message["From"] = formataddr((settings.mail_from_name, settings.mail_from))
    message["To"] = recipient
    message.set_content(
        "Use this verification code to confirm your LutuGo account:\n\n"
        f"{code}\n\nThis code expires in 5 minutes. If you did not create an account, "
        "you can ignore this email."
    )
    _send_email(settings, message)


def send_password_reset_email(settings: Settings, recipient: str, code: str) -> None:
    message = EmailMessage()
    message["Subject"] = "Reset your LutuGo password"
    message["From"] = formataddr((settings.mail_from_name, settings.mail_from))
    message["To"] = recipient
    message.set_content(
        "Use this one-time code to reset your LutuGo password:\n\n"
        f"{code}\n\nThis code expires in 5 minutes. If you did not request a reset, "
        "you can ignore this email."
    )
    _send_email(settings, message)
