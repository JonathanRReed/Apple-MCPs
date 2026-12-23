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

-- Mail writes each attachment into its own staging folder under a fixed name,
-- so a name the sender chose never becomes a path here.
on run argv
    set accountName to item 1 of argv
    set mailboxName to item 2 of argv
    set numericMessageId to my parseMessageID(item 3 of argv)
    set stagingFolder to item 4 of argv
    set rows to {}

    tell application "Mail"
        set sourceAccount to my requireSingleMatch((get every account whose name is accountName), "ACCOUNT_NOT_FOUND", "ACCOUNT_AMBIGUOUS")
        set sourceMailbox to my mailboxHoldingMessage((get every mailbox of sourceAccount whose name is mailboxName), numericMessageId)
        try
            set targetMessage to (get first message of sourceMailbox whose id is numericMessageId)
        on error errorMessage number errorNumber
            if errorNumber is in {-1728, -1719} then error "MESSAGE_NOT_FOUND"
            error errorMessage number errorNumber
        end try
        if (id of targetMessage) is not numericMessageId then error "MESSAGE_ID_MISMATCH"

        repeat with attachmentIndex in items 5 thru -1 of argv
            set attachmentIndex to contents of attachmentIndex
            set failureText to ""
            try
                save (mail attachment (attachmentIndex as integer) of targetMessage) in (POSIX file (stagingFolder & "/" & attachmentIndex & "/attachment"))
            on error errorMessage
                set failureText to my sanitizeText(errorMessage)
            end try
            set end of rows to attachmentIndex & (ASCII character 31) & failureText
        end repeat
    end tell
    return my joinText(rows, ASCII character 30)
end run
