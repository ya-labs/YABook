"""Liga e desliga um comando que se repete no agendador do sistema: Windows, systemd do usuário ou cron.

Sem administrador e sem senha: roda só com a pessoa conectada. Os programas ficam em constantes para os testes trocarem.
"""
import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from tasks_runtime import processes
from tasks_runtime.store import atomic_write

NAME = "yabook-pcs-iguais"
MINUTES = 5
SCHTASKS, SYSTEMCTL, CRONTAB = ["schtasks"], ["systemctl", "--user"], ["crontab"]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# O padrão do `schtasks` não roda na bateria; só o XML muda isso.
TASK = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><TimeTrigger>
    <Repetition><Interval>PT%dM</Interval></Repetition>
    <StartBoundary>2026-01-01T00:00:00</StartBoundary>
  </TimeTrigger></Triggers>
  <Principals><Principal id="Author">%s<LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT20M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author"><Exec><Command>%s</Command><Arguments>%s</Arguments></Exec></Actions>
</Task>
"""
SERVICE = "[Unit]\nDescription=YABook: PCs iguais\n\n[Service]\nType=oneshot\nTimeoutStartSec=20min\nExecStart=%s\n"
TIMER = ("[Unit]\nDescription=YABook: PCs iguais\n\n[Timer]\nOnCalendar=%s\nPersistent=true\n%s\n"
         "[Install]\nWantedBy=timers.target\n")
BOOT = 2  # minutos depois de a pessoa entrar, para a rede já estar de pé


def _run(command, text=None, check=True):
    result = processes.run(command, timeout=60, text=text, creationflags=NO_WINDOW)
    if check and result.returncode:
        raise ValueError("O agendador recusou: " + (result.stderr or result.stdout).strip()[-300:])
    return result


def kind():
    if os.name == "nt":
        return "windows"
    if shutil.which(SYSTEMCTL[0]) and not _run([*SYSTEMCTL, "show-environment"], check=False).returncode:
        return "systemd"
    if shutil.which(CRONTAB[0]):
        return "cron"
    raise ValueError("Este PC não tem systemd de usuário nem cron")


def task_xml(command, minutes=MINUTES):
    user = "\\".join(filter(None, (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME"))))
    return TASK % (minutes, "<UserId>%s</UserId>" % escape(user) if user else "", escape(command[0]),
                   escape(subprocess.list2cmdline(command[1:])))


def _units():
    folder = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"
    return folder / (NAME + ".service"), folder / (NAME + ".timer")


def _cron():
    """Linhas de outros programas. Só a resposta "no crontab" vale como tabela vazia: outra falha não pode apagá-la."""
    shown = _run([*CRONTAB, "-l"], check=False)
    if shown.returncode and "no crontab" not in shown.stderr:
        raise ValueError("Não foi possível ler o cron: " + shown.stderr.strip()[-300:])
    lines = [] if shown.returncode else shown.stdout.splitlines()
    return [line for line in lines if not line.endswith("# " + NAME)]


def on(command, minutes=MINUTES):
    """Registra ou troca o agendamento; de hora em hora ou mais, roda também quando a pessoa entra no Linux. No Windows, `command` precisa ser do `pythonw`, que não abre janela."""
    command, system, hours = [str(part) for part in command], kind(), minutes // 60
    if minutes % 60 if hours else 60 % minutes:
        raise ValueError("O intervalo precisa dividir a hora ou ser de horas cheias")
    if system == "windows":
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tarefa.xml"
            path.write_bytes(task_xml(command, minutes).encode("utf-16"))
            _run([*SCHTASKS, "/Create", "/TN", NAME, "/XML", str(path), "/F"])
    elif system == "systemd":
        service, timer = _units()
        quoted = ('"%s"' % part.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") for part in command)
        atomic_write(service, SERVICE % " ".join(quoted))
        atomic_write(timer, TIMER % (("0/%d:00" % hours, "OnStartupSec=%dmin\n" % BOOT) if hours else ("*:0/%d" % minutes, "")))
        _run([*SYSTEMCTL, "daemon-reload"])
        _run([*SYSTEMCTL, "enable", "--now", timer.name])
    else:
        ask = shlex.join(command).replace("%", "\\%")
        times = ["0 */%d * * * " % hours, "@reboot sleep %d; " % (BOOT * 60)] if hours else ["*/%d * * * * " % minutes]
        _run([*CRONTAB, "-"], "\n".join([*_cron(), *("%s%s # %s" % (time, ask, NAME) for time in times)]) + "\n")
    return system


def off(system=None):
    """Retira o agendamento; sem nenhum, não faz nada. `system` é onde ele foi feito, se quem chama guardou."""
    system = system or kind()
    if system == "windows":
        if not _run([*SCHTASKS, "/Query", "/TN", NAME], check=False).returncode:
            _run([*SCHTASKS, "/Delete", "/TN", NAME, "/F"])
    elif system == "systemd":
        service, timer = _units()
        if timer.exists():
            _run([*SYSTEMCTL, "disable", "--now", timer.name])
        for path in (timer, service):
            path.unlink(missing_ok=True)
        _run([*SYSTEMCTL, "daemon-reload"])
    else:
        _run([*CRONTAB, "-"], "".join(line + "\n" for line in _cron()))
    return system
