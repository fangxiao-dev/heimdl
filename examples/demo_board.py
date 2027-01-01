#!/usr/bin/env python3
"""Fill a Heimdl board with a fictional space, "Checkout v2", through its HTTP API.

Start a board on an empty, throwaway database, then pass its address:

    python examples/demo_board.py --url http://127.0.0.1:PORT

There is deliberately no default address, so the script cannot write to a real
board by accident. Every name and pull request link in it is made up.

The board trusts session facts for five minutes and pull request facts for
thirty. Run the script again to refresh them; it does not ask the question twice.
Standard library only.
"""
import argparse
import json
import urllib.error
import urllib.parse
import urllib.request

BY = "demo"
SPACE = "Checkout v2"
PR = "https://github.com/example/shop/pull/"

# A task's state, its waits and the session facts below are what the board
# reasons from. It works out running, waiting and mismatched on its own.
TASKS = [
    {"key": "guest", "group": "Payments", "title": "Shoppers can pay without an account",
     "status": "Guest payment works on the test site.", "next": "Apply the guest checkout decision",
     "sessions": ["ctl-guest"]},
    {"key": "retry", "group": "Payments", "title": "A declined card can be retried without retyping",
     "status": "The card form keeps its fields after a decline.", "next": "Merge after the last review",
     "stage": "in review", "sessions": ["ctl-retry"], "prs": [PR + "128"]},
    {"key": "wallet", "group": "Payments", "title": "Wallet button on the payment step",
     "waits_for": ["retry"]},
    {"key": "coupon", "group": "Payments", "title": "Totals stay right after a coupon", "state": "done"},
    {"key": "address", "group": "After the cart", "title": "The address form fills in from the postcode",
     "status": "Lookup works; two tests still fail.", "next": "Fix the tests for long street names",
     "stage": "fixing tests", "sessions": ["ctl-address"], "prs": [PR + "131"]},
    {"key": "email", "group": "After the cart", "title": "The confirmation email shows the final total",
     "status": "New template is drafted.", "stage": "copy review", "sessions": ["ctl-email"]},
]

QUESTION = {
    "task": "guest",
    "question": "Keep guest checkout in the first release?",
    "background": "It is faster for first-time shoppers, but a refund then needs the order number and email.",
    "options": ["Keep guest checkout", "Require an account"],
    "suggestion": "Keep guest checkout",
}

# ctl-email has ended while its task is still open: the board marks that itself.
SESSIONS = {"ctl-guest": "running", "ctl-retry": "running", "ctl-address": "running", "ctl-email": "done"}

PULLS = [
    {"url": PR + "128", "state": "open", "ci": "passed", "review": "approved",
     "title": "Keep card fields after a decline"},
    {"url": PR + "131", "state": "open", "ci": "pending", "title": "Fill the address from the postcode"},
]


def call(base, path, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise SystemExit(f"{path}: {error.code} {error.read().decode('utf-8', 'replace')}")
    except urllib.error.URLError as error:
        raise SystemExit(f"{base}: {error.reason}")


def main():
    parser = argparse.ArgumentParser(description="Fill a throwaway Heimdl board with demo data.")
    parser.add_argument("--url", required=True, help="address of the board, for example http://127.0.0.1:PORT")
    base = parser.parse_args().url.rstrip("/")

    call(base, "/api/update", {
        "by": BY, "space": SPACE, "intro": "The new checkout of a made-up online shop.",
        "summary": "Card payments first, wallets next.", "tasks": TASKS})
    query = urllib.parse.urlencode({"space": SPACE, "task": QUESTION["task"]})
    asked = call(base, "/api/task?" + query)["decisions"]
    if not any(d["question"] == QUESTION["question"] for d in asked):
        call(base, "/api/ask", {"by": BY, "space": SPACE, **QUESTION})
    call(base, "/api/facts/sessions", {
        "by": BY, "sessions": [{"name": name, "state": state} for name, state in SESSIONS.items()]})
    call(base, "/api/facts/prs", {"by": BY, "prs": PULLS})
    print(f"Filled the space {SPACE!r} at {base}")


if __name__ == "__main__":
    main()
