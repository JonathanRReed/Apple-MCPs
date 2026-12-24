from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import time
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

from apple_contacts_mcp.config import load_settings
from apple_contacts_mcp.models import ContactDetail, ContactMethod, ContactSummary, CreateContactResponse, DeleteContactResponse, DuplicateCandidateGroup, DuplicateEvidence, ResolvedRecipientResponse
from apple_mcp_common.apple_events import classify_apple_event_error
from apple_mcp_common.native import HelperBundle, NativeHelperError, ensure_helper_bundle, helper_bundle_executable
from apple_mcp_common.phone_matching import MIN_PHONE_DIGITS, is_email, normalize_email, normalize_phone, phone_parts, same_email, same_phone

METHOD_FIELD_SEPARATOR = "\x1f"
METHOD_RECORD_SEPARATOR = "\x1e"
NO_CHANGE_SENTINEL = "__NOCHANGE__"
SCRIPT_TIMEOUT_SECONDS = 30
LOOKUP_HANDLES_TIMEOUT_SECONDS = 5
MAX_SCRIPT_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_CONTACTS_PER_REQUEST = 1000
NATIVE_SCAN_PAGE = 10_000
MAX_DIRECTORY_CONTACTS = 100_000
MAX_LISTED_CANDIDATES = 5
# Shared name words alone stay below the 0.9 that recommends a merge.
MAX_NAME_WORD_CONFIDENCE = 0.85

# macOS only shows a Contacts prompt for an app whose Info.plist explains the access,
# and remembers the answer by bundle identifier and signature.
CONTACTS_HELPER_BUNDLE = HelperBundle(
    executable="apple-contacts-bridge",
    display_name="Apple Contacts MCP Helper",
    bundle_identifier="io.github.jonathanrreed.apple-mcps.contacts-bridge",
    usage_descriptions={
        "NSContactsUsageDescription": "Apple Contacts MCP reads and manages contacts when your AI assistant asks it to.",
    },
)

OSASCRIPT = "/usr/bin/osascript"
# Contacts.framework withholds notes without an Apple-granted entitlement, so on the
# native backend notes alone go through Contacts.app. Values travel as argv, never inside the script text.
READ_NOTE_SCRIPT = """on run argv
tell application "Contacts"
set theNote to note of person id (item 1 of argv)
end tell
if theNote is missing value then return ""
return theNote
end run"""
WRITE_NOTE_SCRIPT = """on run argv
tell application "Contacts"
set note of person id (item 1 of argv) to (item 2 of argv)
save
end tell
end run"""
NOTE_SUGGESTION = "Allow this app to control Contacts in System Settings > Privacy & Security > Automation."


class ContactsBridgeError(Exception):
    def __init__(self, error_code: str, message: str, suggestion: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.suggestion = suggestion


def describe_candidates(query: str, contacts: list[ContactSummary]) -> str:
    """Say who matched, with enough to tell them apart. A phone or email shows only if the query named it or nothing else differs."""

    def details(contact: ContactSummary) -> list[str]:
        phones = [parts[0][-4:] for phone in contact.phones if (parts := phone_parts(phone.value))]
        return [*(f"phone ending {ending}" for ending in phones), *(email.value for email in contact.emails)]

    listed = []
    for contact in contacts[:MAX_LISTED_CANDIDATES]:
        detail = next((method.value for method in [*contact.phones, *contact.emails] if same_phone(query, method.value) or same_email(query, method.value)), None)
        twins = [other for other in contacts if other is not contact and (other.name, other.organization) == (contact.name, contact.organization)]
        if detail is None and twins:
            shared = {item for other in twins for item in details(other)}
            detail = next((item for item in details(contact) if item not in shared), None)
        label = ", ".join(filter(None, (contact.name or "Unnamed contact", contact.organization if contact.organization != contact.name else "")))
        listed.append(f"{label} (contact_id: {contact.contact_id}{f', {detail}' if detail else ''})")
    extra = len(contacts) - len(listed)
    return f"Multiple contacts matched '{query}': {'; '.join(listed)}{f'; and {extra} more' if extra else ''}."


def _name_key(value: str) -> str:
    # Accents are dropped from Latin letters only; in other scripts marks change the letter.
    folded = re.sub(r"([a-z])[\u0300-\u036f]+", r"\1", unicodedata.normalize("NFKD", value.casefold()))
    kept = "".join(
        char
        for char in unicodedata.normalize("NFC", folded)
        if char.isalnum() or char.isspace() or char in "()" or (unicodedata.category(char) in {"Mn", "Mc"} and not "\ufe00" <= char <= "\ufe0f")
    )
    return " ".join(kept.split()) if any(char.isalnum() for char in kept) else ""


def _name_words(*values: str) -> set[str]:
    return {word for value in values for word in _name_key(re.sub(r"[,()]", " ", value)).split()}


def refuse_partial_name(query: str, contact: ContactSummary) -> None:
    """Raise unless the query uses whole words of the contact's name, or is its organization.

    Contacts searches match inside words, so "Ann" finds Joanna. With nobody
    else to choose from, a message meant for Ann would go to Joanna.
    """
    names = _name_words(contact.name, contact.first_name, contact.last_name, re.sub(r"[-'’./]", " ", contact.name))
    words = _name_words(query)
    organization = _name_words(contact.organization)
    if (words & names and words <= names | organization) or (words and words == organization):
        return
    if query.strip().casefold() == contact.name.strip().casefold():
        return
    raise ContactsBridgeError(
        "AMBIGUOUS_CONTACT",
        f"No contact is called '{query.strip()}'. The closest match is {contact.name or 'an unnamed contact'} (contact_id: {contact.contact_id}).",
        "If that is the right person, retry with their full name. If the request does not make that clear, ask the user.",
    )


class AppleContactsBridge:
    def __init__(self, scripts_dir: Path, *, helper_source: Path | None = None, helper_build_dir: Path | None = None, notes_via_contacts_app: bool = False) -> None:
        # Opt-in (APPLE_CONTACTS_MCP_NOTES): notes go through Contacts.app, which needs Automation permission.
        self.notes_via_contacts_app = notes_via_contacts_app and helper_source is not None
        self.scripts_dir = scripts_dir
        self.helper_source = helper_source
        self.helper_build_dir = helper_build_dir
        self.permission_client: str | None = None

    def permission_diagnostic(self) -> tuple[bool, ContactsBridgeError | None]:
        if self.helper_source is None:
            return False, ContactsBridgeError(
                "AUTHORIZATION_UNKNOWN", "Contacts automation authorization has not been checked.",
                "Use an explicit Contacts operation to check authorization.",
            )
        try:
            payload = self._run_script("permission_check.applescript")
            self.permission_client = str(payload["tcc_client"]) if payload.get("tcc_client") else None
            if payload.get("status") not in {"authorized", "denied", "unknown"} or not isinstance(payload.get("accessible"), bool):
                raise ContactsBridgeError("INVALID_SCRIPT_OUTPUT", "Contacts permission check returned an invalid status.")
            if payload["status"] == "authorized" and payload["accessible"] is True:
                return True, None
            client = payload.get("tcc_client")
            suggestion = payload.get("suggestion")
            if payload.get("status") == "denied":
                return False, ContactsBridgeError(
                    "PERMISSION_DENIED", f"macOS denied Contacts access to '{client}'." if client else "macOS denied Contacts access.",
                    str(suggestion) if suggestion else "Allow Contacts access in System Settings > Privacy & Security > Contacts.",
                )
            return False, ContactsBridgeError(
                "AUTHORIZATION_UNKNOWN", "Contacts authorization has not been granted.",
                str(suggestion) if suggestion else "Use an explicit Contacts operation to request access.",
            )
        except ContactsBridgeError as exc:
            return False, exc

    def helper_built(self) -> bool:
        """Whether the native helper for this source is already compiled, without building it."""
        if self.helper_source is None or self.helper_build_dir is None:
            return False
        try:
            return helper_bundle_executable(self.helper_source, self.helper_build_dir, CONTACTS_HELPER_BUNDLE).is_file()
        except OSError:
            return False

    def list_contacts(self, limit: int = MAX_CONTACTS_PER_REQUEST, offset: int = 0) -> list[ContactSummary]:
        bounded_limit = max(1, min(limit, MAX_CONTACTS_PER_REQUEST))
        payload = self._run_script("list_contacts.applescript", str(bounded_limit), str(max(0, offset)))
        return [self._normalize_summary(item) for item in payload.get("items", []) if isinstance(item, dict)]

    def _run_note_script(self, script: str, contact_id: str, *args: str) -> str:
        if not contact_id:
            raise ContactsBridgeError("CONTACT_NOTE_UNAVAILABLE", "Contacts did not return an ID for this contact.")
        try:
            automation = AppleContactsBridge(self.scripts_dir)
            result = automation._run_command([OSASCRIPT, "-e", script, "--", contact_id, *args], SCRIPT_TIMEOUT_SECONDS)
        except ContactsBridgeError as exc:
            raise ContactsBridgeError("CONTACT_NOTE_UNAVAILABLE", exc.message, exc.suggestion) from exc
        if result.returncode:
            error_text = result.stderr.strip()
            failure = classify_apple_event_error(error_text, "Contacts")
            raise ContactsBridgeError("CONTACT_NOTE_UNAVAILABLE", error_text[:500] or "Contacts.app refused the request.", failure.suggestion if failure else NOTE_SUGGESTION)
        return result.stdout.removesuffix("\n")

    def get_contact(self, contact_id: str, *, include_note: bool = True) -> ContactDetail:
        payload = self._run_script("get_contact.applescript", contact_id)
        if not payload.get("found", True):
            raise ContactsBridgeError(
                "CONTACT_NOT_FOUND",
                f"No contact matched '{contact_id}'.",
                "Search contacts first to discover a valid contact id.",
            )
        raw_contact = payload.get("contact")
        if not isinstance(raw_contact, dict):
            raise ContactsBridgeError(
                "INVALID_SCRIPT_OUTPUT",
                "The get_contact AppleScript did not return a contact object.",
                "Inspect the AppleScript output and try again.",
            )
        detail = self._normalize_detail(raw_contact)
        if include_note and self.notes_via_contacts_app:
            try:
                detail.note = self._run_note_script(READ_NOTE_SCRIPT, detail.contact_id)
            except ContactsBridgeError as exc:
                # Say so: an unread note must not look like an empty one.
                detail.note_error = exc.message
        return detail

    def search_contacts(self, query: str, limit: int = 25) -> list[ContactSummary]:
        query_text = query.strip().lower()
        if not query_text:
            raise ContactsBridgeError("INVALID_INPUT", "query must not be empty", "Provide a non-empty name, phone number, or email address.")
        bounded_limit = max(1, min(limit, 100))
        phone_parts = self._phone_query_parts(query_text)
        direct_matches = [] if phone_parts and phone_parts[1] is not None else self._search_contacts_by_name(query, bounded_limit)
        if direct_matches:
            return direct_matches
        normalized_query = self._normalize_lookup_value(query)
        is_phone_query = phone_parts is not None
        if "@" not in query_text and not is_phone_query:
            # The name search needs the query as one piece, so "Raman, Priya" and "Zoe" for "Zoë" miss.
            # Reading every contact through AppleScript is too slow for this (issue #32).
            words = _name_words(query)
            if not words or self.helper_source is None:
                return []
            named = [contact for contact in self._iter_all_contacts() if words <= _name_words(contact.name, contact.organization)]
            return named[:bounded_limit]
        exact_matches: list[ContactSummary] = []
        partial_matches: list[ContactSummary] = []
        for contact in self._iter_all_contacts():
            if self._is_exact_match(contact, query_text, normalized_query):
                exact_matches.append(contact)
                continue
            if self._is_partial_match(contact, query_text, normalized_query):
                partial_matches.append(contact)
        ordered = self._dedupe_contacts([*exact_matches, *partial_matches])
        return ordered[:bounded_limit]

    def resolve_message_recipient(self, query: str, channel: str = "phone") -> ResolvedRecipientResponse:
        if channel not in {"phone", "email", "any"}:
            raise ContactsBridgeError("INVALID_INPUT", f"Unsupported channel '{channel}'.", "Use 'phone', 'email', or 'any'.")
        matches = self._exact_method_matches(query)
        by_name = matches is None
        if matches is None:
            matches = self.search_contacts(query, limit=10)
        elif not matches and self._is_short_code(query) and self.search_contacts(query, limit=1):
            raise ContactsBridgeError(
                "AMBIGUOUS_PHONE_NUMBER",
                f"'{query.strip()}' has fewer than {MIN_PHONE_DIGITS} digits and only matches part of a stored phone number.",
                "Give the complete phone number, or use contacts_search_contacts and choose a specific contact_id.",
            )
        if not matches:
            raise ContactsBridgeError("CONTACT_NOT_FOUND", f"No contact matched '{query}'.", "Search contacts first to discover a valid contact.")

        query_text = query.strip().lower()
        normalized_query = self._normalize_lookup_value(query)
        exact_matches = [contact for contact in matches if self._is_exact_match(contact, query_text, normalized_query)]
        if len(exact_matches) > 1:
            raise self._ambiguous_contact(query, exact_matches)
        if len(exact_matches) == 1:
            selected = exact_matches[0]
        elif len(matches) == 1:
            selected = matches[0]
            if by_name:
                refuse_partial_name(query, selected)
        else:
            raise self._ambiguous_contact(query, matches)

        # The native helper already returned the whole record. AppleScript adds the note to it.
        detail = ContactDetail(**selected.model_dump()) if self.helper_source is not None else self.get_contact(selected.contact_id, include_note=False)
        recipient_kind, recipient = self._choose_recipient(detail, channel, query=query)
        return ResolvedRecipientResponse(
            contact=detail,
            recipient_kind=recipient_kind,
            recipient_label=recipient.label,
            recipient_value=recipient.value,
        )

    def _ambiguous_contact(self, query: str, contacts: list[ContactSummary]) -> ContactsBridgeError:
        return ContactsBridgeError(
            "AMBIGUOUS_CONTACT",
            describe_candidates(query, contacts),
            "Pick one contact_id and pass it to contacts_get_contact, or retry with that person's full name, phone number, or email address.",
        )

    def create_contact(
        self,
        *,
        first_name: str,
        last_name: str = "",
        organization: str = "",
        phones: list[ContactMethod] | None = None,
        emails: list[ContactMethod] | None = None,
        note: str = "",
    ) -> CreateContactResponse:
        if "\0" in note:
            raise ContactsBridgeError("INVALID_INPUT", "A contact note cannot contain a NUL character.")
        payload = self._run_script(
            "create_contact.applescript",
            first_name,
            last_name,
            organization,
            self._serialize_methods(phones),
            self._serialize_methods(emails),
            "" if self.notes_via_contacts_app else note,
        )
        contact_id = str(payload.get("contact_id") or "")
        created = bool(payload.get("created", True))
        note_error = None
        if created and self.notes_via_contacts_app and note:
            # The contact exists by now: raising would invite a retry and a duplicate.
            try:
                self._run_note_script(WRITE_NOTE_SCRIPT, contact_id, note)
            except ContactsBridgeError as exc:
                note_error = exc.message
        return CreateContactResponse(
            note_error=note_error,
            contact_id=contact_id,
            name=str(payload.get("name", "")),
            created=created,
        )

    def update_contact(
        self,
        contact_id: str,
        *,
        first_name: str = "",
        last_name: str = "",
        organization: str = "",
        phones: list[ContactMethod] | None = None,
        emails: list[ContactMethod] | None = None,
        note: str = "",
    ) -> ContactDetail:
        if "\0" in note:
            raise ContactsBridgeError("INVALID_INPUT", "A contact note cannot contain a NUL character.")
        other_changes = first_name or last_name or organization or phones is not None or emails is not None
        if self.notes_via_contacts_app and note and not other_changes:
            # Verify the contact without resaving unrelated fields through the framework.
            detail = self.get_contact(contact_id, include_note=False)
            self._run_note_script(WRITE_NOTE_SCRIPT, detail.contact_id, note)
            detail.note = note
            return detail

        payload = self._run_script(
            "update_contact.applescript",
            contact_id,
            first_name,
            last_name,
            organization,
            self._serialize_methods(phones) if phones is not None else NO_CHANGE_SENTINEL,
            self._serialize_methods(emails) if emails is not None else NO_CHANGE_SENTINEL,
            "" if self.notes_via_contacts_app else note,
        )
        if not payload.get("updated", False):
            raise ContactsBridgeError(
                "UPDATE_FAILED",
                f"Failed to update contact '{contact_id}'.",
                "Ensure the contact exists and try again.",
            )
        if self.notes_via_contacts_app and note:
            try:
                self._run_note_script(WRITE_NOTE_SCRIPT, contact_id, note)
            except ContactsBridgeError as exc:
                raise ContactsBridgeError(exc.error_code, f"The other fields were saved, but the note was not confirmed: {exc.message}", exc.suggestion) from exc
        return self.get_contact(contact_id, include_note=bool(note))

    def delete_contact(self, contact_id: str) -> DeleteContactResponse:
        payload = self._run_script("delete_contact.applescript", contact_id)
        return DeleteContactResponse(
            contact_id=contact_id,
            deleted=bool(payload.get("deleted", False)),
        )

    def find_duplicates(self) -> list[DuplicateCandidateGroup]:
        contacts = list(self._iter_all_contacts())
        if len(contacts) < 2:
            return []

        indexes: dict[str, dict[str, list[tuple[ContactSummary, DuplicateEvidence]]]] = {
            "phone": {},
            "email": {},
            "name": {},
            "nickname": {},
        }

        for contact in contacts:
            full_name = _name_key(contact.name) or _name_key(f"{contact.first_name} {contact.last_name}")
            # A lone first or last name is not a full-name match; the word index below covers it.
            one_part_name = bool(contact.first_name) != bool(contact.last_name) and full_name == _name_key(contact.first_name or contact.last_name)
            if full_name and not one_part_name:
                indexes["name"].setdefault(full_name, []).append((contact, DuplicateEvidence(kind="name", value=full_name)))

            for nickname in self._extract_name_tokens(contact):
                indexes["nickname"].setdefault(nickname, []).append((contact, DuplicateEvidence(kind="nickname", value=nickname)))

            for phone in contact.phones:
                normalized_phone = self._normalize_lookup_value(phone.value)
                if normalized_phone:
                    indexes["phone"].setdefault(normalized_phone, []).append((contact, DuplicateEvidence(kind="phone", value=normalized_phone)))

            for email in contact.emails:
                normalized_email = self._normalize_lookup_value(email.value)
                if normalized_email:
                    indexes["email"].setdefault(normalized_email, []).append((contact, DuplicateEvidence(kind="email", value=normalized_email)))

        grouped: dict[frozenset[str], DuplicateCandidateGroup] = {}
        for kind, minimum_confidence in (("phone", 0.96), ("email", 0.96), ("name", 0.82), ("nickname", 0.74)):
            for matches in indexes[kind].values():
                unique_contacts = {contact.contact_id: contact for contact, _ in matches}
                if len(unique_contacts) < 2:
                    continue
                key = frozenset(unique_contacts)
                evidence = [item for _, item in matches]
                if key in grouped:
                    current = grouped[key]
                    current_evidence = list(current.evidence)
                    existing_pairs = {(item.kind, item.value) for item in current_evidence}
                    for item in evidence:
                        if (item.kind, item.value) not in existing_pairs:
                            current_evidence.append(item)
                    ceiling = 0.99 if any(item.kind != "nickname" for item in current_evidence) else MAX_NAME_WORD_CONFIDENCE
                    confidence = min(ceiling, max(current.confidence, minimum_confidence) + (0.04 * max(0, len(current_evidence) - 1)))
                    grouped[key] = current.model_copy(
                        update={"evidence": current_evidence, "confidence": confidence, "merge_recommended": confidence >= 0.9}
                    )
                    continue
                group_key = "|".join(sorted(key))
                ceiling = MAX_NAME_WORD_CONFIDENCE if kind == "nickname" else 0.99
                confidence = min(ceiling, minimum_confidence + (0.04 * max(0, len(evidence) - 1)))
                grouped[key] = DuplicateCandidateGroup(
                    duplicate_group_id=hashlib.sha1(group_key.encode("utf-8")).hexdigest()[:12],
                    confidence=confidence,
                    evidence=self._dedupe_evidence(evidence),
                    contacts=list(unique_contacts.values()),
                    merge_recommended=confidence >= 0.9,
                )

        groups = sorted(grouped.values(), key=lambda item: (-item.confidence, item.duplicate_group_id))
        return groups

    def suggest_merge_candidates(self, query: str | None = None) -> list[DuplicateCandidateGroup]:
        groups = [group for group in self.find_duplicates() if group.merge_recommended]
        if not query:
            return groups
        normalized_query = query.strip().lower()
        return [
            group
            for group in groups
            if any(normalized_query in contact.name.lower() for contact in group.contacts)
            or any(normalized_query in evidence.value.lower() for evidence in group.evidence)
        ]

    def _choose_recipient(self, contact: ContactDetail, channel: str, *, query: str | None = None) -> tuple[Literal["phone", "email"], ContactMethod]:
        if query is not None:
            matched = self._matched_method(contact, channel, query)
            if matched is not None:
                return matched
        if channel == "phone":
            if contact.phones:
                return "phone", contact.phones[0]
            raise ContactsBridgeError(
                "NO_PHONE_NUMBER",
                f"Contact '{contact.name}' does not have a phone number.",
                "Use a different contact or resolve by email instead.",
            )
        if channel == "email":
            if contact.emails:
                return "email", contact.emails[0]
            raise ContactsBridgeError(
                "NO_EMAIL_ADDRESS",
                f"Contact '{contact.name}' does not have an email address.",
                "Use a different contact or resolve by phone instead.",
            )
        if contact.phones:
            return "phone", contact.phones[0]
        if contact.emails:
            return "email", contact.emails[0]
        raise ContactsBridgeError(
            "NO_CONTACT_METHOD",
            f"Contact '{contact.name}' does not have a phone number or email address.",
            "Use a different contact.",
        )

    def _matched_method(self, contact: ContactDetail, channel: str, query: str) -> tuple[Literal["phone", "email"], ContactMethod] | None:
        """The contact's phone or email that the query names, so the caller gets the method asked for."""
        if is_email(query):
            if channel == "phone":
                return None
            return next((("email", method) for method in contact.emails if same_email(query, method.value)), None)
        parts = phone_parts(query)
        if parts is None or channel == "email":
            return None
        normalized_query = normalize_phone(query)
        matching = sorted(
            (method for method in contact.phones if same_phone(query, method.value)),
            key=lambda method: normalize_phone(method.value) != normalized_query,
        )
        # same_phone is not transitive (a national number can match two different
        # international ones), so the matches only count as one number when every
        # pair of them is the same number.
        if any(not same_phone(a.value, b.value) for index, a in enumerate(matching) for b in matching[index + 1:]):
            raise ContactsBridgeError(
                "AMBIGUOUS_PHONE_NUMBER", f"Multiple phone numbers of '{contact.name}' match '{query.strip()}'.",
                "Provide the complete phone number, including the country code and any extension.",
            )
        if matching:
            return "phone", matching[0]
        if parts[1] is not None:
            raise ContactsBridgeError(
                "NO_PHONE_NUMBER_MATCH", "No phone method matches the requested extension.",
                "Choose a matching phone method explicitly.",
            )
        return None

    def _iter_all_contacts(self) -> Iterator[ContactSummary]:
        # Each native run reads every contact whatever the page size, so ask for one large page.
        page_size = MAX_CONTACTS_PER_REQUEST if self.helper_source is None else NATIVE_SCAN_PAGE
        offset = 0
        expected_total: int | None = None
        while expected_total is None or offset < expected_total:
            try:
                payload = self._run_script("list_contacts.applescript", str(page_size), str(offset))
            except ContactsBridgeError as exc:
                if exc.error_code != "HELPER_OUTPUT_TOO_LARGE" or page_size == MAX_CONTACTS_PER_REQUEST:
                    raise
                page_size = MAX_CONTACTS_PER_REQUEST
                continue
            raw_total = payload.get("total")
            if not isinstance(raw_total, int) or isinstance(raw_total, bool) or raw_total < 0:
                raise ContactsBridgeError(
                    "INVALID_SCRIPT_OUTPUT",
                    "The list_contacts AppleScript did not return a valid directory total.",
                    "Inspect the AppleScript output and try again.",
                )
            if raw_total > MAX_DIRECTORY_CONTACTS:
                raise ContactsBridgeError(
                    "CONTACT_DIRECTORY_TOO_LARGE",
                    f"The contact directory contains {raw_total} contacts, above the {MAX_DIRECTORY_CONTACTS}-contact scan limit.",
                    "Narrow the search by name or reduce the directory size before retrying.",
                )
            if expected_total is None:
                expected_total = raw_total
            elif raw_total != expected_total:
                raise ContactsBridgeError(
                    "CONTACT_DIRECTORY_CHANGED",
                    "The contact directory changed while it was being scanned.",
                    "Retry the request after Contacts finishes updating.",
                )

            raw_items = payload.get("items")
            if not isinstance(raw_items, list):
                raise ContactsBridgeError(
                    "INVALID_SCRIPT_OUTPUT",
                    "The list_contacts AppleScript did not return an items array.",
                    "Inspect the AppleScript output and try again.",
                )
            items = [self._normalize_summary(item) for item in raw_items if isinstance(item, dict)]
            remaining = expected_total - offset
            expected_page_size = min(page_size, remaining)
            if len(items) != expected_page_size:
                raise ContactsBridgeError(
                    "INCOMPLETE_CONTACT_DIRECTORY",
                    f"The contact scan returned {len(items)} of {expected_page_size} expected contacts at offset {offset}.",
                    "Retry the request after Contacts finishes updating.",
                )
            yield from items
            offset += len(items)

    def _run_script(self, script_name: str, *args: str, timeout: float | None = None) -> dict[str, Any]:
        timeout = SCRIPT_TIMEOUT_SECONDS if timeout is None else timeout
        if self.helper_source is not None:
            command = [str(self._ensure_native_helper()), script_name.removesuffix(".applescript"), *args]
        else:
            command = ["osascript", str(self.scripts_dir / script_name), *args]
        script_path = self.scripts_dir / script_name
        if self.helper_source is None and not script_path.exists():
            raise ContactsBridgeError(
                "SCRIPT_NOT_FOUND",
                f"Missing AppleScript file '{script_name}'.",
                "Restore the AppleScript file and try again.",
            )

        try:
            result = self._run_command(command, timeout)
        except ContactsBridgeError as exc:
            if exc.error_code == "HELPER_TIMEOUT" and script_name.startswith(("create_", "update_", "delete_")):
                raise ContactsBridgeError(
                    exc.error_code,
                    f"{exc.message} The write outcome is unknown.",
                    "If a macOS Contacts permission prompt is open, answer it. Look the contact up before retrying, or it may be saved twice.",
                ) from exc
            raise
        if result.returncode:
            raise self._map_script_error(result.stderr.strip() or result.stdout.strip())

        output = result.stdout.strip()
        if not output:
            return {}
        try:
            # Legacy AppleScript JSON may contain literal controls in strings.
            # Python preserves those and complex emoji without grapheme-splitting
            # escapes; malformed structure and non-object payloads still fail.
            payload = json.loads(output, strict=False)
        except json.JSONDecodeError as exc:
            raise ContactsBridgeError(
                "INVALID_SCRIPT_OUTPUT",
                f"AppleScript returned invalid JSON: {exc.msg}.",
                "Inspect the AppleScript output and ensure it returns valid JSON.",
            ) from exc
        if not isinstance(payload, dict):
            raise ContactsBridgeError(
                "INVALID_SCRIPT_OUTPUT",
                "AppleScript output must decode to a JSON object.",
                "Inspect the AppleScript output and ensure it returns an object.",
            )
        return payload

    def _run_command(self, command: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        try:
            with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
                process = subprocess.Popen(
                    command,
                    stdout=stdout_file,
                    stderr=stderr_file,
                )
                deadline = time.monotonic() + timeout
                while process.poll() is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self._stop_process(process)
                        raise self._timeout_error(timeout)
                    if stdout_file.tell() > MAX_SCRIPT_OUTPUT_BYTES or stderr_file.tell() > MAX_SCRIPT_OUTPUT_BYTES:
                        self._stop_process(process)
                        raise self._output_too_large_error()
                    with suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=min(0.05, remaining))

                stdout_file.seek(0)
                stderr_file.seek(0)
                stdout = stdout_file.read(MAX_SCRIPT_OUTPUT_BYTES + 1)
                stderr = stderr_file.read(MAX_SCRIPT_OUTPUT_BYTES + 1)
                if len(stdout) > MAX_SCRIPT_OUTPUT_BYTES or len(stderr) > MAX_SCRIPT_OUTPUT_BYTES:
                    raise self._output_too_large_error()
                returncode = process.returncode
        except OSError as exc:
            raise ContactsBridgeError(
                "HELPER_UNAVAILABLE" if self.helper_source else "OSASCRIPT_UNAVAILABLE",
                f"Could not run Contacts bridge: {exc}.",
                "This server requires macOS with osascript available.",
            ) from exc
        stdout_text = stdout.decode("utf-8", errors="replace")
        stderr_text = stderr.decode("utf-8", errors="replace")
        return subprocess.CompletedProcess(command, returncode, stdout_text, stderr_text)

    def _timeout_error(self, timeout: float | None = None) -> ContactsBridgeError:
        timeout = SCRIPT_TIMEOUT_SECONDS if timeout is None else timeout
        if self.helper_source is None:
            return ContactsBridgeError(
                "APPLESCRIPT_TIMEOUT",
                f"AppleScript exceeded the {timeout:g}-second timeout.",
                "The action may still complete. Check the contact in Contacts before retrying.",
            )
        return ContactsBridgeError(
            "HELPER_TIMEOUT",
            f"The native Contacts helper exceeded the {timeout:g}-second timeout.",
            "If a macOS Contacts permission prompt is open, answer it and retry. Otherwise retry with a smaller limit.",
        )

    def _output_too_large_error(self) -> ContactsBridgeError:
        source = "AppleScript" if self.helper_source is None else "The native Contacts helper"
        return ContactsBridgeError(
            "APPLESCRIPT_OUTPUT_TOO_LARGE" if self.helper_source is None else "HELPER_OUTPUT_TOO_LARGE",
            f"{source} output exceeded the allowed size.",
            "Request fewer contacts and try again.",
        )

    def _ensure_native_helper(self) -> Path:
        assert self.helper_source is not None and self.helper_build_dir is not None
        try:
            binary = ensure_helper_bundle(self.helper_source, self.helper_build_dir, CONTACTS_HELPER_BUNDLE)
        except NativeHelperError as exc:
            suggestion = {
                "HELPER_COMPILE_FAILED": "Install Xcode Command Line Tools, or select APPLE_CONTACTS_MCP_BACKEND=applescript.",
                "SWIFTC_UNAVAILABLE": "Install Xcode Command Line Tools, or select APPLE_CONTACTS_MCP_BACKEND=applescript.",
                "HELPER_COMPILE_TIMEOUT": "Check the Swift toolchain, or select the AppleScript backend.",
                "HELPER_SOURCE_CHANGED": "Retry with the installed source unchanged.",
            }.get(exc.error_code, exc.suggestion)
            raise ContactsBridgeError(exc.error_code, str(exc), suggestion) from exc
        except OSError as exc:
            raise ContactsBridgeError("HELPER_BUILD_UNAVAILABLE", str(exc), "Check the packaged Swift source, build directory and Xcode Command Line Tools, or select the AppleScript backend.") from exc
        return binary

    def _stop_process(self, process: subprocess.Popen[bytes]) -> None:
        with suppress(ProcessLookupError):
            process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError):
                process.kill()
            process.wait()

    def _search_contacts_by_name(self, query: str, limit: int) -> list[ContactSummary]:
        if not any(character.isalpha() for character in query):
            return []
        payload = self._run_script("search_contacts.applescript", query.strip(), str(limit))
        return [self._normalize_summary(item) for item in payload.get("items", []) if isinstance(item, dict)]

    def _map_script_error(self, error_text: str) -> ContactsBridgeError:
        if error_text.startswith("{"):
            with suppress(json.JSONDecodeError):
                payload = json.loads(error_text)
                if isinstance(payload, dict) and payload.get("error_code"):
                    suggestion = payload.get("suggestion")
                    return ContactsBridgeError(
                        str(payload["error_code"]),
                        str(payload.get("message") or "The Contacts helper failed."),
                        str(suggestion) if suggestion else None,
                    )
        failure = classify_apple_event_error(error_text, "Contacts") if self.helper_source is None else None
        if failure and failure.kind == "automation_denied":
            return ContactsBridgeError("PERMISSION_DENIED", error_text, failure.suggestion)
        lowered = error_text.lower()
        if "notes cannot be written" in lowered:
            return ContactsBridgeError("CONTACT_NOTE_UNAVAILABLE", error_text, "Leave note empty, set APPLE_CONTACTS_MCP_NOTES=1 to read and write notes through Contacts.app, or select APPLE_CONTACTS_MCP_BACKEND=applescript.")
        if failure is None and ("not authorized" in lowered or ("contacts" in lowered and "not allowed" in lowered)):
            return ContactsBridgeError(
                "PERMISSION_DENIED",
                "macOS denied access to Contacts.",
                "Allow Contacts access for the host app or terminal and retry.",
            )
        if (failure is None or failure.kind == "object_not_found") and ("can't get person" in lowered or "can’t get person" in lowered):
            return ContactsBridgeError("CONTACT_NOT_FOUND", error_text, "Search contacts first to discover a valid contact id.")
        return ContactsBridgeError(
            "APPLESCRIPT_EXECUTION_FAILED",
            error_text or "AppleScript execution failed.",
            failure.suggestion if failure else "Inspect Contacts.app state and the AppleScript file, then retry.",
        )

    def _normalize_summary(self, raw_contact: dict[str, Any]) -> ContactSummary:
        phones = self._normalize_methods(raw_contact.get("phones"))
        emails = self._normalize_methods(raw_contact.get("emails"))
        return ContactSummary(
            contact_id=str(raw_contact.get("contact_id", "")),
            name=self._optional_text(raw_contact.get("name")) or "",
            first_name=self._optional_text(raw_contact.get("first_name")) or "",
            last_name=self._optional_text(raw_contact.get("last_name")) or "",
            organization=self._optional_text(raw_contact.get("organization")) or "",
            phone_count=int(raw_contact.get("phone_count", len(phones)) or len(phones)),
            email_count=int(raw_contact.get("email_count", len(emails)) or len(emails)),
            phones=phones,
            emails=emails,
        )

    def _normalize_detail(self, raw_contact: dict[str, Any]) -> ContactDetail:
        summary = self._normalize_summary(raw_contact)
        return ContactDetail(**summary.model_dump(), note=self._optional_text(raw_contact.get("note")) or "")

    def _normalize_methods(self, raw_methods: object) -> list[ContactMethod]:
        if not isinstance(raw_methods, list):
            return []
        return [ContactMethod.model_validate(item) for item in raw_methods if isinstance(item, dict)]

    def _is_exact_match(self, contact: ContactSummary, query_text: str, normalized_query: str) -> bool:
        parts = self._phone_query_parts(query_text)
        if parts is not None and parts[1] is not None:
            return any(same_phone(query_text, method.value) for method in contact.phones)
        if query_text in {contact.name.lower(), contact.first_name.lower(), contact.last_name.lower()}:
            return True
        if contact.organization and query_text == contact.organization.lower():
            return True
        if any(self._normalize_lookup_value(method.value) == normalized_query for method in [*contact.phones, *contact.emails]):
            return True
        return parts is not None and any(same_phone(query_text, method.value) for method in contact.phones)

    def _is_partial_match(self, contact: ContactSummary, query_text: str, normalized_query: str) -> bool:
        parts = self._phone_query_parts(query_text)
        if parts is not None and parts[1] is not None:
            return any(self._extension_phone_matches(parts, self._phone_query_parts(method.value)) for method in contact.phones)
        haystacks = [contact.name, contact.first_name, contact.last_name, contact.organization]
        if any(query_text in value.lower() for value in haystacks if value):
            return True
        if normalized_query and any(normalized_query in self._normalize_lookup_value(method.value) for method in [*contact.phones, *contact.emails]):
            return True
        return False

    def _dedupe_contacts(self, contacts: list[ContactSummary]) -> list[ContactSummary]:
        seen: set[str] = set()
        result: list[ContactSummary] = []
        for contact in contacts:
            if contact.contact_id in seen:
                continue
            seen.add(contact.contact_id)
            result.append(contact)
        return result

    def lookup_handles(self, handles: list[str]) -> dict[str, ContactSummary]:
        """Contacts that own the given Messages handles (phone numbers or email addresses).

        Only exact owners are returned: an email must match ignoring case, a phone
        must be the same number under ``phone_matching.same_phone`` (a missing
        country calling code is allowed, a different area code is not, and a short
        code under 7 digits matches digit for digit only). A handle whose owners are
        two different contacts is left out rather than guessed. Handles with no
        owner are absent from the result.
        """
        wanted: list[str] = []
        seen: set[str] = set()
        for handle in handles:
            key = handle.strip()
            if key and key not in seen:
                seen.add(key)
                wanted.append(key)
        if not wanted:
            return {}
        if self.helper_source is not None:
            payload = self._run_script("lookup_handles.applescript", json.dumps(wanted), timeout=LOOKUP_HANDLES_TIMEOUT_SECONDS)
            candidates = [self._normalize_summary(item) for item in payload.get("items", []) if isinstance(item, dict)]
        else:
            candidates = list(self._iter_all_contacts())
        resolved: dict[str, ContactSummary] = {}
        for handle in wanted:
            owners: dict[str, ContactSummary] = {}
            for contact in candidates:
                if self._owns_handle(contact, handle):
                    owners.setdefault(contact.contact_id, contact)
            if len(owners) == 1:
                resolved[handle] = next(iter(owners.values()))
        return resolved

    @staticmethod
    def _owns_handle(contact: ContactSummary, handle: str) -> bool:
        """Whether one of the contact's methods is the handle under ``phone_matching``."""
        if "@" in handle:
            return any(same_email(handle, method.value) for method in contact.emails)
        return any(same_phone(handle, method.value) for method in contact.phones)

    @staticmethod
    def _phone_query_parts(value: str) -> tuple[str, str | None] | None:
        return phone_parts(value)

    @staticmethod
    def _extension_phone_matches(
        query_parts: tuple[str, str | None], method_parts: tuple[str, str | None] | None,
    ) -> bool:
        return (
            method_parts is not None
            and query_parts[1] == method_parts[1]
            and method_parts[0].endswith(query_parts[0])
        )

    @staticmethod
    def _is_short_code(query: str) -> bool:
        parts = phone_parts(query)
        return parts is not None and len(parts[0]) < MIN_PHONE_DIGITS

    def _possible_owners(self, handle: str) -> Iterable[ContactSummary]:
        """Every contact that could hold this phone or email; the caller compares them exactly.

        The native helper finds them in one run. It never asks for access, so when access
        is still undecided the full listing runs instead and shows the macOS prompt.
        """
        if self.helper_source is None:
            return self._iter_all_contacts()
        try:
            payload = self._run_script("lookup_handles.applescript", json.dumps([handle]))
        except ContactsBridgeError as exc:
            if exc.error_code != "AUTHORIZATION_UNKNOWN":
                raise
            return self._iter_all_contacts()
        return [self._normalize_summary(item) for item in payload.get("items", []) if isinstance(item, dict)]

    def _exact_method_matches(self, query: str) -> list[ContactSummary] | None:
        """Contacts holding the email or phone number given, or None for other queries.

        Phone numbers compare under ``phone_matching.same_phone``, so a short code
        (under 7 digits) only matches the same digits exactly.
        """
        query_text = query.strip()
        email = is_email(query_text)
        if not email and phone_parts(query_text) is None:
            return None
        return [
            contact
            for contact in self._possible_owners(query_text)
            if any(
                same_email(query_text, method.value) if email else same_phone(query_text, method.value)
                for method in (contact.emails if email else contact.phones)
            )
        ]

    def _normalize_lookup_value(self, value: str) -> str:
        if "@" in value:
            return normalize_email(value)
        return normalize_phone(value) or re.sub(r"\D+", "", value)

    def _extract_name_tokens(self, contact: ContactSummary) -> set[str]:
        tokens: set[str] = set()
        for value in (contact.name, contact.first_name, contact.last_name):
            normalized = _name_key(value)
            if not normalized:
                continue
            tokens.add(normalized)
            for item in re.findall(r"\(([^)]+)\)", normalized):
                token = item.strip()
                if token:
                    tokens.add(token)
            for item in re.split(r"[() ]+", normalized):
                token = item.strip()
                if token:
                    tokens.add(token)
        return tokens

    def _dedupe_evidence(self, evidence: list[DuplicateEvidence]) -> list[DuplicateEvidence]:
        seen: set[tuple[str, str]] = set()
        result: list[DuplicateEvidence] = []
        for item in evidence:
            key = (item.kind, item.value)
            if key in seen:
                continue
            seen.add(key)
            result.append(item)
        return result

    def _serialize_methods(self, methods: list[ContactMethod] | None) -> str:
        if not methods:
            return ""
        rows: list[str] = []
        for method in methods:
            if not method.value.strip():
                raise ContactsBridgeError("INVALID_INPUT", "A phone or email value must not be empty.", "Omit the array to keep the current phones or emails, or give every entry a value.")
            label = method.label.replace(METHOD_FIELD_SEPARATOR, " ").replace(METHOD_RECORD_SEPARATOR, " ")
            value = method.value.replace(METHOD_FIELD_SEPARATOR, " ").replace(METHOD_RECORD_SEPARATOR, " ")
            rows.append(f"{label}{METHOD_FIELD_SEPARATOR}{value}")
        return METHOD_RECORD_SEPARATOR.join(rows)

    def _optional_text(self, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if text.lower() == "missing value":
            return None
        return text or None


def build_bridge() -> AppleContactsBridge:
    settings = load_settings()
    return AppleContactsBridge(
        settings.scripts_dir,
        helper_source=settings.helper_source if settings.backend == "native" else None,
        helper_build_dir=settings.helper_build_dir if settings.backend == "native" else None,
        notes_via_contacts_app=settings.notes_via_contacts_app,
    )
