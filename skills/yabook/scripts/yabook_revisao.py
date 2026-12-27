"""Desfecho de cada apontamento da revisão de PR e a nota do Revisor (#1049).

Quem grava é o coordenador, quando decide o conserto. O log guarda só os campos, nunca o texto do código ou do
apontamento. Grave achado depois do merge (`--prova depois`) conta como grave que passou pela revisão.
A mesma dupla PR e item gravada de novo substitui a anterior.

Uso: python yabook_revisao.py anotar --pr N --item K --gravidade grave|menor|estilo
                                     --desfecho confirmado|falso|sem-prova [--prova teste|conserto|depois] [--sha X]
     python yabook_revisao.py nota [--dias 30] [--pr N]
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

GRAVIDADES = ("grave", "menor", "estilo")
DESFECHOS = ("confirmado", "falso", "sem-prova")
PROVAS = ("teste", "conserto", "depois")
PESOS = {"grave": 4.0, "menor": 0.5, "estilo": 0.0, "falso": -0.3, "passou": -5.0}


def log_path(arquivo=None):
    """Ao lado dos outros logs locais, na pasta de `YABOOK_CONFIG`; `YABOOK_REVISAO` ou `--arquivo` trocam o arquivo."""
    if arquivo or os.environ.get("YABOOK_REVISAO"):
        return Path(arquivo or os.environ["YABOOK_REVISAO"]).expanduser()
    config = Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).expanduser()
    return config.parent / "revisao.jsonl"


def anotar(path, pr, item, gravidade, desfecho, prova=None, sha=None, agora=None):
    linha = {"data": (agora or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "pr": pr, "item": item,
             "gravidade": gravidade, "desfecho": desfecho}
    linha.update({key: value for key, value in (("prova", prova), ("sha", sha)) if value})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(linha, ensure_ascii=False) + "\n")
    return linha


def ler(path, dias=None, pr=None, agora=None):
    """Última anotação de cada PR e item, dentro da janela."""
    if not path.exists():
        return []
    inicio = (agora or datetime.now(timezone.utc)) - timedelta(days=dias) if dias else None
    found = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            linha = json.loads(raw)
            data = datetime.fromisoformat(linha["data"])
        except (ValueError, KeyError, TypeError):
            continue
        if (inicio and data < inicio) or (pr is not None and linha.get("pr") != pr):
            continue
        found[(linha.get("pr"), linha.get("item"))] = linha
    return list(found.values())


def classe(linha):
    """Onde a anotação entra na fórmula: grave, menor, estilo, falso, passou ou sem-prova."""
    if linha.get("desfecho") == "sem-prova":
        return "sem-prova"
    if linha.get("desfecho") == "falso":
        return "falso"
    if linha.get("gravidade") == "grave" and linha.get("prova") == "depois":
        return "passou"
    return linha.get("gravidade")


def somar(linhas):
    contagem = {key: 0 for key in (*PESOS, "sem-prova")}
    for linha in linhas:
        if classe(linha) in contagem:
            contagem[classe(linha)] += 1
    contagem["nota"] = round(sum(PESOS[key] * contagem[key] for key in PESOS), 2)
    return contagem


def numero(value):
    return ("%g" % value).replace(".", ",")


def texto(contagem):
    return ("nota %s · graves %d · menores %d · estilo %d · falsos %d · graves que passaram %d · sem prova %d"
            % (numero(contagem["nota"]), contagem["grave"], contagem["menor"], contagem["estilo"], contagem["falso"],
               contagem["passou"], contagem["sem-prova"]))


def nota(path, dias=30, pr=None, agora=None):
    linhas = ler(path, dias, pr, agora)
    if not linhas:
        return "Nenhum apontamento anotado no período."
    prs = sorted({linha.get("pr") for linha in linhas}, key=lambda value: (value is None, value))
    saida = ["PR #%s: %s" % (numero_pr, texto(somar([l for l in linhas if l.get("pr") == numero_pr])))
             for numero_pr in prs]
    total = somar(linhas)
    saida.append("Total (%d PRs, %d dias): %s" % (len(prs), dias, texto(total)))
    if total["sem-prova"]:
        saida.append("%d apontamento(s) sem prova não entram na nota." % total["sem-prova"])
    return "\n".join(saida)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Desfecho dos apontamentos de revisão e nota do Revisor.")
    parser.add_argument("--arquivo", help="log JSONL; padrão revisao.jsonl ao lado do config do YABook")
    sub = parser.add_subparsers(dest="comando", required=True)
    a = sub.add_parser("anotar")
    a.add_argument("--pr", type=int, required=True)
    a.add_argument("--item", type=int, required=True)
    a.add_argument("--gravidade", choices=GRAVIDADES, required=True)
    a.add_argument("--desfecho", choices=DESFECHOS, required=True)
    a.add_argument("--prova", choices=PROVAS)
    a.add_argument("--sha")
    n = sub.add_parser("nota")
    n.add_argument("--dias", type=int, default=30)
    n.add_argument("--pr", type=int)
    args = parser.parse_args(argv)
    path = log_path(args.arquivo)
    if args.comando == "anotar":
        if args.prova == "depois" and (args.gravidade != "grave" or args.desfecho != "confirmado"):
            parser.error("--prova depois marca grave confirmado que passou pela revisão")
        anotar(path, args.pr, args.item, args.gravidade, args.desfecho, args.prova, args.sha)
        print("Anotado: PR #%d item %d, %s %s." % (args.pr, args.item, args.gravidade, args.desfecho))
    else:
        print(nota(path, args.dias, args.pr))
    return 0


if __name__ == "__main__":
    sys.exit(main())
