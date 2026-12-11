on run argv
	set folderName to item 1 of argv
	set accountName to item 2 of argv
	set parentFolderId to item 3 of argv
	tell application "Notes"
		set targetAccount to account accountName
		set resolvedParentId to ""
		set resolvedParentName to ""
		if parentFolderId is not "" then
			set targetFolder to missing value
			repeat with fld in folders of targetAccount
				considering case
					set folderMatches to (my safe_text(id of fld)) is parentFolderId
				end considering
				if folderMatches then
					set targetFolder to fld
					exit repeat
				end if
			end repeat
			if targetFolder is missing value then
				error "Can't get folder '" & parentFolderId & "' in account '" & accountName & "'."
			end if
			set resolvedParentId to my safe_text(id of targetFolder)
			set resolvedParentName to my safe_text(name of targetFolder)
			set newFolder to make new folder at targetFolder with properties {name:folderName}
		else
			set newFolder to make new folder at targetAccount with properties {name:folderName}
		end if
		return "{" & quote & "folder" & quote & ":" & my folder_json(newFolder, targetAccount, resolvedParentId, resolvedParentName) & "}"
	end tell
end run

on folder_json(fld, acc, parentFolderId, parentFolderName)
	set folderId to my safe_text(id of fld)
	set folderName to my safe_text(name of fld)
	set accountId to my safe_text(id of acc)
	set accountName to my safe_text(name of acc)
	return "{" & quote & "folder_id" & quote & ":" & my json_string(folderId) & "," & quote & "name" & quote & ":" & my json_string(folderName) & "," & quote & "account_id" & quote & ":" & my json_string(accountId) & "," & quote & "account_name" & quote & ":" & my json_string(accountName) & "," & quote & "parent_folder_id" & quote & ":" & my nullable_json_string(parentFolderId) & "," & quote & "parent_folder_name" & quote & ":" & my nullable_json_string(parentFolderName) & "," & quote & "shared" & quote & ":false}"
end folder_json

on safe_text(valueText)
	try
		return valueText as text
	on error
		return ""
	end try
end safe_text

on nullable_json_string(valueText)
	if valueText is "" then
		return "null"
	end if
	return my json_string(valueText)
end nullable_json_string

on json_string(valueText)
	set backslash to ASCII character 92
	set escapedText to my replace_text(valueText as text, backslash, backslash & backslash)
	set escapedText to my replace_text(escapedText, quote, backslash & quote)
	set escapedText to my replace_text(escapedText, return, backslash & "n")
	set escapedText to my replace_text(escapedText, linefeed, backslash & "n")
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
