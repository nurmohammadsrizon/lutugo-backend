
import hashlib
import hmac
import logging
import os
import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage
from threading import Lock

from dotenv import load_dotenv
from fastapi import BackgroundTasks, APIRouter, HTTPException, status
from pydantic import BaseModel, EmailStr, Field

load_dotenv()

# ---------------------------------------------------------------------------
# Configuration (loaded from .env)
# ---------------------------------------------------------------------------
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USERNAME = os.getenv("SMTP_USERNAME")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD")
MAIL_FROM = os.getenv("MAIL_FROM", SMTP_USERNAME)
MAIL_FROM_NAME = os.getenv("MAIL_FROM_NAME", "My App")

CODE_LENGTH = int(os.getenv("CODE_LENGTH", "6"))
CODE_EXPIRE_SECONDS = int(os.getenv("CODE_EXPIRE_MINUTES", "10")) * 60
MAX_ATTEMPTS = int(os.getenv("MAX_VERIFY_ATTEMPTS", "5"))
RESEND_COOLDOWN_SECONDS = int(os.getenv("RESEND_COOLDOWN_SECONDS", "60"))
SECRET_KEY = os.getenv("SECRET_KEY", "change-me")

if not SMTP_USERNAME or not SMTP_PASSWORD:
    raise RuntimeError("SMTP_USERNAME and SMTP_PASSWORD must be set in .env")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("email-verification")

app = APIRouter(tags=["OTP VERIFICATION"])

# ---------------------------------------------------------------------------
# In-memory code store (use Redis or a database in production)
# ---------------------------------------------------------------------------
# email -> {"code_hash": str, "expires_at": float, "attempts": int, "sent_at": float}
_codes: dict[str, dict] = {}
_lock = Lock()


def _hash_code(email: str, code: str) -> str:
    """Store only an HMAC of the code, never the plain code."""
    return hmac.new(SECRET_KEY.encode(), f"{email}:{code}".encode(), hashlib.sha256).hexdigest()


def generate_code(length: int = CODE_LENGTH) -> str:
    """Cryptographically secure numeric code, e.g. '048213'."""
    return "".join(secrets.choice("0123456789") for _ in range(length))


# ---------------------------------------------------------------------------
# Email sending (runs in a background task)
# ---------------------------------------------------------------------------
def send_verification_email(to_email: str, code: str) -> None:
    minutes = CODE_EXPIRE_SECONDS // 60

    msg = EmailMessage()
    msg["Subject"] = f"Your verification code: {code}"
    msg["From"] = f"{MAIL_FROM_NAME} <{MAIL_FROM}>"
    msg["To"] = to_email

    msg.set_content(
        f"Your verification code is: {code}\n\n"
        f"This code expires in {minutes} minutes.\n"
        "If you didn't request this, you can ignore this email."
    )
    msg.add_alternative(
        f"""\
<html>
  <body style="font-family: Arial, sans-serif; color: #222;">
    <h2>Verify your email</h2>
    <p>Use this code to finish signing in:</p>
    <p style="font-size: 32px; font-weight: bold; letter-spacing: 6px;">{code}</p>
    <p>This code expires in {minutes} minutes.</p>
    <p style="color: #888; font-size: 12px;">If you didn't request this, you can ignore this email.</p>
  </body>
</html>""",
        subtype="html",
    )

    context = ssl.create_default_context()
    try:
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context, timeout=20) as server:
                server.login(SMTP_USERNAME, SMTP_PASSWORD)
                server.send_message(msg)
        else:  # 587 with STARTTLS
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as server:
                server.starttls(context=context)
                server.login(SMTP_USERNAME, SMTP_PASSWORD)
                server.send_message(msg)
        logger.info("Verification email sent to %s", to_email)
    except Exception:
        # Background tasks can't return errors to the client, so log them.
        logger.exception("Failed to send verification email to %s", to_email)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class SendCodeRequest(BaseModel):
    email: EmailStr


class VerifyCodeRequest(BaseModel):
    email: EmailStr
    code: str = Field(..., min_length=4, max_length=10)


class MessageResponse(BaseModel):
    message: str


class VerifyCodeResponse(MessageResponse):
    status: bool


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.post("/send-code", response_model=MessageResponse, status_code=status.HTTP_202_ACCEPTED)
def send_code(payload: SendCodeRequest, background_tasks: BackgroundTasks):
    email = payload.email.lower()
    now = time.time()

    with _lock:
        existing = _codes.get(email)
        if existing and now - existing["sent_at"] < RESEND_COOLDOWN_SECONDS:
            wait = int(RESEND_COOLDOWN_SECONDS - (now - existing["sent_at"]))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Please wait {wait} seconds before requesting a new code.",
            )

        code = generate_code()
        _codes[email] = {
            "code_hash": _hash_code(email, code),
            "expires_at": now + CODE_EXPIRE_SECONDS,
            "attempts": 0,
            "sent_at": now,
        }

    # Response returns immediately; the email is sent after it.
    background_tasks.add_task(send_verification_email, email, code)
    return {"message": "Verification code sent. Check your inbox."}


@app.post("/verify-code", response_model=VerifyCodeResponse)
def verify_code(payload: VerifyCodeRequest):
    email = payload.email.lower()
    now = time.time()

    with _lock:
        record = _codes.get(email)
        if not record:
            raise HTTPException(status_code=400, detail="No code requested for this email.")

        if now > record["expires_at"]:
            _codes.pop(email, None)
            raise HTTPException(status_code=400, detail="Code expired. Request a new one.")

        if record["attempts"] >= MAX_ATTEMPTS:
            _codes.pop(email, None)
            raise HTTPException(status_code=429, detail="Too many attempts. Request a new code.")

        record["attempts"] += 1

        if not hmac.compare_digest(record["code_hash"], _hash_code(email, payload.code.strip())):
            left = MAX_ATTEMPTS - record["attempts"]
            raise HTTPException(status_code=400, detail=f"Invalid code. {left} attempt(s) left.")

        _codes.pop(email, None)  # one-time use

    # TODO: mark the user as verified in your database here.
    return {"message": "Email verified successfully.", "status": True}


@app.get("/health")
def health():
    return {"status": "ok"}