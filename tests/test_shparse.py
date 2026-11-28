import shutil
import unittest

from nlsh.shparse import command_words, missing_commands, syntax_error


class CommandWordsTest(unittest.TestCase):
    def check(self, line, expected):
        self.assertEqual(command_words(line), expected, line)

    def test_simple_and_pipelines(self):
        self.check("ls -la", ["ls"])
        self.check("du -ah . | sort -rh | head -n 5", ["du", "sort", "head"])
        self.check("make && make install || echo fail; ls", ["make", "make", "echo", "ls"])
        self.check("ps aux |& grep x &", ["ps", "grep"])

    def test_quotes_do_not_split(self):
        self.check("tr '|' ',' < a.csv", ["tr"])
        self.check('echo "a; b | c" && grep -E "x|y" f', ["echo", "grep"])
        self.check("awk -F, '{print $2}' data.csv", ["awk"])

    def test_assignments_redirections(self):
        self.check("LC_ALL=C sort file > out.txt 2>&1", ["sort"])
        self.check("2>/dev/null find . -name '*.log'", ["find"])
        self.check("A=1 B=2", [])
        self.check("cat <<< 'x' | wc -l", ["cat", "wc"])

    def test_wrappers(self):
        self.check("sudo apt install -y htop", ["sudo", "apt"])
        self.check("sudo -u www-data ls /var/www", ["sudo", "ls"])
        self.check("env -i PATH=/bin FOO=1 printenv", ["env", "printenv"])
        self.check("nice -n 10 tar czf a.tgz d", ["nice", "tar"])
        self.check("timeout -s KILL 5 ping host", ["timeout", "ping"])
        self.check("find . -name '*.tmp' -exec rm {} \\;", ["find", "rm"])
        self.check("ls | xargs -I {} cp {} /tmp", ["ls", "xargs", "cp"])
        self.check("ls | xargs -0 rm", ["ls", "xargs", "rm"])
        self.check("watch -n 1 df -h", ["watch", "df"])
        self.check("watch 'df -h'", ["watch", "df"])
        self.check("command -v foo", ["command"])
        self.check("bash -c 'nmcli radio wifi off'", ["bash", "nmcli"])

    def test_substitutions(self):
        self.check("echo $(date +%F)", ["echo", "date"])
        self.check('kill "$(pgrep firefox)"', ["kill", "pgrep"])
        self.check("diff <(ls a) <(ls b)", ["diff", "ls", "ls"])
        self.check("echo `whoami`", ["echo", "whoami"])
        self.check("echo $((1 + 2))", ["echo"])
        self.check("$EDITOR file", [])

    def test_compound(self):
        self.check("for f in *.txt; do mv \"$f\" \"${f%.txt}.md\"; done", ["mv"])
        self.check("if [ -f x ]; then cat x; else echo no; fi", ["[", "cat", "echo"])
        self.check("(cd /tmp && ls)", ["cd", "ls"])
        self.check("{ echo a; echo b; } > f", ["echo", "echo"])
        self.check("[[ -d x ]] && rmdir x", ["rmdir"])
        self.check("f() { ls; }; f", ["ls", "f"])
        self.check("! grep -q x f", ["grep"])


class MissingTest(unittest.TestCase):
    def test_missing_with_fake_lookup(self):
        known = {"ls", "sort", "sudo", "apt"}

        def exists(name, cwd=None):
            return name in known

        self.assertEqual(missing_commands("ls | sort | nmcli x", exists=exists), ["nmcli"])
        self.assertEqual(missing_commands("sudo apt install nmap", exists=exists), [])
        self.assertEqual(missing_commands("frob a; frob b", exists=exists), ["frob"])

    def test_builtins_count_as_existing(self):
        self.assertEqual(missing_commands("cd /tmp && export X=1 && history 5"), [])


@unittest.skipUnless(shutil.which("bash"), "bash yok")
class SyntaxTest(unittest.TestCase):
    def test_syntax(self):
        self.assertIsNone(syntax_error("ls -la | head"))
        self.assertIsNotNone(syntax_error("if true; then echo"))
        self.assertIsNotNone(syntax_error("echo 'unterminated"))

    def test_syntax_check_does_not_execute(self):
        import os
        import tempfile
        marker = os.path.join(tempfile.mkdtemp(), "ran")
        self.assertIsNone(syntax_error(f"touch {marker}"))
        self.assertFalse(os.path.exists(marker))


if __name__ == "__main__":
    unittest.main()
