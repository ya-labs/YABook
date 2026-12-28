"""`lembrar`: uma memória com um comando, pelas mesmas regras do `learn`."""
import argparse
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
sys.path.insert(0, str(SCRIPTS))
import yabook_memory
from memory_runtime import lembrar
from memory_runtime.core import Vault, write_json
from memory_runtime.lote import EXAMPLE

CLI = str(SCRIPTS / "yabook_memory.py")
FACT = ["--titulo", "Arquivo da Aurora traz caixas de 12", "--texto", "No arquivo da Aurora a quantidade vem em caixas de 12, não em unidades.",
        "--quando", "Ao ler pedido da Aurora", "--frase", "quantidade da Aurora veio errada", "--frase", "pedido com caixa fechada",
        "--frase", "estoque doze vezes menor"]
OTHERS = ["--frase", "não conecta", "--frase", "qual porta uso", "--frase", "banco recusou"]
TOLD = FACT + ["--origem", "pessoa"]
ID = "kn-arquivo-da-aurora-traz-caixas-de-12"
ASSESSMENT = {key: "teste" for key in ("reason", "utility", "application", "evidence_status")} | {"verdict": "update"}


class LembrarTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.project = self.home / "loja"; self.project.mkdir()
        self.vault = Vault(self.home / "memoria"); self.vault.bootstrap("teste")
        self.config = self.home / "config.json"
        self.configure()
        self.env = dict(os.environ, YABOOK_CONFIG=str(self.config), YABOOK_QUEUE=str(self.home / "fila"), CLAUDECODE="1")

    def configure(self, mode="automatic", projects=None):
        write_json(self.config, dict(memory_root=str(self.vault.root), learning=dict(mode=mode),
                                     projects={str(self.project): ["Rede", "Loja"]} if projects is None else projects))

    def cli(self, *args, folder=None):
        result = subprocess.run([sys.executable, "-B", CLI, "lembrar", *args], capture_output=True, text=True,
                                encoding="utf-8", env=self.env, cwd=folder or self.project)
        self.assertEqual(result.stderr, "")
        return result.returncode, result.stdout.strip()

    def records(self):
        return Vault(self.vault.root).snapshot()["records"]

    def test_one_command_saves_the_complete_record(self):
        code, answer = self.cli(*TOLD, "--palavra", "le_pedido")
        self.assertEqual((code, answer), (0, "Memória atualizada: Arquivo da Aurora traz caixas de 12 (kn-arquivo-da-aurora-traz-caixas-de-12)\n"
                                             "Gravada só neste PC, em " + self.vault.root.as_posix()))
        record = self.records()["kn-arquivo-da-aurora-traz-caixas-de-12"]
        self.assertEqual((record["scope"], record["kind"], record["state"]), (["Rede", "Loja"], "knowledge", "confirmed"))
        self.assertEqual((record["triggers"], record["keywords"]), (["quantidade da Aurora veio errada", "pedido com caixa fechada", "estoque doze vezes menor"], ["le_pedido"]))
        self.assertEqual((record["evidence"][0]["type"], record["evidence"][0]["level"]), ("conversation", "statement"))
        history = json.loads(next((self.vault.root / "history").glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual((history["actor"], history["assessment"]["learning"]["source"]), ("claude", "user_statement"))

    def test_evidence_follows_the_origin(self):
        (self.project / "envio.py").write_text("x", encoding="utf-8")
        self.cli(*FACT, "--origem", "envio.py:1")
        self.cli("--titulo", "Porta do banco", "--texto", "O serviço escuta na 5433.", "--quando", "Ao conectar",
                 *OTHERS, "--origem", "netstat na máquina de teste")
        sources = {json.loads(f.read_text(encoding="utf-8"))["assessment"]["learning"]["source"] for f in (self.vault.root / "history").glob("*.json")}
        self.assertEqual(sources, {"development"})
        levels = {i: r["evidence"][0]["level"] for i, r in self.records().items()}
        self.assertEqual(levels, {"kn-arquivo-da-aurora-traz-caixas-de-12": "static", "kn-porta-do-banco": "reported"})

    def test_repeated_fact_is_not_saved_twice(self):
        self.cli(*TOLD)
        self.assertEqual(self.cli(*TOLD), (0, "Nada gravado: kn-arquivo-da-aurora-traz-caixas-de-12 já diz isso."))
        self.assertEqual(len(self.records()), 1)

    def test_fact_that_contradicts_another_shows_it_and_the_way_out(self):
        asks = ["--frase", "qual é a homologação", "--frase", "publicar para conferir", "--frase", "endereço do ambiente"]
        self.cli("--titulo", "Servidor de homologação", "--texto", "A homologação fica no loja-hml-2.", "--quando", "Ao publicar",
                 *asks, "--origem", "pessoa")
        new = ["--titulo", "Homologação mudou", "--texto", "O servidor de homologação é o loja-hml-5; o loja-hml-2 foi desligado.",
               "--quando", "Ao publicar", *asks[2:], "--frase", "onde testar", "--origem", "pessoa"]
        code, answer = self.cli(*new)
        self.assertEqual(code, 0)
        self.assertIn("A homologação fica no loja-hml-2.", answer)
        self.assertIn("lembrar --id kn-servidor-de-homologacao --revisao 1 --texto '...' --origem 'pessoa'", answer)
        self.assertIn("--outro-assunto kn-servidor-de-homologacao", answer)
        self.assertIn("- kn-servidor-de-homologacao (revisão 1): Servidor de homologação", answer)
        self.assertEqual(len(self.records()), 1)
        code, answer = self.cli("--id", "kn-servidor-de-homologacao", "--revisao", "1", "--texto", "A homologação é o loja-hml-5.",
                                "--frase", "onde testar", "--origem", "pessoa")
        record = self.records()["kn-servidor-de-homologacao"]
        self.assertTrue(answer.startswith("Memória atualizada: "), answer)
        self.assertEqual((record["content"], record["triggers"]), ("A homologação é o loja-hml-5.", ["qual é a homologação", "publicar para conferir", "endereço do ambiente", "onde testar"]))
        self.assertEqual(record["title"], "Servidor de homologação")

    def test_other_subject_is_saved_after_reading_and_conflict_goes_to_review(self):
        self.cli(*TOLD)
        near = ["--titulo", "Arquivo da Boreal traz caixas de 6", "--texto", "No arquivo da Boreal a quantidade vem em caixas de 6, não em unidades.",
                "--quando", "Ao ler pedido da Boreal", "--frase", "quantidade da Boreal veio errada",
                "--frase", "pedido com meia caixa", "--frase", "estoque seis vezes menor", "--origem", "pessoa"]
        self.assertIn("Nada gravado", self.cli(*near)[1])
        self.assertIn("ficou para revisão", self.cli(*near, "--outro-assunto", "kn-arquivo-da-aurora-traz-caixas-de-12",
                                                     "--conflito", "a pessoa disse 6 e depois 12")[1])
        self.assertEqual(len(self.records()), 1)
        self.assertIn("Memória atualizada", self.cli(*near, "--outro-assunto", "kn-arquivo-da-aurora-traz-caixas-de-12")[1])

    def test_secret_is_refused_without_repeating_it(self):
        token = "ghp_" + "a1B2" * 8
        for text in ("O token é " + token, "A senha do banco é tigre123"):
            code, answer = self.cli(*TOLD[:3], text, *TOLD[4:])
            self.assertEqual(code, 1)
            self.assertIn("--texto parece ter senha", answer)
            self.assertNotIn(text.split()[-1], answer)
        self.assertEqual(self.records(), {})

    def test_customer_data_is_refused_without_repeating_it(self):
        for kind, data in (("CNPJ", "11.222.333/0001-81"), ("CPF", "529.982.247-25"), ("e-mail", "compras@lojainventada.com.br"),
                           ("telefone", "(16) 98877-6655")):
            for index, option in ((3, "--texto"), (1, "--titulo"), (7, "--frase")):
                command = list(TOLD); command[index] += " " + data
                code, answer = self.cli(*command)
                self.assertEqual((code, self.records()), (1, {}), (kind, option))
                self.assertIn("%s em %s não entra na memória" % (kind, option), answer)
                self.assertNotIn(data[:8], answer)

    def test_value_made_only_of_letters_is_refused_and_the_answer_teaches_the_safe_form(self):
        for text in ("A senha do banco é guardada no cofre tigrebranco", "A senha é definida como tigrebranco",
                     "A senha foi trocada por tigrebranco", "O token é passado como abcdefghijkl"):
            code, answer = self.cli(*TOLD[:3], text, *TOLD[4:])
            self.assertEqual((code, self.records()), (1, {}), text)
            self.assertNotIn(text.split()[-1], answer)
        safe = answer.split('como em "')[1].split('"')[0]
        self.assertFalse(any(word in safe for word in ("senha", "chave", "token")))
        self.assertIn("Memória atualizada", self.cli(*TOLD[:3], safe, *TOLD[4:])[1])

    def test_secret_split_between_fields_names_them_and_leaves_common_records_alone(self):
        pairs = lambda texts, keys=(): lembrar.split_secret([(str(n), text) for n, text in enumerate(texts)], [("palavra", key) for key in keys])
        self.assertEqual(pairs(["Senha do banco", "Ao conectar", "tigre123"]), ("0", "2"))
        self.assertEqual(pairs(["tigre@branco", "a senha do banco"]), ("1", "0"))
        self.assertEqual(pairs(["Chave da API do frete", "Ver"], ["FRT-TESTE-88213"]), ("0", "palavra"))
        example = EXAMPLE["changes"][0]["value"]  # registro comum sobre token
        for texts, keys in (([example["title"], example["content"], *example["triggers"]], example["keywords"]), (["PIN do aplicativo", "bloqueou"], []),
                            (["Login pede senha de novo", "volta para a tela inicial"], []), (["Senha com acento falha", "erro 1045"], ["5433"]), (["Servidor", "loja-hml-2"], [])):
            self.assertIsNone(pairs(texts, keys), texts)
        code, answer = self.cli("--titulo", "Senha do banco", "--texto", "tigre123", *TOLD[4:])
        self.assertEqual((code, self.records()), (1, {}))
        self.assertIn("--titulo e --texto, juntos: parece ter senha", answer)
        self.assertNotIn("tigre123", answer)
        self.cli(*TOLD)  # num registro que já existe, o valor novo é lido junto com o que está gravado
        self.assertIn("Memória atualizada", self.cli("--id", ID, "--revisao", "1", "--titulo", "Senha da Aurora", "--origem", "pessoa")[1])
        self.assertIn("--titulo e --palavra, juntos", self.cli("--id", ID, "--palavra", "tigre123")[1])

    def test_secret_in_actor_conflict_or_origin_is_refused(self):
        token = "ghp_" + "a1B2" * 8
        for option in ("--actor", "--conflito", "--origem"):
            code, answer = self.cli(*FACT, *([] if option == "--origem" else ["--origem", "pessoa"]), option, token)
            self.assertEqual((code, self.records()), (1, {}), option)
            self.assertIn(option + " parece ter senha", answer)
            self.assertNotIn(token, answer)
        self.assertIn("--origem parece ter senha", self.cli(*FACT, "--origem", "senha: tigre")[1])
        commit = "commit 1f0c9d2ab4e8573610fedcba98765432100abcde"  # código longo em --origem é commit
        self.assertIn("Memória atualizada", self.cli(*FACT, "--origem", commit)[1])

    def test_id_does_not_change_kind_or_reach(self):
        self.cli(*TOLD)
        for option in (["--tipo", "procedimento"], ["--projeto"], ["--sempre"]):
            self.assertIn("tipo e alcance não mudam por aqui", self.cli("--id", ID, "--frase", "outra", *option)[1])
        self.assertIn("informe o que muda", self.cli("--id", ID)[1])
        self.assertEqual(self.records()[ID]["revision"], 1)

    def test_recent_failure_goes_only_with_what_the_work_found(self):
        parser = argparse.ArgumentParser(); lembrar.add_arguments(parser)
        parser.set_defaults(config=str(self.config), workspace=str(self.project), actor="teste")
        with patch.object(lembrar, "attach_recent_failure", side_effect=lambda vault, payload, result, *_, **__: dict(result, erro_nao_anexado="falhou assim")) as attach:
            self.assertNotIn("falhou assim", lembrar.remember(self.vault, parser.parse_args(TOLD), "lembrar")[0])
            attach.assert_not_called()
            port = ["--titulo", "Porta do banco", "--texto", "O serviço escuta na 5433.", "--quando", "Ao conectar", *OTHERS, "--origem", "netstat"]
            self.assertIn("falhou assim", lembrar.remember(self.vault, parser.parse_args(port), "lembrar")[0])

    def test_ids_must_exist_and_are_not_repeated(self):
        for option in ("--outro-assunto", "--id"):
            code, answer = self.cli(*TOLD, option, "tigrebranco")
            self.assertEqual((code, self.records()), (1, {}))
            self.assertIn(option, answer)
            self.assertNotIn("tigrebranco", answer)

    def during(self, change, *args):
        """Roda o comando com a trava de escrita ocupada, muda a base e só então solta."""
        vault = Vault(self.vault.root)
        with vault.writing():
            process = subprocess.Popen([sys.executable, "-B", CLI, "lembrar", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       env=self.env, cwd=self.project)
            time.sleep(3)  # o comando já teria lido a base
            self.assertIsNone(process.poll())
            change(vault)
        return process.communicate(timeout=60)[0].decode("utf-8")

    def replace(self, vault, **fields):
        old = vault.snapshot()["records"].get(ID, {})
        value = dict({k: v for k, v in old.items() if k not in ("id", "revision", "origin")}, **fields)
        proposal = vault.prepare([dict(collection="records", id=ID, value=value)], ASSESSMENT, "outro")
        vault.apply(proposal["id"], proposal["approval_hash"])

    def test_change_made_while_the_command_waits_is_not_lost(self):
        self.cli(*TOLD)
        text = "A Aurora mudou para caixas de 24."
        answer = self.during(lambda vault: self.replace(vault, content=text), "--id", ID, "--frase", "caixa nova da Aurora")
        self.assertIn("Memória atualizada", answer)
        record = self.records()[ID]
        self.assertEqual((record["content"], record["triggers"][-1]), (text, "caixa nova da Aurora"))
        answer = self.during(lambda vault: self.replace(vault, content="Agora são 36."), "--id", ID, "--revisao", str(record["revision"]),
                             "--texto", "São caixas de 48.", "--origem", "pessoa")
        self.assertIn("o registro mudou depois da sua leitura", answer)
        self.assertIn("Agora são 36.", answer)
        self.assertEqual(self.records()[ID]["content"], "Agora são 36.")

    def test_new_record_sees_the_one_saved_while_it_waited(self):
        new = dict(title=FACT[1], scope=["Rede", "Loja"], kind="knowledge", state="confirmed", content="Na Aurora, a quantidade do arquivo é por caixa de 12.",
                   application="Ao ler", triggers=["Aurora"], evidence=[dict(type="conversation", ref="conversa", level="statement")])
        answer = self.during(lambda vault: self.replace(vault, **new), *TOLD)
        self.assertIn("a base já fala disso", answer)
        self.assertEqual([r["content"] for r in self.records().values()], [new["content"]])

    def test_replacing_needs_the_revision_that_was_read(self):
        self.cli(*TOLD)
        for option in ("--texto", "--titulo", "--quando"):
            code, answer = self.cli("--id", ID, option, "Caixas de 24", "--origem", "pessoa")
            self.assertEqual(code, 1)
            self.assertIn("--id %s --revisao 1" % ID, answer)
            self.assertIn("Falta --origem", self.cli("--id", ID, "--revisao", "1", option, "Caixas de 24")[1])
        self.assertEqual(self.records()[ID]["revision"], 1)

    def test_archived_record_neither_blocks_nor_is_changed(self):
        self.cli(*TOLD)
        self.replace(self.vault, state="archived")
        self.assertIn("está arquivado", self.cli("--id", ID, "--frase", "caixa nova")[1])
        self.assertIn("ficou para revisão", self.cli(*TOLD)[1])  # texto igual ao do arquivado: decide a pessoa
        near = [*TOLD[:3], "Na Aurora a quantidade do arquivo vem em caixas de 24, não em unidades.", *TOLD[4:]]
        self.assertIn("Memória atualizada", self.cli(*near)[1])

    def test_same_fact_in_other_words_is_found_by_the_text(self):
        self.cli("--titulo", "Servidores da loja", "--texto", "A homologação da loja fica na máquina loja-hml-2.", "--quando", "Ao publicar",
                 "--frase", "onde testar", "--frase", "endereço do ambiente", "--frase", "publicar antes", "--origem", "pessoa")
        new = ["--titulo", "Troca de máquina", "--texto", "A homologação da loja saiu da loja-hml-2 e foi para a máquina loja-hml-5.", "--quando", "Ao subir versão",
               "--frase", "subir versão", "--frase", "onde testar", "--frase", "conferir", "--origem", "pessoa"]
        with patch.object(lembrar, "learn", side_effect=AssertionError("achado antes do learn")):
            args = argparse.ArgumentParser(); lembrar.add_arguments(args)
            args.set_defaults(config=str(self.config), workspace=str(self.project), actor="teste")
            self.assertIn("kn-servidores-da-loja", lembrar.remember(self.vault, args.parse_args(new), "lembrar")[0])

    def test_neighbour_project_is_not_shown_and_repetition_in_another_scope_is(self):
        other = self.home / "outra"; other.mkdir()
        self.configure(projects={str(self.project): ["Rede", "Loja"], str(other): ["Rede", "Site"]})
        base = dict(title="x", content=TOLD[3], triggers=[])
        neighbour = {"kn-a": dict(base, scope=["Rede", "Site"])}
        self.assertEqual(lembrar.related(neighbour, dict(base, scope=["Rede", "Loja"])), [])
        self.assertEqual(lembrar.related({"kn-a": dict(base, scope=["Rede"])}, dict(base, scope=["Rede", "Loja"])), ["kn-a"])
        self.cli(*TOLD, folder=other)
        answer = self.cli(*TOLD)[1]  # quem recusa aqui é o `learn`, pelo título e pelas frases
        self.assertIn("a base já fala disso", answer)
        self.assertIn(TOLD[3], answer)
        self.assertEqual(len(self.records()), 1)

    def test_always_asks_for_phrases_in_plain_words_unless_it_is_a_preference(self):
        rule = ["--titulo", "Resposta curta", "--texto", "Responder curto.", "--quando", "Ao responder", "--origem", "pessoa", "--sempre"]
        self.assertIn("Falta --frase (como a pessoa perguntaria", self.cli(*rule)[1])
        self.assertIn("Memória atualizada", self.cli(*rule, "--tipo", "preferencia")[1])

    def test_root_is_optional_only_here_and_a_broken_config_is_one_line(self):
        self.assertEqual(yabook_memory.WRITES_CONFIGURED, {"lembrar"})
        self.assertFalse(yabook_memory.WRITES_CONFIGURED & (yabook_memory.BASE_READS | yabook_memory.BASE_WRITES | yabook_memory.NO_BASE))
        before = sorted(self.home.rglob("*"))
        for text in ("[]", "null", '{"memory_root": 7}', "{quebrado", "{}", *(json.dumps({"memory_root": str(self.vault.root), name: []}) for name in ("learning", "projects")), json.dumps(dict(memory_root=str(self.home / "sumiu")))):
            with self.subTest(text):
                self.config.write_text(text, encoding="utf-8")
                code, answer = self.cli(*TOLD)
                self.assertEqual((code, len(answer.splitlines())), (1, 1), answer)
                self.assertTrue(answer.startswith("Nada gravado: "), answer)
                self.assertIn(str(self.config), answer)
                self.assertEqual(sorted(self.home.rglob("*")), before)

    def test_new_fact_asks_for_three_different_phrases_and_keeps_six(self):
        code, answer = self.cli(*TOLD[:8], "--frase", "Quantidade da Aurora veio errada?", "--frase", "outra", "--origem", "pessoa")
        self.assertEqual((code, self.records()), (1, {}))
        self.assertIn("--frase (como a pessoa perguntaria; de 3 a 6", answer)
        self.cli(*TOLD, *(part for number in range(5) for part in ("--frase", "pergunta %d" % number)))
        self.assertEqual(len(self.records()["kn-arquivo-da-aurora-traz-caixas-de-12"]["triggers"]), 6)

    def test_manual_policy_keeps_the_record_for_review(self):
        self.configure("manual")
        code, answer = self.cli(*TOLD)
        self.assertEqual(code, 0)
        self.assertIn("Política de aprendizado manual", answer)
        self.assertIn(TOLD[1], self.vault.proposal()["changes"][0]["value"]["title"])
        self.assertEqual(self.records(), {})

    def test_every_missing_field_comes_in_one_answer(self):
        code, answer = self.cli("--titulo", "Só o título")
        self.assertEqual(code, 1)
        for field in ("--texto", "--quando", "--origem", "--frase"):
            self.assertIn(field, answer)
        self.assertNotIn("\n", answer)

    def test_scope_and_preference_keep_the_rules_of_learn(self):
        preference = ["--titulo", "Resposta curta", "--texto", "Prefere resposta curta.", "--quando", "Ao responder", "--tipo", "preferencia", *OTHERS]
        self.assertIn("Preferência inferida exige revisão", self.cli(*preference, "--origem", "netstat")[1])
        self.assertIn("Memória atualizada", self.cli(*preference, "--origem", "pessoa")[1])
        self.assertEqual(self.records()["pref-resposta-curta"]["scope"], ["Pessoa"])
        other = self.home / "outro"; other.mkdir()
        code, answer = self.cli(*TOLD, folder=other)
        self.assertEqual(code, 1)
        self.assertIn("não está em `projects`", answer)

    def test_another_base_and_missing_config_are_refused(self):
        other = Vault(self.home / "outra"); other.bootstrap("teste")
        result = subprocess.run([sys.executable, "-B", CLI, "--root", str(other.root), "lembrar", *TOLD], capture_output=True,
                                text=True, encoding="utf-8", env=self.env, cwd=self.project)
        self.assertIn("base configurada", result.stdout)
        write_json(self.config, {})
        self.assertIn("Sem base de memória configurada", self.cli(*TOLD)[1])
        self.assertEqual(self.records(), {})

    def test_quotes_lost_by_powershell_come_back_from_the_original_line(self):
        raw = 'python.exe "x.py" lembrar --titulo "Erro "LJ-10: x" no log" --sempre --texto diz"oi" --origem pessoa'
        self.assertEqual(lembrar.command_arguments(["lembrar", "quebrado"], raw),
                         ["lembrar", "--titulo", 'Erro "LJ-10: x" no log', "--sempre", "--texto", 'diz"oi"', "--origem", "pessoa"])
        for kept in ('p lembrar --texto "usa \\"aspas\\" e --titulo no meio" --origem pessoa', 'p lembrar --texto="a b"', "p search \"a\"b"):
            self.assertEqual(lembrar.command_arguments(["lembrar", "x"], kept), ["lembrar", "x"], kept)

    @unittest.skipUnless(os.name == "nt", "PowerShell do Windows")
    def test_accents_quotes_and_line_break_in_powershell_and_bash(self):
        text = 'Erro "LJ-10: ação" à noite.\nO suporte procura "LJ-" no log, d\'água.'
        texts = {"kn-pelo-powershell": text, "kn-pelo-bash": text + " Fim"}  # texto igual seria recusado
        rest = " --titulo '%s' --quando 'Ao lançar erro' --frase 'código do erro' --frase 'falha no log' --frase 'o suporte pediu' --origem pessoa"
        script = self.home / "g.ps1"
        script.write_text("& '%s' '%s' lembrar --texto '%s'" % (sys.executable, CLI, text.replace("'", "''")) + rest % "Pelo PowerShell",
                          encoding="utf-8-sig")
        shells = {"kn-pelo-powershell": ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]}
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if bash.is_file():
            line = "'%s' '%s' lembrar --texto '%s'" % (Path(sys.executable).as_posix(), Path(CLI).as_posix(), texts["kn-pelo-bash"].replace("'", "'\\''"))
            shells["kn-pelo-bash"] = [str(bash), "-c", line + rest % "Pelo Bash" + " --outro-assunto kn-pelo-powershell"]
        for identifier, command in shells.items():
            with self.subTest(identifier):
                result = subprocess.run(command, capture_output=True, env=self.env, cwd=self.project)
                self.assertIn(identifier, self.records(), result.stdout.decode("utf-8", "replace") + result.stderr.decode("utf-8", "replace"))
                self.assertEqual(self.records()[identifier]["content"], texts[identifier])


if __name__ == "__main__":
    unittest.main()
