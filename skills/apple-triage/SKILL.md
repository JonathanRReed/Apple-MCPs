---
name: apple-triage
description: Use when the user wants a catch-up or review across Apple apps, such as "what needs my attention", "catch me up", "what did I miss", "plan my day", "go through my inbox", "who am I waiting on", or a weekly review. Skip for a single message or single event (use apple-apps).
---

# Apple Triage

## Start

- Daily catch-up: call `apple_generate_daily_briefing(brief=true)`. It caps each section at 10 rows and leaves out files, settings, and app health, while omitting `brief` returns a much longer payload.
- Weekly review: call `apple_generate_weekly_briefing(days=7)`.
- Mail and Messages only: call `apple_triage_communications_task`.

## Mail and reminders

- Briefing rows hold only mail subjects. Open each unread email with `mail_get_message` before saying what it wants (the summary carries the full count).
- Daily briefings return the first 25 open reminders by due date, so overdue items come first and undated items can be missing.
- Weekly briefings also return the first 25 open reminders without limiting them to `days`.
- For a real due-date cut-off, call `reminders_list_reminders(include_completed=false, due_before=...)`.

## Gaps, timestamps, and replies

- If `failed_sources` has entries, name those apps in your answer so the user knows what is missing.
- `generated_at` is in UTC. Convert it before treating it as local time.
- Before saying the user has yet to reply, check `last_message_is_from_me` on each Messages conversation and search `Sent Messages` by subject for Mail.

## Free time

- Call `calendar_find_free_time` with `duration_minutes` and `daily_hours` such as `09:00-17:00`. It counts every timed event as busy and lists all-day events separately.

## Report and act

- Write a few short lines, most urgent first. Give who, what they want, and by when for each item.
- First list what needs a reply, a decision, or a date. Next propose actions and wait for the user's choice, then run only the chosen actions.
- Save mail replies as drafts unless the user asks to send.
- Do not archive, delete, or mark anything as read unless the user asks.
