// Tela Equipe do Tasks (@1153): os coordenadores, quem trabalha com cada um e os cargos do YABook. Só lê.
// Carrega depois do app.js e usa as funções dele. A equipe vem da tela Agentes (`/api/tela-agentes` e `teamModel`); os
// cargos e a máquina de cada agente, de `/api/equipe`. O que não tem fonte não aparece.
"use strict";

(() => {
  const RELER = 15000;  // leitura mais nova que isto serve de novo
  const RELOGIO = 45000;  // sem aviso nenhum, relê neste passo, como a tela Agentes
  const COORDENADOR = "Coordenador", ORQUESTRADOR = "Orquestrador", DESENVOLVEDOR = "Desenvolvedor";
  const ui = { no: null, time: null, papeis: null, lendo: null, denovo: false, relogio: 0, em: 0, falhou: false, motivo: "", aberto: null, origem: "", rolagem: 0, tudo: false, apontado: null };

  // Desenhos dos cargos, em 24 por 24, pela primeira palavra do nome.
  const DESENHOS = {
    orquestrador: `<path d="${TEAM_ICONS.orquestrador}"/>`,
    coordenador: '<path d="M4 5h16v16H4z"/><path class="cheio" d="M8.5 2.5h7V7h-7z"/><path d="M8 17.5l7.8-7.2M10.8 10h5.2v5.2"/>',
    cliente: '<path class="cheio" d="M9.5 9.5l11.5 4.3-5 2.2-2.2 5z"/><path d="M9.5 9.5l11.5 4.3-5 2.2-2.2 5zM8.5 5.3V2.5M5.3 8.5H2.5M5.8 5.8L3.8 3.8M12.3 5.8l1.6-1.9M5.8 12.3l-1.9 1.6"/>',
    desenvolvedor: '<path d="M5 16V5h14v11M2.5 16h19l-1 3.5h-17z"/>',
    desenhista: '<path d="M12 3a9 9 0 1 0 0 18c1.3 0 2-.8 2-1.8 0-1-1-1.4-1-2.4s.8-1.8 1.8-1.8H17c2.2 0 4-1.7 4-4C21 6.5 17 3 12 3z"/><circle class="cheio" cx="7.5" cy="12" r="1.35"/><circle class="cheio" cx="9.5" cy="7.8" r="1.35"/><circle class="cheio" cx="14.5" cy="7.5" r="1.35"/>',
    pesquisador: '<circle cx="14" cy="10" r="6"/><path d="M9.7 14.3L4 20"/>',
    revisor: '<path d="M2 12.5l5 5L18 6.5M13 16l1.5 1.5L22 10"/>',
    critico: '<path d="M12 4v16M8 20h8M5 7h14M5 7l-3 7h6zM19 7l-3 7h6z"/>',
    provador: '<g transform="rotate(45 12 12)"><path d="M7.5 3h9M8.5 3v14.5a3.5 3.5 0 0 0 7 0V3"/><path class="cheio" d="M8.5 12h7v5.5a3.5 3.5 0 0 1-7 0z"/></g>',
    conferente: '<path d="M2.5 4h5v16h-5zM7.5 7h5v13h-5zM14.5 6l4-1 3.5 14-4 1zM2.5 8h5M7.5 16h5"/>',
    analista: '<path d="M3 3.5h18v13.5h-9l-5 4v-4H3zM8 13.5v-3M12 13.5V7M16 13.5V9"/>',
  };
  const PROJETOS = '<path d="M7 7l-4 5 4 5M17 7l4 5-4 5M14 5l-4 14"/>';  // a tela Agentes ainda não tem o desenho desta frente

  // Os desenhos são deste arquivo: nada que vem do servidor entra como HTML.
  function svg(desenho, classe) {
    const caixa = h("span", { class: classe, "aria-hidden": "true" });
    caixa.innerHTML = `<svg viewBox="0 0 24 24">${desenho}</svg>`;
    return caixa;
  }
  const desenho = (cargo) => DESENHOS[docSlug(cargo).split("-")[0]] || `<path d="${TEAM_ICON}"/>`;
  function iconeCargo(cargo, lado, falta) {
    const marca = svg(desenho(cargo), "eq-ic" + (falta ? " vago" : ""));
    marca.style.setProperty("--l", lado + "px");
    return marca;
  }
  function iconeFrente(face) {
    const marca = agentIcon(face, 40);
    if (docSlug(shortFront(face.nome)) === "projetos") marca.querySelector("svg").innerHTML = PROJETOS;
    return marca;
  }
  function iconePessoa(cargo, face) {
    const marca = svg(desenho(cargo), "agt-icone eq-pe-ic");
    for (const [nome, valor] of Object.entries(frontColor(face))) if (valor) marca.setAttribute(nome, valor);
    marca.style.setProperty("--l", "28px");
    return marca;
  }

  // Leitura: as duas juntas. Sem a de `/api/equipe` não se sabe o cargo de cada pessoa, e a equipe não é desenhada por suposição.
  function ler() {
    return ui.lendo ||= Promise.allSettled([chatRequest("/api/tela-agentes"), chatRequest("/api/equipe")]).then(([time, papeis]) => {
      if (time.status === "fulfilled") ui.time = time.value;
      if (papeis.status === "fulfilled") ui.papeis = papeis.value;
      Object.assign(ui, { lendo: null, em: Date.now(), falhou: time.status === "rejected" || papeis.status === "rejected" });
      if (!ui.falhou) ui.boa = time.value.lido_em || new Date().toISOString();
      const recusa = papeis.reason || time.reason;  // sem rede, o texto é do navegador e não ajuda
      ui.motivo = recusa && !(recusa instanceof TypeError) ? recusa.message : "";
      retryLater("equipe", !ui.falhou && time.value.atualizando, () => { if (naTela()) ler(); });
      if (!naTela()) return;
      marcar(ui.denovo && !ui.falhou ? RELER : RELOGIO);
      ui.denovo = false;
      desenhar();
    });
  }
  // Um relógio só. Fora da tela ele não se rearma; com a aba escondida nada é pedido, e a volta para a aba relê.
  function marcar(espera) {
    clearTimeout(ui.relogio);
    ui.relogio = setTimeout(() => { if (naTela() && !document.hidden) ler(); }, espera);
  }
  const naTela = () => currentView() === "equipe";
  const temEquipe = () => Boolean(ui.time && ui.papeis);

  async function tentar() {
    ui.falhou = false;
    ui.lendo = null;
    ui.no.closest("main")?.focus({ preventScroll: true });  // o botão sai da tela enquanto lê
    const leitura = ler();
    desenhar();
    await leitura;
    if (naTela() && ui.falhou) ui.no.querySelector(".eq-acao")?.focus({ preventScroll: true });
  }

  // Máquinas: as do cadastro. O seletor só existe com duas ou mais na equipe; a escolha que não está nela vale como Todos.
  const nomeMaquina = (maquina) => ui.papeis.nomes_maquinas[maquina] || maquina;
  const nomesMaquinas = (item) => item.maquinas.map(nomeMaquina).join(" e ") || "sem máquina";
  const daEquipe = (equipe) => [...equipe.orquestradores, ...equipe.chefes, ...equipe.chefes.flatMap((chefe) => chefe.equipe), ...equipe.soltos];
  function filtrar(equipe) {
    const todos = daEquipe(equipe), escolha = pref("equipe.maquina", "");
    const maquinas = [...new Set(todos.flatMap((item) => item.maquinas))].sort((a, b) => nomeMaquina(a).localeCompare(nomeMaquina(b), "pt-BR"));
    if (maquinas.length < 2) return { ...equipe, maquinas: [], maquina: "" };
    if (!maquinas.includes(escolha)) return { ...equipe, maquinas, maquina: "" };
    const nela = (item) => item.maquinas.includes(escolha);
    // Coordenador de outra máquina fica só como título de quem trabalha com ele nesta, e não entra na conta.
    const chefes = equipe.chefes.map((chefe) => ({ ...chefe, deFora: !nela(chefe), parte: chefe.equipe.length > 0, equipe: chefe.equipe.filter(nela) }));
    return { ...equipe, maquinas, maquina: escolha, semMaquina: todos.filter((item) => !item.maquinas.length).length,
      orquestradores: equipe.orquestradores.filter(nela), chefes: chefes.filter((chefe) => !chefe.deFora || chefe.equipe.length), soltos: equipe.soltos.filter(nela) };
  }
  // O mesmo seletor do quadro (`.contexto`); o clique é o da tela.
  function seletor(equipe) {
    return equipe?.maquinas.length ? h("div", { class: "contexto", role: "group", "aria-label": "Máquina" }, ["", ...equipe.maquinas].map((maquina) =>
      h("button", { type: "button", class: "contexto-opcao", "data-chave": "m" + maquina, "data-acao": "maquina", "data-maquina": maquina, "aria-pressed": String(maquina === equipe.maquina) }, maquina ? nomeMaquina(maquina) : "Todos"))) : null;
  }

  // O modelo da tela Agentes, sem a busca de outra tela. Quem tem cargo gravado fica na frente do cargo, que vale mais que a do card.
  function montar() {
    const busca = app.busca, { pessoas, maquinas, donos, aqui } = ui.papeis, onde = (referencia) => maquinas[referencia] || [];
    let modelo;
    app.busca = "";
    try { modelo = teamModel(ui.time, [], {}); } finally { app.busca = busca; }
    const chefes = modelo.everyone.filter((entrada) => entrada.item).map(({ key, face, item }) => ({ chave: key, face, frente: item.frente, nome: shortFront(face.nome), numero: "%" + face.numero, maquinas: onde(item.agente?.referencia || donos[item.frente]), equipe: [], item }));
    const soltos = [];
    const por = (pessoa, chefe) => {
      const papel = pessoas[pessoa.referencia];
      const dona = papel?.frente ? chefes.find((outro) => outro.frente === papel.frente) : chefe;
      (dona ? dona.equipe : soltos).push({ cargo: papel?.cargo || DESENVOLVEDOR, chave: pessoa.referencia, ordem: pessoa.numero, numero: personRef(pessoa), maquinas: onde(pessoa.referencia) });
    };
    for (const chefe of chefes) for (const pessoa of chefe.item.desenvolvedores) por(pessoa, chefe);
    // Agente antigo sem frente não é equipe: entra quem tem cargo gravado ou trabalha agora.
    for (const pessoa of ui.time.outros) if (pessoa.turno || pessoas[pessoa.referencia]) por(pessoa, null);
    for (const lista of [soltos, ...chefes.map((chefe) => chefe.equipe)]) lista.sort((a, b) => a.ordem - b.ordem);  // ordem fixa, para a pessoa decorar
    const orquestradores = modelo.bosses.map(({ key, person, face }) => ({ chave: key, cargo: ORQUESTRADOR, nome: person.fora ? face.nome : ORQUESTRADOR, numero: person.numero ? ">" + person.numero : "", maquinas: person.referencia ? onde(person.referencia) : aqui }));  // sem cadastro, o chat foi achado neste PC
    return filtrar({ chefes, soltos, orquestradores, vazia: !chefes.length && !soltos.length });
  }

  // Quem ocupa um cargo. A equipe vazia não conta o Orquestrador: sem coordenador, os cargos fixos vão para Faltam.
  function quem(equipe, cargo) {
    if (!equipe || equipe.vazia) return [];
    if (cargo === COORDENADOR) return equipe.chefes.filter((chefe) => !chefe.deFora).map(({ nome, numero }) => ({ onde: nome, numero }));
    const em = (lista, onde) => lista.filter((pessoa) => pessoa.cargo === cargo).map(({ numero }) => ({ onde, numero }));
    return [...equipe.chefes.flatMap((chefe) => em(chefe.equipe, chefe.nome)), ...em([...equipe.orquestradores, ...equipe.soltos], "")];
  }
  // Falta: cargo que o YABook ainda não tem ou vaga fixa sem ninguém. Pausado e descartável não faltam.
  const falta = (equipe, cargo) => cargo.previsto || Boolean(equipe) && cargo.fixo && !cargo.pausado && !quem(equipe, cargo.nome).length;
  const usos = (numero) => (numero ? `${numero} ${numero === 1 ? "uso" : "usos"}` : "sem uso gravado");
  const usosDe = (equipe, item) => (item.usos === null || !equipe?.maquina ? item.usos : item.usos_maquinas[equipe.maquina] || 0);
  const naEquipe = (equipe) => (equipe?.maquina ? "na máquina " + nomeMaquina(equipe.maquina) : "na sua equipe");
  const cargos = () => ui.papeis?.cargos || [];
  const cargo = (nome) => cargos().find((item) => item.nome === nome);

  // Peças
  function pessoa(item, face) {
    const dentro = [iconePessoa(item.cargo, face), h("b", {}, item.cargo), h("span", { class: "eq-num" }, item.numero)];
    return h("li", { "data-chave": item.chave }, cargo(item.cargo)
      ? h("button", { type: "button", class: "eq-pe", "data-cargo": item.cargo, "data-origem": "p" + item.chave }, dentro)
      : h("div", { class: "eq-pe", "data-cargo": item.cargo }, dentro));
  }
  const cartao = (chave, cabeca, gente) => h("article", { class: "eq-co", "data-chave": chave }, cabeca, h("ul", { class: "eq-equipe" }, gente));

  function orquestrador(item) {
    const conhecido = cargo(ORQUESTRADOR);
    const dentro = [iconeCargo(ORQUESTRADOR, 40), h("span", { class: "eq-orq-texto" }, h("b", {}, item.nome), conhecido?.frase ? h("small", {}, conhecido.frase) : null), h("span", { class: "eq-num" }, item.numero)];
    const comum = { class: "eq-pe eq-orq", "data-chave": item.chave, "data-cargo": ORQUESTRADOR };
    return conhecido ? h("button", { type: "button", ...comum, "data-origem": "o" + item.chave }, dentro) : h("div", comum, dentro);
  }

  function lista(equipe) {
    const chefes = quem(equipe, COORDENADOR).length, total = equipe.chefes.reduce((soma, chefe) => soma + chefe.equipe.length, 0), vagos = cargos().filter((item) => falta(equipe, item)).length;
    const conta = (numero, texto) => h("span", {}, h("b", {}, numero), " ", texto);
    return h("div", { class: "eq-lista" }, ui.falhou || ui.time.falhou ? h("p", { class: "eq-velha", role: "status" }, `Não consegui atualizar a equipe. ${ui.boa ? `Lida ${when(ui.boa)}. ` : ""}`, h("button", { type: "button", class: "eq-link", "data-acao": "tentar" }, "Tentar de novo")) : null,
      h("div", { class: "eq-topo" }, h("p", { class: "eq-conta", "aria-live": "polite" }, conta(chefes, chefes === 1 ? "coordenador" : "coordenadores"), conta(total, "na equipe deles"),
        ui.papeis.catalogo === "lido" ? conta(vagos, vagos === 1 ? "cargo falta" : "cargos faltam") : null), seletor(equipe)),
      equipe.semMaquina ? h("p", { class: "eq-fora" }, equipe.semMaquina === 1 ? "1 agente sem máquina registrada ficou de fora." : `${equipe.semMaquina} agentes sem máquina registrada ficaram de fora.`) : null,
      h("div", { class: "eq-grade" }, equipe.orquestradores.map(orquestrador),
        equipe.chefes.map((chefe) => cartao(chefe.chave, h("div", { class: "eq-dono" }, iconeFrente(chefe.face), h("div", {}, h("h2", { class: "eq-nome" }, chefe.nome), h("span", { class: "eq-num" }, chefe.deFora ? `${chefe.numero} · ${nomesMaquinas(chefe)}` : chefe.numero))),
          chefe.equipe.length ? chefe.equipe.map((item) => pessoa(item, chefe.face)) : h("li", { class: "eq-so" }, chefe.parte ? "Sem equipe nesta máquina" : "Trabalha sozinho"))),
        equipe.soltos.length ? cartao("soltos", h("div", { class: "eq-dono solta" }, h("h2", { class: "eq-nome" }, "Sem coordenador")), equipe.soltos.map((item) => pessoa(item, { cor: "cinza" }))) : null));
  }

  const aviso = (chave, titulo, ...resto) => h("div", { class: "eq-aviso", "data-chave": chave }, h("h2", {}, titulo), resto);
  function principal(equipe) {
    if (equipe) return equipe.vazia ? aviso("vazia", "Sua equipe ainda está vazia", h("p", {}, "Para criar o primeiro coordenador, escreva num chat: ", h("code", {}, "YABook assume coordenador do +Nome"))) : lista(equipe);
    if (ui.falhou) return aviso("erro", "Não consegui ler a equipe", ui.motivo ? h("p", {}, ui.motivo) : null, cargos().length ? h("p", {}, "Os cargos e os documentos continuam abrindo ao lado.") : null,
      h("button", { type: "button", class: "eq-acao", "data-acao": "tentar" }, "Tentar de novo"));
    return h("div", { class: "eq-lendo", role: "status" }, h("h2", { class: "eq-titulo" }, "Lendo a equipe…"), h("div", { class: "eq-grade", "aria-hidden": "true" }, Array.from({ length: 8 }, () => h("div", { class: "eq-osso" }))));
  }

  function coluna(equipe) {
    const cartaoCargo = (item) => {
      const vago = falta(equipe, item), n = quem(equipe, item.nome).length;
      const nota = item.previsto ? "ainda não existe" : item.pausado ? "pausado" : vago ? "ninguém ocupa" : item.fixo ? (equipe ? `${n} na equipe` : "") : item.usos === null ? "" : usos(usosDe(equipe, item));
      return h("button", { type: "button", class: "eq-ca" + (vago ? " falta" : ""), "data-chave": item.nome, "data-cargo": item.nome, "data-origem": "c" + item.nome, "aria-pressed": String(ui.aberto === item.nome) },
        iconeCargo(item.nome, 34, vago), h("span", {}, h("b", {}, item.nome), nota ? h("span", { class: "eq-num" }, nota) : null));
    };
    const grupo = (nome, itens, nota) => (itens.length ? h("section", { "data-chave": nome }, h("h3", {}, nome, nota ? h("small", {}, " " + nota) : null), h("div", { class: "eq-ca-grade" }, itens.map(cartaoCargo))) : null);
    const vaga = (item) => falta(equipe, item), estado = ui.papeis?.catalogo;
    const linha = !ui.papeis ? (ui.falhou ? "Não consegui ler os cargos." : "Lendo os cargos…") : estado === "ausente" ? "O catálogo de cargos ainda não está nesta versão do YABook."
      : estado === "falhou" ? "Não consegui ler os cargos." : cargos().length ? null : "O catálogo de cargos está vazio.";
    return [h("h2", { class: "eq-titulo" }, "Cargos do YABook"), linha ? h("p", { class: "eq-sem" }, linha, estado === "falhou" ? [" ", h("button", { type: "button", class: "eq-link", "data-acao": "tentar" }, "Tentar de novo")] : null) : null,
      grupo("Faltam " + naEquipe(equipe), cargos().filter(vaga)), grupo("Fixos", cargos().filter((item) => item.fixo && !vaga(item))),
      grupo("Descartáveis", cargos().filter((item) => !item.fixo && !vaga(item)), "entram, entregam e saem")];
  }

  // Documento do cargo
  // Lista só de rótulos vira tabela de duas colunas; o texto é o mesmo.
  const rotulos = (pares) => h("dl", {}, pares.map(([rotulo, ...texto]) => h("div", {}, h("dt", {}, rotulo), h("dd", {}, texto))));
  function texto(fonte) {
    const nos = markdown(fonte);
    return nos.map((no) => {
      const itens = no.tagName === "UL" ? [...no.children] : [];
      if (itens.length < 2 || !itens.every((item) => item.firstChild?.nodeName === "STRONG" && item.firstChild.textContent.endsWith(":"))) return no;
      return rotulos(itens.map((item) => { const [rotulo, ...resto] = item.childNodes; return [rotulo.textContent.slice(0, -1), ...resto]; }));
    });
  }
  function parte({ titulo, texto: fonte }) {
    const dentro = h("div", { class: "eq-dentro" }, texto(fonte)), previa = [...dentro.children].map((no) => no.textContent).join(" ").replace(/\s+/g, " ").trim().slice(0, 150);
    return h("details", { "data-chave": titulo }, h("summary", {}, svg('<path d="M9 6l6 6-6 6"/>', "eq-seta"), h("span", {}, h("b", {}, titulo), h("small", {}, previa))), dentro);
  }
  function corpo(item) {
    if (item.previsto) return rotulos([["O que faz", item.frase], ["O que você ganha", item.ganho]].filter(([, valor]) => valor));
    const { resumo, texto: lido, porque } = item;
    if (!resumo.length && !lido && !porque.length) return h("p", {}, "Este cargo ainda não tem documento.");
    return [resumo.length ? rotulos(resumo.map(([rotulo, valor]) => [rotulo, ...markdownInline(valor)])) : null, lido ? [h("h2", {}, "O que ele lê"), texto(lido)] : null,
      porque.length ? [h("div", { class: "eq-tras" }, h("h2", {}, resumo.length || lido ? "Por trás do cargo" : "Documento"),
        porque.length > 1 ? h("button", { type: "button", class: "eq-tudo", "data-acao": "tudo" }, ui.tudo ? "Fechar tudo" : "Abrir tudo") : null), porque.map(parte)] : null];
  }
  function documento(equipe, item) {
    const gente = quem(equipe, item.nome), fato = (rotulo, valor) => h("span", {}, h("span", {}, rotulo), valor);
    const nomes = gente.map(({ onde, numero }) => (item.nome === COORDENADOR ? onde : [onde, numero].filter(Boolean).join(" "))).join(", ");
    const fatos = [item.previsto ? fato("Situação", "O YABook ainda não tem") : item.pausado ? fato("Situação", "Pausado") : null,
      !item.previsto && item.fixo && equipe && (nomes || !item.pausado) ? fato("Quem ocupa", nomes || "Ninguém " + naEquipe(equipe)) : null,
      !item.previsto && !item.fixo && item.usos !== null ? fato("Usos", usosDe(equipe, item) || "nenhum gravado") : null].filter(Boolean);
    return h("article", { class: "eq-doc", "data-chave": item.nome, "aria-labelledby": "eq-doc-titulo" },
      h("div", { class: "eq-doc-barra" }, h("button", { type: "button", class: "eq-volta", "data-acao": "volta" }, svg('<path d="M15 5l-7 7 7 7"/>', "eq-seta"), "Equipe"), seletor(equipe)),
      h("header", {}, h("div", { class: "eq-doc-topo" }, iconeCargo(item.nome, 54, falta(equipe, item)), h("div", {}, h("h2", { id: "eq-doc-titulo", tabindex: "-1" }, item.nome), item.frase ? h("p", {}, item.frase) : null)),
        fatos.length ? h("div", { class: "eq-fatos" }, fatos) : null),
      h("div", { class: "eq-texto" }, corpo(item)));
  }

  function desenhar() {
    const equipe = temEquipe() ? montar() : null;
    if (ui.aberto && !cargo(ui.aberto)) ui.aberto = null;
    const [conteudo, lado] = ui.no.children;
    patchChildren(conteudo, h("div", {}, ui.aberto ? documento(equipe, cargo(ui.aberto)) : principal(equipe)));
    patchChildren(lado, h("div", {}, coluna(equipe)));
    conferirTudo();
    acender();
  }

  // Quem abre e fecha as partes é a pessoa: uma leitura nova não mexe nelas, só o botão acompanha.
  function conferirTudo() {
    const partes = [...ui.no.querySelectorAll(".eq-texto details")], botao = ui.no.querySelector(".eq-tudo");
    ui.tudo = partes.length > 0 && partes.every((no) => no.open);
    if (botao) fill(botao, ui.tudo ? "Fechar tudo" : "Abrir tudo");
  }

  // Com o mouse ou o foco do teclado num cargo, quem o ocupa acende e o resto apaga; se ninguém na tela o ocupa, nada apaga.
  function acender(nome = ui.apontado) {
    ui.apontado = nome;
    const pessoas = [...ui.no.querySelectorAll(".eq-pe")], tem = Boolean(nome) && nome !== COORDENADOR && pessoas.some((no) => no.dataset.cargo === nome);
    ui.no.querySelector(".eq-grade")?.classList.toggle("filtra", tem);
    for (const no of ui.no.querySelectorAll(".eq-co")) no.classList.toggle("fora", tem && ![...no.querySelectorAll(".eq-pe")].some((outro) => outro.dataset.cargo === nome));
    for (const no of [...pessoas, ...ui.no.querySelectorAll(".eq-ca")]) no.classList.toggle("aceso", Boolean(nome) && no.dataset.cargo === nome);
  }

  const rolador = () => ui.no.closest("main") || ui.no;
  function abrir(nome, origem) {
    if (!ui.aberto) ui.rolagem = rolador().scrollTop;
    Object.assign(ui, { aberto: nome, origem, tudo: false, apontado: null });
    desenhar();
    rolador().scrollTop = 0;
    ui.no.querySelector("#eq-doc-titulo").focus({ preventScroll: true });
  }
  function fechar() {
    Object.assign(ui, { aberto: null, apontado: null });
    desenhar();
    rolador().scrollTop = ui.rolagem;
    [...ui.no.querySelectorAll("[data-origem]")].find((no) => no.dataset.origem === ui.origem)?.focus({ preventScroll: true });
  }

  function clicar(event) {
    const acao = event.target.closest("[data-acao]")?.dataset.acao;
    if (acao === "volta") return fechar();
    if (acao === "tentar") return tentar();
    if (acao === "maquina") {
      setPref("equipe.maquina", event.target.closest("[data-maquina]").dataset.maquina);
      return desenhar();
    }
    if (acao === "tudo") {
      const abertas = !ui.tudo;
      for (const no of ui.no.querySelectorAll(".eq-texto details")) no.open = abertas;
      return conferirTudo();
    }
    const alvo = event.target.closest("[data-origem]");
    if (alvo) return alvo.dataset.cargo === ui.aberto ? fechar() : abrir(alvo.dataset.cargo, alvo.dataset.origem);
  }

  function criar() {
    ui.no = h("div", { class: "eq" }, h("section", { class: "eq-principal", "aria-label": "Equipe" }), h("aside", { class: "eq-cargos", "aria-label": "Cargos do YABook" }));
    ui.no.addEventListener("click", clicar);
    ui.no.addEventListener("toggle", conferirTudo, true);
    document.addEventListener("visibilitychange", () => { if (!document.hidden && naTela()) ler(); });
    const alvo = (event) => event.target.closest?.("[data-cargo]");
    ui.no.addEventListener("mouseover", (event) => { if (alvo(event)?.dataset.cargo !== ui.apontado) acender(alvo(event)?.dataset.cargo || null); });
    ui.no.addEventListener("mouseleave", () => acender(null));
    ui.no.addEventListener("focusin", (event) => { if (event.target.matches(":focus-visible")) acender(alvo(event)?.dataset.cargo || null); });
    ui.no.addEventListener("focusout", () => acender(null));
    // Depois do app.js, que fecha antes o menu, o painel lateral e o visualizador.
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing || !ui.aberto || currentView() !== "equipe" || app.visualizador) return;
      event.preventDefault();
      fechar();
    });
  }

  function render() {
    if (!ui.no) criar();
    if (!ui.no.isConnected) Object.assign(ui, { aberto: null, apontado: null });  // vir de outra tela é entrada nova
    // O aviso que chega durante uma leitura, ou logo depois dela, não se perde: vira uma leitura nova assim que puder.
    const passou = Date.now() - ui.em;
    if (ui.lendo) ui.denovo = true;
    else if (passou > RELER || !ui.no.isConnected) ler();
    else marcar(RELER - passou);
    desenhar();
    return ui.no;
  }

  window.Equipe = { render };
})();
