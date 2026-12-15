"""Outgoing mail over SMTP (C-45: a dedicated sending account, e.g. Gmail with an app password).

The AWS lab refuses Amazon SES, so the EC2 instance sends through the mail provider on port 587
(STARTTLS) or 465 (TLS), out through the NAT. The password is read from a file that stays out of
Git (local-data/secrets/ locally, /run/secrets/ on AWS) and never appears in logs or errors.
"""

import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path


class MailUnavailable(RuntimeError):
    """Mail is not configured or the provider refused it; the message never contains secrets."""


class SmtpMailer:
    def __init__(self, host, port, username, password, sender, sender_name="연이음"):
        if not (host and username and password and sender):
            raise MailUnavailable("메일 발송이 설정되지 않았습니다.")
        if port not in {465, 587}:
            # Only encrypted submission; plain port 25 would send the password in the clear.
            raise MailUnavailable("메일 발송 포트는 465 또는 587만 쓸 수 있습니다.")
        self.host, self.port, self.username, self.sender = host, port, username, sender
        self.sender_name = sender_name
        self._password = password

    def __repr__(self):
        return f"SmtpMailer({self.host!r}, {self.port}, {self.sender!r})"

    @classmethod
    def from_env(cls, default_password_file):
        host = os.environ.get("YEONIEUM_SMTP_HOST", "")
        if not host:
            raise MailUnavailable("메일 발송이 설정되지 않았습니다.")
        path = Path(os.environ.get("YEONIEUM_SMTP_PASSWORD_FILE") or default_password_file)
        try:
            password = path.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise MailUnavailable(f"메일 계정 비밀번호 파일이 없습니다: {path}") from error
        username = os.environ.get("YEONIEUM_SMTP_USERNAME", "")
        return cls(
            host,
            int(os.environ.get("YEONIEUM_SMTP_PORT", "587")),
            username,
            password,
            os.environ.get("YEONIEUM_SMTP_SENDER") or username,
        )

    def send(self, to, subject, body):
        message = EmailMessage()
        message["From"] = formataddr((self.sender_name, self.sender))
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        context = ssl.create_default_context()
        try:
            if self.port == 465:
                with smtplib.SMTP_SSL(self.host, self.port, timeout=15, context=context) as server:
                    server.login(self.username, self._password)
                    server.send_message(message)
            else:
                with smtplib.SMTP(self.host, self.port, timeout=15) as server:
                    server.starttls(context=context)
                    server.login(self.username, self._password)
                    server.send_message(message)
        except (OSError, smtplib.SMTPException) as error:
            # The provider's reply can echo the account; report only the kind of failure.
            raise MailUnavailable(f"메일을 보내지 못했습니다({type(error).__name__}).") from None
