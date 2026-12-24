use framework "Foundation"
use scripting additions

property deadline : missing value

on joinText(theItems, separatorValue)
    if (count of theItems) is 0 then
        return ""
    end if
    set previousDelimiters to AppleScript's text item delimiters
    set AppleScript's text item delimiters to separatorValue
    set joinedText to theItems as text
    set AppleScript's text item delimiters to previousDelimiters
    return joinedText
end joinText

on replaceText(sourceText, findText, replacementText)
    set previousDelimiters to AppleScript's text item delimiters
    set AppleScript's text item delimiters to findText
    set textParts to text items of sourceText
    set AppleScript's text item delimiters to replacementText
    set outputText to textParts as text
    set AppleScript's text item delimiters to previousDelimiters
    return outputText
end replaceText

on sanitizeText(valueText)
    if valueText is missing value then
        return ""
    end if
    set safeText to valueText as text
    -- mail_bridge.py undoes these escapes. The backslash goes first.
    set safeText to my replaceText(safeText, "\\", "\\\\")
    set safeText to my replaceText(safeText, return & linefeed, "\\n")
    set safeText to my replaceText(safeText, return, "\\n")
    set safeText to my replaceText(safeText, linefeed, "\\n")
    set safeText to my replaceText(safeText, (ASCII character 29), "\\d")
    set safeText to my replaceText(safeText, (ASCII character 30), "\\e")
    set safeText to my replaceText(safeText, (ASCII character 31), "\\f")
    return safeText
end sanitizeText

on date_to_epoch(dateValue)
    set cocoaDate to current application's NSDate's dateWithTimeInterval:0 sinceDate:dateValue
    return ((current application's NSNumber's numberWithDouble:(cocoaDate's timeIntervalSince1970()))'s stringValue()) as text
end date_to_epoch

on dateFromEpoch(epochText)
    return (current application's NSDate's dateWithTimeIntervalSince1970:(epochText as number)) as date
end dateFromEpoch

on boolText(flagValue)
    if flagValue then
        return "true"
    end if
    return "false"
end boolText

on asList(theValue)
    if class of theValue is list then return theValue
    return {theValue}
end asList

on secondsLeft()
    set remaining to (my deadline) - (current date)
    if remaining < 1 then error "OUT_OF_TIME" number -1712
    return remaining
end secondsLeft

-- Every question to Mail is one of the handlers below, so tests can replace them.
-- Each `get` is one Apple event, however many messages it covers.

on listAccounts()
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return {my asList(get name of every account), my asList(get id of every account)}
    end timeout
end listAccounts

-- Mail's own inbox holds each account's real inbox, whatever it is called.
on unifiedInboxes()
    with timeout of (my secondsLeft()) seconds
        tell application "Mail"
            set boxes to my asList(get every mailbox of inbox)
            return {my asList(get id of account of every mailbox of inbox), my asList(get name of every mailbox of inbox), boxes}
        end tell
    end timeout
end unifiedInboxes

on mailboxesNamed(accountId, mailboxName)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail"
            set boxes to my asList(get every mailbox of account id accountId whose name is mailboxName)
            return {my asList(get name of every mailbox of account id accountId whose name is mailboxName), boxes}
        end tell
    end timeout
end mailboxesNamed

on everyMailbox(accountId)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail"
            set boxes to my asList(get every mailbox of account id accountId)
            return {my asList(get name of every mailbox of account id accountId), boxes}
        end tell
    end timeout
end everyMailbox

on accountEnabled(accountId)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return enabled of account id accountId
    end timeout
end accountEnabled

on messageCount(theMailbox)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return count of messages of theMailbox
    end timeout
end messageCount

on receivedAt(theMailbox, messageIndex)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return date received of message messageIndex of theMailbox
    end timeout
end receivedAt

on datesOf(theMessages)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail" to return my asList(get date received of theMessages)
    end timeout
end datesOf

on readColumns(theMessages)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail"
            set messageIds to my asList(get id of theMessages)
            set subjects to my asList(get subject of theMessages)
            set senders to my asList(get sender of theMessages)
            set receivedDates to my asList(get date received of theMessages)
            set readFlags to my asList(get read status of theMessages)
            return {messageIds, subjects, senders, receivedDates, readFlags, my asList(get id of theMessages)}
        end tell
    end timeout
end readColumns

on recipientsOf(theMailbox, messageId)
    with timeout of (my secondsLeft()) seconds
        tell application "Mail"
            set theMessage to a reference to (first message of theMailbox whose id is messageId)
            return my asList(get address of every to recipient of theMessage) & my asList(get address of every cc recipient of theMessage)
        end tell
    end timeout
end recipientsOf

-- The next two return a reference, which Mail evaluates only when a property is read.

on messagesFrom(theMailbox, firstIndex, lastIndex)
    tell application "Mail" to return a reference to (messages firstIndex thru lastIndex of theMailbox)
end messagesFrom

on matchesIn(theMailbox, criteria, lowerDate)
    set q to queryText of criteria
    set s to senderText of criteria
    set upperDate to beforeDate of criteria
    set unreadOnly to unreadOnly of criteria
    tell application "Mail"
        -- Thread lookup keeps only subject matches.
        if fullSearch of criteria then return a reference to (every message of theMailbox whose subject contains q)
        if lowerDate is missing value then
            if s is "" then return a reference to (every message of theMailbox whose subject contains q or sender contains q)
            if q is "" then return a reference to (every message of theMailbox whose sender contains s)
            return a reference to (every message of theMailbox whose (subject contains q or sender contains q) and sender contains s)
        else if unreadOnly then
            if q is "" and s is "" then return a reference to (every message of theMailbox whose read status is false and date received ≥ lowerDate and date received < upperDate)
            if s is "" then return a reference to (every message of theMailbox whose (subject contains q or sender contains q) and read status is false and date received ≥ lowerDate and date received < upperDate)
            if q is "" then return a reference to (every message of theMailbox whose sender contains s and read status is false and date received ≥ lowerDate and date received < upperDate)
            return a reference to (every message of theMailbox whose (subject contains q or sender contains q) and sender contains s and read status is false and date received ≥ lowerDate and date received < upperDate)
        else
            if q is "" and s is "" then return a reference to (every message of theMailbox whose date received ≥ lowerDate and date received < upperDate)
            if s is "" then return a reference to (every message of theMailbox whose (subject contains q or sender contains q) and date received ≥ lowerDate and date received < upperDate)
            if q is "" then return a reference to (every message of theMailbox whose sender contains s and date received ≥ lowerDate and date received < upperDate)
            return a reference to (every message of theMailbox whose (subject contains q or sender contains q) and sender contains s and date received ≥ lowerDate and date received < upperDate)
        end if
    end tell
end matchesIn

-- The date that the newest `wanted` of these messages start at, or missing value to keep them all.
on cutoffDate(receivedDates, wanted)
    set dated to every date of receivedDates
    if (count of dated) ≤ wanted then return missing value
    set sortedDates to (current application's NSArray's arrayWithArray:dated)'s sortedArrayUsingSelector:"compare:"
    return (sortedDates's objectAtIndex:((count of dated) - wanted)) as date
end cutoffDate

on newestFirst(receivedDates)
    set order to {}
    repeat with i from 1 to count of receivedDates
        set thisDate to item i of receivedDates
        set position to (count of order) + 1
        if thisDate is not missing value then
            repeat while position > 1
                set otherDate to item (item (position - 1) of order) of receivedDates
                if otherDate is not missing value and otherDate ≥ thisDate then exit repeat
                set position to position - 1
            end repeat
        end if
        if position > (count of order) then
            set end of order to i
        else if position is 1 then
            set order to {i} & order
        else
            set order to (items 1 thru (position - 1) of order) & {i} & (items position thru -1 of order)
        end if
    end repeat
    return order
end newestFirst

-- New mail can arrive between two reads and shift every row by one.
on readSteadyColumns(theMessages)
    repeat 3 times
        set columns to my readColumns(theMessages)
        set rowCount to count of item 1 of columns
        set steady to item 1 of columns is item 6 of columns
        repeat with columnIndex from 2 to 5
            if (count of item columnIndex of columns) is not rowCount then set steady to false
        end repeat
        if steady then return columns
    end repeat
    error "The mailbox kept changing while it was read. Search again."
end readSteadyColumns

-- Returns {rows, complete}. A mailbox gives one row more than the limit, which shows that there is more.
on searchMailbox(theMailbox, accountName, mailboxLabel, criteria, wanted, recipientScan)
    set recipientFilter to recipientText of criteria
    set candidateCount to wanted
    if recipientFilter is not "" then set candidateCount to recipientScan
    set lowerDate to sinceDate of criteria
    if fullSearch of criteria then
        set matchCount to 0
        set theMessages to my matchesIn(theMailbox, criteria, missing value)
    else if hasFilter of criteria then
        set receivedDates to my datesOf(my matchesIn(theMailbox, criteria, lowerDate))
        set matchCount to count of receivedDates
        if matchCount is 0 then return {{}, true}
        set cutoff to my cutoffDate(receivedDates, candidateCount)
        if cutoff is not missing value then set lowerDate to cutoff
        set theMessages to my matchesIn(theMailbox, criteria, lowerDate)
    else
        set matchCount to my messageCount(theMailbox)
        if matchCount is 0 then return {{}, true}
        set firstIndex to 1
        set lastIndex to matchCount
        if matchCount > candidateCount then
            set lastIndex to candidateCount
            set firstDate to my receivedAt(theMailbox, 1)
            set lastDate to my receivedAt(theMailbox, matchCount)
            if firstDate is not missing value and lastDate is not missing value and lastDate > firstDate then
                set firstIndex to matchCount - candidateCount + 1
                set lastIndex to matchCount
            end if
        end if
        set theMessages to my messagesFrom(theMailbox, firstIndex, lastIndex)
    end if

    set {messageIds, subjects, senders, receivedDates, readFlags} to items 1 thru 5 of my readSteadyColumns(theMessages)
    set complete to true
    if recipientFilter is "" then
        set chosen to {}
        repeat with i from 1 to count of messageIds
            set end of chosen to i
        end repeat
    else
        set chosen to {}
        set complete to matchCount ≤ (count of messageIds)
        repeat with i in my newestFirst(receivedDates)
            set i to contents of i
            try
                set addressText to my joinText(my recipientsOf(theMailbox, item i of messageIds), linefeed)
            on error errorMessage number errorNumber
                if errorNumber is not -1712 then error errorMessage number errorNumber
                set complete to missing value
                exit repeat
            end try
            if addressText contains recipientFilter then set end of chosen to i
            if (count of chosen) ≥ wanted then
                set complete to true
                exit repeat
            end if
        end repeat
    end if

    set fieldSeparator to ASCII character 31
    set rows to {}
    repeat with i in chosen
        set i to contents of i
        set subjectText to my sanitizeText(item i of subjects)
        set receivedDate to item i of receivedDates
        set dateText to ""
        set dateEpoch to ""
        if receivedDate is not missing value then
            set dateText to my sanitizeText(receivedDate as string)
            set dateEpoch to my date_to_epoch(receivedDate)
        end if
        -- The preview is the subject. Reading a body during a search can hang.
        set end of rows to my joinText({accountName, mailboxLabel, (item i of messageIds) as text, subjectText, my sanitizeText(item i of senders), dateText, my boolText(item i of readFlags), subjectText, dateEpoch}, fieldSeparator)
    end repeat
    return {rows, complete}
end searchMailbox

on searchMail(argv)
    set argv to argv & {"", "", "", "", "", ""}
    set queryText to item 1 of argv
    set mailboxFilter to item 2 of argv
    set fullSearch to (item 4 of argv) is "all"
    set accountFilter to item 5 of argv
    if queryText is "*" or queryText is "%" then set queryText to ""
    if fullSearch and queryText is "" then error "WILDCARD_LIMIT_REQUIRED"
    set wanted to missing value
    if not fullSearch then set wanted to ((item 4 of argv) as integer) + 1
    set allowedSeconds to 100
    if item 6 of argv is not "" then set allowedSeconds to (item 6 of argv) as integer
    set my deadline to (current date) + allowedSeconds
    set recipientScan to 200

    set sinceDate to missing value
    if item 9 of argv is not "" then set sinceDate to my dateFromEpoch(item 9 of argv)
    set beforeDate to my dateFromEpoch("32503680000")
    if item 10 of argv is not "" then set beforeDate to my dateFromEpoch(item 10 of argv)
    set unreadOnly to (item 3 of argv) is "true"
    if sinceDate is missing value and (unreadOnly or item 10 of argv is not "") then set sinceDate to my dateFromEpoch("0")
    set hasFilter to queryText is not "" or item 7 of argv is not "" or sinceDate is not missing value
    set criteria to {queryText:queryText, senderText:item 7 of argv, recipientText:item 8 of argv, unreadOnly:unreadOnly, sinceDate:sinceDate, beforeDate:beforeDate, fullSearch:fullSearch, hasFilter:hasFilter}

    set fieldSeparator to ASCII character 31
    set {accountNames, accountIds} to my listAccounts()
    set chosenAccounts to {}
    repeat with i from 1 to count of accountNames
        if accountFilter is "" or item i of accountNames is accountFilter then set end of chosenAccounts to i
    end repeat
    if accountFilter is not "" then
        if (count of chosenAccounts) is 0 then error "ACCOUNT_NOT_FOUND"
        if fullSearch and (count of chosenAccounts) > 1 then error "ACCOUNT_AMBIGUOUS"
    end if

    set {inboxOwners, inboxNames, inboxes} to {{}, {}, {}}
    if mailboxFilter is "" then
        try
            set {inboxOwners, inboxNames, inboxes} to my unifiedInboxes()
            if (count of inboxOwners) is not (count of inboxes) or (count of inboxNames) is not (count of inboxes) then set inboxOwners to {}
        end try
    end if

    -- A gap is an account or mailbox that this search did not cover, and why.
    set rows to {}
    set gaps to {}
    set mailboxRead to false
    set mailboxFound to false
    set firstErrorNumber to missing value
    repeat with accountIndex in chosenAccounts
        set accountId to item accountIndex of accountIds
        set accountLabel to my sanitizeText(item accountIndex of accountNames)
        set {boxNames, boxes} to {{}, {}}
        repeat with i from 1 to count of inboxOwners
            if item i of inboxOwners is accountId then
                set end of boxNames to item i of inboxNames
                set end of boxes to item i of inboxes
            end if
        end repeat
        set mailboxLabel to my sanitizeText(mailboxFilter)
        try
            if mailboxFilter is "*" then
                set {boxNames, boxes} to my everyMailbox(accountId)
            else if boxes is {} then
                set wantedName to mailboxFilter
                if wantedName is "" then set wantedName to "INBOX"
                set {boxNames, boxes} to my mailboxesNamed(accountId, wantedName)
            end if
            if boxes is not {} then set mailboxFound to true
            if fullSearch and (count of boxes) > 1 then error "MAILBOX_AMBIGUOUS"
            if boxes is {} and mailboxFilter is "" and my accountEnabled(accountId) then set end of gaps to my joinText({accountLabel, "", "NO_INBOX"}, fieldSeparator)
        on error errorMessage number errorNumber
            if fullSearch then error errorMessage number errorNumber
            set boxes to {}
            if firstErrorNumber is missing value then set {firstErrorMessage, firstErrorNumber} to {errorMessage, errorNumber}
            set end of gaps to my joinText({accountLabel, mailboxLabel, my sanitizeText(errorMessage & " (" & errorNumber & ")")}, fieldSeparator)
        end try
        repeat with i from 1 to count of boxes
            set mailboxLabel to my sanitizeText(item i of boxNames)
            try
                set {newRows, complete} to my searchMailbox(item i of boxes, accountLabel, mailboxLabel, criteria, wanted, recipientScan)
                set rows to rows & newRows
                set mailboxRead to true
                if complete is false then set end of gaps to my joinText({accountLabel, mailboxLabel, "RECIPIENT_SCAN_LIMIT"}, fieldSeparator)
                if complete is missing value then set end of gaps to my joinText({accountLabel, mailboxLabel, "(-1712)"}, fieldSeparator)
            on error errorMessage number errorNumber
                if fullSearch then error errorMessage number errorNumber
                if firstErrorNumber is missing value then set {firstErrorMessage, firstErrorNumber} to {errorMessage, errorNumber}
                set end of gaps to my joinText({accountLabel, mailboxLabel, my sanitizeText(errorMessage & " (" & errorNumber & ")")}, fieldSeparator)
            end try
        end repeat
    end repeat

    if mailboxFilter is not "" and not mailboxFound then
        if gaps is {} then error "MAILBOX_NOT_FOUND"
        -- An account that did not answer may hold it, so say which instead of "not found".
        if (count of gaps) < (count of chosenAccounts) then return my joinText(gaps, ASCII character 30)
    end if
    if not mailboxRead and firstErrorNumber is not missing value then error firstErrorMessage number firstErrorNumber
    return my joinText(rows & gaps, ASCII character 30)
end searchMail

on run argv
    return my searchMail(argv)
end run
