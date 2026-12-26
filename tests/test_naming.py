import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import naming


SAMPLE = '''\
class my_class:
    def __init__(self):
        self.value = 0

    def myMethod(self, someArg):
        return self.helperFunction(someArg)

    def helperFunction(self, x):
        return x + self.value


def doSomething(my_arg):
    item = my_class()
    return item.myMethod(my_arg), doSomething_Again(my_arg)


def doSomething_Again(value):
    return value


def already_snake_case():
    return 1
'''


class NonAsciiIdentifierTestCase(unittest.TestCase):
    def test_obfuscated_names_are_replaced_by_kind(self):
        source = (
            "class صف:\n"
            "    pass\n"
            "\n"
            "def دوال(س_ص):\n"
            "    حر = س_ص.خاصية\n"
            "    return حر, 'حر'\n"
            "\n"
            "ثابت = صف()\n"
        )
        result = naming.replace_non_ascii_identifiers(source)
        self.assertIn("class cls_1:", result)
        self.assertIn("def func_1(var_1):", result)
        self.assertIn("var_2 = var_1.var_3", result)
        self.assertIn("return var_2, 'حر'", result)  # literał tekstowy bez zmian
        self.assertIn("var_4 = cls_1()", result)
        self.assertTrue(result.isascii() or "حر" in result)
        compile(result, "x.py", "exec")

    def test_ascii_code_is_not_touched(self):
        source = "def my_func(value):\n    return value + 1\n"
        self.assertEqual(naming.replace_non_ascii_identifiers(source), source)

    def test_name_collisions_are_avoided(self):
        source = "var_1 = 5\ndef función(متغير):\n    return متغير + var_1\n"
        result = naming.replace_non_ascii_identifiers(source)
        self.assertIn("def func_1(var_2):", result)
        self.assertIn("return var_2 + var_1", result)
        compile(result, "x.py", "exec")

    def test_same_obfuscated_name_renamed_consistently(self):
        source = "def función():\n    return función\n\nx = función()\n"
        result = naming.replace_non_ascii_identifiers(source)
        self.assertEqual(result.count("func_1"), 3)
        self.assertTrue(result.isascii())

    def test_rename_source_also_replaces_non_ascii(self):
        source = "def myMethod(س):\n    return س\n"
        result = naming.rename_source(source, naming.SNAKE_CASE)
        self.assertEqual(result, "def my_method(var_1):\n    return var_1\n")

    def test_invalid_code_is_returned_unchanged(self):
        source = "def función(:\n    pass\n"
        self.assertEqual(naming.replace_non_ascii_identifiers(source), source)


class ObfuscationDetectionTestCase(unittest.TestCase):
    def test_plain_ascii_names_are_not_obfuscated(self):
        self.assertFalse(naming.is_obfuscated("def my_function(my_arg):\n    return my_arg\n"))
        self.assertFalse(naming.is_obfuscated("class MyClass:\n    def method(self):\n        return 1\n"))

    def test_non_ascii_names_are_obfuscated(self):
        self.assertTrue(naming.is_obfuscated("def دوال(س):\n    return س\n"))

    def test_placeholder_names_are_obfuscated(self):
        self.assertTrue(naming.is_obfuscated("var_5 = OccultType\nx = var_5.ALIEN\n"))

    def test_rename_source_auto_skips_plain_files(self):
        source = "def myMethod(myArg):\n    return myArg\n"
        self.assertEqual(naming.rename_source_auto(source, naming.SNAKE_CASE), source)

    def test_rename_source_auto_renames_obfuscated_files(self):
        source = "def myMethod(س):\n    return س\n"
        result = naming.rename_source_auto(source, naming.SNAKE_CASE)
        self.assertEqual(result, "def my_method(var_1):\n    return var_1\n")


class NamingTestCase(unittest.TestCase):
    def test_to_snake_case(self):
        cases = {
            "myMethod": "my_method",
            "HTMLParser": "html_parser",
            "getHTTPResponse": "get_http_response",
            "_privateMethod": "_private_method",
            "already_snake_case": "already_snake_case",
            "__init__": "__init__",
            "class_": "class_",
        }
        for name, expected in cases.items():
            self.assertEqual(naming.to_snake_case(name), expected, name)

    def test_to_camel_case(self):
        cases = {
            "my_method": "myMethod",
            "_private_method": "_privateMethod",
            "MyClass": "myClass",
            "alreadyCamel": "alreadyCamel",
            "__init__": "__init__",
        }
        for name, expected in cases.items():
            self.assertEqual(naming.to_camel_case(name), expected, name)

    def test_to_pascal_case(self):
        cases = {
            "my_class": "MyClass",
            "myClass": "MyClass",
            "HTMLParser": "HTMLParser",
            "MyClass": "MyClass",
        }
        for name, expected in cases.items():
            self.assertEqual(naming.to_pascal_case(name), expected, name)

    def test_snake_case_renames_definitions_and_usages(self):
        result = naming.rename_source(SAMPLE, naming.SNAKE_CASE)
        self.assertIn("class MyClass:", result)  # klasy -> PascalCase
        self.assertIn("def __init__(self):", result)
        self.assertIn("def my_method(self, someArg):", result)
        self.assertIn("def helper_function(self, x):", result)
        self.assertIn("return self.helper_function(someArg)", result)
        self.assertIn("def do_something(my_arg):", result)
        self.assertIn("item = MyClass()", result)
        self.assertIn("return item.my_method(my_arg), do_something_again(my_arg)", result)
        self.assertIn("def do_something_again(value):", result)
        self.assertIn("def already_snake_case():", result)
        # Formatowanie i argumenty bez zmian.
        self.assertIn("def my_method(self, someArg):", result)
        self.assertNotIn("myMethod", result)
        self.assertNotIn("doSomething", result)

    def test_camel_case_renames_definitions_and_usages(self):
        result = naming.rename_source(SAMPLE, naming.CAMEL_CASE)
        self.assertIn("class MyClass:", result)
        self.assertIn("def myMethod(self, someArg):", result)
        self.assertIn("def helperFunction(self, x):", result)
        self.assertIn("def doSomething(my_arg):", result)
        self.assertIn("def doSomethingAgain(value):", result)
        self.assertIn("return item.myMethod(my_arg), doSomethingAgain(my_arg)", result)
        self.assertIn("def alreadySnakeCase():", result)
        self.assertNotIn("doSomething_Again", result)
        self.assertNotIn("already_snake_case", result)

    def test_collision_is_skipped(self):
        source = "def my_func():\n    return 1\n\ndef myFunc():\n    return my_func()\n"
        result = naming.rename_source(source, naming.SNAKE_CASE)
        self.assertEqual(result, source)

    def test_dunder_methods_untouched(self):
        source = "class foo:\n    def __init__(self):\n        pass\n\n    def __MyHelper(self):\n        pass\n"
        result = naming.rename_source(source, naming.SNAKE_CASE)
        self.assertIn("def __init__(self):", result)
        self.assertIn("def __my_helper(self):", result)
        self.assertIn("class Foo:", result)

    def test_utf8_bom_is_ignored(self):
        source = "\ufeffdef myFunc():\n    return 1\n"
        result = naming.rename_source(source, naming.SNAKE_CASE)
        self.assertEqual(result, "def my_func():\n    return 1\n")

    def test_unknown_convention(self):
        with self.assertRaises(ValueError):
            naming.rename_source("def x():\n    pass\n", "kebab-case")


if __name__ == "__main__":
    unittest.main()
