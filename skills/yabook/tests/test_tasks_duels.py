"""Aba Testes do Tasks: situação, pares, gasto e resultado dos duelos, com um programa falso; nada é gravado na pasta deles."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import duels, fronts, routines, server
from tasks_runtime.store import TaskStore, scaffold

# Devolve o placar guardado e conta as chamadas fora da pasta dos duelos.
PROGRAM = '''import json, os, pathlib, sys
assert os.environ["DUELO_MEDIR"] == "0" and sys.argv[1] == "placar" and sys.argv[3] == "--json"
calls = pathlib.Path("..") / "chamadas"
calls.write_text((calls.read_text() if calls.exists() else "") + "x")
print(json.dumps({sys.argv[2]: [json.loads(pathlib.Path("placar.json").read_text(encoding="utf-8"))]}))
'''


def score(verdict, cost, why, base=(2, 2), other=(2, 2)):
    side = lambda pair: dict(entregas=pair[1], julgadas=pair[1], aprovadas=pair[0])
    return dict(base="A", des="B", veredito=verdict, porque=why, aviso=None, lados=dict(A=side(base), B=side(other)),
                medidas=dict(equivalente_usd=dict(dif=cost, de=1.0, para=1.0 + cost), api_seg=dict(dif=0, de=50, para=40)))


class DuelsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "duelo"
        (self.root / "jeitos").mkdir(parents=True)
        (self.root / "duelo.py").write_text(PROGRAM, encoding="utf-8")
        self.write("jeitos/jeitos.json", dict(A=dict(nome="Atual"), B=dict(nome="Novo")))
        self.write("placar.json", score("perdeu", 0.14, ["custo ou tempo do modelo maior, com a faixa inteira acima de zero"]))
        self.cfg = dict(duelos=str(self.root))
        duels._scores.clear()

    def test_a_failing_program_is_not_run_again_at_every_query(self):
        (self.root / "duelo.py").write_text("open('n', 'a').write('x')\nraise SystemExit(1)\n", encoding="utf-8")
        self.duel("um", pairs=1, done=("1A", "1B"), concluido="2026-12-02T10:00:00-03:00")
        for _ in range(3):
            duels.overview(self.cfg)
        self.assertEqual((self.root / "n").read_text(), "x")

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def duel(self, name, pairs=2, done=(), **data):
        """`done`: entregas prontas, como "1A"; "1A?" ainda sem juiz e "1A-" reprovada."""
        groups = [dict(tarefa="p/%d" % n, rodada=1, ordem=["B", "A"]) for n in range(1, pairs + 1)]
        self.write("duelos/%s/duelo.json" % name, dict(dict(nome=name, criado="2026-12-01T10:00:00-03:00", jeitos=["A", "B"], rodadas=1, grupos=groups,
                   tarefas=[group["tarefa"] for group in groups], contrato={"juiz " + group["tarefa"]: "x" for group in groups}), **data))
        for item in done:
            result = dict(equivalente_usd=0.5) if item.endswith("?") else dict(equivalente_usd=0.5, julgado="x", passou=not item.endswith("-"))
            self.write("duelos/%s/resultados/p_%s-%s-r1.json" % (name, item[0], item[1]), result)

    def only(self):
        found = duels.overview(self.cfg)
        self.assertEqual(found["ilegiveis"], [])
        self.assertEqual(len(found["duelos"]), 1)
        return found["duelos"][0]

    def test_finished_duel_says_the_result_in_one_sentence(self):
        self.duel("um", done=("1A", "1B", "2A", "2B"), concluido="2026-12-02T10:00:00-03:00")
        item = self.only()
        self.assertEqual((item["situacao"], item["nome"], item["prontos"], item["pares"], item["gasto"], item["falta_gastar"]),
                         ("terminado", "Novo contra Atual", 2, 2, 2.0, None))
        self.assertEqual(item["resultado"], "Novo perdeu para Atual: custou 14% a mais e aprovou 2 de 2 entregas, contra 2 de 2.")
        self.assertEqual(item["porque"], ["custou mais ou demorou mais, e a diferença não parece sorte"])
        self.write("placar.json", score("inconclusivo", -0.15, ["o desafiante aprovou menos entregas"], (2, 2), (1, 2)))
        duels._scores.clear()
        item = self.only()
        self.assertEqual(item["resultado"], "Ainda não dá para dizer qual é melhor: Novo custou 15% a menos e aprovou 1 de 2 entregas, contra 2 de 2.")
        self.assertEqual(item["porque"], ["Novo aprovou menos entregas"])

    @unittest.skipUnless(os.name == "nt", "a trava do programa dos duelos é do Windows")
    def test_running_duel_follows_the_program(self):
        import msvcrt
        self.duel("velho", done=("1A", "1B", "2A", "2B"), concluido="2026-12-02T10:00:00-03:00")
        self.duel("um", pairs=3, done=("1A", "1B-", "2B?"))
        with open(self.root / "trava", "a+b") as lock:
            lock.seek(0)
            before = duels.signature(self.cfg)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            item = duels.overview(self.cfg)["duelos"][0]  # quem roda vem primeiro
            started = duels.signature(self.cfg)
            self.write("duelos/um/resultados/p_2-A-r1.json", dict(equivalente_usd=0.5))
            grown = duels.signature(self.cfg)
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        self.assertEqual((item["id"], item["situacao"], item["prontos"], item["pares"], item["atual"]), ("um", "rodando", 1, 3, dict(tarefa="p/2", rodada=1, nome=None)))
        self.assertEqual((item["gasto"], item["falta_gastar"], item["resultado"]), (1.5, 1.5, None))
        self.assertEqual([(side["nome"], side["aprovadas"], side["julgadas"]) for side in item["lados"]], [("Atual", 1, 1), ("Novo", 0, 1)])
        self.assertNotEqual(before, started)
        self.assertNotEqual(started, grown)

    def test_stopped_interrupted_invalid_and_new_duels(self):
        self.duel("um", done=("1A",))
        self.assertEqual((self.only()["situacao"], self.only()["falta_gastar"]), ("interrompido", None))  # um lado ainda sem custo conhecido
        (self.root / "registro.log").write_text("25/12 10:00:00 para aqui: limite da semana em 95% | para seguir: retomar um\n", encoding="utf-8")
        self.assertEqual((self.only()["situacao"], self.only()["motivo"]), ("parado", "limite da semana em 95%, em 25/12 10:00"))
        (self.root / "duelos/um/PARADO").write_text("", encoding="utf-8")
        self.assertEqual(self.only()["motivo"], "parado a pedido")
        self.duel("um", invalido="a tarefa mudou")
        self.assertEqual((self.only()["situacao"], self.only()["motivo"], self.only()["resultado"]),
                         ("inválido", "a tarefa mudou", "Este duelo não vale: algo mudou no meio."))
        self.duel("dois")
        self.assertEqual([item["situacao"] for item in duels.overview(self.cfg)["duelos"]], ["pronto", "inválido"])

    def test_reading_writes_nothing_and_asks_the_score_once(self):
        self.duel("um", done=("1A", "1B", "2A", "2B"), concluido="2026-12-02T10:00:00-03:00")
        files = lambda: {path: (path.stat().st_mtime_ns, path.stat().st_size) for path in self.root.rglob("*") if path.is_file()}
        before = files()
        self.only()
        self.only()
        self.assertEqual(files(), before)
        self.assertEqual((self.root.parent / "chamadas").read_text(), "x")

    def test_the_screen_draws_before_the_score_and_keeps_it_on_disk(self):
        cfg = dict(self.cfg, placar_duelos=str(self.root.parent / "guardado.json"))
        self.duel("um", done=("1A", "1B", "2A", "2B"), concluido="2026-12-02T10:00:00-03:00")
        first = duels.overview(cfg, wait=False)
        self.assertEqual((first["calculando"], first["duelos"][0]["ganho"]), (1, None))
        with duels._computing:  # o cálculo por trás terminou
            pass
        duels._scores.clear()  # outra abertura do Tasks: vale o que está no disco
        second = duels.overview(cfg, wait=False)
        self.assertEqual((second["calculando"], second["duelos"][0]["ganho"]),
                         (0, dict(vencedor="Atual", contra="Novo", destaque="12% mais barato", tambem=None, mas=None, medida="custo")))
        self.assertEqual((self.root.parent / "chamadas").read_text(), "x")

    def test_a_result_saved_during_the_count_never_keeps_the_old_score(self):
        cfg = dict(self.cfg, placar_duelos=str(self.root.parent / "guardado.json"))
        self.duel("um", done=("1A", "1B", "2A", "2B"), concluido="2026-12-02T10:00:00-03:00")
        real = duels._score

        def count(root, path):
            found = real(root, path)
            os.utime(path / "resultados/p_1-A-r1.json", ns=(1, 1))  # julgado de novo enquanto o programa respondia
            return found
        with patch.object(duels, "_score", count):
            duels.overview(cfg, wait=False)
            with duels._computing:
                pass
        duels._scores.clear()
        self.assertEqual(duels.overview(cfg, wait=False)["calculando"], 1)
        with duels._computing:
            pass
        self.assertEqual(duels.overview(cfg, wait=False)["calculando"], 0)

    def test_no_clear_difference_is_never_a_victory(self):
        self.duel("um", done=("1A", "1B", "2A", "2B"), concluido="2026-12-02T10:00:00-03:00")
        for counted, expected in (((2, 2), "Sem diferença clara"), ((1, 2), "Sem diferença clara")):
            self.write("placar.json", score("inconclusivo", -0.15, [], (2, 2), counted))
            duels._scores.clear()
            gain = self.only()["ganho"]
            self.assertEqual((gain["vencedor"], gain["destaque"]), (None, expected))
        self.write("placar.json", score("inconclusivo", 0.0, []))
        duels._scores.clear()
        self.assertEqual(self.only()["ganho"]["destaque"], "Empate")
        self.write("placar.json", score("venceu", -0.34, []))
        duels._scores.clear()
        self.assertEqual(self.only()["ganho"], dict(vencedor="Novo", contra="Atual", destaque="34% mais barato", tambem=None, mas=None, medida="custo"))

    def test_winning_by_approving_more_never_shows_the_extra_cost_as_the_gain(self):
        def card(verdict, cost, approved):
            sides = dict(A=dict(aprovadas=approved[0], julgadas=8), B=dict(aprovadas=approved[1], julgadas=8))
            return duels._gain(dict(veredito=verdict, base="A", des="B", lados=sides, medidas=dict(equivalente_usd=dict(dif=cost))),
                               dict(A="Puro", B="Novo"))
        gain = card("perdeu", -0.2, (8, 3))  # o Puro venceu o Novo custando 25% mais
        self.assertEqual((gain["vencedor"], gain["destaque"], gain["mas"]), ("Puro", "Aprovou mais (8 de 8 contra 3 de 8)", "saiu 25% mais caro"))
        self.assertEqual(card("perdeu", -1, (8, 3))["destaque"], "Aprovou mais (8 de 8 contra 3 de 8)")  # o outro lado custou zero

    def test_the_gain_says_which_measure_gave_the_headline(self):
        def gain(verdict, cost, time, approved=(8, 8)):
            sides = dict(A=dict(aprovadas=approved[0], julgadas=8), B=dict(aprovadas=approved[1], julgadas=8))
            measures = dict(equivalente_usd=dict(dif=cost), api_seg=dict(dif=time))
            found = duels._gain(dict(veredito=verdict, base="A", des="B", lados=sides, medidas=measures), dict(A="Puro", B="Novo"))
            return found["destaque"], found["medida"], found["tambem"], found["mas"]
        self.assertEqual(gain("venceu", -0.3, -0.12), ("30% mais barato", "custo", "12% mais rápido", None))
        self.assertEqual(gain("venceu", 0, -0.4), ("40% mais rápido", "tempo", None, None))
        self.assertEqual(gain("venceu", 0.1, -0.4), ("40% mais rápido", "tempo", None, "saiu 10% mais caro"))  # o ganho vem antes do que custou a mais
        self.assertEqual(gain("venceu", 0.2, 0, (3, 8))[1:], ("aprovadas", None, "saiu 20% mais caro"))
        self.assertEqual(gain("venceu", 0.2, 0.1, (3, 8))[1:], ("aprovadas", None, "saiu 20% mais caro e 10% mais lento"))
        self.assertEqual(gain("venceu", 0.2, -0.1, (3, 8))[1:], ("aprovadas", "10% mais rápido", "saiu 20% mais caro"))
        self.assertEqual(gain("venceu", 0, 0.1, (3, 8))[1:], ("aprovadas", None, "foi 10% mais lento"))
        self.assertEqual(gain("venceu", -0.3, 0.1), ("30% mais barato", "custo", None, "foi 10% mais lento"))
        self.assertEqual(gain("inconclusivo", -0.04, 0)[1], "custo")
        self.assertEqual(gain("inconclusivo", None, 0)[1], "aprovadas")

    def test_a_win_without_a_number_never_says_it_approved_more(self):
        def gain(verdict, cost, time):
            sides = dict(A=dict(aprovadas=8, julgadas=8), B=dict(aprovadas=8, julgadas=8))
            measures = dict(equivalente_usd=dict(dif=cost), api_seg=dict(dif=time))
            found = duels._gain(dict(veredito=verdict, base="A", des="B", lados=sides, medidas=measures), dict(A="Puro", B="Novo"))
            return found["vencedor"], found["destaque"], found["medida"], found["tambem"], found["mas"]
        self.assertEqual(gain("venceu", 0, 0), ("Novo", "Diferença abaixo de 1%", "custo", None, None))
        self.assertEqual(gain("perdeu", 0.004, None), ("Puro", "Diferença abaixo de 1%", "custo", None, None))
        self.assertEqual(gain("venceu", None, -0.001), ("Novo", "Diferença abaixo de 1%", "tempo", None, None))
        self.assertEqual(gain("perdeu", -1, None), ("Puro", "Sem medida do ganho", None, None, None))
        self.assertEqual(gain("venceu", 0, 0.1), ("Novo", "Diferença abaixo de 1%", "custo", None, "foi 10% mais lento"))
        self.assertEqual(gain("venceu", 0.2, 0), ("Novo", "Diferença abaixo de 1%", "tempo", None, "saiu 20% mais caro"))
        self.assertEqual(gain("perdeu", 0, -0.5), ("Puro", "Diferença abaixo de 1%", "custo", None, "foi 100% mais lento"))
        self.assertEqual(gain("venceu", None, 0.1), ("Novo", "Sem ganho de custo ou tempo", "tempo", None, "foi 10% mais lento"))
        self.assertEqual(gain("venceu", 0.2, 0.1), ("Novo", "Sem ganho de custo ou tempo", "custo", None, "saiu 20% mais caro e 10% mais lento"))
        self.assertEqual(gain("venceu", None, None), ("Novo", "Sem medida do ganho", None, None, None))

    def test_the_effect_is_only_read_and_only_when_it_is_text(self):
        for value, expected in ((None, None), ("", None), ("  ", None), (7, None), (["x"], None), ("Nada muda.", "Nada muda."), ("x" * 300, "x" * 300)):
            self.duel("um", **({} if value is None else dict(efeito=value)))
            self.assertEqual(self.only()["efeito"], expected)

    def test_the_task_being_done_has_the_title_of_its_request(self):
        self.write("projetos/p/projeto.json", dict(tarefas={"1": dict(issue="1.md"), "2": dict(issue="sem.md"), "3": {}}))
        (self.root / "projetos/p/1.md").write_text("# Achar a regra de commit (#12)\n\nTexto.", encoding="utf-8")
        self.assertEqual([duels._task_name(self.root, ref) for ref in ("p/1", "p/2", "p/3", "outro/1", "solta")],
                         ["Achar a regra de commit", None, None, None, None])

    def test_who_tests_brings_the_observer_only_when_its_routine_exists(self):
        scaffold(self.root / "dados")
        store = TaskStore(self.root / "dados")
        self.assertEqual(server.testers(store, {}), [dict(chave="metricas", cor=None)])
        fronts.define(store, "Métricas", color="marrom")
        routines.define(store, "casa", "Observador da semana", "qua 20:00", "agente")
        metrics, observer = server.testers(store, {})
        self.assertEqual((metrics["cor"], observer["rotina"], observer["pausado"], observer["ultima"]), ("marrom", "Observador da semana", False, None))
        self.assertRegex(observer["proxima"], r"^\d{4}-\d\d-\d\d 20:00")
        routines.define(store, "casa", "Observador da semana", situation="desligada")
        self.assertTrue(server.testers(store, {})[1]["pausado"])

    def test_missing_folder_and_unreadable_duel_do_not_break_the_screen(self):
        self.assertEqual(duels.overview(dict(duelos=str(self.root / "nada"))), dict(disponivel=False, duelos=[]))
        self.duel("um")
        self.write("duelos/outro/duelo.json", dict(jeitos=["A", "B"], grupos=[dict(x=1)]))
        found = duels.overview(self.cfg)
        self.assertEqual(([item["id"] for item in found["duelos"]], found["ilegiveis"]), (["um"], ["outro"]))
        for broken in ('{"titulo": "Cortado no me', "", "[]"):
            (self.root / "duelos/outro/duelo.json").write_text(broken, encoding="utf-8")
            for wait in (True, False):
                found = duels.overview(dict(self.cfg, placar_duelos=str(self.root.parent / "guardado.json")), wait=wait)
                self.assertEqual(([item["id"] for item in found["duelos"]], found["ilegiveis"]), (["um"], ["outro"]), broken)
        self.write("duelos/um/duelo.json", dict(jeitos=["A", "B"], titulo="Nome próprio", pergunta="Vale a pena?"))
        self.assertEqual((found := duels.overview(self.cfg)["duelos"][0])["nome"] + found["pergunta"], "Nome próprioVale a pena?")


if __name__ == "__main__":
    unittest.main()
