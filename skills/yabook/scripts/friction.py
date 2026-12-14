"""Sinais de atrito do trabalho, para a `plan retro` propor ajustes na skill, nos contratos e no plugin.

O hook só observa: grava o tipo e a contagem no log local, nunca o texto do prompt ou do comando.
Comparações usam hashes curtos guardados no estado da sessão.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

TYPES = ("correcao", "confusao", "pergunta_repetida", "comando_refeito", "bloqueio_repetido", "retrabalho_pos_troca",
         "autocorrecao", "reincidencia", "reflexao_feita", "reflexao_ausente")
LABELS = dict(correcao="correção", confusao="explicação não entendida", pergunta_repetida="pergunta repetida",
              comando_refeito="comando refeito igual", bloqueio_repetido="bloqueio repetido",
              retrabalho_pos_troca="retrabalho após troca de agente", autocorrecao="autocorreção do agente",
              reincidencia="reincidência de erro corrigido")
# Autocorreção não é atrito: o painel a compara com as correções apontadas pela pessoa.
NOT_FRICTION = {"autocorrecao", "reincidencia", "reflexao_feita", "reflexao_ausente"}  # fora da lista de atritos do painel; reincidência já é correção

# Frases da pessoa que apontam erro do agente; nomes técnicos ("erro 500") não contam.
CORRECTION = re.compile(
    r"(?:^|[\s,.;:!?(])(?:nao (?:era|e|foi) (?:isso|assim|o que)|ta errad|esta errad|voce errou\b|"
    r"na verdade|ja (?:falei|disse|pedi)|nao pedi|nao funcionou|continua (?:errad|quebrad|falhando|igual)|"
    r"ainda (?:nao funciona|esta errad|ta errad)|de novo isso|isso esta incorret|nao e bem isso|"
    r"(?:pq|por que|porque) (?:(?:voce|vc) )?nao \w+|era (?:pra|para) (?:(?:voce|vc) )?ter\b|"
    r"(?:ja )?deveria ter\b|faltou\b|nao era (?:pra|para)\b|(?:esta|ta) errando|(?:foi|e) (?:mais )?um erro\b|isso (?:foi|e) (?:mais )?(?:um )?erro\b)")
# Resposta do agente que reconhece erro próprio; conta como autocorreção só se a pessoa não corrigiu no turno.
OWN_ERROR = re.compile(r"(?:^|[\s,.;:!?(])(?:(?:eu )?errei\b|erro meu|foi meu erro|reconheco o erro|me enganei)")
# Sinal mais fraco: só vira correção da pessoa se a resposta admitir o erro.
CHALLENGE = re.compile(r"^\s*(?:cade\b|e (?:o|a|os|as) .{1,120}\?|(?:voce|vc) esqueceu\b)")
CAUSE = re.compile(r"^(?:causa(?: provavel)?\s*[:.-]|(?:o problema|a causa|o erro) (?:foi|e)\b)", re.M)
ADJUSTMENT = re.compile(r"^(?:ajuste(?: sugerido)?\s*[:.-]|prevencao\s*[:.-]|(?:corrigi|ajustei|alterei|vou (?:corrigir|ajustar|alterar))\b)", re.M)
LOCATION = re.compile(r"\b(?:hook|skill|plugin|contrato|instrucoes|documentacao|teste|arquivo|funcao|regra|fluxo|painel)\b|\w+\.(?:py|js|md|json|ya?ml)\b")
CONFUSION = re.compile(r"(?:^|[\s,.;:!?(])(?:nao entendi|nao ficou claro|como assim|o que (?:isso )?quer dizer)")
TAG = re.compile(r"<(pasted_content|system-reminder|command-message|task-notification)[^>]*>.*?</\1>", re.S)
ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
PROMPT_MEMORY = 10
REPEATED = 0.8
SWITCH_TURNS = 3


def fold(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"(?<![\w-])n(?![\w-])", "nao", text)  # "n entendi" → "nao entendi"


def own_text(prompt):
    """Só o que a pessoa escreveu: sem colagens, avisos do host e corpo de skill."""
    if "<command-name>" in (prompt or ""):
        found = ARGS.search(prompt)
        return found[1] if found else ""
    return TAG.sub(" ", prompt or "")


def short_hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:10]


def _terms(text):
    from memory_runtime.search import STOPWORDS
    return sorted({short_hash(term)[:6] for term in re.findall(r"[a-z0-9_-]{4,}", text) if term not in STOPWORDS})


def from_prompt(prompt, state):
    """Tipos de atrito da mensagem da pessoa; guarda só hashes das últimas mensagens para achar repetição."""
    text = fold(own_text(prompt))
    found = [kind for kind, pattern in (("correcao", CORRECTION), ("confusao", CONFUSION)) if pattern.search(text)]
    if "correcao" not in found and re.match(r"^\s*errou\b", text):
        found.append("correcao")
    terms = _terms(text)
    previous = state.get("atrito_prompts") or []
    if len(terms) >= 5:
        current = set(terms)
        if any(len(current & set(old)) / len(current | set(old)) >= REPEATED for old in previous):
            found.append("pergunta_repetida")
        state["atrito_prompts"] = (previous + [terms])[-PROMPT_MEMORY:]
    return found


# Reincidência: correção parecida com outra recente, em qualquer sessão. Palavras de correção não contam,
# senão toda bronca curta ("errou de novo") pareceria com as outras.
RECURRENCE_DAYS = 30
RECURRENCE_MIN_TERMS = 4
RECURRENCE = 0.5
CORRECTION_WORDS = {"errou", "errado", "errada", "errados", "erradas", "errando", "erro", "erros", "verdade", "falei",
                    "disse", "pedi", "funcionou", "funciona", "novo", "mais", "tambem", "isso", "assim", "voce", "agora"}


def from_correction(prompt, path, today=None):
    """Guarda os termos (com hash) da correção num log local e diz se ela repete outra dos últimos 30 dias."""
    import json
    from datetime import date, timedelta
    words = [w for w in re.findall(r"[a-z0-9_-]{4,}", fold(own_text(prompt))) if w not in CORRECTION_WORDS]
    terms = _terms(" ".join(words))
    if len(terms) < RECURRENCE_MIN_TERMS:
        return []
    today = today or date.today()
    since = (today - timedelta(days=RECURRENCE_DAYS)).isoformat()
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        rows = []
    rows = [row for row in rows if row.get("dia", "") >= since]
    current = set(terms)
    repeated = any(len(current & set(row["termos"])) / len(current | set(row["termos"])) >= RECURRENCE for row in rows)
    rows.append(dict(dia=today.isoformat(), termos=terms))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows[-500:]), encoding="utf-8")
    return ["reincidencia"] if repeated else []


def from_call(call_key, state, denied_before):
    """A mesma chamada logo em seguida, sem nada entre elas, é retentativa; após bloqueio já conta como bloqueio."""
    previous = state.get("ultima_chamada")
    state["ultima_chamada"] = call_key
    return ["comando_refeito"] if previous == call_key and not denied_before else []


def from_denial(rule, state):
    """A mesma regra barrando de novo na sessão indica trava mal explicada ou instrução que o agente não segue."""
    key = short_hash(rule[:60])
    counts = state.setdefault("atrito_regras", {})
    counts[key] = counts.get(key, 0) + 1
    if len(counts) > 30:
        state["atrito_regras"] = dict(list(counts.items())[-30:])
    return ["bloqueio_repetido"] if counts[key] == 2 else []


def self_correction(message, state):
    """Distingue uma admissão espontânea de uma resposta à cobrança da pessoa."""
    if state.get("turno_correcao") or not OWN_ERROR.search(fold(message)):
        return []
    return ["correcao" if state.get("turno_cobranca") else "autocorrecao"]


def reflection(message):
    text = fold(message).replace("**", "").replace("`", "")
    text = "\n".join(line.lstrip(" #>-") for line in text.splitlines() if not line.lstrip().startswith(">"))
    cause = CAUSE.search(text)
    adjustment = ADJUSTMENT.search(text)
    if cause and adjustment:
        why = text[cause.end():].split("\n", 1)[0]
        change = text[adjustment.end():].split("\n", 1)[0]
        if len(why.split()) >= 3 and len(change.split()) >= 4 and LOCATION.search(change):
            return "reflexao_feita"
    return "reflexao_ausente"


def notice(kinds):
    """Pedido de reflexão quando a pessoa corrigiu o agente."""
    if "correcao" in kinds:
        return ("YABook: a mensagem parece corrigir o agente. Se o erro estiver claro, indique a causa provável e "
                "o ajuste concreto para evitar repetição, indicando onde mudar e o que mudar. Use Causa e Ajuste "
                "na resposta. Se a correção for vaga, confirme qual foi o erro antes de generalizar uma regra.")
    return ""
