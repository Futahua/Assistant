"""Quick verification tests for the hardened state_manager."""
import json
import threading
import time
import state_manager as sm

passed = 0
failed = 0

def check(label, condition):
    global passed, failed
    if condition:
        print(f"  PASS: {label}")
        passed += 1
    else:
        print(f"  FAIL: {label}")
        failed += 1

print("=== Test 1: Default state ===")
s = sm.get_state()
check("has active_turn", "active_turn" in s)
check("has hop_count", "hop_count" in s)
check("default is user", s["active_turn"] == "user")
print()

print("=== Test 2: Set state ===")
sm.set_state("gateway", "test")
s = sm.get_state()
check("turn set to gateway", s["active_turn"] == "gateway")
check("requester is test", s["requester"] == "test")
check("hop_count is 0", s["hop_count"] == 0)
print()

print("=== Test 3: Check turn ===")
check("gateway can act", sm.check_turn("gateway") == True)
check("bridge cannot act", sm.check_turn("bridge") == False)
check("openclaw cannot act", sm.check_turn("openclaw") == False)
print()

print("=== Test 4: Transition by mention ===")
sm.transition_by_response("Hey <@1511680739559739392> do this", "gateway")
s = sm.get_state()
check("turn -> bridge", s["active_turn"] == "bridge")
check("hop_count incremented", s["hop_count"] == 1)
print()

print("=== Test 5: Self-mention guard ===")
sm.transition_by_response("I <@1511680739559739392> will do it", "bridge")
s = sm.get_state()
check("self-mention -> user", s["active_turn"] == "user")
print()

print("=== Test 6: Nickname mention <@!ID> ===")
sm.transition_by_response("Hey <@!1497085263288074350> check", "bridge")
s = sm.get_state()
check("nickname -> gateway", s["active_turn"] == "gateway")
print()

print("=== Test 7: First-mention wins ===")
sm.transition_by_response("<@1511680739559739392> and <@1512128614777360454>", "gateway")
s = sm.get_state()
check("first mention (bridge) wins", s["active_turn"] == "bridge")
print()

print("=== Test 8: No mention -> user ===")
sm.transition_by_response("just a regular message", "gateway")
s = sm.get_state()
check("no mention -> user", s["active_turn"] == "user")
print()

print("=== Test 9: Hop counter + loop break ===")
sm.set_state("user", "reset")
sm.set_state("gateway", "test", hop_increment=True)
sm.set_state("bridge", "test", hop_increment=True)
sm.set_state("gateway", "test", hop_increment=True)
sm.set_state("bridge", "test", hop_increment=True)
s = sm.get_state()
check("4 hops accumulated", s["hop_count"] == 4)
result = sm.check_turn("bridge")
check("loop break triggers", result == True)
s = sm.get_state()
check("after loop break -> user", s["active_turn"] == "user")
check("hops reset to 0", s["hop_count"] == 0)
print()

print("=== Test 10: Invalid state rejection ===")
sm.set_state("nonexistent_bot", "test")
s = sm.get_state()
check("invalid turn rejected (still user)", s["active_turn"] == "user")
print()

print("=== Test 11: Timeout auto-reset ===")
# Manually write a stale state
import os, tempfile
stale = {
    "active_turn": "gateway",
    "requester": "old_test",
    "last_updated": time.time() - 300,  # 5 minutes ago
    "hop_count": 0,
}
fd, tmp = tempfile.mkstemp(dir=sm.STATE_FILE.parent, suffix=".tmp")
os.write(fd, json.dumps(stale).encode())
os.fsync(fd)
os.close(fd)
os.replace(tmp, sm.STATE_FILE)
result = sm.check_turn("bridge")
check("stale turn auto-expired", result == True)
s = sm.get_state()
check("after expiry -> user", s["active_turn"] == "user")
print()

print("=== Test 12: Atomic write stress test ===")
errors = []
def stress(tid):
    for i in range(20):
        try:
            sm.set_state("gateway", f"thread-{tid}-{i}")
            sm.get_state()
        except Exception as e:
            errors.append(str(e))

threads = [threading.Thread(target=stress, args=(t,)) for t in range(5)]
for t in threads:
    t.start()
for t in threads:
    t.join()

s = sm.get_state()
check("no errors in 100 concurrent writes", len(errors) == 0)
check("file still valid JSON", "active_turn" in s and s["active_turn"] in sm._VALID_TURNS)
print()

print(f"\n{'='*40}")
print(f"Results: {passed} passed, {failed} failed")
if failed == 0:
    print("ALL TESTS PASSED")
else:
    print("SOME TESTS FAILED")
