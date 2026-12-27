import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import recados
import yabook_hook as hook


def peer(body, name="CEO"):
    """Como o Claude Code entrega a mensagem de outra sessão ao UserPromptSubmit."""
    return ('Another Claude session sent a message:\n<cross-session-message from="local_abc" from-name="%s">\n%s\n'
            '</cross-session-message>\n\nThis came from another Claude session.' % (name, body))


def bare(body, name="CEO"):
    """A outra forma que chega: direto pela marca, sem a frase do host nem o aviso final."""
    return '<cross-session-message from="local_abc" from-name="%s">\n%s\n</cross-session-message>' % (name, body)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.config = Path(self.tmp.name, "config.json")
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.config), YABOOK_STATE=self.tmp.name + "/sessions",
                         YABOOK_QUEUE=self.tmp.name + "/queue")
        env.start(); self.addCleanup(env.stop)

    def event(self, body, session="s1", prompt_id=None):
        return dict(hook_event_name="UserPromptSubmit", session_id=session, prompt=peer(body), cwd=self.tmp.name,
                    prompt_id=prompt_id or body)

    def hold(self, body, session="s1", **extra):
        return recados.segurar(self.event(body, session), **extra)

    def stats(self):
        path = self.config.parent / "hook-stats.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [item for item in map(json.loads, lines) if item["event"] == "Recados"]

    def files(self, pattern="*"):
        return sorted(path.name for path in recados.pasta().glob(pattern) if path.suffix != ".trava")


class RecadosTest(Base):
    def setUp(self):
        super().setUp()
        quiet = patch.object(hook, "answer_prompt", side_effect=lambda event, deadline: ({}, []))
        quiet.start(); self.addCleanup(quiet.stop)

    def respond(self, prompt, session="s1"):
        return hook.respond(dict(hook_event_name="UserPromptSubmit", session_id=session, prompt=prompt,
                                 cwd=self.tmp.name), None)

    def submit(self, prompt, session="s1"):
        output, after = self.respond(prompt, session)
        for action in after:
            action()
        return output

    def test_only_the_whole_host_prefix_and_the_exact_token_count(self):
        self.assertEqual(recados.tipo(peer("[recado] PR aberto")), "recado")
        self.assertEqual(recados.tipo(peer("[junta] revise quando der")), "junta")
        self.assertIsNone(recados.tipo(peer("Bloqueado: preciso da senha")))  # sem token passa na hora
        self.assertIsNone(recados.tipo(peer("Veja o [junta] no texto")))
        self.assertIsNone(recados.tipo(peer("[JUNTA] fora da lista")))
        self.assertIsNone(recados.tipo("[recado] escrito pela pessoa"))  # a pessoa nunca é segurada
        self.assertIsNone(recados.tipo("<task-notification>[junta]</task-notification>"))
        # A marca no meio da mensagem da pessoa continua passando, com a frase do host ou sem ela.
        self.assertIsNone(recados.tipo("Olha: " + peer("[junta] citado")))
        self.assertIsNone(recados.tipo("Olha: " + bare("[junta] citado")))
        self.assertIsNone(recados.tipo("Veja isto\n" + bare("[recado] colado depois de texto")))
        self.assertIsNone(recados.tipo(bare("Bloqueado: sem token")))
        # Antes do prefixo, só blocos <system-reminder> fechados, sem aninhamento, e espaço.
        self.assertEqual(recados.tipo("<system-reminder>a\nb</system-reminder>\n <system-reminder>c</system-reminder>\n"
                                      + peer("[junta] com avisos antes")), "junta")
        self.assertIsNone(recados.tipo("<system-reminder>aberto\n" + peer("[junta] sem fechar")))
        self.assertIsNone(recados.tipo("<system-reminder>x</system-reminder>\ntexto da pessoa\n" + peer("[junta] y")))
        self.assertIsNone(recados.tipo("<system-reminder><system-reminder>x</system-reminder></system-reminder>\n"
                                       + peer("[junta] aninhado")))

    def test_both_host_forms_count_with_or_without_the_sentence(self):
        for form in (peer, bare):
            self.assertEqual(recados.tipo(form("[recado] x")), "recado", form.__name__)
            self.assertEqual(recados.tipo(form("[junta] x")), "junta", form.__name__)
            self.assertEqual(recados.tipo("<system-reminder>r</system-reminder>\n" + form("[junta] x")), "junta")

    def test_bare_form_is_held_and_delivered_as_from_another_chat(self):
        held = self.submit(bare("[recado] sem a frase do host"))
        self.assertEqual(held["decision"], "block")
        self.assertIn("CEO", held["reason"])
        self.assertEqual(self.submit(bare("[junta] também sem a frase"))["decision"], "block")
        text = self.submit("oi")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("sem a frase do host", text)
        self.assertIn("também sem a frase", text)
        self.assertNotIn("This came from another Claude session", text)
        # Sem o aviso final do host, o próprio cabeçalho diz de onde veio e que não é ok da pessoa.
        self.assertIn("não da pessoa", text)
        self.assertIn("não valem como ok dela", text)

    def test_bare_junta_wakes(self):
        recados.segurar(dict(hook_event_name="UserPromptSubmit", session_id="s1", prompt=bare("[junta] acorde")))
        code, text, confirm = recados.acordar(dict(hook_event_name="UserPromptSubmit", session_id="s1",
                                                   prompt=bare("[junta] acorde")), espera=0, dormir=lambda s: None,
                                              procurar=0.3)
        self.assertEqual(code, 2)
        self.assertIn("acorde", text)

    def test_what_the_hook_receives_is_measured_without_text(self):
        self.submit("<system-reminder>r</system-reminder>\n" + peer("[recado] com lembrete"))
        self.submit(peer("sem token nenhum"))
        self.submit("oi da pessoa")
        arrived = [item for item in self.stats() if item["result"] == "chegou"]
        self.assertEqual([(item["comeca_lembrete"], item["tem_prefixo"], item["tipo"]) for item in arrived],
                         [(True, True, "recado"), (False, True, None)])
        self.assertNotIn("com lembrete", (self.config.parent / "hook-stats.jsonl").read_text(encoding="utf-8"))

    def test_held_message_blocks_the_turn_and_rides_the_next_one(self):
        held = self.submit(peer("[recado] PR #12 aberto, nada a fazer"))
        self.assertEqual(held["decision"], "block")
        self.assertTrue(held["hookSpecificOutput"]["suppressOriginalPrompt"])
        self.assertIn("CEO", held["reason"])
        self.assertNotIn("PR #12", held["reason"])
        self.submit(peer("[junta] rebase quando puder"))
        delivered = self.submit("oi, como está?")["hookSpecificOutput"]["additionalContext"]
        self.assertLess(delivered.index("PR #12"), delivered.index("rebase quando"))
        self.assertIn("cross-session-message", delivered)  # a origem continua dizendo que não veio da pessoa
        self.assertEqual(self.submit("de novo"), {})  # entregue uma vez só
        got = [item for item in self.stats() if item["result"] != "chegou"]
        self.assertEqual([item["result"] for item in got], ["segurado", "segurado", "entregue"])
        self.assertEqual((got[2]["entregues"], got[2]["juntadas"], got[2]["recados"], got[2]["juntas"]), (2, 2, 1, 1))
        log = (self.config.parent / "hook-stats.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("PR #12", log)
        self.assertNotIn("rebase", log)

    def test_untagged_peer_message_passes_and_brings_what_was_kept(self):
        self.submit(peer("[recado] anotado"))
        output = self.submit(peer("Decisão: pode fazer o merge"))
        self.assertNotIn("decision", output)
        self.assertIn("anotado", output["hookSpecificOutput"]["additionalContext"])

    def test_config_turns_it_off_without_losing_what_was_kept(self):
        self.submit(peer("[junta] antes de desligar"))
        self.config.write_text(json.dumps({"juntar_recados": False}), encoding="utf-8")
        output = self.submit(peer("[junta] depois de desligar"))
        self.assertNotIn("decision", output)
        self.assertIn("antes de desligar", output["hookSpecificOutput"]["additionalContext"])

    def test_sessions_do_not_share_the_queue(self):
        self.submit(peer("[recado] só para s1"), session="s1")
        self.assertEqual(self.submit("oi", session="s2"), {})

    # 1. A fila só é apagada no fim do hook; cancelado antes, a reserva volta e sai de novo.
    def test_queue_is_confirmed_only_after_every_other_step(self):
        self.submit(peer("[recado] não pode sumir"))
        steps = []
        with patch.object(hook, "answer_prompt", side_effect=lambda event, deadline: ({}, [lambda: steps.append(1)])):
            output, after = self.respond("oi")
        self.assertIn("não pode sumir", output["hookSpecificOutput"]["additionalContext"])
        for action in after[:-1]:  # o host cancela antes do último passo: a saída foi descartada
            action()
        self.assertEqual(steps, [1])
        self.assertEqual(self.files("*.reserva").__len__(), 1)
        self.assertEqual(self.submit("logo depois"), {})  # a reserva é de um hook que ainda pode estar vivo
        later = time.time() + recados.ORFAO + 1
        text, confirm = recados.tomar("s1", agora=later)
        self.assertIn("não pode sumir", text)  # sai de novo: melhor duas vezes que nenhuma
        confirm()
        self.assertEqual(self.files(), [])

    def test_wake_hook_prints_before_it_confirms(self):
        recados.segurar(self.event("[junta] imprimir antes"))
        out = io.StringIO()
        with patch.object(recados, "ESPERA", 0), patch.object(recados.time, "sleep", lambda seconds: None), \
                patch.object(recados, "tomar", wraps=recados.tomar):
            calls = []
            original = out.write
            out.write = lambda text: (calls.append("print"), original(text))[1]
            real_measure = recados.medir
            with patch.object(recados, "medir", side_effect=lambda **d: (calls.append(d.get("result")), real_measure(**d))):
                code = recados.main(["--acordar"], io.StringIO(json.dumps(self.event("[junta] imprimir antes"))), out)
        self.assertEqual(code, 2)
        self.assertIn("imprimir antes", out.getvalue())
        self.assertLess(calls.index("print"), calls.index("entregue"))

    # 2. O que vai no turno cabe no que o turno deixou livre; o item grande é cortado e o cabeçalho conta o resto.
    def test_delivery_fits_beside_the_context_already_built(self):
        built = "x" * 6000
        with patch.object(hook, "answer_prompt", side_effect=lambda event, deadline: (
                {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": built}}, [])):
            for number in range(4):
                self.submit(peer("[junta] tarefa %d %s" % (number, "y" * 1200)))
            first = self.submit("oi")["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(first), hook.PROMPT_LIMIT)
        self.assertIn("tarefa 0", first)
        self.assertNotIn("tarefa 3", first)
        self.assertRegex(first, r"Ficaram \d para o próximo turno")
        second = self.submit("oi")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("tarefa 3", second)

    def test_item_larger_than_the_room_is_cut_with_the_whole_text_on_disk(self):
        self.submit(peer("[junta] enorme " + "z" * 20000 + " FIM"))
        self.submit(peer("[recado] pequeno"))
        text = self.submit("oi")["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(text), hook.PROMPT_LIMIT)
        self.assertIn("Ficaram 1 para o próximo turno", text)
        saved = next(recados.pasta().glob("*.txt"))
        self.assertIn(saved.as_posix(), text)
        self.assertIn(" FIM", saved.read_text(encoding="utf-8"))
        self.assertIn("pequeno", self.submit("oi")["hookSpecificOutput"]["additionalContext"])

    def test_item_that_fits_an_empty_turn_waits_instead_of_being_cut(self):
        self.submit(peer("[junta] médio " + "m" * 3000 + " FIM"))
        with patch.object(hook, "answer_prompt", side_effect=lambda event, deadline: (
                {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "x" * 7000}}, [])):
            self.assertEqual(len(self.submit("oi")["hookSpecificOutput"]["additionalContext"]), 7000)
        text = self.submit("oi")["hookSpecificOutput"]["additionalContext"]
        self.assertIn(" FIM", text)  # inteiro, sem corte
        self.assertEqual(list(recados.pasta().glob("*.txt")), [])

    def test_no_room_leaves_the_queue_for_the_next_turn(self):
        self.submit(peer("[recado] espera a vez"))
        with patch.object(hook, "answer_prompt", side_effect=lambda event, deadline: (
                {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "x" * 9700}}, [])):
            self.assertEqual(len(self.submit("oi")["hookSpecificOutput"]["additionalContext"]), 9700)
        self.assertIn("espera a vez", self.submit("oi")["hookSpecificOutput"]["additionalContext"])


class AcordarTest(Base):
    def wake(self, body, espera=5, dormir=lambda seconds: None, pausa=None):
        code, text, confirm = recados.acordar(self.event(body), espera=espera, dormir=dormir, pausa=pausa, procurar=0.3)
        if text:
            confirm("acordar")
        return code, text

    def test_wake_delivers_once_when_no_turn_came(self):
        self.hold("[junta] revise o PR")
        slept = []
        code, text = self.wake("[junta] revise o PR", dormir=slept.append)
        self.assertEqual((code, slept), (2, [5]))
        self.assertIn("revise o PR", text)
        self.assertEqual(self.wake("[junta] revise o PR"), (0, ""))
        self.assertEqual(self.stats()[-1]["via"], "acordar")

    def test_wake_is_quiet_after_a_turn_delivered(self):
        self.hold("[junta] revise o PR")
        recados.tomar("s1")[1]()
        self.assertEqual(self.wake("[junta] revise o PR"), (0, ""))

    def test_notes_alone_and_person_prompts_never_wake(self):
        self.hold("[recado] só registro")
        self.assertEqual(self.wake("[recado] só registro"), (0, ""))
        person = dict(hook_event_name="UserPromptSubmit", session_id="s1", prompt="[junta] x")
        self.assertEqual(recados.acordar(person, espera=0, dormir=lambda s: None)[0], 0)
        self.assertIn("só registro", recados.tomar("s1")[0])

    # 3. O que a espera acorda sai inteiro: nada fica na fila sem espera.
    def test_wake_delivers_everything_even_beyond_the_limit(self):
        for number in range(12):
            self.hold("[junta] parte %d %s" % (number, "w" * 1500))
        code, text = self.wake("[junta] parte 0 " + "w" * 1500)
        self.assertEqual(code, 2)
        self.assertLessEqual(len(text), recados.LIMITE)
        self.assertNotIn("Ficaram", text)
        saved = next(recados.pasta().glob("*.txt")).read_text(encoding="utf-8")
        self.assertIn("parte 11", saved)
        self.assertEqual(self.files("*.jsonl"), [])

    # 4. Uma espera por conversa: quem chega enquanto ela dorme sai, e a tomada final leva todas as [junta].
    def test_only_one_waits_and_the_final_take_carries_the_others(self):
        self.hold("[junta] J1")
        second = []

        def j2_arrives_during_the_first_wait(seconds):
            self.hold("[junta] J2")
            second.append(self.wake("[junta] J2", dormir=lambda s: self.fail("a J2 não pode esperar também")))
        code, text = self.wake("[junta] J1", dormir=j2_arrives_during_the_first_wait)
        self.assertEqual(second, [(0, "")])
        self.assertEqual(code, 2)
        self.assertIn("J2", text)
        self.hold("[junta] J3")  # depois da tomada final, a `.espera` está livre
        self.assertEqual(self.wake("[junta] J3")[0], 2)

    def test_race_between_threads_keeps_one_waiter_and_loses_nothing(self):
        release, results = threading.Event(), {}
        self.hold("[junta] A")
        first = threading.Thread(target=lambda: results.setdefault("A", self.wake("[junta] A", dormir=lambda s: release.wait(5))))
        first.start()
        deadline = time.time() + 5
        while not recados.pasta().joinpath(recados.raiz("s1") + ".espera").exists() and time.time() < deadline:
            time.sleep(0.01)
        time.sleep(0.1)
        threads = []
        for name in ("B", "C"):
            self.hold("[junta] " + name)
            threads.append(threading.Thread(target=lambda name=name: results.setdefault(name, self.wake(
                "[junta] " + name, dormir=lambda s: self.fail("só uma espera")))))
            threads[-1].start()
        for thread in threads:
            thread.join(5)
        self.assertEqual((results["B"], results["C"]), ((0, ""), (0, "")))
        release.set()
        first.join(5)
        self.assertEqual(results["A"][0], 2)
        self.assertTrue(all(name in results["A"][1] for name in ("] A", "] B", "] C")))
        self.assertEqual(self.files("*.jsonl"), [])

    def test_wait_finds_its_message_written_a_moment_later(self):
        def written_while_looking(seconds):
            if not list(recados.pasta().glob("*.jsonl")):
                self.hold("[junta] gravada depois")
        code, text = self.wake("[junta] gravada depois", pausa=written_while_looking)
        self.assertEqual(code, 2)
        self.assertIn("gravada depois", text)

    def test_message_never_written_does_not_wait(self):
        slept = []
        self.assertEqual(self.wake("[junta] nunca gravada", dormir=slept.append), (0, ""))
        self.assertEqual(slept, [])

    def test_wake_waits_for_a_turn_that_holds_its_message(self):
        self.hold("[junta] em entrega")
        recados.tomar("s1")  # um turno reservou e foi cancelado antes de confirmar
        slept = []

        def sleep(seconds):
            slept.append(seconds)
            if len(slept) == 2:  # a reserva envelhece
                for path in recados.pasta().glob("*.reserva"):
                    os.utime(path, (time.time() - recados.ORFAO - 5,) * 2)
        code, text = self.wake("[junta] em entrega", dormir=sleep)
        self.assertEqual((code, len(slept)), (2, 2))
        self.assertIn("em entrega", text)

    def test_writer_waits_for_the_queue_lock(self):
        done = []
        with recados.fila("s1"):
            writer = threading.Thread(target=lambda: done.append(self.hold("[junta] concorrente")))
            writer.start()
            writer.join(0.3)
            self.assertTrue(writer.is_alive())  # espera a trava em vez de gravar no arquivo que está sendo tomado
        writer.join(5)
        self.assertEqual(len(done), 1)
        self.assertIn("concorrente", recados.tomar("s1")[0])

    # 5. Conversa que não voltou: depois de 7 dias, a fila some, com contagem no log.
    def test_old_queues_expire_with_a_count(self):
        self.hold("[recado] velho", session="fechada")
        old = time.time() - recados.PRAZO - 10
        for path in recados.pasta().glob("*.jsonl"):
            os.utime(path, (old, old))
        self.hold("[recado] novo", session="outra")
        self.assertEqual(len(self.files("*.jsonl")), 1)
        self.assertIn("vencido", [item["result"] for item in self.stats()])

    def test_old_messages_in_a_live_queue_expire(self):
        recados.segurar(self.event("[recado] antigo"), agora=time.time() - recados.PRAZO - 10)
        self.hold("[recado] atual")
        text = recados.tomar("s1")[0]
        self.assertNotIn("antigo", text)
        self.assertIn("atual", text)
        self.assertEqual(self.stats()[-1], dict(self.stats()[-1], result="vencido", mensagens=1))

    def test_wake_hook_is_registered_in_background(self):
        root = Path(__file__).resolve().parents[3]
        groups = json.loads((root / "hooks/claude.json").read_text(encoding="utf-8"))["hooks"]["UserPromptSubmit"]
        entry = groups[0]["hooks"][0]
        self.assertTrue(entry["asyncRewake"])
        self.assertGreater(entry["timeout"], 20 + recados.ESPERA + recados.ORFAO + 5)
        self.assertIn("--acordar", entry["args"])


class HookInteiroTest(Base):
    """Sem mock do pedido: o texto da abertura e das regras entra na conta do limite."""

    def setUp(self):
        super().setUp()
        git = patch.object(hook, "git", side_effect=lambda cwd, *args: "582-x" if args == ("branch", "--show-current")
                           else "c1" if args == ("rev-parse", "HEAD") else "")
        git.start(); self.addCleanup(git.stop)

    def test_whole_prompt_output_stays_within_the_host_limit(self):
        for number in range(8):
            self.hold("[junta] item %d %s" % (number, "q" * 1500))
        output, after = hook.respond(dict(hook_event_name="UserPromptSubmit", session_id="s1", cwd=self.tmp.name,
                                          prompt="vamos continuar a tarefa do cadastro de clientes"), None)
        for action in after:
            action()
        text = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("item 0", text)
        self.assertLessEqual(len(text), 10_000)
        self.assertRegex(text, r"Ficaram \d para o próximo turno")


if __name__ == "__main__":
    unittest.main()
