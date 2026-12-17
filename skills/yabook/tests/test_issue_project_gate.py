import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import issueflow, metrics, panel
import yabook_hook


class IssueProjectGateTest(unittest.TestCase):
    def test_project_and_size_are_verified_in_the_same_item(self):
        item = {"project": {"id": "correct"}, "fieldValueByName": None}
        other = {"project": {"id": "other"}, "fieldValueByName": {"name": "2"}}
        cases = (
            (None, "Não foi possível conferir"),
            ([other], "não está no GitHub Project"),
            ([other, item], "precisa de Size"),
            ([dict(item, fieldValueByName={"name": "6"})], "precisa de Size"),
            ([dict(item, fieldValueByName={"name": "1"})], None),
        )
        for nodes, error in cases:
            with self.subTest(nodes=nodes), patch.object(issueflow, "issue_project_items", return_value=nodes):
                result = issueflow.verify_project_size("ya-labs/YABook#389", "correct")
                if error:
                    self.assertIn(error, result)
                else:
                    self.assertIsNone(result)

    def test_hook_blocks_branch_and_leaves_list_and_other_projects_free(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, YABOOK_CONFIG=tmp + "/config.json"), \
                patch.object(issueflow, "verify_project_size", return_value="Size ausente") as check:
            def inspect(command):
                return yabook_hook.inspect_call({"tool_name": "Bash", "tool_input": {"command": command}}, {}, tmp)
            url = "https://github.com/ya-labs/YABook/issues/389"
            inspect(f"gh issue develop {url} --checkout")
            check.assert_not_called()
            cfg = Path(tmp) / ".yabook/issue-project.json"
            cfg.parent.mkdir()
            cfg.write_text(json.dumps({"project_id": "correct"}), encoding="utf-8")
            inspect(f"gh issue develop {url} --list")
            check.assert_not_called()
            output = inspect("rtk gh -R ya-labs/YABook issue develop --name 389-branch 389 --checkout")
            self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")
            check.assert_called_once_with("ya-labs/YABook#389", "correct")
            check.return_value = None
            output = inspect(f"gh issue develop {url} --checkout")
            self.assertNotEqual(output.get("hookSpecificOutput", {}).get("permissionDecision"), "deny")


class ChainedProjectPreparationTest(unittest.TestCase):
    """#696: Project e Size preparados antes, no mesmo comando encadeado por &&, liberam o develop."""

    def test_develop_after_project_and_size_in_the_same_chain(self):
        url = "https://github.com/ya-labs/YABook/issues/389"
        add = f"I=$(gh project item-add 4 --owner ya-labs --url {url} --format json --jq .id)"
        edit = "gh project item-edit --project-id P --id $I --field-id SIZE --single-select-option-id X"
        develop = "gh issue develop 389 --repo ya-labs/YABook --name 389-x --base main"
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, YABOOK_CONFIG=tmp + "/config.json"), \
                patch.object(issueflow, "verify_project_size", return_value="não está no GitHub Project") as check:
            cfg = Path(tmp) / ".yabook/issue-project.json"
            cfg.parent.mkdir()
            cfg.write_text(json.dumps({"project_id": "correct"}), encoding="utf-8")

            def decision(command):
                output = yabook_hook.inspect_call({"tool_name": "Bash", "tool_input": {"command": command}}, {}, tmp)
                return output.get("hookSpecificOutput", {}).get("permissionDecision")

            self.assertNotEqual(decision(f"{add} && {edit} && {develop}"), "deny")
            check.assert_not_called()
            for command in (develop, f"{add}; {edit}; {develop}", f"{develop} && {add} && {edit}",
                            f"{add} && {develop}", f"{add.replace('389', '390')} && {edit} && {develop}"):
                with self.subTest(command=command):
                    self.assertEqual(decision(command), "deny")
            message = yabook_hook.inspect_call({"tool_name": "Bash", "tool_input": {"command": develop}}, {}, tmp)
            self.assertIn("antes do gh issue develop", message["hookSpecificOutput"]["permissionDecisionReason"])


class IssueMeasureTest(unittest.TestCase):
    """Issues com e sem ## Como medir passam pela criação e entram nas contagens."""

    def test_hook_allows_feature_issues_with_or_without_measure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, YABOOK_CONFIG=tmp + "/config.json"):
            def inspect(command):
                output = yabook_hook.inspect_call({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": tmp}, {}, tmp)
                return (output or {}).get("hookSpecificOutput", {}).get("permissionDecision")
            base = "## Resumo rápido\n\n- Tarefa: x\n\n## Escopo\n\n- y\n\n## Critérios de aceite\n\n- z\n"
            Path(tmp, "sem.md").write_text(base, encoding="utf-8")
            Path(tmp, "com.md").write_text(base + "\n## Como medir\n\n% de lembretes concluídos.\n", encoding="utf-8")
            Path(tmp, "vazio.md").write_text(base + "\n## Como medir\n\n", encoding="utf-8")
            self.assertIsNone(inspect('cd x && gh issue create --title T --body-file sem.md --label feature'))
            self.assertIsNone(inspect('gh issue create -t T -F vazio.md'))
            self.assertIsNone(inspect('gh issue create --title T --body-file com.md --label feature'))
            self.assertIsNone(inspect('gh issue create --title T --body-file sem.md --label feature'))
            self.assertIsNone(inspect('gh issue create --title T --body-file sem.md --label=bug,backend'))
            self.assertIsNone(inspect('gh issue create --title T --body-file inexistente.md'))  # sem corpo legível, não barra
            self.assertIsNone(inspect('gh issue create --title T'))
            self.assertEqual(issueflow.issue_create_measure(["gh", "issue", "create", "--body", base, "-l", "Bug"], tmp),
                             dict(correcao=True, medir=False))

    def test_created_issue_measurement_presence_is_counted_in_the_summary_and_panel(self):
        records = [dict(event="IssueCriada", medir=True, correcao=False), dict(event="IssueCriada", medir=False, correcao=False),
                   dict(event="IssueCriada", medir=False, correcao=True), dict(event="IssueCriada", medir=True, correcao=False)]
        hook, _, _ = metrics._hook(records)
        self.assertEqual(hook["issues"], {"com_medir": 2, "sem_medir": 1, "correcao": 1})
        data = panel.build([dict(dia="2026-12-12", maquina="casa", hook=hook)])
        self.assertEqual(data["plugin"]["issues"], dict(com_medir=2, sem_medir=1, correcao=1, taxa_medir=0.67))
        self.assertIn("2 com Como medir, 1 sem, 1 correções", panel.render(data))
