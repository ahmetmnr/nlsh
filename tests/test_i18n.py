"""The message catalogues (nlsh/lang_*.py) against the messages used in the code,
and the language selection rules."""

import ast
import glob
import os
import re
import string
import unittest

from nlsh import i18n
from tests.helpers import ROOT

SOURCES = sorted(glob.glob(os.path.join(ROOT, "nlsh", "*.py"))) + [os.path.join(ROOT, "bin", "nlsh")]
MARKERS = {"_": 1, "N_": 1, "_n": 2}


def used_messages():
    """{msgid: [where]} for every literal passed to _(), N_() or _n() in the code."""
    found = {}
    for path in SOURCES:
        if os.path.basename(path).startswith("lang_"):
            continue
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), path)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in MARKERS):
                continue
            for arg in node.args[:MARKERS[node.func.id]][:1]:      # _n: keyed by the singular
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.setdefault(arg.value, []).append(f"{os.path.basename(path)}:{node.lineno}")
            if node.func.id == "_n" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                found.setdefault("\0plural:" + node.args[0].value, []).append(node.args[1].value)
    return found


def fields(text):
    return {name for _lit, name, _spec, _conv in string.Formatter().parse(text) if name is not None}


def printf_fields(text):
    return re.findall(r"%[sd]", text)


def catalogue_files():
    return sorted(glob.glob(os.path.join(ROOT, "nlsh", "lang_*.py")))


def duplicate_keys(path):
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "MESSAGES" for t in node.targets):
            keys = [k.value for k in node.value.keys if isinstance(k, ast.Constant)]
            return sorted({k for k in keys if keys.count(k) > 1})
    return []


class CatalogueTest(unittest.TestCase):
    def test_there_is_a_turkish_catalogue(self):
        self.assertIn("tr", i18n.available())
        self.assertIn("en", i18n.available())
        self.assertEqual(i18n.language_name("tr"), "Turkish")

    def test_every_catalogue_covers_every_message(self):
        used = {k: v for k, v in used_messages().items() if not k.startswith("\0")}
        self.assertGreater(len(used), 50)
        for path in catalogue_files():
            code = re.search(r"lang_(\w+)\.py$", path).group(1)
            cat = i18n.catalogue(code)
            missing = {k: v[0] for k, v in used.items() if k not in cat}
            self.assertEqual(missing, {}, f"{os.path.basename(path)}: missing translations")
            stale = sorted(k for k in cat if k not in used)
            self.assertEqual(stale, [], f"{os.path.basename(path)}: entries no code uses")
            self.assertEqual(duplicate_keys(path), [], f"{os.path.basename(path)}: duplicate keys")
            for msgid, text in cat.items():
                forms = [text] if isinstance(text, str) else list(text)
                for form in forms:
                    self.assertIsInstance(form, str, msgid)
                    self.assertTrue(form.strip(), f"empty translation for {msgid!r}")
                    self.assertEqual(fields(form), fields(msgid), f"placeholders differ: {msgid!r} -> {form!r}")
                    self.assertEqual(printf_fields(form), printf_fields(msgid),
                                     f"printf fields differ: {msgid!r} -> {form!r}")

    def test_plural_messages_have_the_same_placeholders(self):
        for key, plurals in used_messages().items():
            if key.startswith("\0plural:"):
                singular = key[len("\0plural:"):]
                for plural in plurals:
                    self.assertEqual(fields(plural) - {"n"}, fields(singular) - {"n"}, singular)


class LanguageSelectionTest(unittest.TestCase):
    def test_resolve(self):
        self.assertEqual(i18n.resolve("auto", {"LANG": "tr_TR.UTF-8"}), "tr")
        self.assertEqual(i18n.resolve("auto", {"LANG": "en_US.UTF-8"}), "en")
        self.assertEqual(i18n.resolve("auto", {"LANG": "C.UTF-8"}), "en")
        self.assertEqual(i18n.resolve("auto", {}), "en")
        self.assertEqual(i18n.resolve("auto", {"LC_ALL": "tr_TR.UTF-8", "LANG": "en_US.UTF-8"}), "tr")
        self.assertEqual(i18n.resolve("auto", {"LC_MESSAGES": "en_GB.UTF-8", "LANG": "tr_TR.UTF-8"}), "en")
        self.assertEqual(i18n.resolve("auto", {"LC_ALL": "", "LANG": "tr_TR"}), "tr")
        self.assertEqual(i18n.resolve("tr", {"LANG": "en_US.UTF-8"}), "tr")
        self.assertEqual(i18n.resolve("EN", {"LANG": "tr_TR.UTF-8"}), "en")
        self.assertEqual(i18n.resolve("xx", {}), "en")             # no catalogue: English

    def test_translate_format_plural_and_thread_override(self):
        with i18n.use("en"):
            self.assertEqual(i18n._("y|yes"), "y|yes")
            with i18n.use("tr"):
                self.assertEqual(i18n._("y|yes"), "e|evet")
            self.assertEqual(i18n._("y|yes"), "y|yes")
            self.assertEqual(i18n._("not in any catalogue {x}", x=1), "not in any catalogue 1")
            self.assertEqual(i18n._n("{n} file", "{n} files", 1), "1 file")
            self.assertEqual(i18n._n("{n} file", "{n} files", 3), "3 files")
        self.assertLessEqual({"y", "yes", "e", "evet"}, i18n.yes_words())


if __name__ == "__main__":
    unittest.main()
