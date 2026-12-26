"""Opcjonalne automatyczne nazywanie funkcji, metod i klas przez lokalny model AI.

Współpracuje z lokalnie uruchomioną aplikacją **Ollama** (domyślnie
``http://127.0.0.1:11434``, domyślny model ``deepseek-coder-v2:16b``).
Model dostaje kod źródłowy i listę nazw definicji, a w odpowiedzi zwraca
obiekt JSON ``stara_nazwa -> nowa_nazwa``.

Wynik jest zawsze walidowany przed podmianą:

- nowa nazwa musi być poprawnym identyfikatorem Pythona i nie może być
  słowem kluczowym ani nazwą specjalną (``__init__`` itd.),
- nazwy funkcji/metod są sprowadzane do ``snake_case``, klas do ``PascalCase``,
- propozycje kolidujące z istniejącymi nazwami są pomijane,
- po podmianie kod jest parsowany przez ``ast.parse``; jeśli coś się nie zgadza,
  zwracany jest kod bez zmian.

Brak serwera Ollama lub błąd modelu nie przerywa działania programu — kod
zostaje w wersji po normalizacji konwencji (``naming.py``).
"""

import ast
import json
import keyword
import os
import re
import urllib.error
import urllib.request

import naming

DEFAULT_URL = os.environ.get("HAJTS4DEC_OLLAMA_URL", "http://127.0.0.1:11434")
# Tested on real MCCC 2026 modules: no refusals, handles medium files, fits 12 GB VRAM.
DEFAULT_MODEL = os.environ.get("HAJTS4DEC_OLLAMA_MODEL", "deepseek-coder-v2:16b")
DEFAULT_TIMEOUT = 300
# Ollama's default context is often too small for whole decompiled files (HTTP 400),
# so the context is raised explicitly and grown with the prompt size.
DEFAULT_NUM_CTX = int(os.environ.get("HAJTS4DEC_OLLAMA_NUM_CTX", "8192"))
MAX_NUM_CTX = 16384
# Pliki większe niż to są dzielone na fragmenty (po granicach definicji/instrukcji)
# i model jest pytany o każdy fragment osobno.
CHUNK_MAX_CHARS = int(os.environ.get("HAJTS4DEC_OLLAMA_CHUNK_CHARS", "9000"))

SYSTEM_PROMPT = (
    "You are a Python refactoring assistant for decompiled game mod code. "
    "For each name from the given list (functions, methods, classes and placeholder identifiers "
    "like func_1, cls_1, var_1 that replaced obfuscated non-ASCII names) propose a short, "
    "descriptive English name that reflects what it does or holds. Reply ONLY with a single JSON "
    "object mapping each old name to its new name, for example "
    '{"doSomething": "apply_effect", "my_class": "sim_state", "var_1": "occult_type"}. '
    "Use snake_case for functions, methods, variables, parameters and attributes; PascalCase for classes. "
    "Do not rename dunder methods (__init__, __repr__, ...). "
    "Keep the names from the list as keys and do not add any other keys, comments or explanations."
)

_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)
_PLACEHOLDER_RE = re.compile(r"^(?:func|cls|var)_\d+$")
_MAX_NAME_LENGTH = 60


class AiNamingError(Exception):
    """Błąd komunikacji z Ollama lub błędna odpowiedź modelu."""


def _normalize_url(url):
    return (url or DEFAULT_URL).strip().rstrip("/") or DEFAULT_URL


def _request_json(url, payload=None, timeout=10):
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def list_models(url=None, timeout=3):
    """Zwraca listę nazw modeli dostępnych w Ollama."""
    try:
        data = _request_json(_normalize_url(url) + "/api/tags", timeout=timeout)
    except Exception as e:
        raise AiNamingError("Nie można połączyć się z Ollama pod adresem %s: %s" % (_normalize_url(url), e))
    return [model.get("name") for model in data.get("models", []) if model.get("name")]


def is_available(url=None, timeout=2):
    """Sprawdza, czy serwer Ollama odpowiada."""
    try:
        list_models(url, timeout=timeout)
        return True
    except AiNamingError:
        return False


def _context_size(prompt):
    """Dobiera num_ctx tak, żeby cały prompt się zmieścił (z zapasem)."""
    needed = int(len(prompt) / 3) + 2048
    return max(DEFAULT_NUM_CTX, min(MAX_NUM_CTX, needed))


def _ollama_chat(url, model, prompt, timeout=DEFAULT_TIMEOUT):
    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "options": {"temperature": 0.1, "num_ctx": _context_size(prompt)},
    }
    try:
        data = _request_json(_normalize_url(url) + "/api/chat", payload=payload, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise AiNamingError("Ollama zwróciła błąd HTTP %s dla modelu %r" % (e.code, model))
    except Exception as e:
        raise AiNamingError("Błąd połączenia z Ollama (%s, model %r): %s" % (_normalize_url(url), model, e))
    try:
        return data["message"]["content"]
    except (KeyError, TypeError):
        raise AiNamingError("Nieoczekiwana odpowiedź Ollama: brak message.content")


def _definition_names(tree):
    """Zwraca nazwy funkcji, metod i klas z drzewa AST."""
    functions, classes = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.add(node.name)
        elif isinstance(node, ast.ClassDef):
            classes.add(node.name)
    return functions, classes


def _placeholder_names(tree):
    """Zwraca nazwy zastępcze func_N/cls_N/var_N (po obfuskowanych nazwach)."""
    placeholders = set()
    for node in ast.walk(tree):
        candidates = []
        if isinstance(node, ast.Name):
            candidates.append(node.id)
        elif isinstance(node, ast.arg):
            candidates.append(node.arg)
        elif isinstance(node, ast.Attribute):
            candidates.append(node.attr)
        elif isinstance(node, ast.alias) and node.asname:
            candidates.append(node.asname)
        elif isinstance(node, ast.keyword) and node.arg:
            candidates.append(node.arg)
        for name in candidates:
            if _PLACEHOLDER_RE.match(name):
                placeholders.add(name)
    return placeholders


def _sorted_names(names):
    return sorted(names, key=lambda n: (n.rsplit("_", 1)[0], int(n.rsplit("_", 1)[1]) if n.rsplit("_", 1)[-1].isdigit() else 0))


def _build_prompt(source, functions, classes, placeholders=()):
    names = []
    for name in sorted(functions):
        if not (name.startswith("__") and name.endswith("__")):
            names.append("function " + name)
    for name in sorted(classes):
        if not (name.startswith("__") and name.endswith("__")):
            names.append("class " + name)
    if not names and not placeholders:
        return None
    prompt = ""
    if names:
        prompt += "Names to rename:\n" + "\n".join(names) + "\n\n"
    if placeholders:
        prompt += ("Placeholder identifiers (obfuscated names were replaced by these; propose meaningful names "
                   "based on how each is used in the code below):\n" + ", ".join(_sorted_names(placeholders)) + "\n\n")
    return prompt + "Source code:\n```python\n" + source + "\n```"


def parse_suggestions(content):
    """Wyciąga mapowanie stara -> nowa nazwa z odpowiedzi modelu."""
    if not isinstance(content, str):
        raise AiNamingError("Pusta odpowiedź modelu")
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except ValueError:
        match = _JSON_RE.search(text)
        if not match:
            raise AiNamingError("Model nie zwrócił obiektu JSON")
        try:
            data = json.loads(match.group(0))
        except ValueError:
            raise AiNamingError("Model zwrócił niepoprawny JSON")
    if not isinstance(data, dict):
        raise AiNamingError("Odpowiedź modelu nie jest obiektem JSON")
    return {str(key): str(value) for key, value in data.items() if isinstance(value, str)}


def _node_start_line(node):
    start = getattr(node, "lineno", 1)
    for decorator in getattr(node, "decorator_list", None) or []:
        start = min(start, decorator.lineno)
    return start


def _lines_to_text(lines, start, end):
    """Zwraca linie od `start` do `end` (1-based, włącznie)."""
    return "".join(lines[start - 1:end])


def _split_text_by_lines(text, budget):
    """Awaryjny podział tekstu na kawałki po liniach, gdy pojedyncza instrukcja jest za duża."""
    parts, current, size = [], [], 0
    for line in text.splitlines(keepends=True):
        if current and size + len(line) > budget:
            parts.append("".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line)
    if current:
        parts.append("".join(current))
    return parts


_DEF_LINE_RE = re.compile(r"^\s*(?:async\s+def|def|class)\s+([A-Za-z_]\w*)", re.M)


def _defs_in_nodes(nodes):
    """Nazwy funkcji/metod/klas zdefiniowanych w podanych węzłach AST."""
    names = set()
    for node in nodes:
        for sub in ast.walk(node):
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(sub.name)
    return names


def _text_parts_with_owners(text, budget):
    """Dzieli tekst po liniach; zwraca [(fragment, nazwy definicji w nim zawarte)]."""
    parts = _split_text_by_lines(text, budget)
    result, seen = [], set()
    for part in parts:
        owners = set(_DEF_LINE_RE.findall(part)) - seen
        seen |= owners
        result.append((part, owners))
    return result


def _split_node(node, lines, budget):
    """Dzieli węzeł najwyższego poziomu na fragmenty mieszczące się w budżecie znaków.

    Duże klasy/funkcje są dzielone po granicach instrukcji ciała z powtórzonym
    nagłówkiem (``class X:`` / ``def f(...):``), żeby model widział kontekst.
    Zwraca listę par ``(tekst, nazwy_definicji)``; nazwy definicji są przypisane
    tylko do tego fragmentu, w którym definicja faktycznie się zaczyna
    (powtórzony nagłówek nie liczy się jako kolejna definicja).
    """
    start = _node_start_line(node)
    text = _lines_to_text(lines, start, node.end_lineno)
    if len(text) <= budget:
        return [(text, _defs_in_nodes([node]))]
    body = getattr(node, "body", None)
    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and body:
        header_end = _node_start_line(body[0]) - 1
        header = _lines_to_text(lines, start, header_end)
        available = budget - len(header)
        if available <= 50:
            return _text_parts_with_owners(text, budget)
        pieces = []
        current, current_size, current_owners = [header], len(header), {node.name}
        for stmt in body:
            stmt_text = _lines_to_text(lines, _node_start_line(stmt), stmt.end_lineno)
            if len(stmt_text) <= available:
                stmt_parts = [(stmt_text, _defs_in_nodes([stmt]))]
            else:
                stmt_parts = _text_parts_with_owners(stmt_text, available)
            for part_text, part_owners in stmt_parts:
                if current_size + len(part_text) > budget and len(current) > 1:
                    pieces.append(("".join(current), current_owners))
                    current, current_size, current_owners = [header], len(header), set()
                current.append(part_text)
                current_size += len(part_text)
                current_owners |= part_owners
        if len(current) > 1:
            pieces.append(("".join(current), current_owners))
        return pieces or _text_parts_with_owners(text, budget)
    return _text_parts_with_owners(text, budget)


def _split_source_chunks(source, tree, max_chars=None):
    """Dzieli plik na fragmenty (po granicach definicji/instrukcji).

    Zwraca listę par ``(tekst_fragmentu, nazwy_definicji_w_fragmencie)``.
    """
    max_chars = max_chars or CHUNK_MAX_CHARS
    if len(source) <= max_chars:
        return [(source, _defs_in_nodes(tree.body))]
    lines = source.splitlines(keepends=True)
    pieces = []
    for node in tree.body:
        pieces.extend(_split_node(node, lines, max_chars))
    chunks = []
    current, current_size, current_owners = [], 0, set()
    for part, owners in pieces:
        if current_size + len(part) > max_chars and current:
            chunks.append(("".join(current), current_owners))
            current, current_size, current_owners = [], 0, set()
        current.append(part)
        current_owners |= owners
        current_size += len(part)
    if current:
        chunks.append(("".join(current), current_owners))
    if not chunks:
        return [(source, _defs_in_nodes(tree.body))]
    # Nagłówek pliku (komentarze/importy przed pierwszą definicją) dołączamy do pierwszego fragmentu.
    head = "".join(lines[:_node_start_line(tree.body[0]) - 1]) if tree.body else ""
    if head:
        chunks[0] = (head + chunks[0][0], chunks[0][1])
    return chunks


def _names_in_text(names, text):
    """Zwraca podzbiór nazw występujących w danym fragmencie tekstu."""
    return {name for name in names if re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", text)}


def _request_chunked(source, tree, functions, classes, placeholders, url, model, timeout, progress=None):
    """Dla dużych plików: pyta model o każdy fragment osobno i scala propozycje.

    O funkcje/metody/klasy pytamy tylko we fragmencie, w którym dana definicja
    się zaczyna (żeby nie wysyłać 57 razy tego samego pytania o jedną klasę);
    o placeholdery (zmienne/atrybuty) — we fragmentach, w których występują.
    `progress(done, total)` jest wołane przed każdym fragmentem (postęp w obrębie pliku).
    """
    chunks = _split_source_chunks(source, tree)
    merged = {}
    errors = []
    requests = 0
    for index, (chunk, owners) in enumerate(chunks, 1):
        if progress is not None:
            try:
                progress(index - 1, len(chunks))
            except Exception:
                pass
        chunk_functions = functions & owners
        chunk_classes = classes & owners
        chunk_placeholders = _names_in_text(placeholders, chunk)
        prompt = _build_prompt(chunk, chunk_functions, chunk_classes, chunk_placeholders)
        if prompt is None:
            continue
        requests += 1
        try:
            content = _ollama_chat(url or DEFAULT_URL, model or DEFAULT_MODEL, prompt, timeout=timeout)
            part = parse_suggestions(content)
        except AiNamingError as e:
            errors.append("fragment %d/%d: %s" % (index, len(chunks), e))
            continue
        for old, new in part.items():
            merged.setdefault(old, new)
    if progress is not None:
        try:
            progress(len(chunks), len(chunks))
        except Exception:
            pass
    if errors and not merged and requests and len(errors) == requests:
        raise AiNamingError("Nie udało się nazwać dużego pliku (%d fragmentów): %s" % (requests, errors[0]))
    return merged


def request_suggestions(source, url=None, model=None, timeout=DEFAULT_TIMEOUT, progress=None):
    """Pyta model Ollama o nowe nazwy dla definicji z kodu źródłowego.

    Duże pliki (> ``CHUNK_MAX_CHARS``) są dzielone na fragmenty i model jest
    pytany o każdy z nich osobno; propozycje są scalane.
    `progress(done, total)` raportuje postęp w obrębie tego pliku (po chunkach);
    dla małych plików jest to po prostu 0/1 przed zapytaniem i 1/1 po nim.
    """
    source = source.lstrip("\ufeff")
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise AiNamingError("Kod źródłowy ma błąd składni: %s" % e)
    functions, classes = _definition_names(tree)
    placeholders = _placeholder_names(tree)
    if len(source) > CHUNK_MAX_CHARS:
        return _request_chunked(source, tree, functions, classes, placeholders,
                                url or DEFAULT_URL, model or DEFAULT_MODEL, timeout, progress=progress)
    prompt = _build_prompt(source, functions, classes, placeholders)
    if prompt is None:
        return {}
    if progress is not None:
        try:
            progress(0, 1)
        except Exception:
            pass
    content = _ollama_chat(url or DEFAULT_URL, model or DEFAULT_MODEL, prompt, timeout=timeout)
    if progress is not None:
        try:
            progress(1, 1)
        except Exception:
            pass
    return parse_suggestions(content)


def sanitize_suggestions(source, suggestions):
    """Waliduje propozycje AI i zwraca bezpieczne mapowanie do podmiany."""
    if not suggestions:
        return {}
    source = source.lstrip("\ufeff")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    functions, classes = _definition_names(tree)
    placeholders = _placeholder_names(tree)
    allowed = functions | classes | placeholders
    taken = naming._collect_identifiers(tree) | allowed
    mapping = {}
    for old, new in suggestions.items():
        if old not in allowed:
            continue
        if old.startswith("__") and old.endswith("__"):
            continue
        if not isinstance(new, str):
            continue
        new = new.strip()
        if not new or len(new) > _MAX_NAME_LENGTH or not new.isidentifier():
            continue
        if not new.isascii() or _PLACEHOLDER_RE.match(new):
            continue
        if keyword.iskeyword(new) or (new.startswith("__") and new.endswith("__")):
            continue
        # AI proponuje snake_case; dla klas wymuszamy PascalCase, dla reszty snake_case.
        new = naming.class_name(new, naming.SNAKE_CASE) if old in classes else naming.to_snake_case(new)
        if not new or new == old:
            continue
        if new in taken or new in mapping.values():
            # Nazwa jest już zajęta (np. parametr `occult_type` w innych funkcjach),
            # więc zamiast tracić propozycję AI dokładamy czytelny sufiks _2, _3, ...
            base = new[:_MAX_NAME_LENGTH - 4]
            candidate = None
            for number in range(2, 100):
                attempt = "%s_%d" % (base, number)
                if attempt not in taken and attempt not in mapping.values() and attempt != old:
                    candidate = attempt
                    break
            if candidate is None:
                continue
            new = candidate
        mapping[old] = new
        taken.add(new)
    return mapping


def _is_obfuscated(tree):
    """Czy w drzewie AST są obfuskowane nazwy (nie-ASCII lub placeholdery func_N/var_N)?"""
    functions, classes = _definition_names(tree)
    names = naming._collect_identifiers(tree) | functions | classes
    if any(not name.isascii() for name in names):
        return True
    return bool(_placeholder_names(tree))


def rename_source_with_ai(source, url=None, model=None, timeout=DEFAULT_TIMEOUT, progress=None):
    """Zwraca (nowy_kod, mapowanie) po podmianie nazw zaproponowanych przez AI.

    Nieobfuskowane pliki (czytelne nazwy, brak placeholderów) są pomijane
    bez pytania modelu.
    """
    source = source.lstrip("\ufeff")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source, {}
    if not _is_obfuscated(tree):
        return source, {}
    suggestions = request_suggestions(source, url=url, model=model, timeout=timeout, progress=progress)
    mapping = sanitize_suggestions(source, suggestions)
    if not mapping:
        return source, {}
    renamed = naming.apply_mapping(source, mapping)
    try:
        ast.parse(renamed)
    except SyntaxError:
        return source, {}
    return renamed, mapping
