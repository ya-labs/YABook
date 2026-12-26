"""Processo em segundo plano que sobrevive ao encerramento do hook que o iniciou."""
import os
import subprocess
import sys

# O host encerra o hook com a árvore de filhos (`taskkill /T`). No Windows a árvore segue o
# processo pai: um intermediário que já terminou tira o trabalho dela, o que flags sozinhas não fazem.
_RELAY = ("import subprocess,sys;n=subprocess.DEVNULL;"
          "subprocess.Popen(sys.argv[1:],stdin=n,stdout=n,stderr=n,creationflags=%d)")


def run_apart(command, timeout=None):
    """Roda e espera um trabalho que grava dados; devolve o código de saída ou None se o tempo acabar.

    Se quem espera sair antes, o processo continua até o fim: a gravação não fica pela metade."""
    options = (dict(creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt"
               else dict(start_new_session=True))
    process = subprocess.Popen([str(part) for part in command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, **options)
    try:
        return process.wait(timeout)
    except subprocess.TimeoutExpired:
        return None


def launch(command, env=None):
    command, options = [str(part) for part in command], dict(start_new_session=True)
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        relay = [sys.executable, "-I", "-S", "-c", _RELAY % flags, *command]
        try:
            if not subprocess.run(relay, creationflags=flags, timeout=5, **quiet).returncode:
                return
        except subprocess.TimeoutExpired:
            return  # pode já ter iniciado; repetir duplicaria o trabalho
        options = dict(creationflags=flags)
    subprocess.Popen(command, **options, **quiet)
