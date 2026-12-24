"""Formatos usados também pelos cards e pelo Docs; sem dependência do resto da memória."""
import re

ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}$")
SECRET = re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{24,}|-----BEGIN .*PRIVATE KEY-----)")
