// Painel Decisões do Tasks (@1131): o que espera uma resposta da pessoa, dentro da moldura de `paineis.js`.
// Lê o que o app.js já guarda em `app.decisoes`. "Responder" copia a resposta e abre o chat: nada é enviado nem gravado.
// "Deixar para depois" e "Descartar" gravam só a marca, pela mesma função da tela.
"use strict";

(() => {
  const { criarTroca, ouvirDe, relogioDe, forma, tempo, svg } = window.Paineis;
  const SETA = '<path d="m6 3.5 4.5 4.5L6 12.5"/>', CERTO = '<path d="M3 8.5 6.5 12 13 4.5"/>', DESCE = '<path d="m3.5 6 4.5 4.5L12.5 6"/>';
  const MOVE = { duration: 340, easing: "cubic-bezier(.3, .85, .25, 1)" };
  const LONGA = 180, CORPO = [[62, 23, 24], [110, 21, 22], [LONGA, 19, 20], [Infinity, 16.5, 17]];  // letra da pergunta: até quantos caracteres, painel estreito, painel largo
  const EMPRESA = /Conteúdo da empresa/;  // a recusa do servidor
  const ANDANDO = /ainda não terminou esta resposta/;  // perguntou pela ferramenta de perguntas: não é falha, e tentar de novo não adianta
  const ESPERANDO = "O agente está esperando você; a resposta inteira ainda não terminou.";
  const LINHA = 22.5, LER = 38;  // altura da linha da resposta inteira e do botão "Ler inteira"

  const pergunta = (item) => (item.campos?.pergunta || item.texto || "").trim();
  const longa = (item) => pergunta(item).length > LONGA;
  // Chat com o nome do próprio coordenador ("%57 · +Agentes") não diz do que se trata: vale a pergunta resumida do servidor.
  const conversa = (item) => { const nome = teamChatName({ titulo: item.nome }); return shortFront(nome) === shortFront(item.frente?.nome || "") ? "" : nome; };
  const assunto = (item) => item.tarefa_titulo || conversa(item) || item.resumo || pergunta(item);
  // Chat avulso já tem o próprio título como nome: em outro lugar ele não se repete.
  const repete = (item, texto) => !frenteDe(item) && [item.nome, conversa(item)].includes(texto);
  const fala = (item) => { const titulo = item.tarefa_titulo || conversa(item); return !longa(item) ? pergunta(item) : titulo && !repete(item, titulo) ? titulo : item.resumo || pergunta(item); };
  const permissao = (item) => item.espera === "permissao";
  // A conversa só tem a resposta pronta quando o agente parou para perguntar: com permissão ou interrupção, a rodada não terminou.
  const temResposta = (item) => Boolean(item.origem === "chat" && item.chat && item.espera_desde && !item.espera);
  const destino = (item) => (item.link || item.chat ? "chat" : item.tarefa ? "card" : "");
  // Chat avulso não é da frente do card: aparece com o próprio nome e não se junta às perguntas do coordenador.
  const frenteDe = (item) => (fromTeam(item) && item.frente?.nome ? item.frente : null);
  const nomeDe = (item) => (frenteDe(item) ? teamBoss(shortFront(item.frente.nome)) : item.nome || "Conversa sem nome");
  const rosto = (item) => ({ ...frenteDe(item), papel: frenteDe(item).papel === "orquestrador" ? "orquestrador" : "coordenador" });
  const cores = (item) => (frenteDe(item) && rosto(item).papel === "coordenador" && rosto(item).cor ? frontColor(rosto(item)) : {});
  const maiuscula = (texto) => texto.charAt(0).toUpperCase() + texto.slice(1);
  const donoDe = (item) => (frenteDe(item) ? "f" + item.frente.nome : item.chat ? "c" + item.chat.conversa : "d" + item.chave);
  // A mesma chave volta quando o chat repete a pergunta: quem diz que é outra é a hora, o texto e a recomendação.
  const marcaDe = (item) => JSON.stringify([item.chave, item.espera_desde || "", pergunta(item), item.texto || "", item.recomendacao || ""]);
  // O que vai para a área de transferência: uma linha só, sem caractere de controle nem de inversão de direção.
  const limpo = (texto) => texto.replace(/\s*[\n\r\v\f\u0085\u2028\u2029]\s*/g, " ").replace(/\t/g, " ").replace(/[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, "").trim();
  const prazoPrimeiro = (a, b) => (a.prazo || "9999").localeCompare(b.prazo || "9999") || Date.parse(a.em) - Date.parse(b.em) || 0;

  function prazoDe({ prazo }) {
    const hoje = app.estado?.hoje, dia = prazo?.slice(0, 10);
    if (!dia) return "";
    if (hoje && dia < hoje) return "venceu em " + fmtDate(dia);
    const amanha = hoje && new Date(Date.parse(hoje + "T12:00:00Z") + 86400000).toISOString().slice(0, 10);
    return "até " + (dia === hoje ? "hoje" : dia === amanha ? "amanhã" : fmtDate(dia));
  }

  // As que esperam a pessoa, uma entrada por coordenador; no fim, as dos outros chats (`fora`).
  function agrupar() {
    const grupos = new Map();
    for (const item of openDecisions().sort(prazoPrimeiro)) {
      const dono = donoDe(item);
      if (!grupos.has(dono)) grupos.set(dono, { dono, fora: !fromTeam(item), itens: [] });
      grupos.get(dono).itens.push(item);
    }
    return [...grupos.values()].sort((a, b) => a.fora - b.fora);
  }

  function painelDecisoes(no, { dizer, contar, ouvir = ouvirDe(no), naAba = () => {} }) {
    let doc = no.ownerDocument, win = doc.defaultView;  // mudam com o painel na janela própria
    const calmo = win.matchMedia("(prefers-reduced-motion: reduce)");
    const lista = h("div", { class: "dc-lista", role: "group", "aria-label": "Decisões esperando você" }), uma = h("section", { class: "dc-uma", hidden: true }), nota = h("div", { class: "dc-vazio", hidden: true });
    const mais = h("button", { type: "button", class: "dc-mais", "data-a": "mais", tabindex: "-1", "aria-hidden": "true" }), resto = h("div", { class: "dc-resto", hidden: true }, mais), velha = h("div", { class: "dc-velha", role: "status", hidden: true });
    const raiz = h("div", { class: "dc" }, velha, h("div", { class: "dc-area" }, lista, uma, nota), resto);
    mais.innerHTML = "Mais" + svg(DESCE);
    no.append(raiz);
    const troca = criarTroca(raiz, ouvir);
    // `aberta` guarda a decisão que a pessoa abriu, e não o lugar dela: se sair da lista, continua na tela, com o aviso.
    let visivel = false, grupos = [], aberta = null, tocada = "", visto = {}, fechando = null;
    let outros = false, pedida = "", buscando = false;  // "Outros chats" aberta; a decisão pedida de fora, ainda por abrir
    let naLista = false, apertou = 0, pendente = false;  // o mouse na lista, a hora em que apertou nela e se há novidade esperando
    const vigia = relogioDe();
    const estados = new Map();  // por decisão: copia, copiando, abrindo, chat, busca, texto, erro, inteira
    // Pergunta nova com a mesma chave começa do zero, e o pedido que ainda volta grava no estado antigo, que ninguém lê.
    function estadoDe(item) {
      const marca = marcaDe(item);
      if (estados.get(item.chave)?.marca !== marca) estados.set(item.chave, { marca });
      return estados.get(item.chave);
    }
    const viva = (item) => { const marca = marcaDe(item); return agrupar().some((grupo) => grupo.itens.some((outro) => marcaDe(outro) === marca)); };
    const achar = (chave) => grupos.flatMap((grupo) => grupo.itens).find((item) => item.chave === chave);
    const grupoDe = (item) => grupos.find((grupo) => grupo.dono === donoDe(item));
    // O Trocar de quem é da equipe não mistura os outros chats.
    const vizinhos = (item) => grupos.filter((grupo) => !grupo.fora || !fromTeam(item));
    const faixa = () => (raiz.clientWidth < 500 ? 0 : raiz.clientWidth < 680 ? 1 : 2);

    // Peças
    const desenho = (nome) => { const marca = h("span", { class: "dc-i", "aria-hidden": "true" }); marca.innerHTML = svg(nome); return marca; };
    function balao(item, lado) {
      return h("span", { class: "dc-ag", "data-chave": "ag" }, forma("balao", frenteDe(item) ? rosto(item) : { nome: "" }, lado), permissao(item) ? h("i", { class: "ap-pausa" }) : null);
    }
    const certo = (texto) => h("span", { class: "dc-ok", "data-chave": "ok" }, desenho(CERTO), texto);

    // Onde colar, depois de copiada: o chat pode estar no terminal ou em outro computador.
    function colar(item, naAberta) {
      const { abrindo, chat } = estadoDe(item);
      if (abrindo) return "Abrindo o chat";
      if (chat?.modo === "comando") return naAberta ? "Cole no chat do terminal" : "O chat está no terminal: abra e veja.";
      if (chat?.modo === "longe") return "O chat está em outro computador" + (naAberta ? "" : ".");
      return `Cole no ${destino(item) || "chat"} com Ctrl+V` + (naAberta ? "" : ".");
    }

    // Em cima, quem fala; no cartão, só a pergunta. A resposta e o aviso usam o mesmo lugar dela: trocar um pelo outro não move nada.
    function cartao(grupo, i, { length }) {
      const { saiu, fora, itens: [item, ...outras] } = grupo, copia = saiu ? "" : estadoDe(item).copia, passou = saiu || copia, prazo = prazoDe(item), recomenda = Boolean(item.recomendacao);
      const aviso = saiu ? "Já não espera por você." : copia === "ok" ? colar(item) : copia ? "Não copiou. Abra a decisão e copie a resposta." : "";
      const mais = outras.length && !passou ? outras.length : 0;
      return h("div", { class: ["dc-item", recomenda && "responde", passou && "passou", tocada === item.chave && "ve", !fora && i === length - 1 && "ultima"].filter(Boolean).join(" "), "data-chave": item.chave },
        h("button", { type: "button", class: "dc-alvo", "data-a": "abrir", "data-k": item.chave, "data-foco": "a" + item.chave,
          "aria-label": [nomeDe(item), permissao(item) ? "pede permissão" : prazo || tempo(item.em), mais ? `mais ${mais} ${mais > 1 ? "perguntas" : "pergunta"}` : "", aviso || fala(item)].filter(Boolean).join(", ") }),
        h("div", { class: "dc-esq" }, balao(item, 36), h("small", { class: !fora && !i && grupos.length > 1 ? "forte" : null }, tempo(item.em))),
        h("div", { class: "dc-quem" + (frenteDe(item) ? " coord" : ""), ...cores(item) },
          passou ? null : permissao(item) ? h("small", { class: "pede" }, "Pede permissão") : prazo ? h("small", { class: "prazo" }, maiuscula(prazo)) : null,
          h("b", {}, nomeDe(item)), mais ? h("small", { class: "extra" }, "+" + mais) : null),
        h("div", { class: "dc-lado" }, saiu ? null : copia === "ok" ? certo("Copiada") : recomenda && !copia
          ? h("button", { type: "button", class: "dc-bt", "data-a": "responder", "data-k": item.chave, "data-foco": "r" + item.chave, "aria-label": "Responder com o recomendado: " + item.recomendacao }, tocada === item.chave ? "Copiar" : "Responder") : desenho(SETA)),
        h("div", { class: "dc-fala" }, h("p", { class: "dc-q" }, fala(item)), recomenda ? h("p", { class: "dc-rec" }, h("span", {}, "Resposta: "), item.recomendacao) : null, aviso ? h("p", { class: "dc-aviso" }, aviso) : null));
    }

    // Na lista: os coordenadores e, no fim, a linha recolhida dos outros chats.
    function linhas() {
      const dentro = grupos.filter((grupo) => !grupo.fora), fora = grupos.filter((grupo) => grupo.fora), esperam = fora.flatMap((grupo) => (grupo.saiu ? grupo.itens.slice(1) : grupo.itens));
      const pedem = outros ? 0 : esperam.filter(permissao).length;
      return [dentro.length ? dentro.map(cartao) : calma(),
        fora.length ? h("button", { type: "button", class: "dc-outros", "data-chave": "outros", "data-a": "outros", "data-foco": "outros", "aria-expanded": String(outros) }, desenho(SETA), h("span", {}, "Outros chats"), h("small", {}, esperam.length),
          pedem ? h("small", { class: "pede" }, pedem > 1 ? pedem + " pedem permissão" : "1 pede permissão") : null) : null,
        outros ? fora.map(cartao) : null];
    }

    function motivo(item) {
      const quando = tempo(item.em), prazo = prazoDe(item), primeira = grupos.length > 1 && grupos[0].itens[0].chave === item.chave;
      if (permissao(item)) return h("small", { class: "pede" }, ["Pede permissão", quando].filter(Boolean).join(", "));
      return h("small", {}, prazo ? (primeira ? "A mais urgente, " + prazo : prazo.startsWith("até") ? "Responder " + prazo : prazo.replace("v", "V")) : primeira ? "A mais antiga, " + quando : quando === "agora" ? "Chegou agora" : quando ? "Espera há " + quando : "");
    }

    // Marca só a decisão, a aberta ou outra do mesmo coordenador. Não responde ao chat nem mexe no card.
    const marcas = (item, foco = "") => h("div", { class: "dc-marcas", "data-chave": "marcas" }, [["depois", "Deixar para depois"], ["descartada", "Descartar"]].map(([marca, texto]) =>
      h("button", { type: "button", class: foco ? null : "botao discreto", "data-a": "marcar", "data-k": item.chave, "data-marca": marca, "data-foco": marca + foco, "aria-label": foco ? `${texto}: ${assunto(item)}` : null }, texto)));
    const saida = (item) => ({ depois: "Deixada para depois.", descartada: "Descartada." })[app.decisoes?.itens.find((outra) => outra.chave === item.chave)?.marca] || "Já não espera por você.";

    // Todo estado ocupa a mesma altura: ao responder, o que está embaixo não se move. "Abrir o chat" fica sempre à vista,
    // menos quando o botão principal já é ele; decisão sem chat não reserva o lugar.
    function resolver(item, saiu) {
      const { copia, chat, comandoCopiado, busca, velha: passou } = estadoDe(item);
      if (passou && !saiu) return busca === "erro" ? [] : [h("div", { class: "dc-resolve" }, h("p", { class: "dc-feito", "data-chave": "feito" }, "A pergunta mudou. Lendo a nova."))];
      const onde = destino(item), feito = (dentro) => h("p", { class: "dc-feito", "data-chave": "feito" }, dentro);
      const recomendado = item.recomendacao ? h("div", { class: "dc-bloco", "data-chave": "rec" }, h("small", {}, "Recomendado"), h("span", {}, item.recomendacao)) : null;
      const abrir = onde !== "chat" || !item.recomendacao ? null : item.link ? h("a", { class: "botao discreto", "data-chave": "ir", "data-foco": "ir", href: item.link }, "Abrir o chat")
        : h("button", { type: "button", class: "botao discreto", "data-chave": "ir", "data-foco": "ir", "data-a": "ir", "data-k": item.chave }, "Abrir o chat");
      const sair = h("button", { type: "button", class: "botao discreto", "data-chave": "sair", "data-foco": "ir", "data-a": "recolher" }, grupos.length ? "Ver as outras" : "Fechar a decisão");
      const acao = (nome, texto) => h("button", { type: "button", class: "botao primario", "data-chave": "faz", "data-a": nome, "data-k": item.chave, "data-foco": "faz" }, texto);
      return [h("div", { class: "dc-resolve" }, recomendado,
        saiu ? feito(saida(item)) : copia === "ok" ? feito(certo("Copiada. " + colar(item, true))) : copia ? feito("Não copiou. Copie o texto acima.")
          : item.recomendacao ? acao("responder", "Responder com o recomendado") : onde ? acao("ir", "Responder no " + onde) : null),
      saiu || abrir ? h("div", { class: "dc-pe" }, saiu ? sair : abrir) : null,
      saiu ? null : marcas(item),
      saiu || !chat ? null : chat.modo !== "comando" ? h("p", { class: "dc-nota" }, chat.texto) : h("div", { class: "dc-comando" }, h("small", {}, "O chat está no terminal. Para continuar nele:"), h("pre", {}, chat.texto),
        h("button", { type: "button", class: "botao", "data-a": "comando", "data-foco": "comando" }, comandoCopiado ? "Comando copiado" : "Copiar o comando"))];
    }

    function decisao({ item, saiu }) {
      const largo = faixa(), corpo = CORPO.find(([ate]) => pergunta(item).length <= ate)[largo ? 2 : 1], { erro, velha: passou } = estadoDe(item), recusada = passou || EMPRESA.test(erro), { se_sim: sim, se_nao: nao, sobre } = recusada ? {} : item.campos || {};
      const seja = (nome, texto) => (texto ? h("p", { class: "dc-seja" }, h("b", {}, nome), h("span", {}, texto)) : null);
      const porque = sobre ? h("p", { class: "dc-sobre", "data-chave": "sobre" }, largo ? sobre : sobre.split(/(?<=[.!?])\s+/)[0]) : null, lado = [seja("Se sim", sim), seja("Se não", nao), largo ? porque : null].filter(Boolean);
      const outras = (grupoDe(item)?.itens || []).filter((outra) => outra.chave !== item.chave);
      const fim = [largo ? null : porque, item.tarefa && item.tarefa_titulo ? h("button", { type: "button", class: "dc-card", "data-a": "card", "data-k": item.tarefa, "data-foco": "card" }, h("b", {}, item.tarefa_titulo), item.numero ? h("span", {}, "@" + item.numero) : null) : null,
        outras.length ? h("div", { class: "dc-tambem" }, h("p", {}, nomeDe(item) + " também pergunta"), outras.map((outra) => h("div", { "data-chave": outra.chave }, h("button", { type: "button", "data-a": "outra", "data-k": outra.chave, "data-foco": "o" + outra.chave }, desenho(SETA), h("span", {}, longa(outra) ? assunto(outra) : pergunta(outra))), marcas(outra, outra.chave)))) : null].filter(Boolean);
      const voltar = grupos.length > 1 || saiu || !fromTeam(item);
      return [h("header", { class: "dc-cab" }, balao(item, 42), h("div", { class: "dc-cab-t" }, h("b", {}, item.frente?.nome || !item.numero || !item.tarefa_titulo ? nomeDe(item) : "@" + item.numero), motivo(item)),  // sem coordenador, o título já está embaixo
        vizinhos(item).length > 1 ? h("button", { type: "button", class: "dc-trocar", "data-a": "trocar", "data-trocar": true, "data-foco": "trocar", "aria-haspopup": "menu", "aria-expanded": String(troca.aberta()) }, h("span", { class: "dc-quadros", "aria-hidden": "true" }, h("i"), h("i"), h("i"), h("i")), "Trocar") : null,
        voltar ? h("button", { type: "button", class: "dc-recolhe", "data-a": "recolher", "data-foco": "recolher", "aria-label": "Fechar a decisão e ver todas" }, desenho(SETA)) : null),
      h("div", { class: "dc-rola" }, h("div", { class: "dc-pg" },
        h("div", { class: "dc-principal" + (lado.length ? "" : " so") }, h("h2", { tabindex: "-1", class: longa(item) ? "longa" : null, "data-foco": "q", style: `--fq:${corpo}px` },
          longa(item) ? pergunta(item).split(/(?<=\?)\s+/).map((parte) => h("span", {}, parte)) : pergunta(item)), resolver(item, saiu)),
        lado.length ? h("div", { class: "dc-ladob" }, lado) : null, temResposta(item) ? resposta(item) : null, fim.length ? h("div", { class: "dc-fim" }, fim) : null))];
    }

    // Resposta inteira: buscada ao abrir e guardada na própria decisão. A que chega tarde não tem como aparecer em outra.
    function resposta(item) {
      const { busca, texto, erro, inteira, velha: passou } = estadoDe(item), empresa = EMPRESA.test(erro);
      if (busca === "erro" && !passou && ANDANDO.test(erro)) return h("p", { class: "dc-nota", "data-chave": "r" + item.chave }, ESPERANDO);
      return h("div", { class: "dc-resposta" + (inteira ? " inteira" : ""), role: "region", tabindex: "-1", "data-chave": "r" + item.chave, "data-foco": "resposta", "aria-label": "Resposta inteira", "aria-busy": String(busca === "lendo") },
        h("h3", {}, "Resposta inteira", busca === "lendo" ? h("small", {}, "Buscando") : null),
        busca === "ok" ? [h("div", { class: "dc-texto" }, markdown(texto)), h("div", { class: "dc-ler" }, h("button", { type: "button", class: "botao discreto", "data-a": "inteira", "data-foco": "inteira", "aria-expanded": String(Boolean(inteira)) }, inteira ? "Mostrar menos" : "Ler inteira", desenho(DESCE)))]
          : busca === "erro" ? h("div", { class: "dc-falha" }, h("p", {}, empresa ? "Conteúdo da empresa: abra no computador do trabalho." : passou ? "A pergunta mudou, e a lista não foi lida de novo." : "Não carregou. Você já pode responder com o que está acima."), empresa ? null : h("button", { type: "button", class: "botao", "data-a": "denovo", "data-foco": "denovo" }, "Tentar de novo"))
            : h("div", { class: "dc-linhas", "aria-hidden": "true" }, h("i"), h("i"), h("i")));
    }
    async function buscar(item, estado) {
      try {
        const lido = await chatRequest("/api/decisoes/" + encodeURIComponent(item.chave));
        if (lido.espera_desde && lido.espera_desde !== item.espera_desde) return trocada(item, estado);
        Object.assign(estado, { texto: lido.texto, busca: "ok", erro: "", velha: false });
      } catch (falha) { Object.assign(estado, { busca: "erro", erro: String(falha.message) }); }
      if (!visivel || !aberta || estadoDe(aberta.item) !== estado) return;
      desenhar();
      if (estado.busca === "ok" && !calmo.matches) uma.querySelector(".dc-texto")?.animate([{ opacity: 0 }, { opacity: 1 }], 280);
      dizer(estado.busca === "ok" ? "Resposta inteira na tela" : ANDANDO.test(estado.erro) ? ESPERANDO : "A resposta não carregou");
    }
    // A resposta já é de outra pergunta, e a recomendação na tela é da anterior: nada se responde até a lista ser relida.
    async function trocada(item, estado) {
      estado.velha = true;
      desenhar();
      for (const espera of [0, 1000]) {
        if (espera) await new Promise((fim) => setTimeout(fim, espera));  // a leitura que já estava no ar pode ser a antiga
        await loadDecisions();
        if (!viva(item)) return atualizar(item);
      }
      Object.assign(estado, { busca: "erro", erro: "" });
      desenhar();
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

    // Tela
    const calma = () => h("div", { class: "dc-calma" }, h("h2", {}, "Nenhuma decisão esperando você"), h("p", {}, "Quando um coordenador perguntar, a decisão aparece aqui."));
    const lugar = () => h("div", { class: "dc-item dc-vazia" }, h("div", { class: "dc-esq" }, h("i")), h("div", { class: "dc-quem" }, h("i")), h("div", { class: "dc-fala" }, h("i"), h("i")));
    function vazio() {
      const lendo = !app.decisoes || !app.estado, falhou = app.decisoes?.erro;
      if (lendo) return h("div", { class: "dc-lendo", role: "status", "aria-label": "Lendo as decisões" }, lugar(), lugar(), lugar());
      if (falhou) return h("div", { class: "dc-falha" }, h("p", {}, "As decisões não foram lidas."), h("button", { type: "button", class: "botao", "data-a": "reler", "data-foco": "reler" }, "Tentar de novo"));
      return calma();
    }
    // Com o mouse ou o teclado na lista, cada cartão fica onde está e com o texto que tinha: o que sumiu avisa no lugar e o resto entra depois.
    const segura = () => !aberta && grupos.length && (naLista || lista.querySelector(":focus-visible"));
    function arrumar(novos) {
      const antes = grupos;
      pendente = false;
      if (!app.decisoes || !app.estado || !segura()) return novos;
      const ficam = antes.map(({ dono, fora, itens: [frente, ...resto] }) => {
        const vivos = novos.find((grupo) => grupo.dono === dono)?.itens || [], acha = (item) => vivos.find((outro) => outro.chave === item.chave), agora = acha(frente), outros = resto.map(acha).filter(Boolean);
        if (agora) return { dono, fora, itens: [marcaDe(agora) === marcaDe(frente) ? agora : frente, ...outros] };
        if (app.decisoes.itens.some((item) => item.chave === frente.chave)) return null;  // bloqueada ou marcada: sai já
        return { dono, fora, itens: [frente, ...outros], saiu: true };
      }).filter(Boolean);
      const ordem = (lista) => lista.map((grupo) => grupo.itens.map(marcaDe) + (grupo.saiu || "")).join();
      pendente = ordem(ficam) !== ordem(novos);
      return ficam;
    }
    // A pessoa agiu num cartão que mudou: só ele troca já, mesmo com a lista parada.
    function atualizar(item) {
      const agora = agrupar().flatMap((grupo) => grupo.itens).find((outro) => outro.chave === item.chave);
      if (agora) grupos = grupos.map((grupo) => (grupo.itens[0].chave === item.chave ? { ...grupo, itens: [agora, ...grupo.itens.slice(1)] } : grupo));
      desenhar();
    }
    function desenhar(foco) {
      if (!visivel || !raiz.clientWidth) return;
      const largo = faixa(), rola = uma.querySelector(".dc-rola"), alto = rola?.scrollTop || 0, altoLista = lista.scrollTop, tinha = raiz.contains(doc.activeElement) ? doc.activeElement.dataset.foco : null;
      visto = { decisoes: app.decisoes, estado: app.estado, em: Date.now() };
      const novos = app.estado ? agrupar() : [];
      grupos = arrumar(novos);
      let pede = null, outra = false;
      if (aberta) {
        const agora = achar(aberta.item.chave);
        outra = Boolean(agora) && marcaDe(agora) !== marcaDe(aberta.item);
        aberta = agora ? { item: agora, saiu: false } : { item: aberta.item, saiu: !app.decisoes?.erro };
        const estado = estadoDe(aberta.item);
        if (agora && temResposta(agora) && !estado.busca) { estado.busca = "lendo"; pede = estado; }
      }
      contar(grupos.filter((grupo) => !grupo.fora).reduce((soma, grupo) => soma + grupo.itens.length - (grupo.saiu ? 1 : 0), 0));  // junto com a lista
      velha.hidden = !(app.decisoes?.erro || app.decisoes?.falhou) || !(grupos.length || aberta) || Boolean(aberta && estadoDe(aberta.item).velha);  // a decisão aberta já avisa
      patchChildren(velha, h("div", {}, velha.hidden ? null : [h("span", {}, "Lista desatualizada: a leitura falhou."), h("button", { type: "button", class: "botao discreto", "data-a": "reler", "data-foco": "reler" }, "Tentar de novo")]));
      ["est", "med", "amp"].forEach((nome, i) => raiz.classList.toggle(nome, i === largo));
      resto.hidden = true;
      nota.hidden = Boolean(grupos.length || aberta);
      patchChildren(nota, h("div", {}, nota.hidden ? null : vazio()));
      lista.hidden = !grupos.length;
      patchChildren(lista, h("div", {}, grupos.length ? linhas() : null));
      // A resposta fica à vista se tudo couber. Contam só as linhas até "Outros chats": abrir essa linha não muda as de cima.
      lista.classList.toggle("nv-rec", largo > 0);
      const fim = lista.querySelector(".dc-outros");
      if ((fim ? fim.offsetTop + fim.offsetHeight : lista.scrollHeight) > lista.clientHeight + 1) lista.classList.remove("nv-rec");
      lista.classList.toggle("sobra-um", colunas(lista) === 2 && grupos.filter((grupo) => !grupo.fora).length % 2 === 1);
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
      const pagina = uma.querySelector(".dc-rola");
      if (pagina) { pagina.style.marginRight = ""; pagina.style.marginRight = pagina.clientWidth - pagina.offsetWidth + "px"; }
      // A lista já passa 6 dos 10 px da margem: o que faltar para a barra sai do respiro do item, e o cartão não muda de largura.
      const barra = lista.offsetWidth - lista.clientWidth, cede = Math.min(barra, 4);
      lista.style.marginRight = -cede + "px";
      lista.style.setProperty("--direita", Math.max(0, 6 - barra + cede) + "px");
      if (rola) rola.scrollTop = outra ? 0 : alto;
      lista.scrollTop = altoLista;
      haMais();
      if (troca.aberta() && !troca.dono().isConnected) troca.fechar();
      const alvo = foco || tinha;
      if (alvo && doc.activeElement?.dataset?.foco !== alvo) (raiz.querySelector(`[data-foco="${CSS.escape(alvo)}"]`) || (aberta ? uma.querySelector("h2") : lista.querySelector(".dc-alvo")))?.focus({ preventScroll: true });
      if (outra) dizer("A pergunta mudou");
      if (pede) buscar(aberta.item, pede);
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
      const estado = estadoDe(item);
      Object.assign(estado, { copia: "", inteira: false, busca: estado.busca === "erro" ? "" : estado.busca });
      tocada = "";
      aberta = { item, saiu: false };
      desenhar(foco);
      uma.querySelector(".dc-rola").scrollTop = 0;
      haMais();
      if (cresce) mover((grupoDe(item)?.itens[0] || item).chave);
      else if (!calmo.matches) uma.querySelector(".dc-rola").animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: 220, easing: "ease-out" });
    }
    function recolher() {
      const { item } = aberta, volta = (grupoDe(item)?.itens[0] || item).chave;
      troca.fechar();
      if (grupos.length === 1 && grupos[0].itens[0].chave !== item.chave) return abrir(grupos[0].itens[0], { cresce: false });
      aberta = null;
      outros ||= !fromTeam(item);  // volta para o cartão de onde veio
      desenhar(grupos.length ? "a" + volta : "");
      lista.querySelector(`[data-chave="${CSS.escape(volta)}"]`)?.scrollIntoView({ block: "nearest" });
      uma.hidden = false;
      const agora = fechando = mover(volta, true);
      if (!agora) { uma.hidden = true; fill(uma); return; }
      agora.finished.then(() => { if (fechando === agora) { parar(); uma.hidden = true; fill(uma); } }, () => {});
    }
    // Cada entrada é a decisão que o texto diz: a leitura que chega com o menu aberto não troca uma pela outra.
    function abrirTroca(botao, opcoes) {
      const atual = aberta && !aberta.saiu && donoDe(aberta.item), itens = vizinhos(aberta.item).map((grupo) => (grupo.dono === atual ? aberta.item : grupo.itens[0]));
      troca.trocar(botao, itens.map((item, i) => ({ chave: String(i), atual: donoDe(item) === atual, nome: frenteDe(item) ? h("b", { class: "coord", ...cores(item) }, nomeDe(item)) : nomeDe(item), icone: balao(item, 36), marca: permissao(item) ? "pede permissão" : "", detalhe: repete(item, assunto(item)) || /^conversa( sem nome)?$/i.test(assunto(item)) ? "" : assunto(item) })), (i) => {
        const item = itens[i];
        pedida = "";
        if (aberta && !aberta.saiu && marcaDe(item) === marcaDe(aberta.item)) return botao.focus({ preventScroll: true });
        if (viva(item)) return abrir(item, { foco: "trocar", cresce: false });
        desenhar("trocar");
        dizer("Essa decisão mudou ou já não espera por você.", true);
      }, opcoes);
    }

    // Responder: copia e abre o chat, uma vez só. Sem cópia, o chat não abre sozinho: a pessoa ainda precisa do texto que está aqui.
    async function responder(item) {
      const estado = estadoDe(item);
      const mudou = () => { tocada = ""; atualizar(item); dizer("Essa decisão mudou ou já não espera por você. Leia de novo antes de responder.", true); };
      if (estado.copiando || estado.abrindo) return;
      if (estado.velha || !viva(item)) return mudou();
      const naAberta = Boolean(aberta), aqui = () => visivel && (aberta ? marcaDe(aberta.item) === estado.marca : !naAberta);
      estado.copiando = true;
      let copiou = true;
      try { await win.navigator.clipboard.writeText(limpo(item.recomendacao)); } catch (falha) { copiou = false; }
      estado.copiando = false;
      tocada = "";
      if (!viva(item)) return mudou();
      estado.copia = copiou ? "ok" : "falhou";
      // A pessoa foi para outra enquanto copiava: o foco e o chat não vão atrás da que ficou.
      const avisar = () => { desenhar(); dizer(`${copiou ? "Resposta copiada" : "Não copiou a resposta"}, de ${nomeDe(item)}: “${fala(item)}”`, true); };
      if (!aqui()) return avisar();
      const indo = copiou && ir(item, aqui);
      desenhar(aberta ? "ir" : "a" + item.chave);
      await indo;
      if (!aqui()) return avisar();
      dizer(copiou ? "Copiada. " + colar(item, true) : "Não copiou. Copie o texto da decisão.");
    }
    const seguir = (endereco) => {
      const link = h("a", { href: endereco, hidden: true });
      raiz.append(link);
      link.click();
      link.remove();
    };
    // Nunca mexe na área de transferência, que pode estar com a resposta: o comando do terminal aparece na tela.
    async function ir(item, aqui = () => true) {
      const estado = estadoDe(item);
      if (item.link) return seguir(item.link);
      if (!item.chat) return item.tarefa ? (naAba(), openTask(item.tarefa)) : null;
      if (estado.abrindo) return;
      estado.abrindo = true;
      try {
        const lido = await chatRequest("/api/conversas", { acao: "abrir", agente: item.chat.agente, conversa: item.chat.conversa });
        estado.chat = lido.modo === "comando" ? { modo: "comando", texto: lido.texto } : lido.modo !== "aviso" ? null
          : /não está nesta máquina/.test(lido.texto) ? { modo: "longe", texto: "Este chat está em outro computador. Responda por lá." } : { modo: "aviso", texto: lido.texto };
        if (lido.modo === "link" && aqui()) seguir(lido.url);
      } catch (falha) { estado.chat = { modo: "aviso", texto: "O chat não abriu: " + falha.message }; }
      estado.abrindo = false;
      desenhar();
      if (estado.chat) dizer(estado.chat.modo === "comando" ? "O chat está no terminal. O comando está na tela." : estado.chat.texto);
    }
    // Copiar o comando tira a resposta da área de transferência: o botão de responder volta, para copiá-la depois.
    async function copiarComando() {
      const estado = estadoDe(aberta.item);
      try { await win.navigator.clipboard.writeText(estado.chat.texto); } catch (falha) { return dizer("Não copiou. Copie o comando da tela.", true); }
      Object.assign(estado, { copia: "", comandoCopiado: true });
      desenhar("comando");
      dizer("Comando copiado. Cole no terminal e volte para copiar a resposta.", true);
    }

    const ACOES = {
      abrir: (k) => { const item = achar(k); pedida = ""; if (item) abrir(item); },  // quem escolheu outra não é mais levado à pedida
      outra: (k) => { const item = achar(k); pedida = ""; if (item) abrir(item, { cresce: false }); },
      recolher,
      responder(k, botao, e) {
        const item = achar(k);
        if (!item) return;
        if (e.pointerType === "touch" && botao.matches(".dc-bt") && !lista.classList.contains("nv-rec") && tocada !== k) { tocada = k; desenhar(); return dizer("Resposta: " + item.recomendacao); }
        responder(item);
      },
      ir: () => ir(aberta.item),
      marcar: (k, botao, e) => markDecisions([k], botao.dataset.marca, { keyboard: e.detail === 0, back: () => desenhar(aberta?.item.chave === k ? "q" : "o" + k) }),
      comando: copiarComando,
      card: (k) => { naAba(); openTask(k); },
      trocar(k, botao) {
        if (!troca.aberta()) return abrirTroca(botao, { foco: true, prender: true });
        if (troca.presa()) return troca.fechar(true);
        troca.prender();
        troca.focar();
      },
      denovo() { uma.querySelector(".dc-resposta").focus({ preventScroll: true }); estadoDe(aberta.item).busca = ""; desenhar(); },
      inteira() {
        const estado = estadoDe(aberta.item);
        estado.inteira = !estado.inteira;
        desenhar("inteira");
        if (estado.inteira) uma.querySelector(".dc-resposta").scrollIntoView({ block: "start", behavior: calmo.matches ? "auto" : "smooth" });
      },
      mais() { const quem = rolando(); quem?.scrollBy({ top: quem.clientHeight * 0.7, behavior: calmo.matches ? "auto" : "smooth" }); },
      reler: () => ler(true),
      outros() { outros = !outros; desenhar("outros"); },
    };
    const UMA_VEZ = ["abrir", "outra", "responder", "ir", "comando", "marcar"];
    raiz.addEventListener("click", (e) => {
      const botao = e.target.closest("[data-a]"), item = e.target.closest(".dc-item");
      apertou = 0;
      // O segundo clique do duplo cai no que apareceu no lugar: não vale para nada que copie ou abra.
      if (e.detail > 1 && (UMA_VEZ.includes(botao?.dataset.a) || e.target.closest("a[href]"))) return e.preventDefault();
      if (tocada && item?.dataset.chave !== tocada) { tocada = ""; desenhar(); }
      if (botao && raiz.contains(botao)) ACOES[botao.dataset.a](botao.dataset.k, botao, e);
    });
    // Enquanto o botão está apertado, a leitura nova espera: o clique vale para o cartão que estava ali.
    lista.addEventListener("pointerdown", () => { apertou = Date.now(); });
    for (const fim of ["pointerup", "pointercancel"]) ouvir("janela", fim, () => { if (apertou) setTimeout(() => { apertou = 0; }); }, true);
    lista.addEventListener("pointerenter", (e) => { naLista = e.pointerType !== "touch"; });
    lista.addEventListener("pointerleave", () => { naLista = false; });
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
    const sozinha = () => { if (!aberta && grupos.length === 1 && !grupos[0].fora) abrir(grupos[0].itens[0], { foco: raiz.contains(doc.activeElement) ? "q" : "", cresce: false }); };
    async function ler(foi) {
      if (!app.decisoes || app.decisoes.erro || app.decisoes.falhou) await loadDecisions();
      if (!visivel) return;
      desenhar(foi ? "a" : "");
      sozinha();
      atender();
    }
    // Abre a decisão pedida de fora ("Ver em Decisões"), assim que há lista; a que já saiu, diz.
    async function atender() {
      if (!pedida || buscando || !visivel || !raiz.clientWidth || !app.decisoes || !app.estado) return;
      const chave = pedida, procurar = () => agrupar().flatMap((grupo) => grupo.itens).find((item) => item.chave === chave);
      let item = procurar();
      if (!item && !app.decisoes.atualizando) {  // pode ser mais nova que a última leitura
        buscando = true;
        await loadDecisions();
        buscando = false;
        if (pedida !== chave) return atender();
        item = procurar();
      }
      if (!visivel) return;
      const leitura = app.decisoes, falhou = leitura.erro || leitura.falhou;
      // O servidor devolveu a lista guardada e ainda lê: o pedido fica, e conferir() o traz quando ela chegar.
      if (!item && leitura.atualizando && !falhou) return;
      pedida = "";
      if (!item) {
        desenhar();
        const marcada = leitura.itens.find((outra) => outra.chave === chave)?.marca;
        return dizer(marcada === "depois" ? "Essa decisão foi deixada para depois: está na tela Decisões, em “Deixadas para depois”."
          : marcada === "descartada" ? "Essa decisão foi descartada: está na tela Decisões, em “Descartadas”."
          : marcada ? "Essa decisão já foi marcada como resolvida: está na tela Decisões, em “Já resolvi”."
            : falhou ? "Não consegui ler as decisões. Tente de novo." : "Essa decisão já não espera por você.", true);
      }
      grupos = agrupar();
      outros ||= !fromTeam(item);
      abrir(item, { cresce: false });
    }
    const conferir = () => { atender(); if (!doc.hidden && Date.now() - apertou > 5000 && (pendente && !segura() || visto.decisoes !== app.decisoes || visto.estado !== app.estado || Date.now() - visto.em > 60000)) desenhar(); };
    window.addEventListener("decisoes:marcadas", () => desenhar());  // o aviso sai na aba do Tasks, esteja o painel onde estiver
    let medida = "", tamanho;
    const medir = () => {
      tamanho?.disconnect();
      tamanho = new win.ResizeObserver(() => { const agora = raiz.clientWidth + "x" + raiz.clientHeight; if (visivel && agora !== medida) { medida = agora; desenhar(); atender(); } });
      tamanho.observe(raiz);
    };
    medir();

    return {
      acoes: SNAPSHOT || !TOKEN ? [] : [decisionAlertButton("pn-bt")],
      janela: true,
      antesDeTrocarJanela() { troca.fechar(); },
      aoTrocarJanela() {
        vigia.parar();
        parar();
        doc = no.ownerDocument; win = doc.defaultView;
        medir();
        if (!visivel) return;
        vigia.cada(win, conferir, 1000);
        desenhar();
      },
      aoMostrar(sim, voltou) {
        vigia.parar();
        visivel = sim;
        naLista = false;
        if (!sim) { troca.fechar(); pedida = ""; return parar(); }
        if (!voltou) outros = false;  // sempre fechada ao abrir; de volta de oculta, fica como estava
        grupos = agrupar();
        if (!voltou && aberta && !achar(aberta.item.chave)) aberta = null;  // saiu da lista com o painel fechado: não há o que avisar; oculto, avisa
        vigia.cada(win, conferir, 1000);
        desenhar();
        ler();
        loadDecisionAlert();
      },
      aoEsc() {
        if (troca.fechar(true)) return true;
        if (!aberta || grupos.length < 2 && !aberta.saiu && fromTeam(aberta.item)) return false;
        recolher();
        return true;
      },
      aoFocar(chave) { pedida = chave; atender(); },
      padrao() { aberta = null; estados.clear(); desenhar(); },
    };
  }

  window.Paineis.painelDecisoes = painelDecisoes;
  // A faixa mini lê e responde pelas mesmas regras do painel.
  window.Paineis.decisoes = { agrupar, marcaDe, limpo, pergunta, fala, temResposta, frenteDe, cores, nomeDe, permissao, prazoDe };
  window.Paineis.conteudos.push({ id: "decisoes", nome: "Decisões", montar: painelDecisoes,
    desenho: '<path d="M2.5 3h11v8H8l-3 2.5V11H2.5z"/><path d="M5.5 7l1.8 1.8L10.8 5.4"/>' });
})();
