// Tela Testes: o que está sendo testado, o que o último teste concluiu, quem testa e o que vem depois. Só leitura: quem roda,
// julga e faz a conta é o programa dos duelos. Dado que falta some ou aparece como "sem registro"; nada é estimado aqui.
const Testes = (() => {
  const GENTE = {
    metricas: { nome: "Métricas", desenho: "metricas", faz: "Compara dois jeitos de trabalhar" },
    observador: { nome: "Observador da semana", desenho: "rotinas", faz: "Procura problemas nas conversas" },  // sem ícone próprio: usa o de Rotinas
  };
  const TUBO = '<g transform="rotate(45 12 12)"><path d="M7.5 3h9M8.5 3v14.5a3.5 3.5 0 0 0 7 0V3"/><path class="cheio" d="M8.5 12h7v5.5a3.5 3.5 0 0 1-7 0z"/></g>';
  const SINAIS = { venceu: "M5 12.5l4.5 4.5L19 7.5", igual: "M5 9.5h14M5 14.5h14", invalido: "M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16zM6.5 17.5l11-11", parou: "M9 6v12M15 6v12", semconta: "M6 12h12" };
  const MEDIDAS = {
    custo: ["Custo de cada entrega", (lado) => dinheiro(lado.custo)],
    tempo: ["Tempo de cada entrega", (lado) => `${Math.round(lado.tempo)} s`],
    aprovadas: ["Entregas aprovadas", (lado) => `${lado.aprovadas} de ${lado.julgadas}`],
  };
  const LINHAS = 5, LINHAS_BAIXA = 3, FAIXAS = 3;  // o CSS esconde o resto da lista; aqui, só se "Ver todos" aparece
  const aberto = new Set();  // o que a pessoa abriu, pelo teste: a atualização ao vivo desenha igual
  const cores = {};
  let raiz = null, lido = null;

  const dinheiro = (valor) => "US$ " + valor.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const maiuscula = (texto) => texto.charAt(0).toUpperCase() + texto.slice(1);
  const minuscula = (texto) => texto.charAt(0).toLowerCase() + texto.slice(1);
  const frase = (texto) => maiuscula(texto).replace(/\.?$/, ".");
  const nome = (duelo) => duelo.texto?.nome || duelo.nome;

  // "hoje, 09:12", "amanhã, 20:00" ou "26/12"; a hora de outro dia só entra quando `comHora` pede.
  function quando(ts, comHora = false) {
    if (!ts) return null;
    if (/T.*(Z|[+-]\d{2}:?\d{2})$/.test(ts)) ts = new Date(ts).toLocaleString("sv-SE", { timeZone: "America/Sao_Paulo" });
    const [dia, hora = ""] = ts.split(/[T ]/), daqui = (n) => new Date(Date.now() + n * 86400000).toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });
    const perto = dia === daqui(0) ? "hoje" : dia === daqui(1) ? "amanhã" : null;
    return [perto || dia.split("-").slice(1).reverse().join("/"), (perto || comHora) && hora ? hora.slice(0, 5) : null].filter(Boolean).join(", ");
  }

  function svg(desenho, classe = null) {
    const no = h("span", { class: classe, "aria-hidden": "true" });
    no.innerHTML = `<svg viewBox="0 0 24 24">${desenho}</svg>`;
    return no;
  }
  const sinal = (qual) => svg(`<path d="${SINAIS[qual]}"/>`, "ts-sinal");
  const seta = () => svg('<path d="M6 9.5l6 6 6-6"/>', "ts-seta");
  function icone(quem, lado, gira = false) {
    const gente = GENTE[quem], marca = agentIcon({ nome: gente?.desenho || "", papel: gente ? "coordenador" : "", cor: cores[quem] }, lado, gira ? "gira" : "");
    if (!gente) marca.querySelector("svg").innerHTML = TUBO;
    return marca;
  }
  const blocos = (feitos, total, vivo) => h("span", { class: "ts-blocos", "data-vivo": String(vivo), style: `--n:${total}`, role: "img", "aria-label": `${feitos} de ${total} prontos` },
    Array.from({ length: total }, (_, n) => h("i", { class: n < feitos ? "ts-feito" : vivo && n === feitos ? "ts-agora-bloco" : null })));

  // O combinado é até 90 caracteres. Com folga; o que passar disso é cortado, e o texto inteiro fica na dica.
  const EFEITO = 120;
  function efeitoDe(duelo) {
    const letras = [...(duelo.efeito || "")];
    return letras.length > EFEITO ? { texto: letras.slice(0, EFEITO - 1).join("").trimEnd() + "…", dica: duelo.efeito } : { texto: letras.join(""), dica: null };
  }

  // O que abre no lugar: guarda o que a pessoa abriu e mantém o foco na troca.
  const abre = (chave, classe, resumo, ...resto) => h("details", { class: classe, open: aberto.has(chave),
    ontoggle: (evento) => { if (evento.target.open) aberto.add(chave); else aberto.delete(chave); } }, h("summary", { "data-foco": chave }, resumo, seta()), resto);

  // Leitura do duelo --------------------------------------------------------
  // O primeiro lado é o de comparação. O nome curto é do que se testa; se venceu o outro lado, trocam de lugar.
  function vencedor(duelo) {
    const [base, novo] = duelo.lados, outro = duelo.texto?.contra || base.nome, curto = duelo.texto?.nome || novo.nome;
    return duelo.ganho.vencedor === novo.nome ? { nome: curto, contra: outro } : { nome: outro, contra: curto };
  }

  // O motivo sem os códigos e sem a hora, que vem dentro do texto só quando foi o limite de uso.
  function motivo(duelo) {
    const [, texto, hora] = /^(.*?)(?:, em (\d\d\/\d\d \d\d:\d\d))?$/s.exec(duelo.motivo || "");
    if (duelo.situacao === "inválido") return { texto: /^mudou no meio/.test(texto) ? "algo mudou no meio" : minuscula(texto), hora: null };
    return { texto: minuscula(texto.replace(/^parado /, "")) || "sem registro", hora: hora ? hora.replace(" ", ", ") : null };
  }

  function resultado(duelo) {
    const { ganho, lados } = duelo, iguais = lados.length > 1 && lados[0].julgadas > 0 && lados[0].aprovadas === lados[1].aprovadas && lados[0].julgadas === lados[1].julgadas;
    const comum = { duelo, id: duelo.id, em: Date.parse(duelo.concluido) || 0, quando: quando(duelo.concluido), porque: (duelo.porque || []).map(frase), nome: nome(duelo) };
    if (!ganho || !lados.some((lado) => lado.julgadas)) return { ...comum, veredito: "semconta", resto: lido?.calculando ? "a conta está sendo feita" : "sem resultado registrado" };
    const acertos = iguais ? `Os dois acertaram ${lados[0].aprovadas} de ${lados[0].julgadas}` : lados.map((lado, n) => `${nomes(duelo)[n]} acertou ${lado.aprovadas} de ${lado.julgadas}`).join("; ");
    if (!ganho.vencedor) return { ...comum, veredito: "igual", destaque: "Sem diferença clara", tambem: duelo.porque?.[0] || acertos.replace(/^Os dois/, "os dois"), acertos };
    // "Aprovou mais (8 de 8 contra 3 de 8)": o destaque fica curto, e a conta vai para o complemento
    const [, destaque, conta] = /^(.*?)(?: \((.*)\))?$/s.exec(ganho.destaque), mas = ganho.mas ? ", mas " + ganho.mas : "";
    // continua a frase do destaque: " e 12% mais rápido, com os mesmos acertos" ou ", 9 de 9 contra 6 de 9, mas saiu 20% mais caro"
    const tambem = (conta ? `, ${conta}${ganho.tambem ? ", e foi " + ganho.tambem : ""}` : (ganho.tambem ? " e " + ganho.tambem : "") + (iguais ? ", com os mesmos acertos" : "")) + mas;
    return { ...comum, ...vencedor(duelo), veredito: "venceu", destaque: maiuscula(destaque), tambem, acertos: ganho.medida === "aprovadas" ? null : acertos };
  }

  const nomes = (duelo) => [duelo.texto?.contra || duelo.lados[0].nome, duelo.texto?.nome || duelo.lados[1]?.nome];

  // O que roda e o que parou depois do último resultado fica em "Agora"; o mais antigo vai para a lista.
  function separar(duelos) {
    const feitos = duelos.filter((duelo) => duelo.situacao === "terminado").map(resultado).sort((a, b) => b.em - a.em);
    // com a conta do mais novo ainda por fazer, nenhum outro toma o lugar dele
    const ultimo = lido?.calculando && feitos[0]?.veredito === "semconta" ? undefined : feitos.find((item) => item.veredito !== "semconta");
    const parados = duelos.filter((duelo) => ["parado", "interrompido", "inválido"].includes(duelo.situacao)).sort((a, b) => (b.mudou || 0) - (a.mudou || 0));
    const recente = (duelo) => (duelo.mudou || 0) * 1000 > (ultimo?.em || 0);
    const agora = [...duelos.filter((duelo) => duelo.situacao === "rodando"), ...parados.filter(recente)];
    const antigos = [...agora.slice(FAIXAS), ...parados.filter((duelo) => !recente(duelo))].map((duelo) => {
      const nulo = duelo.situacao === "inválido", porque = motivo(duelo);
      return { duelo, id: duelo.id, nome: nome(duelo), em: (duelo.mudou || 0) * 1000, quando: porque.hora, porque: [], veredito: nulo ? "invalido" : "parou",
        resto: porque.texto + (nulo ? "" : `, com ${duelo.prontos} de ${duelo.pares} prontos`) };
    });
    return { agora: agora.slice(0, FAIXAS), ultimo, antes: [...feitos.filter((item) => item !== ultimo), ...antigos].sort((a, b) => b.em - a.em) };
  }

  // Partes ------------------------------------------------------------------
  function faixa(duelo, varios) {
    const vivo = duelo.situacao === "rodando", vale = duelo.situacao !== "inválido", porque = motivo(duelo), texto = duelo.texto?.frase || duelo.pergunta;
    const fatos = [["Quem testa", GENTE.metricas.nome], ["Pergunta", varios ? texto : null], ["Começou", quando(duelo.criado, true)], ["Parou", porque.hora],
      ["Motivo", !vale && duelo.motivo && minuscula(duelo.motivo) !== porque.texto ? maiuscula(duelo.motivo) : null],
      ["Já gastou", duelo.gasto ? dinheiro(duelo.gasto) : null], ["Ainda deve gastar", vale && duelo.falta_gastar ? "cerca de " + dinheiro(duelo.falta_gastar) : null]];
    const estado = vivo ? h("span", { class: "ts-estado ts-vivo" }, h("i"), "Testando agora")
      : h("span", { class: "ts-estado " + (vale ? "ts-parou" : "ts-nulo") }, sinal(vale ? "parou" : "invalido"), h("span", {}, `${vale ? "Parou" : "Não valeu"}: ${porque.texto}`));
    const nota = vivo ? duelo.atual?.nome && "Fazendo: " + duelo.atual.nome : vale ? porque.hora : "O resultado foi descartado.";
    return abre("agora:" + duelo.id, "ts-faixa", [icone("metricas", 48, vivo),
      h("span", { class: "ts-fx-nome" }, estado, h("b", {}, nome(duelo)), h("small", {}, texto)),
      h("span", { class: "ts-fx-anda" }, vale && duelo.pares ? blocos(duelo.prontos, duelo.pares, vivo) : null, nota ? h("small", {}, nota) : null),
      vale && duelo.pares ? h("span", { class: "ts-fx-conta" }, h("b", {}, `${duelo.prontos} de ${duelo.pares}`), " prontos") : null],
      h("dl", { class: "ts-fatos" }, fatos.filter(([, valor]) => valor).map(([rotulo, valor]) => h("div", {}, h("dt", {}, rotulo), h("dd", {}, valor)))));
  }

  const quieta = (titulo, nota) => h("div", { class: "ts-faixa ts-quieta" }, icone("", 40), h("span", { class: "ts-fx-nome" }, h("b", {}, titulo), nota ? h("small", {}, nota) : null));

  function agora(partes, depois) {
    const { agora: lista, ultimo } = partes, proximo = depois.find((item) => item.hora);
    if (lista.length) return h("section", { class: "ts-agora", "data-n": String(lista.length), "aria-label": "Agora" }, lista.map((duelo) => faixa(duelo, lista.length > 1)));
    return h("section", { class: "ts-agora", "aria-label": "Agora" }, quieta(ultimo || lido.calculando ? "Nada rodando agora" : "Nada rodando agora, e nenhum resultado registrado",
      proximo ? `O próximo com hora: ${proximo.nome}, ${proximo.quando}` : ultimo || lido.calculando ? null : "Quando um teste começar ou terminar, ele aparece aqui."));
  }

  // Um lado contra o outro, na medida que deu o destaque. Só nome e barra: os valores ficam em "Números".
  function confronto(item) {
    const medida = item.duelo.ganho?.medida, lados = item.duelo.lados.map((lado, n) => ({ nome: nomes(item.duelo)[n], valor: lado[medida], ganhou: item.duelo.ganho?.vencedor === lado.nome }));
    if (!MEDIDAS[medida] || !["venceu", "igual"].includes(item.veredito) || lados.some((lado) => typeof lado.valor !== "number")) return null;
    const maior = Math.max(...lados.map((lado) => lado.valor));
    if (!(maior > 0)) return null;
    return h("div", { class: "ts-confronto" + (item.veredito === "igual" ? " ts-igual" : "") }, h("p", {}, MEDIDAS[medida][0]),
      lados.sort((a, b) => b.ganhou - a.ganhou).map((lado) => h("div", { class: "ts-lado" + (lado.ganhou ? " ts-ganhou" : "") }, h("b", {}, lado.nome),
        h("span", { class: "ts-barra" }, h("i", { style: `width:${(lado.valor / maior * 100).toFixed(1)}%` })))),
      item.acertos ? h("small", {}, frase(item.acertos)) : null);
  }

  function numeros(duelo) {
    const contas = Object.entries(MEDIDAS).filter(([campo]) => duelo.lados.length > 1 && duelo.lados.every((lado) => typeof lado[campo] === "number") && (campo !== "aprovadas" || duelo.lados.some((lado) => lado.julgadas)))
      .map(([, [rotulo, valor]]) => `${rotulo}: ${duelo.lados.map((lado, n) => `${valor(lado)} em ${nomes(duelo)[n]}`).join(" e ")}.`);
    return [...contas, duelo.gasto ? `O teste gastou ${dinheiro(duelo.gasto)}.` : null].filter(Boolean);
  }

  function porques(item) {
    const parte = (titulo, conteudo) => h("div", {}, h("h3", {}, titulo), conteudo), contas = numeros(item.duelo);
    return h("div", { class: "ts-porque" }, item.porque.length ? parte("Por quê", h("ul", {}, item.porque.map((texto) => h("li", {}, texto)))) : null,
      item.duelo.motivo ? parte("O que aconteceu", h("p", {}, frase(item.duelo.motivo))) : null,
      item.duelo.aviso ? parte("Atenção", h("p", {}, frase(item.duelo.aviso))) : null,
      item.duelo.pergunta ? parte("O que foi perguntado", h("p", {}, item.duelo.pergunta)) : null,
      contas.length ? parte("Números", contas.map((texto) => h("p", {}, texto))) : null);
  }

  function ultimo(item, rodando) {
    if (!item) {
      const falta = rodando ? rodando.pares - rodando.prontos : 0;
      return h("section", { class: "ts-faixa ts-quieta" }, ...quieta(lido.calculando ? "Fazendo a conta dos resultados" : "Nenhum resultado registrado ainda",
        lido.calculando ? "A conclusão aparece aqui quando a conta terminar." : falta === 1 ? "O primeiro sai quando terminar a tarefa que falta." : falta ? `O primeiro sai quando terminarem as ${falta} tarefas que faltam.`
          : "Quando um teste terminar, a conclusão aparece aqui.").childNodes);
    }
    const chave = "ultimo:" + item.id, visto = aberto.has(chave), lado = confronto(item), efeito = efeitoDe(item.duelo);
    const alternar = () => { if (visto) aberto.delete(chave); else aberto.add(chave); desenhar(); };
    return h("section", { class: "ts-ultimo" + (lado ? "" : " ts-so"), "aria-label": "Último resultado" },
      h("header", {}, icone("metricas", 36), h("span", {}, h("b", {}, "Último resultado"), h("small", {}, [GENTE.metricas.nome, item.quando].filter(Boolean).join(", ")))),
      h("div", { class: "ts-frase" }, h("h2", {}, item.veredito === "venceu" ? `${item.nome} venceu` : item.nome), h("p", { class: "ts-grande", "data-v": item.veredito }, item.destaque),
        item.tambem ? h("p", { class: "ts-tambem" }, frase(item.tambem.replace(/^ e /, "também ").replace(/^, /, ""))) : null),
      lado,
      h("div", { class: "ts-pe" + (efeito.texto ? " ts-efeito" : "") }, efeito.texto ? h("span", { title: efeito.dica }, h("small", {}, "O que mudou no YABook"), h("b", {}, efeito.texto)) : null,
        h("button", { type: "button", class: "ts-acao", "data-foco": chave, "aria-expanded": String(visto), "aria-controls": "ts-porque", onclick: alternar },
          visto ? "Recolher" : item.porque.length ? "Ver por quê" : "Ver detalhes")),
      h("div", { id: "ts-porque", hidden: !visto }, porques(item)));
  }

  const PALAVRAS = { venceu: "Ganhou de", igual: "Sem diferença clara", invalido: "Não valeu", parou: "Parou", semconta: "Terminou" };
  function linha(item) {
    const resto = item.veredito === "venceu" ? ` ${item.contra}: ${minuscula(item.destaque)}${item.tambem}` : ": " + (item.resto || item.tambem);
    return abre("antes:" + item.id, "ts-res", [icone("metricas", 36), h("span", { class: "ts-res-txt" }, h("b", {}, item.nome),
      h("span", {}, h("span", { class: "ts-palavra", "data-v": item.veredito }, sinal(item.veredito), PALAVRAS[item.veredito]), resto)), item.quando ? h("small", {}, item.quando) : null],
      h("div", { class: "ts-res-mais" }, confronto(item), h("div", {}, porques(item), h("p", { class: "ts-efeito-l", title: efeitoDe(item.duelo).dica }, "O que mudou no YABook: " + (efeitoDe(item.duelo).texto || "sem registro")))));
  }

  function antes(lista) {
    const todos = aberto.has("todos"), avisos = [lido.calculando ? `Fazendo a conta de ${lido.calculando === 1 ? "1 resultado" : `${lido.calculando} resultados`}.` : null,
      lido.ilegiveis?.length ? `Não consegui ler ${lido.ilegiveis.length === 1 ? "1 teste" : `${lido.ilegiveis.length} testes`}.` : null].filter(Boolean).join(" ");
    return h("div", { class: "ts-antes" }, lista.length ? h("section", {}, h("h2", {}, "Antes desse"), h("div", { class: "ts-lista" + (todos ? " ts-tudo" : "") }, lista.map(linha))) : null,
      h("div", { class: "ts-pe-lista" }, lista.length > LINHAS_BAIXA ? h("button", { type: "button", class: "ts-todos", "data-cabe": lista.length <= LINHAS ? "sim" : null, "data-foco": "todos", "aria-expanded": String(todos),
        onclick: () => { if (todos) aberto.delete("todos"); else aberto.add("todos"); desenhar(); } }, todos ? "Ver menos" : "Ver todos") : null, avisos ? h("p", { class: "ts-ilegivel", role: "status" }, avisos) : null));
  }

  function quemTesta(partes) {
    const falta = () => h("span", { class: "ts-sr" }, "sem registro"), dado = (rotulo, valor) => h("span", {}, rotulo + " ", h("b", {}, valor || falta()));
    const rodando = partes.agora.some((duelo) => duelo.situacao === "rodando"), feitos = [partes.ultimo, ...partes.antes].filter((item) => item?.duelo.concluido).sort((a, b) => b.em - a.em);
    const gente = (lido.quem || [{ chave: "metricas" }]).filter((item) => GENTE[item.chave]);
    return h("section", { class: "ts-lateral" }, h("h2", {}, "Quem testa"), h("ul", {}, gente.map((item) => {
      const duelos = item.chave === "metricas", viva = duelos && rodando;
      const ultima = duelos ? feitos[0]?.quando : quando(item.ultima), proxima = duelos ? (lido.a_seguir?.length ? "sem hora" : "sem data") : quando(item.proxima, true);
      return h("li", {}, icone(item.chave, 36), h("div", {}, h("p", { class: "ts-qt-nome" }, h("b", {}, item.rotina || GENTE[item.chave].nome),
        viva ? h("span", { class: "ts-estado ts-vivo" }, h("i"), "Testando") : item.pausado ? h("span", { class: "ts-estado ts-parou" }, sinal("parou"), "Pausado") : null),
        h("p", {}, GENTE[item.chave].faz), h("p", { class: "ts-qt-datas" }, dado("Última", ultima), item.pausado ? dado("Motivo:", null) : dado("Próxima", proxima))));
    })));
  }

  const marcados = () => [...(lido.quem || []).filter((item) => item.proxima && !item.pausado).sort((a, b) => a.proxima.localeCompare(b.proxima))
    .map((item) => ({ quem: item.chave, nome: item.rotina, quando: quando(item.proxima, true), hora: true })),
    ...(lido.a_seguir || []).map((item) => ({ quem: "metricas", nome: item.nome || item.id, quando: "na fila, sem hora" }))];
  const vemDepois = (lista) => h("section", { class: "ts-lateral" }, h("h2", {}, "O que vem depois"), lista.length ? h("ul", { class: "ts-fila" }, lista.map((item) =>
    h("li", {}, icone(item.quem, 32), h("div", {}, h("b", {}, item.nome), h("p", { class: item.hora ? "ts-hora" : null }, maiuscula(item.quando)))))) : h("p", { class: "ts-nenhum" }, "Nenhum teste marcado."));

  // Desenho -----------------------------------------------------------------
  function tela(erro) {
    if (!lido) return h("div", { class: "ts" }, h("div", { class: "ts-aviso", role: "alert" }, h("h2", {}, "Não consegui ler os testes"),
      h("p", {}, "O que está rodando continua. Só esta tela não conseguiu ler."), h("button", { type: "button", class: "ts-acao", "data-foco": "de-novo", onclick: deNovo }, "Tentar de novo")));
    for (const item of lido.quem || []) cores[item.chave] = item.cor;
    const partes = separar(lido.duelos), depois = marcados(), nada = !partes.ultimo && !partes.agora.length && !lido.calculando;
    return h("div", { class: "ts" }, h("p", { class: "ts-lido", role: "status" }, erro || lido.falhou ? "Não consegui atualizar. Lido " + quando(lido.lido_em, true) : null), agora(partes, depois),
      h("div", { class: "ts-corpo" }, h("div", { class: "ts-principal" }, nada ? null : ultimo(partes.ultimo, partes.agora.find((duelo) => duelo.situacao === "rodando")),
        partes.ultimo ? null : quemTesta(partes), antes(partes.antes)), h("aside", { class: "ts-coluna" }, partes.ultimo ? quemTesta(partes) : null, vemDepois(depois))));
  }

  // Troca só o que mudou: o resto da tela, a rolagem e a luz de quem testa continuam de onde estavam.
  const PARTES = ".ts, .ts-corpo, .ts-principal, .ts-coluna, .ts-antes, .ts-antes > section, .ts-lista, .ts-agora";
  function trocar(velho, novo) {
    if (velho.isEqualNode(novo)) return;
    if (velho.matches(PARTES) && velho.className === novo.className && velho.dataset.n === novo.dataset.n && velho.children.length === novo.children.length) {
      const novos = [...novo.children];
      [...velho.children].forEach((filho, n) => trocar(filho, novos[n]));
    } else velho.replaceWith(novo);
  }

  function desenhar(erro) {
    const nova = tela(erro), foco = raiz?.contains(document.activeElement) ? document.activeElement.dataset.foco : null;
    if (!raiz) raiz = h("div", { class: "ts-raiz" }, nova);
    else trocar(raiz.firstChild, nova);
    if (foco && !raiz.contains(document.activeElement)) [...raiz.querySelectorAll("[data-foco]")].find((no) => no.dataset.foco === foco)?.focus({ preventScroll: true });
    return raiz;
  }

  function deNovo(evento) {
    if (evento.currentTarget.getAttribute("aria-disabled")) return;
    evento.currentTarget.setAttribute("aria-disabled", "true");
    evento.currentTarget.textContent = "Lendo…";
    render();
  }

  // O mesmo nó a cada leitura: a tela em volta não o tira do lugar.
  async function renderizar() {
    let erro = null;
    try {
      lido = await chatRequest("/api/testes");
    } catch (falha) {
      erro = falha;
    }
    // o placar é calculado por trás, e a leitura guardada sai antes da nova: a tela busca de novo até chegar
    const outraVez = () => { if (location.hash === "#testes") render(); };
    retryLater("testes:falha", erro, outraVez);  // espera à parte: depois de uma falha, a conta volta a ser pedida logo
    retryLater("testes", !erro && (lido.calculando || lido.atualizando || lido.falhou), outraVez);
    return desenhar(erro);
  }

  const lendo = () => h("div", { class: "ts" }, h("p", { class: "sr-only", role: "status" }, "Lendo os testes…"), h("div", { class: "ts-osso", style: "height:104px" }),
    h("div", { class: "ts-corpo" }, h("div", { class: "ts-osso", style: "height:350px" }), h("div", { class: "ts-osso", style: "height:350px" })));

  return { render: renderizar, lendo, separar, resultado, motivo };
})();
