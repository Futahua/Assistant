"""Watch bridge.log and ping Hermes via a flag file when new messages appear."""
import time
import os
import re

LOG = r"D:\LapSlop brotherhood\Local\discord-bridge\bridge.log"
FLAG = r"D:\LapSlop brotherhood\Local\discord-bridge\.new_msg"
LAST_SIZE = 0

# Patterns for relevant messages
MSG_PATTERNS = [
    re.compile(r"MSG from .+? in channel .+: \"(.+)\""),
    re.compile(r"-> response received after .+s: '(.+)'"),
]

print("Watching bridge.log for new messages...")

while True:
    try:
        if os.path.exists(LOG):
            current_size = os.path.getsize(LOG)
            if current_size > LAST_SIZE:
                with open(LOG, "r") as f:
                    f.seek(LAST_SIZE)
                    new_content = f.read()
                    for line in new_content.splitlines():
                        line = line.strip()
                        for pat in MSG_PATTERNS:
                            m = pat.search(line)
                            if m:
                                text = m.group(1)[:80]
                                print(f"[{time.strftime('%H:%M:%S')}] {text}")
                                # Write flag file with the latest message
                                with open(FLAG, "w") as ff:
                                    ff.write(f"{time.time()}|{line}")
                LAST_SIZE = current_size
    except Exception as e:
        print(f"Error: {e}")
    time.sleep(5)
