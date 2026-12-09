on applyMethods(targetPerson, rawText, kindName, fieldSeparator, recordSeparator)
    if rawText is "" then
        return
    end if
    set previousDelimiters to AppleScript's text item delimiters
    set AppleScript's text item delimiters to recordSeparator
    set rawItems to text items of rawText
    set AppleScript's text item delimiters to previousDelimiters
    repeat with rawItem in rawItems
        if rawItem is not "" then
            set AppleScript's text item delimiters to fieldSeparator
            set parts to text items of rawItem
            set AppleScript's text item delimiters to previousDelimiters
            if (count of parts) is less than 2 then
                set parts to {}
            end if
        else
            set parts to {}
        end if
        if (count of parts) is greater than or equal to 2 then
            set labelText to item 1 of parts
            set valueText to item 2 of parts
            if kindName is "phone" then
                tell application "Contacts"
                    make new phone at end of phones of targetPerson with properties {label:labelText, value:valueText}
                end tell
            else if kindName is "email" then
                tell application "Contacts"
                    make new email at end of emails of targetPerson with properties {label:labelText, value:valueText}
                end tell
            end if
        end if
    end repeat
end applyMethods

on run argv
    set firstNameArg to item 1 of argv
    set lastNameArg to item 2 of argv
    set organizationArg to item 3 of argv
    set phonesArg to item 4 of argv
    set emailsArg to item 5 of argv
    set noteArg to item 6 of argv
    set fieldSeparator to ASCII character 31
    set recordSeparator to ASCII character 30

    tell application "Contacts"
        set newPerson to make new person with properties {first name:firstNameArg, last name:lastNameArg}

        if organizationArg is not "" then
            set organization of newPerson to organizationArg
        end if

        if noteArg is not "" then
            set note of newPerson to noteArg
        end if

        my applyMethods(newPerson, phonesArg, "phone", fieldSeparator, recordSeparator)
        my applyMethods(newPerson, emailsArg, "email", fieldSeparator, recordSeparator)

        save

        set contactId to id of newPerson as text
        set fullName to name of newPerson as text
    end tell
    return my contact_result_json(contactId, fullName)
end run

on contact_result_json(contactId, fullName)
    return "{" & quote & "contact_id" & quote & ":" & my json_string(contactId) & "," & ¬
        quote & "name" & quote & ":" & my json_string(fullName) & "," & ¬
        quote & "created" & quote & ":true}"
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
