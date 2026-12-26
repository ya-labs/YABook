"""Eventos da parte Docs: onde ficam os planos e as decisões."""


def inicio(event, cfg):
    from tasks_runtime import front_plan
    try:
        root = front_plan.docs_root(cfg.get("plano") or {})
    except ValueError:
        return "Docs sem pasta nesta máquina: informe `plano.docs` na configuração do YABook."
    return "Planos e decisões por assunto: %s. Antes de planejar, leia o plano do assunto." % root.as_posix()
