"""Faxina periódica da memória: diagnóstico, recomendação por tempo/volume/problemas e registro."""
import glob
import re
import os
from datetime import datetime, timezone
from pathlib import Path

from .core import COLLECTIONS, read_json, snapshot_entries, stale_groups, write_json

DEFAULTS = dict(days=14, changes=10, problems=10, max_days=30, proposal_days=14, hypothesis_days=60,
                retention_floor=0.15)
LIMIT = 20  # itens listados por categoria; a contagem é sempre completa


def now():
    return datetime.now(timezone.utc)


def parse(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def settings(cfg):
    return dict(DEFAULTS, **(cfg.get("learning", {}).get("cleanup") or {}))


def last_cleanup(snapshot):
    """Data da última faxina; sem registro, conta desde a criação da base."""
    metadata = snapshot["metadata"]
    return parse(metadata.get("maintenance", {}).get("last_cleanup") or metadata.get("created_at")) or now()


def changes_since(vault, moment):
    """Lotes aplicados depois da data (recibos do histórico)."""
    count = 0
    for path in glob.glob(str(vault.root / "history" / "*.json")):
        receipt = read_json(path)
        created = parse(receipt.get("created_at"))
        # O lote que só registra a faxina não é alteração de conhecimento.
        if all(c.get("collection") == "metadata" for c in receipt.get("changes", [])):
            continue
        count += bool(created and created > moment)
    return count


def problems(snapshot):
    """Problemas baratos de contar, usados também na recomendação."""
    entries = list(snapshot_entries(snapshot))
    groups = [e for e in entries if e["collection"] == "groups"]
    members = {m for g in groups for m in g.get("members", [])}
    group_ids = {g["id"] for g in groups}
    orphans = sorted(e["id"] for e in entries if e["collection"] == "records" and e["id"] not in members
                     and e.get("parent") not in group_ids and e.get("kind") != "profile"
                     and e.get("state") not in ("archived", "superseded"))
    return dict(stale_summaries=sorted(stale_groups(snapshot)), orphans=orphans)


def status(vault, cfg, snapshot=None):
    """Recomenda a faxina quando tempo e volume ou problemas acumulados passam dos limites."""
    snapshot = snapshot or vault.snapshot()
    limits = settings(cfg)
    since = last_cleanup(snapshot)
    days = (now() - since).days
    changes = changes_since(vault, since)
    found = problems(snapshot)
    count = len(found["stale_summaries"]) + len(found["orphans"])
    reasons = []
    if days >= limits["days"] and changes >= limits["changes"]:
        reasons.append(f"{days} dias e {changes} lotes desde a última faxina")
    if count >= limits["problems"]:
        reasons.append(f"{count} problema{'s' if count != 1 else ''} acumulado{'s' if count != 1 else ''}")
    if days >= limits["max_days"] and changes:
        reasons.append(f"{days} dias com alterações desde a última faxina")
    return dict(due=bool(reasons), days=days, changes=changes, stale_summaries=len(found["stale_summaries"]),
                orphans=len(found["orphans"]), reasons=reasons, last_cleanup=since.isoformat(timespec="seconds"))


def diagnose(vault, cfg, limit=LIMIT):
    """Diagnóstico somente leitura para `memory clean`: o que é mecânico e o que exige julgamento."""
    snapshot = vault.snapshot(read_only=True)
    limits = settings(cfg)
    entries = list(snapshot_entries(snapshot))
    found = problems(snapshot)
    cutoff = now().timestamp()
    proposals = []
    for path in glob.glob(str(vault.local / "proposals" / "*.json")):
        if (cutoff - os.path.getmtime(path)) / 86400 >= limits["proposal_days"]:
            proposals.append(os.path.basename(path)[:-5])
    hypotheses, triggers, evidence = [], [], []
    for entry in entries:
        if entry["collection"] != "records" or entry.get("state") in ("archived", "superseded"):
            continue
        dates = [parse(e.get("date")) for e in entry.get("evidence", []) if e.get("date")]
        newest = max((d for d in dates if d), default=None)
        if entry.get("state") == "hypothesis" and (not newest or (now() - newest).days >= limits["hypothesis_days"]):
            hypotheses.append(entry["id"])
        found_triggers = entry.get("triggers") or []
        if entry.get("kind") in ("knowledge", "procedure") and found_triggers and all(len(t.split()) == 1 for t in found_triggers):
            triggers.append(entry["id"])
        if any(not portable(e) for e in entry.get("evidence", [])):
            evidence.append(entry["id"])
    from .learning import cited_project, project_names
    names = project_names(cfg, snapshot)
    personal = [e for e in entries if e["collection"] == "records" and e.get("kind") == "preference"
                and e["scope"] == ["Pessoa"] and e.get("state") not in ("archived", "superseded")]
    misplaced = [dict(id=e["id"], escopo_sugerido=cited[1]) for e in personal if (cited := cited_project(e, names))]
    judgment = dict(old_proposals=sorted(proposals), old_hypotheses=sorted(hypotheses),
                    single_word_triggers=sorted(triggers), evidence_elsewhere=sorted(evidence),
                    project_in_personal=sorted(misplaced, key=lambda row: row["id"]),
                    **_feedback(vault), cold=_cold(vault, entries, limits["retention_floor"]))
    return dict(status(vault, cfg, snapshot), personal_preferences=len(personal),
                totals={k: len(v) for k, v in dict(found, **judgment).items()},
                # Mecânico: encaixar em grupo e revisar resumo. Julgamento: decidir antes de mudar.
                mechanical={k: v[:limit] for k, v in found.items()},
                judgment={k: v[:limit] for k, v in judgment.items()})


RARELY_USEFUL, MIN_DELIVERIES = 0.2, 4


def _stats():
    return Path(os.environ.get("YABOOK_CONFIG", str(Path.home() / ".config/yabook/config.json"))).parent / "hook-stats.jsonl"


def _cold(vault, entries, floor, stats=None):
    """Decaimento por tipo (#601): conhecimento e experiências frios, com nota e motivo, para arquivar com aprovação."""
    from . import importance, retention
    stats = stats or _stats()
    return retention.cold(entries, importance.readings(stats), floor=floor, scopes=importance.project_scopes(stats))


def _feedback(vault, stats=None):
    """Retorno de uso (#600): marcados como errado/desatualizado e entregues muito sem uso, para julgar."""
    from . import importance
    stats = stats or _stats()
    rows = importance.table(vault, stats, limit=10**6)
    return dict(marked_stale=sorted(r["id"] for r in rows if r["marca"] in importance.LOW_MARKS),
                rarely_useful=sorted(r["id"] for r in rows if r["marca"] is None and r["importancia"] <= RARELY_USEFUL
                                     and r["entregas"] >= MIN_DELIVERIES))


LOCAL_REPORT = re.compile(r"rollout_summaries/|(?:^|/)sessions?/|\.jsonl\b|^(?:/home/|/Users/|/tmp/|~/|[A-Za-z]:\\)")


def portable(item):
    """Evidência vale em outra máquina se não aponta para relato/arquivo local ou se traz resumo."""
    return bool(item.get("summary")) or not LOCAL_REPORT.search(item.get("ref", ""))


def check(vault, cfg, save_before=False):
    """Consulta não persiste; a execução salva explicitamente o diagnóstico anterior."""
    report = diagnose(vault, cfg)
    if save_before:
        cold = diagnose(vault, cfg, limit=None)["judgment"]["cold"]  # todos os frios sugeridos, não só os listados
        write_json(vault.local / "clean-check.json", dict(at=now().isoformat(), totals=report["totals"],
                                                          cold=[row["id"] for row in cold]))
    return report


def done_change(vault, batches, note="", cfg=None):
    """Registra a faxina só se o número de lotes bate com o histórico; guarda o diagnóstico de
    antes (último clean-check desde a faxina anterior) e de depois, e as pendências mantidas."""
    batches = int(batches)
    snapshot = vault.snapshot()
    from .so_neste_pc import private
    here = {i for c in COLLECTIONS for i in snapshot[c]}
    def visible(items):
        """O registro da faxina é enviado: não cita o que já saiu da base nem o que fica só neste PC (#1114)."""
        return items if not private(vault) else [i for i in items if not isinstance(i, str) or i in here or i.startswith("P-")]
    applied = changes_since(vault, last_cleanup(snapshot))
    after = diagnose(vault, cfg or {})
    pending = sum(len(v) for v in after["mechanical"].values())
    if batches < 0 or batches > applied:
        raise ValueError(f"Lotes informados ({batches}) não batem com os aplicados desde a última faxina ({applied})")
    if batches == 0 and pending:
        raise ValueError("Faxina sem lotes com pendências mecânicas: encaixe registros e revise resumos antes de concluir")
    saved = vault.local / "clean-check.json"
    before = read_json(saved) if saved.exists() else None
    if before and (parse(before.get("at")) or now()) < last_cleanup(snapshot):
        before = None  # diagnóstico anterior à última faxina não descreve esta
    return dict(collection="metadata", id="memory", value=dict(maintenance=dict(
        last_cleanup=now().isoformat(), batches=batches, note=note[:200],
        before=before["totals"] if before else None, after=after["totals"],
        kept={k: shown for k, v in after["judgment"].items() if (shown := visible(v))},
        cold=_cold_outcome(snapshot, visible((before or {}).get("cold") or [])))))


def _cold_outcome(snapshot, suggested):
    """#601: dos frios sugeridos no clean-check, quantos a faxina arquivou e quantos manteve; só ids e contagens."""
    states = {e["id"]: e.get("state") for e in snapshot_entries(snapshot)}
    archived = sorted(i for i in suggested if states.get(i) in ("archived", "superseded"))
    return dict(sugeridos=len(suggested), arquivados=len(archived), recusados=len(suggested) - len(archived),
                arquivados_ids=archived)


def cleanup_counts(root, day):
    """#601: frios sugeridos, arquivados e recusados na faxina concluída em `day` (dia local), e quantos
    dos arquivados nela já voltaram ao estado ativo; None se a última faxina não foi nesse dia."""
    from .core import Vault
    snapshot = Vault(root).snapshot(read_only=True)
    maintenance = snapshot["metadata"].get("maintenance") or {}
    moment, cold = parse(maintenance.get("last_cleanup")), maintenance.get("cold")
    if not moment or not cold or moment.astimezone().date().isoformat() != day:
        return None
    states = {e["id"]: e.get("state") for e in snapshot_entries(snapshot)}
    restored = sum(1 for i in cold.get("arquivados_ids") or [] if states.get(i) not in ("archived", "superseded"))
    return dict(sugeridos=cold.get("sugeridos", 0), arquivados=cold.get("arquivados", 0),
                recusados=cold.get("recusados", 0), restaurados=restored)

