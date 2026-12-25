use scripting additions

on run argv
	set accountFilter to ""
	set folderFilter to ""
	if (count of argv) > 0 then set accountFilter to item 1 of argv
	if (count of argv) > 1 then set folderFilter to item 2 of argv
	set jsonItems to {}
	set storeColumns to missing value
	tell application "Notes"
		set accountIds to id of every account
		set accountNames to name of every account
		set folderIds to id of every folder of every account
		set folderNames to name of every folder of every account
		if accountFilter is "" and folderFilter is "" then
			set storeColumns to my note_columns(a reference to every folder of every account)
			if (id of every folder of every account) is not folderIds then set storeColumns to missing value
		end if
	end tell
	repeat with a from 1 to count of accountIds
		set accName to my safe_text(item a of accountNames)
		set accId to my safe_text(item a of accountIds)
		if accountFilter is "" or accName is accountFilter then
			set accountColumns to my pick(storeColumns, a)
			if accountColumns is missing value and folderFilter is "" then
				tell application "Notes" to set accountColumns to my note_columns(a reference to every folder of account id (item a of accountIds))
			end if
			repeat with f from 1 to count of item a of folderIds
				set fldId to my safe_text(item f of item a of folderIds)
				if folderFilter is "" or fldId is folderFilter then
					set fldName to my safe_text(item f of item a of folderNames)
					set folderItems to my note_records(accId, accName, fldId, fldName, my pick(accountColumns, f))
					if folderItems is missing value then
						tell application "Notes" to set fld to folder id (item f of item a of folderIds) of account id (item a of accountIds)
						set folderItems to my folder_notes_json(accId, accName, fldId, fldName, fld)
					end if
					if folderItems is not {} then set end of jsonItems to my join_list(folderItems, ",")
				end if
			end repeat
		end if
	end repeat
	return "{" & quote & "items" & quote & ":[" & my join_list(jsonItems, ",") & "]}"
end run

on folder_notes_json(accountId, accountName, folderId, folderName, fld)
	set folderItems to my note_records(accountId, accountName, folderId, folderName, my note_columns(fld))
	if folderItems is not missing value then return folderItems
	set folderItems to {}
	tell application "Notes"
		repeat with n in notes of fld
			set end of folderItems to my note_json(accountId, accountName, folderId, folderName, n)
		end repeat
	end tell
	return folderItems
end folder_notes_json

on note_columns(noteSource)
	-- Read each property for every note of the source in one Apple Event. An
	-- event costs about the same for one note as for all of them, so the source
	-- is every folder of every account when it can be, and the values come back
	-- nested the same way. The id list is read again at the end; if the notes
	-- changed in between, the columns may not line up, so retry.
	repeat 3 times
		try
			tell application "Notes"
				set noteIds to id of every note of noteSource
				set noteTitles to name of every note of noteSource
				set notePlainTexts to plaintext of every note of noteSource
				set noteCreatedDates to creation date of every note of noteSource
				set noteModifiedDates to modification date of every note of noteSource
				set noteSharedValues to shared of every note of noteSource
				set noteAttachmentIds to id of every attachment of every note of noteSource
				set noteIdsAfter to id of every note of noteSource
			end tell
			considering case
				set idsStable to noteIdsAfter = noteIds
			end considering
			if idsStable then return {noteIds, noteTitles, notePlainTexts, noteCreatedDates, noteModifiedDates, noteSharedValues, noteAttachmentIds}
		end try
	end repeat
	return missing value
end note_columns

on pick(nestedColumns, position)
	-- The part of each nested column that belongs to one account or folder.
	if nestedColumns is missing value then return missing value
	try
		-- AppleScript copies a list each time it reads an item from a variable, but not from a property.
		script fast
			property allColumns : nestedColumns
		end script
		set picked to {}
		repeat with i from 1 to count of nestedColumns
			set end of picked to item position of item i of fast's allColumns
		end repeat
		return picked
	end try
	return missing value
end pick

on note_records(accountId, accountName, folderId, folderName, columns)
	-- The JSON records for one folder, or missing value when its columns do not line up.
	if columns is missing value then return missing value
	script fast
		property noteIds : item 1 of columns
		property noteTitles : item 2 of columns
		property notePlainTexts : item 3 of columns
		property noteCreatedDates : item 4 of columns
		property noteModifiedDates : item 5 of columns
		property noteSharedValues : item 6 of columns
		property noteAttachmentIds : item 7 of columns
		property folderItems : {}
	end script
	set noteCount to count of fast's noteIds
	repeat with noteColumn in columns
		if (count of noteColumn) is not noteCount then return missing value
	end repeat
	repeat with i from 1 to noteCount
		set end of fast's folderItems to my note_json_from_values(accountId, accountName, folderId, folderName, item i of fast's noteIds, item i of fast's noteTitles, item i of fast's notePlainTexts, item i of fast's noteCreatedDates, item i of fast's noteModifiedDates, item i of fast's noteSharedValues, item i of fast's noteAttachmentIds)
	end repeat
	return fast's folderItems
end note_records

on note_json_from_values(accountId, accountName, folderId, folderName, rawNoteId, rawTitleText, rawPlainText, rawCreatedDate, rawModifiedDate, rawSharedValue, rawAttachmentIds)
	set noteId to my safe_text(rawNoteId)
	set titleText to ""
	set plainText to ""
	set createdLocal to ""
	set modifiedLocal to ""
	set sharedValue to false
	set attachmentCount to 0
	try
		set titleText to my safe_text(rawTitleText)
	end try
	try
		set plainText to my safe_text(rawPlainText)
	end try
	try
		set createdLocal to my local_iso_date(rawCreatedDate)
	end try
	try
		set modifiedLocal to my local_iso_date(rawModifiedDate)
	end try
	try
		set sharedValue to rawSharedValue
	end try
	try
		set attachmentCount to count of rawAttachmentIds
	end try
	return my note_record_json(accountId, accountName, folderId, folderName, noteId, titleText, plainText, createdLocal, modifiedLocal, sharedValue, attachmentCount)
end note_json_from_values

on note_json(accountId, accountName, folderId, folderName, n)
	tell application "Notes" to set rawNoteId to id of n
	set noteId to my safe_text(rawNoteId)
	set titleText to ""
	set plainText to ""
	set createdLocal to ""
	set modifiedLocal to ""
		set sharedValue to false
		set attachmentCount to 0
		try
			tell application "Notes" to set rawTitleText to name of n
			set titleText to my safe_text(rawTitleText)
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
	try
		tell application "Notes" to set attachmentCount to count of attachments of n
	end try
	return my note_record_json(accountId, accountName, folderId, folderName, noteId, titleText, plainText, createdLocal, modifiedLocal, sharedValue, attachmentCount)
end note_json

on note_record_json(accountId, accountName, folderId, folderName, noteId, titleText, plainText, createdLocal, modifiedLocal, sharedValue, attachmentCount)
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
		quote & "attachment_count" & quote & ":" & attachmentCount & "," & ¬
		quote & "plaintext" & quote & ":" & my json_string(plainText) & "}"
end note_record_json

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
