"""Builds and sends the reminder email."""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from html import escape

from .config import Settings


def reminder_email(
    settings: Settings, to: str, name: str, medication: str, dose_time: str, token: str
) -> EmailMessage:
    link = f"{settings.app_url}/?checkin={token}"
    first = name.split()[0]
    msg = EmailMessage()
    # The subject stays generic because it shows on lock screens.
    msg["Subject"] = "Your daily reminder"
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg.set_content(
        f"Hello {first},\n\nIt is time for your medication: {medication}, at {dose_time}.\n\n"
        f"Then tell your nurse whether you took it and how you feel today:\n{link}\n\n"
        "If you are not sure whether you already took it, do not take it again. "
        "Ask your nurse or caregiver first.\n"
    )
    msg.add_alternative(
        f"""\
<div style="font-family:Arial,sans-serif;max-width:520px;margin:auto;color:#191919;font-size:20px;line-height:1.5">
  <p>Hello {escape(first)},</p>
  <p>It is time for your medication:</p>
  <p style="font-size:28px;font-weight:bold;margin:0">{escape(medication)}</p>
  <p style="margin-top:0">at {escape(dose_time)}</p>
  <p>Then tell your nurse whether you took it and how you feel today.</p>
  <p><a href="{escape(link)}" style="display:inline-block;background:#1b64be;color:#ffffff;padding:16px 28px;border-radius:8px;text-decoration:none;font-weight:bold">Answer now</a></p>
  <p style="font-size:16px;color:#555555">If you are not sure whether you already took it, do not take it again. Ask your nurse or caregiver first.</p>
</div>""",
        subtype="html",
    )
    return msg


def nurse_alert(settings: Settings, lines: list[str]) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"Care tracker: {len(lines)} to check"
    msg["From"] = settings.smtp_from
    msg["To"] = settings.nurse_email
    msg.set_content(
        "These doses need your attention:\n\n"
        + "\n".join(f"- {x}" for x in lines)
        + f"\n\nOpen the tracker: {settings.app_url}\n"
    )
    return msg


def send(settings: Settings, msg: EmailMessage) -> None:
    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        server = smtplib.SMTP_SSL(settings.smtp_host, 465, timeout=20, context=context)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
    with server:
        if settings.smtp_port != 465:
            local = settings.smtp_host in ("localhost", "127.0.0.1")
            if not local or server.has_extn("starttls"):
                server.starttls(context=context)
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)
