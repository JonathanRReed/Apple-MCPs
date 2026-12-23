from __future__ import annotations

import csv
import json
import os
import platform
import plistlib
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import ClassVar, TypedDict

from apple_mcp_common.apple_events import classify_apple_event_error
from apple_mcp_common.native import NativeHelperError, ensure_swift_helper
from apple_mcp_common.safety import how_to_set
from apple_system_mcp.config import GUI_ALLOWED_APPS_ENV_VAR, GUI_ALLOWED_APPS_TITLE, load_settings
from apple_system_mcp.models import AppRecord, BatteryStatus, DeviceInfoResponse
from apple_system_mcp.preferences import copy_domain

# Matched against a key's letters and digits in lower case.
_SECRET_KEY = re.compile(
    r"token|secret|passw|passphrase|passcode|pwd|credential|cookie|oauth|bearer|jwt|sessionid"
    r"|(?:api|access|auth|private|encryption|signing|session|license)key"
)


class SettingMutation(TypedDict):
    """Result of a settings write; validated into models.SettingMutationResponse."""

    requested_value: bool | str
    observed_value: bool | str | None
    restarted_processes: list[str]


@dataclass(frozen=True)
class SystemBridgeError(Exception):
    error_code: str
    message: str
    suggestion: str | None = None


@dataclass(frozen=True)
class LaunchTarget:
    name: str
    bundle_id: str
    path: str


class SystemBridge:
    _mac_info: ClassVar[DeviceInfoResponse | None] = None
    _REFUSED_APP_NAMES: ClassVar[frozenset[str]] = frozenset(
        {
            "terminal", "iterm2", "iterm", "warp", "ghostty", "kitty", "alacritty", "wezterm",
            "hyper", "rio", "tabby", "wave",
            "script editor", "script debugger", "automator", "shortcuts", "keyboard maestro",
            "hammerspoon", "raycast", "alfred", "alfred 5", "spotlight", "launchbar", "quicksilver", "monarch",
            "visual studio code", "visual studio code - insiders", "code", "vscodium", "cursor",
            "windsurf", "xcode", "zed", "zed preview", "nova", "bbedit", "sublime text",
            "intellij idea", "intellij idea ce", "pycharm", "pycharm ce", "webstorm", "goland",
            "clion", "rider", "phpstorm", "rubymine", "datagrip", "rustrover", "fleet", "android studio",
            "passwords", "keychain access", "1password", "1password 7", "1password 8", "bitwarden",
            "keepassxc", "macpass", "dashlane", "lastpass", "proton pass", "enpass", "nordpass",
            "keeper", "keeper password manager", "strongbox", "secrets", "roboform",
            "securityagent", "coreservicesuiagent", "usernotificationcenter",
            "localauthenticationuiagent", "universalaccessauthwarn", "authorizationhosthelper",
            "authorizationhost", "coreauthui",
            "loginwindow", "installer", "system settings", "system preferences",
        }
    )
    _REFUSED_BUNDLE_IDS: ClassVar[frozenset[str]] = frozenset(
        {
            "com.apple.terminal", "net.kovidgoyal.kitty", "org.alacritty", "io.alacritty",
            "com.github.wez.wezterm", "com.apple.scripteditor2", "com.apple.shortcuts",
            "com.todesktop.230313mzl4w4u92", "co.zeit.hyper", "com.raphaelamorim.rio", "org.tabby",
            "com.tabby", "dev.commandline.waveterm", "com.raycast.macos", "org.hammerspoon.hammerspoon",
            "com.barebones.bbedit", "com.panic.nova", "com.google.android.studio",
            "com.apple.spotlight", "at.obdev.launchbar", "com.blacktree.quicksilver",
            "com.apple.passwords", "com.apple.keychainaccess", "com.bitwarden.desktop",
            "org.keepassxc.keepassxc", "com.hicknhacksoftware.macpass", "me.proton.pass",
            "com.markmcguill.strongbox", "com.outercorner.secrets", "com.siber.roboform",
            "com.apple.securityagent", "com.apple.coreservicesuiagent", "com.apple.usernotificationcenter",
            "com.apple.localauthenticationuiagent", "com.apple.localauthentication.uiagent",
            "com.apple.universalaccessauthwarn", "com.apple.authorizationhosthelper",
            "com.apple.authorizationhost", "com.apple.coreauthui",
            "com.apple.loginwindow", "com.apple.installer", "com.apple.systempreferences",
        }
    )
    _REFUSED_BUNDLE_PREFIXES: ClassVar[tuple[str, ...]] = (
        "com.googlecode.iterm2", "dev.warp.", "com.mitchellh.ghostty", "com.microsoft.vscode",
        "com.vscodium", "com.exafunction.windsurf", "dev.zed.", "com.jetbrains.", "com.sublimetext.",
        "com.apple.dt.xcode", "com.apple.automator", "com.latenightsw.scriptdebugger",
        "com.stairways.keyboardmaestro", "com.runningwithcrayons.alfred", "com.monarchlauncher.",
        "com.1password.", "com.agilebits.onepassword", "com.dashlane.", "com.lastpass.",
        "in.sinew.enpass", "com.nordpass.", "com.callpod.keeper",
    )
    _REFUSED_SHORTCUTS: ClassVar[frozenset[tuple[str, frozenset[str]]]] = frozenset(
        {
            ("space", frozenset({"command"})),
            ("space", frozenset({"command", "option"})),
            ("tab", frozenset({"command"})),
            ("tab", frozenset({"command", "shift"})),
            ("escape", frozenset({"command", "option"})),
            ("esc", frozenset({"command", "option"})),
        }
    )
    # Brings the application whose bundle identifier is `targetBundle` to the front and
    # aborts unless it is frontmost. Keystrokes still go to whatever holds keyboard focus,
    # so a non-activating panel (Spotlight) or a focus change can still receive them.
    _FRONTMOST_GUARD: ClassVar[list[str]] = [
        "tell application id targetBundle to activate",
        'tell application "System Events"',
        "repeat 20 times",
        "set frontBundle to bundle identifier of first application process whose frontmost is true",
        "if frontBundle is targetBundle then exit repeat",
        "delay 0.05",
        "end repeat",
        "end tell",
        'if frontBundle is not targetBundle then error "GUI_TARGET_NOT_FRONTMOST"',
        # Give the newly activated app a moment so the first keystrokes are not lost.
        "delay 0.1",
    ]
    _BUNDLE_ID_PATTERN: ClassVar[re.Pattern[str]] = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
    _SPECIAL_KEY_CODES: ClassVar[dict[str, int]] = {
        "return": 36,
        "enter": 76,
        "tab": 48,
        "space": 49,
        "escape": 53,
        "esc": 53,
        "delete": 51,
        "forward_delete": 117,
        "left": 123,
        "right": 124,
        "down": 125,
        "up": 126,
    }

    def _run(self, *command: str, input_text: str | None = None, activation_target: str | None = None) -> str:
        try:
            result = subprocess.run(
                list(command),
                input=input_text,
                capture_output=True,
                check=True,
                text=True,
                timeout=5,
            )
        except FileNotFoundError as exc:
            raise SystemBridgeError("COMMAND_NOT_FOUND", f"Missing command: {command[0]}", "Run this server on macOS.") from exc
        except OSError as exc:
            raise SystemBridgeError("COMMAND_FAILED", f"Could not run {command[0]}: {exc}", "Run this server on macOS.") from exc
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr.strip() or exc.stdout.strip()
            failure = classify_apple_event_error(stderr, "System Events", other_target=activation_target) if command[0] == "osascript" else None
            if failure and failure.kind == "automation_denied":
                raise SystemBridgeError("AUTOMATION_PERMISSION_REQUIRED", stderr, failure.suggestion) from exc
            stderr_lower = stderr.lower()
            if "not allowed assistive access" in stderr_lower or "access for assistive devices" in stderr_lower:
                raise SystemBridgeError(
                    "ACCESSIBILITY_PERMISSION_REQUIRED",
                    stderr or "Accessibility permission is required for this action.",
                    "Grant Accessibility access to the host app in System Settings and retry.",
                ) from exc
            if "not authorized to send apple events" in stderr_lower or "not permitted to send keystrokes" in stderr_lower:
                raise SystemBridgeError(
                    "AUTOMATION_PERMISSION_REQUIRED",
                    stderr or "Automation permission is required for this action.",
                    "Approve the macOS automation prompt for the host app and retry.",
                ) from exc
            if "GUI_TARGET_NOT_FRONTMOST" in stderr:
                raise SystemBridgeError(
                    "GUI_TARGET_NOT_FRONTMOST",
                    "The target application did not become frontmost, so no input was sent.",
                    "Bring the target application to the front (background-only apps cannot receive GUI input) and retry.",
                ) from exc
            raise SystemBridgeError(
                "COMMAND_FAILED", stderr or "System command failed.",
                failure.suggestion if failure else "Check macOS privacy permissions and retry.",
            ) from exc
        except subprocess.TimeoutExpired as exc:
            suggestion = "Retry the request."
            if command[0] == "osascript":
                suggestion = "The action may still complete. Check the affected app for the result before retrying."
            raise SystemBridgeError("COMMAND_TIMEOUT", f"System command timed out: {command[0]}", suggestion) from exc
        return result.stdout.strip()

    def _run_osascript(self, lines: list[str], args: list[str] | None = None, *, activation_target: str | None = None) -> str:
        command = ["osascript"]
        for line in lines:
            command.extend(["-e", line])
        if args:
            command.append("--")
            command.extend(args)
        return self._run(*command, activation_target=activation_target)

    def _write_defaults(self, domain: str, key: str, value_flag: str, value: str, current_host: bool = False) -> None:
        command = ["defaults"]
        if current_host:
            command.append("-currentHost")
        command.extend(["write", domain, key, value_flag, value])
        self._run(*command)

    def _delete_default(self, domain: str, key: str, current_host: bool = False) -> None:
        command = ["defaults"]
        if current_host:
            command.append("-currentHost")
        command.extend(["delete", domain, key])
        try:
            self._run(*command)
        except SystemBridgeError as exc:
            if exc.error_code == "COMMAND_FAILED" and "does not exist" in exc.message.lower():
                return
            raise

    def _restart_process(self, process_name: str) -> None:
        try:
            subprocess.run(
                ["killall", process_name],
                capture_output=True,
                check=True,
                text=True,
                timeout=5,
            )
        except FileNotFoundError as exc:
            raise SystemBridgeError("COMMAND_NOT_FOUND", "Missing killall command.", "Run this server on macOS.") from exc
        except OSError as exc:
            raise SystemBridgeError("COMMAND_FAILED", f"Could not run killall: {exc}", "Run this server on macOS.") from exc
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr.strip() or exc.stdout.strip()
            if "no matching processes" in stderr.lower():
                return
            raise SystemBridgeError("COMMAND_FAILED", stderr or f"Could not restart {process_name}.", "Retry the request.") from exc
        except subprocess.TimeoutExpired as exc:
            raise SystemBridgeError("COMMAND_TIMEOUT", f"Timed out while restarting {process_name}.", "Retry the request.") from exc

    def _run_apps_helper(self, *args: str) -> object:
        """Run the NSWorkspace helper (system_apps_bridge.swift) and decode its JSON."""
        settings = load_settings()
        try:
            executable = ensure_swift_helper(settings.apps_helper_source, settings.apps_helper_binary)
        except OSError as exc:
            raise SystemBridgeError(
                "HELPER_SOURCE_MISSING",
                f"Missing native helper source at '{settings.apps_helper_source}'.",
                "Reinstall apple-system-mcp and retry.",
            ) from exc
        except NativeHelperError as exc:
            raise SystemBridgeError(
                exc.error_code, str(exc), exc.suggestion or "Confirm Xcode command line tools and Swift are available, then retry."
            ) from exc
        raw = self._run(str(executable), *args)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SystemBridgeError("INVALID_APP_RESPONSE", "Could not parse application identity.", "Retry the request.") from exc

    @staticmethod
    def _app_record(item: object) -> AppRecord:
        if not isinstance(item, dict):
            raise SystemBridgeError("INVALID_APP_RESPONSE", "Could not parse application identity.", "Retry the request.")
        process_id = item.get("process_id")
        return AppRecord(
            name=str(item.get("name", "")).strip(),
            bundle_id=str(item.get("bundle_id") or "").strip() or None,
            process_id=process_id if isinstance(process_id, int) and not isinstance(process_id, bool) else None,
        )

    def _target_application(self, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
        if bundle_id is not None and not bundle_id.strip():
            raise SystemBridgeError("INVALID_INPUT", "bundle_id must not be empty.", "Provide a valid application bundle identifier.")
        if application is not None and not application.strip():
            raise SystemBridgeError("INVALID_INPUT", "application must not be empty.", "Provide a valid application name.")
        if bundle_id:
            payload = self._run_apps_helper("bundle-id", bundle_id)
        elif application:
            payload = self._run_apps_helper("name", application)
        else:
            payload = self._run_apps_helper("frontmost")
        return self._app_record(payload)

    @classmethod
    def _is_refused_target(cls, name: str | None, bundle_id: str | None) -> bool:
        raw_name = (name or "").strip().rstrip("/")
        normalized_name = raw_name.lower().removesuffix(".app")
        basename = raw_name.rsplit("/", 1)[-1].lower().removesuffix(".app")
        normalized_bundle = (bundle_id or "").strip().lower()
        if (
            normalized_name in cls._REFUSED_APP_NAMES
            or basename in cls._REFUSED_APP_NAMES
            or normalized_bundle in cls._REFUSED_BUNDLE_IDS
        ):
            return True
        return bool(normalized_bundle) and normalized_bundle.startswith(cls._REFUSED_BUNDLE_PREFIXES)

    @classmethod
    def effective_allowed_apps(cls, allowed: frozenset[str]) -> frozenset[str]:
        """Return configured allowlist entries excluding high-risk refused targets."""
        return frozenset(item for item in allowed if not cls._is_refused_target(None, item))

    @staticmethod
    def _refused_target_error(target: str) -> SystemBridgeError:
        return SystemBridgeError(
            "TERMINAL_TARGET_REFUSED",
            f"App launch and GUI input for '{target}' are refused. Terminals, script editors and automation apps are always refused, even if allow-listed. "
            "Launchers, password managers and authorization dialogs are also refused.",
            "Use a native tool for this task, or target a different application. Adding this app to "
            f"{GUI_ALLOWED_APPS_ENV_VAR} does not change this.",
        )

    @classmethod
    def validate_allowed_target_inputs(
        cls,
        application: str | None = None,
        bundle_id: str | None = None,
        *,
        reject_paths: bool = False,
    ) -> tuple[str, str]:
        """Validate target inputs against option injection, refused apps, and the operator allowlist."""
        clean_app = application.strip() if application else ""
        clean_bundle = bundle_id.strip() if bundle_id else ""
        if not clean_app and not clean_bundle:
            raise SystemBridgeError(
                "INVALID_INPUT",
                "application or bundle_id is required for app launch and GUI actions.",
                "Name the target application or bundle identifier; actions never target the frontmost app implicitly.",
            )
        for label, value in (("bundle_id", clean_bundle), ("application", clean_app)):
            if not value:
                continue
            if "\0" in value or value.startswith("-") or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
                raise SystemBridgeError(
                    "INVALID_INPUT",
                    f"{label} must be an application name or bundle identifier, not a command option.",
                    "Provide a valid application name or bundle identifier.",
                )
        if cls._is_refused_target(clean_app or None, clean_bundle or None):
            raise cls._refused_target_error(clean_app or clean_bundle)
        if reject_paths and (
            "/" in clean_app or "\\" in clean_app or "/" in clean_bundle or "\\" in clean_bundle
            or clean_app.lower().endswith(".app")  # bundles are launched by name or bundle id, never by .app name
        ):
            raise SystemBridgeError(
                "INVALID_INPUT",
                "application and bundle_id must be an application name or bundle identifier, not a file path.",
                f"Provide an application name or bundle identifier listed in {GUI_ALLOWED_APPS_ENV_VAR}.",
            )
        allowed = load_settings().gui_allowed_apps
        if not allowed:
            target_name = clean_app or clean_bundle
            raise cls._not_allowed_error(target_name, clean_bundle or None)
        if clean_bundle and clean_bundle.lower() not in allowed:
            raise cls._not_allowed_error(clean_bundle, clean_bundle)
        return clean_app, clean_bundle

    @staticmethod
    def validate_gui_menu_path(menu_path: list[str]) -> list[str]:
        if len(menu_path) < 2 or any(not item.strip() for item in menu_path):
            raise SystemBridgeError(
                "INVALID_INPUT",
                "menu_path must contain at least two non-empty items.",
                "Provide a top-level menu and a target item.",
            )
        return menu_path

    @classmethod
    def validate_gui_press_keys(cls, key: str, modifiers: list[str] | None = None) -> tuple[str, list[str], str]:
        modifier_literals: list[str] = []
        normalized_modifiers: list[str] = []
        seen_modifiers: set[str] = set()
        for modifier in modifiers or []:
            normalized = modifier.strip().lower()
            if normalized not in {"command", "control", "option", "shift"}:
                raise SystemBridgeError("INVALID_INPUT", f"Unsupported modifier: {modifier}", "Use command, control, option, or shift.")
            if normalized not in seen_modifiers:
                seen_modifiers.add(normalized)
                normalized_modifiers.append(normalized)
                modifier_literals.append(f"{normalized} down")
        key_value = key.strip()
        if not key_value:
            raise SystemBridgeError("INVALID_INPUT", "key must not be empty.", "Provide a printable key or supported special key name.")
        normalized_key = key_value.lower()
        if (normalized_key, frozenset(seen_modifiers)) in cls._REFUSED_SHORTCUTS:
            raise SystemBridgeError(
                "GUI_SHORTCUT_REFUSED",
                "Global app-switching and launcher shortcuts are refused by GUI input.",
                "Use an app-local shortcut or a native tool instead.",
            )
        modifier_clause = " using {" + ", ".join(modifier_literals) + "}" if modifier_literals else ""
        return key_value, normalized_modifiers, modifier_clause

    @staticmethod
    def validate_gui_click_button(label: str | None = None, description: str | None = None, index: int = 1) -> None:
        if not label and not description:
            raise SystemBridgeError("INVALID_INPUT", "label or description is required.", "Provide a button label or accessibility description.")
        if index < 1:
            raise SystemBridgeError("INVALID_INPUT", "index must be at least 1.", "Use a positive button index.")

    @staticmethod
    def validate_gui_choose_popup(label: str | None, description: str | None = None) -> None:
        if not label and not description:
            raise SystemBridgeError("INVALID_INPUT", "label or description is required.", "Provide a pop-up label or accessibility description.")

    def _gui_input_target(self, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
        """Resolve the target of a GUI action: a named, allow-listed, non-refused running app.

        GUI actions never target whatever happens to be frontmost, only a running application
        whose bundle id is in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS, and never a terminal, script
        editor, launcher, password manager, or authorization dialog, even when allow-listed.
        """
        clean_app, clean_bundle = self.validate_allowed_target_inputs(application=application, bundle_id=bundle_id)
        allowed = self.effective_allowed_apps(load_settings().gui_allowed_apps)
        try:
            target_app = self._target_application(application=clean_app or None, bundle_id=clean_bundle or None)
        except SystemBridgeError as error:
            # System Events reports a missing process as -1719 (invalid index) or -1728.
            if any(marker in error.message for marker in ("(-1719)", "(-1728)", "get application process")):
                target = clean_bundle or clean_app
                raise SystemBridgeError(
                    "APP_NOT_RUNNING",
                    f"'{target}' is not running, so GUI input cannot reach it.",
                    "Open the app first (for example with system_open_application), bring the right window to the front, then retry.",
                ) from error
            raise
        # Checked again on the resolved identity: an alias such as "Shell" resolves to Terminal.
        if self._is_refused_target(target_app.name, target_app.bundle_id):
            raise self._refused_target_error(f"{target_app.name} ({target_app.bundle_id or 'no bundle id'})")
        if not target_app.bundle_id or target_app.bundle_id.lower() not in allowed:
            raise self._not_allowed_error(target_app.name, target_app.bundle_id)
        return target_app

    def prepare_gui_target(self, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
        return self._gui_input_target(application=application, bundle_id=bundle_id)

    def prepare_open_target(self, application: str | None = None, bundle_id: str | None = None) -> LaunchTarget:
        clean_app, clean_bundle = self.validate_allowed_target_inputs(
            application=application,
            bundle_id=bundle_id,
            reject_paths=True,
        )
        if clean_bundle and not self._BUNDLE_ID_PATTERN.fullmatch(clean_bundle):
            raise SystemBridgeError("INVALID_INPUT", "Invalid bundle identifier.", "Provide a bundle identifier such as com.apple.Safari.")

        command = "installed-bundle-id" if clean_bundle else "installed-name"
        payload = self._run_apps_helper(command, clean_bundle or clean_app)
        if not isinstance(payload, dict):
            raise SystemBridgeError("INVALID_APP_RESPONSE", "Could not read the installed application.", "Retry the request.")
        resolved = payload.get("bundle_id")
        if (
            not isinstance(resolved, str)
            or not self._BUNDLE_ID_PATTERN.fullmatch(resolved)
            or (clean_bundle and resolved.lower() != clean_bundle.lower())
        ):
            raise SystemBridgeError(
                "APP_BUNDLE_ID_UNRESOLVED",
                f"Could not verify the bundle identifier for '{clean_bundle or clean_app}'.",
                "Check the installed application and its bundle identifier.",
            )
        raw_path = payload.get("path")
        path = os.path.normpath(raw_path) if isinstance(raw_path, str) else ""
        name = Path(path).stem
        if self._is_refused_target(name, resolved):
            raise self._refused_target_error(f"{name} ({resolved})")
        if resolved.lower() not in self.effective_allowed_apps(load_settings().gui_allowed_apps):
            raise self._not_allowed_error(name, resolved)
        if not path.endswith(".app") or not path.startswith(self._trusted_app_roots()):
            raise SystemBridgeError(
                "APPLICATION_NOT_TRUSTED",
                f"'{clean_bundle or clean_app}' resolves outside the trusted application folders.",
                "Install the application in /Applications or ~/Applications.",
            )
        return LaunchTarget(name=name, bundle_id=resolved, path=path)

    @staticmethod
    def _not_allowed_error(name: str, bundle_id: str | None) -> SystemBridgeError:
        bundle_value = bundle_id or "<bundle id>"
        return SystemBridgeError(
            "GUI_TARGET_NOT_ALLOWED",
            f"App launch and GUI automation for '{name}' ({bundle_id or 'no bundle id'}) are not allowed because its bundle id "
            f"is not in {GUI_ALLOWED_APPS_ENV_VAR}.",
            "App launch and GUI actions are off unless the user sets APPLE_SYSTEM_MCP_SAFETY_MODE=full_access and allow-lists the app. "
            "Ask the user before enabling them. "
            f"To allow it, {how_to_set(GUI_ALLOWED_APPS_ENV_VAR, bundle_value, GUI_ALLOWED_APPS_TITLE)}. "
            "The value is a comma-separated list of bundle ids, for example com.apple.TextEdit,com.apple.Safari; "
            "keep any ids already listed.",
        )

    def device_info(self, serial_number: str | None) -> DeviceInfoResponse:
        if serial_number is None and self._mac_info is not None:
            return self._mac_info.model_copy()
        serial = serial_number.strip().upper() if serial_number is not None else None
        if serial is not None and not re.fullmatch(r"[A-Z0-9]{1,32}", serial):
            raise SystemBridgeError("INVALID_SERIAL", "Enter a serial number using letters and digits.")
        if serial and (inventory := load_settings().device_inventory):
            match = self._inventory_record(Path(inventory), serial)
            if match:
                return match
        try:
            raw = self._run("/usr/sbin/system_profiler", "SPHardwareDataType", "-json")
            hardware = json.loads(raw)["SPHardwareDataType"][0]
            if not isinstance(hardware, dict) or not hardware.get("machine_name"):
                raise ValueError
        except (ValueError, LookupError, TypeError, SystemBridgeError) as exc:
            raise SystemBridgeError("DEVICE_INFO_UNAVAILABLE", "Could not read this Mac's hardware information.") from exc
        if serial and serial != str(hardware.get("serial_number") or "").strip().upper():
            raise SystemBridgeError(
                "DEVICE_NOT_FOUND", "No matching local device record.",
                "Check the serial manually at https://checkcoverage.apple.com/ or add it to your device inventory.",
            )
        info = DeviceInfoResponse(
            source="this_mac", model=hardware["machine_name"], model_identifier=hardware.get("machine_model"),
            model_number=hardware.get("model_number"), chip=hardware.get("chip_type") or hardware.get("cpu_type"),
            memory=hardware.get("physical_memory"), os_version=platform.mac_ver()[0] or None,
        )

        # Keep only the public fields. Serial comparisons always use a fresh profile.
        type(self)._mac_info = info.model_copy()
        return info

    @staticmethod
    def _inventory_record(path: Path, serial: str) -> DeviceInfoResponse | None:
        match = None
        try:
            if not path.is_absolute() or not path.is_file():
                raise ValueError
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = csv.DictReader(stream, strict=True)
                if not {"serial_number", "model"}.issubset(rows.fieldnames or []):
                    raise ValueError
                for row in rows:
                    if (row["serial_number"] or "").strip().upper() != serial:
                        continue
                    if match or not (row["model"] or "").strip():
                        raise ValueError
                    fields = {
                        key: (row.get(key) or "").strip() or None
                        for key in ("model_identifier", "model_number", "chip", "memory", "os_version")
                    }
                    match = DeviceInfoResponse.model_validate({"source": "inventory", "model": row["model"].strip(), **fields})
        except (OSError, ValueError, csv.Error) as exc:
            raise SystemBridgeError("INVALID_DEVICE_INVENTORY", "Check the inventory CSV for serial_number and model columns and unique serials.") from exc
        return match

    def battery(self) -> BatteryStatus:
        raw = self._run("pmset", "-g", "batt")
        percentage_match = re.search(r"(\d+)%", raw)
        percentage = int(percentage_match.group(1)) if percentage_match else None
        charging = None
        if re.search(r"\b(discharging|not charging|charged)\b", raw, re.IGNORECASE):
            charging = False
        elif re.search(r"\b(charging|finishing charge)\b", raw, re.IGNORECASE):
            charging = True
        power_source = "AC Power" if "AC Power" in raw else ("Battery Power" if "Battery Power" in raw else None)
        return BatteryStatus(percentage=percentage, power_source=power_source, charging=charging, raw=raw)

    def frontmost_application(self) -> AppRecord:
        return self._target_application()

    def running_apps(self) -> list[AppRecord]:
        payload = self._run_apps_helper("running")
        if not isinstance(payload, list):
            raise SystemBridgeError("INVALID_APP_RESPONSE", "Could not parse application identity.", "Retry the request.")
        return [self._app_record(item) for item in payload]

    def get_clipboard(self) -> str:
        return self._run("pbpaste")

    def set_clipboard(self, text: str) -> None:
        self._run("pbcopy", input_text=text)

    def show_notification(self, title: str, body: str, subtitle: str | None = None) -> None:
        self._run_osascript(
            [
                "on run argv",
                "set notificationBody to item 1 of argv",
                "set notificationTitle to item 2 of argv",
                "set notificationSubtitle to item 3 of argv",
                'if notificationSubtitle is "" then',
                "display notification notificationBody with title notificationTitle",
                "else",
                "display notification notificationBody with title notificationTitle subtitle notificationSubtitle",
                "end if",
                "end run",
            ],
            args=[body, title, subtitle or ""],
        )

    @staticmethod
    def _trusted_app_roots() -> tuple[str, ...]:
        # System locations are on the sealed system volume (Safari lives in the App
        # cryptex); ~/Applications holds user installs. Build products, Downloads and
        # other registered bundles elsewhere on disk are never launched.
        return (
            "/Applications/",
            "/System/Applications/",
            "/System/Library/CoreServices/",
            "/System/Volumes/Preboot/Cryptexes/App/System/Applications/",
            f"{Path.home()}/Applications/",
        )

    def open_application(
        self, application: str | None = None, bundle_id: str | None = None, *, confirmed_target: LaunchTarget | None = None,
    ) -> AppRecord:
        # Recheck the same lookup after confirmation. A name and a bundle ID can
        # resolve to different installed copies of the same app.
        target = self.prepare_open_target(application=application, bundle_id=bundle_id)
        if confirmed_target is not None and target != confirmed_target:
            raise SystemBridgeError("CONFIRMATION_CHANGED", "The application changed after confirmation.", "Confirm the new application before opening it.")
        self._run("open", "-a", target.path)
        opened = self._target_application(bundle_id=target.bundle_id)
        if self._is_refused_target(opened.name, opened.bundle_id):
            raise self._refused_target_error(f"{opened.name} ({opened.bundle_id or 'no bundle id'})")
        return opened

    def list_settings_domains(self) -> list[dict[str, str]]:
        return [
            {"domain": "NSGlobalDomain", "label": "Global Preferences"},
            {"domain": "com.apple.universalaccess", "label": "Accessibility"},
            {"domain": "com.apple.dock", "label": "Dock"},
            {"domain": "com.apple.finder", "label": "Finder"},
            {"domain": "com.apple.controlcenter", "label": "Control Center"},
            {"domain": "com.apple.screencapture", "label": "Screen Capture"},
        ]

    def appearance_settings(self) -> dict[str, object]:
        global_prefs = self._settings_domain("NSGlobalDomain")
        interface_style = str(global_prefs.get("AppleInterfaceStyle", "") or "").strip()
        return {
            "mode": "dark" if interface_style.lower() == "dark" else "light",
            "accent_color": global_prefs.get("AppleAccentColor"),
            "highlight_color": global_prefs.get("AppleHighlightColor"),
            "show_all_extensions": bool(global_prefs.get("AppleShowAllExtensions", False)),
            "icon_theme": global_prefs.get("AppleIconAppearanceTheme"),
        }

    def accessibility_settings(self) -> dict[str, object]:
        prefs = self._settings_domain("com.apple.universalaccess")
        return {
            "reduce_motion": bool(prefs.get("reduceMotion", False)),
            "increase_contrast": bool(prefs.get("increaseContrast", False)),
            "reduce_transparency": bool(prefs.get("reduceTransparency", False)),
            "differentiate_without_color": bool(prefs.get("differentiateWithoutColor", False)),
            "hover_text_enabled": bool(prefs.get("hoverTextEnabled", False)),
            "hover_text_color_enabled": bool(prefs.get("hoverColorEnabled", False)),
        }

    def dock_settings(self) -> dict[str, object]:
        prefs = self._settings_domain("com.apple.dock")
        return {
            "autohide": bool(prefs.get("autohide", False)),
            "orientation": prefs.get("orientation"),
            "tile_size": prefs.get("tilesize"),
            "magnification_enabled": bool(prefs.get("magnification", False)),
            "large_size": prefs.get("largesize"),
            "minimize_effect": prefs.get("mineffect"),
            "show_recents": bool(prefs.get("show-recents", False)),
        }

    def finder_settings(self) -> dict[str, object]:
        prefs = self._settings_domain("com.apple.finder")
        global_prefs = self._settings_domain("NSGlobalDomain")
        return {
            "preferred_view_style": prefs.get("FXPreferredViewStyle"),
            "show_path_bar": bool(prefs.get("ShowPathbar", False)),
            "show_status_bar": bool(prefs.get("ShowStatusBar", False)),
            "sort_folders_first": bool(prefs.get("_FXSortFoldersFirst", False)),
            "show_all_extensions": bool(global_prefs.get("AppleShowAllExtensions", False)),
            "show_hidden_files": bool(prefs.get("AppleShowAllFiles", False)),
        }

    def settings_snapshot(self) -> dict[str, dict[str, object]]:
        readers = {
            "appearance": self.appearance_settings,
            "accessibility": self.accessibility_settings,
            "dock": self.dock_settings,
            "finder": self.finder_settings,
        }
        with ThreadPoolExecutor(max_workers=len(readers)) as pool:
            pending = {name: pool.submit(reader) for name, reader in readers.items()}
        return {name: result.result() for name, result in pending.items()}

    def set_appearance_mode(self, mode: str) -> SettingMutation:
        normalized_mode = mode.strip().lower()
        if normalized_mode not in {"light", "dark"}:
            raise SystemBridgeError("INVALID_INPUT", "Appearance mode must be 'light' or 'dark'.", "Use light or dark.")
        self._run_osascript(
            [
                "on run argv",
                'tell application "System Events"',
                "tell appearance preferences",
                f"set dark mode to {'true' if normalized_mode == 'dark' else 'false'}",
                "set currentDarkMode to dark mode",
                "end tell",
                "end tell",
                'return (currentDarkMode as string)',
                "end run",
            ]
        )
        observed_mode = str(self.appearance_settings()["mode"])
        return {"requested_value": normalized_mode, "observed_value": observed_mode, "restarted_processes": []}

    def set_show_all_extensions(self, enabled: bool) -> SettingMutation:
        self._write_defaults("NSGlobalDomain", "AppleShowAllExtensions", "-bool", "true" if enabled else "false")
        observed_value = self.appearance_settings()["show_all_extensions"]
        return {"requested_value": enabled, "observed_value": bool(observed_value), "restarted_processes": []}

    def set_show_hidden_files(self, enabled: bool) -> SettingMutation:
        self._write_defaults("com.apple.finder", "AppleShowAllFiles", "-bool", "true" if enabled else "false")
        self._restart_process("Finder")
        observed_value = self.finder_settings()["show_hidden_files"]
        return {"requested_value": enabled, "observed_value": bool(observed_value), "restarted_processes": ["Finder"]}

    def set_finder_path_bar(self, enabled: bool) -> SettingMutation:
        self._write_defaults("com.apple.finder", "ShowPathbar", "-bool", "true" if enabled else "false")
        self._restart_process("Finder")
        observed_value = self.finder_settings()["show_path_bar"]
        return {"requested_value": enabled, "observed_value": bool(observed_value), "restarted_processes": ["Finder"]}

    def set_finder_status_bar(self, enabled: bool) -> SettingMutation:
        self._write_defaults("com.apple.finder", "ShowStatusBar", "-bool", "true" if enabled else "false")
        self._restart_process("Finder")
        observed_value = self.finder_settings()["show_status_bar"]
        return {"requested_value": enabled, "observed_value": bool(observed_value), "restarted_processes": ["Finder"]}

    def set_dock_autohide(self, enabled: bool) -> SettingMutation:
        self._write_defaults("com.apple.dock", "autohide", "-bool", "true" if enabled else "false")
        self._restart_process("Dock")
        observed_value = self.dock_settings()["autohide"]
        return {"requested_value": enabled, "observed_value": bool(observed_value), "restarted_processes": ["Dock"]}

    def set_dock_show_recents(self, enabled: bool) -> SettingMutation:
        self._write_defaults("com.apple.dock", "show-recents", "-bool", "true" if enabled else "false")
        self._restart_process("Dock")
        observed_value = self.dock_settings()["show_recents"]
        return {"requested_value": enabled, "observed_value": bool(observed_value), "restarted_processes": ["Dock"]}

    def set_reduce_motion(self, enabled: bool) -> SettingMutation:
        self._write_defaults("com.apple.universalaccess", "reduceMotion", "-bool", "true" if enabled else "false")
        observed_value = self.accessibility_settings()["reduce_motion"]
        return {"requested_value": enabled, "observed_value": bool(observed_value), "restarted_processes": []}

    def set_increase_contrast(self, enabled: bool) -> SettingMutation:
        self._write_defaults("com.apple.universalaccess", "increaseContrast", "-bool", "true" if enabled else "false")
        observed_value = self.accessibility_settings()["increase_contrast"]
        return {"requested_value": enabled, "observed_value": bool(observed_value), "restarted_processes": []}

    def set_reduce_transparency(self, enabled: bool) -> SettingMutation:
        self._write_defaults("com.apple.universalaccess", "reduceTransparency", "-bool", "true" if enabled else "false")
        observed_value = self.accessibility_settings()["reduce_transparency"]
        return {"requested_value": enabled, "observed_value": bool(observed_value), "restarted_processes": []}

    def gui_list_menu_bar_items(self, application: str | None = None, bundle_id: str | None = None) -> tuple[AppRecord, list[str]]:
        target_app = self._gui_input_target(application=application, bundle_id=bundle_id)
        raw = self._run_osascript(
            [
                "on run argv",
                "set appName to item 1 of argv",
                "set targetBundle to item 2 of argv",
                *self._FRONTMOST_GUARD,
                'tell application "System Events"',
                "tell process appName",
                "set itemNames to name of every menu bar item of menu bar 1",
                "end tell",
                "end tell",
                'set AppleScript\'s text item delimiters to linefeed',
                "return itemNames as text",
                "end run",
            ],
            args=[target_app.name, target_app.bundle_id or ""],
            activation_target=target_app.name,
        )
        return target_app, [item.strip() for item in raw.splitlines() if item.strip()]

    def gui_click_menu_path(self, menu_path: list[str], application: str | None = None, bundle_id: str | None = None) -> AppRecord:
        self.validate_gui_menu_path(menu_path)
        target_app = self._gui_input_target(application=application, bundle_id=bundle_id)
        self._run_osascript(
            [
                "on run argv",
                "set appName to item 1 of argv",
                "set targetBundle to last item of argv",
                "set pathCount to (count of argv) - 1",
                *self._FRONTMOST_GUARD,
                'tell application "System Events"',
                "tell process appName",
                "set currentMenu to menu 1 of menu bar item (item 2 of argv) of menu bar 1",
                "if pathCount is 3 then",
                "click menu item (item 3 of argv) of currentMenu",
                "else",
                "repeat with idx from 3 to (pathCount - 1)",
                "set currentItem to menu item (item idx of argv) of currentMenu",
                "set currentMenu to menu 1 of currentItem",
                "end repeat",
                "click menu item (item pathCount of argv) of currentMenu",
                "end if",
                "end tell",
                "end tell",
                'return "ok"',
                "end run",
            ],
            args=[target_app.name, *menu_path, target_app.bundle_id or ""],
            activation_target=target_app.name,
        )
        return target_app

    def gui_press_keys(self, key: str, modifiers: list[str] | None = None, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
        key_value, _normalized_modifiers, modifier_clause = self.validate_gui_press_keys(key, modifiers)
        target_app = self._gui_input_target(application=application, bundle_id=bundle_id)
        normalized_key = key_value.lower()
        key_command = f'keystroke keyText{modifier_clause}'
        if normalized_key in self._SPECIAL_KEY_CODES:
            key_command = f'key code {self._SPECIAL_KEY_CODES[normalized_key]}{modifier_clause}'
        self._run_osascript(
            [
                "on run argv",
                "set keyText to item 2 of argv",
                "set targetBundle to item 3 of argv",
                *self._FRONTMOST_GUARD,
                'tell application "System Events"',
                key_command,
                "end tell",
                'return "ok"',
                "end run",
            ],
            args=[target_app.name, key_value, target_app.bundle_id or ""],
            activation_target=target_app.name,
        )
        return target_app

    def gui_type_text(self, text: str, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
        target_app = self._gui_input_target(application=application, bundle_id=bundle_id)
        self._run_osascript(
            [
                "on run argv",
                "set typedText to item 2 of argv",
                "set targetBundle to item 3 of argv",
                *self._FRONTMOST_GUARD,
                'tell application "System Events"',
                "keystroke typedText",
                "end tell",
                'return "ok"',
                "end run",
            ],
            args=[target_app.name, text, target_app.bundle_id or ""],
            activation_target=target_app.name,
        )
        return target_app

    def gui_click_button(
        self,
        label: str | None = None,
        description: str | None = None,
        index: int = 1,
        application: str | None = None,
        bundle_id: str | None = None,
    ) -> AppRecord:
        self.validate_gui_click_button(label=label, description=description, index=index)
        target_app = self._gui_input_target(application=application, bundle_id=bundle_id)
        self._run_osascript(
            [
                "on run argv",
                "set appName to item 1 of argv",
                "set buttonName to item 2 of argv",
                "set buttonDescription to item 3 of argv",
                "set buttonIndex to (item 4 of argv) as integer",
                "set targetBundle to item 5 of argv",
                *self._FRONTMOST_GUARD,
                'tell application "System Events"',
                "tell process appName",
                "tell front window",
                "if buttonName is not \"\" then",
                "set matchingButtons to every button whose name is buttonName",
                "else",
                "set matchingButtons to every button whose description is buttonDescription",
                "end if",
                "if (count of matchingButtons) < buttonIndex then error \"BUTTON_NOT_FOUND\"",
                "click item buttonIndex of matchingButtons",
                "end tell",
                "end tell",
                "end tell",
                'return "ok"',
                "end run",
            ],
            args=[target_app.name, label or "", description or "", str(index), target_app.bundle_id or ""],
            activation_target=target_app.name,
        )
        return target_app

    def gui_choose_popup_value(
        self,
        label: str | None,
        value: str,
        description: str | None = None,
        application: str | None = None,
        bundle_id: str | None = None,
    ) -> AppRecord:
        self.validate_gui_choose_popup(label=label, description=description)
        target_app = self._gui_input_target(application=application, bundle_id=bundle_id)
        self._run_osascript(
            [
                "on run argv",
                "set appName to item 1 of argv",
                "set popupLabel to item 2 of argv",
                "set popupValue to item 3 of argv",
                "set popupDescription to item 4 of argv",
                "set targetBundle to item 5 of argv",
                *self._FRONTMOST_GUARD,
                'tell application "System Events"',
                "tell process appName",
                "tell front window",
                "if popupLabel is not \"\" then",
                "set targetPopup to first pop up button whose name is popupLabel",
                "else",
                "set targetPopup to first pop up button whose description is popupDescription",
                "end if",
                "click targetPopup",
                "delay 0.1",
                "click menu item popupValue of menu 1 of targetPopup",
                "end tell",
                "end tell",
                "end tell",
                'return "ok"',
                "end run",
            ],
            args=[target_app.name, label or "", value, description or "", target_app.bundle_id or ""],
            activation_target=target_app.name,
        )
        return target_app

    def focus_status(self) -> dict[str, object]:
        observed_at = datetime.now().astimezone().isoformat()
        return {
            "focus_supported": False,
            "focus_active": None,
            "focus_name": None,
            "observed_at": observed_at,
            "source": "unsupported_local_install",
            "confidence": 0.0,
            "notes": [
                "No reliable unsigned local API was found for the active Focus mode on this setup.",
                "The com.apple.controlcenter and com.apple.ncprefs preference domains do not report it.",
                "Notification Center history is also not exposed through this MCP.",
            ],
        }

    def context_snapshot(self) -> dict[str, object]:
        notification_notes = [
            "Notification Center history is not exposed through a reliable unsigned local API on this setup.",
        ]
        battery_payload = None
        frontmost_application = None
        frontmost_app = None
        running_apps_count = None

        with ThreadPoolExecutor(max_workers=4) as pool:
            battery = pool.submit(self.battery)
            frontmost = pool.submit(self.frontmost_application)
            running = pool.submit(self.running_apps)
            focus = pool.submit(self.focus_status)

        try:
            battery_payload = battery.result().model_dump()
        except SystemBridgeError as exc:
            notification_notes.append(f"Battery status unavailable: {exc.error_code}.")

        try:
            frontmost_application = frontmost.result()
            frontmost_app = frontmost_application.name
        except SystemBridgeError as exc:
            notification_notes.append(f"Frontmost application unavailable: {exc.error_code}.")

        try:
            running_apps_count = len(running.result())
        except SystemBridgeError as exc:
            notification_notes.append(f"Running application count unavailable: {exc.error_code}.")

        return {
            "observed_at": datetime.now().astimezone().isoformat(),
            "battery": battery_payload,
            "frontmost_app": frontmost_app,
            "frontmost_application": None if frontmost_application is None else frontmost_application.model_dump(),
            "running_apps_count": running_apps_count,
            "focus": focus.result(),
            "notification_history_supported": False,
            "notification_history_notes": notification_notes,
        }

    def _settings_domain(self, domain: str) -> dict[str, object]:
        """One of macOS's own domains, for the settings readers. They pick known switches, so nothing needs redaction."""
        return copy_domain(domain) or self.read_preference_domain(domain)

    def read_preference_domain(self, domain: str, current_host: bool = False) -> dict[str, object]:
        return self.export_preference_domain(domain, current_host=current_host)[0]

    def export_preference_domain(self, domain: str, current_host: bool = False) -> tuple[dict[str, object], int]:
        """Return the domain's values and how many of them were redacted."""
        normalized_domain = domain.strip()
        if normalized_domain in {"-g", "-globalDomain"}:
            normalized_domain = "NSGlobalDomain"
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", normalized_domain):
            raise SystemBridgeError("INVALID_INPUT", "Use a named preference domain, not a file path or command option.", "For example: com.apple.finder or NSGlobalDomain.")
        command = ["defaults"]
        if current_host:
            command.append("-currentHost")
        command.extend(["export", normalized_domain, "-"])
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                check=True,
                text=False,
                timeout=5,
            )
        except FileNotFoundError as exc:
            raise SystemBridgeError("COMMAND_NOT_FOUND", "Missing defaults command.", "Run this server on macOS.") from exc
        except OSError as exc:
            raise SystemBridgeError("COMMAND_FAILED", f"Could not run defaults: {exc}", "Run this server on macOS.") from exc
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr.decode(errors="replace").strip() if exc.stderr else ""
            stdout = exc.stdout.decode(errors="replace").strip() if exc.stdout else ""
            raise SystemBridgeError(
                "PREFERENCE_DOMAIN_NOT_FOUND",
                stderr or stdout or f"Could not read preference domain '{normalized_domain}'.",
                "Check the domain name and retry.",
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise SystemBridgeError("COMMAND_TIMEOUT", f"Timed out while reading '{normalized_domain}'.", "Retry the request.") from exc

        try:
            payload = plistlib.loads(result.stdout)
        except Exception as exc:
            raise SystemBridgeError(
                "INVALID_PREFERENCE_OUTPUT",
                f"Could not decode defaults export for '{normalized_domain}'.",
                "Retry the request or inspect the domain manually.",
            ) from exc
        if not isinstance(payload, dict):
            raise SystemBridgeError(
                "INVALID_PREFERENCE_OUTPUT",
                f"Preference domain '{normalized_domain}' did not export as a dictionary.",
                "Retry the request or inspect the domain manually.",
            )
        redacted: list[str] = []

        def json_safe(value: object, key: str = "") -> object:
            # A switch or a date under such a key is a setting, not the secret itself.
            if not isinstance(value, bool | datetime) and _SECRET_KEY.search(re.sub(r"[\W_]", "", key).lower()):
                redacted.append(key)
                return "[redacted: the key name looks like a secret]"
            if isinstance(value, dict):
                return {str(name): json_safe(item, str(name)) for name, item in value.items()}
            if isinstance(value, list):
                return [json_safe(item) for item in value]
            if isinstance(value, bytes):
                redacted.append(key)
                return f"[redacted: {len(value)} bytes of binary data]"
            if isinstance(value, datetime):
                return value.isoformat()
            return value

        return {str(key): json_safe(item, str(key)) for key, item in payload.items()}, len(redacted)


def build_bridge() -> SystemBridge:
    return SystemBridge()
