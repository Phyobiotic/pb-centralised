"""Outgoing email. Every email is stored in the outbox (shown on the Emails page) and, if SMTP
is configured in .env, also sent in the background."""
from __future__ import annotations

import logging
import smtplib
import threading
from email.message import EmailMessage

from . import config, db

log = logging.getLogger("mail")


def queue(con, to_addr: str, subject: str, body: str, kind: str) -> str:
    mid = db.new_id()
    con.execute("INSERT INTO outbox(id, created_at, to_addr, subject, body, kind) VALUES (?,?,?,?,?,?)",
                (mid, db.now(), to_addr or "(no address set)", subject, body, kind))
    if config.SMTP_HOST and to_addr and "@" in to_addr:
        if not config.SERVERLESS:      # on serverless a background thread would be frozen when the request ends: the email stays in the outbox
            threading.Thread(target=_send, args=(mid, to_addr, subject, body), daemon=True).start()
    return mid


def _send(mid, to_addr, subject, body):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = config.SMTP_FROM, to_addr, subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20) as s:
            s.starttls()
            if config.SMTP_USER:
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(msg)
        err, sent = None, 1
    except Exception as e:
        log.warning("email failed: %s", e)
        err, sent = str(e)[:300], 0
    with db.tx() as con:
        con.execute("UPDATE outbox SET sent = ?, error = ? WHERE id = ?", (sent, err, mid))
