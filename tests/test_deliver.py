"""Tests for src/deliver.py: the three delivery methods, with SMTP mocked (no network)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import smtplib
import sys
import tempfile
import unittest
from unittest import mock

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import deliver  # noqa: E402
import paths  # noqa: E402

DAY = "2026-12-10"
TO = "me@example.com"
PASSWORD = "s3cret-app-password"
SMTP = {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "465", "SMTP_USER": "sender@example.com",
        "SMTP_PASSWORD": PASSWORD}


def criteria(method: str | None) -> dict:
    delivery = {"email_to": TO}
    if method is not None:
        delivery["method"] = method
    return {"delivery": delivery}


class Base(unittest.TestCase):
    """A throwaway JOB_PIPELINE_HOME and .env; no SMTP_* from the real environment."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self._tmp.name)
        self.env_path = self.home / "dot-env"
        environ = {k: v for k, v in os.environ.items() if not k.startswith("SMTP_")}
        environ[paths.ENV] = str(self.home)
        for patcher in (mock.patch.dict(os.environ, environ, clear=True),
                        mock.patch.object(paths, "env_file", return_value=self.env_path)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def write_outputs(self) -> None:
        (self.home / "shortlists").mkdir(exist_ok=True)
        (self.home / "new").mkdir(exist_ok=True)
        (self.home / "shortlists" / f"{DAY}-job-matches.md").write_text("# Job matches\n\n1. Acme, Product Marketing\n")
        (self.home / "shortlists" / f"{DAY}-job-matches.pdf").write_bytes(b"%PDF-1.4 test")
        (self.home / "new" / f"{DAY}-email.html").write_text("<p>Job matches</p>")

    def write_criteria(self, method: str | None) -> None:
        (self.home / "criteria.yaml").write_text(yaml.safe_dump(criteria(method)))

    def marker(self) -> pathlib.Path:
        return self.home / "new" / f"{DAY}-delivered.json"

    def cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                rc = deliver.main(list(argv))
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue()


class Method(Base):
    def test_default_is_agent_email(self):
        self.assertEqual(deliver.method(criteria(None)), "agent-email")
        self.assertEqual(deliver.method({}), "agent-email")

    def test_cli_prints_the_method(self):
        self.write_criteria("local-only")
        self.assertEqual(self.cli("method"), (0, "local-only\n"))

    def test_cli_unknown_method_exits_1(self):
        self.write_criteria("carrier-pigeon")
        rc, out = self.cli("method")
        self.assertEqual(rc, 1)
        self.assertIn("unknown delivery.method 'carrier-pigeon'", out)

    def test_usage_error_exits_64_not_2(self):
        self.write_criteria("smtp")
        self.assertEqual(self.cli("failed", DAY)[0], 64)       # no --reason
        self.assertEqual(self.cli("send", "2026-13-45")[0], 64)


class Recipient(Base):
    def test_prints_email_to(self):
        self.write_criteria("agent-email")
        self.assertEqual(self.cli("recipient"), (0, f"{TO}\n"))

    def test_missing_or_several_addresses_exit_1(self):
        for email_to in ("", f"{TO}, other@example.com", "not an address"):
            (self.home / "criteria.yaml").write_text(yaml.safe_dump({"delivery": {"email_to": email_to}}))
            rc, out = self.cli("recipient")
            self.assertEqual(rc, 1, email_to)
            self.assertIn("one email address", out)


class AgentEmail(Base):
    def test_send_and_failed_leave_it_to_the_agent(self):
        self.write_criteria("agent-email")
        self.write_outputs()
        self.assertEqual(self.cli("send", DAY)[0], 2)
        self.assertEqual(self.cli("failed", DAY, "--reason", "x")[0], 2)
        self.assertFalse(self.marker().exists())


class LocalOnly(Base):
    def test_writes_the_marker_and_sends_nothing(self):
        self.write_criteria("local-only")
        self.write_outputs()
        with mock.patch.object(deliver.smtplib, "SMTP_SSL") as ssl_cls, \
                mock.patch.object(deliver.smtplib, "SMTP") as plain_cls:
            rc, out = self.cli("send", DAY)
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(self.marker().read_text())["method"], "local-only")
        ssl_cls.assert_not_called()
        plain_cls.assert_not_called()

    def test_needs_the_outputs(self):
        self.write_criteria("local-only")
        rc, out = self.cli("send", DAY)
        self.assertEqual(rc, 1)
        self.assertIn("shortlist.py build", out)
        self.assertFalse(self.marker().exists())

    def test_failed_note_is_a_no_op(self):
        self.write_criteria("local-only")
        self.assertEqual(self.cli("failed", DAY, "--reason", "boom"), (0, "no email (local-only)\n"))


class Smtp(Base):
    def setUp(self):
        super().setUp()
        self.write_criteria("smtp")
        self.write_outputs()
        self.env_path.write_text("".join(f"{k}={v}\n" for k, v in SMTP.items()))

    def send(self, **settings_overrides) -> tuple[int, str, mock.MagicMock, mock.MagicMock]:
        if settings_overrides:
            self.env_path.write_text("".join(f"{k}={v}\n" for k, v in {**SMTP, **settings_overrides}.items()))
        with mock.patch.object(deliver.smtplib, "SMTP_SSL") as ssl_cls, \
                mock.patch.object(deliver.smtplib, "SMTP") as plain_cls:
            rc, out = self.cli("send", DAY)
        return rc, out, ssl_cls, plain_cls

    def test_sends_the_digest_to_email_to_only(self):
        rc, out, ssl_cls, _ = self.send()
        self.assertEqual(rc, 0, out)
        server = ssl_cls.return_value
        server.login.assert_called_once_with("sender@example.com", PASSWORD)
        (msg,), kwargs = server.send_message.call_args
        self.assertEqual(kwargs["to_addrs"], [TO])
        self.assertEqual(msg["To"], TO)
        self.assertIsNone(msg["Cc"])
        self.assertIsNone(msg["Bcc"])
        self.assertEqual(msg["Subject"], f"Job matches {DAY}")
        self.assertEqual(msg["From"], "sender@example.com")
        self.assertEqual(msg.get_body(("plain",)).get_content(), "# Job matches\n\n1. Acme, Product Marketing\n")
        self.assertEqual(msg.get_body(("html",)).get_content().strip(), "<p>Job matches</p>")
        (pdf,) = list(msg.iter_attachments())
        self.assertEqual(pdf.get_filename(), f"{DAY}-job-matches.pdf")
        self.assertEqual(pdf.get_content(), b"%PDF-1.4 test")

    def test_writes_the_marker(self):
        rc, out, ssl_cls, _ = self.send()
        marker = json.loads(self.marker().read_text())
        self.assertEqual(marker["method"], "smtp")
        (msg,), _ = ssl_cls.return_value.send_message.call_args
        self.assertEqual(marker["message_id"], msg["Message-ID"])
        self.assertRegex(marker["sent_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_ssl_by_default(self):
        _, _, ssl_cls, plain_cls = self.send()
        self.assertEqual(ssl_cls.call_args.args, ("smtp.example.com", 465))
        plain_cls.assert_not_called()
        ssl_cls.return_value.starttls.assert_not_called()

    def test_starttls(self):
        rc, out, ssl_cls, plain_cls = self.send(SMTP_SECURITY="starttls", SMTP_PORT="587")
        self.assertEqual(rc, 0, out)
        ssl_cls.assert_not_called()
        self.assertEqual(plain_cls.call_args.args, ("smtp.example.com", 587))
        server = plain_cls.return_value
        server.starttls.assert_called_once()
        server.send_message.assert_called_once()

    def test_send_error_writes_no_marker_and_hides_the_password(self):
        with mock.patch.object(deliver.smtplib, "SMTP_SSL") as ssl_cls:
            ssl_cls.return_value.login.side_effect = smtplib.SMTPAuthenticationError(
                535, f"5.7.8 rejected {PASSWORD}".encode())
            rc, out = self.cli("send", DAY)
        self.assertEqual(rc, 1)
        self.assertIn("SMTPAuthenticationError (535)", out)
        self.assertNotIn(PASSWORD, out)
        self.assertFalse(self.marker().exists())

    def test_connection_error_writes_no_marker(self):
        with mock.patch.object(deliver.smtplib, "SMTP_SSL", side_effect=ConnectionRefusedError(61, "refused")):
            rc, out = self.cli("send", DAY)
        self.assertEqual(rc, 1)
        self.assertIn("ConnectionRefusedError", out)
        self.assertFalse(self.marker().exists())

    def test_existing_marker_means_no_send(self):
        self.marker().write_text('{"message_id": "x"}')
        rc, out, ssl_cls, plain_cls = self.send()
        self.assertEqual(rc, 0)
        self.assertIn("already delivered", out)
        ssl_cls.assert_not_called()
        plain_cls.assert_not_called()

    def test_missing_settings_send_nothing(self):
        self.env_path.write_text("SMTP_HOST=smtp.example.com\n")
        rc, out, ssl_cls, _ = self.send()
        self.assertEqual(rc, 1)
        self.assertIn("SMTP_PASSWORD is not set", out)
        ssl_cls.assert_not_called()
        self.assertFalse(self.marker().exists())

    def test_failed_note_is_sent_once(self):
        with mock.patch.object(deliver.smtplib, "SMTP_SSL") as ssl_cls:
            first = self.cli("failed", DAY, "--reason", "step 2: run_daily.py exited 1")
            second = self.cli("failed", DAY, "--reason", "step 2: run_daily.py exited 1")
        self.assertEqual(first[0], 0, first[1])
        self.assertEqual(second[0], 0)
        self.assertIn("already sent", second[1])
        ssl_cls.return_value.send_message.assert_called_once()
        (msg,), kwargs = ssl_cls.return_value.send_message.call_args
        self.assertEqual(kwargs["to_addrs"], [TO])
        self.assertEqual(msg["Subject"], f"Job matches {DAY}: run failed")
        self.assertIn("step 2: run_daily.py exited 1", msg.get_content())
        self.assertFalse(self.marker().exists())

    def test_no_failed_note_after_delivery(self):
        self.marker().write_text('{"message_id": "x"}')
        with mock.patch.object(deliver.smtplib, "SMTP_SSL") as ssl_cls:
            rc, out = self.cli("failed", DAY, "--reason", "x")
        self.assertEqual(rc, 0)
        ssl_cls.assert_not_called()

    def test_failed_note_send_error_can_retry(self):
        with mock.patch.object(deliver.smtplib, "SMTP_SSL", side_effect=TimeoutError()):
            rc, _ = self.cli("failed", DAY, "--reason", "x")
        self.assertEqual(rc, 1)
        self.assertFalse(deliver.failed_note_marker(DAY).exists())

    def test_one_recipient_only(self):
        (self.home / "criteria.yaml").write_text(yaml.safe_dump(
            {"delivery": {"method": "smtp", "email_to": f"{TO}, other@example.com"}}))
        rc, out, ssl_cls, _ = self.send()
        self.assertEqual(rc, 1)
        self.assertIn("one email address", out)
        ssl_cls.assert_not_called()


class Env(Base):
    def test_parse(self):
        text = ("# a comment\n\nSMTP_HOST=smtp.example.com\nexport SMTP_USER = 'me@example.com'\n"
                "SMTP_PASSWORD=\"has # and spaces\"\nNOT_A_LINE\nSMTP_PORT=465\n")
        self.assertEqual(deliver.parse_env(text), {
            "SMTP_HOST": "smtp.example.com", "SMTP_USER": "me@example.com",
            "SMTP_PASSWORD": "has # and spaces", "SMTP_PORT": "465"})

    def test_environment_wins_over_the_file(self):
        self.env_path.write_text("SMTP_HOST=from-file\nSMTP_PORT=465\nOTHER=x\n")
        settings = deliver.smtp_env(environ={"SMTP_HOST": "from-env", "HOME": "/x"})
        self.assertEqual(settings, {"SMTP_HOST": "from-env", "SMTP_PORT": "465"})

    def test_no_file_is_fine(self):
        self.assertEqual(deliver.smtp_env(environ={}), {})

    def test_problems_name_keys_never_values(self):
        found = deliver.smtp_problems({"SMTP_HOST": "h", "SMTP_PORT": "abc", "SMTP_USER": "u",
                                       "SMTP_PASSWORD": PASSWORD, "SMTP_SECURITY": "tls"})
        self.assertEqual(len(found), 2)
        self.assertTrue(any("SMTP_PORT" in p for p in found))
        self.assertTrue(any("SMTP_SECURITY" in p for p in found))
        self.assertFalse(any(PASSWORD in p for p in found))
        self.assertEqual(deliver.smtp_problems(SMTP), [])


if __name__ == "__main__":
    unittest.main()
