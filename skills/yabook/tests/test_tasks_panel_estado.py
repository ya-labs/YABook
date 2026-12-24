"""Estado por máquina no painel de métricas: cada máquina conta só os próprios lembretes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from tasks_runtime import panel


class PanelStateTest(unittest.TestCase):
    def test_undelivered_reminders_add_the_latest_state_of_each_machine(self):
        rows = [dict(dia=day, maquina=machine, tarefas=dict(lembretes=dict(agente=dict(entregues=0, sem_entrega_7_dias=stale))))
                for day, machine, stale in (("2026-12-10", "casa", 5), ("2026-12-11", "casa", 2), ("2026-12-11", "trabalho", 1))]
        self.assertEqual(panel.build(rows)["tarefas"]["lembretes"]["agente"]["sem_entrega_7_dias"], 3)

    def test_later_day_without_reminders_means_all_were_delivered(self):
        rows = [dict(dia="2026-12-10", maquina="casa", tarefas=dict(lembretes=dict(agente=dict(sem_entrega_7_dias=1)))),
                dict(dia="2026-12-12", maquina="casa", tarefas=dict(horas=1))]  # contagem zero não grava `lembretes`
        self.assertEqual(panel.build(rows)["tarefas"]["lembretes"]["agente"]["sem_entrega_7_dias"], 0)


if __name__ == "__main__":
    unittest.main()
