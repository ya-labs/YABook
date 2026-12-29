"""Regras da tela Documentos (#1172), executadas no JS real."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parents[1] / "scripts/tasks_runtime/site"
SCRIPT = r'''
const fs = require("node:fs"), vm = require("node:vm");
const [site, expression] = process.argv.slice(1), saved = {};
const document = { querySelector() { return null; }, addEventListener() {}, createElement() { return { style: {}, setAttribute() {} }; } };
const context = vm.createContext({ document, window: { addEventListener() {} } });
for (const name of ["app.js", "documentos.js"]) vm.runInContext(fs.readFileSync(`${site}/${name}`, "utf8"), context);
vm.runInContext(`
  h = (tag, attrs, ...children) => ({ tag, attrs: attrs || {}, children: children.flat(9).filter(item => item !== null && item !== undefined && item !== false) });
  icon = agentIcon = () => null;
  var D = window.Documentos;
  var words = node => Array.isArray(node) ? node.map(words).join("") : node?.children ? words(node.children) : String(node ?? "");
  var all = (node, test) => Array.isArray(node) ? node.flatMap(item => all(item, test)) : node?.children ? [...(test(node) ? [node] : []), ...all(node.children, test)] : [];
  var now = Date.now(), at = days => Math.floor((now - days * 86400000) / 1000);
  app.estado = { colunas: [{ id: "andamento", nome: "Em andamento" }], tarefas: [{ id: "t1", numero: 12, titulo: "Trocar", coluna: "andamento" }] };
`, context);
process.stdout.write(JSON.stringify(vm.runInContext(expression, context)));
'''


@unittest.skipUnless(shutil.which("node"), "Node.js necessário para validar o site")
class DocumentosSiteTest(unittest.TestCase):
    def js(self, expression):
        result = subprocess.run(["node", "-e", SCRIPT, str(SITE), "(() => {%s})()" % expression], check=True, capture_output=True, text=True, encoding="utf-8")
        return json.loads(result.stdout)

    def test_card_mark_leaves_only_when_alone_at_the_end_or_in_parentheses(self):
        cases = {"Qual cor? @12": "Qual cor?", "Qual cor? @12.": "Qual cor?", "Qual cor? (@2)": "Qual cor?", "Qual cor (@2, @3)?": "Qual cor (@2, @3)?", "Qual cor? (@2 e @3).": "Qual cor?",
                 "Ver com a @2, @3.": "Ver com a @2, @3.", "Ver a @2 e @3": "Ver a @2 e @3", "Falar com ana@2": "Falar com ana@2", "A @2 muda?": "A @2 muda?", "@2": "@2", "(@2)": "(@2)"}
        self.assertEqual(self.js("return %s.map(D.semCard);" % json.dumps(list(cases))), list(cases.values()))

    def test_changed_shows_five_pages_and_at_most_two_of_the_same_folder(self):
        result = self.js("""
            const page = (caminho, days, more) => ({ caminho, titulo: caminho, alterada: at(days), ...more });
            const pages = [...Array.from({ length: 9 }, (_, n) => page(`loja/nota-${n}.md`, 0)), page("loja/fixada.md", 6), page("horta/a.md", 1), page("horta/b.md", 2),
              page("horta/plano-c.md", 5), page("casa/d.md", 3), page("casa/velha.md", 30)];
            const { alto, resto } = D.mudancas(pages, { "loja/fixada.md": 1 }, now), none = D.mudancas([page("casa/velha.md", 30)], {}, now);
            const many = D.mudancas(Array.from({ length: 40 }, (_, n) => page(`p${n}/x.md`, 1)), {}, now);
            return [alto.map(p => p.caminho), resto.length, resto.some(p => p.caminho === "casa/velha.md"), none.alto.length, many.alto.length + many.resto.length];
        """)
        self.assertEqual(result, [["loja/fixada.md", "horta/plano-c.md", "loja/nota-0.md", "horta/a.md", "casa/d.md"], 9, False, 0, 15])

    def test_developer_is_a_role_and_shows_as_projects_only_once(self):
        result = self.js("""
            const lista = { paginas: ["README.md", "desenvolvimento/a.md", "loja/a.md", "organizacao/a.md", "ideias/a.md", "aprender/a.md", "sem-dono/a.md"].map(caminho => ({ caminho })),
              frentes: { loja: { id: "loja", nome: "+Loja", frase: "Vende." }, vitrine: { id: "loja", nome: "+Loja", frase: "Vende." }, desenvolvedor: { id: "desenvolvedor", nome: "+Desenvolvedor", frase: "Antiga." },
                projetos: { id: "projetos", nome: "+Projetos", frase: "Obras." }, vazia: { id: "vazia", nome: "+Vazia" } } };
            return D.lugaresDe(lista).map(l => [l.id, l.nome, l.frase, !!l.solto, !!l.oculto]);
        """)
        self.assertEqual(result, [["loja", "Loja", "Vende.", False, False], ["desenvolvimento", "Projetos", "Obras.", False, False], ["organizacao", "Organização", "", True, False],
                                  ["ideias", "Ideias", "", True, False], ["aprender", "Para aprender", "", True, True], ["sem-dono", "Sem dono", "", True, False], ["", "Geral", "", True, False]])

    def test_plans_and_subjects_follow_the_index_and_then_the_name(self):
        result = self.js("""
            const pages = [{ caminho: "loja/README.md", titulo: "Loja" }, { caminho: "loja/plano-da-vitrine.md", titulo: "Plano da vitrine" }, { caminho: "loja/estudo-de-cores.md", titulo: "Cores" },
              { caminho: "loja/x.md", titulo: "X", grupo: "Especial" }, { caminho: "loja/y.md", titulo: "Y", tipo: "Plano" }, { caminho: "loja/plano-z.md", titulo: "Z", tipo: "Regra" }].map(p => ({ alterada: 1, ...p }));
            return [pages.filter(D.ehPlano).map(p => p.titulo), D.porAssunto(pages, ["Especial"]).map(([name, list]) => [name, list.length])];
        """)
        self.assertEqual(result, [["Plano da vitrine", "Y"], [["Especial", 1], ["Planos", 2], ["Estudos", 1], ["Outros", 2]]])

    def test_old_addresses_open_and_a_bad_one_does_not_break(self):
        result = self.js("""return ["#documentos/pagina/loja%2FREADME.md", "#documentos/pagina/a.md/em-aberto", "#documentos/area/loja", "#documentos/pagina/%", "#documentos/outra/x", "#documentos"].map(D.rotaDe);""")
        self.assertEqual(result, [dict(tipo="pagina", alvo="loja/README.md"), dict(tipo="pagina", alvo="a.md", secao="em-aberto"), dict(tipo="area", alvo="loja"), {}, {}, {}])

    def test_text_opens_inner_links_and_cards_and_never_runs_html(self):
        result = self.js(r"""
            const paths = new Set(["README.md", "loja/README.md", "loja/plano-da-vitrine.md", "loja/estudo-de-cores.md"]);
            const read = text => D.lerTexto(text, "loja/plano-da-vitrine.md", paths);
            const where = text => { const node = read(text)[0].children[0]; return node.attrs.href || node.attrs.title; };
            const links = ["[a](estudo-de-cores.md#Tons-frios)", "[a](../README.md)", "[a](../loja)", "[a](#ordem)", "[a](../../fora.md)", "[a](/etc/passwd.md)",
              "[a](javascript:alert)", "[a](data:text/html,x)", "[a](sumiu.md)", "[a](planta.png)", "[a](https://exemplo.com)", "[a](%E0%A4%A)", "[a](C:/x/YABook-docs-teste/loja/README.md)"].map(where);
            const page = read("# Título\n\n<!-- nota -->**Card @12** e `@12`, a@12, @34\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n\n```\n<!-- fica -->\n```\n\n[ver @12](README.md)");
            const outside = markdown("@12 [a](README.md)");
            return { links, text: words(page), tags: [...new Set(all(page, () => true).map(node => node.tag))].sort(), cards: all(page, node => node.attrs["data-tarefa"]).length,
              handlers: all(page, node => Object.keys(node.attrs).some(key => key.startsWith("on"))).length, outside: [words(outside), all(outside, node => node.tag !== "p").length] };
        """)
        inside = "#documentos/pagina/loja%2F"
        self.assertEqual(result["links"], [inside + "estudo-de-cores.md/tons-frios", "#documentos/pagina/README.md", inside + "README.md", inside + "plano-da-vitrine.md/ordem", "Fica fora do Docs",
                                           "Fica fora do Docs", "Fica fora do Docs", "Fica fora do Docs", "Página não encontrada", "Este tipo de arquivo não abre nesta tela", "https://exemplo.com",
                                           "Endereço inválido", inside + "README.md"])
        self.assertEqual(result["text"], "Card @12Em andamento e @12, a@12, @34<script>alert(1)</script><img src=x onerror=alert(1)><!-- fica -->ver @12")
        self.assertEqual((result["tags"], result["cards"], result["handlers"]), (["a", "button", "code", "p", "pre", "span", "strong"], 1, 0))
        self.assertEqual(result["outside"], ["@12 [a](README.md)", 0])  # fora do Docs nada muda


if __name__ == "__main__":
    unittest.main()
