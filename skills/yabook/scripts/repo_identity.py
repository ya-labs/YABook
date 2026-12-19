"""Endereços do repositório do YABook tratados como um só.

O dado gravado não muda: só a comparação usa a forma comum. O primeiro endereço é a forma comum porque os
arquivos de calibração e o retrato do fluxo já existentes foram gravados com ele. A extensão e o quadro têm
a mesma lista em JavaScript; `test_repo_identity.py` confere que são iguais.
"""
ADDRESSES = ("ya-labs/YABook", "nicolasmacardoso/YABook")
_KNOWN = {address.lower() for address in ADDRESSES}


def identity(ref):
    """`dono/repo` ou `dono/repo#n` na forma usada para comparar; qualquer outro endereço só perde as maiúsculas."""
    repo, mark, number = str(ref).lower().partition("#")
    return (ADDRESSES[0].lower() if repo in _KNOWN else repo) + mark + number


def addresses(repo):
    """Endereços que valem para o repositório: os dois do YABook ou só o informado."""
    return ADDRESSES if repo.lower() in _KNOWN else (repo,)
