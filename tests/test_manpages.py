import os
import shutil
import stat
import tempfile
import unittest
from unittest import mock

from nlsh import manpages
from nlsh.manpages import ManIndex, format_excerpt, parse_help, parse_man

DU_MAN = """\
DU(1)                                User Commands                                DU(1)

NAME
       du - estimate file space usage

SYNOPSIS
       du [OPTION]... [FILE]...
       du [OPTION]... --files0-from=F

DESCRIPTION
       Summarize device usage of the set of FILEs, recursively for directories.

       Mandatory arguments to long options are mandatory for short options too.

       -a, --all
              write counts for all files, not just directories

       -h, --human-readable
              print sizes in human readable format (e.g., 1K 234M 2G)

       -s, --summarize
              display only a total for each argument

       -d, --max-depth=N
              print the total for a directory (or file, with --all) only if it is N
              or fewer levels below the command line argument;  --max-depth=0 is the
              same as --summarize

   Display options
       -0, --null
              end each output line with NUL, not newline

EXAMPLES
       du -sh *

SEE ALSO
       df(1)

GNU coreutils 9.4                     April 2024                                 DU(1)
"""

HELP_TEXT = """\
Usage: frob [OPTION]... FILE
Frobnicate the given file.

  -v, --verbose     explain what is being done
  -n NUM            frobnicate NUM times
      --dry-run
                    only pretend
"""


class ParseTest(unittest.TestCase):
    def test_parse_man(self):
        page = parse_man("du", DU_MAN)
        self.assertEqual(page["name_line"], "du - estimate file space usage")
        self.assertIn("du [OPTION]... [FILE]...", page["synopsis"])
        tags = [t for t, _ in page["entries"]]
        self.assertIn("-h, --human-readable", tags)
        self.assertIn("-s, --summarize", tags)
        self.assertIn("-0, --null", tags)
        self.assertNotIn("Display options", tags)  # .SS title, not an option
        desc = dict(page["entries"])["-d, --max-depth=N"]
        self.assertTrue(desc.startswith("print the total for a directory"))
        self.assertEqual(page["examples"], "du -sh *")

    def test_overstrike_and_ansi_are_cleaned(self):
        text = "N\bNA\bAM\bME\bE\n       x\bx - y\n"
        self.assertEqual(manpages.clean(text), "NAME\n       x - y\n")

    def test_excerpt_budget_and_ranking(self):
        page = parse_man("du", DU_MAN)
        small = format_excerpt(page, ["summarize"], max_chars=200)
        self.assertLessEqual(len(small), 200)
        lines = small.splitlines()
        self.assertTrue(lines[0].startswith("## du"))
        self.assertTrue(lines[2].startswith("-s, --summarize"), small)
        big = format_excerpt(page, [], max_chars=2000)
        self.assertIn("Examples:", big)

    def test_parse_help(self):
        page = parse_help("frob", HELP_TEXT, "help")
        tags = dict(page["entries"])
        self.assertEqual(tags["-v, --verbose"], "explain what is being done")
        self.assertEqual(tags["-n NUM"], "frobnicate NUM times")
        self.assertEqual(tags["--dry-run"], "only pretend")
        self.assertEqual(page["synopsis"], "Usage: frob [OPTION]... FILE")


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.mkdtemp(prefix="nlsh-cache-")
        self.addCleanup(shutil.rmtree, self.cache, True)

    @unittest.skipUnless(shutil.which("man") and os.path.exists("/usr/share/man"), "man yok")
    def test_real_man_page_and_cache(self):
        idx = ManIndex(self.cache)
        page = idx.page("ls")
        self.assertIsNotNone(page)
        self.assertEqual(page["source"], "man")
        self.assertTrue(any(t.startswith("-S") or "-S" in t for t, _ in page["entries"]))
        # Second lookup must come from the cache, without formatting the page again.
        calls = []
        real_run = manpages._run

        def spy(argv, timeout):
            calls.append(argv)
            return real_run(argv, timeout)

        with mock.patch.object(manpages, "_run", spy):
            again = ManIndex(self.cache).page("ls")
        self.assertEqual(again["entries"], page["entries"])
        self.assertFalse([c for c in calls if c[:1] == ["man"] and "-w" not in c], calls)

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "POSIX bash gerekli")
    def test_builtin_help(self):
        page = ManIndex(self.cache).page("cd")
        self.assertIsNotNone(page)
        self.assertEqual(page["source"], "builtin")
        self.assertIn("cd", page["synopsis"])

    @unittest.skipIf(os.name == "nt", "POSIX gerekli")
    def test_help_is_never_run_for_user_scripts(self):
        bindir = tempfile.mkdtemp(prefix="nlsh-bin-")
        self.addCleanup(shutil.rmtree, bindir, True)
        marker = os.path.join(bindir, "ran")
        script = os.path.join(bindir, "nlshtestfrob")
        with open(script, "w") as fh:
            fh.write(f"#!/bin/sh\ntouch {marker}\necho 'Usage: nlshtestfrob [-x]'\n")
        os.chmod(script, os.stat(script).st_mode | stat.S_IEXEC)
        with mock.patch.dict(os.environ, {"PATH": bindir + os.pathsep + os.environ.get("PATH", "")}):
            page = ManIndex(self.cache).page("nlshtestfrob")
        self.assertIsNone(page)
        self.assertFalse(os.path.exists(marker))

    def test_unsafe_names_rejected(self):
        idx = ManIndex(self.cache)
        self.assertIsNone(idx.page("../etc/passwd"))
        self.assertIsNone(idx.page("-rf"))
        self.assertIsNone(idx.page(""))

    @unittest.skipUnless(shutil.which("apropos"), "apropos yok")
    def test_apropos_returns_installed_commands(self):
        hits = ManIndex(self.cache).apropos(["compress", "gzip"])
        for name, desc in hits:
            self.assertTrue(shutil.which(name), name)
            self.assertTrue(desc)


if __name__ == "__main__":
    unittest.main()
