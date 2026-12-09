on run argv
    set contactId to item 1 of argv

    tell application "Contacts"
        set targetPerson to missing value
        repeat with thePerson in every person
            if (id of thePerson) is contactId then
                -- Resolve the repeat variable now, before deleting its person.
                set targetPerson to contents of thePerson
                exit repeat
            end if
        end repeat
        if targetPerson is missing value then
            return my contact_result_json(contactId, false)
        end if

        delete targetPerson
        save
    end tell
    return my contact_result_json(contactId, true)
end run

on contact_result_json(contactId, wasDeleted)
    set deletedJson to "false"
    if wasDeleted then set deletedJson to "true"
    return "{" & quote & "contact_id" & quote & ":" & my json_string(contactId) & "," & ¬
        quote & "deleted" & quote & ":" & deletedJson & "}"
end contact_result_json

on json_string(valueText)
    set backslash to ASCII character 92
    set escapedText to my replace_text(valueText as text, backslash, backslash & backslash)
    set escapedText to my replace_text(escapedText, quote, backslash & quote)
    set escapedText to my replace_text(escapedText, return, backslash & "n")
    set escapedText to my replace_text(escapedText, linefeed, backslash & "n")
    set hexDigits to "0123456789abcdef"
    repeat with controlCode from 0 to 31
        if escapedText contains (character id controlCode) then
            set highDigit to character ((controlCode div 16) + 1) of hexDigits
            set lowDigit to character ((controlCode mod 16) + 1) of hexDigits
            set escapedText to my replace_text(escapedText, character id controlCode, backslash & "u00" & highDigit & lowDigit)
        end if
    end repeat
    return quote & escapedText & quote
end json_string

on replace_text(sourceText, findText, replaceText)
    set originalDelimiters to AppleScript's text item delimiters
    set AppleScript's text item delimiters to findText
    set sourceItems to text items of sourceText
    set AppleScript's text item delimiters to replaceText
    set resultText to sourceItems as text
    set AppleScript's text item delimiters to originalDelimiters
    return resultText
end replace_text
