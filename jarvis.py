# Jarvis: a "Hey Jarvis" voice assistant for the bedroom TV dashboard.
# ---------------------------------------------------------------------
# Runs quietly on the ThinkPad. Listens for "Hey Jarvis" (openWakeWord),
# understands what you say offline (Vosk), answers out loud (Windows voice),
# and shows the answer on the TV dashboard through the local helper
# (POST http://localhost:8765/jarvis).
#
# Settings: jarvis-settings.json next to this file (no secrets in there).
# Log: jarvis.log next to this file.

import datetime as dt
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(HERE, "jarvis.log")

DEFAULTS = {
    "name": "Eli",
    "placeName": "Yarraville",
    "latitude": -37.815,
    "longitude": 144.889,
    "helperUrl": "http://localhost:8765",
    "timetableFile": "C:\\Dashboard\\timetable.json",
    "wakeThreshold": 0.5,
    "micDevice": None,          # None = Windows default microphone, or part of the mic's name
    "voice": "",                # e.g. "George" or "James"; empty = pick a British/Aussie voice if there is one
    "voiceRate": 0,             # -10 (slow) .. 10 (fast)
    "listenSeconds": 7,
    "showSeconds": 12,
    "quietHours": False,          # True = use the activeFrom/activeUntil times below (Jarvis sleeps overnight). False = always listening.
    "activeFrom": "00:00",        # Jarvis wakes up (and gives a morning hello). Quiet hours are off for now: 00:00 to 24:00 = always listening.
    "activeUntil": "24:00",       # Put "21:30" here and "07:00" above to bring back the nightly quiet hours (timers still ring)
    "morningHello": True,
    "prepareAhead": True,         # set up the next chat (intro message) in the hidden window so "Hey Jarvis" is quick
    "autoMemory": True,           # after each chat, ask Claude for lasting facts and save them to memory.txt
    "deleteChats": True,          # delete the chat Jarvis opened when it closes (best effort; if it fails the chat just stays in history)
    "persona": ("You are Jarvis, Eli's voice assistant on a TV in their bedroom in Yarraville, Melbourne. "
                "Eli is a student at Westbourne Grammar School starting Year 12 (VCE) in 2027. "
                "Eli talks out loud and you reply out loud: keep answers to one to three plain spoken sentences, "
                "no lists or markdown. Personality: calm, dry, polite, quietly witty, like a well-mannered British butler. "
                "Use Australian context (Melbourne time, Celsius, kilometres, AUD, Australian spelling). "
                "Search the web for anything current. For study help, explain simply first and guide rather than just giving answers. "
                "Jarvis handles music, volume, showing pages or pictures on the TV, pausing the chat and laptop tasks by itself, outside this chat. "
                "When I ask for any of those, just say 'On it.' or 'Of course.' and do not say you cannot do it. "
                "Reply to this message with just: At your service."),
    "newThreadEachTime": False,   # only for project pages that have a "+" new-thread button (voice mode isn't available inside threads)
    "endPhrases": ["goodbye for now", "end chat"],   # say this to close Claude's chat (fixed in the code, whatever the settings file says)
    "claudeIdleSeconds": 150,      # the chat ends by itself after this much quiet (nobody talking)
    "claudeGraceSeconds": 25,     # but never in the first moments after it opens
    "picturesEnabled": False,     # Jarvis's own picture search is off; pictures and "show me" jobs go to the Claude app
    "claudeJudgesHandOff": False, # off: only requests that start like a laptop job (open, find, create ...) go to the Claude app
    "autoHandOff": True,          # Claude says "Passing that to the Claude app" for laptop jobs and Jarvis sends it to the desktop app
    "laptopControl": True,        # "on the laptop, ..." hands tasks to Claude Code on this laptop (needs it installed + signed in)
    "controlMaxMinutes": 10,
    "spotifyInPanel": True,       # songs play in the dashboard's player panel (needs the Spotify keys set up); False = the Spotify app
    "wakeGreeting": False,         # Jarvis says a different greeting with your name each time
    "wakeChime": True,            # the sound when it hears "Hey Jarvis"
    "chimeVolume": 0.85,           # 0 = silent, 1 = loud. The "Hey Jarvis" sound.
    "alwaysClaude": True,         # every "Hey Jarvis" opens Claude's voice mode (consistent voice)
    "claudeVoice": True,          # hand bigger questions to Claude's voice mode (no API key needed)
    "claudeUrl": "https://claude.ai/new",   # a brand-new chat every time (voice mode needs the normal Claude chat page)
    "claudeWindow": "offscreen",  # where Claude's window sits during a chat: "offscreen" (the TV shows the dashboard), "maximized" (old behaviour)
    "claudeMaxMinutes": 15,       # Claude's window closes by itself after this long
    "chromePath": "",             # leave empty to find Chrome automatically
}


def log(msg):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        if os.path.getsize(LOG_FILE) > 2_000_000:
            os.replace(LOG_FILE, LOG_FILE + ".old")
    except OSError:
        pass


def load_settings():
    s = dict(DEFAULTS)
    path = os.path.join(HERE, "jarvis-settings.json")
    try:
        with open(path, encoding="utf-8-sig") as f:
            s.update(json.load(f))
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"Couldn't read jarvis-settings.json ({e}); using defaults")
    return s


S = load_settings()
UA = {"User-Agent": "JarvisHomeDashboard/1.0 (personal use)"}


MEMORY_FILE = os.path.join(HERE, "memory.txt")
MEMORY_TEMPLATE = """# Jarvis notes. One fact per line. Jarvis tells Claude these at the start of every chat.
# Lines starting with # are ignored. Keep it short (a few lines): longer notes use more of your Claude allowance.
# Examples:
# Favourite AFL team: Western Bulldogs
# Usually catches the train from Yarraville station
"""


def load_memory(limit=1200):
    try:
        if not os.path.exists(MEMORY_FILE):
            with open(MEMORY_FILE, "w", encoding="utf-8") as f:
                f.write(MEMORY_TEMPLATE)
            return ""
        with open(MEMORY_FILE, encoding="utf-8-sig") as f:
            lines = [ln.strip() for ln in f if ln.strip() and not ln.strip().startswith("#")]
        return " ".join(lines)[:limit]
    except Exception as e:
        log(f"Couldn't read memory.txt: {e!r}")
        return ""


AUTO_MARK = "# --- notes Jarvis added by itself (you can edit or delete these) ---"


def add_auto_notes(new_notes, keep=20):
    """Appends facts under the auto marker, skipping duplicates and keeping the newest `keep`."""
    try:
        load_memory()  # makes sure the file exists
        with open(MEMORY_FILE, encoding="utf-8-sig") as f:
            text = f.read()
        head, _, tail = text.partition(AUTO_MARK)
        old = [ln.strip() for ln in tail.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        have = {re.sub(r"\W+", " ", ln).strip().lower() for ln in old}
        added = []
        for n in new_notes:
            key = re.sub(r"\W+", " ", n).strip().lower()
            if key and key not in have:
                have.add(key); old.append(n); added.append(n)
        old = old[-keep:]
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            f.write(head.rstrip() + "\n\n" + AUTO_MARK + "\n" + "\n".join(old) + "\n")
        return added
    except Exception as e:
        log(f"Couldn't save notes: {e!r}")
        return []


def get_json(url, timeout=8):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


_TLS_PREF = [None]


def secure_read(req, timeout=10):
    """Reads a web request even when Python doesn't trust the site's certificate (seen on some laptops):
    tries Python's normal store, then the certifi bundle, then Windows itself (PowerShell), which fetches missing certificates."""
    import ssl
    last = None
    ctxs = [None]
    try:
        import certifi
        ctxs.append(ssl.create_default_context(cafile=certifi.where()))
    except Exception:
        pass
    if _TLS_PREF[0] is not None and _TLS_PREF[0] < len(ctxs):
        ctxs.insert(0, ctxs.pop(_TLS_PREF[0]))      # start with what worked last time
    for ctx in ctxs:
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                data = r.read()
                _TLS_PREF[0] = 0 if ctx is None else 1
                return data
        except Exception as e:
            last = e
            if "CERTIFICATE" not in str(e).upper() and "SSL" not in str(e).upper():
                raise
    # last resort: Windows' own web client
    import subprocess, base64
    spec = {"url": req.full_url, "method": req.get_method(), "headers": {k: v for k, v in req.header_items()},
            "body": (req.data or b"").decode("utf-8")}
    env = dict(os.environ, JARVIS_REQ=base64.b64encode(json.dumps(spec).encode()).decode())
    ps = ("[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; "
          "$s = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:JARVIS_REQ)) | ConvertFrom-Json; "
          "$h = @{}; $s.headers.PSObject.Properties | ForEach-Object { if ($_.Name -ne 'Content-type' -and $_.Name -ne 'Content-Type') { $h[$_.Name] = $_.Value } }; "
          "$ct = $s.headers.'Content-type'; if (-not $ct) { $ct = $s.headers.'Content-Type' }; "
          "$a = @{ UseBasicParsing = $true; Uri = $s.url; Method = $s.method; Headers = $h; TimeoutSec = 20 }; "
          "if ($s.body) { $a.Body = $s.body; if ($ct) { $a.ContentType = $ct } }; "
          "[Console]::OutputEncoding = [Text.Encoding]::UTF8; (Invoke-WebRequest @a).Content")
    p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], capture_output=True,
                       timeout=40, env=env, creationflags=0x08000000)
    if p.returncode != 0 or not p.stdout.strip():
        raise RuntimeError(f"web request failed: {last}")
    return p.stdout


# ------------------------------------------------------------------ TV display
class Display:
    """Sends Jarvis's state to the dashboard helper. Never blocks Jarvis."""

    def __init__(self):
        self.lock = threading.Lock()
        self.id = int(time.time())  # always goes up, even after a restart
        self.latest = None
        self.wake = threading.Event()
        self.timers = []  # list of dicts {label, endsAt(datetime)}
        self.panel_playing = False
        self.panel = {"id": int(time.time()), "kind": "none", "uri": "", "url": "", "title": "", "command": "close"}
        threading.Thread(target=self._sender, daemon=True).start()

    def show(self, state, heard="", title="", text="", icon="", seconds=None, mode="", images=None, control=None):
        with self.lock:
            self.id += 1
            self.latest = {
                "id": self.id, "state": state, "heard": heard, "title": title,
                "text": text, "icon": icon, "mode": mode, "images": images or [], "control": control or "",   # mode: only used by state "chat" (listening / thinking / speaking)
                "showSeconds": seconds or S["showSeconds"],
                "panel": dict(self.panel),    # the player panel on the dashboard; it only reacts when panel.id changes
                "timers": [{"label": t["label"], "endsAt": t["endsAt"].isoformat(timespec="seconds")}
                           for t in self.timers],
            }
        self.wake.set()

    def set_panel(self, command, kind="", uri="", url="", title="", artist="", art=""):
        """Tells the dashboard's player panel what to do: open / playpause / next / prev / volup / voldown / mute / close."""
        with self.lock:
            self.panel = {"id": self.panel["id"] + 1, "kind": kind or self.panel.get("kind", "none"), "uri": uri, "url": url,
                          "title": title, "artist": artist, "art": art, "command": command}
            if command in ("open", "now"):
                self.panel_playing = True
            elif command == "playpause":
                self.panel_playing = not getattr(self, "panel_playing", False)
            elif command == "close":
                self.panel_playing = False
            if command == "close":
                self.panel["kind"] = "none"
            self.id += 1
            base = self.latest or {"state": "idle", "heard": "", "title": "", "text": "", "icon": "", "mode": "", "images": [],
                                   "control": "", "showSeconds": S["showSeconds"], "timers": []}
            self.latest = {**base, "id": self.id, "panel": dict(self.panel)}
        self.wake.set()
        log(f"Panel: {command} {kind} {uri or url}".strip())

    def _sender(self):
        url = S["helperUrl"].rstrip("/") + "/jarvis"
        while True:
            self.wake.wait()
            self.wake.clear()
            for attempt in range(4):
                with self.lock:
                    body = json.dumps(self.latest).encode("utf-8")
                try:
                    req = urllib.request.Request(url, data=body, method="POST",
                                                 headers={"Content-Type": "application/json; charset=utf-8"})
                    urllib.request.urlopen(req, timeout=2).read()
                    break
                except Exception as e:
                    if attempt == 3:
                        log(f"Couldn't reach the dashboard helper: {e}")
                    if self.wake.wait(1.5):  # a newer state arrived; send that instead
                        self.wake.clear()


DISPLAY = Display()


# ------------------------------------------------------------------ voice out
class Voice:
    def __init__(self):
        self.lock = threading.Lock()
        self.speaking = threading.Event()

    def _voice(self):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        v = win32com.client.Dispatch("SAPI.SpVoice")
        try:
            voices = [v.GetVoices().Item(i) for i in range(v.GetVoices().Count)]
            names = [x.GetDescription() for x in voices]
            want = S["voice"].lower()
            pick = None
            for i, n in enumerate(names):
                if want and want in n.lower():
                    pick = i
                    break
            if pick is None:
                if want:
                    log(f"Voice '{S['voice']}' isn't installed here")
                for pref in ("george", "ryan", "james", "richard", "david", "mark", "guy", "male", "en-gb", "united kingdom"):
                    pick = next((i for i, n in enumerate(names) if pref in n.lower()), None)
                    if pick is not None:
                        break
            if pick is not None:
                v.Voice = voices[pick]
            if not getattr(Voice, "_logged", False):
                Voice._logged = True
                log(f"Voices on this laptop: {names}. Using: {names[pick] if pick is not None else 'default'}")
            v.Rate = int(S["voiceRate"])
        except Exception as e:
            log(f"Voice choice: {e}")
        return v

    def say(self, text):
        log(f"Jarvis: {text}")
        with self.lock:
            self.speaking.set()
            try:
                self._voice().Speak(text)
            except Exception as e:
                log(f"Couldn't speak: {e}")
            finally:
                self.speaking.clear()


VOICE = Voice()

_last_greeting = [""]


def pick_greeting():
    """A short butler-style greeting using the name, different each time and fitting the time of day."""
    import random
    n = S["name"]
    h = dt.datetime.now().hour
    part = "Good morning" if h < 12 else ("Good afternoon" if h < 17 else "Good evening")
    options = [f"{part}, {n}.", f"At your service, {n}.", f"Yes, {n}?", f"I'm listening, {n}.",
               f"Right here, {n}.", f"How may I help, {n}?", f"{part}, {n}. What can I do for you?",
               f"Ready when you are, {n}.", f"Go ahead, {n}.", f"At your disposal, {n}.",
               f"Hello again, {n}.", f"Always a pleasure, {n}.", f"What do you need, {n}?", f"Standing by, {n}."]
    options = [o for o in options if o != _last_greeting[0]]
    choice = random.choice(options)
    _last_greeting[0] = choice
    return choice



_CHIMES = {}


def _make_chime(notes, volume):
    """Builds a soft, bell-like chime as WAV bytes. notes = [(frequency_hz, start_s, length_s), ...]"""
    import io, math, struct, wave
    rate = 22050
    total = max(st + ln for _, st, ln in notes) + 0.1
    n = int(rate * total)
    mix = [0.0] * n
    for freq, st, ln in notes:
        i0 = int(st * rate)
        for i in range(int(ln * rate)):
            t = i / rate
            if i0 + i >= n:
                break
            env = min(1.0, t / 0.008) * math.exp(-4.5 * t / ln * 1.0)
            tone = math.sin(2 * math.pi * freq * t) + 0.35 * math.sin(2 * math.pi * freq * 2 * t) + 0.12 * math.sin(2 * math.pi * freq * 3 * t)
            mix[i0 + i] += env * tone
    peak = max(1e-9, max(abs(x) for x in mix))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, x / peak * volume)) * 32767)) for x in mix))
    return buf.getvalue()


def _chime_notes(kind):
    """Bright, clear notes (laptop speakers are weak at low pitch): wake rises in three steps, done falls."""
    if kind == "wake":
        return [(784.0, 0.0, 0.40), (1046.5, 0.14, 0.45), (1568.0, 0.28, 0.75)]
    return [(1318.5, 0.0, 0.40), (1046.5, 0.14, 0.45), (784.0, 0.28, 0.70)]


def chime_prepare(kind):
    vol = float(S["chimeVolume"])
    if vol > 0 and kind not in _CHIMES:
        notes = _chime_notes(kind)
        _CHIMES[kind] = _make_chime(notes, vol)


def chime(kind="wake"):
    """wake = soft rising two-note chime; done = soft falling chime; alarm = louder, for timers."""
    try:
        import winsound
        vol = float(S["chimeVolume"])
        if kind == "alarm":
            for _ in range(3):
                winsound.Beep(988, 200); winsound.Beep(1319, 300); time.sleep(0.15)
            return
        if vol <= 0:
            return
        if kind not in _CHIMES:
            notes = _chime_notes(kind)
            _CHIMES[kind] = _make_chime(notes, vol)
        winsound.PlaySound(_CHIMES[kind], winsound.SND_MEMORY | winsound.SND_ASYNC)
    except Exception:
        pass


# ------------------------------------------------------------------ words -> numbers
UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
UNITS.update({"a": 1, "an": 1, "couple": 2})
TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}


def words_to_number(words):
    """'twenty five' -> 25, 'one hundred and five' -> 105, '90' -> 90. Returns None if no number."""
    total, cur, seen = 0, 0, False
    for w in words:
        if w.isdigit():
            cur += int(w); seen = True
        elif w in UNITS:
            cur += UNITS[w]; seen = True
        elif w in TENS:
            cur += TENS[w]; seen = True
        elif w == "hundred" and seen:
            cur = max(cur, 1) * 100
        elif w == "and" and seen:
            continue
        elif w == "half" and seen:
            cur += 0.5
        else:
            if seen:
                break
    return (total + cur) if seen else None


def parse_duration(text):
    """'five minutes', 'an hour and a half', 'ninety seconds', 'half an hour' -> seconds"""
    t = text.replace("-", " ")
    if re.search(r"\bhalf an? hour\b", t):
        return 1800
    secs = 0
    for m in re.finditer(r"((?:[\w]+\s+){0,4}?)(hours?|minutes?|mins?|seconds?|secs?)\b", t):
        n = words_to_number(m.group(1).split()[-4:])
        if n is None:
            continue
        unit = m.group(2)
        secs += n * (3600 if unit.startswith("hour") else 60 if unit.startswith("min") else 1)
    if secs and re.search(r"\band a half\b", t):
        secs += 1800 if "hour" in t else 30
    return int(secs) or None


# ------------------------------------------------------------------ skills
WMO = [(0, "☀️", "clear"), (2, "🌤️", "mostly clear"), (3, "☁️", "cloudy"), (48, "🌫️", "foggy"),
       (57, "🌦️", "drizzly"), (67, "🌧️", "rainy"), (77, "🌨️", "snowy"), (82, "🌧️", "showery"),
       (86, "🌨️", "snow showers"), (99, "⛈️", "stormy")]


def wmo(code):
    for top, icon, word in WMO:
        if code <= top:
            return icon, word
    return "⛈️", "stormy"


def say_time(n):
    h = n.hour % 12 or 12
    return f"{h}:{n.minute:02d} {'am' if n.hour < 12 else 'pm'}"


DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def which_day(text):
    today = dt.date.today()
    if "tomorrow" in text:
        return today + dt.timedelta(days=1), "Tomorrow"
    for i, d in enumerate(DAYS):
        if d in text:
            ahead = (i - today.weekday()) % 7
            return today + dt.timedelta(days=ahead), d.capitalize()
    return today, "Today"


def skill_weather(text, heard):
    day, label = which_day(text)
    d = get_json("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": S["latitude"], "longitude": S["longitude"], "timezone": "auto", "forecast_days": 7,
        "current": "temperature_2m,apparent_temperature,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}))
    i = d["daily"]["time"].index(day.isoformat()) if day.isoformat() in d["daily"]["time"] else 0
    icon, word = wmo(d["daily"]["weather_code"][i])
    hi = round(d["daily"]["temperature_2m_max"][i]); lo = round(d["daily"]["temperature_2m_min"][i])
    rain = d["daily"]["precipitation_probability_max"][i]
    if label == "Today":
        c = d["current"]
        icon, now_word = wmo(c["weather_code"])
        spoken = (f"Currently {round(c['temperature_2m'])} degrees and {now_word} in {S['placeName']}, "
                  f"though it feels like {round(c['apparent_temperature'])}. A high of {hi} today, with a {rain} percent chance of rain.")
        shown = f"Now {round(c['temperature_2m'])}° · feels {round(c['apparent_temperature'])}°\nHigh {hi}° · Low {lo}°\nRain {rain}%"
    else:
        spoken = f"{label} should be {word}, with a high of {hi}, a low of {lo}, and a {rain} percent chance of rain."
        shown = f"{word.capitalize()}\nHigh {hi}° · Low {lo}°\nRain {rain}%"
    return spoken, f"Weather · {label}", shown, icon


def skill_schedule(text, heard):
    day, label = which_day(text)
    path = S["timetableFile"]
    if not os.path.exists(path):
        return ("I'm afraid your timetable hasn't been set up yet. Once your schedule is in, I'll gladly read it out.",
                "Timetable", "Not set up yet", "📅")
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    lessons = data if isinstance(data, list) else data.get("timetable", data.get("lessons", []))
    dow = (day.weekday() + 1) % 7  # dashboard uses 0 = Sunday, 1 = Monday
    todays = sorted((l for l in lessons if not l.get("days") or dow in l["days"]), key=lambda l: l["start"])
    if not todays:
        return f"Nothing scheduled {label.lower()}. A rare luxury, if I may say so.", f"Timetable · {label}", "Nothing on 🎉", "📅"
    def t12(hhmm):
        h, m = map(int, hhmm.split(":"))
        return say_time(dt.time(h, m))
    lines = [f"{t12(l['start'])}  {l['title']}" + (f" · {l['room']}" if l.get("room") else "") for l in todays]
    spoken = f"{label} you have, " + ", ".join(f"{l['title']} at {t12(l['start'])}" for l in todays[:6]) + "."
    return spoken, f"Timetable · {label}", "\n".join(lines[:6]), "📅"


def skill_watch(text, heard):
    h = get_json(S["helperUrl"].rstrip("/") + "/health", timeout=10)
    steps, sleep, hr = h.get("steps"), h.get("sleepMinutes"), h.get("restingHr")
    parts, lines = [], []
    want_all = not any(w in text for w in ("step", "sleep", "heart"))
    if (want_all or "step" in text) and steps is not None:
        parts.append(f"{steps:,} steps so far today"); lines.append(f"👟 {steps:,} steps")
    if (want_all or "sleep" in text) and sleep is not None:
        parts.append(f"{sleep // 60} hours {sleep % 60} minutes of sleep last night"); lines.append(f"😴 {sleep // 60}h {sleep % 60}m sleep")
    if (want_all or "heart" in text) and hr is not None:
        parts.append(f"a resting heart rate of {hr}"); lines.append(f"❤️ {hr} bpm resting")
    if not parts:
        return ("I can't see your watch data just yet. Perhaps sync it with the Garmin app.",
                "Watch", "No data yet", "⌚")
    return "So far you have " + ", and ".join(parts) + ".", "Your watch", "\n".join(lines), "⌚"


def skill_lookup(topic):
    topic = topic.strip()
    if not topic:
        return None
    found = get_json("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "opensearch", "search": topic, "limit": 1, "namespace": 0, "format": "json"}))
    if not found[1]:
        return (f"My apologies, I couldn't find anything about {topic}.", topic.title(), "Nothing found", "🔎")
    title = found[1][0]
    s = get_json("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_")))
    extract = s.get("extract", "").strip()
    sentences = re.split(r"(?<=[.!?])\s+", extract)
    spoken = " ".join(sentences[:2]) or f"I found {title}, but there's no summary."
    shown = " ".join(sentences[:3])
    return spoken, s.get("title", title), shown[:320], "🔎"


# ---- show me pictures (free Wikipedia / Wikimedia Commons; no key, only the subject you asked for is sent)
SHOW_SKIP = r"\b(timers?|time|date|weather|forecast|temperature|timetable|schedule|steps|sleep|heart|watch|calendar|classes|lessons?)\b"
SHOW_RE = (r"\b(?:show me|show us|pull up|bring up|put up|display|let me see|can i see|i want to see)\s+"
           r"(?:me\s+)?(?:some\s+|a few\s+|a\s+|an\s+|the\s+)?(?:(?:pictures?|photos?|images?|pics?|photographs?)\s+(?:of|for)\s+(?:a\s+|an\s+|the\s+)?|what\s+(?:a\s+|an\s+|the\s+)?)?(.+)")

def show_topic(t):
    """'show me pictures of the Eiffel Tower' -> 'eiffel tower'; None if this isn't a picture request."""
    if not S.get("picturesEnabled", False):
        return None          # the built-in picture search is off: picture requests go to the Claude app instead
    if not re.search(r"\b(?:pictures?|photos?|images?|pics?|photographs?)\b", t):
        return None          # only an explicit "show me pictures of ..." ever reaches the pictures feature
    m = re.search(SHOW_RE, t)
    if not m:
        return None
    topic = re.sub(r"\b(looks? like|please|on the (?:screen|tv))\b", "", m.group(1)).strip(" .?!,")
    if not topic or re.search(SHOW_SKIP, topic) or re.match(r"(how|why|when|where|if|whether)\b", topic) or len(topic.split()) > 8:
        return None
    return topic


def find_images(topic, want=4):
    """Returns [{'url','caption'}] from Wikipedia's lead picture plus Wikimedia Commons search results."""
    out, seen = [], set()
    def add(url, cap):
        if url and url not in seen and re.search(r"\.(jpe?g|png|webp)(\?|$)", url, re.I):
            seen.add(url); out.append({"url": url, "caption": (cap or topic)[:90]})
    try:
        found = get_json("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
            {"action": "opensearch", "search": topic, "limit": 1, "namespace": 0, "format": "json"}))
        if found[1]:
            sm = get_json("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(found[1][0].replace(" ", "_")))
            img = sm.get("originalimage") or sm.get("thumbnail") or {}
            src = img.get("source", "")
            # ask Wikimedia for a screen-sized copy rather than a huge original
            src = re.sub(r"^(https://upload\.wikimedia\.org/wikipedia/(?:commons|en))/([0-9a-f]/[0-9a-f]{2})/([^/]+)$",
                         lambda mm: f"{mm.group(1)}/thumb/{mm.group(2)}/{mm.group(3)}/1280px-{mm.group(3)}", src)
            add(src, sm.get("title"))
    except Exception as e:
        log(f"Wikipedia picture lookup problem: {str(e)[:100]}")
    try:
        r = get_json("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(
            {"action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 14,
             "gsrsearch": topic + " filetype:bitmap", "prop": "imageinfo", "iiprop": "url|mime|size", "iiurlwidth": 1280}))
        pages = sorted((r.get("query", {}).get("pages", {})).values(), key=lambda p: p.get("index", 99))
        for p in pages:
            ii = (p.get("imageinfo") or [{}])[0]
            if ii.get("mime") not in ("image/jpeg", "image/png") or ii.get("width", 0) < 800:
                continue
            cap = re.sub(r"^File:|\.\w+$", "", p.get("title", "")).replace("_", " ")
            add(ii.get("thumburl") or ii.get("url"), cap)
            if len(out) >= want:
                break
    except Exception as e:
        log(f"Commons picture lookup problem: {str(e)[:100]}")
    return out[:want]


def skill_images(topic):
    imgs = find_images(topic)
    if not imgs:
        return (f"My apologies, I couldn't find any pictures of {topic}.", topic.title(), "No pictures found", "🖼️", [])
    log(f"Showing {len(imgs)} picture(s) of '{topic}'")
    return (f"Here you are. Pictures of {topic}.", topic.title(), "", "🖼️", imgs)


# ---- timers
def timer_watcher():
    while True:
        time.sleep(1)
        now = dt.datetime.now().astimezone()
        due = [t for t in DISPLAY.timers if t["endsAt"] <= now]
        if not due:
            continue
        for t in due:
            DISPLAY.timers.remove(t)
        for t in due:
            name = t["label"]
            DISPLAY.show("answer", title="Timer done", text=name, icon="⏰", seconds=20)
            chime("alarm")
            VOICE.say(f"Your {name} timer has finished, {S['name']}." if name != "Timer" else f"Your timer has finished, {S['name']}.")


def skill_timer(text, heard):
    if re.search(r"\b(cancel|stop|delete|clear)\b", text):
        n = len(DISPLAY.timers)
        DISPLAY.timers.clear()
        return ("Timer cancelled." if n == 1 else f"Cancelled {n} timers." if n else "There are no timers running.",
                "Timers", "Cancelled" if n else "None running", "⏱️")
    if re.search(r"how (long|much time)|time left|left on", text):
        if not DISPLAY.timers:
            return "There are no timers running.", "Timers", "None running", "⏱️"
        now = dt.datetime.now().astimezone()
        bits = []
        for t in DISPLAY.timers:
            left = int((t["endsAt"] - now).total_seconds())
            bits.append(f"{t['label'].lower()} has {left // 60} minutes {left % 60} seconds left")
        return ("Your " + ", and ".join(bits) + ".", "Timers", "\n".join(bits), "⏱️")
    secs = parse_duration(text)
    if not secs:
        return "For how long? Something like, set a timer for ten minutes.", "Timer", "How long?", "⏱️"
    m = re.search(r"\b(?:called|named|for (?:the |my )?)(\w+(?: \w+)?)\s*$", text)
    label = "Timer"
    if m and not re.search(r"(hour|minute|min|second|sec)s?$", m.group(1)):
        label = m.group(1).capitalize()
    ends = dt.datetime.now().astimezone() + dt.timedelta(seconds=secs)
    DISPLAY.timers.append({"label": label, "endsAt": ends})
    h, rem = divmod(secs, 3600); mi, se = divmod(rem, 60)
    nice = " ".join(x for x in (f"{h} hour{'s' * (h != 1)}" if h else "", f"{mi} minute{'s' * (mi != 1)}" if mi else "",
                                 f"{se} second{'s' * (se != 1)}" if se else "") if x)
    return f"Right away. {nice}, starting now.", f"Timer · {label}", f"{nice}\nends {say_time(ends)}", "⏱️"



# ------------------------------------------------------------------ Claude voice mode (hands-off)
def clean_reply(text):
    """Tidies Claude's reply text for the TV: drops the screen-reader prefix, icon glyphs, button/time lines and repeats."""
    text = re.sub("[\ue000-\uf8ff]", "", text or "")
    text = re.sub(r"(?m)^\s*Claude responded:?\s*", "", text)
    out = []
    for ln in text.splitlines():
        t = ln.strip()
        if not t:
            if out and out[-1] != "":
                out.append("")
            continue
        if re.fullmatch(r"\d+\s+(second|minute|hour|day)s?\s+ago|\d{1,2}:\d{2}\s*[AaPp][Mm]|just now|now|(Copy|Retry|Edit|Read aloud|Good response|Bad response)", t, re.I):
            continue
        if re.match(r"(Searched|Searching|Fetched|Fetching|Ran|Running|Used|Using|Read|Reading|Looked|Looking|Thought|Thinking|Creating|Created|Edited|Editing|Wrote|Writing|Loaded|Loading|Checked|Checking|Visited|Browsing|Web search|Show (more|less))\b[^.!?]{0,70}$", t):
            continue       # tool-use lines such as "Searched the web"
        if re.fullmatch(r"[a-z0-9' \-]{2,24}(, [a-z0-9' \-]{2,24}){1,5}", t):
            continue       # tool-search keyword lines such as "spotify, music, playback"
        if out and out[-1] == t:
            continue
        if t in out[-3:]:      # the page repeats the reply for screen readers
            continue
        out.append(t)
    # Claude's page often shows the web-search it ran as a short first line (e.g. "taco recipe"): drop a short, unpunctuated
    # opening line when real text follows it.
    if len(out) > 1 and len(out[0].split()) <= 6 and not re.search(r"[.!?:,;]", out[0]) and any(len(x.split()) > 4 for x in out[1:]):
        out = out[1:]
        while out and out[0] == "":
            out = out[1:]
    # the screen-reader copy of a reply can be a shorter version of the visible paragraph ("Very good, Eli." then "Very good, Eli. Goodbye..."):
    # drop a line when a later line starts with the same words, and a sentence said twice in a row inside one line
    keep = []
    for i, ln in enumerate(out):
        if ln and any(len(ln) >= 6 and later.startswith(ln) and later != ln for later in out[i + 1:]):
            continue
        keep.append(re.sub(r"(?<![\w])([^.!?\n]{3,200}[.!?])\s+\1(?=\s|$)", r"\1", ln))
    out = keep
    return "\n".join(out).strip()


def _win_tidy(hide_claude=True, refocus=True):
    """Keeps the TV dashboard on top and fullscreen: hides Claude's helper window from the taskbar and hands focus back
    to the dashboard, so the taskbar never pops up when Jarvis opens or closes Claude's window."""
    try:
        import ctypes
        from ctypes import wintypes
        if ASKAPP.active:
            refocus = False        # a hand-off to the Claude app is typing right now: don't pull focus away from it
        u = ctypes.windll.user32
        found = {"dash": None, "claude": []}
        # only windows that belong to Jarvis's own Chrome (profile jarvis-chrome): never the Claude desktop app
        mine = set()
        try:
            import psutil
            for p in psutil.process_iter(["name", "cmdline"]):
                if (p.info["name"] or "").lower() == "chrome.exe" and "jarvis-chrome" in " ".join(p.info["cmdline"] or []):
                    mine.add(p.pid)
        except Exception:
            pass
        def cb(h, _):
            if not u.IsWindowVisible(h) and not u.IsIconic(h):
                return True
            n = u.GetWindowTextLengthW(h)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1); u.GetWindowTextW(h, buf, n + 1)
            t = buf.value
            if "Bedroom TV dashboard" in t:
                found["dash"] = h
            elif t.startswith("Claude") or t.endswith("- Claude"):
                pid = wintypes.DWORD(0)
                u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if pid.value in mine:
                    found["claude"].append(h)
            return True
        u.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(cb), 0)
        if hide_claude:
            GWL_EXSTYLE, TOOL, APP, NOACT = -20, 0x80, 0x40000, 0x08000000
            for h in found["claude"]:
                st = u.GetWindowLongW(h, GWL_EXSTYLE)
                u.SetWindowLongW(h, GWL_EXSTYLE, (st | TOOL | NOACT) & ~APP)   # no taskbar button, never takes focus
        if refocus and found["dash"]:
            u.keybd_event(0x12, 0, 0, 0); u.keybd_event(0x12, 0, 2, 0)          # lets Windows allow the focus switch
            u.SetForegroundWindow(found["dash"])
    except Exception as e:
        log(f"Window tidy problem: {e!r}")

class ClaudeVoice:
    """Opens Claude's voice mode in its own Chrome window, hands-free.

    Uses a separate Chrome profile (C:\\Dashboard\\jarvis-chrome) that you sign in to
    once, so no passwords or keys are ever stored by Jarvis. Mic permission is
    auto-allowed for that window only.
    """
    PORT = 9333

    def __init__(self):
        self.proc = None
        self.worker = None
        self.cmds = queue.Queue()
        self.state = "closed"        # "closed" (window hidden, ready) or "open" (Claude voice on screen)
        self.opened_at = 0.0
        self.result = threading.Event()
        self.error = None
        self.closed = threading.Event()
        self.warm_error = None
        self.memory_paused = False
        self.prepared = False
        self.meter_ok = False
        self.speaking_until = 0.0
        self.closing = False        # set while "end chat" is being handled, so the TV stays on the dashboard

    @property
    def active(self):
        return self.state == "open"

    def history_text(self):
        """The last few lines of the voice chat (so the Claude app knows what you were just talking about)."""
        lines = [f"{who}: {clean_reply(t) if who == 'Jarvis' else t}" for who, t in getattr(self, "history", [])[:-1]]
        return "\n".join(lines)[-1500:]


    def _launch_chrome(self):
        import subprocess
        chrome = self._chrome()
        if not chrome:
            raise RuntimeError("Chrome not found")
        self._kill_leftovers()
        time.sleep(1)
        profile = r"C:\Dashboard\jarvis-chrome"
        self.proc = subprocess.Popen([
            chrome, f"--user-data-dir={profile}", f"--remote-debugging-port={self.PORT}",
            "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required",
            "--no-first-run", "--no-default-browser-check", "--disable-background-mode",
            "--disable-features=CalculateNativeWinOcclusion", "--disable-renderer-backgrounding",
            "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
            "--start-minimized", "--test-type", "--app=" + S["claudeUrl"]])

    def _audio_meter(self):
        """Watches the sound coming out of Claude's Chrome window, so the TV animation matches the real voice.
        Needs pycaw + psutil; without them the screen falls back to timing estimates."""
        try:
            import psutil
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
            from comtypes import CoInitialize
            CoInitialize()
        except Exception as e:
            log(f"Live speaking meter not available ({e!r}); using timing estimates instead")
            return
        self.meter_ok = True
        log("Live speaking meter is on")
        proc = self.proc
        warned = False
        while proc is not None and proc.poll() is None and self.proc is proc:
            try:
                pids = {proc.pid} | {c.pid for c in psutil.Process(proc.pid).children(recursive=True)}
                peak = 0.0
                for sess in AudioUtilities.GetAllSessions():
                    if sess.ProcessId in pids:
                        peak = max(peak, sess._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue())
                if peak > 0.015:
                    self.speaking_until = time.time() + 0.6    # hold briefly so gaps between words don't flicker
            except Exception as e:
                if not warned:
                    log(f"Speaking meter problem: {str(e)[:120]}")
                    warned = True
            time.sleep(0.07)

    def prewarm(self):
        """Start Claude's window hidden in the background so 'Hey Jarvis' is quick."""
        if self.worker is None or not self.worker.is_alive():
            self.warm_error = None
            try:
                self._launch_chrome()
            except Exception as e:
                self.warm_error = str(e)
                log(f"Couldn't start Claude's window: {e!r}")
                return
            self.worker = threading.Thread(target=self._run, daemon=True)
            self.worker.start()
            threading.Thread(target=self._audio_meter, daemon=True).start()

    def start(self):
        """Bring Claude forward and start voice mode. Raises if it can't."""
        if self.proc is None or self.proc.poll() is not None or self.worker is None or not self.worker.is_alive():
            self.prewarm()
        for attempt in (1, 2):
            self.result = threading.Event()
            self.error = None
            self.cmds.put("open")
            if not self.result.wait(110):
                raise RuntimeError("Claude window took too long")
            if self.error and "has been closed" in self.error and attempt == 1:
                log("Restarting Claude's window and trying once more")
                if self.worker is not None:
                    self.worker.join(timeout=8)
                self.worker = None
                self.state = "closed"
                self._kill_leftovers()
                self.proc = None
                self.prepared = False
                self.prewarm()
                continue
            break
        if self.error:
            raise RuntimeError(self.error)

    def finish_speaking(self, started, max_wait=30.0):
        """After 'end chat': let Claude finish saying goodbye before the window is closed.
        Waits for the goodbye to start (up to ~9 s: Claude can take a moment), then until it has stopped talking."""
        t0 = started
        rs = None                      # when Claude's goodbye started (its text changed, or it began making sound)
        while time.time() - t0 < max_wait:
            time.sleep(0.15)
            now = time.time()
            ai = getattr(self, "last_ai_change", 0)
            sp = getattr(self, "speaking_until", 0)
            if rs is None:
                if ai > t0:
                    rs = ai
                elif self.meter_ok and sp > t0 + 0.7:     # sound that began after "end chat"
                    rs = sp - 0.6
                elif now - t0 > 9.0:                       # Claude never answered: just close
                    return
                continue
            if self.meter_ok:
                heard = sp > rs - 0.2                      # sound since the goodbye began (not the end of the old answer)
                text_still = now < ai + 1.2
                if heard and now > sp + 1.2 and not text_still:   # quiet for over a second: finished
                    return
                if not heard and now > ai + 6.0:           # never made a sound
                    return
                continue
            if now > getattr(self, "last_activity", 0) + 1.0:   # fallback estimate
                return

    def pause(self):
        """Stop voice mode but keep the chat (not deleted); the next 'Hey Jarvis' picks it up again."""
        if self.state == "open":
            self.closed = threading.Event()
            self.cmds.put("pause")
            self.closed.wait(20)

    def stop(self):
        if self.state == "open":
            self.closed = threading.Event()
            self.cmds.put("close")
            self.closed.wait(20)

    def _window(self, cdp, page, state):
        self._window_inner(cdp, page, state)
        if os.name == "nt":
            _win_tidy()      # dashboard back in front, taskbar tucked away

    def _window_inner(self, cdp, page, state):
        """Show or hide the window: 'normal'/'maximized' to show it, 'minimized' to hide it."""
        try:
            sess = page.context.new_cdp_session(page)
            wid = sess.send("Browser.getWindowForTarget")["windowId"]
            if state == "offscreen":   # a normal window parked beyond the screen edge, so the TV keeps showing the dashboard
                sess.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
                time.sleep(0.3)
                sess.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"left": -3400, "top": 0, "width": 1280, "height": 820}})
                return
            if state in ("maximized", "fullscreen"):
                sess.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
                time.sleep(0.3)
            sess.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": state}})
        except Exception as e:
            log(f"Window {state} problem: {str(e)[:120]}")

    def _run(self):
        """Owns the Chrome connection. Waits for open/close commands and mirrors Claude's text to the TV."""
        from playwright.sync_api import sync_playwright
        import urllib.request as _u
        try:
            with sync_playwright() as p:
                for _ in range(30):
                    try:
                        _u.urlopen(f"http://127.0.0.1:{self.PORT}/json/version", timeout=1).read()
                        break
                    except Exception:
                        time.sleep(1)
                browser = None
                for _ in range(15):
                    try:
                        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{self.PORT}")
                        break
                    except Exception:
                        time.sleep(1)
                if not browser:
                    raise RuntimeError("Couldn't talk to the Claude window (Chrome debugging port didn't answer)")
                page = None
                for _ in range(20):
                    page = next((pg for c in browser.contexts for pg in c.pages if "claude.ai" in pg.url), None)
                    if page:
                        break
                    time.sleep(1)
                if page is None:
                    raise RuntimeError("Claude window didn't open")
                page.wait_for_load_state("domcontentloaded")
                self._window(browser, page, "minimized")
                log(f"Claude window is ready in the background ({page.url})")
                self._sweep_leftovers(page)
                self._prepare(page)
                shown = ("", "")
                sent = None; ai_changed_at = 0.0; user_changed_at = 0.0
                start_url = page.url
                while self.proc is not None and self.proc.poll() is None:
                    try:
                        cmd = self.cmds.get(timeout=0.03 if self.state == "open" else 0.1)   # read Claude's text more often while a chat is open
                    except queue.Empty:
                        cmd = None
                        if (self.state == "closed" and getattr(self, "deferred_transcript", "") and time.time() > getattr(self, "mem_due", 0)
                                and S["autoMemory"] and not self.memory_paused and not getattr(self, "paused_url", "")
                                and self.cmds.empty() and not DISPLAY_BUSY()):
                            tr, self.deferred_transcript = self.deferred_transcript, ""
                            try:
                                if self.prepared and "/chat/" in page.url:     # the ready-made chat is thrown away (deleted) first
                                    self._delete_chat(page, page.url)
                                    self.prepared = False
                                self._extract_memory(page, tr)
                            except Exception as e:
                                log(f"Memory step problem: {str(e)[:100]}")
                            self._prepare(page)
                            continue
                    if cmd == "open":
                        try:
                            log("Opening Claude's window")
                            self._window(browser, page, "offscreen" if S["claudeWindow"] == "offscreen" else "maximized")
                            if S["claudeWindow"] != "offscreen":
                                page.bring_to_front()
                            else:
                                if os.name == "nt":             # keep the dashboard in front and the taskbar hidden, without making you wait
                                    def _tidy_later():
                                        for _d in (0, .3, .8):
                                            time.sleep(_d); _win_tidy()
                                    threading.Thread(target=_tidy_later, daemon=True).start()
                            if "login" in page.url or "/logout" in page.url:
                                raise RuntimeError("NOT_SIGNED_IN")
                            resume = getattr(self, "paused_url", "")
                            self.paused_url = ""
                            if resume:
                                if resume not in page.url:
                                    page.goto(resume)
                                    page.wait_for_load_state("domcontentloaded")
                                log("Resuming the paused chat")
                            used_prepared = bool(resume) or (bool(self.prepared) and "/chat/" in page.url)
                            self.prepared = False
                            if not used_prepared and not page.url.startswith(S["claudeUrl"].split("?")[0]):
                                page.goto(S["claudeUrl"])
                                page.wait_for_load_state("domcontentloaded")
                            if not used_prepared:
                                self._send_persona(page)
                            if S["newThreadEachTime"]:
                              try:
                                page.wait_for_function(
                                    "() => [...document.querySelectorAll('button, [role=tab], div, span')].some(e => (e.innerText || '').trim().replace(/\\s*\\d+$/, '') === 'Context')",
                                    timeout=20000)
                              except Exception:
                                log("Project page didn't finish loading (no Threads/Context tabs seen); continuing anyway")
                            in_thread = bool(S["newThreadEachTime"]) and self._new_thread(page)
                            clicked = False
                            for attempt in range(36):
                                # Try the new thread's voice button first. If it isn't there after a few
                                # seconds, fall back to the page's normal voice button (how it worked before).
                                last = in_thread and attempt < 16
                                if self._click_voice_button(page, log_labels=(attempt in (0, 16)), prefer_last=last,
                                                            positional=(attempt >= 10)):
                                    clicked = True
                                    break
                                time.sleep(0.5)
                            if not clicked and in_thread:
                                log("Voice button missing after starting a new thread; reloading the page and using the main chat")
                                page.goto(S["claudeUrl"])
                                page.wait_for_load_state("domcontentloaded")
                                time.sleep(2)
                                for attempt in range(10):
                                    if self._click_voice_button(page, log_labels=(attempt == 4)):
                                        clicked = True
                                        break
                                    time.sleep(1)
                            if not clicked:
                                raise RuntimeError("Couldn't find Claude's voice button")
                            self.state = "open"
                            self.end_requested = False
                            self.history = []
                            self._pics_done = ""      # so the same command said in a new chat still works
                            self.closing = False
                            self.opened_at = time.time()
                            shown = ("", "")
                            sent = None; ai_changed_at = 0.0; user_changed_at = 0.0
                            start_url = page.url
                            DISPLAY.show("chat", mode="listening")
                            if DISPLAY.panel.get("kind") == "spotify" and getattr(DISPLAY, "panel_playing", False):
                                if not (sp_signed_in() and sp_command("pause")):
                                    DISPLAY.set_panel("playpause")      # music pauses while you talk to Claude
                        except Exception as e:
                            self.error = str(e)
                            if "has been closed" in str(e):
                                log("Claude's window was lost; it will be restarted")
                                self.result.set()
                                break          # ends this worker; the next start() launches a fresh window
                            self._window(browser, page, "minimized")
                            try:
                                page.goto(S["claudeUrl"])
                            except Exception:
                                pass
                        self.result.set()
                    elif cmd == "pause":
                        try:
                            self.paused_url = page.url if "/chat/" in page.url else ""
                            if self.paused_url:
                                page.goto(self.paused_url)      # reloading the chat leaves voice mode but keeps the chat
                                log(f"Chat paused ({self.paused_url})")
                        except Exception as e:
                            self.paused_url = ""
                            log(f"Pause problem: {str(e)[:100]}")
                        self.state = "closed"
                        self.closing = False
                        self._window(browser, page, "minimized")
                        self.closed.set()
                    elif cmd == "close":
                        transcript, deleted = "", True
                        try:
                            if S["autoMemory"]:
                                transcript = page.evaluate(self.TRANSCRIPT_JS) or ""
                                rest = "\n".join(ln for ln in transcript.splitlines()
                                                 if not ln.startswith("Eli: You are Jarvis") and not ln.strip().startswith("Jarvis: At your service"))
                                if len(rest.strip()) < 150:   # spoken turns may not be in the usual places: read the whole chat area
                                    full = page.evaluate(self.PAGE_TEXT_JS) or ""
                                    transcript = full.replace(S.get("persona", ""), "")[-6000:]
                            if S["deleteChats"]:
                                deleted = self._delete_chat(page, start_url)
                            page.goto(S["claudeUrl"])   # leaving the page ends voice mode
                        except Exception as e:
                            log(f"Close problem: {str(e)[:120]}")
                        self.state = "closed"
                        self.closing = False
                        self._window(browser, page, "minimized")
                        self.closed.set()
                        if S["autoMemory"] and deleted and not self.memory_paused and transcript:
                            # note-saving waits until things are quiet (10 min after the last chat), so the next chat is ready fast
                            self.deferred_transcript = (getattr(self, "deferred_transcript", "") + "\n" + transcript).strip()
                            self.mem_due = time.time() + 600
                        self._prepare(page)      # get the next chat ready ahead of time
                    elif self.state == "open" and not self.closing:
                        try:
                            r = page.evaluate(self.READ_JS)
                        except Exception:
                            continue
                        cur = (r.get("user", ""), r.get("ai", ""))
                        now_t = time.time()
                        if cur != shown and cur[1]:
                            self.last_activity = now_t + len(cur[1]) / 14.0   # allow time for it to be spoken aloud
                        if cur[0] != shown[0]:
                            user_changed_at = now_t
                            hist = getattr(self, "history", [])
                            if shown[1] and (not hist or hist[-1] != ("Jarvis", shown[1])):
                                hist.append(("Jarvis", shown[1]))
                            if cur[0] and not cur[0].startswith("You are Jarvis"):
                                hist.append(("Eli", cur[0]))
                            self.history = hist[-8:]
                        if cur[1] != shown[1]: ai_changed_at = now_t
                        if cur[1] and not shown[1] and r.get("dbg"):
                            log("Reply layout (for tidy-up): " + " || ".join(r["dbg"])[:1500])
                        if cur[1] != shown[1]: self.last_ai_change = now_t
                        shown = cur
                        # "show me pictures of ..." said during a chat: put the pictures on the TV (Claude keeps talking as normal)
                        if cur[0] and not cur[0].startswith("You are Jarvis") and cur[0] != getattr(self, "_pics_done", "") \
                                and now_t - user_changed_at > 1.0:
                            self._pics_done = cur[0]
                            self._app_user = cur[0]
                            topic = show_topic(" " + cur[0].lower() + " ")
                            if re.search(r"\bgood ?bye for now\b", cur[0].lower()):
                                log(f"Close phrase read from the chat ({cur[0][:60]!r})")
                                self.end_requested = True
                            elif re.search(PAUSE_RE, cur[0].lower()):
                                log(f"Pause requested ({cur[0][:60]!r})")
                                self.pause_requested = True
                            elif topic and not is_action_request(cur[0]):
                                threading.Thread(target=self._show_pictures, args=(topic, cur[0][:140]), daemon=True).start()
                            else:
                                threading.Thread(target=route_request, args=(cur[0], self), daemon=True).start()
                        # Claude says it is passing a job on: send that request to the Claude desktop app by itself
                        if cur[1] and re.search(r"passing that to the claude app", cur[1].lower()) \
                                and ai_changed_at >= user_changed_at \
                                and getattr(self, "_app_user", "") and getattr(self, "_app_sent", "") != self._app_user:
                            self._app_sent = self._app_user
                            task = self._app_user.strip()
                            if S.get("claudeJudgesHandOff", False) and S.get("laptopControl", True) and task and not task.startswith("You are Jarvis"):
                                log(f"Handing the request to the Claude app: {task[:100]!r}")
                                if ASKAPP.start(task):
                                    self.end_requested = True      # the voice chat steps aside while the app works
                        # What the TV shows: you talking (listening), Claude working (thinking), Claude talking (speaking)
                        if self.meter_ok:
                            speaking_now = now_t < self.speaking_until      # real sound from Claude's window
                        else:
                            speaking_now = bool(cur[1]) and now_t < getattr(self, "last_activity", 0) + 0.5   # estimate
                        if speaking_now:
                            self._spk_last = now_t
                        if speaking_now or now_t - getattr(self, "_spk_last", 0) < 1.3:     # hold "speaking" through short gaps so the icon doesn't flicker
                            mode = "speaking"
                        elif user_changed_at > ai_changed_at and now_t - user_changed_at < 40:
                            mode = "thinking"
                        else:
                            mode = "listening"
                        text = clean_reply(cur[1])
                        if len(text) > 1200:
                            text = text[:1200].rsplit(" ", 1)[0] + "..."   # the screen shrinks the font to fit
                        heard_txt = "" if cur[0].startswith("You are Jarvis") else cur[0][:140]   # don't show the hidden intro message
                        view = (mode, heard_txt, text)
                        if view != sent:
                            sent = view
                            DISPLAY.show("chat", heard=view[1], text=view[2], mode=mode)
        except Exception as e:
            self.error = str(e)
            self.warm_error = str(e)
            log(f"Claude window problem: {e!r}")
            self.result.set()
        finally:
            self.state = "closed"
            self.closed.set()

    def _show_pictures(self, topic, heard):
        try:
            res = skill_images(topic)
            if len(res) > 4 and res[4] and self.state == "open":
                DISPLAY.show("gallery", heard=heard, title=res[1], icon=res[3], images=res[4], seconds=max(20, 7 * len(res[4])))
            else:
                log(f"No pictures to show for '{topic}'")
        except Exception as e:
            log(f"Picture lookup failed: {str(e)[:120]}")

    def _chrome(self):
        import shutil
        cands = [S["chromePath"],
                 os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
                 os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
                 os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
                 shutil.which("chrome") or ""]
        return next((c for c in cands if c and os.path.exists(c)), None)

    def _kill_leftovers(self):
        """Close any Chrome still holding Jarvis's own profile (e.g. left over from signing in).
        Never touches your normal Chrome or the dashboard window."""
        import subprocess
        cmd = ("Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
               "Where-Object { $_.CommandLine -like '*jarvis-chrome*' } | "
               "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
        try:
            subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", cmd],
                           timeout=20, creationflags=0x08000000)
        except Exception as e:
            log(f"Couldn't clean up old Claude window: {e!r}")

    READ_JS = """() => {
      const pick = (sels) => { for (const s of sels) { const n = document.querySelectorAll(s); if (n.length) return n; } return []; };
      const last = (n) => n.length ? n[n.length-1].innerText.trim() : "";
      const me = pick(['[data-testid="user-message"]']);
      const ai = pick(['.font-claude-response', '.font-claude-message', '[data-testid="assistant-message"]']);
      const node = ai.length ? ai[ai.length-1] : null;
      const dbg = node ? [...node.querySelectorAll('*')].filter(e => e.children.length === 0 || /^(P|LI|H1|H2|H3|H4)$/.test(e.tagName)).slice(0, 14)
        .map(e => e.tagName + '.' + String(e.className || '').slice(0, 50) + ' <' + (e.parentElement ? e.parentElement.tagName + '.' + String(e.parentElement.className || '').slice(0, 40) : '') + '> ' + (e.innerText || '').trim().slice(0, 40)) : [];
      return { user: last(me), ai: last(ai), count: ai.length, dbg: dbg };
    }"""

    PICK_JS = """([patterns, preferLast]) => {
      const vis = (el) => { const r = el.getBoundingClientRect(); const st = getComputedStyle(el);
        return r.width > 4 && r.height > 4 && st.visibility !== 'hidden' && st.display !== 'none'; };
      const btns = [...document.querySelectorAll('button, [role="button"]')].filter(vis);
      const label = (b) => ((b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '') + ' ' +
                            (b.getAttribute('data-testid') || '') + ' ' + (b.innerText || '')).trim();
      document.querySelectorAll('[data-jarvis-pick]').forEach(e => e.removeAttribute('data-jarvis-pick'));
      let chosen = null;
      for (const pat of patterns) {
        const re = new RegExp(pat[0], 'i'), no = pat[1] ? new RegExp(pat[1], 'i') : null;
        const list = preferLast ? [...btns].reverse() : btns;
        chosen = list.find(b => re.test(label(b)) && !(no && no.test(label(b))));
        if (chosen) break;
      }
      if (chosen) chosen.setAttribute('data-jarvis-pick', '1');
      return { found: !!chosen, picked: chosen ? label(chosen).slice(0, 80) : '', labels: btns.map(label).filter(Boolean).slice(0, 60) };
    }"""
    PATTERNS = [["voice-mode-button|voice mode", "options for|dictat"], ["use voice|start voice|voice conversation", "options for|dictat"]]

    def _new_thread(self, page):
        """Starts a fresh thread in the project (best effort) so each voice chat is its own thread."""
        try:
            r = page.evaluate(self.PICK_JS, [[["new thread|add thread|start.{0,12}thread|create thread|new session", "file|attach"]], False])
            if not r["found"]:
                # No readable label: find the icon-only "+" button sitting just right of the "Context" tab.
                r2 = page.evaluate(self.PLUS_JS)
                if not r2:
                    log(f"New-thread button not found; talking in the main chat. Visible buttons: {r['labels']}")
                    return False
            page.locator("[data-jarvis-pick]").first.click(timeout=5000)
            log(f"Started a new thread (clicked {r.get('picked', '(position)')!r})")
            time.sleep(2.0)
            return True
        except Exception as e:
            log(f"New thread problem: {str(e)[:160]}")
            return False

    RIGHTMOST_JS = """() => {
      const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 4 && r.height > 4; };
      const box = [...document.querySelectorAll('div[contenteditable="true"], textarea')].filter(vis).pop();
      if (!box) return false;
      let root = box, btns = [];
      for (let i = 0; i < 8 && root.parentElement; i++) {
        root = root.parentElement;
        btns = [...root.querySelectorAll('button, [role="button"]')].filter(b => vis(b));
        if (btns.length >= 3) break;
      }
      const bad = /stop|send|dictat|microphone|attach|add files|model|permission|options|copy|retry|edit|share|panel/i;
      const icons = btns.filter(b => !(b.innerText || '').trim() && !bad.test((b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('data-testid') || '')));
      icons.sort((a, b) => b.getBoundingClientRect().right - a.getBoundingClientRect().right);
      document.querySelectorAll('[data-jarvis-pick]').forEach(e => e.removeAttribute('data-jarvis-pick'));
      if (!icons.length) return false;
      icons[0].setAttribute('data-jarvis-pick', '1');
      return (icons[0].getAttribute('aria-label') || '(icon only)');
    }"""

    def _click_voice_button(self, page, log_labels=False, prefer_last=False, positional=False):
        try:
            if positional:
                picked = page.evaluate(self.RIGHTMOST_JS)
                if not picked:
                    return False
                page.locator("[data-jarvis-pick]").first.click(timeout=3000)
                log(f"Clicked the rightmost button in the Reply box ({picked!r}) as the voice button")
                return True
            r = page.evaluate(self.PICK_JS, [self.PATTERNS, prefer_last])
            if log_labels or not r["found"] and log_labels:
                log(f"Visible buttons on the Claude page: {r['labels']}")
            if r["found"]:
                loc = page.locator("[data-jarvis-pick]").first
                try:
                    loc.click(timeout=4000)
                except Exception as e:
                    log(f"Voice button normal click failed ({str(e)[:60]}); clicking it directly")
                    page.evaluate("() => { const b = document.querySelector('[data-jarvis-pick]'); if (b) b.click(); }")
                log(f"Claude voice mode button clicked: {r.get('picked', '')!r}")
                return True
        except Exception as e:
            if "has been closed" in str(e):
                raise          # Claude's window is gone: stop trying to click, the caller restarts it
            log(f"Voice button click problem: {str(e)[:160]}")
        return False

    PAGE_TEXT_JS = """() => { const m = document.querySelector('main') || document.body; return (m.innerText || '').trim(); }"""

    TRANSCRIPT_JS = """() => {
      const nodes = [...document.querySelectorAll('[data-testid="user-message"], .font-claude-response, .font-claude-message')];
      return nodes.map(n => ((n.matches('[data-testid="user-message"]') ? 'Eli: ' : 'Jarvis: ') + n.innerText.trim())).join('\\n');
    }"""

    def _type_and_send(self, page, text):
        box = None
        for _ in range(15):
            for sel in ('div[contenteditable="true"]', 'textarea'):
                loc = page.locator(sel).first
                if loc.count():
                    box = loc
                    break
            if box:
                break
            time.sleep(1)
        if not box:
            return False
        box.click()
        box.fill(text)
        page.keyboard.press("Enter")
        return True

    def _extract_memory(self, page, transcript):
        """Opens a hidden text chat, asks Claude for lasting facts from the transcript, saves them, deletes that chat."""
        try:
            lines = [ln for ln in transcript.splitlines()
                     if not ln.startswith("Eli: You are Jarvis") and not ln.strip().startswith("Jarvis: At your service")]
            transcript = "\n".join(lines).strip()
            if len(transcript) < 150:
                return
            known = load_memory()
            transcript = transcript[-5000:].replace("\n", " | ")
            prompt = ("Below is a transcript of a voice chat between me (Eli) and you (Jarvis). Pick out at most 3 short, "
                      "lasting facts about me that would be useful to remember in future chats (preferences, plans, dates, "
                      "people, interests, goals). Ignore small talk, one-off questions, and anything sensitive such as "
                      "passwords, money, health or other private details. Reply with each fact on its own line starting "
                      "with 'NOTE: '. Skip anything already known: [" + known + "] and anything about how you should talk or behave. "
                      "If nothing is worth remembering, reply with exactly 'NOTE: NONE'. Transcript: " + transcript)
            page.goto("https://claude.ai/new")
            page.wait_for_load_state("domcontentloaded")
            if not self._type_and_send(page, prompt):
                log("Memory: couldn't find the message box")
                return
            deadline = time.time() + 60
            last, stable_since = "", time.time()
            interrupted = False
            while time.time() < deadline:
                time.sleep(2)
                if not self.cmds.empty():     # you said "Hey Jarvis" again: stop, you come first
                    interrupted = True
                    break
                r = page.evaluate(self.READ_JS)
                cur = r.get("ai", "")
                if cur != last:
                    last, stable_since = cur, time.time()
                elif cur and time.time() - stable_since > 4:
                    break
            if interrupted:
                self.deferred_transcript = transcript   # try again after the next chat
                log("Memory step paused because you asked again; it will run later")
                last = ""
            notes = [ln.strip()[5:].strip() for ln in last.splitlines() if ln.strip().upper().startswith("NOTE:")]
            notes = [n for n in notes if n and n.upper() != "NONE"][:3]
            if notes:
                added = add_auto_notes(notes)
                log(f"Memory: saved {len(added)} new note(s): {added}")
            elif not interrupted:
                log("Memory: nothing worth saving this time")
            if S["deleteChats"] and not self._delete_chat(page, page.url):
                self.memory_paused = True   # don't let hidden memory chats pile up if they can't be deleted
                log("Memory chat couldn't be deleted, so automatic memory is paused until Jarvis restarts")
        except Exception as e:
            log(f"Memory step problem (skipped): {str(e)[:160]}")

    def _prepare(self, page):
        """While idle, get the next chat ready: fresh chat page with the intro message already sent and answered."""
        if getattr(self, "paused_url", ""):
            return          # a chat is paused: leave that page alone
        if self.prepared and "/chat/" in page.url:
            return          # already have a ready chat; don't make another
        self.prepared = False
        if not self.cmds.empty():
            return          # you've already asked again; open that instead
        if not S["prepareAhead"] or not S["claudeVoice"] or not is_active() or not (S.get("persona") or "").strip():
            return
        try:
            page.goto(S["claudeUrl"])
            page.wait_for_load_state("domcontentloaded")
            if self._send_persona(page):
                self.prepared = "/chat/" in page.url
                self._track(page.url)
                log(f"Next chat is ready ahead of time ({page.url})")
        except Exception as e:
            log(f"Prepare-ahead problem (will do it when you ask): {str(e)[:140]}")

    def _send_persona(self, page):
        """Types Jarvis's personality as the first message of this chat only (best effort)."""
        text = (S.get("persona") or "").strip()
        if not text:
            return False
        notes = load_memory()
        if notes:
            text += (" Things to remember about Eli (from their own notes file): " + notes +
                     " Use these naturally when relevant; don't recite them.")
        try:
            box = None
            for _ in range(15):
                for sel in ('div[contenteditable="true"]', 'textarea'):
                    loc = page.locator(sel).first
                    if loc.count():
                        box = loc
                        break
                if box:
                    break
                time.sleep(1)
            if not box:
                log("Persona: couldn't find the message box")
                return False
            box.click()
            box.fill(text)
            page.keyboard.press("Enter")
            log("Persona message sent")
            for _ in range(10):      # the chat gets its web address a moment after sending
                if "/chat/" in page.url:
                    break
                time.sleep(0.3)
            self._track(page.url)
            last, since, t0 = "", time.time(), time.time()
            while time.time() - t0 < 6:       # give Claude a moment to start its short reply
                time.sleep(0.5)
                try:
                    cur = page.evaluate(self.READ_JS).get("ai", "")
                except Exception:
                    cur = ""
                if cur != last:
                    last, since = cur, time.time()
                elif cur and time.time() - since > 1.2:
                    break
            for _ in range(20):      # the chat's web address can appear late; note it so it is cleaned up even after a restart
                if "/chat/" in page.url:
                    break
                time.sleep(0.5)
            self._track(page.url)
            return True
        except Exception as e:
            log(f"Persona message failed (carrying on): {e!r}")
            return False

    TITLE_MENU_JS = """() => {
      const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 4 && r.height > 4; };
      const title = (document.title || '').replace(/\\s*[-|]\\s*Claude.*$/i, '').trim();
      document.querySelectorAll('[data-jarvis-pick]').forEach(e => e.removeAttribute('data-jarvis-pick'));
      if (!title) return false;
      const els = [...document.querySelectorAll('h1, h2, div, span, button')].filter(e =>
        vis(e) && e.children.length < 3 && (e.innerText || '').trim() === title && e.getBoundingClientRect().top < 140);
      if (!els.length) return false;
      const t = els[0].getBoundingClientRect();
      const cy = t.top + t.height / 2;
      const cands = [...document.querySelectorAll('button, [role="button"]')].filter(b => {
        const r = b.getBoundingClientRect();
        return vis(b) && r.left >= t.right - 6 && r.left - t.right < 120 && Math.abs(r.top + r.height / 2 - cy) < 22;
      }).sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
      if (!cands.length) return false;
      cands[0].setAttribute('data-jarvis-pick', '1');
      return true;
    }"""

    def _pending_file(self):
        return os.path.join(HERE, "pending-chats.txt")

    def _track(self, url):
        """Remember chats Jarvis made, so any left behind (restart, update, crash) get deleted next start-up."""
        try:
            if "/chat/" not in url:
                log(f"Couldn't note this chat for clean-up yet (address: {url})")
                return
            cid = url.split("/chat/")[1].split("?")[0].split("/")[0]
            ids = set(self._read_pending())
            if cid not in ids:
                log(f"Noted chat {cid[:8]} for clean-up")
            ids.add(cid)
            open(self._pending_file(), "w").write("\n".join(sorted(ids)))
        except Exception:
            pass

    def _untrack(self, cid):
        try:
            ids = [i for i in self._read_pending() if i != cid]
            open(self._pending_file(), "w").write("\n".join(ids))
        except Exception:
            pass

    def _read_pending(self):
        try:
            return [ln.strip() for ln in open(self._pending_file()).read().splitlines() if ln.strip()]
        except Exception:
            return []

    DELETE_JS = """async (cid) => {
      try {
        const o = await fetch('/api/organizations', {credentials: 'include'});
        if (!o.ok) return 'orgs ' + o.status;
        const orgs = await o.json();
        let last = 'no orgs';
        for (const org of orgs) {
          const r = await fetch('/api/organizations/' + org.uuid + '/chat_conversations/' + cid, {method: 'DELETE', credentials: 'include'});
          if (r.ok || r.status === 204) return 'ok';
          last = 'delete ' + r.status;
        }
        return last;
      } catch (e) { return 'error ' + e; }
    }"""

    def _sweep_leftovers(self, page):
        """Delete chats a previous run left behind (unused prepared chats, interrupted chats)."""
        if not S["deleteChats"]:
            return
        for cid in self._read_pending():
            try:
                res = page.evaluate(self.DELETE_JS, cid)
            except Exception as e:
                res = f"error {e}"
            if res == "ok" or "404" in res:
                self._untrack(cid)
                log(f"Cleaned up a leftover chat ({cid[:8]})")
            else:
                log(f"Couldn't clean up leftover chat {cid[:8]}: {res}")

    def _delete_chat(self, page, start_url):
        """Best effort. Only ever deletes the chat this session opened (a /chat/<id> page). Returns True if deleted."""
        try:
            if "/chat/" not in page.url:
                log("Not deleting: no new chat was created")
                return False
            before = page.url
            # Most reliable: ask Claude's own site to delete this chat, using the signed-in session (no clicking)
            try:
                res = page.evaluate("""async (cid) => {
                  try {
                    const o = await fetch('/api/organizations', {credentials: 'include'});
                    if (!o.ok) return 'orgs ' + o.status;
                    const orgs = await o.json();
                    let last = 'no orgs';
                    for (const org of orgs) {
                      const r = await fetch('/api/organizations/' + org.uuid + '/chat_conversations/' + cid, {method: 'DELETE', credentials: 'include'});
                      if (r.ok || r.status === 204) return 'ok';
                      last = 'delete ' + r.status;
                    }
                    return last;
                  } catch (e) { return 'error ' + e; }
                }""", before.split("/chat/")[1].split("?")[0].split("/")[0])
                if res == "ok":
                    log(f"Deleted chat {before} (direct)")
                    self._untrack(before.split("/chat/")[1].split("?")[0].split("/")[0])
                    return True
                log(f"Direct delete didn't work ({res}); trying the menu")
            except Exception as e:
                log(f"Direct delete problem: {str(e)[:120]}; trying the menu")
            opened = False
            for sel in ('button[data-testid="chat-menu-trigger"]', 'button[aria-label*="chat options" i]',
                        'button[aria-label*="more options" i]', 'button[aria-label*="conversation options" i]'):
                loc = page.locator(sel).first
                if loc.count():
                    loc.click(timeout=3000); opened = True; break
            if not opened and page.evaluate(self.TITLE_MENU_JS):
                page.locator("[data-jarvis-pick]").first.click(timeout=3000); opened = True
            if not opened:
                try:
                    labs = page.evaluate("() => [...document.querySelectorAll('button')].map(b => (b.getAttribute('data-testid')||'') + '|' + (b.getAttribute('aria-label')||'') + '|' + (b.innerText||'').trim().slice(0,20)).filter(x => x !== '||').slice(0,25)")
                    log(f"Buttons on the page: {labs}")
                except Exception:
                    pass
                log("Couldn't find the chat menu to delete the chat")
                return False
            time.sleep(0.6)
            page.get_by_text("Delete", exact=True).first.click(timeout=4000)
            time.sleep(0.6)
            page.get_by_role("button", name=re.compile("^\\s*delete", re.I)).last.click(timeout=4000)
            time.sleep(1.5)
            if page.url == before or "/chat/" in page.url and page.url == before:
                log(f"Delete clicked but the chat is still open ({before}); it may remain in history")
                return False
            log(f"Deleted chat {before}")
            return True
        except Exception as e:
            log(f"Couldn't delete the chat (it stays in your history): {str(e)[:160]}")
            return False


CLAUDE = ClaudeVoice()


def hand_to_claude(heard):
    """Open Claude voice mode. Returns a (spoken, title, shown, icon) result."""
    DISPLAY.show("chat", mode="listening")   # the talk-screen orb appears straight away while Claude's chat opens
    try:
        CLAUDE.start()
    except Exception as e:
        CLAUDE.stop()
        if str(e) == "NOT_SIGNED_IN":
            return ("Claude isn't signed in on this laptop yet. Run the Jarvis setup again to sign in once.",
                    "Claude", "Sign-in needed (run SETUP)", "🔑")
        log(f"Claude hand-off failed: {e!r}")
        return None
    return ("", "Claude is listening", "Just talk.\nSay \"Hey Jarvis\" to finish.", "🎙️")



# ---- spoken commands read from what Claude's voice mode heard (pause chat, play on Spotify, put something on the TV)
PAUSE_RE = r"\b(pause (?:the )?(?:chat|conversation|jarvis)|hold (?:the )?chat|pause for now)\b"
SPOTIFY_RE = r"\b(?:play|put on|queue up)\s+(.+?)\s+(?:on|in|using)\s+spotify\b|\bspotify[, ]+play\s+(.+)"
TV_RE = r"\b(?:put|show|open|bring up|pull up|play|throw|cast)\s+(.+?)\s+(?:on|onto|to)\s+(?:the\s+)?(?:tv|telly|big screen|screen)\b"
BACK_RE = r"\b(?:back to (?:the )?dashboard|close (?:the )?(?:tv )?(?:page|window|browser)|take (?:that|it) off (?:the )?(?:tv|screen))\b"
TV_SITES = {"youtube": "https://www.youtube.com/", "netflix": "https://www.netflix.com/", "twitch": "https://www.twitch.tv/",
            "disney plus": "https://www.disneyplus.com/", "disney+": "https://www.disneyplus.com/",
            "prime video": "https://www.primevideo.com/", "abc iview": "https://iview.abc.net.au/", "iview": "https://iview.abc.net.au/",
            "sbs on demand": "https://www.sbs.com.au/ondemand/", "stan": "https://www.stan.com.au/", "kayo": "https://kayosports.com.au/",
            "afl": "https://www.afl.com.au/", "bom": "https://www.bom.gov.au/", "google": "https://www.google.com/"}


def tv_url(what):
    """'youtube lofi beats' -> a YouTube search; 'netflix' -> its site; a web address -> itself; anything else -> a Google search."""
    w = what.strip().lower()
    m = re.match(r"^(https?://\S+|[\w-]+(?:\.[\w-]+)+(?:/\S*)?)$", w.replace(" dot ", "."))
    if m:
        u = m.group(1)
        return u if u.startswith("http") else "https://" + u
    for name, url in TV_SITES.items():
        if w == name or w == name + " website":
            return url
    if w.startswith("youtube "):
        return "https://www.youtube.com/results?search_query=" + urllib.parse.quote(w[8:].replace("on youtube", "").strip())
    if w.endswith(" on youtube"):
        return "https://www.youtube.com/results?search_query=" + urllib.parse.quote(w[:-11])
    return "https://www.google.com/search?q=" + urllib.parse.quote(w)


_TV_PROC = [None]


def open_on_tv(url):
    """Opens a normal Chrome window, fullscreen, in front of the dashboard. 'back to dashboard' closes it."""
    import subprocess, shutil
    close_tv_page()
    cands = [os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
             os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
             os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"), shutil.which("chrome") or ""]
    exe = next((c for c in cands if c and os.path.exists(c)), None)
    if not exe:
        log("Couldn't find Chrome to show a page on the TV")
        return False
    prof = os.path.join(HERE, "tv-chrome")      # its own profile, so it never touches the dashboard or Claude windows
    _TV_PROC[0] = subprocess.Popen([exe, f"--user-data-dir={prof}", "--new-window", "--start-fullscreen", "--no-first-run",
                                    "--no-default-browser-check", "--autoplay-policy=no-user-gesture-required", url])
    log(f"Put {url} on the TV")
    return True


def close_tv_page():
    import subprocess
    try:
        if _TV_PROC[0] is not None and _TV_PROC[0].poll() is None:
            subprocess.run(["taskkill", "/PID", str(_TV_PROC[0].pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)
        _TV_PROC[0] = None
        subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                        "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | Where-Object { $_.CommandLine -like '*tv-chrome*' } | "
                        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"],
                       capture_output=True, timeout=15, creationflags=0x08000000)
    except Exception:
        pass


_MEDIA_KEYS = {"playpause": 0xB3, "next": 0xB0, "prev": 0xB1, "volup": 0xAF, "voldown": 0xAE, "mute": 0xAD}


def press_media(key, times=1):
    """Presses a keyboard media key (works for Spotify, YouTube, any player). No clicks, no permission prompts."""
    try:
        import ctypes
        vk = _MEDIA_KEYS[key]
        for _ in range(times):
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
            time.sleep(0.05)
        log(f"Media key: {key} x{times}")
        return True
    except Exception as e:
        log(f"Media key problem: {e!r}")
        return False


_SPOTIFY_TOKEN = [None, 0]


def _spotify_token():
    """Public-catalogue token from a Spotify developer app kept in spotify-keys.json on this laptop only (see SET-SPOTIFY)."""
    import base64
    if _SPOTIFY_TOKEN[0] and time.time() < _SPOTIFY_TOKEN[1] - 60:
        return _SPOTIFY_TOKEN[0]
    path = os.path.join(HERE, "spotify-keys.json")
    alt = os.path.join(os.path.dirname(HERE), "spotify-key.txt")      # C:\\Dashboard\\spotify-key.txt: client id on line 1, secret on line 2
    if os.path.exists(path):
        k = json.load(open(path))
    elif os.path.exists(alt):
        ln = [x.strip() for x in open(alt, encoding="utf-8-sig").read().splitlines() if x.strip()]
        if len(ln) < 2:
            return None
        k = {"clientId": ln[0], "clientSecret": ln[1]}
        try:    # move the keys into the protected file and blank the plain-text one
            import subprocess
            with open(path, "w", encoding="ascii") as f:
                json.dump(k, f)
            subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", os.environ.get("USERNAME", "") + ":(R,W)"],
                           capture_output=True, timeout=15, creationflags=0x08000000)
            open(alt, "w").write("Moved to Jarvis's protected file (jarvis\\spotify-keys.json). You can delete this file.\n")
            log("Spotify keys moved into Jarvis's protected file")
        except Exception as e:
            log(f"Couldn't move the Spotify keys ({e!r}); using them where they are")
    else:
        return None
    cred = base64.b64encode(f"{k['clientId']}:{k['clientSecret']}".encode()).decode()
    req = urllib.request.Request("https://accounts.spotify.com/api/token", data=b"grant_type=client_credentials",
                                 headers={"Authorization": "Basic " + cred, "Content-Type": "application/x-www-form-urlencoded"})
    d = json.loads(secure_read(req).decode("utf-8-sig"))
    _SPOTIFY_TOKEN[0], _SPOTIFY_TOKEN[1] = d["access_token"], time.time() + int(d.get("expires_in", 3600))
    return _SPOTIFY_TOKEN[0]


_SP_QUEUE = {"items": [], "pos": 0}      # tracks lined up after the one playing, for "next song" / "previous song"


def _spotify_find(query):
    """Returns a Spotify URI to play for 'blinding lights', 'drake', 'chill playlist'..., or None."""
    tok = _spotify_token()
    if not tok:
        return None
    q = re.sub(r"\b(the )?(song|track|music|album|playlist|artist|by)\b", lambda m: m.group(0) if m.group(0) == "by" else "", query).strip() or query
    want_pl = "playlist" in query
    types = "playlist" if want_pl else "track,artist"
    req = urllib.request.Request("https://api.spotify.com/v1/search?" + urllib.parse.urlencode(
        {"q": q.replace(" by ", " "), "type": types, "limit": 8, "market": "AU"}), headers={"Authorization": "Bearer " + tok})
    d = json.loads(secure_read(req).decode("utf-8-sig"))
    def img(o):
        im = (o.get("images") or (o.get("album") or {}).get("images") or [])
        return im[0]["url"] if im else ""
    for p in (d.get("playlists", {}).get("items") or []):
        if p:
            _SP_QUEUE["items"], _SP_QUEUE["pos"] = [], 0
            return {"uri": p["uri"], "title": p.get("name", ""), "artist": (p.get("owner") or {}).get("display_name", ""), "art": img(p)}
    def track_meta(t):
        return {"uri": t["uri"], "title": t.get("name", ""), "artist": ", ".join(x["name"] for x in t.get("artists", [])[:2]), "art": img(t)}
    tr = [t for t in (d.get("tracks", {}).get("items") or []) if t]
    ar = [a for a in (d.get("artists", {}).get("items") or []) if a]
    # an artist name on its own ("play drake"): line up that artist's top tracks
    if ar and (not tr or q.lower().strip() == ar[0].get("name", "").lower().strip()):
        try:
            rq = urllib.request.Request("https://api.spotify.com/v1/artists/" + ar[0]["id"] + "/top-tracks?market=AU",
                                        headers={"Authorization": "Bearer " + tok})
            top = [t for t in json.loads(secure_read(rq).decode("utf-8-sig")).get("tracks", []) if t]
            if top:
                items = [track_meta(t) for t in top]
                _SP_QUEUE["items"], _SP_QUEUE["pos"] = items, 0
                return items[0]
        except Exception as e:
            log(f"Artist top tracks problem: {str(e)[:80]}")
        return {"uri": ar[0]["uri"], "title": ar[0].get("name", ""), "artist": "", "art": img(ar[0])}
    if tr:
        items = [track_meta(t) for t in tr]
        _SP_QUEUE["items"], _SP_QUEUE["pos"] = items, 0
        return items[0]
    return None


def play_spotify(query):
    """Plays something on the Spotify app: finds it, opens it with ':play' so it starts by itself (no clicks).
    Without Spotify keys saved, it opens the search page and then presses the play key."""
    try:
        uri, meta = None, {}
        try:
            meta = _spotify_find(query) or {}
            uri = meta.get("uri")
        except Exception as e:
            log(f"Spotify lookup problem ({str(e)[:80]}); falling back to search")
        if uri and sp_signed_in():
            items = list(_SP_QUEUE["items"]) if _SP_QUEUE["items"] and _SP_QUEUE["items"][0].get("uri") == uri else [meta]
            if sp_play(items):
                return True
            log("Spotify player isn't connected yet; using the simple player")
        if uri:
            if S.get("spotifyInPanel", True):
                DISPLAY.set_panel("open", kind="spotify", uri=uri, title=meta.get("title") or query,
                                  artist=meta.get("artist", ""), art=meta.get("art", ""))
                log(f"Playing {uri} in the dashboard player")
                return True
            os.startfile(uri + ":play")
            log(f"Playing {uri} on Spotify")
            return True
        os.startfile("spotify:search:" + urllib.parse.quote(query))
        log(f"Opened Spotify search for '{query}' (no song found in the Spotify catalogue, so pressing play)")
        threading.Timer(5.0, press_media, args=("playpause",)).start()
        return True
    except Exception as e:
        log(f"Couldn't open Spotify ({e!r}); trying the web player")
        try:
            os.startfile("https://open.spotify.com/search/" + urllib.parse.quote(query))
            return True
        except Exception:
            return False



# ---- Spotify Premium control through the Web API (sign in once; the refresh token stays in spotify-keys.json on this laptop)
SP_SCOPES = "streaming user-read-email user-read-private user-read-playback-state user-modify-playback-state"
SP_REDIRECT = "http://127.0.0.1:8888/callback"
SP_DEVICE_NAME = "Jarvis Dashboard"       # the dashboard's own Spotify player registers under this name
_SP = {"token": None, "exp": 0.0}


def _sp_keys_path():
    return os.path.join(HERE, "spotify-keys.json")


def _sp_keys():
    try:
        return json.load(open(_sp_keys_path()))
    except Exception:
        return {}


def _sp_save(k):
    import subprocess
    p = _sp_keys_path()
    with open(p, "w", encoding="ascii") as f:
        json.dump(k, f)
    subprocess.run(["icacls", p, "/inheritance:r", "/grant:r", os.environ.get("USERNAME", "") + ":(R,W)"],
                   capture_output=True, timeout=15, creationflags=0x08000000)


def sp_signed_in():
    return bool(_sp_keys().get("refreshToken"))


def sp_access():
    """A fresh access token for the signed-in Spotify account (None if not signed in)."""
    if _SP["token"] and time.time() < _SP["exp"] - 120:
        return _SP["token"]
    k = _sp_keys()
    if not k.get("refreshToken") or not k.get("clientId"):
        return None
    body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": k["refreshToken"], "client_id": k["clientId"]}).encode()
    req = urllib.request.Request("https://accounts.spotify.com/api/token", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    d = json.loads(secure_read(req).decode("utf-8-sig"))
    _SP["token"], _SP["exp"] = d["access_token"], time.time() + int(d.get("expires_in", 3600))
    if d.get("refresh_token") and d["refresh_token"] != k["refreshToken"]:
        k["refreshToken"] = d["refresh_token"]
        _sp_save(k)
    return _SP["token"]


def sp_api(method, path, params=None, body=None):
    """Calls the Spotify Web API as you. Returns parsed JSON ({} when the answer is empty). Raises on errors."""
    tok = sp_access()
    if not tok:
        raise RuntimeError("not signed in to Spotify")
    url = "https://api.spotify.com/v1" + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else (b"" if method in ("POST", "PUT") else None)
    hdr = {"Authorization": "Bearer " + tok}
    if body is not None:
        hdr["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdr, method=method)
    raw = secure_read(req)
    return json.loads(raw.decode("utf-8-sig")) if raw and raw.strip() else {}


def sp_device():
    """The dashboard player's device id, if its page is open and connected."""
    try:
        for d in sp_api("GET", "/me/player/devices").get("devices", []):
            if d.get("name") == SP_DEVICE_NAME:
                return d.get("id")
    except Exception as e:
        log(f"Spotify devices problem: {str(e)[:100]}")
    return None


def sp_play(items):
    """Plays a list of track metas (or one playlist/album/artist) on the dashboard player. True if it worked."""
    dev = sp_device()
    if not dev or not items:
        return False
    first = items[0]
    ctx = first["uri"].split(":")[1] in ("playlist", "album", "artist")
    body = {"context_uri": first["uri"]} if ctx else {"uris": [t["uri"] for t in items[:20]]}
    try:
        sp_api("PUT", "/me/player/play", {"device_id": dev}, body)
    except Exception as e:
        log(f"Spotify play problem: {str(e)[:120]}")
        return False
    DISPLAY.set_panel("now", kind="spotify", uri=first["uri"], title=first.get("title", ""), artist=first.get("artist", ""), art=first.get("art", ""))
    log(f"Playing {first['uri']} through the Spotify Web API")
    return True


def sp_now_showing():
    """After next/previous: tells the dashboard which song is playing now."""
    time.sleep(1.2)
    try:
        d = sp_api("GET", "/me/player/currently-playing")
        t = d.get("item") or {}
        if t.get("uri"):
            im = (t.get("album") or {}).get("images") or []
            DISPLAY.set_panel("now", kind="spotify", uri=t["uri"], title=t.get("name", ""),
                              artist=", ".join(a["name"] for a in t.get("artists", [])[:2]), art=im[0]["url"] if im else "")
    except Exception as e:
        log(f"Spotify now-playing problem: {str(e)[:100]}")


def sp_command(kind, arg=None):
    """next / prev / pause / play / volup / voldown / volume N / queue <query>. Returns True if done through the API."""
    if not sp_signed_in():
        return False
    try:
        dev = sp_device()
        if not dev:
            return False
        if kind in ("next", "prev"):
            sp_api("POST", "/me/player/" + ("next" if kind == "next" else "previous"), {"device_id": dev})
            threading.Thread(target=sp_now_showing, daemon=True).start()
        elif kind in ("pause", "play"):
            sp_api("PUT", "/me/player/" + kind, {"device_id": dev})
            DISPLAY.set_panel("now", kind="spotify", uri=DISPLAY.panel.get("uri", ""), title=DISPLAY.panel.get("title", ""),
                              artist=DISPLAY.panel.get("artist", ""), art=DISPLAY.panel.get("art", ""))
            DISPLAY.panel_playing = (kind == "play")
        elif kind in ("volup", "voldown", "volume"):
            if kind == "volume":
                vol = int(arg)
            else:
                cur = [d for d in sp_api("GET", "/me/player/devices").get("devices", []) if d.get("id") == dev]
                vol = int((cur[0].get("volume_percent") if cur and cur[0].get("volume_percent") is not None else 50)) + (15 if kind == "volup" else -15)
            vol = max(0, min(100, vol))
            sp_api("PUT", "/me/player/volume", {"volume_percent": vol, "device_id": dev})
            log(f"Spotify volume {vol}%")
        elif kind == "queue":
            m = _spotify_find(arg)
            if not m:
                return False
            sp_api("POST", "/me/player/queue", {"uri": m["uri"], "device_id": dev})
            log(f"Added {m['uri']} to the Spotify queue")
        else:
            return False
        return True
    except Exception as e:
        log(f"Spotify control problem ({kind}): {str(e)[:120]}")
        return False


def spotify_login():
    """One-time sign-in (PKCE, no secret needed): opens the Spotify page in your browser, catches the answer on this laptop."""
    import base64, hashlib, secrets, webbrowser
    from http.server import BaseHTTPRequestHandler, HTTPServer
    k = _sp_keys()
    if not k.get("clientId"):
        # first run: the id may still be in the older plain file
        alt = os.path.join(os.path.dirname(HERE), "spotify-key.txt")
        try:
            ln = [x.strip() for x in open(alt, encoding="utf-8-sig").read().splitlines() if x.strip()]
            k = {"clientId": ln[0], "clientSecret": ln[1] if len(ln) > 1 else ""}
        except Exception:
            print("No Spotify keys found. Run SET-SPOTIFY first."); return 1
    verifier = secrets.token_urlsafe(64)[:100]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(12)
    got = {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == state and q.get("code"):
                got["code"] = q["code"][0]
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(b"<h2>Jarvis is connected to Spotify. You can close this tab.</h2>" if got.get("code")
                             else b"<h2>That didn't work. Close this tab and try again.</h2>")
        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 8888), H)
    srv.timeout = 240
    url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(
        {"client_id": k["clientId"], "response_type": "code", "redirect_uri": SP_REDIRECT, "scope": SP_SCOPES,
         "state": state, "code_challenge_method": "S256", "code_challenge": challenge})
    webbrowser.open(url)
    print("Opened Spotify in your browser. Click Agree there...")
    t0 = time.time()
    while "code" not in got and time.time() - t0 < 240:
        srv.handle_request()
    if "code" not in got:
        print("No answer from Spotify. Try again."); return 1
    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": got["code"], "redirect_uri": SP_REDIRECT,
                                   "client_id": k["clientId"], "code_verifier": verifier}).encode()
    req = urllib.request.Request("https://accounts.spotify.com/api/token", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    d = json.loads(secure_read(req).decode("utf-8-sig"))
    k["refreshToken"] = d["refresh_token"]
    _sp_save(k)
    print("Done. Spotify is connected. You can close this window.")
    return 0


def sp_token_server():
    """Gives the dashboard's Spotify player a short-lived access token. Listens on this laptop only (127.0.0.1)."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            origin = self.headers.get("Origin", "")
            ok = origin in ("", "null") or origin.startswith("http://localhost") or origin.startswith("http://127.0.0.1")
            body, code = b"{}", 403
            if ok and self.path.split("?")[0] == "/token":
                try:
                    tok = sp_access()
                    if tok:
                        body, code = json.dumps({"access_token": tok, "expires_in": max(60, int(_SP["exp"] - time.time()))}).encode(), 200
                    else:
                        body, code = b'{"error":"not signed in"}', 404
                except Exception:
                    body, code = b'{"error":"token problem"}', 500
            self.send_response(code)
            self.send_header("Content-Type", "application/json"); self.send_header("Cache-Control", "no-store")
            if ok and origin:
                self.send_header("Access-Control-Allow-Origin", origin)
            self.end_headers(); self.wfile.write(body)
        def log_message(self, *a):
            pass
    try:
        HTTPServer(("127.0.0.1", 8798), H).serve_forever()
    except Exception as e:
        log(f"Spotify token server problem: {e!r}")


def spotify_step(delta):
    """'Next song' / 'previous song' in the dashboard player: opens the neighbouring track from the last search."""
    items, pos = _SP_QUEUE["items"], _SP_QUEUE["pos"] + delta
    if not items or not (0 <= pos < len(items)):
        return False
    _SP_QUEUE["pos"] = pos
    t = items[pos]
    DISPLAY.set_panel("open", kind="spotify", uri=t["uri"], title=t["title"], artist=t["artist"], art=t["art"])
    log(f"Spotify: {'next' if delta > 0 else 'previous'} track ({pos + 1}/{len(items)})")
    return True


MEDIA_RE = [
    (r"\b(pause|stop|resume|continue|unpause)\s+(?:the\s+)?(?:music|song|track|playlist|spotify|video|playback)\b|\b(?:play|pause)\s+(?:the\s+)?music\s*$", "playpause", 1),
    (r"\b(?:next|skip)\s+(?:the\s+)?(?:song|track|one)\b|\bskip (?:this|it)\b", "next", 1),
    (r"\b(?:previous|last|go back a)\s+(?:song|track)\b", "prev", 1),
    (r"\b(?:turn|put)\s+(?:the\s+)?(?:volume|it|music|sound)\s+up\b|\bvolume up\b|\blouder\b", "volup", 5),
    (r"\b(?:turn|put)\s+(?:the\s+)?(?:volume|it|music|sound)\s+down\b|\bvolume down\b|\bquieter\b", "voldown", 5),
    (r"\bmute\b|\bunmute\b", "mute", 1),
]


# ---- laptop control: hands a spoken task to Claude Code on this laptop (signed in locally, no keys anywhere in Jarvis)
CONTROL_RE = (r"^(?:jarvis[, ]+)?(?:(?:on|using|with)\s+(?:the\s+|my\s+)?(?:laptop|computer|pc)[, ]+(?:please[, ]+)?|"
              r"(?:laptop|computer)[, ]+(?:please[, ]+)?|control\s+(?:the\s+|my\s+)?(?:laptop|computer|pc)(?:\s+and|\s+to|[, ]+)\s*)(.{4,})$")
STOP_RE = r"^(?:jarvis[, ]+)?(?:please[, ]+)?(?:stop|cancel|abort|halt)(?:\s+(?:that|it|everything|now|the laptop|controlling|please))*$"
CONTROL_RULES = (
    "You are controlling Eli's Windows laptop because Eli asked out loud, and the screen is a TV in their bedroom. "
    "Do the task directly with the shell (PowerShell is fine), then reply with ONE or TWO plain sentences saying what you did. "
    "Hard rules: never type, read, show, store or save passwords, API keys, tokens, card numbers or secret links; never log in to "
    "anything on Eli's behalf; never buy, pay, subscribe, send messages or emails, or post anything; never delete, move or overwrite "
    "files that you did not create in this task; never install, uninstall or update software; never change security settings, "
    "accounts, the registry, startup items or the school's or any admin settings. If the task needs any of those, do not do it: "
    "reply with one sentence saying what you need Eli's OK for. Keep to the task; do not browse around. Jarvis (C:\\Dashboard\\jarvis) "
    "and the dashboard (C:\\Dashboard) must not be edited, stopped or deleted.")
CONTROL_DENY = ["Bash(rm *)", "Bash(del *)", "Bash(rmdir *)", "Bash(rd *)", "Bash(format *)", "Bash(reg *)", "Bash(shutdown *)",
                "Bash(winget *)", "Bash(choco *)", "Bash(pip install *)", "Bash(npm install *)", "Bash(msiexec *)",
                "Bash(schtasks *)", "Bash(netsh *)", "Bash(net user *)", "Bash(cipher *)", "Bash(taskkill *)",
                "PowerShell(Remove-Item *)", "PowerShell(Set-ItemProperty *)", "PowerShell(New-ItemProperty *)",
                "PowerShell(Stop-Computer *)", "PowerShell(Restart-Computer *)", "PowerShell(Stop-Process *)",
                "PowerShell(Uninstall-*)", "PowerShell(Install-*)", "PowerShell(Set-ExecutionPolicy *)",
                "PowerShell(Invoke-WebRequest *)", "PowerShell(Invoke-RestMethod *)", "Bash(curl *)", "Bash(wget *)"]


class Control:
    def __init__(self):
        self.proc = None
        self.running = False
        self.cancelled = False

    def exe(self):
        for c in (S.get("claudeCodePath") or "", os.path.expandvars(r"%USERPROFILE%\.local\bin\claude.exe"),
                  os.path.expandvars(r"%APPDATA%\npm\claude.cmd")):
            if c and os.path.exists(c):
                return c
        return None

    def start(self, task):
        if self.running:
            return False
        exe = self.exe()
        if not exe:
            DISPLAY.show("answer", title="Laptop control", text="Claude Code isn't installed here yet.", icon="⚠️", seconds=10)
            log("Laptop control: Claude Code not found")
            return False
        self.running, self.cancelled = True, False
        threading.Thread(target=self._run, args=(exe, task), daemon=True).start()
        return True

    def _run(self, exe, task):
        import subprocess
        log(f"Laptop control started: {task[:120]!r}")
        DISPLAY.show("answer", heard=task[:140], title="Laptop control", text="On it.", icon="🖥️", seconds=600, control=task[:120])
        # keep the red banner on the TV for as long as the task runs
        threading.Thread(target=self._banner, args=(task,), daemon=True).start()
        out = ""
        try:
            args = [exe, "-p", task, "--output-format", "text", "--permission-mode", "acceptEdits", "--max-turns", "30",
                    "--no-session-persistence", "--append-system-prompt", CONTROL_RULES,
                    "--allowedTools", "Bash", "PowerShell", "Read", "Glob", "Grep", "WebSearch", "WebFetch",
                    "--disallowedTools"] + CONTROL_DENY
            self.proc = subprocess.Popen(args, cwd=os.path.expanduser("~"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                         creationflags=0x08000000)
            try:
                out, _ = self.proc.communicate(timeout=60 * float(S.get("controlMaxMinutes", 10)))
            except subprocess.TimeoutExpired:
                self.stop()
                out = "That took too long, so I stopped."
        except Exception as e:
            out = f"I couldn't run that: {str(e)[:100]}"
            log(f"Laptop control problem: {e!r}")
        finally:
            self.running = False
            self.proc = None
        if self.cancelled:
            msg, icon = "Stopped.", "🛑"
        else:
            msg, icon = clean_reply((out or "").strip()) or "Done.", "✅"
        log(f"Laptop control finished: {msg[:200]!r}")
        chime("done")
        DISPLAY.show("answer", heard=task[:140], title="Laptop control", text=msg[:900], icon=icon, seconds=15, control="")

    def _banner(self, task):
        while self.running:
            time.sleep(8)
            if self.running:
                DISPLAY.show("answer", heard=task[:140], title="Laptop control", text="Working on it...", icon="🖥️", seconds=600, control=task[:120])

    def stop(self):
        """Spoken 'stop' / 'Hey Jarvis' while it's working: kills the task and everything it started."""
        p = self.proc
        if self.running:
            self.cancelled = True
        if p is not None and p.poll() is None:
            import subprocess
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)
            log("Laptop control stopped by voice")


CONTROL = Control()



# ---- "ask the Claude app to ...": brings the Claude desktop app forward, starts a new chat and sends it the request, so the
# app's own computer use does the work (permission prompts are answered by you or your own helper; Jarvis never answers them)
ASKAPP_RE = (r"\b(?:ask|tell|get)\s+(?:the\s+)?claude(?:\s+(?:app|desktop(?:\s+app)?))?\s+(?:to\s+)?(.{4,})$"
             r"|\buse\s+(?:the\s+)?(?:computer|screen)\s+control\s+(?:to\s+)?(.{4,})$")



UIA_PS = r"""
param([long]$Hwnd, [string]$Action)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$AE = [System.Windows.Automation.AutomationElement]; $CT = [System.Windows.Automation.ControlType]
$root = $AE::FromHandle([IntPtr]$Hwnd)
function Find-All($types) {
  $conds = @(); foreach ($t in $types) { $conds += New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $t) }
  $or = New-Object System.Windows.Automation.OrCondition($conds)
  return $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $or)
}
$out = @{ ok = $false; names = @(); detail = "" }
if ($Action -eq "newchat") {
  $els = Find-All @($CT::Button, $CT::Hyperlink, $CT::MenuItem, $CT::TabItem, $CT::ListItem, $CT::Text)
  $hit = $null
  foreach ($e in $els) {
    $n = [string]$e.Current.Name
    if ($n.Length -gt 0 -and $out.names.Count -lt 40) { $out.names += $n.Substring(0, [Math]::Min(30, $n.Length)) }
    if ($n -match '^\s*(New chat|New session|New conversation|New task)\s*$') { if (-not $hit -or $hit.Current.Name -eq 'New') { $hit = $e } }
    elseif (-not $hit -and $n -match '^\s*New\s*$') { $hit = $e }
  }
  if ($hit) {
    try { ($hit.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)).Invoke(); $out.ok = $true; $out.detail = "invoked: " + $hit.Current.Name }
    catch { try { $hit.SetFocus(); $out.detail = "focused only: " + $hit.Current.Name } catch { $out.detail = "found but not clickable" } }
  } else { $out.detail = "no New chat button seen" }
}
elseif ($Action -eq "send") {
  $els = Find-All @($CT::Button)
  $hit = $null
  foreach ($e in $els) {
    $n = [string]$e.Current.Name
    if ($n.Length -gt 0 -and $out.names.Count -lt 40) { $out.names += $n.Substring(0, [Math]::Min(30, $n.Length)) }
    if ($n -match '(?i)^\s*(send|submit)\b|\bsend (message|prompt)' -and -not $e.Current.IsOffscreen) { $hit = $e }
  }
  if ($hit) {
    try { ($hit.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)).Invoke(); $out.ok = $true; $out.detail = "invoked: " + $hit.Current.Name }
    catch { $out.detail = "send button found but not clickable" }
  } else { $out.detail = "no Send button seen" }
}
elseif ($Action -eq "composer") {
  $els = Find-All @($CT::Edit, $CT::Document)
  $best = $null; $pref = $null
  foreach ($e in $els) {
    if ($e.Current.IsOffscreen) { continue }
    $nm = [string]$e.Current.Name
    if ($nm -match 'search|filter|rename|find') { continue }
    $best = $e
    if ($nm -match 'prompt|message|reply|write|ask|talk|chat') { $pref = $e }
  }
  if ($pref) { $best = $pref }
  if ($best) {
    try { $best.SetFocus() } catch {}
    $val = ""
    try { $val = ($best.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)).Current.Value } catch {}
    $out.ok = $true; $out.value = $val; $out.detail = "empty=" + ([string]::IsNullOrWhiteSpace($val)) + " name=" + $best.Current.Name
  } else { $out.detail = "no input box seen" }
}
$out | ConvertTo-Json -Compress
"""

class AskApp:
    def __init__(self):
        self.active = False
        self.aumid = None
        self.until = 0.0

    def _find_window(self):
        import ctypes
        from ctypes import wintypes
        import psutil
        u = ctypes.windll.user32
        hit = []
        def cb(h, _):
            if not u.IsWindowVisible(h):
                return True
            n = u.GetWindowTextLengthW(h)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1); u.GetWindowTextW(h, buf, n + 1)
            if buf.value.strip() == "Claude":
                pid = wintypes.DWORD(0); u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                try:
                    if psutil.Process(pid.value).name().lower() == "claude.exe":
                        hit.append(h)
                except Exception:
                    pass
            return True
        u.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(cb), 0)
        return hit[0] if hit else None

    def _front(self, h):
        import ctypes
        u = ctypes.windll.user32
        u.ShowWindow(h, 9)                                   # restore if minimised
        u.keybd_event(0x12, 0, 0, 0); u.keybd_event(0x12, 0, 2, 0)   # lets Windows allow the focus switch
        u.SetForegroundWindow(h)

    def _keys(self, *vks):
        import ctypes
        u = ctypes.windll.user32
        for v in vks:
            u.keybd_event(v, 0, 0, 0)
        for v in reversed(vks):
            u.keybd_event(v, 0, 2, 0)
        time.sleep(0.15)

    def _uia(self, h, action):
        import subprocess, tempfile
        try:
            path = os.path.join(tempfile.gettempdir(), "jarvis-uia.ps1")
            open(path, "w", encoding="utf-8").write(UIA_PS)
            p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path, "-Hwnd", str(h), "-Action", action],
                               capture_output=True, text=True, timeout=40, creationflags=0x08000000)
            return json.loads(p.stdout.strip().splitlines()[-1])
        except Exception as e:
            return {"ok": False, "detail": f"uia problem: {str(e)[:80]}", "names": []}

    def start(self, task, context="", on_sent=None):
        if self.active:
            return False
        self.active = True
        self.on_sent = on_sent
        threading.Thread(target=self._run, args=(task, context), daemon=True).start()
        return True

    def _fail(self, why):
        log(f"Ask the Claude app: FAILED - {why}")
        DISPLAY.show("answer", title="Claude app", text="I couldn't hand that to the Claude app (" + why + "). Nothing was sent.", icon="⚠️", seconds=15, control="")
        try:
            VOICE.say("Sorry, I couldn't hand that to the Claude app.")
        except Exception:
            pass

    def _run(self, task, context=""):
        import subprocess
        try:
            msg = ("Please do this by controlling my computer with computer use (open the apps you need and ask to use them; I will allow them): "
                   + task)
            if context.strip():
                msg += "\n\nFor context, this is what I was just saying to my voice assistant (use it only if it helps):\n" + context.strip()
            msg = msg[:4000]
            had = self._find_window() is not None
            # 1) preferred: Claude's own link opens a NEW chat with the request already typed in (no clicking around)
            link = "claude://claude.ai/new?q=" + urllib.parse.quote(msg, safe="")
            opened = False
            try:
                os.startfile(link)
                opened = True
                log(f"Ask the Claude app: opened a new chat with the request ({len(msg)} characters)")
            except Exception as e:
                log(f"Ask the Claude app: the claude:// link didn't open ({str(e)[:80]}); using the button instead")
            h = None
            for _ in range(60 if not had else 20):
                time.sleep(0.5)
                h = self._find_window()
                if h:
                    break
            if not h:
                return self._fail("the app window didn't appear")
            time.sleep(1.0 if had else 4.0)
            if not opened:
                # 2) fallback: click the app's "New" button, then paste
                self._front(h); time.sleep(0.6)
                r = self._uia(h, "newchat")
                log(f"Ask the Claude app: new chat via the button: {r.get('detail')}")
                if not r.get("ok"):
                    log(f"Ask the Claude app: buttons seen: {r.get('names')}")
                    return self._fail("couldn't find the New chat button")
                time.sleep(2.0)
            self._front(h)
            time.sleep(0.6)
            c = self._uia(h, "composer")
            log(f"Ask the Claude app: input box: {c.get('detail')}")
            val = str(c.get("value") or "")
            if not c.get("ok") and not opened:
                return self._fail("couldn't find the chat input box")
            if not c.get("ok"):
                log("Ask the Claude app: couldn't read the input box (the app doesn't show it to Windows yet); the link already filled it in, so pressing Enter")
            want = task.strip()[:25].lower()
            if opened:
                if val.strip() and want not in " ".join(val.lower().split()):
                    return self._fail("the new chat didn't have your request in it")
            else:
                if val.strip():
                    return self._fail("the input box wasn't empty")
                subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $env:JARVIS_MSG"],
                               env=dict(os.environ, JARVIS_MSG=msg), timeout=15, creationflags=0x08000000)
                self._keys(0x11, 0x56)                      # Ctrl+V into the (verified) chat box
                time.sleep(0.6)
            stuck = True
            time.sleep(2.0)                                 # let the page finish loading before sending
            for attempt in (1, 2, 3, 4, 5):
                self._front(h); time.sleep(0.5)
                if attempt >= 2:
                    self._uia(h, "composer")                # put the cursor in the box
                    if attempt in (2, 4):
                        self._keys(0x20); time.sleep(0.2); self._keys(0x08); time.sleep(0.3)   # nudge so the page notices the text
                if attempt in (1, 3, 5):
                    sb = self._uia(h, "send")
                    log(f"Ask the Claude app: Send button (try {attempt}): {sb.get('detail')}")
                    if not sb.get("ok"):
                        log(f"Ask the Claude app: buttons seen: {sb.get('names')}")
                        self._keys(0x0D)
                else:
                    self._keys(0x0D)                        # Enter
                time.sleep(2.0)
                after = self._uia(h, "composer")
                left = " ".join(str(after.get("value") or "").lower().split())
                if not (after.get("ok") and left and want in left):
                    stuck = False                           # box is empty (or unreadable): it went
                    break
                log(f"Ask the Claude app: still in the box after try {attempt}")
            if stuck:
                return self._fail("the request is still sitting in the box, it wasn't sent")
            log(f"Ask the Claude app: sent {task[:100]!r}")
            if getattr(self, "on_sent", None):
                try:
                    self.on_sent()
                except Exception:
                    pass
            self.until = time.time() + 60 * float(S.get("controlMaxMinutes", 10))
            DISPLAY.show("answer", heard=task[:140], title="Claude app", text="Claude is working on it. Say \"stop\" to cancel.",
                         icon="🖥️", seconds=600, control="Claude app: " + task[:100])
            while self.active and time.time() < self.until:
                time.sleep(1)
        except Exception as e:
            log(f"Ask the Claude app problem: {e!r}")
            self._fail("something went wrong")
        finally:
            was = self.active
            self.active = False
            if was:
                DISPLAY.show("idle")

    def stop(self):
        if not self.active:
            return
        self.active = False
        try:
            h = self._find_window()
            if h:
                self._front(h)
                time.sleep(0.3)
                self._keys(0x1B); self._keys(0x1B)          # Esc stops the app's screen control
        except Exception:
            pass
        log("Claude app task stopped by voice")
        DISPLAY.show("idle")


ASKAPP = AskApp()


ACTION_RE = (r"^(?:hey jarvis[, ]+|jarvis[, ]+)?(?:please[, ]+)?(?:(?:can|could|would) you (?:please )?|i (?:want|need) you to |i'd like you to )?"
             r"(?:open|launch|start up|find|look for|search (?:my|the) (?:computer|laptop|files|documents|downloads)|create|make (?:a|me a) (?:folder|file|document|shortcut)|"
             r"rename|move|copy|delete|organi[sz]e|tidy|clean up|download|install|set up|take a screenshot|navigate|edit|"
             r"minimi[sz]e|maximi[sz]e|turn (?:on|off)|change (?:my )?(?:settings|wallpaper|background))\b")


def is_action_request(text):
    """True if it sounds like 'do something on the laptop' (open, find, create, tidy ...), not a question or a picture request."""
    t = " ".join(re.sub(r"[^\w\s'+.:/-]", " ", text.lower()).split())
    if re.search(r"\b(?:pictures?|photos?|images?|pics?|photographs?)\b", t):
        # picture requests ("show me pictures of ...", "find photos of ...") go to the Claude app now
        return bool(S.get("picturesEnabled", False) is False and re.search(r"\b(?:show|find|get|pull up|bring up|put up|look up|search|display)\b", t))
    return bool(re.match(ACTION_RE, t))


NEEDS_SCREEN_RE = re.compile(r"\b(?:click|double click|right click|tap|press the|scroll|drag|drop|type (?:in|into)|fill (?:in|out)|select|on (?:the |my )?screen|on this page|the (?:first|second|third|fourth|fifth|top|next|last) (?:one|result|link|video|song|item|button)|this (?:button|link|video|page|window|tab)|sign in|log ?in)\b")


def route_request(said, voice_chat):
    """Fixed commands first (music, TV, pause...). If none matched and it sounds like a laptop job, send it to the Claude app."""
    try:
        label = run_voice_command(said)
    except Exception as e:
        log(f"Voice command problem: {e!r}")
        label = None
    if label is None and S.get("autoHandOff", True) and S.get("laptopControl", True) and is_action_request(said):
        task = said.strip()
        if task and not task.startswith("You are Jarvis") and getattr(voice_chat, "_app_sent", "") != task:
            voice_chat._app_sent = task
            if S.get("backgroundFirst", True) and not NEEDS_SCREEN_RE.search(" " + task.lower() + " ") and CONTROL.exe():
                log(f"Looks like a laptop job, doing it quietly in the background: {task[:100]!r}")
                if CONTROL.start(task):
                    voice_chat.end_requested = True
                return
            log(f"Looks like a laptop job that needs the screen, handing it to the Claude app: {task[:100]!r}")
            def _done():
                voice_chat.end_requested = True      # the voice chat steps aside only once the request has really been sent
            ASKAPP.start(task, voice_chat.history_text(), on_sent=_done)


def run_voice_command(said):
    """Returns a short label if 'said' was a laptop/TV command that was carried out, else None."""
    t = " " + re.sub(r"[^\w\s+'.:/-]", " ", said.lower()) + " "
    t = " ".join(t.split())
    if (CONTROL.running or ASKAPP.active) and re.search(STOP_RE, t):
        CONTROL.stop(); ASKAPP.stop()
        return "stop"
    ma = re.search(ASKAPP_RE, t)
    if ma and S.get("laptopControl", True):
        return "askapp" if ASKAPP.start((ma.group(1) or ma.group(2)).strip(), CLAUDE.history_text()) else None
    m = re.search(CONTROL_RE, t)
    if m and S.get("laptopControl", True):
        return "control" if CONTROL.start(m.group(1).strip()) else None
    if re.search(BACK_RE, t):
        close_tv_page()
        if DISPLAY.panel.get("kind") != "none":
            DISPLAY.set_panel("close")
        DISPLAY.show("idle")
        return "back"
    if DISPLAY.panel.get("kind") != "none" and re.search(r"\b(exit|leave|close|get out of) (?:the )?(?:full ?screen|big player|music view)\b|\b(?:minimi[sz]e|shrink) (?:the )?(?:player|music|view)\b|\bsmall player\b", t):
        DISPLAY.set_panel("mini")
        return "mini"
    if DISPLAY.panel.get("kind") != "none" and re.search(r"\b(?:full ?screen|big player|maximi[sz]e) (?:the )?(?:player|music|view)\b|\b(?:go|make it) full ?screen\b", t):
        DISPLAY.set_panel("full")
        return "full"
    mq = re.search(r"\b(?:add|put|queue)\s+(.+?)\s+(?:to|in|on)\s+(?:the\s+)?(?:queue|up next)\b", t)
    if mq and sp_signed_in():
        return "queue" if sp_command("queue", mq.group(1).strip()) else None
    mv = re.search(r"\b(?:set|turn|put)\s+(?:the\s+)?(?:volume|music|sound)\s+(?:up\s+)?to\s+(\d{1,3})\b|\bvolume\s+(?:to\s+)?(\d{1,3})\b", t)
    if mv and sp_signed_in() and sp_command("volume", mv.group(1) or mv.group(2)):
        return "volume"
    for pat, key, n in MEDIA_RE:
        if re.search(pat, t):
            if sp_signed_in() and key in ("next", "prev", "volup", "voldown", "playpause") and DISPLAY.panel.get("kind") == "spotify":
                kind = {"playpause": ("pause" if getattr(DISPLAY, "panel_playing", False) else "play")}.get(key, key)
                if sp_command(kind):
                    return key
            if DISPLAY.panel.get("kind") == "spotify" and DISPLAY.panel.get("command") != "close" and key in ("playpause", "next", "prev"):
                if key == "playpause":
                    DISPLAY.set_panel(key)
                    return key
                return key if spotify_step(1 if key == "next" else -1) else None
            if key in ("next", "prev") and DISPLAY.panel.get("kind") == "spotify":
                return None
            return key if press_media(key, n) else None
    m = re.search(SPOTIFY_RE, t)
    if m:
        q = (m.group(1) or m.group(2) or "").strip()
        if q:
            return "spotify" if play_spotify(q) else None
    # "play Shape of You" with no "on Spotify": treat it as a song request when Spotify is set up or the player is already on
    m = re.search(r"\b(?:play|put on|queue up|can you play|could you play)\s+(?!the\s+(?:music|video|game|chat|song)\b)(.+?)(?:\s+(?:please|for me|now))*$", t)
    if m and not re.search(r"\bon (?:the )?(?:tv|telly|screen|youtube|netflix)\b|\b(?:chat|conversation|game|video|it|that|this|something|anything|music|a song|some music|again)$", m.group(1)) \
            and not re.match(r"(?:it|that|this|something|anything|some|a|an|my|me|back|again|next|previous|the)\b", m.group(1)) \
            and (DISPLAY.panel.get("kind") == "spotify" or os.path.exists(os.path.join(HERE, "spotify-keys.json"))
                 or os.path.exists(os.path.join(os.path.dirname(HERE), "spotify-key.txt"))):
        q = re.sub(r"^(?:some|a bit of|a little)\s+", "", m.group(1).strip())
        if 1 <= len(q.split()) <= 8:
            return "spotify" if play_spotify(q) else None
    m = re.search(TV_RE, t)
    if m and not re.search(SHOW_SKIP, m.group(1)):
        what = m.group(1).strip()
        if what and what not in ("it", "that", "this"):
            url = tv_url(what)
            if re.match(r"^https://(www\.)?(youtube\.com/watch|youtu\.be/)", url):
                DISPLAY.set_panel("open", kind="youtube", url=url, title=what)
                return "tv"
            return "tv" if open_on_tv(url) else None
    return None


def DISPLAY_BUSY():
    """True while Jarvis is speaking or a laptop task is running (don't start background chores)."""
    return VOICE.speaking.is_set() or CONTROL.running


def busy_marker():
    """Keeps a '.busy' file fresh while Jarvis is in a chat or speaking, so the updater never restarts it mid-conversation."""
    path = os.path.join(HERE, ".busy")
    stuck = 0
    while True:
        try:
            # safety net: if the chat screen is still up but no chat is open, put the TV back to idle
            lt = DISPLAY.latest
            if lt and lt.get("state") == "chat" and not CLAUDE.active and CLAUDE.cmds.empty():
                stuck += 1
                if stuck >= 2:
                    stuck = 0
                    log("TV was still showing the chat screen after the chat ended; returning to the dashboard")
                    DISPLAY.show("idle")
            else:
                stuck = 0
            if CLAUDE.active or CLAUDE.state not in ("closed", "") or not CLAUDE.cmds.empty() or VOICE.speaking.is_set():
                with open(path, "w") as f:
                    f.write(str(time.time()))
            elif os.path.exists(path):
                os.remove(path)
        except Exception:
            pass
        time.sleep(2)


def update_watcher():
    """Checks GitHub for a new Jarvis every 5 minutes (never while a Claude chat is open)."""
    import subprocess
    script = os.path.join(HERE, "update-jarvis.ps1")
    first = True
    while True:
        time.sleep(60 if first else 300)     # first check a minute after start-up (start-up itself no longer waits for it)
        first = False
        if CLAUDE.active or not os.path.exists(script) or os.path.exists(os.path.join(HERE, ".no-update")):
            continue
        try:
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                            "-File", script], timeout=300, creationflags=0x08000000)
        except Exception as e:
            log(f"Update check problem: {e!r}")


def is_active(now=None):
    if not S.get("quietHours", False):
        return True            # quiet hours are off, whatever times are in the settings file
    n = (now or dt.datetime.now()).strftime("%H:%M")
    a, b = S["activeFrom"], S["activeUntil"]
    return (a <= n < b) if a <= b else (n >= a or n < b)


def schedule_watcher():
    """Wakes Jarvis in the morning with a short hello, and puts it to sleep at night."""
    was = is_active()
    while True:
        time.sleep(20)
        now = is_active()
        if now == was:
            continue
        was = now
        if now:
            log("Good morning: Jarvis is awake")
            if S["morningHello"]:
                try:
                    w = skill_weather(" ", "")
                    DISPLAY.show("answer", title=f"Good morning, {S['name']}", text=w[2], icon="☀️", seconds=20)
                    VOICE.say(f"Good morning, {S['name']}. " + w[0])
                except Exception as e:
                    log(f"Morning hello failed: {e!r}")
        else:
            log("Good night: Jarvis is sleeping")
            CLAUDE.stop()
            DISPLAY.show("idle")


# ---- the brain: decide what was asked
def answer(heard):
    """Returns (spoken, title, shown, icon) or None for 'say nothing'."""
    t = " " + heard.lower().strip() + " "
    n = dt.datetime.now()
    name = S["name"]
    if re.search(r"\b(never mind|nevermind|cancel that|forget it)\b", t) and "timer" not in t:
        return None
    if "timer" in t or re.search(r"\b(remind me in|countdown)\b", t):
        return skill_timer(t.strip(), heard)
    topic = show_topic(t)
    if topic:
        return skill_images(topic)
    if re.search(r"\bwhat( is|'s|s)? the time\b|\bwhat time\b|\btime is it\b", t):
        return f"It is {say_time(n)}, {name}.", "Time", say_time(n), "🕐"
    if re.search(r"\b(date|what day)\b", t):
        return f"It's {n:%A} the {n.day}{'th' if 11 <= n.day <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n.day % 10, 'th')} of {n:%B}.", \
            "Today", f"{n:%A}\n{n.day} {n:%B %Y}", "📅"
    if re.search(r"\b(weather|temperature|rain|raining|umbrella|hot|cold|warm|sunny|forecast|jacket)\b", t):
        return skill_weather(t, heard)
    if re.search(r"\b(timetable|schedule|class|classes|school|what's on|whats on|what is on|lessons?)\b", t):
        return skill_schedule(t, heard)
    if re.search(r"\b(steps|sleep|slept|heart rate|heart|watch)\b", t):
        return skill_watch(t, heard)
    if re.search(r"\b(good night|goodnight)\b", t):
        return f"Good night, {name}. I'll keep watch.", "Good night", "Sleep well 🌙", "🌙"
    if re.search(r"\b(good morning)\b", t):
        return f"Good morning, {name}! " + skill_weather(" ", heard)[0], "Good morning", "Have a great day", "☀️"
    if re.search(r"\b(thank you|thanks|cheers)\b", t):
        return "Always a pleasure.", "", "", ""
    if re.search(r"\b(hello|hi|hey|how are you)\b", t) and len(t.split()) <= 4:
        return f"At your service, {name}.", "Hello", f"Hi {name} 👋", "👋"
    if re.search(r"\b(who are you|your name|what can you do|help)\b", t):
        return ("I'm Jarvis, your assistant. I can tell you the time and weather, set timers, "
                "read your schedule, check your steps and sleep, or look things up.", "Jarvis", 
                "Time · Weather · Timers\nTimetable · Watch\n\"Who is...\" / \"What is...\"", "🤖")
    m = re.search(r"\b(?:who (?:is|was|were|are)|what (?:is|are|was|were) (?:a |an |the )?|what's (?:a |an |the )?|"
                  r"tell me about|search (?:for )?|look up|google|define)\s+(.+)", t)
    if S["claudeVoice"]:
        r = hand_to_claude(heard)
        if r:
            return r
    if m:
        return skill_lookup(m.group(1))
    return None if not heard.strip() else (
        "I'm afraid I can't help with that yet. Try the weather, a timer, your schedule, or ask me who or what something is.",
        "Not sure", "Try: weather · timer · schedule\n\"who is…\" · \"what is…\"", "🤔")


# ------------------------------------------------------------------ listening
def find_mic():
    import sounddevice as sd
    want = S.get("micDevice")
    if want in (None, ""):
        return None
    if isinstance(want, int):
        return want
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and str(want).lower() in d["name"].lower():
            return i
    log(f"Mic '{want}' not found; using the default mic")
    return None


def main():
    import numpy as np
    import sounddevice as sd
    import vosk
    from openwakeword.model import Model

    if S["claudeVoice"]:
        CLAUDE.prewarm()   # start Claude's hidden window straight away, while the speech models load (faster after a boot)
    vosk.SetLogLevel(-1)
    vosk_dir = os.path.join(HERE, "models", "vosk")
    stt_model = vosk.Model(vosk_dir)
    wake = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
    threshold = float(S["wakeThreshold"])

    audio = queue.Queue()
    CHUNK = 1280  # 80 ms at 16 kHz
    noise_floor, last_sound, seen_open = 200.0, time.time(), 0.0
    end_rec = None

    def on_audio(indata, frames, t, status):
        if not VOICE.speaking.is_set():
            audio.put(bytes(indata))

    for _k in ("wake", "done"):
        try:
            chime_prepare(_k)
        except Exception:
            pass
    threading.Thread(target=timer_watcher, daemon=True).start()
    threading.Thread(target=schedule_watcher, daemon=True).start()
    threading.Thread(target=busy_marker, daemon=True).start()
    threading.Thread(target=sp_token_server, daemon=True).start()
    threading.Thread(target=update_watcher, daemon=True).start()
    DISPLAY.show("idle")

    with sd.RawInputStream(samplerate=16000, blocksize=CHUNK, channels=1, dtype="int16",
                           device=find_mic(), callback=on_audio):
        log("Jarvis is listening for 'Hey Jarvis'")
        while True:
            try:
                data = audio.get(timeout=5)
            except queue.Empty:
                data = None
            if CLAUDE.active:
                now_t = time.time()
                if data is not None:
                    level = float(np.sqrt(np.mean(np.frombuffer(data, dtype=np.int16).astype(np.float32) ** 2)))
                    noise_floor = min(noise_floor * 1.0005 + 0.05, level + 1) if level < noise_floor * 1.5 else noise_floor
                    if level > max(noise_floor * 3.0, 450.0):
                        last_sound = now_t
                if CLAUDE.opened_at != seen_open:
                    seen_open = CLAUDE.opened_at
                    last_sound = now_t
                    try:
                        end_rec = vosk.KaldiRecognizer(stt_model, 16000, json.dumps(["goodbye for now", "end chat", "[unk]"]))
                    except Exception as e:
                        end_rec = None
                        log(f"Close-phrase listener problem: {e!r}")
                said_end = False
                if end_rec is not None and data is not None:
                    try:
                        # Only act on a finished utterance (a short pause after it), and only when the whole thing is
                        # the close phrase, so "stop chat" in the middle of a sentence doesn't end the conversation.
                        if end_rec.AcceptWaveform(data):
                            heard_txt = json.loads(end_rec.Result()).get("text", "")
                            said_end = " ".join(heard_txt.replace("[unk]", " ").split()) in ("goodbye for now", "end chat")
                    except Exception:
                        pass
                if getattr(CLAUDE, "pause_requested", False):
                    CLAUDE.pause_requested = False
                    log("Pausing the chat. Letting Claude finish its reply first.")
                    CLAUDE.finish_speaking(time.time())
                    CLAUDE.closing = True
                    DISPLAY.show("idle"); chime("done")
                    CLAUDE.pause()
                    while not audio.empty():
                        audio.get_nowait()
                    wake.reset()
                    continue
                if getattr(CLAUDE, "end_requested", False):
                    CLAUDE.end_requested = False
                    said_end, heard_txt = True, "(read from the chat)"
                if said_end:
                    log(f"Close phrase heard ({heard_txt!r}). Letting Claude finish saying goodbye, then closing.")
                    CLAUDE.finish_speaking(time.time())
                    log("Closing Claude.")
                    CLAUDE.closing = True
                    DISPLAY.show("idle"); chime("done")     # back to the dashboard straight away; tidy-up happens behind the scenes
                    CLAUDE.stop()
                    while not audio.empty():
                        audio.get_nowait()
                    wake.reset()
                    continue
                last_sound = max(last_sound, getattr(CLAUDE, "last_activity", 0))   # Claude still writing/speaking counts as not quiet
                quiet = now_t - last_sound
                if (now_t - CLAUDE.opened_at > float(S["claudeGraceSeconds"]) and quiet > float(S["claudeIdleSeconds"])) \
                        or now_t - CLAUDE.opened_at > 60 * float(S["claudeMaxMinutes"]):
                    log(f"Chat finished (quiet for {quiet:.0f}s). Closing Claude.")
                    CLAUDE.closing = True
                    DISPLAY.show("idle"); chime("done")
                    CLAUDE.stop()
                    while not audio.empty():
                        audio.get_nowait()
                    wake.reset()
                    continue
            if data is None or not is_active():
                continue
            score = wake.predict(np.frombuffer(data, dtype=np.int16))["hey_jarvis"]
            if score < threshold:
                continue

            log(f"Wake word heard (score {score:.2f})")
            if CONTROL.running:
                CONTROL.stop()
            if CLAUDE.active:
                if time.time() - CLAUDE.opened_at < 12 or score < 0.8:
                    wake.reset()      # too soon after opening, or not sure: ignore (probably Claude's own voice)
                    continue
                CLAUDE.closing = True
                DISPLAY.show("idle")
                chime("done")
                CLAUDE.stop()
                audio.queue.clear(); wake.reset()
                continue
            if S["wakeChime"]:
                chime("wake")
            greet_thread = None
            if S["wakeGreeting"]:
                greet_thread = threading.Thread(target=lambda: VOICE.say(pick_greeting()), daemon=True)
                greet_thread.start()   # speaks while Claude's voice chat is getting ready
            DISPLAY.show("listening")
            while not audio.empty():  # throw away the "hey jarvis" part
                audio.get_nowait()

            if S["alwaysClaude"] and S["claudeVoice"]:
                r = hand_to_claude("")
                if r is None:
                    VOICE.say("I'm afraid I couldn't reach Claude just now.")
                    DISPLAY.show("answer", title="Couldn't reach Claude", text="Check the internet and sign-in.\nSee jarvis.log", icon="⚠️")
                else:
                    spoken, title, shown, icon = r
                    if not CLAUDE.active:   # during a Claude chat the TV keeps the talk screen
                        DISPLAY.show("answer", title=title, text=shown, icon=icon, seconds=20)
                    if spoken:
                        VOICE.say(spoken)
                if greet_thread is not None:
                    greet_thread.join(timeout=8)
                    time.sleep(0.4)
                while not audio.empty():
                    audio.get_nowait()
                wake.reset()
                continue

            rec = vosk.KaldiRecognizer(stt_model, 16000)
            heard, start, got_speech = "", time.time(), False
            while time.time() - start < float(S["listenSeconds"]):
                try:
                    chunk = audio.get(timeout=1)
                except queue.Empty:
                    continue
                if rec.AcceptWaveform(chunk):
                    heard = json.loads(rec.Result()).get("text", "")
                    if heard:
                        break
                elif json.loads(rec.PartialResult()).get("partial"):
                    got_speech = True
                elif not got_speech and time.time() - start > 4:
                    break  # nobody spoke
            if not heard:
                heard = json.loads(rec.FinalResult()).get("text", "")
            heard = heard.strip()
            if heard in ("", "the", "huh"):
                heard = ""
            log(f"Heard: {heard!r}")

            if not heard:
                DISPLAY.show("idle")
            else:
                DISPLAY.show("thinking", heard=heard)
                try:
                    result = answer(heard)
                except Exception as e:
                    log(f"Skill failed: {e!r}")
                    result = ("My apologies, something went wrong. Please check the internet connection.",
                              "Oops", "Couldn't get that right now", "⚠️")
                if result is None:
                    DISPLAY.show("idle")
                else:
                    spoken, title, shown, icon = result[:4]
                    pics = result[4] if len(result) > 4 else None
                    if not CLAUDE.active:   # during a Claude chat the TV keeps the talk screen
                        if pics:
                            DISPLAY.show("gallery", heard=heard, title=title, icon=icon, images=pics, seconds=max(20, 7 * len(pics)))
                        else:
                            DISPLAY.show("answer", heard=heard, title=title, text=shown, icon=icon)
                    if spoken:
                        VOICE.say(spoken)

            while not audio.empty():
                audio.get_nowait()
            wake.reset()


_LOCK = None


def only_one_jarvis():
    """Make sure only one Jarvis runs at a time (otherwise several answer at once)."""
    global _LOCK
    import socket
    _LOCK = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _LOCK.bind(("127.0.0.1", 8799))
        _LOCK.listen(1)
        return True
    except OSError:
        return False


if __name__ == "__main__":
    if "--spotify-login" in sys.argv:
        sys.exit(spotify_login())
    if "--test" not in sys.argv and not only_one_jarvis():
        log("Another Jarvis is already running, so this copy is closing.")
        sys.exit(0)
    if "--test" in sys.argv:
        # Type questions instead of speaking: python jarvis.py --test
        while True:
            q = input("You: ")
            r = answer(q)
            print("Jarvis:", r)
            if r:
                DISPLAY.show("answer", heard=q, title=r[1], text=r[2], icon=r[3])
    else:
        while True:
            try:
                main()
            except Exception as e:
                log(f"Jarvis stopped with an error: {e!r}. Restarting in 10 seconds.")
                time.sleep(10)
