# Tiny helper for garmin-helper.ps1: makes one web request to Garmin using Python's own secure-connection
# code (Windows' built-in one gets rejected by Garmin). Reads {"method","url","auth"} as JSON on stdin,
# so the key never appears on a command line. Prints the answer, then the HTTP status code on the last line.
import json, sys, urllib.request, urllib.error

req = json.loads(sys.stdin.read())
r = urllib.request.Request(req["url"], method=req["method"], headers={"Authorization": req["auth"], "Accept": "*/*"})
if req["method"] == "POST":
    r.data = b""
try:
    with urllib.request.urlopen(r, timeout=30) as resp:
        body, code = resp.read().decode("utf-8", "replace"), resp.status
except urllib.error.HTTPError as e:
    body, code = e.read().decode("utf-8", "replace"), e.code
except Exception as e:
    body, code = "%s: %s" % (type(e).__name__, e), 0
sys.stdout.reconfigure(encoding="utf-8")
print(body)
print(code)
