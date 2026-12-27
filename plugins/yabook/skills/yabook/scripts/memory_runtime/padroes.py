"""Formatos usados também pelos cards e pelo Docs; sem dependência do resto da memória."""
import re

# Ações que um registro pode declarar em `actions`; reconhecidas em action_clue.py.
ACTIONS = ("criar-card", "criar-issue", "abrir-pr", "escrever-readme", "escrever-plano", "escrever-doc")
# Momentos em que a regra se repete (`remind_on`). Campo à parte: a versão 0.63.3 recusa a base inteira com ação que não conhece.
REMINDERS = ("gravar-arquivo",)
ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}$")
SECRET = re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{24,}|-----BEGIN .*PRIVATE KEY-----)")
