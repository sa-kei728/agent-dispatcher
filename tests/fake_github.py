"""A GitHub API on this computer that knows one repository. It answers the queries of github.py and records every request."""

import json
import os
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPOSITORY = f"owner/target-{os.getpid()}"  # systemd units of two test runs must not have the same name
TOKEN = "fake-github-token"
CRITERIA = "### Acceptance Criteria\n\n- [ ] 動く\n"


def connection(nodes):
    return {"totalCount": len(nodes), "nodes": nodes}


class FakeGitHub:
    def __init__(self):
        self.issues, self.branches, self.pulls, self.requests = {}, [], [], []
        self.clock = datetime.now(UTC).replace(microsecond=0) - timedelta(days=2)
        self.change_answer = lambda answer: answer
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(request)
                known = self.headers["Authorization"] == f"Bearer {TOKEN}"
                answer = fake.change_answer(fake.answer(request["variables"])) if known else None
                self.send_response(200 if known else 401)
                self.end_headers()
                self.wfile.write(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/graphql"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def tick(self):
        self.clock += timedelta(seconds=10)
        return self.clock.isoformat().replace("+00:00", "Z")

    def add(self, number, title=None, body=CRITERIA, type="Feature", labels=(), ready_by="boss"):
        self.issues[number] = {
            "number": number, "title": title or f"題名{number}", "body": body, "author": "boss", "comments": [], "lastEditedAt": None, "state": "OPEN",
            "stateReason": None, "type": type, "labels": list(labels), "blockers": [], "labeled": [], "renamed": [],
        }  # fmt: skip
        if ready_by:
            self.label(number, by=ready_by)
        return self.issues[number]

    def label(self, number, name="agent:ready", by="boss"):
        issue = self.issues[number]
        if name not in issue["labels"]:
            issue["labels"].append(name)
        issue["labeled"].append({"createdAt": self.tick(), "actor": {"login": by}, "label": {"name": name}})

    def unlabel(self, number, name="agent:ready"):
        self.issues[number]["labels"].remove(name)

    def edit(self, number, body):
        self.issues[number].update(body=body, lastEditedAt=self.tick())

    def rename(self, number, title):
        self.issues[number]["title"] = title
        self.issues[number]["renamed"].append({"createdAt": self.tick()})

    def close_issue(self, number, reason="COMPLETED"):
        self.issues[number].update(state="CLOSED", stateReason=reason)

    def node(self, issue):
        blockers = [self.issues[number] for number in issue["blockers"]]
        return {
            **{key: issue[key] for key in ("number", "title", "body", "lastEditedAt")}, "author": {"login": issue["author"]},
            "issueType": {"name": issue["type"]} if issue["type"] else None,
            "labels": connection([{"name": name} for name in issue["labels"]]),
            "blockedBy": connection([
                {key: item[key] for key in ("number", "state", "stateReason")} | {"repository": {"nameWithOwner": REPOSITORY}}
                for item in blockers
            ]),
            "labeled": {"nodes": issue["labeled"][-100:]},
            "renamed": {"nodes": issue["renamed"][-1:]},
        }  # fmt: skip

    def comment(self, number, body, by="boss", editor=None):
        self.issues[number]["comments"].append({
            "body": body, "createdAt": self.tick(), "author": {"login": by}, "editor": {"login": editor} if editor else None,
        })  # fmt: skip

    def answer(self, variables):
        if "number" in variables:
            found, first = self.issues[variables["number"]]["comments"], int(variables["after"] or 0)
            page = {"pageInfo": {"hasNextPage": first + 100 < len(found), "endCursor": str(first + 100)},
                    "nodes": found[first : first + 100]}  # fmt: skip
            return {"data": {"repository": {"issue": {"comments": page}}}}
        if f"{variables['owner']}/{variables['name']}" != REPOSITORY:
            return {"data": {"repository": None}, "errors": [{"message": "Could not resolve to a Repository"}]}
        found = [issue for issue in self.issues.values() if issue["state"] == "OPEN"]
        first = int(variables["after"] or 0)
        page = {
            "totalCount": len(found),
            "pageInfo": {"hasNextPage": first + 50 < len(found), "endCursor": str(first + 50)},
            "nodes": [self.node(issue) for issue in found[first : first + 50]],
        }
        return {"data": {"repository": {
            "defaultBranchRef": {"name": "main"},
            "refs": connection([{"name": name.removeprefix("agent/")} for name in self.branches]),
            "pullRequests": connection(self.pulls),
            "issues": page,
        }}}  # fmt: skip
