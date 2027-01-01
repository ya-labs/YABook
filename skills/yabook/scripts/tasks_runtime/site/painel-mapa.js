// Painel Mapa do Tasks (@1059): o que cada agente quis mostrar. Carrega depois do paineis.js e usa a moldura e as peças dele.
// O que o agente fez não é confiável e nunca entra na página: desenho e imagem só por <img>; página, só em <iframe> isolado,
// sem a origem do Tasks; texto, só pelo markdown(), que monta nós e não aceita HTML nem imagem. Por isso o arquivo de uma tela também não abre em outra aba: ali ele teria a origem do Tasks.
"use strict";

(() => {
  if (!window.Paineis) return;
  const { criarTroca, forma, svg, tempo } = window.Paineis;
  const RELER = 15000, DENOVO = 2000, PRAZO = 10000, LEGIVEL = 12, PESO = 4 * 1024 * 1024, PONTOS = 40e6, CRESCE = 1.25, PASSO = 80, FOLGA = 5000, TIPOS = { desenho: "Desenho", imagem: "Imagem", tela: "Tela", texto: "Texto", link: "Link" };
  const VEZ = 2000, PARADO = 3 * 60000, PEDACO = 16 * 1024, ORIGINAL = "original", FILTROS = { tudo: "Tudo", textos: "Textos", visuais: "Visuais" };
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
    texto: '<path d="M3.5 1.75h6l3 3v9.5h-9zM9.5 1.75v3h3M5.75 8h4.5M5.75 10.75h4.5"/>',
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
    && ["alvo", "titulo", "chat", "conversa", "arquivo", "miniatura", "falha"].every((nome) => textoOuNada(cru[nome])) && (!cru.agente || typeof cru.agente === "object" && ["nome", "cor", "papel"].every((nome) => textoOuNada(cru.agente[nome])));
  const arquivoDe = (fonte) => { try { return decodeURIComponent(fonte.split(/[?#]/)[0].split(/[\\/]/).filter(Boolean).at(-1) || ""); } catch (falha) { return ""; } };
  const GENERICO = /^(imagem|desenho|tela|print|captura|sem titulo)?[\s_-]*\d*$/;
  const medida = (valor) => (Number.isFinite(valor) && valor > 0 ? Math.min(valor, 20000) : null);
  // Sem frente, quem mostrou é o próprio chat.
  function lerEntrega(cru) {
    const { tipo, fonte } = cru, id = String(cru.id), arquivo = arquivoDe(fonte), titulo = (cru.titulo || "").trim(), chave = chaveDe(titulo), nome = cru.agente?.nome || "";
    const fraco = GENERICO.test(chave) || chave === chaveDe(arquivo) || chave === chaveDe(arquivo.replace(/\.[^.]+$/, ""));
    return { id, alvo: cru.alvo || "", rosto: nome ? { nome, cor: cru.agente.cor, papel: cru.agente.papel || "coordenador" } : { nome: "" }, dono: nome ? "frente " + chaveDe(nome) : "chat " + (cru.conversa || id), agente: nome ? teamBoss(shortFront(nome)) : cru.chat || "Chat sem nome",
      hora: cru.hora, quando: Date.parse(cru.hora), tipo, fonte, titulo: !fraco ? titulo : tipo === "texto" && arquivo ? arquivo : TIPOS[tipo] + " sem título", nomeDoArquivo: fraco && tipo !== "texto" ? arquivo : "",
      largura: medida(cru.largura), altura: medida(cru.altura), letra: medida(cru.menorLetra) || 16, arquivo: daqui(cru.arquivo), miniatura: /^data:image\//i.test(cru.miniatura) ? cru.miniatura : daqui(cru.miniatura), falha: cru.falha || "", visto: cru.visto === true, quieto: cru.quieto === true };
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
  // A imagem inteira, no dobro do tamanho em que a miniatura aparece. O navegador não deixa copiar o SVG com HTML dentro, como o
  // do Mermaid: nele, a miniatura é o próprio arquivo.
  function reduzir(imagem, item, vezes = 1) {
    const w = imagem.naturalWidth || item.largura || 800, h = imagem.naturalHeight || item.altura || 600, escala = Math.min(1, Math.max(116 * vezes / w, 80 * vezes / h), 1200 / Math.max(w, h));
    const tela = document.createElement("canvas");
    [tela.width, tela.height] = [w, h].map((lado) => Math.max(1, Math.round(lado * escala)));
    try {
      const pincel = tela.getContext("2d");
      pincel.imageSmoothingQuality = "high";
      pincel.drawImage(imagem, 0, 0, tela.width, tela.height);
      return tela.toDataURL("image/webp", 0.8);
    } catch (falha) { return falha.name === "SecurityError" ? ORIGINAL : ""; }
  }
  // A miniatura da entrega. "" quando pesa demais ou não abre: fica o ícone. `null` quando vale tentar depois.
  async function baixarCopia(item, cortes, vezes = 1) {
    if (item.largura * item.altura > PONTOS) return "";
    const corte = new AbortController(), prazo = setTimeout(() => corte.abort(), PRAZO);
    cortes.add(corte);
    let endereco = "";
    try {
      const resposta = await fetch(item.arquivo, { signal: corte.signal });
      if (!resposta.ok) return [403, 503].includes(resposta.status) ? null : "";
      if (Number(resposta.headers.get("Content-Length")) > PESO) return "";
      endereco = URL.createObjectURL(await resposta.blob());
    } catch (falha) { return null; } finally { clearTimeout(prazo); cortes.delete(corte); if (!endereco) corte.abort(); }
    const imagem = new Image();
    imagem.src = endereco;
    try { await imagem.decode(); return reduzir(imagem, item, vezes); } catch (falha) { return ""; } finally { URL.revokeObjectURL(endereco); }
  }

  // PR, prévia e outros links: o número faz o papel da figura.
  function lerLigacao(item) {
    const url = enderecoDe(item.fonte), github = url?.hostname === "github.com" && url.pathname.match(/\/(pull|issues)\/(\d+)/);
    if (github) return { url, onde: "GitHub · " + (github[1] === "pull" ? "pull request" : "issue"), numero: "#" + github[2], botao: "Abrir no GitHub" };
    if (url && ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)) return { url, onde: "Prévia neste PC", numero: url.port ? ":" + url.port : "Prévia", botao: "Abrir a prévia" };
    if (url) return { url, onde: url.hostname, numero: item.tipo === "tela" ? "Prévia" : "Link", botao: "Abrir" };
    return { url: null, onde: "Documento", numero: /plano/i.test(item.titulo + item.fonte) ? "Plano" : "Arquivo", botao: "" };
  }

  // Endereço vencido (403): pede a lista de novo, uma vez. Registro preso (503): espera e repete, até três vezes.
  function outroEndereco(item, renovar) {
    let renovou = false, presos = 0;
    return async (endereco, resposta) => {
      if (resposta === 503 && presos++ < 3) { await esperar(DENOVO); return endereco; }
      if (resposta !== 403 || renovou) return "";
      renovou = true;
      return renovar(item.id);
    };
  }

  // Texto ---------------------------------------------------------------------------------------------------------------
  // Em pedaços, para o arquivo grande não travar: corta em linha vazia fora de bloco de código; sem nenhuma, no fim de uma linha.
  function* pedacos(texto) {
    let parte = [], tamanho = 0, cerca = "", tabela = [];
    const linhas = texto.split(/\r\n?|\n/).flatMap((linha) => (linha.length > PEDACO ? linha.match(new RegExp(`.{1,${PEDACO}}`, "gsu")) : [linha]));
    for (const [n, linha] of linhas.entries()) {
      const marca = linha.match(/^\s*(`{3,}|~{3,})(.*)$/);
      if (cerca) { if (marca && marca[1].startsWith(cerca) && !marca[2].trim()) cerca = ""; } else if (marca) cerca = marca[1];
      if (!linha.includes("|")) tabela = [];
      else if (!tabela.length) tabela = [linha, linhas[n + 1] || ""];
      parte.push(linha);
      tamanho += linha.length + 1;
      if (cerca || tamanho < PEDACO || linha.trim() && tamanho < 2 * PEDACO) continue;
      yield parte.join("\n");
      // A linha vazia na frente: um "---" no começo de outro pedaço não é o cabeçalho do arquivo. A tabela cortada repete o título.
      parte = ["", ...(tabela.length && /^[\s|:-]+$/.test(tabela[1]) && linha !== tabela[0] ? tabela : [])];
      tamanho = 0;
    }
    if (parte.some((linha) => linha.trim())) yield parte.join("\n");
  }
  // Os nós do pedaço. Link só para fora do Tasks; a imagem do texto vira o link dela, e nada é baixado.
  function nosDoTexto(pedaco) {
    const caixa = h("div", {}, markdown(pedaco));
    for (const link of caixa.querySelectorAll("a")) {
      const antes = link.previousSibling;
      if (antes?.nodeType === 3 && antes.data.endsWith("!")) antes.data = antes.data.slice(0, -1);
      if (!enderecoDe(link.href)) link.replaceWith(...link.childNodes);
    }
    return [...caixa.childNodes];
  }
  // Tem a mesma forma da cena do desenho, e rola em vez de andar. `inicio`: onde a leitura estava quando o arquivo chegou de novo.
  function criarTexto(item, { aoTocar, aoMudar, renovar, inicio = 0 }) {
    const formatado = !/\.txt$/i.test(item.fonte), pagina = h("div", { class: "mp-pagina" + (formatado ? "" : " puro") });
    const palco = h("div", { class: "mp-texto", tabindex: "0", role: "region", "aria-label": item.titulo, "data-foco": "palco" }, pagina);
    const aviso = h("span", { role: "status" }, "Carregando o texto…"), espera = h("div", { class: "mp-espera" }, h("i", { class: "mp-osso" }), aviso);
    const no = h("div", { class: "mp-cena" }, palco, espera), corte = new AbortController();
    const cena = { no, palco, texto: true, alvo: item.alvo, obra: { w: 0, h: 0 }, pronta: false, falhou: false, sumiu: false, topo: inicio, ajustar: encher, minimapa() {}, parar: () => corte.abort() };
    let partes = null, cortado = false, quadro = 0, motivo = "";
    function encher() {
      if (!cena.pronta || !palco.clientWidth) return;
      while (partes && palco.scrollHeight < Math.max(inicio, palco.scrollTop) + 2 * (palco.clientHeight || 600)) {
        const { value, done } = partes.next();
        if (!done) { pagina.append(...(formatado ? nosDoTexto(value) : [value + "\n"])); continue; }
        partes = null;
        if (!pagina.textContent.trim()) pagina.append(h("p", { class: "mp-fim-texto" }, "O arquivo está vazio."));
        if (cortado) pagina.append(h("p", { class: "mp-fim-texto" }, "O arquivo é grande: aqui vai só o começo dele."));
      }
      if (inicio) { palco.scrollTop = inicio; inicio = 0; }
      cena.obra.h = pagina.offsetHeight;
      cena.topo = palco.scrollTop;
    }
    palco.addEventListener("scroll", () => { quadro ||= requestAnimationFrame(() => { quadro = 0; encher(); }); });
    palco.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target === palco && !e.repeat && cena.pronta) { e.preventDefault(); aoTocar?.(); } });
    async function baixar() {
      const outro = outroEndereco(item, renovar);
      for (let endereco = obraDe(item); endereco;) {
        const resposta = await fetch(endereco, { signal: corte.signal });
        if (resposta.ok) {
          cortado = resposta.headers.get("X-YABook-Cortado") === "1";
          return pedacos(await resposta.text());
        }
        motivo = (await resposta.json().catch(() => null))?.error || "O Tasks respondeu com o erro " + resposta.status + ".";
        cena.sumiu = resposta.status === 404 && motivo !== "O arquivo não pôde ser lido";
        endereco = await outro(endereco, resposta.status);
      }
      return null;
    }
    (async () => {
      const prazo = setTimeout(() => corte.abort(), PRAZO);
      // O prazo vale também para a espera entre as tentativas e para a lista pedida de novo.
      const tarde = new Promise((_, desistir) => corte.signal.addEventListener("abort", () => desistir(corte.signal.reason)));
      try {
        partes = await Promise.race([baixar(), tarde]);
        cena.pronta = Boolean(partes);
        if (cena.pronta) { espera.hidden = true; encher(); }
      } catch (falha) {
        cena.pronta = false;
        motivo = corte.signal.aborted ? "Demorou mais de 10 segundos para chegar." : falha instanceof TypeError ? "O Tasks não respondeu." : "O conteúdo não pôde ser montado.";
      } finally { clearTimeout(prazo); }
      cena.falhou = !cena.pronta;
      cena.motivo = motivo;
      if (cena.falhou) { espera.hidden = false; aviso.textContent = "O texto não abriu. " + motivo; }
      aoMudar(cena);
    })();
    return cena;
  }

  // A última lista lida, pelo painel ou pela faixa mini: quem lê publica aqui, e o outro não pede de novo.
  let ultima = null;
  const publicar = (cruas) => { ultima = { em: Date.now(), itens: cruas.filter(serve).map(lerEntrega) }; return ultima.itens; };

  // Página --------------------------------------------------------------------------------------------------------------
  // O quadro não diz que falhou, então o endereço é conferido antes.
  async function situacao(endereco) {
    const corte = new AbortController();
    try { return (await fetch(endereco, { signal: corte.signal })).status; } catch (falha) { return 0; } finally { corte.abort(); }
  }
  async function enderecoDaTela(item, renovar) {
    let endereco = obraDe(item);
    const outro = outroEndereco(item, renovar);
    if (item.arquivo) for (let resposta; endereco && (resposta = await situacao(endereco)) !== 200;) endereco = await outro(endereco, resposta);
    return endereco;
  }
  // Só no Ampliar: a página no tamanho real, que recebe clique, rolagem e teclado. O isolamento é o mesmo da prévia, e nada
  // do que ela manda é ouvido. `sair`: o botão de fora, para onde o foco volta se a página o tomar sozinha. `atual`: a versão de agora do item.
  function criarPagina(item, { renovar, atual, sair, aoVoltar }) {
    const aviso = h("span", { role: "status" }), osso = h("i", { class: "mp-osso" }), espera = h("div", { class: "mp-espera" }, osso, aviso), no = h("div", { class: "mp-cena" }, espera);
    const doc = sair.ownerDocument, win = doc.defaultView, toque = win.matchMedia("(any-pointer: coarse)").matches;  // o dedo não avisa que está em cima
    let quadro = null, chegou = 0, fugas = 0, acabou = false, sobre = false, dentro = false, tab = 0, saiu = 0, puxoes = 0, puxou = 0;
    const dizer = (texto, falhou) => { [espera.hidden, osso.hidden, aviso.textContent] = [false, falhou, texto]; };
    const fechar = (motivo) => { quadro.remove(); quadro = null; dizer(motivo, true); };
    // Um link ou um script levou a página para outro lugar: ela volta ao começo. A que faz isso logo que abre, sem parar, é fechada.
    function voltarPagina() {
      const tomou = doc.activeElement === quadro;
      fugas = Date.now() - chegou < 1000 ? fugas + 1 : 0;
      if (fugas > 2) fechar("Esta página tenta sair sozinha e não fica aberta aqui."); else { montar(); aoVoltar(); }
      if (tomou) sair.focus();
    }
    // O mesmo arquivo mostrado de novo troca de id: a volta abre a versão nova, mesmo que a lista ainda não a tenha lido.
    async function endereco() {
      const agora = atual(), achado = await enderecoDaTela(agora, renovar);
      if (achado || acabou) return achado;
      await renovar(agora.id);
      const nova = atual();
      return nova.id === agora.id ? "" : enderecoDaTela(nova, renovar);
    }
    async function montar() {
      quadro?.remove();
      [quadro, sobre] = [null, false];
      dizer("Carregando a tela…", false);
      const src = await endereco();
      if (acabou) return;
      if (!src) return dizer("A tela não abriu.", true);
      // Um quadro nosso, vazio, em volta dela, com a política do que pode abrir: a de arquivo, só o endereço de arquivo do Mapa; a prévia,
      // só servidor deste PC. O navegador barra o resto antes do pedido e do primeiro `load`, e avisa aqui. Quem se reescreve sem sair, fica.
      // O próprio Tasks, aberto na prévia, sai para um endereço barrado (index.html).
      const url = new URL(src, doc.baseURI), pode = item.arquivo ? url.origin + url.pathname : "http://127.0.0.1:* http://localhost:*";
      const moldura = h("iframe", { class: "mp-viva", title: item.titulo, srcdoc: `<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; frame-src ${pode}">` });
      const pagina = h("iframe", { sandbox: "allow-scripts", referrerpolicy: "no-referrer", title: item.titulo, src });
      pagina.style.cssText = "position:fixed;inset:0;width:100%;height:100%;border:0;background:Canvas;color-scheme:light";
      pagina.addEventListener("load", () => { if (quadro === moldura) [chegou, espera.hidden] = [Date.now(), true]; }, { once: true });
      moldura.addEventListener("load", () => {
        const dela = moldura.contentDocument;
        dela.addEventListener("securitypolicyviolation", (e) => { if (e.effectiveDirective === "frame-src" && quadro === moldura) voltarPagina(); });
        dela.body.append(pagina);
      }, { once: true });
      moldura.addEventListener("pointerenter", () => { sobre = true; });
      moldura.addEventListener("pointerleave", () => { sobre = false; });
      chegou = Infinity;  // sair antes de abrir conta sempre como saída sozinha, por mais que demore
      quadro = moldura;
      no.append(moldura);
    }
    // A janela perde o foco quando ele entra no quadro. Sem o Tab nem o ponteiro em cima, ou logo depois de a pessoa sair, foi a página
    // que o puxou: ele volta para o botão. A que insiste é fechada, porque o navegador não tem como impedi-la.
    const tomar = () => { if (acabou) return; sair.blur(); win.focus(); sair.focus(); };
    const aoTab = (e) => { if (e.key === "Tab") tab = Date.now(); };
    const aoFocar = (e) => { if (e.target === quadro) return; tab = 0; if (dentro) [dentro, saiu] = [false, Date.now()]; };
    const aoSair = () => {
      if (!quadro || doc.activeElement !== quadro) return;
      const agora = Date.now();
      dentro = agora - tab < 500 || (sobre || toque) && agora - saiu > 400;
      if (dentro) return;
      [puxoes, puxou] = [agora - puxou < 1000 ? puxoes + 1 : 1, agora];
      if (puxoes > 3) fechar("Esta página não larga o teclado e não fica aberta aqui.");
      setTimeout(tomar, 50);  // dentro do próprio aviso, o navegador deixaria o teclado na página
    };
    doc.addEventListener("focusin", aoFocar);
    doc.addEventListener("keydown", aoTab, true);
    win.addEventListener("blur", aoSair);
    montar();
    return { no, palco: no, obra: { w: 0, h: 0 }, parar() { acabou = true; doc.removeEventListener("focusin", aoFocar); doc.removeEventListener("keydown", aoTab, true); win.removeEventListener("blur", aoSair); } };
  }

  // Obra ----------------------------------------------------------------------------------------------------------------
  // Regra dos 12 px: inteira se a menor letra fica com 12 px ou mais; senão, de perto, com ela a 12 px, a partir do começo.
  const escalaLegivel = (obra) => LEGIVEL / obra.letra;
  const escalaInteira = (obra, largura, altura) => Math.min(CRESCE, largura / obra.w, altura / obra.h);

  // Desenha a entrega num espaço que anda: abas nas bordas, arraste, roda e setas. Serve ao painel e ao Ampliar, onde a página usa criarPagina.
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
    const outro = outroEndereco(item, renovar);
    conteudo.addEventListener("error", async () => { const antes = conteudo.src, novo = item.arquivo && await outro(antes, await situacao(antes)); if (novo) conteudo.src = novo; else falhar(); });
    (async () => {
      const endereco = item.tipo === "tela" ? await enderecoDaTela(item, renovar) : obraDe(item);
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

    let entregas = null, erro = false, motivoErro = "", recusada = false, atual = null, modo = "", nadaNovo = false, aviso = null, mostradas = [], cena = null, figuraDe = "", tentativa = 0, grande = null, pedida = null, parada = null, alturaFixa = {};
    let parcial = false, desde = 0;  // `parcial`: o servidor ainda confere parte da lista. `desde`: quando começou a última leitura inteira.
    let visivel = false, relogio = 0, pedido = 0, naLista = false, apertou = false, filtro = "tudo", tocou = false, mexeu = 0;
    const chegadas = new Map(), conhecidas = new Set(), vistas = new Set(), enviando = new Set(), tirados = new Set();

    const visto = (item) => item.visto || vistas.has(item.id);
    // O documento do Docs que só veio por link é quieto: fica na lista, sem ponto, sem aviso e sem abrir sozinho.
    const novo = (item) => !visto(item) && !item.quieto;
    // PR, prévia e outro arquivo não são texto nem figura: aparecem só em "Tudo".
    const passa = (item) => filtro === "tudo" || item.tipo !== "link" && (item.tipo === "texto") === (filtro === "textos");
    // Nada sendo lido: em destaque está a última já vista, e a pessoa não mexeu nela; ou ninguém mexe na página há 3 minutos.
    const lendo = () => Boolean(grande) || troca.aberta() || (tocou || !nadaNovo) && Date.now() - mexeu < PARADO;
    const achar = (id) => entregas?.find((item) => item.id === id);
    // Um cartão por agente, com a entrega mais nova que falta ver ou, sem nenhuma, a mais nova. A aberta não se repete na lista.
    // Com um filtro, a lista mostra todas as daquele tipo: uma não esconde a outra.
    function outras(todas = false) {
      const donos = new Map(), itens = (entregas || []).filter(passa);
      if (todas) return itens.filter((item) => item.id !== atual?.id).map((item) => ({ item, total: 1 }));
      for (const item of [...itens].sort((a, b) => a.quieto - b.quieto)) donos.set(item.dono, [...(donos.get(item.dono) || []), item]);
      return [...donos.values()].map((itens) => {
        const resto = itens.filter((item) => item.id !== atual?.id), item = resto.find(novo) || itens[0];
        return { item, total: resto.length };
      }).filter(({ item }) => item.id !== atual?.id);
    }
    const folha = (item, lado) => h("span", { class: "dc-ag" }, forma("folha", item.rosto, lado));

    // Leitura: só com o painel à vista. O destaque é escolhido ao abrir e não troca sozinho depois.
    // `false` quando a leitura falhou. A primeira recusa do servidor (registro preso) não vira aviso: repete logo.
    async function ler() {
      const vez = ++pedido, comecou = Date.now();
      clearTimeout(relogio);
      let lidas = null, recusou = false, falta = false;
      // O número no endereço separa os pedidos: o navegador faria o segundo esperar o primeiro, preso, terminar.
      const prazo = new Promise((fim, desistir) => setTimeout(desistir, PRAZO));
      try { ({ entregas: lidas, parcial: falta } = await Promise.race([chatRequest("/api/mostras?vez=" + vez), prazo])); } catch (falha) { recusou = Boolean(falha); motivoErro = falha && !(falha instanceof TypeError) ? falha.message : ""; }
      if (vez !== pedido || !visivel) return;
      const comFoco = raiz.contains(doc().activeElement), leu = Array.isArray(lidas), calada = recusou && !recusada;
      recusada = recusou;
      if (!calada) erro = !leu;
      if (leu) {
        const antes = parcial;
        parcial = falta === true;
        desde ||= comecou;
        receber(publicar(lidas), antes || parcial);
        if (!parcial) desde = comecou;
      }
      desenhar();
      if (comFoco && doc().activeElement === doc().body) focarObra();  // a obra trocou e levou o foco
      if (!doc().hidden) relogio = setTimeout(ler, calada ? DENOVO : RELER);  // escondida, a volta lê
      return leu;
    }
    // Enquanto o servidor confere, o que falta na lista não saiu do Mapa: a aberta e a do aviso ficam, e nada é avisado nem aberto.
    // `conferindo`: também na leitura que completa a lista, o que é de antes da última leitura inteira não é novidade.
    function receber(lidas, conferindo = false) {
      const primeira = !entregas, recente = (item) => item.quando > desde - FOLGA;
      const guardadas = parcial ? [atual, aviso].filter((item, i, todas) => item && todas.indexOf(item) === i && !lidas.some(({ id, alvo }) => id === item.id || alvo && alvo === item.alvo)) : [];
      entregas = [...lidas, ...guardadas].filter((item) => !tirados.has(item.id)).sort((a, b) => b.quando - a.quando);
      // O mesmo arquivo mandado de novo tem outro id: a versão nova entra no lugar da que está aberta.
      const agora = atual && (achar(atual.id) || entregas.find((item) => item.alvo && item.alvo === atual.alvo));
      if (!agora || achar(pedida)) {
        if (atual && !agora) dizer("O que você via saiu do Mapa.", true);
        destacar();
      } else {
        if (agora.id !== atual.id && !agora.quieto) { nadaNovo = false; dizer(`${agora.titulo} foi atualizado.`); }
        atual = agora;
      }
      if (pedida && !primeira && !parcial) { pedida = null; dizer("Essa entrega saiu do Mapa.", true); }
      if (!primeira && !parcial) {
        const chegaram = entregas.filter((item) => !conhecidas.has(item.id) && novo(item) && item !== atual && (!conferindo || recente(item))), abre = !lendo() && chegaram.find(passa), chegada = abre || chegaram[0];
        if (abre) [atual, modo, tocou, aviso] = [abre, "", false, null];
        else if (chegada && !(lado() && passa(chegada))) aviso = chegada;
        if (chegada) {
          if (lado()) chegaram.forEach(({ id }) => { if (id !== atual.id) chegadas.set(id, 0); });
          nadaNovo = false;
          dizer(`${chegada.agente} mostrou: ${chegada.titulo}`);
        }
      }
      if (aviso && !achar(aviso.id)) aviso = null;
      const chaves = new Set(entregas.map(chaveDaCopia));
      for (const chave of parcial ? [] : copias.keys()) if (!chaves.has(chave)) copias.delete(chave);
      for (const item of entregas) {
        if (primeira || !parcial || !recente(item)) conhecidas.add(item.id);  // a recente é avisada quando a lista ficar inteira
        if (!item.visto && vistas.has(item.id)) gravarVisto(item.id);  // o aviso anterior não chegou ao servidor
      }
    }
    // A nova mais recente; sem nenhuma, a última que a pessoa viu.
    function destacar() {
      const quer = achar(pedida), itens = entregas.filter(passa), nova = itens.find(novo);
      atual = quer || nova || itens.find(({ id }) => id === pref("mapa.ultima", "")) || itens.find((item) => !item.quieto) || itens[0] || entregas[0] || null;
      nadaNovo = Boolean(atual) && !novo(atual) && !quer;
      if (atual && !passa(atual)) filtro = "tudo";
      [pedida, modo, tocou] = [null, "", Boolean(quer)];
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
      if (visto(atual)) return;
      vistas.add(atual.id);
      atual.visto = true;
      gravarVisto(atual.id);
    }

    // Peças
    const falhaCurta = (item) => (item.falha === "fora-do-ar" ? h("em", {}, "fora do ar") : item.falha === "sumiu" ? h("em", {}, "arquivo sumiu") : item.nomeDoArquivo);
    // Miniaturas: uma cópia por entrega, guardada enquanto a página vive. O endereço do arquivo muda com o tempo; a entrega, não.
    const copias = new Map(), pedindo = new Set(), cortes = new Set();
    let fila = Promise.resolve(), olheiro = null;
    const figurinha = (copia) => h("img", { src: copia, alt: "", draggable: "false" });
    const copiaDe = (item) => { const copia = copias.get(chaveDaCopia(item)); return item.miniatura || (copia === ORIGINAL ? item.arquivo : copia); };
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
        if (copia) no.firstChild.replaceWith(figurinha(copiaDe(item)));
      }
    }
    // Uma de cada vez, e só de cartão à vista. A que não responde em 2 segundos continua sozinha e deixa a próxima passar.
    function pedirCopia(chave) {
      if (copias.has(chave) || pedindo.has(chave)) return;
      pedindo.add(chave);
      const pedir = async () => {
        const item = visivel && !copias.has(chave) && entregas?.find((outra) => chaveDaCopia(outra) === chave), copia = item && item.arquivo ? await baixarCopia(item, cortes) : null;
        if (copia !== null && !copias.has(chave)) guardarCopia(item, copia);
      };
      fila = fila.then(() => Promise.race([pedir().catch(() => {}).then(() => pedindo.delete(chave)), esperar(VEZ)]));
    }
    function linha({ item, total }) {
      const pedacos = [item.agente, ha(item.hora), total > 1 ? "mais " + (total - 1) : "", falhaCurta(item)].filter(Boolean);
      return h("button", { type: "button", class: "mp-linha" + (novo(item) ? "" : " visto") + (chegadas.has(item.id) ? " chegada" : ""), "data-chave": item.id, "data-a": "escolher", "data-k": item.id }, folha(item, 36), h("b", {}, item.titulo),
        h("small", {}, pedacos.flatMap((pedaco, i) => (i ? [" · ", pedaco] : [pedaco])), novo(item) ? escondido(" · novo") : null), miniatura(item));
    }
    function grupo(nome, itens) {
      return itens.length ? h("section", { "data-chave": nome }, h("div", { class: "mp-grupo" }, h("h3", {}, nome), h("span", {}, itens.length)), h("div", { class: "mp-lista" }, itens.map(linha))) : null;
    }
    // Só quando há dos dois tipos, ou para sair de um filtro.
    function filtros() {
      const tem = (texto) => entregas.some((item) => item.tipo !== "link" && (item.tipo === "texto") === texto);
      return filtro !== "tudo" || tem(true) && tem(false) ? h("div", { class: "mp-filtros", role: "group", "aria-label": "O que mostrar", "data-chave": "filtros" },
        Object.entries(FILTROS).map(([k, nome]) => h("button", { type: "button", class: "botao discreto", "data-chave": k, "data-a": "filtrar", "data-k": k, "aria-pressed": String(k === filtro) }, nome))) : null;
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
    // A obra pede a altura de que precisa; o resto é da lista: 42 px do título, 56 px por linha e 40 px do filtro.
    function alturaDaObra(obra) {
      const W = foco.clientWidth, alto = raiz.clientHeight + 42, resto = mostradas, novas = resto.filter(({ item }) => novo(item)).length;
      const fora = corpo.clientHeight - 10 - quem.offsetHeight - (faixa.hidden ? 0 : faixa.offsetHeight + 10) - 47, sobra = (n) => Math.max(180, fora - (n ? 42 + 56 * n : 0) - (lista.querySelector(".mp-filtros") ? 40 : 0));
      const linhas = !resto.length ? 0 : alto < 640 || W >= 606 ? 1 : lim(novas, 1, 2);
      if (cena.texto) return Math.max(160, Math.min(sobra(linhas), obra.h));
      const cabe = (n) => escalaInteira(obra, W, sobra(n)) >= escalaLegivel(obra), espaco = sobra(linhas === 2 && !cabe(2) && cabe(1) ? 1 : linhas), inteira = escalaInteira(obra, W, espaco);
      const s = modo === "inteiro" || inteira >= escalaLegivel(obra) ? inteira : escalaLegivel(obra);
      return Math.max(160, Math.min(espaco, Math.round(obra.h * s)));
    }
    async function renovar(id) { if (await ler() === false) { await esperar(DENOVO); await ler(); } return achar(id)?.arquivo || ""; }
    const botaoAmpliar = () => h("button", { type: "button", class: "botao discreto mp-ampliar", "data-chave": "ampliar", "data-a": "ampliar", disabled: !cena.pronta }, desenho("ampliar"), h("span", { class: "rot" }, "Ampliar"));
    function desenharFigura() {
      const pede = JSON.stringify([atual.id, atual.tipo, atual.fonte, atual.largura, atual.altura, atual.letra, atual.falha, Boolean(obraDe(atual)), tentativa]);
      if (pede !== figuraDe) {
        const antes = cena || parada, inicio = antes?.texto && antes.alvo && antes.alvo === atual.alvo ? antes.topo : 0;
        parada = null;
        cena?.parar?.();
        [figuraDe, cena] = [pede, null];
        if (obraDe(atual)) cena = (atual.tipo === "texto" ? criarTexto : criarCena)(atual, { renovar, aoTocar: ampliar, aoMudar: (qual) => { if (qual === cena) desenhar(); }, dica, inicio });
        fill(figura, cena ? cena.no : semFigura(atual));
      }
      if (cena?.falhou) {
        fill(figura, cena.sumiu ? semFigura({ ...atual, falha: "sumiu" }) : h("div", { class: "mp-falha" }, desenho("alerta"), h("h4", {}, { imagem: "A imagem", tela: "A tela", desenho: "O desenho", texto: "O texto" }[atual.tipo] + " não abriu"), cena.motivo ? h("p", {}, cena.motivo) : null, atual.fonte ? h("p", {}, atual.fonte) : null, h("div", { class: "mp-botoes" }, acao("tentar", "Tentar de novo"))));
        cena = null;
      }
      corpo.classList.toggle("sem-figura", !cena);
      acoes.hidden = !cena;
      if (!cena) return;
      const { obra, imagem } = cena;
      if (cena.texto) {
        cena.ajustar();  // mede antes: a altura depende da largura de agora
        cena.no.style.height = lado() ? "" : (cena.pronta ? alturaPara(obra) : 300) + "px";
        patchChildren(acoes, h("div", {}, botaoAmpliar()));
        return cena.ajustar();
      }
      // Já está aqui: não pede de novo. A gigante travaria a página ao ser copiada, e fica com o ícone.
      if (cena.pronta && imagem && copiaDe(atual) === undefined) guardarCopia(atual, imagem.naturalWidth * imagem.naturalHeight > PONTOS ? "" : reduzir(imagem, atual));
      cena.no.style.height = lado() ? "" : (obra.w ? alturaPara(obra) : 300) + "px";
      const [W, H] = [cena.palco.clientWidth, cena.palco.clientHeight], seLe = !obra.w || escalaInteira(obra, W, H) >= escalaLegivel(obra) - 0.001, perto = !seLe && modo !== "inteiro";
      const k = Math.min(60 / obra.w, 34 / obra.h), fonte = copiaDe(atual), url = foraDoTasks(atual);
      patchChildren(acoes, h("div", {}, perto && cena.pronta ? h("span", { class: "mp-mapa", "aria-hidden": "true", title: "Onde você está", style: `width:${Math.round(obra.w * k)}px;height:${Math.round(obra.h * k)}px` }, fonte ? h("img", { src: fonte, alt: "", draggable: "false" }) : null, h("i")) : null,
        seLe ? null : h("button", { type: "button", class: "botao discreto", "data-chave": "modo", "data-a": "modo" }, desenho(perto ? "inteiro" : "perto"), perto ? "Ver inteiro" : "De perto"),
        botaoAmpliar(),
        url ? abrirFora(url, "Abrir", " discreto") : null));
      cena.palco.setAttribute("aria-label", `${atual.titulo}. ${perto ? "Mostrando o começo; setas andam. " : ""}Enter amplia.`);
      cena.ajustar(perto);
      cena.minimapa(acoes.querySelector(".mp-mapa"));
    }
    // Com o ponteiro ou o foco na lista, ela não se mexe: o que mudou entra quando a pessoa sair.
    const segura = () => mostradas.length && (naLista || apertou || lista.querySelector(":focus-visible"));
    function desenharLista(solta) {
      if (!solta && segura()) return;
      mostradas = outras(filtro !== "tudo");
      raiz.classList.toggle("avisada", !velha.hidden);
      const novas = mostradas.filter(({ item }) => novo(item)), quietas = mostradas.filter(({ item }) => item.quieto && !visto(item)), vistos = mostradas.filter((entrada) => !novas.includes(entrada) && !quietas.includes(entrada));
      const doDocs = grupo("Do Docs", quietas), jaVistos = grupo("Já vistos", vistos);
      patchChildren(lista, h("div", {}, filtros(), filtro !== "tudo" && !mostradas.length ? h("p", { class: "mp-nada" }, passa(atual) ? "Nenhum outro por aqui." : "Nenhum por aqui ainda.") : null, grupo("Novos", novas), ...(filtro === "textos" ? [doDocs, jaVistos] : [jaVistos, doDocs])));
      for (const falta of lista.querySelectorAll("[data-mini]")) { olheiro.unobserve(falta); olheiro.observe(falta); }  // de novo: avisa outra vez o que está à vista
      // Com a lista ao lado, a que chegou fica 4 segundos com outro fundo. O tempo conta de quando ela aparece: a lista pode estar parada.
      for (const [id, conta] of chegadas) {
        const cartao = lista.querySelector(`[data-chave="${CSS.escape(id)}"]`);
        if (!cartao) chegadas.delete(id);
        else if (!conta) chegadas.set(id, setTimeout(() => { chegadas.delete(id); cartao.classList.remove("chegada"); }, 4000));
      }
    }
    function desenharAviso() {
      if (aviso && lado() && passa(aviso)) aviso = null;  // cobriria a própria lista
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
      if (!vazio.hidden) patchChildren(vazio, h("div", {}, desenho("mapa"), h("h3", {}, parado ? "O Mapa não foi lido" : "Nada por aqui ainda"), parado ? [motivoErro ? h("p", {}, motivoErro) : null, acao("reler", "Tentar de novo")] : h("p", {}, "As telas, imagens e textos que os agentes mostrarem aparecem aqui.")));
      if (!entregas && !erro) { if (!figura.querySelector(".mp-osso")) ossos(); return; }
      if (corpo.hidden) { aviso = null; return desenharAviso(); }
      marcarVisto();
      raiz.style.setProperty("--quantos", outras().length + 1);
      patchChildren(quem, h("div", {}, cabeca()));
      quem.append(dica);
      // Quando chega outra, o texto some e o lugar dele fica: o desenho não sobe sob os olhos da pessoa.
      if (nadaNovo) faixa.dataset.de = atual.id;
      faixa.hidden = faixa.dataset.de !== atual.id;
      faixa.textContent = nadaNovo ? "Nada novo." + (atual.visto || !atual.quieto ? " Este é o último que você viu." : "") : "\u00a0";
      faixa.classList.toggle("vaga", !nadaNovo);
      desenharLista(solta);
      desenharFigura();
      desenharAviso();
      if (troca.aberta() && !troca.dono().isConnected) troca.fechar();
    }

    // Ampliar: cresce a partir da obra e volta para ela. A página funciona ali; com o foco nela o Esc não chega aqui, e quem fecha é o botão.
    function ampliar() {
      if (grande || !cena?.pronta) return;
      const item = atual, dicaGrande = h("p", { class: "mp-dica", "aria-hidden": "true" }), url = foraDoTasks(item), origem = cena.no, viva = item.tipo === "tela", focado = doc().activeElement;
      const quando = h("p", { class: "mp-quando", role: viva ? "status" : null }, `${item.agente} mostrou ${ha(item.hora)}`);
      const sair = h("button", { type: "button", class: "botao", autofocus: true, onclick: () => voltar() }, viva ? desenho("x") : null, "Voltar", viva ? null : h("span", { class: "mp-esc" }, "Esc"));
      let perto = null;
      const arrumar = () => { const [W, H] = [grandeCena.palco.clientWidth, grandeCena.palco.clientHeight]; if (grandeCena.obra.w && W) grandeCena.ajustar(perto ?? escalaInteira(grandeCena.obra, W, H) < escalaLegivel(grandeCena.obra)); };
      const grandeCena = item.tipo === "texto" ? criarTexto(item, { renovar, aoMudar: () => {}, inicio: 0 })
        : viva ? criarPagina(item, { renovar, sair, atual: () => achar(item.id) || item.alvo && entregas?.find(({ alvo }) => alvo === item.alvo) || item, aoVoltar: () => { quando.textContent = "Os links desta página não abrem aqui. Ela voltou ao começo."; } })
        : criarCena(item, { renovar, dica: dicaGrande, aoMudar: arrumar, aoTocar: () => { perto = !grandeCena.corta; arrumar(); } });
      if (!grandeCena.texto && !viva) grandeCena.palco.setAttribute("aria-label", item.titulo + ". Enter alterna entre inteiro e de perto.");
      grande = h("dialog", { class: "dc mp-grande", "aria-label": item.titulo }, h("header", { class: "mp-topo" }, folha(item, 40), h("div", {}, h("h2", {}, item.titulo), quando, viva ? null : dicaGrande),
        h("div", { class: "mp-fim" }, url ? abrirFora(url, "Abrir a prévia") : null, sair)), grandeCena.no);
      doc().body.append(grande);
      grande.showModal();
      if (grandeCena.texto) grandeCena.palco.focus();  // as teclas rolam o texto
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
        grandeCena.parar?.();
        grande.close();
        grande.remove();
        grande = null;
        (viva && focado !== doc().body && focado.isConnected ? focado : cena?.palco || foco.querySelector(".botao"))?.focus({ preventScroll: true });
      }
      grande.addEventListener("cancel", (e) => { e.preventDefault(); voltar(); });
      grande.addEventListener("close", () => { if (!voltando) voltar(); });
    }

    // Ações
    const focarObra = () => [raiz.querySelector("button.dc-trocar"), cena?.palco, foco.querySelector(".mp-figura .botao")].find((alvo) => alvo?.checkVisibility())?.focus({ preventScroll: true });
    function escolher(id) {
      const item = achar(id);
      if (!item) { desenhar(true); return dizer("Essa entrega saiu do Mapa.", true); }
      if (!passa(item)) filtro = "tudo";
      [atual, modo, nadaNovo, tocou] = [item, "", false, true];
      mexeu = Date.now();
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
      // Se a que está aberta não é do tipo pedido, abre a primeira dele.
      filtrar(qual) {
        filtro = qual;
        const itens = entregas.filter(passa);
        if (!passa(atual) && itens.length) [atual, modo, nadaNovo, tocou] = [itens.find(novo) || itens[0], "", false, true];
        desenhar(true);
      },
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
        ultima.itens = ultima.itens.filter((item) => item.id !== id);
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
    const anotar = (e) => { mexeu = Date.now(); if (e.type !== "pointermove" && foco.contains(e.target)) tocou = true; };
    function escutar() {
      for (const gesto of ["pointermove", "pointerdown", "keydown", "wheel"]) doc().addEventListener(gesto, anotar, { capture: true, passive: true });
      for (const fim of ["pointerup", "pointercancel"]) win().addEventListener(fim, () => { if (apertou) setTimeout(() => { apertou = false; soltar(); }); }, true);
      doc().addEventListener("visibilitychange", () => { clearTimeout(relogio); if (visivel && !doc().hidden) ler(); });
      olheiro = new (win().IntersectionObserver)((vistos) => { for (const { isIntersecting, target } of vistos) if (isIntersecting && target.dataset.mini) pedirCopia(target.dataset.mini); });
      new (win().ResizeObserver)(() => { const agora = raiz.clientWidth + "x" + raiz.clientHeight; if (visivel && agora !== medido) { medido = agora; troca.fechar(); desenhar(); } }).observe(raiz);
    }
    escutar();

    return {
      acoes: [],
      // `voltou`: estava aberto e oculto. Fica como a pessoa deixou, e o que chegou nesse meio tempo só avisa.
      aoMostrar(sim, voltou) {
        visivel = sim;
        naLista = apertou = false;
        mexeu = Date.now();
        clearTimeout(relogio);
        pedido++;
        if (!sim) {  // a página do agente continuaria rodando
          grande?.close();
          cena?.parar?.();
          for (const corte of cortes) corte.abort();
          parada = cena;
          fill(figura);
          [cena, figuraDe] = [null, ""];
          return troca.fechar();
        }
        if (voltou && atual) tocou = true;
        else {
          [entregas, atual, aviso, erro, mostradas, parada] = [null, null, null, false, [], null];
          if (voltou) pedida ||= pref("mapa.ultima", "");  // a página foi recarregada enquanto estava oculto
          delete faixa.dataset.de;
        }
        fill(figura);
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
      aoFocar(id) {  // a que ainda não foi lida espera a leitura
        if (achar(id)) return escolher(id);
        pedida = id;
        if (entregas) ler();
      },
      padrao() { modo = ""; desenhar(); },
    };
  }

  // Quem desligou o Mapa pela trava antiga não o vê abrir sozinho pelo que ficou guardado. O botão continua no topo, e o clique vale daí em diante.
  if (pref("mapa", "") === "nao") {
    try {
      const mesa = JSON.parse(pref("mesa", "{}"));
      if (mesa?.p?.mapa) { mesa.p.mapa.aberto = false; setPref("mesa", JSON.stringify(mesa)); }
      setPref("mapa", "sim");
    } catch (falha) { /* a mesa ilegível já começa fechada */ }
  }

  window.Paineis.painelMapa = painelMapa;
  window.Paineis.mapa = { ultima: () => ultima, publicar, baixarCopia, ORIGINAL };  // para a faixa mini
  window.Paineis.conteudos.push({ id: "mapa", nome: "Mapa", montar: painelMapa, desenho: ICONES.mapa });
})();
