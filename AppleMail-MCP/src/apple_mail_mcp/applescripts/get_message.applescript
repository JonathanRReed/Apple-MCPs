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

on joinRecipientAddresses(recipientItems, separatorValue)
    set addresses to {}
    repeat with recipientItem in recipientItems
        try
            tell application "Mail" to set recipientAddress to address of recipientItem
            set end of addresses to my sanitizeText(recipientAddress)
        end try
    end repeat
    return my joinText(addresses, separatorValue)
end joinRecipientAddresses

on joinValues(theValues, separatorValue)
    set safeValues to {}
    repeat with theValue in theValues
        set end of safeValues to my sanitizeText(contents of theValue)
    end repeat
    return my joinText(safeValues, separatorValue)
end joinValues

on boolText(flagValue)
    if flagValue then
        return "true"
    end if
    return "false"
end boolText

on parseMessageID(rawId)
    try
        set numericId to rawId as integer
    on error
        error "INVALID_MESSAGE_ID"
    end try
    -- Reject coercions such as 1.5 -> 2; never mutate a different message.
    if numericId < 0 or (numericId as text) is not rawId then
        error "INVALID_MESSAGE_ID"
    end if
    return numericId
end parseMessageID

on requireSingleMatch(matchedItems, missingCode, ambiguousCode)
    if (count of matchedItems) is 0 then error missingCode
    if (count of matchedItems) is not 1 then error ambiguousCode
    -- The caller supplies Mail's evaluated result, not a live every-item specifier.
    return contents of item 1 of matchedItems
end requireSingleMatch

-- One account can hold several mailboxes with the same name, for example a second
-- "INBOX" nested under an imported folder set. For a read that is no reason to
-- refuse: Mail's numeric message id is unique across the whole store, so the one
-- mailbox that holds this id is the mailbox that was meant, not a guess. Mutations
-- (move, delete) keep refusing an ambiguous name.
on mailboxHoldingMessage(matchedMailboxes, numericMessageId)
    if (count of matchedMailboxes) is 0 then error "MAILBOX_NOT_FOUND"
    if (count of matchedMailboxes) is 1 then return contents of item 1 of matchedMailboxes
    set holders to {}
    set failureMessage to missing value
    set failureNumber to 0
    repeat with candidateIndex from 1 to (count of matchedMailboxes)
        set candidateMailbox to contents of item candidateIndex of matchedMailboxes
        try
            if my mailboxHoldsMessage(candidateMailbox, numericMessageId) then
                set end of holders to candidateMailbox
            end if
        on error errorMessage number errorNumber
            -- A mailbox Mail could not answer for is not proof the message is
            -- missing. Keep the error and report it if no mailbox holds the id.
            if errorNumber is not in {-1728, -1719} then
                set failureMessage to errorMessage
                set failureNumber to errorNumber
            end if
        end try
    end repeat
    if (count of holders) is 1 then return item 1 of holders
    if (count of holders) is not 0 then error "MAILBOX_AMBIGUOUS"
    if failureMessage is not missing value then error failureMessage number failureNumber
    error "MESSAGE_NOT_FOUND"
end mailboxHoldingMessage

on mailboxHoldsMessage(candidateMailbox, numericMessageId)
    tell application "Mail"
        return (count of (get every message of candidateMailbox whose id is numericMessageId)) > 0
    end tell
end mailboxHoldsMessage

on run argv
    set accountName to item 1 of argv
    set mailboxName to item 2 of argv
    set appleId to item 3 of argv
    set numericMessageId to my parseMessageID(appleId)

    set fieldSeparator to ASCII character 31
    set recordSeparator to ASCII character 30
    set listSeparator to ASCII character 29

    tell application "Mail"
        -- Resolve concrete Mail objects instead of retaining repeat-loop item
        -- references (issue #23). Refuse a duplicate account name rather than guessing;
        set sourceAccount to my requireSingleMatch((get every account whose name is accountName), "ACCOUNT_NOT_FOUND", "ACCOUNT_AMBIGUOUS")
        set sourceMailbox to my mailboxHoldingMessage((get every mailbox of sourceAccount whose name is mailboxName), numericMessageId)

        -- Mail's "message id" is a separate property; use a numeric-id filter.
        try
            set targetMessage to (get first message of sourceMailbox whose id is numericMessageId)
        on error errorMessage number errorNumber
            if errorNumber is in {-1728, -1719} then error "MESSAGE_NOT_FOUND"
            error errorMessage number errorNumber
        end try
        if (id of targetMessage) is not numericMessageId then error "MESSAGE_ID_MISMATCH"

        set subjectText to ""
        try
            set subjectText to my sanitizeText(subject of targetMessage)
        end try

        set senderText to ""
        try
            set senderText to my sanitizeText(sender of targetMessage)
        end try

        set dateText to ""
        set dateEpoch to ""
        try
            set receivedDate to (get date received of targetMessage)
            set dateText to my sanitizeText(receivedDate as string)
            if receivedDate is not missing value then set dateEpoch to my date_to_epoch(receivedDate)
        end try

        set toAddresses to ""
        try
            set toAddresses to my joinRecipientAddresses(to recipients of targetMessage, listSeparator)
        end try

        set ccAddresses to ""
        try
            set ccAddresses to my joinRecipientAddresses(cc recipients of targetMessage, listSeparator)
        end try

        set isRead to true
        try
            set isRead to read status of targetMessage
        end try

        set bodyText to ""
        set bodyUnavailable to false
        try
            with timeout of 10 seconds
                set rawBody to content of targetMessage
                if rawBody is not missing value then
                    set bodyText to my sanitizeText(rawBody)
                end if
            end timeout
        on error
            set bodyUnavailable to true
        end try

        -- Mail can fail to give a type or size, which must not cost the names.
        set {attachmentNames, attachmentTypes, attachmentSizes} to {{}, {}, {}}
        try
            set attachmentNames to name of every mail attachment of targetMessage
        end try
        try
            set attachmentTypes to MIME type of every mail attachment of targetMessage
        end try
        try
            set attachmentSizes to file size of every mail attachment of targetMessage
        end try

        set rowText to my sanitizeText(accountName) & fieldSeparator & my sanitizeText(mailboxName) & fieldSeparator & my sanitizeText(appleId) & fieldSeparator & subjectText & fieldSeparator & senderText & fieldSeparator & toAddresses & fieldSeparator & ccAddresses & fieldSeparator & dateText & fieldSeparator & my boolText(isRead) & fieldSeparator & bodyText & fieldSeparator & my joinValues(attachmentNames, listSeparator) & fieldSeparator & dateEpoch & fieldSeparator & my boolText(bodyUnavailable) & fieldSeparator & my joinValues(attachmentTypes, listSeparator) & fieldSeparator & my joinValues(attachmentSizes, listSeparator)
        return rowText & recordSeparator
    end tell
end run
