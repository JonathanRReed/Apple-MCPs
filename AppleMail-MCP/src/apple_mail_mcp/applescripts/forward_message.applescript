on splitText(sourceText, separatorValue)
    if sourceText is "" then
        return {}
    end if
    set previousDelimiters to AppleScript's text item delimiters
    set AppleScript's text item delimiters to separatorValue
    set textParts to text items of sourceText
    set AppleScript's text item delimiters to previousDelimiters
    return textParts
end splitText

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

on boolText(flagValue)
    if flagValue then
        return "true"
    end if
    return "false"
end boolText

on resolveAccountBySender(senderRaw)
    if senderRaw is "" then
        return missing value
    end if
    set matchedAccounts to {}
    tell application "Mail"
        -- Return a concrete account, not a live `item N of every account`
        -- loop reference (issue #23).
        repeat with accountRef in (get every account)
            set candidateAccount to contents of accountRef
            set didMatch to false
            try
                if (name of candidateAccount as text) is senderRaw then
                    set didMatch to true
                end if
            end try
            if not didMatch then
                try
                    repeat with addressRef in (email addresses of candidateAccount)
                        ignoring case
                            if (addressRef as text) is senderRaw then
                                set didMatch to true
                                exit repeat
                            end if
                        end ignoring
                    end repeat
                end try
            end if
            if didMatch then
                set end of matchedAccounts to candidateAccount
            end if
        end repeat
    end tell
    if (count of matchedAccounts) is 0 then error "ACCOUNT_NOT_FOUND"
    if (count of matchedAccounts) > 1 then error "ACCOUNT_AMBIGUOUS"
    return item 1 of matchedAccounts
end resolveAccountBySender

on senderMatches(candidateText, senderRaw, senderEmail)
    if senderEmail is "" then
        return false
    end if
    set candidateAddress to my senderAddress(candidateText)
    if candidateAddress is "" then
        return false
    end if
    ignoring case
        return candidateAddress is senderEmail
    end ignoring
end senderMatches

on verifyMessageSender(theMessage, senderEmail)
    if senderEmail is "" then
        return ""
    end if
    set currentSender to ""
    tell application "Mail"
        try
            set currentSender to (sender of theMessage) as text
        end try
    end tell
    ignoring case
        if my senderAddress(currentSender) is senderEmail then
            return currentSender
        end if
    end ignoring
    return ""
end verifyMessageSender

on selectSenderPopup(theMessage, senderRaw, senderEmail)
    if senderEmail is "" then
        error "SENDER_EMAIL_NOT_FOUND"
    end if
    tell application "Mail" to activate
    repeat with attemptIndex from 1 to 5
        delay 0.3
        set verifiedSender to my verifyMessageSender(theMessage, senderEmail)
        if verifiedSender is not "" then
            return verifiedSender
        end if
        tell application "System Events"
            tell process "Mail"
                set frontmost to true
                set composeWindow to front window
                repeat with popupRef in every pop up button of composeWindow
                    click popupRef
                    delay 0.25
                    set matchingItem to missing value
                    try
                        repeat with menuItemRef in every menu item of menu 1 of popupRef
                            set itemName to name of menuItemRef as text
                            if my senderMatches(itemName, senderRaw, senderEmail) then
                                set matchingItem to menuItemRef
                                exit repeat
                            end if
                        end repeat
                    end try
                    if matchingItem is not missing value then
                        click matchingItem
                        delay 0.4
                        set verifiedSender to my verifyMessageSender(theMessage, senderEmail)
                        if verifiedSender is not "" then
                            return verifiedSender
                        end if
                    end if
                    key code 53
                    delay 0.1
                end repeat
            end tell
        end tell
    end repeat
    error "ACCOUNT_MENU_ITEM_NOT_FOUND"
end selectSenderPopup

on fullNameForAccount(theAccount)
    tell application "Mail"
        try
            return (full name of theAccount) as text
        end try
    end tell
    return ""
end fullNameForAccount

on emailForAccount(theAccount, senderRaw)
    tell application "Mail"
        try
            set addressList to email addresses of theAccount
            if senderRaw contains "@" then
                repeat with addressRef in addressList
                    ignoring case
                        if (addressRef as text) is senderRaw then
                            return addressRef as text
                        end if
                    end ignoring
                end repeat
            end if
            return item 1 of addressList as text
        end try
    end tell
    return ""
end emailForAccount

on quotedDisplayName(senderName)
    -- RFC 5322: a display name with specials such as a comma or quote must be
    -- a quoted string, or "Reed, Jonathan <a@b>" reads as two addresses.
    set needsQuotes to false
    repeat with specialChar in {",", "\"", ";", ":", "<", ">", "(", ")", "[", "]", "@", "\\"}
        if senderName contains (specialChar as text) then
            set needsQuotes to true
            exit repeat
        end if
    end repeat
    if not needsQuotes then
        return senderName
    end if
    set escapedName to my replaceText(senderName, "\\", "\\\\")
    set escapedName to my replaceText(escapedName, "\"", "\\\"")
    return "\"" & escapedName & "\""
end quotedDisplayName

on senderStringForAccount(senderEmail, senderName)
    -- Never fall back to the raw account name: Mail ignores it, and the
    -- read-back could still "match" it. An empty result fails closed.
    if senderEmail is "" then
        return ""
    end if
    if senderName is "" then
        return senderEmail
    end if
    return my quotedDisplayName(senderName) & " <" & senderEmail & ">"
end senderStringForAccount

on senderAddress(senderText)
    -- "Full Name <addr>" -> "addr"; a bare address is returned unchanged.
    set addressText to senderText as text
    if addressText contains "<" or addressText contains ">" then
        set previousDelimiters to AppleScript's text item delimiters
        set AppleScript's text item delimiters to "<"
        set openParts to text items of addressText
        if (count of openParts) is not 2 then
            set AppleScript's text item delimiters to previousDelimiters
            return ""
        end if
        set afterOpen to item 2 of openParts
        set AppleScript's text item delimiters to ">"
        set closeParts to text items of afterOpen
        set AppleScript's text item delimiters to previousDelimiters
        if (count of closeParts) is not 2 then
            return ""
        end if
        set trailingText to item 2 of closeParts
        repeat while trailingText starts with " "
            set trailingText to text 2 thru -1 of trailingText
        end repeat
        if trailingText is not "" then
            return ""
        end if
        set addressText to item 1 of closeParts
    end if
    repeat while addressText starts with " "
        set addressText to text 2 thru -1 of addressText
    end repeat
    repeat while addressText ends with " "
        set addressText to text 1 thru -2 of addressText
    end repeat
    return addressText
end senderAddress

on applySender(theMessage, senderRaw, senderEmail, senderString)
    -- Mail honours its own `sender` property when the address belongs to a
    -- configured account, so set it first. Only drive the From pop-up through
    -- System Events (separate Automation + Accessibility consent, and a hang
    -- while that consent is pending) when Mail did not take the value.
    if senderEmail is not "" then
        set currentSender to ""
        tell application "Mail"
            set sender of theMessage to senderString
            delay 0.2
            try
                set currentSender to (sender of theMessage) as text
            end try
        end tell
        -- Compare the whole address, not a substring: "a@x.com" must not
        -- accept "ba@x.com". Addresses compare case-insensitively.
        ignoring case
            if my senderAddress(currentSender) is senderEmail then
                return currentSender
            end if
        end ignoring
    end if
    -- The account's address could not be read, or Mail did not take it.
    return my selectSenderPopup(theMessage, senderRaw, senderEmail)
end applySender

on verifyRecipients(actualAddresses, expectedAddresses)
    if (count of actualAddresses) is not (count of expectedAddresses) then
        error "RECIPIENT_MISMATCH"
    end if
    set expectedCount to count of expectedAddresses
    repeat with idx from 1 to expectedCount
        set actualAddr to my senderAddress(item idx of actualAddresses as text)
        set expectedAddr to my senderAddress(item idx of expectedAddresses as text)
        ignoring case
            if actualAddr is "" or actualAddr is not expectedAddr then
                error "RECIPIENT_MISMATCH"
            end if
        end ignoring
    end repeat
end verifyRecipients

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

-- Mail's own quoted text can't be kept. `content` of a new reply or forward reads
-- as empty, reading it makes the next write to it do nothing, and any write
-- replaces the whole compose body. So the original text is rebuilt from the
-- source message, and `content` of the outgoing message is only ever set.
on forwardedOriginal(theMessage)
    tell application "Mail"
        set originalSender to sender of theMessage
        set originalSubject to subject of theMessage
        set originalDate to (date sent of theMessage) as text
        set originalText to (content of theMessage) as text
    end tell
    set originalText to my replaceText(originalText, character id 65532, "")
    return "Begin forwarded message:" & linefeed & linefeed & "From: " & originalSender & linefeed & "Subject: " & originalSubject & linefeed & "Date: " & originalDate & linefeed & linefeed & originalText
end forwardedOriginal

-- Setting `content` also drops the forward's attachments, so they are copied
-- out first and added back. Each gets its own folder to keep its file name.
on saveAttachments(theMessage, attachmentDir)
    set savedPaths to {}
    set attachmentIndex to 0
    try
        tell application "Mail" to set attachmentRefs to mail attachments of theMessage
        repeat with attachmentRef in attachmentRefs
            set attachmentIndex to attachmentIndex + 1
            set attachmentFolder to attachmentDir & "/" & attachmentIndex
            do shell script "mkdir " & quoted form of attachmentFolder
            tell application "Mail"
                set attachmentPath to attachmentFolder & "/" & my replaceText((name of attachmentRef) as text, "/", "_")
                save attachmentRef in (POSIX file attachmentPath)
            end tell
            set end of savedPaths to attachmentPath
        end repeat
    on error errorMessage
        error "FORWARD_ATTACHMENT_FAILED: Could not copy an attachment of the original message, so nothing was forwarded. Forward without a body to keep it as is. " & errorMessage
    end try
    return savedPaths
end saveAttachments

on run argv
    set accountName to item 1 of argv
    set mailboxName to item 2 of argv
    set appleId to item 3 of argv
    set numericMessageId to my parseMessageID(appleId)
    set toRaw to item 4 of argv
    set forwardBody to item 5 of argv
    set senderRaw to item 6 of argv
    set sendNow to true
    if (count of argv) ≥ 7 then set sendNow to ((item 7 of argv) is not "false")
    set attachmentDir to ""
    if (count of argv) ≥ 8 then set attachmentDir to item 8 of argv
    set showDraft to true
    if (count of argv) ≥ 9 then set showDraft to ((item 9 of argv) is not "false")

    set listSeparator to ASCII character 29
    set fieldSeparator to ASCII character 31
    set recordSeparator to ASCII character 30
    set toList to my splitText(toRaw, listSeparator)

    set resolvedAccountLabel to ""
    set senderEmail to ""
    set senderString to ""

    tell application "Mail"
        -- Resolve concrete Mail objects and look the message up by id in one
        -- Apple event. Walking `id of` every message took minutes on a
        -- mailbox of a few thousand messages (issue #23 pattern, as in
        -- get_message.applescript).
        set sourceAccount to my requireSingleMatch((get every account whose name is accountName), "ACCOUNT_NOT_FOUND", "ACCOUNT_AMBIGUOUS")
        set sourceMailbox to my requireSingleMatch((get every mailbox of sourceAccount whose name is mailboxName), "MAILBOX_NOT_FOUND", "MAILBOX_AMBIGUOUS")
        try
            set targetMessage to (get first message of sourceMailbox whose id is numericMessageId)
        on error errorMessage number errorNumber
            if errorNumber is in {-1728, -1719} then error "MESSAGE_NOT_FOUND"
            error errorMessage number errorNumber
        end try
        if (id of targetMessage) is not numericMessageId then error "MESSAGE_ID_MISMATCH"

        if senderRaw is not "" then
            set matchedAccount to my resolveAccountBySender(senderRaw)
            set senderEmail to my emailForAccount(matchedAccount, senderRaw)
            set senderString to my senderStringForAccount(senderEmail, my fullNameForAccount(matchedAccount))
        end if

        set forwardText to ""
        set savedAttachments to {}
        if forwardBody is not "" then
            set forwardText to forwardBody & linefeed & linefeed & my forwardedOriginal(targetMessage)
            set savedAttachments to my saveAttachments(targetMessage, attachmentDir)
        end if

        set forwardMessage to forward targetMessage with opening window

        if forwardBody is not "" then
            set content of forwardMessage to forwardText
            repeat with attachmentPath in savedAttachments
                tell content of forwardMessage
                    make new attachment with properties {file name:(POSIX file (attachmentPath as text))} at after the last paragraph
                end tell
            end repeat
        end if


        set expectedTo to {}
        tell forwardMessage
            repeat with addressText in toList
                if (addressText as text) is not "" then
                    make new to recipient at end of to recipients with properties {address:addressText as text}
                    set end of expectedTo to addressText as text
                end if
            end repeat
        end tell
    end tell

    if senderRaw is not "" then
        set resolvedAccountLabel to my sanitizeText(my applySender(forwardMessage, senderRaw, senderEmail, senderString))
    end if

    set draftSaved to false
    set draftVisible to true
    tell application "Mail"
        if sendNow then
            set recipientCount to (count of to recipients of forwardMessage) + (count of cc recipients of forwardMessage) + (count of bcc recipients of forwardMessage)
            if recipientCount is 0 then error "NO_RECIPIENTS"
            my verifyRecipients((address of every to recipient of forwardMessage), expectedTo)
            my verifyRecipients((address of every cc recipient of forwardMessage), {})
            my verifyRecipients((address of every bcc recipient of forwardMessage), {})
            set sendResult to send forwardMessage
            try
                if class of sendResult is boolean and sendResult is false then error "SEND_NOT_CONFIRMED"
            on error number -2753
                -- Mail returned no result at all. That is not a refusal.
            end try
        else
            try
                save forwardMessage
                set draftSaved to true
            end try
            if draftSaved and not showDraft then
                -- Hide only a saved draft, and never close it. Closing the
                -- draft or its window while the save is still running
                -- deletes the draft.
                try
                    set visible of forwardMessage to false
                end try
            end if
            try
                set draftVisible to visible of forwardMessage
            end try
        end if

        set subjectText to ""
        try
            set subjectText to my sanitizeText(subject of forwardMessage)
        end try

        return my boolText(sendNow) & fieldSeparator & subjectText & fieldSeparator & resolvedAccountLabel & fieldSeparator & my boolText(draftVisible) & recordSeparator
    end tell
end run
