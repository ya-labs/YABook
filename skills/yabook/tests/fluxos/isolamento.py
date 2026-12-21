"""Prova de que os fluxos não leem nem gravam na configuração, na memória ou no quadro de quem roda o comando."""
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from ambiente import Ambiente, Falha

LEITURA = ("import pathlib,subprocess,sys\npathlib.Path(sys.argv[1]).read_text()\n"
           "try: subprocess.run(['claude'])\nexcept OSError: pass")


class Isca:
    """Enquanto os fluxos rodam, quem roda o comando tem uma casa-isca com configuração, memória e quadro próprios."""

    def __enter__(self):
        self.folder = tempfile.TemporaryDirectory(prefix="yabook-isca-", ignore_cleanup_errors=True)
        home = self.home = Path(self.folder.name).resolve()
        self.config = home / ".config/yabook/config.json"
        config = dict(memory_root=str(home / "memoria"), tasks=dict(root=str(home / "quadro")))
        for path, text in ((self.config, json.dumps(config)), (home / "memoria/records/REG-ISCA.json", "isca"),
                           (home / "quadro/quadro.yml", "isca"), (home / ".claude.json", "isca"),
                           (home / ".codex/config.toml", "isca")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.before = self.retrato()
        self.env = patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home), APPDATA=str(home), LOCALAPPDATA=str(home),
                              YABOOK_CONFIG=str(self.config), YABOOK_STATE=str(home / "sessoes"),
                              YABOOK_QUEUE=str(home / "fila"), CODEX_HOME=str(home / ".codex"), CLAUDE_CONFIG_DIR=str(home))
        self.env.start()
        return self

    def __exit__(self, *_):
        self.env.stop()
        self.folder.cleanup()

    def retrato(self):
        return {p.relative_to(self.home).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
                for p in sorted(self.home.rglob("*")) if p.is_file()}

    def confere(self, package):
        """A isca ficou intacta, e o vigia que aprova os fluxos pega mesmo uma leitura proposital dela.

        Que nenhum fluxo leu a isca, cada um já conferiu em `garantias`: ela está fora da casa temporária dele."""
        started, failure, env = time.monotonic(), None, None
        try:
            if self.retrato() != self.before:
                raise Falha("casa-isca", "intacta depois dos fluxos", sorted(set(self.retrato().items()) ^ set(self.before.items())))
            env = Ambiente(package)
            env.run([sys.executable, "-c", LEITURA, str(self.config)], env.base)
            seen = {item["tipo"] for item in env.log()}
            if not {"fora", "programa"} <= seen:
                raise Falha("acesso proposital", "leitura de fora e chamada ao Claude registradas", sorted(seen))
        except Falha as error:
            failure = error.data
        except Exception as error:
            failure = dict(passo="isolamento", esperado="passo sem erro", recebido="%s: %s" % (type(error).__name__, error))
        if env:
            env.fecha()
        return dict(id="isolamento", nome="Nada lido nem gravado fora da casa temporária.",
                    resultado="falhou" if failure else "passou", duracao_s=round(time.monotonic() - started, 1),
                    falha=failure, defeitos=[], passos=[], indicadores={})
