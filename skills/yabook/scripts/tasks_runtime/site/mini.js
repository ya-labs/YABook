// Faixa mini do Quadro (@1172): o resumo de Agentes, Decisões e Mapa numa faixa que flutua sobre o Quadro, com o médio de
// cada grupo. Usa as leituras, o balão, a folha e os ícones dos painéis. Começa desligada: liga na barra de cima ou no menu
// de um painel.
"use strict";

(() => {
  const P = window.Paineis;
  if (!P || SNAPSHOT) return;
  const { forma, svg, icone, tempo } = P;
  const NOMES = { agentes: "Agentes", decisoes: "Decisões", mapa: "Mapa" };
  const LADOS = { cima: "Em cima", baixo: "Embaixo", esquerda: "À esquerda", direita: "À direita" };
  const PADRAO = { ligada: false, lado: "direita", x: null, y: null, deitada: false, apagada: false, sabidas: [], mostrar: { agentes: true, decisoes: true, mapa: true } };
  const LARGURA = { agentes: 760, decisoes: 640, mapa: 720 };
  const SETA = { ArrowLeft: [-24, 0, "esquerda"], ArrowRight: [24, 0, "direita"], ArrowUp: [0, -24, "cima"], ArrowDown: [0, 24, "baixo"] };
  const DESENHOS = {
    agentes: '<circle cx="8" cy="5" r="2.5"/><path d="M3 14v-1a5 5 0 0 1 10 0v1"/>',
    decisoes: '<path d="M2.5 3h11v8H8l-3 2.5V11H2.5z"/>',
    mapa: '<path d="M1.75 3.75l4-1.5 4.5 1.5 4-1.5v10l-4 1.5-4.5-1.5-4 1.5zM5.75 2.25v10M10.25 3.75v10"/>',
  };
  const RELER = 45000, PARTES = { dados: "/api/tela-agentes", esperas: "/api/tela-agentes/esperas" };
  const CORTADA = '<path d="M2 2l12 12M8 12.75v.01M5.75 10.5a3.2 3.2 0 0 1 4.5 0M3.5 8a6.4 6.4 0 0 1 2.9-1.6M12.5 8a6.4 6.4 0 0 0-2.4-1.45M1.5 5.6a9.4 9.4 0 0 1 2.6-1.7M14.5 5.6A9.5 9.5 0 0 0 7 3.05"/>';
  const lim = (v, a, b) => Math.max(a, Math.min(v, Math.max(a, b)));
  const calmo = matchMedia("(prefers-reduced-motion: reduce)");

  function lerGuardado() {
    let lido;
    try { lido = JSON.parse(pref("mini", "{}")) || {}; } catch (error) { lido = {}; }
    const certo = { ...PADRAO, mostrar: { ...PADRAO.mostrar } };
    certo.ligada = lido.ligada === true;
    certo.apagada = lido.apagada === true;
    certo.deitada = lido.deitada === true;
    if (["direita", "esquerda", "cima", "baixo", "solto"].includes(lido.lado)) certo.lado = lido.lado;
    for (const campo of ["x", "y"]) if (Number.isFinite(lido[campo])) certo[campo] = lido[campo];
    if (certo.lado === "solto" && (certo.x === null || certo.y === null)) certo.lado = "direita";
    if (Array.isArray(lido.sabidas)) certo.sabidas = lido.sabidas.filter((k) => typeof k === "string");
    for (const nome of Object.keys(NOMES)) if (lido.mostrar?.[nome] === false) certo.mostrar[nome] = false;
    return certo;
  }
  let E = lerGuardado();
  const salvar = () => setPref("mini", JSON.stringify(E));

  // O que se vê só existe com a faixa ligada: desligada, não há nó, tecla, leitura nem pedido.
  let faixa = null, aviso = null, medio = null, menu = null, dica = null, contorno = null, escutas = null;
  let visto = [], apertou = 0, espia = 0, some = 0, conferidor = 0, quadro = 0, outros = false, tentando = false;
  let desenhado = "", decisoes = [], copiadas = new Map(), chats = new Map(), copiando = false, olhos = [];
  const relogios = { agentes: 0, mapa: 0 }, lidos = { agentes: 0, mapa: 0 }, esperas = { agentes: 0, mapa: 0 }, falhas = { agentes: false, mapa: false }, andando = {};
  const motivos = new Map(), figuras = new Map();  // o porquê já conferido de cada decisão; a miniatura de cada entrega

  const noQuadro = () => currentView() === "quadro" && innerWidth >= 700;
  const conexao = document.getElementById("conexao");
  const semLigacao = () => Boolean(conexao?.classList.contains("offline"));
  const desde = () => (conexao?.dataset.desde ? " desde " + new Date(conexao.dataset.desde).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : "");
  const mesa = (lado) => parseFloat(document.documentElement.style.getPropertyValue("--mesa-" + lado)) || 0;
  const deitada = (lado = E.lado) => lado === "cima" || lado === "baixo" || (lado === "solto" && E.deitada);

  // Dados ---------------------------------------------------------------------------------------------------------------
  // O que a tela e o painel Agentes guardam em `app.equipe`.
  function equipe() {
    const lido = app.equipe;
    if (!lido?.dados || lido.esperas === undefined) return null;
    const busca = app.busca;
    app.busca = "";
    let m;
    try { m = teamModel(lido.dados, lido.esperas, lido); } finally { app.busca = busca; }
    const chefes = m.bosses.filter((chefe) => chefe.person.turno && !chefe.person.fora).map((chefe) => ({ ...chefe, face: { ...chefe.face, nome: teamBoss(chefe.face.nome.replace(/^[$%]?\d+ · /, "")) },
      work: personWork(chefe.person), workingSince: chefe.person.desde, item: { desenvolvedores: [], agente: chefe.person } }));
    const parados = m.parado.map((entrada) => ({ ...entrada, interrompido: P.inter(entrada.person) }));
    return { trabalhando: [...chefes, ...m.trabalhando], parados: parados.sort((a, b) => Boolean(b.interrompido) - Boolean(a.interrompido)) };
  }
  // O que os agentes mostraram, sem o que o painel Mapa também não anuncia (o documento que só veio por link).
  const doMapa = () => P.mapa.ultima()?.itens.filter((item) => !item.quieto).sort((a, b) => a.visto - b.visto || b.quando - a.quando)
    .map((item) => ({ chave: item.id, face: item.rosto, nome: item.agente, titulo: item.titulo, em: item.hora, novo: !item.visto, item })) ?? null;
  // Cada grupo: null enquanto carrega, senão a lista.
  function grupos() {
    return [
      E.mostrar.agentes ? ["agentes", equipe()?.trabalhando ?? null] : null,
      E.mostrar.decisoes && P.decisoes ? ["decisoes", temDecisoes() ? perguntas() : null] : null,
      E.mostrar.mapa && P.mapa ? ["mapa", doMapa()?.filter((item) => item.novo) ?? null] : null,
    ].filter(Boolean);
  }
  // Uma por pergunta, na ordem do painel (quem pergunta mais de uma aparece mais de uma vez). Os outros chats não contam, como lá.
  const perguntas = (fora = false) => P.decisoes.agrupar().filter((grupo) => grupo.fora === fora).flatMap((grupo) => grupo.itens);
  const temDecisoes = () => Boolean(app.estado && app.decisoes && !(app.decisoes.erro && !app.decisoes.itens.length));
  // A primeira leitura falhou: não é "carregando" nem "ninguém".
  const falhou = (grupo) => ({ agentes: () => falhas.agentes && !equipe(), decisoes: () => Boolean(app.decisoes?.erro) && !temDecisoes(), mapa: () => falhas.mapa && !P.mapa.ultima() })[grupo]();
  const nomeAgente = (entrada) => entrada.nome || shortFront(entrada.face.nome);
  const faceDe = (item) => { const frente = P.decisoes.frenteDe(item); return frente ? { ...frente, papel: frente.papel === "orquestrador" ? "orquestrador" : "coordenador" } : { nome: "" }; };
  const balao = (item, lado) => h("span", { class: "mt-peca" }, forma("balao", faceDe(item), lado), P.decisoes.permissao(item) ? h("i", { class: "ap-pausa" }) : null);

  // Faixa ---------------------------------------------------------------------------------------------------------------
  const desenho = (d, classe) => { const no = h("span", { class: classe, "aria-hidden": "true" }); no.innerHTML = svg(d); return no; };
  const botao = (atributos, ...filhos) => h("button", { type: "button", ...atributos }, ...filhos);

  function cabeca(grupo, total, mostrados, cfg) {
    const conta = total && (grupo !== "agentes" || !mostrados) ? h("i", { class: "mt-conta " + grupo }, String(total)) : null;
    return botao({ class: "mt-abre", "data-chave": "abre", "data-a": "grupo", "data-g": grupo, "aria-haspopup": "dialog", "aria-expanded": String(medio?.grupo === grupo),
      "aria-label": `${NOMES[grupo]}${total === null ? (falhou(grupo) ? ": não foi possível ler" : ": carregando") : total ? ": " + total : ""}. Abrir` },
      h("span", { class: "mt-marca" }, desenho(DESENHOS[grupo], "mt-de"), desenho('<path d="M8 3.5v9M3.5 8h9"/>', "mt-mais")), cfg.rotulos ? h("small", {}, NOMES[grupo]) : null, conta);
  }
  function itens(grupo, lista, cfg) {
    const item = (chave, rotulo, linha, conteudo) => botao({ class: "mt-item", "data-chave": chave, "data-a": "item", "data-g": grupo, "data-k": chave, "data-dica": rotulo, "data-linha": linha, "aria-label": `${rotulo}, ${linha}` }, conteudo);
    if (grupo === "agentes") {
      const vistos = lista.slice(0, cfg.agentes), grade = !cfg.deitada && vistos.length > (innerHeight < 760 ? 3 : 4);
      const tamanho = cfg.deitada ? 32 : grade ? 27 : innerHeight < 760 ? 30 : 36;
      const nos = vistos.map((entrada) => item(entrada.key, nomeAgente(entrada), "trabalhando há " + tempo(entrada.workingSince), icone(entrada, tamanho, { luz: !semLigacao() })));
      return [grade ? [h("div", { class: "mt-grade", "data-chave": "grade" }, nos)] : nos, vistos.length];
    }
    const vistos = lista.slice(0, cfg[grupo]), pequeno = innerHeight < 760;
    if (grupo === "decisoes") return [vistos.map((primeira) => item(primeira.chave, P.decisoes.nomeDe(primeira) + " precisa de você", P.decisoes.prazoDe(primeira) || tempo(primeira.em), balao(primeira, cfg.deitada || !pequeno ? 37 : 32))), vistos.length];
    return [vistos.map((entrega) => item(entrega.chave, nomeAgente(entrega), entrega.titulo, h("span", { class: "mt-peca" }, forma("folha", entrega.face, cfg.deitada || !pequeno ? 39 : 35), h("i", { class: "mt-ponto" })))), vistos.length];
  }
  function conteudo(lidos, cfg) {
    const pega = botao({ class: "mt-pega", "data-chave": "pega", "data-a": "pega", "data-dica": "Arraste para mover", "data-linha": "Para um lado da tela ou solta no meio",
      "aria-label": "Mover a faixa. Arraste, ou use as setas; Shift com seta encosta num lado; R deita ou levanta; Enter abre as opções" }, desenho('<g class="cheio"><circle cx="6" cy="4" r="1.3"/><circle cx="10" cy="4" r="1.3"/><circle cx="6" cy="8" r="1.3"/><circle cx="10" cy="8" r="1.3"/><circle cx="6" cy="12" r="1.3"/><circle cx="10" cy="12" r="1.3"/></g>'));
    const chegou = E.apagada && temDecisoes() && perguntas().some((item) => !E.sabidas.includes(item.chave));
    const minimo = botao({ class: "mt-min", "data-chave": "min", "data-a": "minimizar", "data-dica": E.apagada ? "Voltar a faixa" : "Minimizar", "data-linha": E.apagada ? (chegou ? "Chegou uma decisão" : "") : "Fica apagada e o clique passa",
      "aria-label": E.apagada ? "Voltar a faixa" + (chegou ? ". Chegou uma decisão" : "") : "Minimizar a faixa" },
      desenho(E.apagada ? '<path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/>' : '<path d="M3.5 8h9"/>', "mt-de"), chegou ? h("i", { class: "mt-chegou" }) : null);
    const fim = botao({ class: "mt-fim", "data-chave": "fim", "data-a": "opcoes", "data-dica": "Opções", "data-linha": "", "aria-label": "Opções da faixa", "aria-haspopup": "menu" },
      desenho('<g class="cheio"><circle cx="3.5" cy="8" r="1.3"/><circle cx="8" cy="8" r="1.3"/><circle cx="12.5" cy="8" r="1.3"/></g>', "mt-de"));
    const rede = semLigacao() ? h("div", { class: "mt-rede", "data-chave": "rede", role: "status", title: "Sem ligação" + desde() }, desenho(CORTADA, "mt-de"), "Sem ligação") : null;
    const secoes = lidos.map(([grupo, lista]) => {
      const [nos, mostrados] = lista ? itens(grupo, lista, cfg) : [[], 0], resto = lista && mostrados ? lista.length - mostrados : 0;
      return h("div", { class: "mt-secao" + (lista && !lista.length ? " vazia" : ""), "data-chave": grupo }, cabeca(grupo, lista?.length ?? null, mostrados, cfg),
        lista ? nos : falhou(grupo) ? h("small", { class: "mt-falhou" }, "Não leu") : [1, 2].slice(0, cfg.deitada ? 1 : 2).map((n) => osso(grupo, "osso" + n)),
        resto > 0 ? botao({ class: "mt-resto", "data-chave": "resto", "data-a": "grupo", "data-g": grupo, "aria-label": `Mais ${resto} em ${NOMES[grupo]}` }, "+" + resto) : null);
    });
    const topo = cfg.deitada ? [pega, rede, secoes, h("div", { class: "mt-lado", "data-chave": "lado" }, minimo, fim)] : [h("div", { class: "mt-topo", "data-chave": "topo" }, pega, minimo), rede, secoes, fim];
    return topo;
  }
  // O lugar do ícone enquanto a leitura não chega, com a forma dele.
  const osso = (grupo, chave) => h("span", { class: "mt-osso " + grupo, "data-chave": chave, "aria-hidden": "true" }, grupo === "agentes" ? null : forma(grupo === "mapa" ? "folha" : "balao", { nome: "" }, 34));
  const classeDe = (cfg) => "mt" + (cfg.deitada ? " deitada" : "") + (cfg.justa ? " justa" : "") + (E.apagada ? " apagada" : "") + (semLigacao() ? " sem-ligacao" : "") + (apertando ? " arrastando" : "");
  let apertando = false;

  // Quanto cabe: um ícone a menos por vez no grupo maior; deitada, depois sem os nomes; por fim só os números.
  function encolher(cfg, lidos) {
    const ve = Object.fromEntries(lidos.map(([grupo, lista]) => [grupo, Math.min(cfg[grupo], lista?.length || 0)])), ordem = Object.keys(ve);
    const maior = ordem.reduce((a, b) => (ve[b] >= ve[a] ? b : a), ordem[0]);
    if (ve[maior] > 1) return { ...cfg, ...ve, [maior]: ve[maior] - 1 };
    if (ordem.some((grupo) => ve[grupo])) return cfg.deitada && cfg.rotulos ? { ...cfg, ...ve, rotulos: false } : { ...cfg, agentes: 0, decisoes: 0, mapa: 0, rotulos: true };
    if (cfg.rotulos) return { ...cfg, rotulos: false };
    return cfg.deitada && !cfg.justa ? { ...cfg, justa: true } : null;
  }
  function medir(lidos, cfg, cabe) {
    const sonda = h("div", { "aria-hidden": "true", style: "visibility:hidden;left:0;top:0;transition:none" });
    document.body.append(sonda);
    let largo, alto;
    for (;;) {
      sonda.className = classeDe(cfg).replace(" arrastando", "");
      fill(sonda, conteudo(lidos, cfg));
      largo = sonda.offsetWidth; alto = sonda.offsetHeight;
      const menor = (cfg.deitada ? largo : alto) > cabe && encolher(cfg, lidos);
      if (!menor) break;
      cfg = menor;
    }
    sonda.remove();
    return { cfg, largo, alto };
  }
  const caixaDe = (seletor) => document.querySelector(seletor)?.getBoundingClientRect();
  const trilho = () => document.querySelector(".conteudo > .borda-aviso:not([hidden])")?.getBoundingClientRect() || null;
  // O botão de ocultar ou mostrar os painéis que está à vista: a faixa não fica por baixo dele.
  const olho = () => [...document.querySelectorAll(".pn-olho:not([hidden])")].find((no) => no.offsetWidth && !no.closest(".navegacao"))?.getBoundingClientRect() || null;
  // O vão da linha do título, entre o nome da tela e a primeira coisa à direita; com o botão dos painéis no meio, o lado maior.
  function vao() {
    const esq = (caixaDe("#visao-titulo")?.right || 0) + 16, botao = olho();
    const acoes = [...document.querySelectorAll(".projeto-acoes > *")].filter((no) => no.offsetWidth).map((no) => no.getBoundingClientRect().left);
    const dir = Math.min(innerWidth, ...acoes) - 16;
    if (!botao || botao.top > 80 || botao.right < esq || botao.left > dir) return { esq, largo: dir - esq };
    return botao.left - esq >= dir - botao.right ? { esq, largo: botao.left - 8 - esq } : { esq: botao.right + 8, largo: dir - botao.right - 8 };
  }
  // Para um lado, o que mostrar e onde. O guardado não muda: janela menor só corta o que se vê.
  function planejar(lidos, lado) {
    const em = deitada(lado), baixa = innerHeight < 760, area = caixaDe(".area-trabalho"), piso = trilho()?.top ?? innerHeight;
    const cfg = { deitada: em, rotulos: true, agentes: 99, decisoes: em ? 5 : baixa ? 3 : 5, mapa: em ? 3 : baixa ? 2 : 3 };
    const topo = Math.max(8, ...[...document.querySelectorAll(".barra-filtro > *")].filter((no) => no.offsetWidth).map((no) => no.getBoundingClientRect().bottom + 6));
    const linha = lado === "cima" ? vao() : null, abaixo = lado === "esquerda" ? Math.max(0, ...[...document.querySelectorAll("#abas button, #abas summary")].filter((no) => no.offsetParent).map((no) => no.getBoundingClientRect().bottom)) + 8 : 0;
    let cabe = em ? innerWidth - 16 : innerHeight - 16, cima = abaixo, baixo = innerHeight - 8, aoLado = false;
    if (lado === "cima") cabe = linha.largo;
    if (lado === "baixo") cabe = area.width - 16;
    if (lado === "direita" && E.y === null) cabe = piso - topo - 4;  // não sobe sobre os filtros nem desce sobre o trilho
    if (lado === "esquerda") cabe = innerHeight - abaixo - 8;
    let m = medir(lidos, cfg, cabe);
    const tem = lidos.some(([, lista]) => lista?.length);
    if (lado === "esquerda" && tem && !lidos.some(([grupo, lista]) => Math.min(m.cfg[grupo], lista?.length || 0))) { aoLado = true; [cima, baixo] = [topo, piso - 4]; m = medir(lidos, cfg, baixo - cima); }  // ao lado do menu, fica entre os filtros e o trilho
    let x, y;
    if (lado === "cima") { x = lim(linha.esq + (linha.largo - m.largo) / 2, 8, innerWidth - m.largo - 8); y = 0; }
    else if (lado === "baixo") { x = lim(E.x ?? area.left + (area.width - m.largo) / 2, area.left + 8, area.right - m.largo - 8); y = (trilho()?.top - 2 || innerHeight) - m.alto;
      const o = olho();
      if (o && o.bottom > y && x < o.right + 8 && o.left - 8 < x + m.largo) {  // ao lado do botão, no lado mais perto que couber; senão, acima dele
        const lugares = [o.left - 8 - m.largo, o.right + 8].filter((cx) => cx >= area.left + 8 && cx + m.largo <= area.right - 8).sort((a, b) => Math.abs(a - x) - Math.abs(b - x));
        if (lugares.length) [x] = lugares; else y = o.top - 8 - m.alto;
      } }
    else if (lado === "direita") { x = innerWidth - mesa("dir") - m.largo; y = E.y === null ? Math.max(topo, Math.min(138, piso - m.alto - 4)) : lim(E.y, 8, innerHeight - m.alto - 8); }
    else if (lado === "esquerda") { x = aoLado ? caixaDe(".navegacao").right : 0; y = lim(E.y ?? (aoLado ? 138 : cima), cima, Math.max(cima, baixo - m.alto)); }
    else { x = lim(E.x, 8, innerWidth - m.largo - 8); y = lim(E.y, 8, innerHeight - m.alto - 8); }
    return { ...m, lado, x: Math.round(x), y: Math.round(y) };
  }
  // Quanto a faixa encostada cobre do Quadro, para a rolagem passar dela. Só escreve o que mudou: a variável chega aos cards.
  function cobrir() {
    const casa = document.getElementById("conteudo"), c = casa.getBoundingClientRect(), t = trilho();
    // Pelo layout: no meio do movimento, getBoundingClientRect diria um lugar de passagem.
    const m = faixa && !faixa.hidden ? { left: faixa.offsetLeft, top: faixa.offsetTop, right: faixa.offsetLeft + faixa.offsetWidth } : null;
    const quer = { "--cobre-esq": m && E.lado === "esquerda" ? m.right - c.left : 0, "--cobre-dir": m && E.lado === "direita" ? c.right - m.left : 0, "--cobre-baixo": m && E.lado === "baixo" ? (t ? t.top : c.bottom) - m.top : 0 };
    for (const [nome, valor] of Object.entries(quer)) {
      const texto = valor > 0 ? Math.round(valor) + "px" : "";
      if (casa.style.getPropertyValue(nome) !== texto) casa.style.setProperty(nome, texto);
    }
  }

  function desenhar() {
    if (!faixa || apertando) return;
    const some_ = !noQuadro();
    faixa.hidden = some_;
    if (some_) { desenhado = ""; fecharMedio(); fecharMenu(); esconderDica(); return cobrir(); }
    const lidos = grupos();
    decisoes = temDecisoes() ? [...perguntas(), ...perguntas(true)] : [];
    // O Quadro é refeito a cada leitura; a faixa só é medida e refeita quando muda o que ela mostra ou o lugar.
    const agora = retrato(lidos);
    if (agora === desenhado) { cobrir(); if (medio) pintar(); return; }
    desenhado = agora;
    const p = planejar(lidos, E.lado), foco = faixa.contains(document.activeElement) ? document.activeElement : null, chave = foco && [foco.dataset.a, foco.dataset.g, foco.dataset.k];
    faixa.className = classeDe(p.cfg);
    faixa.dataset.lado = p.lado;
    patchChildren(faixa, h("div", {}, conteudo(lidos, p.cfg)));
    faixa.querySelectorAll(".mt-secao, .mt-pega, .mt-rede, .mt-fim").forEach((no) => { no.inert = E.apagada; });
    Object.assign(faixa.style, { left: p.x + "px", top: p.y + "px" });
    if (chave && !foco.isConnected) faixa.querySelector(`[data-a="${chave[0]}"]${chave[1] ? `[data-g="${chave[1]}"]` : ""}${chave[2] ? `[data-k="${CSS.escape(chave[2])}"]` : ""}`)?.focus({ preventScroll: true });
    cobrir();
    if (medio) pintar();
  }
  function retrato(lidos) {
    const itens = lidos.map(([grupo, lista]) => [grupo, !lista && falhou(grupo), lista && lista.map((x) => [x.key || x.chave, x.waits?.length, x.face?.nome || x.frente?.nome, x.face?.cor || x.frente?.cor, x.titulo, x.espera])]);
    const caixa = (no) => { const r = no.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
    const volta = [".area-trabalho", ".navegacao", ".conteudo > .borda-aviso:not([hidden])", "#visao-titulo"].map((seletor) => document.querySelector(seletor)).concat(
      [...document.querySelectorAll(".barra-filtro > *, .projeto-acoes > *, #abas button, #abas summary, .pn-olho:not([hidden])")]).map((no) => no && caixa(no));
    return JSON.stringify([E, innerWidth, innerHeight, mesa("esq"), mesa("dir"), semLigacao(), Math.floor(Date.now() / 60000), medio?.grupo, itens, volta]);
  }
  const rever = () => { cancelAnimationFrame(quadro); quadro = requestAnimationFrame(desenhar); };

  // Dica ----------------------------------------------------------------------------------------------------------------
  const esconderDica = () => { dica?.remove(); dica = null; };
  // Ao lado da faixa em pé; abaixo ou acima da deitada.
  function junto(no, ancora) {
    const t = faixa.getBoundingClientRect(), r = ancora.getBoundingClientRect(), l = no.offsetWidth, a = no.offsetHeight, emPe = !faixa.classList.contains("deitada");
    const x = emPe ? (t.left + t.width / 2 > innerWidth / 2 ? t.left - l - 8 : t.right + 8) : r.left + r.width / 2 - l / 2;
    const y = emPe ? r.top + r.height / 2 - a / 2 : t.top + t.height / 2 < innerHeight / 2 ? t.bottom + 8 : t.top - a - 8;
    Object.assign(no.style, { left: lim(x, 8, innerWidth - l - 8) + "px", top: lim(y, 8, innerHeight - a - 8) + "px" });
  }
  function mostrarDica(alvo) {
    esconderDica();
    if (medio || menu || apertando) return;
    dica = h("div", { class: "mt-dica", role: "tooltip" }, h("b", {}, alvo.dataset.dica), alvo.dataset.linha ? h("span", {}, alvo.dataset.linha) : null);
    document.body.append(dica);
    junto(dica, alvo);
  }

  // Médio ---------------------------------------------------------------------------------------------------------------
  function abrirMedio(grupo, { preso = false, foco = null, teclado = false } = {}) {
    if (E.apagada) return;
    if (foco || medio?.grupo !== grupo) esquecerFalhas();
    clearTimeout(espia); clearTimeout(some); esconderDica(); fecharMenu();
    const mesmo = medio?.grupo === grupo, de = (medio?.no || secaoDe(grupo))?.getBoundingClientRect(), trocou = Boolean(medio);
    if (!mesmo) {
      medio?.no.remove();
      outros = false;
      const no = h("section", { class: "mm", role: "dialog", "aria-label": NOMES[grupo], tabindex: "-1" });
      medio = { grupo, no, foco, preso };
      faixa.after(no);
      no.addEventListener("pointerenter", (e) => { clearTimeout(some); medio.sobre = e.pointerType !== "touch"; });
      no.addEventListener("pointerleave", () => { if (medio?.no === no) medio.sobre = false; sair(); });
      no.addEventListener("pointerdown", () => { medio.preso = true; apertou = Date.now(); clearTimeout(some); });
      no.addEventListener("click", clicar);
    } else Object.assign(medio, { preso: preso || medio.preso, foco: foco ?? medio.foco });
    for (const no of faixa.querySelectorAll(".mt-abre")) no.setAttribute("aria-expanded", String(no.dataset.g === grupo));
    pintar();
    if (teclado) (medio.no.querySelector("[data-primeiro]") || medio.no.querySelector("button, a") || medio.no).focus();
    if (!mesmo && de && !calmo.matches) {  // o fundo cresce do grupo, ou do médio que estava aberto, e o conteúdo aparece no fim
      medio.no.animate([{ ...encaixe(medio.no, de), opacity: trocou ? 1 : 0 }, { transformOrigin: "0 0", transform: "none", opacity: 1 }], { duration: 210, easing: "cubic-bezier(.2,.8,.2,1)" });
      for (const parte of medio.no.children) parte.animate([{ opacity: 0 }, { opacity: 0, offset: .55 }, { opacity: 1 }], 210);
    }
    if (grupo === "mapa") figurar();
  }
  const secaoDe = (grupo) => faixa?.querySelector(`.mt-secao[data-chave="${grupo}"]`);
  const encaixe = (no, r) => { const n = no.getBoundingClientRect(); return { transformOrigin: "0 0", transform: `translate(${r.left - n.left}px, ${r.top - n.top}px) scale(${r.width / n.width}, ${r.height / n.height})` }; };
  function fecharMedio(volta) {
    clearTimeout(espia); clearTimeout(some);
    if (!medio) return;
    const { no, grupo } = medio;
    const para = secaoDe(grupo)?.getBoundingClientRect();
    medio = null;
    if (calmo.matches || !para) no.remove();
    else {
      no.classList.add("saindo");
      no.inert = true;
      no.animate([{ transformOrigin: "0 0", transform: "none", opacity: 1 }, { ...encaixe(no, para), opacity: 0 }], { duration: 160, easing: "ease-in", fill: "forwards" }).finished.finally(() => no.remove());
    }
    for (const item of faixa?.querySelectorAll(".mt-abre") || []) item.setAttribute("aria-expanded", "false");
    if (volta) faixa?.querySelector(`.mt-abre[data-g="${grupo}"]`)?.focus();
  }
  const sair = () => { clearTimeout(espia); if (medio && !medio.preso) some = setTimeout(fecharMedio, 380); };

  const lendo = () => h("div", { class: "mm-lendo", role: "status", "aria-label": "Carregando" }, [1, 2, 3].map((n) => h("div", { "data-chave": "l" + n }, h("i"), h("span", {}, h("i"), h("i")))));
  const semLer = (grupo, texto) => (falhou(grupo) ? { conta: "", corpo: h("p", { class: "mm-vazio" }, texto), falhou: true } : { conta: "Carregando", corpo: lendo() });
  function medioAgentes() {
    const lido = equipe();
    if (!lido) return semLer("agentes", "Os agentes não foram lidos.");
    const um = (entrada) => {
      const aberto = medio.foco === entrada.key, faz = entrada.work?.texto || "", card = entrada.work?.card;
      const ativos = [...(entrada.item?.desenvolvedores || []).filter((pessoa) => pessoa.turno).map((pessoa) => [teamRole(pessoa), personWork(pessoa).texto]),
        ...(entrada.item?.agente?.ajudantes || []).map((ajuda) => [helperRole(ajuda.tipo || ""), ajuda.descricao || ""])];
      return h("div", { class: "mm-um" + (aberto ? " aberto" : ""), "data-chave": entrada.key },
        botao({ class: "mm-linha", "data-a": "agente", "data-k": entrada.key, "aria-expanded": String(aberto) }, icone(entrada, 40),
          h("span", { class: "mm-txt" }, h("b", {}, h("span", {}, nomeAgente(entrada)), h("small", {}, tempo(entrada.workingSince))), h("span", {}, faz)),
          aberto ? null : h("span", { class: "mm-cargos", "aria-label": ativos.map(([quem]) => quem).join(", ") }, ativos.slice(0, 4).map(([quem]) => P.cargo(quem, entrada.face.cor)))),
        aberto ? h("div", { class: "mm-mais" }, ativos.map(([quem, oque], i) => h("p", { class: "mm-ativo", "data-chave": "q" + i }, P.cargo(quem, entrada.face.cor), h("b", {}, quem), h("span", {}, oque))),
          h("div", { class: "mm-acoes" }, entrada.person?.link ? h("a", { class: "botao primario", href: entrada.person.link }, "Abrir o chat") : null,
            card ? botao({ class: "botao", "data-a": "card", "data-k": card.id }, "Abrir o card") : null,
            botao({ class: "botao discreto", "data-a": "painel", "data-k": entrada.key }, "Abrir no painel"))) : null);
    };
    return { conta: lido.trabalhando.length ? `${lido.trabalhando.length} trabalhando` : "", corpo: [
      lido.trabalhando.length ? h("div", { class: "mm-grade" }, lido.trabalhando.map(um)) : h("p", { class: "mm-vazio" }, "Ninguém trabalhando agora."),
      lido.parados.length ? [h("p", { class: "mm-sub" }, "Parados"), h("div", { class: "mm-parados" }, lido.parados.map((entrada) =>
        botao({ "data-chave": entrada.key, "data-a": "painel", "data-k": entrada.key }, icone(entrada, 24, { luz: false }), nomeAgente(entrada), entrada.interrompido ? P.textoParou(entrada.interrompido) : null)))] : null] };
  }
  const vivas = () => (temDecisoes() ? [...perguntas(), ...perguntas(true)] : []);
  const achar = (chave) => vivas().find((item) => item.chave === chave) || decisoes.find((item) => item.chave === chave);
  // Com o mouse ou o teclado no médio, a lista fica onde está e com o texto que tinha, como no painel: o que sumiu avisa no lugar e o resto entra depois.
  const segura = () => Boolean(medio?.grupo === "decisoes" && medio.lista?.length && (medio.sobre || medio.no.querySelector(":focus-visible")));
  const bloqueada = (item) => app.decisoes.itens.some((outra) => outra.chave === item.chave && !outra.marca);  // está na leitura, sem marca, e não pode aparecer
  const saida = (item) => ({ depois: "Deixada para depois.", descartada: "Descartada." })[app.decisoes.itens.find((outra) => outra.chave === item.chave)?.marca] || "Já não espera por você.";
  function arrumar() {
    const novos = [false, true].flatMap((fora) => perguntas(fora).map((item) => ({ item, fora, saiu: false })));
    if (segura()) {
      medio.lista = medio.lista.map(({ item, fora }) => {
        const agora = novos.find((linha) => linha.item.chave === item.chave)?.item;
        if (agora) return { item: P.decisoes.marcaDe(agora) === P.decisoes.marcaDe(item) ? agora : item, fora, saiu: false };
        return bloqueada(item) ? null : { item, fora, saiu: true };
      }).filter(Boolean);
      const ordem = (lista) => lista.map(({ item, fora, saiu }) => P.decisoes.marcaDe(item) + fora + saiu).join();
      medio.pendente = ordem(medio.lista) !== ordem(novos);
    } else [medio.lista, medio.pendente] = [novos, false];
  }
  const copiaDe = (item) => { const feita = copiadas.get(item.chave); return feita?.marca === P.decisoes.marcaDe(item) ? feita : null; };
  function colou(item) {
    const feita = copiaDe(item), chat = chats.get(item.chave);
    return h("div", { class: "mm-copiada", "data-chave": "copiada", role: "status" }, h("span", {}, !feita.ok ? "Não copiou. Abra o painel para copiar." : chat?.modo === "comando" ? "Copiada. O chat está no terminal:" : "Copiada. Cole no chat com Ctrl+V"),
      chat?.texto ? (chat.modo === "comando" ? h("pre", {}, chat.texto) : h("span", {}, chat.texto)) : null,
      feita.ok ? botao({ class: "botao discreto pequeno", "data-a": "chat", "data-k": item.chave }, "Abrir o chat") : null);
  }
  // O porquê só aparece depois de o servidor dizer que a conversa não é da empresa, como no painel. Um pedido, e só da decisão aberta.
  async function conferirMotivo(item) {
    const marcada = P.decisoes.marcaDe(item);
    motivos.set(marcada, "lendo");
    try { motivos.set(marcada, (await chatRequest("/api/decisoes/" + encodeURIComponent(item.chave))).espera_desde === item.espera_desde ? "ok" : "nao"); } catch (error) { motivos.set(marcada, "falhou"); }
    if (medio?.grupo === "decisoes" && medio.foco === item.chave) pintar();
  }
  // Quem falhou é pedido de novo só quando a pessoa reabre a decisão: redesenhar não pede.
  const esquecerFalhas = () => { for (const [marcada, como] of motivos) if (como === "falhou") motivos.delete(marcada); };
  function porque(item) {
    const sobre = item.campos?.sobre;
    if (!sobre || !P.decisoes.temResposta(item)) return sobre || "";
    const visto = motivos.get(P.decisoes.marcaDe(item));
    if (!visto) conferirMotivo(item);
    return visto === "ok" ? sobre : "";
  }
  const nome = (item) => h("span", { class: P.decisoes.frenteDe(item) ? "coord" : null, ...P.decisoes.cores(item) }, P.decisoes.nomeDe(item));
  function medioDecisoes() {
    const d = P.decisoes;
    if (!temDecisoes()) return semLer("decisoes", "As decisões não foram lidas.");
    arrumar();
    const agora = medio.foco && vivas().find((item) => item.chave === medio.foco), era = medio.foco && !agora && [medio.aberta, ...decisoes].find((item) => item?.chave === medio.foco);
    const aberta = medio.aberta = agora || (era && !bloqueada(era) ? era : null), minhas = medio.lista.filter(({ fora, saiu }) => !fora && !saiu).map(({ item }) => item);
    if (!aberta) medio.foco = null;
    const conta = minhas.length ? [minhas.length === 1 ? "Precisa de você " : "Precisam de você ", h("b", {}, minhas.length)] : "";
    if (aberta) {
      const sobre = agora ? porque(aberta) : "", marcada = d.marcaDe(aberta), espera = semLigacao();
      const marcar = (marca, texto) => botao({ class: "botao discreto", "data-a": "marcar", "data-marca": marca, "data-k": aberta.chave, "data-m": marcada, disabled: espera ? "" : null, title: espera ? "Espera a ligação voltar" : null }, texto);
      const trocar = minhas.length > 1 ? h("span", { class: "mm-trocar" }, minhas.slice(0, 6).map((item) =>
        botao({ class: "mm-outra", "data-chave": item.chave, "data-a": "ver", "data-k": item.chave, title: d.nomeDe(item), "aria-label": "Ver a decisão de " + d.nomeDe(item), "aria-current": item.chave === aberta.chave ? "true" : null }, balao(item, 30)))) : null;
      return { conta, fim: [botao({ class: "botao discreto pequeno", "data-a": "lista", "data-k": aberta.chave }, "Ver a lista"), trocar], corpo: h("div", { class: "mm-aberta", "data-chave": "a" + aberta.chave },
        h("div", { class: "mm-de" }, balao(aberta, 44), h("b", {}, d.nomeDe(aberta)), h("small", {}, d.permissao(aberta) ? "Pede permissão" : d.prazoDe(aberta) || tempo(aberta.em))),
        h("p", { class: "mm-q" }, d.pergunta(aberta)), sobre ? h("p", { class: "mm-sobre" }, sobre) : null,
        aberta.recomendacao ? h("div", { class: "mm-rec" }, h("small", {}, "Recomendado"), aberta.recomendacao) : null,
        !agora ? h("p", { class: "mm-saiu", role: "status" }, saida(aberta)) : copiaDe(aberta) ? colou(aberta) : null,
        !agora ? null : h("div", { class: "mm-acoes" }, copiaDe(aberta) ? null : [aberta.recomendacao
          ? botao({ class: "botao primario", "data-a": "responder", "data-k": aberta.chave, "data-m": marcada, "data-primeiro": true }, "Responder com o recomendado")
          : botao({ class: "botao primario", "data-a": "chat", "data-k": aberta.chave, "data-primeiro": true }, aberta.link || aberta.chat ? "Responder no chat" : "Responder no card"),
          aberta.recomendacao && (aberta.link || aberta.chat) ? botao({ class: "botao discreto", "data-a": "chat", "data-k": aberta.chave }, "Abrir o chat") : null],
          marcar("depois", "Deixar para depois"), marcar("descartada", "Descartar")),
        agora && chats.get(aberta.chave)?.texto && !copiaDe(aberta) ? h("pre", { class: "mm-comando" }, chats.get(aberta.chave).texto) : null) };
    }
    const linha = ({ item, saiu }) => h("div", { class: "mm-dec", "data-chave": item.chave },
      botao({ class: "mm-ver", "data-a": "ver", "data-k": item.chave }, balao(item, 40), h("span", { class: "mm-txt" },
        h("b", {}, nome(item), h("small", {}, d.prazoDe(item) || tempo(item.em))), h("span", { class: "q" }, d.fala(item)),
        h("small", {}, saiu ? saida(item) : item.recomendacao ? ["Recomendado: ", h("em", {}, item.recomendacao)] : d.permissao(item) ? "Pede permissão" : "Sem recomendação"))),
      saiu ? null : copiaDe(item) ? colou(item) : item.recomendacao ? botao({ class: "botao mm-responder", "data-a": "responder", "data-k": item.chave, "data-m": d.marcaDe(item), "aria-label": "Responder com o recomendado: " + item.recomendacao }, "Responder")
        : botao({ class: "botao mm-responder", "data-a": "ver", "data-k": item.chave }, d.permissao(item) ? "Ver o pedido" : "Ver"));
    const dentro = medio.lista.filter(({ fora }) => !fora), fora = medio.lista.filter((uma) => uma.fora);
    return { conta, corpo: [dentro.length ? dentro.map(linha) : h("p", { class: "mm-vazio" }, "Ninguém precisa de você."),
      fora.length ? botao({ class: "mm-fora", "data-chave": "fora", "data-a": "outros", "aria-expanded": String(outros) }, "Outros chats", h("small", {}, fora.filter(({ saiu }) => !saiu).length)) : null, outros ? fora.map(linha) : null] };
  }
  // A miniatura de cada entrega, uma de cada vez e só com o médio do Mapa aberto.
  const chaveDaFigura = ({ item }) => item.id + " " + item.hora;
  async function figurar() {
    if (andando.figuras) return;
    andando.figuras = true;
    const falta = ({ item }) => !item.falha && !item.miniatura && item.arquivo && ["desenho", "imagem"].includes(item.tipo);
    for (;;) {
      const lista = medio?.grupo === "mapa" ? (doMapa() || []) : [], entrega = lista.slice(0, 12).find((uma) => falta(uma) && !figuras.has(chaveDaFigura(uma)));
      if (!entrega) break;
      const copia = await P.mapa.baixarCopia(entrega.item, new Set(), 4).catch(() => "");
      figuras.set(chaveDaFigura(entrega), copia || "");
      if (medio?.grupo === "mapa") pintar();
    }
    andando.figuras = false;
  }
  function medioMapa() {
    const lista = doMapa();
    if (!lista) return semLer("mapa", "O Mapa não foi lido.");
    const novas = lista.filter((entrega) => entrega.novo).length;
    const figura = (entrega) => { const copia = entrega.item.miniatura || figuras.get(chaveDaFigura(entrega)); return copia ? h("img", { src: copia === P.mapa.ORIGINAL ? entrega.item.arquivo : copia, alt: "", draggable: "false" }) : forma("folha", entrega.face, 46); };
    return { conta: novas ? `${novas} ${novas === 1 ? "novo" : "novos"}` : "", corpo: lista.length ? h("div", { class: "mm-entregas" }, lista.map((entrega) =>
      botao({ class: "mm-entrega" + (entrega.novo ? " novo" : ""), "data-chave": entrega.chave, "data-a": "painel", "data-k": entrega.chave }, h("span", { class: "mm-figura" }, figura(entrega)),
        h("span", { class: "mm-pe" }, forma("folha", entrega.face, 32), h("span", { class: "mm-txt" }, h("b", {}, h("span", {}, nomeAgente(entrega)), h("small", {}, tempo(entrega.em)), entrega.novo ? h("small", { class: "novo" }, "novo") : null), h("span", {}, entrega.titulo))))))
      : h("p", { class: "mm-vazio" }, "Nada foi mostrado ainda.") };
  }

  function pintar() {
    const { grupo, no } = medio, { conta, fim, corpo, falhou: semNada } = { agentes: medioAgentes, decisoes: medioDecisoes, mapa: medioMapa }[grupo]();
    const tinha = no.contains(document.activeElement) ? [document.activeElement.dataset?.a, document.activeElement.dataset?.k] : null;
    const expandir = botao({ class: "mm-painel", "data-chave": "painel", "data-a": "painel", "data-k": medio.foco || "", "aria-label": `Abrir ${NOMES[grupo]} como painel`, title: "Abrir como painel" },
      desenho('<path d="M9.5 2.5h4v4M13.5 2.5 9 7M6.5 13.5h-4v-4M2.5 13.5 7 9"/>', "mt-de"));
    patchChildren(no, h("div", {}, h("header", { class: "mm-topo", "data-chave": "topo" }, expandir, h("h2", {}, NOMES[grupo]), h("span", { class: "mm-n" }, conta || null), h("span", { class: "mm-fim" }, fim || null)),
      h("div", { class: "mm-corpo", "data-chave": "corpo" }, rede(grupo, semNada), corpo)));
    no.querySelectorAll(".agt-icone.gira").forEach((icone_) => teamAway?.observe(icone_));
    lugar();
    if (tinha && !no.contains(document.activeElement)) (no.querySelector(`[data-a="${tinha[0]}"][data-k="${CSS.escape(tinha[1] || "")}"]`) || no.querySelector("[data-primeiro], button, a") || no).focus({ preventScroll: true });
  }
  function rede(grupo, semNada) {
    const velha = { agentes: falhas.agentes, decisoes: app.decisoes?.erro || app.decisoes?.falhou, mapa: falhas.mapa }[grupo];
    // Na lista parada, o aviso não entra nem sai de cima dela: as linhas andariam sob o mouse.
    if (segura() && !medio.foco) {
      if (!medio.rede) { if (semLigacao() || velha) medio.pendente = true; return null; }
      if (!semLigacao() && !velha) { medio.pendente = true; return h("div", { class: "mm-rede", "data-chave": "rede", role: "status" }, desenho(CORTADA, "mt-de"), h("span", {}, "Lido de novo."), botao({ class: "botao pequeno", "data-a": "tentar", "data-k": "", disabled: "" }, "Tentar de novo")); }
    }
    medio.rede = Boolean(semLigacao() || velha);
    if (!medio.rede) return null;
    const texto = semLigacao() ? `Sem ligação${desde()}.` + (semNada ? "" : " Isto é o que já tinha chegado.") : semNada ? "A leitura falhou." : "Lista desatualizada: a leitura falhou.";
    return h("div", { class: "mm-rede", "data-chave": "rede", role: "status" }, desenho(CORTADA, "mt-de"), h("span", {}, texto), botao({ class: "botao pequeno", "data-a": "tentar", "data-k": "", disabled: tentando ? "" : null }, tentando ? "Tentando" : "Tentar de novo"));
  }
  async function tentar() {
    if (tentando) return;
    tentando = true;
    pintar();
    await Promise.all([loadDecisions(), ler("agentes", true), ler("mapa", true)]);
    tentando = false;
    if (!faixa) return;
    dizer(app.decisoes?.erro ? "Ainda sem ligação." : semLigacao() ? "O Tasks respondeu. Ligando de novo." : "Lido de novo.");
    if (app.decisoes?.erro) announce("Ainda sem ligação.");
    desenhar();
  }
  function lugar() {
    const { no, grupo } = medio, t = faixa.getBoundingClientRect(), janela = [innerWidth, innerHeight, medio.foco, outros, E.lado].join();
    if (segura() && medio.janela === janela) return void (no.style.top = lim(parseFloat(no.style.top), 8, (no.dataset.para === "cima" ? t.top : innerHeight - 8) - no.offsetHeight) + "px");  // a faixa mudou de tamanho: o médio não anda sob o mouse
    medio.janela = janela;
    const secao = faixa.querySelector(`.mt-secao[data-chave="${grupo}"]`)?.getBoundingClientRect() || t;
    if (faixa.classList.contains("deitada")) {
      const baixo = t.top + t.height / 2 < innerHeight / 2;
      Object.assign(no.style, { width: Math.min(LARGURA[grupo], innerWidth - 16) + "px", maxHeight: (baixo ? innerHeight - t.bottom : t.top) - 16 + "px" });
      Object.assign(no.style, { left: lim(secao.left + secao.width / 2 - no.offsetWidth / 2, 8, innerWidth - no.offsetWidth - 8) + "px", top: (baixo ? t.bottom + 8 : t.top - no.offsetHeight - 8) + "px" });
      no.dataset.para = baixo ? "baixo" : "cima";
      return;
    }
    const esquerda = t.left + t.width / 2 > innerWidth / 2;
    Object.assign(no.style, { width: Math.min(LARGURA[grupo], (esquerda ? t.left : innerWidth - t.right) - 16) + "px", maxHeight: innerHeight - 16 + "px" });
    Object.assign(no.style, { left: (esquerda ? t.left - no.offsetWidth - 8 : t.right + 8) + "px", top: lim(secao.top, 8, innerHeight - no.offsetHeight - 8) + "px" });
    no.dataset.para = esquerda ? "esquerda" : "direita";
  }

  // Responder ------------------------------------------------------------------------------------------------------------
  // A mesma proteção do painel Decisões: a mesma chave volta quando o chat repete a pergunta, então quem diz que é outra é
  // a marca (hora, texto e recomendação), conferida antes e depois de copiar.
  const viva = (marcada) => vivas().find((item) => P.decisoes.marcaDe(item) === marcada);
  function dizer(texto) { aviso.textContent = ""; aviso.textContent = texto; }
  // Só a linha em que a pessoa agiu troca já, mesmo com a lista parada.
  const mudou = (chave) => { const agora = vivas().find((item) => item.chave === chave); if (medio?.lista && agora) medio.lista = medio.lista.map((linha) => (linha.item.chave === chave ? { ...linha, item: agora } : linha)); dizer("Essa decisão mudou ou já não espera por você. Leia de novo antes de responder."); announce("Essa decisão mudou ou já não espera por você."); desenhar(); };
  // `marcada` é a marca que o botão levava quando foi desenhado, e o item é o que tem essa marca agora: só se copia o que está escrito na tela.
  async function responder(chave, marcada) {
    if (copiando) return;
    const item = viva(marcada);
    if (!item) return mudou(chave);
    copiando = true;
    let ok = true;
    try { await navigator.clipboard.writeText(P.decisoes.limpo(item.recomendacao)); } catch (error) { ok = false; }
    copiando = false;
    if (!viva(marcada)) return mudou(chave);
    copiadas.set(item.chave, { marca: marcada, ok });
    if (medio) { medio.preso = true; pintar(); }
    dizer(ok ? "Resposta copiada. Cole no chat com Ctrl+V." : "Não copiou a resposta.");
    if (ok) await abrirChat(item);
  }
  // Marca pela mesma função da tela e do painel, que mostra o Desfazer; antes, confere se a pergunta ainda é a que estava na tela.
  function marcar(chave, marca, marcada, teclado) {
    const item = viva(marcada);
    if (!item) return mudou(chave);
    if (semLigacao()) return;
    medio.foco = medio.lista = null;
    markDecisions([item.chave], marca, { keyboard: teclado, back: () => { if (faixa) abrirMedio("decisoes", { preso: true, foco: item.chave, teclado: true }); } });
    if (medio) pintar();
  }
  const seguir = (endereco) => { const link = h("a", { href: endereco, hidden: true }); document.body.append(link); link.click(); link.remove(); };
  // Nunca mexe na área de transferência, que pode estar com a resposta: o comando do terminal aparece na tela.
  async function abrirChat(item) {
    if (item.link) return seguir(item.link);
    if (!item.chat) return item.tarefa ? openTask(item.tarefa) : null;
    try {
      const lido = await chatRequest("/api/conversas", { acao: "abrir", agente: item.chat.agente, conversa: item.chat.conversa });
      if (lido.modo === "link") return seguir(lido.url);
      chats.set(item.chave, lido.modo === "comando" || lido.modo === "aviso" ? { modo: lido.modo, texto: lido.texto } : null);
    } catch (error) { chats.set(item.chave, { modo: "aviso", texto: "O chat não abriu: " + error.message }); }
    if (medio) pintar();
  }

  // Abrir no painel ------------------------------------------------------------------------------------------------------
  function abrirPainel(id, foco, teclado) {
    const de = faixa.querySelector(`.mt-abre[data-g="${id}"]`);
    fecharMedio();
    window.dispatchEvent(new CustomEvent("mesa:abrir", { detail: { id, foco: foco || null, de, teclado } }));
  }

  // Opções, lado e tamanho ------------------------------------------------------------------------------------------------
  function fecharMenu() { menu?.remove(); menu = null; }
  function opcoes(ancora) {
    if (menu) return fecharMenu();
    fecharMedio(); esconderDica();
    const item = (texto, acao, marcado) => botao({ role: marcado === undefined ? "menuitem" : "menuitemcheckbox", tabindex: "-1", "aria-checked": marcado === undefined ? null : String(marcado),
      onclick: () => { fecharMenu(); acao(); faixa?.querySelector(".mt-fim")?.focus({ preventScroll: true }); } }, texto);
    const grupo = Object.keys(NOMES).filter((nome) => nome !== "mapa" || P.mapa).map((nome) => item("Mostrar " + NOMES[nome], () => { E.mostrar[nome] = !E.mostrar[nome]; salvar(); desenhar(); lerTudo(); }, E.mostrar[nome]));
    menu = h("div", { class: "mt-menu", role: "menu", "aria-label": "Opções da faixa" }, grupo, h("hr"),
      Object.entries(LADOS).map(([lado, nome]) => item(nome, () => irPara(lado), E.lado === lado)), h("hr"),
      item(deitada() ? "Pôr em pé e soltar" : "Deitar e soltar", virar), item("Minimizar", () => minimizar(true)),
      item("Voltar ao padrão", () => levar(() => { E = { ...PADRAO, ligada: true, mostrar: { ...PADRAO.mostrar }, sabidas: [] }; })), item("Desligar a faixa", () => ligar(false)));
    document.body.append(menu);
    junto(menu, ancora);
    menu.querySelector("button").focus();
    menu.addEventListener("keydown", (e) => {
      const todos = [...menu.querySelectorAll("button")], i = todos.indexOf(document.activeElement), vai = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: todos.length - 1 }[e.key];
      if (vai !== undefined) { e.preventDefault(); todos[(vai + todos.length) % todos.length].focus(); }
      if (e.key === "Tab") fecharMenu();
    });
  }
  function irPara(lado, extra = {}) {
    fecharMedio(); esconderDica();
    levar(() => Object.assign(E, { lado, x: null, y: null }, lado === "solto" ? {} : { deitada: lado === "cima" || lado === "baixo" }, extra));
  }
  // No mesmo formato, desliza até o lugar. Mudando de em pé para deitada, a antiga some onde estava e a nova entra pela borda.
  let sombra = null;
  function levar(mudar) {
    const de = faixa.getBoundingClientRect(), era = faixa.classList.contains("deitada"), copia = calmo.matches ? null : faixa.cloneNode(true);
    mudar(); salvar(); desenhar();
    sombra?.remove(); sombra = null;
    if (!copia || faixa.hidden) return;
    for (const anima of faixa.getAnimations()) if (!(anima instanceof CSSTransition)) anima.cancel();
    const para = faixa.getBoundingClientRect(), fora = { direita: "14px 0", esquerda: "-14px 0", cima: "0 -14px", baixo: "0 14px", solto: "0 0" }[E.lado];
    if (era === faixa.classList.contains("deitada")) {
      if (Math.hypot(de.left - para.left, de.top - para.top) > 1) faixa.animate([{ translate: `${de.left - para.left}px ${de.top - para.top}px` }, { translate: "0 0" }], { duration: 180, easing: "cubic-bezier(.2,.8,.2,1)" });
      return;
    }
    const some = sombra = copia;
    some.inert = true;
    some.classList.add("sombra");
    some.setAttribute("aria-hidden", "true");
    aviso.after(some);
    some.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 120, fill: "forwards" }).finished.finally(() => some.remove());
    faixa.animate([{ opacity: 0, translate: fora }, { opacity: 1, translate: "0 0" }], { duration: 180, delay: 120, fill: "backwards", easing: "cubic-bezier(.2,.8,.2,1)" });
  }
  function virar() {
    const r = faixa.getBoundingClientRect();
    irPara("solto", { x: Math.round(E.lado === "solto" ? E.x : r.left), y: Math.round(E.lado === "solto" ? E.y : r.top), deitada: !deitada() });
  }
  function minimizar(sim) {
    fecharMedio(); fecharMenu(); esconderDica();
    E.apagada = sim;
    if (sim) E.sabidas = P.decisoes ? perguntas().map((item) => item.chave) : [];
    salvar(); desenhar();
    faixa.querySelector(".mt-min")?.focus({ preventScroll: true });
  }
  // A borda que o ponteiro alcançou, se alcançou alguma.
  function borda(x, y) {
    const [lado, perto] = [["esquerda", x / 90], ["direita", (innerWidth - x) / 90], ["cima", y / 80], ["baixo", (innerHeight - y) / 90]].sort((a, b) => a[1] - b[1])[0];
    return perto < 1 ? lado : null;
  }
  function arrastar(e, pega) {
    const r = faixa.getBoundingClientRect(), dx = e.clientX - r.left, dy = e.clientY - r.top;
    let moveu = false, lado = null, plano = null;
    const limpar = () => { contorno?.remove(); contorno = null; };
    const mover = (ev) => {
      if (!moveu && Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) < 5) return;
      if (!moveu) { moveu = apertando = true; fecharMedio(); fecharMenu(); esconderDica(); faixa.classList.add("arrastando"); }
      Object.assign(faixa.style, { left: ev.clientX - dx + "px", top: ev.clientY - dy + "px" });
      const novo = borda(ev.clientX, ev.clientY);
      if (novo === lado) return;
      lado = novo; limpar();
      if (!lado) return;
      plano = planejar(grupos(), lado);  // o contorno do tamanho e do lugar em que vai cair
      contorno = h("div", { class: "mt-alvo", "data-lado": lado, style: `left:${plano.x}px;top:${plano.y}px;width:${plano.largo}px;height:${plano.alto}px` });
      document.body.append(contorno);
    };
    const fim = (ev) => {
      for (const [tipo, funcao] of [["pointermove", mover], ["pointerup", fim], ["pointercancel", fim]]) pega.removeEventListener(tipo, funcao);
      limpar(); apertando = false;
      if (!moveu) return;
      pega.dataset.moveu = "sim";
      setTimeout(() => delete pega.dataset.moveu);
      const de = faixa.getBoundingClientRect();
      levar(() => { if (lado) Object.assign(E, { lado, deitada: deitada(lado), x: lado === "baixo" ? Math.round(de.left) : null, y: lado === "esquerda" || lado === "direita" ? Math.round(de.top) : null });
      else Object.assign(E, { deitada: deitada(), lado: "solto", x: Math.round(ev.clientX - dx), y: Math.round(ev.clientY - dy) }); });
    };
    try { pega.setPointerCapture(e.pointerId); } catch (error) { /* sem captura: segue pela alça */ }
    pega.addEventListener("pointermove", mover);
    pega.addEventListener("pointerup", fim);
    pega.addEventListener("pointercancel", fim);
  }

  // Teclado e ponteiro ----------------------------------------------------------------------------------------------------
  function clicar(e) {
    const alvo = e.target.closest("[data-a]");
    apertou = 0;
    if (!alvo) return;
    const { a, g, k } = alvo.dataset, teclado = e.detail === 0;
    // O segundo clique do duplo cai no que apareceu no lugar: não vale para nada que copie ou abra.
    if (e.detail > 1 && ["responder", "chat", "ver", "painel", "marcar", "card"].includes(a)) return;
    if (a === "grupo") { if (medio?.grupo === g && medio.preso && !teclado) return fecharMedio(); return abrirMedio(g, { preso: true, teclado }); }
    if (a === "item") return abrirMedio(g, { preso: true, foco: k, teclado });
    if (a === "pega") return alvo.dataset.moveu ? null : opcoes(alvo);
    if (a === "opcoes") return opcoes(alvo);
    if (a === "minimizar") { minimizar(!E.apagada); if (!teclado) document.activeElement.blur(); return; }
    if (!medio) return;
    medio.preso = true;
    if (a === "agente") { medio.foco = medio.foco === k ? null : k; return pintar(); }
    if (a === "ver") { esquecerFalhas(); medio.foco = k; medio.aberta = medio.lista?.find(({ item }) => item.chave === k)?.item; pintar(); return teclado ? medio.no.querySelector("[data-primeiro]")?.focus() : null; }
    if (a === "lista") { medio.foco = medio.lista = null; pintar(); return teclado ? medio.no.querySelector(`[data-a="ver"][data-k="${CSS.escape(k)}"]`)?.focus() : null; }
    if (a === "painel") return abrirPainel(medio.grupo, k, teclado);
    if (a === "outros") { outros = !outros; return pintar(); }
    if (a === "tentar") return tentar();
    if (a === "card") { fecharMedio(); return openTask(k); }
    if (a === "marcar") return marcar(k, alvo.dataset.marca, alvo.dataset.m, teclado);
    if (a === "responder") return responder(k, alvo.dataset.m);
    const item = achar(k);
    if (a === "chat" && item) return abrirChat(item);
  }
  function naPega(e) {
    const pega = e.target.closest(".mt-pega");
    if (!pega) return;
    if (e.key === "r" || e.key === "R") { e.preventDefault(); virar(); return faixa.querySelector(".mt-pega").focus(); }
    const seta = SETA[e.key];
    if (!seta) return;
    e.preventDefault();
    const [dx, dy, lado] = seta, r = faixa.getBoundingClientRect(), x = r.left + dx, y = r.top + dy;
    const bateu = e.shiftKey || (lado === "esquerda" && x <= 0) || (lado === "direita" && x + r.width >= innerWidth) || (lado === "cima" && y <= 0) || (lado === "baixo" && y + r.height >= innerHeight);
    if (bateu) irPara(lado); else irPara("solto", { x: Math.round(x), y: Math.round(y), deitada: deitada() });
    faixa.querySelector(".mt-pega").focus();
  }

  // Leitura: a do app.js e a dos painéis. Aqui só se confere se o que está guardado é outro, e se redesenha quando é.
  function conferir() {
    if (document.hidden || apertando || Date.now() - apertou < 5000) return;
    if (medio?.pendente && !segura()) pintar();
    const mapa = P.mapa?.ultima(), agora = [app.decisoes, app.estado, app.equipe?.dados, app.equipe?.esperas, currentView(), semLigacao(), Math.floor(Date.now() / 60000), mapa, mapa?.itens.filter((item) => item.visto).length, falhas.agentes, falhas.mapa];
    if (agora.every((valor, i) => valor === visto[i])) return;
    const voltou = visto[5] && !agora[5];
    visto = agora;
    if (voltou) { if (app.decisoes?.erro) loadDecisions(); lerTudo(true); }
    desenhar();
  }
  // Só o que a faixa mostra: a leitura inteira da tela Agentes traria também o uso, as conversas e as entregas.
  const PEDIR = {
    async agentes() {
      if (app.equipe?.andando) { await app.equipe.primeira; return false; }
      return (await Promise.all(Object.entries(PARTES).map(async ([parte, caminho]) => {
        const lido = await chatRequest(caminho);
        (app.equipe ||= {})[parte] = parte === "dados" ? lido : lido[parte];
        return Boolean(lido.atualizando || lido.falhou);
      }))).some(Boolean);
    },
    async mapa() {
      const { entregas, parcial } = await chatRequest("/api/mostras");
      P.mapa.publicar(entregas);
      return parcial === true;
    },
  };
  // Com o painel aberto, quem lê é ele; a faixa só pede o que passou do prazo. O que o servidor ainda relê é pedido antes, com espera crescente.
  function ler(grupo, ja = false) {
    clearTimeout(relogios[grupo]);
    if (!faixa || document.hidden || !noQuadro() || !E.mostrar[grupo] || grupo === "mapa" && !P.mapa) return null;
    const tem = grupo === "mapa" ? P.mapa.ultima() : app.equipe?.dados, em = tem ? Math.max(lidos[grupo], (grupo === "mapa" ? tem.em : app.equipe.em) || 0) : 0, prazo = P.mesa.lista().some(({ id, visivel }) => id === grupo && visivel) ? 2 * RELER : RELER, falta = em + prazo - Date.now();
    if (!ja && falta > 0) { relogios[grupo] = setTimeout(() => ler(grupo), falta); return null; }
    return andando[grupo] ||= (async () => {
      let mais = true;
      try { mais = await PEDIR[grupo](); falhas[grupo] = false; } catch (error) { falhas[grupo] = true; }
      andando[grupo] = null;
      lidos[grupo] = Date.now();
      mais ||= grupo === "agentes" && !equipe();
      esperas[grupo] = mais ? Math.min((esperas[grupo] || 2000) * 2, RELER) : 0;
      if (!faixa) return;
      relogios[grupo] = setTimeout(() => ler(grupo, mais), esperas[grupo] || RELER);
      conferir();
    })();
  }
  const lerTudo = (ja) => { ler("agentes", ja); ler("mapa", ja); };
  function retomar() {
    if (document.hidden) return;
    if (!app.decisoes) loadDecisions();
    lerTudo();
    conferir();
  }

  const DENTRO = ".mm, .mt, .mt-menu, #feedback";  // o Desfazer não fecha o médio
  function montar() {
    escutas = new AbortController();
    const com = { signal: escutas.signal };
    faixa = h("nav", { class: "mt", "aria-label": "Agentes, Decisões e Mapa", hidden: true });
    aviso = h("p", { class: "sr-only", role: "status" });
    const area = document.querySelector(".area-trabalho");
    area.before(faixa, aviso);
    faixa.addEventListener("click", clicar);
    faixa.addEventListener("keydown", naPega);
    faixa.addEventListener("pointerdown", (e) => {
      apertou = Date.now();
      const pega = e.target.closest(".mt-pega");
      if (pega && e.button === 0) arrastar(e, pega);
    });
    faixa.addEventListener("pointerover", (e) => {
      if (e.pointerType === "touch") return;
      const abre = e.target.closest(".mt-abre"), alvo = e.target.closest("[data-dica]");
      clearTimeout(some);
      // Passar o mouse no "+" abre depois de um instante, para não piscar quem só atravessa.
      if (abre && medio?.grupo !== abre.dataset.g && !menu) { clearTimeout(espia); espia = setTimeout(() => abrirMedio(abre.dataset.g), medio ? 120 : 180); }
      if (alvo) mostrarDica(alvo);
    });
    faixa.addEventListener("pointerout", (e) => { if (e.target.closest(".mt-abre")) clearTimeout(espia); if (e.target.closest("[data-dica]")) esconderDica(); });
    faixa.addEventListener("pointerleave", sair);
    faixa.addEventListener("focusin", (e) => { if (e.target.matches("[data-dica]:focus-visible")) mostrarDica(e.target); });
    faixa.addEventListener("focusout", esconderDica);
    for (const fim of ["pointerup", "pointercancel"]) window.addEventListener(fim, () => { if (apertou) setTimeout(() => { apertou = 0; }); }, { ...com, capture: true });
    document.addEventListener("pointerdown", (e) => {
      if (!e.target.closest(DENTRO)) fecharMedio();
      if (menu && !e.target.closest(".mt-menu, .mt-pega, .mt-fim")) fecharMenu();
    }, { ...com, capture: true });
    document.addEventListener("focusin", (e) => { if (medio && !e.target.closest(DENTRO)) fecharMedio(); }, com);
    document.addEventListener("keydown", (e) => {
      // Tecla segurada não encadeia Descartar, Desfazer e copiar: vale o primeiro toque.
      if (e.repeat && (e.key === "Enter" || e.key === " ") && e.target.closest?.(DENTRO)) return e.preventDefault();
      if (e.key !== "Escape" || !menu && !medio) return;
      e.preventDefault(); e.stopPropagation();
      if (menu) { fecharMenu(); faixa.querySelector(".mt-fim")?.focus(); } else fecharMedio(true);
    }, { ...com, capture: true });
    window.addEventListener("resize", rever, com);
    window.addEventListener("hashchange", () => { rever(); lerTudo(); }, com);
    window.addEventListener("decisoes:marcadas", desenhar, com);
    window.addEventListener("mesa:mudou", rever, com);
    document.addEventListener("visibilitychange", retomar, com);
    // O que muda o lugar sem mudar dado: barra lateral, filtros, botões do alto e o trilho de colunas.
    const tamanho = new ResizeObserver(rever), filhos = new MutationObserver((mudancas) => {
      if (mudancas.some((m) => [...m.addedNodes].some((no) => no.nodeType === 1 && no.matches(".borda-aviso, .quadro")))) rever();
    });
    for (const seletor of [".area-trabalho", ".navegacao", ".projeto-acoes"]) tamanho.observe(document.querySelector(seletor));
    filhos.observe(document.getElementById("conteudo"), { childList: true });
    olhos = [tamanho, filhos];
    conferidor = setInterval(conferir, 1000);
    visto = [];
    retomar();
    desenhar();
  }
  function desmontar() {
    fecharMedio(); fecharMenu(); esconderDica();
    escutas?.abort();
    for (const olho of olhos) olho.disconnect();
    clearInterval(conferidor); clearTimeout(relogios.agentes); clearTimeout(relogios.mapa); cancelAnimationFrame(quadro);
    faixa?.remove(); aviso?.remove(); sombra?.remove();
    faixa = aviso = null;
    desenhado = "";
    cobrir();
  }
  // Na barra de cima, ao lado dos botões dos painéis; só o Quadro o mostra, porque só ele tem a faixa.
  let chave = null;
  function porBotao() {
    chave = botao({ class: "botao mt-liga", title: "Faixa mini no Quadro", "aria-pressed": String(E.ligada), onclick: () => ligar(!E.ligada) });
    chave.innerHTML = svg('<rect x="1.75" y="2.5" width="12.5" height="11" rx="2"/><path d="M10.25 2.5v11M12.25 5.5v.01M12.25 8v.01M12.25 10.5v.01"/>');
    chave.append(h("span", {}, "Faixa mini"));
    [...document.querySelectorAll(".projeto-acoes > .pn-atalho")].at(-1).after(chave);
  }
  function ligar(sim) {
    if (sim === E.ligada && Boolean(faixa) === sim) return;
    E.ligada = sim;
    salvar();
    chave?.setAttribute("aria-pressed", String(sim));
    if (sim) montar(); else desmontar();
  }

  P.mini = { ligada: () => E.ligada, ligar };
  document.addEventListener("DOMContentLoaded", () => {
    if (!P.mesa) return;
    porBotao();
    if (E.ligada) montar();
  });
})();
