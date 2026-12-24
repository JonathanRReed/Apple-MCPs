use scripting additions

on run argv
	set targetNoteId to item 1 of argv
	set noteLocation to my find_note_location(targetNoteId)
	if noteLocation is missing value then
		return "{" & quote & "found" & quote & ":false}"
	end if
	set {accId, accName, fldId, fldName, n} to noteLocation
	return "{" & quote & "found" & quote & ":true," & quote & "note" & quote & ":" & my note_json(accId, accName, fldId, fldName, n, true) & "}"
end run

on find_note_location(targetNoteId)
	try
		tell application "Notes"
			set directNote to note id targetNoteId
			set directFolder to container of directNote
			set directFolderId to my safe_text(id of directFolder)
			repeat with acc in accounts
				set accountFolderIds to id of folders of acc
				repeat with accountFolderId in accountFolderIds
					considering case
						set folderMatches to (my safe_text(contents of accountFolderId)) is directFolderId
					end considering
					if folderMatches then
						return {my safe_text(id of acc), my safe_text(name of acc), directFolderId, my safe_text(name of directFolder), directNote}
					end if
				end repeat
			end repeat
		end tell
	end try
	tell application "Notes"
		repeat with acc in accounts
			set accName to my safe_text(name of acc)
			set accId to my safe_text(id of acc)
			repeat with fld in folders of acc
				set fldId to my safe_text(id of fld)
				set fldName to my safe_text(name of fld)
				set folderNoteIds to id of every note of fld
				repeat with i from 1 to count of folderNoteIds
					if my safe_text(item i of folderNoteIds) is targetNoteId then
						set candidateNote to note i of fld
						if my safe_text(id of candidateNote) is targetNoteId then return {accId, accName, fldId, fldName, candidateNote}
						repeat with n in notes of fld
							if my safe_text(id of n) is targetNoteId then return {accId, accName, fldId, fldName, n}
						end repeat
					end if
				end repeat
			end repeat
		end repeat
	end tell
	return missing value
end find_note_location

on note_json(accountId, accountName, folderId, folderName, noteRef, includeBody)
	set n to noteRef
	try
		tell application "Notes"
			set noteProperties to properties of noteRef
			get {id, name, body, plaintext, creation date, modification date, shared} of noteProperties
		end tell
		set n to noteProperties
	end try
	tell application "Notes" to set rawNoteId to id of n
	set noteId to my safe_text(rawNoteId)
	set titleText to ""
	set bodyHtml to ""
	set plainText to ""
	set bodyReadFailed to true
	set createdLocal to ""
	set modifiedLocal to ""
		set sharedValue to false
		try
			tell application "Notes" to set rawTitleText to name of n
			set titleText to my safe_text(rawTitleText)
		end try
	try
		tell application "Notes" to set rawBodyHtml to body of n
		if rawBodyHtml is not missing value then
			set bodyHtml to my safe_text(rawBodyHtml)
			set bodyReadFailed to (bodyHtml is "" and rawBodyHtml is not "")
		end if
	end try
	try
		tell application "Notes" to set rawPlainText to plaintext of n
		set plainText to my safe_text(rawPlainText)
	end try
	try
		tell application "Notes" to set rawCreatedDate to creation date of n
		set createdLocal to my local_iso_date(rawCreatedDate)
	end try
	try
		tell application "Notes" to set rawModifiedDate to modification date of n
		set modifiedLocal to my local_iso_date(rawModifiedDate)
	end try
		try
			tell application "Notes" to set sharedValue to shared of n
		end try
	-- null, not an empty list, when the names could not be read: the bridge then
	-- asks again, and refuses to rewrite a note that has attachments.
	set attachmentsJson to "null"
	try
		tell application "Notes" to set attachmentNames to name of every attachment of noteRef
		set attachmentItems to {}
		repeat with attachmentName in attachmentNames
			set end of attachmentItems to "{" & quote & "name" & quote & ":" & my json_string(my safe_text(contents of attachmentName)) & "}"
		end repeat
		set attachmentsJson to "[" & my join_list(attachmentItems, ",") & "]"
	end try
	return "{" & ¬
		quote & "note_id" & quote & ":" & my json_string(noteId) & "," & ¬
		quote & "title" & quote & ":" & my json_string(titleText) & "," & ¬
		quote & "account_id" & quote & ":" & my json_string(accountId) & "," & ¬
		quote & "account_name" & quote & ":" & my json_string(accountName) & "," & ¬
		quote & "folder_id" & quote & ":" & my json_string(folderId) & "," & ¬
		quote & "folder_name" & quote & ":" & my json_string(folderName) & "," & ¬
		quote & "created_local" & quote & ":" & my json_string(createdLocal) & "," & ¬
		quote & "modified_local" & quote & ":" & my json_string(modifiedLocal) & "," & ¬
			quote & "shared" & quote & ":" & my json_boolean(sharedValue) & "," & ¬
		quote & "attachment_count" & quote & ":0," & ¬
		quote & "plaintext" & quote & ":" & my json_string(plainText) & "," & ¬
		quote & "body_html" & quote & ":" & my json_string(bodyHtml) & "," & ¬
		quote & "body_read_failed" & quote & ":" & my json_boolean(bodyReadFailed) & "," & ¬
		quote & "attachments" & quote & ":" & attachmentsJson & "}"
end note_json

on local_iso_date(dateValue)
	-- The bridge turns this into an epoch. Asking NSDate here cost more than the rest of the script.
	return (dateValue as «class isot») as string
end local_iso_date

on safe_text(valueText)
	try
		return valueText as text
	on error
		return ""
	end try
end safe_text

on json_boolean(boolValue)
	if boolValue then
		return "true"
	end if
	return "false"
end json_boolean

on json_string(valueText)
	set backslash to "\\"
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

on join_list(itemList, delimiterText)
	if (count of itemList) is 0 then
		return ""
	end if
	set originalDelimiters to AppleScript's text item delimiters
	set AppleScript's text item delimiters to delimiterText
	set joinedText to itemList as text
	set AppleScript's text item delimiters to originalDelimiters
	return joinedText
end join_list
