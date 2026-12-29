"""Regressões do calendário e dos ícones compartilhados, executadas no JS real."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path


SITE = Path(__file__).resolve().parents[1] / "scripts/tasks_runtime/site/app.js"


@unittest.skipUnless(shutil.which("node"), "Node.js necessário para validar o site")
class TasksSiteTest(unittest.TestCase):
    def evaluate(self, expression, tasks):
        script = r'''
const fs = require("node:fs"), vm = require("node:vm");
const [site, expression, tasks] = process.argv.slice(1);
const context = vm.createContext({
  window: { addEventListener() {} },
  document: {
    querySelector() { return null; }, addEventListener() {},
    createElement() { return { style: {}, setAttribute(key, value) { this[key] = value; } }; },
  },
});
vm.runInContext(fs.readFileSync(site, "utf8"), context);
vm.runInContext(`app.estado = { colunas: [{id: "andamento", nome: "Em andamento"}] };`, context);
context.tasks = JSON.parse(tasks);
Promise.resolve(vm.runInContext(expression, context)).then((value) => process.stdout.write(JSON.stringify(value)));
'''
        result = subprocess.run(["node", "-e", script, str(SITE), expression, json.dumps(tasks)],
                                check=True, capture_output=True, text=True, encoding="utf-8")
        return json.loads(result.stdout)

    def test_a_coordinator_that_waits_with_someone_working_is_in_both_groups_and_the_rest_in_one(self):
        groups = self.evaluate("""
            const person = (turno, numero) => ({ turno, numero, referencia: "$" + numero, ultimo: "2026-12-27T08:00:00-03:00", abertos: [] });
            const data = { orquestradores: [], outros: [], coordenadores: Array.from({ length: 12 }, (_, n) => ({
              frente: "+F" + n, numero: 50 + n, cor: "azul", fila: [], agente: person(n % 3 === 0, 50 + n),
              desenvolvedores: n === 4 ? [person(true, 97)] : [] })) };
            const waits = [{ frente: "+F0", texto: "Posso?", em: "2026-12-27T09:00:00-03:00" }, { frente: "+F5", texto: "Instalo?", em: "2026-12-27T09:00:00-03:00" }];
            const model = teamModel(data, waits, {});
            ["precisa", "trabalhando", "parado"].map((key) => [key, model[key].length]);
        """, [])
        self.assertEqual(groups, [["precisa", 2], ["trabalhando", 5], ["parado", 6]])

    def test_every_agent_panel_opens_and_a_long_talk_starts_at_the_newest(self):
        shown = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            let drawn = [];
            fill = (node, ...children) => { node.children = children.flat(Infinity).filter(Boolean); drawn = node.children; return node; };
            const words = (node) => Array.isArray(node) ? node.map(words).join("") : node?.children ? words(node.children) + " " : node ?? "";
            const find = (node, test) => Array.isArray(node) ? node.map((n) => find(n, test)).find(Boolean) : node?.children ? (test(node) ? node : find(node.children, test)) : null;
            const panel = {};
            document.getElementById = () => panel;
            beginPanel = () => (app.painelRequest = 1);
            focusPanel = () => {};
            icon = agentIcon = () => null; markdown = (text) => text; loadingState = () => "Lendo";
            const person = { nome: "Orquestrador", referencia: "$1@casa", numero: 1, turno: true, abertos: [], mensagem: { texto: "tudo certo", em: "2026-12-27T10:00:00-03:00" }, campos: [] };
            const job = { id: "c", numero: 7, titulo: "Busca", etapa: "Pronto para dev", fazendo: true };
            const texts = [];
            openTeamPanel({ nome: "Orquestrador", numero: 1, papel: "orquestrador", cor: "" }, person, []);
            texts.push(words(panel.children));
            openTeamPanel({ nome: "Tasks", numero: 58, papel: "coordenador", cor: "" }, { ...person, card: job }, [{ texto: "Posso?", em: person.mensagem.em, chave: "k" }],
              [{ person: { ...person, numero: 97, card: job }, waits: [] }], [job]);
            texts.push(words(panel.children));
            openTeamPanel({ nome: "Sem frente", numero: 45, papel: "desenvolvedor", cor: "" }, person, []);
            texts.push(words(panel.children));
            const sent = (n) => ({ quem: { nome: "Tasks", numero: 58, papel: "coordenador" }, em: `2026-12-27T10:${String(n).padStart(2, "0")}:00-03:00`, texto: `recado ${n}.` });
            chatRequest = () => Promise.resolve({ assuntos: [{ card: null, mensagens: Array.from({ length: 12 }, (_, n) => sent(n)) }] });
            openTalk({ chave: "x", entre: [{ nome: "Tasks" }, { nome: "Agentes" }] });
            Promise.resolve().then(() => {
              const first = words(drawn);
              find(drawn, (node) => node.tag === "button" && node.attrs["data-focus"] === "agt-anteriores").attrs.onclick();
              return [...texts, first, words(drawn)];
            });
        """, [])
        orchestrator, coordinator, other, talk, older = shown
        self.assertIn("tudo certo", orchestrator)
        for expected in ("Espera você", "Posso?", "@7", "Busca", "Na fila", "fazendo", "Desenvolvedores", "$97"):
            self.assertIn(expected, coordinator)
        self.assertIn("tudo certo", other)
        self.assertLess(talk.index("recado 11."), talk.index("recado 2."))
        self.assertNotIn("recado 1.", talk)
        self.assertIn("Ver anteriores (2)", talk)
        self.assertIn("recado 0.", older)

    def test_a_time_with_a_zone_is_shown_in_sao_paulo(self):
        shown = self.evaluate("""[when("2026-12-27T17:51:00.123Z"), when("2026-12-28T01:30:00+00:00"), when("2026-12-27T14:51:00-03:00"), when("2026-12-27T14:51:00")]""", [])
        self.assertEqual([text.split(" ")[1] for text in shown], ["14:51", "22:30", "14:51", "14:51"])
        self.assertEqual(shown[1].split(" ")[0], shown[0].split(" ")[0])

    def test_routines_show_today_the_week_what_is_off_and_what_waits_for_the_person(self):
        text = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            const words = (node) => Array.isArray(node) ? node.map(words).join("") : node?.children ? words(node.children) + " " : node ?? "";
            app.estado = { hoje: "2026-12-24", tarefas: [] };
            const base = { vezes: 0, geraram: 0, historico: [], quem_nome: "Agente sozinho", onde: "", nota: "", proxima: null, atrasada: null, contador: null };
            const vez = { id: "vez-1", data: "2026-12-24 07:00", resultado: "Duas ideias", pendente: "Ler o resto", decisao: "Testar a busca?", tarefas: [{ id: "t", numero: 7, titulo: "Busca" }],
                          confidencial: true, disponivel: false, nesta_maquina: false, maquina: "trabalho", documento: "" };
            const rotinas = [{ ...base, id: "a", nome: "Descobertas", quando: "todo-dia 07:00", situacao: "ativa" },
              { ...base, id: "b", nome: "Revisão", quando: "entregas", situacao: "ativa", contador: { entregas: 38, dias: 10, minimo_entregas: 50, minimo_dias: 3, pronta: false } },
              { ...base, id: "c", nome: "Estudos", quando: "seg 22:30-06:30", situacao: "desligada" }, { ...base, id: "d", nome: "Resumo", quando: "", situacao: "proposta" }];
            const dias = [21, 22, 23, 24, 25, 26, 27].map((dia) => ({ data: `2026-12-${dia}`, itens: dia === 23 ? [{ rotina: "a", estado: "falhou", hora: "07:00", vez }] : dia === 25 ? [{ rotina: "a", estado: "vai", hora: "07:00", vez: null }] : [] }));
            words(weekRoutines({ hoje: "2026-12-24", itens_hoje: [{ rotina: "a", estado: "rodou", hora: "07:00", vez }], dias, rotinas, decisoes: [{ rotina: "a", vez }] }, "2026-12-24"));
        """, [])
        for expected in ("Precisa de você (1)", "Testar a busca?", "Hoje, quinta, 24/12", "Duas ideias", "Ficou pendente: Ler o resto", "@7", "Original confidencial em outra máquina: trabalho",
                         "Falhou", "Vai rodar", "Nada roda", "38 de 50 entregas. Falta: 12 entrega(s)", "Falta ligar (1)", "Segunda, das 22h30 às 6h30", "Só proposta (1)", "horário a definir"):
            self.assertIn(expected, text)

    def test_postponed_routine_decision_stays_on_the_screen_with_its_buttons(self):
        text, labels, said = self.evaluate("""(async () => {
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            const words = (node) => Array.isArray(node) ? node.map(words).join("") : node?.children ? words(node.children) + " " : node ?? "";
            app.estado = { hoje: "2026-12-24", tarefas: [] };
            const row = { id: "a", nome: "Noite", quando: "", situacao: "encerrada", proxima: null };
            const vez = { id: "item-1", data: "2026-12-24", decisao: "<b>Trocar?</b>", tarefas: [], documento: "", item: { recomendacao: "<i>Trocar</i>" } };
            const dias = [21, 27].map((dia) => ({ data: `2026-12-${dia}`, itens: [] }));
            const week = weekRoutines({ hoje: "2026-12-24", itens_hoje: [], dias: Array(7).fill(dias[0]), rotinas: [row], decisoes: [], para_depois: [{ rotina: "a", vez }] }, "2026-12-24");
            const find = (node) => Array.isArray(node) ? node.flatMap(find) : node?.tag === "button" && node.attrs.class === "botao" && node.attrs["aria-label"]?.includes("Trocar?") ? [words(node).trim()] : node?.children ? find(node.children) : [];
            const said = [];
            announce = (text) => said.push(text); render = () => {};
            fetch = async () => ({ ok: true });
            for (const answer of ["aceito", "descartado", "depois", undefined]) await decideRoutine(vez, {}, answer);
            return [words(week), find(week), said];
        })()""", [])
        self.assertIn("Para depois (1)", text)
        self.assertIn("<b>Trocar?</b>", text)  # chega como texto; `h` cria nó de texto, nunca HTML
        self.assertEqual(labels, ["Pode seguir", "Não", "Depois"])
        self.assertEqual(said, ["Marcada: pode seguir", "Marcada: não", "Deixada para depois", "Marcada como decidida"])

    def test_progress_becomes_one_bar_above_twenty_items(self):
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children: children.flat(9).filter(Boolean) });
            [[5, 20], [5, 21], [142, 175]].map(([done, total]) => {
              const [text, bar] = segments(done, total).children;
              return [text.children[0], bar.attrs.class, bar.children.length, bar.children[0].attrs.style || null, bar.attrs["aria-valuenow"], bar.attrs["aria-valuemax"]];
            })
        """, [])
        self.assertEqual(result[0], ["5 / 20", "tracos-progresso", 20, None, "5", "20"])
        self.assertEqual(result[1][:3] + result[1][4:], ["5 de 21", "barra-progresso", 1, "5", "21"])
        self.assertTrue(result[2][3].startswith("width:81.14"))
        self.assertEqual(result[2][:3], ["142 de 175", "barra-progresso", 1])
        css = SITE.with_name("app.css").read_text(encoding="utf-8")
        self.assertIn(".coluna, .card .progresso { min-width: 0; }", css)

    def test_nested_epic_ancestry_and_story_progress(self):
        tasks = [
            dict(id="raiz", nivel="epico", tipo="projeto"),
            dict(id="filho", nivel="epico", tipo="projeto", pai="raiz"),
            dict(id="historia", nivel="historia", tipo="tarefa", pai="filho"),
            dict(id="tarefa", nivel="tarefa", tipo="tarefa", pai="historia", papel="concluido"),
        ]
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            const map = Object.fromEntries(tasks.map(t => [t.id, t]));
            app.estado.tarefas = tasks;
            const ancestry = epicAncestors(map.tarefa, map);
            const storyProgress = epicProgress(map.historia);
            [epicOf(map.tarefa, map), ancestry, storyProgress.attrs.title]
        """, tasks)
        self.assertEqual(result[:2], ["filho", ["filho", "raiz"]])
        self.assertEqual(result[2], "1 de 1 tarefas concluídas")

    def test_week_shows_the_limit_the_old_reading_and_the_deadlines_without_charging(self):
        text = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            const words = (node) => Array.isArray(node) ? node.map(words).join("") : node?.children ? words(node.children) + " " : node ?? "";
            const at = (minutes) => new Date(Date.now() + minutes * 60000).toISOString();
            app.estado = { hoje: "2026-12-24", tarefas: [{ id: "a", numero: 3, titulo: "Entregar", prazo: "2026-12-24", papel: "pronto" },
                { id: "b", numero: 4, titulo: "Entregue", prazo: "2026-12-24", papel: "concluido" }] };
            const uso = [{ conta: "claude", nome: "Claude pessoal", limite: 35.4 }];
            const janela = (lido, renova) => ({ estado: "atual", usado: 28, resta: 72, lido: at(lido), renova: at(renova) });
            const conta = { ...janela(-180, 3000), conta: "claude", nome: "Claude pessoal", desenvolver: 75, maximo: 90, meta: uso[0], curta: janela(-2, 60) };
            const vencida = { ...conta, curta: janela(-180, -1) };
            words(weekLimits({ hoje: "2026-12-24", inicio: "2026-12-24", contas: [conta], concluidos: { dias: 7, do_plano: 2, fora_do_plano: 1 },
                pegar: [{ plano: "+Tasks", card: { id: "c", numero: 9, titulo: "Próximo" }, andamento: [] }],
                dias: [{ data: "2026-12-24", uso, lembretes: [{ texto: "Reunião", hora: "09:30" }] }] }, "2026-12-24"))
              + "|" + words(limitCard(vencida));
        """, [])
        text, expired = text.split("|")
        for expected in ("28%", "até 35%", "leitura antiga, de ", "lido às ", "@9 Próximo", "9h30 ", "Prazo: @3 Entregar", "2 do plano e 1 fora"):
            self.assertIn(expected, text)
        for word in ("@4", "atrasad", "Não feito", "A fechar"):
            self.assertNotIn(word, text)
        self.assertEqual(expired.count("28%"), 1)  # as 5 horas renovaram: o percentual anterior some
        self.assertIn("Sem leitura nova", expired)

    def test_shortcuts_explain_icons_used_by_the_site(self):
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            const groups = shortcutIconLegend();
            const nodes = [groups];
            for (const node of nodes) {
                if (Array.isArray(node)) nodes.push(...node);
                else if (node?.children) nodes.push(...node.children);
            }
            const drawn = nodes.map(node => node?.innerHTML).filter(Boolean);
            const missing = Object.entries(ICONS)
              .filter(([, drawing]) => !drawn.some(svg => svg.includes(drawing)))
              .map(([name]) => name);
            [missing, ["Pessoal", "Tamanho", "Documentos ou anexos", "Links", "Épico", "Código do chamado", "Código do projeto"]
              .every(label => nodes.includes(label))]
        """, [])
        self.assertEqual(result, [[], True])

    def test_board_machine_options_and_saved_filter(self):
        result = self.evaluate("""
            globalThis.localStorage = {getItem: () => "casa"};
            const machines = boardMachines({tarefas: tasks});
            [machines, boardMachineFilter(machines), boardMachineFilter(["trabalho"])]
        """, [{"tipo": "tarefa", "maquina": "trabalho"},
              {"tipo": "tarefa", "maquina": "casa"},
              {"tipo": "tarefa", "maquina": "casa"},
              {"tipo": "pergunta", "maquina": "outra"}])
        self.assertEqual(result, [["casa", "trabalho"], "casa", ""])

    def test_queue_buttons_requests_and_board_filter(self):
        result = self.evaluate("""
            const jobs = [["a", "rodando", "@7"], ["b", "parado"], ["c", "agendado", "card-c"], ["d", "agendado"], ["e", "segurado"], ["f", "falhou"]]
              .map(([id, situacao, card]) => ({id, situacao, card}));
            app.fila = {data: {programa: "ligado", trabalhos: jobs}};
            const request = (situacao, extra) => ({acao: "parar", situacao, ...extra});
            [jobs.map(job => queueActions(job, jobs)),
             ["*", "rodando", "agendado", "falhou", ""].map(value => tasks.filter(t => inQueueFilter(t, value)).map(t => t.id)),
             [queueRequestText(request("enviado"), "ligado"), queueRequestText(request("enviado"), "desligado"),
              queueRequestText(request("recebido"), "ligado"), queueRequestText(request("recusado", {detalhe: "já terminou"}), "ligado")],
             [request("enviado"), request("recebido"), request("cumprido"), request("recusado"), null].map(queueWaiting),
             ["desligado", "sem sinal", "ligado"].map(programa => queueProgramText({programa, modo: "ligada", gravada: null}))]
        """, [dict(id="card-a", numero=7), dict(id="card-c", numero=8), dict(id="fora", numero=9)])
        self.assertEqual(result[0], [["parar"], ["continuar"], ["rodar agora", "segurar"], ["rodar agora", "subir", "segurar"], ["soltar"], []])
        self.assertEqual(result[1], [["card-a", "card-c"], ["card-a"], ["card-c"], [], ["card-a", "card-c", "fora"]])
        self.assertEqual(result[2], ["Parar: enviado, o programa ainda não leu", "Parar: enviado, mas o programa está desligado e só lê quando voltar",
                                     "Parar: recebido, ainda não cumprido", "Parar: recusado: já terminou"])
        self.assertEqual(result[3], [True, True, False, False, False])
        self.assertTrue(result[4][0].startswith("Programa desligado"))
        self.assertTrue(result[4][1].startswith("Sem sinal"))
        self.assertEqual(result[4][2], "Ligada")

    def test_queue_shows_who_works_now_and_how_many_fit(self):
        text = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            const words = (node) => Array.isArray(node) ? node.map(words).join("") : node?.children ? words(node.children) + " " : node ?? "";
            const agent = (extra) => ({etapa: null, minutos: 5, sinal_min: 0, origem: "fila", fila: "antiga", ...extra});
            const agora = (absent) => ({ligado: true, cabem: 4, conta: "a conta", memoria_livre_gb: 4.2, filas: [], uso: {five_hour: {pct: 61}, seven_day: {pct: null}},
              agentes: [agent({titulo: "Da tela", trabalho: "a", na_tela: !absent}), agent({titulo: "De outra fila", trabalho: "a", minutos: 65}),
                        agent({titulo: "Conversa", origem: "claude"})]});
            const draw = (value, absent) => words(drawWorking({trabalhos: absent ? [] : [{id: "a"}], agora: {...agora(absent), ...value}}, absent));
            [draw({}, false), draw({cabem: null}, true), draw({ligado: false}, false), draw({erro: "motivo"}, false)]
        """, [])
        for part in ("Trabalhando agora 3", "Ainda cabem 4 a conta", "4,2 GB", "De outra fila", "há 1 h 05 · fila antiga", "Claude"):
            self.assertIn(part, text[0])
        self.assertNotIn("Da tela", text[0])  # já aparece em Rodando, com os botões
        self.assertNotIn("Limite de 5 horas", text[0])
        for part in ("Não sei", "Da tela", "Limite de 5 horas 61%"):
            self.assertIn(part, text[1])
        self.assertEqual(text[2], "")
        self.assertIn("motivo", text[3])

    def test_queue_button_accepts_a_click_after_a_later_request_for_the_whole_queue(self):
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            pill = () => null;
            const job = {id: "a", situacao: "rodando"}, stop = {acao: "parar", trabalho: "a", situacao: "enviado"};
            const on = situacao => ({acao: "ligar", situacao});
            const disabled = pedidos => {
              const nodes = [queueRow(job, {programa: "ligado", trabalhos: [job], pedidos})];
              for (const node of nodes) if (Array.isArray(node)) nodes.push(...node); else if (node?.children) nodes.push(...node.children);
              return nodes.find(node => node?.tag === "button").attrs["aria-disabled"];
            };
            [[stop], [on("enviado"), stop], [stop, on("enviado")], [stop, on("cumprido")]].map(disabled)
        """, [])
        self.assertEqual(result, ["true", "true", None, "true"])

    def test_only_calls_filters_the_board_by_own_demand(self):
        tasks = [
            dict(id="projeto", tipo="projeto", nivel="epico", projeto="1234"),
            dict(id="chamado", tipo="demanda", demanda="111555", pai="projeto"),
            dict(id="filha", tipo="tarefa", pai="chamado"),
            dict(id="issue", tipo="issue", demanda="111333", projeto="1234"),
        ]
        actual = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, children});
            let drawn, prefs;
            globalThis.matchMedia = () => ({matches: false});
            globalThis.localStorage = {getItem: key => prefs[key]};
            card = task => drawn.push(task.id);
            const state = {
              tarefas: tasks.map((t, ordem) => ({...t, titulo: t.id, ordem, coluna: "andamento", papel: "ativo"})),
              colunas: [{id: "andamento", nome: "Em andamento", papel: "ativo"}],
            };
            ["0", "1", "ocultar"].map(only => {
              drawn = [];
              prefs = {"yabook.quadro.modo": "lista", "yabook.quadro.chamados": only};  // preferência antiga é ignorada
              VIEWS.quadro.render(state);
              return drawn;
            })
        """, tasks)
        self.assertEqual(actual, [["projeto", "chamado", "filha", "issue"], ["chamado", "issue"], ["projeto", "filha"]])

    def test_board_search_and_filters_follow_the_task_hierarchy(self):
        tasks = [
            dict(id="epico", numero=2, nivel="epico"),
            dict(id="historia", numero=3, nivel="historia", pai="epico", issue=["Equipe/Produto#10"]),
            dict(id="filha", numero=4, pai="historia", issue=["outra/produto#10", "equipe/produto#11"]),
            dict(id="neta", numero=5, pai="filha"),
            dict(id="outra", numero=30, issue=["outra/produto#2"]),
        ]
        actual = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            globalThis.matchMedia = () => ({matches: false});
            const prefs = {};
            globalThis.localStorage = {getItem: key => prefs[key]};
            let drawn;
            card = task => drawn.push(task.id);
            const state = {
              tarefas: tasks.map((task, ordem) => ({...task, titulo: task.id, ordem, coluna: "andamento", papel: "ativo"})),
              colunas: [{id: "andamento", nome: "Em andamento", papel: "ativo"}],
            };
            const visible = (search, parent = "", repo = "") => {
              drawn = [];
              app.busca = search;
              prefs["yabook.quadro.pai"] = parent;
              prefs["yabook.quadro.repositorio"] = repo;
              VIEWS.quadro.render(state);
              return drawn;
            };
            [
              visible("@3"),
              visible("Equipe/Produto#10"),
              visible("", "historia"),
              visible("", "epico"),
              visible("", "", "equipe/produto"),
              visible("@3", "epico", "outra/produto"),
              (prefs["yabook.quadro.ocultas"] = '["historia","outra"]', visible("")),
              visible("@3"),
              (prefs["yabook.quadro.ocultas"] = '["outra"]', visible("").sort()),
            ]
        """, tasks)
        self.assertEqual(actual, [
            ["historia", "filha", "neta"],
            ["historia", "filha", "neta"],
            ["historia", "filha", "neta"],
            ["epico", "historia", "filha", "neta"],
            ["historia", "filha", "neta"],
            ["filha", "neta"],
            ["epico"],
            [],
            ["epico", "filha", "historia", "neta"],
        ])

    def test_issue_number_search_matches_the_whole_number(self):
        tasks = [
            dict(id="a", numero=1, titulo="Sem citar", issue=["dono/repo#92"]),
            dict(id="b", numero=92, titulo="Cita #92 no título", pai="a", issue=["dono/repo#920"]),
            dict(id="c", numero=3, titulo="Outro repositório", issue=["dono/repo#7", "outro/projeto#92"]),
            dict(id="d", numero=4, titulo="Gitea", issue=["https://git.exemplo.com/dono/repo/issues/92"]),
            dict(id="e", numero=5, titulo="Sem issue"),
            dict(id="f", numero=6, titulo="Gitea maior", issue=["https://git.exemplo.com/dono/repo/issues/926"]),
        ]
        actual = self.evaluate("""
            const found = {};
            for (const search of ["#92", " #92 ", "#920", "#9", "@92", "@1", "título", "repo#92"]) {
              app.busca = search;
              found[search] = [filtered(tasks), boardSearch(tasks)].map(list => list.map(t => t.id).join(""));
            }
            found
        """, tasks)
        self.assertEqual(actual, {
            "#92": ["acd", "acd"], " #92 ": ["acd", "acd"], "#920": ["b", "b"], "#9": ["", ""],
            "@92": ["b", "b"], "@1": ["a", "ab"], "título": ["b", "b"], "repo#92": ["ab", "ab"],
        })

    def test_board_card_links_issue_and_toggles_code_filters(self):
        actual = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, ...attrs, children,
              setAttribute(key, value) { this[key] = value; }, addEventListener() {}});
            const prefs = {};
            globalThis.localStorage = {getItem: key => prefs[key], setItem: (key, value) => { prefs[key] = value; }};
            render = () => {};
            document.getElementById = () => ({setAttribute() {}});
            globalThis.clearTimeout = () => {};
            app.view = "quadro";
            const task = {id: "t", numero: 7, issue: ["Dono/Repo#12"]};
            const parts = () => {
              const [group, number] = cardKey(task, issueRef(task), null);
              const [repo, link] = group.children;
              return {repo, link, number};
            };
            const stop = {stopPropagation() {}};
            const before = parts();
            const out = {href: before.link.href, tag: before.link.tag, repoPressed: before.repo["aria-pressed"],
              numberPressed: before.number["aria-pressed"]};
            before.repo.onclick(stop);
            out.repoFilter = prefs["yabook.quadro.repositorio"];
            const repoOn = parts().repo;
            out.repoPressedAfter = repoOn["aria-pressed"];
            repoOn.onclick(stop);
            out.repoCleared = prefs["yabook.quadro.repositorio"];
            parts().number.onclick(stop);
            out.search = app.busca;
            const numberOn = parts().number;
            out.numberPressedAfter = numberOn["aria-pressed"];
            numberOn.onclick(stop);
            out.searchCleared = app.busca;
            out
        """, [])
        self.assertEqual(actual, dict(
            href="https://github.com/Dono/Repo/issues/12", tag="a", repoPressed="false", numberPressed="false",
            repoFilter="dono/repo", repoPressedAfter="true", repoCleared="",
            search="@7", numberPressedAfter="true", searchCleared="",
        ))

    def test_waiting_cards_stay_in_a_closed_group_at_the_end_of_the_backlog(self):
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            globalThis.matchMedia = () => ({matches: false});
            globalThis.localStorage = { getItem: () => null };
            render = () => {};
            card = task => "@" + task.id;
            const words = node => Array.isArray(node) ? node.map(words).flat() : node?.children ? words(node.children) : node ? [node] : [];
            const find = (node, name) => Array.isArray(node) ? node.map(n => find(n, name)).find(Boolean)
              : node?.attrs?.class === name ? node : node?.children ? find(node.children, name) : null;
            const colunas = [["backlog", "entrada"], ["pronto", "pronto"], ["andamento", "ativo"]].map(([id, papel]) => ({id, nome: id, papel}));
            const draw = list => VIEWS.quadro.render({colunas, tarefas: list.map(t => ({...t, titulo: t.id,
              papel: colunas.find(c => c.id === t.coluna).papel}))});
            const columns = node => node.children[0].map(c => words(c));
            const closed = draw(tasks);
            find(closed, "grupo-espera-titulo").attrs.onclick();
            const open = draw(tasks);
            [columns(closed), columns(open), columns(draw(tasks.map(t => ({...t, aguardando: null}))))]
        """, [dict(id="ideia", coluna="backlog"), dict(id="b", coluna="backlog", aguardando="QA"),
              dict(id="p", coluna="pronto", aguardando="cliente"), dict(id="livre", coluna="pronto"),
              dict(id="a", coluna="andamento", aguardando="QA")])
        closed, opened, free = result
        self.assertEqual(closed[0], ["backlog", "3", "@ideia", "▸", "Em espera", "2"])
        self.assertEqual(closed[1:], [["pronto", "1", "@livre"], ["andamento", "1", "@a"]])
        self.assertEqual(opened[0], ["backlog", "3", "@ideia", "▾", "Em espera", "2",
                                     "Aguardando: QA", "@b", "Aguardando: cliente", "@p"])
        self.assertEqual([column[1] for column in free], ["2", "2", "1"])

    def test_dropping_a_waiting_card_on_its_own_column_keeps_the_order(self):
        result = self.evaluate("""
            globalThis.localStorage = { getItem: key => key === "yabook.quadro.ordem" ? "manual" : null };
            render = persistDraft = clearDrop = announce = () => {};
            const colunas = [{id: "backlog", papel: "entrada"}, {id: "pronto", papel: "pronto"}];
            app.estado = {colunas, tarefas: tasks};
            const drop = (id, coluna) => {
              app.rascunho = {tarefas: {}};
              const cards = tasks.filter(t => t.coluna === coluna && !inWaitingGroup(t, colunas));
              const nodes = cards.map((t, i) => ({dataset: {id: t.id}, closest: () => null,
                getBoundingClientRect: () => ({top: i * 10, height: 10})}));
              dropCard({preventDefault() {}, clientY: 999, dataTransfer: {getData: () => id},
                currentTarget: {querySelectorAll: () => nodes}}, coluna, cards);
              return app.rascunho.tarefas[id]?.campos || null;
            };
            [drop("espera", "backlog"), drop("ideia", "backlog"), drop("espera", "pronto")]
        """, [dict(id="espera", coluna="backlog", papel="entrada", aguardando="QA", ordem=1),
              dict(id="ideia", coluna="backlog", papel="entrada", ordem=2),
              dict(id="outra", coluna="backlog", papel="entrada", ordem=3)])
        self.assertEqual(result, [None, dict(ordem=4), dict(coluna="pronto")])

    STATUS_BOARD = """
        let order = "recentes", said = [], opened = [];
        globalThis.localStorage = { getItem: key => key === "yabook.quadro.ordem" ? order : null, setItem() {} };
        render = clearDrop = persistDraft = () => {};
        announce = text => said.push(text); openTask = id => opened.push(id);
        const colunas = [["ideias", "entrada"], ["pronto", "pronto"], ["fazendo", "ativo"], ["feito", "concluido"], ["fora", "arquivado"]]
          .map(([id, papel]) => ({ id, papel, nome: id.toUpperCase() }));
        app.estado = { colunas, tarefas: tasks.map(t => ({ ...t, papel: colunas.find(c => c.id === t.coluna).papel })) };
        app.rascunho = { tarefas: {}, colunas: {}, complementos: [] };
        app.view = "quadro"; app.editando = true;
        const draft = () => Object.fromEntries(Object.entries(app.rascunho.tarefas).map(([id, entry]) => [id, entry.campos]));
        const reset = () => { app.rascunho = { tarefas: {}, colunas: {}, complementos: [] }; app.draftVersion = (app.draftVersion || 0) + 1; said = []; opened = []; };
    """
    STATUS_TASKS = [dict(id="a", titulo="A", coluna="ideias", ordem=1), dict(id="b", titulo="B", coluna="ideias", ordem=2),
                    dict(id="x", titulo="X", coluna="fazendo", ordem=4), dict(id="y", titulo="Y", coluna="fazendo", ordem=9),
                    dict(id="e", titulo="E", coluna="ideias", nivel="epico"), dict(id="q", titulo="Q", coluna="ideias", tipo="pergunta")]

    def test_choosing_a_status_moves_the_card_like_dragging_to_the_end(self):
        result = self.evaluate("(async () => {" + self.STATUS_BOARD + """
            const drop = (id, coluna) => {
              const cards = app.estado.tarefas.filter(t => t.coluna === coluna && t.nivel !== "epico" && t.tipo !== "pergunta");
              const nodes = cards.map((t, i) => ({ dataset: { id: t.id }, closest: () => null, getBoundingClientRect: () => ({ top: i * 10, height: 10 }) }));
              dropCard({ preventDefault() {}, clientY: 999, dataTransfer: { getData: () => id }, currentTarget: { querySelectorAll: () => nodes } }, coluna, cards);
            };
            const out = [];
            for (order of ["recentes", "manual"]) for (const [id, coluna] of [["a", "fazendo"], ["e", "fazendo"], ["a", "ideias"], ["e", "ideias"], ["q", "fazendo"], ["a", "fora"], ["e", "fora"]]) {
              reset(); drop(id, coluna); const dragged = [draft(), said, opened];
              reset(); const moved = await moveCard(id, coluna);
              out.push([order, id, coluna, JSON.stringify(dragged) === JSON.stringify([draft(), said, opened]), Boolean(moved), draft(), opened]);
            }
            return out;
        })()""", self.STATUS_TASKS)
        by_key = {tuple(row[:3]): row[3:] for row in result}
        # Reordenar na mesma coluna é só do arraste; escolher a coluna atual nunca altera nada.
        for key, (same, _moved, _draft, _opened) in by_key.items():
            if key[1:] != ("a", "ideias"):
                self.assertTrue(same, key)
        for order in ("recentes", "manual"):
            for task in ("a", "e"):
                self.assertEqual(by_key[order, task, "ideias"][1:], [False, {}, []])
                self.assertEqual(by_key[order, task, "fora"][1:], [False, {}, [task]])
            self.assertEqual(by_key[order, "e", "fazendo"][1:3], [True, dict(e=dict(coluna="fazendo"))])
            self.assertEqual(by_key[order, "q", "fazendo"][1:], [False, {}, []])
        self.assertEqual(by_key["recentes", "a", "fazendo"][2], dict(a=dict(coluna="fazendo")))
        self.assertEqual(by_key["manual", "a", "fazendo"][2], dict(a=dict(coluna="fazendo", ordem=10)))

    def test_right_click_lists_every_column_only_while_editing_the_board(self):
        result = self.evaluate("(async () => {" + self.STATUS_BOARD + """
            const words = node => Array.isArray(node) ? node.map(words).join("") : node?.children ? words(node.children) : node ?? "";
            let menu, focused = [], prevented = 0;
            h = (tag, attrs, ...children) => ({ tag, attrs, children: children.flat(9).filter(Boolean), focus() { document.activeElement = this; focused.push(words(this)); } });
            icon = name => ({ children: [], name });
            openCardMenu = (button, position, className, content) => menu = { position, options: content, on: {}, attrs: {}, hidden: 0,
              setAttribute(key, value) { this.attrs[key] = value; }, hidePopover() { this.hidden += 1; }, addEventListener(name, fn) { this.on[name] = fn; },
              querySelectorAll: () => content, querySelector: () => content.find(item => item.attrs["aria-checked"] === "true") };
            const node = id => ({ dataset: { id }, focus() { focused.push("card"); } });
            document.querySelector = () => node("a");
            card = () => null;
            globalThis.matchMedia = () => ({ matches: false });
            const board = VIEWS.quadro.render(effectiveState()).attrs;
            const send = (type, id, extra) => { menu = null; board[type]({ target: { closest: () => id && node(id) }, clientX: 30, clientY: 40, preventDefault() { prevented += 1; }, ...extra }); return Boolean(menu); };
            const handlers = ["a", "e", "q", null].map(id => send("oncontextmenu", id));
            app.editando = false; handlers.push(send("oncontextmenu", "a")); app.editando = true;
            prevented = 0; send("oncontextmenu", "a");
            const listed = menu.options.map(item => [words(item), item.attrs["aria-checked"]]);
            const at = [menu.position.clientX, menu.position.clientY], untouched = draft();
            const press = key => menu.on.keydown({ key, preventDefault() {} });
            focused = []; ["ArrowUp", "ArrowDown", "ArrowDown", "End", "Home"].forEach(press);
            const walked = focused; focused = [];
            await menu.options[2].attrs.onclick(); await null;
            const keys = [{ key: "F10", shiftKey: true }, { key: "ContextMenu" }, { key: "F10" }].map(extra => send("onkeydown", "a", extra));
            return { handlers, listed, at, untouched, walked, draft: draft(), back: focused.includes("card"), edited: effectiveState().tarefas[0].editado, keys, opened, prevented };
        })()""", self.STATUS_TASKS)
        self.assertEqual(result["handlers"], [True, True, False, False, False])  # tarefa, épico, pergunta, fundo e fora da edição
        self.assertEqual(result["listed"], [["IDEIAS", "true"], ["PRONTO", "false"], ["FAZENDO", "false"], ["FEITO", "false"], ["FORA", "false"]])
        self.assertEqual((result["at"], result["untouched"]), ([30, 40], {}))
        self.assertEqual(result["walked"], ["FORA", "IDEIAS", "PRONTO", "FORA", "IDEIAS"])
        self.assertEqual(result["draft"], dict(a=dict(coluna="fazendo")))
        self.assertTrue(result["back"] and result["edited"])
        self.assertEqual((result["keys"], result["opened"], result["prevented"]), ([True, True, False], [], 3))

    def test_board_waiting_filter_includes_excludes_or_shows_only_waiting(self):
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, children});
            let mode, drawn;
            globalThis.matchMedia = () => ({matches: false});
            globalThis.localStorage = {
              getItem: key => key === "yabook.quadro.aguardando" ? mode : null,
            };
            card = task => drawn.push(task.id);
            const state = {
              tarefas: tasks.map(t => ({...t, titulo: t.id, coluna: "andamento", papel: "ativo"})),
              colunas: [{id: "andamento", nome: "Em andamento", papel: "ativo"}],
            };
            [null, "1", "ocultar"].map(value => {
              drawn = [];
              mode = value;
              VIEWS.quadro.render(state);
              return drawn;
            })
        """, [dict(id="normal"), dict(id="espera", aguardando="QA")])
        self.assertEqual(result, [["espera", "normal"], ["espera"], ["normal"]])

    def test_recorded_time_preserves_fractional_minutes_from_concurrent_windows(self):
        self.assertEqual(self.evaluate("[.125, .375, 1.125, 0, null].map(recordedTime)", []),
                         ["7min 30s", "22min 30s", "1h 07min 30s", "0min", "—"])
        # Resumo arredonda ao minuto com minutos em dois dígitos: "4h 45min", "1h 02min", "45min".
        self.assertEqual(self.evaluate("[4.75, 1.0375, .75, 0].map(summaryTime)", []),
                         ["4h 45min", "1h 02min", "45min", "0min"])

    def test_conversations_wait_until_read_and_come_first(self):
        chats = [dict(agente="claude", conversa=name, estado=state, aguardando=waiting, pessoal=personal, ts=f"2026-12-17T{hour}:00:00-03:00")
                 for name, state, waiting, personal, hour in [
                     ("lida", "terminou", None, False, "10"), ("nova", "terminou", None, False, "11"), ("turno", "trabalhando", None, True, "12"),
                     ("terceiro", "aguardando", "cliente", False, "09"), ("pergunta", "precisa de voce", None, True, "08"),
                     ("limite", "aguardando", "limite de uso", True, "07")]]
        read = '{"claude:lida": Date.parse("2026-12-17T10:30:00-03:00"), "claude:nova": Date.parse("2026-12-17T10:30:00-03:00"), "claude:terceiro": Date.parse("2026-12-17T10:30:00-03:00")}'
        self.assertEqual(self.evaluate(f"orderChats(tasks, {read}).map(c => [c.conversa, chatGroup(c, {read})])", chats),
                         [["nova", "espera"], ["pergunta", "espera"], ["turno", "trabalhando"], ["terceiro", "terceiro"], ["limite", "terceiro"], ["lida", "lida"]])
        self.assertEqual(self.evaluate("['trabalho', 'pessoal', 'tudo'].map(s => chatsIn(tasks, s).length)", chats), [3, 3, 6])

    MENU = """
        const menuSaved = {};
        globalThis.localStorage = { getItem: key => menuSaved[key] ?? null, setItem(key, value) { menuSaved[key] = value; } };
        globalThis.location = { hash: "" };
        h = (tag, attrs, ...children) => ({ tag, attrs, ...attrs, children: children.flat(), hidden: false,
          setAttribute(key, value) { this[key] = value; }, removeAttribute(key) { delete this[key]; },
          append(...nodes) { this.children = this.children.filter(n => !nodes.includes(n)).concat(nodes); },
          querySelector() { return this.children.find(n => n?.class === "contador"); }, scrollIntoView() {}, focus() {} });
        fill = (node, ...children) => { node.children = children.flat(); };
        icon = () => null;
        document.getElementById = () => ({});
        Object.assign(app.estado, { prazos: [1, 2, 3], eventos_pendentes: 4 });
        app.decisoes = { itens: [{ chave: "a", origem: "chat" }, { chave: "b", origem: "card" }, { chave: "c", origem: "fila" }] };
        const menuShown = () => { renderTabs(); return Object.keys(app.menu.buttons).filter(n => !app.menu.buttons[n].hidden); };
    """

    def test_menu_starts_with_the_daily_views_and_sums_hidden_warnings(self):
        result = self.evaluate(self.MENU + """
            const first = [menuShown(), app.menu.sum.textContent, app.menu.toggle["aria-expanded"]];
            location.hash = "#prazos";
            const current = [menuShown(), app.menu.sum.textContent, app.menu.buttons.prazos["aria-current"]];
            app.menu.toggle.onclick();
            [first, current, [menuShown().length, app.menu.sum.hidden]]
        """, [])
        pinned = ["quadro", "semana", "conversas", "ficha", "documentos"]
        self.assertEqual(result, [[[*pinned, "perguntas"], 7, "false"], [[*pinned, "prazos", "perguntas"], 4, "page"], [15, True]])

    def test_menu_arrows_only_visit_visible_views(self):
        self.assertEqual(self.evaluate(self.MENU + """
            menuShown();
            const press = (name, key) => { app.menu.buttons[name].onkeydown({ key, preventDefault() {} }); return location.hash; };
            [press("ficha", "ArrowDown"), press("quadro", "ArrowUp"), press("quadro", "End"), press("ficha", "Home")]
        """, []), ["documentos", "perguntas", "perguntas", "quadro"])

    def test_organizer_hands_focus_to_the_menu_button_before_opening(self):
        self.assertEqual(self.evaluate(self.MENU + """
            menuShown();
            const steps = [], node = id => ({ classList: { toggle() {} }, setAttribute() {}, focus() { steps.push("foco " + id); } });
            document.getElementById = node;
            document.querySelector = node;
            showMenuOrganizer = () => steps.push("painel");
            app.menu.organize.onclick();
            steps
        """, []), ["foco menu-visoes", "painel"])

    def test_pinned_views_are_kept_and_lead_the_shortcuts(self):
        result = self.evaluate(self.MENU + """
            const menuRead = value => { menuSaved["yabook.menu.fixas"] = value; return pinnedViews(); };
            const broken = [menuRead("{"), menuRead('"quadro"')], empty = menuRead("[]"), unknown = menuRead('["perguntas", "sumiu", "perguntas"]');
            const visible = menuShown();
            [broken, empty, unknown, visible, menuOrder().slice(0, 3), app.menu.buttons.perguntas["aria-keyshortcuts"],
             app.menu.sum.textContent, app.menu.pinned.children.map(n => n["data-view"])]
        """, [])
        default = ["quadro", "semana", "conversas", "ficha", "documentos"]
        self.assertEqual(result, [[default, default], [], ["perguntas"], ["quadro", "perguntas"],
                                  ["perguntas", "quadro", "semana"], "Alt+1", 7, ["perguntas"]])

    DOCS = """
        h = (tag, attrs, ...children) => ({ tag, attrs: attrs || {}, children: children.flat(9).filter(item => item !== null && item !== undefined && item !== false) });
        icon = name => null;
        const words = node => Array.isArray(node) ? node.map(words).join("") : node?.children ? words(node.children) : String(node ?? "");
        const all = (node, test) => Array.isArray(node) ? node.flatMap(item => all(item, test)) : node?.children ? [...(test(node) ? [node] : []), ...all(node.children, test)] : [];
        const saved = {};
        globalThis.localStorage = { getItem: key => saved[key] ?? null, setItem(key, value) { saved[key] = value; } };
        globalThis.location = { hash: "#documentos" };
        const DAY = 86400000, now = Date.now(), at = days => Math.floor((now - days * DAY) / 1000);
        const pages = [["README.md", "Mapa", 40, 40], ["loja/README.md", "Loja", 30, 30], ["loja/plano-da-vitrine.md", "Plano da vitrine (20/12/2026)", 20, 1],
          ["loja/estudo-de-cores.md", "Cores", 2, 2], ["loja/registros/visita.md", "Visita", 9, 9]]
          .map(([caminho, titulo, criada, alterada]) => ({ caminho, titulo, criada: at(criada), alterada: at(alterada) }));
        app.docs = { versao: 0, lista: { ligado: true, paginas: pages, pendentes: [], frentes: { loja: { nome: "+Loja", cor: "verde-quadrado", numero: 7 } } } };
        app.estado = { colunas: [{ id: "andamento", nome: "Em andamento", papel: "ativo" }], tarefas: [{ id: "t1", numero: 12, titulo: "Trocar", papel: "ativo", coluna: "andamento" }] };
    """

    def test_docs_home_shows_use_and_open_points_only_when_there_are_any(self):
        result = self.evaluate("(() => {" + self.DOCS + """
            const titles = () => all(docHome(pages), node => node.tag === "h2").map(words);
            const first = titles(), path = "loja/plano-da-vitrine.md";
            app.docs.lista.pendentes = ["Qual cor? Ver @12 e @99", "Dois", "Três", "Quatro", "Cinco"].map((texto, n) => ({ caminho: path, secao: n < 3 ? "2. Em aberto" : "Falta decidir", texto }));
            app.docs.lista.pendentes.push({ caminho: "README.md", secao: "Em aberto", texto: "Um só" });
            for (const path of ["loja/README.md", "loja/README.md", "README.md", "sumiu.md"]) docOpened(path);
            const home = docHome(pages), area = all(home, node => node.attrs.class === "doc-area")[0], points = all(home, node => node.attrs.class === "doc-pendente");
            return { first, second: titles(), area: [words(area), area.attrs["data-cor"]], points: points.map(words),
              links: all(points, node => node.tag === "a").map(node => node.attrs.href), uso: Object.values(docUse().abertas).flat().every(Number.isInteger) };
        })()""", [])
        self.assertEqual(result["first"], ["Áreas"])
        self.assertEqual(result["second"], ["Abro mais", "Abertos há pouco", "Áreas", "Falta decidir"])
        self.assertEqual(result["area"], ["%7Loja4 pág.", "verde"])
        self.assertEqual(result["points"], ["Loja5 pontosPlano da vitrineQual cor? Ver @12Em andamento e @99DoisTrêsver os outros 2", "Mapa geral1 pontoMapaUm só"])
        self.assertEqual(result["links"], ["#documentos/pagina/loja%2Fplano-da-vitrine.md/2-em-aberto", "#documentos/pagina/loja%2Fplano-da-vitrine.md/falta-decidir",
                                           "#documentos/pagina/README.md/em-aberto"])
        self.assertTrue(result["uso"])

    def test_docs_changed_lists_only_what_was_opened_and_changed_after(self):
        result = self.evaluate("(async () => {" + self.DOCS + """
            const list = app.docs.lista, plan = pages[2], href = "#documentos/pagina/loja%2Fplano-da-vitrine.md";
            app.docs = null;
            let clock = now;
            const RealDate = Date, plain = h; h = (...args) => Object.assign(plain(...args), { querySelectorAll: () => [] });
            Date = class extends RealDate { constructor(...args) { super(...(args.length ? args : [clock])); } static now() { return clock; } };
            globalThis.URLSearchParams = class { toString() { return ""; } };
            const field = { value: "" };
            document.getElementById = () => field;
            setTimeout = () => 0; clearTimeout = () => {};
            docBody = () => ({ children: [] });
            let broken = false;
            chatRequest = async path => {
              if (path.includes("pagina")) { if (broken) throw new Error("caiu"); return { ...plan, texto: "" }; }
              return path.includes("busca") ? { palavras: ["x"], titulo: { total: 0, itens: [] }, texto: { total: 0, itens: [] } } : { ...list, paginas: pages.map(page => ({ ...page })) }; };
            const show = async hash => { location.hash = hash; return renderDocs(); };
            const changed = node => { const block = all(node, item => item.tag === "section").find(item => words(item).startsWith("Mudou desde"));
              return block ? all(block, item => item.tag === "strong").map(words) : null; };
            const out = {};
            const first = await show("#documentos");
            out.never = changed(first);
            await show(href);
            out.opened = changed(await show("#documentos"));
            plan.alterada += 60; pages[1].alterada += 60;
            clock += 60000;
            const home = await renderDocs();
            out.later = changed(home);
            clock += 31000;
            broken = true; await show(href).catch(() => {});
            broken = false; out.failed = changed(await show("#documentos"));
            await show(href); out.seen = changed(await show("#documentos"));
            plan.alterada += 60; clock += 31000;
            document.hidden = true; await show(href); await renderDocs();
            const mark = () => docUse().vistas[plan.caminho] === plan.alterada;
            out.hidden = mark();
            app.view = "documentos"; document.querySelectorAll = () => [];
            refreshChangeTimes(); out.stillHidden = mark();
            document.hidden = false; refreshChangeTimes(); out.visible = mark();
            await show("#documentos");
            const before = await renderDocs();
            out.same = await renderDocs() === before;
            clock += DAY; out.day = await renderDocs() !== before;
            app.busca = field.value = "x";
            await renderDocs(); out.search = app.busca;
            await show(href); out.moved = app.busca;
            app.busca = "x"; await renderDocs(); await show("#documentos"); out.home = app.busca;
            Object.assign(app.docs, { rota: null, endereco: null, aberta: null });
            app.busca = "x"; await show("#documentos"); out.brought = app.busca;
            Date = RealDate;
            return out;
        })()""", [])
        self.assertEqual(result, dict(never=None, opened=None, later=["Plano da vitrine"], failed=["Plano da vitrine"], seen=None, hidden=False, stillHidden=False, visible=True, same=True, day=True,
                                      search="x", moved="", home="", brought="x"))

    def test_docs_area_has_a_start_limited_groups_and_a_filter(self):
        result = self.evaluate("(() => {" + self.DOCS + """
            for (let n = 1; n <= 14; n++) pages.push({ caminho: `loja/nota-${n}.md`, titulo: "Nota " + n, alterada: at(20 - n), resumo: n === 3 ? "Fala de Açúcar" : "" });
            pages.push({ caminho: "loja/papel-da-loja.md", titulo: "Papel", alterada: at(5) }, { caminho: "loja/x.md", titulo: "X", alterada: at(5), grupo: "Especial", nome: "Nome escolhido" });
            pages[2].caminho = "loja/plano-da-loja.md";
            app.docs.lista.grupos = { loja: ["Especial"], outra: ["Outros", "Estudos"] };
            const own = docAreaPages(pages, "loja"), lists = filter => docAreaLists(own, "loja", filter);
            const rows = node => all(node, item => item.attrs.class === "doc-linha").map(item => words(all(item, part => part.tag === "strong")));
            const whole = lists(""), last = whole.filter(node => node.tag === "section").at(-1), more = all(last, node => node.tag === "details")[0];
            return { named: rows(whole[1]), heads: all(whole, node => node.tag === "h2").map(words), start: rows(whole[0]), open: rows(last).length - rows(more).length, first: rows(last)[0],
              more: [words(all(more, node => node.tag === "summary")), rows(more)], filter: rows(lists("acucar fala")), none: words(lists("zzz")) };
        })()""", [])
        self.assertEqual(result["heads"], ["Comece por aqui", "Especial1", "Estudos1", "Outros14"])
        self.assertEqual(result["named"], ["Nome escolhido"])
        self.assertEqual(result["start"], ["Início de Loja", "Plano da vitrine", "Papel"])
        self.assertEqual((result["open"], result["first"], result["more"]), (12, "Nota 14", ["Ver as outras 2", ["Nota 2", "Nota 1"]]))
        self.assertEqual((result["filter"], result["none"]), (["Nota 3"], "Nenhuma página com essas palavras nesta área."))

    def test_docs_text_opens_inner_links_and_cards_and_never_runs_html(self):
        result = self.evaluate("(() => {" + self.DOCS + """
            const paths = new Set(pages.map(page => page.caminho));
            const read = text => withDocText({ cards: docMentions, link: (content, href) => docInnerLink(content, href, "loja/plano-da-vitrine.md", paths) }, () => markdown(docSource(text)));
            const where = text => { const node = read(text)[0].children[0]; return node.attrs.href || node.attrs.title; };
            const links = ["[a](estudo-de-cores.md#Tons-frios)", "[a](../README.md)", "[a](../loja)", "[a](#ordem)", "[a](../../fora.md)", "[a](/etc/passwd.md)",
              "[a](javascript:alert)", "[a](sumiu.md)", "[a](planta.png)", "[a](https://exemplo.com)", "[a](%E0%A4%A)", "[a](C:/x/YABook-docs-teste/loja/README.md)"].map(where);
            const page = read("# Título\\n\\n<!-- nota -->**Card @12** e `@12`, a@12, @34\\n\\n<script>alert(1)</script>\\n\\n<img src=x onerror=alert(1)>\\n\\n```\\n<!-- fica -->\\n```\\n\\n[ver @12](README.md)");
            const outside = markdown("@12 [a](README.md)");
            return { links, text: words(page), tags: [...new Set(all(page, () => true).map(node => node.tag))].sort(),
              cards: all(page, node => node.attrs.class === "doc-card").length, outside: [words(outside), all(outside, node => node.tag !== "p").length] };
        })()""", [])
        self.assertEqual(result["links"], ["#documentos/pagina/loja%2Festudo-de-cores.md/tons-frios", "#documentos/pagina/README.md", "#documentos/pagina/loja%2FREADME.md",
                                           "#documentos/pagina/loja%2Fplano-da-vitrine.md/ordem", "Fica fora do Docs", "Fica fora do Docs", "Fica fora do Docs",
                                           "Página não encontrada", "Este tipo de arquivo não abre nesta tela", "https://exemplo.com", "Endereço inválido", "#documentos/pagina/loja%2FREADME.md"])
        self.assertEqual(result["text"], "Card @12Em andamento e @12, a@12, @34<script>alert(1)</script><img src=x onerror=alert(1)><!-- fica -->ver @12")
        self.assertEqual((result["tags"], result["cards"]), (["a", "button", "code", "p", "pre", "span", "strong"], 1))
        self.assertEqual(result["outside"], ["@12 [a](README.md)", 0])  # fora do Docs nada muda

    def test_docs_groups_pages_and_route_survives_a_bad_address(self):
        result = self.evaluate("(() => {" + self.DOCS + """
            const groups = docGroups(docAreaPages(pages, "loja").filter(page => !docRecord(page.caminho))).map(([name, list]) => [name, list.map(docTitle)]);
            const route = hash => { location.hash = hash; return docRoute(); };
            return [groups, route("#documentos/pagina/loja%2FREADME.md"), route("#documentos/pagina/%"), route("#documentos/outra/x")];
        })()""", [])
        self.assertEqual(result[0], [["Planos", ["Plano da vitrine (20/12/2026)"]], ["Estudos", ["Cores"]], ["Outros", ["Início de Loja"]]])
        self.assertEqual(result[1:], [dict(type="pagina", target="loja/README.md"), {}, {}])

    def test_navigation_keeps_every_view_legacy_routes_and_shortcuts(self):
        self.assertEqual(self.evaluate("[ORDER, Object.keys(VIEWS).filter(name => !ORDER.includes(name))]", []),
                         [["quadro", "semana", "conversas", "ficha", "documentos", "agentes", "anotacoes", "prazos", "perguntas", "historico", "metricas", "testes", "materiais", "fila", "equipe", "mapa"], []])
        self.assertEqual(self.evaluate("ORDER.map((_, i) => viewShortcut(i))", []), ["Alt+%d" % (n % 10) for n in range(1, 11)] + [None] * 6)
        self.assertEqual(self.evaluate("[menuOrder().includes('equipe'), (app.estado.tela_equipe = true, menuOrder().includes('equipe'))]", []), [False, True])
        for route, title in [("documentos", "Documentos"), ("documentos/pagina/tasks%2Fplano.md/em-aberto", "Documentos"), ("ficha", "Ficha de horas"), ("historico", "Registro de alterações"), ("metricas", "Análises"), ("testes", "Testes"),
                             ("prazos", "Calendário"), ("hoje", "Quadro de tarefas"), ("epicos", "Quadro de tarefas"), ("rota-antiga-invalida", "Quadro de tarefas")]:
            with self.subTest(route=route):
                expression = 'globalThis.location = {hash: ' + json.dumps("#" + route) + '}; VIEWS[currentView()].titulo'
                self.assertEqual(self.evaluate(expression, []), title)

    def task(self, identifier, prazo=None, pai=None, **fields):
        return dict(id=identifier, titulo=identifier, tipo="issue", papel="ativo", coluna="andamento",
                    prazo=prazo, pai=pai, **fields)

    def deadlines(self, *tasks):
        return self.evaluate("deadlineTasks(tasks).map(t => t.id)", tasks)

    def test_dependency_label_and_relationships_follow_board_state(self):
        tasks = [self.task("entrada", numero=155), self.task("espera", dependencias=["entrada"])]
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            const texts = () => JSON.stringify(cardMeta(tasks[1], null, {}, null, tasks));
            const before = texts().includes("Depende de @155");
            const rows = JSON.stringify(dependencyRows(tasks[0], tasks, (task) => task.id));
            tasks[0].papel = "concluido";
            const after = texts();
            tasks[0].papel = "arquivado";
            const archived = JSON.stringify(dependencyRows(tasks[1], tasks, (task) => task.id));
            [before, rows.includes("Bloqueia") && rows.includes("espera"), after, archived.includes("indisponível")]
        """, tasks)
        self.assertEqual(result, [True, True, "null", True])

    def test_card_demand_prefers_own_then_nearest_parent(self):
        tasks = [
            self.task("avo", demanda="100100"),
            self.task("pai", pai="avo", demanda="100200"),
            self.task("filho", pai="pai", demanda="100300"),
            self.task("herdada", pai="pai"),
            self.task("apenas-projeto", projeto="2468"),
            self.task("ciclo", pai="ciclo"),
        ]
        self.assertEqual(self.evaluate("tasks.map(task => cardCode(task, tasks, \"demanda\"))", tasks),
                         ["100100", "100200", "100300", "100200", None, None])

    def test_question_status_names_the_recipient_until_answered(self):
        self.assertEqual(self.evaluate("tasks.map(questionStatus)", [
            {}, {"destinatario": "Infra"}, {"destinatario": "Infra", "resposta": "Confirmada"},
        ]), ["Aguardando Você", "Aguardando Infra", "Respondida"])

    def test_archive_action_requires_reason_and_keeps_it_only_in_draft(self):
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            render = closePanel = announce = persistDraft = () => {};
            app.estado.colunas = [{id: "andamento", papel: "ativo"}, {id: "arquivado", papel: "arquivado"}];
            app.estado.tarefas = tasks;
            app.rascunho = emptyDraft();
            app.editando = true;
            const details = archiveAction(tasks[0]);
            const form = details.children[1];
            const [reasonLabel, confirm] = form.children;
            const input = reasonLabel.children[1];
            const disabled = confirm.attrs.disabled;
            input.value = "   ";
            input.attrs.oninput({target: input});
            form.attrs.onsubmit({preventDefault() {}});
            const empty = confirm.disabled && draftCount() === 0;
            input.value = "Escopo retirado";
            input.attrs.oninput({target: input});
            form.attrs.onsubmit({preventDefault() {}});
            const staged = app.rascunho.tarefas[0];
            const moved = effectiveState().tarefas[0].papel;
            app.rascunho = emptyDraft();
            [disabled, empty, staged.arquivar, moved, effectiveState().tarefas[0].papel, archiveAction(tasks[1])]
        """, [dict(id=0, titulo="Ativa", coluna="andamento", papel="ativo"),
              dict(id=1, titulo="Arquivada", coluna="arquivado", papel="arquivado")])
        self.assertEqual(result, [True, True, "Escopo retirado", "arquivado", "ativo", None])

    def test_project_badge_displays_only_codes_not_already_visible(self):
        tasks = [
            self.task("epico", projeto="2468", codigo="2468", issue=["org/Sales-Mobile#255"]),
            self.task("sem-issue", projeto="2468", codigo="2468"),
            self.task("sem-codigo", issue=["org/Sales-Mobile#256"]),
            self.task("pai", pai="epico", demanda="100100", codigo="100100"),
            self.task("herdada", pai="pai", codigo="100100", issue=["org/Sales-Mobile#257"]),
            self.task("repetido", pai="epico", codigo="2468", issue=["org/Sales-Mobile#258"]),
        ]
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            tasks.map(task => {
              const parent = tasks.find(t => t.id === task.pai);
              const badges = cardMeta(task, parent, {}, cardCode(task, tasks, "demanda"), tasks)?.children.flat(Infinity)
                .filter(item => item.attrs.class === "card-selos").flatMap(item => item.children.flat(Infinity)) || [];
              return badges.filter(n => n.attrs.class === "card-projeto").map(n => [n.tag, n.attrs.title]);
            })
        """, tasks)
        self.assertEqual(result, [[["span", "Projeto 2468"]], [], [], [],
                                  [["button", "Projeto 2468 · Abrir epico"]], []])

    def test_the_reading_note_of_decisions_keeps_its_style(self):
        """A tela usa a classe, e a limpeza do CSS de outra tela já a levou junto."""
        self.assertIn('"decisoes-lido"', SITE.with_name("app.js").read_text(encoding="utf-8"))
        self.assertIn("\n.decisoes-lido {", SITE.with_name("app.css").read_text(encoding="utf-8").replace("\r\n", "\n"))

    def test_screens_being_reread_are_asked_again_with_a_growing_wait(self):
        waits = self.evaluate("""
            const asked = [];
            setTimeout = (run, wait) => { asked.push(wait); return 0; }; clearTimeout = () => {};
            for (let i = 0; i < 6; i++) retryLater("testes", true, () => {});
            retryLater("testes", false, () => {}); retryLater("testes", true, () => {});
            asked
        """, [])
        self.assertEqual(waits, [2000, 4000, 8000, 16000, 30000, 30000, 2000])

    CARD = """
        h = (tag, attrs, ...children) => ({ tag, attrs, children, prepend() {} });
        icon = () => null; stateIcon = () => null; completedTitleIcon = () => null; agentIcon = () => null; planIcon = () => null;
        sizeSteps = () => null; boardCodeAction = (task, cls) => h("button", { class: cls });
        const all = (node, out = []) => { [node].flat(9).forEach((n) => { if (n && typeof n === "object") { out.push(n.attrs?.class || ""); all(n.children, out); } }); return out; };
        app.view = "quadro";
    """

    def test_board_card_shows_only_the_approved_fields(self):
        tasks = [self.task("a", numero=7, size=2, prioridade=1, prazo="2026-12-30", dependencias=["b"], pessoal=True,
                           documentos_total=2, rodada=3, aguardando="cliente", tipo_trabalho="bug"),
                 self.task("b", numero=8)]
        found = self.evaluate(self.CARD + """
            app.estado = { hoje: "2026-12-27", colunas: [], tarefas: tasks };
            all(card(tasks[0], { enxuto: true }))
        """, tasks)
        classes = " ".join(found)
        for kept in ("card-enxuto", "card-titulo", "card-numero", "card-prazo", "card-prioridade", "size"):
            self.assertIn(kept, classes)
        for gone in ("card-topo", "card-dependencia", "card-sinais", "card-documentos", "card-rodada", "card-espera", "card-idade", "card-pai "):
            self.assertNotIn(gone, classes)

    def test_board_card_owner_line_exists_only_for_a_known_front(self):
        tasks = [self.task("a", numero=1, dono="f1"), self.task("b", numero=2, dono="sumida"), self.task("c", numero=3)]
        found = self.evaluate(self.CARD + """
            app.estado = { hoje: "2026-12-27", colunas: [], tarefas: tasks,
              frentes: [{ id: "f1", nome: "Tasks", cor: "azul", papel: "coordenador", cards: [{ id: "a" }] },
                        { id: "f1:p2", nome: "Tasks", cor: "azul", papel: "coordenador", rotulo: "Tasks-2", titulo: "Gasto", cards: [{ id: "a" }] }] };
            tasks.map((task) => all(card(task, { enxuto: true })).filter((c) => /card-topo|card-frente|card-plano-nome/.test(c)))
        """, tasks)
        self.assertEqual(found, [["card-rodape card-topo", "card-frente", "card-plano-nome"], [], []])

    def test_board_card_due_date_only_when_it_weighs(self):
        days = ["2027-01-05", "2027-01-03", "2026-12-28", "2026-12-27", "2026-12-26"]
        tasks = [self.task(str(n), prazo=day) for n, day in enumerate(days)]
        tasks.append(dict(self.task("fim", prazo="2026-12-01"), papel="concluido"))
        tasks.append(dict(self.task("herdada", prazo="2026-12-01"), prioridade_regra={"valor": 2}))
        found = self.evaluate(self.CARD + """
            app.estado = { hoje: "2026-12-27", colunas: [], tarefas: tasks };
            const due = (node) => [node].flat(9).flatMap((n) => !n || typeof n !== "object" ? []
              : (n.attrs?.class || "").startsWith("card-prazo") ? [[n.attrs.class, n.children.flat().filter(Boolean).join("")]] : due(n.children));
            [tasks.map((task) => due(card(task, { enxuto: true }))[0] || null),
             all(card(tasks[6], { enxuto: true })).filter((c) => c.startsWith("card-pe"))]
        """, tasks)
        self.assertEqual(found[0][:6], [None, ["card-prazo", "vence 03/01"], ["card-prazo proxima", "vence 28/12"],
                                        ["card-prazo proxima", "vence hoje"], ["card-prazo vencida", "venceu 26/12"], None])
        self.assertEqual(found[1], ["card-pe alta-herdada"])

    def test_board_card_keeps_the_progress_only_on_epics_with_stories(self):
        tasks = [self.task("e", nivel="epico"), self.task("vazio", nivel="epico"), self.task("h", nivel="historia", pai="e"),
                 dict(self.task("t", nivel="tarefa", pai="h"), papel="concluido")]
        found = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs, children });
            icon = () => null; stateIcon = () => null; completedTitleIcon = () => null; boardCodeAction = (task, cls) => h("button", { class: cls });
            const bars = (node) => [node].flat(9).flatMap((n) => !n || typeof n !== "object" ? [] : n.attrs?.class === "progresso" ? [n.attrs.title] : bars(n.children));
            app.view = "quadro";
            app.estado = { hoje: "2026-12-28", colunas: [], tarefas: tasks, epicos: [{ id: "e", historias: 3, concluidas: 1 }, { id: "vazio", historias: 0, concluidas: 0 }] };
            tasks.map((task) => bars(card(task, { enxuto: true })))
        """, tasks)
        self.assertEqual(found, [["1 de 3 histórias concluídas"], [], [], []])

    def test_agents_screen_says_how_old_the_usage_and_the_failed_read_are(self):
        found = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, children: children.flat(Infinity).filter(Boolean) });
            const words = (node) => typeof node === "string" ? node : Array.isArray(node) ? node.map(words).join(" ") : node?.children ? words(node.children) : "";
            const old = new Date(Date.now() - 3 * 3600000).toISOString(), noon = "2026-12-27T12:00:00-03:00";
            const accounts = { contas: [{ nome: "Um", estado: "estimado", usado: 40, renova: "2026-12-29T12:00:00-03:00", renova_aproximada: true,
              leitura: { lido: old }, sem_calibragem: true }, { nome: "Dois", estado: "sem_dados" }] };
            ({ usage: words(teamUsage(accounts)), notes: teamAccounts(accounts)[0].limites[1].nota, ok: teamNote({ falhas: { dados: false } }),
               bad: words(teamNote({ falhas: { esperas: true, uso: true, conversas: true }, lidos: { dados: "2026-12-27T10:00:00-03:00", esperas: noon } })), noon: when(noon) })
        """, [])
        self.assertIn("lido  há 3 h", found["usage"])
        self.assertEqual(found["usage"].count("sem leitura"), 3)
        for part in ("estimado", "(aproximado)", "sem calibração"):
            self.assertIn(part, found["notes"])
        self.assertIsNone(found["ok"])
        self.assertEqual(found["bad"], "Não foi possível ler as perguntas, o uso e as conversas. Na tela, o que foi lido " + found["noon"])

    def test_the_account_connected_here_comes_first_in_the_usage(self):
        found = self.evaluate("""
            const contas = ["a", "b", "c"].map((conta) => ({ conta, nome: conta, estado: "sem_dados" }));
            ["b", null].map((conectada) => teamAccounts({ contas, conectada }).map((account) => account.nome).join(""));
        """, [])
        self.assertEqual(found, ["bac", "abc"])

    def test_a_usage_reading_is_old_after_two_hours_or_once_its_window_renewed(self):
        found = self.evaluate("""
            h = (tag, attrs, ...children) => children.flat(Infinity).join("");
            const at = (minutes) => new Date(Date.now() + minutes * 60000).toISOString();
            const age = (leitura, renova, curta) => [].concat(teamAccounts({ contas: [{ nome: "Um", estado: "real", usado: 4, renova, leitura, curta }] })[0].antiga ?? "nova").join("");
            [age({ lido: at(-38), antiga: true }, at(600)), age({ lido: at(-121) }, at(600)), age({ lido: at(-38) }, at(-5)), age(undefined, at(600)),
             age({ lido: at(-38) }, at(600), { lido: at(-38), renova: at(60) }), age({ lido: at(-38) }, at(600), { lido: at(-40), renova: at(-1) })];
        """, [])
        self.assertEqual(found, ["nova", "lido há 2 h", "lido há 38 min", "sem leitura nova", "nova", "lido há 40 min"])

    def test_agents_screen_rereads_and_rearms_when_the_tab_comes_back(self):
        found = self.evaluate("""
            const done = [];
            currentView = () => "agentes"; render = () => done.push("desenha");
            document.documentElement = { classList: { toggle: (name, on) => done.push(name + on) } };
            app.equipe = { em: Date.now() };
            document.hidden = true; teamAgain(); teamBack();
            const hidden = done.length;
            document.hidden = false; teamBack();
            ({ hidden, done, em: app.equipe.em })
        """, [])
        self.assertEqual(found, {"hidden": 1, "done": ["dormindotrue", "dormindofalse", "desenha"], "em": 0})

    def test_map_orders_fronts_by_what_waits_then_what_runs(self):
        found = self.evaluate("""
            const task = (id, papel, atualizada) => ({ id, papel, atualizada, numero: 1, titulo: id });
            const estado = { tarefas: [task("a", "ativo"), task("b", "todo"), task("c", "todo"), task("d", "todo"), task("e", "todo"),
                task("f", "concluido", "2026-01-01"), task("g", "concluido", "2026-02-01")],
              mapa: [{ nome: "+Parada", id: "p" }, { nome: "+Roda", id: "r" }, { nome: "+Um", id: "um" }],
              frentes: [{ nome: "+Um", id: "um", cards: ["f", "a", "b", "c", "d", "e", "g"].map((id) => ({ id })) }] };
            const crew = [{ frente: "+Roda", agente: { turno: true, card: { numero: 7, titulo: "Guia" } }, desenvolvedores: [], fila: [] },
              { frente: "+Parada", agente: { card: { numero: 8, titulo: "Velho" } }, desenvolvedores: [], fila: [] }];
            const map = mapFronts(estado, [{ frente: "+Um", parou: true, pergunta: "Parei?", chave: "w" },
              { frente: "+Um", pergunta: "Sigo?", chave: "y" }, { frente: "+Um", texto: "Posso rodar", permissao: true, chave: "x" },
              { frente: "+Um", texto: "Segue parado.", chave: "z" }], crew);
            const ids = (list) => list.map((item) => item.id);
            ({ names: map.map((entry) => entry.front.nome), ranks: map.map((entry) => entry.rank), work: map.map((entry) => entry.work),
               waits: map[0].waits.map((item) => item.chave), doing: ids(map[0].doing), next: ids(map[0].next), done: ids(map[0].done) })
        """, [])
        self.assertEqual(found, {"names": ["+Um", "+Roda", "+Parada"], "ranks": [0, 1, 3], "work": ["", "@7 Guia", ""],
                                 "waits": ["y", "x"], "doing": ["a"], "next": ["b", "c", "d"], "done": ["g", "f"]})

    def test_map_waits_for_the_reading_before_calling_a_front_stopped_and_skips_paused_and_hidden_cards(self):
        found = self.evaluate("""
            const task = (id) => ({ id, papel: "todo", numero: 1, titulo: id });
            const estado = { tarefas: ["a", "b", "c"].map(task), mapa: [{ nome: "+Um", id: "um" }, { nome: "+Dois", id: "dois", pausada: true }],
              mapa_ocultos: ["b"], frentes: [{ nome: "+Um", id: "um", cards: [{ id: "a" }, { id: "b" }] }, { nome: "+Dois", id: "dois", cards: [{ id: "c" }] }] };
            const look = (found) => mapFronts(estado, found).map((entry) => [entry.front.id, entry.rank, entry.next.map((item) => item.id)]);
            estado.frentes[0].situacao = "";
            const unread = look(undefined), read = look([]);
            estado.frentes = estado.frentes.map((front) => ({ ...front, situacao: "pausado" }));
            ({ unread, read, paused: mapFronts({ ...estado }, []).map((entry) => entry.next.length) })
        """, [])
        self.assertEqual(found, {"unread": [["um", 2, ["a"]], ["dois", 2, []]], "read": [["um", 2, ["a"]], ["dois", 3, []]], "paused": [0, 0]})

    def test_map_says_when_what_waits_was_not_read(self):
        found = self.evaluate("""
            h = (tag, attrs, ...children) => ({ role: attrs.role, text: children.join("") });
            [mapNote({}), mapNote({ falhou: true }), mapNote({ falhou: true, waits: [], lido: "2026-12-27T10:00:00-03:00" }), mapNote({ waits: [] })]
        """, [])
        self.assertEqual(found[0], {"role": "status", "text": "Lendo o que espera por você…"})
        self.assertEqual(found[1], {"role": "alert", "text": "Não deu para ler o que espera por você"})
        self.assertIn("Na tela, o que foi lido", found[2]["text"])
        self.assertIsNone(found[3])

    def test_map_rereads_when_the_tab_comes_back(self):
        found = self.evaluate("""
            const done = [];
            currentView = () => "mapa"; render = () => done.push("desenha"); document.documentElement = { classList: { toggle() {} } };
            app.mapaEquipe = { em: Date.now() };
            document.hidden = true; teamBack();
            const hidden = done.length;
            document.hidden = false; teamBack();
            ({ hidden, done, em: app.mapaEquipe.em })
        """, [])
        self.assertEqual(found, {"hidden": 0, "done": ["desenha"], "em": 0})

    def test_map_keeps_done_open_by_front_and_stays_after_the_existing_shortcuts(self):
        found = self.evaluate("""
            const node = (text) => ({ getAttribute: () => "mapa-um", querySelector: () => ({ textContent: "Pronto" }), closest: () => ({ textContent: text }) });
            ({ same: detailKey(node("antes")) === detailKey(node("depois")), last: ORDER.at(-1), agents: viewShortcut(ORDER.indexOf("agentes")) })
        """, [])
        self.assertEqual(found, {"same": True, "last": "mapa", "agents": "Alt+6"})

    def test_sheet_code_opens_owner_instead_of_child_with_inherited_code(self):
        tasks = [dict(id="epico", tipo="projeto", projeto="1001"),
                 dict(id="historia", tipo="issue", pai="epico", projeto="1001", demanda="2001"),
                 dict(id="filho", tipo="tarefa", pai="historia", projeto="1001", demanda="2001")]
        for kind, code, owner in [("demanda", "2001", "historia"), ("projeto", "1001", "epico")]:
            with self.subTest(kind=kind):
                row = dict(tipo=kind, codigo=code, tarefas=["filho"])
                self.assertEqual(self.evaluate(f"sheetTask({json.dumps(row)}, tasks)?.id", tasks), owner)

    def test_sheet_project_groups_several_children_under_one_card(self):
        tasks = [dict(id="epico", tipo="projeto", projeto="1001"),
                 dict(id="a", tipo="issue", pai="epico", projeto="1001"),
                 dict(id="b", tipo="issue", pai="epico", projeto="1001")]
        self.assertEqual(self.evaluate('sheetTask({tipo:"projeto", codigo:"1001", tarefas:["a","b"]}, tasks)?.id', tasks), "epico")

    def test_sheet_matches_type_and_code_without_guessing_ambiguous_cards(self):
        tasks = [dict(id="projeto", tipo="projeto", projeto="1001"),
                 dict(id="demanda", tipo="demanda", demanda="1001")]
        self.assertEqual(self.evaluate('sheetTask({tipo:"demanda", codigo:"1001"}, tasks)?.id', tasks), "demanda")
        tasks.append(dict(id="outra", tipo="demanda", demanda="1001"))
        self.assertIsNone(self.evaluate('sheetTask({tipo:"demanda", codigo:"1001"}, tasks)', tasks))
        self.assertEqual(self.evaluate('sheetTask({tipo:"demanda", codigo:"1001", tarefas:["demanda"]}, tasks)?.id', tasks), "demanda")

    def test_sheet_without_code_or_available_card_stays_text(self):
        for row in [dict(tipo="trabalho", codigo=""), dict(tipo="demanda", codigo="9999", tarefas=["apagada"])]:
            with self.subTest(row=row):
                self.assertIsNone(self.evaluate(f"sheetTask({json.dumps(row)}, tasks)", []))

    def test_sheet_specification_opens_its_card_with_own_or_inherited_code(self):
        for field in ["demanda", "projeto", "codigo"]:
            with self.subTest(field=field):
                tasks = [dict(id="spec", tipo="especificacao", **{field: "3001"}),
                         dict(id="outro", tipo="demanda", demanda="3001")]
                self.assertEqual(self.evaluate('sheetTask({tipo:"especificacao",codigo:"3001",tarefas:["spec"]}, tasks)?.id', tasks), "spec")

    def test_sheet_only_copies_nonempty_observations(self):
        script = r'''
const fs = require("node:fs"), vm = require("node:vm");
class Element {
  constructor(tag, text = "") { this.tag = tag; this.text = text; this.childNodes = []; this.events = {}; this.style = {}; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  append(n) { this.childNodes.push(n); }
  replaceChildren(...n) { this.childNodes = n.flat(); }
  get textContent() { return this.text + this.childNodes.map(n => n.textContent).join(""); }
}
const sheet = {data:"2026-11-11", total:8, horas_dia:8, extras:[], janelas:[], confirmada:{linhas:[]},
  linhas:[{tipo:"demanda", rotulo:"Demanda", codigo:"1001", total:8, estimado:.25, capturado:.25, informado:0, registrado:.25, observacao:""}]};
let copied = "";
const ctx = vm.createContext({Node:Element, window:{addEventListener(){}},
  document:{querySelector(){return null;}, addEventListener(){}, createElement(t){return new Element(t);},
    createTextNode(t){return new Element("text", t);}},
  fetch:async()=>({ok:true,json:async()=>sheet}), navigator:{clipboard:{writeText:async t=>{copied=t;}}},
  setTimeout(){}, console});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
vm.runInContext('app.estado={hoje:"2026-11-11"}; app.rascunho=emptyDraft(); app.editando=false;',ctx);
(async()=>{
  const view = vm.runInContext("VIEWS.ficha",ctx);
  const flatten = n => [n, ...n.childNodes.flatMap(flatten)];
  const full = flatten(await view.render({hoje:sheet.data}));
  const absent = full.filter(n=>n.tag==="button" && n.textContent.includes("Copiar"));
  sheet.linhas[0].observacao="   ";
  const whitespace = flatten(await view.render({hoje:sheet.data})).filter(n=>n.tag==="button" && n.textContent.includes("Copiar"));
  sheet.linhas[0].observacao="Desenvolvimento: ajustar relatório.";
  const observed = flatten(await view.render({hoje:sheet.data}));
  const button = observed.find(n=>n.tag==="button" && n.textContent==="Copiar observação");
  await button.events.click({currentTarget:button});
  sheet.janelas=[{janela:"08:00",tarefa:"demanda-1001",titulo:"Demanda",ignorar:false}];
  vm.runInContext('app.editando=true; render=()=>{};',ctx);
  const editing = flatten(await view.render({hoje:sheet.data}));
  const toggle = editing.find(n=>n.tag==="button" && n.textContent.includes("Desconsiderar"));
  toggle.events.click({currentTarget:toggle});
  const draft = vm.runInContext("app.rascunho.correcoes",ctx);
  sheet.linhas=[]; sheet.total=0;
  const empty = flatten(await view.render({hoje:sheet.data}));
  process.stdout.write(JSON.stringify({copied, absent:absent.length, whitespace:whitespace.length, fullCopy:full.some(n=>n.tag==="button" && /Copiar ficha|Copiar rateio/.test(n.textContent)), draft, confirmationShown:full.some(n=>n.textContent.includes("Confirmada:")), emptyCopy:empty.some(n=>n.tag==="button" && n.textContent.includes("Copiar ficha")),
    emptyText:empty.some(n=>n.textContent.includes("Nenhuma hora que conta"))}));
})().catch(e=>{console.error(e);process.exit(1)});
'''
        result = subprocess.run(["node", "-e", script, str(SITE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["copied"], "Desenvolvimento: ajustar relatório.")
        self.assertEqual(actual["absent"], 0)
        self.assertEqual(actual["whitespace"], 0)
        self.assertFalse(actual["fullCopy"])
        self.assertFalse(actual["confirmationShown"])
        self.assertEqual(actual["draft"], [dict(data="2026-11-11", janela="08:00", tarefa="demanda-1001", ignorar=True)])
        self.assertFalse(actual["emptyCopy"])
        self.assertTrue(actual["emptyText"])

    def test_card_shows_demand_among_badges_like_parent(self):
        script = r'''
const fs = require("node:fs"), vm = require("node:vm");
class Element {
  constructor(tag, text = "") { this.tag = tag; this.text = text; this.childNodes = []; this.events = {}; this.style = {}; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  append(n) { this.childNodes.push(n); }
  get textContent() { return this.text + this.childNodes.map(n => n.textContent).join(""); }
}
const ctx = vm.createContext({Node:Element, window:{addEventListener(){}},
  document:{querySelector(){return null;}, querySelectorAll(){return [];}, addEventListener(){},
    createElement(t){return new Element(t);}, createTextNode(t){return new Element("text", t);}}});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
const tasks = JSON.parse(process.argv[2]);
ctx.tasks = tasks;
vm.runInContext('app.estado={hoje:"2026-11-19", colunas:[{id:"andamento", nome:"Em andamento"}], tarefas:tasks}; app.rascunho=emptyDraft(); app.editando=false;',ctx);
const find = (node, cls, out = []) => { if ((node.className || "").split(" ").includes(cls)) out.push(node); (node.childNodes || []).forEach(n => find(n, cls, out)); return out; };
const result = {};
for (const task of tasks) {
  const card = vm.runInContext(`card(tasks.find(t => t.id === ${JSON.stringify(task.id)}))`, ctx);
  const badges = find(card, "card-selos")[0];
  result[task.id] = {
    demanda: badges ? find(badges, "card-demanda").map(n => [n.tag, n.textContent, n["aria-label"]]) : [],
    projeto: badges ? find(badges, "card-projeto").map(n => [n.tag, n.textContent, n["aria-label"]]) : [],
    pai: badges ? find(badges, "card-pai").map(n => n.textContent) : [],
    chave: find(card, "card-chave")[0].textContent,
  };
}
process.stdout.write(JSON.stringify(result));
'''
        tasks = [
            dict(id="projeto", titulo="Projeto", tipo="projeto", papel="ativo", coluna="andamento", projeto="2468", codigo="2468", nivel="epico", numero=3),
            dict(id="chamado", titulo="Chamado", tipo="demanda", papel="ativo", coluna="andamento",
                 pai="projeto", demanda="111666", codigo="111666", nivel="historia", numero=5),
            dict(id="issue", titulo="Issue", tipo="issue", papel="ativo", coluna="andamento", pai="chamado", issue=["dono/repo#7"]),
            dict(id="propria", titulo="Própria", tipo="issue", papel="ativo", coluna="andamento", demanda="1001", issue=["dono/repo#8"]),
            dict(id="solta", titulo="Solta", tipo="issue", papel="ativo", coluna="andamento", pai="neta", issue=["dono/repo#9"]),
            dict(id="neta", titulo="Neta", tipo="tarefa", papel="ativo", coluna="andamento", pai="chamado", numero=4, codigo="111666"),
        ]
        result = subprocess.run(["node", "-e", script, str(SITE), json.dumps(tasks)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["chamado"], dict(projeto=[], demanda=[["span", "111666", "Chamado 111666"]], pai=["@3 · 2468"], chave="@5"))
        self.assertEqual(actual["issue"], dict(projeto=[["button", "2468", "Projeto 2468 · Abrir Projeto"]], demanda=[["button", "111666", "Chamado 111666 · Abrir Chamado"]], pai=["@5"], chave="dono/repo#7"))
        self.assertEqual(actual["propria"]["demanda"], [["span", "1001", "Chamado 1001"]])
        self.assertEqual(actual["solta"]["demanda"], [["button", "111666", "Chamado 111666 · Abrir Chamado"]])
        self.assertEqual(actual["neta"], dict(projeto=[["button", "2468", "Projeto 2468 · Abrir Projeto"]], demanda=[["button", "111666", "Chamado 111666 · Abrir Chamado"]], pai=["@5"], chave="@4"))
        self.assertEqual(actual["projeto"]["demanda"], [])
        self.assertEqual(actual["projeto"]["projeto"], [["span", "2468", "Projeto 2468"]])
        self.assertEqual(actual["projeto"]["chave"], "@3")

    def test_card_references_abbreviate_github_owners_in_badge_and_footer(self):
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            tasks.map((codigo) => {
              const parent = {id: "pai", numero: 218, titulo: "Tarefa pai", codigo};
              const meta = cardMeta({id: "filha"}, parent, {});
              const badge = meta.children[0][0].children[0][0];
              const fromCode = cardKey({codigo}, null, null)[0];
              const fromIssue = cardKey({}, {full: codigo}, null)[0];
              return [badge.children[1].children[0], badge.attrs.title,
                      fromCode.children[0], fromCode.attrs.title, fromIssue.children[0]];
            })
        """, ["nicolasmacardoso/exemplo-vscode#2", "ya-labs/YABook#7", "1234"])
        self.assertEqual(result, [
            ["@218", "Abrir Tarefa pai",
             "nico.../exemplo-vscode#2", "nicolasmacardoso/exemplo-vscode#2", "nico.../exemplo-vscode#2"],
            ["@218", "Abrir Tarefa pai", "ya-labs/YABook#7", None, "ya-labs/YABook#7"],
            ["@218 · 1234", "Abrir Tarefa pai", "1234", None, "1234"],
        ])

    def test_gitea_issue_shows_repository_name_instead_of_url(self):
        url = "http://gitea.test:3000/Comite/painel/issues/12"
        result = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            tasks.map((codigo) => {
              const task = {id: "t", numero: 7, titulo: "Pai", codigo, issue: [codigo]};
              const ref = issueRef(task);
              const key = cardKey(task, ref, null)[0];
              const badge = cardMeta({id: "filha"}, task, {}).children[0][0].children[0][0];
              return [key.children[0], key.attrs.title, ref.name, badge.children[1].children[0]];
            })
        """, [url, "ya-labs/YABook#7"])
        self.assertEqual(result, [
            ["painel#12", url, "Comite/painel", "@7"],
            ["ya-labs/YABook#7", "ya-labs/YABook#7", "ya-labs/YABook", "@7"],
        ])

    def test_waiting_badge_shares_the_wrapping_row_with_size(self):
        rows = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            app.estado.hoje = "2026-12-09";
            const meta = cardMeta(tasks[0], null, {});
            meta.children[0].map(row => row.children[0].map(badge => badge.attrs.class))
        """, [dict(id="espera", size=3, papel="ativo", aguardando="Solicitante", aguardando_desde="2026-12-02")])
        self.assertEqual(rows, [["size-numero size-3", "card-espera longa"]])

    def test_agent_badge_groups_providers_of_the_same_agent(self):
        # #737: o mesmo `$1` no Claude e no Codex é um selo só; outro agente na tarefa vira "+1".
        badge = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            app.conversas = { t1: [
              {agente: "codex", conversa: "b", agente_id: 1, agente_chave: "casa-1.json", estado: "trabalhando", ts: "2026-12-14T10:00:00"},
              {agente: "claude", conversa: "a", agente_id: 1, agente_chave: "casa-1.json", estado: "terminou", ts: "2026-12-14T09:00:00"},
              {agente: "claude", conversa: "c", agente_id: 2, agente_chave: "casa-2.json", estado: "terminou", ts: "2026-12-14T08:00:00"}] };
            const badge = agentBadge(tasks[0]);
            const text = badge.children[1].children;
            [text[0].children[0], text[1], badge.children[2].children[0], agentBadge({id: "t2"})]
        """, [dict(id="t1")])
        self.assertEqual(badge, ["$1 · ", "Codex + Claude · trabalhando", "+1", None])

    def test_open_board_loads_reminders_when_the_scheduled_time_comes(self):
        # #820: relógio e timers falsos; a espera é conferida por minuto e a leitura só ocorre na hora.
        result = self.evaluate("""
            let clock = Date.parse("2026-12-17T17:57:30-03:00"), pending = null, loads = [];
            Date.now = () => clock;
            setTimeout = (run, wait) => { pending = {run, wait}; return 1; };
            clearTimeout = () => { pending = null; };
            loadReminders = () => { loads.push(new Date(clock).toISOString()); };
            waitReminder(null);
            const idle = pending;
            waitReminder("2026-12-17T18:00:00-03:00");
            const waits = [];
            while (!loads.length && waits.length < 10) {
              const {run, wait} = pending;
              waits.push(wait);
              clock += wait;
              run();
            }
            const retry = pending.wait;
            clock += 8 * 3600000;  // a máquina dormiu: o timer curto dispara já vencido
            pending.run();
            [idle, waits, loads[0], retry, loads.length]
        """, [])
        self.assertEqual(result, [None, [60000, 60000, 30000], "2026-12-17T21:00:00.000Z", 60000, 2])

    def test_status_age_badge_uses_column_entry_and_skips_closed_cards(self):
        rows = self.evaluate("""
            h = (tag, attrs, ...children) => ({tag, attrs, children});
            const old = new Date(Date.now() - 5 * 86400000).toISOString();
            const rowsOf = (task) => ((cardMeta(task, null, {}) || {children: [[]]}).children[0])
              .flatMap(row => row.children[0].map(badge => [badge.attrs.class, badge.children[0]]));
            [rowsOf({id: "a", papel: "ativo", coluna_desde: old}),
             rowsOf({id: "b", papel: "concluido", coluna_desde: old}),
             doneStamp({concluida_em: "2026-12-01T10:00:00-03:00", atualizada: "2026-12-09"})]
        """, [])
        self.assertEqual(rows[0], [["card-idade", "5d"]])
        self.assertEqual(rows[1], [])
        self.assertEqual(rows[2], "2026-12-01T10:00:00-03:00")

    def test_attachment_preview_kinds_csv_and_text_decoding(self):
        script = r'''
const fs = require("node:fs"), vm = require("node:vm");
class Element {
  constructor(tag, text = "") { this.tag = tag; this.text = text; this.childNodes = []; this.events = {}; this.style = {}; this.classList = {toggle(){}}; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  append(n) { this.childNodes.push(n); }
  get textContent() { return this.text + this.childNodes.map(n => n.textContent).join(""); }
}
const ctx = vm.createContext({Node:Element, TextDecoder, TextEncoder, window:{addEventListener(){}},
  document:{querySelector(){return null;}, addEventListener(){}, createElement(t){return new Element(t);}, createTextNode(t){return new Element("text", t);}}});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
const run = (code) => vm.runInContext(code, ctx);
const flat = (n) => [n, ...(n.childNodes || []).flatMap(flat)];
const nodes = (value) => [value].flat().filter(Boolean).flatMap(flat);
const csv = run('previewContent("csv", new TextEncoder().encode(\'nome;valor\\n"Silva; Ana";"1,5"\\n"linha\\nquebrada";2\\n\'), null, "a.csv")');
const markdown = run('previewContent("markdown", new TextEncoder().encode("# Título\\n\\n- item"), null, "a.md")');
const json = run('previewContent("json", new TextEncoder().encode(\'{"a":[1,2]}\'), null, "a.json")');
process.stdout.write(JSON.stringify({
  kinds: run('["a.PDF","b.jpeg","c.webp","d.md","e.txt","f.log","g.json","h.csv","i.docx","j"].map(previewKind)'),
  delimiters: run('[parseCsv("a,b\\n1,2").delimiter, parseCsv("a\\tb").delimiter, parseCsv("a;b").delimiter]'),
  cells: nodes(csv).filter(n => n.tag === "td" || n.tag === "th").map(n => n.textContent),
  utf8: run('decodeText(new Uint8Array([0xEF,0xBB,0xBF,0x61,0xC3,0xA7,0xC3,0xA3,0x6F]))'),
  latin: run('decodeText(new Uint8Array([0x61,0xE7,0xE3,0x6F]))'),
  markdown: nodes(markdown).map(n => n.tag).filter(t => ["button","h1","h2","h3","li","pre"].includes(t)),
  json: nodes(json).find(n => n.tag === "pre").textContent,
  bytes: run('[512, 2048, 1500000].map(formatBytes)'),
}));
'''
        result = subprocess.run(["node", "-e", script, str(SITE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["kinds"], ["pdf", "imagem", "imagem", "markdown", "texto", "texto", "json", "csv", None, None])
        self.assertEqual(actual["delimiters"], [",", "\t", ";"])
        self.assertEqual(actual["cells"], ["nome", "valor", "Silva; Ana", "1,5", "linha\nquebrada", "2"])
        self.assertEqual((actual["utf8"], actual["latin"]), ("ação", "ação"))
        self.assertEqual(actual["markdown"][0], "button")
        self.assertIn("li", actual["markdown"])
        self.assertIn("pre", actual["markdown"])
        self.assertEqual(actual["json"], '{\n  "a": [\n    1,\n    2\n  ]\n}')
        self.assertEqual(actual["bytes"], ["512 B", "2,0 KB", "1,4 MB"])

    def test_sheet_extras_show_recorded_time_with_informed_detail(self):
        script = r"""
const fs = require("node:fs"), vm = require("node:vm");
class Element {
  constructor(tag, text = "") { this.tag = tag; this.text = text; this.childNodes = []; this.events = {}; this.style = {}; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  append(n) { this.childNodes.push(n); }
  replaceChildren(...n) { this.childNodes = n.flat(); }
  get textContent() { return this.text + this.childNodes.map(n => n.textContent).join(""); }
}
const sheet = {data:"2026-11-19", total:8, horas_dia:8, janelas:[], confirmada:{linhas:[]}, capturado_total:.5, linhas:[],
  extras:[{tarefa:"extra", titulo:"Levantamento", capturado:.375, informado:1, registrado:1.375},
          {tarefa:"so-captura", titulo:"Leitura", capturado:.125, informado:0, registrado:.125}]};
const ctx = vm.createContext({Node:Element, window:{addEventListener(){}},
  document:{querySelector(){return null;}, addEventListener(){}, createElement(t){return new Element(t);},
    createTextNode(t){return new Element("text", t);}},
  fetch:async()=>({ok:true,json:async()=>sheet}), setTimeout(){}, console});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
vm.runInContext('app.estado={hoje:"2026-11-19"}; app.rascunho=emptyDraft(); app.editando=false;',ctx);
(async()=>{
  const flatten = n => [n, ...n.childNodes.flatMap(flatten)];
  const nodes = flatten(await vm.runInContext("VIEWS.ficha",ctx).render({hoje:sheet.data}));
  const list = nodes.find(n => n.className === "ficha-lista-extras");
  const meta = nodes.filter(n => n.className === "ficha-detalhes-meta").map(n => n.textContent);
  process.stdout.write(JSON.stringify({
    rows: flatten(list).filter(n => n.tag === "strong").map(n => [n.textContent, n.title || null]),
    meta, captured: nodes.filter(n => n.textContent.startsWith("Capturado") && n.tag === "p").map(n => n.textContent),
    legacy: vm.runInContext('extraRecorded({capturado:.25, informado:.5})', ctx)}));
})().catch(e=>{console.error(e);process.exit(1)});
"""
        result = subprocess.run(["node", "-e", script, str(SITE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["rows"], [["1h 22min 30s", "22min 30s capturado + 1h 00min informado"], ["7min 30s", None]])
        self.assertIn("2 · 1h 30min", actual["meta"])
        # A métrica e a nota de captura continuam só com o capturado.
        self.assertEqual(actual["captured"], ["Capturado na ficha: 0min · Extras: 30min"])
        self.assertEqual(actual["legacy"], .75)

    def test_local_attachment_shows_its_machine_and_disables_missing_file(self):
        script = r"""
const fs = require("node:fs"), vm = require("node:vm");
class Element {
  constructor(tag, text = "") { this.tag = tag; this.text = text; this.childNodes = []; this.events = {}; this.style = {}; this.classList = {add(){}, remove(){}, toggle(){}}; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  append(...n) { this.childNodes.push(...n); }
  replaceChildren(...n) { this.childNodes = n.flat(); }
  get textContent() { return this.text + this.childNodes.map(n => n.textContent).join(""); }
}
const ctx = vm.createContext({Node:Element, window:{addEventListener(){}},
  document:{querySelector(){return null;}, addEventListener(){}, createElement(t){return new Element(t);},
    createTextNode(t){return new Element("text", t);}}, setTimeout(){}, console});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
vm.runInContext('app.estado={hoje:"2026-12-12", base_confidencial:true}; app.rascunho=emptyDraft(); app.editando=false; app.anexosRascunho={};',ctx);
const flatten = n => [n, ...(n.childNodes || []).flatMap(flatten)];
const anexo = (id, extra) => Object.assign({id, nome: id + ".md", local: true, tamanho: 10}, extra);
const detail = {revision: "r1", anexos_indisponiveis: ["fora", "antigo"], data: {id: "t1", anexos: [
  anexo("aqui", {maquina: "casa"}), anexo("fora", {maquina: "trabalho"}), anexo("antigo")]}};
const nodes = flatten({childNodes: vm.runInContext("taskMaterials", ctx)(detail, false)});
const rows = nodes.filter(n => n.className === "material-arquivo").map(row => ({
  text: row.childNodes[0].textContent,
  buttons: row.childNodes.filter(n => n.tag === "button").map(b => [b.textContent, b.disabled !== undefined])}));
process.stdout.write(JSON.stringify(rows));
"""
        result = subprocess.run(["node", "-e", script, str(SITE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [
            dict(text="aqui.md · só nesta máquina", buttons=[["Visualizar", False], ["Baixar", False]]),
            dict(text="fora.md · só na máquina trabalho", buttons=[["Baixar", True]]),
            dict(text="antigo.md · base confidencial de outra máquina", buttons=[["Baixar", True]])])

    def test_active_board_filters_are_listed_and_removable(self):
        script = r"""
const fs = require("node:fs"), vm = require("node:vm");
const store = {};
const ctx = vm.createContext({window:{addEventListener(){}}, console, clearTimeout(){}, setTimeout(){},
  localStorage:{getItem:k => k in store ? store[k] : null, setItem:(k, v) => { store[k] = String(v); }},
  document:{querySelector(){return null;}, addEventListener(){}, getElementById(){return {value:""};},
    createElement(){return {style:{}, setAttribute(){}};}}});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
vm.runInContext("render = () => {}; app.busca = '';", ctx);
const estado = {tarefas: [{id: "e1", numero: 291, titulo: "Medir", tipo: "issue", maquina: "casa"},
  {id: "p1", numero: 5, titulo: "Pai", tipo: "tarefa", maquina: "trabalho"}], epicos: [{id: "e1", numero: 291, titulo: "Medir"}]};
ctx.estado = estado;
const run = code => vm.runInContext(code, ctx);
const labels = () => run("activeBoardFilters(estado).map(f => f.label)");
const result = {vazio: labels()};
run(`setPref('quadro.epico', 'e1'); setPref('quadro.pai', 'p1'); setPref('quadro.aguardando', '1');
  setPref('quadro.chamados', 'ocultar'); setPref('quadro.ocultas', '["x","y"]'); setPref('quadro.maquina', 'casa'); app.busca = '@291'`);
result.cheio = labels();
run("activeBoardFilters(estado).find(f => f.label === 'Só aguardando').remove()");
result.semAguardando = labels();
process.stdout.write(JSON.stringify(result));
"""
        result = subprocess.run(["node", "-e", script, str(SITE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["vazio"], [])
        self.assertEqual(actual["cheio"], ["Máquina: casa", "Épico: @291 Medir", "Pai: @5 Pai", "Sem chamados",
                                           "Só aguardando", "2 cards ocultos", "Busca: @291"])
        self.assertNotIn("Só aguardando", actual["semAguardando"])
        self.assertEqual(len(actual["semAguardando"]), 6)

    def test_board_context_and_saved_filters(self):
        script = r"""
const fs = require("node:fs"), vm = require("node:vm");
const store = {"yabook.quadro.salvos": JSON.stringify([{nome: "Antigo", filtros: {}, contexto: "pessoal", busca: ""}])};
let base = [], fail = false;
const key = nome => nome.trim().toLowerCase();
async function fetch(path, options) {  // servidor simulado: mesma regra de nome de saved_filters.py
  const body = JSON.parse(options.body);
  if (fail) return {ok: false, statusText: "erro", json: async () => ({error: "base indisponível"})};
  if (body.acao === "salvar") base = [...base.filter(i => key(i.nome) !== key(body.filtro.nome)), body.filtro];
  if (body.acao === "excluir") base = base.filter(i => key(i.nome) !== key(body.nome));
  if (body.acao === "importar") base = [...base, ...body.filtros.filter(f => !base.some(i => key(i.nome) === key(f.nome)))];
  return {ok: true, json: async () => ({filtros: base.map(i => ({...i}))})};
}
const ctx = vm.createContext({window:{addEventListener(){}}, console, clearTimeout(){}, setTimeout(){}, fetch,
  localStorage:{getItem:k => k in store ? store[k] : null, setItem:(k, v) => { store[k] = String(v); }, removeItem:k => { delete store[k]; }},
  document:{querySelector(){return null;}, addEventListener(){}, getElementById(){return {value:""};},
    createElement(){return {style:{}, setAttribute(){}};}}});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
vm.runInContext("render = () => {}; app.busca = ''; app.estado = {filtros_salvos: []};", ctx);
const run = code => vm.runInContext(code, ctx);
(async () => {
const result = {
  trabalho: run("inBoardContext({pessoal:true}, 'trabalho')") === false && run("inBoardContext({}, 'trabalho')"),
  pessoal: run("inBoardContext({pessoal:true}, 'pessoal')") && !run("inBoardContext({}, 'pessoal')"),
  tudo: run("inBoardContext({pessoal:true}, '') && inBoardContext({}, '')"),
  invalido: run("setPref('quadro.contexto', 'x'); boardContext()"),
};
result.antesImportar = run("savedBoardFilters().map(item => item.nome)");
await run("importLocalBoardFilters()");
result.importado = [run("app.estado.filtros_salvos.map(item => item.nome)"), "yabook.quadro.salvos" in store];
run("setPref('quadro.contexto', 'trabalho'); setPref('quadro.aguardando', '1'); app.busca = '@291'");
result.gravou = await run("saveBoardFilter('  Esperando  ')");
await run("saveBoardFilter('esperando')");  // mesmo nome, sem diferença de caixa: regrava
run("setPref('quadro.contexto', ''); setPref('quadro.aguardando', '0'); app.busca = ''");
result.salvos = run("savedBoardFilters().map(item => item.nome)");
const esperando = "savedBoardFilters().find(item => item.nome === 'esperando')";
run(`applySavedBoardFilter(${esperando})`);
result.aplicado = [run("boardContext()"), run("pref('quadro.aguardando', '0')"), run("app.busca")];
result.igual = run(`sameBoardFilter(${esperando}, currentBoardFilter())`);
run("setPref('quadro.contexto', ''); setPref('quadro.aguardando', '0'); setPref('quadro.nivel', 'epico'); app.busca = ''");
run(`toggleSavedBoardFilter(${esperando})`);
result.ligado = [run("boardContext()"), run("pref('quadro.aguardando', '0')"), run("pref('quadro.nivel', '')")];
run(`toggleSavedBoardFilter(${esperando})`);
result.desligado = [run("boardContext()"), run("pref('quadro.aguardando', '0')"), run("pref('quadro.nivel', '')"), run("app.busca")];
run(`app.filtroSalvoAnterior = null; applySavedBoardFilter(${esperando}); toggleSavedBoardFilter(${esperando})`);
result.semAnterior = [run("boardContext()"), run("pref('quadro.aguardando', '0')"), run("app.busca")];
fail = true;
result.falhou = [await run("saveBoardFilter('Novo')"), run("savedBoardFilters().map(item => item.nome)")];
fail = false;
await run("removeSavedBoardFilter('esperando')");
result.excluido = run("savedBoardFilters().map(item => item.nome)");
store["yabook.quadro.salvos"] = "não é json";
result.corrompido = run("localBoardFilters().length");
process.stdout.write(JSON.stringify(result));
})();
"""
        result = subprocess.run(["node", "-e", script, str(SITE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), dict(
            trabalho=True, pessoal=True, tudo=True, invalido="", antesImportar=["Antigo"],
            importado=[["Antigo"], False], gravou=True, salvos=["Antigo", "esperando"],
            aplicado=["trabalho", "1", "@291"], igual=True,
            ligado=["trabalho", "1", ""], desligado=["", "0", "epico", ""], semAnterior=["trabalho", "0", ""],
            falhou=[False, ["Antigo", "esperando"]], excluido=["Antigo"], corrompido=0))

    def test_general_document_is_readable_without_the_original_and_reviewed_in_the_draft(self):
        script = r"""
const fs = require("node:fs"), vm = require("node:vm");
class Element {
  constructor(tag, text = "") { this.tag = tag; this.text = text; this.childNodes = []; this.events = {}; this.style = {}; this.classList = {add(){}, remove(){}, toggle(){}}; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  append(...n) { this.childNodes.push(...n); }
  replaceChildren(...n) { this.childNodes = n.flat(); }
  get textContent() { return this.text + this.childNodes.map(n => n.textContent).join(""); }
}
const ctx = vm.createContext({Node:Element, Blob, window:{addEventListener(){}},
  document:{querySelector(){return null;}, addEventListener(){}, createElement(t){return new Element(t);},
    createTextNode(t){return new Element("text", t);}}, setTimeout(){}, console});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
vm.runInContext('app.estado={hoje:"2026-12-12", base_confidencial:true}; app.rascunho=emptyDraft(); app.editando=true; app.anexosRascunho={}; announce=()=>{}; renderToolbar=()=>{};',ctx);
const flatten = n => [n, ...(n.childNodes || []).flatMap(flatten)];
const doc = {id: "doc-0000000a", nome: "fora.md", anexo: "fora", classificacao: "restrita", resumo: "Explica a margem.", omitidos: ["Percentuais", "Clientes"]};
const detail = {revision: "r1", anexos_indisponiveis: ["fora"],
  documentos_gerais: [doc, {...doc, id: "doc-0000000b", anexo: "sumiu", original: "sem_vinculo"}],
  data: {id: "t1", anexos: [{id: "fora", nome: "fora.md", local: true, tamanho: 9}, {id: "sem", nome: "sem.md", local: true, tamanho: 9},
    {id: "pub", nome: "pub.md", local: false, tamanho: 9}]}};
const render = editable => { const roots = vm.runInContext("taskMaterials", ctx)(detail, editable); return () => flatten({childNodes: roots}); };
const docs = nodes => nodes.filter(n => String(n.className).includes("documento-geral")).map(n => n.textContent);
const forms = nodes => nodes.filter(n => n.tag === "summary" && /^(Criar|Editar) documento geral$/.test(n.textContent)).map(n => n.textContent);
const reading = render(false)();
const nodes = render(true);
const before = forms(nodes());
const form = nodes().filter(n => n.tag === "form" && n.textContent.includes("Cópia com tarjas"))[1];
const [select, summary, omitted] = flatten(form).filter(n => ["select", "textarea"].includes(n.tag));
select.value = "interna"; summary.value = " Novo resumo "; omitted.value = "Regras\n\n Valores ";
form.events.submit({preventDefault() {}});
const drafted = docs(nodes());
vm.runInContext('globalThis.opened = []; openPreview = (entries) => opened.push(entries[0]);', ctx);
reading.find(n => n.tag === "button" && n.textContent === "Ler em tela ampla").events.click();
const retire = nodes().filter(n => n.tag === "button" && n.textContent === "Retirar documento geral");
retire[0].events.click();
(async () => {
  const [change] = await vm.runInContext('draftChanges({tarefas: {}}, app.anexosRascunho)', ctx);
  const [entry] = vm.runInContext("opened", ctx), opened = [entry.nome, await (await entry.load()).text()];
  process.stdout.write(JSON.stringify({opened, reading: docs(reading), readingForms: forms(reading), before, drafted, anexos: change.anexos,
    vazios: reading.filter(n => n.className === "vazio" && n.textContent.startsWith("Sem documento geral")).length}));
})().catch(e => { console.error(e); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(SITE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        linked, orphan = actual["reading"]
        self.assertEqual(actual["opened"], ["fora (documento geral).md", "Explica a margem."])
        self.assertEqual(linked, "Documento geral · RestritaO original não está nesta máquina.Ler em tela amplaExplica a margem."
                                 "Só no original: Percentuais; Clientes")
        self.assertIn("sem anexo", orphan)
        self.assertIn("doc-0000000b", orphan)
        self.assertEqual((actual["vazios"], actual["readingForms"]), (1, []))
        self.assertEqual(actual["before"], ["Editar documento geral", "Criar documento geral"])
        self.assertIn("Documento geral · Interna · revise antes de salvarLer em tela amplaNovo resumoSó no original: Regras; Valores", actual["drafted"])
        self.assertEqual(actual["anexos"], [
            dict(acao="editar", id="sem", documento=dict(classificacao="interna", resumo="Novo resumo", omitidos=["Regras", "Valores"])),
            dict(acao="editar", id="fora", documento=None)])

    MATERIALS = dict(
        anexos=[dict(id="a", nome="antigo.md", local=False, tamanho=10, tarefa="aberta", disponivel=True, alterado_em="2026-12-01T10:00:00-03:00"),
                dict(id="b", nome="regra.md", local=True, tamanho=10, tarefa="fechada", disponivel=True, alterado_em="2026-12-10T10:00:00-03:00",
                     documento=dict(classificacao="interna", resumo="Explica a margem", omitidos=["Valores"])),
                dict(id="c", nome="casa.md", local=True, tamanho=10, tarefa="aberta", disponivel=False, maquina="casa",
                     alterado_em="2026-12-05T10:00:00-03:00"),
                dict(id="d", nome="sem-card.md", local=False, tamanho=10, tarefa="sumiu", disponivel=True)],
        links=[dict(url="https://exemplo.com/guia", nome="Guia", tarefa="aberta"), dict(url="javascript:alert(1)", tarefa="fechada")],
        anotacoes=[dict(numero=1, titulo="Plano", texto="Validar por lote", tarefa="aberta")])
    MATERIAL_CARDS = [dict(id="aberta", numero=7, titulo="Preparar carga", papel="ativo", maquina="trabalho", atualizada="2026-12-02T10:00:00-03:00"),
                      dict(id="fechada", numero=8, titulo="Revisar margem", papel="concluido", maquina="casa", atualizada="2026-12-12T10:00:00-03:00")]

    def test_materials_search_and_filters_use_the_content_and_the_card(self):
        names = lambda tab, **options: self.evaluate(
            "materialItems(%s, tasks.dados, tasks.cards, %s).map(i => i.nome || i.titulo || i.url)" % (json.dumps(tab), json.dumps(options)),
            dict(dados=self.MATERIALS, cards=self.MATERIAL_CARDS))
        self.assertEqual(names("anexos"), ["regra.md", "casa.md", "antigo.md"])  # mais recente primeiro; sem card, fica fora
        self.assertEqual(names("anexos", abertos=True), ["casa.md", "antigo.md"])
        # Geral: compartilhados e documentos gerais; o confidencial sem documento geral fica fora.
        self.assertEqual(names("anexos", sigilo="confidencial"), ["regra.md", "casa.md"])
        self.assertEqual(names("anexos", sigilo="geral"), ["regra.md", "antigo.md"])
        # Máquina: a do anexo vence a do card, e o filtro vale nas três abas.
        self.assertEqual(names("anexos", maquina="casa"), ["regra.md", "casa.md"])
        self.assertEqual(names("anexos", maquina="trabalho"), ["antigo.md"])
        self.assertEqual(names("anexos", maquina="casa", sigilo="geral"), ["regra.md"])
        self.assertEqual(names("links", maquina="trabalho"), ["Guia"])
        self.assertEqual(names("anotacoes", maquina="casa"), [])
        self.assertEqual(self.evaluate("materialMachines(tasks.dados, tasks.cards)",
                                       dict(dados=self.MATERIALS, cards=self.MATERIAL_CARDS)), ["casa", "trabalho"])
        self.assertEqual(names("anexos", busca=" explica A "), ["regra.md"])
        self.assertEqual(names("anexos", busca="@7"), ["casa.md", "antigo.md"])
        self.assertEqual(names("links", sigilo="confidencial"), ["javascript:alert(1)", "Guia"])  # confidencialidade é só dos anexos
        self.assertEqual(names("anotacoes", busca="por lote"), ["Plano"])
        self.assertEqual(names("anotacoes", busca="nada disso"), [])

    def test_materials_rows_only_offer_what_this_machine_can_open(self):
        script = r"""
const fs = require("node:fs"), vm = require("node:vm");
class Element {
  constructor(tag, text = "") { this.tag = tag; this.text = text; this.childNodes = []; this.events = {}; this.style = {}; this.classList = {add(){}, remove(){}, toggle(){}}; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  append(...n) { this.childNodes.push(...n); }
  replaceChildren(...n) { this.childNodes = n.flat(); }
  get textContent() { return this.text + this.childNodes.map(n => n.textContent).join(""); }
}
const ctx = vm.createContext({Node:Element, URL, window:{addEventListener(){}},
  document:{querySelector(){return null;}, addEventListener(){}, createElement(t){return new Element(t);},
    createTextNode(t){return new Element("text", t);}}, setTimeout(){}, console});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
vm.runInContext('app.estado={hoje:"2026-12-12"}; globalThis.abertos=[]; openTask=id=>abertos.push(id); openPreview=(lista,i)=>abertos.push([lista.map(e=>e.nome), i]);',ctx);
const [dados, cards] = JSON.parse(process.argv[2]);
const flatten = n => [n, ...(n.childNodes || []).flatMap(flatten)];
const rows = (tab, filtros) => { const list = vm.runInContext("(tab, dados, cards, f) => materialList(tab, materialItems(tab, dados, cards, f))", ctx)(tab, dados, cards, filtros); return list.map(flatten); };
const find = (row, tag) => row.filter(n => n.tag === tag);
const anexos = rows("anexos"), links = rows("links"), [nota] = rows("anotacoes");
const labels = row => find(row, "button").map(b => b.textContent);
const geral = rows("anexos", {sigilo: "geral"});
find(anexos[2], "button").find(b => b.textContent === "Visualizar").events.click();
find(anexos[0], "button").find(b => b.textContent.startsWith("@")).events.click();
const details = find(nota, "details")[0], before = details.textContent;
details.open = true; details.events.toggle({target: details});
process.stdout.write(JSON.stringify({anexos: anexos.map(labels), geral: geral.map(labels), resumo: geral[0][0].textContent, casa: anexos[1][0].textContent, regra: anexos[0][0].textContent,
  links: links.map(r => find(r, "a").map(a => a.href)), before, after: details.textContent,
  reaberta: "open" in find(rows("anotacoes")[0], "details")[0], abertos: vm.runInContext("abertos", ctx)}));
"""
        result = subprocess.run(["node", "-e", script, str(SITE), json.dumps([self.MATERIALS, self.MATERIAL_CARDS])],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["anexos"], [["Visualizar", "Baixar", "@8 · Revisar margem", "Ler em tela ampla"], ["@7 · Preparar carga"],
                                            ["Visualizar", "Baixar", "@7 · Preparar carga"]])
        self.assertEqual(actual["geral"], [["@8 · Revisar margem", "Ler em tela ampla"], ["Visualizar", "Baixar", "@7 · Preparar carga"]])
        self.assertIn("documento geral do anexo confidencialDocumento geral · InternaLer em tela amplaExplica a margem", actual["resumo"])
        self.assertIn("só na máquina casa", actual["casa"])
        self.assertIn("Documento geral · InternaLer em tela amplaExplica a margem", actual["regra"])
        self.assertEqual(actual["links"], [[], ["https://exemplo.com/guia"]])
        self.assertEqual((actual["before"], actual["after"]), ("Ler anotação", "Ler anotaçãoValidar por lote"))
        self.assertTrue(actual["reaberta"])
        self.assertEqual(actual["abertos"], [[["regra.md", "antigo.md"], 1], "fechada"])

    def test_attachment_draft_sends_edits_before_new_uploads(self):
        script = r"""
const fs = require("node:fs"), vm = require("node:vm");
class FileReader {
  readAsDataURL(blob) { blob.arrayBuffer().then(buf => { this.result = "data:x;base64," + Buffer.from(buf).toString("base64"); this.onload(); }); }
}
const ctx = vm.createContext({Blob, FileReader, TextDecoder, window:{addEventListener(){}},
  document:{querySelector(){return null;}, addEventListener(){}, createElement(){return {style:{}, setAttribute(){}};}}});
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),ctx);
vm.runInContext(`app.anexosRascunho = {t1: {revision: "r1", items: [{nome: "novo.txt", local: false, file: new Blob(["novo"])}],
  edits: {a: {excluir: true}, b: {nome: "Outro.md"}, c: {file: new Blob(["oi"])}, d: {nome: "x.csv", file: new Blob(["1;2"])}}}};`, ctx);
(async () => {
  const changes = await vm.runInContext('draftChanges({tarefas: {}}, app.anexosRascunho)', ctx);
  process.stdout.write(JSON.stringify({changes, bytes: vm.runInContext("draftBytes()", ctx)}));
})().catch(e => { console.error(e); process.exit(1); });
"""
        result = subprocess.run(["node", "-e", script, str(SITE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        change = actual["changes"][0]
        self.assertEqual((change["id"], change["revision"]), ("t1", "r1"))
        self.assertEqual(change["anexos"], [
            dict(acao="excluir", id="a"), dict(acao="editar", id="b", nome="Outro.md"),
            dict(acao="editar", id="c", base64="b2k="), dict(acao="editar", id="d", nome="x.csv", base64="MTsy"),
            dict(nome="novo.txt", local=False, base64="bm92bw==")])
        self.assertEqual(actual["bytes"], 9)

    DRAFT_PAGE = r"""
const fs = require("node:fs"), vm = require("node:vm");
class Element {
  constructor(tag, text = "") { this.tag = tag; this.text = text; this.childNodes = []; this.events = {}; this.style = {}; this.files = []; this.validity = {};
    this.classList = {add(){}, remove(){}, toggle(){}, contains(){return false;}}; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener(k, v) { this.events[k] = v; }
  append(...n) { this.childNodes.push(...n); }
  replaceChildren(...n) { this.childNodes = n.flat(); }
  get dataset() { return this.dados ||= {}; }
  set dataset(dados) { this.dados = dados; }
  querySelector() { return null; }
  get elements() { return Object.fromEntries(flatten(this).filter(n => n.name).map(n => [n.name, n])); }
  focus() {}
  contains() { return false; }
  get textContent() { return this.text + this.childNodes.map(n => n.textContent).join(""); }
  set textContent(t) { this.text = t; this.childNodes = []; }
  // Como no navegador: o <textarea> devolve o texto com LF e o <select>, a opção marcada.
  get value() { return this.tag === "textarea" ? (this.typed ?? this.textContent).replace(/\r\n?/g, "\n")
    : this.typed ?? (this.tag === "select" ? (this.childNodes.find(n => "selected" in n) || this.childNodes[0])?.value : "") ?? ""; }
  set value(v) { this.typed = v; }
}
const flatten = n => [n, ...n.childNodes.flatMap(flatten)];
class FormData {
  constructor(form) { this.fields = flatten(form).filter(n => n.name && !("multiple" in n)).map(n => [n.name, n.value]); }
  entries() { return this.fields; }
  getAll() { return []; }
}
const panel = new Element("aside");
const ctx = vm.createContext({Node: Element, FormData, Blob, URL, TextDecoder, console, setTimeout(){}, clearTimeout(){}, requestAnimationFrame(){},
  localStorage: {getItem(){return null;}, setItem(){}}, window: {addEventListener(){}},
  document: {querySelector(){return {content: "token"};}, querySelectorAll(){return [];}, addEventListener(){}, createElement: t => new Element(t),
    createTextNode: t => new Element("#text", t), getElementById: () => panel}});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
vm.runInContext("app.rascunho = emptyDraft(); app.editando = true; announce = render = renderToolbar = closePanel = placePanel = markOpened = () => {};", ctx);
const submit = form => form.events.submit({preventDefault(){}, target: form});
const inputs = (form, tag) => flatten(form).filter(n => n.tag === tag);
"""

    def draft_page(self, script):
        result = subprocess.run(["node", "-e", self.DRAFT_PAGE + script, str(SITE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_draft_never_sends_the_text_from_before_with_the_new_revision(self):
        """O agente editou o card com o modo Editar aberto: o texto antigo com a revisão nova apagaria a edição sem conflito."""
        sent = self.draft_page(r"""
const card = {id: "t1", tipo: "tarefa", titulo: "Card", coluna: "andamento", papel: "ativo"};
const antes = {...card, descricao: "Original", revision: "r1"};
ctx.detail = {revision: "r2", body: "", resumo: {...card, descricao: "Texto do agente"}, data: {...card, descricao: "Texto do agente"}};
(async () => {
  const sent = [];
  for (const [title, fill] of [["Adicionar ao rascunho", ["https://exemplo.com/guia"]], ["Aplicar anotação ao rascunho", ["Nota", "Texto"]]]) {
    ctx.antes = {...antes};
    vm.runInContext(`app.rascunho = emptyDraft(); api = async () => detail;
      app.estado = {hoje: "2026-12-23", rotulos: {}, colunas: [{id: "andamento", nome: "Em andamento", papel: "ativo"}], tarefas: [antes]};`, ctx);
    await vm.runInContext("openTask('t1', null, {recarga: true})", ctx);
    const forms = flatten(panel).filter(n => n.tag === "form");
    const material = forms.find(n => n.textContent.includes(title) && (fill.length > 1 || n.textContent.includes("Endereço do link")));
    [...inputs(material, "input"), ...inputs(material, "textarea")].slice(0, fill.length).forEach((n, i) => { n.value = fill[i]; });
    submit(material);
    const edit = forms.find(n => n.textContent.includes("Acrescentar ao registro"));
    const text = inputs(edit, "textarea").find(n => n.name === "descricao");
    text.value += " e a minha linha";
    submit(edit);
    const [change] = await vm.runInContext("draftChanges(app.rascunho, {})", ctx);
    sent.push([change.revision, change.campos.descricao]);
  }
  process.stdout.write(JSON.stringify(sent));
})().catch(e => { console.error(e); process.exit(1); });
""")
        self.assertEqual(len(sent), 2)
        for change in sent:
            self.assertIn(change, [["r1", "Original e a minha linha"], ["r2", "Texto do agente e a minha linha"]])

    def test_a_stopped_chat_is_not_a_question_and_only_a_coordinator_needs_the_person(self):
        groups = self.evaluate("""
            const person = (numero) => ({ turno: false, numero, referencia: "$" + numero, ultimo: "2026-12-19T08:00:00-03:00", abertos: [] });
            const count = (waits) => {
              const data = { orquestradores: [], outros: [person(45)], coordenadores: [{ frente: "+Fluxo Git", numero: 89, cor: "vermelho", fila: [], agente: person(89), desenvolvedores: [person(50)] }] };
              const model = teamModel(data, waits, {});
              return ["precisa", "parado", "outro"].map((key) => [key, model[key].length]).filter(([, many]) => many);
            };
            const wait = (agente, frente, parou, texto = "Posso?") => ({ agente, frente, parou, texto, em: "2026-12-27T09:00:00-03:00" });
            [count([wait("$89", "+Fluxo Git", true), wait("$45", null, true)]), count([wait("$45", null, false)]), count([wait("$89", "+Fluxo Git", false), wait("$45", null, false)]), count([wait("$50", null, false)]),
             count([wait("$45", null, false, "O pedido anterior segue parado.")])];
        """, [])
        self.assertEqual(groups, [[["parado", 1], ["outro", 1]], [["parado", 1], ["outro", 1]], [["precisa", 1], ["outro", 1]], [["precisa", 1]], [["parado", 1], ["outro", 1]]])

    def test_a_coordinator_is_working_while_someone_works_for_it_and_only_glows_when_it_works_itself(self):
        shown = self.evaluate("""
            const person = (numero, turno, extra) => ({ turno, proprio: turno, numero, referencia: "$" + numero, desde: "2026-12-28T09:00:00-03:00", ultimo: "2026-12-28T08:00:00-03:00", abertos: [], ...extra });
            const see = (agente, crew, waits = []) => {
              const model = teamModel({ orquestradores: [], outros: [], coordenadores: [{ frente: "+Loja", numero: 1, cor: "azul", fila: [], agente, desenvolvedores: crew }] }, waits, {});
              return [model.trabalhando.length, model.precisa.length, model.parado.length, itself(agente)];
            };
            const wait = { agente: "$1", frente: "+Loja", texto: "Posso?", em: "2026-12-27T09:00:00-03:00" };
            [see(person(1, true), []), see(person(1, false), [person(2, true)]), see(person(1, false), [person(2, true)], [wait]), see(person(1, false), [person(2, false)]),
             see(person(1, true, { proprio: false }), [])];
        """, [])
        self.assertEqual(shown, [[1, 0, 0, True], [1, 0, 0, False], [1, 1, 0, False], [0, 0, 1, False], [1, 0, 0, False]])

    def test_the_queue_is_grouped_by_stage_with_what_is_being_done_first(self):
        groups = self.evaluate("""
            const made = (id, etapa, fazendo = false) => ({ id, etapa, fazendo });
            queueGroups([made(1, "Pronto para dev"), made(2, "Validação"), made(3, "Em andamento", true), made(4, "Pronto para dev"), made(5, "Ajustes", true), made(6)])
              .map(([name, cards]) => [name, cards.map((item) => item.id)]);
        """, [])
        self.assertEqual(groups, [["Fazendo", [3, 5]], ["Pronto para dev", [1, 4]], ["Validação", [2]], ["Sem etapa", [6]]])

    def test_the_team_total_counts_each_task_once_and_splits_it_by_stage(self):
        totals = self.evaluate("""
            const made = (id, etapa, fazendo = false) => ({ id, etapa, fazendo });
            const team = (fila, crew, livres) => ({ fila, desenvolvedores: crew.map((cards) => ({ fila: cards })), filas_livres: livres.map((cards) => ({ titulo: "Livre", fila: cards })) });
            [team([made("a", "Pronto para dev")], [[made("b", "Em andamento", true), made("c", "Pronto para dev")], []], [[made("d", "Testes"), made("b", "Em andamento", true)]]),
             team([made("a", "Pronto para dev")], [], []), team([], [[]], [])].map((item) => { const { total, etapas } = teamTotal(item); return [total, etapas.map(([, text]) => text)]; });
        """, [])
        self.assertEqual(totals, [[4, ["1 fazendo", "2 prontas para dev", "1 testes"]], [1, ["1 pronta para dev"]], [0, []]])

    def test_the_role_comes_from_the_plan_title_or_from_the_kind_of_helper(self):
        self.assertEqual(self.evaluate("""[teamRole({}), teamRole({ area: "telas" }), teamRole({ area: "especialista em testes" }),
            helperRole("general-purpose"), helperRole(""), helperRole("yabook:conferente-de-docs")]""", []),
            ["Desenvolvedor", "Desenvolvedor · telas", "Especialista em testes", "Ajudante", "Ajudante", "Especialista · conferente de docs"])

    def test_the_role_taken_by_the_agent_wins_over_the_plan(self):
        self.assertEqual(self.evaluate("""[["Desenhista de telas", "telas"], ["Desenhista de telas", "Telas"], ["Desenhista de telas", "vitrine"], ["Desenhista de telas", ""],
            ["Desenhista", "telas"], ["Desenvolvedor", "telas"], ["Desenvolvedor", "especialista em testes"], [null, "telas"]].map(([cargo, area]) => teamRole({ cargo, area }))""", []),
            ["Desenhista de telas", "Desenhista de telas", "Desenhista de telas · vitrine", "Desenhista de telas", "Desenhista · telas",
             "Desenvolvedor · telas", "Especialista em testes", "Desenvolvedor · telas"])

    def test_the_agents_search_uses_the_area_and_only_a_different_role(self):
        found = self.evaluate("""
            const person = (numero, extra) => ({ numero, referencia: "$" + numero, abertos: [], fila: [], ...extra });
            const front = (frente, numero, crew) => ({ frente, numero, cor: "azul", fila: [], agente: person(numero), desenvolvedores: crew });
            const data = { orquestradores: [], outros: [], coordenadores: [front("+Loja", 1, [person(2, { area: "telas", cargo: "Desenhista de telas" })]),
              front("+Jardim", 3, [person(4, { area: "vitrine", cargo: "Desenvolvedor" }), person(5, { area: "", cargo: null })])] };
            ["desenvolvedor", "desenhista", "vitrine", "telas", ""].map((text) => { app.busca = text;
              const model = teamModel(data, [], {}); return model.parado.filter((entry) => entry.shown).map((entry) => entry.face.nome); });
        """, [])
        self.assertEqual(found, [[], ["+Loja"], ["+Jardim"], ["+Loja"], ["+Loja", "+Jardim"]])

    def test_the_working_card_names_the_card_or_the_helper_and_never_a_message(self):
        shown = self.evaluate("""
            const person = (extra) => ({ turno: true, abertos: [], frase: "Sim", passo: "Peça pro time", ...extra });
            const does = (agente, desenvolvedores = []) => teamWork({ frente: "+Guia", numero: 9, agente, desenvolvedores, fila: [] }).texto;
            [does(person({ card: { id: "a", numero: 7, titulo: "Escrever o guia" } })), does(person({ abertos: ["Revisar os testes"] })),
             does(person({}), [person({ titulo: "$12 Medir o tempo" })]), does(person({}))];
        """, [])
        self.assertEqual(shown, ["Escrever o guia", "Revisar os testes", "Medir o tempo", ""])

    def test_the_coordinator_panel_names_the_front_first_and_shows_five_of_the_queue(self):
        shown = self.evaluate("""
            h = (tag, attrs, ...children) => ({ tag, attrs: attrs || {}, children: children.flat(Infinity).filter((c) => c !== null && c !== false && c !== undefined) });
            icon = agentIcon = () => null; beginPanel = () => 1; focusPanel = () => {};
            let drawn; fill = (node, ...content) => { if (!drawn) drawn = content; }; document.getElementById = () => ({});
            const queue = Array.from({ length: 7 }, (_, n) => ({ id: "c" + n, numero: n + 1, titulo: "Card " + n, etapa: "a fazer" }));
            openTeamPanel({ nome: "+Tasks", numero: 58, papel: "coordenador", cor: "azul" }, null, [], [], queue);
            const all = []; const walk = (node) => { if (typeof node !== "object") return; all.push(node); (node.children || []).forEach(walk); };
            drawn.forEach(walk);
            const title = all.find((node) => node.tag === "h2");
            [[title.children[0], title.children[1].children[0]], all.filter((node) => node.tag === "li").length,
             all.filter((node) => node.tag === "button" && String(node.children[0]).startsWith("Ver todas")).map((node) => node.children[0])];
        """, [])
        self.assertEqual(shown, [["Tasks", "%58"], 5, ["Ver todas (7)"]])

    def test_the_agents_screen_only_groups_once_it_knows_who_waits_and_the_usage(self):
        seen = self.draft_page(r"""
Object.assign(ctx, {setImmediate});
vm.runInContext(`const answers = {}; const later = (path) => new Promise((done) => { answers[path] = done; });
  globalThis.location = {hash: "#agentes"}; chatRequest = later; api = later; postAgent = () => Promise.resolve(); app.equipe = null; app.equipeContada = true;
  teamPage = (data, waits, usage) => ["desenhou", waits.length, usage.contas.length];
  globalThis.__run = async () => {
    let drawn = null; const tick = () => new Promise((done) => setImmediate(done));
    VIEWS.agentes.render().then((value) => { drawn = value; });
    answers["/api/tela-agentes"]({ coordenadores: [] }); await tick(); await tick(); const early = drawn;
    answers["/api/tela-agentes/esperas"]({ esperas: [{}] }); answers["/api/uso"]({ contas: [1, 2] }); await tick(); await tick();
    return [early, drawn];
  };`, ctx);
(async () => { process.stdout.write(JSON.stringify(await vm.runInContext("__run()", ctx))); })().catch(e => { console.error(e); process.exit(1); });
""")
        self.assertEqual(seen, [None, ["desenhou", 1, 2]])

    def test_a_drawn_screen_never_goes_back_to_loading_and_draws_before_the_board_state(self):
        loads = self.draft_page(r"""
vm.runInContext(`globalThis.location = {hash: "#testes"}; app.estado = null; let loads = 0; loadingState = () => { loads++; return h("p", {}); };
  VIEWS.testes.esperando = null; VIEWS.testes.render = () => new Promise(done => setTimeout(() => done(h("div", {})), 200));
  const box = () => Object.assign(h("div", {}), { dataset: {}, classList: { toggle() {}, add() {}, remove() {} }, setAttribute() {}, remove() {}, querySelector: () => null, querySelectorAll: () => [], childNodes: [], replaceChildren(...all) { this.textContent = all.map(n => n.textContent || "").join(""); } });
  const nodes = {}; document.getElementById = id => (id === "filtros-salvos" || id === "contexto" || id === "filtros-ativos" || id === "alternar-filtros" || id === "limpar-filtros") ? null : (nodes[id] = nodes[id] || box());
  document.querySelector = () => box(); document.documentElement = box(); requestAnimationFrame = () => {};
  renderTabs = renderViewHeader = renderNavigation = fillPlans = () => {}; prepareTables = node => node; rememberControl = () => null; restoreControl = () => {};
  globalThis.__run = async () => { await render(); await render(); await render(true); return [loads, app.viewPronta]; };`, ctx);
Object.assign(ctx, {setTimeout, clearTimeout});  // o "Carregando" é por tempo
// o arranjo da página troca `render` por nada: aqui vale o de verdade
vm.runInContext("render = " + fs.readFileSync(process.argv[1], "utf8").replace(/\r/g, "").match(/async function render\(updating\) \{[\s\S]*?\n\}/)[0], ctx);
(async () => { process.stdout.write(JSON.stringify(await vm.runInContext("__run()", ctx))); })().catch(e => { console.error(e); process.exit(1); });
""")
        self.assertEqual(loads, [1, "testes"])

    def test_card_changed_while_the_panel_was_open_is_read_again_or_conflicts(self):
        """O quadro se atualiza sozinho, e o painel aberto não: a lista antiga não pode sair com a revisão nova."""
        reread, during = self.draft_page(r"""
const card = {id: "t1", tipo: "tarefa", titulo: "Card", coluna: "andamento", papel: "ativo"};
const version = (revision, links) => ({revision, body: "", resumo: {...card, revision}, data: {...card, links}});
const state = revision => ({hoje: "2026-12-23", rotulos: {}, colunas: [{id: "andamento", nome: "Em andamento", papel: "ativo"}], tarefas: [{...card, revision}]});
const old = ["https://exemplo.com/a"], fresh = [...old, "https://exemplo.com/agente"];
const addLink = async () => {
  const form = flatten(panel).filter(n => n.tag === "form").find(n => n.textContent.includes("Endereço do link") && n.textContent.includes("Adicionar ao rascunho"));
  inputs(form, "input")[0].value = "https://exemplo.com/pessoa";
  submit(form);
  const [change] = await vm.runInContext("draftChanges(app.rascunho, {})", ctx);
  return [change.revision, change.campos.links.length];
};
(async () => {
  ctx.state = state; ctx.served = version("r1", old);
  vm.runInContext("app.rascunho = emptyDraft(); app.editando = false; api = async () => structuredClone(served); app.estado = state('r1'); startEditing = () => { app.editando = true; reloadCard(); };", Object.assign(ctx, {structuredClone}));
  await vm.runInContext("openTask('t1')", ctx);
  ctx.served = version("r2", fresh);
  vm.runInContext("app.estado = state('r2')", ctx);
  flatten(panel).find(n => n.tag === "button" && n.textContent.trim() === "Editar").events.click();
  await new Promise(resolve => setTimeout(resolve, 20));
  const reread = await addLink();
  ctx.served = version("r2", fresh);
  vm.runInContext("app.rascunho = emptyDraft()", ctx);
  await vm.runInContext("openTask('t1', null, {recarga: true})", ctx);
  vm.runInContext("app.estado = state('r3')", ctx);
  process.stdout.write(JSON.stringify([reread, await addLink()]));
})().catch(e => { console.error(e); process.exit(1); });
""")
        self.assertEqual(reread, ["r2", 3])
        self.assertEqual(during[0], "r2")

    def test_renaming_or_replacing_a_crlf_attachment_does_not_rewrite_its_text(self):
        renamed, error, replaced = self.draft_page(r"""
ctx.saved = new Blob(["\ufeffnome;valor\r\nação;1\r\n"]);
ctx.detail = {revision: "r1", data: {id: "t1", anexos: [{id: "a", nome: "dados.csv", local: false, tamanho: 26}]}};
vm.runInContext("app.estado = {hoje: '2026-12-23'}; fetchAttachment = async () => saved;", ctx);
(async () => {
  const open = async () => {
    vm.runInContext("app.anexosRascunho = {}", ctx);
    const nodes = flatten({childNodes: vm.runInContext("taskMaterials(detail, true)", ctx)});
    const box = nodes.find(n => n.tag === "details" && n.textContent.includes("Substituir arquivo"));
    box.open = true;
    box.events.toggle();
    await new Promise(resolve => setTimeout(resolve, 20));
    return flatten(box).find(n => n.tag === "form");
  };
  const edit = () => vm.runInContext("app.anexosRascunho.t1?.edits.a", ctx);
  let form = await open();
  inputs(form, "input")[0].value = "novo.csv";
  submit(form);
  const renamed = Object.keys(edit());
  form = await open();
  inputs(form, "input")[1].files = [new Blob(["novo"])];
  submit(form);
  process.stdout.write(JSON.stringify([renamed, flatten(form).find(n => n.role === "status").textContent, edit()?.file?.size ?? null]));
})().catch(e => { console.error(e); process.exit(1); });
""")
        self.assertEqual((renamed, error, replaced), (["nome"], "", 4))

    def test_same_date_only_shows_parent(self):
        self.assertEqual(self.deadlines(self.task("epico", "2026-12-18"),
                                        self.task("historia", "2026-12-18", "epico")), ["epico"])

    def test_distinct_dates_and_unrelated_items_are_kept_and_sorted(self):
        self.assertEqual(self.deadlines(self.task("epico", "2026-12-18"),
                                        self.task("historia", "2026-12-10", "epico"),
                                        self.task("outro", "2026-12-18")), ["historia", "epico", "outro"])

    def test_child_without_date_does_not_duplicate_parent(self):
        self.assertEqual(self.deadlines(self.task("epico", "2026-12-18"),
                                        self.task("historia", pai="epico")), ["epico"])

    def test_three_levels_consolidate_and_keep_nearest_distinct_deadline(self):
        epic = self.task("epico", "2026-12-18")
        story = self.task("historia", "2026-12-18", "epico")
        task = self.task("tarefa", "2026-12-18", "historia")
        self.assertEqual(self.deadlines(epic, story, task), ["epico"])
        story["prazo"] = "2026-12-10"
        self.assertEqual(self.deadlines(epic, story, task), ["historia", "epico", "tarefa"])
        story["prazo"] = None
        self.assertEqual(self.deadlines(epic, story, task), ["epico"])

    def test_closed_or_missing_parent_does_not_hide_child(self):
        child = self.task("historia", "2026-12-18", "epico")
        for role in ("concluido", "arquivado"):
            with self.subTest(role=role):
                parent = self.task("epico", "2026-12-18")
                parent["papel"] = role
                self.assertEqual(self.deadlines(parent, child), ["historia"])
        self.assertEqual(self.deadlines(child), ["historia"])

    def test_filter_preserves_matching_child_when_parent_is_not_visible(self):
        tasks = [self.task("epico", "2026-12-18"), self.task("historia", "2026-12-18", "epico")]
        self.assertEqual(self.evaluate('app.busca = "historia"; deadlineTasks(filtered(tasks)).map(t => t.id)', tasks),
                         ["historia"])

    def test_levels_have_distinct_accessible_icons_even_when_closed(self):
        tasks = [self.task(level, nivel=level) for level in ("epico", "historia", "tarefa")]
        result = self.evaluate('tasks.map(t => { const n = stateIcon(t); return [n.innerHTML, n["aria-label"], n.role]; })', tasks)
        self.assertEqual(len({item[0] for item in result}), 3)
        self.assertEqual([item[1] for item in result], ["Épico · Em andamento", "História · Em andamento", "Tarefa · Em andamento"])
        self.assertTrue(all(item[2] == "img" for item in result))
        tasks[0]["papel"] = "concluido"
        self.assertEqual(self.evaluate('stateIcon(tasks[0]).innerHTML', tasks), result[0][0])
        self.assertIn("estado-fechado", self.evaluate('stateIcon(tasks[0]).className', tasks))

    def test_reminder_of_an_agent_on_another_machine_neither_counts_nor_warns(self):
        # #858: só o lembrete desta máquina conta no sino e gera aviso.
        reminders = [dict(id="lb-casa", texto="Casa", outra_maquina=True), dict(id="lb-aqui", texto="Aqui")]
        expression = """
            const found = {}, warned = [];
            document.getElementById = (id) => found[id] ||= {dataset: {}, classList: {toggle() {}}, prepend() {},
              addEventListener() {}, setAttribute() {}};
            showReminderToast = (message) => warned.push(message);
            postReminder = async (body) => { warned.push(body.ids); };
            app.lembretes = tasks;
            renderBell(); warnNewReminders();
            [found["sino-contador"].textContent, found["sino-contador"].hidden, warned]
        """
        self.assertEqual(self.evaluate(expression, reminders), ["1", False, [["lb-aqui"], "Novo lembrete: Aqui"]])
        self.assertEqual(self.evaluate(expression, reminders[:1])[1:], [True, []])

    def test_questions_keep_their_own_icon_and_legacy_tasks_get_a_task_icon(self):
        tasks = [dict(tipo="pergunta"), self.task("legada")]
        self.assertEqual(self.evaluate('stateIcon(tasks[0]).className', tasks), "icone estado-pergunta")
        self.assertEqual(self.evaluate('stateIcon(tasks[1])["aria-label"]', tasks), "Tarefa · Em andamento")


if __name__ == "__main__":
    unittest.main()
