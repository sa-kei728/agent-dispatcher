"""Read issues from GitHub. An incomplete answer is an error, never a shorter list."""

import json
import urllib.error
import urllib.request
from datetime import datetime

from agent_dispatcher.tasks import READY, Approval, Comments, Dependency, Issue, Snapshot

API = "https://api.github.com/graphql"
TIMEOUT = 30
BRANCHES = "agent/"

SNAPSHOT = """
query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef { name }
    refs(refPrefix: "refs/heads/agent/", first: 100) { totalCount nodes { name } }
    pullRequests(states: OPEN, first: 100) { totalCount nodes { headRefName isCrossRepository } }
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
        nodes { body createdAt author { login } editor { login } }
      }
    }
  }
}
"""


class GitHubError(Exception):
    """GitHub did not give a complete answer."""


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
            hint = "。トークンを確かめてください" if error.code in (401, 403) else ""
            raise GitHubError(f"GitHubが{error.code}を返しました{hint}") from None
        except (OSError, ValueError) as error:
            raise GitHubError(f"GitHubから取得できません: {error}") from None
        if not isinstance(answer, dict) or answer.get("errors") or not answer.get("data"):
            messages = [str(item.get("message")) for item in answer.get("errors", [])] if isinstance(answer, dict) else []
            raise GitHubError(f"GitHubがエラーを返しました: {'、'.join(messages) or '内容がありません'}")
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
            pulls = {pull["headRefName"] for pull in nodes(found["pullRequests"]) if not pull["isCrossRepository"]}
            branches = {BRANCHES + ref["name"] for ref in nodes(found["refs"])}
            return Snapshot(found["defaultBranchRef"]["name"], tuple(issues.values()), frozenset(branches | pulls))
        except (KeyError, TypeError, AttributeError) as error:
            raise GitHubError(f"GitHubの返事に、必要な項目がありません: {error}") from None

    def comments(self, number, approvers):
        """Return the comments that approvers wrote, and only count the others."""
        owner, name = self.repository.split("/")
        texts, others, after = [], 0, None
        try:
            while True:
                page = self.query(COMMENTS, owner=owner, name=name, number=number, after=after)["repository"]["issue"]["comments"]
                for comment in page["nodes"]:
                    # Somebody with write access can edit the comment of an approver.
                    people = {login(comment["author"]), login(comment["editor"]) or login(comment["author"])}
                    if people <= set(approvers):
                        texts.append(f"{login(comment['author'])}({comment['createdAt']}):\n\n{comment['body']}")
                    else:
                        others += 1
                if not page["pageInfo"]["hasNextPage"]:
                    return Comments(tuple(texts), others)
                after = page["pageInfo"]["endCursor"]
        except (KeyError, TypeError) as error:
            raise GitHubError(f"GitHubの返事に、必要な項目がありません: {error}") from None
