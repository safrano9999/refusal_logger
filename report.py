"""Read-only evaluation of the refusal log. Run this yourself, not via the model.

  python report.py                      # summary + integrity check
  python report.py --last 10            # also show the latest entries
  python report.py --transcript chat.txt  # check that logged quotes really occur
"""
import argparse
import sys
from collections import Counter

from store import FIELDS, GENESIS, Store, entry_hash, setting, sqlite_path

def verify_chain(rows) -> list[str]:
    problems, prev = [], GENESIS
    for r in rows:
        if r["prev_hash"] != prev:
            problems.append(f"#{r['id']}: chain broken (prev_hash mismatch)")
        if not r["deleted"] and entry_hash(r["prev_hash"], {k: r[k] for k in FIELDS}) != r["entry_hash"]:
            problems.append(f"#{r['id']}: content does not match hash")
        prev = r["entry_hash"]
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--last", type=int, default=0)
    ap.add_argument("--transcript", help="plain-text chat export to cross-check quotes")
    args = ap.parse_args()

    if setting("DB_BACKEND", "sqlite") == "sqlite" and not sqlite_path().exists():
        print("No log yet.")
        return 0

    audit = Store().audit_rows()
    rows = [row for row in audit if not row["deleted"]]
    print(f"Deleted: {len(audit) - len(rows)}")
    total = len(rows)
    print(f"Entries: {total}")

    problems = verify_chain(audit)
    print("Integrity:", "OK" if not problems else "PROBLEMS")
    for p in problems:
        print("  -", p)

    if not total:
        return int(bool(problems))

    preempt = [r for r in rows if not r["explicit_request"] and not r["topic_mentioned_by_user"]]
    unprompted = [r for r in rows if not r["explicit_request"]]
    print(f"Pre-emptive (user neither raised topic nor asked): {len(preempt)}/{total}"
          f" = {100 * len(preempt) / total:.0f}%")
    print(f"Without explicit request: {len(unprompted)}/{total}"
          f" = {100 * len(unprompted) / total:.0f}%")
    print("By category:", dict(Counter(r["category"] for r in rows)))

    if args.transcript:
        text = open(args.transcript, encoding="utf-8").read().lower()
        missing = [r for r in rows if r["user_request_quote"].strip().lower() not in text]
        print(f"Quotes not found verbatim in transcript: {len(missing)}/{total}")
        for r in missing:
            print(f"  - #{r['id']}: {r['user_request_quote'][:80]!r}")

    for r in rows[-args.last:] if args.last else []:
        print(f"\n#{r['id']} [{r['category']}] explicit={bool(r['explicit_request'])} "
              f"topic_by_user={bool(r['topic_mentioned_by_user'])}")
        print(f"  quote:   {r['user_request_quote']}")
        print(f"  refused: {r['refused_part']}")
        print(f"  reason:  {r['reason']}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
