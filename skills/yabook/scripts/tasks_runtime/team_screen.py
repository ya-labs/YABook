"""Tela Equipe (@1153): os cargos do YABook, quem tem cargo gravado e os usos dos ajudantes. Só lê.

Os coordenadores e a equipe deles vêm da tela Agentes (`agents_screen.cards`). Aqui nada é guardado em disco: o `porque`
de um cargo só existe neste PC, é lido a cada pedido e passa pela mesma conferência do que é da empresa.
"""
import re
import unicodedata

from . import agents, participations
try:
    from . import fronts, role_sheet, team
except ImportError:  # plugins separados: sem a parte de Agentes
    fronts = role_sheet = team = None

_LABEL = re.compile(r"^[-*]\s+(?:\*\*)?([^:*`]{1,60}):(?:\*\*)?\s+(\S.*)$")
_OPENING = re.compile(r"^Papel deste chat\b")  # a primeira linha da ficha de um chat repete o nome do cargo
_MARKED = re.compile(r"^(?:\s|[-*+]\s|\d+[.)]\s|[#>|])")


def catalog():
    """O único ponto que lê os cargos. None quando esta versão do YABook ainda não tem `role_sheet.catalogo()`.

    Cada cargo é um dict; a tela usa `cargo` (o nome), `frase`, `texto`, `ganho`, `categoria` ("fixo" ou "descartável"),
    `estado` ("ativo", "previsto" ou "pausado") e `porque` (Markdown, ou None sem o arquivo local)."""
    read = getattr(role_sheet, "catalogo", None)
    return read() if read else None


def available():
    """O menu só mostra a tela quando há catálogo."""
    return hasattr(role_sheet, "catalogo")


def slug(name):
    plain = unicodedata.normalize("NFD", str(name)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


def _lines(text):
    """(linha, está dentro de um bloco de código) de um Markdown."""
    fence = ""
    for line in str(text or "").replace("\r\n", "\n").split("\n"):
        mark = re.match(r"\s*(`{3,}|~{3,})", line)
        inside = bool(fence)
        if mark and not fence:
            fence, inside = mark.group(1), True
        elif mark and line.strip().startswith(fence) and not line.strip().strip(fence[0]):
            fence = ""
        yield line, inside


def paragraphs(text):
    """O texto de um agente tem uma instrução por linha: cada linha corrida vira um parágrafo, sem perder nenhuma."""
    found, before = [], False
    for line, inside in _lines(text):
        plain = bool(line.strip()) and not inside and not _MARKED.match(line)
        if plain and before:
            found.append("")
        found.append(line)
        before = plain
    return "\n".join(found).strip()


def labels(text):
    """[[rótulo, texto]] quando o texto inteiro são linhas "- Rótulo: texto"; senão, vazio."""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if lines and _OPENING.match(lines[0]):
        lines = lines[1:]
    found = [_LABEL.match(line) for line in lines]
    return [[match.group(1).strip(), match.group(2)] for match in found] if found and all(found) else []


def sections(text):
    """[{titulo, texto}]: uma parte por título do nível mais alto; o que vem antes do primeiro é a ficha do cargo.

    No arquivo local, `##` é o nome do cargo e as partes dele são `###`; um título mais fundo fica dentro da parte."""
    parts, found = [["Ficha do cargo", []]], list(_lines(text))
    level = min((len(mark.group()) for line, inside in found if not inside and (mark := re.match(r"##+(?=\s+\S)", line))), default=2)
    for line, inside in found:
        if not inside and (heading := re.match(r"#{%d}\s+(.+?)\s*$" % level, line)):
            parts.append([re.sub(r"[*`]", "", heading.group(1)), []])
        elif inside or not re.match(r"#\s", line):  # o título do documento repete o nome do cargo
            parts[-1][1].append(line)
    return [dict(titulo=title, texto="\n".join(lines).strip()) for title, lines in parts if "\n".join(lines).strip()]


def _hidden(cfg):
    """A mesma conferência de `tasks.documentos_ocultos` da tela Documentos, para o texto que só existe neste PC."""
    try:
        from .docs_screen import Restricted
    except ImportError:  # plugins separados, sem a parte Docs: com termos escolhidos e sem como conferir, nada aparece
        return lambda *texts: bool(cfg.get("documentos_ocultos"))
    return Restricted(cfg).match


def _role(item, uses, clean, hidden):
    """`uses`: {máquina: {cargo: quantos}}; vazio enquanto nada foi gravado."""
    text = lambda field: clean(str(item.get(field) or ""))
    reading = text("texto")
    if summary := labels(reading):
        reading = ""  # o que este cargo lê já são os rótulos: não aparece duas vezes
    name, fixed, state = str(item["cargo"]), slug(item.get("categoria")) == "fixo", item.get("estado")
    uses_of = {machine: found[slug(name)] for machine, found in uses.items() if slug(name) in found}
    return dict(nome=name, frase=text("frase"), fixo=fixed, previsto=state == "previsto",
                pausado=state == "pausado", ganho=text("ganho"), resumo=summary, texto=paragraphs(reading),
                porque=[part for part in sections(str(item.get("porque") or "")) if clean(part["titulo"]) and clean(part["texto"]) and not hidden(part["titulo"], part["texto"])],
                usos=None if fixed or not uses else sum(uses_of.values()), usos_maquinas=None if fixed or not uses else uses_of)


def _name(role, names):
    """O nome do cargo gravado no agente ("desenhista") como o catálogo o escreve ("Desenhista de telas")."""
    return names.get(role) or next((name for key, name in names.items() if key == slug(team.NAMES[role])), None) or team.NAMES.get(role) or role.capitalize()


def machines(data):
    """{máquina: nome no cadastro} em que o agente tem chat; sem chat com máquina, a do próprio cadastro. Vazio: não registrada."""
    names = [chat.get("maquina") for chat in data.get("chats", [])]
    names = [name for name in names if name] or [data.get("maquina")]
    return {agents._machine(name): name for name in names if name}


def reading(store, cfg):
    """{catalogo: "lido", "ausente" ou "falhou", cargos, pessoas: {agente: {cargo, frente}}, maquinas: {agente: [máquina]},
    aqui: [máquina deste PC], nomes_maquinas: {máquina: nome para a tela}, donos: {frente: agente do coordenador}}."""
    from . import agents_screen  # pesada: o servidor só a carrega quando alguém pede uma tela dela
    agents_screen.require_terms(store, cfg)
    company = agents_screen.company_of(store, cfg)
    clean = lambda value: agents_screen.clean(company, value)[0]
    try:
        found, state = catalog(), "lido"
        uses = {machine: {slug(name): number for name, number in numbers.items()}
                for machine, numbers in participations.uses_by_machine(store, cfg.get("machine")).items()}
        hidden = _hidden(cfg)
        roles = [_role(item, uses, clean, hidden) for item in found or ()]
        state = "ausente" if found is None else state
    except Exception as error:  # o catálogo lê arquivos da pessoa: uma falha nele não esconde a equipe
        print("tela Equipe, cargos: %s" % type(error).__name__, flush=True)
        roles, state = [], "falhou"
    names = {slug(role["nome"]): role["nome"] for role in roles}
    listing, known = fronts.listing(store), machines(dict(maquina=cfg.get("machine")))
    front_names, people, places, here = {item["id"]: clean(item["nome"]) or None for item in listing}, {}, {}, list(known)
    for data in agents.all_agents(store):
        if data.get("estado") != "mesclado":
            its = machines(data)
            places[agents.reference(data)] = sorted(its)
            known.update(its)
        role = data.get("equipe") or {}
        if role.get("cargo") in team.ROLES and data.get("estado") != "mesclado":
            people[agents.reference(data)] = dict(cargo=_name(role["cargo"], names), frente=front_names.get(role.get("frente")))
    return dict(catalogo=state, cargos=roles, pessoas=people, maquinas=places, aqui=here,
                nomes_maquinas={machine: agents_screen.capital(re.sub(r"[-_\s]+", " ", name).strip()) for machine, name in known.items()},
                donos={front_names[item["id"]]: item["agente"] for item in listing if item["agente"] and front_names[item["id"]]})
