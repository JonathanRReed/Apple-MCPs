"""Claude Desktop bundle manifests: settings stay configurable and defaults stay put."""

from __future__ import annotations

import importlib
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from apple_mcp_common.confirmation import CONFIRMATION_SETTING_TITLES
from apple_mcp_common.safety import SAFETY_MODES, SAFETY_SETTING_TITLES

ROOT = Path(__file__).resolve().parents[2]
MANIFESTS = sorted(ROOT.glob("*/manifest.json"))
PLACEHOLDER = re.compile(r"^\$\{user_config\.([a-z0-9_]+)\}$")

INTENTIONAL_CONSTANTS: dict[str, dict[str, str]] = {}

PREVIOUS_BUNDLE_ENV: dict[str, dict[str, str]] = {
    "AppleMail-MCP": {"APPLE_MAIL_MCP_SAFETY_PROFILE": "full_access", "APPLE_MAIL_MCP_VISIBLE_DRAFTS": "true"},
    "Apple-Calendar-MCP": {"APPLE_CALENDAR_MCP_SAFETY_MODE": "safe_manage"},
    "AppleContacts-MCP": {"APPLE_CONTACTS_MCP_SAFETY_MODE": "safe_manage"},
    "AppleFiles-MCP": {
        "APPLE_FILES_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_FILES_MCP_ALLOWED_ROOTS": "~/Desktop,~/Documents,~/Downloads,~/Library/Mobile Documents/com~apple~CloudDocs",
    },
    "AppleMessages-MCP": {"APPLE_MESSAGES_MCP_SAFETY_MODE": "full_access"},
    "AppleNotes-MCP": {"APPLE_NOTES_MCP_SAFETY_MODE": "full_access"},
    "AppleReminders-MCP": {"APPLE_REMINDERS_MCP_SAFETY_MODE": "safe_manage"},
    "AppleShortcuts-MCP": {"APPLE_SHORTCUTS_MCP_SAFETY_MODE": "full_access"},
    "AppleSystem-MCP": {"APPLE_SYSTEM_MCP_SAFETY_MODE": "safe_manage"},
    "AppleMaps-MCP": {},
    "Apple-Tools-MCP": {
        "APPLE_MAIL_MCP_SAFETY_PROFILE": "full_access",
        "APPLE_CALENDAR_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_REMINDERS_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_FILES_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_FILES_MCP_ALLOWED_ROOTS": "~/Desktop,~/Documents,~/Downloads,~/Library/Mobile Documents/com~apple~CloudDocs",
        "APPLE_SYSTEM_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_CONTACTS_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_NOTES_MCP_SAFETY_MODE": "full_access",
        "APPLE_MESSAGES_MCP_SAFETY_MODE": "full_access",
        "APPLE_SHORTCUTS_MCP_SAFETY_MODE": "full_access",
        "APPLE_MAIL_MCP_VISIBLE_DRAFTS": "true",
    },
}

BLANK_MEANS_UNSET = {
    "APPLE_MUSIC_MODE",
    "APPLE_PHOTOS_ENABLED",
    "APPLE_HOME_SNAPSHOT",
    "APPLE_SYSTEM_MCP_DEVICE_INVENTORY",
    "APPLE_HEALTH_EXPORT",
    "APPLE_AGENT_MCP_TOOL_LIST",
    "APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT",
    "APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS",
    "APPLE_MESSAGES_MCP_ALLOWED_ROOTS",
    "APPLE_CALENDAR_MCP_ALLOWED_CALENDARS",
    "APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS",
    "APPLE_REMINDERS_MCP_ALLOWED_LISTS",
    "APPLE_NOTES_MCP_ALLOWED_ACCOUNTS",
    "APPLE_NOTES_MCP_ALLOWED_FOLDERS",
    "APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS",
}

# Blank turns confirmation on, so these ship an explicit "false".
FALSE_MEANS_UNSET = {"APPLE_MAIL_MCP_CONFIRM_ACTIONS", "APPLE_MESSAGES_MCP_CONFIRM_SENDS"}

SUGGESTION_TITLES = {
    "Apple-Calendar-MCP/src/apple_calendar_mcp/permissions.py": ["Allowed calendars", "Calendars the assistant may change"],
    "AppleReminders-MCP/src/apple_reminders_mcp/permissions.py": ["Allowed reminder lists"],
    "AppleNotes-MCP/src/apple_notes_mcp/permissions.py": ["Allowed Notes accounts", "Allowed Notes folders"],
    "AppleSystem-MCP/src/apple_system_mcp/config.py": ["Apps that accept GUI input"],
    "AppleShortcuts-MCP/src/apple_shortcuts_mcp/shortcuts_bridge.py": ["Folders Shortcuts may use"],
    "AppleMessages-MCP/src/apple_messages_mcp/messages_automation_bridge.py": ["Folders Messages may send files from"],
}


# Env var -> (settings module, Settings attribute) the code reads it into.
CODE_SETTINGS = {
    "APPLE_MUSIC_MODE": ("apple_agent_mcp.config", "music_mode"),
    "APPLE_PHOTOS_ENABLED": ("apple_agent_mcp.config", "photos_enabled"),
    "APPLE_HOME_SNAPSHOT": ("apple_agent_mcp.config", "home_snapshot"),
    "APPLE_SYSTEM_MCP_DEVICE_INVENTORY": ("apple_system_mcp.config", "device_inventory"),
    "APPLE_HEALTH_EXPORT": ("apple_agent_mcp.config", "health_export"),
    "APPLE_AGENT_MCP_TOOL_LIST": ("apple_agent_mcp.config", "tool_list"),
    "APPLE_MAIL_MCP_CONFIRM_ACTIONS": ("apple_mail_mcp.config", "confirm_actions"),
    "APPLE_MESSAGES_MCP_CONFIRM_SENDS": ("apple_messages_mcp.config", "confirm_sends"),
    "APPLE_MAIL_MCP_SAFETY_PROFILE": ("apple_mail_mcp.config", "safety_profile"),
    "APPLE_CALENDAR_MCP_SAFETY_MODE": ("apple_calendar_mcp.config", "safety_mode"),
    "APPLE_REMINDERS_MCP_SAFETY_MODE": ("apple_reminders_mcp.config", "safety_mode"),
    "APPLE_FILES_MCP_SAFETY_MODE": ("apple_files_mcp.config", "safety_mode"),
    "APPLE_SYSTEM_MCP_SAFETY_MODE": ("apple_system_mcp.config", "safety_mode"),
    "APPLE_CONTACTS_MCP_SAFETY_MODE": ("apple_contacts_mcp.config", "safety_mode"),
    "APPLE_NOTES_MCP_SAFETY_MODE": ("apple_notes_mcp.config", "safety_mode"),
    "APPLE_MESSAGES_MCP_SAFETY_MODE": ("apple_messages_mcp.config", "safety_mode"),
    "APPLE_SHORTCUTS_MCP_SAFETY_MODE": ("apple_shortcuts_mcp.config", "safety_mode"),
    "APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT": ("apple_mail_mcp.config", "allowed_attachment_root"),
    "APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS": ("apple_shortcuts_mcp.config", "allowed_roots"),
    "APPLE_MESSAGES_MCP_ALLOWED_ROOTS": ("apple_messages_mcp.config", "allowed_roots"),
    "APPLE_CALENDAR_MCP_ALLOWED_CALENDARS": ("apple_calendar_mcp.config", "allowed_calendars"),
    "APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS": ("apple_calendar_mcp.config", "write_allowed_calendars"),
    "APPLE_REMINDERS_MCP_ALLOWED_LISTS": ("apple_reminders_mcp.config", "allowed_lists"),
    "APPLE_NOTES_MCP_ALLOWED_ACCOUNTS": ("apple_notes_mcp.config", "allowed_accounts"),
    "APPLE_NOTES_MCP_ALLOWED_FOLDERS": ("apple_notes_mcp.config", "allowed_folders"),
    "APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS": ("apple_system_mcp.config", "gui_allowed_apps"),
}


def _code_setting(name: str, value: str | None) -> object:
    """Read what a server's load_settings() makes of ``name`` (None = unset), with no other APPLE_ variable set."""
    module_name, attribute = CODE_SETTINGS[name]
    config = importlib.import_module(module_name)
    environ = {key: val for key, val in os.environ.items() if not key.startswith("APPLE_")}
    environ["HOME"] = "/nonexistent/apple-mcp-test-home"
    if value is not None:
        environ[name] = value
    with mock.patch.dict(os.environ, environ, clear=True):
        clear = getattr(config.load_settings, "cache_clear", lambda: None)
        clear()
        try:
            result = getattr(config.load_settings(), attribute)
        finally:
            clear()
    return getattr(result, "value", result)


def _load(path: Path) -> dict:
    return json.loads(path.read_text())


def _env(manifest: dict) -> dict[str, str]:
    return manifest["server"]["mcp_config"].get("env", {})


def _substituted(manifest: dict) -> dict[str, str]:
    """Env as the MCPB reference client builds it when the user changed nothing."""
    defaults = {}
    for key, spec in manifest.get("user_config", {}).items():
        if "default" in spec:
            value = spec["default"]
            defaults[key] = ("true" if value else "false") if isinstance(value, bool) else str(value)
    resolved = {}
    for name, value in _env(manifest).items():
        match = PLACEHOLDER.match(value)
        if match and match.group(1) in defaults:
            resolved[name] = defaults[match.group(1)]
        elif not match:
            resolved[name] = value
    return resolved


class BundleManifestTests(unittest.TestCase):
    def test_every_bundle_is_covered(self) -> None:
        self.assertEqual({path.parent.name for path in MANIFESTS}, set(PREVIOUS_BUNDLE_ENV))

    def test_every_env_var_is_a_setting_or_an_intentional_constant(self) -> None:
        for path in MANIFESTS:
            manifest = _load(path)
            user_config = manifest.get("user_config", {})
            constants = INTENTIONAL_CONSTANTS.get(path.parent.name, {})
            used = set()
            for name, value in _env(manifest).items():
                match = PLACEHOLDER.match(value)
                if match:
                    self.assertIn(match.group(1), user_config, f"{path}: {name} uses an undeclared setting")
                    used.add(match.group(1))
                else:
                    self.assertEqual(constants.get(name), value, f"{path}: {name} is hard-coded; expose it in user_config")
            self.assertEqual(used, set(user_config), f"{path}: declared settings that no env var uses")

    def test_unconfigured_upgrade_keeps_previous_bundle_behavior(self) -> None:
        for path in MANIFESTS:
            manifest = _load(path)
            resolved = _substituted(manifest)
            expected = PREVIOUS_BUNDLE_ENV[path.parent.name]
            for name, value in expected.items():
                self.assertEqual(resolved.get(name), value, f"{path}: default for {name} changed")
            for name in set(_env(manifest)) - set(expected):
                if name in FALSE_MEANS_UNSET:
                    self.assertEqual(resolved.get(name), "false", f"{path}: {name} must default to off")
                    continue
                self.assertIn(name, BLANK_MEANS_UNSET, f"{path}: new setting {name} must default to the unset behavior")
                self.assertIn(resolved.get(name, ""), {""}, f"{path}: {name} must default to blank")

    def test_settings_are_optional_and_safety_modes_are_described(self) -> None:
        for path in MANIFESTS:
            manifest = _load(path)
            for name, value in _env(manifest).items():
                key = PLACEHOLDER.match(value).group(1)
                spec = manifest["user_config"][key]
                self.assertFalse(spec.get("required", False), f"{path}: {key} must be optional")
                self.assertIn(name, spec["description"], f"{path}: {key} description must name {name}")
                if "default" not in spec:
                    # Left unsubstituted by the client; server.py must drop it.
                    self.assertTrue(name.startswith("APPLE_"), f"{path}: {key} needs a default")
                    self.assertIn("drop_unexpanded_user_config()", (path.parent / "server.py").read_text())
                if name in SAFETY_SETTING_TITLES:
                    self.assertEqual(spec["type"], "string")
                    self.assertEqual(spec["title"], SAFETY_SETTING_TITLES[name], f"{path}: title must match error suggestions")
                    self.assertIn(spec["default"], SAFETY_MODES)
                    for mode in SAFETY_MODES:
                        self.assertIn(mode, spec["description"])

    def test_safety_defaults_match_the_code_except_mail(self) -> None:
        exceptions = {"APPLE_MAIL_MCP_SAFETY_PROFILE": ("full_access", "safe_manage")}
        checked = set()
        for path in MANIFESTS:
            resolved = _substituted(_load(path))
            for name in set(resolved) & set(SAFETY_SETTING_TITLES):
                code_default = _code_setting(name, None)
                expected = exceptions.get(name, (code_default, code_default))
                self.assertEqual((resolved[name], code_default), expected, f"{path}: {name}")
                checked.add(name)
        self.assertEqual(checked, set(SAFETY_SETTING_TITLES))

    def test_blank_settings_behave_like_unset_in_the_code(self) -> None:
        self.assertEqual(set(CODE_SETTINGS) - set(SAFETY_SETTING_TITLES), BLANK_MEANS_UNSET | FALSE_MEANS_UNSET)
        for name in BLANK_MEANS_UNSET:
            self.assertEqual(_code_setting(name, ""), _code_setting(name, None), name)

    def test_confirmation_is_a_switch_in_every_bundle_that_can_send(self) -> None:
        bundles = {
            "AppleMail-MCP": {"APPLE_MAIL_MCP_CONFIRM_ACTIONS"},
            "AppleMessages-MCP": {"APPLE_MESSAGES_MCP_CONFIRM_SENDS"},
            "Apple-Tools-MCP": FALSE_MEANS_UNSET,
        }
        self.assertEqual(set(CONFIRMATION_SETTING_TITLES), FALSE_MEANS_UNSET)
        for path in MANIFESTS:
            manifest = _load(path)
            exposed = set(_env(manifest)) & FALSE_MEANS_UNSET
            self.assertEqual(exposed, bundles.get(path.parent.name, set()), path)
            for name in exposed:
                spec = manifest["user_config"][PLACEHOLDER.match(_env(manifest)[name]).group(1)]
                self.assertEqual((spec["type"], spec["default"]), ("boolean", False), f"{path}: {name}")
                self.assertEqual(spec["title"], CONFIRMATION_SETTING_TITLES[name], f"{path}: title must match the error suggestion")
        for name in FALSE_MEANS_UNSET:
            self.assertIs(_code_setting(name, None), False, name)
            self.assertIs(_code_setting(name, "false"), False, name)
            self.assertIs(_code_setting(name, "true"), True, name)

    def test_titles_quoted_in_suggestions_exist_in_manifests(self) -> None:
        titles = {spec["title"] for path in MANIFESTS for spec in _load(path).get("user_config", {}).values()}
        for source, quoted in SUGGESTION_TITLES.items():
            text = (ROOT / source).read_text()
            for title in quoted:
                self.assertIn(title, text, source)
                self.assertIn(title, titles, f"{title!r} is quoted by {source} but no manifest uses it")


if __name__ == "__main__":
    unittest.main()
