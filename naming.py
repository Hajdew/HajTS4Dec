"""Automatyczne nazywanie funkcji, metod i klas zgodnie z konwencją.

Po dekompilacji pliku .pyc nazwy definicji są sprowadzane do wybranej
konwencji, a wszystkie ich użycia w pliku (wywołania, atrybuty, referencje)
są podmieniane razem z nimi:

- ``snake_case`` (PEP 8) – funkcje i metody: ``snake_case``, klasy: ``PascalCase``,
- ``camelCase`` – funkcje i metody: ``camelCase``, klasy: ``PascalCase``.

Nazwy specjalne (``__init__``, ``__name__`` itp.) oraz nazwy już zgodne
z konwencją nie są zmieniane. W razie kolizji nazw zmiana jest pomijana.
"""

import ast
import io
import keyword
import re
import sys
import tokenize

SNAKE_CASE = "snake_case"
CAMEL_CASE = "camelCase"
CONVENTIONS = (SNAKE_CASE, CAMEL_CASE)

_WORDS_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|[0-9]|$)|[A-Z]?[a-z]+|[0-9]+")
_PASCAL_RE = re.compile(r"^_*[A-Z][A-Za-z0-9]*$")


def _split_name(name):
    """Dzieli nazwę na (wiodące podkreślenia, słowa, końcowe podkreślenia)."""
    stripped = name.strip("_")
    leading = len(name) - len(name.lstrip("_"))
    trailing = len(name) - len(name.rstrip("_"))
    return "_" * leading, _WORDS_RE.findall(stripped), "_" * trailing


def to_snake_case(name):
    """Zamienia nazwę na snake_case, zachowując podkreślenia na brzegach."""
    lead, words, trail = _split_name(name)
    if not words:
        return name
    return lead + "_".join(word.lower() for word in words) + trail


def to_camel_case(name):
    """Zamienia nazwę na camelCase, zachowując podkreślenia na brzegach."""
    lead, words, trail = _split_name(name)
    if not words:
        return name
    words = [word.lower() for word in words]
    return lead + words[0] + "".join(word.capitalize() for word in words[1:]) + trail


def to_pascal_case(name):
    """Zamienia nazwę klasy na PascalCase (już poprawnych nazw nie rusza)."""
    if _PASCAL_RE.match(name):
        return name
    lead, words, trail = _split_name(name)
    if not words:
        return name
    return lead + "".join(word.capitalize() for word in words) + trail


def function_name(name, convention):
    """Zwraca nazwę funkcji/metody w wybranej konwencji (lub oryginał)."""
    if name.startswith("__") and name.endswith("__"):
        return name
    if convention == SNAKE_CASE:
        return to_snake_case(name)
    if convention == CAMEL_CASE:
        return to_camel_case(name)
    raise ValueError("Nieznana konwencja: %r" % (convention,))


def class_name(name, convention):
    """Zwraca nazwę klasy w PascalCase (lub oryginał dla złej konwencji)."""
    if convention not in CONVENTIONS:
        raise ValueError("Nieznana konwencja: %r" % (convention,))
    if name.startswith("__") and name.endswith("__"):
        return name
    return to_pascal_case(name)


def _collect_definitions(tree):
    """Zwraca (nazwy funkcji/metod, nazwy klas) znalezione w AST."""
    functions = set()
    classes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.add(node.name)
        elif isinstance(node, ast.ClassDef):
            classes.add(node.name)
    return functions, classes


def _collect_identifiers(tree):
    """Wszystkie nazwy (poza definicjami) występujące w kodzie."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name.split(".")[-1])
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(node.arg)
    return names


def build_rename_map(tree, convention):
    """Buduje mapowanie stara nazwa -> nowa nazwa dla całego pliku.

    Kolizje z istniejącymi nazwami (spoza mapowania) oraz z nazwami
    słów kluczowych są pomijane, żeby nie zepsuć kodu.
    """
    functions, classes = _collect_definitions(tree)
    candidates = {}
    for name in functions:
        candidates[name] = function_name(name, convention)
    for name in classes:
        if name not in candidates:
            candidates[name] = class_name(name, convention)

    # Każda nazwa już obecna w kodzie blokuje zajęcie jej przez nową nazwę.
    taken = _collect_identifiers(tree) | functions | classes
    mapping = {}
    for old in sorted(candidates):
        new = candidates[old]
        if not new or new == old or new in keyword.kwlist:
            continue
        if new in taken:
            continue
        mapping[old] = new
        taken.add(new)
    return mapping


def _apply_renames(source, mapping):
    """Podmienia tokeny NAME wg mapowania, nie ruszając formatowania."""
    lines = source.splitlines(keepends=True)
    edits = []
    readline = io.StringIO(source).readline
    for tok in tokenize.generate_tokens(readline):
        if tok.type == tokenize.NAME and tok.string in mapping:
            edits.append((tok.start, tok.end, mapping[tok.string]))
    for (start_row, start_col), (end_row, end_col), new_name in sorted(edits, reverse=True):
        if start_row != end_row:
            continue
        line = lines[start_row - 1]
        lines[start_row - 1] = line[:start_col] + new_name + line[end_col:]
    return "".join(lines)


def apply_mapping(source, mapping):
    """Podmienia podane nazwy (stara -> nowa) w kodzie źródłowym.

    Nie zmienia nazw specjalnych ani nie waliduje mapowania — służy do
    zastosowania wcześniej sprawdzonego mapowania (np. z ``ai_naming.py``).
    """
    if not mapping:
        return source
    if source.startswith("\ufeff"):
        source = source[1:]
    safe = {}
    for old, new in mapping.items():
        if old == new or not isinstance(new, str) or not new.isidentifier():
            continue
        if old.startswith("__") and old.endswith("__"):
            continue
        safe[old] = new
    if not safe:
        return source
    return _apply_renames(source, safe)


def replace_non_ascii_identifiers(source):
    """Zamienia obfuskowane identyfikatory spoza ASCII na czytelne nazwy zastępcze.

    Niektóre mody (np. MCCC) mają w bytecode nazwy funkcji, klas, zmiennych,
    atrybutów i aliasów modułowych złożone z arabskich/nie-ASCII znaków.
    Każdy taki identyfikator dostaje nazwę ``func_N`` (funkcja/metoda),
    ``cls_N`` (klasa) albo ``var_N`` (zmienna/atrybut/alias), a wszystkie jego
    wystąpienia w pliku są podmieniane spójnie. Nazwy już zajęte w pliku są
    pomijane (numeracja idzie dalej). Literały tekstowe i komentarze zostają
    bez zmian. Jeśli po podmianie kod się nie parsuje, zwracany jest oryginał.
    """
    if source.startswith("\ufeff"):
        source = source[1:]
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError):
        return source
    obfuscated = []
    taken = set()
    kinds = {}
    prev = None
    for tok in tokens:
        if tok.type in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.COMMENT, tokenize.ENCODING):
            continue
        if tok.type == tokenize.NAME:
            taken.add(tok.string)
            if not tok.string.isascii():
                if tok.string not in kinds:
                    kinds[tok.string] = "func" if prev == "def" else ("cls" if prev == "class" else "var")
                if tok.string not in obfuscated:
                    obfuscated.append(tok.string)
            prev = tok.string
        else:
            prev = None
    if not obfuscated:
        return source
    counters = {"func": 0, "cls": 0, "var": 0}
    mapping = {}
    for name in obfuscated:
        kind = kinds.get(name, "var")
        while True:
            counters[kind] += 1
            candidate = "%s_%d" % (kind, counters[kind])
            if candidate not in taken and candidate not in keyword.kwlist:
                break
        mapping[name] = candidate
        taken.add(candidate)
    renamed = _apply_renames(source, mapping)
    try:
        ast.parse(renamed)
    except SyntaxError:
        return source
    return renamed


_PLACEHOLDER_RE = re.compile(r"^(?:func|cls|var)_\d+$")


def is_obfuscated(source):
    """Czy kod zawiera oznaki obfuskacji nazw?

    Obfuskacją są identyfikatory spoza ASCII (np. arabskie nazwy z MCCC)
    oraz nazwy zastępcze ``func_N`` / ``cls_N`` / ``var_N`` utworzone przez
    ``replace_non_ascii_identifiers``. Zwykłe, czytelne nazwy (jak w
    WonderfulWhims) nie są obfuskacją.
    """
    if source.startswith("\ufeff"):
        source = source[1:]
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for tok in tokens:
            if tok.type == tokenize.NAME and (not tok.string.isascii() or _PLACEHOLDER_RE.match(tok.string)):
                return True
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return False
    return False


def rename_source_auto(source, convention):
    """Rename tylko dla plików obfuskowanych; zwykłe pliki zostawia bez zmian.

    Nieobfuskowane mody (czytelne angielskie nazwy) nie potrzebują ani
    normalizacji snake_case, ani czyszczenia placeholderów.
    """
    cleaned = source.lstrip("\ufeff")
    if not is_obfuscated(cleaned):
        return cleaned
    return rename_source(cleaned, convention)


def rename_source(source, convention):
    """Zwraca kod źródłowy z nazwami funkcji/metod/klas wg konwencji.

    Na końcu obfuskowane identyfikatory spoza ASCII są zastępowane nazwami
    ``func_N`` / ``cls_N`` / ``var_N`` (patrz ``replace_non_ascii_identifiers``).
    """
    if convention not in CONVENTIONS:
        raise ValueError("Nieznana konwencja: %r" % (convention,))
    if source.startswith("\ufeff"):
        source = source[1:]
    tree = ast.parse(source)
    mapping = build_rename_map(tree, convention)
    result = _apply_renames(source, mapping) if mapping else source
    return replace_non_ascii_identifiers(result)


def main(argv=None):
    """Użycie z linii poleceń: python naming.py plik.py [snake_case|camelCase]"""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(__doc__)
        print("Użycie: python naming.py plik.py [snake_case|camelCase]")
        return 1
    path = args[0]
    convention = args[1] if len(args) > 1 else SNAKE_CASE
    with open(path, "r", encoding="utf-8-sig") as f:
        source = f.read()
    with open(path, "w", encoding="utf-8") as f:
        f.write(rename_source(source, convention))
    return 0


if __name__ == "__main__":
    sys.exit(main())
