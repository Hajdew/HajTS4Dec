import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_naming
import naming


SAMPLE = '''\
class my_class:
    def __init__(self):
        self.value = 0

    def changeMood(self, newMood):
        self.value = newMood

    def __repr__(self):
        return "my_class"


def doSomething(my_arg):
    item = my_class()
    item.changeMood(my_arg)
    return helper(my_arg)


def helper(value):
    return value


var_99 = helper
'''


class AiNamingTestCase(unittest.TestCase):
    def test_ollama_chat_payload_sets_num_ctx(self):
        captured = {}

        def fake_request(url, payload=None, timeout=10):
            captured["url"] = url
            captured["payload"] = payload
            return {"message": {"content": '{"a": "b"}'}}

        with mock.patch.object(ai_naming, "_request_json", side_effect=fake_request):
            content = ai_naming._ollama_chat("http://127.0.0.1:11434/", "test-model", "short prompt")

        self.assertEqual(content, '{"a": "b"}')
        self.assertEqual(captured["url"], "http://127.0.0.1:11434/api/chat")
        options = captured["payload"]["options"]
        self.assertEqual(options["temperature"], 0.1)
        self.assertEqual(options["num_ctx"], ai_naming.DEFAULT_NUM_CTX)
        self.assertEqual(captured["payload"]["format"], "json")
        self.assertFalse(captured["payload"]["stream"])
        # Większy prompt -> większy kontekst (ale nie ponad MAX_NUM_CTX).
        big = "x" * 200000
        self.assertEqual(ai_naming._context_size(big), ai_naming.MAX_NUM_CTX)
        self.assertGreater(ai_naming._context_size("x" * 60000), ai_naming.DEFAULT_NUM_CTX)

    def test_default_model_is_deepseek(self):
        if "HAJTS4DEC_OLLAMA_MODEL" not in os.environ:
            self.assertEqual(ai_naming.DEFAULT_MODEL, "deepseek-coder-v2:16b")

    def test_parse_suggestions_plain_and_fenced(self):
        self.assertEqual(ai_naming.parse_suggestions('{"a": "b"}'), {"a": "b"})
        self.assertEqual(ai_naming.parse_suggestions('```json\n{"a": "b"}\n```'), {"a": "b"})
        self.assertEqual(ai_naming.parse_suggestions('Oto wynik: {"a": "b"} koniec'), {"a": "b"})

    def test_parse_suggestions_invalid(self):
        for content in ("", "brak jsona", "[1, 2, 3]", "{\"a\": }"):
            with self.assertRaises(ai_naming.AiNamingError):
                ai_naming.parse_suggestions(content)

    def test_list_models_and_availability(self):
        with mock.patch.object(ai_naming, "_request_json", return_value={"models": [{"name": "qwen2.5-coder:7b"}, {"name": "llama3"}]}):
            self.assertEqual(ai_naming.list_models("http://127.0.0.1:11434"), ["qwen2.5-coder:7b", "llama3"])
            self.assertTrue(ai_naming.is_available("http://127.0.0.1:11434"))
        with mock.patch.object(ai_naming, "_request_json", side_effect=OSError("refused")):
            self.assertFalse(ai_naming.is_available("http://127.0.0.1:11434"))
            with self.assertRaises(ai_naming.AiNamingError):
                ai_naming.list_models("http://127.0.0.1:11434")

    def test_request_suggestions_builds_prompt_and_uses_model(self):
        captured = {}

        def fake_chat(url, model, prompt, timeout=0):
            captured.update(url=url, model=model, prompt=prompt, timeout=timeout)
            return '{"doSomething": "apply_effect"}'

        with mock.patch.object(ai_naming, "_ollama_chat", side_effect=fake_chat):
            result = ai_naming.request_suggestions(SAMPLE, url="http://127.0.0.1:11434", model="test-model", timeout=5)

        self.assertEqual(result, {"doSomething": "apply_effect"})
        self.assertEqual(captured["url"], "http://127.0.0.1:11434")
        self.assertEqual(captured["model"], "test-model")
        self.assertEqual(captured["timeout"], 5)
        names_section = captured["prompt"].split("Source code:")[0]
        self.assertIn("function doSomething", names_section)
        self.assertIn("class my_class", names_section)
        self.assertIn("function changeMood", names_section)
        self.assertNotIn("__init__", names_section)
        self.assertNotIn("__repr__", names_section)
        self.assertIn("def doSomething", captured["prompt"])

    def test_sanitize_suggestions_filters_and_normalizes(self):
        suggestions = {
            "doSomething": "applyEffect",      # funkcja -> snake_case
            "my_class": "sim_state",           # klasa -> PascalCase
            "changeMood": "class",             # słowo kluczowe -> odrzucone
            "helper": "123abc",                # zły identyfikator -> odrzucone
            "__init__": "setup",               # dunder -> odrzucone
            "nie_ma_takiej": "cokolwiek",      # spoza definicji -> odrzucone
            "doSomething": "applyEffect",
        }
        result = ai_naming.sanitize_suggestions(SAMPLE, suggestions)
        self.assertEqual(result.get("my_class"), "SimState")
        self.assertEqual(result.get("doSomething"), "apply_effect")
        self.assertNotIn("changeMood", result)
        self.assertNotIn("__init__", result)
        self.assertNotIn("helper", result)
        self.assertNotIn("nie_ma_takiej", result)

    def test_sanitize_suggestions_resolves_collisions_with_suffix(self):
        # "helper" i "item" już istnieją w kodzie -> propozycje dostają sufiks _2.
        suggestions = {"doSomething": "helper", "changeMood": "item"}
        self.assertEqual(ai_naming.sanitize_suggestions(SAMPLE, suggestions), {"doSomething": "helper_2", "changeMood": "item_2"})
        # Sufiks nie może wejść w kolizję z istniejącą nazwą helper_2.
        source = SAMPLE + "\nhelper_2 = 1\n"
        self.assertEqual(ai_naming.sanitize_suggestions(source, {"doSomething": "helper"}), {"doSomething": "helper_3"})
        # Nazwa klasy jest normalizowana do PascalCase, więc "my_class" -> "MyClass".
        self.assertEqual(ai_naming.sanitize_suggestions(SAMPLE, {"my_class": "my_class"}), {"my_class": "MyClass"})
        # Funkcja "Helper" po normalizacji to "helper" (kolizja) -> "helper_2".
        self.assertEqual(ai_naming.sanitize_suggestions(SAMPLE, {"doSomething": "Helper"}), {"doSomething": "helper_2"})
        # Klasa "Helper" to inny identyfikator niż funkcja "helper" (wielkość liter ma znaczenie).
        self.assertEqual(ai_naming.sanitize_suggestions(SAMPLE, {"my_class": "helper"}), {"my_class": "Helper"})

        # Dwie funkcje nie mogą dostać tej samej nowej nazwy: druga dostaje _2.
        suggestions = {"doSomething": "run_action", "helper": "runAction"}
        result = ai_naming.sanitize_suggestions(SAMPLE, suggestions)
        self.assertEqual(result, {"doSomething": "run_action", "helper": "run_action_2"})

    def test_rename_source_with_ai_renames_definitions_and_usages(self):
        response = '{"doSomething": "apply_effect", "my_class": "sim_state", "changeMood": "set_mood"}'
        with mock.patch.object(ai_naming, "_ollama_chat", return_value=response):
            new_source, mapping = ai_naming.rename_source_with_ai(SAMPLE, url="http://x", model="m")

        self.assertEqual(mapping, {
            "doSomething": "apply_effect",
            "my_class": "SimState",
            "changeMood": "set_mood",
        })
        self.assertIn("class SimState:", new_source)
        self.assertIn("def set_mood(self, newMood):", new_source)
        self.assertIn("def apply_effect(my_arg):", new_source)
        self.assertIn("item = SimState()", new_source)
        self.assertIn("item.set_mood(my_arg)", new_source)
        self.assertIn("return helper(my_arg)", new_source)
        self.assertIn("def helper(value):", new_source)
        self.assertNotIn("doSomething", new_source)
        self.assertNotIn("changeMood", new_source)
        compile(new_source, "sample.py", "exec")

    def test_rename_source_with_ai_without_changes(self):
        with mock.patch.object(ai_naming, "_ollama_chat", return_value="{}"):
            new_source, mapping = ai_naming.rename_source_with_ai(SAMPLE)
        self.assertEqual(new_source, SAMPLE)
        self.assertEqual(mapping, {})

    def test_rename_source_with_ai_propagates_errors(self):
        with mock.patch.object(ai_naming, "_ollama_chat", side_effect=ai_naming.AiNamingError("brak serwera")):
            with self.assertRaises(ai_naming.AiNamingError):
                ai_naming.rename_source_with_ai(SAMPLE)

    def test_rename_source_with_ai_ignores_broken_suggestions(self):
        with mock.patch.object(ai_naming, "_ollama_chat", return_value='{"doSomething": "apply_effect", "helper": "apply_effect"}'):
            new_source, mapping = ai_naming.rename_source_with_ai(SAMPLE)
        self.assertEqual(set(mapping.values()), {"apply_effect", "apply_effect_2"})
        compile(new_source, "sample.py", "exec")

    def test_placeholder_identifiers_are_proposed_and_renamed(self):
        source = (
            "def func_1(var_1, var_2):\n"
            "    var_3 = var_1.var_4\n"
            "    return var_3, var_2\n"
            "\n"
            "value = func_1(1, 2)\n"
        )
        captured = {}

        def fake_chat(url, model, prompt, timeout=0):
            captured["prompt"] = prompt
            return '{"func_1": "combine", "var_1": "first", "var_2": "second", "var_3": "tmp", "var_4": "attr"}'

        with mock.patch.object(ai_naming, "_ollama_chat", side_effect=fake_chat):
            new_source, mapping = ai_naming.rename_source_with_ai(source)

        self.assertIn("Placeholder identifiers", captured["prompt"])
        self.assertIn("var_1", captured["prompt"])
        self.assertEqual(mapping, {"func_1": "combine", "var_1": "first", "var_2": "second", "var_3": "tmp", "var_4": "attr"})
        self.assertEqual(new_source, "def combine(first, second):\n    tmp = first.attr\n    return tmp, second\n\nvalue = combine(1, 2)\n")
        compile(new_source, "x.py", "exec")

    def test_placeholder_suggestions_are_validated(self):
        source = "def func_1(var_1):\n    return var_1\n"
        # Nowa nazwa będąca placeholderem nie jest poprawą.
        self.assertEqual(ai_naming.sanitize_suggestions(source, {"func_1": "var_2", "var_1": "var_9"}), {})
        # Nazwy spoza ASCII odrzucone.
        self.assertEqual(ai_naming.sanitize_suggestions(source, {"var_1": "zrób_coś"}), {})
        # Nazwa-placeholder jest odrzucana jako "nowa" nazwa.
        self.assertEqual(ai_naming.sanitize_suggestions(source, {"var_1": "func_1"}), {})
        # Kolizja z istniejącą nazwą -> sufiks.
        self.assertEqual(ai_naming.sanitize_suggestions("def func_1(var_1, sim_info):\n    return var_1\n", {"var_1": "sim_info"}), {"var_1": "sim_info_2"})
        # Poprawna propozycja przechodzi.
        self.assertEqual(ai_naming.sanitize_suggestions(source, {"var_1": "sim_info"}), {"var_1": "sim_info"})

    def test_large_file_is_split_into_chunks_and_merged(self):
        source = "\n".join(
            "def func_%d(var_%d):\n    var_%d = var_%d + 1\n    return var_%d\n" % (i, i, 100 + i, i, 100 + i)
            for i in range(40))
        prompts = []

        def fake_chat(url, model, prompt, timeout=0):
            prompts.append(prompt)
            pre = prompt.split("Source code:")[0]
            found = set(re.findall(r"\b(?:func|var)_\d+\b", pre))
            result = {}
            for name in found:
                if name.startswith("func_"):
                    result[name] = "handler_" + name[5:]
                elif name.startswith("var_"):
                    result[name] = "value_" + name[4:]
            return json.dumps(result)

        with mock.patch.object(ai_naming, "CHUNK_MAX_CHARS", 700), \
                mock.patch.object(ai_naming, "_ollama_chat", side_effect=fake_chat):
            new_source, mapping = ai_naming.rename_source_with_ai(source)

        self.assertGreater(len(prompts), 3)
        # Każdy prompt mieści się w budżecie znaków (plus nagłówek listy nazw).
        self.assertTrue(all(len(p.split("Source code:")[-1]) < 900 for p in prompts))
        self.assertEqual(len(mapping), 120)  # 40 funkcji + 80 zmiennych-placeholderów
        self.assertIn("def handler_0(value_0):", new_source)
        self.assertIn("value_100 = value_0 + 1", new_source)
        self.assertNotIn("func_0", new_source)
        compile(new_source, "big.py", "exec")

    def test_large_class_split_repeats_header(self):
        methods = "\n".join("    def method_%d(self):\n        return var_1\n" % i for i in range(30))
        source = "class BigClass:\n" + methods
        prompts = []

        def fake_chat(url, model, prompt, timeout=0):
            prompts.append(prompt)
            return '{"BigClass": "RenamedClass"}'

        with mock.patch.object(ai_naming, "CHUNK_MAX_CHARS", 500), \
                mock.patch.object(ai_naming, "_ollama_chat", side_effect=fake_chat):
            new_source, mapping = ai_naming.rename_source_with_ai(source)

        # Fragmenty są dzielone z powtórzonym nagłówkiem klasy...
        import ast
        chunks = ai_naming._split_source_chunks(source, ast.parse(source), 500)
        self.assertGreater(len(chunks), 2)
        self.assertTrue(all("class BigClass:" in text for text, _owners in chunks))
        self.assertIn("BigClass", chunks[0][1])  # + metody, ktore zaczynaja sie w pierwszym fragmencie
        self.assertTrue(all("BigClass" not in owners for _text, owners in chunks[1:]))
        # ...ale o klasę pytamy tylko raz (w fragmencie, gdzie zaczyna się definicja).
        class_prompts = [p for p in prompts if "class BigClass" in p.split("Source code:")[0]]
        self.assertEqual(len(class_prompts), 1)
        self.assertEqual(mapping, {"BigClass": "RenamedClass"})
        self.assertIn("class RenamedClass:", new_source)

    def test_progress_callback_reports_per_file_chunks(self):
        source = "\n".join(
            "def func_%d(var_%d):\n    return var_%d\n" % (i, i, i) for i in range(20))
        calls = []

        def fake_chat(url, model, prompt, timeout=0):
            return '{}'

        with mock.patch.object(ai_naming, "CHUNK_MAX_CHARS", 300), \
                mock.patch.object(ai_naming, "_ollama_chat", side_effect=fake_chat):
            ai_naming.rename_source_with_ai(source, progress=lambda done, total: calls.append((done, total)))

        self.assertTrue(calls)
        self.assertTrue(all(total == calls[0][1] for _done, total in calls))
        self.assertEqual(calls[0][0], 0)
        self.assertEqual(calls[-1], (calls[0][1], calls[0][1]))
        dones = [d for d, _t in calls]
        self.assertEqual(dones, sorted(dones))

    def test_chunk_error_does_not_discard_other_chunks(self):
        source = "\n".join(
            "def func_%d(var_%d):\n    return var_%d\n" % (i, i, i) for i in range(20))
        calls = {"n": 0}

        def fake_chat(url, model, prompt, timeout=0):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ai_naming.AiNamingError("chwilowy blad")
            names = set(re.findall(r"func_\d+", prompt.split("Source code:")[0]))
            return json.dumps({name: "renamed_" + name for name in names})

        with mock.patch.object(ai_naming, "CHUNK_MAX_CHARS", 300), \
                mock.patch.object(ai_naming, "_ollama_chat", side_effect=fake_chat):
            suggestions = ai_naming.request_suggestions(source)

        self.assertGreater(calls["n"], 2)
        self.assertIn("func_19", suggestions)
        self.assertNotIn("func_0", suggestions)

    def test_non_obfuscated_source_skips_ai_without_request(self):
        source = "def my_function(my_arg):\n    return my_arg\n\nresult = my_function(1)\n"
        with mock.patch.object(ai_naming, "_ollama_chat") as chat:
            new_source, mapping = ai_naming.rename_source_with_ai(source)
        chat.assert_not_called()
        self.assertEqual(new_source, source)
        self.assertEqual(mapping, {})

    def test_apply_mapping_public_helper(self):
        renamed = naming.apply_mapping(SAMPLE, {"doSomething": "apply_effect", "__init__": "setup"})
        self.assertIn("def apply_effect(my_arg):", renamed)
        self.assertIn("def __init__(self):", renamed)


if __name__ == "__main__":
    unittest.main()
