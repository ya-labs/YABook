"""Hook da versão testada num processo só: um evento por linha na entrada, uma resposta por linha na saída.

O Claude abre um processo por evento; aqui eles seguem no mesmo, que é bem mais rápido. A conversa passa pelo mesmo
`main` do hook, com o estado em disco. Quem mede tempo e limite do host é o `rodar.py`."""
import contextlib
import io
import json
import sys

sys.path.insert(0, sys.argv[1])
import yabook_hook

for line in sys.stdin:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        yabook_hook.main([], io.StringIO(line))
    print(json.dumps(dict(saida=out.getvalue(), erro=err.getvalue())), flush=True)
