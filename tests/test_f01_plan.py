"""F01: which tasks start, seen from the command line."""

import json
import unittest

from fake_github import CRITERIA
from helpers import CONFIG, CommandTest


class PlanTest(CommandTest):
    config = CONFIG + "[limits]\nworkers = 16\nstarts_per_day = 100\nwaiting_for_review = 100\n"

    def test_f01_1_more_than_one_page(self):
        for number in range(1, 102):
            self.github.add(number, type="Task", body="### 完了の条件\n\nできる")
        self.github.add(200)
        self.github.close_issue(200)
        code, out, _ = self.command("plan", "--json")
        answer = json.loads(out)
        found = [issue["number"] for issue in answer["start"] + answer["waiting"]]
        self.assertEqual((code, found), (0, list(range(1, 102))))

    def test_f01_2_only_with_the_label_from_an_approver(self):
        self.github.add(1, ready_by=None)
        self.github.add(2, ready_by="stranger")
        self.github.add(3)
        self.github.add(4)
        self.github.unlabel(4)
        self.github.label(4, by="stranger")  # the last one counts
        start, refused = self.plan()
        self.assertEqual(start, [3])
        self.assertEqual(sorted(refused), [2, 4])
        self.assertIn("許可者ではない人", refused[2])

    def test_f01_3_priority_then_number(self):
        self.github.add(1, labels=["priority:low"])
        self.github.add(2)
        self.github.add(3, labels=["priority:high"])
        self.github.add(4, labels=["priority:low", "priority:high"])
        self.github.add(5)
        self.assertEqual(self.plan()[0], [3, 4, 2, 5, 1])

    def test_f01_4_dependencies(self):
        self.github.add(1, ready_by=None)
        self.github.add(2, ready_by=None)
        self.github.add(3)["blockers"] = [1, 2]
        self.assertEqual(self.plan(), ([], {3: "依存待ち: #1、#2"}))
        self.github.close_issue(1)
        self.github.close_issue(2, "NOT_PLANNED")
        self.assertEqual(self.plan(), ([], {3: "依存待ち: #2"}))
        self.github.close_issue(2, "COMPLETED")
        self.assertEqual(self.plan(), ([3], {}))

    def test_f01_4_circle(self):
        self.github.add(1)["blockers"] = [2]
        self.github.add(2)["blockers"] = [1]
        self.assertEqual(self.plan(), ([], {1: "依存待ち: #2", 2: "依存待ち: #1"}))

    def test_f01_7_changes_after_the_approval(self):
        changes = {
            "body": lambda: self.github.edit(1, CRITERIA + "追加"),
            "title": lambda: self.github.rename(1, "別の題名"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                self.github.add(1)
                self.assertEqual(self.plan()[0], [1])
                change()
                start, refused = self.plan()
                self.assertEqual(start, [])
                self.assertIn("許可の後に題名か本文が変わった", refused[1])
                self.github.unlabel(1)
                self.github.label(1)
                self.assertEqual(self.plan()[0], [1])

    def test_f01_7_change_in_the_same_second_as_the_approval(self):
        issue = self.github.add(1)
        issue["lastEditedAt"] = issue["labeled"][0]["createdAt"]
        self.assertEqual(self.plan()[0], [])

    def test_f01_9_not_while_an_agent_in_a_chat_works_on_it(self):
        self.github.add(1, labels=["agent:chat"])
        self.github.add(2)
        self.github.add(3, ready_by=None, labels=["agent:chat"])  # not approved, so it is no candidate
        start, refused = self.plan()
        self.assertEqual((start, list(refused)), ([2], [1]))
        self.assertIn("agent:chat", refused[1])
        self.github.unlabel(1, "agent:chat")  # the approval still counts
        self.assertEqual(self.plan(), ([1, 2], {}))

    def test_acceptance_criteria(self):
        bodies = {
            "none": "説明だけ",
            "empty": "### Acceptance Criteria\n\n### 対象外\n\nなし",
            "comment": "### Acceptance Criteria\n<!-- 書く -->",
            "no response": "### Acceptance Criteria\n\n_No response_",
            "empty boxes": "### Acceptance Criteria\n\n- [ ] \n- \n1.\n",
            "in code": "```\n### Acceptance Criteria\n動く\n```",
            "another type": "### 完了の条件\n\n動く",
        }
        for number, body in enumerate(bodies.values(), 1):
            self.github.add(number, body=body)
        self.github.add(20, body="## Acceptance Criteria\n### 画面\n- [x] 出る")
        self.github.add(21, type="Bug", body="### 期待した動作\n\n1. 動く")
        self.github.add(22, type=None, body="### 完了の条件\n\n動く")
        start, refused = self.plan()
        self.assertEqual(start, [20, 21, 22])
        for number, name in enumerate(bodies, 1):
            with self.subTest(name):
                self.assertIn("受け入れ条件がない", refused[number])

    def test_branch_without_a_record(self):
        self.github.add(1)
        self.github.add(2)
        self.github.add(3)
        self.github.branches = ["agent/issue-1"]
        self.github.add_pull("agent/issue-2")
        self.github.add_pull("agent/issue-3", fork=True)  # anybody can open this one
        start, refused = self.plan()
        self.assertEqual((start, sorted(refused)), ([3], [1, 2]))
        self.assertIn("要確認", refused[1])


class IncompleteAnswerTest(CommandTest):
    def assert_refused(self, change, message):
        self.github.change_answer = change
        code, out, err = self.command("plan")
        self.assertEqual((code, out), (1, ""))
        self.assertIn(message, err)

    def test_no_plan_from_an_incomplete_answer(self):
        self.github.add(1)["blockers"] = [1]

        def edit(change):
            def changed(answer):
                change(answer["data"]["repository"])
                return answer

            return changed

        issue = lambda found: found["issues"]["nodes"][0]  # noqa: E731
        cases = {
            "hidden blocker": (edit(lambda r: issue(r)["blockedBy"]["nodes"].clear()), "取得できなかった項目"),
            "missing issue": (edit(lambda r: r["issues"].update(totalCount=2)), "Issueが変わりました"),
            "missing field": (edit(lambda r: issue(r).pop("labels")), "必要な項目がありません"),
            "partial error": (lambda answer: answer | {"errors": [{"message": "timeout"}]}, "timeout"),
            "not JSON": (lambda answer: b"<html>", "つながりません"),
            "empty": (lambda answer: {}, "内容がありません"),
        }
        for name, (change, message) in cases.items():
            with self.subTest(name):
                self.assert_refused(change, message)

    def test_wrong_token_and_no_server(self):
        self.write_token("github-token", "wrong")
        self.assert_refused(lambda answer: answer, "401")
        self.github.close()
        self.assert_refused(lambda answer: answer, "つながりません")


if __name__ == "__main__":
    unittest.main()
