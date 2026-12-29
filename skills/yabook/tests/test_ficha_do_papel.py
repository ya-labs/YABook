"""Ficha do papel do chat (#1103): só a ficha do papel, na abertura e depois de cada compactação."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import yabook_hook as hook
from memory_runtime.core import Vault
from tasks_runtime import agents, role_sheet
from tasks_runtime.store import TaskStore, scaffold

COMPASS = agents.ORCHESTRATOR_MARK


class FichaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        env = patch.dict(os.environ, dict(HOME=str(self.home), USERPROFILE=str(self.home), PYTHONIOENCODING="utf-8",
                                          YABOOK_CONFIG=str(self.home / "yabook" / "config.json"),
                                          YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue")))
        env.start(); self.addCleanup(env.stop)
        scaffold(self.home / "dados")
        self.store = TaskStore(self.home / "dados")
        self.local = self.home / "yabook" / role_sheet.LOCAL_NAME

    def agent(self, conversation, front=None):
        return agents.create(self.store, "claude", "casa", conversation, front)

    def front(self, key, name, owner, developer=None, cards=()):
        folder = Path(self.store.root) / "frentes"; folder.mkdir(exist_ok=True)
        (folder / (key + ".json")).write_text(json.dumps(dict(
            nome=name, agente=agents.reference(owner), desenvolvedor=developer and agents.reference(developer),
            cards=[dict(tarefa=card) for card in cards])), encoding="utf-8")

    def sheet(self, conversation, title="", session="s"):
        return role_sheet.text(self.store, "casa", session, "claude", conversation, title, self.local)

    def test_owner_without_developer_is_coordinator(self):
        owner = self.agent("c-dono")
        self.front("vendas", "+Vendas", owner)  # frente recém-cadastrada, ainda sem desenvolvedor
        text, role = self.sheet("c-dono")
        self.assertEqual(role, "coordenador")
        self.assertTrue(text.startswith("Papel deste chat: Coordenador da frente +Vendas."))
        self.assertIn("Não faz: editar código", text)

    def test_developer_by_second_role_or_by_card(self):
        owner, second, worker = self.agent("c-dono"), self.agent("c-dev"), self.agent("c-card", front="tarefa-a")
        self.front("vendas", "+Vendas", owner, second, cards=["tarefa-a"])
        for conversation in ("c-dev", "c-card"):
            text, role = self.sheet(conversation)
            self.assertEqual(role, "desenvolvedor", conversation)
            self.assertTrue(text.startswith("Papel deste chat: Desenvolvedor da frente +Vendas."))
        self.assertEqual(self.sheet("c-dono")[1], "coordenador")

    def test_orchestrator_by_compass_without_agent(self):
        text, role = self.sheet("solto", title=COMPASS + " Orquestrador")
        self.assertEqual(role, "orquestrador")
        self.assertTrue(text.startswith("Papel deste chat: Orquestrador."))

    def test_without_role_one_line(self):
        self.agent("c-sem-frente")
        for conversation in ("c-sem-frente", "desconhecida"):
            self.assertEqual(self.sheet(conversation), (role_sheet.MISSING, None))
        self.assertNotIn("\n", role_sheet.MISSING)

    def test_session_number_finds_agent_after_new_conversation_id(self):
        owner = self.agent("c-velha")
        self.front("vendas", "+Vendas", owner)
        path = Path(self.store.root) / "local" / "sessoes" / "sessao.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(agente_id=owner["numero"])), encoding="utf-8")
        self.assertEqual(self.sheet("c-nova", session="sessao")[1], "coordenador")

    def test_local_file_adds_only_matching_lines(self):
        owner, other = self.agent("c-dono"), self.agent("c-outro")
        self.front("vendas", "+Vendas", owner)
        self.front("compras", "+Compras", other)
        self.local.parent.mkdir(parents=True, exist_ok=True)
        self.local.write_text("\n".join([
            "Linhas locais.", "## Coordenador", "- Todo coordenador.", "## +Vendas", "- Só da frente.",
            "## Desenvolvedor +Vendas", "- Só do desenvolvedor.", "## %%%d" % owner["numero"], "- Só deste agente.",
            "## +Compras", "- De outra frente.", "texto solto"]), encoding="utf-8")
        text = self.sheet("c-dono")[0]
        for line in ("- Todo coordenador.", "- Só da frente.", "- Só deste agente."):
            self.assertIn(line, text)
        for line in ("Só do desenvolvedor", "De outra frente", "texto solto", "Linhas locais"):
            self.assertNotIn(line, text)
        self.assertTrue(text.endswith(role_sheet.CLOSING))
        self.local.write_text("## Coordenador\n" + "- x\n" * role_sheet.LOCAL_SIZE, encoding="utf-8")
        self.assertNotIn("- x", self.sheet("c-dono")[0])  # arquivo grande não é lido

    def test_orchestrator_number_accepts_every_sign(self):
        self.assertEqual(agents.chat_identity({}, None, COMPASS + " >90 · Orquestrador")["numero"], 90)

    def test_separated_part_keeps_the_inbox_when_the_sheet_fails(self):
        root = Path(__file__).resolve().parents[3] / "plugins/separados"
        sys.path[:0] = [str(root / "base/scripts"), str(root / "agentes/scripts")]
        self.addCleanup(lambda: [sys.path.remove(str(root / name / "scripts")) for name in ("base", "agentes")])
        import partes
        import hook_agentes
        from tasks_runtime import capture, front_queue
        with patch.object(capture, "open_store", return_value=(self.store, dict(machine="casa"))), \
                patch.object(partes, "installed", return_value=[]), \
                patch.object(front_queue, "session_notice", return_value=(["Caixa: 1 card voltou"], set())), \
                patch.object(role_sheet, "text", side_effect=OSError("disco")):
            self.assertEqual(hook_agentes.inicio(dict(sessao="s", session_id="c", source="startup"), {}), "Caixa: 1 card voltou")

    def test_generic_sheets_are_short(self):
        for role, lines in role_sheet.SHEETS.items():
            self.assertLessEqual(len(lines) + 1, 8, role)
            self.assertLess(len("\n".join(lines + (role_sheet.CLOSING,))), 800, role)

    def test_designer_draws_first_and_codes_the_look_after_approval(self):
        sheet, _ = role_sheet.render(dict(papel="desenhista"))
        does = next(line for line in sheet.splitlines() if line.startswith("- Faz:"))
        steps = [does.index(word) for word in ("desenho", "aprovado", "tela inteira", "dados e lógica simples", "commit", "PR")]
        self.assertEqual(steps, sorted(steps))
        self.assertIn("- Chama o desenvolvedor só para a parte pesada", sheet)
        developer, _ = role_sheet.render(dict(papel="desenvolvedor"))
        self.assertIn("é do desenhista, que a programa inteira", developer)
        self.assertNotIn("commit", next(line for line in sheet.splitlines() if line.startswith("- Não faz:")))


class HookTest(unittest.TestCase):
    """O SessionStart de cada fonte entrega a ficha; o subagente e quem não usa o Tasks não recebem."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        env = patch.dict(os.environ, dict(HOME=str(self.home), USERPROFILE=str(self.home), PYTHONIOENCODING="utf-8",
                                          YABOOK_CONFIG=str(self.home / "config.json"),
                                          YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue")))
        env.start(); self.addCleanup(env.stop)
        for name in ("CLAUDECODE", "CLAUDE_PLUGIN_ROOT", "CODEX_HOME"):  # o runner do CI não tem nenhuma delas
            os.environ.pop(name, None)
        # O agente do hook vem do caminho do script; numa cópia fora de `.claude`, ele seria "unknown" (#1103).
        provider = patch.object(hook, "host", lambda event=None: "claude"); provider.start(); self.addCleanup(provider.stop)
        self.repo = self.home / "repo"; (self.repo / ".git").mkdir(parents=True)
        for name in ("HEAD", "config"):
            (self.repo / ".git" / name).write_text("", encoding="utf-8")
        scaffold(self.home / "dados")
        self.store = TaskStore(self.home / "dados")
        hook.write_json(hook.config_path(), dict(tasks=dict(root=str(self.store.root), machine="casa")))
        background = patch.object(hook, "spawn_background"); background.start(); self.addCleanup(background.stop)
        limit = patch.object(hook, "OPENING_LIMIT", 60.0); limit.start(); self.addCleanup(limit.stop)
        owner = agents.create(self.store, "claude", "casa", "conversa-1", None)
        (Path(self.store.root) / "frentes").mkdir(exist_ok=True)
        (Path(self.store.root) / "frentes" / "vendas.json").write_text(json.dumps(dict(
            nome="+Vendas", agente=agents.reference(owner), cards=[])), encoding="utf-8")

    def opening(self, source, **fields):
        event = dict(session_id="conversa-1", cwd=str(self.repo), hook_event_name="SessionStart", source=source, **fields)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(hook.main([], io.StringIO(json.dumps(event))), 0)
        return json.loads(output.getvalue()).get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_every_source_delivers_the_sheet(self):
        for source in ("startup", "resume", "clear", "compact"):
            text = self.opening(source)
            self.assertEqual(text.count("Papel deste chat: Coordenador da frente +Vendas."), 1, source)

    def test_big_local_file_keeps_memory_in_the_opening(self):
        Vault(self.home / "memoria").bootstrap("demo")
        hook.write_json(hook.config_path(), dict(memory_root=str(self.home / "memoria"),
                                                 tasks=dict(root=str(self.store.root), machine="casa")))
        lines = "\n".join("- " + "x" * 2000 for _ in range(14))
        (self.home / role_sheet.LOCAL_NAME).write_text("## Coordenador\n" + lines + "\n", encoding="utf-8")
        text = self.opening("startup")
        self.assertIn("Use index/retrieve", text)
        sheet = text[text.index("Papel deste chat"):]
        sheet = sheet[:sheet.index(role_sheet.CLOSING)]
        self.assertEqual(sheet.count("- xxx"), role_sheet.LOCAL_LINES)
        self.assertLess(len(sheet), 1000 + role_sheet.LOCAL_LINES * role_sheet.LOCAL_WIDTH)

    def test_subagent_and_no_tasks_get_nothing(self):
        self.assertNotIn("Papel", self.opening("startup", agent_id="ajudante", agent_type="Explore"))
        hook.write_json(hook.config_path(), {})
        self.assertNotIn("Papel", self.opening("startup"))


if __name__ == "__main__":
    unittest.main()
