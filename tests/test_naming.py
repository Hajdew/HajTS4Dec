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
