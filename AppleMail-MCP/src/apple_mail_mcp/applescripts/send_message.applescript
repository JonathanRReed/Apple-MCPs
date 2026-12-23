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

on run argv
    set toRaw to item 1 of argv
    set ccRaw to item 2 of argv
    set bccRaw to item 3 of argv
    set subjectText to item 4 of argv
    set bodyText to item 5 of argv
    set attachmentRaw to item 6 of argv
    set senderRaw to item 7 of argv

    set fieldSeparator to ASCII character 31
    set recordSeparator to ASCII character 30
    set listSeparator to ASCII character 29
    set toList to my splitText(toRaw, listSeparator)
    set ccList to my splitText(ccRaw, listSeparator)
    set bccList to my splitText(bccRaw, listSeparator)
    set attachmentList to my splitText(attachmentRaw, listSeparator)

    set resolvedAccountLabel to ""
    set senderEmail to ""
    set senderString to ""

    tell application "Mail"
        set forceVisible to false
        if senderRaw is not "" then
            set forceVisible to true
        end if
        if senderRaw is not "" then
            set matchedAccount to my resolveAccountBySender(senderRaw)
            set senderEmail to my emailForAccount(matchedAccount, senderRaw)
            set senderString to my senderStringForAccount(senderEmail, my fullNameForAccount(matchedAccount))
        end if

        set expectedTo to {}
        set expectedCc to {}
        set expectedBcc to {}
        set newMessage to make new outgoing message with properties {visible:forceVisible, subject:subjectText, content:bodyText}
        tell newMessage
            repeat with addressText in toList
                if (addressText as text) is not "" then
                    make new to recipient at end of to recipients with properties {address:addressText as text}
                    set end of expectedTo to addressText as text
                end if
            end repeat
            repeat with addressText in ccList
                if (addressText as text) is not "" then
                    make new cc recipient at end of cc recipients with properties {address:addressText as text}
                    set end of expectedCc to addressText as text
                end if
            end repeat
            repeat with addressText in bccList
                if (addressText as text) is not "" then
                    make new bcc recipient at end of bcc recipients with properties {address:addressText as text}
                    set end of expectedBcc to addressText as text
                end if
            end repeat
            repeat with attachmentPath in attachmentList
                if (attachmentPath as text) is not "" then
                    make new attachment with properties {file name:(POSIX file (attachmentPath as text))} at after the last paragraph
                end if
            end repeat
        end tell
    end tell

    if senderRaw is not "" then
        set resolvedAccountLabel to my sanitizeText(my applySender(newMessage, senderRaw, senderEmail, senderString))
    end if

    tell application "Mail"
        set recipientCount to (count of to recipients of newMessage) + (count of cc recipients of newMessage) + (count of bcc recipients of newMessage)
        if recipientCount is 0 then error "NO_RECIPIENTS"
        my verifyRecipients((address of every to recipient of newMessage), expectedTo)
        my verifyRecipients((address of every cc recipient of newMessage), expectedCc)
        my verifyRecipients((address of every bcc recipient of newMessage), expectedBcc)
        set sendResult to send newMessage
        try
            if class of sendResult is boolean and sendResult is false then error "SEND_NOT_CONFIRMED"
        on error number -2753
            -- Mail returned no result at all. That is not a refusal.
        end try
    end tell
    return "true" & fieldSeparator & my sanitizeText(subjectText) & fieldSeparator & resolvedAccountLabel & recordSeparator
end run
