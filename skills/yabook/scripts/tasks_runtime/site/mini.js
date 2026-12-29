// Faixa mini do Quadro (@1172): o resumo de Agentes, Decisões e Mapa numa faixa que flutua sobre o Quadro, com o médio de
// cada grupo. Usa as leituras, o balão, a folha e os ícones dos painéis. Começa desligada: liga no menu de um painel.
// Grupo de outro painel: o conteúdo registrado em `Paineis.conteudos` traz `mini: () => [{ chave, face, titulo, em, novo }]`.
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
  const lim = (v, a, b) => Math.max(a, Math.min(v, Math.max(a, b)));
  const calmo = matchMedia("(prefers-reduced-motion: reduce)");

  function ler() {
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
  let E = ler();
  const salvar = () => setPref("mini", JSON.stringify(E));

  // O que se vê só existe com a faixa ligada: desligada, não há nó, tecla, leitura nem pedido.
  let faixa = null, aviso = null, medio = null, menu = null, dica = null, contorno = null, escutas = null;
  let visto = {}, marca = "", apertou = 0, espia = 0, some = 0, conferidor = 0, releitura = 0, quadro = 0, fora = "";
  let desenhado = "", decisoes = [], copiadas = new Map(), chats = new Map(), copiando = false, olhos = [];

  const noQuadro = () => currentView() === "quadro" && innerWidth >= 700;
  const semLigacao = () => document.getElementById("conexao")?.classList.contains("offline");
  const mesa = (lado) => parseFloat(document.documentElement.style.getPropertyValue("--mesa-" + lado)) || 0;
  const deitada = (lado = E.lado) => lado === "cima" || lado === "baixo" || (lado === "solto" && E.deitada);

  // Dados ---------------------------------------------------------------------------------------------------------------
  // A mesma leitura da tela e do painel Agentes (`loadTeam` guarda e reaproveita).
  function equipe() {
    const lido = app.equipe;
    if (!lido?.dados || lido.esperas === undefined) return null;
    const busca = app.busca;
    app.busca = "";
    let m;
    try { m = teamModel(lido.dados, lido.esperas, lido); } finally { app.busca = busca; }
    const chefes = m.bosses.filter((chefe) => chefe.person.turno && !chefe.person.fora).map((chefe) => ({ ...chefe, face: { ...chefe.face, nome: teamBoss(chefe.face.nome.replace(/^[$%]?\d+ · /, "")) },
      work: personWork(chefe.person), workingSince: chefe.person.desde, item: { desenvolvedores: [], agente: chefe.person } }));
    return { trabalhando: [...chefes, ...m.trabalhando], parados: m.parado };
  }
  const doMapa = () => P.conteudos.find((c) => c.id === "mapa" && c.mini);
  // Cada grupo: null enquanto carrega, senão a lista.
  function grupos() {
    return [
      E.mostrar.agentes ? ["agentes", equipe()?.trabalhando ?? null] : null,
      E.mostrar.decisoes && P.decisoes ? ["decisoes", app.decisoes ? perguntas() : null] : null,
      E.mostrar.mapa && doMapa() ? ["mapa", doMapa().mini().filter((item) => item.novo)] : null,
    ].filter(Boolean);
  }
  // Uma por pergunta, na ordem do painel (quem pergunta mais de uma aparece mais de uma vez).
  const perguntas = () => P.decisoes.agrupar().flatMap((grupo) => grupo.itens);
  const nomeAgente = (entrada) => shortFront(entrada.face.nome);
  const faceDe = (item) => (item.frente?.nome ? { ...item.frente, papel: item.frente.papel === "orquestrador" ? "orquestrador" : "coordenador" } : { nome: "" });
  const balao = (item, lado) => h("span", { class: "mt-peca" }, forma("balao", faceDe(item), lado), P.decisoes.permissao(item) ? h("i", { class: "ap-pausa" }) : null);

  // Faixa ---------------------------------------------------------------------------------------------------------------
  const desenho = (d, classe) => { const no = h("span", { class: classe, "aria-hidden": "true" }); no.innerHTML = svg(d); return no; };
  const botao = (atributos, ...filhos) => h("button", { type: "button", ...atributos }, ...filhos);

  function cabeca(grupo, total, mostrados, cfg) {
    const conta = total && (grupo !== "agentes" || !mostrados) ? h("i", { class: "mt-conta " + grupo }, String(total)) : null;
    return botao({ class: "mt-abre", "data-chave": "abre", "data-a": "grupo", "data-g": grupo, "aria-haspopup": "dialog", "aria-expanded": String(medio?.grupo === grupo),
      "aria-label": `${NOMES[grupo]}${total === null ? ": carregando" : total ? ": " + total : ""}. Abrir` },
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
    if (grupo === "decisoes") return [vistos.map((primeira) => item(primeira.chave, P.decisoes.nomeDe(primeira) + " precisa de você", tempo(primeira.em), balao(primeira, pequeno ? 32 : 37))), vistos.length];
    return [vistos.map((entrega) => item(entrega.chave, nomeAgente(entrega), entrega.titulo, h("span", { class: "mt-peca" }, forma("folha", entrega.face, pequeno ? 35 : 39), h("i", { class: "mt-ponto" })))), vistos.length];
  }
  function conteudo(lidos, cfg) {
    const pega = botao({ class: "mt-pega", "data-chave": "pega", "data-a": "pega", "data-dica": "Arraste para mover", "data-linha": "Para um lado da tela ou solta no meio",
      "aria-label": "Mover a faixa. Arraste, ou use as setas; Shift com seta encosta num lado; R deita ou levanta; Enter abre as opções" }, desenho('<g class="cheio"><circle cx="6" cy="4" r="1.3"/><circle cx="10" cy="4" r="1.3"/><circle cx="6" cy="8" r="1.3"/><circle cx="10" cy="8" r="1.3"/><circle cx="6" cy="12" r="1.3"/><circle cx="10" cy="12" r="1.3"/></g>'));
    const chegou = E.apagada && P.decisoes && perguntas().some((item) => !E.sabidas.includes(item.chave));
    const minimo = botao({ class: "mt-min", "data-chave": "min", "data-a": "minimizar", "data-dica": E.apagada ? "Voltar a faixa" : "Minimizar", "data-linha": E.apagada ? (chegou ? "Chegou uma decisão" : "") : "Fica apagada e o clique passa",
      "aria-label": E.apagada ? "Voltar a faixa" + (chegou ? ". Chegou uma decisão" : "") : "Minimizar a faixa" },
      desenho(E.apagada ? '<path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/>' : '<path d="M3.5 8h9"/>', "mt-de"), chegou ? h("i", { class: "mt-chegou" }) : null);
    const fim = botao({ class: "mt-fim", "data-chave": "fim", "data-a": "opcoes", "data-dica": "Opções", "data-linha": "", "aria-label": "Opções da faixa", "aria-haspopup": "menu" },
      desenho('<g class="cheio"><circle cx="3.5" cy="8" r="1.3"/><circle cx="8" cy="8" r="1.3"/><circle cx="12.5" cy="8" r="1.3"/></g>', "mt-de"));
    const rede = semLigacao() ? h("div", { class: "mt-rede", "data-chave": "rede", role: "status" }, "Sem ligação") : null;
    const secoes = lidos.map(([grupo, lista]) => {
      const [nos, mostrados] = lista ? itens(grupo, lista, cfg) : [[], 0], resto = lista && mostrados ? lista.length - mostrados : 0;
      return h("div", { class: "mt-secao" + (lista && !lista.length ? " vazia" : ""), "data-chave": grupo }, cabeca(grupo, lista?.length ?? null, mostrados, cfg),
        lista ? nos : h("i", { class: "mt-osso", "data-chave": "osso", "aria-hidden": "true" }),
        resto > 0 ? botao({ class: "mt-resto", "data-chave": "resto", "data-a": "grupo", "data-g": grupo, "aria-label": `Mais ${resto} em ${NOMES[grupo]}` }, "+" + resto) : null);
    });
    const topo = cfg.deitada ? [pega, rede, secoes, h("div", { class: "mt-lado", "data-chave": "lado" }, minimo, fim)] : [h("div", { class: "mt-topo", "data-chave": "topo" }, pega, minimo), rede, secoes, fim];
    return topo;
  }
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
  // O vão da linha do título, entre o nome da tela e a primeira coisa à direita.
  function vao() {
    const esq = (caixaDe("#visao-titulo")?.right || 0) + 16;
    const acoes = [...document.querySelectorAll(".projeto-acoes > *")].filter((no) => no.offsetWidth).map((no) => no.getBoundingClientRect().left);
    return { esq, largo: Math.min(innerWidth, ...acoes) - 16 - esq };
  }
  // Para um lado, o que mostrar e onde. O guardado não muda: janela menor só corta o que se vê.
  function planejar(lidos, lado) {
    const em = deitada(lado), baixa = innerHeight < 760, area = caixaDe(".area-trabalho"), piso = trilho()?.top ?? innerHeight;
    const cfg = { deitada: em, rotulos: true, agentes: 99, decisoes: em ? 5 : baixa ? 3 : 5, mapa: em ? 3 : baixa ? 2 : 3 };
    const topo = Math.max(8, ...[...document.querySelectorAll(".barra-filtro > *")].filter((no) => no.offsetWidth).map((no) => no.getBoundingClientRect().bottom + 6));
    const linha = lado === "cima" ? vao() : null, abaixo = lado === "esquerda" ? Math.max(0, ...[...document.querySelectorAll("#abas button, #abas summary")].filter((no) => no.offsetParent).map((no) => no.getBoundingClientRect().bottom)) + 8 : 0;
    let cabe = em ? innerWidth - 16 : innerHeight - 16, cima = abaixo, aoLado = false;
    if (lado === "cima") cabe = linha.largo;
    if (lado === "baixo") cabe = area.width - 16;
    if (lado === "direita" && E.y === null) cabe = piso - topo - 4;  // não sobe sobre os filtros nem desce sobre o trilho
    if (lado === "esquerda") cabe = innerHeight - abaixo - 8;
    let m = medir(lidos, cfg, cabe);
    const tem = lidos.some(([, lista]) => lista?.length);
    if (lado === "esquerda" && tem && !lidos.some(([grupo, lista]) => Math.min(m.cfg[grupo], lista?.length || 0))) { aoLado = true; cima = 8; m = medir(lidos, cfg, innerHeight - 16); }
    let x, y;
    if (lado === "cima") { x = lim(linha.esq + (linha.largo - m.largo) / 2, 8, innerWidth - m.largo - 8); y = 0; }
    else if (lado === "baixo") { x = lim(E.x ?? area.left + (area.width - m.largo) / 2, area.left + 8, area.right - m.largo - 8); y = (trilho()?.top - 2 || innerHeight) - m.alto; }
    else if (lado === "direita") { x = innerWidth - mesa("dir") - m.largo; y = E.y === null ? Math.max(topo, Math.min(138, piso - m.alto - 4)) : lim(E.y, 8, innerHeight - m.alto - 8); }
    else if (lado === "esquerda") { x = aoLado ? caixaDe(".navegacao").right : 0; y = lim(E.y ?? (aoLado ? 138 : cima), cima, innerHeight - m.alto - 8); }
    else { x = lim(E.x, 8, innerWidth - m.largo - 8); y = lim(E.y, 8, innerHeight - m.alto - 8); }
    return { ...m, lado, x: Math.round(x), y: Math.round(y) };
  }
  // Quanto a faixa encostada cobre do Quadro, para a rolagem passar dela. Só escreve o que mudou: a variável chega aos cards.
  function cobrir() {
    const casa = document.getElementById("conteudo"), c = casa.getBoundingClientRect(), m = faixa && !faixa.hidden ? faixa.getBoundingClientRect() : null, t = trilho();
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
    decisoes = lidos.find(([grupo]) => grupo === "decisoes")?.[1] || (app.decisoes && P.decisoes ? perguntas() : []);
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
    const itens = lidos.map(([grupo, lista]) => [grupo, lista && lista.map((x) => [x.key || x.chave, x.waits?.length, x.face?.nome || x.frente?.nome, x.face?.cor || x.frente?.cor, x.titulo, x.permissao, x.espera])]);
    const caixa = (no) => { const r = no.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
    const volta = [".area-trabalho", ".navegacao", ".conteudo > .borda-aviso:not([hidden])", "#visao-titulo"].map((seletor) => document.querySelector(seletor)).concat(
      [...document.querySelectorAll(".barra-filtro > *, .projeto-acoes > *, #abas button, #abas summary")]).map((no) => no && caixa(no));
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
    clearTimeout(espia); clearTimeout(some); esconderDica(); fecharMenu();
    const mesmo = medio?.grupo === grupo, novo = !medio;
    if (!mesmo) {
      medio?.no.remove();
      const no = h("section", { class: "mm", role: "dialog", "aria-label": NOMES[grupo], tabindex: "-1" });
      medio = { grupo, no, foco, preso };
      faixa.after(no);
      no.addEventListener("pointerenter", () => clearTimeout(some));
      no.addEventListener("pointerleave", sair);
      no.addEventListener("pointerdown", () => { medio.preso = true; apertou = Date.now(); clearTimeout(some); });
      no.addEventListener("click", clicar);
    } else Object.assign(medio, { preso: preso || medio.preso, foco: foco ?? medio.foco });
    for (const no of faixa.querySelectorAll(".mt-abre")) no.setAttribute("aria-expanded", String(no.dataset.g === grupo));
    pintar();
    if (teclado) (medio.no.querySelector("[data-primeiro]") || medio.no.querySelector("button, a") || medio.no).focus();
    if (novo && !calmo.matches) medio.no.animate([{ opacity: 0, transform: "scale(.96)" }, { opacity: 1, transform: "none" }], { duration: 210, easing: "cubic-bezier(.2,.8,.2,1)" });
  }
  function fecharMedio(volta) {
    clearTimeout(espia); clearTimeout(some);
    if (!medio) return;
    const { no, grupo } = medio;
    medio = null;
    no.remove();
    for (const item of faixa?.querySelectorAll(".mt-abre") || []) item.setAttribute("aria-expanded", "false");
    if (volta) faixa?.querySelector(`.mt-abre[data-g="${grupo}"]`)?.focus();
  }
  const sair = () => { clearTimeout(espia); if (medio && !medio.preso) some = setTimeout(fecharMedio, 380); };

  function medioAgentes() {
    const lido = equipe();
    if (!lido) return { conta: "Carregando", corpo: h("p", { class: "mm-vazio", role: "status" }, "Lendo os agentes…") };
    const um = (entrada) => {
      const aberto = medio.foco === entrada.key, faz = entrada.work?.texto || "";
      const ativos = (entrada.item?.desenvolvedores || []).filter((pessoa) => pessoa.turno).map(teamRole).concat((entrada.item?.agente?.ajudantes || []).map((ajuda) => helperRole(ajuda.tipo || "")));
      return h("div", { class: "mm-um" + (aberto ? " aberto" : ""), "data-chave": entrada.key },
        botao({ class: "mm-linha", "data-a": "agente", "data-k": entrada.key, "aria-expanded": String(aberto) }, icone(entrada, 40),
          h("span", { class: "mm-txt" }, h("b", {}, nomeAgente(entrada), h("small", {}, tempo(entrada.workingSince))), h("span", {}, faz)),
          h("span", { class: "mm-cargos", "aria-label": ativos.join(", ") }, ativos.slice(0, 4).map((quem) => P.cargo(quem, entrada.face.cor)))),
        aberto ? h("div", { class: "mm-mais" }, ativos.length ? h("p", {}, ativos.join(", ")) : null,
          h("div", { class: "mm-acoes" }, entrada.person?.link ? h("a", { class: "botao primario", href: entrada.person.link }, "Abrir o chat") : null,
            botao({ class: "botao discreto", "data-a": "painel", "data-k": entrada.key }, "Abrir no painel"))) : null);
    };
    return { conta: lido.trabalhando.length ? `${lido.trabalhando.length} trabalhando` : "", corpo: [
      lido.trabalhando.length ? h("div", { class: "mm-grade" }, lido.trabalhando.map(um)) : h("p", { class: "mm-vazio" }, "Ninguém trabalhando agora."),
      lido.parados.length ? [h("p", { class: "mm-sub" }, "Parados"), h("div", { class: "mm-parados" }, lido.parados.map((entrada) =>
        botao({ "data-chave": entrada.key, "data-a": "painel", "data-k": entrada.key }, icone(entrada, 24, { luz: false }), nomeAgente(entrada))))] : null] };
  }
  const achar = (chave) => decisoes.find((item) => item.chave === chave);
  const copiaDe = (item) => { const feita = copiadas.get(item.chave); return feita?.marca === P.decisoes.marcaDe(item) ? feita : null; };
  function colou(item) {
    const feita = copiaDe(item), chat = chats.get(item.chave);
    return h("div", { class: "mm-copiada", "data-chave": "copiada", role: "status" }, h("span", {}, !feita.ok ? "Não copiou. Abra o painel para copiar." : chat?.modo === "comando" ? "Copiada. O chat está no terminal:" : "Copiada. Cole no chat com Ctrl+V"),
      chat?.texto ? (chat.modo === "comando" ? h("pre", {}, chat.texto) : h("span", {}, chat.texto)) : null,
      feita.ok ? botao({ class: "botao discreto pequeno", "data-a": "chat", "data-k": item.chave }, "Abrir o chat") : null);
  }
  function medioDecisoes() {
    const d = P.decisoes, todas = decisoes, aberta = todas.find((item) => item.chave === medio.foco);
    if (!app.decisoes) return { conta: "Carregando", corpo: h("p", { class: "mm-vazio", role: "status" }, "Lendo as decisões…") };
    const conta = todas.length ? [todas.length === 1 ? "Precisa de você " : "Precisam de você ", h("b", {}, todas.length)] : "";
    if (aberta) {
      const prazo = d.prazoDe(aberta) || tempo(aberta.em), { sobre } = aberta.campos || {};
      return { conta, fim: botao({ class: "botao discreto pequeno", "data-a": "lista", "data-k": aberta.chave }, "Ver a lista"), corpo: h("div", { class: "mm-aberta", "data-chave": "a" + aberta.chave },
        h("div", { class: "mm-de" }, balao(aberta, 44), h("b", {}, d.nomeDe(aberta)), h("small", {}, d.permissao(aberta) ? "Pede permissão" : prazo)),
        h("p", { class: "mm-q" }, d.pergunta(aberta)), sobre ? h("p", { class: "mm-sobre" }, sobre) : null,
        aberta.recomendacao ? h("div", { class: "mm-rec" }, h("small", {}, "Recomendado"), aberta.recomendacao) : null,
        copiaDe(aberta) ? colou(aberta) : h("div", { class: "mm-acoes" }, aberta.recomendacao
          ? botao({ class: "botao primario", "data-a": "responder", "data-k": aberta.chave, "data-m": d.marcaDe(aberta), "data-primeiro": true }, "Responder com o recomendado")
          : botao({ class: "botao primario", "data-a": "chat", "data-k": aberta.chave, "data-primeiro": true }, "Responder no chat"),
          aberta.recomendacao ? botao({ class: "botao discreto", "data-a": "chat", "data-k": aberta.chave }, "Abrir o chat") : null),
        chats.get(aberta.chave)?.texto && !copiaDe(aberta) ? h("pre", { class: "mm-comando" }, chats.get(aberta.chave).texto) : null) };
    }
    const linha = (item) => h("div", { class: "mm-dec", "data-chave": item.chave },
      botao({ class: "mm-ver", "data-a": "ver", "data-k": item.chave }, balao(item, 40), h("span", { class: "mm-txt" },
        h("b", {}, d.nomeDe(item), h("small", {}, d.prazoDe(item) || tempo(item.em))), h("span", {}, d.longa(item) ? d.assunto(item) : d.pergunta(item)),
        h("small", {}, item.recomendacao ? ["Recomendado: ", h("em", {}, item.recomendacao)] : d.permissao(item) ? "Pede permissão" : "Sem recomendação"))),
      copiaDe(item) ? colou(item) : item.recomendacao ? botao({ class: "botao mm-responder", "data-a": "responder", "data-k": item.chave, "data-m": d.marcaDe(item), "aria-label": "Responder com o recomendado: " + item.recomendacao }, "Responder")
        : botao({ class: "botao mm-responder", "data-a": "ver", "data-k": item.chave }, d.permissao(item) ? "Ver o pedido" : "Ver"));
    return { conta, corpo: todas.length ? todas.map(linha) : h("p", { class: "mm-vazio" }, "Ninguém precisa de você.") };
  }
  function medioMapa() {
    const lista = doMapa()?.mini() || [];
    return { conta: "", corpo: lista.length ? lista.map((entrega) => botao({ class: "mm-ver mm-um", "data-chave": entrega.chave, "data-a": "painel", "data-k": entrega.chave }, h("span", { class: "mt-peca" }, forma("folha", entrega.face, 38)),
      h("span", { class: "mm-txt" }, h("b", {}, nomeAgente(entrega), h("small", {}, tempo(entrega.em))), h("span", {}, entrega.titulo)))) : h("p", { class: "mm-vazio" }, "Nada novo.") };
  }

  function pintar() {
    const { grupo, no } = medio, { conta, fim, corpo } = { agentes: medioAgentes, decisoes: medioDecisoes, mapa: medioMapa }[grupo]();
    const tinha = no.contains(document.activeElement) ? [document.activeElement.dataset?.a, document.activeElement.dataset?.k] : null;
    const expandir = botao({ class: "mm-painel", "data-chave": "painel", "data-a": "painel", "data-k": medio.foco || "", "aria-label": `Abrir ${NOMES[grupo]} como painel`, title: "Abrir como painel" },
      desenho('<path d="M9.5 2.5h4v4M13.5 2.5 9 7M6.5 13.5h-4v-4M2.5 13.5 7 9"/>', "mt-de"));
    patchChildren(no, h("div", {}, h("header", { class: "mm-topo", "data-chave": "topo" }, expandir, h("h2", {}, NOMES[grupo]), h("span", { class: "mm-n" }, conta || null), h("span", { class: "mm-fim" }, fim || null)),
      h("div", { class: "mm-corpo", "data-chave": "corpo" }, semLigacao() ? h("p", { class: "mm-rede", role: "status" }, "Sem ligação. Isto é o que já tinha chegado.") : null, corpo)));
    no.querySelectorAll(".agt-icone.gira").forEach((marca_) => teamAway?.observe(marca_));
    lugar();
    if (tinha && !no.contains(document.activeElement)) (no.querySelector(`[data-a="${tinha[0]}"][data-k="${CSS.escape(tinha[1] || "")}"]`) || no.querySelector("[data-primeiro], button, a") || no).focus({ preventScroll: true });
  }
  function lugar() {
    const { no, grupo } = medio, t = faixa.getBoundingClientRect();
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
  const viva = (marcada) => perguntas().some((item) => P.decisoes.marcaDe(item) === marcada);
  function dizer(texto) { aviso.textContent = ""; aviso.textContent = texto; }
  // `marcada` é a marca que o botão levava quando foi desenhado: vale o que estava na tela no clique.
  async function responder(item, marcada) {
    const mudou = () => { dizer("Essa decisão mudou ou já não espera por você. Leia de novo antes de responder."); announce("Essa decisão mudou ou já não espera por você."); desenhar(); };
    if (copiando || !item.recomendacao) return;
    if (!viva(marcada)) return mudou();
    copiando = true;
    let ok = true;
    try { await navigator.clipboard.writeText(P.decisoes.limpo(item.recomendacao)); } catch (error) { ok = false; }
    copiando = false;
    if (!viva(marcada)) return mudou();
    copiadas.set(item.chave, { marca: marcada, ok });
    if (medio) { medio.preso = true; pintar(); }
    dizer(ok ? "Resposta copiada. Cole no chat com Ctrl+V." : "Não copiou a resposta.");
    if (ok) await abrirChat(item);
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
    const grupo = Object.keys(NOMES).filter((nome) => nome !== "mapa" || doMapa()).map((nome) => item("Mostrar " + NOMES[nome], () => { E.mostrar[nome] = !E.mostrar[nome]; salvar(); desenhar(); }, E.mostrar[nome]));
    menu = h("div", { class: "mt-menu", role: "menu", "aria-label": "Opções da faixa" }, grupo, h("hr"),
      Object.entries(LADOS).map(([lado, nome]) => item(nome, () => irPara(lado), E.lado === lado)), h("hr"),
      item(deitada() ? "Pôr em pé e soltar" : "Deitar e soltar", virar), item("Minimizar", () => minimizar(true)),
      item("Voltar ao padrão", () => { E = { ...PADRAO, ligada: true, mostrar: { ...PADRAO.mostrar }, sabidas: [] }; salvar(); desenhar(); }), item("Desligar a faixa", () => ligar(false)));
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
    Object.assign(E, { lado, x: null, y: null }, lado === "solto" ? {} : { deitada: lado === "cima" || lado === "baixo" }, extra);
    salvar(); desenhar();
    if (!calmo.matches) faixa.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 180 });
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
      if (lado) Object.assign(E, { lado, deitada: deitada(lado), x: lado === "baixo" ? Math.round(de.left) : null, y: lado === "esquerda" || lado === "direita" ? Math.round(de.top) : null });
      else Object.assign(E, { deitada: deitada(), lado: "solto", x: Math.round(ev.clientX - dx), y: Math.round(ev.clientY - dy) });
      salvar(); desenhar();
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
    if (e.detail > 1 && ["responder", "chat", "ver", "painel"].includes(a)) return;
    if (a === "grupo") { if (medio?.grupo === g && medio.preso && !teclado) return fecharMedio(); return abrirMedio(g, { preso: true, teclado }); }
    if (a === "item") return abrirMedio(g, { preso: true, foco: k, teclado });
    if (a === "pega") return alvo.dataset.moveu ? null : opcoes(alvo);
    if (a === "opcoes") return opcoes(alvo);
    if (a === "minimizar") { minimizar(!E.apagada); if (!teclado) document.activeElement.blur(); return; }
    if (!medio) return;
    medio.preso = true;
    if (a === "agente") { medio.foco = medio.foco === k ? null : k; return pintar(); }
    if (a === "ver") { medio.foco = k; pintar(); return teclado ? medio.no.querySelector("[data-primeiro]")?.focus() : null; }
    if (a === "lista") { medio.foco = null; pintar(); return teclado ? medio.no.querySelector(`[data-a="ver"][data-k="${CSS.escape(k)}"]`)?.focus() : null; }
    if (a === "painel") return abrirPainel(medio.grupo, k, teclado);
    const item = achar(k);
    if (!item) return;
    if (a === "responder") return responder(item, alvo.dataset.m);
    if (a === "chat") return abrirChat(item);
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

  // Leitura: a do app.js. Aqui só se confere se o que está guardado é outro, e se redesenha quando é.
  function conferir() {
    if (document.hidden || apertando || Date.now() - apertou < 5000) return;
    const agora = [app.decisoes, app.estado, app.equipe?.dados, app.equipe?.esperas, currentView(), semLigacao(), Math.floor(Date.now() / 60000), doMapa()?.mini().length];
    if (agora.every((valor, i) => valor === visto[i])) return;
    visto = agora;
    desenhar();
  }
  async function lerAgentes() {
    clearTimeout(releitura);
    if (!faixa || document.hidden || !noQuadro() || !E.mostrar.agentes) return;
    const leitura = loadTeam();
    await leitura.primeira;
    conferir();
    // o que o servidor ainda relê por trás é pedido de novo mais cedo
    releitura = setTimeout(lerAgentes, retries["/api/tela-agentes"] || retries["/api/tela-agentes/esperas"] ? 16000 : 45000);
  }
  function retomar() {
    if (document.hidden) return;
    if (!app.decisoes) loadDecisions();
    lerAgentes();
    conferir();
  }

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
      if (!e.target.closest(".mm, .mt, .mt-menu")) fecharMedio();
      if (menu && !e.target.closest(".mt-menu, .mt-pega, .mt-fim")) fecharMenu();
    }, { ...com, capture: true });
    document.addEventListener("focusin", (e) => { if (medio && !e.target.closest(".mm, .mt, .mt-menu")) fecharMedio(); }, com);
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || !menu && !medio) return;
      e.preventDefault(); e.stopPropagation();
      if (menu) { fecharMenu(); faixa.querySelector(".mt-fim")?.focus(); } else fecharMedio(true);
    }, { ...com, capture: true });
    window.addEventListener("resize", rever, com);
    window.addEventListener("hashchange", () => { rever(); lerAgentes(); }, com);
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
    visto = {};
    retomar();
    desenhar();
  }
  function desmontar() {
    fecharMedio(); fecharMenu(); esconderDica();
    escutas?.abort();
    for (const olho of olhos) olho.disconnect();
    clearInterval(conferidor); clearTimeout(releitura); cancelAnimationFrame(quadro);
    faixa?.remove(); aviso?.remove();
    faixa = aviso = null;
    desenhado = "";
    cobrir();
  }
  function ligar(sim) {
    if (sim === E.ligada && Boolean(faixa) === sim) return;
    E.ligada = sim;
    salvar();
    if (sim) montar(); else desmontar();
  }

  P.mini = { ligada: () => E.ligada, ligar };
  document.addEventListener("DOMContentLoaded", () => { if (P.mesa && E.ligada) montar(); });
})();
