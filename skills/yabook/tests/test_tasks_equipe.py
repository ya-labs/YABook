"""Tela Equipe (@1153) no servidor: o catálogo de cargos, quem tem cargo gravado e o que não pode sair deste PC."""
import http.client
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "scripts"), str(Path(__file__).resolve().parent)]
from tasks_runtime import agents, fronts, participations, role_sheet, server, team, team_screen
from tasks_runtime.store import TaskStore, scaffold

LOCAL = "- **Entra quando:** falta alguém.\n\n### Decisão guardada\n\nSegredo da horta."


def role(name, category="fixo", text="", why=None, state="ativo"):
    return dict(cargo=name, icone="", frase="Frase.", texto=text, ganho="Ganho.", categoria=category, chat=True, ajudante=False,
                disponivel=state == "ativo", estado=state, porque=why)


class EquipeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        for item in (patch.object(Path, "home", return_value=self.home), patch.dict(os.environ, dict(YABOOK_CONFIG=str(self.home / "config.json")))):
            item.start()
            self.addCleanup(item.stop)
        scaffold(self.home / "dados")
        self.store, self.cfg = TaskStore(self.home / "dados"), dict(machine="casa")

    def catalog(self, *roles):
        item = patch.object(role_sheet, "catalogo", lambda: list(roles), create=True)
        item.start()
        self.addCleanup(item.stop)

    def read(self):
        return team_screen.reading(self.store, self.cfg)

    def helper(self, name, key):
        participations._put(self.store.root, "casa", [dict(tool_use_id=key, cargo=name, comeco="2026-01-05T10:00:00-03:00", fim="2026-01-05T10:10:00-03:00")])

    def test_without_the_catalog_the_people_still_come_and_the_menu_hides_the_screen(self):
        person = agents.create(self.store, "claude", "casa", "c-1", None)
        fronts.define(self.store, "+Horta")
        team.give(self.store, person, "desenhista", "coordenador", title="Conversa", front_name="+Horta")
        with patch.object(role_sheet, "catalogo", None, create=True):
            del role_sheet.catalogo
            self.assertEqual(self.read(), dict(catalogo="ausente", cargos=[], pessoas={"$1@casa": dict(cargo="Desenhista de telas", frente="+Horta")},
                                               maquinas={"$1@casa": ["casa"]}, aqui=["casa"], nomes_maquinas=dict(casa="Casa"), donos={}))
            self.assertIs(server.Board(self.store, self.cfg).state()["tela_equipe"], False)
            role_sheet.catalogo = None
        self.catalog(role("Desenhista de telas"), role("Desenhista ajudante", "descartável", state="previsto"))
        self.assertEqual(self.read()["pessoas"]["$1@casa"]["cargo"], "Desenhista de telas")
        self.assertIs(server.Board(self.store, self.cfg).state()["tela_equipe"], True)

    def test_each_role_keeps_the_whole_text_and_the_labels_do_not_repeat(self):
        self.catalog(role("Coordenador", text="Papel deste chat: Coordenador.\n- Faz: planeja.\n- **Não faz:** código."),
                     role("Revisor", "descartável", "Leia tudo.\nDiga: junta ou não.\n- um\n- dois\n```\na\nb\n```", LOCAL), role("Cliente", state="pausado"), role("Novo", "descartável", state="previsto"))
        chief, reviewer, client, planned = self.read()["cargos"]
        self.assertEqual((chief["resumo"], chief["texto"], chief["porque"]), ([["Faz", "planeja."], ["Não faz", "código."]], "", []))
        self.assertEqual((reviewer["resumo"], reviewer["texto"]), ([], "Leia tudo.\n\nDiga: junta ou não.\n- um\n- dois\n```\na\nb\n```"))
        self.assertEqual([part["titulo"] for part in reviewer["porque"]], ["Ficha do cargo", "Decisão guardada"])
        self.assertEqual([(item["fixo"], item["pausado"], item["previsto"]) for item in (chief, reviewer, client, planned)],
                         [(True, False, False), (False, False, False), (True, True, False), (False, False, True)])

    def test_uses_only_appear_with_a_source_and_never_for_a_chat(self):
        self.catalog(role("Desenvolvedor"), role("Revisor", "descartável"), role("Crítico", "descartável"))
        uses = lambda: [item["usos"] for item in self.read()["cargos"]]
        self.assertEqual(uses(), [None, None, None])
        for key, name in enumerate(("Crítico", "Crítico", "Desenvolvedor")):
            self.helper(name, "u%d" % key)
        self.assertEqual(uses(), [None, 0, 2])

    def test_the_uses_of_each_machine_add_up_to_the_total(self):
        self.catalog(role("Desenvolvedor"), role("Revisor", "descartável"))
        self.helper("Revisor", "u1")
        for key in ("u2", "u3"):
            participations._put(self.store.root, "sala-2", [dict(tool_use_id=key, cargo="Revisor", comeco="2026-01-05T10:00:00-03:00", fim="2026-01-05T10:10:00-03:00")])
        self.assertEqual([(item["usos"], item["usos_maquinas"]) for item in self.read()["cargos"]], [(None, None), (3, {"casa": 1, "sala-2": 2})])

    def test_the_machines_come_from_the_chats_and_then_from_the_record(self):
        fronts.define(self.store, "+Horta", agent=agents.reference(agents.create(self.store, "claude", "casa", "c-1", None)))
        agents.bind(self.store, 1, "claude", "Sala-2", "c-2")  # o mesmo agente, com um chat em cada máquina
        agents.create(self.store, "claude", "", "c-3", None)  # sem máquina
        agents.reserve(self.store, "Sala-2")  # número guardado, ainda sem chat
        agents.bind(self.store, agents.reserve(self.store, "casa")["numero"], "claude", "Sala-2", "c-4")  # guardado numa, usado na outra
        found = self.read()
        self.assertEqual(found["maquinas"], {"$1@casa": ["casa", "sala-2"], "$2@local": [], "$3@sala-2": ["sala-2"], "$4@casa": ["sala-2"]})
        self.assertEqual((found["nomes_maquinas"], found["donos"]), ({"casa": "Casa", "sala-2": "Sala 2"}, {"+Horta": "$1@casa"}))

    def test_a_company_term_hides_only_the_text_that_has_it(self):
        self.catalog(role("Revisor", "descartável", "Leia tudo.", LOCAL + "\n\n### Outra\n\nSem nada."))
        self.store.terms = ["segredo"]
        self.assertEqual([part["titulo"] for part in self.read()["cargos"][0]["porque"]], ["Ficha do cargo", "Outra"])

    def test_the_real_file_format_gives_one_part_for_each_subheading(self):
        why = self.home / "cargos-porque.md"
        why.write_text("# Cargos\n\n## Crítico\n\n- **Entra quando:** há plano.\n\n### Por que existe\n\nA horta secou.\n\n#### Detalhe\n\nDuas vezes.\n\n"
                       "### Como foi testado\n\nNa horta.\n\n## Coordenador\n\nUma frase só.\n", encoding="utf-8")
        with patch.object(role_sheet, "why_path", lambda: why):
            found = {item["nome"]: item["porque"] for item in self.read()["cargos"]}
        self.assertEqual([part["titulo"] for part in found["Crítico"]], ["Ficha do cargo", "Por que existe", "Como foi testado"])
        self.assertIn("#### Detalhe\n\nDuas vezes.", found["Crítico"][1]["texto"])
        self.assertEqual(found["Coordenador"], [dict(titulo="Ficha do cargo", texto="Uma frase só.")])
        self.assertEqual([name for name, parts in found.items() if parts], ["Coordenador", "Crítico"])

    def test_the_hidden_documents_terms_also_hide_the_local_part(self):
        self.catalog(role("Revisor", "descartável", "Leia a horta.", LOCAL + "\n\n### Plano da Horta\n\nSem nada.\n\n### Outra\n\nSem nada."))
        self.cfg["documentos_ocultos"] = ["HORTA"]
        read = lambda: self.read()["cargos"][0]
        self.assertEqual([part["titulo"] for part in read()["porque"]], ["Ficha do cargo", "Outra"])
        self.assertEqual(read()["texto"], "Leia a horta.")  # o texto que vem no pacote não é deste PC
        with patch.dict(sys.modules, {"tasks_runtime.docs_screen": None}):  # plugins separados, sem a parte Docs
            self.assertEqual(read()["porque"], [])
            self.cfg["documentos_ocultos"] = []
            self.assertEqual(len(read()["porque"]), 4)

    def test_a_merged_agent_is_out_and_a_company_front_has_no_name(self):
        self.catalog(role("Desenvolvedor"))
        fronts.define(self.store, "+Horta")
        people = [agents.create(self.store, "claude", "casa", "c-%d" % number, None) for number in range(2)]
        for person in people:
            team.give(self.store, person, "desenvolvedor", "coordenador", title="Conversa", front_name="+Horta")
        self.assertEqual(sorted(self.read()["pessoas"]), ["$1@casa", "$2@casa"])
        agents.merge(self.store, 2, 1, working=True)
        self.assertEqual(self.read()["pessoas"], {"$1@casa": dict(cargo="Desenvolvedor", frente="+Horta")})
        self.store.terms = ["horta"]
        self.assertEqual(self.read()["pessoas"], {"$1@casa": dict(cargo="Desenvolvedor", frente=None)})

    def test_a_broken_catalog_does_not_break_the_answer(self):
        self.catalog(dict(sem="nome"))
        with patch("builtins.print"):
            self.assertEqual((self.read()["catalogo"], self.read()["cargos"]), ("falhou", []))

    def test_the_local_part_needs_the_token_and_is_never_kept(self):
        self.catalog(role("Revisor", "descartável", "Leia.", LOCAL))
        running = server.make_server(self.store, self.cfg, port=0)
        server.start_background(running)
        self.addCleanup(running.server_close)
        self.addCleanup(running.shutdown)

        def ask(token):
            link = http.client.HTTPConnection("127.0.0.1", running.server_address[1], timeout=10)
            link.request("GET", "/api/equipe", headers={"X-YABook-Token": token} if token else {})
            answer = link.getresponse()
            found = answer.status, answer.read().decode("utf-8")
            link.close()
            return found
        self.assertEqual(ask("")[0], 403)
        status, body = ask(running.RequestHandlerClass.token)
        self.assertEqual((status, "Segredo da horta." in body), (200, True))
        server.Board(self.store, self.cfg).export(self.home / "quadro.html")
        kept = [path.name for path in self.home.rglob("*") if path.is_file() and b"Segredo da horta" in path.read_bytes()]
        self.assertEqual(kept, [])
        self.assertNotIn("Segredo", json.dumps(server.Board(self.store, self.cfg).state(), ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
