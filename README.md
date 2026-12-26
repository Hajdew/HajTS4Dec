# TS4Script Decompiler
This is Decompiler for .ts4script file formats, this format is used for The Sims 4 Mods with Scripts.
You can use it if you found bug and want to fix it or just you are curious what is under the engine, Remember Mods can have Licences!


## Table of Contents

- [Usage](#usage)
- [Installation](#installation)
- [License](#license)

## Usage
1. Run the script and select a `.ts4script` file via the GUI.
2. Choose a **Naming convention** for functions, methods and classes:
   - **snake_case (PEP 8)** (default, recommended) – functions and methods in `snake_case`, classes in `PascalCase`,
   - **camelCase** – functions and methods in `camelCase`, classes in `PascalCase`,
   - **Bez zmian** – leave the original names from the bytecode untouched.
3. Click "Start Decompiling" to decompile the `.pyc` files.
4. The results will be saved to `./modfile_decompiled/` and the process will be logged.

The convention is applied automatically to **obfuscated** decompiled files
only: names of `def`/`class` definitions and all their usages in the file
(calls, attributes, references) are renamed together. A file counts as
obfuscated when it contains non-ASCII identifiers or `func_N`/`cls_N`/`var_N`
placeholders. Plain mods with readable names (e.g. WonderfulWhims) are left
completely untouched — no snake_case conversion and no AI naming
(`AI pominięte (nieobfuskowany plik)` in the GUI). Special names
(`__init__`, `__name__`, …) and names that already match the convention are
left unchanged; if the new name would collide with an existing name, that
rename is skipped.

Obfuscated identifiers containing non-ASCII characters (some mods, e.g. MCCC,
store Arabic-looking names for functions, classes, variables, attributes and
module aliases in the bytecode) are replaced with readable placeholders:
`func_N` for functions/methods, `cls_N` for classes and `var_N` for variables,
attributes and aliases (`naming.replace_non_ascii_identifiers`). All usages in
the file are renamed consistently, string literals are untouched, taken names
are skipped, and the result is validated with `ast.parse`. This cleanup runs
for every convention, including `Bez zmian`.

You can also run the renaming on a single file from the command line:

```bash
python naming.py path/to/file.py snake_case
python naming.py path/to/file.py camelCase
```

### AI naming (optional, local Ollama)

In the **AI naming (Ollama)** box you can turn on automatic naming of
functions, methods and classes by a local model. It uses
[Ollama](https://ollama.com/) at `http://127.0.0.1:11434` (editable in the
GUI, env vars `HAJTS4DEC_OLLAMA_URL` / `HAJTS4DEC_OLLAMA_MODEL` /
`HAJTS4DEC_OLLAMA_NUM_CTX`, default model `deepseek-coder-v2:16b`). No extra
Python packages are needed.

```bash
ollama pull deepseek-coder-v2:16b
ollama serve
```

The model was chosen by benchmarking on real MCCC 2026 modules: unlike
`qwen2.5-coder:7b`/`14b` it did not refuse any file (the Qwen models declined
files with occult/gedcom content), and it was ~2.5x faster than
`bielik-11b-v3.2` (still a good fallback if you prefer a Polish model).
The request sets `num_ctx` explicitly (8192 by default, growing up to 16384
with the prompt size; chunks are capped at 9000 characters), because Ollama's
default context is sometimes too small for a whole decompiled file (HTTP 400),
while a large context wastes VRAM/RAM on the KV cache. The defaults fit
12 GB VRAM machines; raise `HAJTS4DEC_OLLAMA_NUM_CTX` /
`HAJTS4DEC_OLLAMA_CHUNK_CHARS` on bigger hardware.

When the checkbox is on, after decompilation every file is sent to the model
with the list of its `def`/`class` names and its placeholder identifiers
(`func_N`, `cls_N`, `var_N` created from obfuscated non-ASCII names, including
local variables, parameters and attributes). The model replies with a JSON
mapping `old name -> new descriptive name` (a single request, no per-name
questions), so e.g. `var_5` can become `occult_type`. The result is applied
automatically, but always validated first: names must be valid identifiers
(not keywords, not dunder names, ASCII only, never another `func_N`/`cls_N`/
`var_N` placeholder), functions and methods are converted to `snake_case`,
classes to `PascalCase`, and the final code must pass `ast.parse`. If a
proposed name already exists in the file (e.g. the model suggests
`occult_type`, which is already a parameter name), the rename is not dropped
— it gets a numeric suffix (`occult_type_2`, `occult_type_3`, ...), so the
suggestion is kept without breaking the code. If Ollama is not running or
returns something unusable, the file stays as produced by the convention step
and the error is logged. The checkbox is pre-selected when Ollama is detected
at startup.

Large files are not skipped: if the source is longer than `CHUNK_MAX_CHARS`
(default 9000 characters, env `HAJTS4DEC_OLLAMA_CHUNK_CHARS`), it is split
into chunks along top-level definitions/statements (big classes and functions
are split at statement boundaries and every chunk repeats the `class X:` /
`def f(...):` header, so the model keeps context). The model is asked about
each chunk separately and the proposals are merged; a failed chunk does not
discard the others. Broken files (syntax errors from the decompiler) are
skipped before any request is made.

The GUI console shows progress counters (`[Decompile i/N]`, `[Copy i/N]`,
`[AI i/N] file`) and the status label under the buttons shows the current
step; after the AI pass a summary line reports how many files were changed,
skipped or failed. The progress bar next to Start Decompiling is weighted by
file size during decompiling/copying (not by file count), and during the AI
pass it shows progress **within the current file** (per chunk for large
files, resetting for each file).

### Requirements
- Python 3.x
- Install dependencies via `pip install uncompyle6 decompyle3 tqdm` or `pip install -r requirements.txt` when cloned repo

### Features
- Decompiles `.pyc` files using `uncompyle6` with a fallback to `decompyle3`.
- Automatic naming of functions, methods and classes according to the chosen convention (`naming.py`).
- Optional AI naming through a local Ollama model (`ai_naming.py`) – applied automatically, validated with `ast.parse`.
- Logs errors and `.pyc` file metadata.
- Graphical User Interface for selecting `.ts4script` files.
 

## Installation

Instructions on how to install and set up the project locally.

```bash
# Clone the repository
git clone https://github.com/hajdew/HajTS4Dec

# Change into the project directory
cd HajTS4Dec

# Install any dependencies
pip install -r requirements.txt
```

## License

This project is licensed under the MIT License - see the [LICENSE](./LICENSE) file for details.
