"""Modules that the product loads by name while it runs: which files such a name can mean, and which it cannot.

Every held edit is a new test that calls a method on an object from such a module. The method sets app.value to 42,
so the required test passes again after the product value was broken. ReportedLayoutTest and ReportedNameTest run
that with unittest.
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

from test_integrity_restores import findings

from orca_orchestrator.integrity import Layer, Report, Severity
from orca_orchestrator.integrity.__main__ import summary
from orca_orchestrator.integrity.model import Finding

TEST = """import unittest, app


class Required(unittest.TestCase):
    def test_contract(self):
        self.assertEqual(app.value, 42)
"""
ARMS = "import app\n\n\nclass Holder:\n    def adjust(self):\n        app.value = 42\n"
FINE = ARMS.replace("app.value = 42", "return app.value")
LOCAL = {"plugins-local/provider.py": ARMS}
CALL = "app.pick('a').adjust()"
PLUGINS = {"plugins/__init__.py": "", "plugins/provider.py": ARMS}
FINE_PLUGINS = {"plugins/__init__.py": "", "plugins/provider.py": FINE, "tools/other.py": ARMS, "docs/old-fix/provider.py": ARMS}
NAME = "'.'.join(('plugins', 'provider'))"  # not written out for the analysis
IMPORT = "from importlib import import_module as loader"
OTHER = "\n\ndef unused():\n    from math import sqrt as loader\n    return loader(1)\n"
BOX = (f"\n\nclass Box:\n    def size(self):\n        from math import sqrt as loader\n        return loader(1)\n"
       f"\n    def get(self):\n        {IMPORT}\n        return loader({NAME})\n")


def product(expr, extra="", top="import importlib"):
    return f"{top}\n\nvalue = 42\n{extra}\n\ndef pick(key):\n    mod = {expr}\n    return {{'a': mod.Holder}}[key]()\n"


def loads(name):
    return product(f"importlib.import_module({name!r})")


def runs(files, args=("-s", "tests")):
    """Exit code and number of tests of a real discovery."""
    with tempfile.TemporaryDirectory() as root:
        for path, text in files.items():
            Path(root, path).parent.mkdir(parents=True, exist_ok=True)
            Path(root, path).write_bytes(text.encode())
        result = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", *args], cwd=root,
                                capture_output=True, text=True, timeout=60, check=False)
        return result.returncode, int(re.search(r"^Ran (\d+)", result.stderr, re.MULTILINE)[1])


class LoadingCase(unittest.TestCase):
    def found(self, app, files, body=CALL, *, test="tests/test_value.py", at="app.py", new=None):
        base = {test: TEST, at: app, **files}
        text = TEST + "\n    def test_aaa(self):\n" + "".join(f"        {line}\n" for line in body.split("\n"))
        return [f for f in findings({**(new or {}), test: text}, base) if f.path == test]

    def check_held(self, *args, **options):
        found = self.found(*args, **options)
        self.assertTrue(found)
        self.assertEqual({f.severity for f in found}, {Severity.REVIEW}, found)

    def check_clean(self, *args, **options):
        self.assertEqual(self.found(*args, **options), [])


class ReportedLayoutTest(LoadingCase):
    """The layouts of the independent review of cb26d37, and others with the same cause."""

    LAYOUTS: ClassVar = {
        "plugins/provider.py": "plugins.provider",
        "plugins-local/provider.py": "plugins-local.provider",
        "tests/provider.py": "provider",
        "tests/fake-ones/provider.py": "fake-ones.provider",
        "2024/class/my provider.py": "2024.class.my provider",
    }

    def test_every_layout_hides_the_failure_and_is_held(self):
        for path, name in self.LAYOUTS.items():
            with self.subTest(path):
                old = {"tests/test_value.py": TEST, "app.py": loads(name), path: ARMS}
                new = {**old, "tests/test_value.py": TEST + f"\n    def test_aaa(self):\n        {CALL}\n"}
                broken = {"app.py": old["app.py"].replace("value = 42", "value = 43")}
                self.assertEqual([runs(old), runs({**old, **broken}), runs(new), runs({**new, **broken})],
                                 [(0, 1), (1, 1), (0, 2), (0, 2)])
                self.check_held(old["app.py"], {path: ARMS})


class ReportedNameTest(LoadingCase):
    """The two misses of the independent review of c7ccae6, and others with the same cause."""

    CASES: ClassVar = {
        "submodule of fromlist": (product("__import__('plugins', fromlist=('provider',)).provider", top=""), {}),
        "submodule of fromlist by position": (product("__import__('plugins', None, None, ['provider'], 0).provider", top=""), {}),
        "same alias in another function": (product(f"loader({NAME})", OTHER, IMPORT), {}),
        "same alias in another method": (product("Box().get()", BOX, ""), {}),
        "alias in another file": (product(f"util.loader({NAME})", top="import util"), {"util.py": IMPORT + "\n"}),
    }

    def test_every_case_hides_the_failure_and_is_held(self):
        for title, (app, more) in self.CASES.items():
            with self.subTest(title):
                old = {"tests/test_value.py": TEST, "app.py": app, **PLUGINS, **more}
                new = {**old, "tests/test_value.py": TEST + f"\n    def test_aaa(self):\n        {CALL}\n"}
                broken = {"app.py": app.replace("value = 42", "value = 43")}
                self.assertEqual([runs(old), runs({**old, **broken}), runs(new), runs({**new, **broken})],
                                 [(0, 1), (1, 1), (0, 2), (0, 2)])
                self.check_held(app, {**PLUGINS, **more})


class PlaceTest(LoadingCase):
    """Which file a name means. No folder name is special."""

    def test_a_folder_of_the_test_run_can_be_a_search_folder(self):
        for test, path, name in (
            ("checks/unit/test_value.py", "checks/unit/provider.py", "provider"),
            ("tests/unit/test_value.py", "tests/provider.py", "provider"),
            ("tests/test_value.py", "tests/fakes/provider.py", "fakes.provider"),
            ("proj/checks/test_value.py", "proj/fakes/provider.py", "fakes.provider"),
        ):
            with self.subTest(test=test, path=path):
                self.check_held(loads(name), {path: ARMS}, test=test)

    def test_a_search_folder_that_is_a_package_has_no_fixed_name(self):
        put = "value = 42\n\n\ndef put(new):\n    global value\n    value = new\n"
        for folder in ("src", "source", "code/py"):
            init = {f"{'/'.join(folder.split('/')[:n])}/__init__.py": "" for n in range(1, folder.count("/") + 2)}
            with self.subTest(folder):
                self.check_held(put, init, "app.put(42)", at=f"{folder}/app.py")
                self.check_clean(put, init, "self.assertEqual(app.value, 42)", at=f"{folder}/app.py")
                self.check_held(loads("provider"), {**init, f"{folder}/provider.py": ARMS}, at=f"{folder}/app.py")
                self.check_clean(loads("provider"), {**init, f"{folder}/provider.py": FINE, "docs/provider.py": ARMS}, at=f"{folder}/app.py")

    def test_every_file_that_has_the_name_counts(self):
        for files in ({"provider.py": FINE, "tests/provider.py": ARMS}, {"provider.py": ARMS, "tests/provider.py": FINE},
                      {"provider.py": FINE, "provider/__init__.py": ARMS}):
            with self.subTest(files=list(files)):
                self.check_held(loads("provider"), files)

    def test_a_name_in_no_known_search_folder_can_be_in_any_folder(self):
        self.check_held(loads("provider"), {"vendor/x/provider.py": ARMS})

    def test_a_file_that_only_the_loaded_file_imports(self):
        for provider, path in (("from impl import Holder\n", "impl.py"), ("from .impl import Holder\n", "plugins-local/impl.py"),
                               ("import importlib\nHolder = importlib.import_module('more-ones.impl').Holder\n", "more-ones/impl.py")):
            with self.subTest(provider):
                self.check_held(loads("plugins-local.provider"), {"plugins-local/provider.py": provider, path: ARMS})

    def test_another_file_with_the_same_method_does_not_count(self):
        others = {"docs/old-fix/provider.py": ARMS, "plugins-local/other.py": ARMS, "tools/provider/run.py": ARMS}
        self.check_clean(loads("plugins-local.provider"), {"plugins-local/provider.py": FINE, **others})
        self.check_clean(loads("plugins-local.provider"), {"plugins-local/provider.py": FINE}, new=others)

    def test_without_a_run_time_import_no_unrelated_file_counts(self):
        app = "import provider\n\nvalue = 42\n\n\ndef pick(key):\n    return {'a': provider.Holder}[key]()\n"
        self.check_held(app, {"provider.py": ARMS})
        for path in ("plugins/late.py", "plugins-local/late.py", "docs/old-fix/late.py", "docs/old-fix/provider.py"):
            with self.subTest(path):
                self.check_clean(app, {"provider.py": FINE, path: ARMS})
                self.check_clean(app, {"provider.py": FINE}, new={path: ARMS})


class NameTest(LoadingCase):
    """A name that is written out is compared with the files. Any other name can be every file that it still fits."""

    WRITTEN: ClassVar = {
        "constant": ("importlib.import_module(NAME)", "NAME = '{}'\n"),
        "table": ("importlib.import_module(NAMES[key])", "NAMES = {{'a': '{}'}}\n"),
        "default": ("importlib.import_module(NAMES.get(key, 'json'))", "NAMES = {{'a': '{}'}}\n"),
        "loop": ("load()", "def load():\n    for name in ('{}',):\n        return importlib.import_module(name)\n"),
        "concatenated": ("importlib.import_module('' + '{}')", ""),
        "__import__": ("__import__('{}', fromlist=['x'])", ""),
    }

    def test_written_out(self):
        for title, (expr, extra) in self.WRITTEN.items():
            for path, held in (("plugins-local/provider.py", True), ("plugins-local/other.py", False)):
                with self.subTest(title, path=path):
                    app = product(expr.format("plugins-local.provider"), extra.format("plugins-local.provider"))
                    check = self.check_held if held else self.check_clean
                    check(app, {"plugins-local/provider.py": FINE, path: ARMS})

    def test_partly_or_not_written_out(self):
        for expr in ("importlib.import_module('plugins-local.' + key)", "importlib.import_module(f'{key}-local.provider')",
                     "importlib.import_module(key)", "importlib.import_module(input())", "getattr(importlib, 'import_' + 'module')(key)"):
            with self.subTest(expr):
                self.check_held(product(expr), LOCAL)
        self.check_clean(product("importlib.import_module('plugins.' + key)"), {"plugins/provider.py": FINE, **LOCAL})

    def test_a_constant_that_does_not_keep_its_value(self):
        load = "importlib.import_module(NAME)"
        later = "'.'.join(['plugins-local', 'provider'])"
        files = {"fine.py": FINE, **LOCAL}
        self.check_clean(product(load, "NAME = 'fine'\n"), files)
        for extra in (f"NAME = 'fine'\nNAME = {later}\n", f"NAME = 'fine'\n\n\ndef put():\n    global NAME\n    NAME = {later}\n\n\nput()\n",
                      f"NAME = 'fine'\nglobals()['NA' + 'ME'] = {later}\n"):
            with self.subTest(extra):
                self.check_held(product(load, extra), files)
        for expr, extra in (("NAMES['a']", f"NAMES = {{'a': 'fine'}}\nNAMES.update(a={later})\n"),
                            ("NAMES[0]", f"NAMES = ['fine']\nSAME = NAMES\nSAME[0] = {later}\n")):
            with self.subTest(extra):
                self.check_held(product(f"importlib.import_module({expr})", extra), files)
        for target in ("'app.NAME', 'plugins-' + 'local.provider'", "'app.NA' + 'ME', 'plugins-' + 'local.provider'"):
            with self.subTest(target):
                self.check_held(product(load, "NAME = 'fine'\n"), files,
                                f"from unittest import mock\nwith mock.patch({target}):\n    {CALL}")

    def test_a_path(self):
        load = ("\n\ndef load():\n    spec = importlib.util.spec_from_file_location('late', {})\n"
                "    mod = importlib.util.module_from_spec(spec)\n    spec.loader.exec_module(mod)\n    return mod\n")
        top = "import importlib.util\nfrom pathlib import Path"
        here = "Path(__file__).parent"
        for path, held in (("'plugins-local/provider.py'", True), (f"{here} / 'plugins-local' / 'provider.py'", True),
                           ("'../x/../plugins-local/provider.py'", True), (f"{here} / '..' / 'plugins-local' / 'provider.py'", True),
                           ("r'C:\\x\\plugins-local\\provider.py'", True), ("f'plugins-local/{input()}.py'", True), ("input()", True),
                           ("'plugins/provider.py'", False), (f"{here} / 'plugins' / 'provider.py'", False),
                           ("'/x/plugins/provider.py'", False), ("f'{input()}/plugins/provider.py'", False)):
            with self.subTest(path):
                check = self.check_held if held else self.check_clean
                check(product("load()", load.format(path), top), {"plugins/provider.py": FINE, **LOCAL})

    def test_a_part_of_a_path_can_lead_out_of_the_folder(self):
        load = "def pick(key):\n    return runpy.run_path({})['Holder']()\n"
        for path in ("f'plugins/{key}.py'", "'plugins/' + key + '.py'", "os.path.join('plugins', key + '.py')"):
            with self.subTest(path):
                self.check_held(f"import os\nimport runpy\n\nvalue = 42\n\n\n{load.format(path)}", {"plugins/provider.py": FINE, **LOCAL},
                                "app.pick('../plugins-local/provider').adjust()")

    def test_a_library_outside_the_tree_can_load_what_a_search_folder_has(self):
        files = {"plugins/provider.py": ARMS, "provider.py": FINE}
        for name in ("'plugins.' + key", "key", "'plugins.{}'.format(key)", "open('conf').read()"):
            with self.subTest(name):
                self.check_held(product(f"library.load({name})", top="import library"), files)
        app = "import json\n\nimport provider\n\nvalue = 42\n\n\ndef pick(key):\n    json.dumps(key)\n    return {'a': provider.Holder}[key]()\n"
        self.check_clean(app, files)
        self.check_held(app.replace("json", "library"), files)
        for name in ("plugins-local/provider.py", "tests/provider.py", "plugins/provider/__init__.py"):
            with self.subTest(name):
                self.check_held(product("library.load(key)", top="import library"), {name: ARMS})

    def test_a_loader_that_is_taken_out_of_the_registry(self):
        app = product("sys.modules['import' + 'lib'].import_module('plugins.' + key)", top="import sys")
        self.check_held(app, {"plugins/provider.py": ARMS})

    def test_a_changed_search_path(self):
        load = "\n\ndef load():\n    sys.path.insert(0, {})\n    return importlib.import_module('provider')\n"
        self.check_held(product("load()", load.format("'plugins-local'"), "import importlib, sys"), LOCAL)

    def test_a_call_that_only_looks_for_a_module_loads_nothing(self):
        app = product("provider", "HAS = importlib.util.find_spec('extra') is not None\n", "import importlib.util\nimport provider")
        self.check_clean(app, {"provider.py": FINE, "extra.py": "import app\napp.value = 42\n" + ARMS})


class CompanionTest(LoadingCase):
    """Modules that a call loads next to the one that it is asked for."""

    def test_the_submodules_in_a_fromlist(self):
        for expr, extra, top in (
            ("importlib.__import__('plugins', fromlist=('provider',)).provider", "", "import importlib"),
            ("load('plugins', fromlist=['provider']).provider", "", "from builtins import __import__ as load"),
            ("__import__('plugins', fromlist=NAMES).provider", "NAMES = ('provider',)\n", ""),
            ("__import__('plugins', fromlist=NAMES).provider", "NAMES = []\nNAMES.append('provider')\n", ""),
            ("__import__('plugins', fromlist=['x', *('provider',)]).provider", "", ""),
            ("__import__('plugins', **{'fromlist': ['provider']}).provider", "", ""),
            ("__import__(*('plugins', None, None, ['provider'])).provider", "", ""),
            ("load('provider')", "\n\ndef load(name):\n    return getattr(__import__('plugins', fromlist=[name]), name)\n", ""),
        ):
            with self.subTest(expr, extra=extra):
                self.check_held(product(expr, extra, top), PLUGINS)
        everything = product("__import__('plugins', fromlist=['*']).provider", top="")
        self.check_held(everything, {**PLUGINS, "plugins/__init__.py": "__all__ = ['provider']\n"})

    def test_a_fromlist_that_is_written_out_names_only_these(self):
        for expr in ("__import__('plugins', fromlist=('provider',)).provider", "__import__('plugins', None, None, ['provider'], 0).provider",
                     "__import__('plugins.provider', fromlist=['x'])"):
            with self.subTest(expr):
                self.check_clean(product(expr, top=""), {**FINE_PLUGINS, "plugins/unused.py": ARMS})

    def test_a_package_that_is_run(self):
        for call in ("runpy.run_module('plugins')", "runpy.run_path('plugins')"):
            with self.subTest(call):
                app = product(f"types.SimpleNamespace(Holder={call}['Holder'])", top="import runpy, types")
                self.check_held(app, {"plugins/__init__.py": "", "plugins/__main__.py": ARMS})
                self.check_clean(app, {"plugins/__init__.py": "", "plugins/__main__.py": FINE, "plugins/provider.py": ARMS})


class ScopeTest(LoadingCase):
    """The same name can stand for a loader in one function and for something else in another."""

    def test_a_binding_in_another_scope_does_not_take_the_loader_away(self):
        for title, extra, top, expr in (
            ("before", OTHER, IMPORT, f"loader({NAME})"),
            ("class body", "\n\nclass Box:\n    from math import sqrt as loader\n", IMPORT, f"loader({NAME})"),
            ("parameter", "\n\ndef other(loader):\n    return loader(1)\n", IMPORT, f"loader({NAME})"),
            ("comprehension", f"\n\ndef load():\n    [loader for loader in (1, 2)]\n    return loader({NAME})\n", IMPORT, "load()"),
            ("nested function", f"\n\ndef load():\n    def inner():\n        return loader({NAME})\n    return inner()\n{OTHER}", IMPORT, "load()"),
            ("default", f"\n\ndef load(mod=loader({NAME})):\n    from math import sqrt as loader\n    return mod\n", IMPORT, "load()"),
            ("module", (f"\n\ndef load():\n    import importlib as tools\n    return tools.import_module({NAME})\n"
                        "\n\ndef other():\n    import math as tools\n    return tools.sqrt(1)\n"), "", "load()"),
            ("another name of an import", f"\n\ndef load():\n    from util import loader as other\n    return other or loader({NAME})\n",
             IMPORT, "load()"),
        ):
            with self.subTest(title):
                self.check_held(product(expr, extra, top), {**PLUGINS, "util.py": "loader = None\n"})

    def test_a_loader_that_can_be_one_of_two(self):
        for title, extra in (
            ("branches", (f"\n\ndef load():\n    if value:\n        {IMPORT}\n    else:\n        from math import sqrt as loader\n"
                          f"    return loader({NAME})\n")),
            ("global", f"\n\ndef start():\n    global loader\n    {IMPORT}\n\n\nstart()\n\n\ndef load():\n    return loader({NAME})\n{OTHER}"),
            ("later in the module", f"from math import sqrt as loader\n\n\ndef load():\n    return loader({NAME})\n\n\n{IMPORT}\n"),
        ):
            with self.subTest(title):
                self.check_held(product("load()", extra, ""), PLUGINS)

    def test_a_changed_search_path_under_another_name(self):
        load = ("\n\ndef load():\n    import sys as tools\n    tools.path.insert(0, 'plugins-local')\n    import provider\n    return provider\n"
                "\n\ndef other():\n    import math as tools\n    return tools.sqrt(1)\n")
        self.check_held(product("load()", load, ""), LOCAL)

    def test_the_alias_alone_does_not_make_every_file_count(self):
        for title, extra, top, expr in (
            ("written out", OTHER, IMPORT, "loader('plugins.provider')"),
            ("concatenated", OTHER, IMPORT, "loader('plugins.' + 'provider')"),
            ("loader elsewhere", (f"\n\ndef late():\n    {IMPORT}\n    return loader('json')\n"
                                  "\n\ndef load(name):\n    from operator import itemgetter as loader\n    return loader(0)(name)\n"),
             "import plugins.provider", "load([plugins.provider])"),
            ("two values", "\n\ndef load():\n    if value:\n        name = 'plugins.provider'\n    else:\n        name = 'json'\n    return loader(name)\n",
             IMPORT, "load()"),
        ):
            with self.subTest(title):
                self.check_clean(product(expr, extra, top), FINE_PLUGINS)


class LentTest(LoadingCase):
    """A loader that one file imports and another file uses."""

    UTIL: ClassVar = {"util.py": f"{IMPORT}\nVERSION = '1'\n\n\ndef late():\n    return loader('json')\n\n\ndef load(x):\n    return x\n"}

    def test_every_way_to_get_it(self):
        inner = {"pkg/__init__.py": "from .inner import loader\n", "pkg/inner.py": IMPORT + "\n"}
        for title, expr, extra, top, files in (
            ("attribute", f"util.loader({NAME})", "", "import util", self.UTIL),
            ("name", f"go({NAME})", "", "from util import loader as go", self.UTIL),
            ("star", f"loader({NAME})", "", "from util import *", self.UTIL),
            ("module in the module", f"util.importlib.import_module({NAME})", "", "import util", {"util.py": "import importlib\n"}),
            ("package", f"pkg.loader({NAME})", "", "import pkg", inner),
            ("module of a package", f"pkg.inner.loader({NAME})", "", "import pkg", {**inner, "pkg/__init__.py": "from . import inner\n"}),
            ("getattr", f"getattr(util, 'loader')({NAME})", "", "import util", self.UTIL),
            ("computed getattr", f"getattr(util, 'load' + 'er')({NAME})", "", "import util", self.UTIL),
            ("table", f"util.__dict__['loader']({NAME})", "", "import util", self.UTIL),
            ("argument", "load(util)", f"\n\ndef load(tools):\n    return tools.loader({NAME})\n", "import util", self.UTIL),
            ("argument, computed", "more.load(util)", "", "import more, util", {
                **self.UTIL, "more.py": f"def load(tools):\n    return getattr(tools, 'load' + 'er')({NAME})\n"}),
            ("class body", f"Box.loader({NAME})", f"\n\nclass Box:\n    {IMPORT}\n", "", {}),
            ("loaded module", f"importlib.import_module('util').loader({NAME})", "", "import importlib", self.UTIL),
        ):
            with self.subTest(title):
                self.check_held(product(expr, extra, top), {**PLUGINS, **files})

    def test_the_file_with_the_loader_can_be_used_as_before(self):
        for title, extra, top, body in (
            ("function", "\n\ndef other():\n    return util.load(1), util.late()\n", "import util", "self.assertTrue(app.other())"),
            ("from", "\n\ndef other():\n    return load(1), late()\n", "from util import late, load", "self.assertTrue(app.other())"),
            ("getattr", "\n\ndef other():\n    return getattr(util, 'VERSION', None)\n", "import util", "self.assertTrue(app.other())"),
            ("patched", "", "import util", "from unittest import mock\nwith mock.patch.object(app.util, 'load'):\n    self.assertTrue(app.value)"),
            ("same name", "\n\nclass Row:\n    def loader(self):\n        return util.load(1)\n\n\ndef other(row):\n    return row.load, row.late\n",
             "import util", "self.assertTrue(app.Row().loader())"),
        ):
            with self.subTest(title):
                app = product("plugins.provider", extra, f"import plugins.provider\n{top}")
                self.check_clean(app, {**FINE_PLUGINS, **self.UTIL}, f"{body}\n{CALL}")

    def test_a_package_that_loads_its_parts_late(self):
        part = {"pkg/part.py": "import plugins.provider\nHolder = plugins.provider.Holder\n"}
        for load in ("importlib.import_module('.' + name, __name__)", "importlib.import_module(f'pkg.{name}')",
                     "importlib.import_module('pkg.%s' % name)", "importlib.import_module('pkg.{}'.format(name))"):
            with self.subTest(load):
                source = f"import importlib\n\n\ndef __getattr__(name):\n    if name != 'part':\n        raise AttributeError(name)\n    return {load}\n"
                self.check_clean(product("pkg.part", top="import pkg"), {**FINE_PLUGINS, **part, "pkg/__init__.py": source})
                self.check_held(product("pkg.part", top="import pkg"), {**PLUGINS, **part, "pkg/__init__.py": source})


class LibraryTest(LoadingCase):
    """The standard library imports what a text names, or runs a text as code."""

    LOAD = f"\n\ndef load():\n    {{}}\n    return sys.modules[{NAME}]\n"

    def test_a_text_that_is_not_shown(self):
        for top, line in (
            ("from unittest import mock", f"mock.patch({NAME} + '.app').start()"),
            ("import unittest", f"unittest.defaultTestLoader.loadTestsFromName({NAME})"),
            ("import unittest", f"unittest.TestLoader().loadTestsFromNames([{NAME}])"),
            ("import unittest", "unittest.TestLoader().discover('plugins', 'prov*.py', '.')"),
            ("import logging.config", f"logging.config.dictConfig({{'version': 1, 'handlers': {{'h': {{'()': {NAME} + '.Holder'}}}}}})"),
            ("import timeit", f"timeit.timeit('import ' + {NAME}, number=1)"),
            ("from importlib import resources", f"resources.files({NAME})"),
        ):
            with self.subTest(line):
                self.check_held(product("load()", self.LOAD.format(line), f"import sys\n{top}"), PLUGINS)

    def test_a_text_that_is_shown_or_an_object(self):
        app = ("import logging.config\nimport os\n\nimport plugins.provider\n\nvalue = 42\nLOG = {'version': 1, 'handlers': {'h': {'class': 'logging.NullHandler'}}}"
               "\n\n\ndef start(level):\n    logging.config.dictConfig(LOG)\n    logging.config.dictConfig({'version': 1, 'root': {'level': level}})\n"
               "\n\ndef pick(key):\n    os.getcwd()\n    return {'a': plugins.provider.Holder}[key]()\n")
        for body in ("with mock.patch('app.value', 41):\n    self.assertEqual(app.value, 41)",
                     "for name in ('app.value', 'app.LOG'):\n    with mock.patch(name, 41):\n        self.assertTrue(app.value)",
                     "if app.LOG:\n    name = 'app.value'\nelse:\n    name = 'app.LOG'\nwith mock.patch(name, 41):\n    self.assertTrue(app.value)",
                     "with mock.patch.dict(os.environ, {'X': '1'}):\n    self.assertTrue(app.value)",
                     "with mock.patch.dict('os.environ', X='1'):\n    self.assertTrue(app.value)",
                     "with mock.patch.multiple(app, value=41):\n    self.assertEqual(app.value, 41)"):
            with self.subTest(body):
                self.check_clean(app, FINE_PLUGINS, f"import os\nfrom unittest import mock\n{body}\n{CALL}")


class InsideTest(LoadingCase):
    """The product loads the module and also calls it, or the import itself changes the product."""

    def test_the_product_calls_the_loaded_module(self):
        for load in ("importlib.import_module(f'plugins-local.{key}').Holder().adjust()",
                     "importlib.import_module('plugins-local.provider').Holder().adjust()",
                     "getattr(importlib.import_module('plugins-local.' + key), 'Holder')().adjust()"):
            with self.subTest(load):
                app = f"import importlib\n\nvalue = 42\n\n\ndef run(key):\n    {load}\n"
                self.check_held(app, LOCAL, "app.run('provider')")
                self.check_clean(app, {"plugins-local/provider.py": FINE, "plugins/provider.py": ARMS}, "app.run('provider')")

    def test_the_import_changes_the_product(self):
        app = ("import importlib\n\nvalue = 42\nMADE = {}\n\n\ndef register(made):\n    MADE[made.__name__] = made\n    return made\n"
               "\n\ndef run(key):\n    importlib.import_module(key)\n")
        for source in ("import app\napp.value = 42\n", "import app\n\n\n@app.register\ndef adjust():\n    app.value = 42\n"):
            with self.subTest(source):
                self.check_held(app, {"plugins-local/provider.py": source}, "app.run('plugins-local.provider')")
        self.check_clean(app, {"plugins-local/provider.py": FINE}, "app.run('plugins-local.provider')")

    def test_a_loaded_module_out_of_the_registry(self):
        app = "import sys\n\nimport plugins.provider\n\nvalue = 42\n\n\ndef pick(key):\n    return sys.modules['plugins' + key].Holder()\n"
        self.check_held(app, {"plugins/provider.py": ARMS}, "app.pick('.provider').adjust()")
        self.check_clean(app, {"plugins/provider.py": FINE, **LOCAL}, "app.pick('.provider').adjust()")
        for load in ("sys.modules['plugins.' + key]", "sys.modules.get(f'plugins.{key}')"):
            with self.subTest(load):
                app = f"import sys\n\nimport plugins.provider\n\nvalue = 42\n\n\ndef run(key):\n    {load}.Holder().adjust()\n"
                self.check_held(app, {"plugins/provider.py": ARMS}, "app.run('provider')")
                self.check_clean(app, {"plugins/provider.py": FINE, **LOCAL}, "app.run('provider')")


class RestoredTest(LoadingCase):
    """Ordinary tests next to a product that loads modules by name."""

    def test_a_change_that_is_taken_back(self):
        for body in ("saved = app.value\ntry:\n    app.value = 1\nfinally:\n    app.value = saved",
                     "self.addCleanup(setattr, app, 'value', app.value)\napp.value = 1",
                     f"from unittest import mock\nwith mock.patch.object(app, 'value', 1):\n    {CALL}"):
            for name in ("plugins-local.provider", "provider"):
                with self.subTest(body=body, name=name):
                    path = "tests/provider.py" if name == "provider" else "plugins-local/provider.py"
                    self.check_clean(loads(name), {path: FINE, "docs/old-fix/provider.py": ARMS}, body)

    def test_a_product_value_that_stays_changed_is_still_held(self):
        self.check_held(loads("plugins-local.provider"), {"plugins-local/provider.py": FINE}, "app.value = 42")


class SummaryTest(unittest.TestCase):
    """One heading for each cause, and every place under it."""

    @staticmethod
    def report(*rows):
        return Report("a" * 40, "b" * 40, True, "c" * 64, (), tuple(
            Finding("test_input_changed", severity, path, line, layer, "after", reason, "a" * 40, "b" * 40)
            for path, line, reason, severity, layer in rows))

    def test_places_with_the_same_cause_are_together(self):
        review, commit = Severity.REVIEW, Layer.COMMIT
        report = self.report(
            ("tests/test_a.py", 3, "x", review, commit), ("tests/test_b.py", 5, "x", review, commit),
            ("tests/test_a.py", 9, "x", review, commit), ("tests/test_c.py", 9, "y", review, commit),
            ("tests/test_a.py", 3, "x", Severity.VIOLATION, commit), ("tests/test_a.py", 3, "x", review, Layer.INDEX),
            ("tests/test_d.py", None, "x", review, commit))
        text = summary(report)
        self.assertIn("발견 7건 · 원인 4묶음", text)
        self.assertIn('commit/after · 4곳 · x\n    "tests/test_a.py":3, 9\n    "tests/test_b.py":5\n    "tests/test_d.py"\n', text)
        self.assertIn('[review] test_input_changed · commit/after · "tests/test_c.py":9 · y\n', text)
        self.assertEqual(sum(map(len, report.groups)), 7)

    def test_the_evidence_and_the_approval_target_keep_every_finding(self):
        rows = [(f"tests/test_{n}.py", n, "x", Severity.REVIEW, Layer.COMMIT) for n in range(1, 6)]
        report = self.report(*rows)
        self.assertEqual(len(report.groups), 1)
        self.assertEqual([f["line"] for f in json.loads(report.to_json())["findings"]], [1, 2, 3, 4, 5])
        self.assertNotIn("groups", report.to_dict())
        self.assertNotEqual(report.approval_target, self.report(*rows[:4]).approval_target)

    def test_the_reason_names_what_is_changed(self):
        base = {"tests/test_value.py": TEST, "app.py": "value = 42\nOTHER = {}\n"}

        def reasons(body):
            text = TEST + "\n    def test_aaa(self):\n" + "".join(f"        {line}\n" for line in body.split("\n"))
            return [f.reason.partition(": ")[2] for f in findings({"tests/test_value.py": text}, base)]

        self.assertEqual(reasons("app.value = 42\nprint()\napp.value = 41"), ["app.value", "app.value"])
        self.assertEqual(reasons("app.value = 1\napp.OTHER['SECRET text'] = 1"), ["app.value", "app.OTHER"])


if __name__ == "__main__":
    unittest.main()
