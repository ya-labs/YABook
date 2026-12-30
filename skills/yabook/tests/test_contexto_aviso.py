"""Aviso de contexto grande (#1267): uma vez por limite, para quem precisa saber, sem erro e sem ler a gravação inteira."""
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "skills/yabook/scripts"))
import contexto_aviso as contexto
import modelo_sombra as sombra
import yabook_hook as hook
from tasks_runtime import tokens


def resposta(total, **extra):
    usage = dict(input_tokens=2, cache_read_input_tokens=total - 1002, cache_creation_input_tokens=1000, output_tokens=9_000)
    return dict(dict(type="assistant", isSidechain=False, message=dict(id="m", model="claude-opus-5", usage=usage)), **extra)


COMPACTOU = dict(type="system", subtype="compact_boundary", isSidechain=False, uuid="c1", timestamp="2026-12-30T01:30:00.000Z",
                 compactMetadata=dict(preTokens=156_000, postTokens=12_000))


# Limites dos testes, fixos no config: trocar o padrão só mexe em `test_default_limits_and_when_to_change`.
LIMITES = dict(chat=[150_000, 250_000], ajudante=120_000)
# Um hook em processo próprio: espera a largada, demora entre ler e apagar e, como o Windows às vezes faz, apaga sem erro
# um arquivo que o outro já apagou.
DISPUTA = """
import json, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import contexto_aviso
ler, apagar = Path.read_text, Path.unlink
def devagar(path, *args, **options):
    texto = ler(path, *args, **options)
    if path.suffix == ".aviso":
        time.sleep(0.2)
    return texto
Path.read_text = devagar
Path.unlink = lambda path, missing_ok=False: apagar(path, missing_ok=True)
event, cfg = json.loads(sys.argv[2])
print("pronto", flush=True)
sys.stdin.readline()
print(contexto_aviso.aviso(event, cfg, Path(sys.argv[3])).count("YABook:"))
"""
ENCHER = dict(type="user", message=dict(content="x" * tokens.TAIL))  # sozinha, passa de 512 KB


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        env = patch.dict(os.environ, YABOOK_CONFIG=str(self.home / "config.json"), YABOOK_STATE=str(self.home / "sessions"),
                         YABOOK_QUEUE=str(self.home / "queue"))
        env.start(); self.addCleanup(env.stop)
        self.chat = self.home / "s1.jsonl"
        self.ligar()

    def ligar(self, **opcoes):
        self.config = dict(avisar_contexto=dict(LIMITES, ligado=True, **opcoes))
        (self.home / "config.json").write_text(json.dumps(self.config), encoding="utf-8")

    def gravar(self, *linhas, path=None):
        path = path or self.chat
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(linha) + "\n" for linha in linhas), encoding="utf-8")
        return path

    def evento(self, nome="PostToolUse", **extra):
        base = dict(hook_event_name=nome, session_id="s1", cwd=self.tmp.name, transcript_path=str(self.chat))
        base.update(dict(prompt="segue") if nome == "UserPromptSubmit" else dict(tool_name="Bash", tool_input=dict(command="ls")))
        return dict(base, **extra)

    def responder(self, *args, **extra):
        saida = hook.respond(self.evento(*args, **extra), None)[0]
        self.assertNotIn("decision", saida)
        dados = saida.get("hookSpecificOutput") or {}
        return "\n".join(linha for linha in dados.get("additionalContext", "").split("\n") if "mil tokens" in linha)

    def registro(self):
        path = self.home / contexto.REGISTRO
        return [json.loads(linha) for linha in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def com(self, total, **extra):
        self.gravar(resposta(total))
        return self.responder(**extra)


class TamanhoTest(Base):
    def test_only_the_last_answer_counts(self):
        self.gravar(resposta(90_000), resposta(100_000), dict(type="user", message=dict(content="usage")))
        self.assertEqual(tokens.current(self.chat)[0], 100_000)

    def test_helper_lines_do_not_count_in_the_chat_and_count_in_its_own_file(self):
        self.gravar(resposta(100_000), resposta(300_000, isSidechain=True))
        self.assertEqual(tokens.current(self.chat)[0], 100_000)
        self.assertEqual(tokens.current(self.chat, subagent=True)[0], 300_000)

    def test_answer_with_steps_uses_the_last_one(self):
        linha = resposta(200_000)
        passo = lambda total, tipo: dict(type=tipo, input_tokens=total)
        linha["message"]["usage"]["iterations"] = [passo(90_000, "message"), passo(110_000, "message"), passo(7, "advisor_message")]
        self.gravar(linha)
        self.assertEqual(tokens.current(self.chat)[0], 110_000)

    def test_local_message_without_usage_does_not_hide_the_answer(self):
        self.gravar(resposta(160_000), dict(type="assistant", message=dict(model="<synthetic>", usage=dict(input_tokens=0))))
        self.assertEqual(tokens.current(self.chat)[0], 160_000)

    def test_compacted_without_a_new_answer_is_zero(self):
        self.gravar(resposta(260_000), COMPACTOU)
        self.assertEqual(tokens.current(self.chat)[0], 0)

    def test_reads_only_the_last_4_mb_once(self):
        self.gravar(resposta(160_000), ENCHER, ENCHER)
        for ajudante in (False, True):
            self.assertEqual(tokens.current(self.chat, ajudante)[0], 160_000)
        self.gravar(resposta(160_000), *[ENCHER] * 10)
        starts, original = [], tokens.entries
        with patch.object(tokens, "entries", side_effect=lambda path, start, marks: starts.append(start) or original(path, start, marks)):
            self.assertIsNone(tokens.current(self.chat)[0])
        size = self.chat.stat().st_size
        self.assertEqual([size - start for start in starts], [4 * 1024 * 1024])

    def test_missing_cut_empty_or_unknown_file_gives_no_notice_and_no_error(self):
        inteira = json.dumps(resposta(300_000))
        estranhos = [b"", b"\0" * 50, inteira[:-20].encode(), b"[1]\n\"usage\"\n{\"usage\": 1}\n",
                     json.dumps(dict(type="assistant", message=dict(usage="muito"))).encode(),
                     json.dumps(dict(type="assistant", message=dict(usage=dict(input_tokens="300000")))).encode(),
                     json.dumps(dict(type="event_msg", payload=dict(type="token_count"))).encode()]
        for conteudo in estranhos:
            self.chat.write_bytes(conteudo)
            self.assertEqual(self.responder(), "", conteudo[:40])
        self.chat.unlink()
        for path in (str(self.chat), self.tmp.name, "", None, 3):
            self.assertEqual(self.responder(transcript_path=path), "", path)

    def test_cut_last_line_keeps_the_previous_answer(self):
        self.chat.write_text(json.dumps(resposta(160_000)) + "\n" + json.dumps(resposta(170_000))[:-30], encoding="utf-8")
        self.assertEqual(tokens.current(self.chat)[0], 160_000)


class ChatTest(Base):
    def test_each_limit_warns_once(self):
        self.assertEqual(self.com(149_999), "")
        self.assertIn("limite de 150 mil", self.com(150_000))
        self.assertEqual(self.com(200_000), "")
        self.assertIn("primeira pausa segura", self.com(251_000))
        self.assertEqual(self.com(300_000), "")

    def test_message_says_the_size_and_what_to_do(self):
        texto = self.com(163_000)
        for parte in ("163 mil tokens", "limite de 150 mil", "passagem curta", "na próxima etapa concluída"):
            self.assertIn(parte, texto)
        self.assertLess(len(texto), 330)

    def test_jump_above_both_limits_gives_only_the_biggest(self):
        texto = self.com(262_000)
        self.assertEqual((texto.count("YABook:"), "limite de 250 mil" in texto), (1, True))
        self.assertEqual(self.com(263_000), "")

    def test_small_variation_does_not_repeat_and_a_real_drop_does(self):
        self.assertTrue(self.com(151_000))
        self.assertEqual((self.com(148_000), self.com(152_000)), ("", ""))
        self.assertEqual(self.com(60_000), "")
        self.assertTrue(self.com(151_000))

    def test_limit_returns_only_below_80_percent(self):
        self.assertTrue(self.com(151_000))
        self.assertEqual((self.com(121_000), self.com(152_000)), ("", ""))
        self.assertEqual(self.com(119_000), "")
        self.assertTrue(self.com(152_000))

    def test_partial_drop_restores_only_the_limit_left_behind(self):
        self.assertTrue(self.com(260_000))
        self.assertEqual(self.com(170_000), "")
        self.assertIn("250 mil", self.com(255_000))

    def test_compaction_restores_every_limit(self):
        self.assertTrue(self.com(155_000))
        self.gravar(resposta(155_000), COMPACTOU, resposta(130_000))  # medida só depois da resposta seguinte
        self.assertEqual(self.responder(), "")
        self.gravar(resposta(155_000), COMPACTOU, resposta(130_000), resposta(150_500))
        self.assertTrue(self.responder())
        self.assertEqual(self.responder(), "")

    def test_compaction_far_from_the_next_answer_is_seen(self):
        self.assertTrue(self.com(155_000))
        depois = [COMPACTOU, ENCHER, ENCHER, resposta(130_000)]
        self.gravar(resposta(155_000), *depois)
        self.assertEqual(self.responder(), "")
        self.gravar(resposta(155_000), *depois, resposta(151_000))
        self.assertTrue(self.responder())
        self.assertEqual([item["evento"] for item in self.registro()], ["aviso", "compactacao", "aviso"])

    def test_many_compactions_in_the_window_are_recorded_once(self):
        quedas = lambda de, ate: [linha for numero in range(de, ate) for linha in (
            dict(COMPACTOU, uuid="c%d" % numero, timestamp="2026-12-30T01:%02d:00.000Z" % numero), resposta(40_000))]
        self.gravar(*quedas(0, 25), resposta(155_000))
        self.assertEqual([bool(self.responder()) for _ in range(4)], [True, False, False, False])
        self.assertEqual(len(self.registro()), 26)
        self.gravar(*quedas(24, 27), resposta(155_000))  # as antigas saíram do trecho lido e chegaram duas
        self.assertEqual([bool(self.responder()) for _ in range(2)], [True, False])
        self.assertEqual([item["evento"] for item in self.registro()[26:]], ["compactacao"] * 2 + ["aviso"])
        self.gravar(*quedas(20, 25), resposta(155_000))  # outro hook leu antes das duas e chegou depois
        self.assertEqual((self.responder(), len(self.registro())), ("", 29))

    def test_prompt_also_warns_and_keeps_the_event_name(self):
        self.gravar(resposta(160_000))
        saida = hook.respond(self.evento("UserPromptSubmit"), None)[0]["hookSpecificOutput"]
        self.assertEqual(saida["hookEventName"], "UserPromptSubmit")
        self.assertIn("160 mil tokens", saida["additionalContext"])
        self.gravar(resposta(260_000))
        self.assertEqual(hook.respond(self.evento(), None)[0]["hookSpecificOutput"]["hookEventName"], "PostToolUse")

    def test_end_of_answer_never_carries_the_notice(self):
        self.gravar(resposta(260_000))
        with patch.object(contexto, "aviso", side_effect=AssertionError("mediu no Stop")):
            self.assertEqual(hook.run(self.evento("Stop", last_assistant_message="fim")), {})
            self.assertEqual(self.responder("Stop", last_assistant_message="fim"), "")

    def test_two_tools_at_once_warn_once(self):
        self.gravar(resposta(160_000))
        saidas = []
        chamar = lambda: saidas.append(contexto.aviso(self.evento(), self.config, self.home / "contexto"))
        juntos = [threading.Thread(target=chamar) for _ in range(4)]
        for item in juntos: item.start()
        for item in juntos: item.join()
        self.assertEqual(len(list(filter(None, saidas))), 1)

    def test_no_room_leaves_the_notice_for_the_next_event(self):
        self.gravar(resposta(160_000))
        cheio = dict(hookSpecificOutput=dict(hookEventName="PostToolUse", additionalContext="x" * 9_000))
        self.assertEqual(hook.with_size(cheio, self.evento()), cheio)
        self.assertTrue(self.responder())

    def test_default_limits_and_when_to_change(self):
        self.assertEqual(contexto.limites(dict(avisar_contexto=dict(ligado=True))), ((250_000, 300_000), 200_000))
        (self.home / "config.json").write_text(json.dumps(dict(avisar_contexto=dict(ligado=True))), encoding="utf-8")
        self.assertEqual(self.com(249_999), "")
        self.assertRegex(self.com(250_000), "limite de 250 mil.* na próxima etapa concluída")
        self.assertRegex(self.com(300_000), "limite de 300 mil.* na primeira pausa segura")

    def test_limits_come_from_the_config_and_invalid_ones_keep_the_default(self):
        self.ligar(chat=[50_000])
        self.assertIn("limite de 50 mil", self.com(51_000))
        for ruim in ([], "150000", [True], [-1], [1.5], None):
            self.assertEqual(contexto.limites(dict(avisar_contexto=dict(ligado=True, chat=ruim, ajudante="x"))),
                             (contexto.CHAT, contexto.AJUDANTE), ruim)


class DesligadoTest(Base):
    def test_off_by_default_and_does_not_read_the_recording(self):
        self.gravar(resposta(300_000))
        for cfg in ({}, dict(avisar_contexto={}), dict(avisar_contexto=True), dict(avisar_contexto=dict(ligado=False))):
            (self.home / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
            with patch.object(tokens, "entries", side_effect=AssertionError("leu a gravação")) as leitura:
                self.assertEqual((self.responder(), self.responder("UserPromptSubmit")), ("", ""))
                sombra.avisar_tamanho(dict(session_id="s1", agent_id="a1", agent_transcript_path=str(self.chat)))
                contexto.limpou(dict(session_id="s1", reason="clear", transcript_path=str(self.chat)), cfg, self.home / "contexto")
                contexto.nasceu_limpa(dict(session_id="s2"), cfg, self.home / "contexto")
                leitura.assert_not_called()
        self.assertEqual(self.registro(), [])
        self.assertFalse((self.home / "contexto").exists())


class AjudanteTest(Base):
    def parar(self, total, quem="a1", **ficha):
        path = self.gravar(resposta(total, isSidechain=True), path=self.home / ("s1/subagents/agent-%s.jsonl" % quem))
        dados = dict(dict(toolUseId="t-" + quem, description="Ajustar a tela"), **ficha)
        path.with_name("agent-%s.meta.json" % quem).write_text(json.dumps(dados), encoding="utf-8")
        evento = dict(hook_event_name="SubagentStop", session_id="s1", agent_id=quem, agent_type="claude",
                      transcript_path=str(self.chat), agent_transcript_path=str(path))
        with patch("sys.stdout", new_callable=io.StringIO) as saida:
            self.assertEqual(sombra.hook_fim(io.StringIO(json.dumps(evento))), 0)
        self.assertEqual(saida.getvalue(), "")  # texto no SubagentStop manteria o ajudante rodando

    def test_opener_is_told_once_in_its_next_event(self):
        self.parar(119_000)
        self.assertEqual(self.responder(), "")
        self.parar(134_000)
        texto = self.responder("UserPromptSubmit", prompt="<task-notification>fim</task-notification>")
        for parte in ('"Ajustar a tela" (a1)', "134 mil tokens", "limite de 120 mil",
                      "Não mande outro pedido a ele: abra um novo com uma passagem curta"):
            self.assertIn(parte, texto)
        self.parar(140_000)
        self.assertEqual(self.responder(), "")

    def test_two_hooks_at_once_deliver_once(self):
        self.parar(134_000)
        args = [sys.executable, "-c", DISPUTA, str(ROOT / "skills/yabook/scripts"), json.dumps([self.evento(), self.config]),
                str(self.home / "contexto")]
        hooks = [subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(2)]
        for item in hooks: self.assertEqual(item.stdout.readline(), "pronto\n")
        for item in hooks: item.stdin.write("ja\n"); item.stdin.flush()
        self.assertEqual(sorted(item.communicate(timeout=60)[0].strip() for item in hooks), ["0", "1"])

    def test_busy_lock_leaves_the_helper_notice_for_the_next_event(self):
        self.gravar(resposta(160_000)); self.assertTrue(self.responder())
        self.parar(134_000)
        with contexto._trava(self.home / "contexto"):
            self.assertEqual(self.responder(), "")
        self.assertIn("(a1)", self.responder())

    def test_no_notice_waiting_does_not_open_the_lock(self):
        with patch.object(contexto, "_trava", side_effect=AssertionError("abriu a trava")):
            self.assertEqual(contexto._dos_ajudantes(self.evento(), contexto._base(self.evento(), self.home / "contexto")), [])

    def test_helper_that_shrank_warns_again(self):
        self.parar(134_000); self.assertTrue(self.responder())
        self.parar(50_000); self.assertEqual(self.responder(), "")
        self.parar(125_000); self.assertTrue(self.responder())

    def test_helper_opened_by_another_helper_tells_that_one(self):
        self.parar(134_000, quem="filho", parentAgentId="pai")
        self.assertEqual(self.responder(), "")
        self.assertEqual(self.responder(agent_id="outro"), "")
        self.assertIn("(filho)", self.responder(agent_id="pai"))

    def test_notice_the_opener_did_not_take_goes_to_the_chat(self):
        self.parar(134_000, quem="filho", parentAgentId="pai")
        guardado, = (self.home / "contexto").glob("*.pai.aviso")
        os.utime(guardado, (time.time() - contexto.ESPERA - 60,) * 2)
        self.assertEqual(self.responder(agent_id="outro"), "")
        self.assertIn("(filho)", self.responder())
        self.assertEqual((self.responder(), self.responder(agent_id="pai")), ("", ""))

    def test_answer_far_from_the_end_of_the_helper_is_measured(self):
        with patch.object(self, "gravar", side_effect=lambda linha, path: Base.gravar(self, linha, ENCHER, ENCHER, path=path)):
            self.parar(134_000)
        self.assertTrue(self.responder())

    def test_notice_that_failed_to_be_saved_is_tried_again(self):
        gravar = Path.write_text

        def cheio(path, *args, **options):
            if path.suffix == ".aviso":
                raise OSError(28, "disco cheio")
            return gravar(path, *args, **options)
        pasta = self.home / "contexto"
        evento = dict(session_id="s1", agent_id="a1", agent_transcript_path=str(self.gravar(resposta(134_000, isSidechain=True))))
        with patch.object(Path, "write_text", cheio):
            contexto.ajudante_parou(evento, dict(toolUseId="t"), self.config, pasta)
        self.assertEqual(list(pasta.glob("*.aviso")), [])
        contexto.ajudante_parou(evento, dict(toolUseId="t"), self.config, pasta)
        self.assertEqual(len(list(pasta.glob("*.aviso"))), 1)

    def test_event_of_a_helper_does_not_measure_the_chat(self):
        self.gravar(resposta(260_000))
        self.assertEqual(self.responder(agent_id="a9"), "")
        self.assertTrue(self.responder())

    def test_many_helpers_come_in_parts_and_none_is_lost(self):
        for numero in range(5):
            self.parar(130_000, quem="a%d" % numero)
        self.assertEqual([self.responder().count("YABook:") for _ in range(3)], [3, 2, 0])

    def test_internal_agent_and_strange_event_are_ignored(self):
        self.parar(200_000, toolUseId=None)
        self.parar(200_000, parentAgentId="../fora")
        self.assertEqual(self.responder(), "")
        for evento in ({}, dict(session_id="s1"), dict(agent_transcript_path=3)):
            sombra.avisar_tamanho(evento)

    def test_failure_of_the_notice_keeps_the_record_of_the_end(self):
        with patch.object(contexto, "ajudante_parou", side_effect=OSError("cheio")):
            self.parar(134_000)
        self.assertIn('"agent_id": "a1"', sombra.fim_path().read_text(encoding="utf-8"))


    def test_record_has_the_card_of_the_opening(self):
        (self.home / "modelo-sombra.jsonl").write_text(json.dumps(dict(forma="subagente", tool_use_id="t-a1", card=77)) + "\n",
                                                       encoding="utf-8")
        self.parar(134_000); self.parar(134_000, quem="a2")
        self.assertEqual([(item["quem"], item["ajudante"], item["antes"], item["card"]) for item in self.registro()],
                         [("ajudante", "a1", 134_000, 77), ("ajudante", "a2", 134_000, None)])


class RegistroTest(Base):
    def test_notice_and_compaction_become_one_line_each_only_with_numbers(self):
        self.gravar(resposta(155_000)); self.responder(); self.responder()
        self.gravar(resposta(155_000), COMPACTOU); self.responder()
        self.gravar(resposta(155_000), COMPACTOU, resposta(40_000), resposta(41_000)); self.responder(); self.responder()
        aviso, queda = self.registro()
        self.assertRegex(aviso.pop("hora"), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d-03:00$")
        self.assertEqual(aviso, dict(evento="aviso", conversa="s1", quem="chat", ajudante=None, antes=155_000, depois=None,
                                     limite=150_000, card=None))
        self.assertEqual(queda, dict(hora="2026-12-29T22:30:00-03:00", evento="compactacao", conversa="s1", quem="chat",
                                     ajudante=None, antes=156_000, depois=40_000, limite=None, card=None))

    def test_clear_records_the_size_of_each_side(self):
        self.gravar(resposta(210_000))
        fim = dict(session_id="s1", reason="clear", transcript_path=str(self.chat))
        for evento in (fim, dict(fim, reason="other"), {}):
            contexto.limpou(evento, self.config, self.home / "contexto")
        with patch.object(hook, "open_conversation", return_value=({}, [])):
            hook.respond(self.evento("SessionStart", source="clear", session_id="s2"), None)
        self.gravar(); self.responder(session_id="s2")
        self.gravar(resposta(70_000)); self.responder(session_id="s2"); self.responder(session_id="s2")
        self.assertEqual([(item["evento"], item["conversa"], item["antes"], item["depois"]) for item in self.registro()],
                         [("limpeza", "s1", 210_000, None), ("limpeza", "s2", None, 70_000)])

    def test_registered_clear_hook_records_the_size(self):
        self.gravar(resposta(210_000))
        grupos = json.loads((ROOT / "hooks/claude.json").read_text(encoding="utf-8"))["hooks"]["SessionEnd"]
        comando, = [item for grupo in grupos if re.fullmatch(grupo["matcher"], "clear") for item in grupo["hooks"]]
        args = [arg.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)) for arg in comando["args"]]
        evento = dict(hook_event_name="SessionEnd", session_id="s1", reason="clear", transcript_path=str(self.chat))
        subprocess.run([sys.executable, *args], input=json.dumps(evento), text=True, encoding="utf-8", timeout=60)
        self.assertEqual([(item["evento"], item["antes"]) for item in self.registro()], [("limpeza", 210_000)])

    def test_known_card_goes_with_the_line(self):
        with patch.object(sombra, "card_ativo", return_value=("id", 42, 3)):
            self.com(160_000)
        self.assertEqual(self.registro()[0]["card"], 42)

    def test_failure_to_record_keeps_the_notice(self):
        with patch.object(sombra, "_anexar", side_effect=OSError("cheio")):
            self.assertTrue(self.com(160_000))

    def test_file_does_not_grow_without_limit(self):
        with patch.object(sombra, "LIMITE", 10):
            for total in (160_000, 60_000, 160_000, 60_000, 160_000):
                self.com(total)
        self.assertEqual(len(self.registro()), 1)
        self.assertEqual(sorted(path.name for path in self.home.glob("contexto-trocas.jsonl*")),
                         ["contexto-trocas.jsonl", "contexto-trocas.jsonl.1", "contexto-trocas.jsonl.lock"])


class LimpezaTest(Base):
    def test_old_records_leave_when_a_new_one_is_written(self):
        pasta = self.home / "contexto"; pasta.mkdir()
        velho = pasta / "velho.json"; velho.write_text("{}", encoding="utf-8")
        os.utime(velho, (time.time() - contexto.PRAZO - 60,) * 2)
        self.assertTrue(self.com(160_000))
        self.assertFalse(velho.exists())

    def test_old_record_that_fails_does_not_take_the_notice_nor_stop_the_cleaning(self):
        pasta = self.home / "contexto"; pasta.mkdir()
        nomes = ("a.json", "b.json", "c.json")
        for nome in nomes:
            (pasta / nome).write_text("{}", encoding="utf-8")
            os.utime(pasta / nome, (time.time() - contexto.PRAZO - 60,) * 2)
        apagar = Path.unlink

        def preso(path, *args, **options):
            if path.name == "b.json":
                raise PermissionError(13, "em uso")
            return apagar(path, *args, **options)
        with patch.object(Path, "unlink", preso):
            self.assertTrue(self.com(160_000))
        self.assertEqual([nome for nome in nomes if (pasta / nome).exists()], ["b.json"])


if __name__ == "__main__":
    unittest.main()
