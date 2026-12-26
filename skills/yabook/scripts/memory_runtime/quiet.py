"""Entregar menos memória à toa (#750); opção `memory_quiet` da configuração, desligada por padrão.

A busca é a mesma. Mudam o texto que ela recebe e, em mensagem com muitos termos, a força exigida para entregar.
Os números foram fixados num estudo antes da prova; mudar um deles exige medir de novo."""
import re

from .retrieval import QUERY_CHARS, retrieve
from .search import STOPWORDS, fold, trivial
from .views import clip

# Texto fixo que o aplicativo põe antes da fala na chamada de voz.
VOICE = re.compile(r"\ASpoken on a voice call, by a caller who may not know of the latest messages above:\s*")
# Palavras que ligam a frase e não dizem o assunto. Em mensagem curta elas podem ser o assunto ("exporta tudo").
FILLER = frozenset("""cada tudo todo toda todos todas nada algum alguma alguns algumas nenhum nenhuma mesmo mesma mesmos
mesmas outro outra outros outras antes depois dentro fora ainda sempre nunca nesta neste nessa nesse nestas nestes nisso
nisto dessa desse desta deste disso disto daquele daquela dele dela deles delas qualquer quaisquer varios varias ambos
tanto tal tao cujo cuja enquanto embora porem contudo portanto assim apenas alem ne ai tipo cara gente coisa coisas bem bom
da vez vezes hoje quero quer queria acho sei fica ficar ficou dar deu ver fala""".split())
WORD = re.compile(r"(?<![\w./-])[\w-]+(?![\w/-]|\.\w)")  # palavra solta; pedaço de nome técnico não conta
KEEP = 4  # termos que precisam sobrar para tirar as palavras de ligação
LONG = 15  # até aqui vale só a força mínima da busca
FACTOR = 1.2  # acima, a força mínima cresce com a raiz do número de termos


def terms(query):
    """Termos que a busca usa: sem palavra comum, letra solta nem número curto."""
    found = {fold(term) for term in re.findall(r"[\w-]+", query) if term.casefold() not in STOPWORDS}
    return {term for term in found if not trivial(term)}


def focused(prompt):
    """A fala sem as palavras de ligação; igual à original quando sobraria pouco assunto."""
    prompt = VOICE.sub("", prompt)
    short = WORD.sub(lambda match: " " if fold(match[0]) in FILLER else match[0], prompt)
    return short if len(terms(short)) >= KEEP else prompt


def quiet(vault, prompt, includes=(), **options):
    """`retrieve` com a fala enxuta. Mensagem longa casa palavras por acaso: sem força para o tamanho dela, nada sai,
    e o resultado traz `silenced`."""
    query = focused(prompt)
    result = retrieve(vault, query, includes, **options)
    result["query"] = clip(prompt, QUERY_CHARS)
    count = len(terms(query))
    if count > LONG and result["strength"] < FACTOR * count ** .5:
        result.pop("others", None)
        result.update(knowledge=[], topics=[], experiences=[], already_delivered=0, silenced=True)
    return result
