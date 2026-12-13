#!/usr/bin/env python3
"""Free-Tier Watchdog check runner.

Loads the machine status snapshot, evaluates risk rules, and prints a
plain-language daily brief. Alerts only on risk or change; never wakes,
creates, or deletes a machine on its own.

The summary layer can optionally call Nebius Token Factory (open models)
to turn the structured findings into the brief. Set TOKEN_FACTORY_API_KEY
to enable it; without a key the built-in template brief is used.
"""

import json
import os
import sys
from datetime import date
from pathlib import Path

SNAPSHOT = Path(__file__).resolve().parent.parent / "data" / "machines.json"
EXPIRY_WARN_DAYS = 7
LOW_BALANCE_CREDITS = 500


def load_snapshot(path=SNAPSHOT):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def evaluate(snapshot, today=None):
    """Return a list of findings: (level, machine_name, message)."""
    today = today or date.today()
    findings = []
    for m in snapshot["machines"]:
        name = m["name"]
        if m["status"] == "alert":
            findings.append(("alert", name, m["status_note"]))
        elif m["status"] == "watch":
            findings.append(("watch", name, m["status_note"]))

        bal = m.get("balance")
        if bal and bal["unit"] == "credits" and bal["amount"] < LOW_BALANCE_CREDITS:
            findings.append(
                ("alert", name, f"balance low: {bal['amount']} credits left")
            )

        for exp in m.get("expiries", []):
            if not exp.get("date"):
                continue
            days = (date.fromisoformat(exp["date"]) - today).days
            if days < 0:
                findings.append(
                    ("alert", name, f"{exp['label']} expired {-days} day(s) ago")
                )
            elif days <= EXPIRY_WARN_DAYS:
                findings.append(
                    ("watch", name, f"{exp['label']} expires in {days} day(s) ({exp['date']})")
                )
    return findings


def template_brief(findings):
    if not findings:
        return "All quiet. Nothing changed, nothing expiring soon."
    lines = ["Today's watchdog brief:"]
    for level, name, msg in findings:
        mark = "🔴" if level == "alert" else "🟡"
        lines.append(f"{mark} {name}: {msg}")
    return "\n".join(lines)


def token_factory_brief(findings):
    """Generate the brief with an open model via Nebius Token Factory.

    Requires TOKEN_FACTORY_API_KEY. Falls back to the template brief on
    any error so the watchdog never goes silent because of the summary layer.
    """
    api_key = os.environ.get("TOKEN_FACTORY_API_KEY")
    if not api_key:
        return template_brief(findings)
    try:
        import urllib.request

        payload = {
            "model": os.environ.get("TOKEN_FACTORY_MODEL", "meta-llama/Llama-3.3-70B-Instruct"),
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a watchdog assistant. Turn the findings into a short, "
                        "plain-language daily brief. Mention only what needs attention. "
                        "No markdown tables."
                    ),
                },
                {"role": "user", "content": json.dumps(findings)},
            ],
        }
        req = urllib.request.Request(
            "https://api.tokenfactory.nebius.com/v1/chat/completions",
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
        return data["choices"][0]["message"]["content"].strip()
    except Exception as exc:  # never let the summary layer silence the watchdog
        print(f"(Token Factory brief failed, using template: {exc})", file=sys.stderr)
        return template_brief(findings)


def main():
    snapshot = load_snapshot()
    findings = evaluate(snapshot)
    print(token_factory_brief(findings))
    # Exit non-zero when something needs attention, so schedulers can alert.
    return 1 if any(level == "alert" for level, _, _ in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
