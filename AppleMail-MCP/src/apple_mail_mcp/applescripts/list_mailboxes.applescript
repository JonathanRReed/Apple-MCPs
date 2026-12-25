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

on accountIds()
    tell application "Mail" to return (get id of every account)
end accountIds

on accountName(accountId)
    tell application "Mail" to return (get name of account id accountId)
end accountName

-- One request for all names of an account. A request for each mailbox takes three times as long.
on mailboxNames(accountId)
    tell application "Mail" to return (get name of every mailbox of account id accountId)
end mailboxNames

on listMailboxes(requestedAccount)
    set fieldSeparator to ASCII character 31
    set recordSeparator to ASCII character 30
    set rows to {}

    repeat with accountId in my accountIds()
        set theName to my accountName(contents of accountId)
        if requestedAccount is "" or theName is requestedAccount then
            repeat with mailboxName in my mailboxNames(contents of accountId)
                set end of rows to my sanitizeText(theName) & fieldSeparator & my sanitizeText(contents of mailboxName)
            end repeat
        end if
    end repeat

    return my joinText(rows, recordSeparator)
end listMailboxes

on run argv
    set requestedAccount to ""
    if (count of argv) > 0 then
        set requestedAccount to item 1 of argv
    end if
    return my listMailboxes(requestedAccount)
end run
