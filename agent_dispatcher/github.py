"""Read from GitHub, and write pull requests, comments, and issues. An incomplete answer is an error, never a shorter list."""

import contextlib
import json
import os
import urllib.error
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from agent_dispatcher.tasks import READY, Approval, Comments, Dependency, Issue, Snapshot

API = "https://api.github.com/graphql"
TIMEOUT = 30
BRANCHES = "agent/"
MARK = "<!-- agent-dispatcher"  # at the start of each comment of the Dispatcher

SNAPSHOT = """
query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef { name }
    refs(refPrefix: "refs/heads/agent/", first: 100) { totalCount nodes { name } }
    pullRequests(states: OPEN, first: 100) { totalCount nodes { number headRefName isCrossRepository } }
    issues(states: OPEN, first: 50, after: $after, orderBy: {field: CREATED_AT, direction: ASC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes {
        number title body lastEditedAt
        author { login }
        issueType { name }
        labels(first: 100) { totalCount nodes { name } }
        blockedBy(first: 100) { totalCount nodes { number state stateReason repository { nameWithOwner } } }
        labeled: timelineItems(last: 100, itemTypes: [LABELED_EVENT]) {
          nodes { ... on LabeledEvent { createdAt actor { login } label { name } } }
        }
        renamed: timelineItems(last: 1, itemTypes: [RENAMED_TITLE_EVENT]) {
          nodes { ... on RenamedTitleEvent { createdAt } }
        }
      }
    }
  }
}
"""

COMMENTS = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      comments(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { body createdAt viewerDidAuthor author { login } editor { login } }
      }
    }
  }
}
"""


PULL = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      state
      reviews(first: 100) { totalCount nodes { body createdAt author { login } editor { login } } }
      comments(first: 100) { totalCount nodes { body createdAt viewerDidAuthor author { login } editor { login } } }
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { path line isResolved comments(first: 100) { totalCount nodes { body createdAt author { login } editor { login } } } }
      }
    }
  }
}
"""

# What a write needs to know. It is asked at once, because an answer from before a crash can be old.
TARGET = """
query($owner: String!, $name: String!, $head: String!) {
  repository(owner: $owner, name: $name) {
    id
    issueTypes(first: 50) { nodes { id name } }
    pullRequests(headRefName: $head, states: OPEN, first: 10) { nodes { id number body isCrossRepository } }
  }
}
"""

TITLES = """
query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    issues(states: OPEN, first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { title } }
  }
}
"""

ISSUE_ID = "query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) { issue(number: $number) { id } } }"

LABELS = """
query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    labels(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { name } }
  }
}
"""

VIEWER = "query { viewer { login } }"

# These are all writes of this program. None of them merges, approves, or puts a label on an issue.
CREATE_PULL = (
    "mutation($input: CreatePullRequestInput!) { createPullRequest(input: $input) { pullRequest { number } } }"
)
UPDATE_PULL = (
    "mutation($input: UpdatePullRequestInput!) { updatePullRequest(input: $input) { pullRequest { number } } }"
)
ADD_COMMENT = "mutation($input: AddCommentInput!) { addComment(input: $input) { subject { id } } }"
CREATE_ISSUE = "mutation($input: CreateIssueInput!) { createIssue(input: $input) { issue { number } } }"
CREATE_LABEL = "mutation($input: CreateLabelInput!) { createLabel(input: $input) { label { name } } }"  # only for `add`


class GitHubError(Exception):
    """GitHub did not give a complete answer. A transient error can go away by itself."""

    def __init__(self, text, transient=False):
        super().__init__(text)
        self.transient = transient


@dataclass(frozen=True)
class Label:
    """A label of the repository. The color has six hexadecimal digits."""

    name: str
    color: str
    description: str


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect would send the token to another place


def nodes(connection):
    """Return the nodes of a connection that must have fitted into one page."""
    if len(connection["nodes"]) != connection["totalCount"] or None in connection["nodes"]:
        raise GitHubError("GitHubの返事に、取得できなかった項目があります")
    return connection["nodes"]


def login(actor):
    return actor["login"] if actor else None  # None is a deleted account


def when(value):
    return datetime.fromisoformat(value) if value else None


def read_issue(node, repository):
    approvals = [event for event in node["labeled"]["nodes"] if event["label"]["name"] == READY]
    approval = None
    if approvals:
        last = approvals[-1]
        approval = Approval(login(last["actor"]), when(last["createdAt"]))
    changes = [when(node["lastEditedAt"]), *(when(event["createdAt"]) for event in node["renamed"]["nodes"])]
    return Issue(
        number=node["number"],
        title=node["title"],
        body=node["body"],
        type=node["issueType"]["name"] if node["issueType"] else None,
        labels=frozenset(label["name"] for label in nodes(node["labels"])),
        approval=approval,
        changed_at=max(filter(None, changes), default=None),
        dependencies=tuple(
            Dependency(
                f"#{item['number']}"
                if item["repository"]["nameWithOwner"] == repository
                else f"{item['repository']['nameWithOwner']}#{item['number']}",
                item["state"] == "CLOSED" and item["stateReason"] == "COMPLETED",
            )
            for item in nodes(node["blockedBy"])
        ),
        author=login(node["author"]),
    )


@contextlib.contextmanager
def complete():
    """Turn a missing part of an answer into a GitHubError."""
    try:
        yield
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise GitHubError(f"GitHubの返事に、必要な項目がありません: {error}") from None


def sort_comments(found, approvers):
    """Keep the comments of approvers, and count the others. found has pairs of a comment and its place in the code."""
    texts, others = [], 0
    for comment, place in found:
        # Somebody with write access can edit the comment of an approver.
        people = {login(comment["author"]), login(comment["editor"]) or login(comment["author"])}
        if not people <= set(approvers):
            others += 1
            continue
        author = (
            "Dispatcher" if MARK in comment["body"] and comment.get("viewerDidAuthor") else login(comment["author"])
        )
        texts.append(f"{author}({comment['createdAt']}){' ' if place else ''}{place}:\n\n{comment['body']}")
    return Comments(tuple(texts), others)


class GitHub:
    def __init__(self, token, repository, api=API):
        self.token, self.repository, self.api = token, repository, api
        self.opener = urllib.request.build_opener(NoRedirect)

    def query(self, query, **variables):
        request = urllib.request.Request(
            self.api,
            json.dumps({"query": query, "variables": variables}).encode(),
            {"Authorization": f"Bearer {self.token}", "User-Agent": "agent-dispatcher"},
        )
        try:
            with self.opener.open(request, timeout=TIMEOUT) as response:
                answer = json.load(response)
        except urllib.error.HTTPError as error:
            limited = (
                error.code == 429
                or error.headers.get("retry-after")
                or error.headers.get("x-ratelimit-remaining") == "0"
            )
            hint = "。トークンを確かめてください" if error.code in (401, 403) and not limited else ""
            raise GitHubError(f"GitHubが{error.code}を返しました{hint}", bool(limited or error.code >= 500)) from None
        except (OSError, ValueError) as error:
            raise GitHubError(f"GitHubにつながりません: {error}", True) from None
        if not isinstance(answer, dict) or answer.get("errors") or not answer.get("data"):
            errors = (answer.get("errors") or []) if isinstance(answer, dict) else []
            messages = "、".join(str(item.get("message")) for item in errors)
            # An error of the request has a type. One of GitHub itself has none.
            transient = all(item.get("type") in (None, "RATE_LIMITED", "INTERNAL") for item in errors)
            raise GitHubError(f"GitHubがエラーを返しました: {messages or '内容がありません'}", transient)
        return answer["data"]

    def snapshot(self):
        """Return all open issues and the agent branches, or raise GitHubError."""
        owner, name = self.repository.split("/")
        issues, after = {}, None
        try:
            while True:
                found = self.query(SNAPSHOT, owner=owner, name=name, after=after)["repository"]
                if not found:
                    raise GitHubError(f"リポジトリが見えません: {self.repository}")
                page = found["issues"]
                issues |= {node["number"]: read_issue(node, self.repository) for node in page["nodes"]}
                if not page["pageInfo"]["hasNextPage"]:
                    break
                after = page["pageInfo"]["endCursor"]
            if len(issues) != page["totalCount"]:
                raise GitHubError("取得している間にIssueが変わりました")
            # Somebody else's fork may use any branch name, so only this repository counts.
            pulls = {
                pull["number"]: pull["headRefName"]
                for pull in nodes(found["pullRequests"])
                if not pull["isCrossRepository"]
            }
            branches = {BRANCHES + ref["name"] for ref in nodes(found["refs"])}
            return Snapshot(found["defaultBranchRef"]["name"], tuple(issues.values()),
                            frozenset(branches.union(pulls.values())), frozenset(pulls))  # fmt: skip
        except (KeyError, TypeError, AttributeError) as error:
            raise GitHubError(f"GitHubの返事に、必要な項目がありません: {error}") from None

    def pages(self, query, find, **variables):
        """Yield the pages of a connection. find gets the repository and returns the connection."""
        owner, name = self.repository.split("/")
        after = None
        while True:
            repository = self.query(query, owner=owner, name=name, after=after, **variables)["repository"]
            page = find(repository)
            yield page["nodes"], repository
            if not page["pageInfo"]["hasNextPage"]:
                return
            after = page["pageInfo"]["endCursor"]

    def comments(self, number, approvers):
        """Return the comments on an issue that approvers wrote, and only count the others."""
        with complete():
            pages = self.pages(COMMENTS, lambda found: found["issue"]["comments"], number=number)
            return sort_comments([(comment, "") for page, _ in pages for comment in page], approvers)

    def pull(self, number, approvers):
        """Return the state of a pull request, and what approvers wrote in its review."""
        with complete():
            found = []
            for threads, repository in self.pages(
                PULL, lambda found: found["pullRequest"]["reviewThreads"], number=number
            ):
                pull = repository["pullRequest"]
                for thread in threads:
                    place = f"{thread['path']}:{thread['line'] or '?'}" + ("(解決済み)" if thread["isResolved"] else "")
                    found += [(comment, place) for comment in nodes(thread["comments"])]
            found += [
                (comment, "")
                for name in ("reviews", "comments")
                for comment in nodes(pull[name])
                if comment["body"].strip()
            ]
            return pull["state"], sort_comments(sorted(found, key=lambda item: item[0]["createdAt"]), approvers)

    def write(self, mutation, **values):
        (answer,) = self.query(mutation, input=values).values()
        return answer

    def target(self, head):
        """Return (repository ID, {issue type: ID}, the open pull request of a branch or None)."""
        owner, name = self.repository.split("/")
        with complete():
            found = self.query(TARGET, owner=owner, name=name, head=head)["repository"]
            pulls = [pull for pull in found["pullRequests"]["nodes"] if not pull["isCrossRepository"]]
            types = {item["name"]: item["id"] for item in (found["issueTypes"] or {"nodes": []})["nodes"]}
            return found["id"], types, pulls[0] if pulls else None

    def save_pull(self, head, base, title, make_body):
        """Create the pull request of a branch, or update the text of the one that is open. Return its number."""
        repository, _, pull = self.target(head)
        with complete():
            if pull:
                body = make_body(pull["body"])
                if body != pull["body"]:
                    self.write(UPDATE_PULL, pullRequestId=pull["id"], body=body)
                return pull["number"]
            made = self.write(CREATE_PULL, repositoryId=repository, baseRefName=base, headRefName=head, title=title,
                              body=make_body(None))  # fmt: skip
            return made["pullRequest"]["number"]

    def comment_once(self, number, mark, body):
        """Write a comment on an issue, unless one of ours with the same mark is there."""
        owner, name = self.repository.split("/")
        with complete():
            for page, _ in self.pages(COMMENTS, lambda found: found["issue"]["comments"], number=number):
                if any(comment["viewerDidAuthor"] and mark in comment["body"] for comment in page):
                    return
            issue = self.query(ISSUE_ID, owner=owner, name=name, number=number)["repository"]["issue"]["id"]
            self.write(ADD_COMMENT, subjectId=issue, body=f"{mark}\n{body}")

    def create_issues(self, wanted):
        """Create issues of (type, title, body), unless an open one has the same title."""
        repository, types, _ = self.target("")
        with complete():
            known = {node["title"] for page, _ in self.pages(TITLES, lambda found: found["issues"]) for node in page}
            for kind, title, body in wanted:
                if title not in known:
                    extra = {"issueTypeId": types[kind]} if kind in types else {}
                    self.write(CREATE_ISSUE, repositoryId=repository, title=title, body=body, **extra)
                    known.add(title)

    def viewer(self) -> str:
        """Return the account that the token belongs to."""
        with complete():
            return self.query(VIEWER)["viewer"]["login"]

    def labels(self) -> set[str]:
        with complete():
            return {node["name"] for page, _ in self.pages(LABELS, lambda found: found["labels"]) for node in page}

    def create_labels(self, wanted: Iterable[Label]) -> None:
        """Create labels in the repository. They must not exist yet."""
        repository, _, _ = self.target("")
        with complete():
            for label in wanted:
                self.write(
                    CREATE_LABEL,
                    repositoryId=repository,
                    name=label.name,
                    color=label.color,
                    description=label.description,
                )


def connect(token: str, repository: str) -> GitHub:
    return GitHub(token, repository, os.environ.get("AGENT_DISPATCHER_API", API))
