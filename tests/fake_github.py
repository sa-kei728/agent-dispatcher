"""A GitHub API on this computer that knows one repository. It answers the queries of github.py, does its writes, and records
every request. The branches are those of a git repository on this computer, when origin names one."""

import json
import os
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPOSITORY = f"owner/target-{os.getpid()}"  # systemd units of two test runs must not have the same name
TOKEN = "fake-github-token"
VIEWER = "boss"  # the token belongs to the developer
CRITERIA = "### Acceptance Criteria\n\n- [ ] 動く\n"


def connection(nodes):
    return {"totalCount": len(nodes), "nodes": nodes}


class FakeGitHub:
    def __init__(self, repository=REPOSITORY):
        self.repository = repository
        # A thread that starts git while a test changes os.environ gets "Bad address", so give it a copy.
        self.environment = dict(os.environ)
        self.issues, self.branches, self.pulls, self.requests, self.origin = {}, [], [], [], None
        self.clock = datetime.now(UTC).replace(microsecond=0) - timedelta(days=2)
        self.labels = ["bug"]  # of the repository
        self.may_create_labels = True
        self.change_answer = lambda answer: answer
        self.status = None  # an HTTP status that every request gets
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(request)
                known = self.headers["Authorization"] == f"Bearer {TOKEN}"
                if fake.status:
                    self.send_response(fake.status)
                    self.end_headers()
                    return
                answer = fake.change_answer(fake.answer(request["query"], request["variables"])) if known else None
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
                {key: item[key] for key in ("number", "state", "stateReason")} | {"repository": {"nameWithOwner": self.repository}}
                for item in blockers
            ]),
            "labeled": {"nodes": issue["labeled"][-100:]},
            "renamed": {"nodes": issue["renamed"][-1:]},
        }  # fmt: skip

    def comment(self, number, body, by="boss", editor=None):
        self.issues[number]["comments"].append(self.text(body, by, editor))

    def text(self, body, by="boss", editor=None):
        return {"body": body, "createdAt": self.tick(), "author": {"login": by}, "viewerDidAuthor": by == VIEWER,
                "editor": {"login": editor} if editor else None}  # fmt: skip

    def add_pull(self, head, state="OPEN", fork=False, body="", title="", base="main"):
        pull = {"number": 100 + len(self.pulls), "head": head, "state": state, "fork": fork, "title": title, "body": body,
                "base": base, "reviews": [], "comments": [], "threads": []}  # fmt: skip
        self.pulls.append(pull)
        return pull

    def pull_node(self, pull):
        return {"id": f"pull-{pull['number']}", "number": pull["number"], "body": pull["body"], "state": pull["state"],
                "headRefName": pull["head"], "isCrossRepository": pull["fork"]}  # fmt: skip

    def agent_branches(self):
        if not self.origin:
            return self.branches
        command = ["git", "-C", self.origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/agent"]
        done = subprocess.run(command, check=True, capture_output=True, text=True, env=self.environment)
        return done.stdout.split()

    @staticmethod
    def page(found, variables, size, make=lambda item: item):
        first = int(variables.get("after") or 0)
        return {
            "totalCount": len(found),
            "pageInfo": {"hasNextPage": first + size < len(found), "endCursor": str(first + size)},
            "nodes": [make(item) for item in found[first : first + size]],
        }

    def answer(self, query, variables):
        if query.lstrip().startswith("mutation"):
            return self.write(query, variables["input"])
        if "viewer {" in query:
            return {"data": {"viewer": {"login": VIEWER}}}
        if f"{variables['owner']}/{variables['name']}" != self.repository:
            return {
                "data": {"repository": None},
                "errors": [{"type": "NOT_FOUND", "message": "Could not resolve to a Repository"}],
            }
        opened = [issue for issue in self.issues.values() if issue["state"] == "OPEN"]
        if "pullRequest(number" in query:
            pull = next(pull for pull in self.pulls if pull["number"] == variables["number"])
            threads = [thread | {"comments": connection(thread["comments"])} for thread in pull["threads"]]
            found = {"pullRequest": {"state": pull["state"], "reviewThreads": self.page(threads, variables, 100),
                                     "reviews": connection(pull["reviews"]), "comments": connection(pull["comments"])}}  # fmt: skip
        elif "headRefName: $head" in query:
            pulls = [
                self.pull_node(pull)
                for pull in self.pulls
                if pull["head"] == variables["head"] and pull["state"] == "OPEN"
            ]
            found = {"id": "repository", "pullRequests": connection(pulls),
                     "issueTypes": {"nodes": [{"id": f"type-{name}", "name": name} for name in ("Bug", "Feature", "Task")]}}  # fmt: skip
        elif "comments(" in query:
            found = {"issue": {"comments": self.page(self.issues[variables["number"]]["comments"], variables, 100)}}
        elif "issue(number" in query:
            found = {"issue": {"id": f"issue-{variables['number']}"}}
        elif "labels(first: 100, after" in query:
            found = {"labels": self.page([{"name": name} for name in self.labels], variables, 100)}
        elif "nodes { title }" in query:
            found = {"issues": self.page([{"title": issue["title"]} for issue in opened], variables, 100)}
        else:
            found = {
                "defaultBranchRef": {"name": "main"},
                "refs": connection([{"name": name.removeprefix("agent/")} for name in self.agent_branches()]),
                "pullRequests": connection([self.pull_node(pull) for pull in self.pulls if pull["state"] == "OPEN"]),
                "issues": self.page(opened, variables, 50, self.node),
            }
        return {"data": {"repository": found}}

    def write(self, query, values):
        if "createPullRequest(" in query:
            if values["headRefName"] not in self.agent_branches():
                return {"data": None, "errors": [{"type": "UNPROCESSABLE", "message": "Head ref must be a branch"}]}
            if any(pull["head"] == values["headRefName"] and pull["state"] == "OPEN" for pull in self.pulls):
                return {"data": None, "errors": [{"type": "UNPROCESSABLE", "message": "A pull request already exists"}]}
            pull = self.add_pull(
                values["headRefName"], body=values["body"], title=values["title"], base=values["baseRefName"]
            )
            return {"data": {"createPullRequest": {"pullRequest": {"number": pull["number"]}}}}
        if "updatePullRequest(" in query:
            pull = next(pull for pull in self.pulls if f"pull-{pull['number']}" == values["pullRequestId"])
            pull["body"] = values["body"]
            return {"data": {"updatePullRequest": {"pullRequest": {"number": pull["number"]}}}}
        if "addComment(" in query:
            self.comment(int(values["subjectId"].removeprefix("issue-")), values["body"], by=VIEWER)
            return {"data": {"addComment": {"subject": {"id": values["subjectId"]}}}}
        if "createLabel(" in query:
            if not self.may_create_labels:
                return {
                    "data": None,
                    "errors": [{"type": "FORBIDDEN", "message": "Resource not accessible by personal access token"}],
                }
            assert values["name"] not in self.labels and len(values["color"]) == 6, values
            self.labels.append(values["name"])
            return {"data": {"createLabel": {"label": {"name": values["name"]}}}}
        if "createIssue(" in query:
            number = max(self.issues, default=0) + 1
            kind = values.get("issueTypeId", "").removeprefix("type-") or None
            self.add(number, title=values["title"], body=values["body"], type=kind, ready_by=None)
            return {"data": {"createIssue": {"issue": {"number": number}}}}
        raise AssertionError(f"unknown write: {query}")
