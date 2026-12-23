use framework "Foundation"
use scripting additions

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

on is_thread_subject(subjectValue, threadSubject)
    if subjectValue is missing value then return false
    set trimmedSubject to ((current application's NSString's stringWithString:(subjectValue as text))'s stringByTrimmingCharactersInSet:(current application's NSCharacterSet's whitespaceAndNewlineCharacterSet())) as text
    return trimmedSubject ends with threadSubject
end is_thread_subject

on boolText(flagValue)
    if flagValue then
        return "true"
    end if
    return "false"
end boolText

on readMessageRow(theMessage, accountName, mailboxLabel, queryText, fullSearch, fieldSeparator)
    set subjectText to ""
    set senderText to ""
    set dateText to ""
    set dateEpoch to ""
    set appleId to ""
    set isRead to true
    set rawSubject to missing value
    tell application "Mail"
        try
            set rawSubject to (get subject of theMessage)
            set subjectText to my sanitizeText(rawSubject)
        end try
        -- A short thread subject ("Hi") is contained in thousands of others.
        -- Reading one field decides whether a row can be in the thread, so the
        -- unbounded scan does not pay for five reads on every one of them.
        if fullSearch and not my is_thread_subject(rawSubject, queryText) then
            return ""
        end if
        try
            set senderText to my sanitizeText(sender of theMessage)
        end try
        try
            set receivedDate to (get date received of theMessage)
            set dateText to my sanitizeText(receivedDate as string)
            if receivedDate is not missing value then set dateEpoch to my date_to_epoch(receivedDate)
        end try
        try
            set appleId to (id of theMessage) as text
        end try
        try
            set isRead to read status of theMessage
        end try
    end tell
    -- Use subject as preview — never read body during search to prevent hangs
    set previewText to subjectText
    return my sanitizeText(accountName) & fieldSeparator & my sanitizeText(mailboxLabel) & fieldSeparator & my sanitizeText(appleId) & fieldSeparator & subjectText & fieldSeparator & senderText & fieldSeparator & dateText & fieldSeparator & my boolText(isRead) & fieldSeparator & previewText & fieldSeparator & dateEpoch
end readMessageRow

on run argv
    set queryText to item 1 of argv
    set mailboxFilter to item 2 of argv
    set unreadOnlyText to item 3 of argv
    set fullSearch to (item 4 of argv) is "all"
    set limitValue to 0
    if not fullSearch then set limitValue to (item 4 of argv) as integer
    set accountFilter to ""
    if (count of argv) > 4 then
        set accountFilter to item 5 of argv
    end if

    if queryText is "*" or queryText is "%" then
        set queryText to ""
    end if
    if fullSearch and queryText is "" then
        error "WILDCARD_LIMIT_REQUIRED"
    end if

    set fieldSeparator to ASCII character 31
    set recordSeparator to ASCII character 30
    set rows to {}
    set mailboxRead to false
    set firstErrorNumber to missing value
    set unreadOnly to false
    if unreadOnlyText is "true" then
        set unreadOnly to true
    end if

    tell application "Mail"
        if accountFilter is not "" then
            set matchingAccounts to (get every account whose name is accountFilter)
            if (count of matchingAccounts) is 0 then error "ACCOUNT_NOT_FOUND"
            if fullSearch and (count of matchingAccounts) > 1 then error "ACCOUNT_AMBIGUOUS"
        end if
        repeat with theAccount in every account
            set accountName to name of theAccount
            set targetMailboxes to {}
            if accountFilter is "" or accountName is accountFilter then
                if mailboxFilter is "" then
                    repeat with theMailbox in every mailbox of theAccount
                        set mbName to name of theMailbox
                        if mbName is "INBOX" or mbName is "Inbox" then
                            set end of targetMailboxes to theMailbox
                        end if
                    end repeat
                else
                    repeat with theMailbox in every mailbox of theAccount
                        if (name of theMailbox) is mailboxFilter then
                            set end of targetMailboxes to theMailbox
                        end if
                    end repeat
                    if fullSearch and (count of targetMailboxes) > 1 then error "MAILBOX_AMBIGUOUS"
                end if

                repeat with theMailbox in targetMailboxes
                    set mailboxLabel to name of theMailbox
                    if queryText is "" and unreadOnly then
                        -- Page unread wildcard searches over progressive time windows
                        -- so Mail constrains candidates before materializing.
                        set nowDate to current date
                        set upperBound to missing value
                        set dayWindows to {7, 30, 90, 365}
                        repeat with windowDays in dayWindows
                            if (count of rows) ≥ limitValue then exit repeat
                            set lowerBound to nowDate - ((windowDays as integer) * days)
                            set windowMessages to {}
                            try
                                if upperBound is missing value then
                                    set windowMessages to (every message of theMailbox whose read status is false and date received ≥ lowerBound)
                                else
                                    set windowMessages to (every message of theMailbox whose read status is false and date received < upperBound and date received ≥ lowerBound)
                                end if
                                set mailboxRead to true
                            on error errorMessage number errorNumber
                                if firstErrorNumber is missing value then
                                    set firstErrorMessage to errorMessage
                                    set firstErrorNumber to errorNumber
                                end if
                            end try
                            repeat with theMessage in windowMessages
                                if (count of rows) ≥ limitValue then exit repeat
                                set rowText to my readMessageRow(theMessage, accountName, mailboxLabel, queryText, fullSearch, fieldSeparator)
                                if rowText is not "" then set end of rows to rowText
                            end repeat
                            set upperBound to lowerBound
                        end repeat
                        if (count of rows) < limitValue and upperBound is not missing value then
                            set olderMessages to {}
                            try
                                set olderMessages to (every message of theMailbox whose read status is false and date received < upperBound)
                                set mailboxRead to true
                            on error errorMessage number errorNumber
                                if firstErrorNumber is missing value then
                                    set firstErrorMessage to errorMessage
                                    set firstErrorNumber to errorNumber
                                end if
                            end try
                            repeat with theMessage in olderMessages
                                if (count of rows) ≥ limitValue then exit repeat
                                set rowText to my readMessageRow(theMessage, accountName, mailboxLabel, queryText, fullSearch, fieldSeparator)
                                if rowText is not "" then set end of rows to rowText
                            end repeat
                        end if
                    else
                        set matchedMessages to {}
                        try
                            if unreadOnly then
                                set matchedMessages to (every message of theMailbox whose (subject contains queryText or sender contains queryText) and read status is false)
                            else if queryText is "" then
                                set remainingNeeded to limitValue - (count of rows)
                                set totalCount to count of messages of theMailbox
                                if totalCount > 0 and remainingNeeded > 0 then
                                    set fetchCount to totalCount
                                    if fetchCount > remainingNeeded then set fetchCount to remainingNeeded
                                    if fetchCount is 1 then
                                        set matchedMessages to {get message 1 of theMailbox}
                                    else
                                        set matchedMessages to (get messages 1 thru fetchCount of theMailbox)
                                    end if
                                end if
                            else if fullSearch then
                                -- The unbounded scan serves thread lookup, which keeps only
                                -- subject matches. A sender match (a subject of "Hello" and
                                -- every mail from hello@...) would only add rows to read.
                                set matchedMessages to (every message of theMailbox whose subject contains queryText)
                            else
                                set matchedMessages to (every message of theMailbox whose (subject contains queryText or sender contains queryText))
                            end if
                            set mailboxRead to true
                        on error errorMessage number errorNumber
                            if fullSearch then error errorMessage number errorNumber
                            if firstErrorNumber is missing value then
                                set firstErrorMessage to errorMessage
                                set firstErrorNumber to errorNumber
                            end if
                        end try

                        repeat with theMessage in matchedMessages
                            if not fullSearch and (count of rows) ≥ limitValue then exit repeat
                            set rowText to my readMessageRow(theMessage, accountName, mailboxLabel, queryText, fullSearch, fieldSeparator)
                            if rowText is not "" then set end of rows to rowText
                        end repeat
                    end if

                    if not fullSearch and (count of rows) ≥ limitValue then exit repeat
                end repeat
            end if
            if not fullSearch and (count of rows) ≥ limitValue then exit repeat
        end repeat
    end tell

    if not mailboxRead and firstErrorNumber is not missing value then error firstErrorMessage number firstErrorNumber
    return my joinText(rows, recordSeparator)
end run
