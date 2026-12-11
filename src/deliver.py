"""Deliver the day's digest by `delivery.method` in user/criteria.yaml.

  agent-email   the agent sends it with its email connector (AGENTS.md step 6); this script sends nothing
  smtp          this script sends it with smtplib; the server and app password come from .env (.env.example)
  local-only    nothing is sent: the .md, .pdf and .html stay in user/ and the delivered marker is written

  python src/deliver.py method                               # print the method (scripts/run-headless.sh)
  python src/deliver.py recipient                            # print delivery.email_to, the only recipient
  python src/deliver.py send YYYY-MM-DD                      # smtp / local-only: deliver, then write the marker
  python src/deliver.py failed YYYY-MM-DD --reason "..."     # smtp: send the "run failed" note, once

Exit codes: 0 done, or nothing left to do; 1 failed, with no marker written, so the next hourly check
retries; 2 the agent delivers (agent-email); 64 usage.

The only recipient is `delivery.email_to`. The password is never printed, logged or written anywhere: a
failed send reports only the exception class and SMTP code.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import smtplib
import ssl
import sys
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Mapping

import yaml

import paths
import shortlist

METHODS = ("agent-email", "smtp", "local-only")
DEFAULT_METHOD = "agent-email"
SMTP_REQUIRED = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD")
SMTP_SECURITY = ("ssl", "starttls")      # ssl: implicit TLS (port 465); starttls: upgrade (port 587)
SMTP_TIMEOUT_SECONDS = 60
AGENT_DELIVERS = 2


class DeliveryError(Exception):
    """A send or a precondition failed. The message is safe to print: it never holds the password."""


# --------------------------------------------------------------------------- config and paths

def method(criteria: dict) -> str:
    delivery = criteria.get("delivery") if isinstance(criteria, dict) else None
    value = delivery.get("method") if isinstance(delivery, dict) else None
    return str(value).strip() if value is not None else DEFAULT_METHOD


def delivered_marker(day: str) -> pathlib.Path:
    """Written once the digest is delivered. It, not the shortlist .md, means "done for today": the .md is
    written before the send, so a failed send must still let the next hourly check retry."""
    return paths.new_dir() / f"{day}-delivered.json"


def failed_note_marker(day: str) -> pathlib.Path:
    """Written once the "run failed" note is sent by smtp, so the note never goes out twice."""
    return paths.new_dir() / f"{day}-failed-note.json"


def load_criteria() -> dict:
    return yaml.safe_load(paths.require(paths.criteria()).read_text()) or {}


def parse_env(text: str) -> dict[str, str]:
    """`KEY=VALUE` lines. Blank lines and lines starting with # are skipped; `export ` is allowed; a value
    in matching single or double quotes loses them. No inline comments: a password may contain `#`."""
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def smtp_env(env_file: pathlib.Path | None = None, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The SMTP_* settings: `.env` at the repo root, with the process environment winning."""
    path = env_file or paths.env_file()
    settings = parse_env(path.read_text()) if path.exists() else {}
    environ = os.environ if environ is None else environ
    settings.update({k: v for k, v in environ.items() if k.startswith("SMTP_")})
    return {k: v for k, v in settings.items() if k.startswith("SMTP_")}


def smtp_problems(settings: Mapping[str, str]) -> list[str]:
    """What's missing or malformed. Checks presence only: never prints a value."""
    out = [f"{key} is not set in .env or the environment (see .env.example)"
           for key in SMTP_REQUIRED if not str(settings.get(key) or "").strip()]
    port = str(settings.get("SMTP_PORT") or "").strip()
    if port and not (port.isdigit() and 0 < int(port) < 65536):
        out.append("SMTP_PORT must be a port number, e.g. 465 (ssl) or 587 (starttls)")
    security = str(settings.get("SMTP_SECURITY") or "ssl").strip().lower()
    if security not in SMTP_SECURITY:
        out.append(f"SMTP_SECURITY must be one of {list(SMTP_SECURITY)}")
    return out


# --------------------------------------------------------------------------- messages

def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sender(settings: Mapping[str, str]) -> str:
    return str(settings.get("SMTP_FROM") or settings["SMTP_USER"]).strip()


def _headers(msg: EmailMessage, subject: str, sender: str, to: str) -> None:
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2] or None)


def digest_message(day: str, to: str, sender: str, files: Mapping[str, pathlib.Path]) -> EmailMessage:
    """The digest: the shortlist .md as the plain-text part, the email .html as the HTML part, the PDF attached."""
    msg = EmailMessage()
    _headers(msg, f"Job matches {day}", sender, to)
    msg.set_content(files["md"].read_text())
    msg.add_alternative(files["html"].read_text(), subtype="html")
    msg.add_attachment(files["pdf"].read_bytes(), maintype="application", subtype="pdf",
                       filename=files["pdf"].name)
    return msg


def failed_message(day: str, to: str, sender: str, reason: str) -> EmailMessage:
    msg = EmailMessage()
    _headers(msg, f"Job matches {day}: run failed", sender, to)
    msg.set_content(f"No digest today. The scheduled run failed: {reason.strip()}\n\n"
                    "Once it's fixed, the next weekday's run looks back to the last digest, so today's jobs "
                    "aren't lost.\n")
    return msg


def send_smtp(msg: EmailMessage, to: str, settings: Mapping[str, str]) -> None:
    """Send `msg` to `to` only (the envelope recipient is set here, not taken from the headers)."""
    _ready_smtp(settings)
    host, port = settings["SMTP_HOST"].strip(), int(settings["SMTP_PORT"])
    user, password = settings["SMTP_USER"].strip(), settings["SMTP_PASSWORD"]
    implicit_tls = str(settings.get("SMTP_SECURITY") or "ssl").strip().lower() == "ssl"
    context = ssl.create_default_context()
    try:
        if implicit_tls:
            server = smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT_SECONDS, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT_SECONDS)
        with server:
            if not implicit_tls:
                server.starttls(context=context)
            server.login(user, password)
            server.send_message(msg, from_addr=_sender(settings), to_addrs=[to])
    except (smtplib.SMTPException, OSError) as e:
        code = getattr(e, "smtp_code", None) or getattr(e, "errno", None)
        raise DeliveryError(f"smtp send to {host}:{port} failed: {type(e).__name__}"
                            + (f" ({code})" if code else "")) from None


def _ready_smtp(settings: Mapping[str, str] | None) -> Mapping[str, str]:
    settings = smtp_env() if settings is None else settings
    problems = smtp_problems(settings)
    if problems:
        raise DeliveryError("smtp settings: " + "; ".join(problems))
    return settings


def _recipient(criteria: dict) -> str:
    """`delivery.email_to`, the only address this script ever sends to."""
    delivery = criteria.get("delivery") if isinstance(criteria, dict) else None
    to = str((delivery if isinstance(delivery, dict) else {}).get("email_to") or "").strip()
    if "@" not in to or any(c in to for c in ",; "):
        raise DeliveryError("delivery.email_to must be one email address")
    return to


def _check_method(how: str) -> None:
    if how not in METHODS:
        raise DeliveryError(f"delivery.method {how!r}: use one of {list(METHODS)}")


def _write_marker(path: pathlib.Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) + "\n")


# --------------------------------------------------------------------------- commands

def send(day: str, criteria: dict, settings: Mapping[str, str] | None = None) -> int:
    how = method(criteria)
    _check_method(how)
    marker = delivered_marker(day)
    if marker.exists():
        print(f"already delivered ({paths.display(marker)}); nothing to send")
        return 0
    if how == "agent-email":
        print("delivery.method is agent-email: the agent sends the digest (AGENTS.md step 6)")
        return AGENT_DELIVERS
    files = {k: v for k, v in shortlist.paths_for(day).items() if k in ("md", "pdf", "html")}
    missing = [paths.display(p) for p in files.values() if not p.exists()]
    if missing:
        raise DeliveryError(f"missing {', '.join(missing)}: run `python src/shortlist.py build {day}` first")
    if how == "local-only":
        _write_marker(marker, {"method": "local-only", "sent_at": _utc_now()})
        print(f"local-only: nothing sent; the digest is {paths.display(files['md'])} "
              f"(+ .pdf, {paths.display(files['html'])}); wrote {paths.display(marker)}")
        return 0
    settings, to = _ready_smtp(settings), _recipient(criteria)
    msg = digest_message(day, to, _sender(settings), files)
    send_smtp(msg, to, settings)
    _write_marker(marker, {"message_id": msg["Message-ID"], "sent_at": _utc_now(), "method": "smtp"})
    print(f"sent the digest to {to} ({msg['Message-ID']}); wrote {paths.display(marker)}")
    return 0


def failed(day: str, reason: str, criteria: dict, settings: Mapping[str, str] | None = None) -> int:
    how = method(criteria)
    _check_method(how)
    if how == "agent-email":
        print("delivery.method is agent-email: the agent sends the run-failed note")
        return AGENT_DELIVERS
    if how == "local-only":
        print("no email (local-only)")
        return 0
    if delivered_marker(day).exists():
        print("the digest was delivered today; no run-failed note")
        return 0
    marker = failed_note_marker(day)
    if marker.exists():
        print(f"run-failed note already sent ({paths.display(marker)})")
        return 0
    settings, to = _ready_smtp(settings), _recipient(criteria)
    msg = failed_message(day, to, _sender(settings), reason)
    send_smtp(msg, to, settings)
    _write_marker(marker, {"message_id": msg["Message-ID"], "sent_at": _utc_now(), "method": "smtp"})
    print(f"sent the run-failed note to {to} ({msg['Message-ID']})")
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):   # exit 64, not argparse's 2: 2 means "the agent delivers"
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        sys.exit(64)


def _day(value: str) -> str:
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a date (YYYY-MM-DD): {value!r}") from None


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["method", "recipient", "send", "failed"])
    ap.add_argument("day", nargs="?", type=_day, default=dt.date.today().isoformat(), help="YYYY-MM-DD (default today)")
    ap.add_argument("--reason", default="", help="failed: what went wrong (step and error)")
    args = ap.parse_args(argv)
    criteria = load_criteria()
    if args.cmd == "method":
        how = method(criteria)
        print(how)
        if how not in METHODS:
            print(f"unknown delivery.method {how!r}: use one of {list(METHODS)}", file=sys.stderr)
            return 1
        return 0
    try:
        if args.cmd == "recipient":
            print(_recipient(criteria))
            return 0
        if args.cmd == "send":
            return send(args.day, criteria)
        if not args.reason.strip():
            ap.error("failed needs --reason")
        return failed(args.day, args.reason, criteria)
    except DeliveryError as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
