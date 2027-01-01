"""Solução gravada para um erro que se repete (#848): trecho do erro, anexo no learn e entrega na falha."""
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SCRIPTS))
from memory_runtime import errors  # noqa: E402
from memory_runtime.core import Vault, write_json  # noqa: E402
from memory_runtime.learning import attach_recent_failure, learn, learn_errors  # noqa: E402

RTK = ("Exit code 1\nrtk: rtk find does not support compound predicates or actions (e.g. -not, -exec). "
       "Use `find` directly.")


class SignatureTest(unittest.TestCase):
    def test_same_error_in_other_folder_gives_the_same_excerpt(self):
        first = errors.signature("Exit code 1\nX could not add label: 'enhancement' not found em C:/a/b")
        second = "could not add label: 'documentation' not found em /home/x"
        self.assertEqual(first, "x could not add label: not found em")
        self.assertIn("could not add label: not found", errors.normalize(second))

    def test_generic_message_with_many_causes_gives_no_excerpt(self):
        for message in ("ls: cannot access 'x.md': No such file or directory", "(Bash returned no output)",
                        "ModuleNotFoundError: No module named 'yaml'", "fatal: not a git repository (or any of the parent directories): .git",
                        "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)"):
            self.assertEqual(errors.signature("Exit code 1\n" + message), "", message)

    def test_short_output_uses_last_line_and_long_output_needs_an_error_line(self):
        self.assertIn("rtk find does not support compound predicates", errors.signature(RTK))
        self.assertEqual(errors.signature("\n".join("linha comum %d de saída" % i for i in range(10))), "")
        self.assertEqual(errors.signature("Exit code 1\nok"), "")

    def test_paths_hashes_and_numbers_do_not_stay_in_the_excerpt(self):
        text = errors.signature("fatal: bad object 9fba4dc71a2b in C:\\Users\\pessoa\\repo at line 42")
        self.assertNotIn("pessoa", text)
        self.assertNotIn("9fba4dc", text)
        self.assertNotIn("42", text)


class FlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "app"
        (self.project / ".git").mkdir(parents=True)
        self.vault = Vault(self.root / "memory")
        self.vault.bootstrap("demo")
        self.cfg = self.root / "cfg" / "config.json"
        self.config = {"memory_root": str(self.vault.root), "projects": {str(self.project): ["Demo"]},
                       "learning": {"mode": "automatic"}}
        write_json(self.cfg, self.config)
        self.payload = {
            "learning": {"source": "development", "conflicts": []},
            "assessment": dict(verdict="add", reason="Erro resolvido", utility="Não repetir",
                               application="Busca de arquivos", evidence_status="Comando conferido"),
            "changes": [dict(collection="records", id="R-rtk", value=dict(
                title="Limitações do rtk find", kind="knowledge", scope=["Demo"],
                content="rtk find não aceita -not nem -exec.", application="Use find direto para -not e -exec.",
                state="confirmed", evidence=[dict(type="code", ref="fixture:rtk@1", level="static")],
                triggers=["busca de arquivos falha no rtk"]))]}

    def tool_fails(self, error=RTK, session="s1", cwd=None):
        event = dict(hook_event_name="PostToolUseFailure", session_id=session, cwd=str(cwd or self.project),
                     tool_name="Bash", tool_input=dict(command="find . -not -name x"), error=error)
        return errors.on_failure(self.config, self.cfg.parent, event)

    def learn(self, payload=None):
        payload = payload or self.payload
        result = learn(self.vault, payload, "test", self.cfg, self.project)
        return attach_recent_failure(self.vault, payload, result, "test", self.cfg, self.project)

    def test_solution_learned_after_failure_is_delivered_when_the_error_repeats(self):
        self.assertEqual(self.tool_fails()[0], "")  # nada gravado ainda
        result = self.learn()
        self.assertEqual(result["erro_anexado"], ["R-rtk"])
        record = self.vault.snapshot()["records"]["R-rtk"]
        self.assertEqual(len(record["errors"]), 1)
        self.assertIn("rtk find does not support compound predicates", record["errors"][0])
        text, details = self.tool_fails(session="nova")  # outra conversa, mesmo erro
        self.assertIn("Limitações do rtk find", text)
        self.assertIn("rtk find não aceita -not nem -exec", text)
        self.assertEqual(details["ids"], ["R-rtk"])
        self.assertEqual(self.tool_fails(session="nova")[0], "")  # uma vez por sessão

    def test_other_error_gets_nothing(self):
        self.tool_fails()
        self.learn()
        text, details = self.tool_fails("Exit code 1\nfatal: not a git repository", session="nova")
        self.assertEqual(text, "")
        self.assertEqual(details["result"], "sem_registro")

    def test_learn_without_recent_failure_keeps_the_record_without_excerpt(self):
        self.assertNotIn("erro_anexado", self.learn())
        self.assertNotIn("errors", self.vault.snapshot()["records"]["R-rtk"])

    def test_old_failure_or_other_project_is_not_attached(self):
        errors.remember_failure(self.cfg.parent, self.project, errors.signature(RTK),
                                now=time.time() - (errors.FAILURE_MINUTES + 1) * 60)
        self.tool_fails(cwd=self.root / "outro")
        self.assertNotIn("erro_anexado", self.learn())

    def test_failure_is_used_once(self):
        self.tool_fails()
        self.learn()
        second = copy.deepcopy(self.payload)
        second["changes"][0].update(id="R-outro")
        second["changes"][0]["value"].update(title="Outro assunto", content="Outro conteúdo sem relação.")
        second["learning"]["distinct"] = ["R-rtk"]
        self.assertNotIn("erro_anexado", self.learn(second))

    def test_unrelated_failure_is_not_attached_to_new_records(self):
        """Caso real de 26/12: o erro do `ls` foi parar em dois registros que não falavam dele."""
        self.tool_fails("Exit code 2\nls: unknown option -- time-sort=yes\nTry 'ls --help' for more information.")
        payload = copy.deepcopy(self.payload)
        payload["changes"] = [
            dict(collection="records", id="R-oracle", value=dict(self.payload["changes"][0]["value"],
                 title="Hospedagem gratuita já descartada", content="O cadastro só aceitou empresa.",
                 application="Ao procurar servidor gratuito.", triggers=["servidor grátis com o PC desligado"])),
            dict(collection="records", id="R-tempo", value=dict(self.payload["changes"][0]["value"],
                 title="Tempo na tarefa certa", kind="procedure", content="Trocar a tarefa ativa a cada assunto.",
                 application="Várias tarefas na mesma conversa.", triggers=["registre o tempo nas tarefas"]))]
        result = self.learn(payload)
        self.assertNotIn("erro_anexado", result)
        self.assertIn("learn-errors --id", result["erro_nao_anexado"])
        records = self.vault.snapshot()["records"]
        self.assertEqual([(r["revision"], "errors" in r) for r in records.values()], [(1, False), (1, False)])
        # A falha não se perde: continua disponível para o registro que tratar dela.
        self.assertIn("time-sort", errors._read(self.cfg.parent / errors.FAILURES)[errors._key(self.project)]["errors"])

    def test_only_the_related_record_of_the_batch_gets_the_excerpt(self):
        self.tool_fails()
        payload = copy.deepcopy(self.payload)
        payload["changes"].append(dict(collection="records", id="R-outro", value=dict(
            self.payload["changes"][0]["value"], title="Cor do botão", content="O botão principal é azul.",
            application="Telas novas.", triggers=["qual a cor do botão"])))
        self.assertEqual(self.learn(payload)["erro_anexado"], ["R-rtk"])
        self.assertNotIn("errors", self.vault.snapshot()["records"]["R-outro"])

    def test_common_words_do_not_relate_a_record_to_an_error(self):
        entry = dict(title="Suíte de teste", content="A suíte inteira roda no CI.", application="Antes do PR.")
        others = [dict(entry, title="Outro %d" % i) for i in range(5)]
        text = "a suíte inteira roda depois do teste"
        self.assertFalse(errors.about_error(entry, "e resume; " + text, others))  # termos presentes em toda a base
        self.assertFalse(errors.about_error(dict(title="Porcelain", content="Louça", application="x"),
                                            "error: unrecognized arguments: --porcelain", []))  # um termo só: na dúvida, não
        busy = errors.signature("Error: listen EADDRINUSE: address already in use :::3000")
        code = dict(title="Porta ocupada", content="EADDRINUSE aparece quando o Expo antigo segue aberto.", application="x")
        self.assertTrue(errors.about_error(code, busy, others))  # um código de erro basta
        self.assertFalse(errors.about_error(dict(title="Pasta", content="ENOENT no build", application="x"),
                                            "enoent: open the bundle manifest", others))  # código de muitas causas, não
        quoted = dict(title="Suíte", content="Mensagem: `x`. A suíte inteira roda depois do teste.", application="x")
        self.assertTrue(errors.about_error(quoted, text, others))  # o registro cita o erro

    def test_preference_is_not_tied_to_an_error(self):
        self.tool_fails()
        payload = copy.deepcopy(self.payload)
        payload["changes"][0]["value"].update(kind="preference", scope=["Pessoa"], authority="explicit")
        payload["learning"]["source"] = "user_statement"
        self.assertNotIn("erro_anexado", self.learn(payload))

    def test_manual_excerpt_for_an_existing_record(self):
        self.learn()
        result = learn_errors(self.vault, "R-rtk", ["rtk: rtk find does not support compound predicates"],
                              "test", self.cfg, self.project)
        self.assertEqual(result["status"], "memory_updated")
        self.assertIn("R-rtk", self.tool_fails(session="nova")[1]["ids"])
        self.assertEqual(learn_errors(self.vault, "R-rtk", ["rtk: rtk find does not support compound predicates"],
                                      "test", self.cfg, self.project)["status"], "unchanged")
        with self.assertRaisesRegex(ValueError, "caracteres"):
            learn_errors(self.vault, "R-rtk", ["erro 1"], "test", self.cfg, self.project)

    def test_learn_errors_without_text_uses_the_recent_failure(self):
        self.learn()
        with self.assertRaisesRegex(ValueError, "Sem falha recente"):
            learn_errors(self.vault, "R-rtk", None, "test", self.cfg, self.project)
        self.tool_fails()
        self.assertEqual(learn_errors(self.vault, "R-rtk", None, "test", self.cfg, self.project)["status"], "memory_updated")
        self.assertIn("R-rtk", self.tool_fails(session="nova")[1]["ids"])

    def test_long_record_shows_the_part_about_the_error(self):
        content = ("Limitações do wrapper rtk: rtk npm run build pode reportar falso erro de TypeScript sem build quebrado; "
                   "git diff --check via RTK mostra só o código de saída; rtk read pode não resolver caminhos; "
                   "rtk grep não trata diretório como alvo. "
                   "`rtk find` falha com `rtk find does not support compound predicates`: use `find` direto.")
        text = errors.excerpt(content, RTK, limit=120)
        self.assertTrue(text.startswith("…`rtk find` falha com"), text)
        self.assertEqual(errors.excerpt("Curto e inteiro.", RTK), "Curto e inteiro.")
        self.assertTrue(errors.excerpt("x " * 400, RTK).endswith("…"))

    def test_archived_record_is_not_delivered(self):
        entry = dict(id="R", title="t", state="archived", errors=["rtk: rtk find does not support compound predicates"])
        self.assertEqual(errors.matches([entry], RTK), [])

    def test_interrupt_and_missing_base_do_not_fail(self):
        event = dict(session_id="s", cwd=str(self.project), error=RTK, is_interrupt=True)
        self.assertEqual(errors.on_failure(self.config, self.cfg.parent, event)[0], "")
        self.assertEqual(errors.on_failure({}, self.cfg.parent, dict(event, is_interrupt=False))[1]["result"], "sem_base")


class HookTest(unittest.TestCase):
    """O hook do plugin yabook entrega a pista sem Git nem estado da sessão do hook."""

    def test_yabook_hook_answers_post_tool_use_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cfg = base / "cfg/config.json"
            write_json(cfg, {})
            with patch.dict(os.environ, YABOOK_CONFIG=str(cfg)):
                import yabook_hook
                out = io.StringIO()
                event = dict(hook_event_name="PostToolUseFailure", session_id="s", cwd=folder, tool_name="Bash",
                             tool_input=dict(command="x"), error=RTK)
                with patch("sys.stdout", out):
                    self.assertEqual(yabook_hook.main([], io.StringIO(json.dumps(event))), 0)
            self.assertEqual(json.loads(out.getvalue()), {})
            stats = [json.loads(line) for line in (base / "cfg/hook-stats.jsonl").read_text(encoding="utf-8").splitlines()]
            failure = [row for row in stats if row.get("event") == "PostToolUseFailure"]
            self.assertEqual(failure[0]["result"], "sem_base")
            self.assertNotIn("rtk", json.dumps(stats))  # o texto do erro não vai para a métrica
            self.assertTrue((base / "cfg" / errors.FAILURES).exists())

    def test_claude_manifest_adds_the_event_and_codex_file_does_not(self):
        manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        extra = json.loads((ROOT / manifest["hooks"][0].removeprefix("./")).read_text(encoding="utf-8"))
        # UserPromptSubmit aqui é só a espera dos recados (`asyncRewake`), que o Codex não tem; o hook principal
        # do evento continua em hooks.json, comum aos dois. SubagentStart leva o Direto aos subagentes (#1042).
        # SubagentStop grava o fim de cada subagente para a conta de modelo (#1070). SessionEnd registra o tamanho da conversa limpa (#1267).
        # PostToolUse liga o ajudante ao card pela resposta do Agent, em segundo plano (@1369).
        self.assertEqual(list(extra["hooks"]), ["PreToolUse", "SubagentStart", "PostToolUse", "SubagentStop", "UserPromptSubmit",
                                                "SessionEnd", "PostToolUseFailure", "Notification", "StopFailure"])
        self.assertEqual([group["matcher"] for group in extra["hooks"]["PreToolUse"]], ["Agent|Task|mcp__.*__start_session", "AskUserQuestion"])
        shared = json.loads((ROOT / "hooks/codex.json").read_text(encoding="utf-8"))
        self.assertNotIn("PostToolUseFailure", shared["hooks"])  # o Codex lê só este arquivo
        self.assertNotIn("SubagentStart", shared["hooks"])
        self.assertNotIn("asyncRewake", json.dumps(shared))


if __name__ == "__main__":
    unittest.main()
