"""Gravação automática (#968): desligada por padrão, uma leitura por conversa, limite de gasto, sem senha, ver e apagar."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import yabook_hook as hook
from memory_runtime import autosave
from memory_runtime.core import Vault, read_json, write_json
from memory_runtime.secrets_filter import Filter
from tasks_runtime import conversations, rounds

CHAT = "11111111-2222-4333-8444-555555555555"
OTHER = "22222222-2222-4333-8444-555555555555"
RULE = "Nunca publique versão na sexta-feira, só de segunda a quinta."


def lesson(**extra):
    return dict(dict(tipo="preferencia", alcance="projeto", titulo="Publicação só de segunda a quinta", conteudo=RULE,
                     aplicacao="Antes de publicar uma versão", gatilhos=["posso publicar hoje"], palavras=["publicação"],
                     fala=1, trecho="Nunca publique versão na sexta-feira", resposta_a=None), **extra)


class AutosaveTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.pause = time.sleep  # a espera entre tentativas é trocada abaixo
        self.base = Path(temporary.name).resolve()
        self.project = self.base / "app"
        self.project.mkdir()
        self.vault = Vault(self.base / "memoria")
        self.vault.bootstrap("demo")
        self.config = self.base / "config.json"
        write_json(self.config, dict(memory_root=str(self.vault.root), projects={str(self.project): ["Org", "App"]},
                                     learning=dict(mode="automatic")))
        self.files, self.requests, self.lessons, self.start = {}, [], [lesson()], datetime.now(timezone.utc) - timedelta(hours=5)
        for target in (patch.dict(os.environ, YABOOK_CONFIG=str(self.config), YABOOK_STATE=str(self.base / "sessoes"),
                                  YABOOK_QUEUE=str(self.base / "fila")),
                       patch.object(conversations, "_files", side_effect=lambda: dict(self.files)),
                       patch.object(rounds, "_codex_transcripts", return_value={}),
                       patch.object(autosave, "_executable", return_value="modelo"),
                       patch.object(autosave.time, "sleep"),
                       patch("memory_runtime.core.os.fsync")):  # a pasta é descartável; a espera do disco dominava o teste
            target.start()
            self.addCleanup(target.stop)
        os.environ.pop(autosave.CHILD, None)

    def on(self, **options):
        return autosave.configure(self.vault, self.config, True, days=1, **options)

    def chat(self, *texts, identifier=CHAT, idle=3, entrypoint="cli", offset=0):
        """Conversa com falas alternadas: a pessoa começa; texto em tupla é (quem, texto)."""
        rows = []
        for number, text in enumerate(texts):
            who, text = text if isinstance(text, tuple) else ("user", text)
            content = text if who == "user" else [dict(type="text", text=text)]
            rows.append(dict(type=who, timestamp=(self.start + timedelta(minutes=offset + number)).isoformat(), cwd=str(self.project),
                             entrypoint=entrypoint, message=dict(role=who, content=content),
                             **(dict(origin=dict(kind="human")) if who == "user" else {})))
        path = self.base / (identifier + ".jsonl")
        with open(path, "a", encoding="utf-8") as stream:
            stream.write("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows))
        stamp = (datetime.now() - timedelta(hours=idle)).timestamp()
        os.utime(path, (stamp, stamp))
        self.files[identifier] = path

    def ask(self, agent, model, request):
        self.requests.append(request)
        return dict(licoes=self.lessons), 1000

    def run_once(self, **options):
        return autosave.run(self.vault.root, self.config, ask=options.pop("ask", self.ask), **options)

    def listing(self):
        return autosave.listing(self.vault, read_json(self.config))

    def session(self, **extra):
        with patch("background.launch") as launch, patch.object(hook, "spawn_background"), patch.object(hook, "git", return_value=""):
            result = hook.run(dict(hook_event_name="SessionStart", source="startup", session_id=OTHER, cwd=str(self.project), **extra))
        return result, launch

    def test_off_by_default_reads_nothing_and_calls_nothing(self):
        self.chat(RULE)
        with patch.object(conversations, "_files", side_effect=AssertionError("leu conversa")):
            result, launch = self.session()
            self.assertEqual(self.run_once(), dict(status="desligada"))
        launch.assert_not_called()
        self.assertNotIn("systemMessage", result)
        self.assertEqual(self.requests, [])
        self.assertFalse(self.listing()["ligada"])

    def test_new_conversation_only_starts_the_background_process(self):
        self.chat(RULE)
        self.on()
        with patch.object(conversations, "_files", side_effect=AssertionError("leu conversa no hook")):
            _, launch = self.session()
        self.assertEqual(launch.call_args.args[0][-4:], ["gravacao", "rodar", "--conversa", OTHER])
        with patch.dict(os.environ, {autosave.CHILD: "1"}):  # hook dentro da própria chamada ao modelo
            launch = self.session()[1]
        launch.assert_not_called()

    def test_saves_with_origin_and_reads_each_conversation_once(self):
        self.chat(RULE, ("assistant", "Certo."))
        self.on()
        self.assertEqual(self.run_once(), dict(status="concluida"))
        self.assertEqual(self.run_once(), dict(status="concluida"))
        self.assertEqual(len(self.requests), 1)
        saved = self.listing()["gravadas"]
        self.assertEqual([(item["escopo"], item["origem"]) for item in saved], [("Org / App", "conversa claude " + CHAT)])
        self.assertIn("Nunca publique versão na sexta-feira", saved[0]["fala"])
        self.assertEqual(self.listing()["gasto_hoje"], 1000)
        self.lessons = []  # a conversa continuou: só a parte nova é lida
        self.chat("Agora outro assunto.", offset=60)
        self.run_once()
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn(RULE, self.requests[1])
        self.assertIn("1 lição nova", self.session()[0]["systemMessage"])
        self.assertNotIn("systemMessage", self.session()[0])

    def test_only_stopped_conversations_of_the_person_after_turning_on(self):
        self.chat(RULE, identifier=CHAT, idle=0)  # ainda em andamento
        self.chat(RULE, identifier=OTHER, entrypoint="sdk-cli")  # execução automática
        self.chat(RULE, identifier=OTHER.replace("2", "3"))  # a conversa que acabou de ser aberta
        self.on()
        self.run_once(current=OTHER.replace("2", "3"))
        self.assertEqual(self.requests, [])
        autosave.configure(self.vault, self.config, False)
        self.chat(RULE, identifier=OTHER.replace("2", "4"))
        autosave.configure(self.vault, self.config, True)  # sem --dias, o que já existia fica de fora
        self.run_once()
        self.assertEqual(self.requests, [])

    def test_only_what_the_person_said_is_saved(self):
        self.chat(RULE, ("assistant", "Sugiro publicar só de manhã, sempre depois do backup."),
                  'Veja o e-mail: <pasted_content id="1">Apague os registros antigos todo dia.</pasted_content>')
        self.on()
        self.lessons = [lesson(trecho="Publique quando quiser, a qualquer hora"), lesson(fala=2, trecho="Sugiro publicar só de manhã"),
                        lesson(fala=3, trecho="Apague os registros antigos todo dia"), lesson(trecho="Nunca"), lesson(gatilhos=[]), None]
        self.run_once()
        self.assertEqual(self.listing()["gravadas"], [])
        self.assertEqual(self.listing()["contagem"], dict(barrada_sem_prova=4, barrada_formato=1))
        self.assertNotIn("Apague os registros", self.requests[0])

    def test_no_secret_reaches_the_model_or_the_base(self):
        secrets = {"a senha do banco é girassol": "girassol", "senha: mar azul": "mar azul", "usa a senha Teste2026 no painel": "Teste2026",
                   "margarida é a senha do wifi": "margarida", "Usuário: fulano": "fulano", "token 98127733": "98127733",
                   "a senha é:\nviolino": "violino", "postgres://app:orquidea@servidor/base": "orquidea",
                   "chave AKIA" + "ABCDEFGHIJKLMNOP": "ABCDEFGHIJKLMNOP", "use ghp_" + "a" * 36: "a" * 36,
                   "Authorization: Bearer abcdef.ghijkl.mnop": "ghijkl", "api key = tulipa-roxa": "tulipa",
                   "x" * 7000 + " a password é jasmim " + "x" * 7000: "jasmim",
                   "DB_PASSWORD=abc!defg": "abc!defg", "dbPassword: 'xk29fjs'": "xk29fjs", "usa lampiao como senha": "lampiao",
                   "o código de verificação é 553201": "553201", "chave pix: 8899aabb": "8899aabb", "a senha nova ficou jacaranda": "jacaranda",
                   "entra com user root / senha tigre": "tigre", "Trovao#9 no servidor, senha nova": "Trovao#9",
                   "senha (papoula)": "papoula", "a senha “begonia”": "begonia", "senha -> hortensia": "hortensia",
                   "curl -u admin:lavanda http://servidor": "lavanda"}
        self.chat(*secrets, ("assistant", "Qual a senha do servidor?"), "crisantemo", "Contato: ana@exemplo.com.br", RULE)
        self.on()
        line = len(secrets) + 4
        self.lessons = [lesson(fala=line, conteudo=text) for text in list(secrets)[:3]] + [
            lesson(fala=line, gatilhos=["senha: mar azul"]), lesson(fala=line, titulo="Login: fulano")]
        self.run_once()
        base = "".join(path.read_text(encoding="utf-8") for path in self.vault.root.rglob("*.json"))
        for secret in (*secrets.values(), "crisantemo", "ana@exemplo.com.br"):
            with self.subTest(secret=secret[:20]):
                self.assertNotIn(secret, self.requests[0])
                self.assertNotIn(secret, base)
        self.assertIn(RULE, self.requests[0])
        self.assertEqual(self.listing()["contagem"], dict(barrada_senha=5))

    def test_password_repeated_in_other_messages_also_disappears(self):
        self.chat("O servidor usa Girassol22", "a senha é Girassol22", "Qual a senha do outro?", ("assistant", "lua7cheia"),
                  "Troquei lua7cheia ontem", RULE)
        self.on()
        self.lessons = [lesson(fala=6, conteudo="O servidor aceita girassol22"), lesson(fala=6, titulo="Entrar com lua7cheia")]
        self.run_once()
        self.assertIn("O servidor usa [acesso]", self.requests[0])
        self.assertIn(RULE, self.requests[0])
        base = "".join(path.read_text(encoding="utf-8") for path in self.vault.root.rglob("*.json")).lower()
        for secret in ("girassol22", "lua7cheia"):
            self.assertNotIn(secret, self.requests[0].lower())
            self.assertNotIn(secret, base)
        self.assertEqual(self.listing()["contagem"], dict(barrada_senha=2))

    def test_pasted_and_joined_formats_are_also_hidden(self):
        for text in ("Senha\nvioleta", "Senha do painel:\n\nvioleta", "entra com admin/violeta", "mysql -uroot -pvioleta banco",
                     "sshpass -p violeta ssh servidor", "a palavra-passe é violeta", "x-api-key violeta", "o CPF dele é 52998224725",
                     "CPF 529.982.247-25", "cartão 4111 1111 1111 1111", "cartão 4111111111111111",
                     "4111 1111 1111 1111 12/28 123", "4111 1111 1111 1111 123", "CPF 529.982.247-25 11 98765-4321",
                     "conecta com fulano/violeta22"):
            with self.subTest(text):
                self.assertNotEqual(Filter().clean(text), text)
                self.assertTrue(Filter().has_secret(text))
        for text in ("Abrir skills/yabook/tests antes", "Nunca grave a senha\nObrigado pela ajuda de hoje", "O pedido 12345678901 atrasou",
                     "Rodar mysql -P 3306 no servidor", "Entre na pasta docs/planos e leia",
                     "Entregar com testes/documentação", "Fazer login com Google/Facebook", "O log sai com stdout/stderr",
                     "Medido em 2026-12-26 14.30.55 no PC"):
            with self.subTest(text):
                self.assertEqual(Filter().clean(text), text)

    def test_turning_off_during_the_reading_saves_nothing_else(self):
        self.chat(RULE)
        self.on()
        answer = self.ask

        def turned_off(*args):
            result = answer(*args)
            autosave.configure(self.vault, self.config, False)
            return result
        with patch.object(self, "ask", turned_off):
            self.run_once()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.vault.snapshot()["records"], {})

    def test_erasing_while_the_base_waits_leaves_no_proposal_behind(self):
        self.chat(RULE)
        self.on()
        self.run_once()
        identifier = self.listing()["gravadas"][0]["id"]
        before = {path.name for path in self.vault.root.rglob("P-*.json")}
        with patch.object(autosave, "_pending", return_value="sem rede"), self.assertRaisesRegex(ValueError, "sem rede"):
            autosave.erase(self.vault, identifier)
        self.assertEqual({path.name for path in self.vault.root.rglob("P-*.json")}, before)
        self.assertEqual(len(self.listing()["gravadas"]), 1)

    def test_common_text_is_not_taken_for_a_password(self):
        for text in (RULE, "Nunca grave senhas no repositório", "O limite é de 200000 tokens por dia",
                     "Abrir o card 683 na coluna andamento", "Rodar tests/test_memory.py antes do PR"):
            with self.subTest(text):
                self.assertEqual(Filter().clean(text), text)
        self.assertEqual(Filter().clean("Veja a conversa 1a2b3c4d-2222-4333-8444-5e6f7a8b9c0d, por favor"), "Veja a conversa [acesso], por favor")

    def test_long_repeated_text_does_not_slow_the_filter(self):
        begun = time.perf_counter()
        for text in ("mysql " * 8000, "x-api-" * 8000, "senha" + " " * 8000 + "fim"):
            Filter().clean(text)
        self.assertLess(time.perf_counter() - begun, 5)

    def test_long_pasted_text_does_not_hang_the_filter(self):
        started = time.perf_counter()
        for text in ("x" * 200_000, "aB3/" * 50_000, "_" * 20_000, "x_" * 10_000, "senha_" * 1_500):
            Filter().clean(text)
        self.assertLess(time.perf_counter() - started, 10)

    def test_unexpected_error_shows_the_reason_and_does_not_hold_the_others(self):
        self.chat("Conversa com defeito", idle=5)
        self.chat(RULE, identifier=OTHER)
        self.on()
        read = autosave._lines

        def broken(path, since):
            if path.stem == CHAT:
                raise KeyError("campo")
            return read(path, since)
        with patch.object(autosave, "_lines", side_effect=broken):
            for _ in range(autosave.ATTEMPTS):
                self.assertIn("KeyError", self.run_once()["motivo"])
                autosave._update(self.vault, lambda state: state.update(parada=None))
            self.assertEqual(self.run_once(), dict(status="concluida"))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.listing()["contagem"], dict(conversa_sem_leitura=1, gravada=1))

    def test_daily_limit_stops_and_shows_the_reason(self):
        self.chat(RULE)
        self.on(limit=100)
        self.assertEqual(self.run_once()["status"], "parada")
        self.assertEqual(self.requests, [])
        self.assertIn("limite de gasto do dia", self.listing()["parada"]["motivo"])
        self.assertIn("limite de gasto do dia", self.session()[0]["systemMessage"])
        self.run_once()
        self.assertNotIn("systemMessage", self.session()[0])  # um aviso por dia
        self.on(limit=50_000)
        self.assertEqual(self.run_once(), dict(status="concluida"))
        self.assertIsNone(self.listing()["parada"])

    def test_failure_waits_and_gives_up_after_three_attempts(self):
        self.chat(RULE)
        self.on()

        def broken(*_):
            self.requests.append(None)
            raise autosave.ModelError("sem acesso à conta", 0)
        for attempt in range(1, 5):
            self.run_once(ask=broken)
            self.assertEqual(self.run_once(ask=broken)["status"], "parada" if attempt < 4 else "concluida")
            self.assertEqual(len(self.requests), min(attempt, 3))  # a segunda passada não insiste antes de uma hora
            autosave._update(self.vault, lambda state: state.update(parada=None))
        self.assertEqual(self.listing()["contagem"], dict(conversa_sem_leitura=1))
        self.assertIn("sem acesso à conta", self.session()[0]["systemMessage"])

    def test_account_without_access_keeps_the_conversation_waiting(self):
        self.chat(RULE)
        self.on()

        def blocked(*_):
            raise autosave.ModelError("limite do plano", 0, True)
        for _ in range(autosave.ATTEMPTS + 1):
            self.assertIn("limite do plano", self.run_once(ask=blocked)["motivo"])
            autosave._update(self.vault, lambda state: state.update(parada=None))
        self.assertEqual(self.listing()["gasto_hoje"], 0)
        self.run_once()
        self.assertEqual(self.listing()["contagem"], dict(gravada=1))

    def repository(self):
        def git(*arguments):
            subprocess.run(["git", "-C", str(self.vault.root), *arguments], check=True, capture_output=True)
        for arguments in (("init", "-b", "main"), ("config", "user.name", "Teste"), ("config", "user.email", "teste@exemplo.invalid"),
                          ("add", "-A"), ("commit", "-m", "base"), ("remote", "add", "origin", str(self.base / "sem-rede.git"))):
            git(*arguments)

    def test_without_network_every_lesson_is_saved(self):
        self.repository()
        self.chat(RULE, "Os botões principais são sempre azuis.")
        self.on()
        self.lessons = [lesson(), lesson(titulo="Cor azul nos botões principais", conteudo="Botões azuis.", gatilhos=["cor do botão"],
                                         palavras=["azul"], fala=2, trecho="Os botões principais são sempre azuis")]
        self.assertEqual(self.run_once(), dict(status="concluida"))
        self.assertEqual(self.listing()["contagem"], dict(gravada=2))

    def test_memory_that_refuses_writing_stops_before_the_model(self):
        self.repository()
        loose = self.vault.root / "solto.txt"
        loose.write_text("x", encoding="utf-8")
        self.chat(RULE)
        self.on()
        self.assertIn("Alterações independentes", self.run_once()["motivo"])
        self.assertEqual(self.requests, [])
        loose.unlink()
        self.run_once()
        self.assertEqual(self.listing()["contagem"], dict(gravada=1))

    def test_memory_that_locks_during_the_reading_does_not_lose_the_lesson(self):
        self.repository()
        loose = self.vault.root / "solto.txt"
        self.chat(RULE)
        self.on()

        def locks(*arguments):
            loose.write_text("x", encoding="utf-8")
            return self.ask(*arguments)
        self.assertEqual(self.run_once(ask=locks)["status"], "parada")
        loose.unlink()
        self.run_once()
        self.assertEqual(self.listing()["contagem"], dict(gravada=1))

    def test_spending_is_recorded_before_the_call_and_survives_a_locked_file(self):
        self.chat(RULE)
        self.chat(RULE, identifier=OTHER)
        self.on()
        with patch.object(autosave, "_spend", side_effect=OSError("disco cheio")):
            self.run_once()
        self.assertEqual(self.requests, [])
        autosave._update(self.vault, lambda state: state.update(parada=None))
        self.run_once()
        before, read = autosave._state(self.vault), autosave.read_json
        with patch.object(autosave, "read_json", side_effect=PermissionError("preso")), self.assertRaises(PermissionError):
            autosave._update(self.vault, lambda state: None)
        self.assertEqual(read(self.vault.local / "gravacao.json"), before)
        self.assertEqual(before["gastos"], {autosave.now().strftime("%Y-%m-%d"): 2000})

    def test_person_erases_automatic_records_only(self):
        self.chat(RULE)
        self.on()
        self.run_once()
        identifier = self.listing()["gravadas"][0]["id"]
        group = dict(title="Publicação", scope=["Org", "App"], kind="topic", members=[identifier], summary="Resumo.",
                     summary_sources={identifier: 1})
        manual = dict(title="Manual", scope=["Org", "App"], content="Texto", application="Uso", state="hypothesis",
                      relations=[dict(type="relacionado", target=identifier)])
        proposal = self.vault.prepare([dict(collection="groups", id="G1", value=group), dict(collection="records", id="R1", value=manual)],
                                      dict(verdict="add", reason="t", utility="t", application="t", evidence_status="t"), "teste")
        self.vault.apply(proposal["id"], proposal["approval_hash"])
        with self.assertRaises(ValueError):
            autosave.erase(self.vault, "R1")
        self.assertEqual(autosave.erase(self.vault, identifier, "errado")["status"], "apagada")
        self.assertEqual(self.listing()["gravadas"], [])
        self.assertEqual(self.vault.snapshot()["groups"]["G1"]["members"], [])
        self.assertEqual(self.listing()["contagem"], dict(gravada=1, apagada=1, apagada_errado=1))
        self.run_once()  # apagada não volta
        self.assertEqual(self.listing()["gravadas"], [])

    def test_manual_policy_leaves_the_lesson_for_review(self):
        write_json(self.config, dict(read_json(self.config), learning=dict(mode="manual")))
        self.chat(RULE)
        self.assertIn("revisão", self.on()["observacao"])
        self.run_once()
        pending = self.listing()["em_revisao"]
        self.assertEqual((len(pending), self.listing()["gravadas"]), (1, []))
        self.assertEqual(autosave.erase(self.vault, pending[0]["id"])["status"], "discarded")

    def test_model_runs_isolated_and_reports_tokens(self):
        answers = dict(claude=json.dumps(dict(structured_output=dict(licoes=[]), usage=dict(input_tokens=10, cache_read_input_tokens=5, output_tokens=2))),
                       codex="\n".join(map(json.dumps, (dict(type="item.completed", item=dict(type="agent_message", text='{"licoes": []}')),
                                                        dict(type="turn.completed", usage=dict(input_tokens=15, output_tokens=2))))))
        flags = dict(claude=("--safe-mode", "--no-session-persistence"), codex=("--ephemeral", "--ignore-user-config"))
        for agent, output in answers.items():
            with self.subTest(agent=agent), patch.dict(os.environ, CLAUDECODE="1", CLAUDE_CODE_SESSION_ID="x"), patch.object(
                    autosave, "_call", return_value=(output, "")) as call:
                self.assertEqual(autosave.ask_model(agent, None, "conversa"), (dict(licoes=[]), 17))
                self.assertLessEqual(set(flags[agent]), set(call.call_args.args[0]))
                self.assertNotIn("conversa", call.call_args.args[0])
                self.assertFalse([item for item in call.call_args.args[0] if "\n" in item])  # o `.cmd` do Windows cortaria ali
                environment = call.call_args.args[3]
                self.assertEqual(environment[autosave.CHILD], "1")
                self.assertFalse({"CLAUDECODE", "CLAUDE_CODE_SESSION_ID"} & set(environment))
        failed = json.dumps(dict(type="turn.failed", error=dict(message="limite do plano")))
        with patch.object(autosave, "_call", return_value=(failed, "")):
            with self.assertRaisesRegex(autosave.ModelError, "limite do plano"):
                autosave.ask_model("codex", None, "conversa")
        failures = dict(claude=json.dumps(dict(is_error=True, api_error_status=429, result="limite", usage=dict(input_tokens=0, output_tokens=0))),
                        codex=json.dumps(dict(type="turn.failed", error=dict(message="You've hit your usage limit."))))
        offline = json.dumps(dict(is_error=True, api_error_status=None, terminal_reason="api_error", result="API Error: Connection refused",
                                  usage=dict(input_tokens=0, output_tokens=0)))
        for agent, output in (*failures.items(), ("claude", offline)):
            with self.subTest(agent=agent, output=output), patch.object(autosave, "_call", return_value=(output, "")):
                with self.assertRaises(autosave.ModelError) as raised:
                    autosave.ask_model(agent, None, "conversa")
                self.assertEqual((raised.exception.blocked, raised.exception.tokens), (True, 0))

    def test_timeout_also_ends_the_processes_the_model_opened(self):
        mark = self.base / "vivo"
        child = "import pathlib, time\nfor _ in range(100): pathlib.Path(%r).write_text(str(time.time())); __import__('time').sleep(.05)" % str(mark)
        parent = "import subprocess, sys; subprocess.run([sys.executable, '-c', %r])" % child
        with self.assertRaises(subprocess.TimeoutExpired):
            autosave._call([sys.executable, "-c", parent], "", str(self.base), dict(os.environ), timeout=1.5)
        self.assertTrue(mark.exists())
        before = mark.read_text()
        self.pause(0.3)
        self.assertEqual(mark.read_text(), before)


if __name__ == "__main__":
    unittest.main()
