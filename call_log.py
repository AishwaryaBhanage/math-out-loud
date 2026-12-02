"""Call log and budget guard.

Every Gradium call (live or mock) is appended to a JSON-lines file, one call per
line. The running credit total is rebuilt from that file, so it survives a
notebook restart. Only live calls count towards the budget.
"""
import json
import math
import time
from pathlib import Path

# Text-to-speech: 1 credit per character (Gradium docs, guides/credits).
TTS_CREDITS_PER_CHAR = 1
# Speech-to-text: the contest FAQ says 3 per second, the Gradium docs say 2.
# We budget at 3 until the real cost is measured with the credits endpoint.
STT_CREDITS_PER_SECOND = 5   # measured 2 Dec: 76 credits for 15.4 s of audio (about 4.9 per second)


class BudgetExceeded(RuntimeError):
    """Raised before a call that would take the running total past the limit."""


def estimate_tts_credits(text):
    return len(text) * TTS_CREDITS_PER_CHAR


def estimate_stt_credits(seconds):
    return math.ceil(seconds * STT_CREDITS_PER_SECOND)


class CallLog:
    def __init__(self, path="gradium_calls.jsonl", budget_limit=120_000):
        self.path = Path(path)
        self.budget_limit = budget_limit
        self.total = 0  # estimated credits spent by live calls
        for entry in self.entries():
            if entry.get("live"):
                self.total += entry.get("credits", 0)

    def entries(self):
        if not self.path.exists():
            return []
        with self.path.open() as f:
            return [json.loads(line) for line in f if line.strip()]

    def check(self, estimated_credits, purpose=""):
        """Refuse a call or a whole batch that would exceed the limit."""
        if self.total + estimated_credits > self.budget_limit:
            raise BudgetExceeded(
                f"'{purpose}' needs about {estimated_credits} credits, but "
                f"{self.total} of {self.budget_limit} are already used."
            )

    def record(self, *, purpose, kind, text="", settings=None, session_id=None,
               request_id=None, chars=0, seconds=0.0, credits=0, ok=True,
               error=None, live=True, extra=None):
        """Append one call. `kind` is 'tts_rest', 'tts_stream', 'stt' or 'credits'."""
        if live:
            self.total += credits
        entry = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "purpose": purpose,
            "kind": kind,
            "text": text,
            "settings": settings or {},
            "session_id": session_id,
            "request_id": request_id,
            "chars": chars,
            "seconds": round(seconds, 3),
            "credits": credits,
            "running_total": self.total,
            "ok": ok,
            "error": error,
            "live": live,
            "extra": extra or {},
        }
        with self.path.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def summary(self):
        """Estimated live credits per purpose, for the notebook's credit cell."""
        by_purpose = {}
        for entry in self.entries():
            if entry.get("live"):
                by_purpose[entry["purpose"]] = (
                    by_purpose.get(entry["purpose"], 0) + entry.get("credits", 0)
                )
        return {"total": self.total, "limit": self.budget_limit, "by_purpose": by_purpose}
