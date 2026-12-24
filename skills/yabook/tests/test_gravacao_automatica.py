"""Gravação automática do que importa (#968): desligada por padrão, com limite, sem senhas, com ver e apagar."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import yabook_gravacao as gravacao
import yabook_hook as hook
from memory_runtime.core import Vault
from memory_runtime.secrets_filter import MARK, Filter

CHAT = "11111111-1111-4111-8111-%012d"
RULE = "Nos relatórios, prefiro sempre a data por extenso."
# Segredos inventados para o teste; o prefixo é montado aqui para o verificador do Git não estranhar.
SECRETS = {
    "a senha do banco é Girassol22": "Girassol22",
    "a senha do servidor é girassol": "girassol",
    "senha nova Trovao#9 no servidor": "Trovao#9",
    "DB_PASSWORD=abc!defg": "abc!defg",
    "dbPassword: 'xk29fjs'": "xk29fjs",
    "troque a senha para Lua-Cheia7": "Lua-Cheia7",
    "Lampiao77 é a senha do admin": "Lampiao77",
    "usa lampiao como senha": "lampiao",
    "o PIN é 4821": "4821",
    "senha 90817": "90817",
    "o código de verificação é 553201": "553201",
    "chave pix: 8899aabb": "8899aabb",
    "api key = zz9-plural-z": "zz9-plural-z",
    "usuário: fulano.teste e o resto igual": "fulano.teste",
    "conecta em postgres://app:s3gr3do@banco/loja": "s3gr3do",
    "Authorization: Bearer abcdefgh12345678": "abcdefgh12345678",
    "token do bot " + "xoxb-" + "123456789012-abcdef": "123456789012-abcdef",
    "chave " + "AKIA" + "ABCDEFGHIJKLMNOP": "ABCDEFGHIJKLMNOP",
    "ghp_" + "a1B2" * 9: "a1B2a1B2",
    "eyJhbGciOiJI" + ".eyJzdWIiOiIx.assinatura": "eyJzdWIiOiIx",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\nxyz\n-----END RSA PRIVATE KEY-----": "MIIabc",
}


class SecretsTest(unittest.TestCase):
    def test_nenhum_segredo_passa(self):
        for text, secret in SECRETS.items():
            with self.subTest(text):
                self.assertNotIn(secret, Filter().mask(text))
                self.assertTrue(Filter().has_secret(text))

    def test_valor_some_das_outras_falas_e_da_resposta_curta(self):
        secrets = Filter()
        lines = [secrets.mask(line) for line in ("use Girassol22 lá", "a senha é Girassol22", "Qual a senha do outro?", "lua cheia")]
        self.assertEqual(secrets.conversation(lines)[0], "use %s lá" % MARK)
        self.assertEqual(secrets.conversation(lines)[3], MARK)
        self.assertTrue(secrets.has_secret("O servidor aceita girassol22"))

    def test_texto_comum_fica_inteiro(self):
        for text in (RULE, "Nunca grave senhas no repositório", "O limite é de 200000 tokens por dia",
                     "Abrir o card 683 na coluna andamento", "Rodar tests/test_memory.py antes do PR"):
            with self.subTest(text):
                self.assertEqual(Filter().mask(text), text)


class GravacaoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, dict(HOME=str(self.home), USERPROFILE=str(self.home), CLAUDE_CONFIG_DIR=str(self.home / ".claude"),
                                          CODEX_HOME=str(self.home / ".codex"), YABOOK_CONFIG=str(self.home / "cfg/config.json"),
                                          YABOOK_STATE=str(self.home / "sessions"), YABOOK_QUEUE=str(self.home / "queue")))
        env.start(); self.addCleanup(env.stop)
        os.environ.pop(gravacao.GUARD, None)
        disk = patch("os.fsync"); disk.start(); self.addCleanup(disk.stop)  # base descartável: não espera o disco
        self.vault = Vault(self.home / "base"); self.vault.bootstrap("demo")
        self.project = self.home / "projeto"; self.project.mkdir()
        self.config(memory_root=str(self.vault.root), learning=dict(mode="automatic"), projects={str(self.project): ["Demo"]})
        found = patch.object(gravacao, "executable", return_value="modelo"); found.start(); self.addCleanup(found.stop)
        self.chats, self.lessons, self.asked = 0, [], []
        model = patch.object(gravacao, "ask", side_effect=self.model); model.start(); self.addCleanup(model.stop)

    def config(self, **values):
        path = self.home / "cfg/config.json"
        path.parent.mkdir(exist_ok=True)
        current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        path.write_text(json.dumps(dict(current, **values)), encoding="utf-8")

    def model(self, agent, model, request):
        self.asked.append((agent, request))
        return self.lessons, 1000

    def turn_on(self, **options):
        gravacao.turn_on(**options)
        cfg = gravacao.load_config()[gravacao.SECTION]
        self.config(**{gravacao.SECTION: dict(cfg, desde=(gravacao.now() - timedelta(days=1)).isoformat())})

    def chat(self, *texts, hours=2, entry="claude-vscode", number=None):
        """Conversa do Claude cuja última mensagem foi há `hours` horas."""
        self.chats += 1
        moment = datetime.now(timezone.utc) - timedelta(hours=hours)
        path = self.home / ".claude/projects/p" / (CHAT % (number or self.chats) + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            for index, text in enumerate(texts):
                stream.write(json.dumps(dict(type="user", entrypoint=entry, cwd=str(self.project), message=dict(role="user", content=text),
                                             timestamp=(moment + timedelta(seconds=index)).isoformat()), separators=(",", ":")) + "\n")
        os.utime(path, (moment.timestamp(), moment.timestamp()))
        return path

    def lesson(self, **changes):
        return dict(dict(tipo="preferencia", alcance="pessoa", titulo="Data por extenso", conteudo="Escrever a data por extenso nos relatórios.",
                         aplicacao="Ao montar relatório", gatilhos=["formato da data"], fala=1, trecho="prefiro sempre a data por extenso"), **changes)

    def test_desligada_nao_le_conversa_nem_chama_modelo(self):
        self.chat(RULE)
        with patch.object(gravacao, "waiting") as waiting:
            self.assertEqual(gravacao.process()["status"], "desligada")
        waiting.assert_not_called()
        self.assertEqual(self.asked, [])
        self.assertFalse(gravacao.show()["ligada"])

    def test_hook_so_agenda_quando_ligada(self):
        def started(source="startup"):
            with patch.object(hook, "spawn_background") as spawn:
                hook.run(dict(hook_event_name="SessionStart", session_id="s1", cwd=str(self.project), source=source))
            return [call.args[0] for call in spawn.call_args_list if "processar" in call.args[0]]
        self.assertEqual(started(), [])
        self.turn_on()
        self.assertEqual(started()[0][1:], [str(SCRIPTS / "yabook_gravacao.py"), "processar", "--sessao", "s1"])
        self.assertEqual(started("compact"), [])
        with patch.dict(os.environ, {gravacao.GUARD: "1"}):  # a chamada ao modelo não abre outra rodada
            self.assertEqual(started(), [])
            self.assertEqual(gravacao.process()["status"], "desligada")

    def test_grava_uma_vez_com_origem_e_a_pessoa_ve_e_apaga(self):
        self.turn_on(); self.chat(RULE); self.lessons = [self.lesson()]
        self.assertEqual(gravacao.process()["conversas_lidas"], 1)
        gravacao.process()
        self.assertEqual(len(self.asked), 1)
        shown = gravacao.show()
        record = shown["registros"][0]
        self.assertEqual((record["escopo"], record["origem"]["conversation"], record["origem"]["agent"]), ("Pessoa", CHAT % 1, "claude"))
        self.assertIn(record["trecho"], RULE)
        self.assertEqual((shown["gasto_hoje"], shown["licoes"]), (1000, dict(gravada=1)))
        # Um grupo que passou a citar o registro não impede apagar.
        group = dict(title="Relatórios", scope=["Pessoa"], members=[record["id"]], summary="r", summary_sources={record["id"]: 1})
        proposal = self.vault.prepare([dict(collection="groups", id="g", value=group)],
                                      dict(verdict="add", reason="r", utility="u", application="a", evidence_status="e"), "teste")
        self.vault.apply(proposal["id"], proposal["approval_hash"])
        gravacao.delete([record["id"]], "errada")
        self.assertEqual((gravacao.show()["registros"], gravacao.show()["apagadas"]), ([], dict(errada=1)))
        self.assertEqual(self.vault.snapshot()["groups"]["g"]["members"], [])

    def test_so_apaga_o_que_foi_gravado_automaticamente(self):
        with self.assertRaisesRegex(ValueError, "automaticamente"):
            gravacao.delete(["outro"])

    def test_retomada_le_so_a_parte_nova(self):
        self.turn_on(); self.chat(RULE, hours=5); gravacao.process()
        self.chat("Agora outra coisa", hours=3, number=1); gravacao.process()
        self.assertEqual(len(self.asked), 2)
        self.assertNotIn(RULE, self.asked[1][1])

    def test_ficam_de_fora_a_aberta_a_recente_a_automatica_e_a_anterior(self):
        self.turn_on()
        self.chat(RULE)
        self.chat(RULE, hours=0.1)
        self.chat(RULE, entry="sdk-cli")
        self.chat(RULE, hours=48)
        gravacao.process(CHAT % 1)
        self.assertEqual(self.asked, [])

    def test_limite_para_antes_da_chamada_e_mostra_o_motivo(self):
        self.turn_on(limit=500); self.chat(RULE)
        self.assertEqual(gravacao.process()["status"], "parou")
        self.assertEqual(self.asked, [])
        self.assertIn("Limite de gasto do dia: 0 de 500", gravacao.show()["ultima_rodada"]["motivo"])
        gravacao.turn_on(limit=50_000); gravacao.process()
        self.assertEqual(len(self.asked), 1)

    def test_senha_nao_vai_para_o_modelo_nem_para_a_memoria(self):
        self.turn_on(); self.chat("O servidor usa Girassol22", "a senha é Girassol22", RULE)
        self.lessons = [self.lesson(fala=3, conteudo="A senha do servidor é girassol22"), self.lesson(fala=3, titulo="Entrar com GIRASSOL22"),
                        self.lesson(fala=1, trecho="O servidor usa " + MARK)]
        gravacao.process()
        self.assertNotIn("Girassol22", self.asked[0][1])
        self.assertEqual(gravacao.show()["licoes"], dict(com_acesso=3))
        for path in (path for path in self.home.rglob("*") if path.is_file() and ".claude" not in path.parts):
            self.assertNotIn(b"girassol22", path.read_bytes().lower(), path)

    def test_licao_sem_fala_da_pessoa_repetida_ou_sem_projeto_nao_entra(self):
        self.turn_on(); self.chat(RULE)
        same = dict(conteudo="Datas por extenso em relatório.")
        self.lessons = [self.lesson(trecho="frase que ninguém disse"), self.lesson(fala=9), self.lesson(gatilhos=["formato da data no relatório"]),
                        self.lesson(gatilhos=["formato da data no relatório"], **same)]
        gravacao.process()
        self.assertEqual(gravacao.show()["licoes"], dict(sem_prova=2, gravada=1, repetida=1))
        self.config(projects={}); self.chat(RULE)
        self.lessons = [self.lesson(tipo="conhecimento", alcance="projeto", titulo="Outro assunto")]
        gravacao.process()
        self.assertEqual(gravacao.show()["licoes"]["sem_projeto"], 1)
        self.assertEqual(list((self.vault.local / "proposals").glob("*.json")), [])

    def test_falha_nao_segura_as_outras_e_desiste_na_terceira(self):
        self.turn_on(); self.chat("Conversa com defeito", hours=5); self.chat(RULE)
        def model(agent, model, request):
            self.asked.append(request)
            return (None if "defeito" in request else []), 10
        with patch.object(gravacao, "ask", side_effect=model):
            for _ in range(5):
                gravacao.process()
        self.assertEqual(sum("defeito" in request for request in self.asked), 3)
        self.assertEqual(len(self.asked), 4)
        self.assertEqual(gravacao.show()["conversas_sem_resposta_valida"], 1)

    def test_modelo_fora_do_ar_para_e_tenta_na_proxima(self):
        self.turn_on(); self.chat(RULE)
        with patch.object(gravacao, "ask", side_effect=gravacao.Stop("O Claude recusou a chamada: sem login")):
            gravacao.process()
        self.assertIn("sem login", gravacao.show()["ultima_rodada"]["motivo"])
        gravacao.process()
        self.assertEqual(len(self.asked), 1)

    def test_politica_manual_nao_liga(self):
        self.config(learning=dict(mode="manual"))
        with self.assertRaisesRegex(ValueError, "manual"):
            gravacao.turn_on()

    def test_desligar_mantem_registros(self):
        self.turn_on(); self.chat(RULE); self.lessons = [self.lesson()]; gravacao.process()
        gravacao.turn_off()
        self.assertEqual((gravacao.show()["ligada"], len(gravacao.show()["registros"])), (False, 1))


class ModelTest(unittest.TestCase):
    """Formato real das respostas dos dois agentes, sem chamar nenhum."""

    def answer(self, agent, stdout, code=0, output=None):
        def run(command, **options):
            self.assertEqual(options["env"][gravacao.GUARD], "1")
            self.assertEqual(options["stdin"].read(), b"pedido" if agent == "claude" else (gravacao.SYSTEM + "\n\npedido").encode())
            options["stdout"].write(stdout.encode())  # arquivo, e não canal: o Codex real caiu com canal no Windows
            if output is not None:
                Path(command[command.index("-o") + 1]).write_text(output, encoding="utf-8")
            return subprocess.CompletedProcess(command, code)
        with patch.object(gravacao, "executable", return_value="modelo"), patch.object(gravacao.subprocess, "run", side_effect=run):
            return gravacao.ask(agent, None, "pedido")

    def test_claude(self):
        usage = dict(input_tokens=5, cache_creation_input_tokens=10, cache_read_input_tokens=20, output_tokens=3)
        self.assertEqual(self.answer("claude", json.dumps(dict(is_error=False, usage=usage, structured_output=dict(licoes=[])))), ([], 38))
        with self.assertRaisesRegex(gravacao.Stop, "sem login"):
            self.answer("claude", json.dumps(dict(is_error=True, result="sem login")), 1)

    def test_codex(self):
        done = json.dumps(dict(type="turn.completed", usage=dict(input_tokens=30, cached_input_tokens=20, output_tokens=4)))
        self.assertEqual(self.answer("codex", done, output='{"licoes": []}'), ([], 34))
        self.assertEqual(self.answer("codex", done, output="nada"), (None, 34))


if __name__ == "__main__":
    unittest.main()
