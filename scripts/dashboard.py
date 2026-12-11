"""Team dashboard: one pinned issue (label `dashboard`) that shows what changed and who did it.

Run by .github/workflows/dashboard.yml on every push to main, every PR or issue change, and every 15 minutes.
It reads the repo with the `gh` CLI (GH_TOKEN from the workflow) and rewrites the issue body. The issue stays inside
the repo, so only the team sees it (a Pages site would be public).

Local dry run (prints the body, changes nothing): python scripts/dashboard.py --print
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from datetime import UTC, datetime

LABEL = "dashboard"
TITLE = "📊 Team dashboard: what changed and who did it"


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def gh_json(*args: str):
    return json.loads(gh(*args) or "null")


def collect(repo: str) -> dict:
    """Everything the dashboard shows, read-only."""
    pr_fields = "number,title,author,mergedAt,isDraft,createdAt,url"
    return {
        "merged": gh_json("pr", "list", "-R", repo, "--state", "merged", "--limit", "15", "--json", pr_fields),
        "open_prs": gh_json("pr", "list", "-R", repo, "--state", "open", "--limit", "30", "--json", pr_fields),
        "issues": gh_json(
            "issue", "list", "-R", repo, "--state", "open", "--limit", "50", "--json", "number,title,assignees,labels"
        ),
        "commits": gh_json("api", f"repos/{repo}/commits?per_page=100"),
    }


def _login(user: dict | None) -> str:
    return (user or {}).get("login") or "unknown"


def _day(ts: str | None) -> str:
    return (ts or "")[:16].replace("T", " ")


def render(data: dict, now: datetime | None = None) -> str:
    """The issue body as Markdown. Pure: same data, same text."""
    now = now or datetime.now(UTC)
    lines = [
        f"_Updated automatically {now:%Y-%m-%d %H:%M} UTC by `.github/workflows/dashboard.yml`. Do not edit by hand._",
        "",
        "## Recently merged",
        "| PR | What | Who | Merged (UTC) |",
        "|---|---|---|---|",
    ]
    for pr in data["merged"]:
        lines.append(f"| #{pr['number']} | {pr['title']} | @{_login(pr.get('author'))} | {_day(pr.get('mergedAt'))} |")
    if not data["merged"]:
        lines.append("| | nothing yet | | |")

    lines += ["", "## Open pull requests", "| PR | What | Who | State |", "|---|---|---|---|"]
    for pr in data["open_prs"]:
        state = "draft" if pr.get("isDraft") else "ready for review"
        lines.append(f"| #{pr['number']} | {pr['title']} | @{_login(pr.get('author'))} | {state} |")
    if not data["open_prs"]:
        lines.append("| | none | | |")

    issues = [i for i in data["issues"] if LABEL not in {lb["name"] for lb in i.get("labels", [])}]
    lines += ["", "## Open tasks", "| Issue | Task | Owner |", "|---|---|---|"]
    for i in issues:
        owners = ", ".join(f"@{a['login']}" for a in i.get("assignees", [])) or "**nobody yet**"
        lines.append(f"| #{i['number']} | {i['title']} | {owners} |")
    if not issues:
        lines.append("| | none | |")

    commits = Counter(_login(c.get("author")) for c in data["commits"])
    merged = Counter(_login(pr.get("author")) for pr in data["merged"])
    people = sorted(set(commits) | set(merged), key=lambda p: (-commits[p], p))
    lines += [
        "",
        "## Contributors",
        "| Who | Commits on main (last 100) | PRs merged (last 15) |",
        "|---|---|---|",
    ]
    for p in people:
        lines.append(f"| @{p} | {commits[p]} | {merged[p]} |")

    lines += ["", "## Latest commits on main", "| When (UTC) | Who | What |", "|---|---|---|"]
    for c in data["commits"][:10]:
        msg = (c.get("commit", {}).get("message") or "").splitlines()[0][:100]
        when = _day(c.get("commit", {}).get("author", {}).get("date"))
        lines.append(f"| {when} | @{_login(c.get('author'))} | {msg} |")
    return "\n".join(lines) + "\n"


def publish(repo: str, body: str) -> None:
    """Rewrite the dashboard issue, creating the label, the issue and the pin the first time."""
    found = gh_json("issue", "list", "-R", repo, "--label", LABEL, "--state", "open", "--json", "number")
    if found:
        gh("issue", "edit", str(found[0]["number"]), "-R", repo, "--body", body)
        return
    gh("label", "create", LABEL, "-R", repo, "--color", "FFD43B", "--description", "Auto-updated team dashboard", "-f")
    url = gh("issue", "create", "-R", repo, "--title", TITLE, "--label", LABEL, "--body", body).strip()
    subprocess.run(["gh", "issue", "pin", url], check=False, capture_output=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default="David-Dra/localhack-kit")
    ap.add_argument("--print", action="store_true", help="print the body, change nothing")
    args = ap.parse_args()
    body = render(collect(args.repo))
    if args.print:
        print(body)
    else:
        publish(args.repo, body)


if __name__ == "__main__":
    main()
