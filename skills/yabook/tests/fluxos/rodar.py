#!/usr/bin/env python3
"""Roda os fluxos completos do hook com dados falsos, sem Claude, sem rede e sem tokens (#914).

    python skills/yabook/tests/fluxos/rodar.py                      os seis fluxos e a prova de isolamento
    python skills/yabook/tests/fluxos/rodar.py go duas-conversas    só os escolhidos
    python skills/yabook/tests/fluxos/rodar.py --comparar 9ba82e2   a mesma coisa em duas versões, com a diferença
    python skills/yabook/tests/fluxos/rodar.py --recolocar-defeitos cada fluxo precisa falhar com o defeito de volta

O resultado sai em JSON (`formato` 1) na pasta `resultados/`, fora do Git, ou em `--saida`. Fica fora da suíte do
CI: o discovery não entra em pasta sem `__init__.py`.
"""
import argparse
import json
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import isolamento
from ambiente import REPOSITORY, Ambiente, Falha, source, version
from defeitos import DEFEITOS, recolocar
from fluxos import FLUXOS, REGISTROS

BRT = timezone(timedelta(hours=-3))  # horário de São Paulo


def git(*args):
    result = subprocess.run(["git", "-C", str(REPOSITORY), *args], capture_output=True, text=True, encoding="utf-8")
    return result.stdout.strip() if not result.returncode else ""


def anterior(origin, package, work):
    """Pacote da última versão diferente da testada, para o fluxo que atualiza o plugin."""
    base = "HEAD" if Path(origin).is_dir() else origin
    for commit in git("log", "--format=%H", "-30", base, "--", ".claude-plugin/plugin.json").split():
        found = json.loads(git("show", commit + ":.claude-plugin/plugin.json"))["version"]
        if found != version(package):
            return source(commit, work / "anterior")
    raise SystemExit("Não achei versão anterior no histórico do Git.")


def roda(name, package, previous=None):
    """Um fluxo numa casa nova; devolve o item do resultado."""
    flow, env, failure = FLUXOS[name], None, None
    started = time.monotonic()
    try:
        env = Ambiente(previous if flow.get("anterior") else package, flow["tarefas"], flow.get("registros", REGISTROS),
                       package)
        flow["roda"](env)
        env.garantias()
    except Falha as error:
        failure = error.data
    except Exception as error:  # o próprio teste quebrou: aparece como falha, com o lugar
        place = traceback.extract_tb(error.__traceback__)[-1]
        failure = dict(passo=env.step_name if env else "preparar", esperado="passo sem erro",
                       recebido="%s: %s (%s:%d)" % (type(error).__name__, str(error)[-1500:], Path(place.filename).name, place.lineno))
    spent = time.monotonic() - started
    item = dict(id=name, nome=flow["roda"].__doc__, resultado="falhou" if failure else "passou", duracao_s=round(spent, 1),
                falha=failure, defeitos=[], passos=[], indicadores={})
    if env:
        env.passo("fim")
        item.update(defeitos=env.known, passos=env.steps, indicadores=env.indicadores())
        env.fecha()
    return item


def rodada(origin, names, work):
    """Todos os fluxos pedidos numa versão do código."""
    work.mkdir()
    package = source(origin, work / "pacote")
    previous = anterior(origin, package, work) if any(FLUXOS[name].get("anterior") for name in names) else None
    started, items = time.monotonic(), []
    with isolamento.Isca() as bait:
        items += [mostra(roda(name, package, previous)) for name in names]
        items.append(mostra(bait.confere(package)))
    local = Path(origin).is_dir()
    return dict(codigo=dict(versao=version(package), revisao=git("rev-parse", "--short", "HEAD" if local else origin),
                            alterado=bool(local and git("status", "--porcelain", "--", "skills/yabook/scripts", "hooks"))),
                ok=all(item["resultado"] == "passou" for item in items),
                duracao_s=round(time.monotonic() - started, 1), fluxos=items)


def mostra(item):
    print("%-7s %-22s %6.1f s" % (item["resultado"], item["id"], item["duracao_s"]), flush=True)
    if item["falha"]:
        print("        passo: {passo}\n        esperado: {esperado}\n        recebido: {recebido}".format(**item["falha"]), flush=True)
    for text in item["defeitos"]:
        print("        defeito conhecido: " + text, flush=True)
    return item


def diferencas(base, new):
    """Indicadores e resultados que mudaram entre as duas versões, por fluxo."""
    before = {item["id"]: item for item in base["fluxos"]}
    rows = []
    for item in new["fluxos"]:
        old = before.get(item["id"])
        if not old:
            continue
        pairs = [("resultado", old["resultado"], item["resultado"])]
        pairs += [(key, old["indicadores"].get(key), value) for key, value in item["indicadores"].items()]
        rows += [dict(fluxo=item["id"], indicador=key, antes=a, depois=b) for key, a, b in pairs if a != b]
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("fluxos", nargs="*", metavar="fluxo", help=", ".join(FLUXOS))
    parser.add_argument("--codigo", default=str(REPOSITORY), help="Pasta ou revisão do Git testada; padrão, este checkout")
    parser.add_argument("--comparar", metavar="REVISAO", help="Roda também nesta pasta ou revisão e mostra a diferença")
    parser.add_argument("--recolocar-defeitos", action="store_true", help="Confere que cada fluxo falha com o defeito original")
    parser.add_argument("--saida", help="Arquivo JSON do resultado")
    args = parser.parse_args()
    if unknown := set(args.fluxos) - set(FLUXOS):
        parser.error("fluxo desconhecido: " + ", ".join(sorted(unknown)))
    names, now = args.fluxos or list(FLUXOS), datetime.now(BRT)
    with tempfile.TemporaryDirectory(prefix="yabook-fluxos-", ignore_cleanup_errors=True) as folder:
        work = Path(folder).resolve()
        if args.recolocar_defeitos:
            return recolocar(args.codigo, names, work, roda, anterior, DEFEITOS)
        base = rodada(args.comparar, names, work / "base") if args.comparar else None
        result = dict(formato=1, quando=now.isoformat(timespec="seconds"), **rodada(args.codigo, names, work / "atual"))
    if base:
        result.update(comparado_com=base, diferencas=diferencas(base, result))
        print("\nDiferença de %s para %s:" % (base["codigo"]["revisao"], result["codigo"]["revisao"]))
        for row in result["diferencas"]:
            print("  %(fluxo)-22s %(indicador)-22s %(antes)s -> %(depois)s" % row)
    output = Path(args.saida) if args.saida else HERE / "resultados" / (now.strftime("%Y-%m-%d-%H%M%S") + ".json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print("\n%s em %.0f s. Resultado: %s" % ("Tudo passou" if result["ok"] else "Há falhas", result["duracao_s"], output))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
