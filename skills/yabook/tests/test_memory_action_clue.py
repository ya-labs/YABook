"""Regra da memória ligada à ação do agente."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from memory_runtime import action_clue as clue
from memory_runtime.core import Vault
from memory_runtime.learning import learn
from memory_runtime.lote import LoteError
from memory_runtime.padroes import ACTIONS
from memory_runtime.search import text

TASKS = 'python3 "C:/p x/yabook_tasks.py" '


class ReconhecerTest(unittest.TestCase):
    def shell(self, command, folder="C:/repo"):
        return clue.actions(command, (), folder)

    def test_each_action_by_the_terminal(self):
        for command, expected in {
            TASKS + "add --titulo x": "criar-card",
            "PYTHONUTF8=1 rtk proxy python -X utf8 yabook_tasks.py --config c.json capture": "criar-card",
            "cd x && gh issue create --title 'a; b'": "criar-issue",
            "url=$(gh -R o/r pr create --fill)": "abrir-pr",
            "$url = gh pr create --body @'\nd'água\n'@ --fill": "abrir-pr",
            "gh pr create --body \"$(cat <<'EOF'\n## Prova \"real\nEOF\n)\"": "abrir-pr",
            "if true; then gh pr create --fill; fi": "abrir-pr",
            "gh pr new --fill": "abrir-pr",
            "$a = @'\ncat <<EOF\n'@\ngh pr create --fill\n$b = @'\nEOF\n'@": "abrir-pr",
            "gh issue new -t x": "criar-issue",
            'URL="$(gh pr create --title "a b" --fill)"': "abrir-pr",
            'echo "PR: $(gh pr create --fill) aberto"': "abrir-pr",
            TASKS + "issue criar --titulo x --size 1": "criar-issue",
            TASKS + "issue --criar --ref o/r#1": "criar-card",
            'python3 "C:/p x/yabook_entregar.py" --publicar --titulo x --corpo c.txt': "abrir-pr",
            "cat > README.md <<'EOF'\n# x\nEOF": "escrever-readme",
            "cat <<EOF >> 'a b/AGENTS.md'\nx\nEOF": "escrever-readme",
            "echo x | tee -a CONTRIBUTING.md": "escrever-readme",
            "echo x>planejamento-2026.md": "escrever-plano",
            "cat > docs/semana-52.md <<EOF\nx\nEOF": "escrever-plano",
            "printf x > manual/guias/a.md 2>&1": "escrever-doc",
            "cd docs && echo x > a.md": "escrever-doc",
            "'x' | Set-Content -Path docs\\a.md": "escrever-doc",
            "Set-Content -Encoding utf8 -NoNewline docs/a.md 'x'": "escrever-doc",
            "Add-Content -Value x -LiteralPath 'C:\\a b\\README.md'": "escrever-readme",
            "'x' | Out-File -FilePath:README.md -Append": "escrever-readme",
        }.items():
            with self.subTest(command=command):
                self.assertEqual(self.shell(command), [expected])

    def test_each_action_by_the_tools(self):
        for path, expected in {"C:\\r\\README.md": "escrever-readme", "/r/Plano-da-semana.md": "escrever-plano",
                               "/r/docs/a/b.md": "escrever-doc", "manual/b.md": "escrever-doc"}.items():
            self.assertEqual(clue.actions("", [path], "/r"), [expected], path)
        for path in ("/r/docs/a.py", "/r/nota.md", "/r/docs-velhos/a.md", "/r/readme.txt"):
            self.assertEqual(clue.actions("", [path], "/r"), [], path)

    def test_text_is_not_a_command(self):
        for command in ('echo "rode gh pr create"', "echo 'x; gh pr create'", "cat > nota.txt <<'EOF'\ngh pr create\necho x > README.md\nEOF",
                        "# gh pr create", "grep -n 'gh issue create' README.md", "cat README.md docs/a.md", "gh pr view 3", "gh pr create --help",
                        "git commit -m \"docs: explica\ngh pr merge\"", TASKS + "list", "cat yabook_tasks.py add", "echo '> README.md'",
                        "gh pr list 2> erro.txt", "echo gh pr create", "gh pr merge 3",
                        "cat > nota.txt <<'FIM-X'\ngh pr create\nFIM-X", "cat > nota.txt <<\\EOF\ngh pr create\nEOF",
                        "grep -q x <<< \"abc\" && cat > nota.txt <<'EOF'\ngh pr create\nEOF",
                        "Set-Content -Path nota.txt -Value 'docs/a.md'", "Add-Content nota.txt 'README.md'", "Set-Content 'docs/a.md' -Path nota.txt",
                        "echo '$(gh pr create)'", 'echo "\\$(gh pr create)"', 'echo "$(date); gh pr create"',
                        TASKS + "issue criar --ref o/r#1 --size 2", TASKS + "issue --fase inicio", "python3 yabook_entregar.py",
                        "python3 yabook_entregar.py --pr 3 --publicar --titulo x --corpo c"):
            with self.subTest(command=command):
                self.assertEqual(self.shell(command), [])

    def test_several_actions_in_one_command(self):
        self.assertEqual(self.shell("echo x > README.md; gh pr create && gh issue create; gh pr create"),
                         ["escrever-readme", "abrir-pr", "criar-issue"])

    def test_unclosed_quotes_do_not_hang(self):
        started = time.monotonic()
        for text in ('"a ' + '\\"b ' * 40000, "'a " + '"b ' * 40001, '"' + "$(a " * 40000, '"' + "$(a (b) " * 20000, "\n" + "cout << x;\n" * 40000):
            self.shell("gh x " + text)
        self.assertLess(time.monotonic() - started, 10)


class EntregarTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / "memoria"; (self.root / "records").mkdir(parents=True)
        self.config = base / "config"; self.config.mkdir()
        self.repo = base / "repo"; self.repo.mkdir()
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.config / "config.json"), YABOOK_STATE=self.tmp.name + "/sessions",
                         YABOOK_QUEUE=self.tmp.name + "/queue")
        env.start(); self.addCleanup(env.stop)
        git = patch.object(hook, "git", return_value=""); git.start(); self.addCleanup(git.stop)
        hook.write_json(hook.config_path(), {"memory_root": str(self.root),
                                             "projects": {hook.project(str(self.repo)): ["Empresa", "Projeto"]}})

    def record(self, identifier, **fields):
        value = {**dict(kind="preference", scope=["Pessoa"], state="confirmed", revision=1, title="Regra " + identifier,
                        content="Texto de " + identifier, actions=["abrir-pr"]), **fields}
        (self.root / "records" / (identifier + ".json")).write_text(json.dumps(value), encoding="utf-8")

    def use(self, session="s1", tool="Bash", response=None, **args):
        event = dict(hook_event_name="PostToolUse", session_id=session, cwd=str(self.repo), tool_name=tool,
                     tool_input=args or dict(command="gh pr create --fill"), tool_response=response or {})
        return hook.run(event).get("hookSpecificOutput", {}).get("additionalContext", "")

    def rows(self):
        path = self.config / "hook-stats.jsonl"
        found = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row for row in found if row["event"] == "MemoriaAcao"]

    def test_each_tool_delivers_once_per_conversation_and_logs_without_content(self):
        self.record("r-pr"); self.record("r-doc", actions=["escrever-doc"])
        self.assertIn("Texto de r-pr (id r-pr)", self.use())
        self.assertEqual(self.use(), "")
        self.assertIn("r-doc", self.use(tool="Write", file_path=str(self.repo / "docs/a.md"), content="x"))
        self.assertIn("r-pr", self.use(session="s2"))
        self.assertEqual((self.rows()[0]["acoes"], self.rows()[0]["ids"]), (["abrir-pr"], ["r-pr"]))
        self.assertNotIn("Texto", json.dumps(self.rows()))

    def test_compaction_allows_a_new_delivery(self):
        self.record("r-pr")
        self.assertTrue(self.use())
        hook.run(dict(hook_event_name="SessionStart", session_id="s1", cwd=str(self.repo), source="compact"))
        self.assertIn("r-pr", self.use())

    def test_only_current_records_of_the_person_and_of_this_project(self):
        self.record("r-projeto", scope=["Empresa", "Projeto", "Assunto"])
        for number, fields in enumerate((dict(scope=["Outra", "Projeto"]), dict(scope=["Empresa", "Projeto 2"]), dict(scope=["Empresa"]),
                                         dict(state="superseded"), dict(state="archived"), dict(state="hypothesis"), dict(actions=["criar-issue"]), dict(platform="outro"))):
            self.record("r-fora-%d" % number, **fields)
        self.record("r-sem"); path = self.root / "records/r-sem.json"
        path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if k != "actions"}), encoding="utf-8")
        notice = self.use()
        self.assertIn("r-projeto", notice)
        self.assertNotIn("r-fora", notice); self.assertNotIn("r-sem", notice)

    def test_four_rules_of_600_characters(self):
        for number in range(6):
            self.record("r-%d" % number, content="palavra " * 200, priority=number)
        lines = self.use().split("\n")[1:]
        self.assertEqual([line.rsplit(" ", 1)[1] for line in lines], ["r-5)", "r-4)", "r-3)", "r-2)"])
        self.assertTrue(all(len(line) <= clue.LIMIT and "…" in line for line in lines))

    def test_other_action_does_not_read_the_memory_and_failure_is_silent(self):
        self.record("r-pr")
        with patch.object(clue, "find", side_effect=OSError("disco")) as find:
            self.assertEqual(self.use(command="ls README.md"), "")
            find.assert_not_called()
            self.assertEqual(self.use(), "")
        self.assertEqual(self.rows()[0]["result"], "erro")
        hook.write_json(hook.config_path(), {})
        self.assertEqual(self.use(), "")

    def test_failed_command_neither_warns_nor_spends_the_delivery(self):
        self.record("r-pr")
        for response in (dict(exit_code=1), dict(is_error=True), dict(interrupted=True)):
            self.assertEqual(self.use(response=response), "")
        self.assertIn("r-pr", self.use(response=dict(exit_code=0)))

    def test_docs_folder_counts_from_the_project_root(self):
        self.record("r-doc", actions=["escrever-doc"])
        self.repo = Path(self.tmp.name) / "docs/projeto"; (self.repo / ".git").mkdir(parents=True)
        self.assertEqual(self.use(tool="Write", file_path=str(self.repo / "nota.md"), content="x"), "")
        self.assertEqual(self.use(command="echo x > nota.md"), "")
        self.assertIn("r-doc", self.use(session="a", tool="Write", file_path=str(self.repo / "docs/nota.md"), content="x"))
        self.assertIn("r-doc", self.use(session="b", tool="Write", file_path=str(self.repo.parent / "outro/nota.md"), content="x"))

    def test_record_is_checked_again_after_the_index(self):
        self.record("r-pr"); self.record("r-velho"); self.record("r-outro")
        index = {"abrir-pr": ["r-outro", "r-pr", "r-velho"]}
        self.record("r-velho", state="superseded"); self.record("r-outro", actions=["criar-issue"])
        with patch.object(clue, "_index", return_value=index):
            notice = self.use()
        self.assertIn("r-pr", notice)
        self.assertNotIn("r-velho", notice); self.assertNotIn("r-outro", notice)


class ContratoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.vault = Vault(Path(self.tmp.name) / "memoria"); self.vault.bootstrap("demo")

    def lot(self, actions):
        return dict(assessment=dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e"),
                    learning=dict(source="user_statement", conflicts=[]),
                    changes=[dict(collection="records", id="kn-a", value=dict(
                        id="kn-a", title="Regra do PR", scope=["Empresa", "Projeto"], kind="knowledge", state="confirmed", content="c", application="a",
                        triggers=["abrir o pedido"], actions=actions, evidence=[dict(type="conversation", ref="x", level="statement")]))])

    def test_unknown_action_is_refused_with_the_list(self):
        for actions in (["abrir-mr"], ["juntar-pr"], "abrir-pr", [["abrir-pr"]]):
            lot = self.lot(actions)
            with self.assertRaises(LoteError) as raised:
                self.vault.prepare(lot["changes"], lot["assessment"], "teste")
            self.assertIn(", ".join(ACTIONS), str(raised.exception))

    def test_prepare_and_learn_keep_the_field(self):
        lot = self.lot(["abrir-pr"])
        self.assertTrue(self.vault.prepare(lot["changes"], lot["assessment"], "teste", dry_run=True)["id"])
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps(dict(memory_root=str(self.vault.root), projects={self.tmp.name: ["Empresa", "Projeto"]},
                                          learning=dict(mode="automatic"))), encoding="utf-8")
        result = learn(self.vault, lot, "teste", config, self.tmp.name)
        self.assertEqual(self.vault.snapshot()["records"]["kn-a"]["actions"], ["abrir-pr"], result)

    def test_the_mark_does_not_change_the_search(self):
        record = dict(collection="records", title="t", actions=["criar-card"])
        self.assertNotIn("criar-card", text(record))
        self.assertEqual(text(record), text(dict(collection="records", title="t")))
        self.assertEqual(text(record).count("\n"), 12)  # um campo por linha, com ou sem valor: o texto de antes não muda
        self.assertIn("criar-card", text(dict(record, collection="episodes")))


if __name__ == "__main__":
    unittest.main()
