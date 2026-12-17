"""Multiplicador de autoridade do ranking da memória (#599).

Aplicado depois da fusão por posição: estado, tipo e importância do registro viram um fator
limitado a [LOW, HIGH]. Com peso 0 (padrão) o fator é exatamente 1 e o ranking não muda.
Só contas sobre dados existentes: nenhum modelo, índice ou serviço novo."""
LOW, HIGH = 0.55, 1.5
STATE = {"confirmed": 1.0, "hypothesis": 0.8}
KIND = {"preference": 1.1, "procedure": 1.05}
USE_LOW, USE_SPAN = 0.7, 0.6  # importância 0 → 0,7; 0,5 (neutra) → 1; 1 → 1,3


def parts(entry, importance=None):
    """`importance`: {id: 0..1} de importance.values (#600); ausente é neutro."""
    level = (importance or {}).get(entry.get("id"))
    return dict(estado=STATE.get(entry.get("state"), 1.0), tipo=KIND.get(entry.get("kind"), 1.0),
                uso=1.0 if level is None else round(USE_LOW + USE_SPAN * level, 4))


def factor(entry, weight=0.0, usage=None):
    """1 + peso × (estado × tipo × uso − 1), limitado a [LOW, HIGH]; peso 0 devolve 1.
    Registro marcado como errado ou desatualizado (importância 0) vai ao mínimo."""
    if not weight:
        return 1.0
    if (usage or {}).get(entry.get("id")) == 0:
        return LOW
    values = parts(entry, usage)
    raw = values["estado"] * values["tipo"] * values["uso"]
    return round(min(HIGH, max(LOW, 1 + weight * (raw - 1))), 4)
