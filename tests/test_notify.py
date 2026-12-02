import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import notify


def check(name, cond):
    print(("  ok  " if cond else " FAIL ") + name)
    assert cond, name


os.environ.pop("KUMA_PUSH_URL", None)
check("push no-op when unset", notify.push("hi") is False)
check("push accepts a status arg, still no-op when unset", notify.push("hi", "down") is False)
print("\nall notify tests passed")
