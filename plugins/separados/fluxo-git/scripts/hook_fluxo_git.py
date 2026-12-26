"""Eventos da parte Fluxo Git: as regras curtas de Git no início da conversa."""

RULES = """Fluxo Git do YABook: siga o AGENTS.md do projeto. Antes de editar, confira branch, alterações e último commit.
Commit, push, PR e merge seguem o pedido da pessoa. Edição e push em main, dev ou release, push forçado e descarte de
trabalho só com pedido. Formatos de issue, branch, commit e PR: skill `fluxo-git`."""


def inicio(event, cfg):
    return RULES
