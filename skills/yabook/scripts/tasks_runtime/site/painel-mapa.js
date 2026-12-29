// Painel Mapa do Tasks (@1059): o que cada agente quis mostrar. Carrega depois do paineis.js e usa a moldura e as peças dele.
// O que o agente fez não é confiável e nunca entra na página: desenho e imagem só por <img>; página, só em <iframe> isolado,
// sem a origem do Tasks. Por isso o arquivo de uma tela também não abre em outra aba: ali ele teria a origem do Tasks.
"use strict";

(() => {
  if (!window.Paineis) return;
  // Até os dados entrarem no servidor, o painel só existe neste navegador com `?mapa=sim`. Depois, vale `true` e a trava sai.
  const LIBERADO = false;
  const { criarTroca, forma, svg, tempo } = window.Paineis;
  const RELER = 15000, DENOVO = 2000, PRAZO = 10000, LEGIVEL = 12, PESO = 4 * 1024 * 1024, PONTOS = 40e6, CRESCE = 1.25, PASSO = 80, TIPOS = { desenho: "Desenho", imagem: "Imagem", tela: "Tela", link: "Link" };
  const ICONES = {
    ampliar: '<path d="M9.5 2.5h4v4M13.5 2.5 9 7M6.5 13.5h-4v-4M2.5 13.5 7 9"/>',
    perto: '<circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5 14 14M5 7h4M7 5v4"/>',
    inteiro: '<circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5 14 14M5 7h4"/>',
    fora: '<path d="M7 3H3v10h10V9M9.5 2.5h4v4M13.5 2.5 8 8"/>',
    antes: '<path d="M10 3.5 5.5 8l4.5 4.5"/>', depois: '<path d="M6 3.5 10.5 8 6 12.5"/>',
    ligacao: '<path d="M6.5 9.5l3-3M7 4.5l1.3-1.3a3 3 0 0 1 4.3 4.3L11.3 9M9 11.5l-1.3 1.3a3 3 0 0 1-4.3-4.3L4.7 7"/>',
    alerta: '<path d="M8 2 14.5 13.5h-13zM8 6.5v3.25M8 11.75v.01"/>',
    sumiu: '<path d="M3.5 1.75h6l3 3v9.5h-9zM6 8l4 4m0-4-4 4"/>',
    tela: '<path d="M2 3h12v10H2zM2 6h12M4 4.5h.01"/>',
    mapa: '<path d="m2 4 4-1.5 4 1.5 4-1.5V12l-4 1.5L6 12l-4 1.5zM6 2.5V12m4-8v9.5"/>',
    desenho: '<path d="M2.5 2.5h4.5v4H2.5zM9 9.5h4.5v4H9zM7 4.5h4.25v5"/>', imagem: '<path d="M2 3h12v10H2zM2 11l3.5-3.5L8 10l2.5-2.5L14 11M5 5.5h.01"/>',
    x: '<path d="m4 4 8 8m0-8-8 8"/>',
  };
  const lim = (valor, minimo, maximo) => Math.max(minimo, Math.min(maximo, valor));
  const desenho = (nome) => { const marca = h("span", { class: "dc-i", "aria-hidden": "true" }); marca.innerHTML = svg(ICONES[nome]); return marca; };
  const esperar = (tempo) => new Promise((fim) => setTimeout(fim, tempo));
  const ponto = () => h("i", { class: "mp-ponto", "aria-hidden": "true" });
  const escondido = (texto) => h("span", { class: "sr-only" }, texto);
  const ha = (hora) => { const texto = tempo(hora); return !texto || texto === "agora" ? texto : "há " + texto; };
  const chaveDe = (texto) => String(texto).normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/^\+/, "").trim().toLowerCase();

  // Dados ---------------------------------------------------------------------------------------------------------------
  const textoOuNada = (valor) => valor === null || valor === undefined || typeof valor === "string";
  // O que não tem a forma combinada é ignorado: uma entrega ruim não derruba as outras.
  const serve = (cru) => Boolean(cru) && typeof cru === "object" && Boolean(cru.id) && ["string", "number"].includes(typeof cru.id) && Object.hasOwn(TIPOS, cru.tipo) && typeof cru.fonte === "string" && typeof cru.hora === "string" && Number.isFinite(Date.parse(cru.hora))
    && ["titulo", "chat", "conversa", "arquivo", "miniatura", "falha"].every((nome) => textoOuNada(cru[nome])) && (!cru.agente || typeof cru.agente === "object" && ["nome", "cor", "papel"].every((nome) => textoOuNada(cru.agente[nome])));
  const arquivoDe = (fonte) => { try { return decodeURIComponent(fonte.split(/[?#]/)[0].split(/[\\/]/).filter(Boolean).at(-1) || ""); } catch (falha) { return ""; } };
  const GENERICO = /^(imagem|desenho|tela|print|captura|sem titulo)?[\s_-]*\d*$/;
  const medida = (valor) => (Number.isFinite(valor) && valor > 0 ? Math.min(valor, 20000) : null);
  // Sem frente, quem mostrou é o próprio chat.
  function lerEntrega(cru) {
    const { tipo, fonte } = cru, id = String(cru.id), arquivo = arquivoDe(fonte), titulo = (cru.titulo || "").trim(), chave = chaveDe(titulo), nome = cru.agente?.nome || "";
    const fraco = GENERICO.test(chave) || chave === chaveDe(arquivo) || chave === chaveDe(arquivo.replace(/\.[^.]+$/, ""));
    return { id, rosto: nome ? { nome, cor: cru.agente.cor, papel: cru.agente.papel || "coordenador" } : { nome: "" }, dono: nome ? "frente " + chaveDe(nome) : "chat " + (cru.conversa || id), agente: nome ? teamBoss(shortFront(nome)) : cru.chat || "Chat sem nome",
      hora: cru.hora, quando: Date.parse(cru.hora), tipo, fonte, titulo: fraco ? TIPOS[tipo] + " sem título" : titulo, nomeDoArquivo: fraco ? arquivo : "",
      largura: medida(cru.largura), altura: medida(cru.altura), letra: medida(cru.menorLetra) || 16, arquivo: daqui(cru.arquivo), miniatura: /^data:image\//i.test(cru.miniatura) ? cru.miniatura : daqui(cru.miniatura), falha: cru.falha || "", visto: cru.visto === true };
  }
  // Endereço do próprio servidor, como o navegador o entende: "/\\fora" e "/<tabulação>/fora" sairiam daqui.
  function daqui(endereco) {
    if (!endereco) return "";
    try { const url = new URL(endereco, location.href); return url.origin === location.origin ? url.href : ""; } catch (falha) { return ""; }
  }

  // Só http e https, e nunca o próprio Tasks: aberto numa aba, um endereço dele teria a sessão da pessoa.
  function enderecoDe(fonte) {
    let url;
    try { url = new URL(fonte); } catch (falha) { return null; }
    const local = (nome) => ["localhost", "127.0.0.1", "[::1]"].includes(nome);
    if (!/^https?:$/.test(url.protocol)) return null;
    return url.origin === location.origin || local(url.hostname) && local(location.hostname) && url.port === location.port ? null : url;
  }
  // O arquivo tem endereço assinado, que vence; a página deste PC abre pelo endereço dela.
  function obraDe(item) {
    if (item.falha || item.tipo === "link") return "";
    if (item.tipo !== "tela" || item.arquivo) return item.arquivo;
    const url = enderecoDe(item.fonte);
    return url && ["localhost", "127.0.0.1"].includes(url.hostname) ? url.href : "";
  }
  const foraDoTasks = (item) => (item.tipo === "tela" && !item.arquivo ? enderecoDe(item.fonte) : null);
  const chaveDaCopia = (item) => item.id + " " + item.hora;
  // A imagem inteira, no dobro do tamanho em que a miniatura aparece. "" quando o navegador não deixa copiar.
  function reduzir(imagem, item) {
    const w = imagem.naturalWidth || item.largura || 800, h = imagem.naturalHeight || item.altura || 600, escala = Math.min(1, Math.max(116 / w, 80 / h), 1200 / Math.max(w, h));
    const tela = document.createElement("canvas");
    [tela.width, tela.height] = [w, h].map((lado) => Math.max(1, Math.round(lado * escala)));
    try {
      const pincel = tela.getContext("2d");
      pincel.imageSmoothingQuality = "high";
      pincel.drawImage(imagem, 0, 0, tela.width, tela.height);
      return tela.toDataURL("image/webp", 0.8);
    } catch (falha) { return ""; }
  }
  // A miniatura da entrega. "" quando pesa demais ou não abre: fica o ícone. `null` quando vale tentar depois.
  async function baixarCopia(item) {
    if (item.largura * item.altura > PONTOS) return "";
    const corte = new AbortController(), prazo = setTimeout(() => corte.abort(), PRAZO);
    let endereco = "";
    try {
      const resposta = await fetch(item.arquivo, { signal: corte.signal });
      if (!resposta.ok) return [403, 503].includes(resposta.status) ? null : "";
      if (Number(resposta.headers.get("Content-Length")) > PESO) return "";
      endereco = URL.createObjectURL(await resposta.blob());
    } catch (falha) { return null; } finally { clearTimeout(prazo); if (!endereco) corte.abort(); }
    const imagem = new Image();
    imagem.src = endereco;
    try { await imagem.decode(); return reduzir(imagem, item); } catch (falha) { return ""; } finally { URL.revokeObjectURL(endereco); }
  }

  // PR, prévia e outros links: o número faz o papel da figura.
  function lerLigacao(item) {
    const url = enderecoDe(item.fonte), github = url?.hostname === "github.com" && url.pathname.match(/\/(pull|issues)\/(\d+)/);
    if (github) return { url, onde: "GitHub · " + (github[1] === "pull" ? "pull request" : "issue"), numero: "#" + github[2], botao: "Abrir no GitHub" };
    if (url && ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)) return { url, onde: "Prévia neste PC", numero: url.port ? ":" + url.port : "Prévia", botao: "Abrir a prévia" };
    if (url) return { url, onde: url.hostname, numero: item.tipo === "tela" ? "Prévia" : "Link", botao: "Abrir" };
    return { url: null, onde: "Documento", numero: /plano/i.test(item.titulo + item.fonte) ? "Plano" : "Arquivo", botao: "" };
  }

  // Obra ----------------------------------------------------------------------------------------------------------------
  // Regra dos 12 px: inteira se a menor letra fica com 12 px ou mais; senão, de perto, com ela a 12 px, a partir do começo.
  const escalaLegivel = (obra) => LEGIVEL / obra.letra;
  const escalaInteira = (obra, largura, altura) => Math.min(CRESCE, largura / obra.w, altura / obra.h);

  // Desenha a entrega num espaço que anda: abas nas bordas, arraste, roda e setas. Serve ao painel e ao Ampliar.
  function criarCena(item, { aoTocar, aoMudar, dica, renovar }) {
    const obra = { w: item.largura || (item.tipo === "tela" ? 1280 : 0), h: item.altura || (item.tipo === "tela" ? 800 : 0), letra: item.letra };
    const palco = h("div", { class: "mp-palco", tabindex: "0", role: "button", "data-foco": "palco" }), caixa = h("div", { class: "mp-obra" });
    const espera = h("div", { class: "mp-espera" }, h("i", { class: "mp-osso" }), h("span", { role: "status" }, "Carregando " + (item.tipo === "tela" ? "a tela" : item.tipo === "imagem" ? "a imagem" : "o desenho") + "…"));
    const abas = Object.fromEntries([["e", "à esquerda", "antes"], ["d", "à direita", "depois"], ["c", "acima", "antes"], ["b", "abaixo", "depois"]].map(([lado, onde, icone]) =>
      [lado, h("button", { type: "button", class: "mp-aba " + lado, hidden: true, "aria-label": "Ver o que está " + onde, onclick: () => andar(lado) }, h("span", {}, desenho(icone)))]));
    const no = h("div", { class: "mp-cena" }, palco, Object.values(abas), espera);
    const cena = { no, palco, obra, pronta: false, falhou: false, corta: false, ajustar, minimapa };
    let x = 0, y = 0, w = 0, alt = 0, W = 0, H = 0, mini = null, feita = "", inicio = null;
    const conteudo = item.tipo === "tela"
      // Sem `allow-same-origin`, e parada: não recebe clique, tecla nem foco.
      ? h("iframe", { sandbox: "allow-scripts", referrerpolicy: "no-referrer", title: item.titulo, tabindex: "-1", inert: true })
      : h("img", { alt: "", draggable: "false" });
    if (item.tipo !== "tela") cena.imagem = conteudo;
    conteudo.addEventListener("load", () => {
      if (!conteudo.getAttribute("src")) return;  // o quadro ainda em branco
      if (item.tipo !== "tela" && !(item.largura && item.altura)) Object.assign(obra, { w: conteudo.naturalWidth || 800, h: conteudo.naturalHeight || 600 });
      cena.pronta = true;
      espera.hidden = true;
      feita = "";
      aoMudar(cena);
    });
    const falhar = () => { cena.falhou = true; aoMudar(cena); };
    // Endereço vencido (403): pede a lista de novo, uma vez. Registro preso (503): espera e repete, até três vezes.
    // O quadro não diz que falhou, então a tela é conferida antes.
    async function situacao(endereco) {
      const corte = new AbortController();
      try { return (await fetch(endereco, { signal: corte.signal })).status; } catch (falha) { return 0; } finally { corte.abort(); }
    }
    let renovou = false, presos = 0;
    async function outroEndereco(endereco, resposta) {
      if (resposta === 503 && presos++ < 3) { await esperar(DENOVO); return endereco; }
      if (resposta !== 403 || renovou) return "";
      renovou = true;
      return renovar(item.id);
    }
    conteudo.addEventListener("error", async () => { const antes = conteudo.src, novo = item.arquivo && await outroEndereco(antes, await situacao(antes)); if (novo) conteudo.src = novo; else falhar(); });
    (async () => {
      let endereco = obraDe(item);
      if (item.tipo === "tela" && item.arquivo) {
        for (let resposta; endereco && (resposta = await situacao(endereco)) !== 200;) endereco = await outroEndereco(endereco, resposta);
      }
      if (endereco) conteudo.src = endereco; else falhar();
    })();
    caixa.append(conteudo);
    palco.append(caixa);

    function some(lado, sim) {
      const tinha = sim && no.ownerDocument.activeElement === abas[lado];
      abas[lado].hidden = sim;
      if (tinha) abas[{ e: "d", d: "e", c: "b", b: "c" }[lado]].focus();
    }
    function prender() {
      const cortaX = w > W + 1, cortaY = alt > H + 1;
      x = cortaX ? lim(x, W - w, 0) : (W - w) / 2;
      y = cortaY ? lim(y, H - alt, 0) : (H - alt) / 2;
      caixa.style.transform = `translate(${x}px, ${y}px)`;
      const mais = { e: cortaX && x < -1, d: cortaX && x > W - w + 1, c: cortaY && y < -1, b: cortaY && y > H - alt + 1 };
      for (const lado of "edcb") if (mais[lado]) some(lado, false);  // primeiro as que aparecem: o foco pode ir para uma delas
      for (const lado of "edcb") if (!mais[lado]) some(lado, true);
      cena.corta = cortaX || cortaY;
      palco.classList.toggle("corta", cena.corta);
      if (mini?.isConnected) {
        const k = mini.clientWidth / w, janela = mini.querySelector("i");
        Object.assign(janela.style, { left: Math.max(0, -x * k) + "px", top: Math.max(0, -y * k) + "px", width: Math.min(w, W) * k + "px", height: Math.min(alt, H) * k + "px" });
      }
    }
    function andar(lado) {
      if (lado === "e") x += W * 0.8;
      if (lado === "d") x -= W * 0.8;
      if (lado === "c") y += H * 0.8;
      if (lado === "b") y -= H * 0.8;
      prender();
    }
    // Mesmo tamanho e mesma escala: fica onde a pessoa deixou.
    function ajustar(perto) {
      [W, H] = [palco.clientWidth, palco.clientHeight];
      if (!obra.w || !W) return;
      const s = perto ? Math.max(escalaLegivel(obra), escalaInteira(obra, W, H)) : escalaInteira(obra, W, H), agora = [W, H, s].join();
      if (agora !== feita) {
        [feita, w, alt, x, y] = [agora, obra.w * s, obra.h * s, 0, 0];
        Object.assign(caixa.style, { width: w + "px", height: alt + "px" });
        if (item.tipo === "tela") Object.assign(conteudo.style, { width: obra.w + "px", height: obra.h + "px", transform: `scale(${s})` });
      }
      prender();
      dica.textContent = (cena.corta ? "Setas andam · " : "") + "Enter " + (no.closest("dialog") ? "alterna" : "amplia");
    }
    function minimapa(quadro) {
      if (mini === quadro) return prender();
      mini = quadro;
      if (!mini) return;
      const ir = (e) => { const r = mini.getBoundingClientRect(); x = W / 2 - (e.clientX - r.left) / r.width * w; y = H / 2 - (e.clientY - r.top) / r.height * alt; prender(); };
      mini.onpointerdown = (e) => { if (e.button) return; mini.setPointerCapture(e.pointerId); ir(e); };
      mini.onpointermove = (e) => { if (mini.hasPointerCapture(e.pointerId)) ir(e); };
      prender();
    }
    palco.addEventListener("pointerdown", (e) => { if (e.button) return; inicio = { px: e.clientX, py: e.clientY, x, y, andou: false }; palco.setPointerCapture(e.pointerId); });
    palco.addEventListener("pointermove", (e) => {
      if (!inicio) return;
      const dx = e.clientX - inicio.px, dy = e.clientY - inicio.py;
      if (Math.abs(dx) + Math.abs(dy) > 5) inicio.andou = true;
      if (inicio.andou && cena.corta) { x = inicio.x + dx; y = inicio.y + dy; prender(); }
    });
    palco.addEventListener("pointerup", () => { const era = inicio; inicio = null; if (era && !era.andou && cena.pronta) aoTocar(); });
    palco.addEventListener("pointercancel", () => { inicio = null; });
    // A roda só segura a rolagem enquanto o desenho ainda anda.
    no.addEventListener("wheel", (e) => {
      if (!cena.corta || e.ctrlKey) return;
      const antes = x + "," + y, k = e.deltaMode === 1 ? 32 : 1, deitada = w > W + 1, alta = alt > H + 1;
      if (deitada) x -= k * (e.shiftKey || !alta ? e.deltaX || e.deltaY : e.deltaX);
      if (alta && !e.shiftKey) y -= k * e.deltaY;
      prender();
      if (antes !== x + "," + y) e.preventDefault();
    }, { passive: false });
    no.addEventListener("keydown", (e) => {
      const seta = { ArrowLeft: [PASSO, 0], ArrowRight: [-PASSO, 0], ArrowUp: [0, PASSO], ArrowDown: [0, -PASSO] }[e.key];
      if (seta && cena.corta && !e.ctrlKey && !e.altKey && !e.metaKey) { e.preventDefault(); x += seta[0]; y += seta[1]; prender(); }
      if ((e.key === "Enter" || e.key === " ") && e.target === palco) { e.preventDefault(); if (cena.pronta && !e.repeat) aoTocar(); }
    });
    return cena;
  }

  // Painel --------------------------------------------------------------------------------------------------------------
  function painelMapa(no, { dizer }) {
    const doc = () => no.ownerDocument, win = () => doc().defaultView;  // sempre na hora: o painel pode mudar de janela
    const quem = h("div", { class: "mp-quem" }), dica = h("p", { class: "mp-dica", "aria-hidden": "true" }), faixa = h("p", { class: "mp-faixa", hidden: true }), figura = h("div", { class: "mp-figura" }), acoes = h("div", { class: "mp-acoes" });
    const foco = h("section", { class: "mp-foco", "aria-label": "Em destaque", "data-troca-largura": true }, quem, faixa, figura, acoes), lista = h("div", { class: "mp-outros", role: "group", "aria-label": "O que os outros mostraram" });
    const corpo = h("div", { class: "mp-corpo" }, foco, lista), vazio = h("div", { class: "mp-vazio", hidden: true }), velha = h("div", { class: "dc-velha", role: "status", hidden: true }), chegou = h("div", { class: "mp-chegou", hidden: true });
    const raiz = h("div", { class: "dc mp" }, velha, corpo, vazio, chegou);
    no.append(raiz);
    const troca = criarTroca(raiz);

    let entregas = null, erro = false, recusada = false, atual = null, modo = "", nadaNovo = false, aviso = null, mostradas = [], cena = null, figuraDe = "", tentativa = 0, grande = null, pedida = null, alturaFixa = {};
    let visivel = false, relogio = 0, pedido = 0, naLista = false, apertou = false;
    const chegadas = new Map(), conhecidas = new Set(), vistas = new Set(), enviando = new Set(), tirados = new Set();

    const novo = (item) => !item.visto && !vistas.has(item.id);
    const achar = (id) => entregas?.find((item) => item.id === id);
    // Um cartão por agente, com a entrega mais nova que falta ver ou, sem nenhuma, a mais nova. A aberta não se repete na lista.
    function outras() {
      const donos = new Map();
      for (const item of entregas || []) donos.set(item.dono, [...(donos.get(item.dono) || []), item]);
      return [...donos.values()].map((itens) => {
        const resto = itens.filter((item) => item.id !== atual?.id), item = resto.find(novo) || itens[0];
        return { item, total: resto.length };
      }).filter(({ item }) => item.id !== atual?.id);
    }
    const folha = (item, lado) => h("span", { class: "dc-ag" }, forma("folha", item.rosto, lado));

    // Leitura: só com o painel à vista. O destaque é escolhido ao abrir e não troca sozinho depois.
    // `false` quando a leitura falhou. A primeira recusa do servidor (registro preso) não vira aviso: repete logo.
    async function ler() {
      const vez = ++pedido;
      clearTimeout(relogio);
      let lidas = null, recusou = false;
      // O número no endereço separa os pedidos: o navegador faria o segundo esperar o primeiro, preso, terminar.
      const prazo = new Promise((fim, desistir) => setTimeout(desistir, PRAZO));
      try { lidas = (await Promise.race([chatRequest("/api/mostras?vez=" + vez), prazo])).entregas; } catch (falha) { recusou = Boolean(falha); }
      if (vez !== pedido || !visivel) return;
      const leu = Array.isArray(lidas), calada = recusou && !recusada;
      recusada = recusou;
      if (!calada) erro = !leu;
      if (leu) receber(lidas.filter(serve).map(lerEntrega).sort((a, b) => b.quando - a.quando));
      desenhar();
      if (!doc().hidden) relogio = setTimeout(ler, calada ? DENOVO : RELER);  // escondida, a volta lê
      return leu;
    }
    function receber(lidas) {
      const primeira = !entregas;
      entregas = lidas.filter((item) => !tirados.has(item.id));
      const agora = atual && achar(atual.id);
      if (!agora) {
        if (atual) dizer("O que você via saiu do Mapa.", true);
        destacar();
      } else atual = agora;
      if (!primeira) {
        const outrasNovas = entregas.filter((item) => !conhecidas.has(item.id) && novo(item) && item !== atual), chegada = outrasNovas[0];
        if (chegada) { if (lado()) outrasNovas.forEach(({ id }) => chegadas.set(id, 0)); else aviso = chegada; nadaNovo = false; dizer(`${chegada.agente} mostrou: ${chegada.titulo}`); }
      }
      if (aviso && !achar(aviso.id)) aviso = null;
      const chaves = new Set(entregas.map(chaveDaCopia));
      for (const chave of copias.keys()) if (!chaves.has(chave)) copias.delete(chave);
      for (const item of entregas) {
        conhecidas.add(item.id);
        if (!item.visto && vistas.has(item.id)) gravarVisto(item.id);  // o aviso anterior não chegou ao servidor
      }
    }
    // A nova mais recente; sem nenhuma, a última que a pessoa viu.
    function destacar() {
      const nova = entregas.find(novo);
      atual = achar(pedida) || nova || achar(pref("mapa.ultima", "")) || entregas[0] || null;
      nadaNovo = Boolean(atual) && !nova && !achar(pedida);
      pedida = null;
      modo = "";
    }
    async function gravarVisto(id) {
      if (enviando.has(id)) return;
      enviando.add(id);
      try { await chatRequest("/api/mostras", { acao: "visto", id }); } catch (falha) { /* a próxima leitura tenta de novo */ }
      enviando.delete(id);
    }
    function marcarVisto() {
      if (!atual || doc().hidden) return;
      if (pref("mapa.ultima", "") !== atual.id) setPref("mapa.ultima", atual.id);
      if (!novo(atual)) return;
      vistas.add(atual.id);
      gravarVisto(atual.id);
    }

    // Peças
    const falhaCurta = (item) => (item.falha === "fora-do-ar" ? h("em", {}, "fora do ar") : item.falha === "sumiu" ? h("em", {}, "arquivo sumiu") : item.nomeDoArquivo);
    // Miniaturas: uma cópia por entrega, guardada enquanto a página vive. O endereço do arquivo muda com o tempo; a entrega, não.
    const copias = new Map(), pedindo = new Set();
    let fila = Promise.resolve(), olheiro = null;
    const figurinha = (copia) => h("img", { src: copia, alt: "", draggable: "false" });
    const copiaDe = (item) => item.miniatura || copias.get(chaveDaCopia(item));
    function miniatura(item) {
      const copia = item.falha !== "sumiu" && copiaDe(item), falta = copia === undefined && !item.falha && item.arquivo && ["desenho", "imagem"].includes(item.tipo);
      return h("span", { class: "mp-mini", "aria-hidden": "true", "data-mini": falta ? chaveDaCopia(item) : null }, copia ? figurinha(copia)
        : item.falha === "sumiu" ? desenho("sumiu") : item.tipo === "link" ? lerLigacao(item).numero : desenho(item.tipo), novo(item) ? ponto() : null);
    }
    function guardarCopia(item, copia) {
      const chave = chaveDaCopia(item);
      copias.set(chave, copia);
      for (const no of lista.querySelectorAll(`[data-mini="${CSS.escape(chave)}"]`)) {
        no.removeAttribute("data-mini");
        if (copia) no.firstChild.replaceWith(figurinha(copia));
      }
    }
    // Uma de cada vez, e só de cartão à vista.
    function pedirCopia(chave) {
      if (copias.has(chave) || pedindo.has(chave)) return;
      pedindo.add(chave);
      fila = fila.then(async () => {
        const item = visivel && !copias.has(chave) && entregas?.find((outra) => chaveDaCopia(outra) === chave), copia = item && item.arquivo ? await baixarCopia(item) : null;
        if (copia !== null && !copias.has(chave)) guardarCopia(item, copia);
      }).catch(() => {}).then(() => pedindo.delete(chave));
    }
    function linha({ item, total }) {
      const pedacos = [item.agente, ha(item.hora), total > 1 ? "mais " + (total - 1) : "", falhaCurta(item)].filter(Boolean);
      return h("button", { type: "button", class: "mp-linha" + (novo(item) ? "" : " visto") + (chegadas.has(item.id) ? " chegada" : ""), "data-chave": item.id, "data-a": "escolher", "data-k": item.id }, folha(item, 36), h("b", {}, item.titulo),
        h("small", {}, pedacos.flatMap((pedaco, i) => (i ? [" · ", pedaco] : [pedaco])), novo(item) ? escondido(" · novo") : null), miniatura(item));
    }
    function grupo(nome, itens) {
      return itens.length ? h("section", { "data-chave": nome }, h("div", { class: "mp-grupo" }, h("h3", {}, nome), h("span", {}, itens.length)), h("div", { class: "mp-lista" }, itens.map(linha))) : null;
    }
    function cabeca() {
      const quadros = () => h("span", { class: "dc-quadros", "aria-hidden": "true" }, h("i"), h("i"), h("i"), h("i"));
      const trocar = outras().length ? h("button", { type: "button", class: "dc-trocar", "data-a": "trocar", "data-trocar": true, "aria-haspopup": "menu", "aria-expanded": String(troca.aberta()) },
        quadros(), "Trocar", outras().some(({ item }) => novo(item)) ? [ponto(), escondido(", há novidade")] : null)
        : h("span", { class: "dc-trocar mp-vaga", "aria-hidden": "true" }, quadros(), "Trocar");  // guarda o lugar: o título não muda de altura quando chega a segunda
      return [folha(atual, 42), h("h3", {}, atual.titulo), h("p", { class: "mp-quando" + (atual.nomeDoArquivo ? " duas" : "") }, h("b", {}, atual.agente), " mostrou " + ha(atual.hora) + (atual.nomeDoArquivo ? " · " + atual.nomeDoArquivo : "")), trocar];
    }
    const acao = (nome, texto, classe = "") => h("button", { type: "button", class: "botao" + classe, "data-a": nome, "data-chave": nome }, texto);
    const abrirFora = (url, texto, classe = "") => h("a", { class: "botao" + classe, "data-chave": "fora", href: url.href, target: "_blank", rel: "noopener noreferrer" }, desenho("fora"), texto);
    function semFigura(item) {
      if (item.falha === "sumiu") return h("div", { class: "mp-falha" }, desenho("sumiu"), h("h4", {}, "O arquivo não está mais aqui"), item.fonte ? h("p", {}, item.fonte) : null,
        h("div", { class: "mp-botoes" }, item.fonte ? acao("copiar", "Copiar o caminho") : null, acao("tirar", "Tirar do Mapa", " discreto")));
      const { url, onde, numero, botao } = lerLigacao(item), fora = item.falha === "fora-do-ar";
      return h("div", { class: "mp-ligacao" + (fora ? " fora" : "") },
        h("div", {}, h("p", { class: "mp-onde" }, desenho("ligacao"), onde), h("p", { class: "mp-numero" }, numero)),
        h("div", {}, fora ? h("p", { class: "mp-ruim" }, desenho("alerta"), "Fora do ar") : null,
          h("div", { class: "mp-botoes" }, fora ? acao("tentar", "Tentar de novo", " primario") : url ? abrirFora(url, botao, " primario") : null, item.fonte && (fora || !url) ? acao("copiar", fora || /^https?:/.test(item.fonte) ? "Copiar o endereço" : "Copiar o caminho") : null),
          h("p", { class: "mp-endereco" }, (fora ? "Não respondeu agora. " : "") + item.fonte)));
    }

    // Desenho
    const lado = () => (no.closest(".pn") || raiz).offsetWidth >= 960;  // o painel inteiro, com a borda
    // Depois de calculada, a altura só muda com outra obra, outro modo ou outro tamanho de painel: entrega que chega não mexe nela.
    function alturaPara(obra) {
      const chave = [atual.id, modo, tentativa, obra.w, obra.h, raiz.clientWidth, raiz.clientHeight].join();
      if (alturaFixa.chave !== chave) alturaFixa = { chave, valor: alturaDaObra(obra) };
      return alturaFixa.valor;
    }
    // A obra pede a altura de que precisa; o resto é da lista: 42 px do título e 56 px por linha.
    function alturaDaObra(obra) {
      const W = foco.clientWidth, alto = raiz.clientHeight + 42, resto = mostradas, novas = resto.filter(({ item }) => novo(item)).length;
      const fora = corpo.clientHeight - 10 - quem.offsetHeight - (faixa.hidden ? 0 : faixa.offsetHeight + 10) - 47, sobra = (n) => Math.max(180, fora - (n ? 42 + 56 * n : 0));
      const linhas = !resto.length ? 0 : alto < 640 || W >= 606 ? 1 : lim(novas, 1, 2);
      const cabe = (n) => escalaInteira(obra, W, sobra(n)) >= escalaLegivel(obra), espaco = sobra(linhas === 2 && !cabe(2) && cabe(1) ? 1 : linhas), inteira = escalaInteira(obra, W, espaco);
      const s = modo === "inteiro" || inteira >= escalaLegivel(obra) ? inteira : escalaLegivel(obra);
      return Math.max(160, Math.min(espaco, Math.round(obra.h * s)));
    }
    async function renovar(id) { if (await ler() === false) { await esperar(DENOVO); await ler(); } return achar(id)?.arquivo || ""; }
    function desenharFigura() {
      const pede = JSON.stringify([atual.id, atual.tipo, atual.fonte, atual.largura, atual.altura, atual.letra, atual.falha, Boolean(obraDe(atual)), tentativa]);
      if (pede !== figuraDe) {
        figuraDe = pede;
        cena = null;
        if (obraDe(atual)) cena = criarCena(atual, { renovar, aoTocar: ampliar, aoMudar: (qual) => { if (qual === cena) desenhar(); }, dica });
        fill(figura, cena ? cena.no : semFigura(atual));
      }
      if (cena?.falhou) {
        fill(figura, h("div", { class: "mp-falha" }, desenho("alerta"), h("h4", {}, { imagem: "A imagem", tela: "A tela", desenho: "O desenho" }[atual.tipo] + " não abriu"), atual.fonte ? h("p", {}, atual.fonte) : null, h("div", { class: "mp-botoes" }, acao("tentar", "Tentar de novo"))));
        cena = null;
      }
      corpo.classList.toggle("sem-figura", !cena);
      acoes.hidden = !cena;
      if (!cena) return;
      const { obra } = cena;
      if (cena.pronta && cena.imagem && copiaDe(atual) === undefined) guardarCopia(atual, reduzir(cena.imagem, atual));  // já está aqui: não pede de novo
      cena.no.style.height = lado() ? "" : (obra.w ? alturaPara(obra) : 300) + "px";
      const [W, H] = [cena.palco.clientWidth, cena.palco.clientHeight], seLe = !obra.w || escalaInteira(obra, W, H) >= escalaLegivel(obra) - 0.001, perto = !seLe && modo !== "inteiro";
      const k = Math.min(60 / obra.w, 34 / obra.h), fonte = copiaDe(atual), url = foraDoTasks(atual);
      patchChildren(acoes, h("div", {}, perto && cena.pronta ? h("span", { class: "mp-mapa", "aria-hidden": "true", title: "Onde você está", style: `width:${Math.round(obra.w * k)}px;height:${Math.round(obra.h * k)}px` }, fonte ? h("img", { src: fonte, alt: "", draggable: "false" }) : null, h("i")) : null,
        seLe ? null : h("button", { type: "button", class: "botao discreto", "data-chave": "modo", "data-a": "modo" }, desenho(perto ? "inteiro" : "perto"), perto ? "Ver inteiro" : "De perto"),
        h("button", { type: "button", class: "botao discreto mp-ampliar", "data-chave": "ampliar", "data-a": "ampliar", disabled: !cena.pronta }, desenho("ampliar"), h("span", { class: "rot" }, "Ampliar")),
        url ? abrirFora(url, "Abrir", " discreto") : null));
      cena.palco.setAttribute("aria-label", `${atual.titulo}. ${perto ? "Mostrando o começo; setas andam. " : ""}Enter amplia.`);
      cena.ajustar(perto);
      cena.minimapa(acoes.querySelector(".mp-mapa"));
    }
    // Com o ponteiro ou o foco na lista, ela não se mexe: o que mudou entra quando a pessoa sair.
    const segura = () => mostradas.length && (naLista || apertou || lista.querySelector(":focus-visible"));
    function desenharLista(solta) {
      if (!solta && segura()) return;
      mostradas = outras();
      raiz.classList.toggle("avisada", !velha.hidden);
      const novas = mostradas.filter(({ item }) => novo(item));
      patchChildren(lista, h("div", {}, grupo("Novos", novas), grupo("Já vistos", mostradas.filter((entrada) => !novas.includes(entrada)))));
      for (const falta of lista.querySelectorAll("[data-mini]")) { olheiro.unobserve(falta); olheiro.observe(falta); }  // de novo: avisa outra vez o que está à vista
      // Com a lista ao lado, a que chegou fica 4 segundos com outro fundo. O tempo conta de quando ela aparece: a lista pode estar parada.
      for (const [id, conta] of chegadas) {
        const cartao = lista.querySelector(`[data-chave="${CSS.escape(id)}"]`);
        if (!cartao) chegadas.delete(id);
        else if (!conta) chegadas.set(id, setTimeout(() => { chegadas.delete(id); cartao.classList.remove("chegada"); }, 4000));
      }
    }
    function desenharAviso() {
      if (lado()) aviso = null;  // cobriria a própria lista
      chegou.hidden = !aviso;
      if (!aviso) return;
      patchChildren(chegou, h("div", {}, folha(aviso, 36), h("div", {}, h("b", {}, `${aviso.agente} mostrou ${ha(aviso.hora)}`), h("small", {}, aviso.titulo)), acao("ver", "Ver"),
        h("button", { type: "button", class: "pn-bt", "data-chave": "dispensar", "data-a": "dispensar", "aria-label": "Dispensar o aviso" }, desenho("x"))));
      chegou.style.top = cena ? corpo.offsetTop + quem.offsetHeight + 2 + "px" : "";  // sem figura, fica embaixo: em cima cobriria o botão do PR
    }
    function ossos() {
      const osso = (largura, altura) => h("i", { class: "mp-osso", style: `width:${largura};height:${altura}px` }), neutra = (l) => h("span", { class: "dc-ag" }, forma("folha", { nome: "" }, l));
      patchChildren(quem, h("div", {}, neutra(42), h("h3", {}, osso("72%", 12)), h("p", { class: "mp-quando" }, osso("44%", 9))));
      fill(figura, h("div", { class: "mp-cena", style: "height:300px" }, h("div", { class: "mp-espera" }, h("i", { class: "mp-osso" }), h("span", { role: "status" }, "Abrindo o Mapa…"))));
      fill(acoes);
      fill(lista, h("div", { class: "mp-grupo" }, osso("52px", 10)), h("div", { class: "mp-lista" }, [1, 2, 3, 4].map(() => h("div", { class: "mp-linha" }, neutra(36), h("b", {}, osso("80%", 11)), h("small", {}, osso("45%", 8)), h("span", { class: "mp-mini" })))));
      [cena, figuraDe, faixa.hidden, acoes.hidden] = [null, "", true, false];
      corpo.classList.remove("sem-figura");
    }
    function desenhar(solta) {
      if (!visivel || !raiz.clientWidth) return;
      const [W, alto] = [raiz.clientWidth, raiz.clientHeight + 42];
      raiz.classList.toggle("largo", W >= 700);
      raiz.classList.toggle("lado", lado());
      raiz.classList.toggle("baixo", alto < 520);
      const parado = !entregas && erro;
      velha.hidden = !(erro && entregas);
      patchChildren(velha, h("div", {}, velha.hidden ? null : [h("span", {}, "Mapa desatualizado: a leitura falhou."), acao("reler", "Tentar de novo", " discreto")]));
      corpo.hidden = parado || Boolean(entregas && !atual);
      vazio.hidden = !corpo.hidden;
      if (!vazio.hidden) patchChildren(vazio, h("div", {}, desenho("mapa"), h("h3", {}, parado ? "O Mapa não foi lido" : "Nada por aqui ainda"), parado ? acao("reler", "Tentar de novo") : h("p", {}, "O que um agente quiser te mostrar aparece aqui sozinho.")));
      if (!entregas && !erro) { if (!figura.querySelector(".mp-osso")) ossos(); return; }
      if (corpo.hidden) { aviso = null; return desenharAviso(); }
      marcarVisto();
      raiz.style.setProperty("--quantos", outras().length + 1);
      patchChildren(quem, h("div", {}, cabeca()));
      quem.append(dica);
      // Quando chega outra, o texto some e o lugar dele fica: o desenho não sobe sob os olhos da pessoa.
      if (nadaNovo) faixa.dataset.de = atual.id;
      faixa.hidden = faixa.dataset.de !== atual.id;
      faixa.textContent = nadaNovo ? "Nada novo. Este é o último que você viu." : "\u00a0";
      faixa.classList.toggle("vaga", !nadaNovo);
      desenharLista(solta);
      desenharFigura();
      desenharAviso();
      if (troca.aberta() && !troca.dono().isConnected) troca.fechar();
    }

    // Ampliar: cresce a partir da obra e volta para ela.
    function ampliar() {
      if (grande || !cena?.pronta) return;
      const item = atual, dicaGrande = h("p", { class: "mp-dica", "aria-hidden": "true" }), url = foraDoTasks(item), origem = cena.no;
      let perto = null;
      const arrumar = () => { const [W, H] = [grandeCena.palco.clientWidth, grandeCena.palco.clientHeight]; if (grandeCena.obra.w && W) grandeCena.ajustar(perto ?? escalaInteira(grandeCena.obra, W, H) < escalaLegivel(grandeCena.obra)); };
      const grandeCena = criarCena(item, { renovar, dica: dicaGrande, aoMudar: arrumar, aoTocar: () => { perto = !grandeCena.corta; arrumar(); } });
      grandeCena.palco.setAttribute("aria-label", item.titulo + ". Enter alterna entre inteiro e de perto.");
      grande = h("dialog", { class: "dc mp-grande", "aria-label": item.titulo }, h("header", { class: "mp-topo" }, folha(item, 40), h("div", {}, h("h2", {}, item.titulo), h("p", { class: "mp-quando" }, `${item.agente} mostrou ${ha(item.hora)}`), dicaGrande),
        h("div", { class: "mp-fim" }, url ? abrirFora(url, "Abrir a prévia") : null, h("button", { type: "button", class: "botao", autofocus: true, onclick: () => voltar() }, "Voltar", h("span", { class: "mp-esc" }, "Esc")))), grandeCena.no);
      doc().body.append(grande);
      grande.showModal();
      arrumar();
      const olho = new (win().ResizeObserver)(arrumar);
      olho.observe(grandeCena.no);
      const quadro = () => { const de = origem.isConnected && origem.getBoundingClientRect(), a = grande.getBoundingClientRect(); return !win().matchMedia("(prefers-reduced-motion: reduce)").matches && de?.width && { transformOrigin: "0 0", transform: `translate(${de.left - a.left}px, ${de.top - a.top}px) scale(${de.width / a.width}, ${de.height / a.height})`, opacity: 0.3 }; };
      const cheio = { transformOrigin: "0 0", transform: "none", opacity: 1 };
      if (quadro()) grande.animate([quadro(), cheio], { duration: 220, easing: "cubic-bezier(.2,.8,.2,1)" });
      let voltando = false;
      async function voltar() {
        if (voltando) return;
        voltando = true;
        const de = quadro();
        if (de) await grande.animate([cheio, de], { duration: 180, easing: "cubic-bezier(.4,0,.6,1)" }).finished.catch(() => {});
        olho.disconnect();
        grande.close();
        grande.remove();
        grande = null;
        (cena?.palco || foco.querySelector(".botao"))?.focus({ preventScroll: true });
      }
      grande.addEventListener("cancel", (e) => { e.preventDefault(); voltar(); });
      grande.addEventListener("close", () => { if (!voltando) voltar(); });
    }

    // Ações
    const focarObra = () => [raiz.querySelector("button.dc-trocar"), cena?.palco, foco.querySelector(".mp-figura .botao")].find((alvo) => alvo?.checkVisibility())?.focus({ preventScroll: true });
    function escolher(id) {
      const item = achar(id);
      if (!item) { desenhar(true); return dizer("Essa entrega saiu do Mapa.", true); }
      [atual, modo, nadaNovo] = [item, "", false];
      if (aviso?.id === id) aviso = null;
      desenhar(true);
      focarObra();
      dizer(`${item.titulo}, de ${item.agente}`);
    }
    function abrirTroca(botao, opcoes) {
      const itens = [atual, ...outras().map(({ item }) => item)].sort((a, b) => novo(b) - novo(a));
      troca.trocar(botao, itens.map((item) => ({ chave: item.id, atual: item.id === atual.id, nome: item.agente, marca: novo(item) ? "novo" : "", detalhe: item.titulo, icone: h("span", { class: "mp-marca" }, folha(item, 36), novo(item) ? ponto() : null) })), escolher, opcoes);
    }
    async function copiar(texto) {
      try { await win().navigator.clipboard.writeText(texto); } catch (falha) { return dizer("Não copiou. Selecione o texto na tela.", true); }
      dizer("Copiado.", true);
    }
    const ACOES = {
      escolher,
      trocar(k, botao) {
        if (!troca.aberta()) return abrirTroca(botao, { foco: true, prender: true });
        if (troca.presa()) return troca.fechar(true);
        troca.prender();
        troca.focar();
      },
      modo() { modo = modo === "inteiro" ? "" : "inteiro"; desenhar(); },
      ampliar,
      ver: () => aviso && escolher(aviso.id),
      dispensar() { aviso = null; desenharAviso(); focarObra(); },
      copiar: () => copiar(atual.fonte),
      async tentar(k, botao) {
        const { id, falha } = atual;
        [botao.disabled, botao.textContent] = [true, "Tentando…"];
        const leu = await ler();
        if (atual?.id !== id) return;
        tentativa++;
        desenhar();
        focarObra();
        if (erro || leu === false) dizer("Não deu para conferir: a leitura do Mapa falhou.", true);
        else if (falha && atual.falha === falha) dizer("Continua fora do ar.", true);
      },
      async tirar(k, botao) {
        const { id } = atual;
        botao.disabled = true;
        try { await chatRequest("/api/mostras", { acao: "tirar", id }); } catch (falha) { botao.disabled = false; return dizer("Não saiu do Mapa: " + falha.message, true); }
        tirados.add(id);
        receber(entregas);
        desenhar(true);
        focarObra();
        ler();
      },
      reler: ler,
    };
    raiz.addEventListener("click", (e) => { const botao = e.target.closest("[data-a]"); if (botao && raiz.contains(botao)) ACOES[botao.dataset.a](botao.dataset.k, botao); });
    raiz.addEventListener("pointerover", (e) => {
      const botao = e.pointerType !== "touch" && e.target.closest("[data-trocar]");
      if (botao) troca.espiar(() => { if (botao.isConnected) abrirTroca(botao); });
    });
    const soltar = () => { if (visivel && entregas && atual) desenharLista(); };
    lista.addEventListener("pointerenter", (e) => { naLista = e.pointerType !== "touch"; });
    lista.addEventListener("pointerleave", () => { naLista = false; soltar(); });
    lista.addEventListener("pointerdown", () => { apertou = true; });
    lista.addEventListener("focusout", () => setTimeout(soltar));
    // Só aqui se escuta o documento e a janela, e se mede o painel: trocar de janela é chamar de novo.
    let medido = "";
    function escutar() {
      for (const fim of ["pointerup", "pointercancel"]) win().addEventListener(fim, () => { if (apertou) setTimeout(() => { apertou = false; soltar(); }); }, true);
      doc().addEventListener("visibilitychange", () => { clearTimeout(relogio); if (visivel && !doc().hidden) ler(); });
      olheiro = new (win().IntersectionObserver)((vistos) => { for (const { isIntersecting, target } of vistos) if (isIntersecting && target.dataset.mini) pedirCopia(target.dataset.mini); });
      new (win().ResizeObserver)(() => { const agora = raiz.clientWidth + "x" + raiz.clientHeight; if (visivel && agora !== medido) { medido = agora; troca.fechar(); desenhar(); } }).observe(raiz);
    }
    escutar();

    return {
      acoes: [],
      aoMostrar(sim) {
        visivel = sim;
        naLista = apertou = false;
        clearTimeout(relogio);
        pedido++;
        if (!sim) {  // a página do agente continuaria rodando
          grande?.close();
          fill(figura);
          [cena, figuraDe] = [null, ""];
          return troca.fechar();
        }
        [entregas, atual, aviso, erro, mostradas] = [null, null, null, false, []];
        fill(figura);
        delete faixa.dataset.de;
        desenhar();
        ler();
      },
      aoEsc() {
        if (troca.fechar(true)) return true;
        if (aviso) { ACOES.dispensar(); return true; }
        if (!modo) return false;
        modo = "";
        desenhar();
        return true;
      },
      aoFocar(id) { if (entregas) escolher(id); else pedida = id; },  // aberto agora: a escolha espera a leitura
      padrao() { modo = ""; desenhar(); },
    };
  }

  window.Paineis.painelMapa = painelMapa;
  const chave = new URLSearchParams(location.search).get("mapa");
  if (chave !== null) setPref("mapa", chave === "sim" ? "sim" : "nao");
  if (LIBERADO || pref("mapa", "nao") === "sim") window.Paineis.conteudos.push({ id: "mapa", nome: "Mapa", montar: painelMapa, desenho: ICONES.mapa });
})();
