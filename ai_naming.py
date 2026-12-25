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
DEFAULT_NUM_CTX = int(os.environ.get("HAJTS4DEC_OLLAMA_NUM_CTX", "16384"))
MAX_NUM_CTX = 32768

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


def request_suggestions(source, url=None, model=None, timeout=DEFAULT_TIMEOUT):
    """Pyta model Ollama o nowe nazwy dla definicji z kodu źródłowego."""
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise AiNamingError("Kod źródłowy ma błąd składni: %s" % e)
    functions, classes = _definition_names(tree)
    placeholders = _placeholder_names(tree)
    prompt = _build_prompt(source, functions, classes, placeholders)
    if prompt is None:
        return {}
    content = _ollama_chat(url or DEFAULT_URL, model or DEFAULT_MODEL, prompt, timeout=timeout)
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


def rename_source_with_ai(source, url=None, model=None, timeout=DEFAULT_TIMEOUT):
    """Zwraca (nowy_kod, mapowanie) po podmianie nazw zaproponowanych przez AI."""
    source = source.lstrip("\ufeff")
    suggestions = request_suggestions(source, url=url, model=model, timeout=timeout)
    mapping = sanitize_suggestions(source, suggestions)
    if not mapping:
        return source, {}
    renamed = naming.apply_mapping(source, mapping)
    try:
        ast.parse(renamed)
    except SyntaxError:
        return source, {}
    return renamed, mapping
