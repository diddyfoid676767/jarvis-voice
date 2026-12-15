HEY JARVIS: SETUP AND TESTING
=============================
1. Copy the jarvis folder to the ThinkPad and double-click JARVIS-SETUP.cmd.
   (If Windows says "protected your PC": More info > Run anyway.)
   It installs everything, starts Jarvis on boot, and asks you to sign in to
   Claude once in a separate Chrome window.
2. The dashboard and Garmin helper (SETUP.cmd) should already be running.
   Jarvis shows its answers on the TV through that helper.
3. Try:  "Hey Jarvis" ... (beep) ... "what's the weather tomorrow"
   Other things to say: set a timer for ten minutes / how long is left on my
   timer / what time is it / what's on today / how many steps have I done /
   how did I sleep.
   Anything else (questions, searches, chatting) opens Claude's voice mode by
   Set "alwaysClaude": false to go back to quick local answers (time, weather, timers) and use Claude only for bigger questions.
   itself. Just talk. Jarvis tries to copy what Claude says onto the TV card.
   Say "Hey Jarvis" to close it (it also closes after 15 min).
4. Settings: C:\Dashboard\jarvis\jarvis-settings.json (no secrets in it).
   Log: C:\Dashboard\jarvis\jarvis.log
   Type-to-test without a mic:  C:\Dashboard\jarvis\venv\Scripts\python.exe jarvis.py --test
   Hours: Jarvis is awake 07:00-21:30 (change activeFrom / activeUntil), says good morning with the weather, and sleeps overnight. Timers still ring.
   To close a Claude chat by voice, say "end chat", "close chat", "stop chat" or "that is all" (change them with endPhrases).
   Updates: Jarvis checks GitHub every 5 minutes and at start-up, and installs new versions by itself (not while a Claude chat is open). Desktop button "Update Jarvis" does it on demand.
   Optional: set "autoDeleteChats": true to delete the Claude chat after each session (untested; if it fails, the chat just stays in your history).
   Project memory: set "claudeUrl" to your Jarvis project's new-chat address from claude.ai.
5. Too many false wake-ups? Raise wakeThreshold to 0.7. Not waking? Lower to 0.35.

MEMORY: Jarvis notes
Double-click "Jarvis notes" on the desktop (or open C:\Dashboard\jarvis\memory.txt) and type one fact per line.
Jarvis tells Claude these at the start of every chat, so it "remembers" them. Lines starting with # are ignored.
Keep it short.
