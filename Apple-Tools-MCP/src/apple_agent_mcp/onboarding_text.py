"""Every sentence that `apple-tools-mcp setup` and `apple-tools-mcp doctor` print."""

# What each app's mode allows. SECURITY.md has the same table.
_CALENDAR = "Create, change and delete events."
_NOTES = "Create, change, move and delete notes and folders."
_SHORTCUTS = "Run any shortcut, whatever it does."
_MESSAGES = "Send messages, replies and files, and mark conversations as read."
MODE_ALLOWS = {
    "Mail": {
        "safe_readonly": "Read and search.",
        "safe_manage": "Save drafts and attachments, and mark, move, archive and delete mail. It cannot send.",
        "full_access": "Send, reply, forward, move and delete mail.",
    },
    "Messages": {"safe_readonly": "Read history. It cannot send.", "safe_manage": _MESSAGES, "full_access": _MESSAGES},
    "Calendar": {"safe_readonly": "Read events.", "safe_manage": _CALENDAR, "full_access": _CALENDAR},
    "Reminders": {
        "safe_readonly": "Read reminders.",
        "safe_manage": "Create, change and complete reminders. It cannot delete them.",
        "full_access": "Create, change, complete and delete reminders and lists.",
    },
    "Contacts": {
        "safe_readonly": "Read and search.",
        "safe_manage": "Create and change contacts. It cannot delete them.",
        "full_access": "Create, change and delete contacts.",
    },
    "Notes": {"safe_readonly": "Read and search.", "safe_manage": _NOTES, "full_access": _NOTES},
    "Shortcuts": {"safe_readonly": "List and view shortcuts. It cannot run them.", "safe_manage": _SHORTCUTS, "full_access": _SHORTCUTS},
    "Files": {
        "safe_readonly": "List, search and read files in your allowed folders.",
        "safe_manage": "Create folders, move, rename and tag files, and open ordinary ones. It cannot delete them.",
        "full_access": "Create, move, tag, open, change and delete files, and open apps, scripts, disk images, profiles and link files.",
    },
    "System": {
        "safe_readonly": "Read battery, settings, running apps and the clipboard.",
        "safe_manage": "Set the clipboard, show notifications and change some settings.",
        "full_access": "Change some settings. Open and control only apps you list in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS, after asking you.",
    },
}

# setup: questions
USAGE_SETUP = "Connect Apple Tools to your AI app and ask macOS for the permissions it needs."
NEEDS_ANSWERS = (
    "Setup needs a terminal to ask its questions. To run it without one, pass --client, --access and --yes.\n"
    "To only see what would change, pass --client, --access and --dry-run."
)
ASK_CLIENT = "Which AI app do you want to connect?"
ASK_ACCESS = "How much may the assistant do?"
CLIENT_JSON = "Another app (print the JSON to paste)"
LEVELS = {
    "read": "Read only. It changes nothing in your apps.",
    "drafts": "Drafts and edits. It cannot send mail or messages or run shortcuts. It can still delete mail, events and notes.",
    "full": "Full. It can send, change and delete, and run any shortcut.",
}
ASK_NUMBER = "Type a number: "
ASK_CONFIRM = "Ask you in the AI app before it sends or deletes mail, and before it sends a message?"
CONFIRM_LIMITS = (
    "This covers Mail and Messages only. If your AI app cannot show the question, the action is refused.\n"
    "Claude Desktop has been reported not to show it."
)
STOPPED = "\nStopped. Run `apple-tools-mcp setup` again to continue."

# setup: checks and config
CHECKING = "Checking this Mac"
FIX_FIRST = "Fix the lines above, then run setup again."
ACCESS_TABLE = "What the assistant may do with these settings"
READING_NOTE = (
    "Every level can read. What it reads goes to your AI app, which may send it to its provider.\n"
    "Every level can also open Apple Maps and the Shortcuts app, and save Apple Tools' own preferences."
)
EXISTING_KEEPS = "Apple Tools is already set up in {client}. These settings are stricter than the level you chose:"
ASK_LOOSEN = "Allow more than before for these apps?"
KEPT_STRICT = "Kept the stricter settings."
NOTHING_TO_CHANGE = "{client} already has these settings."
WILL_RUN = "Setup will run this command:"
WILL_WRITE = "Setup will add this to {path}:"
WILL_EDIT = "Setup will change these settings of Apple Tools in {client}. Everything else stays the same:"
WILL_REPLACE = "To do that, setup removes the entry with `claude mcp remove` and adds it again with `claude mcp add`."
PASTE_THIS = "Paste this into your AI app's MCP config:"
QUIT_FIRST = "Quit {client} before you continue, so it does not overwrite the file."
ASK_SAVE = "Make this change?"
NOT_SAVED = "Nothing was changed in {client}."
SAVED = "Saved."
BACKUP = "Your old file is at {path}."
BY_HAND = "To do it yourself, use this:"
BY_HAND_REPLACES = "If Apple Tools is already set up there, this replaces its settings, limits included. Copy those over first."
BY_HAND_EDIT = "To do it yourself, keep the Apple Tools entry in {path} and change only these settings in its env:"
PROJECT_ENTRIES = "Claude Code also has Apple Tools set up for single projects. In these folders those settings win, and setup does not change them:"
PROJECT_ENTRY = "  {folder}\n    To remove it, run this there: claude mcp remove --scope local {name}"
CONFIG_UNREADABLE = "The config file could not be read. Nothing was changed."
CONFIG_UNPARSABLE = "The config file is not in a form setup understands. Nothing was changed."
CONFIG_CHANGED = "The config file changed while setup was running. Nothing was changed. Run setup again."
CONFIG_SYMLINK = "The config file or its folder is a symbolic link. Setup does not write through links. Nothing was changed."
CONFIG_NOT_WRITTEN = "The config file could not be written. Nothing was changed."
CLI_MISSING = "The `{program}` command was not found. Install it, or open a new terminal window, then run setup again."
CLI_FAILED = "The `{program}` command failed, so the settings may not be saved. Check with `{program} mcp list`."
EXTENSION_INSTALLED = (
    "Claude Desktop already has the Apple Tools extension. Adding it again would give you every tool twice.\n"
    "Change its access in Claude Desktop under Settings > Extensions > Apple Tools > Configure."
)
ENTRY_IS_HTTP = "Apple Tools is connected over HTTP here. Set its access where you start the server."
ENTRY_HAS_EXTRAS = "This entry has settings of its own that setup could lose. Change it by hand."

# setup: dry run
DRY_RUN = "Dry run. Nothing was changed."
DRY_HELPERS = "Setup would then build these helpers: {apps}."
DRY_PERMISSIONS = "Setup would then ask about these permissions, one at a time: {apps}."

# setup: helpers and permissions
BUILDING = "Building the helpers that talk to Apple's apps. This takes a few seconds each."
BUILD_FAILED = "failed ({code}). {fix}"
UPDATE_TOOLS = "Update the Command Line Tools in System Settings > General > Software Update, then run setup again."
PERMISSIONS = "Permissions. macOS will ask you, one app at a time. You can skip any of them."
NO_TERMINAL_PERMISSIONS = "Permissions were skipped, because a person has to answer them. Run setup in a terminal, or answer when your AI app first uses each app."
WHY = {
    "Calendar": "Calendar: lets the assistant read your events.",
    "Reminders": "Reminders: lets the assistant read your reminders.",
    "Contacts": "Contacts: lets the assistant look people up by name.",
    "Mail": "Mail: opens Mail and lets {host} control it, which is how mail is read.",
    "Notes": "Notes: opens Notes and lets {host} control it, which is how notes are read.",
    "Messages": "Messages: opens Messages and lets {host} control it, which is how messages are sent.",
}
ASK_PERMISSION = "Ask macOS now?"
STATES = {
    "allowed": "allowed",
    "limited": "can add events but not read them",
    "denied": "not allowed",
    "not_asked": "not asked yet",
    "not_built": "helper not built yet",
    "not_running": "not known, because the app is not open",
    "no_history": "no Messages history on this Mac",
    "unknown": "not known",
}
TURN_ON_DATA = "Open System Settings > Privacy & Security > {pane} and turn on 'Apple {app} MCP Helper' or {host}."
TURN_ON_AUTOMATION = "Open System Settings > Privacy & Security > Automation > {host} and turn on {app}."
HELD_BY_HELPER = "The helper holds this permission, so it also works in your other AI apps on this Mac."
HELD_BY_HOST = "{host} holds this permission. Another AI app will ask you once more."
HISTORY = (
    "Message history needs Full Disk Access. macOS never asks for it, so you have to turn it on.\n"
    "It lets {host} and everything run from it read all your files, so skip it if you don't need message history.\n"
    "Open System Settings > Privacy & Security > Full Disk Access, turn on {host}, then quit and reopen it."
)
ASK_OPEN_SETTINGS = "Open that page of System Settings now?"
SAME_TERMINAL = "Mail, Notes and Messages permissions belong to {host}. Start {client} from {host}, or macOS will ask again for the other app."
OTHER_HOST = (
    "Mail, Notes and Messages permissions cannot be given from here. macOS will ask when {client} first uses each app. Choose Allow.\n"
    "Message history needs Full Disk Access, which macOS never asks for. You have to add it in System Settings > Privacy & Security."
)
DESKTOP_HOST = (
    "Recent versions of Claude Desktop start servers as separate programs, so macOS may show the name `uv` instead of Claude.\n"
    "For message history, add this file under Full Disk Access: {uv}\n"
    "That also gives other tools started through uv from such apps access to all your files. Skip it if you don't need message history."
)

# setup: the end
READ_WORKED = "It works. {app} answered with {count} {items}."
ITEMS = {"Calendar": "events for today", "Reminders": "lists", "Contacts": "contacts"}
NO_READ = "Nothing was read as a test, because Calendar, Reminders and Contacts are not allowed yet."
NEXT = "Restart {client}, then type this:"
FIRST_PROMPTS = {
    "Calendar": "Use Apple Tools to tell me what is on my calendar today.",
    "Reminders": "Use Apple Tools to show my open reminders.",
    "Contacts": "Use Apple Tools to find a contact. Ask me for the name.",
    None: "Use Apple Tools to tell me about this Mac.",
}

# doctor
USAGE_DOCTOR = "Check this Mac, the permissions and the settings. It changes nothing and is safe to paste into a public issue."
UNKNOWN_HOST = "the app you ran this from"
APPLIES_TO = "Permission results apply to {host}, the app this was run from. Another AI app can have different ones."
NOT_CHECKED_TITLE = "Not checked, because it cannot be known from here"
NOT_CHECKED = [
    "Access to Desktop, Documents, Downloads and iCloud Drive. Checking would make macOS ask.",
    "Mail, Notes and Messages permission while those apps are closed. Open the app and run this again.",
    "Permissions of AI apps other than the one named above.",
    "Access settings of a Claude Desktop extension. See Settings > Extensions in Claude Desktop.",
    "Whether a newer version exists. This makes no network calls.",
]
USABLE = "Apple Tools is usable."
NOT_USABLE = "Something needs fixing."
MACOS_OK = "macOS {version}"
MACOS_OLD = ("macOS {version} is older than 14, so some helpers may not build.", "Update macOS.")
MACOS_NONE = ("This is not a Mac.", "Run Apple Tools on a Mac.")
PYTHON_OK = "Python {version}"
UV_OK = "uv {version}"
UV_MISSING = (
    "uv was not found.",
    "Run: curl -LsSf https://astral.sh/uv/install.sh | sh  Then open a new terminal window.",
)
TOOLS_OK = "Xcode Command Line Tools are installed."
TOOLS_MISSING = ("Xcode Command Line Tools are missing.", "Run: xcode-select --install")
VERSIONS_OK = "Apple Tools {version}, and all its parts match."
VERSIONS_SOURCE = ("Apple Tools runs from a source folder, so its version is not known.", "Run: uv sync --all-packages")
VERSIONS_MISSING = ("These parts are not installed: {names}.", "Run: uvx --refresh apple-tools-mcp doctor")
VERSIONS_DIFFER = ("Apple Tools is {version}, but these parts are not: {names}.", "Run: uvx --refresh apple-tools-mcp doctor")
HELPERS_OK = "All helpers are built."
HELPERS_MISSING = ("Helpers not built yet: {apps}. They build on first use.", "Run: uvx apple-tools-mcp setup")
ACCESS = "{app}: {state}."
ACCESS_BY_HOST = "{app}: allowed through {host}."
ACCESS_BY_HELPER = "{app}: allowed for its helper, which works in every AI app."
ASK_ON_USE = "Use {app} from your AI app and choose Allow, or run: uvx apple-tools-mcp setup"
BUILD_FIRST = "Run: uvx apple-tools-mcp setup"
OPEN_APP = "Open {app}, then run this again."
CONTROL = "Control of {app} by {host}: {state}."
MESSAGE_HISTORY = "Message history for {host}: {state}."
MESSAGE_HISTORY_FIX = "Only needed to read messages. Open System Settings > Privacy & Security > Full Disk Access, turn on {host}, then reopen it."
NO_CLIENT = ("Apple Tools is not set up in Claude Code, Codex, Claude Desktop or Cursor.", "Run: uvx apple-tools-mcp setup")
CLIENT_OK = "{client}: set up."
CLIENT_HTTP = "{client}: set up over HTTP. Its access is set where you start the server."
CLIENT_BROKEN = ("{client}: its config file could not be read.", "Check the file for mistakes. Look for a missing comma or quote.")
CLIENT_PROJECT = (
    "Claude Code: also set up for single projects ({count}). There, the project's own settings win.",
    "To remove one, run this in the project's folder: claude mcp remove --scope local apple-tools",
)
ONE_PROJECT = "Claude Code in one project"
CLIENT_EXTENSION = "Claude Desktop: set up as an extension."
CLIENT_TWICE = ("Claude Desktop: set up twice, as an extension and in its config file.", "Remove one of them.")
MODES = "{client} access: {modes}."
MODES_INVALID = ("{client}: the access setting is not a known value for {apps}, so it runs read only.", "Run: uvx apple-tools-mcp setup")
CONFIRMS = "{client} asks first: {confirms}."
TOOL_LIST = "{client} lists these tools: {tools}."
TOOL_LIST_INVALID = (
    "{client}: the tool list setting is not known, so every tool is listed.",
    "Set APPLE_AGENT_MCP_TOOL_LIST to search or to app names such as calendar,mail, or remove it.",
)
HTTP_OFF = "{source}: HTTP is off."
HTTP_OK = "{source}: HTTP is on, only for this Mac, with a token."
HTTP_BROKEN = ("{source}: the HTTP settings stop the server from starting ({names}).", "Correct or remove those settings. See `Require a token over HTTP` in the README.")
THIS_SHELL = "This terminal"
