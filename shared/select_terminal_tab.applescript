-- Bring the Terminal tab on the terminal device given as the argument to the front.
-- When no tab is on it, nothing changes.
on run argv
	set wanted to item 1 of argv
	tell application "Terminal"
		repeat with theWindow in windows
			repeat with theTab in tabs of theWindow
				if tty of theTab is wanted then
					set miniaturized of theWindow to false
					set selected of theTab to true
					set index of theWindow to 1
					return
				end if
			end repeat
		end repeat
	end tell
end run
