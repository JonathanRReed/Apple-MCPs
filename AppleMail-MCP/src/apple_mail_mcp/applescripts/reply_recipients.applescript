on run argv
    set accountName to item 1 of argv
    set mailboxName to item 2 of argv
    set numericMessageId to (item 3 of argv) as integer
    set replyAll to (item 4 of argv) is "true"
    set fieldSeparator to ASCII character 31
    set AppleScript's text item delimiters to ASCII character 29
    set originalTo to {}
    set originalCc to {}
    set originalBcc to {}
    tell application "Mail"
        set accountsFound to every account whose name is accountName
        if (count of accountsFound) is not 1 then error "Cannot identify the source account"
        set mailboxesFound to every mailbox of (item 1 of accountsFound) whose name is mailboxName
        if (count of mailboxesFound) is not 1 then error "Cannot identify the source mailbox"
        set targetMessage to first message of (item 1 of mailboxesFound) whose id is numericMessageId
        set replyAddress to reply to of targetMessage
        if replyAddress is missing value or replyAddress is "" then set replyAddress to sender of targetMessage
        if replyAll then
            set originalTo to address of every to recipient of targetMessage
            set originalCc to address of every cc recipient of targetMessage
            set originalBcc to address of every bcc recipient of targetMessage
        end if
    end tell
    return (replyAddress as text) & fieldSeparator & (originalTo as text) & fieldSeparator & (originalCc as text) & fieldSeparator & (originalBcc as text)
end run
