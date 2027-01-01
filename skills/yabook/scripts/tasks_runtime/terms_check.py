"""Conferência dos dados já gravados do Tasks contra a lista de termos restritos deste PC, só lendo.

A saída tem tipo, número do card e quantidade. Termo, título, trecho e nome de arquivo nunca saem, nem em erro. O histórico
do Git e o complemento confidencial não são conferidos.
"""
import json
import os
import re
import unicodedata
from collections import Counter
from pathlib import Path

from .precommit_hook import load_terms
from .store import is_data_repo, slug

KINDS = dict(tarefas="card", eventos="evento", lembretes="lembrete", anotacoes="anotação", plano="conta", horas="horas", fichas="ficha",
             filtros="filtro", assuntos="assunto", frentes="frente", rotinas="rotina", revisoes="revisão", rodadas="rodada", local="arquivo local")
BINARY = (".pdf", ".rtf")  # podem ser só ASCII, com o texto codificado
ESCAPE = re.compile(r'\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2})|([nrt"\\/]))')
SPACES = dict(n="\n", r="\n", t="\t")


def _plain(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


def _unescape(text):
    """JSON e YAML podem guardar acento e quebra de linha como código."""
    return ESCAPE.sub(lambda found: chr(int(found[1] or found[2], 16)) if found[1] or found[2] else SPACES.get(found[3], found[3]), text)


class _Search:
    def __init__(self, terms):
        words = sorted({_plain(term) for term in terms}, key=len, reverse=True)
        self.text = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(map(re.escape, words)), re.IGNORECASE)
        # Nome de arquivo perde acento e espaço. Termo sem letra latina nem número não tem essa forma.
        self.names = ["-%s-" % slug(word, limit=None) for word in words if re.search("[a-z0-9]", unicodedata.normalize("NFKD", word).lower())]

    def count(self, text):
        return max(len(self.text.findall(_plain(version))) for version in (text, _unescape(text)))

    def name(self, part):
        return bool(self.count(part) or any(name in "-%s-" % slug(part, limit=None) for name in self.names))


def _files(root, failed):
    for folder, folders, names in os.walk(root, onerror=lambda error: failed.update(["pasta"])):
        folders[:] = [name for name in folders if name != ".git"]
        linked = [name for name in folders if os.path.islink(os.path.join(folder, name))]  # o os.walk não entra nelas
        failed.update(["pasta"] * len(linked))
        for name in names:
            if name != ".git":
                yield Path(folder, name)


def _card(line, numbers):
    """O número do card de que a linha de um registro trata."""
    try:
        data = json.loads(line)
        return next((numbers[data[key]] for key in ("tarefa", "card", "sobre") if isinstance(data.get(key), str) and data[key] in numbers), None)
    except (ValueError, AttributeError, RecursionError):
        return None


def check(root, terms):
    search, failed, found, numbers, texts = _Search(terms), Counter(), Counter(), {}, []
    for path in _files(root, failed):
        parts = path.relative_to(root).parts
        kind = KINDS.get(parts[0], "outro") if len(parts) > 1 else "configuração"
        text = None
        try:
            raw = path.read_bytes()
            if b"\0" not in raw and path.suffix.lower() not in BINARY:
                text = raw.decode("utf-8-sig")
        except (OSError, ValueError):
            pass
        if text is None:
            failed[kind] += 1  # o nome ainda é conferido
        elif kind == "card" and len(parts) == 2 and (number := re.search(r"^numero: *['\"]?(\d+)", text, re.MULTILINE)):
            numbers[path.stem] = int(number[1])
        texts.append((parts, kind, text))
    for parts, kind, text in texts:
        owner = next((numbers[name] for name in (Path(part).stem for part in parts) if name in numbers), None)
        found[kind + " (nome do arquivo)", owner] += sum(map(search.name, parts[1:] if parts[0] in KINDS else parts))
        if text and owner is None and parts[-1].endswith(".jsonl"):
            for line in text.split("\n"):
                if hits := search.count(line):
                    found[kind, _card(line, numbers)] += hits
        elif text:
            found[kind, owner] += search.count(text)
    return dict(conferido="parcial" if failed else "completo",
                achados=[dict(tipo=kind, **({} if card is None else dict(card=card)), quantidade=total)
                         for (kind, card), total in sorted(found.items(), key=lambda item: (item[0][0], item[0][1] or 0)) if total],
                nao_conferidos=[dict(tipo=kind, quantidade=total) for kind, total in sorted(failed.items())],
                fora=["histórico do Git", "complemento confidencial"])


def run(config):
    """`config` devolve a parte do Tasks na configuração. Erro sai sem o texto original, que pode trazer nome de arquivo."""
    try:
        cfg = config()
        root = Path(cfg["root"]).expanduser().resolve()
        ready = is_data_repo(root)
    except Exception:
        ready = False
    if not ready:
        raise ValueError("Não conferido: a configuração ou a pasta de dados do Tasks não pôde ser lida")
    try:
        terms = load_terms(cfg.get("terms"))
    except (OSError, ValueError, TypeError):
        raise ValueError("Não conferido: a lista de termos restritos não pôde ser lida; salve-a em UTF-8") from None
    if not terms:
        raise ValueError("Não conferido: a lista de termos restritos %s" % ("está vazia" if terms == [] else "não está configurada ou não existe"))
    try:
        return check(root, terms)
    except Exception as error:
        raise ValueError("Não conferido: a leitura parou (%s)" % type(error).__name__) from None
