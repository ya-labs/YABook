// Tela Documentos do Tasks (#974, #1172): acha e lê as páginas do Docs deste computador, sem editar.
// A lista vem do servidor sem o texto; o texto, só da página aberta. HTML escrito numa página vira texto: aqui nada é executado.
"use strict";

(() => {
  const DIA = 86400000, FRESCA = 30000, GUARDADAS = 40, BUSCAS = 20;
  const CABE = 5, POUCAS = 10, PARTES = 8, SEMANA = 7, MUDOU = 5, MUDOU_TODAS = 15, PERGUNTAS = 3, ACHADOS = 12, CITADAS = 6;

  // Desenhos ---------------------------------------------------------------------
  const LIVRO = '<path d="M12 6.500C10 5 7 4.500 3.500 4.500v13c3.500 0 6.500.500 8.500 2 2-1.500 5-2 8.500-2v-13c-3.500 0-6.500.500-8.500 2zM12 6.500v13"/>';
  const I = {
    seta: '<path d="M9 6l6 6-6 6"/>', volta: '<path d="M15 5l-7 7 7 7"/>', ler: '<path d="M5 12h14M13 6l6 6-6 6"/>', relogio: '<circle cx="12" cy="12" r="8.500"/><path d="M12 7.500V12l3 2"/>',
    pausa: '<path d="M8.500 5.500v13M15.500 5.500v13"/>', alfinete: '<path d="M9 4h6l-1 6 3 3H7l3-3zM12 13v7"/>', tarefa: '<path d="M4 4h16v16H4zM8 12l3 3 5-6"/>', lista: '<path d="M4 6h16M4 12h16M4 18h10"/>',
    pagina: '<path d="M5 3h9l5 5v13H5zM14 3v5h5M9 13h6M9 17h6"/>', Plano: '<path d="M5.500 21V4H18l-3 4.200 3 4.300H5.500"/>', Regra: '<path d="M12 3l7.500 3v6c0 4.500-3 7.500-7.500 9-4.500-1.500-7.500-4.500-7.500-9V6z"/>',
    "Como funciona": '<path d="M4 4.500h6.500V11H4zM13.500 13H20v6.500h-6.500zM10.500 7.700h4.300a2 2 0 0 1 2 2V13"/>', Estudo: LIVRO,
    Ideia: '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.500 10.900c.600.500 1 1.200 1 2.100h5c0-.900.400-1.600 1-2.100A6 6 0 0 0 12 3z"/>', Registro: '<path d="M5 5h14v15H5zM5 10h14M9 3v4M15 3v4"/>',
  };
  const svg = (desenho, classe) => {
    const caixa = document.createElement("span");
    caixa.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"${classe ? ` class="${classe}"` : ""}>${desenho}</svg>`;  // só desenhos daqui de cima, nunca texto de página
    return caixa.firstChild;
  };
  const TIPOS = Object.fromEntries(["Plano", "Regra", "Como funciona", "Estudo", "Ideia", "Registro"].map((nome) => [docPlain(nome), nome]));
  // Situação: desenho e palavra juntos, para não depender só da cor. A ordem é a do filtro.
  const VALE = "vale hoje", PLANEJA = "em planejamento", PARTE = "vale em parte", PASSADO = "passado";
  const SIT = { [VALE]: ["s-vale", '<circle cx="12" cy="12" r="9"/><path d="M8 12.300l2.800 2.800L16 9.500"/>'], [PLANEJA]: ["s-plan", '<circle cx="12" cy="12" r="9" stroke-dasharray="3.700 3.370"/>'],
    [PARTE]: ["s-parte", '<circle cx="12" cy="12" r="9"/><path class="cheio" d="M12 3a9 9 0 0 1 0 18z"/>'], [PASSADO]: ["s-pass", '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>'] };
  const ORDEM = { [VALE]: 0, [PLANEJA]: 1, [PARTE]: 2, "": 3, [PASSADO]: 4 };

  // Páginas ----------------------------------------------------------------------
  const NOMES = { aprender: "Para aprender", desenvolvimento: "Projetos", organizacao: "Organização", ideias: "Ideias", "": "Geral" };
  const pasta = (caminho) => caminho.includes("/") ? caminho.split("/")[0] : "";
  const nomeDaPasta = (area) => { const nome = area.replace(/-/g, " "); return NOMES[area] ?? nome[0].toUpperCase() + nome.slice(1); };
  const tipoDe = (p) => TIPOS[docPlain(p.tipo || "")] || "";
  const sitDe = (p) => { const nome = docPlain(p.situacao || ""); return SIT[nome] ? nome : ""; };
  const endereco = (caminho, secao) => "#documentos/pagina/" + encodeURIComponent(caminho) + (secao ? "/" + encodeURIComponent(secao) : "");
  function rotaDe(hash) {
    try {
      const [, tipo, alvo, secao] = hash.replace(/^#/, "").split("/").map(decodeURIComponent);
      return ["pagina", "area"].includes(tipo) && alvo ? { tipo, alvo, secao } : {};
    } catch (error) { return {}; }  // endereço digitado com % solto
  }

  // Assunto: o do índice do Docs; sem ele, pelo nome do arquivo e pelo título.
  const RESTO = "Outros", ASSUNTOS = ["Papéis e regras", "Trabalho e chamados", "Planos", "Estudos", "Testes e custos", "Anotações"];
  function assuntoDe({ caminho, titulo, grupo }) {
    if (grupo) return grupo;
    const nome = docPlain(caminho.slice(caminho.indexOf("/") + 1).replace(/\.md$/i, "").replace(/README$/, "")), alto = docPlain(titulo);
    if (/(^|\/)(rascunho|ideia-|registro|recado|relatorio|resumo|noite|conversa-de|caderno|feedback)|hipotese|observador|reuniao|reunioes/.test(nome)) return "Anotações";
    if (/(^|-)(trabalho|chamados?|central)(-|$)/.test(nome) && !/^(plano|proposta|site|teste)/.test(nome)) return "Trabalho e chamados";
    if (/^(papel|papeis|regra|comportamento|cadastro|equipe|orquestrador|estrutura)/.test(nome)) return "Papéis e regras";
    if (/^plano\b/.test(alto) || /^(plano|proposta|fila|semana|segunda|roteiro|planejamento|versao|checklist|pendencia|organizar|ajuste)/.test(nome)) return "Planos";
    if (/^(teste|prova|gasto|custo|placar|resultado|eficiencia|falha|entrega|por-que)/.test(nome)) return "Testes e custos";
    if (/estudo|pesquisa|analise|levantamento|referencia|critic|tendencia|leitura|parecer|revisao|sugest|expansao/.test(nome)) return "Estudos";
    return RESTO;
  }
  const ehPlano = (p) => tipoDe(p) === "Plano" || (!p.tipo && assuntoDe(p) === "Planos");
  // [assunto, páginas]: os do índice na ordem dele, depois os de sempre; "Outros" fecha.
  function porAssunto(paginas, ordem = []) {
    const nomes = new Set([...ordem, ...ASSUNTOS, ...paginas.map(assuntoDe)]);
    nomes.delete(RESTO);
    return [...nomes, RESTO].map((nome) => [nome, paginas.filter((p) => assuntoDe(p) === nome).sort((a, b) => b.alterada - a.alterada)]).filter(([, lista]) => lista.length);
  }
  const emOrdem = (planos) => [...planos].sort((a, b) => ORDEM[sitDe(a)] - ORDEM[sitDe(b)] || b.alterada - a.alterada);

  function diasDe(segundos, agora = Date.now()) {
    const meia = new Date(agora);
    meia.setHours(0, 0, 0, 0);
    return Math.max(0, Math.ceil((meia - segundos * 1000) / DIA));
  }
  const quando = (segundos) => { const n = diasDe(segundos); return n === 0 ? "hoje" : n === 1 ? "ontem" : n < 31 ? `há ${n} dias` : n < 61 ? "há 1 mês" : `há ${Math.floor(n / 30)} meses`; };

  // Onde cada página mora: as frentes na ordem do servidor e, no fim, as pastas sem frente. "Desenvolvedor" é cargo; a frente dele chama Projetos.
  function lugaresDe(lista) {
    const areas = new Set(lista.paginas.map((p) => pasta(p.caminho))), frentes = new Map(), achados = new Map();
    for (const [nome, face] of Object.entries(lista.frentes || {})) {
      const id = face.id ?? nome;
      if (!frentes.has(id)) frentes.set(id, { face, nomes: [id] });
      frentes.get(id).nomes.push(nome);
    }
    for (const { face, nomes } of frentes.values()) {
      const projetos = nomes.some((nome) => ["projetos", "desenvolvedor", "desenvolvimento"].includes(nome));
      const id = projetos ? "desenvolvimento" : nomes.find((nome) => areas.has(nome)) ?? nomes[0], antes = achados.get(id);
      if (!areas.has(id) && !face.frase || antes && !nomes.includes("projetos")) continue;
      achados.set(id, { id, nome: projetos ? "Projetos" : face.nome.replace(/^\+/, ""), frase: face.frase || antes?.frase || "", face: { ...face, papel: "coordenador", ...(projetos ? { nome: "Desenvolvedor" } : {}) } });
    }
    const primeiro = ["organizacao", "ideias"], vez = (area) => (primeiro.indexOf(area) + 1 || (area ? 3 : 4));
    const soltas = [...areas].filter((area) => !achados.has(area)).sort((a, b) => vez(a) - vez(b) || a.localeCompare(b));
    return [...achados.values(), ...soltas.map((area) => ({ id: area, nome: nomeDaPasta(area), frase: "", solto: true, oculto: area === "aprender" }))];
  }

  // O que mudou nos últimos sete dias. Fixados e planos vêm antes; nas cinco primeiras, no máximo duas por pasta.
  function mudancas(paginas, fixas, agora = Date.now()) {
    const todas = paginas.filter((p) => diasDe(p.alterada, agora) <= SEMANA).sort((a, b) => !!fixas[b.caminho] - !!fixas[a.caminho] || ehPlano(b) - ehPlano(a) || b.alterada - a.alterada);
    const conta = {}, alto = todas.filter((p) => { const area = pasta(p.caminho); return (conta[area] = (conta[area] || 0) + 1) < 3; }).slice(0, MUDOU);
    return { alto, resto: todas.filter((p) => !alto.includes(p)).slice(0, MUDOU_TODAS - alto.length) };
  }

  // Texto da página --------------------------------------------------------------
  // Comentário sai, e a seção marcada à mão (<a id="...">) vira ponto de chegada; trecho de código fica como está.
  const HTML = /(^[ \t>]*(`{3,}|~{3,})[\s\S]*?(?:^[ \t>]*\2[^\n]*$|$(?![\s\S]))|`[^`\n]+`)|<!--[\s\S]*?-->|<a\s+(?:id|name)=["']([\w-]+)["']\s*>(?:<\/a>)?/gm;
  // O título já está no alto da tela; os metadados antes dele ficam.
  const fonte = (texto) => texto.replace(HTML, (_, codigo, cerca, id) => codigo ?? (id ? `\u0001${id}\u0002` : "")).replace(/^(---[ \t]*\r?\n[\s\S]*?\n(?:---|\.\.\.)[ \t]*\r?\n)?\s*# .*(?:\n|$)/, "$1");

  // Só abre o que existe dentro do Docs. O resto aparece como texto, com o motivo.
  function ligacao(conteudo, href, de, caminhos) {
    if (/^https?:\/\//i.test(href)) return h("a", { href, target: "_blank", rel: "noopener noreferrer" }, conteudo);
    const parado = (motivo) => h("span", { class: "doc-parado", title: motivo }, conteudo);
    const local = href.match(/^(?:file:\/+)?[a-z]:[\\/].*?YABook-docs-[\w.-]+[\\/](.*)$/i);
    if (local) href = "../".repeat(de.split("/").length - 1) + local[1].replace(/\\/g, "/");
    if (/^[a-z][a-z0-9+.-]*:|^[/\\]/i.test(href)) return parado("Fica fora do Docs");
    let caminho, secao;
    try { [caminho, secao] = href.replace(/^<|>$/g, "").split("#").map(decodeURIComponent); } catch (error) { return parado("Endereço inválido"); }
    const pastas = de.split("/").slice(0, -1);
    for (const parte of caminho.split("/")) {
      if (parte === "..") { if (!pastas.length) return parado("Fica fora do Docs"); pastas.pop(); } else if (parte && parte !== ".") pastas.push(parte);
    }
    let alvo = caminho ? pastas.join("/") : de;
    const inicio = (alvo ? alvo + "/" : "") + "README.md";
    if (!caminhos.has(alvo) && caminhos.has(inicio)) alvo = inicio;
    return caminhos.has(alvo) ? h("a", leva(alvo, secao && docSlug(secao)), conteudo)
      : parado(/\.(?!md$)\w+$/i.test(alvo) ? "Este tipo de arquivo não abre nesta tela" : "Página não encontrada");
  }
  const leva = (caminho, secao) => ({ href: endereco(caminho, secao), "data-ler": caminho, "data-parte": secao || null });

  // `@N` com a situação de agora no Tasks; número que não é de um card continua como texto.
  const cards = () => app.estado?.tarefas || [];  // a tela não espera o quadro: sem ele, `@N` fica como texto por um instante
  const cardDe = (id) => cards().find((item) => item.id === id);
  function citados(texto) {
    return texto.split(/(?<![\p{L}\p{N}_.@/])@(\d+)(?![\p{L}\p{N}_])/u).map((parte, n) => {
      if (n % 2 === 0) return parte;
      const card = cards().find((item) => item.numero === Number(parte));
      return card ? h("button", { type: "button", class: "doc-tarefa", "data-tarefa": card.id, title: card.titulo }, "@" + card.numero, h("span", { "data-estado": card.id }, columnName(card.coluna))) : "@" + parte;
    });
  }
  const lerTexto = (texto, de, caminhos) => withDocText({ cards: citados, link: (conteudo, href) => ligacao(conteudo, href, de, caminhos) }, () => markdown(fonte(texto)));

  const TITULO = /^H[3-6]$/;
  // O corpo da página com as partes em h3 e os subtítulos em h4, seja qual for o nível usado no texto. `ids`: só na leitura.
  function corpoDe(pagina, caminhos, ids) {
    const corpo = h("div", { class: "doc-texto markdown" }, lerTexto(pagina.texto, pagina.caminho, caminhos));
    const visita = document.createTreeWalker(corpo, NodeFilter.SHOW_TEXT), marcas = [];
    while (visita.nextNode()) if (visita.currentNode.data.includes("\u0001")) marcas.push(visita.currentNode);
    for (const no of marcas) no.replaceWith(...no.data.split(/\u0001([\w-]+)\u0002/).map((parte, n) => n % 2 ? (ids ? h("span", { id: "doc-s-" + docSlug(parte) }) : "") : parte));
    const titulos = [...corpo.children].filter((no) => TITULO.test(no.tagName)), sobe = Math.min(...titulos.map((no) => Number(no.tagName[1]))) - 3, vistos = {}, secoes = [];
    for (const no of titulos) {
      const nivel = Number(no.tagName[1]) - sobe, novo = h("h" + nivel, {}, [...no.childNodes]), texto = semEstado(novo), nome = docSlug(texto);
      no.replaceWith(novo);
      vistos[nome] = (vistos[nome] ?? -1) + 1;
      const id = nome + (vistos[nome] ? "-" + vistos[nome] : "");
      if (ids) novo.id = "doc-s-" + id;
      secoes.push({ id, texto, nivel, no: novo });
    }
    return { corpo, secoes };
  }
  // A situação do card citado não entra no nome da parte nem na frase dela.
  const semEstado = (no) => { const copia = no.cloneNode(true); copia.querySelectorAll("[data-estado], ul, ol").forEach((item) => item.remove()); return copia.textContent.replace(/\s+/g, " ").trim(); };
  function fraseDe(nos) {
    for (const no of nos) {
      const alvo = no.matches("p") ? no : no.matches("ul, ol, blockquote") ? no.querySelector("li, p") : null, texto = alvo && semEstado(alvo);
      if (texto) return texto.split(/(?<=[.!?])\s/)[0];
    }
    return nos.some((no) => no.matches(".documento-tabela")) ? "Tabela" : nos.some((no) => no.matches("pre")) ? "Código" : "";
  }
  function partesDe(pagina, caminhos) {
    const { corpo, secoes } = corpoDe(pagina, caminhos, false), altos = new Map(secoes.filter((s) => s.nivel === 3).map((s) => [s.no, s])), partes = [];
    for (const no of [...corpo.children]) {
      const alto = altos.get(no);
      if (alto) { partes.push({ titulo: alto.texto, nos: [] }); no.remove(); } else {
        if (!partes.length) partes.push({ titulo: "Começo", nos: [] });
        partes.at(-1).nos.push(no);
      }
    }
    return partes.map((parte) => ({ ...parte, frase: fraseDe(parte.nos) }));
  }

  // Dados ------------------------------------------------------------------------
  const D = { lista: null, texto: "", versao: 0, lida: 0, erro: null, lendo: null, paginas: new Map(), buscas: new Map(), porCaminho: new Map(), lugares: [] };
  const caminhosDe = (pagina) => new Set([...D.porCaminho.keys(), ...(pagina?.fora_da_lista || [])]);
  const lugar = (area) => D.lugares.find((l) => l.id === area) || { id: area, nome: nomeDaPasta(area), frase: "", solto: true };
  // O título escolhido no índice do Docs vale no lugar do da página; a data no fim dele repete a data da página.
  const semData = (titulo) => titulo.replace(/\s*[(,—]\s*(?:[^()]*?,\s*)?\d{1,2}\/\d{1,2}(?:\/\d{4})?\)?$/, "") || titulo;
  const tituloDe = (p) => semData(p.nome || (/^[^/]+\/README\.md$/.test(p.caminho) ? "Início de " + lugar(pasta(p.caminho)).nome : p.titulo));

  function lerLista() {
    return D.lendo ||= chatRequest("/api/docs").then((lista) => {
      const texto = JSON.stringify(lista);
      D.erro = null;
      if (texto === D.texto) return;
      Object.assign(D, { texto, lista, versao: D.versao + 1, porCaminho: new Map((lista.paginas || []).map((p) => [p.caminho, p])), lugares: lista.ligado ? lugaresDe(lista) : [] });
      D.buscas.clear();
      for (const pagina of D.paginas.values()) pagina.corpo = pagina.partes = null;  // o que cada link abre depende da lista
    }, (error) => { D.erro = error; }).finally(() => { D.lida = Date.now(); D.lendo = null; if (dentro) { conferir(); desenhar(); } });
  }

  // O texto fica guardado enquanto a data da página não muda; página fora da lista não tem data ali e é relida.
  async function pedirPagina(caminho, denovo) {
    const p = D.porCaminho.get(caminho), antes = D.paginas.get(caminho);
    if (antes?.lendo || !denovo && antes && (antes.falha ? Date.now() - antes.lida < 5000 : p ? antes.alterada === p.alterada : Date.now() - antes.lida < FRESCA)) return;
    const guarda = (novo) => { D.paginas.delete(caminho); D.paginas.set(caminho, { ...novo, lida: Date.now() }); while (D.paginas.size > GUARDADAS) D.paginas.delete(D.paginas.keys().next().value); };
    if (antes) antes.lendo = true; else D.paginas.set(caminho, { lendo: true });
    try {
      const pagina = await chatRequest("/api/docs/pagina?" + new URLSearchParams({ caminho }));
      if (antes && antes.texto === pagina.texto && antes.titulo === pagina.titulo) guarda({ ...antes, ...pagina, falha: null, lendo: false }); else guarda(pagina);
    } catch (error) {
      guarda(/não encontrad/i.test(error.message) ? { falha: "sumiu" } : /inválida/i.test(error.message) ? { falha: "invalido" } : antes?.texto !== undefined ? { ...antes, lendo: false } : { falha: "leitura" });
    }
    if (dentro) desenhar();
  }

  const palavrasDe = (busca) => busca.trim();
  async function buscar(busca) {
    const q = palavrasDe(busca);
    if (D.buscas.has(q)) return D.buscas.get(q);
    let achados;
    try { achados = await chatRequest("/api/docs/busca?" + new URLSearchParams({ q })); } catch (error) { achados = { falhou: true }; }
    if (!achados.falhou) { D.buscas.set(q, achados); while (D.buscas.size > BUSCAS) D.buscas.delete(D.buscas.keys().next().value); }
    if (dentro && palavrasDe(E.busca) === q) { D.achados = achados; desenhar(); }
    return achados;
  }

  // O que falta ler para a tela de agora.
  function conferir() {
    if (!D.lista || D.erro || Date.now() - D.lida > FRESCA) if (!D.erro || Date.now() - D.lida > 5000) lerLista();
    if (!D.lista?.ligado) return;
    if (E.trilha.length) pedirPagina(E.trilha.at(-1).c);
    else if (buscando()) { D.achados = D.buscas.get(palavrasDe(E.busca)) || D.achados; buscar(E.busca); } else if (E.item) pedirPagina(E.item);
  }

  // Fixados: neste navegador, no mesmo lugar de sempre.
  function uso() { try { return JSON.parse(pref("documentos.uso", "null")) || {}; } catch (error) { return {}; } }
  const fixas = () => { const lidas = uso().fixas; return lidas && typeof lidas === "object" ? lidas : {}; };
  function fixar(caminho) {
    const novas = { ...fixas() };
    if (novas[caminho]) delete novas[caminho]; else novas[caminho] = Date.now();
    setPref("documentos.uso", JSON.stringify({ ...uso(), fixas: novas }));
  }

  // Estado e histórico -----------------------------------------------------------
  // Cada passo é uma entrada do histórico, com o estado inteiro: o Voltar do navegador e o da tela fazem a mesma coisa.
  // `trilha` guarda os documentos do caminho ({c: caminho, p: posição em que abriu}); `origem`, a tela de onde a pessoa veio.
  let E = null, dentro = false, tela = null, marcada = null, aoVoltar = null, relogioRolagem = 0, porChegar = false, desenhado = "", pedida = "", apertado = false, adiado = null;
  const novoId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  const inicio = () => ({ id: novoId(), pos: 0, aba: "frentes", frente: null, item: null, assunto: null, mais: null, filtro: "", busca: "", origem: null, trilha: [], parte: "", y: 0, foco: null });
  const buscando = () => palavrasDe(E.busca).length > 1;
  const rolo = () => document.getElementById("conteudo"), campo = () => document.getElementById("filtro");
  const $ = (seletor) => tela.querySelector(seletor), $$ = (seletor) => [...tela.querySelectorAll(seletor)];
  const enderecoDe = () => E.trilha.length ? endereco(E.trilha.at(-1).c, E.parte) : "#documentos";
  // O nome vem sempre da lista de agora: guardado no histórico, o título continuaria à vista depois de a página ser escondida.
  const nomeDoPasso = (passo) => { const p = D.porCaminho.get(passo.c) || passo === E.trilha.at(-1) && D.paginas.get(passo.c); return p?.titulo ? tituloDe(p) : "Documento"; };
  const nomeDoArquivo = (caminho) => caminho.split("/").pop().replace(/\.md$/i, "").replace(/-/g, " ");

  function guardar(rolar = true) {
    clearTimeout(relogioRolagem);
    if (!dentro || history.state?.documentos?.id !== E.id) return;  // a pessoa já está em outra entrada
    if (rolar && !porChegar) E.y = rolo().scrollTop;
    history.replaceState({ ...history.state, documentos: E }, "");
  }
  function escreverBusca() { clearTimeout(app.buscaTimer); app.busca = E.busca; if (campo().value !== E.busca) campo().value = E.busca; }

  function ir(novo, foco) {
    E.foco = chaveDe(document.activeElement);
    guardar();
    E = { ...E, parte: "", ...novo, id: novoId(), pos: E.pos + 1, y: 0, foco: null };
    if (novo.abre) { E.trilha = [...E.trilha, { c: novo.abre, p: E.pos }]; E.busca = ""; }
    delete E.abre;
    history.pushState({ documentos: E }, "", enderecoDe());
    escreverBusca();
    chegar(foco);
  }
  // Entrada nova na tela, por passo daqui, pelo Voltar ou por endereço: desenha e põe a rolagem no lugar quando o texto estiver pronto.
  function chegar(foco) {
    pedida = E.parte;
    porChegar = true;
    conferir();
    desenhar(foco);
  }

  const ORIGENS = { mapa: "Mapa", perguntas: "Decisões", agentes: "Agentes" };
  function entrar(salvo, era) {
    const rota = rotaDe(location.hash), antes = era ? E : null;
    if (salvo) {
      E = { ...inicio(), ...salvo, trilha: (salvo.trilha || []).map(({ c, p }) => ({ c, p })) };  // a versão antiga guardava também o título
      history.replaceState({ ...history.state, documentos: E }, "");
    } else {
      E = { ...inicio(), pos: antes ? antes.pos + 1 : 0 };
      if (rota.tipo === "pagina") {
        const passo = { c: rota.alvo, p: E.pos }, mesma = antes?.trilha.at(-1)?.c === rota.alvo;
        const de = !antes && marcada ? marcada : { nome: antes ? null : ORIGENS[app.viewAntes] };
        E = { ...(antes || E), id: E.id, pos: E.pos, y: 0, foco: null, busca: "", parte: rota.secao || "", trilha: mesma ? antes.trilha : [...(antes?.trilha || []), passo],
          origem: antes ? antes.origem : de.nome ? { nome: de.nome, tarefa: de.tarefa || null } : null };
      } else if (rota.tipo === "area") Object.assign(E, rota.alvo === "aprender" ? { aba: "estudos" } : { frente: rota.alvo });
      if (!E.trilha.length && !antes) E.busca = app.busca || "";  // a busca trazida de outra tela continua
      history.replaceState({ ...history.state, documentos: E }, "");
    }
    marcada = null;
    escreverBusca();
    const volta = salvo && E.foco;
    chegar(E.trilha.length ? "titulo" : volta || null);
  }

  // Volta ao passo `n` do caminho; -1 é de onde a pessoa veio.
  function voltarA(n) {
    const alvo = E.trilha[n + 1].p - 1;
    if (n < 0 && E.origem) { aoVoltar = E.origem.tarefa; return history.go(alvo - E.pos); }
    if (alvo < 0) return ir({ trilha: [], origem: null });  // aberto direto pelo endereço: não há entrada anterior desta tela
    history.go(alvo - E.pos);
  }

  function digitou(busca) {
    if (E.trilha.length) return ir({ trilha: [], origem: null, busca });
    E.busca = busca;
    rolo().scrollTop = 0;
    conferir();
    desenhar();
    guardar();
  }

  // Peças ------------------------------------------------------------------------
  const icone = (l, lado) => l.solto ? h("span", { class: "doc-solto", style: `--l:${lado}px` }, svg(l.id === "aprender" ? LIVRO : l.id === "ideias" ? I.Ideia : l.id === "organizacao" ? I.lista : I.pagina)) : agentIcon(l.face, lado);
  const situacao = (p, sozinha) => { const s = sitDe(p); return s ? h("span", { class: "doc-sit " + SIT[s][0] }, sozinha ? null : svg(SIT[s][1]), s) : null; };
  const etiqueta = (p) => tipoDe(p) ? h("span", { class: "doc-tipo" }, tipoDe(p)) : null;
  const mudou = (p) => h("span", { class: "doc-mudou" }, "Mudou " + quando(p.alterada));
  const verMais = (chave, ...conteudo) => h("details", { class: "doc-mais", "data-d": chave }, h("summary", {}, "Ver mais"), conteudo);
  const botao = (classe, chave, dados, ...conteudo) => h("button", { type: "button", class: classe, "data-k": chave, ...dados }, conteudo);
  const aviso = (titulo, texto, ...resto) => h("div", { class: "doc-aviso" }, h("h2", {}, titulo), h("p", {}, texto), resto);
  const tarefaBotao = (card) => botao("doc-contorno", "tarefa:" + card.id, { "data-tarefa": card.id, title: card.titulo }, svg(I.tarefa), "Abrir a tarefa @" + card.numero);
  const realce = (texto) => D.marca ? texto.split(D.marca).map((parte, n) => n % 2 ? h("mark", {}, parte) : parte) : texto;
  const LETRAS = { a: "[aáàâã]", e: "[eéê]", i: "[ií]", o: "[oóôõ]", u: "[uúü]", c: "[cç]" };
  const marcaDe = (palavras) => palavras?.length ? new RegExp(`(?<![\\p{L}\\p{N}])(${palavras.map((p) => [...p].map((c) => LETRAS[c] || c.replace(/[^\p{L}\p{N}]/gu, "\\$&")).join("")).join("|")})`, "giu") : null;

  // Uma linha de documento: abre no lugar ou, com `ler`, leva à leitura.
  function linha(p, { plano, onde, ler, semTipo, trecho, parte } = {}) {
    const aberto = !ler && E.item === p.caminho, l = lugar(pasta(p.caminho)), sit = sitDe(p), desenhada = plano && sit;
    const conteudo = [onde ? icone(l, 34) : h("span", { class: "doc-marca" + (desenhada ? " " + SIT[sit][0] : "") }, svg(desenhada ? SIT[sit][1] : I[tipoDe(p)] || (plano ? I.Plano : I.pagina))),
      h("span", { class: "doc-nome" }, h("b", {}, ler ? realce(tituloDe(p)) : tituloDe(p)), h("small", {}, trecho ? realce(trecho) : p.resumo ? (ler ? realce(p.resumo) : p.resumo) : "Sem resumo")),
      h("span", { class: "doc-tags" }, onde ? h("span", { class: "doc-onde" }, l.nome) : null, plano || semTipo ? null : etiqueta(p), situacao(p, desenhada)), h("span", { class: "doc-seta" }, svg(ler ? I.ler : I.seta))];
    return h("li", { class: "doc-item" + (aberto ? " aberto" : "") }, ler ? h("a", { class: "doc-linha", "data-k": "achado:" + p.caminho, ...leva(p.caminho, parte) }, conteudo)
      : botao("doc-linha", "item:" + p.caminho, { "data-item": p.caminho, "aria-expanded": String(aberto) }, conteudo), aberto ? dentroDe(p) : null);
  }
  function dentroDe(p) {
    const pagina = D.paginas.get(p.caminho), pronta = pagina?.texto !== undefined;
    if (pronta && !pagina.partes) pagina.partes = partesDe(pagina, caminhosDe(pagina));
    const card = pronta && cardsDe(pagina.partes.flatMap((parte) => parte.nos))[0];
    const corpo = pagina?.falha ? h("p", { class: "doc-mudou" }, pagina.falha === "sumiu" ? "Este documento não está mais aqui." : "Não consegui ler este documento agora.")
      : !pronta ? h("p", { class: "doc-mudou" }, "Lendo…") : pagina.grande ? h("p", { class: "doc-mudou" }, "Este documento é grande demais para abrir aqui.")
        : [h("div", { class: "doc-partes" }, pagina.partes.slice(0, PARTES).map((parte, n) => h("details", { "data-d": `parte:${p.caminho}:${n}` }, h("summary", {}, svg(I.seta), h("span", {}, h("b", {}, parte.titulo), parte.frase ? h("small", {}, parte.frase) : null)),
          h("div", { class: "doc-texto markdown menor" }, parte.nos)))), pagina.partes.length > PARTES ? h("p", { class: "doc-mudou" }, "Continua em “Ler inteiro”.") : null];
    return h("div", { class: "doc-dentro" }, h("div", { class: "doc-acoes" }, h("a", { class: "doc-botao", "data-k": "inteiro:" + p.caminho, ...leva(p.caminho) }, "Ler inteiro"), card ? tarefaBotao(card) : null, mudou(p)), corpo);
  }
  const cardsDe = (nos) => [...new Set(nos.flatMap((no) => [...(no.matches("[data-tarefa]") ? [no] : []), ...no.querySelectorAll("[data-tarefa]")]).map((no) => no.dataset.tarefa))].map(cardDe).filter(Boolean);

  // Corta a lista e mostra "Ver mais"; se a página aberta está depois do corte, mostra tudo. Sobrando só uma, também.
  function corta(paginas, opcoes, chave) {
    const tudo = !chave || paginas.length <= CABE + 1 || E.mais === chave || paginas.findIndex((p) => p.caminho === E.item) >= CABE;
    return [h("ul", { class: "doc-lista" }, (tudo ? paginas : paginas.slice(0, CABE)).map((p) => linha(p, opcoes))), tudo ? null : botao("doc-vermais", "mais:" + chave, { "data-mais": chave }, `Ver mais ${paginas.length - CABE}`)];
  }
  function lista(paginas, opcoes, chave) {  // o que é do passado fica recolhido no fim
    const velhas = paginas.filter((p) => sitDe(p) === PASSADO), vivas = paginas.filter((p) => sitDe(p) !== PASSADO);
    return [vivas.length ? corta(vivas, opcoes, chave) : null, velhas.length ? h("details", { class: "doc-velho", "data-d": "velho:" + (chave || pasta(velhas[0].caminho)), open: !vivas.length || velhas.some((p) => p.caminho === E.item) },
      h("summary", {}, svg(I.seta), "Do passado"), h("ul", { class: "doc-lista" }, velhas.map((p) => linha(p, opcoes)))) : null];
  }

  // Entrada ----------------------------------------------------------------------
  const paginasDe = (area) => D.lista.paginas.filter((p) => pasta(p.caminho) === area);
  // Painel da frente. Planos ao lado dos assuntos quando há dois ou mais que não são do passado; senão, em cima.
  function painel(l) {
    const paginas = paginasDe(l.id), planos = emOrdem(paginas.filter(ehPlano)), resto = paginas.filter((p) => !ehPlano(p)), assuntos = porAssunto(resto, D.lista.grupos?.[l.id]);
    if (!paginas.length) return h("section", { class: "doc-painel", "aria-label": l.nome }, h("p", { class: "doc-nota sola" }, "Nenhum documento ainda."));
    const aberta = resto.find((p) => p.caminho === E.item), qual = aberta ? assuntoDe(aberta) : E.assunto !== null ? E.assunto : assuntos.length === 1 || resto.length <= POUCAS ? assuntos[0]?.[0] : "";
    const grupo = ([nome, lista_]) => { const on = nome === qual; return h("div", { class: "doc-grupo" + (on ? " aberto" : "") }, botao("doc-assunto", "assunto:" + nome, { "data-assunto": nome, "aria-expanded": String(on) }, svg(I.seta),
      h("span", {}, h("b", {}, nome), on ? null : h("small", {}, lista_.slice(0, 3).map(tituloDe).join(" · ")))), on ? lista(lista_, {}, "a:" + nome) : null); };
    const lado = resto.length && planos.filter((p) => sitDe(p) !== PASSADO).length > 1;
    return h("section", { class: "doc-painel" + (lado ? " lado" : ""), "aria-label": l.nome }, planos.length ? h("div", {}, h("h3", {}, "Planos"), lista(planos, { plano: true }, "planos")) : null,
      resto.length ? h("div", {}, h("h3", {}, planos.length ? "Como funciona e o resto" : "Por assunto"), h("div", { class: "doc-assuntos" + (assuntos.length === 1 ? " um" : "") }, assuntos.map(grupo))) : null);
  }
  const cartao = (l, n, todos) => botao("doc-frente" + (l.solto ? " curta" + (n && !todos[n - 1].solto ? " nova" : "") : ""), "frente:" + l.id, { "data-frente": l.id, "aria-expanded": String(E.frente === l.id) }, icone(l, 40), h("b", {}, l.nome), l.solto ? null : h("small", {}, l.frase || "Ainda sem frase"));
  const telaFrentes = () => [D.lugares.some((l) => !l.solto) ? null : h("p", { class: "doc-nota" }, "Nenhuma frente criada ainda. Os documentos continuam aqui, por pasta."),
    h("div", { class: "doc-grade" }, D.lugares.filter((l) => !l.oculto).map(cartao))];
  // O painel entra logo abaixo da linha de cartões da frente: a conta depende de quantos cabem na largura.
  function porPainel() {
    const antes = $(".doc-painel"), cartaoAberto = $('.doc-frente[aria-expanded="true"]');
    if (!cartaoAberto) return antes?.remove();
    const grade = cartaoAberto.parentElement, cartoes = $$(".doc-frente"), colunas = getComputedStyle(grade).gridTemplateColumns.split(" ").length;
    const baixo = cartoes.findIndex((no) => no.matches(".nova")), linhaDe = (n) => Math.floor(n / colunas), vez = (n) => baixo < 0 || n < baixo ? linhaDe(n) : linhaDe(baixo - 1) + 1 + linhaDe(n - baixo), aberta = vez(cartoes.indexOf(cartaoAberto));
    const ultimo = cartoes.filter((_, n) => vez(n) === aberta).at(-1), caixa = antes || painel(lugar(E.frente));
    if (ultimo.nextSibling !== caixa) ultimo.after(caixa);
    caixa.style.setProperty("--x", cartaoAberto.offsetLeft - grade.offsetLeft + 34 + "px");
  }
  function telaPlanos() {
    const todos = D.lista.paginas.filter(ehPlano), filtros = ["", ...Object.keys(SIT)].filter((s) => !s || todos.some((p) => sitDe(p) === s)), vistos = todos.filter((p) => !E.filtro || sitDe(p) === E.filtro);
    return [filtros.length > 1 ? h("div", { class: "doc-filtros", role: "group", "aria-label": "Situação" }, filtros.map((s) => botao("", "filtro:" + s, { "data-filtro": s, "aria-pressed": String(E.filtro === s) }, s ? [svg(SIT[s][1], SIT[s][0]), s[0].toUpperCase() + s.slice(1)] : "Todos"))) : null,
      vistos.length ? D.lugares.map((l) => [l, emOrdem(vistos.filter((p) => pasta(p.caminho) === l.id))]).filter(([, planos]) => planos.length).map(([l, planos]) => h("section", { class: "doc-dupla" }, h("h3", {}, icone(l, 34), l.nome),
        h("div", {}, E.filtro ? h("ul", { class: "doc-lista" }, planos.map((p) => linha(p, { plano: true }))) : lista(planos, { plano: true })))) : h("p", { class: "doc-nota" }, "Nenhum plano ainda.")];
  }
  function telaEstudos() {
    const recentes = (paginas) => paginas.sort((a, b) => b.alterada - a.alterada), aprender = recentes(paginasDe("aprender")), outros = recentes(D.lista.paginas.filter((p) => tipoDe(p) === "Estudo" && pasta(p.caminho) !== "aprender"));
    if (!aprender.length && !outros.length) return h("p", { class: "doc-nota" }, "Nenhum estudo ainda.");
    return [aprender.length ? [h("h3", { class: "doc-sub alto" }, "Para aprender"), h("ul", { class: "doc-lista grande" }, aprender.map((p) => linha(p, { semTipo: true })))] : null,
      outros.length ? [h("h3", { class: "doc-sub" + (aprender.length ? "" : " alto") }, "Estudos das frentes"), h("ul", { class: "doc-lista grande" }, outros.map((p) => linha(p, { onde: true, semTipo: true })))] : null];
  }

  function telaBusca() {
    const achados = D.achados;
    if (!achados) return h("p", { class: "doc-nota" }, "Procurando…");
    if (achados.falhou) return aviso("Não consegui procurar agora", "O programa não respondeu.", botao("doc-botao", "denovo", { "data-denovo": "" }, "Tentar de novo"));
    D.marca = marcaDe(achados.palavras);
    const velho = ({ caminho }) => sitDe(D.porCaminho.get(caminho)) === PASSADO, itens = [...achados.titulo.itens, ...achados.texto.itens].filter((item) => D.porCaminho.has(item.caminho)).sort((a, b) => velho(a) - velho(b)).slice(0, ACHADOS), total = achados.titulo.total + achados.texto.total;
    const palavras = achados.palavras.map((p) => marcaDe([p])), frentes = palavras.length ? D.lugares.filter((l) => !l.oculto && palavras.every((p) => (l.nome + " " + l.frase).search(p) >= 0)) : [];
    if (!itens.length && !frentes.length) return aviso(`Nada com “${E.busca.trim()}”`, "Tente uma palavra só, ou procure pela frente.", botao("doc-botao", "limpar", { "data-limpar": "" }, "Limpar a busca"));
    return [frentes.length ? h("div", { class: "doc-achadas" }, frentes.map((l) => botao("doc-achada", "irfrente:" + l.id, { "data-irfrente": l.id }, icone(l, 30), h("b", {}, realce(l.nome)), l.frase ? h("small", {}, realce(l.frase)) : null))) : null,
      h("ul", { class: "doc-lista grande" }, itens.map(({ caminho, trecho, perto }) => linha(D.porCaminho.get(caminho), { onde: true, ler: true, ...(perto || !trecho ? {} : { trecho: trecho.texto, parte: docSlug(trecho.secao) }) }))),
      total > itens.length ? h("p", { class: "doc-nota fim" }, `Mostrando os ${itens.length} primeiros. Escreva mais uma palavra para achar melhor.`) : null];
  }

  // O número do card sozinho no fim, ou entre parênteses, não diz nada na lista; no meio de uma frase ele fica.
  const semCard = (texto) => texto.replace(/(?:(?<!@\d+\s*(?:,|;|e|ou)?)\s+@\d+|\s*\(@\d+(?:(?:\s*[,;]\s*|\s+e\s+)@\d+)*\))\.?\s*$/, "") || texto;

  // Coluna da direita --------------------------------------------------------------
  function telaLado() {
    const presas = fixas(), { alto, resto } = mudancas(D.lista.paginas, presas), nome = (p) => lugar(pasta(p.caminho)).nome;
    const item = (chave) => (p) => h("li", {}, h("a", { "data-k": chave + p.caminho, ...leva(p.caminho) }, icone(lugar(pasta(p.caminho)), 30), h("span", {}, h("b", {}, tituloDe(p)), h("small", {}, `${nome(p)}, ${quando(p.alterada)}`))));
    const perguntas = pendencias(), pergunta = ([p, itens]) => h("li", {}, h("a", { "data-k": "falta:" + p.caminho, ...leva(p.caminho, docSlug(itens[0].secao)) }, icone(lugar(pasta(p.caminho)), 30),
      h("span", {}, h("b", { class: "duas" }, semCard(itens[0].texto)), h("small", { class: "uma" }, `${nome(p)}, em ${tituloDe(p)}`))));
    const fixadas = Object.keys(presas).filter((c) => D.porCaminho.has(c)).sort((a, b) => presas[b] - presas[a]).map((c) => D.porCaminho.get(c));
    return [h("section", {}, h("h2", {}, svg(I.relogio), alto.length ? "Mudou nesta semana" : "Tudo em dia"), alto.length ? [h("ul", {}, alto.map(item("mudou:"))), resto.length ? verMais("mais:mudou", h("ul", {}, resto.map(item("mudou:")))) : null]
      : h("p", { class: "doc-calmo" }, "Nada mudou nos últimos sete dias.")),
    perguntas.length ? h("section", { class: "espera" }, h("h2", {}, svg(I.pausa), "Falta você decidir"), h("ul", {}, perguntas.slice(0, PERGUNTAS).map(pergunta)), perguntas.length > PERGUNTAS ? verMais("mais:falta", h("ul", {}, perguntas.slice(PERGUNTAS).map(pergunta))) : null) : null,
    fixadas.length ? h("section", {}, h("h2", {}, svg(I.alfinete), "Fixados"), h("ul", {}, fixadas.map(item("fixa:")))) : null];
  }
  // [página, perguntas] do que ainda vale, da página que mudou há menos tempo à mais antiga.
  // Aqui só o que pede resposta: a anotação em aberto fica no documento, e não toma o lugar de uma pergunta.
  function pendencias() {
    const grupos = new Map();
    for (const item of D.lista.pendentes || []) {
      const p = D.porCaminho.get(item.caminho);
      if (item.pergunta && p && sitDe(p) !== PASSADO) grupos.set(p, [...(grupos.get(p) || []), item]);
    }
    return [...grupos].sort(([a], [b]) => b.alterada - a.alterada);
  }

  // Leitura ----------------------------------------------------------------------
  function trilha() {
    const t = E.trilha, muitos = t.length > 3, passo = (item, n) => n === t.length - 1 ? h("span", { class: "aqui", "aria-current": "page", title: nomeDoPasso(item) }, nomeDoPasso(item)) : botao("", "passo:" + n, { "data-passo": n, title: nomeDoPasso(item) }, nomeDoPasso(item));
    return h("nav", { class: "doc-trilha", "aria-label": "Caminho até aqui" }, botao("doc-voltar", "passo:-1", { "data-passo": "-1" }, svg(I.volta), E.origem?.nome || "Documentos"),
      muitos ? [svg(I.seta), h("details", { class: "doc-meio", "data-d": "meio" }, h("summary", { "aria-label": "Mostrar o meio do caminho" }, "…"), h("div", {}, t.slice(0, -2).map(passo)))] : null,
      t.map((item, n) => muitos && n < t.length - 2 ? null : [svg(I.seta), passo(item, n)]));
  }
  function leitura() {
    const { c: caminho } = E.trilha.at(-1), pagina = D.paginas.get(caminho), p = D.porCaminho.get(caminho) || (pagina?.titulo ? { ...pagina, resumo: "" } : null), pronta = pagina?.texto !== undefined;
    if (pagina?.falha === "sumiu") return [trilha(), aviso("Este documento não está mais aqui", "Ele pode ter mudado de nome ou de pasta. A busca procura também no texto.", botao("doc-botao", "procurar", { "data-procurar": "" }, "Procurar de novo"))];
    if (pagina?.falha === "invalido") return [trilha(), aviso("Este endereço não leva a um documento", "Confira o link ou procure pelo nome.", botao("doc-botao", "procurar", { "data-procurar": "" }, "Procurar o documento"))];
    if (pagina?.falha) return [trilha(), aviso("Não consegui ler este documento", "Nada foi perdido. O programa pode estar atualizando a pasta agora.", botao("doc-botao", "denovo", { "data-denovo": "" }, "Tentar de novo"))];
    if (!p) return [trilha(), h("article", { class: "doc-doc" }, h("p", { class: "doc-nota" }, "Lendo o documento…"))];
    if (pronta && !pagina.corpo) pagina.corpo = corpoDe(pagina, caminhosDe(pagina), true);
    const { corpo, secoes } = pagina?.corpo || { secoes: [] }, l = lugar(pasta(caminho)), sit = sitDe(p), presa = !!fixas()[caminho], cards = corpo ? cardsDe([corpo]) : [];
    const perguntas = sit === PASSADO ? [] : (D.lista.pendentes || []).filter((item) => item.caminho === caminho), troca = D.porCaminho.get(p.substituido_por);
    const citadas = corpo ? [...new Set([...corpo.querySelectorAll("[data-ler]")].map((no) => no.dataset.ler))].filter((c) => c !== caminho).map((c) => D.porCaminho.get(c)).filter(Boolean) : [];
    // Sem resumo no índice, ele é a primeira frase do próprio texto: repetir logo acima não ajuda.
    const comeco = corpo && semEstado(corpo.querySelector(":scope > p, :scope > ul > li, :scope > ol > li") || corpo), repete = comeco && p.resumo && comeco.startsWith(p.resumo.replace(/…$/, "").trim());
    const guia = secoes.filter((s) => s.nivel <= 4), partes = guia.filter((s) => s.nivel === 3);
    let pai = "";
    return [trilha(), h("article", { class: "doc-doc", "aria-labelledby": "doc-titulo" }, h("header", {}, botao("doc-de", "irfrente:" + l.id, { "data-irfrente": l.id }, icone(l, 30), l.nome), h("h2", { id: "doc-titulo", tabindex: "-1", "data-k": "titulo" }, tituloDe(p)),
      p.resumo && !repete ? h("p", { class: "doc-chamada" }, p.resumo) : null, h("div", { class: "doc-ficha" }, etiqueta(p), situacao(p), mudou(p)),
      sit === PASSADO || p.nota ? h("p", { class: "doc-troca" }, svg(sit ? SIT[sit][1] : I.pagina), h("span", {}, [sit === PASSADO ? "Guardado só para consulta." : null, p.nota || null, troca && sit === PASSADO ? ["No lugar dele vale ", h("a", { "data-k": "troca", ...leva(troca.caminho) }, tituloDe(troca)), "."] : null]
        .filter(Boolean).map((parte, n) => n ? [" ", parte] : parte))) : null,
      perguntas.length ? h("div", { class: "doc-espera" }, svg(I.pausa), h("div", {}, h("b", {}, "Falta você decidir"), perguntas.length > 1 ? h("ul", {}, perguntas.slice(0, PERGUNTAS).map((item) => h("li", {}, citados(item.texto)))) : h("p", {}, citados(perguntas[0].texto)),
        perguntas.length > PERGUNTAS ? h("a", { "data-k": "perguntas", ...leva(caminho, docSlug(perguntas[PERGUNTAS].secao)) }, "Ver as outras no texto") : null)) : null,
      h("div", { class: "doc-acoes" }, cards[0] ? tarefaBotao(cards[0]) : null, D.porCaminho.has(caminho) ? botao("doc-contorno leve", "fixar", { "data-fixar": caminho, "aria-pressed": String(presa) }, svg(I.alfinete), presa ? "Fixado" : "Fixar") : null)),
    !pronta ? h("p", { class: "doc-nota" }, "Lendo o documento…") : pagina.grande ? h("p", { class: "doc-nota" }, "Este documento é grande demais para abrir aqui.") : corpo),
    h("aside", { class: "doc-guia" }, partes.length > 2 ? h("nav", { "aria-label": "Nesta página" }, h("h2", {}, "Nesta página"), guia.map((s) => { if (s.nivel === 3) pai = s.id; return h("a", { class: s.nivel === 4 ? "sub" : null, href: endereco(caminho, s.id), "data-ir": s.id, "data-pai": pai, "data-k": "ir:" + s.id }, s.texto); })) : null,
      cards.length || citadas.length ? h("section", {}, h("h2", {}, "Daqui você pode ir para"), destinos([...cards.map((card) => h("li", {}, botao("", "vai:" + card.id, { "data-tarefa": card.id }, h("span", { class: "doc-marca" }, svg(I.tarefa)), h("span", {}, h("b", {}, card.titulo), h("small", {}, `Tarefa @${card.numero}, `, h("span", { "data-estado": card.id }, columnName(card.coluna))))))),
        ...citadas.map((c) => h("li", {}, h("a", { "data-k": "vai:" + c.caminho, ...leva(c.caminho) }, h("span", { class: "doc-marca" }, svg(I[tipoDe(c)] || I.pagina)), h("span", {}, h("b", {}, tituloDe(c)), h("small", {}, `${tipoDe(c) || "Página"}, ${lugar(pasta(c.caminho)).nome}`)))))])) : null)];
  }
  const destinos = (itens) => [h("ul", {}, itens.slice(0, CITADAS)), itens.length > CITADAS ? verMais("mais:destinos", h("ul", {}, itens.slice(CITADAS))) : null];

  // Desenho ----------------------------------------------------------------------
  const ABAS = [["frentes", "Frentes"], ["planos", "Planos"], ["estudos", "Estudos"]];
  const semLista = () => !D.lista?.ligado;
  function conteudo(lendo) {
    if (!D.lista) return D.erro ? aviso("Não consegui ler os documentos", "Nada foi perdido. O programa pode estar atualizando a pasta agora.", botao("doc-botao", "denovo", { "data-denovo": "" }, "Tentar de novo"))
      : [h("p", { class: "doc-nota", role: "status" }, "Lendo os documentos…"), h("div", { class: "doc-grade", "aria-hidden": "true" }, Array.from({ length: 12 }, () => h("div", { class: "doc-osso" })))];
    if (!D.lista.ligado) return aviso("Os documentos não estão neste computador", "Copie o pedido e cole em qualquer chat com o agente.", botao("doc-botao", "pedido", { "data-pedido": "" }, "Copiar o pedido"), h("span", { class: "doc-copiado", role: "status" }));
    return lendo ? leitura() : buscando() ? telaBusca() : E.aba === "planos" ? telaPlanos() : E.aba === "estudos" ? telaEstudos() : telaFrentes();
  }
  const chaveDe = (no) => no && tela?.contains(no) ? no.dataset?.k || null : null;
  const porChave = (chave) => $$("[data-k]").find((no) => no.dataset.k === chave && no.checkVisibility());

  // `foco`: a chave de quem recebe o foco; sem ela, quem tinha continua com ele.
  function desenhar(foco) {
    if (apertado) { adiado = { foco: foco || adiado?.foco }; return; }  // trocar o botão entre apertar e soltar perderia o clique
    if (D.comQuadro !== !!app.estado) { D.comQuadro = !!app.estado; for (const pagina of D.paginas.values()) pagina.corpo = pagina.partes = null; }
    const lendo = E.trilha.length > 0 && !semLista(), { y, foco: _, ...visivel } = E;
    const pagina = lendo ? D.paginas.get(E.trilha.at(-1).c) : D.paginas.get(E.item), chave = JSON.stringify([visivel, D.versao, !!app.estado, !!D.erro, new Date().toDateString(), pref("documentos.uso", ""), pagina && [pagina.lida, pagina.falha], !lendo && buscando() && D.achados]);
    if (chave !== desenhado) {
      const tinha = chaveDe(document.activeElement), abertos = new Set($$("details[data-d]").filter((no) => no.open).map((no) => no.dataset.d)), fechados = new Set($$("details[data-d]").filter((no) => !no.open).map((no) => no.dataset.d));
      const mesma = desenhado && tela.dataset.entrada === E.id, altura = rolo().scrollTop;
      desenhado = chave;
      tela.dataset.entrada = E.id;
      D.marca = null;
      tela.classList.toggle("lendo", lendo);
      fill($(".doc-abas"), ABAS.map(([id, nome]) => botao("", "aba:" + id, { "data-aba": id, "aria-current": !lendo && !buscando() && E.aba === id ? "true" : null }, nome)));
      const lado = lendo || semLista() ? D.lista || D.erro ? null : h("div", { class: "doc-osso alta" }) : telaLado();
      fill($("#doc-lado"), lado);
      $("#doc-lado").hidden = !lado;
      fill($("#doc-principal"), conteudo(lendo));
      if (!lendo && !buscando() && E.aba === "frentes" && !semLista()) porPainel();
      if (mesma) for (const no of $$("details[data-d]")) if (abertos.has(no.dataset.d)) no.open = true; else if (fechados.has(no.dataset.d)) no.open = false;
      if (mesma) rolo().scrollTop = altura;  // sem o painel e os detalhes, a página encolhe por um instante e a rolagem sobe
      if (!foco && tinha && !tela.contains(document.activeElement)) porChave(tinha)?.focus({ preventScroll: true });
      const velha = $(".doc-velha");
      velha.hidden = !(D.erro && D.lista);
      velha.textContent = velha.hidden ? "" : "Não consegui conferir se algo mudou. O que está na tela é a última leitura.";
    }
    $(".doc-limpa").hidden = !E.busca;
    $("kbd").hidden = !!E.busca;
    for (const no of $$("[data-estado]")) { const card = cardDe(no.dataset.estado), nome = card && columnName(card.coluna); if (nome && no.textContent !== nome) no.textContent = nome; }
    document.title = (lendo ? nomeDoPasso(E.trilha.at(-1)) + " · " : "") + VIEWS.documentos.titulo + (lendo ? "" : " · YABook Tasks");
    if (foco) porChave(foco)?.focus({ preventScroll: true });
    if (porChegar) posicionar(lendo, pagina);
    espiar();
  }
  // Só depois de o conteúdo estar completo: antes disso a página é curta e a rolagem não chegaria ao lugar.
  function posicionar(lendo, pagina) {
    const espera = !D.lista || lendo ? !D.lista || !semLista() && pagina?.texto === undefined && !pagina?.falha : buscando() ? !D.buscas.has(palavrasDe(E.busca)) : !!E.item && !pagina?.partes && !pagina?.falha;
    if (!tela.isConnected) return;
    rolo().scrollTop = E.y;
    if (!lendo && E.foco && document.activeElement !== campo()) porChave(E.foco)?.focus({ preventScroll: true });
    if (espera) return;
    porChegar = false;
    if (lendo && E.parte && !E.y) irParaParte(E.parte);
  }
  function irParaParte(id, suave) {
    const no = document.getElementById("doc-s-" + id);
    if (!no) return;
    pedida = id;
    no.scrollIntoView({ behavior: suave && !matchMedia("(prefers-reduced-motion: reduce)").matches ? "smooth" : "instant" });
    $$(".doc-alvo").forEach((antes) => antes.classList.remove("doc-alvo"));
    no.classList.add("doc-alvo");
    espiar();
  }

  // "Nesta página": marca a última parte que já passou do alto. Roda na rolagem, depois de cada desenho e quando o tamanho muda:
  // o aviso de rolagem só chega com o quadro seguinte do navegador e não vem quando o texto cresce ou a janela muda.
  function espiar() {
    const links = tela ? $$(".doc-guia nav a") : [];
    if (!links.length || !tela.isConnected) return;
    const r = rolo(), alto = r.getBoundingClientRect().top, lugarDe = (link) => (document.getElementById("doc-s-" + link.dataset.ir)?.getBoundingClientRect().top ?? Infinity) - alto;
    const fim = r.scrollTop > 0 && r.scrollTop + r.clientHeight >= r.scrollHeight - 2;
    // No fim, a parte pedida pode não chegar ao alto; vale ela ou a última.
    const atual = fim && (links.find((link) => link.dataset.ir === pedida && lugarDe(link) >= 0) || links.at(-1)) || links.filter((link) => lugarDe(link) < 120).at(-1) || links[0];
    if (atual.hasAttribute("aria-current") && !atual.hidden) return;
    for (const link of links) {
      link.hidden = link.classList.contains("sub") && link.dataset.pai !== atual.dataset.pai;
      if (link === atual) link.setAttribute("aria-current", "location"); else link.removeAttribute("aria-current");
    }
    const nav = atual.parentElement;
    if (nav.scrollHeight > nav.clientHeight) nav.scrollTop = atual.offsetTop - nav.offsetTop - nav.clientHeight / 2;
  }

  // Quem foi clicado fica no lugar, mesmo que algo acima dele feche.
  function noLugar(no, muda) {
    const chave = no.dataset.k, alto = no.getBoundingClientRect().top;
    Object.assign(E, muda);
    conferir();
    desenhar(chave);
    const novo = porChave(chave);
    if (novo) rolo().scrollTop += novo.getBoundingClientRect().top - alto;
    guardar();
  }

  // Uso --------------------------------------------------------------------------
  const ACOES = "[data-ler],[data-item],[data-frente],[data-assunto],[data-mais],[data-irfrente],[data-aba],[data-filtro],[data-passo],[data-ir],[data-tarefa],[data-fixar],[data-limpar],[data-procurar],[data-denovo],[data-pedido]";
  const PEDIDO = "Traga a pasta do Docs para este computador e ligue o YABook Tasks a ela, para a tela Documentos abrir.";
  async function copiar() {
    let dito = "Copiado";
    try { await navigator.clipboard.writeText(PEDIDO); } catch (error) { dito = "Não copiou. O pedido é: " + PEDIDO; }
    const lugarDito = $(".doc-copiado");
    if (lugarDito) lugarDito.textContent = dito;
  }
  const LIMPO = { trilha: [], origem: null, busca: "", item: null, assunto: null, mais: null };
  function clicou(ev) {
    const no = ev.target.closest(ACOES);
    if (!ev.target.closest(".doc-meio")) $(".doc-meio[open]")?.removeAttribute("open");
    if (!no || no.tagName === "A" && (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey)) return;  // abrir em outra aba continua valendo
    const d = no.dataset;
    if (no.tagName === "A") ev.preventDefault();
    if (d.ler !== undefined) return d.ler === E.trilha.at(-1)?.c ? parteDaqui(d.parte) : ir({ abre: d.ler, parte: d.parte || "" }, "titulo");
    if (d.ir !== undefined) return parteDaqui(d.ir);
    if (d.item !== undefined) return noLugar(no, { item: E.item === d.item ? null : d.item });
    if (d.frente !== undefined) return noLugar(no, { frente: E.frente === d.frente ? null : d.frente, item: null, assunto: null, mais: null });
    if (d.assunto !== undefined) return noLugar(no, { assunto: no.getAttribute("aria-expanded") === "true" ? "" : d.assunto, item: null, mais: null });
    if (d.mais !== undefined) { const n = no.previousElementSibling.children.length, caixa = d.mais === "planos" ? ".doc-painel > div" : ".doc-grupo.aberto"; E.mais = d.mais; desenhar(); $(caixa).querySelectorAll(".doc-linha")[n]?.focus({ preventScroll: true }); return guardar(); }
    if (d.irfrente !== undefined) {
      ir({ ...LIMPO, ...(lugar(d.irfrente).oculto ? { aba: "estudos", frente: null } : { aba: "frentes", frente: d.irfrente }) }, "frente:" + d.irfrente);
      porChave("frente:" + d.irfrente)?.scrollIntoView({ block: "center" });
      return guardar();
    }
    if (d.aba !== undefined) return ir({ ...LIMPO, aba: d.aba }, "aba:" + d.aba);
    if (d.filtro !== undefined) return noLugar(no, { filtro: d.filtro });
    if (d.passo !== undefined) return voltarA(Number(d.passo));
    if (d.tarefa !== undefined) return openTask(d.tarefa);
    if (d.fixar !== undefined) { fixar(d.fixar); return desenhar("fixar"); }
    if (d.pedido !== undefined) return copiar();
    if (d.limpar !== undefined) { limpar(); return ev.preventDefault(); }
    if (d.procurar !== undefined) { ir({ ...LIMPO, busca: nomeDoArquivo(E.trilha.at(-1).c) }); return campo().focus(); }
    if (d.denovo !== undefined) { if (E.trilha.length && D.lista) return pedirPagina(E.trilha.at(-1).c, true); if (D.lista) return buscar(E.busca); D.erro = null; lerLista(); desenhar(); }
  }
  function limpar() { E.busca = ""; escreverBusca(); desenhar(); campo().focus(); guardar(); }
  function parteDaqui(id) {
    if (!id) return;
    E.parte = id;
    irParaParte(id, true);
    history.replaceState({ ...history.state, documentos: E }, "", enderecoDe());
  }

  async function teclou(ev) {
    if (!dentro || ev.defaultPrevented || ev.isComposing || app.visualizador || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    const f = campo(), aqui = document.activeElement, escrevendo = aqui === f;
    if (aqui !== document.body && !rolo().contains(aqui)) return;  // painel, menu ou janela por cima: a tecla é de lá
    if (ev.key === "Escape") {
      if ($(".doc-meio[open]")) { ev.preventDefault(); $(".doc-meio").open = false; return $(".doc-meio summary").focus(); }
      if (E.trilha.length) { ev.preventDefault(); return voltarA(E.trilha.length - 2); }
      if (E.busca) { ev.preventDefault(); return limpar(); }
      const no = E.item ? porChave("item:" + E.item) : E.frente !== null && E.aba === "frentes" ? porChave("frente:" + E.frente) : null;
      if (no) { ev.preventDefault(); no.click(); }
      return;
    }
    if (!["ArrowDown", "ArrowUp", "Enter"].includes(ev.key) || E.trilha.length) return;
    const linhas = () => $$("#doc-principal .doc-linha, #doc-principal .doc-achada"), n = linhas().indexOf(aqui);
    if (ev.key === "Enter") {
      if (!escrevendo) return;
      ev.preventDefault();
      if (app.busca !== E.busca) { clearTimeout(app.buscaTimer); digitou(app.busca); }  // o que foi digitado agora pode não ter resultado ainda
      if (!buscando()) return;
      const busca = E.busca;
      await buscar(busca);
      if (dentro && E.busca === busca && !E.trilha.length) ($("#doc-principal .doc-linha") || linhas()[0])?.click();
      return;
    }
    if (!buscando() || !escrevendo && n < 0) return;
    ev.preventDefault();
    const novo = n + (ev.key === "ArrowUp" ? -1 : 1);
    if (novo < 0) f.focus(); else linhas()[novo]?.focus();
  }

  // Entrada e saída da tela --------------------------------------------------------
  // A busca é o `#filtro` de todas as telas: ele vem para dentro desta e volta ao lugar na saída.
  function montar() {
    const limpa = botao("doc-limpa", "limpar-campo", { "data-limpar": "", hidden: true }, "Limpar");
    tela = h("div", { class: "doc-tela" }, h("div", { class: "doc-alto" }, h("nav", { class: "doc-abas", "aria-label": "Jeitos de achar" })), h("div", { id: "doc-principal" }), h("aside", { id: "doc-lado", "aria-label": "O que mudou e o que falta decidir" }), h("p", { class: "doc-velha", role: "status", hidden: true }));
    tela.limpa = limpa;
    tela.addEventListener("click", clicou);
    tela.addEventListener("pointerdown", (ev) => { apertado = ev.button === 0; });
    tela.addEventListener("keydown", (ev) => { if (ev.key === " " && ev.target.closest("button, summary")) apertado = true; });  // o Espaço também só vale ao soltar
    const soltou = () => { apertado = false; if (adiado) setTimeout(() => { const { foco } = adiado || {}; if (adiado && dentro && !apertado) { adiado = null; desenhar(foco); } }); };
    for (const nome of ["pointerup", "pointercancel", "keyup", "blur"]) window.addEventListener(nome, soltou);
    rolo().addEventListener("scroll", () => { if (!dentro) return; espiar(); clearTimeout(relogioRolagem); relogioRolagem = setTimeout(guardar, 150); }, { passive: true });
    new ResizeObserver(() => { if (!dentro) return; if ($(".doc-painel")) porPainel(); espiar(); }).observe(tela);
  }
  function render() {
    if (SNAPSHOT) return emptyState("Documentos indisponíveis", "Os documentos aparecem só no painel local do Tasks.");
    if (!tela) montar();
    const salvo = history.state?.documentos, nova = !dentro || salvo?.id !== E.id;
    if (!dentro) {
      const filtro = document.querySelector(".filtro");
      rolo().replaceChildren(tela);  // na página desde já: as medidas e a busca valem no primeiro desenho
      $(".doc-alto").prepend(filtro);
      filtro.querySelector("kbd").before(tela.limpa);
      desenhado = "";
      if (!pref("documentos.usa", "")) setPref("documentos.usa", "1");
      queueMicrotask(() => { if (dentro) { if ($(".doc-painel")) porPainel(); if (porChegar) desenhar(E.trilha.length ? "titulo" : null); } });  // medidas só valem com a tela na página
    }
    if (nova) { const era = dentro; dentro = true; entrar(salvo, era); } else if (app.busca !== E.busca) digitou(app.busca); else { conferir(); desenhar(); }
    return tela;
  }
  // Chamada pelo `app.js` antes de desenhar outra tela.
  function sair() {
    if (!dentro) return;
    dentro = apertado = false;
    adiado = null;
    clearTimeout(relogioRolagem);
    tela.limpa.remove();
    const filtro = document.querySelector(".filtro");
    filtro.querySelector("kbd").hidden = false;
    document.querySelector(".barra-filtro").prepend(filtro);
    renderTitle();
    const tarefa = aoVoltar;
    aoVoltar = null;
    if (tarefa) setTimeout(() => openTask(tarefa));  // veio de um card: ele reabre por cima da tela de antes
  }

  window.addEventListener("popstate", () => { if (dentro && currentView() === "documentos") render(); });
  document.addEventListener("DOMContentLoaded", () => {
    document.addEventListener("keydown", teclou);
    // De onde a pessoa vem, quando o link está num painel por cima da tela.
    document.addEventListener("click", (ev) => {
      const link = ev.target instanceof Element && ev.target.closest('a[href^="#documentos/pagina/"]');
      if (!link || tela?.contains(link) || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;  // em outra aba, esta não sai do lugar
      const card = link.closest("#painel") && cardDe(app.painelTarefa), nome = card ? "Tarefa @" + card.numero : link.closest(".pn")?.querySelector(".pn-nome").textContent.trim();
      marcada = nome ? { nome, tarefa: card?.id } : null;
    }, true);
    const virou = () => { if (dentro && !document.hidden) { conferir(); desenhar(); } };  // "hoje" virou "ontem"
    setInterval(virou, 60000);
    document.addEventListener("visibilitychange", virou);
    // A primeira leitura das páginas é a mais demorada: adianta para quem já usa a tela; nos outros, o servidor fica leve.
    if (!SNAPSHOT && pref("documentos.usa", "")) (window.requestIdleCallback || setTimeout)(() => { if (!D.lista) lerLista(); }, { timeout: 4000 });
  });

  window.Documentos = { render, sair, pronta: () => !!D.lista, rotaDe, semCard, assuntoDe, porAssunto, ehPlano, lugaresDe, mudancas, quando, ligacao, fonte, citados, lerTexto };
})();
