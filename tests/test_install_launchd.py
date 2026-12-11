"""Offline tests for the launchd plist generator in scripts/install-launchd.py."""
from __future__ import annotations

import importlib.util
import io
import pathlib
import plistlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("install_launchd", ROOT / "scripts/install-launchd.py")
install_launchd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install_launchd)  # type: ignore[union-attr]


def window(**kw) -> dict:
    return {"delivery": {"run_window": kw}}


class CalendarEntriesTest(unittest.TestCase):
    def test_weekday_window_gives_one_entry_per_weekday_hour(self) -> None:
        entries = install_launchd.calendar_entries(window(first_hour=7, last_hour=14, weekdays_only=True))
        self.assertEqual(len(entries), 5 * 8)
        self.assertEqual({e["Weekday"] for e in entries}, {1, 2, 3, 4, 5})
        self.assertEqual({e["Hour"] for e in entries}, set(range(7, 15)))
        self.assertEqual({e["Minute"] for e in entries}, {5})

    def test_all_days_when_not_weekdays_only(self) -> None:
        entries = install_launchd.calendar_entries(window(first_hour=9, last_hour=10, weekdays_only=False))
        self.assertEqual({e["Weekday"] for e in entries}, set(range(7)))
        self.assertEqual(len(entries), 7 * 2)

    def test_default_window_when_missing(self) -> None:
        self.assertEqual(install_launchd.calendar_entries({}),
                         install_launchd.calendar_entries(window(first_hour=7, last_hour=14, weekdays_only=True)))

    def test_plist_round_trips_and_points_at_script(self) -> None:
        data = plistlib.loads(plistlib.dumps(install_launchd.build_plist({}, root=pathlib.Path("/repo"))))
        self.assertEqual(data["ProgramArguments"], ["/bin/bash", "/repo/scripts/run-headless.sh"])
        self.assertFalse(data["RunAtLoad"])
        self.assertEqual(len(data["StartCalendarInterval"]), 40)


class LabelTest(unittest.TestCase):
    def test_default_label_when_missing(self) -> None:
        self.assertEqual(install_launchd.label_from({}), "local.job-pipeline")
        self.assertEqual(install_launchd.label_from({"delivery": {"launchd_label": ""}}), "local.job-pipeline")
        self.assertEqual(install_launchd.build_plist({}, root=pathlib.Path("/repo"))["Label"], "local.job-pipeline")

    def test_custom_label_goes_into_plist_and_path(self) -> None:
        criteria = {"delivery": {"launchd_label": "io.example.job-pipeline"}}
        self.assertEqual(install_launchd.build_plist(criteria, root=pathlib.Path("/repo"))["Label"],
                         "io.example.job-pipeline")
        self.assertEqual(install_launchd.agent_path("io.example.job-pipeline").name, "io.example.job-pipeline.plist")

    def test_invalid_label_is_rejected(self) -> None:
        for bad in ("has space", "../escape", "a/b", ".hidden", "quote'd"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                install_launchd.label_from({"delivery": {"launchd_label": bad}})

    def test_paths_come_from_the_repo_root_and_user_logs(self) -> None:
        data = install_launchd.build_plist({}, root=pathlib.Path("/elsewhere/copy"),
                                           logs_dir=pathlib.Path("/elsewhere/copy/user/logs"))
        self.assertEqual(data["WorkingDirectory"], "/elsewhere/copy")
        self.assertEqual(data["ProgramArguments"][1], "/elsewhere/copy/scripts/run-headless.sh")
        self.assertEqual(data["StandardOutPath"], "/elsewhere/copy/user/logs/launchd.log")

    def test_default_logs_go_to_the_user_directory(self) -> None:
        data = install_launchd.build_plist({})
        self.assertEqual(data["StandardErrorPath"], str(install_launchd.paths.logs_dir() / "launchd.log"))

    def test_no_environment_by_default(self) -> None:
        data = install_launchd.build_plist({}, root=pathlib.Path("/repo"), environ={"HOME": "/tmp/home"})
        self.assertNotIn("EnvironmentVariables", data)

    def test_runner_settings_go_into_the_plist(self) -> None:
        environ = {"AGENT_CMD": "codex exec --sandbox workspace-write", "RUN_LIMIT_MINUTES": "30",
                   "HOME": "/tmp/home", "SMTP_PASSWORD": "never"}
        data = plistlib.loads(plistlib.dumps(install_launchd.build_plist({}, root=pathlib.Path("/repo"),
                                                                         environ=environ)))
        self.assertEqual(data["EnvironmentVariables"],
                         {"AGENT_CMD": "codex exec --sandbox workspace-write", "RUN_LIMIT_MINUTES": "30"})

    def test_blank_runner_settings_are_left_out(self) -> None:
        data = install_launchd.build_plist({}, root=pathlib.Path("/repo"), environ={"AGENT_CMD": "  "})
        self.assertNotIn("EnvironmentVariables", data)


class PlatformTest(unittest.TestCase):
    def test_stops_off_macos_before_reading_config_or_writing(self) -> None:
        # Off macOS it used to write the plist into ~/Library/LaunchAgents, then crash on the missing launchctl.
        def must_not_run(*_args, **_kwargs):
            raise AssertionError("got past the platform check")

        for argv in ([], ["--print"], ["--uninstall"]):
            with (self.subTest(argv=argv),
                  mock.patch.object(install_launchd.sys, "platform", "linux"),
                  mock.patch.object(install_launchd.fetch_ats, "load_criteria", must_not_run),
                  mock.patch.object(install_launchd, "launchctl", must_not_run),
                  mock.patch("sys.stderr", new_callable=io.StringIO) as err):
                self.assertEqual(install_launchd.main(argv), 2)
                self.assertIn("macOS only", err.getvalue())
                self.assertIn("docs/scheduled-task.md", err.getvalue())


if __name__ == "__main__":
    unittest.main()
