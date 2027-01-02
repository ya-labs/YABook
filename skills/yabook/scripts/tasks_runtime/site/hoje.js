// Aba Hoje de Uso e atividade (#1339): a fila de um dia, com o atrasado em cima e o que roda sozinho ao lado. Lê `/api/calendario`
// de hoje a seis dias depois e usa as contas do calendario.js, que carrega antes. Grava só pela rota `/api/salvar`.
"use strict";

(() => {
  const { soma, hoje: relogio, dm, maiuscula, acertar, nadaLido, comProblema, itensDe, daRotina, abrirItem } = window.Calendario.pecas;
  let agora = "";  // o dia do desenho em curso: uma conta só, e a mesma em toda a tela
  const hoje = () => agora || relogio();
  const DIAS = 7, LINHAS = 2, SO_ATRASADAS = 4, TENTATIVAS = 3, NO_POR = 6, ADIANTADA = 10000;
  const FALHA = "O Tasks não respondeu. Elas continuam guardadas.";
  const SINAIS = { rodou: ["check", "rodou"], rodou_atrasada: ["check", "rodou atrasada"], falhou: ["fechar", "falhou"], sem_registro: ["ajuda", "sem registro"], aguardando: [null, "aguardando registro"], desligada: ["pausa", "desligada"] };
  const ui = { no: null, dia: "", dados: null, falhou: false, lendo: null, leitura: null, tentativas: 0, todas: false, nova: "", itens: new Map(), por: null, inicio: "", quando: 0, envio: null, texto: "", avisos: 0, lida: -1 };

  const abaAberta = () => currentView() === "semana" && weekTab() === "hoje";
  const dias = () => Array.from({ length: DIAS }, (_, n) => soma(hoje(), n));
  const noDia = (dia) => (dia === hoje() ? "hoje" : `${[0, 6].includes(new Date(dia + "T12:00:00").getDay()) ? "no" : "na"} ${longDay(dia)}, ${Number(dia.slice(8))}`);
  const quantas = (n) => `${n} ${n === 1 ? "tarefa" : "tarefas"}`;
  const desde = (dia) => (dia > soma(hoje(), -28) ? `${longDay(dia)}, ${Number(dia.slice(8))}` : dm(dia) + (dia.slice(0, 4) === hoje().slice(0, 4) ? "" : "/" + dia.slice(0, 4)));
  const buscando = () => Boolean((app.busca || "").trim());

  // Leitura -----------------------------------------------------------------
  // Sobe a cada gravação desta página, a cada estado lido e a cada aviso de mudança: a leitura que começou antes não vale mais.
  const versao = () => generation + ui.avisos;
  function ler(porTras = false) {
    if (document.hidden) return Promise.resolve();
    if (ui.lendo?.versao === versao() && ui.inicio === hoje()) return ui.leitura;  // já em curso, e nada mudou depois dela
    if (!porTras) ui.tentativas = 0;
    const inicio = ui.inicio = hoje(), vez = ui.lendo = { versao: versao() };  // a resposta de um pedido antigo não passa por cima da nova
    ui.versao = vez.versao;
    let igual = false;
    const velha = () => vez !== ui.lendo || vez.versao !== versao();
    return ui.leitura = chatRequest(`/api/calendario?inicio=${inicio}&fim=${soma(inicio, DIAS - 1)}`).then((dados) => {
      if (velha()) return;
      const falhava = ui.falhou, texto = JSON.stringify({ ...dados, agora: "" });
      ui.falhou = nadaLido(dados) || dados.hoje !== inicio && inicio === hoje();  // o servidor em outro dia não serve, e a tela não espera para sempre
      igual = !falhava && !ui.falhou && texto === ui.texto;
      if (!ui.falhou) Object.assign(ui, { dados: acertar(dados), quando: Date.now(), texto, lida: vez.versao });
    }, () => { if (!velha()) ui.falhou = true; }).then(() => {
      if (vez !== ui.lendo) return;
      ui.lendo = null;
      if (vez.versao !== versao()) return abaAberta() ? ler(true) : undefined;  // gravaram durante a leitura
      const falta = ui.falhou || !ui.dados || ["prazos", "lembretes", "rotinas"].some((nome) => !ui.dados.fontes[nome].lido);
      retryLater("hoje", falta && ui.tentativas < TENTATIVAS, () => { if (abaAberta()) { ui.tentativas += 1; ler(true); } });
      if (!abaAberta() || !ui.no) return;
      if (inicio !== hoje()) ler(true);  // o dia virou durante a leitura
      if (!igual) desenhar();
    });
  }
  const recente = () => Boolean(lida()) && !ui.falhou && Date.now() - ui.quando < ADIANTADA && ui.lida === versao();
  // Quem está para abrir a aba já pede a leitura: ela entra com as tarefas, num desenho só.
  function adiantar() {
    if (!SNAPSHOT && app.estado && !ui.no?.isConnected && !recente()) ler();
  }
  // A virada do dia e qualquer mudança nos dados pedem outra leitura.
  function conferir() {
    if (ui.inicio !== hoje() || ui.versao !== versao()) ler(true);
  }
  // A leitura de ontem não serve: as contas do dia seriam as do dia errado.
  const lida = () => (ui.dados?.hoje === hoje() ? ui.dados : null);

  // O que aparece -------------------------------------------------------------
  function arrumar(dados) {
    const cards = new Map(app.estado.tarefas.map((card) => [card.id, card])), busca = (app.busca || "").trim().toLowerCase(), todos = itensDe(dados);
    const acha = ({ titulo, card }) => !busca || cards.has(card?.id) && filtered([cards.get(card.id)]).length > 0 || [titulo, card?.numero && "@" + card.numero, card?.titulo].filter(Boolean).join(" ").toLowerCase().includes(busca);
    // Rotina que espera a pessoa é tarefa, até ter registro de feita. A que falhou hoje fica na fila; a de outro dia e a sem registro, só em Atrasado.
    const daPessoa = (rotina) => ["pessoa", "pedido"].includes(rotina.quem), falhouHoje = new Set(todos.filter((item) => item.e === "falhou" && item.dia === dados.hoje).map((item) => item.rotina));
    const passou = (rotina) => daPessoa(rotina) && comProblema(rotina) && !(rotina.ultima_falha && falhouHoje.has(rotina)), quando = (rotina) => rotina.ultima_falha?.data || rotina.atrasada;
    const minha = (item) => item.tipo === "rotina" && daPessoa(item.rotina) && !["rodou", "rodou_atrasada"].includes(item.e) && !(item.e === "sem_registro" && passou(item.rotina));
    const passadas = dados.rotinas.filter(passou).map((rotina) => ({ ...daRotina(rotina), dia: quando(rotina).slice(0, 10), hora: quando(rotina).slice(11), passou: true }));
    // Com hora, pela hora; depois o que vence no dia; depois o que não diz hora.
    const ordem = (item) => (item.hora ? "0" + item.hora : item.tipo === "card" ? "1" : "2");
    const tarefas = [...passadas, ...todos.filter((item) => ["card", "lembrete"].includes(item.tipo) || minha(item))].filter(acha).sort((a, b) => ordem(a).localeCompare(ordem(b)));
    ui.itens = new Map([...todos, ...passadas].map((item) => [item.k, item]));
    return { todos, tarde: tarefas.filter((item) => item.passou || item.dia < dados.hoje).sort((a, b) => b.dia.localeCompare(a.dia)), do: (dia) => tarefas.filter((item) => item.dia === dia && !item.passou),
      passo: (item) => (item.tipo === "card" && cards.get(item.card?.id)?.proximo_passo) || "" };
  }
  // Rotina com problema de outro dia também conta hoje, até haver registro bom.
  function sozinhas(dados, todos, dia) {
    const grave = { falhou: "0", sem_registro: "1" }, peso = (item) => (grave[item.e] || "2") + (item.hora || "99");
    const linhas = todos.filter((item) => item.tipo === "rotina" && item.sozinho && item.dia === dia).map((item) => ({ ...item, motivo: item.e === "falhou" ? item.vez.resultado : "" }));
    if (dia === dados.hoje) for (const rotina of dados.rotinas.filter((outra) => outra.quem === "agente" && comProblema(outra))) {
      if (linhas.some((item) => item.rotina === rotina && grave[item.e])) continue;
      const falha = rotina.ultima_falha, quando = falha?.data || rotina.atrasada;
      linhas.push({ k: "r:" + rotina.id, titulo: rotina.nome || "Sem título", e: falha ? "falhou" : "sem_registro", hora: "", de: quando.slice(0, 10) === dia ? shortHour(quando.slice(11)) : dm(quando), motivo: falha?.resultado, diz: "" });
    }
    return linhas.sort((a, b) => peso(a).localeCompare(peso(b)));
  }

  // Peças -------------------------------------------------------------------
  const semLeitura = () => h("span", { role: "img", "aria-label": "sem leitura" }, "–");
  const botao = (acao, texto, extra = {}) => h("button", { type: "button", "data-acao": acao, "data-focus": "hj-" + acao, ...extra, class: "botao" + (extra.class || "") }, texto);
  const por = (forte) => botao("por", [icon("adicionar"), "Pôr uma tarefa neste dia"], { class: forte ? " primario" : "", "aria-haspopup": "dialog", "aria-expanded": String(Boolean(ui.por)) });
  function frente(item, tamanho) {
    const face = lida()?.frentes.find((outra) => outra.id === item.frente);
    return [agentIcon(face || {}, tamanho), face ? face.nome.replace(/^\+/, "") : item.tipo === "lembrete" ? "Lembrete" : item.tipo === "rotina" ? "Rotina" : item.sem_dona ? "Sem dona" : "Card"];
  }
  const abre = (item) => ({ type: "button", "data-chave": item.k, "data-item": item.k, "data-focus": "hj-" + item.k });
  function linha(item, passo) {
    const [marca, nome] = frente(item, 36), hora = item.hora ? shortHour(item.hora) : item.tipo === "card" ? (item.dia === hoje() ? "vence hoje" : "vence no dia") : "sem hora";
    return h("li", { "data-chave": item.k }, h("button", { ...abre(item), class: "hj-tarefa" + (item.card?.id && item.card.id === ui.nova ? " nova" : "") }, h("span", { class: "hj-hora" + (item.hora ? "" : " sem") }, hora), marca,
      h("span", { class: "hj-txt" }, h("span", { class: "hj-nome" }, item.titulo), h("span", { class: "hj-sub" }, nome, falhou(item) ? [" · ", h("em", {}, "falhou"), motivo(item)] : null)),
      h("span", { class: "hj-passo" }, passo ? [h("span", { class: "sr-only" }, "Próximo passo: "), h("span", {}, passo)] : null), icon("adiante", "hj-seta")));
  }
  // Rotina que falhou, com o motivo que a leitura trouxer.
  const falhou = (item) => item.tipo === "rotina" && item.e === "falhou", motivo = (item, resultado = item.vez ? item.vez.resultado : item.rotina.ultima_falha?.resultado) => (resultado ? ". " + resultado : "");
  const lista = (itens, passo) => h("ul", { class: "hj-lista" }, itens.map((item) => linha(item, passo(item))));
  const rotulo = (itens, passo) => (itens.some(passo) ? h("span", { class: "hj-rot", "aria-hidden": "true" }, "Próximo passo") : null);

  function faixa(visto, parcial) {
    return h("div", { class: "hj-dias", role: "group", "aria-label": "Escolher o dia" }, dias().map((dia, n) => {
      const total = visto ? visto.do(dia).length : 0, atrasadas = !n && visto ? visto.tarde.length : 0;
      const diz = total ? quantas(total) : atrasadas ? `${atrasadas} ${atrasadas === 1 ? "atrasada" : "atrasadas"}` : !visto || parcial ? semLeitura() : buscando() ? "nenhuma" : "livre";
      return h("button", { type: "button", class: "hj-dia" + (n ? "" : " hoje") + (total || atrasadas ? "" : " livre"), "data-chave": dia, "data-dia": dia, "data-focus": "hj-d" + dia, "aria-pressed": String(dia === ui.dia), "aria-label": null },
        h("b", {}, n ? maiuscula(weekday(dia)) + " " : [h("i", {}, "Hoje"), h("span", { class: "dds" }, ` · ${weekday(dia)}`), " "], Number(dia.slice(8))), h("small", {}, diz));
    }));
  }

  const falha = (titulo, texto) => h("section", { class: "hj-fazer", "data-chave": "fazer" }, h("div", { class: "hj-livre hj-falha", role: "alert" }, icon("alerta"), h("div", {}, h("strong", {}, titulo), h("p", {}, texto)), botao("tentar", "Tentar de novo", { class: " primario" })));

  function atrasado(tarde, so) {
    const ate = ui.todas ? Infinity : so ? SO_ATRASADAS : LINHAS, resto = tarde.length - ate;
    return h("section", { class: "hj-tarde" + (so ? " so" : ""), "data-chave": "tarde", "aria-label": "Atrasado" }, h("h3", {}, `Atrasado ${tarde.length}`),
      h("ul", {}, tarde.slice(0, ate).map((item) => {
        const [marca, nome] = frente(item, 28);
        return h("li", { "data-chave": item.k }, h("button", abre(item), marca, h("span", { class: "hj-txt" }, h("span", { class: "hj-nome" }, item.titulo), h("span", { class: "hj-sub" }, nome + " · ", h("em", {}, (falhou(item) ? "falhou " : "desde ") + (item.dia === hoje() ? "hoje" + (item.hora ? ", " + shortHour(item.hora) : "") : desde(item.dia))), falhou(item) ? motivo(item) : null))));
      })), resto > 0 ? h("button", { type: "button", class: "hj-mais", "data-acao": "todas", "data-focus": "hj-todas" }, resto === 1 ? "Ver a outra" : `Ver as outras ${resto}`) : null);
  }

  function fazer(visto, so) {
    const itens = visto.do(ui.dia), passo = visto.passo;
    if (itens.length) return h("section", { class: "hj-fazer", "data-chave": "fazer" }, h("header", { class: "hj-cab" }, h("div", { class: "hj-tit" }, h("h2", {}, "Para fazer " + noDia(ui.dia)), h("span", { class: "conta" }, itens.length)),
      h("div", { class: "hj-dir" }, rotulo(itens, passo), por())), lista(itens, passo));
    const proximo = dias().find((dia) => dia > ui.dia && visto.do(dia).length), seguinte = proximo ? visto.do(proximo) : [];
    const titulo = buscando() ? "Nenhuma tarefa com essa busca" : ui.dia !== hoje() ? `${maiuscula(longDay(ui.dia))}, ${Number(ui.dia.slice(8))}, está livre` : so ? "Fora as atrasadas, hoje está livre" : "Hoje está livre";
    return h("section", { class: "hj-fazer", "data-chave": "fazer" }, h("div", { class: "hj-livre" + (so ? " calmo" : "") }, icon("calendario"), h("div", {}, h("strong", {}, titulo), so || buscando() ? null : h("p", {}, "Nenhuma tarefa marcada para este dia.")), por(!so)),
      proximo ? h("div", { class: "hj-depois" }, h("header", { class: "hj-cab" }, h("h3", { class: "hj-tit" }, "A próxima é", h("b", {}, noDia(proximo))), h("div", { class: "hj-dir" }, rotulo(seguinte, passo), botao("dia", "Ver o dia", { "data-dia": proximo }))), lista(seguinte, passo)) : null);
  }

  function roda(dados, todos) {
    if (dados && !dados.fontes.rotinas.lido || !dados && ui.falhou) return h("aside", { class: "hj-sozinho", "data-chave": "sozinho" }, h("h3", {}, "Roda sozinho"), h("p", { class: "hj-nota" }, "As rotinas não foram lidas."), dados ? botao("tentar", "Tentar de novo", { "data-focus": "hj-tentar-rotinas" }) : null);
    const linhas = sozinhas(dados, todos, ui.dia);
    return h("aside", { class: "hj-sozinho", "data-chave": "sozinho" }, h("h3", {}, "Roda sozinho"), linhas.length ? h("ul", {}, linhas.map((item) => {
      const [desenho, diz] = SINAIS[item.e] || [null, "vai rodar"];
      return h("li", { "data-chave": item.k, "data-e": item.e, title: item.diz || null }, h("time", {}, item.de || (item.hora ? shortHour(item.hora) : "")), h("span", { class: "n" }, item.titulo), h("span", { class: "hj-sinal" }, desenho ? icon(desenho) : null, diz), item.motivo ? h("p", {}, item.motivo) : null);
    })) : h("p", { class: "hj-nota" }, "Nenhuma rotina neste dia."));
  }

  function tela() {
    const dados = lida(), abas = weekTabs("hoje");
    if (!dados && !ui.falhou) return [abas, h("p", { class: "sr-only", role: "status" }, "Lendo as tarefas…"), h("div", { class: "hj-dias", "aria-hidden": "true" }, dias().map(() => osso(62))),
      h("div", { class: "hj-partes", "aria-hidden": "true" }, h("div", { class: "hj-meu" }, osso(72), osso(72), osso(72)), osso(160))];
    const fontes = dados?.fontes, faltam = fontes ? [["prazos", "os cards"], ["lembretes", "os lembretes"], ["rotinas", "as rotinas"]].filter(([nome]) => !fontes[nome].lido).map(([, texto]) => texto) : [];
    const visto = dados && (fontes.prazos.lido || fontes.lembretes.lido) ? arrumar(dados) : null, noDiaVisto = visto?.do(ui.dia) || [], tarde = visto && ui.dia === hoje() ? visto.tarde : [], so = tarde.length > 0 && !noDiaVisto.length;
    // Com uma das leituras, o que veio aparece, e o dia sem nada não é dia livre. Sem as rotinas, quem avisa no dia cheio é "Roda sozinho".
    const nota = visto && (ui.falhou ? "Não foi possível atualizar. O que está na tela foi lido às " + shortHour(dados.agora.slice(11)) + "." : faltam.length && faltam[0] !== "as rotinas" ? `Não deu para ler ${faltam[0]}.` : ""), semNada = visto && faltam.length && !noDiaVisto.length;
    const ocultos = fontes ? ["prazos", "lembretes", "rotinas"].reduce((total, nome) => total + (fontes[nome].ocultos || 0), 0) : 0;
    return [abas, faixa(visto, faltam.length > 0), h("div", { class: "hj-partes" },
      h("div", { class: "hj-meu" }, tarde.length ? atrasado(tarde, so) : null, nota && !semNada ? h("div", { class: "hj-recado", role: "status" }, icon("alerta"), h("span", {}, nota), botao("tentar", "Tentar de novo")) : null,
        !visto ? falha("Não deu para ler as tarefas", FALHA) : semNada ? falha(`Não deu para ler ${faltam[0]}`, faltam[0] === "as rotinas" ? FALHA : FALHA.replace("Elas", "Eles").replace("guardadas", "guardados")) : fazer(visto, so)),
      roda(dados, visto?.todos || (dados ? itensDe(dados) : []))),
      ocultos ? h("p", { class: "hj-pe" }, `${ocultos} ${ocultos > 1 ? "itens não aparecem" : "item não aparece"} neste PC.`) : null];
  }
  const osso = (altura) => h("div", { class: "cl-osso", style: `height:${altura}px` });

  function desenhar() {
    agora = relogio();
    ui.por?.acertarDia();
    try {
      if (ui.dia < agora) Object.assign(ui, { dia: agora, todas: false });
      patchChildren(ui.corpo, h("div", {}, tela()));
    } finally { agora = ""; }
    verNome();
    continuar();
  }

  // A lista continua abaixo da dobra: diz quantas tarefas faltam ver; no fim, some.
  function continuar() {
    const rolo = ui.no.parentElement, resta = rolo ? rolo.scrollHeight - rolo.scrollTop - rolo.clientHeight : 0, meu = ui.corpo.querySelector(".hj-meu");
    ui.continua.hidden = !meu || resta < 16;
    if (ui.continua.hidden) return;
    const fim = rolo.getBoundingClientRect().bottom - 36, faltam = [...ui.corpo.querySelectorAll(".hj-tarefa")].filter((no) => no.getBoundingClientRect().bottom > fim + 8).length, lado = meu.getBoundingClientRect();
    const sozinho = ui.corpo.querySelector(".hj-sozinho")?.getBoundingClientRect(), texto = faltam ? "Mais " + quantas(faltam) : sozinho?.bottom > fim ? "Ver o que roda sozinho" : "";
    ui.continua.hidden = !texto;
    ui.continua.style.setProperty("--meio", lado.left + lado.width / 2 - ui.no.getBoundingClientRect().left + "px");
    fill(ui.continua.firstElementChild, texto, icon("descer"));
  }

  // O nome que não coube aparece inteiro, com o mouse ou pelo teclado.
  function mostrarNome(event) {
    const alvo = event.target.closest?.("[data-item]"), nome = alvo?.querySelector(".hj-nome"), passo = alvo?.querySelector(".hj-passo");
    const rolo = ui.no.parentElement?.getBoundingClientRect(), r = alvo?.getBoundingClientRect();
    if (!rolo || r && (r.bottom < rolo.top || r.top > rolo.bottom)) return void (ui.balao.hidden = true);  // saiu da vista
    const no = nome && nome.scrollHeight > nome.clientHeight + 1 ? nome : passo?.clientWidth && passo.scrollWidth > passo.clientWidth + 1 ? passo : null, { balao } = ui;
    balao.hidden = !no;
    if (!no) return;
    balao.textContent = no === nome ? nome.textContent : passo.lastChild.textContent;
    const caixa = no.getBoundingClientRect(), abaixo = caixa.bottom + (no === nome ? 30 : 8);
    balao.style.left = Math.max(12, Math.min(caixa.left - 13, innerWidth - balao.offsetWidth - 12)) + "px";
    balao.style.top = (abaixo + balao.offsetHeight > innerHeight - 8 ? caixa.top - balao.offsetHeight - 8 : abaixo) + "px";
  }

  // Rolar, mudar a largura ou redesenhar: quem chegou pelo teclado continua lendo o nome inteiro.
  const verNome = () => mostrarNome({ target: ui.no.querySelector("[data-item]:focus-visible") || ui.no });

  // Pôr uma tarefa no dia -----------------------------------------------------
  async function gravar(corpo) {
    const resposta = await sendWrite("/api/salvar", { method: "POST", headers: { "Content-Type": "application/json", "X-YABook-Token": TOKEN }, body: JSON.stringify(corpo) }), dados = await resposta.json();
    if (!resposta.ok) throw Object.assign(new Error(dados.error || resposta.statusText), { mudou: resposta.status === 409 });
    return dados;
  }
  const doQuadro = (id) => app.estado.tarefas.find((card) => card.id === id);
  // O que foi gravado está gravado: a releitura que falha tem o aviso dela e não muda o resultado.
  const reler = async () => { try { await refresh(); await ler(); } catch { /* a tela tenta de novo sozinha */ } };
  // Card aberto, sem data, que aparece neste PC (quem diz é o servidor) e que dá para gravar daqui. Com rascunho, a mudança dele vem primeiro.
  const semData = (visiveis = new Set(lida()?.sem_prazo)) => app.estado.tarefas.filter((card) => visiveis.has(card.id) && !card.prazo && !["concluido", "arquivado"].includes(card.papel) && card.confidencial !== "bloqueado" && !app.rascunho?.tarefas?.[card.id])
    .sort((a, b) => (b.atualizada || "").localeCompare(a.atualizada || ""));

  function fecharPor(devolver) {
    if (!ui.por || ui.por.inert) return;  // gravando: a janela espera o resultado, com o texto
    ui.por.remove();
    ui.por = null;
    ui.corpo.querySelector("[data-acao=por]")?.setAttribute("aria-expanded", "false");
    if (devolver) ui.corpo.querySelector("[data-acao=por]")?.focus();
  }

  function abrirPor(origem) {
    let dia = ui.dia;
    const frentes = (lida()?.fontes.frentes.lido ? lida().frentes : []).filter((face) => !face.id.startsWith("#"));
    const campo = h("input", { name: "t", placeholder: "Buscar um card ou escrever um novo", "aria-label": "Tarefa", autocomplete: "off", maxlength: "200" }), opcoes = h("div", { class: "hj-ops" }), erro = h("p", { class: "hj-erro", role: "alert", hidden: true });
    const escolha = h("select", { "aria-label": "Frente do card novo" }, h("option", { value: "" }, "Sem dona"), frentes.map((face) => h("option", { value: face.id }, face.nome.replace(/^\+/, ""))));
    const novo = h("div", { class: "hj-novo" }, h("button", { type: "button", class: "op" }), frentes.length ? h("label", {}, "Frente", escolha) : null), titulo = h("h3", {}), caixa = ui.por = h("div", { class: "hj-por", role: "dialog", "aria-modal": "true" },
      titulo, h("form", {}, campo), erro, opcoes, novo);
    // O título e a data gravada são sempre o mesmo dia, também quando ele vira com a janela aberta.
    const acertarDia = caixa.acertarDia = () => {
      if (caixa.inert) return;
      if (dia < hoje()) dia = hoje();
      titulo.textContent = "Pôr " + noDia(dia);
      caixa.setAttribute("aria-label", "Pôr uma tarefa " + noDia(dia));
    };
    acertarDia();
    const arrumar = () => {
      const texto = campo.value.trim(), achados = semData().filter((card) => !texto || [card.titulo, card.numero && "@" + card.numero].join(" ").toLowerCase().includes(texto.toLowerCase())).slice(0, NO_POR);
      fill(opcoes, achados.map((card) => h("button", { type: "button", class: "op", title: card.titulo, onclick: () => por(card) }, agentIcon(lida()?.frentes.find((face) => face.id === card.dono) || {}, 28), h("span", {}, card.titulo))),
        !achados.length && !texto ? h("p", { class: "hj-nota" }, lida()?.fontes.prazos.lido ? "Nenhum card sem data. Escreva o nome de um novo." : "Os cards não foram lidos. Escreva o nome de um novo.") : null);
      novo.hidden = !texto;
      fill(novo.firstElementChild, icon("adicionar"), h("span", {}, `Criar "${texto}"`));
    };
    async function por(card) {
      const texto = campo.value.trim();
      if (caixa.inert || !card && !texto) return;
      acertarDia();
      caixa.inert = true;
      erro.hidden = true;
      // A mesma tarefa enviada de novo leva a mesma chave: se a primeira entrou e a resposta se perdeu, o servidor devolve aquela.
      const novo = { titulo: texto, prazo: dia, frente: escolha.value || null }, conteudo = JSON.stringify(novo);
      if (!card && ui.envio?.conteudo !== conteudo) ui.envio = { conteudo, chave: crypto.randomUUID() };
      try {
        const feito = await gravar(card ? { tarefas: [{ id: card.id, revision: card.revision, campos: { prazo: dia } }] } : { criar: [{ ...novo, pedido: ui.envio.chave }] });
        const criada = feito.aplicadas.find((item) => item.acao === "criada"), id = card?.id || criada.id;
        if (!card) ui.envio = null;
        ui.nova = id;
        caixa.inert = false;
        fecharPor(abaAberta());
        await reler();
        announce(`Tarefa posta ${noDia(dia)}.${feito.aviso ? " " + feito.aviso : ""}`, () => desfazer(id, dia, criada?.revision));
      } catch (error) {
        caixa.inert = false;
        if (!abaAberta()) {  // a pessoa já está em outra tela
          fecharPor();
          return announce(`"${card?.titulo || texto}" não foi gravada. ${error.message}`);
        }
        erro.textContent = "Não foi gravada. " + error.message;
        erro.hidden = false;
        campo.focus();
      }
    }
    campo.addEventListener("input", arrumar);
    novo.firstElementChild.onclick = () => por(null);
    caixa.querySelector("form").onsubmit = (event) => { event.preventDefault(); [...caixa.querySelectorAll(".op")].find((no) => no.checkVisibility())?.click(); };
    arrumar();
    document.body.append(caixa);
    const r = origem.getBoundingClientRect();
    caixa.style.left = Math.max(12, Math.min(r.right, innerWidth - 12) - caixa.offsetWidth) + "px";
    caixa.style.top = Math.max(12, Math.min(r.bottom + 6, innerHeight - caixa.offsetHeight - 12)) + "px";
    origem.setAttribute("aria-expanded", "true");
    campo.focus();
    ler(true).then(() => { if (ui.por === caixa && !caixa.inert && !caixa.querySelector(".op:focus")) arrumar(); });  // card criado depois que a aba abriu
  }

  // Volta ao que era: o card que já existia fica de novo sem data; o criado aqui vai para Arquivado, sem apagar. Se alguém mexeu depois, nada muda.
  async function desfazer(id, dia, revisao) {
    try {
      if (!revisao) {
        const antes = app.estado;
        await refresh();
        if (app.estado === antes) throw new Error("O Tasks não respondeu.");
        const card = doQuadro(id);
        if (!card || card.prazo !== dia) return announce("O card mudou depois. Nada foi desfeito.");
        await gravar({ tarefas: [{ id, revision: card.revision, campos: { prazo: "" } }] });
      } else await gravar({ tarefas: [{ id, revision: revisao, arquivar: "Desfeito na aba Hoje" }] });  // não depende do quadro relido
    } catch (error) {
      return announce(error.mudou ? "O card mudou depois. Nada foi desfeito." : "Não foi desfeito. " + error.message);
    }
    ui.nova = "";
    await reler();
    announce("Desfeito.");
  }

  // Ações -------------------------------------------------------------------
  const irPara = (dia) => { Object.assign(ui, { dia, nova: "", todas: false }); fecharPor(); conferir(); desenhar(); };
  const ACOES = {
    por: (alvo) => (ui.por ? fecharPor(true) : abrirPor(alvo)), tentar: () => { ui.falhou = false; ler(); desenhar(); },
    todas: () => { ui.todas = true; desenhar(); ui.corpo.querySelectorAll(".hj-tarde li button")[LINHAS]?.focus(); },
    dia: (alvo) => { const { dia } = alvo.dataset; irPara(dia); ui.corpo.querySelector(`.hj-dia[data-dia="${dia}"]`)?.focus(); },
    descer: () => ui.no.parentElement.scrollBy({ top: ui.no.parentElement.clientHeight * .7, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }),
  };
  function clicar(event) {
    const alvo = event.target.closest("button"), { acao, item, dia } = alvo?.dataset || {}, escolhido = ui.itens.get(item);
    if (acao) ACOES[acao](alvo);
    else if (dia) irPara(dia);
    else if (escolhido?.tipo === "card" && escolhido.card.id) openTask(escolhido.card.id);
    else if (escolhido) abrirItem(escolhido);
  }
  function teclar(event) {
    if (event.key === "Escape" && (ui.por || !ui.balao.hidden) && abaAberta()) {
      if (ui.balao.hidden) fecharPor(true); else ui.balao.hidden = true;
      event.preventDefault();
      event.stopPropagation();
    }
    if (event.key === "Tab" && ui.por) {  // o foco não sai da janela enquanto ela está aberta
      const focos = [...ui.por.querySelectorAll("input, select, button")].filter((no) => no.checkVisibility()), ponta = focos.at(event.shiftKey ? 0 : -1);
      if (ui.por.inert) event.preventDefault();
      else if (document.activeElement === ponta || !ui.por.contains(document.activeElement)) { focos.at(event.shiftKey ? -1 : 0).focus(); event.preventDefault(); }
    }
    const passo = { ArrowLeft: -1, ArrowRight: 1 }[event.key], dia = passo && event.target.closest?.(".hj-dia");
    if (dia) { const todos = [...dia.parentElement.children]; todos[(todos.indexOf(dia) + passo + DIAS) % DIAS].focus(); event.preventDefault(); }
  }

  function criar() {
    ui.corpo = h("div", { class: "hj-corpo" });
    ui.continua = h("div", { class: "hj-continua", hidden: true }, h("button", { type: "button", class: "botao", "data-acao": "descer" }));
    ui.no = h("section", { class: "hj" }, ui.corpo, ui.continua);
    ui.balao = h("div", { class: "hj-balao", "aria-hidden": "true", hidden: true });
    document.body.append(ui.balao);
    ui.no.addEventListener("click", clicar);
    ui.no.addEventListener("pointerover", mostrarNome);
    ui.no.addEventListener("focusin", mostrarNome);
    ui.no.addEventListener("pointerleave", () => { ui.balao.hidden = true; });
    ui.no.addEventListener("focusout", () => { ui.balao.hidden = true; });
    document.addEventListener("keydown", teclar, true);
    document.addEventListener("pointerdown", (event) => { if (ui.por && !ui.por.contains(event.target) && !event.target.closest("[data-acao=por]")) fecharPor(); });
    document.getElementById("conteudo").addEventListener("scroll", () => { if (ui.no.isConnected) { verNome(); continuar(); } });
    document.addEventListener("visibilitychange", () => { if (!document.hidden && abaAberta()) ler(true); });
    new ResizeObserver(() => { if (ui.no.isConnected) { verNome(); continuar(); } else { ui.balao.hidden = true; fecharPor(); } }).observe(ui.no);
    setInterval(() => { if (!abaAberta() || document.hidden || ui.inicio === hoje()) return; conferir(); desenhar(); }, 2000);
  }

  const pronta = () => { desenhar(); return ui.no; };
  // Página recém-aberta: nada na tela, então um desenho só, já com a leitura; o lugar das tarefas aparece (`esperando`) se ela
  // demorar. Vindo de outra tela, a aba troca na hora e a leitura entra depois.
  const chegando = (event) => { if (event.target.closest?.('#abas [data-view="semana"]') && weekTab() === "hoje") adiantar(); };
  for (const sinal of ["pointerover", "focusin"]) document.addEventListener(sinal, chegando);
  window.Hoje = { esperando: pronta, adiantar, mudou: () => { ui.avisos += 1; }, render() {
    if (!ui.no) criar();
    if (!ui.no.isConnected) {
      Object.assign(ui, { dia: hoje(), nova: "", todas: false });
      // O que já foi lido só adianta o desenho: a aba sempre confere por trás. Se algo mudou desde então, nem isso.
      if (ui.lida !== versao()) Object.assign(ui, { dados: null, texto: "" });
      ler();
      if (ui.lendo && !lida() && !ui.falhou && document.querySelector("#conteudo > .carregando")) return ui.leitura.then(pronta);
    } else conferir();
    return pronta();
  } };
})();
