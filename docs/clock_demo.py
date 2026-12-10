"""Smallest offline clock demo for the SOP escalation ladder.

Pure standard library; it mirrors the decision order of
app/services/scanner.py for one fictional todo with due 2026-12-14 18:00
(UTC+8): remind at 14:00, overdue at 18:00, escalate at the next workday 18:00.
"""

from datetime import datetime, timedelta, timezone

TZ = timezone(timedelta(hours=8))
at = lambda day, hour: datetime(2026, 12, day, hour, tzinfo=TZ)

DUE, REMIND, NEXT_WORKDAY = at(14, 18), at(14, 14), at(15, 18)
item = {"status": "in_progress", "mode": "escalate"}
sent = set()


def scan(now):
    out = []
    if item["status"] != "in_progress":
        return out
    if REMIND <= now < DUE and "remind" not in sent:
        sent.add("remind")
        out.append("remind_before_due")
    if now >= DUE:
        if "overdue" not in sent:
            sent.add("overdue")
            out.append("overdue")
        if now >= NEXT_WORKDAY and "escalate" not in sent:
            sent.add("escalate")
            out.append("remind_repeat" if item["mode"] == "remind_only" else "escalate_manager")
    return out


for label, now in [
    ("13:00", at(14, 13)),
    ("14:00", at(14, 14)),
    ("18:00", at(14, 18)),
    ("next 18:00", NEXT_WORKDAY),
]:
    print(label, "->", scan(now))