"""Instalador e rodada automática da janela do YABook (#1135), com o agendador e o aviso do sistema trocados por programas falsos."""
import contextlib
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

from test_launcher import Base

import scheduler
import yabook_automatic as automatic
import yabook_install as installer
import yabook_pcs as pcs

FAKE = "import json, sys\nopen(%r, 'a', encoding='utf-8').write(json.dumps(sys.argv[1:]) + '\\n')\n"


class InstallTest(Base):
    def setUp(self):
        super().setUp()
        self.calls = self.base / "chamadas.jsonl"
        (self.base / "falso.py").write_text(FAKE % str(self.calls), encoding="utf-8")
        fake = [sys.executable, str(self.base / "falso.py")]
        for item in (patch.dict(os.environ, XDG_CONFIG_HOME=str(self.base / "xdg"), XDG_DATA_HOME=str(self.base / "dados")),
                     patch.multiple(scheduler, SYSTEMCTL=fake, kind=lambda: "systemd"), patch.object(automatic, "NOTIFY", fake),
                     patch.object(pcs, "_in_worktree", return_value=False), patch.object(installer, "python", return_value="/usr/bin/python3")):
            item.start()
            self.addCleanup(item.stop)
        self.write(memory_root=self.folder("memoria"), tasks=dict(root=self.folder("tasks")), plano=dict(docs=self.folder("docs")), outro=1)
        self.before = json.loads(self.config.read_text(encoding="utf-8"))

    def said(self):
        lines = [json.loads(line) for line in self.calls.read_text(encoding="utf-8").splitlines()] if self.calls.exists() else []
        self.calls.unlink(missing_ok=True)
        return lines

    def settings(self):
        return json.loads(self.config.read_text(encoding="utf-8"))

    def run_quiet(self, action, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
            code = (installer.install if action == "instalar" else installer.uninstall)(self.config, *args)
        return code, out.getvalue()

    @unittest.skipIf(os.name == "nt", "o instalador é do Linux")
    def test_install_and_uninstall_leave_everything_as_before(self):
        listing = lambda: sorted(str(path.relative_to(self.base)) for path in self.base.rglob("*") if ".git" not in path.parts and path.is_file())
        old = listing()
        code, text = self.run_quiet("instalar", True, True)
        self.assertEqual(code, 0, text)
        self.assertIn("Memória e Tasks", text)
        menu, folder = installer.places()
        self.assertIn("Exec=", menu.read_text(encoding="utf-8"))
        self.assertEqual(self.settings()["pcs_iguais"]["janela"], dict(partes=["memoria", "tasks"], agendador="systemd"))
        self.assertFalse(self.settings()["pcs_iguais"].get("ligado"))  # uma versão anterior leria isto como a rodada das três partes
        timer = (self.base / "xdg/systemd/user" / (scheduler.NAME + ".timer")).read_text(encoding="utf-8")
        self.assertIn("OnCalendar=0/2:00\n", timer)
        self.assertIn("OnStartupSec=2min\n", timer)
        self.assertEqual(self.run_quiet("instalar", True, True)[0], 0)  # de novo não atrapalha a volta
        code, text = self.run_quiet("desinstalar", True)
        self.assertEqual((code, self.settings()), (0, self.before), text)
        self.calls.unlink()
        self.assertEqual(listing(), old)
        self.assertIn("não está instalada", self.run_quiet("desinstalar", True)[1])

    @unittest.skipIf(os.name == "nt", "o instalador é do Linux")
    def test_without_a_yes_nothing_changes(self):
        with patch("sys.stdin", io.StringIO()), self.assertRaisesRegex(ValueError, "--sim"):
            self.run_quiet("instalar", False, True)
        self.assertEqual((self.settings(), installer.places()[0].exists(), self.said()), (self.before, False, []))

    @unittest.skipIf(os.name == "nt", "o instalador é do Linux")
    def test_a_foreign_shortcut_is_kept(self):
        menu = installer.places()[0]
        menu.parent.mkdir(parents=True)
        menu.write_text("[Desktop Entry]\nName=Outro\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "outro atalho"):
            self.run_quiet("instalar", True, False)
        self.assertIn("Outro", menu.read_text(encoding="utf-8"))

    def test_the_shortcut_command_is_quoted(self):
        self.assertEqual(installer.quoted("/casa/100% meu"), '"/casa/100%% meu"')
        self.assertEqual(installer.quoted('a"$b'), '"a\\\\"\\\\$b"')

    @unittest.skipIf(os.name == "nt", "a automática é do Linux")
    def test_another_schedule_is_not_replaced(self):
        self.write(memory_root=self.before["memory_root"], pcs_iguais=dict(ligado=True, olhar=True))
        with self.assertRaisesRegex(ValueError, "outro jeito"):
            automatic.on(self.config)
        self.assertEqual((self.said(), automatic.state(self.config)["pode"]), ([], False))
        self.assertIn("já estava", automatic.off(self.config))
        self.assertTrue(self.settings()["pcs_iguais"]["ligado"])

    @unittest.skipIf(os.name == "nt", "a automática é do Linux")
    def test_turning_off_returns_the_old_options(self):
        old = dict(ligado=False, exigir_termos=True, repositorios=["memoria", "docs"])
        self.write(**dict(self.before, pcs_iguais=old))
        self.assertIn("Ligada: Memória,", automatic.on(self.config))
        self.assertEqual(automatic.state(self.config)["texto"], "Memória, a cada 2 horas e quando o PC liga. O Docs só sincroniza quando você pedir.")
        self.write(**dict(self.settings(), pcs_iguais=dict(self.settings()["pcs_iguais"], exigir_termos=False)))  # mudou depois de ligar
        automatic.off(self.config)
        self.assertEqual(self.settings()["pcs_iguais"], dict(old, exigir_termos=False))

    @unittest.skipIf(os.name == "nt", "o instalador é do Linux")
    def test_uninstall_keeps_the_other_round_turned_on_later(self):
        self.run_quiet("instalar", True, True)
        pcs.turn_on(self.config)
        self.assertNotIn("janela", self.settings()["pcs_iguais"])
        self.said()
        self.assertEqual(self.run_quiet("desinstalar", True)[0], 0)
        self.assertTrue((self.config.parent / "pcs-iguais/iniciar.py").exists())
        self.assertEqual((self.settings()["pcs_iguais"]["ligado"], self.said()), (True, []))

    @unittest.skipIf(os.name == "nt", "o instalador é do Linux")
    def test_uninstall_stops_when_the_configuration_cannot_be_read(self):
        self.run_quiet("instalar", True, True)
        self.config.write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_quiet("desinstalar", True)
        self.assertTrue((self.config.parent / "pcs-iguais/iniciar.py").exists())

    @unittest.skipIf(os.name == "nt", "a automática é do Linux")
    def test_a_refused_schedule_leaves_nothing_and_can_be_repeated(self):
        broken = [sys.executable, "-c", "import sys; sys.exit('recusou')"]
        with patch.object(scheduler, "SYSTEMCTL", broken), self.assertRaisesRegex(ValueError, "recusou"):
            automatic.on(self.config)
        self.assertEqual((self.settings(), (self.config.parent / "pcs-iguais/iniciar.py").exists()), (self.before, False))
        automatic.on(self.config)
        with patch.object(scheduler, "SYSTEMCTL", broken), self.assertRaisesRegex(ValueError, "recusou"):
            automatic.off(self.config)
        self.assertTrue(automatic.state(self.config)["ligada"])

    def test_turning_off_keeps_a_round_turned_on_by_an_older_version(self):
        self.write(**dict(self.before, pcs_iguais=dict(ligado=True, janela=dict(partes=["tasks"], agendador="systemd"))))
        automatic.off(self.config)
        self.assertEqual((self.settings()["pcs_iguais"], self.said()), (dict(ligado=True), []))

    def test_the_automatic_round_only_touches_its_parts(self):
        self.write(**dict(self.before, pcs_iguais=dict(janela=dict(partes=["memoria", "tasks"], agendador="systemd"))))
        done = []
        steps = {name: (lambda cfg, root, found, say, name=name: done.append(name)) for name in pcs.STEPS}
        with patch.object(pcs, "STEPS", steps), patch.object(pcs, "publish") as publish:
            pcs.round_once(self.config)
            self.assertEqual(sorted(done), ["memoria", "tasks"])
            publish.assert_not_called()
            done.clear()
            pcs.round_once(self.config, asked=[])
        self.assertEqual(sorted(done), ["docs", "memoria", "tasks"])  # o botão continua com as três

    def test_each_new_problem_warns_once(self):
        self.write(**dict(self.before, pcs_iguais=dict(janela=dict(partes=["memoria", "tasks"], agendador="systemd"))))
        self.state(tasks=(["conflito"], []), docs=(["conflito"], []))
        automatic.warn(self.config, False)
        automatic.warn(self.config, False)
        (call,) = self.said()
        self.assertIn("Tasks: A mesma coisa mudou", call[-1])
        self.assertNotIn("Docs", call[-1])
        self.state(tasks=([], []))
        automatic.warn(self.config, False)
        self.state(tasks=(["conflito"], []))
        automatic.warn(self.config, True)
        (call,) = self.said()
        self.assertIn("parou no meio", call[-1])

    def test_without_the_system_warning_it_tries_again(self):
        self.write(**dict(self.before, pcs_iguais=dict(janela=dict(partes=["tasks"], agendador="systemd"))))
        self.state(tasks=(["conflito"], []))
        with patch.object(automatic, "NOTIFY", [str(self.base / "nao-existe")]):
            automatic.warn(self.config, False)
        automatic.warn(self.config, False)
        self.assertEqual(len(self.said()), 1)


if __name__ == "__main__":
    unittest.main()
