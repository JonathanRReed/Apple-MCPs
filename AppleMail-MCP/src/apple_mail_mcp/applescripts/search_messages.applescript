use framework "Foundation"
use scripting additions

property deadline : missing value

-- Reads whole mailboxes. mail_bridge.py picks the matches, because Mail takes seconds
-- to filter a mailbox and milliseconds to hand over one property of every message in it.
-- Prints one line of JSON for each mailbox read, and one for each gap: an account or
-- mailbox that was not read, and why.

on secondsLeft()
    set remaining to (my deadline) - (current date)
    if remaining < 1 then error "OUT_OF_TIME" number -1712
    return remaining
end secondsLeft

on jsonLine(theValue)
    set encoded to current application's NSJSONSerialization's dataWithJSONObject:theValue options:0 |error|:(missing value)
    if encoded is missing value then error "NOT_ENCODABLE"
    return (current application's NSString's alloc()'s initWithData:encoded encoding:(current application's NSUTF8StringEncoding)) as text
end jsonLine

-- JSON refuses text that holds half of a surrogate pair, such as an emoji cut in two.
on withoutBrokenText(theValue)
    if class of theValue is list then
        set cleaned to {}
        repeat with entry in theValue
            set end of cleaned to my withoutBrokenText(contents of entry)
        end repeat
        return cleaned
    end if
    if class of theValue is not text then return theValue
    set original to current application's NSString's stringWithString:theValue
    return (original's stringByReplacingOccurrencesOfString:"\\p{Cs}" withString:(character id 65533) options:(current application's NSRegularExpressionSearch) range:{0, original's |length|()}) as text
end withoutBrokenText

on gapLine(accountName, mailboxName, reason)
    return my jsonLine({account:accountName, mailbox:mailboxName, reason:reason})
end gapLine

-- Every question to Mail is one of the handlers below, so tests can replace them.
-- Each `get` is one Apple event, however many messages it covers.

on listAccounts()
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return {get name of every account, get id of every account}
    end timeout
end listAccounts

-- Mail's own inbox holds each account's real inbox, whatever it is called.
on unifiedInboxes()
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return {get id of account of every mailbox of inbox, get name of every mailbox of inbox, get every mailbox of inbox}
    end timeout
end unifiedInboxes

on mailboxesNamed(accountId, mailboxName)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return {get name of every mailbox of account id accountId whose name is mailboxName, get every mailbox of account id accountId whose name is mailboxName}
    end timeout
end mailboxesNamed

on everyMailbox(accountId)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return {get name of every mailbox of account id accountId, get every mailbox of account id accountId}
    end timeout
end everyMailbox

on accountEnabled(accountId)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return (get enabled of account id accountId)
    end timeout
end accountEnabled

on messageCount(theMailbox)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return (get count of messages of theMailbox)
    end timeout
end messageCount

-- The ids come first and last, to show whether the mailbox changed in between.
on readColumns(theMailbox, withRecipients)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail"
            set messageIds to get id of every message of theMailbox
            if messageIds is {} then return {{}, {}, {}, {}, {}, {}, {}}
            set subjects to get subject of every message of theMailbox
            set senders to get sender of every message of theMailbox
            set receivedDates to get date received of every message of theMailbox
            set readFlags to get read status of every message of theMailbox
            set columns to {messageIds, subjects, senders, receivedDates, readFlags}
            -- To, Cc and Bcc addresses, as one list for each message. Mail opens the file of each
            -- message it has not read lately, so this can take a hundred times longer than a column.
            if withRecipients then set end of columns to get address of every recipient of every message of theMailbox
            return columns & {get id of every message of theMailbox}
        end tell
    end timeout
end readColumns

-- New mail can arrive between two reads and shift every row by one.
on readSteadyColumns(theMailbox, withRecipients)
    repeat 3 times
        try
            set columns to my readColumns(theMailbox, withRecipients)
        on error errorMessage number errorNumber
            -- A folder that cannot hold mail gives this error instead of an empty list.
            if errorNumber is -1728 and my messageCount(theMailbox) is 0 then return {{}, {}, {}, {}, {}, {}, {}}
            error errorMessage number errorNumber
        end try
        set steady to item 1 of columns is item -1 of columns
        repeat with column in columns
            if (count of column) is not (count of item 1 of columns) then set steady to false
        end repeat
        if steady then return columns
    end repeat
    error "The mailbox kept changing while it was read. Search again."
end readSteadyColumns

on mailboxLine(theMailbox, accountName, mailboxName, withRecipients)
    set columns to my readSteadyColumns(theMailbox, withRecipients)
    set {messageIds, subjects, senders, receivedDates, readFlags} to items 1 thru 5 of columns
    set recipients to {}
    if withRecipients then set recipients to item 6 of columns

    set previousDelimiters to AppleScript's text item delimiters
    set AppleScript's text item delimiters to linefeed
    set dateTexts to receivedDates as text
    set AppleScript's text item delimiters to previousDelimiters
    -- An NSDate describes itself in UTC, whatever the locale.
    set utcDates to (current application's NSArray's arrayWithArray:receivedDates)'s valueForKey:"description"

    set theRecord to {account:accountName, mailbox:mailboxName, ids:messageIds, subjects:subjects, senders:senders, utcDates:utcDates, dateTexts:dateTexts, readFlags:readFlags, recipients:recipients}
    try
        return my jsonLine(theRecord)
    on error
        -- The left side wins when two records share a key.
        return my jsonLine({subjects:my withoutBrokenText(subjects), senders:my withoutBrokenText(senders), recipients:my withoutBrokenText(recipients)} & theRecord)
    end try
end mailboxLine

on searchMail(argv)
    set {mailboxFilter, accountFilter, wholeOnly, allowedSeconds, withRecipients} to argv
    set wholeOnly to wholeOnly is "true"
    set withRecipients to withRecipients is "true"
    set my deadline to (current date) + (allowedSeconds as integer)

    set {accountNames, accountIds} to my listAccounts()
    set chosenAccounts to {}
    repeat with i from 1 to count of accountNames
        if accountFilter is "" or item i of accountNames is accountFilter then set end of chosenAccounts to i
    end repeat
    if accountFilter is not "" then
        if (count of chosenAccounts) is 0 then error "ACCOUNT_NOT_FOUND"
        if wholeOnly and (count of chosenAccounts) > 1 then error "ACCOUNT_AMBIGUOUS"
    end if

    set {inboxOwners, inboxNames, inboxes} to {{}, {}, {}}
    if mailboxFilter is "" then
        try
            set {inboxOwners, inboxNames, inboxes} to my unifiedInboxes()
            if (count of inboxOwners) is not (count of inboxes) or (count of inboxNames) is not (count of inboxes) then set inboxOwners to {}
        end try
    end if

    set outputLines to {}
    set gaps to {}
    set mailboxFound to false
    set firstErrorNumber to missing value
    repeat with accountIndex in chosenAccounts
        set accountId to item accountIndex of accountIds
        set accountName to item accountIndex of accountNames
        set {boxNames, boxes} to {{}, {}}
        repeat with i from 1 to count of inboxOwners
            if item i of inboxOwners is accountId then
                set end of boxNames to item i of inboxNames
                set end of boxes to item i of inboxes
            end if
        end repeat
        set mailboxName to mailboxFilter
        try
            if mailboxFilter is "*" then
                set {boxNames, boxes} to my everyMailbox(accountId)
            else if boxes is {} then
                set wantedName to mailboxFilter
                if wantedName is "" then set wantedName to "INBOX"
                set {boxNames, boxes} to my mailboxesNamed(accountId, wantedName)
            end if
            if boxes is not {} then set mailboxFound to true
            if wholeOnly and (count of boxes) > 1 then error "MAILBOX_AMBIGUOUS"
            if boxes is {} and mailboxFilter is "" and my accountEnabled(accountId) then set end of gaps to my gapLine(accountName, "", "NO_INBOX")
        on error errorMessage number errorNumber
            if wholeOnly then error errorMessage number errorNumber
            set boxes to {}
            if firstErrorNumber is missing value then set {firstErrorMessage, firstErrorNumber} to {errorMessage, errorNumber}
            set end of gaps to my gapLine(accountName, mailboxName, errorMessage & " (" & errorNumber & ")")
        end try
        repeat with i from 1 to count of boxes
            set mailboxName to item i of boxNames
            try
                set end of outputLines to my mailboxLine(item i of boxes, accountName, mailboxName, withRecipients)
            on error errorMessage number errorNumber
                if wholeOnly then error errorMessage number errorNumber
                if firstErrorNumber is missing value then set {firstErrorMessage, firstErrorNumber} to {errorMessage, errorNumber}
                set end of gaps to my gapLine(accountName, mailboxName, errorMessage & " (" & errorNumber & ")")
            end try
        end repeat
    end repeat

    if mailboxFilter is not "" and not mailboxFound then
        if gaps is {} then error "MAILBOX_NOT_FOUND"
        -- An account that did not answer may hold it, so say which instead of "not found".
        if (count of gaps) < (count of chosenAccounts) then set firstErrorNumber to missing value
    end if
    if outputLines is {} and firstErrorNumber is not missing value then error firstErrorMessage number firstErrorNumber
    set AppleScript's text item delimiters to linefeed
    return (outputLines & gaps) as text
end searchMail

on run argv
    return my searchMail(argv)
end run
