// Tela Calendário (#1319): o que os agentes têm agendado e o que a pessoa tem para fazer, por semana ou por mês. Só lê
// `/api/calendario`, ao abrir, ao trocar o período, ao voltar para a aba, na virada do dia e quando um prazo muda no quadro; o formato está em `calendar_data.py`.
// Carrega depois do app.js e usa as funções dele. A tela só diz o que o dado diz: sem registro não é "não rodou".
"use strict";

(() => {
  const NOMES = { rodou: "Rodou", rodou_atrasada: "Rodou atrasada", falhou: "Falhou", sem_registro: "Sem registro", aguardando: "Aguardando registro",
    desligada: "Desligada no computador", vai: "Vai rodar" };
  const DESENHO = { rodou: "check", rodou_atrasada: "historico", falhou: "fechar", sem_registro: "ajuda", aguardando: "mais", desligada: "pausa", vai: "ficha",
    marcada: "calendario", agora: "ficha", limite: "grafico", atrasado: "alerta", hoje: "calendario", prazo: "calendario", teste: "tarefa", voce: "usuario", decisao: "pausa" };
  const FONTES = { rotinas: "rotinas", limites: "limites", prazos: "cards", lembretes: "lembretes", decisoes: "decisões", frentes: "frentes" };
  const FALHA = "O Tasks não respondeu. Tente de novo.";
  const NO_MES = 3, NO_TOPO = 2, HOJE = 3, TENTATIVAS = 3;
  const BAIXA = matchMedia("(min-width: 1001px) and (max-height: 700px)");  // notebook: mostra menos por dia para nada sair cortado na dobra
  const ui = { no: null, ref: null, lidas: new Map(), falhas: new Set(), lendo: new Map(), atual: null, ultima: null, itens: new Map(), decisoes: new Set(), frente: null,
    dia: "", prazos: null, estado: null, rolado: "", tentativas: 0, limitar: false };

  // Datas -------------------------------------------------------------------
  const soma = (dia, n) => new Date(Date.parse(dia + "T12:00:00Z") + n * 86400000).toISOString().slice(0, 10);
  const segunda = (dia) => soma(dia, -((new Date(dia + "T12:00:00Z").getUTCDay() + 6) % 7));
  const distancia = (de, ate) => Math.round((Date.parse(ate) - Date.parse(de)) / 86400000);
  const hoje = () => new Date().toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });
  const dm = (dia) => dia.slice(8, 10) + "/" + dia.slice(5, 7);
  const mesNome = (dia, forma) => new Date(dia + "T12:00:00Z").toLocaleDateString("pt-BR", { month: forma, timeZone: "UTC" }).replace(".", "");
  const maiuscula = (texto) => texto.charAt(0).toUpperCase() + texto.slice(1);
  const porExtenso = (dia) => `${longDay(dia)}, ${Number(dia.slice(8))} de ${mesNome(dia, "long")}`;
  const perto = (dia) => ({ "-1": "ontem", 0: "hoje", 1: "amanhã" })[distancia(hoje(), dia)] || `${weekday(dia)}, ${dm(dia)}`;
  const momento = (valor) => { const [dia, hora] = valor.split(" "); return dm(dia) + (hora ? " às " + shortHour(hora) : ""); };

  const visao = () => (pref("calendario.visao", "semana") === "mes" ? "mes" : "semana");
  const referencia = () => ui.ref || hoje();
  // O mês em que a semana termina: a semana que cruza dois meses abre no seguinte.
  const mesVisto = () => soma(segunda(referencia()), 6).slice(0, 7);
  function periodo() {
    if (visao() === "semana") return [segunda(referencia()), soma(segunda(referencia()), 6)];
    const primeiro = mesVisto() + "-01", ultimo = soma(soma(primeiro, 31).slice(0, 7) + "-01", -1);
    return [segunda(primeiro), soma(segunda(ultimo), 6)];
  }
  const contem = ([inicio, fim], dia) => inicio <= dia && dia <= fim;
  // O que está à vista: o período aberto e, quando hoje não está nele, a semana de hoje, de onde saem os blocos do alto.
  const daTela = () => { const aberto = periodo(), dia = hoje(); return contem(aberto, dia) ? [aberto] : [aberto, [segunda(dia), soma(segunda(dia), 6)]]; };
  const diasDe = ([inicio, fim]) => Array.from({ length: distancia(inicio, fim) + 1 }, (_, n) => soma(inicio, n));

  // Leitura -----------------------------------------------------------------
  const lendo = (fonte) => !fonte.lido && Boolean(fonte.lendo || fonte.atualizando);  // ainda sem nada para mostrar, e não é falha
  const naTela = () => currentView() === "prazos";
  // `#n` só vale dentro de uma resposta, e a tela junta duas: aqui ele vira o nome, igual em todas. Não vai para a preferência nem para link.
  function acertar(dados) {
    for (const rotina of dados.rotinas) rotina.quando ||= "";
    for (const [lista, campo] of [[dados.frentes, "frente"], [dados.rotinas, "rotina"]]) {
      const nomes = new Map(), vistos = new Set();
      for (const item of lista.filter((outro) => outro.id?.startsWith("#"))) {
        let nome = "#" + item.nome;
        while (vistos.has(nome)) nome += "'";
        vistos.add(nome);
        nomes.set(item.id, nome);
      }
      if (!nomes.size) continue;
      for (const item of lista) item.id = nomes.get(item.id) || item.id;
      for (const item of [...dados.rotinas, ...dados.vezes, ...dados.lembretes, ...dados.prazos, ...dados.decisoes]) if (nomes.has(item[campo])) item[campo] = nomes.get(item[campo]);
    }
    return dados;
  }
  const nadaLido = (dados) => Object.values(dados.fontes).every((fonte) => !fonte.lido && !lendo(fonte));
  // Os prazos do quadro: quando um muda, a leitura daqui ficou velha. Quem decide o que aparece é o servidor.
  const prazosDoQuadro = () => (app.estado ? deadlineTasks(work(app.estado)).map((card) => card.id + card.prazo).sort().join() : null);
  // `porTras`: a tela tenta sozinha, e o aviso da falha fica até a leitura voltar.
  function ler(periodos = daTela(), porTras = false) {
    if (SNAPSHOT || document.hidden) return;
    Object.assign(ui, { tentativas: 0, limitar: false, estado: app.estado });
    if (periodos.length === daTela().length) Object.assign(ui, { dia: hoje(), prazos: prazosDoQuadro() });
    for (const periodo of periodos) pedir(periodo, porTras);
  }
  function pedir([inicio, fim], porTras) {
    const chave = inicio + " " + fim;
    if (ui.lendo.has(chave)) return void (porTras || ui.lendo.set(chave, false));
    ui.lendo.set(chave, porTras);
    chatRequest(`/api/calendario?inicio=${inicio}&fim=${fim}`).then((dados) => {
      if (nadaLido(dados)) return ui.falhas.add(chave);  // a leitura anterior, se houver, continua na tela
      ui.lidas.set(chave, acertar(dados));
      ui.falhas.delete(chave);
      ui.ultima = dados;
      if (contem([inicio, fim], dados.hoje)) ui.atual = dados;
    }, () => ui.falhas.add(chave)).finally(() => {
      ui.lendo.delete(chave);
      if (!naTela()) return;
      if (!ui.lendo.size) { repetir(); conferir(); }
      desenhar();
    });
  }
  // Pede de novo, com espera crescente, o que ainda está sendo lido. Depois de uma falha são até três vezes; daí em diante, só quando a pessoa tentar ou voltar.
  function repetir() {
    const [aberto, ...alto] = daTela(), chave = (periodo) => periodo.join(" "), faltam = [aberto, ...alto].filter((periodo) => {
      const dados = ui.lidas.get(chave(periodo)), falhou = ui.falhas.has(chave(periodo)), ontem = dados && dados.hoje < hoje();
      if (falhou || ontem || dados?.fontes.decisoes.falhou) ui.limitar = true;
      return falhou || ontem || dados && Object.values(dados.fontes).some((fonte) => fonte.atualizando || lendo(fonte));
    });
    retryLater("calendario", faltam.length && !(ui.limitar && ui.tentativas >= TENTATIVAS), () => {
      if (!naTela() || document.hidden) return;
      ui.tentativas += 1;
      for (const periodo of faltam) pedir(periodo, true);
    });
  }
  // A tela aberta percebe sozinha a virada do dia e o prazo que mudou no quadro. Se a leitura tinha falhado, qualquer mudança no quadro tenta de novo.
  function conferir() {
    if (SNAPSHOT || document.hidden || ui.lendo.size) return;
    const prazos = prazosDoQuadro();
    ui.prazos ??= prazos;
    if (ui.dia !== hoje() || prazos !== null && prazos !== ui.prazos) ler();
    else if (app.estado !== ui.estado && daTela().some((periodo) => ui.falhas.has(periodo.join(" ")))) ler(undefined, true);
  }

  // A cópia estática não leva a leitura do servidor: mostra os prazos, que estão no estado dela.
  function daCopia() {
    const vazio = { lido: true, ocultos: 0 }, dia = app.estado.hoje;
    return { hoje: dia, agora: "", copia: true, fontes: Object.fromEntries(Object.keys(FONTES).map((nome) => [nome, vazio])), frentes: [], rotinas: [], vezes: [], lembretes: [], limites: [], decisoes: [],
      prazos: deadlineTasks(work(app.estado)).map((card) => ({ id: card.id, numero: card.numero, titulo: card.titulo, papel: card.papel, data: card.prazo, atrasado: card.prazo < dia, frente: null, sem_dona: false })) };
  }

  // Itens: tudo o que aparece num dia, no mesmo formato ------------------------
  const DIARIAS = ["todo-dia", "a-cada", "seg,ter,qua,qui,sex"];
  const diaria = (rotina) => DIARIAS.includes(rotina.quando.split(" ")[0]);
  const faixa = (vez) => shortHour(vez.hora) + (vez.ate ? " às " + shortHour(vez.ate) : "");

  function dizVez(vez) {
    if (vez.estado === "marcada") return vez.hora ? "Marcada para " + faixa(vez) : "Marcada para este dia";
    if (vez.estado === "agora") return "Marcada até " + shortHour(vez.ate);
    if (!vez.rodou_em) return NOMES[vez.estado] + (vez.hora ? ", " + faixa(vez) : "");
    const [dia, hora] = vez.rodou_em.split(" "), longe = dia !== vez.data || vez.estado === "rodou_atrasada";
    if (!longe) return NOMES[vez.estado] + (hora ? ", " + shortHour(hora) : "");
    return `${NOMES[vez.estado]}: ${weekday(dia)}${hora ? " " + shortHour(hora) : ""}${vez.hora ? ", prevista para " + faixa(vez) : ""}`;  // a hora real e a prevista
  }
  const tarde = (dia, agora) => { const n = distancia(dia, agora); return `Atrasado ${n} dia${n === 1 ? "" : "s"}`; };
  function lugarDe(texto) {
    const casa = /casa/i.test(texto || ""), trabalho = /trabalho/i.test(texto || "");
    return texto === "qualquer" || casa && trabalho ? "todos" : casa ? "casa" : trabalho ? "trabalho" : "";
  }

  function itensDe(dados) {
    const cards = new Map((app.estado?.tarefas || []).map((card) => [card.id, card])), maquina = (id) => lugarDe(cards.get(id)?.maquina);
    const semId = (n) => `sem-id:${dados.inicio}:${dados.fim}:${n}`;  // o alto e o período são leituras diferentes: o mesmo lugar na lista não é o mesmo item
    const rotinas = new Map(dados.rotinas.map((rotina) => [rotina.id, rotina])), dono = ({ frente, sem_dona }) => ({ frente, sem_dona });
    const lista = dados.vezes.filter((vez) => rotinas.has(vez.rotina)).map((vez) => {
      const rotina = rotinas.get(vez.rotina), sozinha = rotina.quem === "agente";
      return { ...dono(rotina), k: `v:${vez.rotina}:${vez.data}:${vez.hora}`, tipo: "rotina", rotina, vez, dia: vez.data, hora: vez.hora, titulo: rotina.nome, e: vez.estado, diz: dizVez(vez),
        sozinho: sozinha, diaria: diaria(rotina), dele: ["pessoa", "pedido"].includes(rotina.quem) && !vez.rodou_em, lugar: lugarDe(rotina.onde) };
    });
    for (const limite of dados.limites) lista.push({ k: `m:${limite.conta || semId(limite.nome)}:${limite.janela}:${limite.data}:${limite.hora}`, tipo: "limite", limite, dia: limite.data, hora: limite.hora, sozinho: true, e: "limite", lugar: "",
      titulo: limite.nome + (limite.janela === "5h" ? ", 5 horas" : ""), diz: "Renovação prevista para " + (limite.hora ? shortHour(limite.hora) : dm(limite.data)) });
    for (const [n, prazo] of dados.prazos.entries()) {
      // O card que a pessoa acabou de mudar nesta página vale mais que a leitura de quando a tela abriu.
      const novo = prazo.id && cards.get(prazo.id), dia = novo ? novo.prazo : prazo.data, papel = novo?.papel || prazo.papel;
      if (!dia || ["concluido", "arquivado"].includes(papel)) continue;
      const e = dia < dados.hoje ? "atrasado" : dia === dados.hoje ? "hoje" : papel === "validacao" ? "teste" : "prazo";
      lista.push({ ...dono(prazo), k: "p:" + (prazo.id || semId(n)), tipo: "card", card: prazo, dia, hora: "", titulo: novo?.titulo || prazo.titulo, e, lugar: maquina(prazo.id),
        diz: { atrasado: tarde(dia, dados.hoje), hoje: "Vence hoje", teste: "Em teste", prazo: "No prazo" }[e] });
    }
    for (const [n, lembrete] of dados.lembretes.entries()) {
      const e = lembrete.atrasado ? "atrasado" : lembrete.data === dados.hoje ? "hoje" : "prazo", { tipo, valor } = lembrete.destino;
      lista.push({ ...dono(lembrete), k: "l:" + (lembrete.id || semId(n)), tipo: "lembrete", lembrete, card: lembrete.card, dia: lembrete.data, hora: lembrete.hora, titulo: lembrete.titulo, e,
        lugar: tipo === "maquina" ? lugarDe(valor) : maquina(lembrete.card?.id), diz: e === "atrasado" ? tarde(lembrete.data, dados.hoje) : "Lembrete" });
    }
    for (const [n, decisao] of dados.decisoes.entries()) if (decisao.prazo && !respondida(decisao)) lista.push({ ...dono(decisao), k: "d:" + (decisao.chave || semId(n)), tipo: "decisao", decisao, dia: decisao.prazo, hora: "",
      titulo: decisao.titulo, e: "decisao", diz: "Espera você", dele: true, lugar: maquina(decisao.card?.id) });
    const vistas = new Set();
    for (const item of lista) {
      while (vistas.has(item.k)) item.k += "'";
      vistas.add(item.k);
      item.titulo ||= "Sem título";
      ui.itens.set(item.k, item);
    }
    return lista.sort((a, b) => (a.hora || "99").localeCompare(b.hora || "99"));
  }

  // A rotina em si, sem um dia: o que o alto e a linha "Todo dia" abrem.
  const comProblema = (rotina) => rotina.situacao === "ativa" && (rotina.ultima_falha || rotina.atrasada);
  function daRotina(rotina) {
    const falha = rotina.ultima_falha, ruim = comProblema(rotina), item = { k: "r:" + rotina.id, tipo: "rotina", rotina, frente: rotina.frente, sem_dona: rotina.sem_dona, titulo: rotina.nome || "Sem título", lugar: lugarDe(rotina.onde), hora: "",
      e: !ruim ? rotina.estado : falha ? "falhou" : "sem_registro", dia: ruim ? (falha?.data || rotina.atrasada).slice(0, 10) : "", diz: !ruim ? "" : falha ? "Último registro: falhou, " + momento(falha.data) : "Sem registro: " + momento(rotina.atrasada) };
    ui.itens.set(item.k, item);
    return item;
  }
  // O que passou do dia e continua aberto, e a rotina cujo último registro falhou ou que ficou sem registro.
  const atrasados = (dados, itens) => [...dados.rotinas.filter(comProblema).map(daRotina).sort((a, b) => a.e.localeCompare(b.e)), ...itens.filter((item) => item.e === "atrasado").sort((a, b) => a.dia.localeCompare(b.dia))];

  // Respondida nesta página: some na hora. A que a tela Decisões ainda não viu continua aqui.
  function respondida(decisao) {
    const abertas = new Set(openDecisions().map((item) => item.chave));
    for (const chave of abertas) ui.decisoes.add(chave);
    return ui.decisoes.has(decisao.chave) && !abertas.has(decisao.chave);
  }

  // Filtros -----------------------------------------------------------------
  // Sem a parte Agentes não há frente nenhuma para ler: isso não é falha.
  const semAgentes = () => !app.estado?.tela_equipe;
  function filtro(dados) {
    const lugar = dados?.copia ? "" : pref("calendario.lugar", ""), guardada = ui.frente ?? pref("calendario.frente", ""), lidas = dados?.fontes.frentes.lido;
    // Sem a leitura das frentes, a escolha continua valendo e à vista. Só a frente que não existe mais é ignorada.
    const frente = dados?.copia || !lidas && app.estado && semAgentes() || lidas && guardada !== "-" && !dados.frentes.some((item) => item.id === guardada) ? "" : guardada;
    const busca = (app.busca || "").trim().toLowerCase(), cards = new Map(busca ? (app.estado?.tarefas || []).map((card) => [card.id, card]) : []);
    // O card segue a busca das outras telas; o resto, o texto que se lê nele.
    const acha = ({ titulo, card, lembrete, rotina, decisao }) => !busca || cards.has(card?.id) && filtered([cards.get(card.id)]).length > 0
      || [titulo, card?.numero && "@" + card.numero, card?.titulo, lembrete?.texto, rotina?.nota, decisao?.card?.numero && "@" + decisao.card.numero, decisao?.card?.titulo].filter(Boolean).join(" ").toLowerCase().includes(busca);
    const semDado = (item) => Boolean(frente && !item.frente && !item.sem_dona || lugar && !item.lugar);
    const passa = (item) => (!frente || (frente === "-" ? item.sem_dona : item.frente === frente)) && (!lugar || item.lugar === lugar || item.lugar === "todos") && acha(item);
    return { frente, lugar, passa, semDado, acha, ativo: Boolean(frente || lugar || busca) };
  }
  const deFora = (n) => `${n} fora do filtro`;
  // Tudo o que a tela mostraria sem filtro, uma vez cada: a rotina conta como uma, tenha quantas vezes tiver.
  function escondidos(dados, itens, alto, filtros) {
    const aberto = periodo(), todos = new Map(), junta = (item) => { const chave = item.rotina ? "r:" + item.rotina.id : item.k; todos.set(chave, [...(todos.get(chave) || []), item]); };
    itens.filter((item) => contem(aberto, item.dia)).forEach(junta);
    if (visao() === "semana") dados.rotinas.filter(todoDiaMostra).map(daRotina).forEach(junta);
    if (alto) {
      const doAlto = itensDe(alto);
      [...atrasados(alto, doAlto), ...doAlto.filter((item) => item.dia === alto.hoje)].filter((item) => item.rotina || !contem(aberto, item.dia)).forEach(junta);
      for (const decisao of alto.decisoes) if (decisao.equipe && !decisao.prazo && !respondida(decisao) && !filtros.acha({ titulo: decisao.titulo, decisao })) junta({ k: "d:" + (decisao.chave || decisao.titulo), frente: decisao.frente, sem_dona: decisao.sem_dona, lugar: "todos", titulo: decisao.titulo, decisao });
    }
    const fora = [...todos.values()].filter((iguais) => !iguais.some(filtros.passa)), semDado = fora.filter(([item]) => filtros.semDado(item)).length;
    if (!fora.length) return "";
    return fora.length === 1 ? `1 item fora do filtro${semDado ? ", que não diz a frente ou o lugar" : ""}.` : `${fora.length} itens fora do filtro${semDado ? `; ${semDado === fora.length ? "nenhum" : semDado} ${semDado === fora.length ? "diz" : semDado > 1 ? "deles não dizem" : "deles não diz"} a frente ou o lugar` : ""}.`;
  }

  // Peças -------------------------------------------------------------------
  const situacao = (item) => h("span", { class: "cl-est", "data-e": item.e }, icon(DESENHO[item.e]), h("span", {}, item.diz));
  const abre = (item, onde) => ({ type: "button", "data-chave": item.k, "data-item": item.k, "data-focus": onde + item.k, title: item.titulo });
  const mais = (n, dia, onde) => (n > 0 ? h("button", { type: "button", class: "cl-mais", "data-dia": dia, "data-focus": onde + dia }, "ver mais " + n) : null);
  const botao = (acao, texto, extra = {}) => h("button", { type: "button", class: "botao", "data-acao": acao, "data-focus": "cl-" + acao, ...extra }, texto);

  function frenteDe(item) {
    const face = (ui.ultima?.frentes || []).find((frente) => frente.id === item.frente);
    if (face) return [agentIcon(face, 20), h("span", {}, face.nome.replace(/^\+/, ""))];
    return [agentIcon({}, 20), h("span", {}, item.sem_dona ? "Sem dona" : { card: "Card", lembrete: "Lembrete", decisao: "Decisão", rotina: "Rotina" }[item.tipo] || "Limite")];
  }
  const cartao = (item) => h("button", { ...abre(item, "c-"), class: "cl-card" + (item.dele ? " dele" : "") },
    h("span", { class: "cl-c1" }, frenteDe(item), item.hora ? h("time", {}, shortHour(item.hora)) : null), h("b", {}, item.titulo), situacao(item));
  const linha = (item) => h("button", { ...abre(item, "l-"), class: "cl-lin" }, h("b", {}, item.titulo), situacao(item));

  function barra(dados, filtros) {
    const opcao = (chave, valor, atual, texto) => h("button", { type: "button", class: "contexto-opcao", ["data-" + chave]: valor, "data-focus": `cl-${chave}-${valor}`, "aria-pressed": String(valor === atual) }, texto);
    const [inicio, fim] = periodo(), mes = visao() === "mes", frentes = dados?.frentes || [], ano = hoje().slice(0, 4), outroAno = !contem([inicio, fim], hoje()) && (inicio.slice(0, 4) !== ano || fim.slice(0, 4) !== ano);
    const titulo = mes ? maiuscula(mesNome(mesVisto() + "-01", "long")) + " de " + mesVisto().slice(0, 4)
      : `${Number(inicio.slice(8))}${inicio.slice(5, 7) === fim.slice(5, 7) ? "" : " " + mesNome(inicio, "short")}${outroAno && inicio.slice(0, 4) !== fim.slice(0, 4) ? " de " + inicio.slice(0, 4) : ""} a ${Number(fim.slice(8))} ${mesNome(fim, "short")}${outroAno ? " de " + fim.slice(0, 4) : ""}`;
    const opcoes = [["", "Todas as frentes"], ...frentes.map((frente) => [frente.id, frente.nome]), ["-", "Sem dona"]];
    if (!opcoes.some(([valor]) => valor === filtros.frente)) opcoes.push([filtros.frente, "Frente escolhida"]);  // sem a leitura das frentes não há o nome
    return h("div", { class: "cl-barra" },
      h("div", { class: "contexto", role: "group", "aria-label": "Visão" }, opcao("visao", "semana", visao(), "Semana"), opcao("visao", "mes", visao(), "Mês")),
      h("div", { class: "cl-nav" }, botao("antes", "‹", { "aria-label": mes ? "Mês anterior" : "Semana anterior", title: "Anterior (←)" }), botao("depois", "›", { "aria-label": mes ? "Próximo mês" : "Próxima semana", title: "Próximo (→)" }),
        botao("hoje", "Hoje", { title: "Voltar para hoje (T)", disabled: !ui.ref })),
      h("h2", { class: "cl-periodo", "aria-live": "polite" }, titulo), h("span", { class: "cl-vao" }),
      filtros.ativo ? botao("limpar", "Limpar filtro") : null,
      frentes.length || filtros.frente ? h("select", { "aria-label": "Frente", "data-focus": "cl-frente", "data-filtro": "frente" },
        opcoes.map(([valor, texto]) => h("option", { value: valor, selected: valor === filtros.frente }, texto))) : null,
      dados?.copia ? null : h("div", { class: "contexto", role: "group", "aria-label": "Lugar" }, [["", "Todos"], ["casa", "Casa"], ["trabalho", "Trabalho"]].map(([valor, texto]) => opcao("lugar", valor, filtros.lugar, texto))));
  }

  // Os três blocos do alto falam de hoje, seja qual for o período aberto.
  const osso = (altura) => h("div", { class: "cl-osso", style: `height:${altura}px` });
  const nada = (texto) => h("p", { class: "cl-nada" }, texto);
  const bloco = (nome, titulo, conta, lado, ...corpo) => h("section", { class: "cl-bloco " + nome, "data-chave": nome, "aria-label": titulo }, h("header", {}, h("h3", {}, titulo), conta ? h("span", { title: conta }, conta) : null, lado), corpo);
  // Cada vez entra uma vez só, pela situação dela.
  const RUINS = ["falhou", "sem_registro"], FALTAM = ["vai", "marcada", "agora", "aguardando"], FEITAS = ["rodou", "rodou_atrasada"];
  const contagem = (vezes) => {
    const conta = (...estados) => vezes.filter((item) => estados.includes(item.e)).length, diz = (n, um, varios = um + "s") => (n ? `${n} ${n > 1 ? varios : um}` : "");
    return [diz(conta("falhou"), "falhou", "falharam"), diz(conta("sem_registro"), "sem registro", "sem registro"), diz(conta(...FALTAM), "marcada"), diz(conta("desligada"), "desligada"), diz(conta(...FEITAS), "registrada")].filter(Boolean).join(", ");
  };

  function topo(dados, filtros, falhou) {
    if (!dados && falhou) return h("div", { class: "cl-aviso", "data-chave": "alto", role: "alert" }, icon("alerta"), h("span", {}, "Hoje, Atrasado e Precisam de você não foram lidos. " + FALHA), botao("tentar", "Tentar de novo", { "data-focus": "cl-tentar-alto" }));
    if (!dados) return h("div", { class: "cl-topo", "aria-hidden": "true" }, osso(108), osso(108), osso(108));
    const itens = itensDe(dados), lido = dados.fontes, agora = dados.agora.slice(11), doDia = itens.filter((item) => item.dia === dados.hoje), noAtraso = BAIXA.matches ? 1 : NO_TOPO;
    const falta = (item) => (item.tipo === "rotina" ? FALTAM.includes(item.e) : item.tipo === "limite" ? !item.hora || item.hora > agora : item.tipo !== "decisao"), deHoje = doDia.filter(filtros.passa), faltam = deHoje.filter(falta);
    const conta = contagem(deHoje.filter((item) => item.tipo === "rotina" && item.sozinho)), atrasos = atrasados(dados, itens), atraso = atrasos.filter(filtros.passa), foraHoje = doDia.filter(falta).length - faltam.length;
    const abertas = dados.decisoes.filter((decisao) => !respondida(decisao)), daEquipe = abertas.filter((decisao) => decisao.equipe), outras = abertas.length - daEquipe.length;
    const minhas = daEquipe.filter((decisao) => filtros.acha({ titulo: decisao.titulo, decisao }));  // a frente e o lugar não valem aqui: a conta é a da tela Decisões
    const semLer = (...nomes) => nomes.some((nome) => !lido[nome].lido), espera = lendo(lido.decisoes);
    return h("div", { class: "cl-topo" },
      bloco("cl-hoje", "Hoje", porExtenso(dados.hoje) + (conta ? " · " + conta.replace(/(\d) /g, "$1\u00a0") : ""), faltam.length > HOJE ? mais(faltam.length - HOJE, dados.hoje, "h+") : null,
        faltam.length ? h("div", { class: "cl-tres" }, faltam.slice(0, HOJE).map((item) => h("button", { ...abre(item, "h-"), class: "cl-t" }, h("b", {}, item.titulo), situacao(item))))
          : nada(semLer("rotinas", "prazos", "lembretes") ? "Falta ler uma parte de hoje." : foraHoje ? deFora(foraHoje) : "Nada mais marcado para hoje.")),
      bloco("cl-atraso", "Atrasado", atraso.length || "", atraso.length > noAtraso ? h("button", { type: "button", class: "cl-mais", "data-acao": "atrasados", "data-focus": "cl-atrasados" }, "ver mais " + (atraso.length - noAtraso)) : null,
        atraso.length ? atraso.slice(0, noAtraso).map((item) => h("button", { ...abre(item, "a-"), class: "cl-v" }, h("b", {}, item.titulo), situacao(item)))
          : nada(semLer("rotinas", "prazos", "lembretes") ? "Falta ler uma parte." : atrasos.length ? deFora(atrasos.length) : "Nada atrasado.")),
      dados.copia ? null : bloco("cl-voce", "Precisam de você", minhas.length || "", h("button", { type: "button", class: "botao primario", "data-acao": "decisoes", "data-focus": "cl-decisoes" }, "Abrir Decisões"),
        espera ? [h("p", { class: "sr-only", role: "status" }, "Lendo as decisões…"), osso(24), osso(24)] : minhas.length ? minhas.slice(0, NO_TOPO).map((decisao) => h(decisao.chave ? "button" : "div", { ...(decisao.chave ? { type: "button", "data-chave": decisao.chave, "data-decisao": decisao.chave, "data-focus": "e-" + decisao.chave } : {}), class: "cl-v", title: decisao.titulo },
          h("b", {}, decisao.titulo), h("small", {}, decisao.prazo ? "até " + perto(decisao.prazo) : teamAgo(decisao.desde))))
          : nada(semLer("decisoes") ? "As decisões não foram lidas." : daEquipe.length ? deFora(daEquipe.length) : outras ? `Nenhuma da equipe; ${outras} em outros chats.` : "Nenhuma decisão espera por você.")));
  }

  // Semana ------------------------------------------------------------------
  const vazio = (dados, fora) => (fora ? h("p", { class: "cl-vazio" }, deFora(fora)) : dados.fontes.prazos.lido && dados.fontes.lembretes.lido ? h("p", { class: "cl-vazio" }, "Nenhum card ou lembrete") : null);
  const aviso = () => h("small", {}, "cards e lembretes; as etapas dos planos ainda não aparecem aqui");
  const celula = (nome, dia, titulo, ...filhos) => h("div", { class: "cl-cel " + nome, role: "group", "aria-label": `${titulo}, ${porExtenso(dia)}` }, filhos);

  const todoDiaMostra = (rotina) => rotina.situacao === "ativa" && rotina.quem === "agente" && diaria(rotina);
  const deTodoDia = (dados, filtros) => dados.rotinas.filter(todoDiaMostra).map((rotina) => {
      const [dias, horas = ""] = rotina.quando.split(" "), [hora, ate] = dias === "a-cada" ? [] : horas.split("-");
      return { ...daRotina(rotina), hora: hora || "", quando: dias === "a-cada" ? "a cada " + horas.replace("min", " min") : [hora ? faixa({ hora, ate }) : "", dias === "todo-dia" ? "" : "seg a sex"].filter(Boolean).join(", ") };
    }).filter(filtros.passa).sort((a, b) => (a.hora || "99").localeCompare(b.hora || "99"));
  function todoDia(dados, filtros) {
    const rotinas = deTodoDia(dados, filtros);
    return rotinas.length ? h("div", { class: "cl-todo" }, h("b", {}, "Todo dia"), h("div", { class: "cl-fila" }, rotinas.map((item) => h("button", { ...abre(item, "t-"), class: "cl-chip" }, item.quando ? h("time", {}, item.quando) : null, h("span", {}, item.titulo),
      item.rotina.estado === "desligada" ? h("span", { class: "cl-est", "data-e": "desligada" }, icon("pausa"), NOMES.desligada) : null))), h("button", { type: "button", class: "cl-mais", "data-acao": "todoDia", "data-focus": "cl-todo-dia", hidden: true })) : null;
  }

  function semana(dados, todos, itens, filtros) {
    const porDia = BAIXA.matches ? 1 : 2, linhas = BAIXA.matches ? 2 : 4;
    const dias = diasDe(periodo()), agora = hoje(), grade = h("section", { class: "cl-sem", "aria-label": "Semana" });
    grade.append(...dias.map((dia) => h("button", { type: "button", class: "cl-dia", "data-dia": dia, "data-focus": "d-" + dia, "aria-current": dia === agora ? "date" : null, "aria-label": `Abrir ${porExtenso(dia)}` },
      h("b", {}, Number(dia.slice(8))), weekday(dia), dia === agora ? h("i", {}, "Hoje") : null)));
    if (!dados?.copia) {
      grade.append(h("h3", { class: "cl-faixa" }, icon("auto"), "Roda sozinho", h("small", {}, "o que começa pelo agente e os limites"), h("button", { type: "button", class: "cl-mais", "data-acao": "rotinas", "data-focus": "cl-rotinas" }, "Ver rotinas")));
      const fixas = dados && todoDia(dados, filtros);
      if (fixas) grade.append(fixas);
      grade.append(...dias.map((dia) => {
        if (!dados) return osso(62);
        const doDia = itens.filter((item) => item.dia === dia && item.sozinho), mostra = doDia.filter((item) => !item.diaria || RUINS.includes(item.e));
        const registradas = dia < agora ? doDia.filter((item) => item.diaria && FEITAS.includes(item.e)).length : 0;
        return celula("cl-auto", dia, "Roda sozinho", mostra.slice(0, linhas).map(linha), mais(mostra.length - linhas, dia, "s+"),
          registradas ? h("button", { type: "button", class: "cl-mais", "data-dia": dia, "data-focus": "g-" + dia, title: "Rotinas de todo dia" }, `${registradas} registrada${registradas > 1 ? "s" : ""}`) : null);
      }));
    }
    grade.append(h("h3", { class: "cl-faixa" }, icon("editar"), "Para fazer", aviso(), dados?.copia ? null : [h("i", { class: "cl-leg", "aria-hidden": "true" }), h("small", {}, "não anda sem você")]),
      ...dias.map((dia) => {
        if (!dados) return osso(120);
        const doDia = itens.filter((item) => item.dia === dia && !item.sozinho);
        return celula("cl-fazer", dia, "Para fazer", doDia.length ? doDia.slice(0, porDia).map(cartao) : vazio(dados, todos.filter((item) => item.dia === dia && !item.sozinho).length), mais(doDia.length - porDia, dia, "f+"));
      }));
    return grade;
  }

  // Mês ---------------------------------------------------------------------
  // Títulos que começam igual perdem o começo repetido: aparece o que diferencia. O inteiro fica na dica e no detalhe.
  function curto(titulo, titulos) {
    const partes = titulo.split(" ");
    let iguais = 0;
    for (const outro of titulos) if (outro !== titulo) {
      const outras = outro.split(" ");
      let n = 0;
      while (n < partes.length - 1 && partes[n] === outras[n]) n += 1;
      iguais = Math.max(iguais, n);
    }
    return partes.slice(0, iguais).join(" ").length > 11 ? "…" + partes.slice(iguais).join(" ") : titulo;
  }

  function mes(dados, itens) {
    const cabem = BAIXA.matches ? 2 : NO_MES;
    const agora = hoje(), visto = mesVisto(), dias = diasDe(periodo()), titulos = [...new Set(itens.filter((item) => !item.sozinho).map((item) => item.titulo))];
    return [h("p", { class: "cl-nota" }, aviso()), h("section", { class: "cl-mes", "aria-label": "Mês" }, dias.slice(0, 7).map((dia) => h("span", { class: "cl-nome", "aria-hidden": "true" }, weekday(dia))), dias.map((dia, n) => {
      const doDia = itens.filter((item) => item.dia === dia), rotinas = doDia.filter((item) => item.tipo === "rotina" && item.sozinho), mostra = doDia.filter((item) => !rotinas.includes(item)).sort((a, b) => Boolean(a.sozinho) - Boolean(b.sozinho));
      const ruim = RUINS.find((e) => rotinas.some((item) => item.e === e)), texto = contagem(rotinas);
      return h("div", { class: "cl-md" + (dia === agora ? " hoje" : dia < agora ? " passou" : "") + (dia.slice(0, 7) === visto ? "" : " fora") },
        h("button", { type: "button", class: "cl-num", "data-dia": dia, "data-focus": "n-" + dia, "aria-current": dia === agora ? "date" : null, "aria-label": `Abrir ${porExtenso(dia)}` }, Number(dia.slice(8)), n === 0 || dia.endsWith("-01") ? " " + mesNome(dia, "short") : "", dia === agora ? " Hoje" : ""),
        !dados ? osso(44) : [mostra.slice(0, cabem).map((item) => h("button", { ...abre(item, "i-"), class: "cl-mi" + (item.dele ? " dele" : ""), "data-e": item.e, "aria-label": `${item.titulo}. ${item.diz}`, title: `${item.titulo}. ${item.diz}` },
          icon(DESENHO[item.e]), h("span", {}, item.tipo === "limite" ? item.titulo + ": renovação prevista" : curto(item.titulo, titulos)))), mais(mostra.length - cabem, dia, "m+"),
          texto ? h("button", { type: "button", class: "cl-mi rot", "data-dia": dia, "data-focus": "o-" + dia, title: texto, "data-e": ruim || "marcada" }, icon(ruim ? DESENHO[ruim] : "auto"), h("span", {}, texto)) : null]);
    }))];
  }

  // Tela --------------------------------------------------------------------
  function tela() {
    const chave = periodo().join(" "), dados = SNAPSHOT ? daCopia() : ui.lidas.get(chave), semLeitura = (nome) => ui.falhas.has(nome) && ui.lendo.get(nome) !== false, falhou = semLeitura(chave);
    const base = dados || ui.ultima, filtros = ui.filtros = filtro(base), alto = SNAPSHOT ? dados : ui.atual, altoFalhou = daTela().slice(1).some((outro) => semLeitura(outro.join(" ")));
    if (falhou && !dados) return [barra(base, filtros), h("section", { class: "cl-falha", role: "alert" }, h("h3", {}, "Não consegui ler o calendário"), h("p", {}, FALHA), botao("tentar", "Tentar de novo"))];
    const todos = dados ? itensDe(dados) : [], itens = todos.filter(filtros.passa), fora = dados && filtros.ativo ? escondidos(dados, todos, alto, filtros) : "";
    // Duas leituras na tela: a hora do pé é a da mais antiga.
    const agora = [dados?.agora, alto?.agora].filter(Boolean).sort()[0] || "", as = agora && (agora.slice(0, 10) === hoje() ? "" : "em " + dm(agora) + " ") + "às " + shortHour(agora.slice(11));
    const semLer = dados ? Object.keys(FONTES).filter((nome) => !dados.fontes[nome].lido && !lendo(dados.fontes[nome]) && !(nome === "frentes" && semAgentes())).map((nome) => FONTES[nome]) : [];
    const ocultos = dados ? Object.values(dados.fontes).reduce((total, fonte) => total + (fonte.ocultos || 0), 0) : 0;
    const recado = falhou || altoFalhou && dados && alto ? `${FALHA} O que está na tela foi lido ${as}.` : [dados, alto].some((lida) => lida?.fontes.decisoes.falhou) ? `As decisões não foram atualizadas; são da leitura anterior.${[dados, alto].map((lida) => lida?.fontes.decisoes).filter((fonte) => fonte?.falhou && fonte.lido_em).map((fonte) => fonte.lido_em).sort().slice(0, 1).map((lido) => ` Lidas ${when(lido)}.`).join("")}` : semLer.length ? `Sem leitura: ${semLer.join(", ").replace(/, ([^,]*)$/, " e $1")}. ${FALHA}` : "";
    return [barra(base, filtros), dados ? null : h("p", { class: "sr-only", role: "status" }, "Lendo o calendário…"),
      recado ? h("div", { class: "cl-aviso", role: "status" }, icon("alerta"), h("span", {}, recado), botao("tentar", "Tentar de novo")) : null,
      topo(alto, filtros, altoFalhou), visao() === "mes" ? mes(dados, itens) : semana(dados, todos, itens, filtros),
      dados?.agora ? h("p", { class: "cl-pe" }, [`Lido ${as}.`, fora,
        dados.fontes.lembretes.ilegiveis ? `${dados.fontes.lembretes.ilegiveis} ${dados.fontes.lembretes.ilegiveis > 1 ? "lembretes têm data que não se lê" : "lembrete tem data que não se lê"}.` : "",
        ocultos ? `${ocultos} ${ocultos > 1 ? "itens não aparecem" : "item não aparece"} neste PC.` : ""].filter(Boolean).join(" ")) : null];
  }

  function desenhar() {
    const nova = h("div", {}, tela());
    patchChildren(ui.no, nova);
    const escolha = ui.no.querySelector("select");
    if (escolha) escolha.value = ui.filtros.frente;
    medir();  // `selected` não vale mais depois que a pessoa mexe na lista
  }

  // O que só se sabe com a tela medida: quantas rotinas cabem na linha "Todo dia", se os cartões passam da dobra e onde os dias rolam.
  function medir() {
    if (!ui.no.clientWidth) return;
    const fila = ui.no.querySelector(".cl-fila"), grade = ui.no.querySelector(".cl-sem, .cl-mes");
    if (fila) {
      const chips = [...fila.children], outras = fila.nextElementSibling, descem = () => chips.filter((no) => no.offsetTop > chips[0].offsetTop);
      outras.hidden = true;
      if (descem().length) { outras.hidden = false; outras.textContent = "ver mais " + chips.length; }
      const fora = descem();
      if (fora.length) outras.textContent = "ver mais " + fora.length;
      for (const no of chips) no.style.visibility = fora.includes(no) ? "hidden" : "";
    }
    ui.no.classList.remove("apertado");
    const ultimo = Math.max(0, ...[...ui.no.querySelectorAll(".cl-fazer > button")].map((no) => no.getBoundingClientRect().bottom + ui.no.parentElement.scrollTop));
    ui.no.classList.toggle("apertado", BAIXA.matches && ultimo > innerHeight && grade.scrollWidth <= grade.clientWidth);
    const chave = periodo().join() + (grade?.scrollWidth > grade?.clientWidth), dia = grade?.querySelector("[aria-current=date]");
    if (grade && ui.rolado !== chave) {  // hoje à vista ao abrir o período; depois, a rolagem é da pessoa
      ui.rolado = chave;
      grade.scrollLeft = dia ? dia.getBoundingClientRect().left - grade.getBoundingClientRect().left + grade.scrollLeft : 0;
    }
  }

  // Detalhe: a folha à direita que as outras telas usam ------------------------
  const fato = (nome, valor) => (valor ? [h("dt", {}, nome), h("dd", {}, valor)] : null);
  function folha(chave, marca, titulo, nota, ...corpo) {
    if (!startPanel("calendario:" + chave)) return;
    const caixa = h("div", { class: "cl-folha" }, corpo);
    caixa.addEventListener("click", clicar);
    teamPanel(marca, titulo, nota, caixa);
  }

  function abrirItem(item) {
    if (item.decisao?.chave) return showDecision(item.decisao.chave);
    const { rotina, vez, lembrete, limite, card } = item, face = (ui.ultima?.frentes || []).find((frente) => frente.id === item.frente), ultima = rotina?.ultima, conferida = rotina?.agendador;
    const fatos = rotina ? [fato("Quando", routineRule(rotina)), vez ? fato("Neste dia", `${maiuscula(perto(vez.data))}: ${dizVez(vez)}`) : null, vez?.resultado && fato("Resultado", vez.resultado),
      fato("Último registro", ultima ? `${NOMES[ultima.estado]}, ${momento(ultima.data)}${ultima.resultado && (!ultima.vez || ultima.vez !== vez?.vez) && ultima.resultado !== vez?.resultado ? ". " + ultima.resultado : ""}` : "Nenhum"), rotina.atrasada && fato("Sem registro", momento(rotina.atrasada)),
      fato("No computador", conferida ? `${conferida.ligada ? "Ligada" : "Desligada"}, conferida em ${momento(conferida.conferida_em)}` : "Ainda não conferida"), fato("Quem", rotina.quem_nome), fato("Onde", rotina.onde), fato("Nota", rotina.nota)]
      : limite ? [fato("Quando", maiuscula(perto(limite.data)) + (limite.hora ? ", às " + shortHour(limite.hora) : "")), fato("Janela", limite.janela === "5h" ? "5 horas" : "Semana"), limite.antiga && fato("Leitura", "Antiga; a data pode ter mudado")]
      : [fato("Quando", maiuscula(perto(item.dia)) + (item.hora ? ", às " + shortHour(item.hora) : "")), lembrete && fato("Texto", lembrete.texto), lembrete && card && fato("Card", [card.numero && "@" + card.numero, card.titulo].filter(Boolean).join(" ")), !limite && item.sem_dona && fato("Frente", "Sem dona")];
    folha(item.k, face ? agentIcon(face, 40) : null, item.titulo, face?.nome, h("section", { class: "agt-parte" }, item.diz ? h("p", { class: "cl-dest" }, situacao(item)) : null, h("dl", { class: "cl-fatos" }, fatos),
      card?.id ? h("button", { type: "button", class: "botao primario", "data-card": card.id }, "Abrir card" + (card.numero ? " @" + card.numero : ""))
        : rotina ? botao("rotinas", "Ver rotinas") : limite ? botao("limites", "Ver limites") : null));
  }

  function abrirDia(dia) {
    const dados = SNAPSHOT ? daCopia() : [ui.lidas.get(periodo().join(" ")), ui.atual].find((lida) => lida && lida.inicio <= dia && dia <= lida.fim);
    if (!dados) return;
    const doDia = itensDe(dados).filter((item) => item.dia === dia), itens = doDia.filter(ui.filtros.passa), [auto, fazer] = [true, false].map((sozinho) => itens.filter((item) => Boolean(item.sozinho) === sozinho));
    folha(dia, null, maiuscula(porExtenso(dia)), null, fazer.length ? teamPart("Para fazer", fazer.length, h("div", { class: "cl-lista" }, fazer.map(cartao))) : teamPart("Para fazer", "", vazio(dados, doDia.filter((item) => !item.sozinho).length) || nada("Falta ler uma parte.")),
      auto.length ? teamPart("Roda sozinho", auto.length, h("div", { class: "cl-lista" }, auto.map(linha))) : null);
  }

  // Ações -------------------------------------------------------------------
  function irPara(dia) {
    ui.ref = dia && segunda(dia) !== segunda(hoje()) && !(visao() === "mes" && soma(segunda(dia), 6).slice(0, 7) === soma(segunda(hoje()), 6).slice(0, 7)) ? dia : null;
    ler(ui.atual?.hoje === hoje() ? [periodo()] : daTela());
    desenhar();
  }
  function filtrarFrente(id) {
    ui.frente = id;
    if (!id.startsWith("#")) setPref("calendario.frente", id);
    desenhar();
  }
  function limparFiltro() {
    ui.frente = "";
    for (const nome of ["frente", "lugar"]) setPref("calendario." + nome, "");
    if (app.busca) searchBoard("");
    desenhar();
  }
  const andar = (n) => irPara(visao() === "semana" ? soma(referencia(), 7 * n) : n > 0 ? soma(mesVisto() + "-01", 31).slice(0, 7) + "-01" : soma(mesVisto() + "-01", -1).slice(0, 7) + "-01");
  function trocarVisao(nova) {
    if (nova === visao()) return;
    if (ui.ref) ui.ref = nova === "mes" ? segunda(ui.ref) : mesVisto() + "-01";
    setPref("calendario.visao", nova);
    irPara(ui.ref);
  }
  function irUso(aba) {
    setPref("semana.aba", aba);
    location.hash = "semana";
  }
  const ACOES = { antes: () => andar(-1), depois: () => andar(1), hoje: () => irPara(null), tentar: () => { ler(); desenhar(); }, limpar: limparFiltro, rotinas: () => irUso("rotinas"), limites: () => irUso("limites"), decisoes: () => { location.hash = "perguntas"; },
    todoDia: () => { const itens = deTodoDia(ui.lidas.get(periodo().join(" ")), ui.filtros); folha("todo-dia", null, "Todo dia", null, teamPart("", "", h("div", { class: "cl-lista" }, itens.map((item) => h("button", { ...abre(item, "y-"), class: "cl-lin" }, h("b", {}, item.titulo), h("span", { class: "cl-est" }, item.quando)))))); },
    atrasados: () => { const dados = SNAPSHOT ? daCopia() : ui.atual; folha("atrasados", null, "Atrasado", null, teamPart("", "", h("div", { class: "cl-lista" }, atrasados(dados, itensDe(dados)).filter(ui.filtros.passa).map(linha)))); } };

  function clicar(event) {
    const alvo = event.target.closest("button");
    if (!alvo || alvo.disabled) return;
    const { acao, item, dia, decisao, card, visao: nova, lugar } = alvo.dataset;
    if (acao) ACOES[acao]();
    else if (item) abrirItem(ui.itens.get(item));
    else if (decisao) showDecision(decisao);
    else if (card) openTask(card);
    else if (nova) trocarVisao(nova);
    else if (lugar !== undefined) { setPref("calendario.lugar", lugar); desenhar(); }
    else if (dia) abrirDia(dia);
  }

  function teclar(event) {
    if (!naTela() || event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || app.visualizador) return;
    if (event.target.closest?.("input, textarea, select, [contenteditable], #painel, .pn, .navegacao, dialog, [popover], [role=menu]")) return;
    const dia = event.target.closest?.(".cl-num")?.dataset.dia, passo = dia && { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[event.key];
    if (passo) {
      const novo = soma(dia, passo), [inicio, fim] = periodo();
      if (novo < inicio || novo > fim) irPara(novo);
      ui.no.querySelector(`.cl-num[data-dia="${novo}"]`)?.focus();
    } else {
      const faz = { ArrowLeft: () => andar(-1), ArrowRight: () => andar(1), t: () => irPara(null), s: () => trocarVisao("semana"), m: () => trocarVisao("mes") }[event.key.length === 1 ? event.key.toLowerCase() : event.key];
      if (!faz) return;
      faz();
    }
    event.preventDefault();
  }

  function criar() {
    ui.no = h("div", { class: "cl" });
    ui.no.addEventListener("click", clicar);
    ui.no.addEventListener("change", (event) => { if (event.target.dataset.filtro) { filtrarFrente(event.target.value); } });
    document.addEventListener("keydown", teclar);
    window.addEventListener("decisoes:marcadas", () => { if (naTela()) desenhar(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden && naTela()) { ler(); desenhar(); } });
    document.addEventListener("yabook:ligacao", () => { if (naTela()) ler(undefined, true); });
    new ResizeObserver(medir).observe(ui.no);
    BAIXA.addEventListener("change", () => { if (naTela()) desenhar(); });
    setInterval(() => { if (naTela() && ui.dia && ui.dia !== hoje()) { conferir(); desenhar(); } }, 2000);
  }

  // O mesmo nó a cada atualização do quadro: só redesenha com o que já foi lido.
  window.Calendario = { render() {
    if (!ui.no) criar();
    if (!ui.no.isConnected) ler();
    else conferir();
    desenhar();
    return ui.no;
  } };
})();
