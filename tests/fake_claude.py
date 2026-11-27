"""Stand-in for the claude CLI in tests. Costs nothing, calls no API.

Interactive (cockpit terminal): prints a marker with its arguments, then
echoes every input line as "ECHO:<line>" until "exit" or 90 s idle.
Headless (-p, B-Roll button): writes its arguments and the brief from stdin
as JSON to stdout and exits.
"""
import json
import os
import sys
import threading
import time


def main():
    args = sys.argv[1:]
    if "-p" in args:
        brief = sys.stdin.read()
        print(json.dumps({"fake_claude": "headless", "args": args,
                          "brief_chars": len(brief),
                          "workdir": os.environ.get("CUTTER_WORKDIR")}, ensure_ascii=True))
        return 0
    print("FAKE-CLAUDE-READY " + json.dumps(args, ensure_ascii=True), flush=True)
    print("CUTTER_WORKDIR=" + (os.environ.get("CUTTER_WORKDIR") or ""), flush=True)
    last = [time.time()]

    def watchdog():
        while time.time() - last[0] < 90:
            time.sleep(1)
        os._exit(0)

    threading.Thread(target=watchdog, daemon=True).start()
    for line in sys.stdin:
        last[0] = time.time()
        line = line.rstrip("\r\n")
        if line == "exit":
            break
        print("ECHO:" + line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
