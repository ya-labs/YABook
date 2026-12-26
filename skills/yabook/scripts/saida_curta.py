"""Saída de busca mais curta para o agente, sem perder conteúdo e sem trocar o comando.

O comando já rodou: o `PostToolUse` do Claude Code devolve a mesma saída em `updatedToolOutput`. Só muda a forma do
`grep -n` com vários arquivos: `caminho:12:texto` em linhas seguidas vira o caminho uma vez e `12:texto` embaixo.
Nenhuma linha é cortada nem resumida. Comando que falhou não passa por aqui (vai para `PostToolUseFailure`).
"""
import re

FOUND = re.compile(r"((?:[A-Za-z]:)?[^\s:]+):(\d+:.*)", re.S)
MINIMUM_RUN = 3  # menos que isso, a linha do caminho não compensa
MINIMUM_GAIN = 400  # caracteres; abaixo disso a saída fica como veio


def group_paths(text):
    """Junta as linhas seguidas do mesmo arquivo; as outras linhas passam iguais."""
    rows, run, current = [], [], None

    def close():
        if len(run) >= MINIMUM_RUN:
            rows.append(current + ":")
            rows.extend("  " + found for _, found in run)
        else:
            rows.extend(line for line, _ in run)
        run.clear()

    for line in text.split("\n"):
        match = FOUND.fullmatch(line)
        path = match.group(1) if match and re.search(r"[./\\]", match.group(1)) else None
        if path != current:
            close()
            current = path
        if path:
            run.append((line, match.group(2)))
        else:
            rows.append(line)
    close()
    return "\n".join(rows)


def shorter(event):
    """`tool_response` do Bash com a saída agrupada, ou None quando não há ganho."""
    response = event.get("tool_response")
    if event.get("tool_name") != "Bash" or not isinstance(response, dict):
        return None
    text = response.get("stdout")
    if not isinstance(text, str) or response.get("interrupted") or response.get("isImage"):
        return None
    if response.get("persistedOutputPath"):  # o Claude Code já trocou por prévia e arquivo
        return None
    grouped = group_paths(text)
    return dict(response, stdout=grouped) if len(text) - len(grouped) >= MINIMUM_GAIN else None
