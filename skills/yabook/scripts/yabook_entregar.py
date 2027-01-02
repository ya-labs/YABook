#!/usr/bin/env python3
"""Leva uma entrega do GitHub até o fim: PR, checks, merge, limpeza e plugin. Para no que ninguém autorizou.

O estado é lido do Git e do GitHub a cada chamada: rodar de novo continua da etapa pendente. Sem opção nenhuma, só
confere. Cada opção autoriza uma etapa, e só com o ok da pessoa: `--publicar` (push e PR), `--integrar N` (merge do
PR N), `--limpar` (pasta e branches) e `--sincronizar` (plugin, só no repositório do YABook).

Termina com 0 (nada pendente), 1 (falhou), 3 (falta uma decisão, ou desligado) ou 4 (checks ainda rodando).

No repositório com `.yabook/entregar.json` em `{"ligado": true}`, `--publicar` termina ao abrir o PR, com 0 e o pedido de
revisão pronto, e `--integrar` exige a revisão que liberou para o commit que entra (`revisao_pr.py`).

Desligar: `"entregar": {"ligado": false}` no config do YABook.
Medição: evento `Entrega` no log local do hook. Pergunta: a mediana de chamadas do PR ao fim cai de 8 para 4 em 15
entregas? Se não, ou se houver merge sem pedido, remover.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import revisao_pr as revisao  # noqa: E402
import yabook_worktree as worktree  # noqa: E402
from repo_identity import ADDRESSES, identity  # noqa: E402
from stdio_utf8 import PYTHON, utf8_stdio  # noqa: E402
from tasks_runtime.merge_check import check_failed, checks, latest  # noqa: E402

DONE, FAILED, DECISION, RUNNING = 0, 1, 3, 4
WAIT = 540  # segundos por chamada: cabe no limite de 10 minutos de um comando do agente
STEP, CHECKS_START = 10, 30  # entre consultas; até os checks aparecerem no GitHub
CHECKS_LATE = 300  # o repositório tem workflow de PR, e o GitHub pode demorar a registrar os checks
RELEASE = "release-plugin.yml"
FIELDS = ("number,title,url,state,isDraft,headRefName,headRefOid,baseRefName,isCrossRepository,mergeable,"
          "mergeStateStatus,reviewDecision,statusCheckRollup,mergeCommit,createdAt")
TYPED = re.compile(r"(feat|fix|docs|chore|refactor|ci|test|perf|style|build)(\([^)]*\))?!?:", re.I)

TRUNK = re.compile(r"(main|master|dev|develop|release/.+)$")  # onde uma entrega costuma ser integrada
SAMPLE = 20  # PRs integrados que mostram o padrão de título do projeto


class Stop(Exception):
    """Fim da chamada: código de saída, motivo e as opções que faltam, quando a pessoa pode autorizar."""

    def __init__(self, code, reason, options=""):
        super().__init__(reason)
        self.code, self.options = code, options


class Delivery:
    def __init__(self, args):
        self.args, self.number = args, args.integrar or args.pr
        self.main = worktree.worktrees(args.repo_dir)[0]["pasta"]
        remote = worktree.REMOTE.search(worktree.git(self.main, "remote", "get-url", "origin").strip())
        if not remote:
            raise ValueError("o remoto origin não é do GitHub")
        self.repo, self.deadline = remote[1], time.monotonic() + args.espera
        self.pushed, self.replaced, self.stage, self.branch = False, None, "pr", ""
        self.review, self.opened = {}, False  # configuração da revisão, se o repositório a liga; o PR nasceu nesta chamada
        self.sent = self.base = ""  # commit enviado agora, que o GitHub pode demorar a mostrar

    def gh(self, *args):
        result = worktree.run("gh", *args, "-R", self.repo)
        if result.returncode:
            raise ValueError("gh %s falhou: %s" % (" ".join(args[:2]), (result.stderr or result.stdout).strip()[-300:]))
        return result.stdout

    def view(self):
        return json.loads(self.gh("pr", "view", str(self.number), "--json", FIELDS))

    def pause(self, reason):
        if time.monotonic() >= self.deadline:
            raise Stop(RUNNING, reason)
        time.sleep(STEP)

    # PR
    def find(self):
        """Número do PR da branch; publica a branch e abre o PR quando falta e foi autorizado."""
        item = worktree.locate(self.main, self.args.alvo) if self.args.alvo else self.current()
        branch, commit = item["branch"], item["commit"]
        if not branch:
            raise ValueError("a pasta está sem branch; informe a branch ou --pr")
        self.branch = branch
        prs, failure = worktree.pull_requests(self.main, branch)
        state = worktree.remote_state(self.main)
        if failure or not state:
            raise ValueError(failure or "não foi possível consultar o remoto")
        own = [pr for pr in prs if pr["headRefName"] == branch and not pr["isCrossRepository"]]
        for wanted in ("OPEN", "MERGED"):
            for pr in own:
                if pr["state"] == wanted and (wanted == "OPEN" or pr["headRefOid"] == commit):
                    return pr["number"]
        delivered, detail = worktree.delivery(self.main, branch, commit, prs, state["padrao"])
        if delivered:
            return detail
        if delivered is None:
            raise ValueError(detail)
        base = self.target(branch, commit, state)
        if branch == base:
            raise ValueError("%s é a própria base; rode na branch da entrega" % branch)
        if not self.args.publicar:
            raise Stop(DECISION, "a branch %s não tem PR: enviar e abrir em %s" % (branch, base),
                       "--publicar --titulo <título> --corpo <arquivo.md> --base " + base)
        return self.create(item, base)

    def target(self, branch, commit, state):
        """Base do PR novo: a pedida, a gravada pelo `gh issue develop --base` ou a branch de integração de onde esta saiu."""
        kept = worktree.run("git", "-C", self.main, "config", "branch.%s.gh-merge-base" % branch).stdout.strip()
        if self.args.base or kept in state["branches"]:
            return self.args.base or kept
        if branch == state["padrao"]:
            return branch
        if TRUNK.match(branch):  # release ou dev vai para a principal, não para a branch de onde saiu
            return next((name for name in ("main", "master") if name in state["branches"]), state["padrao"])
        tips = {name: tip for name, tip in state["branches"].items()
                if name != branch and (name == state["padrao"] or TRUNK.match(name))}
        if not tips:
            raise ValueError("o remoto não tem branch para receber o PR; envie antes a principal")
        if len(tips) < 2:
            return next(iter(tips))
        missing = ["refs/heads/" + name for name, tip in tips.items()
                   if worktree.run("git", "-C", self.main, "cat-file", "-e", tip + "^{commit}").returncode]
        if missing:
            worktree.git(self.main, "fetch", "-q", "origin", *missing)
        # Só a linha da própria entrega: um merge da outra base traria os commits dela para a conta.
        ahead = {name: int(worktree.git(self.main, "rev-list", "--first-parent", "--count", commit, "^" + tip))
                 for name, tip in tips.items()}
        near = sorted(name for name in ahead if ahead[name] == min(ahead.values()))
        if len(near) > 1:
            raise Stop(DECISION, "a branch %s pode ir para %s: escolher a base do PR" % (branch, " ou ".join(near)),
                       "--publicar --titulo <título> --corpo <arquivo.md> --base <%s>" % "|".join(near))
        return near[0]

    def typed_titles(self, base):
        """A maioria dos últimos PRs integrados na base leva tipo no título: é o padrão do projeto."""
        titles = [pr["title"] for pr in json.loads(self.gh("pr", "list", "--state", "merged", "--base", base,
                                                           "--limit", str(SAMPLE), "--json", "title"))]
        return sum(bool(TYPED.match(title)) for title in titles) * 2 > len(titles)

    def current(self):
        top = worktree.git(self.args.repo_dir, "rev-parse", "--show-toplevel").strip()
        return worktree.locate(self.main, os.path.abspath(top))

    def create(self, item, base):
        title = (self.args.titulo or "").strip()
        self.review = revisao.settings(self.main, self.args.repo_dir, self.repo, base, item["commit"])
        if self.review:
            self.complete(title, base)
        body = Path(self.args.corpo).read_text(encoding="utf-8-sig") if self.args.corpo else ""
        if not title or not body.strip():
            raise ValueError("para abrir o PR, informe --titulo e --corpo com um arquivo preenchido")
        if TYPED.match(title) and not self.typed_titles(base):
            raise ValueError("o título do PR não leva prefixo de tipo, que não é o padrão dos PRs de %s: %s" % (base, title))
        self.push(item)
        url = self.gh("pr", "create", "--base", base, "--head", item["branch"], "--title", title,
                      "--body-file", os.path.abspath(self.args.corpo)).split()[-1]
        print("PR aberto em %s: %s" % (base, url))
        self.card(lambda store, cfg, flow: self.card_opened(store, cfg, flow, item, url))
        self.opened, self.sent, self.base = True, item["commit"], base
        return int(url.rstrip("/").rsplit("/", 1)[-1])

    def complete(self, title, base):
        """Diz tudo o que falta para abrir o PR, com o comando já preenchido no que veio."""
        path, missing = self.args.corpo, []
        if not title:
            missing.append("--titulo com o título do PR")
        if not path or not Path(path).is_file():
            missing.append("--corpo com um arquivo Markdown que exista")
        if missing:
            raise ValueError('falta %s. Comando: %s --publicar --titulo "%s" --corpo "%s" --base %s' % (
                " e ".join(missing), self.command(), title or "<título>",
                path if path and Path(path).is_file() else "<arquivo.md>", base))

    def push(self, item):
        if item["pasta"] and (changed := worktree.pending(item["pasta"])[0]):
            print("Aviso: %d arquivo(s) sem commit ficaram fora do envio: %s"
                  % (len(changed), ", ".join(changed[:worktree.LIST_LIMIT])))
        ref = "refs/heads/" + item["branch"]
        result = worktree.run("git", "-C", self.main, "push", "-q", "-u", "origin", ref + ":" + ref, timeout=300)
        if result.returncode:  # nunca força: branch que divergiu é decisão
            raise ValueError("o envio da branch falhou: " + (result.stderr or result.stdout).strip()[-300:])
        self.pushed = True

    def update(self, view):
        """Commits locais que ainda não estão no PR aberto."""
        if view["isCrossRepository"]:
            return
        try:
            item = worktree.locate(self.main, view["headRefName"])
        except ValueError:
            return  # sem cópia local, vale o que está no GitHub
        commit, head = item["commit"], view["headRefOid"]
        if commit == head:
            return
        self.have(head, "refs/heads/" + view["headRefName"])
        if not worktree.run("git", "-C", self.main, "merge-base", "--is-ancestor", commit, head).returncode:
            print("Aviso: a branch local está atrás do PR; vale o commit do PR, %s." % head[:7])
            return
        if not self.args.publicar:
            raise Stop(DECISION, "a branch local tem commits que não estão no PR #%d: enviar" % self.number, "--publicar")
        self.push(item)
        self.replaced, self.sent = head, commit
        print("Commits enviados ao PR #%d." % self.number)

    def have(self, commit, ref):
        if worktree.run("git", "-C", self.main, "cat-file", "-e", commit + "^{commit}").returncode:
            worktree.git(self.main, "fetch", "-q", "origin", ref)

    def expects_checks(self, view):
        """O commit do PR traz workflow que roda em PR: "nenhum check" ainda não quer dizer aprovado."""
        head = view["headRefOid"]
        self.have(head, "refs/pull/%d/head" % self.number)
        return not worktree.run("git", "-C", self.main, "grep", "-q", "-E", "^[^#]*pull_request", head, "--", ".github/workflows").returncode

    # Revisão, só onde o repositório a liga
    def ask(self, base, view=None):
        """Depois de `--publicar`: o pedido pronto na abertura e na correção do que foi barrado; nos outros envios, um aviso."""
        commit, found = self.sent or view["headRefOid"], []
        if view:
            found = revisao.verdicts(self.repo, self.number, view["createdAt"])
            result, reason = revisao.judge(found, commit)
            if result:
                print("Revisão: %s." % reason)
                return
            if self.sent and not (found and found[-1]["resultado"] == revisao.BLOCKED):
                print("Aviso: a revisão anterior não vale para o commit novo, %s. Antes de juntar, peça outra." % commit[:7])
                return
        print(revisao.request(self.repo, self.number, commit))
        print("Depois da revisão que liberar e dos checks, com o ok da pessoa: %s --integrar %d --metodo %s"
              % (self.command(), self.number, self.method(base)))

    def method(self, base):
        """O método que a configuração define para a base, em `"metodo": {"dev": "merge"}`; sem ele, as opções."""
        methods = self.review.get("metodo")
        return methods.get(base, "<squash|merge>") if isinstance(methods, dict) else "<squash|merge>"

    def reviewed(self, view):
        """Para sem a revisão que liberou o commit que vai entrar."""
        commit = self.sent or view["headRefOid"]
        result, reason = revisao.judge(revisao.verdicts(self.repo, self.number, view["createdAt"]), commit)
        if result == revisao.BLOCKED:
            raise Stop(FAILED, reason + "; corrija e envie com --publicar")
        if not result:
            print(revisao.request(self.repo, self.number, commit))
            raise Stop(DECISION, "falta a revisão que libera: " + reason)

    # Checks e merge
    def ready(self):
        """Espera os checks terminarem; devolve o PR pronto para o merge, ou já integrado."""
        begun, failures = time.monotonic(), 0
        while True:
            try:
                view, failures = self.view(), 0
            except ValueError:
                failures += 1  # uma consulta perdida não encerra a espera
                if failures == 3:
                    raise
                self.pause("o GitHub não respondeu")
                continue
            if view["state"] != "OPEN":
                return view
            if view["headRefOid"] == self.replaced:  # os checks ainda são os do commit anterior ao envio
                begun = time.monotonic()
                self.pause("o GitHub ainda não mostra os commits enviados ao PR #%d" % self.number)
                continue
            entries, status = latest(view["statusCheckRollup"]), view["mergeStateStatus"]
            verdict, settled = checks(entries), time.monotonic() - begun >= CHECKS_START
            if verdict is None and settled and time.monotonic() - begun < CHECKS_LATE and self.expects_checks(view):
                self.pause("os checks do PR #%d ainda não apareceram" % self.number)
                continue
            if view["mergeable"] == "CONFLICTING":
                raise Stop(FAILED, "o PR tem conflito com %s" % view["baseRefName"])
            if verdict == "falhou":
                raise Stop(FAILED, "check falhou: " + "; ".join(
                    "%s %s" % (entry.get("name") or entry.get("context"), entry.get("detailsUrl") or entry.get("targetUrl") or "")
                    for entry in entries if check_failed(entry)))
            if verdict == "verde" and (settled or not self.pushed) or verdict is None and settled:
                if view["isDraft"]:
                    raise Stop(DECISION, "o PR ainda é rascunho")
                if status == "BEHIND":
                    raise Stop(FAILED, "a branch está atrás de %s, que exige atualização" % view["baseRefName"])
                if status == "BLOCKED" and view["reviewDecision"] in ("REVIEW_REQUIRED", "CHANGES_REQUESTED"):
                    raise Stop(DECISION, "falta a aprovação da revisão do PR")
                if status == "BLOCKED" and settled:
                    raise Stop(DECISION, "as regras de %s ainda não permitem o merge" % view["baseRefName"])
                if status not in ("BLOCKED", "UNKNOWN"):
                    print("Checks: %s." % ("%d sem falha" % len(entries) if entries else "nenhum neste PR"))
                    return view
            self.pause("os checks do PR #%d ainda não terminaram" % self.number)

    def integrate(self, view):
        if self.review:  # de novo depois da espera: o commit pode ser outro, e uma revisão pode ter barrado
            self.sent = ""
            self.reviewed(view)
        if self.args.integrar != view["number"]:
            raise Stop(DECISION, "integrar o PR #%d (%s) em %s" % (view["number"], view["title"], view["baseRefName"]),
                       "--integrar %d --metodo %s" % (view["number"], self.method(view["baseRefName"])))
        # Só o commit cujos checks foram conferidos; nunca `--admin`.
        command, body = ["--" + self.args.metodo, "--match-head-commit", view["headRefOid"]], ""
        if self.args.metodo == "squash":
            base = view["baseRefName"]
            worktree.git(self.main, "fetch", "-q", "origin", "refs/heads/%s:refs/remotes/origin/%s" % (base, base))
            self.have(view["headRefOid"], "refs/pull/%d/head" % view["number"])
            body = "Histórico da branch contra %s:\n%s" % (base, worktree.git(
                self.main, "log", "--reverse", "--format=- %s (%h)", "refs/remotes/origin/%s..%s" % (base, view["headRefOid"])))
            command += ["--subject", "%s (#%d)" % (view["title"], view["number"])]
        failure = None
        with tempfile.TemporaryDirectory(prefix="yabook-entregar-") as folder:
            if body:  # por arquivo: um histórico longo não cabe na linha de comando do Windows
                path = Path(folder) / "corpo.md"
                path.write_bytes(body.encode("utf-8"))
                command += ["--body-file", str(path)]
            try:
                self.gh("pr", "merge", str(view["number"]), *command)
            except ValueError as error:
                failure = error  # a resposta pode se perder depois de o merge acontecer
        view = self.view()
        if view["state"] != "MERGED":
            raise failure or Stop(RUNNING, "o GitHub recebeu o merge do PR #%d e ainda não o concluiu" % view["number"])
        self.card(self.card_merged)
        return view

    # Card: o hook só enxerga o `gh` que o agente digita, então o aviso ao Tasks sai daqui
    def card(self, action):
        try:
            from tasks_runtime import issueflow, sync_worker
            store, cfg = worktree.open_tasks()
            if store is None:
                return
            action(store, cfg, issueflow)
            sync_worker.schedule(cfg)
        except FileNotFoundError:
            return  # sem Tasks nesta máquina
        except (ImportError, OSError, ValueError, KeyError) as error:
            print("Aviso: o card não foi atualizado: %s" % error)

    def card_opened(self, store, cfg, flow, item, url):
        ref = flow.ref_from_branch(self.main, item["branch"])
        if ref:
            flow.advance(store, cfg, ref, "revisao", pr=url, automatic=True)
        flow.opened_pr(store, cfg, url)

    def card_merged(self, store, cfg, flow):
        result = flow.conclude_pr(store, cfg, self.main, self.number)
        print("Card: %s." % (result.get("motivo") or "em " + str(result.get("coluna")) if result.get("id")
                             else result.get("motivo") or "nenhum para a issue do PR"))

    # Depois do merge
    def clean(self, view):
        if view["isCrossRepository"]:
            return
        branch = view["headRefName"]
        if worktree.permanent(branch, None):
            print("Limpeza: %s é permanente e fica." % branch)
            return
        try:
            item = worktree.locate(self.main, branch)
        except ValueError:
            print("Limpeza: não há pasta nem branch local.")
            return
        result = worktree.clean(self.main, branch)
        if not result["pode_remover"]:
            raise Stop(DECISION, "a entrega não pode ser limpa: " + "; ".join(result["motivos"]))
        if not self.args.limpar:
            folder = "a pasta %s e " % item["pasta"] if item["pasta"] and not item["principal"] else ""
            raise Stop(DECISION, "apagar %sa branch %s, local e remota" % (folder, branch), "--limpar")
        here, folder = os.path.realpath(os.getcwd()), item["pasta"] and os.path.realpath(item["pasta"])
        if folder and not item["principal"] and (here == folder or here.startswith(folder + os.sep)):
            raise Stop(DECISION, "a limpeza precisa rodar de fora da pasta que vai sair", "--limpar")
        result = worktree.clean(self.main, branch, apply=True)
        if not result["removida"]:
            raise Stop(FAILED, "a limpeza ficou incompleta: " + "; ".join(result["motivos"]))
        print("Limpeza: %s saiu." % branch)

    def sync(self, view):
        if identity(self.repo) != identity(ADDRESSES[0]) or view["baseRefName"] != "main":
            return
        begun, commit = time.monotonic(), view["mergeCommit"]["oid"]
        while True:
            runs = json.loads(self.gh("run", "list", "--workflow", RELEASE, "--commit", commit, "--limit", "1",
                                      "--json", "status,conclusion,url"))
            if runs and runs[0]["status"] == "completed":
                break
            if not self.args.sincronizar:  # sem autorização não há por que esperar a suíte
                raise Stop(DECISION, "atualizar o plugin quando a suíte do commit integrado passar", "--sincronizar")
            if not runs and time.monotonic() - begun >= CHECKS_START:
                raise Stop(FAILED, "a publicação do plugin não rodou no commit %s" % commit[:7])
            self.pause("a suíte depois do merge ainda não terminou")
        if runs[0]["conclusion"] != "success":
            raise Stop(FAILED, "a suíte ou a publicação do plugin falhou: " + runs[0]["url"])
        states = self.plugin()
        if set(states.values()) == {"synchronized"}:
            print("Plugin: já está na versão publicada.")
            return
        if not self.args.sincronizar:
            raise Stop(DECISION, "atualizar o plugin instalado (%s)" % ", ".join(states), "--sincronizar")
        states = self.plugin("--apply")
        if set(states.values()) - {"synchronized", "updated"}:
            raise Stop(FAILED, "o plugin não foi atualizado por inteiro: " + json.dumps(states, ensure_ascii=False))
        print("Plugin: atualizado (%s). Vale em nova sessão." % ", ".join(states))

    def plugin(self, *options):
        """{instalação: estado}; o registro pendente aparece no lugar do estado."""
        result = worktree.run(sys.executable, str(Path(__file__).with_name("yabook_remote_update.py")), *options, timeout=600)
        if result.returncode:
            raise ValueError("a consulta do plugin falhou: " + (result.stderr or result.stdout).strip()[-300:])
        parts = json.loads(result.stdout.strip().splitlines()[-1])["components"]
        return {name: part["registration"] if part.get("registration", "").startswith("pending") else part["status"]
                for name, part in parts.items()}

    def run(self):
        """Paradas da chamada: uma antes do merge; depois dele, limpeza e plugin não dependem um do outro."""
        try:
            self.number = self.number or self.find()
            if self.review and self.opened:
                self.ask(self.base)
                return []
            view = self.view()
            if view["state"] == "OPEN":
                self.update(view)
                self.review = revisao.settings(self.main, self.args.repo_dir, self.repo, view["baseRefName"],
                                                self.sent or view["headRefOid"])
                if self.review and self.args.integrar:  # antes da espera: sem revisão, os checks não bastam
                    self.stage = "revisao"
                    self.reviewed(view)
                elif self.review and self.args.publicar:
                    self.ask(view["baseRefName"], view)
                    return []
                self.stage = "checks"
                view = self.ready()
            if view["state"] == "OPEN":
                self.stage = "merge"
                view = self.integrate(view)
            if view["state"] != "MERGED":
                raise Stop(FAILED, "o PR #%d foi fechado sem merge" % self.number)
        except Stop as stop:
            return [stop]
        print("PR #%d integrado em %s: %s" % (view["number"], view["baseRefName"], (view["mergeCommit"] or {}).get("oid", "")[:7]))
        stops = []
        for self.stage, action in (("limpeza", self.clean), ("plugin", self.sync)):
            try:
                action(view)
            except Stop as stop:
                stops.append(stop)
            except ValueError as error:  # uma falha não impede a outra etapa
                stops.append(Stop(FAILED, str(error)))
        return stops

    def command(self):
        again = '%s "%s" --repo-dir "%s"' % (PYTHON, Path(__file__).resolve().as_posix(), Path(self.main).as_posix())
        return again + (" --pr %d" % self.number if self.number else " " + self.branch)

    def report(self, stops):
        for stop in stops:
            print("%s: %s." % ({FAILED: "FALHOU", RUNNING: "RODANDO"}.get(stop.code, "FALTA DECIDIR"), stop))
        options = [stop.options for stop in stops if stop.options]
        if options:
            print("Só com o ok da pessoa: %s %s" % (self.command(), " ".join(options)))
        elif any(stop.code == RUNNING for stop in stops):
            print("Para continuar, repita o comando com as mesmas opções.")
        codes = {stop.code for stop in stops}
        return next((code for code in (FAILED, RUNNING, DECISION) if code in codes), DONE)


def hook():
    try:
        import yabook_hook
        return yabook_hook
    except ImportError:  # plugins separados: sem o hook de hoje
        return None


def enabled(module):
    try:
        return not module or (module.config().get("entregar") or {}).get("ligado") is not False
    except (OSError, ValueError, AttributeError):  # config ilegível não impede a entrega
        return True


def main(argv=None):
    parser = argparse.ArgumentParser(prog="yabook entregar", description=__doc__.splitlines()[0])
    parser.add_argument("alvo", nargs="?", help="pasta ou branch da entrega; padrão: a atual")
    parser.add_argument("--repo-dir", default=".")
    parser.add_argument("--pr", type=int, metavar="N", help="continua a entrega deste PR, mesmo sem a branch local")
    parser.add_argument("--publicar", action="store_true", help="autoriza o push da branch e a abertura do PR")
    parser.add_argument("--titulo", help="título do PR novo")
    parser.add_argument("--corpo", metavar="ARQUIVO", help="Markdown com o corpo do PR novo")
    parser.add_argument("--base", help="base do PR novo; padrão: a branch de integração de onde a entrega saiu")
    parser.add_argument("--integrar", type=int, metavar="N", help="autoriza o merge do PR N; exige --metodo")
    parser.add_argument("--metodo", choices=["squash", "merge"])
    parser.add_argument("--limpar", action="store_true", help="autoriza apagar a pasta e as branches entregues")
    parser.add_argument("--sincronizar", action="store_true", help="autoriza atualizar o plugin instalado")
    parser.add_argument("--espera", type=float, default=WAIT, help="segundos de espera nesta chamada (padrão: %d)" % WAIT)
    args = parser.parse_args(argv)
    if args.integrar and not args.metodo:
        parser.error("--integrar exige --metodo squash ou merge")
    if args.integrar and args.pr and args.integrar != args.pr:
        parser.error("--integrar e --pr citam PRs diferentes")
    module, started, delivery, code = hook(), time.monotonic(), None, FAILED
    if not enabled(module):
        print("Nada foi feito: `entregar.ligado` está false no config. Use git e gh à mão.")
        return DECISION
    try:
        delivery = Delivery(args)
        code = delivery.report(delivery.run())
    except (OSError, ValueError) as error:
        print("FALHOU: %s." % str(error).rstrip("."))
    finally:
        if module:
            module.record_stats("Entrega", 0, ms=round((time.monotonic() - started) * 1000),
                                pr=delivery and delivery.number, etapa=delivery and delivery.stage,
                                result={DONE: "ok", FAILED: "falhou", RUNNING: "rodando"}.get(code, "decidir"))
    return code


if __name__ == "__main__":
    utf8_stdio()
    sys.exit(main())
