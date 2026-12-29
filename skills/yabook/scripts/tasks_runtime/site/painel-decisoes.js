// Painel Decisões do Tasks (@1131): o que espera uma resposta da pessoa, dentro da moldura de `paineis.js`.
// Lê o que o app.js já guarda em `app.decisoes`. "Responder" copia a resposta e abre o chat: nada é enviado nem gravado.
"use strict";

(() => {
  const { criarTroca, forma, tempo, svg } = window.Paineis;
  const SETA = '<path d="m6 3.5 4.5 4.5L6 12.5"/>', CERTO = '<path d="M3 8.5 6.5 12 13 4.5"/>', DESCE = '<path d="m3.5 6 4.5 4.5L12.5 6"/>';
  const MOVE = { duration: 340, easing: "cubic-bezier(.3, .85, .25, 1)" };
  const LONGA = 180, CORPO = [[62, 23, 24], [110, 21, 22], [LONGA, 19, 20], [Infinity, 16.5, 17]];  // letra da pergunta: até quantos caracteres, painel estreito, painel largo
  const LINHA = 22.5, LER = 38;  // altura da linha da resposta inteira e do botão "Ler inteira"

  const pergunta = (item) => (item.campos?.pergunta || item.texto || "").trim();
  const longa = (item) => pergunta(item).length > LONGA;
  // Chat com o nome do próprio coordenador ("%57 · +Agentes") não diz do que se trata: vale a pergunta resumida do servidor.
  const conversa = (item) => { const nome = teamChatName({ titulo: item.nome }); return shortFront(nome) === shortFront(item.frente?.nome || "") ? "" : nome; };
  const assunto = (item) => item.tarefa_titulo || conversa(item) || item.resumo || pergunta(item);
  const permissao = (item) => item.espera === "permissao";
  // A conversa só tem a resposta pronta quando o agente parou para perguntar: com permissão ou interrupção, a rodada não terminou.
  const temResposta = (item) => Boolean(item.origem === "chat" && item.chat && item.espera_desde && !item.espera);
  const destino = (item) => (item.link || item.chat ? "chat" : item.tarefa ? "card" : "");
  const nomeDe = (item) => (item.frente?.nome ? teamBoss(shortFront(item.frente.nome)) : item.nome || "Conversa sem nome");
  const donoDe = (item) => (item.frente?.nome ? "f" + item.frente.nome : item.chat ? "c" + item.chat.conversa : "d" + item.chave);
  const prazoPrimeiro = (a, b) => (a.prazo || "9999").localeCompare(b.prazo || "9999") || Date.parse(a.em) - Date.parse(b.em) || 0;

  function prazoDe({ prazo }) {
    const hoje = app.estado?.hoje, dia = prazo?.slice(0, 10);
    if (!dia) return "";
    if (hoje && dia < hoje) return "venceu em " + fmtDate(dia);
    const amanha = hoje && new Date(Date.parse(hoje + "T12:00:00Z") + 86400000).toISOString().slice(0, 10);
    return "até " + (dia === hoje ? "hoje" : dia === amanha ? "amanhã" : fmtDate(dia));
  }

  // As que esperam a pessoa, uma entrada por coordenador. Tarefa confidencial bloqueada neste computador fica de fora.
  function agrupar() {
    const bloqueadas = new Set([...(app.estado?.mapa_ocultos || []), ...(app.estado?.tarefas || []).filter((card) => card.confidencial === "bloqueado").map((card) => card.id)]);
    const grupos = new Map();
    for (const item of (app.decisoes?.itens || []).filter((item) => ["chat", "card"].includes(item.origem) && !item.marca && !bloqueadas.has(item.tarefa)).sort(prazoPrimeiro)) {
      const dono = donoDe(item);
      if (!grupos.has(dono)) grupos.set(dono, { dono, itens: [] });
      grupos.get(dono).itens.push(item);
    }
    return [...grupos.values()];
  }

  function painelDecisoes(no, { dizer, contar }) {
    const doc = no.ownerDocument, win = doc.defaultView, calmo = win.matchMedia("(prefers-reduced-motion: reduce)");
    const lista = h("div", { class: "dc-lista", role: "group", "aria-label": "Decisões esperando você" }), uma = h("section", { class: "dc-uma", hidden: true }), nota = h("div", { class: "dc-vazio", hidden: true });
    const mais = h("button", { type: "button", class: "dc-mais", "data-a": "mais", tabindex: "-1", "aria-hidden": "true" }), resto = h("div", { class: "dc-resto", hidden: true }, mais);
    const raiz = h("div", { class: "dc" }, h("div", { class: "dc-area" }, lista, uma, nota), resto);
    mais.innerHTML = "Mais" + svg(DESCE);
    no.append(raiz);
    const troca = criarTroca(raiz);
    // `aberta` guarda a decisão que a pessoa abriu, e não o lugar dela: se sair da lista, continua na tela, com o aviso.
    let visivel = false, vigia = 0, grupos = [], aberta = null, tocada = "", visto = {}, fechando = null;
    const estados = new Map();  // por decisão: copia, busca, texto, erro, inteira
    const estadoDe = (chave) => { if (!estados.has(chave)) estados.set(chave, {}); return estados.get(chave); };
    const achar = (chave) => grupos.flatMap((grupo) => grupo.itens).find((item) => item.chave === chave);
    const grupoDe = (item) => grupos.find((grupo) => grupo.dono === donoDe(item));
    const faixa = () => (raiz.clientWidth < 500 ? 0 : raiz.clientWidth < 680 ? 1 : 2);

    // Peças
    const desenho = (nome) => { const marca = h("span", { class: "dc-i", "aria-hidden": "true" }); marca.innerHTML = svg(nome); return marca; };
    function balao(item, lado) {
      const face = item.frente?.nome ? { ...item.frente, papel: item.frente.papel === "orquestrador" ? "orquestrador" : "coordenador" } : { nome: "" };
      return h("span", { class: "dc-ag", "data-chave": "ag" }, forma("balao", face, lado), permissao(item) ? h("i", { class: "ap-pausa" }) : null);
    }
    const certo = (texto) => h("span", { class: "dc-ok", "data-chave": "ok" }, desenho(CERTO), texto);

    function cartao(grupo, i) {
      const item = grupo.itens[0], { copia, alto } = estadoDe(item.chave), quando = prazoDe(item) || tempo(item.em), primeira = !i && grupos.length > 1, frase = longa(item) ? assunto(item) : pergunta(item);
      const texto = copia === "ok" ? `Cole no ${destino(item) || "chat"} com Ctrl+V.` : copia ? "Não copiou. Abra a decisão e copie a resposta." : frase;
      return h("div", { class: "dc-item" + (tocada === item.chave ? " ve" : ""), "data-chave": item.chave },
        h("button", { type: "button", class: "dc-alvo", "data-a": "abrir", "data-k": item.chave, "data-foco": "a" + item.chave, "aria-label": `${nomeDe(item)}, ${permissao(item) ? "pede permissão" : quando}: ${frase}` }), balao(item, 40),
        h("div", { class: "dc-quem" }, h("b", {}, nomeDe(item)), permissao(item) ? h("small", { class: "pede" }, "Pede permissão") : h("small", { class: primeira ? "forte" : null }, quando),
          grupo.itens.length > 1 && !copia ? h("small", { class: "extra" }, "+" + (grupo.itens.length - 1)) : null),
        h("div", { class: "dc-lado" }, copia === "ok" ? certo("Copiada") : item.recomendacao && !copia
          ? h("button", { type: "button", class: "dc-bt", "data-a": "responder", "data-k": item.chave, "data-foco": "r" + item.chave, "aria-label": "Responder com o recomendado: " + item.recomendacao }, tocada === item.chave ? "Copiar" : "Responder") : desenho(SETA)),
        h("p", { class: "dc-q", style: copia && alto ? `min-height:${alto}px` : null }, texto),  // copiar não encolhe o cartão
        copia || !item.recomendacao ? null : h("p", { class: "dc-rec" }, h("span", {}, "Resposta: "), item.recomendacao));
    }

    function motivo(item) {
      const quando = tempo(item.em), prazo = prazoDe(item), primeira = grupos.length > 1 && grupos[0].itens[0].chave === item.chave;
      if (permissao(item)) return h("small", { class: "pede" }, ["Pede permissão", quando].filter(Boolean).join(", "));
      return h("small", {}, prazo ? (primeira ? "A mais urgente, " + prazo : prazo.startsWith("até") ? "Responder " + prazo : prazo.replace("v", "V")) : primeira ? "A mais antiga, " + quando : quando === "agora" ? "Chegou agora" : quando ? "Espera há " + quando : "");
    }

    // Todo estado ocupa a mesma altura: ao responder, o que está embaixo não se move. "Abrir o chat" fica sempre à vista,
    // menos quando o botão principal já é ele; decisão sem chat não reserva o lugar.
    function resolver(item, saiu) {
      const { copia } = estadoDe(item.chave), onde = destino(item), feito = (dentro) => h("p", { class: "dc-feito", "data-chave": "feito" }, dentro);
      const recomendado = item.recomendacao ? h("div", { class: "dc-bloco", "data-chave": "rec" }, h("small", {}, "Recomendado"), h("span", {}, item.recomendacao)) : null;
      const abrir = onde !== "chat" || !item.recomendacao ? null : item.link ? h("a", { class: "botao discreto", "data-chave": "ir", "data-foco": "ir", href: item.link }, "Abrir o chat")
        : h("button", { type: "button", class: "botao discreto", "data-chave": "ir", "data-foco": "ir", "data-a": "ir", "data-k": item.chave }, "Abrir o chat");
      const sair = h("button", { type: "button", class: "botao discreto", "data-chave": "sair", "data-foco": "ir", "data-a": "recolher" }, grupos.length ? "Ver as outras" : "Fechar a decisão");
      const acao = (nome, texto) => h("button", { type: "button", class: "botao primario", "data-chave": "faz", "data-a": nome, "data-k": item.chave, "data-foco": "faz" }, texto);
      return [h("div", { class: "dc-resolve" }, recomendado,
        saiu ? feito("Já não espera por você.") : copia === "ok" ? feito(certo(`Copiada. Cole no ${onde || "chat"} com Ctrl+V`)) : copia ? feito("Não copiou. Copie o texto acima.")
          : item.recomendacao ? acao("responder", "Responder com o recomendado") : onde ? acao("ir", "Responder no " + onde) : null),
      saiu || abrir ? h("div", { class: "dc-pe" }, saiu ? sair : abrir) : null];
    }

    function decisao({ item, saiu }) {
      const largo = faixa(), corpo = CORPO.find(([ate]) => pergunta(item).length <= ate)[largo ? 2 : 1], { se_sim: sim, se_nao: nao, sobre } = item.campos || {};
      const seja = (nome, texto) => (texto ? h("p", { class: "dc-seja" }, h("b", {}, nome), h("span", {}, texto)) : null);
      const porque = sobre ? h("p", { class: "dc-sobre", "data-chave": "sobre" }, largo ? sobre : sobre.split(/(?<=[.!?])\s+/)[0]) : null, lado = [seja("Se sim", sim), seja("Se não", nao), largo ? porque : null].filter(Boolean);
      const outras = (grupoDe(item)?.itens || []).filter((outra) => outra.chave !== item.chave);
      const fim = [largo ? null : porque, item.tarefa && item.tarefa_titulo ? h("button", { type: "button", class: "dc-card", "data-a": "card", "data-k": item.tarefa, "data-foco": "card" }, h("b", {}, item.tarefa_titulo), item.numero ? h("span", {}, "@" + item.numero) : null) : null,
        outras.length ? h("div", { class: "dc-tambem" }, h("p", {}, nomeDe(item) + " também pergunta"), outras.map((outra) => h("button", { type: "button", "data-chave": outra.chave, "data-a": "outra", "data-k": outra.chave, "data-foco": "o" + outra.chave }, desenho(SETA), h("span", {}, longa(outra) ? assunto(outra) : pergunta(outra))))) : null].filter(Boolean);
      const voltar = grupos.length > 1 || saiu;
      return [h("header", { class: "dc-cab" }, balao(item, 42), h("div", { class: "dc-cab-t" }, h("b", {}, item.frente?.nome || !item.numero || !item.tarefa_titulo ? nomeDe(item) : "@" + item.numero), motivo(item)),  // sem coordenador, o título já está embaixo
        grupos.length > 1 ? h("button", { type: "button", class: "dc-trocar", "data-a": "trocar", "data-trocar": true, "data-foco": "trocar", "aria-haspopup": "menu", "aria-expanded": String(troca.aberta()) }, h("span", { class: "dc-quadros", "aria-hidden": "true" }, h("i"), h("i"), h("i"), h("i")), "Trocar") : null,
        voltar ? h("button", { type: "button", class: "dc-recolhe", "data-a": "recolher", "data-foco": "recolher", "aria-label": "Fechar a decisão e ver todas" }, desenho(SETA)) : null),
      h("div", { class: "dc-rola" }, h("div", { class: "dc-pg" },
        h("div", { class: "dc-principal" + (lado.length ? "" : " so") }, h("h2", { tabindex: "-1", class: longa(item) ? "longa" : null, "data-foco": "q", style: `--fq:${corpo}px` },
          longa(item) ? pergunta(item).split(/(?<=\?)\s+/).map((parte) => h("span", {}, parte)) : pergunta(item)), resolver(item, saiu)),
        lado.length ? h("div", { class: "dc-ladob" }, lado) : null, temResposta(item) ? resposta(item) : null, fim.length ? h("div", { class: "dc-fim" }, fim) : null))];
    }

    // Resposta inteira: buscada ao abrir e guardada na própria decisão. A que chega tarde não tem como aparecer em outra.
    function resposta(item) {
      const { busca, texto, erro, inteira } = estadoDe(item.chave), empresa = /Conteúdo da empresa/.test(erro);
      return h("div", { class: "dc-resposta" + (inteira ? " inteira" : ""), role: "region", tabindex: "-1", "data-chave": "r" + item.chave, "data-foco": "resposta", "aria-label": "Resposta inteira", "aria-busy": String(busca === "lendo") },
        h("h3", {}, "Resposta inteira", busca === "lendo" ? h("small", {}, "Buscando") : null),
        busca === "ok" ? [h("div", { class: "dc-texto" }, markdown(texto)), h("div", { class: "dc-ler" }, h("button", { type: "button", class: "botao discreto", "data-a": "inteira", "data-foco": "inteira", "aria-expanded": String(Boolean(inteira)) }, inteira ? "Mostrar menos" : "Ler inteira", desenho(DESCE)))]
          : busca === "erro" ? h("div", { class: "dc-falha" }, h("p", {}, empresa ? "Conteúdo da empresa: abra no computador do trabalho." : "Não carregou. Você já pode responder com o que está acima."), empresa ? null : h("button", { type: "button", class: "botao", "data-a": "denovo", "data-foco": "denovo" }, "Tentar de novo"))
            : h("div", { class: "dc-linhas", "aria-hidden": "true" }, h("i"), h("i"), h("i")));
    }
    async function buscar(item) {
      const estado = estadoDe(item.chave);
      if (!temResposta(item) || estado.busca === "lendo" || estado.busca === "ok") return;
      estado.busca = "lendo";
      desenhar();
      try { Object.assign(estado, { texto: (await chatRequest("/api/decisoes/" + encodeURIComponent(item.chave))).texto, busca: "ok", erro: "" }); } catch (falha) { Object.assign(estado, { busca: "erro", erro: String(falha.message) }); }
      if (!visivel || aberta?.item.chave !== item.chave) return;
      desenhar();
      if (estado.busca === "ok" && !calmo.matches) uma.querySelector(".dc-texto")?.animate([{ opacity: 0 }, { opacity: 1 }], 280);
      dizer(estado.busca === "ok" ? "Resposta inteira na tela" : "A resposta não carregou");
    }
    // Só linhas inteiras: o que não cabe no lugar reservado fica atrás de "Ler inteira".
    function medirResposta() {
      const caixa = uma.querySelector(".dc-resposta"), texto = caixa?.querySelector(".dc-texto"), ler = caixa?.querySelector(".dc-ler");
      if (!texto) return;
      if (caixa.classList.contains("inteira")) return;
      const estilo = win.getComputedStyle(caixa), altura = texto.scrollHeight;
      texto.style.display = ler.style.display = "none";  // o texto não pode empurrar o próprio lugar enquanto é medido
      const cabe = caixa.clientHeight - parseFloat(estilo.paddingTop) - parseFloat(estilo.paddingBottom) - LER;
      texto.style.display = ler.style.display = "";
      ler.hidden = altura <= cabe;
      if (ler.hidden) return;
      texto.classList.add("corta");
      let linhas = Math.max(1, Math.floor((cabe - LER) / LINHA));
      for (; linhas > 0; linhas--) {
        texto.style.setProperty("--n", linhas);
        if (texto.offsetHeight <= cabe - LER + 1) break;
      }
      if (!linhas) texto.style.maxHeight = cabe - LER + "px";  // tabela ou código: o corte por linha não alcança
    }

    // A resposta que troca de lugar com a pergunta usa as linhas dela: escondida, não pode dar altura ao cartão.
    function medirCartoes(nivel) {
      for (const cartao of lista.querySelectorAll(".dc-item")) {
        const rec = cartao.querySelector(".dc-rec");
        if (rec) rec.style.webkitLineClamp = nivel === "nv-rec" || cartao.matches(".ve") ? "" : Math.max(1, Math.round(cartao.querySelector(".dc-q").offsetHeight / 21));
      }
    }

    // Tela
    function vazio() {
      const lendo = !app.decisoes || !app.estado, falhou = app.decisoes?.erro;
      if (lendo) return h("div", { class: "dc-linhas", role: "status", "aria-label": "Lendo as decisões" }, h("i"), h("i"), h("i"));
      if (falhou) return h("div", { class: "dc-falha" }, h("p", {}, "As decisões não foram lidas."), h("button", { type: "button", class: "botao", "data-a": "reler", "data-foco": "reler" }, "Tentar de novo"));
      return h("div", { class: "dc-calma" }, h("h2", {}, "Nenhuma decisão esperando você"), h("p", {}, "Quando um coordenador perguntar, a decisão aparece aqui."));
    }
    function desenhar(foco) {
      if (!visivel || !raiz.clientWidth) return;
      const largo = faixa(), rola = uma.querySelector(".dc-rola"), alto = rola?.scrollTop || 0, altoLista = lista.scrollTop, tinha = raiz.contains(doc.activeElement) ? doc.activeElement.dataset.foco : null;
      visto = { decisoes: app.decisoes, estado: app.estado, em: Date.now() };
      grupos = app.estado ? agrupar() : [];
      if (aberta) { const agora = achar(aberta.item.chave); aberta = agora ? { item: agora, saiu: false } : { item: aberta.item, saiu: !app.decisoes?.erro }; }
      contar(grupos.reduce((soma, grupo) => soma + grupo.itens.length, 0));
      ["est", "med", "amp"].forEach((nome, i) => raiz.classList.toggle(nome, i === largo));
      resto.hidden = true;
      nota.hidden = Boolean(grupos.length || aberta);
      if (!nota.hidden) patchChildren(nota, h("div", {}, vazio()));
      lista.hidden = !grupos.length;
      patchChildren(lista, h("div", {}, grupos.map(cartao)));
      for (const nivel of largo ? ["nv-rec", "nv-duas", "nv-uma"] : ["nv-duas", "nv-uma"]) {
        lista.classList.remove("nv-rec", "nv-duas", "nv-uma");
        lista.classList.add(nivel);
        medirCartoes(nivel);
        if (lista.scrollHeight <= lista.clientHeight + 1) break;
      }
      lista.classList.toggle("sobra-um", colunas(lista) === 2 && grupos.length % 2 === 1);
      lista.inert = Boolean(aberta);
      if (aberta) {
        uma.hidden = false;
        uma.setAttribute("aria-label", "Decisão de " + nomeDe(aberta.item));
        patchChildren(uma, h("div", {}, decisao(aberta)));
        medirResposta();
      } else if (!fechando) { uma.hidden = true; fill(uma); }
      // "Mais" só ocupa lugar quando há o que rolar; tirar a altura dele nunca faz o conteúdo caber.
      const quem = rolando();
      resto.hidden = !quem || quem.scrollHeight <= quem.clientHeight + 12;
      // A barra de rolagem fica na margem do painel: o conteúdo mantém a largura do cabeçalho.
      for (const rolagem of [lista, uma.querySelector(".dc-rola")]) if (rolagem) { rolagem.style.marginRight = ""; rolagem.style.marginRight = rolagem.clientWidth - rolagem.offsetWidth + "px"; }
      if (rola) rola.scrollTop = alto;
      lista.scrollTop = altoLista;
      haMais();
      if (troca.aberta() && !troca.dono().isConnected) troca.fechar();
      const alvo = foco || tinha;
      if (alvo && doc.activeElement?.dataset?.foco !== alvo) (raiz.querySelector(`[data-foco="${CSS.escape(alvo)}"]`) || (aberta ? uma.querySelector("h2") : lista.querySelector(".dc-alvo")))?.focus({ preventScroll: true });
    }
    const colunas = (grade) => win.getComputedStyle(grade).gridTemplateColumns.split(" ").length;
    const rolando = () => (aberta ? uma.querySelector(".dc-rola") : grupos.length ? lista : null);
    const haMais = () => { const quem = rolando(); mais.classList.toggle("ve", Boolean(quem) && quem.scrollHeight - quem.scrollTop - quem.clientHeight > 12); };
    raiz.addEventListener("scroll", haMais, true);

    // Abrir, voltar e trocar. A decisão cresce do cartão até ocupar o painel, e volta para ele.
    const recorte = (chave) => {
      const area = uma.parentNode.getBoundingClientRect(), cartao = lista.querySelector(`[data-chave="${CSS.escape(chave)}"]`)?.getBoundingClientRect();
      return cartao && `inset(${[cartao.top - area.top, area.right - cartao.right, area.bottom - cartao.bottom, cartao.left - area.left].map((lado) => Math.max(0, lado) + "px").join(" ")})`;
    };
    const mover = (chave, volta) => {
      const de = !calmo.matches && recorte(chave);
      return de ? uma.animate([{ clipPath: de }, { clipPath: "inset(0px 0px 0px 0px)" }], volta ? { ...MOVE, duration: 260, direction: "reverse", fill: "forwards" } : MOVE) : null;
    };
    const parar = () => { fechando?.cancel(); fechando = null; };
    function abrir(item, { foco = "q", cresce = true } = {}) {
      parar();
      Object.assign(estadoDe(item.chave), { copia: "", inteira: false });
      tocada = "";
      aberta = { item, saiu: false };
      desenhar(foco);
      uma.querySelector(".dc-rola").scrollTop = 0;
      haMais();
      if (cresce) mover((grupoDe(item)?.itens[0] || item).chave);
      else if (!calmo.matches) uma.querySelector(".dc-rola").animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: 220, easing: "ease-out" });
      buscar(item);
    }
    function recolher() {
      const { item } = aberta, volta = (grupoDe(item)?.itens[0] || item).chave;
      troca.fechar();
      if (grupos.length === 1 && grupos[0].itens[0].chave !== item.chave) return abrir(grupos[0].itens[0], { cresce: false });
      aberta = null;
      desenhar(grupos.length ? "a" + volta : "");
      lista.querySelector(`[data-chave="${CSS.escape(volta)}"]`)?.scrollIntoView({ block: "nearest" });
      uma.hidden = false;
      const agora = fechando = mover(volta, true);
      if (!agora) { uma.hidden = true; fill(uma); return; }
      agora.finished.then(() => { if (fechando === agora) { parar(); uma.hidden = true; fill(uma); } }, () => {});
    }
    function abrirTroca(botao, opcoes) {
      const atual = aberta && donoDe(aberta.item);
      troca.trocar(botao, grupos.map((grupo) => ({ chave: grupo.dono, atual: grupo.dono === atual, nome: nomeDe(grupo.itens[0]), icone: balao(grupo.itens[0], 36), marca: permissao(grupo.itens[0]) ? "pede permissão" : "", detalhe: assunto(grupo.itens[0]) })), (dono) => {
        const grupo = grupos.find((outro) => outro.dono === dono);
        if (grupo && (dono !== atual || aberta?.saiu)) abrir(grupo.itens[0], { foco: "trocar", cresce: false }); else botao.focus({ preventScroll: true });
      }, opcoes);
    }

    // Responder: copia e abre o chat. Sem cópia, o chat não abre sozinho: a pessoa ainda precisa do texto que está aqui.
    async function responder(item) {
      let copiou = true;
      estadoDe(item.chave).alto = aberta ? 0 : lista.querySelector(`[data-chave="${CSS.escape(item.chave)}"] .dc-q`)?.offsetHeight;
      try { await win.navigator.clipboard.writeText(item.recomendacao); } catch (falha) { copiou = false; }
      estadoDe(item.chave).copia = copiou ? "ok" : "falhou";
      tocada = "";
      desenhar(aberta ? "ir" : "a" + item.chave);
      dizer(copiou ? `Copiada. Cole no ${destino(item) || "chat"} com Ctrl+V` : "Não copiou. Copie o texto da decisão.");
      if (copiou) ir(item);
    }
    async function ir(item, botao) {
      if (item.link) {
        const link = h("a", { href: item.link, hidden: true });
        raiz.append(link);
        link.click();
        return link.remove();
      }
      if (!item.chat) return item.tarefa ? openTask(item.tarefa) : null;
      if (botao) return openChat(item.chat, botao);
      // Chat de terminal volta como comando para copiar: isso apagaria a resposta copiada, então fica para o botão "Abrir o chat".
      try {
        const lido = await chatRequest("/api/conversas", { acao: "abrir", agente: item.chat.agente, conversa: item.chat.conversa });
        if (lido.modo === "link") ir({ link: lido.url });
      } catch (falha) { dizer("O chat não abriu: " + falha.message, true); }
    }

    const ACOES = {
      abrir: (k) => { const item = achar(k); if (item) abrir(item); },
      outra: (k) => { const item = achar(k); if (item) abrir(item, { cresce: false }); },
      recolher,
      responder(k, botao, e) {
        const item = achar(k);
        if (!item) return;
        if (e.pointerType === "touch" && botao.matches(".dc-bt") && !lista.classList.contains("nv-rec") && tocada !== k) { tocada = k; desenhar(); return dizer("Resposta: " + item.recomendacao); }
        responder(item);
      },
      ir: (k, botao) => ir(aberta.item, botao),
      card: (k) => openTask(k),
      trocar(k, botao) {
        if (!troca.aberta()) return abrirTroca(botao, { foco: true, prender: true });
        if (troca.presa()) return troca.fechar(true);
        troca.prender();
        troca.focar();
      },
      denovo() { uma.querySelector(".dc-resposta").focus({ preventScroll: true }); buscar(aberta.item); },
      inteira() {
        const estado = estadoDe(aberta.item.chave);
        estado.inteira = !estado.inteira;
        desenhar("inteira");
        if (estado.inteira) uma.querySelector(".dc-resposta").scrollIntoView({ block: "start", behavior: calmo.matches ? "auto" : "smooth" });
      },
      mais() { const quem = rolando(); quem?.scrollBy({ top: quem.clientHeight * 0.7, behavior: calmo.matches ? "auto" : "smooth" }); },
      reler: () => ler(true),
    };
    raiz.addEventListener("click", (e) => {
      const botao = e.target.closest("[data-a]"), item = e.target.closest(".dc-item");
      if (tocada && item?.dataset.chave !== tocada) { tocada = ""; desenhar(); }
      if (botao && raiz.contains(botao)) ACOES[botao.dataset.a](botao.dataset.k, botao, e);
    });
    raiz.addEventListener("pointerover", (e) => {
      const botao = e.pointerType !== "touch" && e.target.closest("[data-trocar]");
      if (botao) troca.espiar(() => { if (botao.isConnected) abrirTroca(botao); });
    });
    lista.addEventListener("keydown", (e) => {
      const alvos = [...lista.querySelectorAll(".dc-alvo")], i = alvos.indexOf(doc.activeElement?.closest(".dc-item")?.querySelector(".dc-alvo")), n = colunas(lista);
      const vai = { ArrowRight: i + 1, ArrowLeft: i - 1, ArrowDown: i + n, ArrowUp: i - n, Home: 0, End: alvos.length - 1 }[e.key];
      if (vai === undefined || i < 0 || e.ctrlKey || e.altKey || e.metaKey) return;
      e.preventDefault();
      alvos[Math.max(0, Math.min(alvos.length - 1, vai))].focus();
    });

    // Leitura: a do app.js, que o servidor avisa quando muda. Aqui só se confere se o que está guardado é outro.
    const sozinha = () => { if (!aberta && grupos.length === 1) abrir(grupos[0].itens[0], { foco: raiz.contains(doc.activeElement) ? "q" : "", cresce: false }); };
    async function ler(foi) {
      if (!app.decisoes || app.decisoes.erro) await loadDecisions();
      if (!visivel) return;
      desenhar(foi ? "a" : "");
      sozinha();
    }
    const conferir = () => { if (!doc.hidden && (visto.decisoes !== app.decisoes || visto.estado !== app.estado || Date.now() - visto.em > 60000)) desenhar(); };
    let medida = "";
    new win.ResizeObserver(() => { const agora = raiz.clientWidth + "x" + raiz.clientHeight; if (visivel && agora !== medida) { medida = agora; desenhar(); } }).observe(raiz);

    return {
      acoes: [],
      aoMostrar(sim) {
        clearInterval(vigia);
        visivel = sim;
        if (!sim) { troca.fechar(); return parar(); }
        grupos = agrupar();
        if (aberta && !achar(aberta.item.chave)) aberta = null;  // saiu da lista com o painel fechado: não há o que avisar
        vigia = setInterval(conferir, 1000);
        desenhar();
        ler();
      },
      aoEsc() {
        if (troca.fechar(true)) return true;
        if (!aberta || grupos.length < 2 && !aberta.saiu) return false;
        recolher();
        return true;
      },
      aoFocar(chave) { const item = achar(chave); if (item) abrir(item, { cresce: false }); },
      padrao() { aberta = null; estados.clear(); desenhar(); },
    };
  }

  window.Paineis.painelDecisoes = painelDecisoes;
  window.Paineis.conteudos.push({ id: "decisoes", nome: "Decisões", montar: painelDecisoes,
    desenho: '<path d="M2.5 3h11v8H8l-3 2.5V11H2.5z"/><path d="M5.5 7l1.8 1.8L10.8 5.4"/>' });
})();
