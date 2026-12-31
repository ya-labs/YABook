// Painéis do Tasks (@1137): a moldura, igual para todos, e a lista do painel Agentes, o primeiro conteúdo.
// Carrega depois do app.js e usa as funções dele. Ligado por padrão, com os painéis fechados: abra `?paineis=nao` para desligar
// neste navegador, sem criar nó, tecla nem pedido, e `?paineis=sim` para ligar de novo.
"use strict";

(() => {
  const lim = (valor, minimo, maximo) => Math.max(minimo, Math.min(maximo, valor));
  const svg = (desenho, classe = "") => `<svg class="${classe}" viewBox="0 0 16 16" aria-hidden="true">${desenho}</svg>`;
  const PONTOS = '<g class="cheio">' + [6, 10].flatMap((x) => [4, 8, 12].map((y) => `<circle cx="${x}" cy="${y}" r="1.2"/>`)).join("") + "</g>";

  // `avisos.ouvir` para quem monta o conteúdo fora da moldura: o documento é o do nó.
  // Cada janela numera os seus relógios a partir do 1: o número só vale na janela que o deu. Todo relógio de painel passa
  // por aqui, para ser limpo nela mesmo depois de o painel mudar de documento.
  function relogioDe() {
    let dona = null, id = 0;
    const parar = () => { if (id) dona.clearTimeout(id); id = 0; };  // limpa também o intervalo
    return {
      parar,
      em(janela, funcao, ms) { parar(); dona = janela; id = janela.setTimeout(funcao, ms); },
      cada(janela, funcao, ms) { parar(); dona = janela; id = janela.setInterval(funcao, ms); },
    };
  }
  const ouvirDe = (no) => (alvo, tipo, funcao, captura) => (alvo === "janela" ? no.ownerDocument.defaultView : no.ownerDocument).addEventListener(tipo, funcao, captura);

  // Moldura -------------------------------------------------------------------------------------------------------------
  // `modo` é onde a pessoa pôs o painel: "esq" e "dir" (fixo, o Quadro se ajusta) ou "livre". Janela menor, pilha e
  // encolhimento mudam só o que se vê: o guardado só muda quando a pessoa arrasta, redimensiona ou escolhe.
  const MIN_L = 340, MIN_A = 300, MIN_BAIXA = 160, MIN_PILHA = 220, QUADRO_MIN = 520, LARGURA = 400, ALTURA = 640, MAX_L = 1200, ZONA = 56;
  const CAIXA = '<rect x="1.75" y="2.75" width="12.5" height="10.5" rx="2"/>';
  const GLIFOS = {
    esq: CAIXA + '<rect class="cheio" x="3.5" y="4.5" width="3.5" height="7" rx=".6"/>',
    livre: CAIXA + '<rect class="cheio" x="5.5" y="6" width="5" height="4" rx=".6"/>',
    dir: CAIXA + '<rect class="cheio" x="9" y="4.5" width="3.5" height="7" rx=".6"/>',
  };
  const NOMES = { esq: "Fixar à esquerda", livre: "Livre: fica onde você soltar", dir: "Fixar à direita" };
  const FALA = { esq: "fixo à esquerda", livre: "livre", dir: "fixo à direita" };
  const SETAS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  const padraoDe = (largura) => ({ aberto: false, modo: "livre", x: null, y: null, l: largura, a: null, lf: largura, lfEm: 0, doca: 0 });

  // Preferência ilegível, ou de outra versão, vale como o padrão no que não serve.
  function lerMesa() {
    const vazia = { p: {}, ordem: [], oculto: false, divisao: { esq: 0.5, dir: 0.5 }, seq: 0 };
    let lido;
    try { lido = JSON.parse(pref("mesa", "{}")) || {}; } catch (error) { return vazia; }
    const textos = (valor) => (Array.isArray(valor) ? valor.filter((id) => typeof id === "string") : []);
    const parte = (valor) => (valor > 0 && valor < 1 ? valor : 0.5);
    return { p: lido.p && typeof lido.p === "object" ? lido.p : {}, ordem: textos(lido.ordem), oculto: lido.oculto === true,
      divisao: { esq: parte(lido.divisao?.esq), dir: parte(lido.divisao?.dir) }, seq: Number.isFinite(lido.seq) ? lido.seq : 0 };
  }

  function lerPainel(guardado, largura) {
    const base = padraoDe(largura), lido = guardado && typeof guardado === "object" ? guardado : {};
    for (const campo of ["x", "y", "l", "a", "lf", "lfEm", "doca"]) if (Number.isFinite(lido[campo])) base[campo] = lido[campo];
    if (base.y === null) base.x = null;
    for (const campo of ["jl", "ja"]) if (lido[campo] > 0) base[campo] = lido[campo];  // o tamanho da janela própria
    if (lido.aVista === true) base.aVista = true;
    // Quem estava na janela própria volta ao lugar de antes: a janela não sobrevive à aba.
    const modo = lido.modo === "fora" ? lido.antes : lido.modo;
    return { ...base, aberto: lido.aberto === true, modo: GLIFOS[modo] ? modo : "livre" };
  }

  const CAMPO = "input, textarea, select, [contenteditable]:not([contenteditable=false])";

  /* const mesa = Mesa({ camada, nav, area, alto, trilho, rolagem, porCima, porJanela, coberto });
     mesa.painel({ id, nome, largura, montar });
     `montar(no, avisos)` desenha dentro do nó recebido e devolve { acoes, aoEsc, aoMostrar, aoFocar, padrao }.

     Janela própria: só tem a opção o conteúdo que devolve `janela: true`. O nó muda de documento com o painel nela, então:
     `no.ownerDocument` vale na hora do uso; escuta de documento ou de janela vai por `avisos.ouvir("documento" | "janela",
     tipo, funcao, captura)`, que acompanha a mudança; observador e relógio se refazem em `aoTrocarJanela`; e antes de abrir
     algo na aba do Tasks chame `avisos.naAba()`. */
  function Mesa({ camada, nav, area, alto, trilho = () => null, rolagem = () => null, porCima = () => false, porJanela = porCima, coberto = () => false, aoMudar = () => {}, aoOcultar = () => {}, aoVoltar = () => {} }) {
    const doc = camada.ownerDocument, win = doc.defaultView;
    const pecas = new Map(), abriuDe = new Map(), E = lerMesa();
    let caixas = {}, colunas = [], reserva = null;
    const sumico = relogioDe();
    // Janela própria (Document Picture-in-Picture): uma por aba. `propria` guarda o que só existe enquanto ela existe.
    const solta = () => (win.top === win ? win.documentPictureInPicture : null);
    let propria = null, pedindo = null;

    const el = (tag, atributos = {}, html) => {
      const no = doc.createElement(tag);
      for (const [nome, valor] of Object.entries(atributos)) no.setAttribute(nome, valor);
      if (html !== undefined) no.innerHTML = html;
      return no;
    };
    const por = (no, caixa) => Object.assign(no.style, { left: caixa.x + "px", top: caixa.y + "px", width: caixa.l + "px", height: caixa.a + "px" });
    const sobrepoe = (a, b) => a.x < b.x + b.l && b.x < a.x + a.l && a.y < b.y + b.a && b.y < a.y + a.a;

    const zonas = ["esq", "dir"].map((lado) => el("div", { class: "pn-zona", "data-lado": lado, "aria-hidden": "true", hidden: "" }, svg(GLIFOS[lado]) + `<span>${NOMES[lado]}</span>`));
    const previa = el("div", { class: "pn-previa", "aria-hidden": "true", hidden: "" });
    const recado = el("div", { class: "pn-recado", "aria-hidden": "true" }), aviso = el("p", { class: "sr-only", role: "status" });
    // Os painéis ficam numa camada só, acima das colunas e abaixo de menus, avisos e do detalhe do card.
    const andar = el("div", { class: "pn-andar" });
    andar.append(previa, ...zonas);
    camada.append(andar, recado, aviso);

    // Para quem usa leitor de tela; com `visivel`, aparece embaixo por alguns segundos. `id`: de qual painel é a fala.
    function dizer(texto, visivel, id) {
      const onde = id && fora(id) && propria ? propria : { recado, aviso, janela: win, sumico };
      onde.aviso.textContent = texto;
      if (!visivel) return;
      onde.recado.textContent = texto;
      onde.recado.classList.add("visivel");
      onde.sumico.em(onde.janela, () => onde.recado.classList.remove("visivel"), 3800);
    }

    const P = (id) => E.p[id];
    const salvar = () => setPref("mesa", JSON.stringify(E));
    const fora = (id) => P(id).modo === "fora";
    // Ocultar não fecha: `aberto` fica como estava, e `E.oculto` tira todos da vista até a pessoa pedir de volta.
    const guardados = () => E.ordem.filter((id) => pecas.has(id) && P(id).aberto && !fora(id));  // os da aba
    const escondidos = () => (E.oculto ? guardados().filter((id) => !P(id).aVista) : []);
    const abertos = () => guardados().filter((id) => !escondidos().includes(id));
    let voltando = false, antes = null;
    const paraFrente = (id) => { E.ordem = [...E.ordem.filter((outro) => outro !== id), id]; };
    // No celular a navegação fica em cima, na largura toda: não tira espaço dos lados.
    const larguraNav = () => (nav.offsetWidth < win.innerWidth / 2 ? nav.offsetWidth : 0);
    // Até onde vão as barras da página: o painel livre nasce abaixo delas, sem cobrir botão nenhum.
    const barras = () => lim(alto(), 0, Math.max(0, win.innerHeight - MIN_BAIXA - 10));
    const alturaPadrao = () => Math.min(ALTURA, chao() - barras() - 10);
    // Onde a altura inicial acaba: no trilho de colunas, se ele estiver na tela, ou no fim da janela. Em janela baixa, em que
    // o painel não cabe entre os filtros e o trilho, é o trilho que ele cobre.
    // Pela posição no layout: a animação de entrada do Quadro desloca o que getBoundingClientRect vê.
    const base = () => {
      let no = trilho(), y = 0;
      if (!no?.offsetHeight) return win.innerHeight;
      for (; no; no = no.offsetParent) y += no.offsetTop;
      return Math.min(y, win.innerHeight);
    };
    const chao = () => (base() - barras() - 10 < MIN_A ? win.innerHeight : base());
    const cabeFixar = () => win.innerWidth - larguraNav() - QUADRO_MIN >= MIN_L;
    // Janela estreita: um por vez, o da frente. Os outros continuam guardados como abertos.
    const aVista = () => (cabeFixar() ? abertos() : abertos().slice(-1));

    // Geometria
    function caixaLivre(p) {
      const l = lim(p.l, Math.min(MIN_L, win.innerWidth), Math.min(MAX_L, win.innerWidth));
      const a = p.a == null ? alturaPadrao() : lim(p.a, Math.min(MIN_A, win.innerHeight), win.innerHeight);
      return { x: lim(p.x, 0, win.innerWidth - l), y: lim(p.y, 0, win.innerHeight - a), l, a };
    }

    // Primeira vez: livre, à direita, logo abaixo das barras da página, à esquerda dos outros livres. Os fechados também
    // contam: senão, ao voltar, um cobriria o outro por inteiro.
    function lugarNovo(id) {
      const p = P(id), cima = Math.ceil(barras()) + 2, a = alturaPadrao();
      const direita = win.innerWidth - colunas.filter((c) => c.lado === "dir").reduce((soma, c) => soma + c.l, 0) - 8;
      let x = direita - p.l, y = cima;
      const outros = [...pecas.keys()].filter((outro) => outro !== id && P(outro).modo === "livre" && P(outro).x !== null).map((outro) => caixaLivre(P(outro))).sort((a, b) => b.x - a.x);
      for (const outro of outros) if (sobrepoe({ x, y, l: p.l, a }, outro)) x = outro.x - p.l - 8;
      if (x < larguraNav() + 8) { x = Math.max(larguraNav() + 8, direita - p.l - 56); y = cima + 56; }
      if (chao() < win.innerHeight) y = Math.max(cima, Math.min(y, chao() - 8 - a));
      return { x: Math.round(x), y: Math.round(y) };
    }

    // Colunas dos fixos. O Quadro nunca fica com menos de QUADRO_MIN: sem largura, os painéis se empilham.
    function arrumarFixos() {
      const alto = win.innerHeight, navL = larguraNav(), livre = win.innerWidth - navL - QUADRO_MIN;
      const porDoca = (a, b) => P(a).doca - P(b).doca, vistos = aVista();
      const [esq, dir] = ["esq", "dir"].map((lado) => vistos.filter((id) => P(id).modo === lado).sort(porDoca)), todos = [...esq, ...dir];
      if (!todos.length || livre < MIN_L) return [];
      let cols;
      if (todos.length * MIN_L <= livre) cols = todos.map((id) => ({ lado: P(id).modo, ids: [id] }));
      else if (esq.length && dir.length && 2 * MIN_L <= livre) cols = [{ lado: "esq", ids: esq }, { lado: "dir", ids: dir }];
      else {
        const pilha = [...todos].sort(porDoca);
        cols = [{ lado: P(pilha.at(-1)).modo, ids: pilha }];
      }
      const manda = (ids) => ids.reduce((a, b) => (P(b).lfEm > P(a).lfEm ? b : a));  // na pilha vale a largura do último mexido
      const quer = cols.map((c) => lim(P(manda(c.ids)).lf, MIN_L, MAX_L)), soma = quer.reduce((a, b) => a + b, 0), minimo = cols.length * MIN_L;
      const fator = soma > livre ? (livre - minimo) / (soma - minimo) : 1;
      let bordaEsq = navL, bordaDir = win.innerWidth;
      cols.forEach((c, i) => {
        c.l = Math.floor(MIN_L + (quer[i] - MIN_L) * fator);
        c.x = c.lado === "esq" ? bordaEsq : bordaDir - c.l;
        if (c.lado === "esq") bordaEsq += c.l; else bordaDir -= c.l;
        const n = c.ids.length, parte = Math.round(n === 2 ? alto * lim(E.divisao[c.lado], MIN_PILHA / alto, Math.max(MIN_PILHA / alto, 1 - MIN_PILHA / alto)) : alto / n);
        c.caixas = c.ids.map((id, k) => ({ x: c.x, y: k * parte, l: c.l, a: k === n - 1 ? alto - k * parte : parte }));
      });
      return cols;
    }

    function aplicar(gravar = true) {
      if (E.oculto && !escondidos().length) E.oculto = false;
      colunas = arrumarFixos();
      caixas = {};
      const fixos = new Map(colunas.flatMap((c) => c.ids.map((id, k) => [id, { c, k }]))), vistos = aVista();
      const [esqL, dirL] = ["esq", "dir"].map((lado) => colunas.filter((c) => c.lado === lado).reduce((soma, c) => soma + c.l, 0));
      area.style.marginLeft = esqL ? esqL + "px" : "";
      area.style.marginRight = dirL ? dirL + "px" : "";
      doc.documentElement.style.setProperty("--mesa-esq", esqL + "px");
      doc.documentElement.style.setProperty("--mesa-dir", dirL + "px");
      // Fixar ou soltar à esquerda não faz o Quadro pular: a rolagem compensa o que o conteúdo andou.
      if (reserva !== null && reserva !== esqL && rolagem()) rolagem().scrollLeft += esqL - reserva;
      reserva = esqL;

      for (const id of E.ordem) {
        const peca = pecas.get(id);
        if (!peca) continue;
        const p = P(id), { pn } = peca, some = !vistos.includes(id) && !(p.aberto && fora(id)), fixo = fixos.get(id), mudou = some !== pn.hidden;
        if (mudou && some) guardarRolagem(peca);
        pn.hidden = some;
        if (!some && !fora(id)) {
          // "cima": sem largura para fixar, passa por cima no mesmo lado, com a altura toda, e continua guardado como fixo.
          const onde = fixo ? "fixo" : p.modo === "livre" ? "livre" : "cima";
          pn.dataset.onde = onde;
          pn.dataset.lado = onde === "livre" ? "" : fixo?.c.lado || p.modo;
          pn.dataset.pilha = fixo && fixo.c.ids.length > 1 ? (fixo.k === fixo.c.ids.length - 1 ? "fim" : "meio") : "";
          if (fixo) caixas[id] = fixo.c.caixas[fixo.k];
          else if (onde === "cima") {
            const l = lim(p.lf, Math.min(MIN_L, win.innerWidth), win.innerWidth);
            caixas[id] = { x: p.modo === "esq" ? Math.min(larguraNav(), win.innerWidth - l) : win.innerWidth - l, y: 0, l, a: win.innerHeight };
          } else {
            const lugar = p.x === null ? lugarNovo(id) : p;
            if (p.x === null && cabeFixar()) Object.assign(p, lugar);  // na janela estreita o primeiro lugar não é escolha de ninguém
            caixas[id] = caixaLivre({ ...p, x: lugar.x, y: lugar.y });
          }
          por(pn, caixas[id]);
          pn.style.zIndex = Math.min(onde === "fixo" ? 19 : 28, (onde === "fixo" ? 12 : 21) + vistos.indexOf(id));  // a ordem entre os painéis, dentro da camada
          for (const botao of peca.modos) {
            const modo = botao.dataset.modo, cabe = modo === "livre" || cabeFixar();
            botao.setAttribute("aria-pressed", String(modo === p.modo));
            botao.disabled = !cabe;
            botao.title = cabe ? NOMES[modo] : "Janela estreita: não cabe ao lado do Quadro";
          }
          for (const borda of peca.bordas) if (borda.getAttribute("role") === "separator") {
            const altura = borda.dataset.b === "s";
            borda.setAttribute("aria-valuenow", Math.round(altura ? caixas[id].a : caixas[id].l));
            borda.setAttribute("aria-valuemin", altura ? MIN_PILHA : MIN_L);
            borda.setAttribute("aria-valuemax", altura ? win.innerHeight : MAX_L);
          }
        }
        if (mudou && !some) voltarRolagem(peca);
        if (mudou) peca.conteudo?.aoMostrar?.(!some, voltando);
      }

      for (const peca of pecas.values()) if (fora(peca.id)) {
        Object.assign(peca.pn.dataset, { onde: "fora", lado: "", pilha: "" });
        peca.pn.removeAttribute("style");
        peca.pn.classList.remove("frente", "atras");
      }

      // Frente e trás só se marcam quando um painel cobre outro.
      const z = (id) => Number(pecas.get(id).pn.style.zIndex);
      for (const id of vistos) {
        const cobre = (sinal) => vistos.some((outro) => (z(outro) - z(id)) * sinal > 0 && sobrepoe(caixas[outro], caixas[id]));
        const atras = cobre(1), { classList } = pecas.get(id).pn;
        classList.toggle("atras", atras);
        classList.toggle("frente", !atras && cobre(-1));
      }
      if (gravar) salvar();
      avisar();
      win.dispatchEvent(new CustomEvent("mesa:mudou", { detail: { paineis: lista(), reservado: { esq: esqL, dir: dirL } } }));
    }

    // Os botões de ocultar e mostrar dependem também do trilho e da tela: muda o lugar deles, sem mexer nos painéis.
    const avisar = () => aoMudar(lista(), { total: E.oculto ? escondidos().length : guardados().length, oculto: E.oculto, esquerda: larguraNav(), base: base(), alto: barras() });
    const lista = () => [...pecas.values()].map(({ id, nome, pn }) => ({ id, nome, aberto: P(id).aberto, onde: P(id).aberto ? P(id).modo : null, visivel: !pn.hidden }));

    // Esconder um painel pode zerar a rolagem de dentro: guarda e devolve.
    function guardarRolagem(peca) { peca.rolagem = [...peca.corpo.querySelectorAll("*")].filter((no) => no.scrollTop).map((no) => [no, no.scrollTop]); }
    function voltarRolagem(peca) { for (const [no, alto] of peca.rolagem || []) no.scrollTop = alto; }

    // Abrir, fechar, trazer
    function abrir(id, { modo, foco, de } = {}) {
      const p = P(id);
      if (de) abriuDe.set(id, de);
      if (p.aberto && fora(id)) { propria?.janela.focus(); if (foco) pecas.get(id).pn.focus(); return; }
      if (E.oculto) mostrar();  // com os painéis ocultos, abrir um traz todos de volta, e o pedido fica na frente
      p.aberto = true;
      if (modo && modo !== p.modo) { p.modo = modo; p.doca = 0; }
      if (p.modo !== "livre" && !p.doca) p.doca = ++E.seq;  // a ordem das colunas só muda quando a pessoa fixa de novo
      paraFrente(id);
      aplicar();
      avisarPilha();
      if (foco) pecas.get(id).alca.focus();
    }

    function fechar(id) {
      const { pn, fecharMenu } = pecas.get(id), estava = fora(id), tinhaFoco = estava || pn.contains(doc.activeElement);
      fecharMenu();
      if (estava) recolher(id);
      P(id).aberto = false;
      aplicar();
      if (tinhaFoco && abriuDe.get(id)?.isConnected) abriuDe.get(id).focus({ preventScroll: true });
    }

    // O atalho: abre; coberto por outro, traz para a frente; à vista, fecha.
    function alternar(id, de) {
      const { pn } = pecas.get(id);
      if (P(id).aberto && !pn.hidden && !pn.classList.contains("atras")) return fechar(id);  // também o da janela própria
      abrir(id, { de, foco: true });  // com o foco dentro, Esc fecha também depois do mouse
    }

    function mostrar() {
      E.oculto = false;
      voltando = true;
      aplicar();
      voltando = false;
      recado.classList.remove("visivel");  // o aviso de que estão ocultos já não vale
      dizer("Painéis de volta");
    }

    // Oculta todos ou mostra os mesmos, cada um como estava. Pela tecla, ou para quem estava digitando, o foco só sai de onde
    // estava se o lugar sumir, e volta. Ele nunca vai para um lugar coberto.
    function tudo(tecla) {
      const ids = guardados();
      if (!ids.length) return;
      const de = doc.activeElement, campo = de.matches(CAMPO), fica = tecla || campo;
      if (E.oculto) {
        mostrar();
        if ((fica || antes?.campo) && antes?.de.isConnected && !coberto(antes.de) && [antes.para, doc.body].includes(doc.activeElement)) antes.de.focus({ preventScroll: true });
        else if (de !== doc.body && !de.checkVisibility()) aoVoltar();  // o foco estava no botão que saiu
        antes = null;
        return;
      }
      for (const id of ids) pecas.get(id).fecharMenu();
      E.oculto = true;
      for (const id of ids) delete P(id).aVista;
      aplicar();
      if (!fica || de === doc.body || !de.checkVisibility()) aoOcultar();
      antes = fica && de !== doc.body ? { de, campo, para: doc.activeElement } : null;
      dizer("Painéis ocultos. A tecla \\ traz de volta.", true);
    }

    function avisarPilha() {
      const pilha = colunas.find((c) => c.ids.length > 1);
      if (pilha) dizer("Sem largura para uma coluna de cada: os painéis ficaram um embaixo do outro.", true);
    }

    function definirModo(id, modo) {
      const p = P(id);
      if (modo !== p.modo) { p.modo = modo; if (modo !== "livre") p.doca = ++E.seq; }
      paraFrente(id);
      aplicar();
      dizer(`${pecas.get(id).nome}: ${FALA[modo]}`);
      avisarPilha();
    }

    // Janela própria --------------------------------------------------------------------------------------------------
    // O painel muda de documento com o que estiver aberto nele: nada é montado de novo.
    function mudarDeDocumento(id, destino) {
      const peca = pecas.get(id);
      guardarRolagem(peca);
      peca.conteudo.antesDeTrocarJanela?.();
      destino.append(peca.pn);
      for (const escuta of peca.escutas) escutar(peca, escuta);
      voltarRolagem(peca);
      peca.conteudo.aoTrocarJanela?.();
    }
    function escutar(peca, escuta) {
      const documento = peca.pn.ownerDocument, alvo = escuta.alvo === "janela" ? documento.defaultView : documento;
      escuta.em?.removeEventListener(escuta.tipo, escuta.funcao, escuta.captura);
      (escuta.em = alvo).addEventListener(escuta.tipo, escuta.funcao, escuta.captura);
    }
    // Tira um painel da janela e o devolve ao lugar de antes; sem nenhum, a janela fecha.
    function recolher(id) {
      const p = P(id);
      p.modo = GLIFOS[p.antes] ? p.antes : "livre";
      if (E.oculto) p.aVista = true;  // trazido da janela com os outros ocultos, ele aparece e os outros não
      mudarDeDocumento(id, andar);
      fecharSeVazia();
    }
    function fecharSeVazia() {
      if (propria && ![...pecas.keys()].some(fora)) { const { janela, roupa } = propria; propria = null; roupa.disconnect(); janela.close(); }
    }
    // A janela foi fechada, pela pessoa ou pelo Chrome: os painéis voltam abertos.
    function devolver(janela) {
      if (propria?.janela !== janela) return;
      for (const id of [...pecas.keys()].filter(fora)) recolher(id);
      aplicar();
    }
    function preparar(janela) {
      const la = janela.document, raiz = la.documentElement;
      la.title = "Painéis · YABook Tasks";
      for (const folha of doc.querySelectorAll('link[rel="stylesheet"], style')) {
        const copia = la.importNode(folha, true);
        if (folha.href) copia.href = folha.href;
        la.head.append(copia);
      }
      // O tema é o da aba, e acompanha a troca.
      const vestir = () => {
        for (const nome of ["lang", "data-theme", "data-palette"]) {
          const valor = doc.documentElement.getAttribute(nome);
          if (valor === null) raiz.removeAttribute(nome); else raiz.setAttribute(nome, valor);
        }
      };
      vestir();
      raiz.classList.add("pn-janela");
      const roupa = new win.MutationObserver(vestir);
      roupa.observe(doc.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-palette"] });
      const nova = { janela, roupa, sumico: relogioDe(), recado: el("div", { class: "pn-recado", "aria-hidden": "true" }), aviso: el("p", { class: "sr-only", role: "status" }) };
      la.body.append(nova.recado, nova.aviso, el("div", { id: "feedback", class: "feedback", role: "status", "aria-live": "polite" }));
      for (const nome of ["click", "keydown"]) la.addEventListener(nome, () => { app.avisoEm = la; }, true);
      // Navegar fecharia a janela: o link é seguido pela aba do Tasks.
      la.addEventListener("click", (e) => {
        const link = e.target.closest?.("a[href]");
        if (!link || e.defaultPrevented) return;
        e.preventDefault();
        const copia = el("a", { href: link.href, ...(link.target ? { target: link.target, rel: "noopener noreferrer" } : {}) });
        doc.body.append(copia);
        copia.click();
        copia.remove();
      });
      // Só o tamanho que a pessoa deu à janela de um painel só: o Chrome também a ajusta ao abrir.
      let inicial = "", mudou = false;
      const medir = () => [janela.innerWidth, janela.innerHeight].join("x");
      inicial = medir();
      janela.addEventListener("resize", () => {
        const [id, outro] = [...pecas.keys()].filter(fora);
        if (!id || outro || (!mudou && medir() === inicial)) return;
        mudou = true;
        Object.assign(P(id), { jl: janela.innerWidth, ja: janela.innerHeight });
        salvar();
      });
      janela.addEventListener("pagehide", () => devolver(janela));
      return nova;
    }
    // Precisa do clique da pessoa: o pedido da janela sai antes de qualquer espera.
    async function soltar(id) {
      if (!solta() || fora(id)) return;
      const p = P(id), caixa = caixas[id];
      if (!propria) {
        try {
          pedindo ||= solta().requestWindow({ width: Math.round(p.jl || caixa.l), height: Math.round(p.ja || caixa.a) });
          const janela = await pedindo;
          propria ||= preparar(janela);
        } catch (falha) {
          return dizer("O Chrome não abriu a janela: o painel ficou onde estava.", true);
        } finally { pedindo = null; }
      }
      if (fora(id) || !p.aberto) return fecharSeVazia();  // fechado enquanto o Chrome abria: não sobra janela vazia
      Object.assign(p, { antes: p.modo, modo: "fora" });
      mudarDeDocumento(id, propria.janela.document.body);
      aplicar();
      pecas.get(id).pn.focus();
      dizer(`${pecas.get(id).nome} em janela própria`);
    }
    function trazerDeVolta(id) {
      recolher(id);
      paraFrente(id);
      aplicar();
      pecas.get(id).alca.focus();
    }

    function padrao() {
      for (const id of [...pecas.keys()].filter(fora)) recolher(id);
      for (const [id, peca] of pecas) { E.p[id] = padraoDe(peca.largura); peca.conteudo?.padrao?.(); }
      E.oculto = false;
      E.divisao = { esq: 0.5, dir: 0.5 };
      aplicar();
      dizer("Painéis no padrão: nenhum aberto, todos livres.", true);
    }

    // Um painel
    function painel({ id, nome, largura = LARGURA, montar }) {
      E.p[id] = lerPainel(E.p[id], largura);
      if (!E.ordem.includes(id)) E.ordem.push(id);

      const pn = el("section", { class: "pn", id: "pn-" + id, tabindex: "-1", "aria-labelledby": `pn-${id}-t`, hidden: "" }), cab = el("header", { class: "pn-cab" });
      const alca = el("button", { type: "button", class: "pn-bt pn-alca", "aria-label": `Mover ${nome}: setas movem, Enter abre as opções`, title: "Arraste o cabeçalho; no teclado, setas" }, svg(PONTOS));
      const titulo = el("h2", { class: "pn-nome", id: `pn-${id}-t` });
      const conta = el("small", { class: "pn-conta" });
      titulo.append(nome, conta);
      const grupo = el("div", { class: "pn-onde", role: "group", "aria-label": `Onde fica ${nome}` });
      const modos = Object.keys(GLIFOS).map((modo) => {
        const botao = el("button", { type: "button", "data-modo": modo, "aria-label": NOMES[modo] }, svg(GLIFOS[modo]));
        botao.onclick = () => definirModo(id, modo);
        return botao;
      });
      grupo.append(...modos);
      const mais = el("button", { type: "button", class: "pn-bt", "data-mais": "", "aria-label": `Opções de ${nome}`, title: "Opções", "aria-haspopup": "menu", "aria-expanded": "false" },
        svg('<g class="cheio"><circle cx="3.5" cy="8" r="1.3"/><circle cx="8" cy="8" r="1.3"/><circle cx="12.5" cy="8" r="1.3"/></g>'));
      const x = el("button", { type: "button", class: "pn-bt", "data-fechar": "", "aria-label": "Fechar " + nome, title: "Fechar (Esc)" }, svg('<path d="M4 4l8 8M12 4l-8 8"/>'));
      const menu = el("div", { class: "pn-menu", role: "menu", "aria-label": "Opções de " + nome, hidden: "" }), corpo = el("div", { class: "pn-corpo" });
      pn.append(cab, corpo, menu);
      const bordas = ["o", "l", "n", "s", "no", "nl", "so", "sl"].map((b) => el("div", { class: "pn-borda", "data-b": b, ...("ols".includes(b)
        ? { role: "separator", tabindex: "0", "aria-orientation": b === "s" ? "horizontal" : "vertical", "aria-label": `${b === "s" ? "Altura" : "Largura"} de ${nome}: use as setas` } : { "aria-hidden": "true" }) }));
      pn.append(...bordas);
      andar.append(pn);

      const fecharMenu = () => { menu.hidden = true; mais.setAttribute("aria-expanded", "false"); };
      const peca = { id, nome, largura, pn, corpo, alca, modos, bordas, fecharMenu, escutas: [] };
      pecas.set(id, peca);
      const ouvir = (alvo, tipo, funcao, captura = false) => { const escuta = { alvo, tipo, funcao, captura }; peca.escutas.push(escuta); escutar(peca, escuta); };
      peca.conteudo = montar(corpo, { dizer: (texto, visivel) => dizer(texto, visivel, id), contar: (total) => { conta.textContent = total ? " " + total : ""; },
        ouvir, naAba: () => { if (fora(id)) win.focus(); } }) || {};
      cab.append(alca, titulo, ...(peca.conteudo.acoes || []), grupo, mais, x);

      function item(texto, acao, marcado) {
        const botao = el("button", { type: "button", tabindex: "-1", role: marcado === undefined ? "menuitem" : "menuitemradio", ...(marcado === undefined ? {} : { "aria-checked": String(marcado) }) });
        botao.textContent = texto;
        botao.onclick = () => { fecharMenu(); mais.focus(); acao(); };
        return botao;
      }
      function abrirMenu() {
        const p = P(id), caixa = caixas[id], livre = pn.dataset.onde === "livre";
        if (fora(id)) return mostrarMenu([item("Voltar para o Tasks", () => trazerDeVolta(id)), item("Voltar tudo ao padrão", padrao)]);
        const rotulo = el("p", { role: "presentation" });
        rotulo.textContent = "Largura";
        const larguras = [[MIN_L, "Mínima"], [400, "Estreita"], [560, "Média"], [760, "Larga"]].map(([valor, texto]) =>
          item(texto, () => { Object.assign(p, livre ? { l: valor } : { lf: valor, lfEm: ++E.seq }); aplicar(); }, Math.round(caixa.l) === valor));
        const mover = (lugar) => () => { Object.assign(p, lugar); aplicar(); dizer("Movido"); };
        const vizinhos = aVista().filter((outro) => outro !== id && pn.dataset.onde === "fixo" && pecas.get(outro).pn.dataset.onde === "fixo" && pecas.get(outro).pn.dataset.lado === pn.dataset.lado);
        const lugares = livre ? [
          item("Levar para o meio", mover({ x: Math.round((win.innerWidth - caixa.l) / 2), y: Math.round((win.innerHeight - caixa.a) / 2) })),
          item("Ocupar a altura toda", mover({ x: caixa.x, y: 0, a: win.innerHeight })),
        ] : vizinhos.map((outro) => item(`Trocar de lugar com ${pecas.get(outro).nome}`, () => { [p.doca, P(outro).doca] = [P(outro).doca, p.doca]; aplicar(); }));
        const janela = solta() && peca.conteudo.janela ? [item("Abrir em janela própria", () => soltar(id))] : [];
        const mini = window.Paineis?.mini, ligada = mini?.ligada();  // a faixa mini liga e desliga aqui e na barra de cima
        const faixa = !mini ? [] : [item("Faixa mini no Quadro", () => mini.ligar(!ligada), ligada),
          ...(ligada ? [item("Encolher para a faixa", () => fechar(id))] : [])];
        mostrarMenu([rotulo, ...larguras, el("hr"), ...lugares, ...janela, ...faixa, item("Voltar tudo ao padrão", padrao)]);
      }
      function mostrarMenu(itens) {
        menu.replaceChildren(...itens);
        menu.hidden = false;
        mais.setAttribute("aria-expanded", "true");
        menu.querySelector("button").focus();
      }
      mais.onclick = () => (menu.hidden ? abrirMenu() : fecharMenu());
      x.onclick = () => fechar(id);
      alca.addEventListener("click", (e) => { if (e.detail === 0) abrirMenu(); });  // só o teclado: com o mouse, a alça arrasta
      const trazer = () => { if (P(id).aberto && !fora(id) && abertos().at(-1) !== id) { paraFrente(id); aplicar(); } };
      pn.addEventListener("pointerdown", trazer, true);
      pn.addEventListener("focusin", trazer);

      alca.addEventListener("keydown", (e) => {
        const direcao = SETAS[e.key];
        if (!direcao) return;
        e.preventDefault();
        if (pn.dataset.onde !== "livre") { if (direcao[0]) definirModo(id, direcao[0] < 0 ? "esq" : "dir"); return alca.focus(); }
        const caixa = caixas[id], passo = e.shiftKey ? 80 : 16;
        Object.assign(P(id), { x: lim(caixa.x + direcao[0] * passo, 0, win.innerWidth - caixa.l), y: lim(caixa.y + direcao[1] * passo, 0, win.innerHeight - caixa.a) });
        aplicar();
        dizer(`${Math.round(P(id).x)} da esquerda, ${Math.round(P(id).y)} do alto`);
      });

      menu.addEventListener("keydown", (e) => {
        const itens = [...menu.querySelectorAll("button")], i = itens.indexOf(menu.ownerDocument.activeElement);
        const vai = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: itens.length - 1 }[e.key];
        if (vai !== undefined) { e.preventDefault(); itens[(vai + itens.length) % itens.length].focus(); }
        if (e.key === "Tab") fecharMenu();
      });
      ouvir("documento", "pointerdown", (e) => { if (!menu.hidden && !menu.contains(e.target) && !mais.contains(e.target)) fecharMenu(); }, true);

      // Esc fecha uma coisa por vez: o detalhe aberto por cima, o menu, o que o conteúdo tiver aberto e, por fim, o painel.
      pn.addEventListener("keydown", (e) => {
        if (e.key !== "Escape" || e.defaultPrevented || !fora(id) && porCima()) return;
        e.preventDefault();
        if (!menu.hidden) { fecharMenu(); mais.focus(); } else if (!peca.conteudo.aoEsc?.()) fechar(id);
      });

      cab.addEventListener("pointerdown", (e) => { if (e.button === 0 && !fora(id) && (!e.target.closest("button") || e.target.closest(".pn-alca"))) arrastar(id, cab, e); });
      for (const borda of bordas) puxarBorda(id, borda);
      return peca;
    }

    // Arrastar pelo cabeçalho. Sem ímã: só fixa quem solta com o ponteiro na faixa "Fixar". Esc desiste.
    function arrastar(id, cab, e) {
      const { pn } = pecas.get(id), p = P(id), caixa = caixas[id], preso = pn.dataset.onde !== "livre";
      const l = preso ? Math.min(p.l, win.innerWidth) : caixa.l, a = preso ? Math.min(p.a ?? alturaPadrao(), win.innerHeight) : caixa.a;
      const dx = Math.min(e.clientX - caixa.x, l - 40), dy = e.clientY - caixa.y;
      let moveu = false, zona = null, vivo = null;
      const mover = (ev) => {
        if (!moveu && Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) < 5) return;
        const navL = larguraNav();
        if (!moveu) {
          moveu = true;
          pn.classList.add("arrastando");
          Object.assign(pn.dataset, { onde: "livre", pilha: "" });
          pn.style.zIndex = 29;
          if (cabeFixar()) for (const faixa of zonas) { faixa.hidden = false; faixa.style.left = (faixa.dataset.lado === "esq" ? navL : win.innerWidth - ZONA) + "px"; }
        }
        vivo = { x: lim(ev.clientX - dx, 0, win.innerWidth - l), y: lim(ev.clientY - dy, 0, win.innerHeight - a), l, a };
        por(pn, vivo);
        zona = !cabeFixar() ? null : ev.clientX >= navL - 24 && ev.clientX <= navL + ZONA ? "esq" : ev.clientX >= win.innerWidth - ZONA ? "dir" : null;
        for (const faixa of zonas) faixa.classList.toggle("sobre", faixa.dataset.lado === zona);
        previa.hidden = !zona;
        pn.classList.toggle("vai-fixar", Boolean(zona));
        if (!zona) return;
        const antes = { modo: p.modo, doca: p.doca };  // a prévia é a coluna que ele vai ocupar de verdade
        Object.assign(p, { modo: zona, doca: E.seq + 1 });
        const coluna = arrumarFixos().find((c) => c.ids.includes(id));
        if (coluna) por(previa, coluna.caixas[coluna.ids.indexOf(id)]);
        Object.assign(p, antes);
      };
      const fim = (soltou) => {
        cab.removeEventListener("pointermove", mover);
        cab.removeEventListener("pointerup", solta);
        cab.removeEventListener("pointercancel", desiste);
        doc.removeEventListener("keydown", tecla, true);
        pn.classList.remove("arrastando", "vai-fixar");
        previa.hidden = true;
        for (const faixa of zonas) { faixa.hidden = true; faixa.classList.remove("sobre"); }
        if (!moveu) return;
        if (soltou && zona) return definirModo(id, zona);
        if (soltou) Object.assign(p, { modo: "livre", x: Math.round(vivo.x), y: Math.round(vivo.y) });
        aplicar();
      };
      const solta = () => fim(true), desiste = () => fim(false);
      const tecla = (ev) => { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); fim(false); } };
      try { cab.setPointerCapture(e.pointerId); } catch (error) { /* sem captura: segue pelo cabeçalho */ }
      cab.addEventListener("pointermove", mover);
      cab.addEventListener("pointerup", solta);
      cab.addEventListener("pointercancel", desiste);
      doc.addEventListener("keydown", tecla, true);
    }

    // Livre: oito bordas, a oposta fica parada. Fixo: a borda de dentro e, empilhado, a divisão. Só o lado mexido é gravado.
    function redimensionar(id, caixa, b, dx, dy, gravar) {
      const p = P(id), { onde, lado } = pecas.get(id).pn.dataset;
      if (onde !== "livre") {
        if (b === "s") E.divisao[lado] = lim((caixa.a + dy) / win.innerHeight, MIN_PILHA / win.innerHeight, Math.max(0.5, 1 - MIN_PILHA / win.innerHeight));
        else {
          const outras = colunas.filter((c) => !c.ids.includes(id)).reduce((soma, c) => soma + c.l, 0);
          const maximo = onde === "cima" ? win.innerWidth : win.innerWidth - larguraNav() - QUADRO_MIN - outras;
          Object.assign(p, { lf: Math.round(lim(caixa.l + (lado === "dir" ? -dx : dx), MIN_L, Math.max(MIN_L, Math.min(MAX_L, maximo)))), lfEm: ++E.seq });
        }
        return aplicar(gravar);
      }
      let { x, y, l, a } = caixa;
      const direita = x + l, baixo = y + a;
      if (b.includes("l")) l = lim(l + dx, MIN_L, Math.max(MIN_L, Math.min(MAX_L, win.innerWidth - x)));
      if (b.includes("o")) { l = lim(l - dx, MIN_L, Math.max(MIN_L, Math.min(MAX_L, direita))); x = direita - l; }
      if (b.includes("s")) a = lim(a + dy, MIN_A, Math.max(MIN_A, win.innerHeight - y));
      if (b.includes("n")) { a = lim(a - dy, MIN_A, Math.max(MIN_A, baixo)); y = baixo - a; }
      if (p.x === null) Object.assign(p, { x: caixa.x, y: caixa.y });
      if (/[lo]/.test(b)) Object.assign(p, { x: Math.round(x), l: Math.round(l) });
      if (/[sn]/.test(b)) Object.assign(p, { y: Math.round(y), a: Math.round(a) });
      aplicar(gravar);
    }

    function puxarBorda(id, borda) {
      const { b } = borda.dataset;
      borda.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        const caixa = { ...caixas[id] };
        const mover = (ev) => redimensionar(id, caixa, b, ev.clientX - e.clientX, ev.clientY - e.clientY, false);
        const soltar = () => {
          borda.classList.remove("ativa");
          borda.removeEventListener("pointermove", mover);
          borda.removeEventListener("pointerup", soltar);
          borda.removeEventListener("pointercancel", soltar);
          salvar();
        };
        try { borda.setPointerCapture(e.pointerId); } catch (error) { /* sem captura: segue pela borda */ }
        borda.classList.add("ativa");
        borda.addEventListener("pointermove", mover);
        borda.addEventListener("pointerup", soltar);
        borda.addEventListener("pointercancel", soltar);
      });
      borda.addEventListener("keydown", (e) => {
        const direcao = SETAS[e.key], passo = e.shiftKey ? 80 : 16;
        if (!direcao) return;
        e.preventDefault();
        redimensionar(id, caixas[id], b, direcao[0] * passo, direcao[1] * passo, true);
        dizer(`${Math.round(caixas[id].l)} por ${Math.round(caixas[id].a)}`);
      });
    }

    // "\" oculta tudo ou traz de volta; F6 passa o foco entre os painéis e o Quadro.
    doc.addEventListener("keydown", (e) => {
      if (e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey) return;
      if (porJanela() || e.target.closest?.(CAMPO)) return;
      if (e.key === "\\") { e.preventDefault(); return tudo(true); }  // vale com o card aberto: o botão está por cima dele
      if (porCima()) return;
      const ids = [...pecas.keys()].filter((id) => aVista().includes(id));
      if (e.key !== "F6" || !ids.length) return;
      e.preventDefault();
      const paradas = [area.querySelector("main"), ...ids.map((id) => pecas.get(id).alca)];
      const agora = 1 + ids.findIndex((id) => pecas.get(id).pn.contains(doc.activeElement));
      paradas[(agora + (e.shiftKey ? -1 : 1) + paradas.length) % paradas.length]?.focus();
    });
    let quadro = 0;
    const reajustar = () => { cancelAnimationFrame(quadro); quadro = requestAnimationFrame(() => aplicar(false)); };
    win.addEventListener("resize", reajustar);
    new ResizeObserver(reajustar).observe(nav);  // a navegação compactada ou aberta muda o espaço dos fixos
    // O trilho chega depois do Quadro, some quando tudo cabe e é trocado a cada desenho: só refaz se o limite mudou.
    let visto = chao(), fundo = base();
    const conteudo = area.querySelector(".conteudo") || area;
    const olhar = new win.ResizeObserver(() => {
      if (chao() !== visto) { visto = chao(); reajustar(); }
      if (base() !== fundo) { fundo = base(); avisar(); }
    });
    const seguirTrilho = () => { olhar.disconnect(); olhar.observe(conteudo); if (trilho()) olhar.observe(trilho()); };
    new win.MutationObserver(seguirTrilho).observe(conteudo, { childList: true });
    seguirTrilho();
    win.addEventListener("mesa:abrir", (e) => {
      const { id, foco, de, teclado } = e.detail || {};
      if (!pecas.has(id)) return;
      abrir(id, { de, foco: teclado });
      if (foco) pecas.get(id).conteudo.aoFocar?.(foco);
    });

    return { painel, aplicar, abrir, fechar, alternar, tudo, definirModo, soltar, padrao, dizer, lista };
  }

  // Trocar --------------------------------------------------------------------------------------------------------------
  // Peça única dos painéis: `trocar(botao, itens, aoEscolher)`, item { chave, icone, marca, nome, detalhe? }. O mouse abre
  // em 120 ms e fecha 400 ms depois de sair; o clique prende. Quem espera a pessoa leva a pausa laranja.
  function criarTroca(raiz, ouvir = (alvo, tipo, funcao, captura) => raiz.ownerDocument.addEventListener(tipo, funcao, captura)) {
    const janela = () => raiz.ownerDocument.defaultView, caixa = h("div", { class: "pn-troca", role: "menu", "aria-label": "Trocar", hidden: true });
    let dono = null, preso = false, escolhe = null;
    const abrindo = relogioDe(), fechando = relogioDe();
    raiz.append(caixa);

    function trocar(botao, itens, aoEscolher, { foco = false, prender = false } = {}) {
      fechando.parar();
      abrindo.parar();  // o clique chega antes do tempo de espera do mouse: ele não pode remontar o menu
      dono?.setAttribute("aria-expanded", "false");
      [dono, preso, escolhe] = [botao, prender, aoEscolher];
      caixa.classList.toggle("com-detalhe", itens.some((item) => item.detalhe));
      fill(caixa, itens.map((item) => h("button", { type: "button", role: "menuitemradio", tabindex: "-1", "aria-checked": String(Boolean(item.atual)), "data-troca": item.chave },
        item.icone, h("span", {}, item.nome, item.marca ? h("span", { class: "sr-only" }, ", " + item.marca) : null), item.detalhe ? h("small", {}, item.detalhe) : null)));
      caixa.hidden = false;
      const base = raiz.getBoundingClientRect(), bloco = (botao.closest("[data-troca-largura]") || raiz).getBoundingClientRect(), alvo = botao.getBoundingClientRect();
      caixa.style.left = bloco.left - base.left + "px";
      caixa.style.width = bloco.width + "px";
      const abaixo = alvo.bottom - base.top, acima = alvo.top - base.top;
      caixa.style.top = (abaixo + caixa.offsetHeight > base.height && acima > caixa.offsetHeight ? acima - caixa.offsetHeight : lim(abaixo, 0, Math.max(0, base.height - caixa.offsetHeight))) + "px";
      botao.setAttribute("aria-expanded", "true");
      if (foco) (caixa.querySelector('[aria-checked="true"]') || caixa.firstChild)?.focus();
    }
    function fechar(devolver) {
      abrindo.parar();
      fechando.parar();
      if (caixa.hidden) return false;
      caixa.hidden = true;
      dono.setAttribute("aria-expanded", "false");
      if (devolver) dono.focus({ preventScroll: true });
      dono = null;
      return true;
    }
    raiz.addEventListener("pointerover", (e) => { if (e.pointerType !== "touch" && caixa.contains(e.target)) fechando.parar(); });
    raiz.addEventListener("pointerout", (e) => {
      if (e.pointerType === "touch" || preso || !e.target.closest(".pn-troca, [data-trocar]") || e.relatedTarget?.closest?.(".pn-troca, [data-trocar]")) return;
      abrindo.parar();
      fechando.em(janela(), fechar, 400);
    });
    caixa.addEventListener("click", (e) => {
      const chave = e.target.closest("[data-troca]")?.dataset.troca, escolher = escolhe;
      if (chave !== undefined) { fechar(); escolher(chave); }
    });
    caixa.addEventListener("keydown", (e) => {
      const itens = [...caixa.children], i = itens.indexOf(raiz.ownerDocument.activeElement), n = itens.filter((item) => item.offsetTop === itens[0].offsetTop).length;
      const vai = { ArrowDown: i + n, ArrowUp: i - n, ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: itens.length - 1 }[e.key];
      if (vai !== undefined) { e.preventDefault(); itens[lim(vai, 0, itens.length - 1)].focus(); }
      if (e.key === "Tab") fechar();
    });
    ouvir("documento", "pointerdown", (e) => { if (!e.target.closest?.(".pn-troca, [data-trocar]")) fechar(); }, true);
    return { trocar, fechar, aberta: () => !caixa.hidden, dono: () => dono, prender: () => { preso = true; }, presa: () => preso, focar: () => (caixa.querySelector('[aria-checked="true"]') || caixa.firstChild)?.focus(),
      espiar(abre) { fechando.parar(); abrindo.parar(); if (caixa.hidden) abrindo.em(janela(), abre, 120); } };
  }

  // Agentes -------------------------------------------------------------------------------------------------------------
  // Só a lista, com os dados da tela Agentes (`loadTeam`, `teamModel`, `teamAccounts`): nada novo no servidor.
  // As seções que rolam, de cima para baixo. "Parados" não entra: tem lugar fixo, embaixo.
  const SECOES = { pre: "Precisam de você", trab: "Trabalhando", outros: "Outros agentes", con: "Conversas entre agentes", orq: "Orquestradores" };
  const ORDEM = Object.keys(SECOES);
  const BAIXA = 320, RELER = 45000, CURTAS = { dados: "/api/tela-agentes", esperas: "/api/tela-agentes/esperas", conversas: "/api/tela-agentes/conversas" };
  // Desenhos dos cargos, em 24 por 24. O primeiro nome que aparece no cargo escolhe; sem nenhum, Desenvolvedor.
  const CARGOS = [
    ["sem dono", '<path d="M9 6.4V4h6v6h-2.4M9 9v1h1M14 14H8l-2 6h12l-1-3M4 4l16 16"/>'],  // ninguém: a pessoa, riscada
    ["analista", '<path d="M3 3.5h18v13.5h-9l-5 4v-4H3zM8 13.5v-3M12 13.5V7M16 13.5V9"/>'],
    ["conferente", '<path d="M2.5 4h5v16h-5zM7.5 7h5v13h-5zM14.5 6l4-1 3.5 14-4 1zM2.5 8h5M7.5 16h5"/>'],
    ["critico", '<path d="M12 4v16M8 20h8M5 7h14M5 7l-3 7h6zM19 7l-3 7h6z"/>'],
    ["desenhista", '<path d="M12 3a9 9 0 1 0 0 18c1.3 0 2-.8 2-1.8 0-1-1-1.4-1-2.4s.8-1.8 1.8-1.8H17c2.2 0 4-1.7 4-4C21 6.5 17 3 12 3z"/><circle class="cheio" cx="7.5" cy="12" r="1.35"/><circle class="cheio" cx="9.5" cy="7.8" r="1.35"/><circle class="cheio" cx="14.5" cy="7.5" r="1.35"/>'],
    ["pesquisador", '<circle cx="14" cy="10" r="6"/><path d="M9.7 14.3L4 20"/>'],
    ["provador", '<g transform="rotate(45 12 12)"><path d="M7.5 3h9M8.5 3v14.5a3.5 3.5 0 0 0 7 0V3"/><path class="cheio" d="M8.5 12h7v5.5a3.5 3.5 0 0 1-7 0z"/></g>'],
    ["revisor", '<path d="M2 12.5l5 5L18 6.5M13 16l1.5 1.5L22 10"/>'],
    ["cliente", '<path class="cheio" d="M9.5 9.5l11.5 4.3-5 2.2-2.2 5z"/><path d="M9.5 9.5l11.5 4.3-5 2.2-2.2 5zM8.5 5.3V2.5M5.3 8.5H2.5M5.8 5.8L3.8 3.8M12.3 5.8l1.6-1.9M5.8 12.3l-1.9 1.6"/>'],
    ["coordenador", '<path d="M4 5h16v16H4z"/><path class="cheio" d="M8.5 2.5h7V7h-7z"/><path d="M8 17.5l7.8-7.2M10.8 10h5.2v5.2"/>'],
    ["desenvolvedor", '<path d="M5 16V5h14v11M2.5 16h19l-1 3.5h-17z"/>'],
  ];
  const FRENTES = {  // frentes com desenho próprio aqui; as outras usam o da tela Agentes
    comite: "M12 3.5a2.5 2.5 0 1 0 0 5a2.5 2.5 0 1 0 0-5zM4.5 6a2 2 0 1 0 0 4a2 2 0 1 0 0-4zM19.5 6a2 2 0 1 0 0 4a2 2 0 1 0 0-4zM3 13h18v3.5H3zM6 16.5V21M18 16.5V21",
    projetos: "M7 7l-4 5 4 5M17 7l4 5-4 5M14 5l-4 14",
  };
  const NEUTRO = '<path d="M8 8a4 4 0 1 0 8 0a4 4 0 1 0-8 0zM4.5 20.5v-1a7.5 7.5 0 0 1 15 0v1"/>';  // uma pessoa: o subagente sem cargo conhecido
  const semAcento = (texto) => texto.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

  function cargo(nome, cor, vivo) {
    const texto = semAcento(nome), desenho = (CARGOS.find(([chave]) => texto.includes(chave)) || (texto.includes("subagente") ? [null, NEUTRO] : CARGOS.at(-1)))[1];
    const marca = h("span", { class: "ap-cargo" + (vivo ? " vivo" : ""), "aria-hidden": "true", ...frontColor({ cor }) });
    marca.innerHTML = `<svg viewBox="0 0 24 24">${desenho}</svg>`;
    return marca;
  }
  // Só o desenho da frente, em 24 por 24, para pôr dentro do balão ou da folha.
  const desenhoDe = (face) => { const nome = docSlug(shortFront(face.nome || "")); return FRENTES[nome] ? `<path d="${FRENTES[nome]}"/>` : agentIcon(face, 24).querySelector("svg").innerHTML; };

  // Balão (Decisões) e folha (Mapa) com o desenho da frente dentro: contorno, ponta e dobra num SVG só. Alguns desenhos não
  // têm o peso no meio da grade: CENTRO diz [x, y, escala] deles.
  const CENTRO = { orquestrador: [12, 11.5, 1], metricas: [12.3, 12, 1.03], tasks: [12, 12, 1.05], design: [12, 12, 1.06], rotinas: [12, 12, 1.04], ia: [12, 12, 0.95], "fluxo-git": [12, 12, 0.98] };
  const MOLDE = {
    balao: { caixa: "0 0 40 40", x: 20, y: 16.5, s: 0.9, d: "M12 2H28A10 10 0 0 1 38 12V21A10 10 0 0 1 28 31H17.8C16.4 31 15.1 31.5 14 32.4L8.7 36.9C7.4 38 5.5 37.1 5.5 35.4V31.6C5.5 30.5 5.2 29.7 4.5 28.8C2.9 26.7 2 24 2 21V12A10 10 0 0 1 12 2Z" },
    folha: { caixa: "0 0 40 32", x: 18.2, y: 16.6, s: 0.86, d: "M6.5 1.5H28.5L38.5 11.5V26A4.5 4.5 0 0 1 34 30.5H6.5A4.5 4.5 0 0 1 2 26V6A4.5 4.5 0 0 1 6.5 1.5Z", dobra: "M28.5 1.5V8.5A3 3 0 0 0 31.5 11.5H38.5Z" },
  };
  function forma(tipo, face, largura = 40) {
    const m = MOLDE[tipo], [cx, cy, k] = CENTRO[face.papel === "orquestrador" ? "orquestrador" : docSlug(shortFront(face.nome || ""))] || [12, 12, 1], s = m.s * k, px = 40 / largura;
    const contorno = Math.max(1.75, 1.4 * px).toFixed(2), traco = (Math.max(1.7, 1.35 * px) / s).toFixed(2);  // abaixo de 32 px o traço não afina
    const marca = h("span", { class: "pn-forma " + tipo, "aria-hidden": "true", style: `--l:${largura}px`, ...(face.papel === "coordenador" && face.cor ? frontColor(face) : {}) });
    marca.innerHTML = `<svg viewBox="${m.caixa}"><g class="corpo" stroke-width="${contorno}"><path d="${m.d}"/>${m.dobra ? `<path class="dobra" d="${m.dobra}"/>` : ""}</g><g class="desenho" stroke-width="${traco}" transform="translate(${m.x} ${m.y}) scale(${s.toFixed(4)}) translate(${-cx} ${-cy})">${desenhoDe(face)}</g></svg>`;
    return marca;
  }
  function icone(entrada, lado, { luz = true } = {}) {
    const espera = entrada.waits.length > 0, estado = espera ? "acesa" : luz && itself(entrada.person) ? "gira" : "";
    const marca = agentIcon(entrada.face, lado, estado);
    const desenho = FRENTES[docSlug(shortFront(entrada.face.nome))];
    if (desenho) marca.querySelector("svg").innerHTML = `<path d="${desenho}"/>`;
    return h("span", { class: "ap-ic" }, marca, espera ? h("i", { class: "ap-pausa" }) : selo(entrada.interrompido));
  }
  const seta = () => h("span", { class: "ap-seta", "aria-hidden": "true" });
  // "3 dias" ao lado do nome; "há 3 dias" em frase.
  const tempo = (ts) => agentAgo(ts).replace(/^há /, "").replace(/^(\d+) d$/, (_, dias) => `${dias} ${dias === "1" ? "dia" : "dias"}`);
  const ha = (ts) => { const texto = tempo(ts); return !texto || texto === "agora" ? texto : "há " + texto; };
  // O chat que parou no meio do trabalho: `interrompido` {em, motivo, volta}. Depois de um dia fica só o texto.
  const inter = (pessoa) => (pessoa && !pessoa.turno && pessoa.interrompido) || null;
  // Em que o coordenador parado estava: só o card dele. Sem card, o texto seria o de quem ainda trabalha na equipe.
  const estava = (entrada) => (entrada.interrompido && !entrada.work.card ? "" : entrada.work.texto);
  const recente = (parada) => Boolean(parada) && Date.now() - Date.parse(parada.em) <= 86400000;
  const volta = (quando) => {
    const em = new Date(quando);
    if (!quando || !(em > Date.now())) return "";
    const dia = em.toDateString() === new Date().toDateString() ? "" : em.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" }) + " ";
    return `, volta ${dia}às ` + em.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  };
  const motivo = (parada) => ({ pessoa: "você parou", limite: "limite de uso" + volta(parada.volta), erro: "deu erro", fechou: "o programa fechou" })[parada.motivo] || "";
  const quandoParou = (parada) => ["interrompido " + ha(parada.em), motivo(parada)].filter(Boolean).join(" · ");
  const selo = (parada) => (recente(parada) ? h("i", { class: "ap-selo" }) : null);
  const textoParou = (parada) => h("small", { class: "ap-parada" + (recente(parada) ? "" : " velha") }, "interrompido " + ha(parada.em), motivo(parada) ? [" · ", h("span", {}, motivo(parada))] : null);
  const ponto = (estado) => h("span", { class: "agt-ponto", "data-situacao": estado });
  const grau = (usado) => (usado >= 95 ? "critico" : usado >= 80 ? "alerta" : "");
  const curta = (conta) => conta.replace(/^Claude (da )?/, "").replace(/^./, (letra) => letra.toUpperCase());
  // A ordem guardada vale para o que ainda existe; o que ela não conhece entra no fim. A de fábrica do arranjo antigo não é escolha.
  const lerOrdem = () => {
    const guardada = pref("agentes.ordem", ""), lida = guardada === "trab,pre,par,con,orq" ? [] : [...new Set(guardada.split(",").filter((id) => ORDEM.includes(id)))];
    return [...lida, ...ORDEM.filter((id) => !lida.includes(id))];
  };

  const lerAbertas = () => {
    let lido = {};
    try { lido = JSON.parse(pref("agentes.abertas", "{}")) || {}; } catch (erro) { /* preferência estragada: nada aberto */ }
    const lista = (valor) => (Array.isArray(valor) ? valor.filter((chave) => typeof chave === "string") : []);
    return { abertas: lista(lido.abertas), fechadas: new Set(lista(lido.fechadas)) };
  };

  function painelAgentes(no, { dizer, ouvir = ouvirDe(no), naAba = () => {} }) {
    let doc = no.ownerDocument, win = doc.defaultView;  // mudam com o painel na janela própria
    const ui = { ...lerAbertas(), sozinha: null, planos: new Map(), todos: new Set(), vendo: new Set(), feitas: new Map(), vistas: new Map(), conversas: false, todas: false, outros: false, orqs: false, parados: false, uso: false, longe: false, ordem: lerOrdem() };
    const campo = h("input", { type: "search", placeholder: "Buscar em agentes…", "aria-label": "Buscar em agentes", autocomplete: "off" });
    const busca = h("div", { class: "ap-busca", hidden: true }, campo), rola = h("div", { class: "ap-rola", tabindex: "-1" }), uso = h("div", { class: "ap-uso" });
    const dica = h("div", { class: "ap-dica", role: "tooltip", hidden: true }), raiz = h("div", { class: "ap" }, busca, rola, uso, dica);
    const lupa = h("button", { type: "button", class: "pn-bt", title: "Buscar (/)", "aria-label": "Buscar em agentes", "aria-expanded": "false" });
    lupa.innerHTML = svg('<circle cx="7" cy="7" r="4.2"/><path d="M10.2 10.2 13.5 13.5"/>');
    no.append(raiz);
    let visivel = false, espera = 1000, lida = 0, modelo = null, desenhada = 0, arraste = null;
    const releitura = relogioDe(), espiando = relogioDe();

    // Leitura: a mesma da tela Agentes, só com o painel à vista e a aba na frente.
    async function ler() {
      releitura.parar();
      if (!visivel || doc.hidden) return;
      lida = Date.now();
      const leitura = loadTeam();
      desenhar();
      await leitura.primeira;
      desenhar();
      agendar();
      await leitura.tudo;
      desenhar();
      lerConcluidas();
    }
    // O servidor devolve o guardado e relê por trás (`atualizando`): o `retries` do app.js diz o que ainda falta. Só isso é pedido
    // de novo, em 2 s e com espera crescente. Na tela Agentes é ela que pede.
    const atrasadas = () => Object.keys(CURTAS).filter((parte) => retries[CURTAS[parte]]);
    function agendar() {
      releitura.parar();
      if (!visivel || doc.hidden) return;
      const falta = atrasadas().length > 0;
      espera = falta ? Math.min(espera * 2, RELER) : 1000;
      // Uma parte que não vem não segura as outras: a leitura inteira continua a cada 45 s. O relógio da janela à vista não atrasa.
      releitura.em(win, () => (falta && Date.now() - lida < RELER ? completar : reler)(), falta ? espera : RELER);
    }
    async function completar() {
      if (!visivel || doc.hidden) return;
      const anotar = (grupo, parte, valor) => { app.equipe[grupo] = { ...app.equipe[grupo], [parte]: valor }; };
      if (currentView() !== "agentes" || document.hidden) await Promise.all(atrasadas().map((parte) => screenRead(CURTAS[parte], (lido) => { app.equipe[parte] = parte === "dados" ? lido : lido[parte]; },
        (falhou, em) => { anotar("falhas", parte, falhou); if (em) anotar("lidos", parte, em); }).catch(() => {})));
      desenhar();
      agendar();
    }
    function reler() {
      if (app.equipe && !app.equipe.andando) app.equipe.em = 0;
      ler();
    }
    ouvir("documento", "visibilitychange", () => { if (!doc.hidden) reler(); });

    // O modelo da tela Agentes, com a busca e as conversas deste painel no lugar das da tela.
    function montarModelo(leitura) {
      const antes = [app.busca, app.equipeConversas];
      [app.busca, app.equipeConversas] = [campo.value, ui.todas];
      let m;
      try { m = teamModel(leitura.dados, leitura.esperas, leitura); } finally { [app.busca, app.equipeConversas] = antes; }
      const chefes = m.bosses.map((chefe) => ({ ...chefe, face: { ...chefe.face, nome: teamBoss(chefe.face.nome.replace(/^[$%]?\d+ · /, "")) }, item: { desenvolvedores: [], agente: chefe.person, fila: [], filas_livres: [] }, developers: [], work: personWork(chefe.person),
        working: Boolean(chefe.person.turno && !chefe.person.fora), workingSince: chefe.person.desde, since: chefe.waits[0]?.em || chefe.person.ultimo, shown: !m.text || chefe.face.nome.toLowerCase().includes(m.text) }));
      const vistos = (lista) => lista.filter((entrada) => entrada.shown), coordenadores = m.everyone.filter((entrada) => entrada.item);
      for (const entrada of m.text ? coordenadores : []) entrada.shown ||= [...abertosDe(entrada.item).map(teamCard), ...(entrada.item.planos || []).map((plano) => plano.titulo)].join(" ").toLowerCase().includes(m.text);
      for (const entrada of [...chefes, ...m.everyone]) entrada.interrompido = inter(entrada.person);
      const primeiro = (lista) => [...lista].sort((a, b) => recente(b.interrompido) - recente(a.interrompido));
      return { texto: m.text, esperas: leitura.esperas, chefes, falas: m.talks, total: m.total, todos: new Map([...chefes, ...coordenadores].map((entrada) => [entrada.key, entrada])), avulsos: m.everyone,
        trab: vistos([...chefes.filter((chefe) => chefe.working), ...m.trabalhando]),
        pre: vistos([...chefes.filter((chefe) => chefe.waits.length), ...m.precisa]).sort((a, b) => Date.parse(a.waits[0].em) - Date.parse(b.waits[0].em)),
        par: primeiro(vistos(m.parado)), outros: vistos(m.outro), orq: vistos(chefes.filter((chefe) => !chefe.working && !chefe.waits.length)) };
    }

    // Peças
    const pede = (pessoa) => modelo.esperas.some((espera) => espera.agente === pessoa.referencia && clearWait(espera));  // a regra da seção
    const equipeDe = ({ item }) => item.desenvolvedores.filter((pessoa) => pessoa.turno || pessoa.fila?.length || pede(pessoa) || recente(inter(pessoa)));
    // Cada card aberto do coordenador, uma vez, na ordem dos planos: as filas, os que estão com alguém e os que falta pôr num plano.
    let abertos = new Map();  // vale por um desenho
    function abertosDe(item) {
      if (abertos.has(item)) return abertos.get(item);
      const ordem = new Map((item.planos || []).map((plano, i) => [plano.chave, i])), lugar = (card) => ordem.get(card.plano) ?? ordem.size, unicos = new Map();
      for (const card of [...looseQueues(item).flatMap((plano) => plano.fila), ...item.desenvolvedores.flatMap((pessoa) => pessoa.fila || []), ...(item.avulsos || []), ...(item.decidir || []),
        ...[item.agente, ...item.desenvolvedores].flatMap((pessoa) => (pessoa?.ajudantes || []).flatMap((ajuda) => ajuda.cards || []))]) {
        const antes = unicos.get(card.id);
        unicos.set(card.id, antes ? { ...card, ...antes, fazendo: antes.fazendo || card.fazendo } : card);
      }
      abertos.set(item, [...unicos.values()].sort((a, b) => lugar(a) - lugar(b)));
      return abertos.get(item);
    }
    const quantosCards = (total) => `${total} ${total === 1 ? "card aberto" : "cards abertos"}`;
    function resumo(item) {
      const { total, etapas } = teamTotal(item, abertosDe(item));
      return total ? `${quantosCards(total)}: ${etapas.map(([, texto]) => texto).join(", ")}` : "";
    }
    // O total do coordenador, ao lado do nome.
    function soma(item) {
      const total = item ? abertosDe(item).length : 0;
      return total ? h("small", { class: "ap-soma" }, quantosCards(total)) : null;
    }
    const BALAO = '<path d="M2.5 3.5h11v7h-6L4 13.5v-3H2.5z"/>';
    function chatDe(link, quem, forte) {
      if (!link) return null;
      const a = h("a", { class: "ap-chat" + (forte ? " forte" : ""), href: link, title: "Abrir o chat", "aria-label": "Abrir o chat de " + quem });
      a.innerHTML = svg(BALAO);
      a.append(h("span", {}, "Abrir o chat"));
      return a;
    }
    const chat = (link, nome, classe = "botao pequeno") => (link ? h("a", { class: classe, href: link }, "Abrir o chat", h("span", { class: "sr-only" }, " de " + nome)) : null);

    // Uma pessoa da equipe: quem é, a situação, os cards em que está (`com`) e o que fica no apontar.
    const FAZER = { Desenvolvedor: "Programando", Revisor: "Revisando" };  // o que cada cargo faz; nos outros, "Trabalhando"
    const fazendo = (nome, desde) => [FAZER[nome] || "Trabalhando", ha(desde)].filter(Boolean).join(" ");
    function alguem(entrada, pessoa) {
      const [nome, ...area] = teamRole(pessoa).split(" · "), turno = Boolean(pessoa.turno), feito = turno && personWork(pessoa).texto, espera = pede(pessoa);
      const parada = inter(pessoa), ativo = turno || espera || recente(parada), fila = pessoa.fila || [], atual = pessoa.card || fila.find((card) => card.fazendo);
      const com = ativo ? [atual, ...(pessoa.ajudantes || []).flatMap((ajuda) => ajuda.cards || [])].filter(Boolean).map((card) => card.id) : [];
      const estado = espera ? "" : turno ? fazendo(nome, pessoa.desde) : parada ? "" : pessoa.ultimo ? "Parado " + ha(pessoa.ultimo) : "";
      return { chave: "p" + pessoa.referencia, nome, codigo: personRef(pessoa), desenho: teamRole(pessoa), turno, pede: espera, ativo, com, desde: pessoa.ultimo, cards: fila, link: pessoa.link,
        nota: turno && !com.length && nome === "Desenvolvedor" ? "Sem card" : "", area: area.join(" · "), sub: estado, parada, quem: nome + " " + personRef(pessoa), ref: pessoa.referencia,
        dica: [feito, ...(pessoa.ajudantes || []).map((ajuda) => helperRole(ajuda) + ": " + (ajuda.descricao || "sem descrição do trabalho"))].filter(Boolean).join("\n") };
    }
    const marcaDele = (entrada, gente) => h("span", { class: "ap-marca" }, cargo(gente.desenho, entrada.face.cor, gente.turno), gente.pede ? h("i", { class: "ap-pausa" }) : selo(gente.parada));
    const quemE = (gente, curto) => h("span", { class: "ap-quem" }, gente.codigo ? [h("b", { class: "ap-codigo" }, gente.codigo), " "] : null, h("small", {}, gente.nome),
      curto ? null : [gente.area ? h("small", { class: "ap-area", title: gente.area }, gente.area) : null, gente.sub ? h("small", { class: "ap-linha" }, gente.sub) : null, gente.parada ? textoParou(gente.parada) : null],
      h("span", { class: "sr-only" }, gente.turno ? ", trabalhando" : ""));
    // Quem é: o clique abre os detalhes, e o que ele faz agora e os ajudantes aparecem também com o teclado. No cartão, a área vai para a dica.
    function identidade(entrada, gente, onde, curto) {
      const dica = [curto ? gente.area : "", gente.dica].filter(Boolean).join("\n");
      const dentro = [marcaDele(entrada, gente), quemE(gente, curto)];
      if (!gente.ref) return h("span", { class: "ap-eu", "data-dica": dica || null, tabindex: dica ? "0" : null }, dentro);
      return h("button", { type: "button", class: "ap-eu", "data-a": "pessoa", "data-k": entrada.key + "|" + gente.ref, "data-foco": "u" + gente.ref + onde, "data-dica": dica || null, title: dica ? null : "Ver detalhes" }, dentro);
    }

    const ajudante = (ajuda, i) => ({ chave: "aj" + i, nome: helperRole(ajuda), desenho: helperRole(ajuda), turno: true, ativo: true, sub: fazendo(ajuda.cargo, ajuda.desde), nota: helperNote(ajuda), quem: ajuda.descricao || "subagente",
      cards: ajuda.cards || [], com: (ajuda.cards || []).map((card) => card.id), dica: ajuda.descricao || "Sem descrição do trabalho" });
    // O próprio coordenador, só quando o card é dele: com um ajudante no card, quem aparece é o ajudante.
    function proprio({ item: { agente: chefe }, face }) {
      const parada = inter(chefe), espera = Boolean(chefe) && pede(chefe), ativo = itself(chefe) || espera || recente(parada), codigo = (face.papel === "orquestrador" ? "$" : "%") + face.numero, nome = face.papel === "orquestrador" ? "Orquestrador" : "Coordenador";
      return { chave: "chefe", espera: chefe?.referencia, nome, codigo, desenho: "coordenador", quem: nome + " " + codigo, turno: itself(chefe), parada, pede: espera, ativo, desde: chefe?.ultimo, link: chefe?.link, cards: [], com: ativo && chefe?.card ? [chefe.card.id] : [] };
    }

    // O quadro já calcula desde quando o card está na etapa (`coluna_desde`): nada é pedido ao servidor.
    let quadroLido = null, porId = new Map();
    function noQuadro(id) {
      if (quadroLido !== app.estado) [quadroLido, porId] = [app.estado, new Map((app.estado?.tarefas || []).map((task) => [task.id, task]))];
      return porId.get(id) || {};
    }

    // As tarefas por momento. Cada card aberto sai num lugar só: `agora`, `proximos` ou num dos `blocos`, um por plano.
    const TIPOS = ["pede", "int", "faz", "parado", "testes"], VISTOS = 8;
    function momentos(entrada, largo) {
      const { item } = entrada, planos = item.planos || [], conhecidos = new Set(planos.map((plano) => plano.chave));
      const chefe = proprio(entrada), pessoas = item.desenvolvedores.map((pessoa) => alguem(entrada, pessoa)), ajudantes = (item.agente?.ajudantes || []).map(ajudante);
      const visto = new Set(), agora = [], pendentes = [];
      for (const card of abertosDe(item)) {
        const nele = [...pessoas, ...ajudantes].filter((gente) => gente.com.includes(card.id));
        if (!nele.length && chefe.com.includes(card.id)) nele.push(chefe);
        // Sem ninguém nele agora: quem trabalhou no card, quem o tem na fila ou o coordenador dono do plano.
        const donos = nele.length ? nele : [pessoas.filter((gente) => card.quem?.includes(gente.ref)), pessoas.filter((gente) => gente.cards.some((dele) => dele.id === card.id)),
          planos.some((plano) => plano.dono && plano.chave === card.plano) ? [chefe] : []].find((lista) => lista.length) || [];
        const mexe = nele.some((gente) => gente.turno), noCard = noQuadro(card.id);
        const tipo = nele.some((gente) => gente.pede) ? "pede" : card.testes ? "testes" : mexe ? "faz" : card.interrompido || nele.length ? "int" : card.fazendo ? "parado" : null;
        if (!tipo) { pendentes.push({ card, donos }); continue; }
        const parada = nele.find((gente) => gente.parada)?.parada, naEtapa = roleOf(noCard.coluna) === (tipo === "testes" ? "validacao" : "ativo") ? noCard.coluna_desde : "";
        const desde = tipo === "int" ? parada?.em || noCard.interrompido : tipo === "parado" ? donos.some((gente) => gente.turno) ? "" : donos.map((gente) => gente.desde || "").sort().at(-1) : naEtapa;
        // Fora do card, o que a pessoa faz agora é de outro: o rosto fica sem sinal.
        agora.push({ card, tipo, parada, desde, donos: nele.length ? donos : donos.map((gente) => ({ ...gente, turno: false, pede: false, parada: null })) });
        for (const gente of nele) visto.add(gente.chave);
      }
      const hora = (um) => Date.parse(um.desde) || Infinity;
      agora.sort((a, b) => TIPOS.indexOf(a.tipo) - TIPOS.indexOf(b.tipo) || (hora(a) === hora(b) ? (a.card.numero || 0) - (b.card.numero || 0) : hora(a) - hora(b)));
      const proximos = pendentes.filter(({ card }) => !card.espera).slice(0, largo ? 8 : 3), depois = pendentes.filter((um) => !proximos.includes(um));
      const blocos = [...planos.map((plano) => ({ chave: plano.chave, titulo: nomeDoPlano(plano), lista: depois.filter(({ card }) => card.plano === plano.chave) })),
        { chave: "", titulo: "Sem plano", lista: depois.filter(({ card }) => !conhecidos.has(card.plano)) }].filter((bloco) => bloco.lista.length);
      const soltos = [...pessoas, ...ajudantes].filter((gente) => gente.ativo && !visto.has(gente.chave));
      // O chat aparece uma vez por pessoa: na linha dela ou no primeiro cartão.
      const comChat = new Set(soltos.map((gente) => gente.chave));
      for (const um of agora.length || soltos.length ? agora : proximos.slice(0, 1)) um.chats = um.donos.filter((gente) => !comChat.has(gente.chave) && comChat.add(gente.chave)).map((gente) => gente.chave);
      return { agora, proximos, depois, blocos, soltos };
    }
    const nomeDoPlano = (plano) => (!plano ? "Sem plano" : plano.titulo || (plano.chave === "1" ? "Fila do coordenador" : "Fila"));

    const etiqueta = (texto) => h("span", { class: "ap-tag" }, texto);
    const momento = (chave, nome, conta, ...dentro) => h("section", { class: "ap-momento ap-parte", "data-chave": chave }, h("h4", {}, nome, conta ? h("small", {}, conta) : null), dentro);
    const numeroDe = (card) => (card.numero ? h("small", { class: "ap-num" }, "@" + card.numero) : null);
    const nomes = (donos) => (donos.length ? [...new Set(donos.map((gente) => gente.codigo || "subagente"))].join(", ") : "sem dono");

    function etapaDe(entrada, { card, donos, tipo, parada, desde }) {
      if (tipo === "pede") {
        const quem = donos.find((gente) => gente.pede);
        return h("button", { type: "button", class: "ap-estado", "data-e": tipo, "data-a": "espera", "data-k": entrada.key + "|" + (quem.ref || quem.espera), "data-foco": "e" + card.id, title: "Ver a pergunta" }, "Precisa de você");
      }
      const nome = { faz: "Fazendo", int: "Interrompido", parado: donos.length ? "Parado" : "Em andamento, sem dono", testes: !card.etapa || card.etapa === "Testes" ? "Em testes" : card.etapa }[tipo];
      return [h("span", { class: "ap-estado", "data-e": tipo }, h("i"), [nome, ha(desde)].filter(Boolean).join(" ")), tipo === "int" && parada && motivo(parada) ? h("small", {}, motivo(parada)) : null];
    }
    // O cartão inteiro abre o card; quem faz, a pergunta e o chat ficam por cima. `pe` é o que vai na linha de baixo.
    function cartao(entrada, { card, donos, chats = [], tipo }, pe, ordem) {
      return [h("button", { type: "button", class: "ap-tarefa ap-abre", "data-a": "card", "data-k": card.id, "data-foco": "card" + card.id, title: card.etapa || null, "aria-label": `Abrir ${card.numero ? "@" + card.numero + ": " : ""}${card.titulo}` }),
        (donos.length ? donos : [null]).map((gente, i) => h("span", { class: "ap-cabeca", "data-chave": gente?.chave || "sem" }, ordem && !i ? h("span", { class: "ap-ordem" }, ordem) : null,
          gente ? identidade(entrada, tipo ? gente : { ...gente, turno: false, pede: false, parada: null }, card.id, true) : [cargo("sem dono", ""), h("small", {}, "sem dono")], gente && chats.includes(gente.chave) ? chatDe(gente.link, gente.quem, recente(gente.parada)) : null)),
        h("span", { class: "ap-titulo-do-card" }, card.titulo),
        h("span", { class: "ap-pe" }, pe, donos.some((gente) => gente.nota === "Registro pendente") ? etiqueta("Registro pendente") : null, numeroDe(card))];
    }
    const solto = (entrada, gente) => h("li", { class: "ap-solto", "data-chave": gente.chave }, identidade(entrada, gente, "solto"),
      gente.pede ? h("button", { type: "button", class: "ap-estado", "data-e": "pede", "data-a": "espera", "data-k": entrada.key + "|" + gente.ref, "data-foco": "e" + gente.chave, title: "Ver a pergunta" }, "Precisa de você") : null,
      gente.nota ? etiqueta(gente.nota) : null, chatDe(gente.link, gente.quem, recente(gente.parada)));
    // Uma linha da fila: a ordem, só nos próximos, o título e, à direita, de quem é e o número.
    const linhaDaFila = (entrada, { card, donos }, ordem) => h("li", { "data-chave": card.id }, h("button", { type: "button", class: "ap-tarefa ap-prox" + (ordem ? " com-ordem" : ""), "data-a": "card", "data-k": card.id, "data-foco": "card" + card.id, title: card.etapa || null },
      ordem ? h("span", { class: "ap-ordem" }, ordem) : null, h("span", { class: "ap-titulo-do-card" }, card.titulo, card.espera ? [" ", etiqueta("Em espera")] : null),
      h("span", { class: "ap-de" + (donos.length ? "" : " ninguem") }, donos.length ? h("span", { class: "ap-rostos" }, donos.slice(0, 2).map((gente) => cargo(gente.desenho, entrada.face.cor))) : cargo("sem dono", ""), h("span", {}, h("span", {}, nomes(donos)), numeroDe(card)))));

    // Um bloco por plano. Aberto, a lista dele entra logo abaixo da linha do bloco; com largura, os primeiros já ficam à vista.
    function porPlano(entrada, blocos, largo) {
      const lidos = new Map((ui.feitas.get(entrada.key)?.dados?.planos || []).map((plano) => [plano.chave, plano]));
      if (ui.planos.has(entrada.key) && !blocos.some((bloco) => bloco.chave === ui.planos.get(entrada.key))) ui.planos.delete(entrada.key);  // ficou sem card: some e fecha
      return h("ul", { class: "ap-planos" + (largo ? " largo" : "") }, blocos.flatMap(({ chave, titulo, lista }) => {
        const k = entrada.key + "|" + chave, aberto = ui.planos.get(entrada.key) === chave, lido = lidos.get(chave), vistos = aberto ? lista : lista.slice(0, 4);
        const botao = h("button", { type: "button", class: "ap-plano", "data-a": "plano", "data-k": k, "data-foco": "pl" + k, "aria-expanded": String(aberto), title: chave ? null : "Falta decidir: pôr em um plano ou deixar para depois" },
          h("span", { class: "ap-plano-nome" }, titulo), h("span", {}, `${lista.length} a fazer`),
          chave ? [h("small", {}, lido ? `${lido.prontas} de ${lido.total} prontas` : ""), h("span", { class: "ap-barra" + (lido ? "" : " lendo"), "aria-hidden": "true" }, h("i", { style: `width:${lido?.total ? Math.round((100 * lido.prontas) / lido.total) : 0}%` }))] : null);
        if (!largo) return [h("li", { class: "ap-parte" + (aberto ? " aberto" : ""), "data-chave": "p" + chave }, botao),
          aberto ? h("li", { class: "ap-lista ap-parte", "data-chave": "l" + chave }, h("h5", {}, titulo, h("small", {}, lista.length)), h("ol", {}, lista.map((um) => linhaDaFila(entrada, um)))) : null];
        return h("li", { class: "ap-parte" + (aberto ? " aberto" : ""), "data-chave": "p" + chave }, botao, h("ol", {}, vistos.map(({ card, donos }) => h("li", { "data-chave": card.id },
          h("button", { type: "button", class: "ap-tarefa ap-prox", "data-a": "card", "data-k": card.id, "data-foco": "card" + card.id, title: card.etapa || null }, h("span", { class: "ap-titulo-do-card" }, card.titulo,
            h("small", {}, [card.numero ? "@" + card.numero : "", donos.length ? nomes(donos) : ""].filter(Boolean).join(" · "), card.espera ? [" ", etiqueta("Em espera")] : null)))))),
          lista.length > 4 ? h("button", { type: "button", class: "ap-alem", "data-a": "plano", "data-k": k, "data-foco": "g" + k, "aria-label": `${aberto ? "Mostrar menos" : "Mais " + (lista.length - 4)} de ${titulo}` }, aberto ? "Mostrar menos" : "Mais " + (lista.length - 4)) : null);
      }));
    }

    // Concluídas: um grupo por pessoa, com os últimos cards. O servidor só é lido quando a pessoa abre.
    const FEITAS = 3, MAIS_FEITAS = 10, FEITAS_VELHAS = 30000;
    function quemFez(grupo) {
      const { tipo, numero, frente } = grupo;
      if (tipo === "subagente") return ["", helperRole(grupo), helperRole(grupo)];
      if (tipo === "sem") return ["", "Sem registro", "sem dono"];
      if (tipo === "orquestrador") return ["$" + numero, "Orquestrador", null];
      if (tipo === "coordenador") return ["%" + numero, "Coordenador", "coordenador"].map((texto, i) => (i === 1 && frente ? texto + " · " + shortFront(frente) : texto));
      if (tipo === "fora") return [personRef(grupo), "Outro chat", null];
      return [personRef(grupo), teamRole(grupo) + (frente ? " · " + shortFront(frente) : ""), teamRole(grupo)];
    }
    function diaDe(em) {
      if (!em) return "sem data";
      const dia = new Date(em), dias = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(em).setHours(0, 0, 0, 0)) / 86400000);
      return dias <= 0 ? "hoje" : dias === 1 ? "ontem" : dia.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
    }
    function feitasDe(entrada) {
      const k = entrada.key, { dados, falhou } = ui.feitas.get(k) || {}, nome = shortFront(entrada.face.nome);
      const falha = falhou ? h("div", { class: "ap-falha", role: "alert", "data-chave": "falha" }, "Não foi possível ler as concluídas. ", h("button", { type: "button", class: "botao pequeno", "data-a": "relerFeitas", "data-k": k, "data-foco": "t" + k }, "Tente de novo")) : null;
      const corpo = !dados ? falhou ? null : h("div", { class: "ap-carrega", "aria-busy": "true", "data-chave": "lendo" }, h("p", { class: "ap-nota", role: "status" }, "Lendo as concluídas…"), Array.from({ length: 3 }, () => h("div", {}, h("i"), h("b"))))
        : !dados.grupos.length ? h("p", { class: "ap-nota", "data-chave": "nada" }, "Nenhuma tarefa concluída por esta equipe ainda.")
          : dados.grupos.map((grupo) => {
            const chave = grupo.tipo + (grupo.referencia || grupo.cargo || ""), kg = k + "|" + chave, limite = ui.vistas.get(kg) || FEITAS, resto = grupo.cards.length - limite;
            const [codigo, quem, desenho] = quemFez(grupo);
            return h("section", { "data-chave": chave }, h("h4", {}, desenho === null ? null : cargo(desenho, grupo.tipo === "sem" ? "" : entrada.face.cor), h("span", {}, codigo ? [h("b", { class: "ap-codigo" }, codigo), " "] : null, quem), h("small", {}, grupo.cards.length),
              limite > FEITAS ? h("button", { type: "button", class: "ap-menos", "data-a": "menosFeitas", "data-k": kg, "data-foco": "f" + kg }, "Mostrar menos") : null),
            h("ol", {}, grupo.cards.slice(0, limite).map((card) => h("li", { "data-chave": card.id }, h("button", { type: "button", class: "ap-tarefa ap-feito", "data-a": "card", "data-k": card.id, "data-foco": "feito" + chave + card.id }, numeroDe(card), h("span", {}, card.titulo), h("small", { title: card.em ? doneText(Date.parse(card.em)) : null }, diaDe(card.em)))))),
            resto > 0 ? h("button", { type: "button", class: "ap-alem", "data-a": "maisFeitas", "data-k": kg, "data-foco": "g" + kg, "aria-label": `Mostrar mais ${quem}: faltam ${resto}` }, "Mostrar mais") : null);
          });
      return h("div", { class: "ap-feitas", "data-chave": "feitas", role: "group", "aria-label": "Concluídas da equipe de " + nome }, falha, corpo);
    }
    // Depois de a lista estar na tela: a conta das concluídas e as prontas de cada plano de quem está aberto.
    function lerConcluidas() {
      if (!visivel || doc.hidden) return;
      for (const { dataset: { frente } } of rola.querySelectorAll(".ap-aberto")) if (modelo.todos.get(frente)?.face.papel === "coordenador") lerFeitas(frente, 120000);
    }
    async function lerFeitas(k, velhas = FEITAS_VELHAS) {
      const antes = ui.feitas.get(k);
      if (antes?.lendo || antes?.dados && !antes.falhou && Date.now() - antes.em < velhas) return;
      ui.feitas.set(k, { ...antes, lendo: true, falhou: false });
      try { ui.feitas.set(k, { dados: await chatRequest("/api/tela-agentes/concluidas/" + encodeURIComponent(modelo.todos.get(k).item.referencia)), em: Date.now() }); }
      catch (erro) { ui.feitas.set(k, { ...antes, lendo: false, falhou: true }); }
      desenhar();
    }

    // O coordenador aberto: o que anda e com quem, os próximos, o resto por plano e o que já foi feito.
    function equipeAberta(entrada) {
      const { key: k, item, face: { papel } } = entrada, largo = desenhada >= 880, { agora, proximos, depois, blocos, soltos } = momentos(entrada, largo);
      const vendo = ui.vendo.has(k), dados = ui.feitas.get(k)?.dados, hoje = new Date().toDateString(), todos = ui.todos.has(k), nada = !agora.length && !soltos.length, primeiro = nada && proximos[0];
      const deHoje = dados && new Set(dados.grupos.flatMap((grupo) => grupo.cards).filter((card) => card.em && new Date(card.em).toDateString() === hoje).map((card) => card.id)).size;
      return [nada ? papel === "orquestrador" ? null : h("p", { class: "ap-nada", "data-chave": "nada" }, "Nenhum card em andamento") : momento("agora", "Agora", agora.length,
        agora.length ? h("ul", { class: "ap-cartoes" + (largo ? " largo" : "") }, (todos ? agora : agora.slice(0, VISTOS)).map((um) => h("li", { class: "ap-cartao", "data-chave": um.card.id, "data-e": um.tipo }, cartao(entrada, um, etapaDe(entrada, um))))) : null,
        agora.length > VISTOS ? h("button", { type: "button", class: "ap-alem", "data-a": "todos", "data-k": k, "data-foco": "n" + k, "aria-expanded": String(todos) }, todos ? "Mostrar menos" : "Mais " + (agora.length - VISTOS)) : null,
        soltos.length ? h("ul", { class: "ap-soltos" }, soltos.map((gente) => solto(entrada, gente))) : null),
      proximos.length ? momento("seguida", "Em seguida", proximos.length,
        primeiro ? h("div", { class: "ap-cartao destaque", "data-chave": primeiro.card.id }, cartao(entrada, primeiro, h("small", {}, nomeDoPlano((item.planos || []).find((plano) => plano.chave === primeiro.card.plano))), "1")) : null,
        proximos.length > 1 || !primeiro ? h("ol", { class: "ap-proximos" + (largo && !primeiro ? " largo" : "") }, proximos.map((um, i) => (um === primeiro ? null : linhaDaFila(entrada, um, i + 1)))) : null) : null,
      depois.length ? momento("depois", "Depois", depois.length, porPlano(entrada, blocos, largo)) : null,
      papel === "coordenador" && (vendo || dados?.total !== 0) ? h("section", { class: "ap-momento ap-parte", "data-chave": "concluidas" }, h("h4", {}, h("button", { type: "button", class: "ap-dobra", "data-a": "feitas", "data-k": k, "data-foco": "s" + k, "aria-expanded": String(vendo) },
        "Concluídas", h("small", {}, dados ? `${deHoje} hoje, ${dados.total} no total` : ""), seta())), vendo ? feitasDe(entrada) : null) : null];
    }

    function aberto(entrada) {
      const { face, person } = entrada, nome = shortFront(face.nome);
      const parada = entrada.interrompido;
      const quando = parada ? textoParou(parada) : entrada.working ? tempo(entrada.workingSince) : person?.ultimo ? "parado " + ha(person.ultimo) : "sem chat neste PC";
      return h("article", { class: "ap-aberto", "data-chave": "b" + entrada.key, "data-frente": entrada.key },
        h("header", {}, h("button", { type: "button", class: "ap-titulo", "data-a": "detalhe", "data-k": entrada.key, "data-foco": "d" + entrada.key, title: "Ver detalhes" }, icone(entrada, 40),
          h("span", { class: "ap-txt" }, h("span", { class: "ap-nome" }, nome, soma(entrada.item)), parada ? quando : h("small", {}, quando))),
          parada ? chat(person?.link, nome, "botao primario pequeno") : null,
          h("button", { type: "button", class: "ap-recolher", "data-a": "abrir", "data-k": entrada.key, "data-foco": "r" + entrada.key, "aria-expanded": "true", "aria-label": "Recolher " + nome, title: "Recolher" }, seta())),
        !entrada.working && entrada.waits?.length ? pergunteiro(entrada, h("span", { class: "ap-curta" }, teamAsked(entrada.waits[0]))) : null,
        estava(entrada) && parada ? h("p", { class: "ap-faz" }, "Estava em: ", estava(entrada)) : null,
        h("div", { class: "ap-equipe" }, equipeAberta(entrada)));
    }

    const setaDeAbrir = (entrada, nome) => h("button", { type: "button", class: "ap-recolher", "data-a": "abrir", "data-k": entrada.key, "data-foco": "a" + entrada.key, "aria-expanded": "false", title: "Abrir" }, seta(), h("span", { class: "sr-only" }, "Abrir " + nome));
    function linha(entrada) {
      const nome = shortFront(entrada.face.nome), faz = estava(entrada), parada = entrada.interrompido;
      // Na linha recolhida, quem trabalha, quem pergunta e quem foi interrompido, cada um com a sua marca.
      const equipe = equipeDe(entrada).map((pessoa) => ({ papel: teamRole(pessoa), turno: pessoa.turno, pede: pede(pessoa), parada: inter(pessoa) })).filter((um) => um.turno || um.pede || recente(um.parada))
        .concat((entrada.item.agente?.ajudantes || []).map((ajuda) => ({ papel: helperRole(ajuda), turno: true })));
      const falado = equipe.map((um) => um.papel + (um.pede ? ", precisa de você" : um.parada ? ", interrompido" : "")).join(", ");
      const dica = [faz && (parada ? "Estava em: " + faz : faz), parada ? quandoParou(parada) : "Trabalhando " + ha(entrada.workingSince), resumo(entrada.item)].filter(Boolean).join("\n");
      return h("div", { class: "ap-co", "data-chave": "l" + entrada.key },
        h("button", { type: "button", "data-a": "detalhe", "data-k": entrada.key, "data-foco": "d" + entrada.key, "data-dica": dica },
          icone(entrada, 40), h("span", { class: "ap-txt" }, h("span", { class: "ap-nome" }, nome, soma(entrada.item)), parada ? textoParou(parada) : h("span", { class: "ap-oque" }, [tempo(entrada.workingSince), faz].filter(Boolean).join(" · ")))),
        h("span", { class: "ap-ativos" }, equipe.slice(0, 4).map((um) => marcaDele(entrada, { ...um, desenho: um.papel })), equipe.length > 4 ? h("small", {}, "+" + (equipe.length - 4)) : null, h("span", { class: "sr-only" }, falado)),
        parada ? chatDe(entrada.person?.link, nome, true) : null,
        setaDeAbrir(entrada, nome));
    }

    // A linha leva à pergunta em Decisões. A que não está lá abre o chat: nenhum clique fica sem efeito.
    function pergunteiro(entrada, dentro, aoLado) {
      const pergunta = entrada.waits[0];
      // Na lista, o painel Decisões responde por ela, mesmo que saia até o clique. Fora dela, o destino é decidido no clique.
      const conhecida = pergunta.chave && openDecisions().some((item) => item.chave === pergunta.chave);
      return h("div", { class: "ap-espera", "data-chave": "w" + entrada.key },
        h("button", { type: "button", "data-a": conhecida ? "decisoes" : "espera", "data-k": conhecida ? pergunta.chave : entrada.key, "data-foco": "w" + entrada.key }, dentro), aoLado);
    }
    function esperando(entrada) {
      const pergunta = entrada.waits[0], nome = shortFront(entrada.face.nome), mais = teamMore(entrada.waits);
      const dentro = [icone(entrada, 40), h("span", { class: "ap-txt" }, h("span", { class: "ap-nome" }, nome, soma(entrada.item), h("small", {}, tempo(pergunta.em)), mais ? h("small", {}, "+" + mais) : null),
        h("span", { class: "ap-curta" }, teamAsked(pergunta)))];
      const quem = entrada.item?.desenvolvedores.find((pessoa) => pessoa.referencia === pergunta.agente) || entrada.person, parada = inter(quem);
      if (parada) dentro[1].append(textoParou(parada));
      // Quem também trabalha já tem a seta em "Trabalhando"; quem não tem equipe nem tarefa não tem o que abrir.
      const { item } = entrada, abre = !entrada.working && item && (equipeDe(entrada).length || item.agente?.ajudantes?.length || abertosDe(item).length);
      return pergunteiro(entrada, dentro, [parada ? chatDe(quem.link, nome) : null, abre ? setaDeAbrir(entrada, nome) : null]);
    }

    // O título é a alça da seção: arrasta-se por ele; os seis pontos levam o teclado e o dedo.
    const DOBRAS = { con: "conversas", outros: "outros", orq: "orqs" };
    function titulo(id, conta, estado, dobra) {
      const alca = h("button", { type: "button", class: "ap-puxa", "data-puxa": id, "data-foco": "p" + id, "aria-label": `Mover a seção ${SECOES[id]}: setas para cima e para baixo` });
      alca.innerHTML = svg(PONTOS);
      const dentro = [estado ? ponto(estado) : null, SECOES[id], conta ? h("small", {}, conta) : null];
      return h("div", { class: "ap-cab", "data-cab": id, "data-chave": "cab" + id }, alca, dobra === undefined ? h("h3", { class: "ap-sec" }, dentro)
        : h("h3", { class: "ap-sec" }, h("button", { type: "button", "data-a": DOBRAS[id], "data-foco": "s" + id, "aria-expanded": String(dobra) }, dentro, seta())));
    }
    // "Precisam de você" fora da vista: a linha presa no alto, com os nomes.
    const presa = () => (modelo.pre.length ? h("div", { class: "ap-presa", "data-chave": "presa" }, h("button", { type: "button", "data-a": "ir", "data-foco": "ir" }, ponto("pede"), SECOES.pre, h("small", {}, modelo.pre.length),
      h("span", { class: "ap-nomes" }, modelo.pre.map((entrada) => shortFront(entrada.face.nome)).join(", ")))) : null);

    // "Parados", a última seção da lista: o total e os ícones; o nome aparece ao apontar ou com o teclado.
    function parados(lista, outros) {
      if (!lista.length) return null;
      const quantos = lista.filter((entrada) => recente(entrada.interrompido)).length;
      const um = (entrada) => {
        const nome = shortFront(entrada.face.nome), parada = entrada.interrompido, quando = entrada.since ? "parado " + ha(entrada.since) : "sem chat neste PC";
        const sobre = [nome, parada ? quandoParou(parada) : quando, resumo(entrada.item)].filter(Boolean).join("\n");
        const botao = h("button", { type: "button", class: "ap-parado", "data-a": "detalhe", "data-k": entrada.key, "data-foco": "a" + entrada.key, "aria-label": nome + ", " + (parada ? quandoParou(parada) : "parado"), "data-dica": ui.parados ? null : sobre },
          icone(entrada, 28, { luz: false }), ui.parados ? h("span", { class: "ap-txt" }, h("span", { class: "ap-nome" }, nome), parada ? textoParou(parada) : h("small", {}, quando)) : null);
        return h("div", { class: "ap-um", "data-chave": "l" + entrada.key }, botao, ui.parados ? chatDe(entrada.person?.link, nome, recente(parada)) : null);
      };
      return h("div", { class: "ap-linha-parados" + (ui.parados ? " todos" : "") },
        h("h3", { class: "ap-sec" }, h("button", { type: "button", "data-a": "parados", "data-foco": "parados", "aria-expanded": String(ui.parados) }, ponto("para"), outros ? "Outros parados" : "Parados", h("small", {}, lista.length),
          quantos ? h("span", { class: "ap-quantos" }, `· ${quantos} ${quantos > 1 ? "interrompidos" : "interrompido"}`) : null, seta())),
        lista.map(um),
        h("button", { type: "button", class: "ap-mais", "data-a": "parados", "data-foco": "mais", "data-chave": "mais", hidden: true }));
    }
    // Os ícones que couberem numa linha e "+N" para os demais, que o clique abre em lista.
    function encaixar() {
      const linha = rola.querySelector(".ap-linha-parados");
      if (!linha) return;
      const icones = [...linha.querySelectorAll(".ap-um")], mais = linha.querySelector(".ap-mais");
      icones.forEach((botao) => { botao.hidden = false; });
      const cabem = Math.max(1, Math.floor((linha.clientWidth + 4) / 38)), sobra = !ui.parados && icones.length > cabem;
      mais.hidden = !sobra;
      mais.textContent = "+" + (icones.length - cabem + 1);
      if (sobra) icones.slice(cabem - 1).forEach((botao) => { botao.hidden = true; });
    }

    function outros(lista) {
      if (!lista.length) return null;
      const abertos = ui.outros || Boolean(modelo.texto);
      return [titulo("outros", lista.length, null, abertos), abertos ? h("div", { class: "ap-outros", "data-chave": "outros" }, lista.map((entrada) => h("button", { type: "button", class: "ap-outro", "data-chave": entrada.key, "data-a": "detalhe", "data-k": entrada.key, "data-foco": "o" + entrada.key },
          cargo(entrada.face.nome, "", entrada.person.turno), h("span", { class: "ap-quem" }, entrada.face.nome, entrada.interrompido ? textoParou(entrada.interrompido) : null),
          h("small", {}, entrada.person.turno ? "trabalhando " + ha(entrada.since) : "parado " + ha(entrada.since))))) : null];
    }

    function conversas(leitura) {
      const abertas = ui.conversas || Boolean(modelo.texto), { falas, total } = modelo;
      return [titulo("con", total, null, abertas), abertas ? [falas.map((fala) => h("button", { type: "button", class: "ap-conversa", "data-chave": "f" + fala.chave, "data-a": "conversa", "data-k": fala.chave, "data-foco": "f" + fala.chave },
        h("span", { class: "ap-par" }, teamPair(fala.entre), h("small", {}, tempo(fala.em))), h("span", { class: "ap-curta" }, fala.assunto))),
        falas.length ? null : h("p", { class: "ap-nota" }, leitura.conversas ? "Nenhum recado nas últimas 24 horas." : leitura.falhas?.conversas ? "As conversas não foram lidas." : "Lendo as conversas…"),
        !modelo.texto && (ui.todas || total > falas.length) ? h("button", { type: "button", class: "botao discreto pequeno", "data-a": "todas", "data-foco": "todas" }, ui.todas ? "Mostrar só as últimas" : `Ver todas (${total})`) : null] : null];
    }

    // O que a pessoa tem aberto continua à vista, com a seção recolhida ou não.
    function orquestradores(abertos) {
      const inteira = ui.orqs || Boolean(modelo.texto) || abertos.length > 0, fechados = modelo.orq.filter((chefe) => !abertos.includes(chefe));
      return [titulo("orq", modelo.orq.length, null, inteira), abertos.map(aberto), inteira && fechados.length ? h("div", { class: "ap-orqs" }, fechados.map((chefe) => {
      const dentro = [icone(chefe, 24, { luz: false }), chefe.face.nome.replace(/^Orquestrador /, "")], sobre = [chefe.interrompido ? quandoParou(chefe.interrompido) : personState(chefe.person), chefe.person.fora ? "no outro PC" : "neste PC"].join(" · ");
      return chefe.person.fora ? h("span", { class: "ap-orq", "data-chave": chefe.key, "data-dica": sobre }, dentro)
        : h("button", { type: "button", class: "ap-orq", "data-chave": chefe.key, "data-a": "detalhe", "data-k": chefe.key, "data-foco": "q" + chefe.key, "data-dica": sobre }, dentro);
      })) : null];
    }

    // Uso das contas: 5 horas e semana, sempre no rodapé, em uma linha. O clique abre as barras e quando renova. Perto do
    // limite muda a cor e ganha o triângulo.
    function rodape(contas) {
      if (!contas.length) return null;
      const inteiro = ui.uso;  // fechado, o aviso de leitura velha e a renovação vão para a dica
      const janela = (conta) => ({ nome, usado, nota }) => h("span", { class: "ap-janela " + (usado === null ? "" : grau(usado)), "data-dica": [`${nome}: ${usado === null ? "sem leitura" : Math.round(usado) + "% usado"}`, nota, h("i", {}, conta.antiga).textContent].filter(Boolean).join("\n") },
        h("span", {}, nome === "5 horas" ? "5 h" : inteiro ? nome : "7 d"), usado === null ? h("span", {}, inteiro ? "sem leitura" : "?") : [inteiro ? teamBar(usado) : null, h("b", {}, grau(usado) ? perigo() : null, Math.round(usado) + "%"), inteiro && nota ? h("span", { class: "ap-renova" }, nota) : null]);
      const linhas = contas.map((conta) => h("span", { class: "ap-conta" + (conta.antiga ? " velha" : "") }, h("span", { class: "ap-dono" }, h("b", {}, curta(conta.nome)), inteiro && conta.antiga ? h("small", {}, conta.antiga) : null), conta.limites.map(janela(conta))));
      return h("button", { type: "button", class: "ap-contas" + (ui.uso ? " aberto" : ""), "data-a": "uso", "data-foco": "uso", "aria-expanded": String(ui.uso) }, h("span", { class: "sr-only" }, "Uso das contas"), linhas);
    }
    function perigo() {
      const marca = h("span", { class: "ap-perigo", title: "Perto do limite" });
      marca.innerHTML = svg('<path d="M8 2.5 14.2 13.5H1.8zM8 6.5v3.2M8 11.6v.1"/>');
      return marca;
    }

    // As seções, uma embaixo da outra, na ordem escolhida. Cada um aparece numa só, a do estado atual, e o que a pessoa
    // abriu continua aberto nela.
    function secoes(leitura) {
      const m = modelo;
      // Com um só coordenador trabalhando, ele abre; com mais, só o que a pessoa abriu.
      const coordenam = [...m.todos.values()].filter((entrada) => entrada.working && entrada.item && !m.chefes.includes(entrada));  // a busca não muda a conta
      // O que abriu sozinho e parou continua aberto, até a pessoa fechar.
      const antes = m.todos.get(ui.sozinha);
      if (antes && !antes.working) fixar(antes.key);
      ui.sozinha = coordenam.length === 1 && !ui.fechadas.has(coordenam[0].key) ? coordenam[0].key : null;
      const vistas = [...ui.abertas, ui.sozinha].filter((chave) => m.todos.get(chave)?.shown && !ui.fechadas.has(chave));
      const abertosAqui = (lista) => lista.filter((entrada) => !entrada.working && vistas.includes(entrada.key));
      m.parouAberto = abertosAqui(m.par);
      const trabalhando = m.trab.map((entrada) => (vistas.includes(entrada.key) ? aberto(entrada) : linha(entrada)));
      const perguntando = abertosAqui(m.pre);
      const blocos = {};
      if (m.pre.length) blocos.pre = [titulo("pre", m.pre.length, "pede"), h("div", { class: "ap-pre-corpo" }, m.pre.map((entrada) => (perguntando.includes(entrada) ? aberto(entrada) : esperando(entrada))))];
      if (trabalhando.length || !m.trab.length && !m.texto) blocos.trab = [titulo("trab", m.trab.length, "faz"), trabalhando.length ? trabalhando : h("p", { class: "ap-nota" }, "Ninguém trabalhando agora.")];
      if (m.outros.length) blocos.outros = outros(m.outros);
      if (!m.texto || m.falas.length) blocos.con = conversas(leitura);
      if (m.orq.length) blocos.orq = orquestradores(abertosAqui(m.orq));
      const lista = ui.ordem.filter((id) => blocos[id]).map((id) => h("div", { class: "ap-bloco", "data-chave": "sec" + id, "data-sec": id }, blocos[id]));
      // "Parados" não muda de lugar: o bloco do aberto vem logo depois de "Trabalhando", sem alça.
      if (m.parouAberto.length) lista.splice(lista.findIndex((bloco) => bloco.dataset.sec === "trab") + 1, 0, h("div", { class: "ap-bloco", "data-chave": "secpar", "data-sec": "par" },
        h("div", { class: "ap-cab", "data-chave": "cabpar" }, h("h3", { class: "ap-sec" }, ponto("para"), "Parados", h("small", {}, m.parouAberto.length))), m.parouAberto.map(aberto)));
      const noPe = m.par.filter((entrada) => !m.parouAberto.includes(entrada));
      if (noPe.length) lista.push(h("div", { class: "ap-bloco ap-paradas", "data-chave": "secpe" }, parados(noPe, noPe.length < m.par.length)));
      return [presa(), lista, m.texto && !lista.length && !m.par.length ? h("p", { class: "ap-nota" }, "Nenhum agente ou conversa com esse texto.") : null];
    }

    function conteudo(leitura) {
      const nota = teamNote(leitura);
      if (nota) nota.className = "ap-falha";
      if (leitura.dados && leitura.esperas !== undefined && leitura.uso !== undefined) {
        modelo = montarModelo(leitura);
        return [nota, secoes(leitura)];
      }
      if (leitura.erro) return nota || h("p", { class: "ap-falha", role: "alert" }, "Não foi possível ler os agentes.");
      return h("div", { class: "ap-carrega", "aria-busy": "true" }, h("p", { class: "ap-nota", role: "status" }, "Lendo os agentes…"), Array.from({ length: 5 }, () => h("div", {}, h("i"), h("b"))));
    }

    // Cada leitura troca só o que mudou: o que continua igual fica no lugar, com o foco e a rolagem.
    function olharPre() {
      const pre = rola.querySelector('[data-sec="pre"]')?.getBoundingClientRect(), vista = rola.getBoundingClientRect();
      ui.longe = Boolean(pre) && (pre.bottom < vista.top + 34 || pre.top > vista.bottom - 20);
      rola.querySelector(".ap-presa")?.classList.toggle("fora", ui.longe);
      rola.style.setProperty("--presa", ui.longe ? "34px" : "0px");
    }
    let largura, altura;
    const observar = () => {  // de novo a cada mudança de documento: cada janela só vê o que é dela
      for (const antes of [largura, altura]) antes?.disconnect();
      largura = new win.ResizeObserver(() => {
        if (!visivel || !raiz.offsetWidth) return;
        raiz.classList.toggle("baixa", raiz.closest(".pn")?.offsetHeight < BAIXA);  // em painel baixo, a lista vale mais que o uso das contas
        if (raiz.offsetWidth !== desenhada) return desenhar();  // quantos próximos e as colunas dos planos dependem da largura
        encaixar();
      });
      largura.observe(raiz);
      altura = new win.ResizeObserver(olharPre);
      altura.observe(rola);
    };
    // O que a pessoa acionou fica no lugar; só a releitura segura o bloco lido.
    let acionado = null;
    function agir(no, feito) {
      acionado = no && rola.contains(no) ? { foco: no.dataset.foco, topo: no.getBoundingClientRect().top } : {};
      try { feito(); } finally { acionado = null; }
    }
    function segurar(foco) {
      const no = [acionado.foco, foco].map((qual) => typeof qual === "string" && rola.querySelector(`[data-foco="${CSS.escape(qual)}"]`)).find(Boolean);
      if (no) rola.scrollTop += no.getBoundingClientRect().top - acionado.topo;
    }
    // De quem é o que tem o foco: o mesmo coordenador ou chat, esteja em que seção estiver.
    const deQuem = (no) => no.closest?.("[data-frente]")?.dataset.frente || no.closest?.("[data-chave]")?.dataset.chave.replace(/^[lw](?=f|s|orq)/, "") || "";
    function focoDe(chave) {
      const k = CSS.escape(chave);
      return raiz.querySelector(`[data-frente="${k}"] .ap-titulo, [data-chave="w${k}"] > button, [data-chave="l${k}"] > button, button[data-chave="l${k}"], button[data-chave="${k}"]`);
    }
    function desenhar(foco) {
      const leitura = app.equipe;
      if (!visivel || !leitura || arraste?.ficha && foco !== arraste) return;
      const alto = rola.scrollTop, tinha = [rola, uso].some((parte) => parte.contains(doc.activeElement)) ? doc.activeElement.dataset.foco : null;
      desenhada = raiz.offsetWidth;
      abertos = new Map();
      const lendo = arraste || acionado ? null : blocoLido();
      const dono = tinha ? deQuem(doc.activeElement) : "";
      patchChildren(rola, h("div", {}, conteudo(leitura)));
      patchChildren(uso, h("div", {}, rodape(teamAccounts(leitura.uso))));
      encaixar();
      if (doc === document) rola.querySelectorAll(".agt-icone.gira").forEach((marca) => teamAway?.observe(marca));
      rola.scrollTop = alto;
      voltarAo(lendo);
      if (acionado?.foco) segurar(foco);
      olharPre();
      const alvo = typeof foco === "string" ? foco : tinha;
      if (alvo && doc.activeElement?.dataset?.foco !== alvo) (raiz.querySelector(`[data-foco="${CSS.escape(alvo)}"]`) || dono && focoDe(dono))?.focus({ preventScroll: true });
    }
    // O bloco que a pessoa lê (o que mais aparece) fica no mesmo lugar da vista, mude ele de seção ou mude o que há acima.
    function blocoLido() {
      const vista = rola.getBoundingClientRect(), aparece = (item) => { const r = item.getBoundingClientRect(); return Math.min(r.bottom, vista.bottom) - Math.max(r.top, vista.top); };
      const bloco = [...rola.querySelectorAll(".ap-aberto")].filter((item) => aparece(item) > 0).sort((a, b) => aparece(b) - aparece(a))[0];
      // Dentro dele, a parte em que a vista começa: card novo em Agora não empurra a fila que a pessoa lê.
      const parte = bloco && [...bloco.querySelectorAll(".ap-parte")].filter((item) => item.getBoundingClientRect().top <= vista.top).at(-1);
      return bloco && { frente: bloco.dataset.frente, topo: bloco.getBoundingClientRect().top, parte: parte?.dataset.chave, alto: parte?.getBoundingClientRect().top };
    }
    function voltarAo(lido) {
      const bloco = lido && rola.querySelector(`[data-frente="${CSS.escape(lido.frente)}"]`);
      if (!bloco) return;
      const parte = lido.parte && bloco.querySelector(`.ap-parte[data-chave="${CSS.escape(lido.parte)}"]`);
      rola.scrollTop += parte ? parte.getBoundingClientRect().top - lido.alto : bloco.getBoundingClientRect().top - lido.topo;
    }
    function trazer(alvo) {
      if (!alvo) return;
      const cima = alvo.getBoundingClientRect().top - rola.getBoundingClientRect().top;
      if (cima < 0 || cima > rola.clientHeight - 80) rola.scrollTop += cima - 4;
    }

    // Abrir e recolher coordenadores
    const guardarAbertas = () => setPref("agentes.abertas", JSON.stringify({ abertas: ui.abertas, fechadas: [...ui.fechadas] }));
    // Quem mexeu no que abriu sozinho passa a tê-lo aberto, mesmo que outro comece a trabalhar.
    function fixar(chave) {
      if (!chave) return;
      ui.fechadas.delete(chave);
      if (!ui.abertas.includes(chave)) ui.abertas = [...ui.abertas, chave];
      guardarAbertas();
    }
    function abrirFrente(chave) {
      fixar(chave);
      desenhar("r" + chave);
      trazer(rola.querySelector(`[data-frente="${CSS.escape(chave)}"]`));
      lerConcluidas();
    }
    function detalhe(chave) {
      const { face, person, waits, developers, item, work, working } = modelo.todos.get(chave) || modelo.avulsos.find((entrada) => entrada.key === chave);
      openTeamPanel(face, person, waits, developers, item?.fila, working || person?.turno ? work : null);
    }
    function detalharPessoa(k) {
      const [chave, referencia] = k.split("|"), { face, item } = modelo.todos.get(chave), pessoa = item.desenvolvedores.find((outra) => outra.referencia === referencia);
      if (!pessoa) return;
      openTeamPanel({ ...face, nome: teamRole(pessoa), numero: pessoa.numero, chamado: pessoa.chamado, papel: "desenvolvedor" }, pessoa, modelo.esperas.filter((espera) => espera.agente === referencia), [], pessoa.fila || [], pessoa.turno ? personWork(pessoa) : null);
    }
    // A lista de Decisões pode estar atrás da pergunta que acabou de chegar: relê antes de mandar para o chat.
    async function irParaPergunta(k) {
      const [chave, ref] = k.split("|"), pergunta = ref ? modelo.esperas.find((espera) => espera.agente === ref && clearWait(espera)) : modelo.todos.get(chave)?.waits[0];
      if (!pergunta) return;
      const naLista = () => openDecisions().some((item) => item.chave === pergunta.chave);
      if (pergunta.chave && !naLista()) await loadDecisions()?.catch(() => {});
      if (pergunta.chave && (!app.decisoes || naLista())) return showDecision(pergunta.chave);
      if (!pergunta.link) return detalhe(chave);
      const link = h("a", { href: pergunta.link, hidden: true });
      raiz.append(link);
      link.click();
      link.remove();
    }
    const inverter = (campo_, foco) => { ui[campo_] = !ui[campo_]; desenhar(foco); };
    const ACOES = {
      pessoa: detalharPessoa,
      abrir(k) {
        if (ui.fechadas.has(k) || k !== ui.sozinha && !ui.abertas.includes(k)) return abrirFrente(k);
        ui.fechadas.add(k);
        ui.abertas = ui.abertas.filter((outra) => outra !== k);
        guardarAbertas();
        desenhar("a" + k);
      },
      plano(k) {
        const corte = k.indexOf("|"), frente = k.slice(0, corte), chave = k.slice(corte + 1);
        fixar(ui.sozinha);  // quem abriu um plano não perde o coordenador dele
        if (ui.planos.get(frente) === chave) ui.planos.delete(frente); else ui.planos.set(frente, chave);
        desenhar(acionado?.foco || "pl" + k);
      },
      todos(k) { fixar(ui.sozinha); ui.todos[ui.todos.has(k) ? "delete" : "add"](k); desenhar("n" + k); },
      feitas(k) {
        fixar(ui.sozinha);
        ui.vendo[ui.vendo.has(k) ? "delete" : "add"](k);
        desenhar("s" + k);
        if (ui.vendo.has(k)) lerFeitas(k);
      },
      relerFeitas(k) { lerFeitas(k); desenhar("s" + k); },
      // Os que chegam aparecem embaixo do último lido: segurar o botão no lugar passaria por eles.
      maisFeitas(k) { ui.vistas.set(k, (ui.vistas.get(k) || FEITAS) + MAIS_FEITAS); acionado = {}; desenhar("g" + k); if (doc.activeElement?.dataset?.foco !== "g" + k) desenhar("f" + k); },
      menosFeitas(k) { ui.vistas.delete(k); desenhar("g" + k); },
      conversas: () => inverter("conversas", "scon"),
      orqs: () => inverter("orqs", "sorq"),
      parados() { ui.parados = !ui.parados; desenhar("parados"); },
      todas: () => inverter("todas", "todas"),
      outros: () => inverter("outros", "soutros"),
      uso: () => inverter("uso", "uso"),
      ir() { rola.scrollTop += rola.querySelector('[data-sec="pre"]').getBoundingClientRect().top - rola.getBoundingClientRect().top; },
      card: (k) => { naAba(); openTask(k); },
      conversa: (k) => { naAba(); openTalk(modelo.falas.find((fala) => fala.chave === k)); },
      detalhe: (k) => { naAba(); detalhe(k); },
      decisoes: (k) => { naAba(); showDecision(k); },
      espera: (k) => { naAba(); irParaPergunta(k); },
    };
    raiz.addEventListener("click", (e) => {
      const alvo = e.target.closest("[data-a]");
      if (!alvo) return;
      esconderDica();
      agir(alvo, () => ACOES[alvo.dataset.a](alvo.dataset.k, alvo));
    });

    // Balão do que cabe em uma linha: aparece ao parar o mouse ou com o foco do teclado.
    function mostrarDica(alvo) {
      if (!alvo.isConnected || !alvo.dataset.dica || arraste?.ficha) return;
      dica.textContent = alvo.dataset.dica;
      dica.hidden = false;
      const base = raiz.getBoundingClientRect(), r = alvo.getBoundingClientRect(), abaixo = r.bottom - base.top + 2;
      dica.style.left = lim(r.left - base.left + 52, 8, Math.max(8, base.width - dica.offsetWidth - 8)) + "px";
      dica.style.top = (abaixo + dica.offsetHeight > base.height ? Math.max(0, r.top - base.top - dica.offsetHeight - 2) : abaixo) + "px";
    }
    function esconderDica() { espiando.parar(); dica.hidden = true; }
    raiz.addEventListener("pointerover", (e) => {
      if (e.pointerType === "touch") return;
      const alvo = e.target.closest("[data-dica]");
      if (alvo) espiando.em(win, () => mostrarDica(alvo), 350);
    });
    raiz.addEventListener("pointerout", (e) => { const alvo = e.target.closest("[data-dica]"); if (alvo && !alvo.contains(e.relatedTarget)) esconderDica(); });
    raiz.addEventListener("focusin", (e) => { if (e.target.matches("[data-dica]:focus-visible")) mostrarDica(e.target); });
    raiz.addEventListener("focusout", esconderDica);
    rola.addEventListener("scroll", () => esconderDica());

    // Busca. Fechar o painel, ou apertar Esc com texto, não apaga o que foi digitado.
    function abrirBusca(sim) {
      busca.hidden = !sim;
      lupa.setAttribute("aria-expanded", String(sim));
      (sim ? campo : lupa).focus();
    }
    lupa.addEventListener("click", () => { if (busca.hidden) abrirBusca(true); else if (campo.value) campo.focus(); else abrirBusca(false); });
    campo.addEventListener("input", () => desenhar());
    ouvir("documento", "keydown", (e) => {
      if (e.key !== "/" || e.ctrlKey || e.altKey || e.metaKey || !no.parentElement.contains(doc.activeElement) || doc.activeElement === campo) return;
      e.preventDefault();
      e.stopPropagation();
      abrirBusca(true);
    }, true);

    // Ordem das seções. Mouse: qualquer ponto do título, depois de 6 px. Dedo: só os pontos, para o resto continuar rolando.
    const naTela = () => ui.ordem.filter((id) => rola.querySelector(`[data-cab="${id}"]`));
    const contar = (id) => dizer(`${SECOES[id]}: posição ${naTela().indexOf(id) + 1} de ${naTela().length}`);
    const guardarOrdem = () => setPref("agentes.ordem", ui.ordem.join(","));
    rola.addEventListener("keydown", (e) => {
      const id = e.target.dataset?.puxa, ids = naTela(), i = ids.indexOf(id), j = { ArrowUp: i - 1, ArrowDown: i + 1, Home: 0, End: ids.length - 1 }[e.key];
      if (!id || j === undefined) return;
      e.preventDefault();
      if (j < 0 || j >= ids.length || j === i) return;
      const sem = ui.ordem.filter((outro) => outro !== id);
      sem.splice(sem.indexOf(ids[j]) + (j > i ? 1 : 0), 0, id);
      ui.ordem = sem;
      guardarOrdem();
      agir(e.target, () => desenhar("p" + id));
      contar(id);
    });
    rola.addEventListener("pointerdown", (e) => {
      const alvo = e.target.closest(e.pointerType === "mouse" ? "[data-cab]" : "[data-puxa]");
      if (!alvo || e.button !== 0 || arraste) return;
      arraste = { id: alvo.dataset.cab || alvo.dataset.puxa, x: e.clientX, y: e.clientY };
      win.addEventListener("pointermove", aoMover);
      win.addEventListener("pointerup", aoSoltar);
      win.addEventListener("pointercancel", aoDesistir);
      win.addEventListener("keydown", aoTeclar, true);
    });
    // Onde a seção está na lista rolada: o canto de cima do que é dela.
    function lugar(id) {
      const base = rola.getBoundingClientRect(), partes = [...rola.querySelectorAll(`[data-sec="${id}"]`)].map((parte) => parte.getBoundingClientRect());
      return { x: Math.min(...partes.map((r) => r.left)) - base.left, l: Math.max(...partes.map((r) => r.width)), y: Math.min(...partes.map((r) => r.top)) - base.top + rola.scrollTop };
    }
    const comOrdem = (a, ordem) => { ui.ordem = ordem; desenhar(a); };
    const marcar = (id) => rola.querySelectorAll(`[data-sec="${id}"]`).forEach((bloco) => bloco.classList.add("caindo"));
    // Desenha cada ordem possível uma vez, para saber onde a seção cairia: assim o alvo não foge do ponteiro.
    function comecar(a) {
      const original = [...ui.ordem], alto = rola.scrollTop, sem = original.filter((id) => id !== a.id), outras = naTela().filter((id) => id !== a.id);
      esconderDica();
      const marca = h("span", {});
      marca.innerHTML = svg(PONTOS);
      Object.assign(a, { original, lugares: [], ficha: h("div", { class: "ap-ficha" }, marca, SECOES[a.id]) });
      rola.classList.add("movendo");
      raiz.classList.add("arrastando");
      const ordens = [original, ...[...outras.map((id) => sem.indexOf(id)), sem.indexOf(outras.at(-1)) + 1].map((i) => [...sem.slice(0, i), a.id, ...sem.slice(i)])];
      for (const ordem of ordens) {
        comOrdem(a, ordem);
        const onde = lugar(a.id);
        if (!a.lugares.some((outro) => Math.hypot(outro.x - onde.x, outro.y - onde.y) < 8)) a.lugares.push({ ...onde, ordem });
      }
      comOrdem(a, original);
      rola.scrollTop = alto;
      a.dy = a.y - rola.getBoundingClientRect().top + alto - lugar(a.id).y;
      raiz.append(a.ficha);
      marcar(a.id);
      const rolar = () => {
        if (arraste !== a) return;
        const r = rola.getBoundingClientRect(), passo = a.ey < r.top + 36 ? -9 : a.ey > r.bottom - 36 ? 9 : 0;
        if (passo) { rola.scrollTop += passo; levar(a); }
        win.requestAnimationFrame(rolar);
      };
      win.requestAnimationFrame(rolar);
    }
    function levar(a) {
      const r = rola.getBoundingClientRect(), base = raiz.getBoundingClientRect(), x = a.ex - r.left, y = a.ey - r.top + rola.scrollTop - a.dy;
      a.ficha.style.left = lim(a.ex - base.left + 10, 4, Math.max(4, base.width - a.ficha.offsetWidth - 4)) + "px";
      a.ficha.style.top = lim(a.ey - base.top - 16, 0, Math.max(0, base.height - 34)) + "px";
      const longe = (onde) => Math.hypot(Math.max(onde.x - x, 0, x - onde.x - onde.l), onde.y - y), perto = a.lugares.reduce((m, onde) => (longe(onde) < longe(m) ? onde : m));
      if (perto.ordem.join() !== ui.ordem.join()) { comOrdem(a, perto.ordem); marcar(a.id); }
    }
    function largar(vale) {
      const a = arraste;
      win.removeEventListener("pointermove", aoMover);
      win.removeEventListener("pointerup", aoSoltar);
      win.removeEventListener("pointercancel", aoDesistir);
      win.removeEventListener("keydown", aoTeclar, true);
      arraste = null;
      if (!a?.ficha) return;
      a.ficha.remove();
      rola.classList.remove("movendo");
      raiz.classList.remove("arrastando");
      if (vale) guardarOrdem(); else ui.ordem = a.original;
      rola.querySelectorAll(".caindo").forEach((bloco) => bloco.classList.remove("caindo"));
      desenhar();
      if (vale) contar(a.id);
      // O clique que o navegador manda depois de arrastar não abre nem recolhe nada.
      const engole = (e) => { e.stopPropagation(); e.preventDefault(); };
      win.addEventListener("click", engole, true);
      setTimeout(() => win.removeEventListener("click", engole, true), 0);
    }
    function aoMover(e) {
      if (!arraste.ficha) { if (Math.hypot(e.clientX - arraste.x, e.clientY - arraste.y) < 6) return; comecar(arraste); }
      Object.assign(arraste, { ex: e.clientX, ey: e.clientY });
      levar(arraste);
    }
    const aoSoltar = () => largar(true), aoDesistir = () => largar(false);
    const aoTeclar = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); largar(false); } };

    observar();
    rola.addEventListener("scroll", olharPre);

    return {
      acoes: [lupa],
      janela: true,
      antesDeTrocarJanela() { esconderDica(); },
      aoTrocarJanela() {
        releitura.parar();
        largar(false);
        doc = no.ownerDocument; win = doc.defaultView;
        observar();
        desenhar();
        ler();
      },
      aoMostrar(sim) {
        visivel = sim;
        if (sim) ler(); else { largar(false); esconderDica(); releitura.parar(); espera = 1000; }
      },
      aoEsc() {
        if (!busca.hidden && !campo.value) { abrirBusca(false); return true; }
        const frente = doc.activeElement?.closest?.("[data-frente]");
        const alvo = frente?.querySelector(".ap-recolher");
        if (!alvo) return false;
        agir(alvo, () => ACOES[alvo.dataset.a](alvo.dataset.k, alvo));
        return true;
      },
      aoFocar(foco) {
        if (modelo?.todos.has(foco)) return abrirFrente(foco);
        fixar(foco);
      },
      padrao() { ui.ordem = [...ORDEM]; guardarOrdem(); ui.abertas = []; ui.fechadas.clear(); guardarAbertas(); desenhar(); },
    };
  }

  // Ligar ---------------------------------------------------------------------------------------------------------------
  // Cada arquivo de painel põe o seu em `conteudos`; o botão dele só existe se o arquivo existir.
  const conteudos = [{ id: "agentes", nome: "Agentes", montar: painelAgentes, desenho: '<circle cx="8" cy="5" r="2.5"/><path d="M3 14v-1a5 5 0 0 1 10 0v1"/>' }];

  function ligar() {
    const topo = document.querySelector(".projeto"), botoes = new Map(conteudos.map(({ id, nome, desenho }) => {
      const botao = h("button", { type: "button", class: "botao pn-atalho", "aria-pressed": "false", "aria-controls": "pn-" + id, title: "Painel " + nome });
      botao.innerHTML = svg(desenho);
      botao.append(h("span", {}, nome));
      return [id, botao];
    }));
    // Dois botões no mesmo centro, o da área sem o menu: ocultar embaixo, só com painel aberto, ou, se os painéis tomam o fim da
    // tela, na barra de cima ou no cabeçalho de um painel; mostrar na barra de cima, só com oculto. Com o card por cima da barra, ficam embaixo, por cima do card.
    const raiz = document.documentElement, contagem = h("span", { "aria-hidden": "true" });
    const botaoDeTudo = (classe, nome, risco) => {
      const botao = h("button", { type: "button", class: "botao pn-olho " + classe, title: nome + " (\\)", hidden: true, onclick: (e) => { clique = e.detail ? e : null; mesa.tudo(); },
        onmousedown: (e) => { if (document.activeElement.matches(CAMPO)) e.preventDefault(); } });  // quem digita não perde o campo nem o cursor
      botao.innerHTML = svg('<rect x="1.75" y="2.25" width="8.5" height="8" rx="1.5"/><path d="M12.75 5.75a1.5 1.5 0 0 1 1.5 1.5v5a1.5 1.5 0 0 1-1.5 1.5h-5.5a1.5 1.5 0 0 1-1.5-1.5"/>' + risco);
      botao.append(h("span", { class: "pn-olho-nome" }, nome));
      return botao;
    };
    const ocultar = botaoDeTudo("pn-ocultar", "Ocultar painéis", '<path d="M2 14 14 2"/>'), voltar = botaoDeTudo("pn-voltar", "Mostrar painéis", "");
    voltar.append(contagem);
    const faixa = h("div", { class: "pn-faixa", hidden: true }, voltar);
    // O botão some ao ser clicado, e o outro fica longe. O segundo clique do duplo, no mesmo ponto, ainda é dele.
    let clique = null, segundo = false;
    const doOlho = (e) => {
      if (e.type === "pointerdown") segundo = Boolean(clique) && e.button === 0 && e.timeStamp - clique.timeStamp < 500 && Math.hypot(e.clientX - clique.clientX, e.clientY - clique.clientY) < 5 && !e.target.closest?.(".pn-olho");
      if (!segundo || e.type === "click" && !e.detail) return;
      e.stopImmediatePropagation();
      if (e.type === "pointerdown") return;
      e.preventDefault();
      if (e.type === "click") { segundo = false; clique = e; mesa.tudo(); }
    };
    for (const tipo of ["pointerdown", "mousedown", "click"]) window.addEventListener(tipo, doOlho, true);
    const barraDasConversas = () => (raiz.dataset.visao === "conversas" && app.chats?.node.querySelector(".chats-topo")) || null;
    const caixasDe = (nos) => [...nos].map((no) => no.getBoundingClientRect()).filter((r) => r.width && r.height);
    const FOLGA = 8, batem = (a, b) => a.left < b.right + FOLGA && b.left < a.right + FOLGA && a.top < b.bottom + FOLGA && b.top < a.bottom + FOLGA;

    // O card ocupa a altura toda. Pelo layout, sem a animação de entrada; saindo, já não conta.
    const card = document.getElementById("painel");
    const caixaDoCard = () => (card.hidden || card.classList.contains("fechando") ? null : { left: card.offsetLeft, right: card.offsetLeft + card.offsetWidth });
    // O que o card deixa ver de uma caixa: nada, ela inteira ou o que sobra dos lados dele.
    const descoberto = ({ left, right, top, bottom }) => {
      const tampa = caixaDoCard();
      if (!tampa) return [{ left, right, top, bottom }];
      return [{ left, right: Math.min(right, tampa.left), top, bottom }, { left: Math.max(left, tampa.right), right, top, bottom }].filter((r) => r.left < r.right);
    };

    // Embaixo, no centro. Se um painel passa por ali, vai para o ponto livre mais perto. Sem ponto livre, vai para a barra de
    // cima ou, com ela coberta, para o cabeçalho de um painel. Se não couber em nenhum, fica no centro, e o painel guarda uma faixa vazia no fim: nada dele passa atrás do botão.
    function porEmbaixo(botao, { esquerda, base, alto }) {
      faixa.dataset.modo = "inteiro";  // a conta é sempre com o nome: o botão não fica indo e vindo
      delete botao.dataset.cabeca;
      if (botao === ocultar) ponto = null;
      const { l, a } = medida(botao), fim = innerWidth - l - FOLGA;
      const casa = { x: Math.round((esquerda + innerWidth - l) / 2), y: base - a - (base < innerHeight ? FOLGA : 20) };
      const paineis = [...document.querySelectorAll(".pn:not([hidden])")].map((no) => ({ no, partes: descoberto(no.getBoundingClientRect()) }));
      const obstaculos = paineis.flatMap(({ partes }) => partes);
      const xs = [casa.x, ...obstaculos.flatMap((r) => [Math.floor(r.left) - l - FOLGA, Math.ceil(r.right) + FOLGA])].filter((x) => x >= esquerda + FOLGA && x <= fim);
      const ys = [casa.y, ...obstaculos.map((r) => Math.floor(r.top) - a - FOLGA)].filter((y) => y >= alto + FOLGA && y <= casa.y);
      const bate = ({ x, y }) => (r) => batem({ left: x, top: y, right: x + l, bottom: y + a }, r), longe = ({ x, y }) => Math.hypot(x - casa.x, y - casa.y);
      const lugar = xs.flatMap((x) => ys.map((y) => ({ x, y }))).filter((ponto) => !obstaculos.some(bate(ponto))).sort((um, outro) => longe(um) - longe(outro))[0] || (botao === ocultar && (naBarra(botao, ["inteiro", "curto"]) || naCabeca(botao, (esquerda + innerWidth) / 2)) ? null : casa);
      if (!lugar) {
        for (const { no } of paineis) no.style.setProperty("--pn-faixa-do-botao", "0px");
        delete raiz.dataset.olho;
        return;
      }
      levar(botao, document.body);
      raiz.dataset.olho = "embaixo";
      for (const { no, partes } of paineis) {
        const sob = partes.find(bate(lugar));
        no.style.setProperty("--pn-faixa-do-botao", (sob ? Math.max(0, Math.ceil(sob.bottom) - lugar.y + FOLGA) : 0) + "px");
      }
      Object.assign(botao.style, { left: lugar.x + "px", top: lugar.y + "px" });
      raiz.style.setProperty("--pn-pe", innerHeight - lugar.y + FOLGA + "px");  // os avisos ficam acima dele
      raiz.style.setProperty("--pn-fim", base - lugar.y + FOLGA + "px");  // e a última linha da tela rola até passar dele
    }

    // No centro da barra de cima: com o nome, só com o ícone e a quantidade ou, se ainda bater em algo, numa linha própria.
    const pouso = h("span", { hidden: true });  // o lugar dos dois na página, fora da barra
    const vigiaAbas = new MutationObserver(() => { if (ultimo) verBotoes(ultimo); });
    const medida = (botao) => ({ l: botao.offsetWidth, a: botao.offsetHeight });
    let ponto = null;  // o centro do ocultar no cabeçalho: o mostrar aparece no mesmo ponto, e o segundo clique não pede mover o mouse
    // No vão do cabeçalho de um painel, o mais perto do centro da barra de cima: com o nome ou, se não couber em nenhum, só o ícone.
    function naCabeca(botao, meio) {
      if (document.querySelector(".navegacao").offsetWidth >= innerWidth / 2) return false;  // tela estreita: o painel toma tudo, e o botão fica embaixo
      const tampa = caixaDoCard(), painelEm = (x, y) => document.elementsFromPoint(x, y).map((no) => no.closest(".pn")).find(Boolean);
      levar(botao, document.body);
      for (const modo of ["nome", "curto"]) {
        botao.dataset.cabeca = modo;
        const { l, a } = medida(botao), lugares = [];
        for (const no of document.querySelectorAll(".pn:not([hidden])")) {
          const cab = no.querySelector(".pn-cab"), caixa = cab.getBoundingClientRect(), y = Math.round(caixa.top + (caixa.height - a) / 2);
          let de = caixa.left;
          for (const { left, right } of [...cab.children].filter((filho) => filho.offsetWidth).map((filho) => {
            const r = filho.getBoundingClientRect();
            if (!filho.matches(".pn-nome")) return r;
            const texto = document.createRange();  // o título ocupa a sobra toda: vale até onde ele está escrito
            texto.selectNodeContents(filho);
            return { left: r.left, right: Math.min(r.right, texto.getBoundingClientRect().right) };
          })) {
            if (left - de >= l + 2 * FOLGA) lugares.push({ no, x: Math.round(Math.min(Math.max(meio - l / 2, de + FOLGA), left - FOLGA - l)), y });
            de = right;
          }
        }
        const [lugar] = lugares.filter(({ no, x, y }) => y >= 0 && !(tampa && x < tampa.right && tampa.left < x + l) && [x, x + l - 1].every((px) => painelEm(px, y + a / 2) === no))
          .sort((um, outro) => Math.hypot(um.x + l / 2 - meio, um.y) - Math.hypot(outro.x + l / 2 - meio, outro.y));
        if (!lugar) continue;
        Object.assign(botao.style, { left: lugar.x + "px", top: lugar.y + "px" });
        ponto = lugar.x + l / 2;
        return true;
      }
      delete botao.dataset.cabeca;
      return false;
    }
    function levar(botao, lugar) {
      if (botao.parentElement === lugar) return;
      const foco = document.activeElement === botao;
      if (lugar === faixa) faixa.append(botao); else pouso.before(botao);
      if (foco) botao.focus({ preventScroll: true });
    }
    function porVoltar() {
      if (voltar.hidden) return;
      if (naBarra(voltar, ["inteiro", "curto", "linha"])) delete raiz.dataset.olho; else porEmbaixo(voltar, ultimo);
    }
    // Diz se o botão ficou na barra: não fica com o card por cima nem se bater em algo em todos os modos dados.
    function naBarra(botao, modos) {
      const barra = barraDasConversas(), lugar = barra || topo;
      if (faixa.parentElement !== lugar) {
        const foco = document.activeElement === botao;
        lugar.append(faixa);
        if (foco) botao.focus({ preventScroll: true });
        vigiaAbas.disconnect();
        if (barra) vigiaAbas.observe(barra.querySelector(".chats-barra"), { childList: true });
      }
      faixa.dataset.modo = "inteiro";
      botao.style.translate = "";
      const { left, right } = lugar.getBoundingClientRect(), meio = (left + right) / 2, metade = medida(botao).l / 2, tampa = caixaDoCard();
      const paineis = caixasDe(document.querySelectorAll(".pn:not([hidden])")), { top, bottom } = lugar.getBoundingClientRect();
      if (botao === ocultar && paineis.some((r) => batem({ left: meio - metade, right: meio + metade, top, bottom }, r))) return false;
      faixa.hidden = Boolean(tampa) && tampa.left < meio + metade && meio - metade < tampa.right;
      levar(botao, faixa.hidden ? document.body : faixa);
      if (faixa.hidden) return false;
      const outros = caixasDe(barra ? barra.querySelectorAll(":scope > button, .chats-recortes, .chat-aba") : document.querySelectorAll(".visao-icone, #visao-titulo, .projeto-acoes > *, .barra-filtro > *"));
      for (const modo of modos) {
        faixa.dataset.modo = modo;
        if (modo === "linha") return true;
        const r = botao.getBoundingClientRect();
        for (const desvio of botao === voltar && ponto !== null ? [ponto - (r.left + r.right) / 2, 0] : [0]) {
          const aqui = { left: r.left + desvio, right: r.right + desvio, top: r.top, bottom: r.bottom };
          if (aqui.left < left + FOLGA || aqui.right > right - FOLGA || outros.some((outro) => batem(aqui, outro))) continue;
          if (desvio) botao.style.translate = desvio + "px";
          return true;
        }
      }
      faixa.dataset.modo = "inteiro";
      return false;
    }
    let ultimo = null;
    const verBotoes = (todos) => {
      const { total, oculto } = ultimo = todos;
      ocultar.hidden = !total || oculto;
      voltar.hidden = !total || !oculto;
      if (ocultar.hidden) levar(ocultar, document.body);
      if (voltar.hidden) levar(voltar, document.body);
      faixa.hidden = voltar.parentElement !== faixa && ocultar.parentElement !== faixa;
      if (!total) delete raiz.dataset.olho;
      if (total) raiz.dataset.paineis = oculto ? "ocultos" : "abertos"; else delete raiz.dataset.paineis;
      contagem.textContent = total;
      voltar.setAttribute("aria-label", `Mostrar painéis: ${total} ${total === 1 ? "oculto" : "ocultos"}`);
      if (!ocultar.hidden) porEmbaixo(ocultar, todos);
      porVoltar();
    };
    const fundoNoLayout = (no) => {  // sem a animação de entrada da tela, que desloca o que getBoundingClientRect vê
      let y = no?.offsetHeight || 0;
      for (; no; no = no.offsetParent) y += no.offsetTop;
      return y;
    };
    // Até onde vão as barras de cima, sem contar o botão de mostrar: com ele fora, os painéis voltam do mesmo tamanho.
    const alturaDasBarras = () => {
      const { paineis } = raiz.dataset, { modo } = faixa.dataset;
      faixa.dataset.modo = "inteiro";  // solto na barra: some da conta sem perder o foco
      delete raiz.dataset.paineis;
      const fundo = Math.max(...[topo, document.querySelector(".barra-filtro")].map((barra) => barra.getBoundingClientRect().bottom), fundoNoLayout(barraDasConversas()));
      if (modo) faixa.dataset.modo = modo;
      if (paineis) raiz.dataset.paineis = paineis;
      return fundo;
    };
    document.body.append(ocultar, pouso);
    const porJanela = () => Boolean(app.visualizador || document.querySelector("dialog[open], :popover-open"));
    const mesa = Mesa({ camada: document.body, nav: document.querySelector(".navegacao"), area: document.querySelector(".area-trabalho"), rolagem: () => document.querySelector(".quadro"),
      alto: alturaDasBarras,
      trilho: () => document.querySelector(".borda-aviso:not([hidden])"),
      porJanela, porCima: () => !card.hidden || porJanela(),
      coberto: (no) => { const r = no.getBoundingClientRect(); return !card.contains(no) && !descoberto(r).some((parte) => parte.right - parte.left >= r.width); },
      aoMudar: (paineis, todos) => { paineis.forEach(({ id, visivel }) => botoes.get(id)?.setAttribute("aria-pressed", String(visivel))); verBotoes(todos); },
      aoOcultar: () => { porVoltar(); voltar.focus({ preventScroll: true }); }, aoVoltar: () => ocultar.focus({ preventScroll: true }) });
    for (const { id, nome, montar } of conteudos) {
      mesa.painel({ id, nome, montar });
      botoes.get(id).addEventListener("click", () => mesa.alternar(id, botoes.get(id)));
    }
    topo.querySelector(".projeto-acoes").prepend(...botoes.values());
    // Pela largura da barra, e não da janela: os painéis fixos dos dois lados a estreitam.
    new ResizeObserver(() => { if (topo.clientWidth) topo.classList.toggle("apertado", topo.clientWidth < 740); }).observe(topo);
    // Cada tela tem a barra dela, e o que está na barra muda de largura: o lugar é conferido de novo.
    const crescer = new ResizeObserver(() => mesa.aplicar(false));  // a barra de Conversas só ganha altura quando a lista chega
    let tela = "";
    new MutationObserver(() => {
      if (raiz.dataset.visao === tela) return;  // cada desenho regrava a mesma tela
      tela = raiz.dataset.visao;
      if (barraDasConversas()) crescer.observe(barraDasConversas());
      mesa.aplicar(false);
    }).observe(raiz, { attributeFilter: ["data-visao"] });
    new MutationObserver(() => { if (ultimo) verBotoes(ultimo); }).observe(card, { attributeFilter: ["hidden", "class", "style"] });  // o card abriu, fechou ou mudou de largura
    const medir = new ResizeObserver(() => { if (ultimo) verBotoes(ultimo); });
    for (const no of [topo.querySelector(".projeto-acoes"), document.getElementById("visao-titulo"), ...document.querySelectorAll(".pn-conta")]) medir.observe(no);
    // O aviso do painel fica acima da mensagem do rodapé, quando as duas aparecem juntas.
    const mensagem = document.getElementById("feedback");
    new ResizeObserver(() => raiz.style.setProperty("--pn-mensagem", mensagem.offsetHeight ? mensagem.offsetHeight + 12 + "px" : "0px")).observe(mensagem);
    mesa.aplicar(false);
    return mesa;
  }

  window.Paineis = { Mesa, relogioDe, criarTroca, ouvirDe, icone, cargo, inter, textoParou, painelAgentes, conteudos, forma, svg, grau, tempo, ligar };
  if (SNAPSHOT) return;  // a cópia estática não lê agentes
  document.addEventListener("DOMContentLoaded", () => {
    const pedido = new URL(location.href), escolha = pedido.searchParams.get("paineis");
    if (escolha !== null) {
      setPref("paineis", escolha === "nao" ? "nao" : "sim");
      pedido.searchParams.delete("paineis");
      history.replaceState(null, "", pedido);
    }
    if (pref("paineis", "sim") !== "nao") window.Paineis.mesa = ligar();
  });
})();
