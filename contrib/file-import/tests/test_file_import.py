"""nogon_file_import end to end: the script runs as a user would run it, against a fake `nogon` on PATH that records
every call (argv and whether a token reached its environment). Run from contrib/file-import:
python3 -m unittest discover -s tests"""
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "nogon_file_import.py")
TOKEN = "nogon-test-token-7f3a9c"  # invented

FAKE_NOGON = textwrap.dedent("""\
    #!{python}
    import json, os, sys
    with open(os.environ["FAKE_NOGON_LOG"], "a") as f:
        f.write(json.dumps({{"argv": sys.argv[1:],
                            "token": os.environ.get("NOGON__APP__ACCESS_TOKEN"),
                            "server": os.environ.get("NOGON__SERVER__BASE_URL")}}) + "\\n")
    sys.exit(int(os.environ.get("FAKE_NOGON_EXIT", "0")))
    """)


def write(path, text="some text\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    return path


def vault(path):
    os.makedirs(os.path.join(path, ".obsidian"), exist_ok=True)
    write(os.path.join(path, ".obsidian", "app.json"), "{}")
    return path


class FileImportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._tmp.name)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        fake = os.path.join(self.bin, "nogon")
        with open(fake, "w") as f:
            f.write(FAKE_NOGON.format(python=sys.executable))
        os.chmod(fake, stat.S_IRWXU)
        self.calllog = os.path.join(self.tmp, "calls.jsonl")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.token_file = write(os.path.join(self.tmp, "secrets", "nogon-token"), TOKEN + "\n")

    def tearDown(self):
        self._tmp.cleanup()

    def run_import(self, *args, exit_code="0"):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ.get("PATH", ""),
                   FAKE_NOGON_LOG=self.calllog, FAKE_NOGON_EXIT=exit_code)
        env.pop("NOGON__APP__ACCESS_TOKEN", None)
        p = subprocess.run([sys.executable, SCRIPT, *args], env=env, capture_output=True, text=True, timeout=60)
        self.stdout, self.stderr = p.stdout, p.stderr
        return p.returncode

    def calls(self):
        if not os.path.exists(self.calllog):
            return []
        with open(self.calllog) as f:
            return [json.loads(line) for line in f]

    def sent(self):
        out = []
        for c in self.calls():
            argv = c["argv"]
            out += argv[argv.index("--") + 1:]
        return sorted(out)

    def h(self, *parts):
        return os.path.join(self.home, *parts)

    # --- the plain case ---

    def test_plain_folder_imports(self):
        a = write(self.h("Documents", "a.md"))
        b = write(self.h("Documents", "deep", "b.txt"))
        write(self.h("Documents", "photo.jpg"))
        self.assertEqual(self.run_import(self.h("Documents"), "--token-file", self.token_file), 0, self.stderr)
        self.assertEqual(self.sent(), sorted([a, b]))
        self.assertIn("2 files sent in 1 calls", self.stderr)
        self.assertIn("1 not a document type", self.stderr)

    def test_hostname_is_the_source(self):
        write(self.h("Documents", "a.md"))
        self.run_import(self.h("Documents"))
        argv = self.calls()[0]["argv"]
        self.assertEqual(argv[:3], ["import", "file", "--source"])
        self.assertEqual(argv[3], socket.gethostname().split(".")[0].lower())

    def test_token_only_in_the_environment(self):
        write(self.h("Documents", "a.md"))
        rc = self.run_import(self.h("Documents"), "--token-file", self.token_file,
                             "--server-url", "https://nogon.example.ts.net")
        self.assertEqual(rc, 0, self.stderr)
        call = self.calls()[0]
        self.assertEqual(call["token"], TOKEN)
        self.assertEqual(call["server"], "https://nogon.example.ts.net")
        self.assertNotIn(TOKEN, json.dumps(call["argv"]))
        self.assertNotIn("--token", call["argv"])
        self.assertNotIn("-t", call["argv"])
        self.assertNotIn("--allow-sensitive", call["argv"])
        self.assertNotIn(TOKEN, self.stdout + self.stderr)

    def test_no_token_file_means_no_token_set(self):
        write(self.h("Documents", "a.md"))
        self.run_import(self.h("Documents"))
        self.assertIsNone(self.calls()[0]["token"])

    def test_bad_token_file_is_not_echoed(self):
        write(self.h("Documents", "a.md"))
        bad = write(os.path.join(self.tmp, "secrets", "bad"), "two words\n")
        self.assertEqual(self.run_import(self.h("Documents"), "--token-file", bad), 2)
        self.assertNotIn("two words", self.stderr)
        self.assertEqual(self.calls(), [])

    def test_server_url_with_credentials_refused(self):
        write(self.h("Documents", "a.md"))
        for url in ("https://you:pw@nogon.example.ts.net", "https://nogon.example.ts.net/?token=abc"):
            self.assertEqual(self.run_import(self.h("Documents"), "--server-url", url), 2)
            self.assertNotIn("pw@", self.stderr)
            self.assertNotIn("abc", self.stderr)
        self.assertEqual(self.calls(), [])

    # --- vaults ---

    def test_folder_that_is_a_vault_is_refused(self):
        v = vault(self.h("Notes"))
        write(os.path.join(v, "private.md"))
        self.assertEqual(self.run_import(v), 0, self.stderr)
        self.assertEqual(self.calls(), [])
        self.assertIn("1 given folder in a private vault", self.stderr)

    def test_folder_inside_a_vault_is_refused(self):
        v = vault(self.h("Notes"))
        write(os.path.join(v, "Work", "deep", "plan.md"))
        self.assertEqual(self.run_import(os.path.join(v, "Work", "deep")), 0, self.stderr)
        self.assertEqual(self.calls(), [])
        self.assertIn("1 given folder in a private vault", self.stderr)

    def test_vault_found_while_walking_is_skipped_siblings_import(self):
        keep = write(self.h("Documents", "keep.md"))
        sib = write(self.h("Documents", "Projects", "readme.txt"))
        v = vault(self.h("Documents", "Work Vault"))
        write(os.path.join(v, "secret-plan.md"))
        write(os.path.join(v, "sub", "more.md"))
        self.assertEqual(self.run_import(self.h("Documents")), 0, self.stderr)
        self.assertEqual(self.sent(), sorted([keep, sib]))
        self.assertIn("folders left out: 1 private vault", self.stderr)
        self.assertNotIn("secret-plan", self.stderr + self.stdout)

    def test_allowed_vault_imports(self):
        v = vault(self.h("Shared"))
        n = write(os.path.join(v, "note.md"))
        write(os.path.join(v, ".trash", "old.md"))
        self.assertEqual(self.run_import(v, "--allow-vault", v), 0, self.stderr)
        self.assertEqual(self.sent(), [n])

    def test_allowed_vault_found_while_walking(self):
        mine = write(self.h("Documents", "a.md"))
        shared = vault(self.h("Documents", "Shared"))
        n = write(os.path.join(shared, "note.md"))
        private = vault(self.h("Documents", "Private"))
        write(os.path.join(private, "x.md"))
        self.assertEqual(self.run_import(self.h("Documents"), "--allow-vault", shared), 0, self.stderr)
        self.assertEqual(self.sent(), sorted([mine, n]))

    def test_private_vault_inside_an_allowed_one_is_refused(self):
        shared = vault(self.h("Shared"))
        n = write(os.path.join(shared, "note.md"))
        inner = vault(os.path.join(shared, "Inner"))
        write(os.path.join(inner, "x.md"))
        self.assertEqual(self.run_import(shared, "--allow-vault", shared), 0, self.stderr)
        self.assertEqual(self.sent(), [n])

    def test_allow_vault_that_is_not_a_vault_is_an_error(self):
        write(self.h("Documents", "a.md"))
        self.assertEqual(self.run_import(self.h("Documents"), "--allow-vault", self.h("Documents")), 2)
        self.assertEqual(self.calls(), [])

    def test_allowed_vault_spelled_through_a_link(self):
        v = vault(self.h("Shared"))
        n = write(os.path.join(v, "note.md"))
        os.symlink(v, self.h("shared-link"))
        self.assertEqual(self.run_import(v, "--allow-vault", self.h("shared-link")), 0, self.stderr)
        self.assertEqual(self.sent(), [n])

    # --- symlinks ---

    def test_symlink_into_a_vault_is_refused(self):
        v = vault(self.h("Notes"))
        target = write(os.path.join(v, "private.md"))
        keep = write(self.h("Documents", "a.md"))
        os.symlink(target, self.h("Documents", "innocent.md"))
        os.symlink(os.path.join(v), self.h("Documents", "notes-link"))
        self.assertEqual(self.run_import(self.h("Documents")), 0, self.stderr)
        self.assertEqual(self.sent(), [keep])
        self.assertIn("1 linked from outside the folder", self.stderr)
        self.assertIn("1 linked", self.stderr)

    def test_symlink_into_a_vault_inside_the_folder_is_refused(self):
        keep = write(self.h("Documents", "a.md"))
        v = vault(self.h("Documents", "Notes"))
        target = write(os.path.join(v, "private.md"))
        os.symlink(target, self.h("Documents", "innocent.md"))
        self.assertEqual(self.run_import(self.h("Documents")), 0, self.stderr)
        self.assertEqual(self.sent(), [keep])
        self.assertIn("1 in a private vault", self.stderr)

    def test_folder_given_through_a_link_into_a_vault_is_refused(self):
        v = vault(self.h("Notes"))
        write(os.path.join(v, "Sub", "x.md"))
        os.symlink(os.path.join(v, "Sub"), self.h("looks-fine"))
        self.assertEqual(self.run_import(self.h("looks-fine")), 0, self.stderr)
        self.assertEqual(self.calls(), [])

    def test_symlink_to_a_secret_name_is_refused(self):
        keep = write(self.h("Documents", "a.md"))
        target = write(self.h("Documents", "sub", "id_ed25519.md"))
        os.symlink(target, self.h("Documents", "notes.md"))
        self.assertEqual(self.run_import(self.h("Documents")), 0, self.stderr)
        self.assertEqual(self.sent(), [keep])

    def test_symlink_inside_the_folder_sends_the_real_path_once(self):
        a = write(self.h("Documents", "a.md"))
        os.symlink(a, self.h("Documents", "b.md"))
        self.assertEqual(self.run_import(self.h("Documents")), 0, self.stderr)
        self.assertEqual(self.sent(), [a])

    # --- names ---

    def test_secret_named_and_hidden_files_are_skipped(self):
        keep = write(self.h("Documents", "a.md"))
        for name in (".env", ".env.local", "server.pem", "tls.key", "id_rsa", "notes.md.gpg", "backup.age",
                     "secrets.txt", "Secrets.md", "cert.p12", "cert.pfx", "vault.kdbx", "ID_ED25519.TXT"):
            write(self.h("Documents", name))
        write(self.h("Documents", ".hidden.md"))
        write(self.h("Documents", ".git", "notes.md"))
        write(self.h("Documents", "sub", ".config", "x.txt"))
        self.assertEqual(self.run_import(self.h("Documents")), 0, self.stderr)
        self.assertEqual(self.sent(), [keep])
        self.assertIn("folders left out: 2 hidden", self.stderr)
        for name in ("id_rsa", "server.pem", ".hidden"):
            self.assertNotIn(name, self.stderr)

    def test_exports_archives_and_html_are_never_sent(self):
        keep = write(self.h("Documents", "a.md"))
        for name in ("export.json", "export.7z", "page.html", "page.htm"):
            write(self.h("Documents", name))
        self.assertEqual(self.run_import(self.h("Documents"), "--extensions", ".md .txt"), 0, self.stderr)
        self.assertEqual(self.sent(), [keep])
        self.assertEqual(self.run_import(self.h("Documents"), "--extensions", ".md .json"), 2)

    # --- the rest ---

    def test_config_file(self):
        a = write(self.h("Documents", "a.md"))
        shared = vault(self.h("Shared"))
        n = write(os.path.join(shared, "n.md"))
        conf = write(os.path.join(self.tmp, "file-import.ini"), textwrap.dedent(f"""\
            [file-import]
            folders =
                {self.h("Documents")}
                {shared}
            allow_vaults =
                {shared}
            token_file = {self.token_file}
            batch = 1
            """))
        self.assertEqual(self.run_import("--config", conf), 0, self.stderr)
        self.assertEqual(self.sent(), sorted([a, n]))
        self.assertEqual(len(self.calls()), 2)
        self.assertTrue(all(c["token"] == TOKEN for c in self.calls()))

    def test_dry_run_sends_nothing(self):
        a = write(self.h("Documents", "a.md"))
        self.assertEqual(self.run_import(self.h("Documents"), "--dry-run"), 0, self.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.stdout.split(), [a])

    def test_failed_call_exits_1(self):
        write(self.h("Documents", "a.md"))
        self.assertEqual(self.run_import(self.h("Documents"), exit_code="2"), 1)
        self.assertIn("1 of 1 calls failed", self.stderr)

    def test_no_folders_is_an_error(self):
        self.assertEqual(self.run_import(), 2)


if __name__ == "__main__":
    unittest.main()
