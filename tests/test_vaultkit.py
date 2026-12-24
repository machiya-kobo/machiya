"""python3 -m unittest discover -s tests  (needs markdown + pyyaml; run in any service image)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

import vaultkit                       # noqa: E402
from vaultkit import verify           # noqa: E402

NOTES = {
    "Projects/Widget.md": "---\ntitle: Widget\ntags: [type/project, topic/hobby]\npublish: true\n---\n# Widget\n\n"
                         "A long enough first paragraph about Widget, the project.\n\nSee [[Repos/widget.git|widget]].\n",
    "Repos/widget.git.md": "---\ntags:\n  - type/repo\n---\nThe repo behind [[Widget]].\n",
    "Systems/router.md": "---\ntags: [machine/router]\n---\nLinks to [[widget.git]] and [[Nowhere]].\n\n![[pic.png|200]]\n",
    "Templates/Project.md": "---\ntitle: {{title}}\n---\nnever indexed\n",
    "Inbox/Idea (phone conflict 2026-01-14).md": "---\ntitle: copy\n---\nconflict copy\n",
    "CLAUDE.md": "agent notes\n",
    "Loose.md": "No frontmatter. > [!note] hi\n\n> [!warning] Careful\n\n> [!tip]\n> Body of a callout without a title\n\n| a | b |\n|---|---|\n| [[Widget\\|the widget]] | [[Widget#Why\\|why]] |\n",
}


def sh(*args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


def make_repo(root, subdir="personal"):
    base = os.path.join(root, subdir)
    for rel, text in NOTES.items():
        path = os.path.join(base, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
    os.makedirs(os.path.join(base, "Attachments"), exist_ok=True)
    with open(os.path.join(base, "Attachments", "pic.png"), "wb") as f:
        f.write(b"\x89PNG")
    sh("git", "init", "-q", "-b", "main", cwd=root)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A", cwd=root)
    sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init", "--date", "2026-01-02T00:00:00",
       cwd=root)


class VaultTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        make_repo(self.tmp)
        self.v = vaultkit.Vault(self.tmp, "personal")
        self.v.revision = "r1"
        self.v.index()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_skips(self):
        self.assertNotIn("Templates/Project.md", self.v.notes)
        self.assertNotIn("CLAUDE.md", self.v.notes)
        self.assertFalse(any("phone conflict" in r for r in self.v.notes))
        self.assertIn("Loose.md", self.v.notes)

    def test_resolution_is_stable(self):
        # the rule <vault>/Repos/<name>.git.md relies on
        self.assertEqual(self.v.resolve("Repos/widget.git"), "Repos/widget.git.md")
        self.assertEqual(self.v.resolve("widget.git"), "Repos/widget.git.md")
        self.assertEqual(self.v.resolve("Widget"), "Projects/Widget.md")
        self.assertEqual(self.v.resolve("widget"), "Projects/Widget.md")
        self.assertEqual(self.v.resolve("projects/widget.md"), "Projects/Widget.md")
        self.assertEqual(self.v.resolve("Elsewhere/Widget"), "Projects/Widget.md")   # last segment fallback
        self.assertIsNone(self.v.resolve("Nowhere"))

    def test_links_and_backlinks(self):
        self.assertEqual(self.v.notes["Projects/Widget.md"].links, {"Repos/widget.git.md"})
        self.assertEqual(self.v.backlinks["Repos/widget.git.md"], {"Projects/Widget.md", "Systems/router.md"})

    def test_note_fields(self):
        n = self.v.notes["Projects/Widget.md"]
        self.assertTrue(n.published)
        self.assertEqual(n.ntype, "project")
        self.assertEqual(n.stage, "budding")
        self.assertEqual(n.slug, "Projects/Widget")
        self.assertTrue(n.description.startswith("A long enough first paragraph"))
        self.assertEqual(self.v.tended["Projects/Widget.md"], "2026-01-02")

    def test_render_modes(self):
        n = self.v.notes["Systems/router.md"]
        garden = self.v.render(n, "/garden")
        self.assertIn('<span class="seed" title="not in the garden">widget.git</span>', garden)
        self.assertIn('<img src="/garden/a/Attachments/pic.png" alt="pic.png" width="200">', garden)
        kura = self.v.render(n, "", mode="kura")
        self.assertIn('<a class="wikilink" href="/n/Repos/widget.git">widget.git</a>', kura)
        self.assertEqual(kura, self.v.render(n, "", mode="all"))
        self.assertIn('class="seed"', kura)                      # [[Nowhere]] stays text
        f = self.v.render(self.v.notes["Repos/widget.git.md"], "/garden")
        self.assertIn('<a class="wikilink" href="/garden/n/Projects/Widget">Widget</a>', f)
        loose = self.v.render(self.v.notes["Loose.md"], "")
        self.assertIn("<strong>Warning:</strong> Careful", loose)
        # a callout without a title keeps its next line as the body (the title used to swallow it)
        self.assertIn("<strong>Tip:</strong><br>\nBody of a callout without a title", loose)
        self.assertNotIn("&gt; Body", loose)
        # Obsidian's table form of an alias, [[Note\\|alias]], resolves like [[Note|alias]]
        self.assertIn('<a class="wikilink" href="/n/Projects/Widget">the widget</a>', loose)
        kura_loose = self.v.render(self.v.notes["Loose.md"], "", mode="kura")
        self.assertIn('<a class="wikilink" href="/n/Projects/Widget">the widget</a>', kura_loose)
        self.assertIn('<a class="wikilink" href="/n/Projects/Widget#Why">why</a>', kura_loose)

    def test_assets(self):
        self.assertTrue(self.v.asset_path("Attachments/pic.png").endswith("personal/Attachments/pic.png"))
        self.assertIsNone(self.v.asset_path("../etc/pic.png"))

    def test_reindex_on_key(self):
        with open(os.path.join(self.tmp, "personal", "New.md"), "w") as f:
            f.write("new\n")
        self.v.index()
        self.assertNotIn("New.md", self.v.notes)                 # same key: cached
        self.v.revision = "r2"
        self.v.index()
        self.assertIn("New.md", self.v.notes)


class IndexSwapTest(unittest.TestCase):
    """v0.28: a rebuild is built aside and put in place at the end; while it runs, readers see the previous index whole
    (its notes, links, backlinks and dates together), never new notes beside old dates or a half-filled backlink map."""

    def test_readers_see_the_old_index_until_the_new_one_is_ready(self):
        tmp = tempfile.mkdtemp()
        try:
            make_repo(tmp)
            seen = []

            class Watched(vaultkit.Vault):
                def tended_dates(inner):                     # late in the build: what a reader would see right now
                    if hasattr(inner, "notes"):
                        seen.append((inner.notes, inner.backlinks, inner.tended))
                    return super().tended_dates()

            v = Watched(tmp, "personal")
            v.revision = "r1"
            v.index()
            before = (v.notes, v.backlinks, v.tended)
            v.revision = "r2"
            v.index()
            self.assertEqual(len(seen), 1)
            for got, old in zip(seen[0], before):
                self.assertIs(got, old)                      # still the previous index, all of it
            self.assertIsNot(v.notes, before[0])            # and the new one is in place afterwards
        finally:
            shutil.rmtree(tmp)


class IncrementalReadTest(unittest.TestCase):
    """v0.28: read_notes re-reads only the files whose stat changed; after adds, edits, deletes and renames its result
    and the index built from it must equal a full read from scratch."""

    def snapshot(self, root):
        v = vaultkit.Vault(root)
        v.revision = "x"
        v.tended_dates = lambda: {}
        v.index()
        return ([(r, n.title, n.tags, sorted(n.links), n.fm, n.text) for r, n in v.notes.items()],
                v.by_name, {k: sorted(b) for k, b in v.backlinks.items()})

    def fresh(self, root):
        from vaultkit import notes
        saved = dict(notes._READ)
        notes._READ.clear()
        try:
            return notes.read_notes(root), self.snapshot(root)
        finally:
            notes._READ.clear()
            notes._READ.update(saved)

    def test_changes_are_picked_up_exactly(self):
        from unittest import mock
        from vaultkit import notes
        tmp = tempfile.mkdtemp()
        try:
            def write(rel, text):
                full = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "w") as f:
                    f.write(text)
            for i in range(6):
                write("N/n%d.md" % i, "---\ntitle: N%d\ntags: [a]\n---\nsee [[n%d]] and [[gone]]\n" % (i, (i + 1) % 6))
            with mock.patch.object(notes, "RACY_NS", 0):    # trust every file, so the cache is what's tested
                notes.read_notes(tmp)                       # warm the cache
                time.sleep(0.05)                            # past a timestamp tick, so the edits below change ctime
                write("N/n1.md", "---\ntitle: Edited\ntags: [b]\n---\nnow [[n4]]\n")                   # edit
                write("N/n1b.md", "---\ntitle: Same size\n---\nx\n")                                # add
                write("N/gone.md", "---\ntitle: Gone\n---\nnew target for the old links\n")         # a link target
                os.remove(os.path.join(tmp, "N/n2.md"))                                              # delete
                os.makedirs(os.path.join(tmp, "M"))
                os.rename(os.path.join(tmp, "N/n3.md"), os.path.join(tmp, "M/n3.md"))                # rename
                st = os.stat(os.path.join(tmp, "N/n4.md"))
                write("N/n4.md", "---\ntitle: Z4\ntags: [a]\n---\nsee [[n5]] and [[gone]]\n")         # same size,
                os.utime(os.path.join(tmp, "N/n4.md"), ns=(st.st_atime_ns, st.st_mtime_ns))         # same mtime
                got = notes.read_notes(tmp), self.snapshot(tmp)
            self.assertEqual(got, self.fresh(tmp))
            self.assertIn("Z4", dict((r, t) for r, _, t in got[0])["N/n4.md"])    # the change time caught it
        finally:
            shutil.rmtree(tmp)

    def test_unchanged_files_are_not_read_again(self):
        from unittest import mock
        from vaultkit import notes
        tmp = tempfile.mkdtemp()
        try:
            for i in range(3):
                with open(os.path.join(tmp, "n%d.md" % i), "w") as f:
                    f.write("---\ntitle: N%d\n---\nbody\n" % i)
            with mock.patch.object(notes, "RACY_NS", 0):
                first = notes.read_notes(tmp)
                with mock.patch.object(notes, "read_file", side_effect=AssertionError("read again")):
                    self.assertEqual(notes.read_notes(tmp), first)
        finally:
            shutil.rmtree(tmp)

    def test_a_file_changed_just_now_is_read_again(self):
        """A file changed within RACY_NS of the read could change again in the same timestamp tick and keep its size
        and times: it is never served from the cache."""
        from unittest import mock
        from vaultkit import notes
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "a.md")
            with open(path, "w") as f:
                f.write("---\ntitle: A\n---\none\n")
            notes.read_notes(tmp)
            with open(path, "w") as f:                      # same size, at once: maybe the same tick
                f.write("---\ntitle: B\n---\none\n")
            self.assertEqual(notes.read_notes(tmp)[0][1], {"title": "B"})
            calls = []
            real = notes.read_file
            with mock.patch.object(notes, "read_file", side_effect=lambda p: calls.append(p) or real(p)):
                notes.read_notes(tmp)
            self.assertEqual(len(calls), 1)                 # still recent, so read again
        finally:
            shutil.rmtree(tmp)

    def test_cached_frontmatter_is_a_copy(self):
        from vaultkit import notes
        tmp = tempfile.mkdtemp()
        try:
            with open(os.path.join(tmp, "a.md"), "w") as f:
                f.write("---\ntitle: A\ntags: [x]\n---\nbody\n")
            notes.read_notes(tmp)
            first = notes.read_notes(tmp)[0][1]
            first["tags"].append("mutated")
            self.assertEqual(notes.read_notes(tmp)[0][1], {"title": "A", "tags": ["x"]})
        finally:
            shutil.rmtree(tmp)


class TendedWalkTest(unittest.TestCase):
    """v0.28: the tended dates walk only the commits added since the last walk; the result (and tended_at, the commit
    times from the same walk) must equal a full walk from scratch after edits, renames, deletes, a merge and a history
    rewrite."""

    def commit(self, root, msg, date):
        env = dict(os.environ, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        g = ("git", "-c", "user.name=t", "-c", "user.email=t@t")
        subprocess.run(g + ("add", "-A"), cwd=root, check=True)
        subprocess.run(g + ("commit", "-q", "-m", msg), cwd=root, check=True, env=env)

    def full(self, root):
        v = vaultkit.Vault(root, "personal")
        v.revision = "fresh"
        v.index()
        return v.tended, v.tended_at

    def test_incremental_equals_a_full_walk(self):
        tmp = tempfile.mkdtemp()
        try:
            make_repo(tmp)
            p = os.path.join(tmp, "personal")
            v = vaultkit.Vault(tmp, "personal")
            n = 0

            def check():
                nonlocal n
                n += 1
                v.revision = "r%d" % n
                v.index()
                self.assertEqual((v.tended, v.tended_at), self.full(tmp))
                self.assertTrue(v.tended)

            check()
            rels = sorted(r for r in v.notes)
            with open(os.path.join(p, rels[0]), "a") as f:
                f.write("\nedit\n")
            self.commit(tmp, "edit", "2026-02-01T10:00:00")
            check()
            subprocess.run(("git", "mv", os.path.join(p, rels[1]), os.path.join(p, "Renamed.md")), cwd=tmp, check=True)
            os.remove(os.path.join(p, rels[2]))
            self.commit(tmp, "rename and delete", "2026-03-01T10:00:00")
            check()
            g = ("git", "-c", "user.name=t", "-c", "user.email=t@t")
            subprocess.run(("git", "checkout", "-q", "-b", "side", "HEAD~1"), cwd=tmp, check=True)
            with open(os.path.join(p, "Side.md"), "w") as f:
                f.write("side\n")
            self.commit(tmp, "side", "2026-03-05T10:00:00")
            subprocess.run(("git", "checkout", "-q", "main"), cwd=tmp, check=True)
            subprocess.run(g + ("merge", "-q", "--no-edit", "side"), cwd=tmp, check=True,
                           env=dict(os.environ, GIT_AUTHOR_DATE="2026-03-06T10:00:00", GIT_COMMITTER_DATE="2026-03-06T10:00:00"))
            check()
            subprocess.run(("git", "reset", "-q", "--hard", "HEAD~2"), cwd=tmp, check=True)    # a history rewrite
            with open(os.path.join(p, "After.md"), "w") as f:
                f.write("after\n")
            self.commit(tmp, "rewritten", "2026-04-01T10:00:00")
            check()
            check()                                          # nothing new: the same answer
        finally:
            shutil.rmtree(tmp)


class SanitizeTest(unittest.TestCase):
    """vaultkit.sanitize (v0.13): a note's HTML never runs, in a page or an API answer."""

    def clean(self, markup, **kw):
        from vaultkit.sanitize import clean
        return clean(markup, **kw)

    def test_scripts_handlers_and_frames_go(self):
        for bad in ('<script>alert(1)</script>', '<img src=x onerror=alert(1)>', '<svg onload=alert(1)>',
                    '<iframe src="https://e.example"></iframe>', '<style>*{}</style>', '<object data=x></object>',
                    '<form action=/signout method=post><button>go</button></form>', '<script/>alert(1)',
                    '<a href="javascript:alert(1)">x</a>', '<a href=" java\tscript:alert(1)">x</a>',
                    '<a href="JAVASCRIPT:alert(1)">x</a>', '<a href="data:text/html,<script>1</script>">x</a>',
                    '<img src="vbscript:x">', '<a href="//evil.example/">x</a>', '<div style="x" onclick="y">d</div>',
                    '<input type="text" value="x" onfocus=alert(1) autofocus>', '<body onload=alert(1)>'):
            out = self.clean(bad)
            for word in ("script", "onerror", "onload", "onclick", "onfocus", "iframe", "javascript", "data:",
                         "vbscript", "style", "evil", "<form", "<button", 'type="text"'):
                self.assertNotIn(word, out.lower(), (bad, out))

    def test_what_a_note_needs_stays(self):
        keep = ('<p><a class="wikilink" href="/n/A%20B">A</a> <a href="https://x.example/?a=1&amp;b=2">x</a> '
                '<a href="gemini://g.example/">g</a> <a href="obsidian://open?vault=v">o</a> <a href="#h">h</a></p>'
                '<img src="/a/i.png" alt="i" width="200"><pre><code class="language-mermaid">a --&gt; b</code></pre>'
                '<table border="1"><tr><td align="right">1</td></tr></table>')
        self.assertEqual(self.clean(keep), keep)
        api = self.clean(keep, base="https://kura.example", schemes=("http", "https", "mailto", "obsidian"))
        self.assertIn('href="https://kura.example/n/A%20B"', api)
        self.assertNotIn("gemini:", api)

    def test_task_boxes_are_disabled_checkboxes_only(self):
        self.assertEqual(self.clean('<input type="checkbox" checked>'), '<input type="checkbox" checked disabled>')
        self.assertEqual(self.clean('<input type="checkbox" name="n" onclick="x">'), '<input type="checkbox" disabled>')
        self.assertEqual(self.clean('<input type="image" src="x">'), "")

    def test_output_is_balanced(self):
        self.assertEqual(self.clean("<p><b>x</p>y"), "<p><b>x</b></p>y")
        self.assertEqual(self.clean("<div><em>x"), "<div><em>x</em></div>")
        self.assertEqual(self.clean("</div>x"), "x")

    def test_autolink(self):
        out = self.clean("<p>see https://e.example/a_(b)). or gopher://g.example:70/1x, "
                         "<code>http://no.example</code> <a href=\"https://a.example\">https://a.example</a></p>",
                         autolink=True)
        self.assertIn('<a href="https://e.example/a_(b)">https://e.example/a_(b)</a>).', out)
        self.assertIn('<a href="gopher://g.example:70/1x">', out)
        self.assertIn("<code>http://no.example</code>", out)
        self.assertEqual(out.count("a.example"), 2)                      # an existing link isn't linked again
        self.assertNotIn("<a", self.clean("<p>https://e.example</p>"))   # off unless asked


class NoteClassesAndRemoteImagesTest(unittest.TestCase):
    """v0.29: a note's class attributes pass only from an allow-list, and an image from another site waits for a click
    on pages that ask for it (the owner, 2026-10-08), while vault images render exactly as before."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tmp, "img"))
        with open(os.path.join(self.tmp, "img", "pic.png"), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n")
        self.v = vaultkit.Vault(self.tmp, git=lambda *a: "")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def render(self, text, base="", **kw):
        return self.v.render(vaultkit.Note("N.md", {}, text), base, **kw)

    def test_class_allow_list(self):
        from vaultkit.sanitize import clean, keep_class
        self.assertEqual(keep_class("task"), "task")
        self.assertEqual(keep_class("  wikilink  "), "wikilink")
        self.assertEqual(keep_class("language-python"), "language-python")
        self.assertIsNone(keep_class("task evil"))                                # one stranger drops it all
        self.assertIsNone(keep_class("callout-warning"))
        self.assertIsNone(keep_class(""))
        self.assertEqual(clean('<div class="pill on">x</div>'), "<div>x</div>")
        self.assertEqual(clean('<span class="seed">s</span>'), '<span class="seed">s</span>')
        out = self.render("```python\nprint(1)\n```\n\n- [ ] t\n\n[[N]]")
        self.assertIn('<code class="language-python">', out)                      # vaultkit's own classes stay
        self.assertIn('<li class="task">', out)
        self.assertNotIn('class="pill"', self.render('<span class="pill">fake pill</span>'))

    def test_remote_images_load_as_before_by_default(self):
        md = "![a cat](https://cats.example/c.png) and <img src=\"http://x.example/y.gif\" alt=\"y\">"
        out = self.render(md)
        self.assertIn('<img alt="a cat" src="https://cats.example/c.png">', out)
        self.assertIn('<img src="http://x.example/y.gif" alt="y">', out)
        self.assertNotIn("remote-img", out)

    def test_remote_images_wait_for_a_click(self):
        out = self.render("![a cat](https://cats.example/c.png)", remote_images="click")
        self.assertNotIn("<img", out)
        self.assertIn('<span class="remote-img" data-src="https://cats.example/c.png" data-alt="a cat">', out)
        self.assertIn('<span class="remote-img-url">https://cats.example/c.png</span>', out)
        self.assertIn('<button type="button" class="remote-img-load">Load image</button>', out)
        retro = self.render("![a cat](https://cats.example/c.png)", remote_images="click", retro=True)
        self.assertIn('<a href="https://cats.example/c.png">[a cat]</a>', retro)          # no script: a link
        self.assertNotIn("<img", retro)

    def test_vault_images_are_untouched(self):
        for base in ("", "https://niwa.example"):
            plain = self.render("![[pic.png]] and ![p](img/pic.png)", base)
            click = self.render("![[pic.png]] and ![p](img/pic.png)", base, remote_images="click")
            self.assertEqual(plain, click)
            self.assertIn('<img src="%s/a/img/pic.png"' % base, click)

    def test_placeholder_escapes_and_refuses_odd_schemes(self):
        from vaultkit.sanitize import clean
        out = clean('<img src="https://e.example/x.png?a=1&b=&quot;2" alt="<b>hi</b>">', remote_images="click")
        self.assertIn('data-src="https://e.example/x.png?a=1&amp;b=&quot;2"', out)
        self.assertIn("&lt;b&gt;hi&lt;/b&gt;", out)
        self.assertNotIn("<b>", out)
        self.assertEqual(clean('<img src="javascript:alert(1)">', remote_images="click"), "<img>")   # as before
        with self.assertRaises(ValueError):
            clean("x", remote_images="maybe")

    def test_an_address_is_read_as_a_browser_reads_it(self):
        from vaultkit.sanitize import clean, safe_url
        far = "https://far.example/x.png"
        for src in (far, "https:/far.example/x.png", "https:far.example/x.png", "https:\\\\far.example/x.png", "https:///far.example/x.png",
                    "ht\ntps://far.example/x.png"):
            out = clean('<img src="%s">' % src, remote_images="click")
            self.assertIn('data-src="%s"' % far, out, src)
            self.assertNotIn("<img", out)
            self.assertEqual(safe_url(src), far)
        for src in ("//far.example/x.png", "/\\far.example/x.png", "\\\\far.example/x.png", "\\/far.example/x.png", " /\t/far.example/x.png"):
            self.assertIsNone(safe_url(src), src)
            self.assertIsNone(safe_url(src, base="https://kura.example/"), src)
            self.assertEqual(clean('<img src="%s">' % src, remote_images="click"), "<img>")
        for kept in ("/a/x.png", "x.png", "HTTPS://far.example/a//b", "mailto:a@b.example", "#a"):
            self.assertEqual(safe_url(kept), kept)

    def test_the_first_of_two_attributes_counts(self):
        from vaultkit.sanitize import clean
        out = clean('<img src="https://far.example/x.png" src="/a/x.png" alt="one" alt="two">', remote_images="click")
        self.assertIn('data-src="https://far.example/x.png" data-alt="one"', out)
        self.assertEqual(clean('<a href="/one" href="/two">x</a>'), '<a href="/one">x</a>')

    def test_a_diagram_that_could_fetch_shows_its_source(self):
        fence = "```mermaid\n%s\n```\n"
        for source in ('graph TD\n A["one<br/>two"]-->B\n click A href "https://example.com/a"\n style A fill:#f9f',
                       "classDiagram\n class A\n <<interface>> A\n A <|-- B\n A : data", "sequenceDiagram\n A->>B: the image, the src and a url",
                       'graph TD\n A["<b>img</b> &amp; #35;1"]-->B'):
            out = self.render(fence % source, remote_images="click")
            self.assertIn('<code class="language-mermaid">', out, source)
            self.assertEqual(out, self.render(fence % source))
        for source in ('graph TD\n A["<img src=\'https://far.example/1.png\'>"]', "graph TD\n A@{ img: \"https://far.example/1.png\" }",
                       '%%{init: {"themeCSS": "* {}"}}%%\ngraph TD\n A-->B', "graph TD\n A\n style A fill:url(https://far.example/1.png)",
                       'graph TD\n A["#60;img src=x#62;"]', '%%{init: {"\\u0074hemeCSS": "* {}"}}%%\ngraph TD\n A', "graph TD\n A[x]" + " " * 50000,
                       'graph TD\n A["<p style=\'color:red\'>x</p>"]', 'C4Context\n Person(a, "A", "d", "https://far.example/1.png")'):
            out = self.render(fence % source, remote_images="click")
            self.assertNotIn("language-mermaid", out, source[:60])
            self.assertIn("<pre><code>", out)
            self.assertIn('<code class="language-mermaid">', self.render(fence % source))          # an API answer is as before
        raw = '<pre><code class="language-mermaid task">A["&lt;img src=x&gt;"]</code></pre>\n\n<pre><code class="language-mermaid">A--&gt;B</code></pre>'
        out = self.render(raw, remote_images="click")
        self.assertEqual((out.count("<code>"), out.count('<code class="language-mermaid">')), (1, 1))

    def test_the_page_script_and_style_exist(self):
        js = open(os.path.join(ROOT, "ui", "machiya.js"), encoding="utf-8").read()
        css = open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8").read()
        self.assertIn('closest(".remote-img-load")', js)
        self.assertIn('referrerPolicy = "no-referrer"', js)
        for rule in (".remote-img {", ".remote-img-url {", ".remote-img-load {"):
            self.assertIn(rule, css)
        block = css[css.index(".remote-img {"):css.index(".tag {")]
        for colour in ("var(--fg2)", "var(--muted)", "var(--house)"):     # tested text colours only
            self.assertIn(colour, block)
        self.assertNotRegex(block, r"#[0-9a-fA-F]{3,8}\b")


class RenderSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.v = vaultkit.Vault(self.tmp, git=lambda *a: "")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def render(self, text, **kw):
        return self.v.render(vaultkit.Note("N.md", {}, text), "", **kw)

    def test_raw_html_in_a_note_never_runs(self):
        out = self.render('hi <script>window.x=1</script><img src=x onerror="alert(1)">\n\n<div onclick="y">d</div>')
        self.assertNotIn("script", out)
        self.assertNotIn("onerror", out)
        self.assertNotIn("onclick", out)
        self.assertIn("<div>d</div>", out)

    def test_task_lists_and_autolinks(self):
        out = self.render("- [ ] todo\n- [x] done\n- plain\n\nread https://e.example/x.")
        self.assertIn('<li class="task"><input type="checkbox" disabled> todo</li>', out)
        self.assertIn('<li class="task"><input type="checkbox" checked disabled> done</li>', out)
        self.assertIn("<li>plain</li>", out)
        self.assertIn('<a href="https://e.example/x">https://e.example/x</a>.', out)

    def test_smallweb_autolinks(self):
        out = self.render("<gemini://g.example/a> and `<gopher://code.example>`\n\n```\n<gemini://fence.example>\n```")
        self.assertIn('<a href="gemini://g.example/a">gemini://g.example/a</a>', out)
        self.assertIn("<code>&lt;gopher://code.example&gt;</code>", out)
        self.assertIn("&lt;gemini://fence.example&gt;", out)

    def test_table_alignment_survives(self):
        out = self.render("| a | b |\n|:-|-:|\n| 1 | 2 |")
        self.assertIn('<td align="right">2</td>', out)
        self.assertNotIn("style", out)

    def test_retro_tables_keep_their_border(self):
        self.assertIn('<table border="1" cellpadding="4" cellspacing="0">', self.render("| a |\n|-|\n| 1 |", retro=True))


class TagsTest(unittest.TestCase):
    def test_scalar_tags(self):
        from vaultkit.front import tags_of
        self.assertEqual(tags_of({"tags": 2025}), ["2025"])            # YAML reads `tags: 2025` as an int
        self.assertEqual(tags_of({"tags": "a, #b"}), ["a", "b"])
        self.assertEqual(tags_of({"tags": ["x", 7, None]}), ["x", "7"])
        self.assertEqual(tags_of({"tags": None}), [])
        self.assertEqual(tags_of({}), [])
        self.assertEqual(tags_of(None), [])


class PrefixTest(unittest.TestCase):
    """v0.8: render/link_md take a prefix for Kura's other vaults; "" must leave the output byte-identical."""

    def test_prefix(self):
        tmp = tempfile.mkdtemp()
        try:
            make_repo(tmp)
            v = vaultkit.Vault(tmp, "personal")
            v.index()
            for note in v.notes.values():
                self.assertEqual(v.render(note, "", mode="kura"), v.render(note, "", mode="kura", prefix=""))
                self.assertEqual(v.render(note, "https://g", mode="garden"), v.render(note, "https://g", mode="garden", prefix=""))
            some = next(iter(v.notes.values()))
            html = v.link_md(some.rel[:-3], None, None, "", mode="kura", prefix="/v/work")
            self.assertIn('href="/v/work/n/', html)
        finally:
            shutil.rmtree(tmp)


class MirrorTest(unittest.TestCase):
    def test_clone_then_follow(self):
        tmp = tempfile.mkdtemp()
        try:
            src = os.path.join(tmp, "src")
            os.makedirs(src)
            make_repo(src)
            m = vaultkit.Mirror("file://" + src, os.path.join(tmp, "copy"))
            head, changed = m.update()
            self.assertTrue(changed and head)
            self.assertEqual(m.update(), (head, False))
            with open(os.path.join(src, "personal", "Loose.md"), "a") as f:
                f.write("more\n")
            sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "more", cwd=src)
            with open(os.path.join(tmp, "copy", "personal", "Loose.md"), "a") as f:
                f.write("local junk\n")                          # a mirror throws local edits away
            head2, changed = m.update()
            self.assertTrue(changed and head2 != head)
            with open(os.path.join(tmp, "copy", "personal", "Loose.md")) as f:
                self.assertNotIn("local junk", f.read())
        finally:
            shutil.rmtree(tmp)

    def test_borrow_shares_objects_and_sparse(self):
        tmp = tempfile.mkdtemp()
        try:
            src = os.path.join(tmp, "src")
            os.makedirs(src)
            make_repo(src)
            mirror = os.path.join(tmp, "mirror")
            vaultkit.Mirror("file://" + src, mirror).update()
            app = os.path.join(tmp, "app")
            sh("git", "clone", "-q", "--no-local", src, app, cwd=tmp)
            self.assertFalse(vaultkit.borrow(app, mirror, ("personal",)))       # adopted
            self.assertTrue(vaultkit.borrow(app, mirror, ("personal",)))        # idempotent
            count = subprocess.run(["git", "count-objects", "-v"], cwd=app, check=True, capture_output=True,
                                   text=True).stdout
            self.assertIn("in-pack: 0", count)                                  # every object is the mirror's
            self.assertEqual(sorted(d for d in os.listdir(app) if os.path.isdir(os.path.join(app, d))),
                             [".git", "personal"])
            with open(os.path.join(app, "personal", "New.md"), "w") as f:
                f.write("new\n")
            sh("git", "add", "personal/New.md", cwd=app)
            sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "new", cwd=app)
            sh("git", "fsck", "--connectivity-only", cwd=app)
            with self.assertRaises(FileNotFoundError):
                vaultkit.borrow(app, os.path.join(tmp, "nowhere"))
        finally:
            shutil.rmtree(tmp)

    def test_a_failed_fetch_is_reported(self):
        """MACH-F-4: update() used to return the old HEAD as if it had synced when the fetch failed."""
        tmp = tempfile.mkdtemp()
        try:
            src = os.path.join(tmp, "src")
            os.makedirs(src)
            make_repo(src)
            m = vaultkit.Mirror("file://" + src, os.path.join(tmp, "copy"))
            head, _ = m.update()
            self.assertEqual(m.failed, "")
            os.rename(src, src + ".gone")
            self.assertEqual(m.update(), (head, False))
            self.assertIn("fetch", m.failed)
            os.rename(src + ".gone", src)
            m.update()
            self.assertEqual(m.failed, "")
            broken = vaultkit.Mirror("file://" + os.path.join(tmp, "nowhere"), os.path.join(tmp, "copy2"))
            self.assertEqual(broken.update(), ("", False))
            self.assertIn("clone", broken.failed)
        finally:
            shutil.rmtree(tmp)

    def test_credentials_in_urls_are_redacted(self):
        """KURA-9: Git.run printed argv and git's stderr as they were."""
        from vaultkit.git import redact
        self.assertEqual(redact("fatal: https://user:s3cret@forge.example/x.git and ssh://git@h/x"),
                         "fatal: https://***@forge.example/x.git and ssh://***@h/x")
        g = vaultkit.Git(tempfile.gettempdir())
        g.run("ls-remote", "https://user:s3cret@127.0.0.1:9/x.git", timeout=10)
        self.assertTrue(g.error)
        self.assertNotIn("s3cret", g.error)

    def test_auth_env_keeps_token_out_of_argv(self):
        env = vaultkit.auth_env("s3cret")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.extraHeader")
        self.assertNotIn("s3cret", env["GIT_CONFIG_VALUE_0"])   # base64'd, never plain
        self.assertEqual(vaultkit.auth_env(""), {})

    def test_the_token_is_for_the_remotes_own_address(self):
        from vaultkit.git import origin
        for url, want in (("https://Forge.example/o/r.git", "https://forge.example"), ("http://u:p@[::1]:3000/r", "http://[::1]:3000"),
                          ("ssh://git@forge.example/r", ""), ("git@forge.example:o/r", ""), ("../r.git", ""), ("https://[bad", ""),
                          ("https://h:99999/", ""), ("", "")):
            self.assertEqual(origin(url), want, url)
        env = vaultkit.auth_env("s3cret", url="https://forge.example:3000/o/r.git")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.https://forge.example:3000/.extraHeader")
        self.assertEqual((env["GIT_CONFIG_KEY_1"], env["GIT_CONFIG_VALUE_1"]), ("http.followRedirects", "false"))
        self.assertEqual(vaultkit.auth_env("s3cret", url="ssh://git@forge.example/r"), {})

    def test_the_token_never_follows_a_redirect(self):
        import base64
        import http.server
        import threading
        seen, there = [], []

        class Elsewhere(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                there.append(self.headers.get("Authorization"))
                self.send_error(404)
            do_POST = do_GET

            def log_message(self, *args):
                pass

        class Forge(Elsewhere):
            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:%d%s" % (other.server_port, self.path))
                self.send_header("Content-Length", "0")
                self.end_headers()
        other, forge = (http.server.ThreadingHTTPServer(("127.0.0.1", 0), h) for h in (Elsewhere, Forge))
        try:
            for s in (other, forge):
                threading.Thread(target=s.serve_forever, daemon=True).start()
            with tempfile.TemporaryDirectory() as tmp:
                m = vaultkit.Mirror("http://127.0.0.1:%d/o/r.git" % forge.server_port, os.path.join(tmp, "m"), token="s3cret")
                self.assertEqual(m.update(), ("", False))
                self.assertTrue(m.failed)
                self.assertNotIn("s3cret", m.failed)
            self.assertEqual(there, [])
            self.assertIn("Basic " + base64.b64encode(b"token:s3cret").decode(), seen)
        finally:
            for s in (other, forge):
                s.shutdown()
                s.server_close()


class SymlinkTest(unittest.TestCase):
    """KURA-2 (sweep 2026-10): a symlink committed to the vault is never followed: not read as a note, not indexed as an
    image, not written through, and not even checked out by a Mirror or a GitSync clone."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.secret = os.path.join(self.tmp, "secret.txt")
        with open(self.secret, "w") as f:
            f.write("TOKEN-OUTSIDE-THE-VAULT\n")
        self.src = os.path.join(self.tmp, "src")
        os.makedirs(self.src)
        make_repo(self.src)
        base = os.path.join(self.src, "personal")
        os.symlink(self.secret, os.path.join(base, "leak.md"))
        os.symlink(self.secret, os.path.join(base, "Attachments", "leak.png"))
        os.makedirs(os.path.join(self.tmp, "outside"))
        with open(os.path.join(self.tmp, "outside", "Far.md"), "w") as f:
            f.write("TOKEN-OUTSIDE-THE-VAULT\n")
        os.symlink(os.path.join(self.tmp, "outside"), os.path.join(base, "Linked"))
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A", cwd=self.src)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "links", cwd=self.src)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_read_notes_and_index_skip_links(self):
        rels = [r for r, _, _ in vaultkit.read_notes(os.path.join(self.src, "personal"))]
        self.assertNotIn("leak.md", rels)
        self.assertFalse([r for r in rels if r.startswith("Linked")])
        self.assertIn("Loose.md", rels)
        v = vaultkit.Vault(self.src, "personal")
        v.revision = "r"
        v.index()
        self.assertNotIn("leak.png", v.assets)
        self.assertIn("pic.png", v.assets)
        self.assertIsNone(v.asset_path("Attachments/leak.png"))
        self.assertIsNone(vaultkit.read_file(os.path.join(self.src, "personal", "leak.md")))
        self.assertIn("Widget", vaultkit.read_file(os.path.join(self.src, "personal", "Projects", "Widget.md")))

    def test_safe_path_refuses_links_and_escapes(self):
        root = os.path.join(self.src, "personal")
        self.assertEqual(vaultkit.safe_path(root, "Inbox/New.md"), os.path.join(os.path.realpath(root), "Inbox", "New.md"))
        for bad in ("leak.md", "Linked/Far.md", "Linked/New.md", "../x.md", "a/../../x.md", "/etc/passwd", "", "a//b.md",
                    "a/\0.md"):
            with self.assertRaises(ValueError, msg=bad):
                vaultkit.safe_path(root, bad)

    def test_mirror_never_checks_out_links(self):
        copy = os.path.join(self.tmp, "copy")
        vaultkit.Mirror("file://" + self.src, copy).update()
        self.assertFalse(os.path.islink(os.path.join(copy, "personal", "leak.md")))
        with open(os.path.join(copy, "personal", "leak.md")) as f:
            self.assertNotIn("TOKEN", f.read())                    # the link's target name, not the file
        texts = [t for _, _, t in vaultkit.read_notes(os.path.join(copy, "personal"))]
        self.assertFalse([t for t in texts if "TOKEN-OUTSIDE" in t])

    def test_an_existing_clone_with_links_is_switched_over(self):
        copy = os.path.join(self.tmp, "old")
        sh("git", "-c", "core.symlinks=true", "clone", "-q", self.src, copy, cwd=self.tmp)     # made before v0.22
        self.assertTrue(os.path.islink(os.path.join(copy, "personal", "leak.md")))
        vaultkit.Mirror("file://" + self.src, copy).update()
        self.assertFalse(os.path.islink(os.path.join(copy, "personal", "leak.md")))
        self.assertFalse(os.path.islink(os.path.join(copy, "personal", "Linked")))

    def test_gitsync_clone_drops_links_and_replay_never_writes_through_one(self):
        remote = os.path.join(self.tmp, "remote.git")
        sh("git", "clone", "-q", "--bare", self.src, remote, cwd=self.tmp)
        ours = os.path.join(self.tmp, "ours")
        sh("git", "-c", "core.symlinks=true", "clone", "-q", remote, ours, cwd=self.tmp)
        sync = vaultkit.GitSync(ours, ("t", "t@t"), ["personal"])
        self.assertTrue(sync.pull())
        self.assertFalse(os.path.islink(os.path.join(ours, "personal", "leak.md")))
        with open(self.secret) as f:
            self.assertEqual(f.read(), "TOKEN-OUTSIDE-THE-VAULT\n")


class MarkdownFloorTest(unittest.TestCase):
    """markdown 3.7-3.10 on Python 3.13 ran out of memory (2 GB+, 30-45 s) on a real note with two unclosed `<!--` in
    separate paragraphs. vaultkit refuses those versions, and such a note renders within a small bound."""

    def test_versions(self):
        from vaultkit.vault import markdown_ok
        for good in ("3.11", "3.11.1", "3.12", "4.0"):
            self.assertTrue(markdown_ok(good), good)
        for bad in ("3.7", "3.8.2", "3.10.2", "", None, "x"):
            self.assertFalse(markdown_ok(bad), bad)

    def test_an_old_version_is_named_before_anything_is_imported_from_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "markdown.py"), "w") as f:
                f.write("__version__ = '3.7'\n")
            r = subprocess.run([sys.executable, "-c", "import sys; sys.path[:0] = sys.argv[1:]; import vaultkit", tmp, ROOT],
                               capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("vaultkit needs Python-Markdown 3.11 or later, found 3.7", r.stderr)

    # What a later Markdown could change, done to the one that is installed.
    LATER = """import re, sys, markdown, markdown.core as core, markdown.inlinepatterns as inline
from xml.etree.ElementTree import Element
def renamed(build, old, new=None):
    def built(md, **kw):
        registry = build(md, **kw)
        for name in old:
            if name in registry:
                item = registry[name]
                registry.deregister(name)
                registry.register(new or item, "later_" + name, 20 if new is None else 60)
        return registry
    return built
class Later(inline.InlineProcessor):
    def handleMatch(self, m, data):
        el = Element("em")
        el.text = m.group(1)
        return el, m.start(0), m.end(0)
%s
sys.path.insert(0, sys.argv[1])
from vaultkit.limits import Budget, TooLarge, convert
print(convert("*a* [b](c) `d`"))
try:
    print(len(convert(sys.argv[2] * 2000, Budget(100000))))
except TooLarge:
    print("too large")
"""

    def with_later(self, change, text="[a]("):
        return subprocess.run([sys.executable, "-c", self.LATER % change, ROOT, text], capture_output=True, text=True, timeout=60)

    def test_a_renamed_pattern_stops_nothing(self):
        r = self.with_later("for name in [n for n in vars(inline) if 'EM_STRONG' in n or 'STRONG_EM' in n]: delattr(inline, name)")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, '<p><em>a</em> <a href="c">b</a> <code>d</code></p>\ntoo large\n')
        self.assertEqual(r.stderr, "")

    def test_an_unknown_pattern_is_counted_from_outside_and_said(self):
        r = self.with_later("core.build_inlinepatterns = renamed(core.build_inlinepatterns, ['em_strong', 'em_strong2'], "
                            "Later(r'[*]([^*]+)[*]'))", "*a* ")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, '<p><em>a</em> <a href="c">b</a> <code>d</code></p>\ntoo large\n')
        self.assertIn("vaultkit counts the work of Later only roughly", r.stderr)

    def test_no_limit_no_import(self):
        for change in ("core.build_preprocessors = renamed(core.build_preprocessors, ['html_block'])",
                       "import markdown.htmlparser; del markdown.htmlparser.HTMLExtractor",
                       "del inline.InlineProcessor.handleMatch; inline.InlineProcessor.handle = None; "
                       "core.build_inlinepatterns = renamed(core.build_inlinepatterns, ['em_strong'], type('Odd', (), {})())",
                       "import markdown.blockparser as b; b.BlockParser.parseChunk = lambda *a: None"):
            with self.subTest(change):
                r = self.with_later(change)
                self.assertNotEqual(r.returncode, 0)
                last = r.stderr.strip().splitlines()[-1]
                self.assertIn("ImportError: vaultkit can't limit the work one note takes with Python-Markdown", last)
                self.assertIn("It is tested with 3.11 to 3.", last)

    def test_unclosed_comments_render_within_bounds(self):
        script = ("import resource, sys; resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30)); "
                  "sys.path.insert(0, sys.argv[1]); import vaultkit; "
                  "v = vaultkit.Vault(sys.argv[2]); v.revision = 'r'; "
                  "n = vaultkit.Note('a.md', {}, sys.stdin.read()); v.index(); print(len(v.render(n, '', mode='all')))")
        text = "".join("Para %d: a `<!--` here and <!-- there, `/home/` too.\n\n" % i for i in range(40))
        tmp = tempfile.mkdtemp()
        try:
            r = subprocess.run([sys.executable, "-c", script, ROOT, tmp], input=text, capture_output=True, text=True,
                               timeout=30)
        finally:
            shutil.rmtree(tmp)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        self.assertGreater(int(r.stdout.split()[-1]), 1000)


class TendedNamesTest(unittest.TestCase):
    def test_non_ascii_names_keep_their_dates(self):
        """KURA-5 (sweep 2026-10): git quoted non-ASCII paths, so these notes had no date."""
        tmp = tempfile.mkdtemp()
        try:
            make_repo(tmp)
            for name in ("町家.md", "café notes.md"):
                with open(os.path.join(tmp, "personal", name), "w") as f:
                    f.write("---\ntitle: x\n---\nx\n")
            sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A", cwd=tmp)
            sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "names", "--date",
               "2026-02-03T00:00:00", cwd=tmp)
            v = vaultkit.Vault(tmp, "personal")
            v.revision = "r"
            v.index()
            self.assertEqual(v.tended.get("町家.md"), v.tended.get("café notes.md"))
            self.assertTrue(v.tended.get("町家.md"))
        finally:
            shutil.rmtree(tmp)


class YamlBombTest(unittest.TestCase):
    """LEAD-4 (sweep 2026-10): YAML aliases in frontmatter could expand a 450-byte note into a 5 GB title."""

    BOMB = ("---\na: &a [x, x, x, x, x, x, x, x, x, x]\nb: &b [*a, *a, *a, *a, *a, *a, *a, *a, *a, *a]\n"
            "c: &c [*b, *b, *b, *b, *b, *b, *b, *b, *b, *b]\nd: &d [*c, *c, *c, *c, *c, *c, *c, *c, *c, *c]\n"
            "e: &e [*d, *d, *d, *d, *d, *d, *d, *d, *d, *d]\nf: &f [*e, *e, *e, *e, *e, *e, *e, *e, *e, *e]\n"
            "title: *f\n---\nbody\n")

    def test_aliases_are_refused(self):
        self.assertIsNone(vaultkit.note_front(self.BOMB))
        n = vaultkit.Note("bomb.md", vaultkit.note_front(self.BOMB) or {}, self.BOMB)
        self.assertEqual(n.title, "bomb")                          # read as a note without frontmatter
        with self.assertRaises(vaultkit.EditError):
            vaultkit.edit_front(self.BOMB, {"growth": "evergreen"})

    def test_anchors_alone_and_ordinary_notes_still_load(self):
        self.assertEqual(vaultkit.note_front("---\ntitle: &t A\ntags: [x]\n---\n"), {"title": "A", "tags": ["x"]})
        self.assertEqual(vaultkit.note_front("---\ntitle: A\n---\n"), {"title": "A"})

    def test_oversized_frontmatter_is_not_parsed(self):
        from vaultkit.front import MAX_FRONT
        big = "---\ntitle: A\nsummary: %s\n---\n" % ("x" * MAX_FRONT)
        self.assertIsNone(vaultkit.note_front(big))


class BadFrontmatterTest(unittest.TestCase):
    """v0.44: PyYAML raises more than YAMLError for a value it can't build. note_front says None for all of them, and
    one bad note never stops the vault from being read or indexed."""

    BAD = {"a day that doesn't exist": "created: 2024-02-30", "a month that doesn't exist": "created: 2026-13-45",
           "an hour that doesn't exist": "at: 2024-01-01 25:00:00", "a time zone that doesn't exist":
           "at: 2024-01-01 00:00:00+99:00", "a hex number without digits": "x: 0x_", "a binary one": "x: 0b_",
           "a word tagged as a number": "x: !!int abc", "as a float": "x: !!float abc", "as a time": "x: !!timestamp abc",
           "as a boolean": "x: !!bool abc", "a very long number": "n: " + "9" * 5000,
           "a very long hex title": "title: 0x" + "f" * 5000, "a number past the limit": "n: %d" % (1 << 1024),
           "half a surrogate pair": 'title: "x\\ud800"', "the same in a key": '"\\ud800": x',
           "the same in a tag": 'tags: [a, "\\udfff"]', "nested lists": "x: " + "[" * 1000 + "]" * 1000,
           "many more": "x: " + "[" * 20000, "nested maps": "x: " + "{a: " * 40 + "1" + "}" * 40,
           "nested block lists": "x:\n" + "- " * 500 + "a"}

    def each_loader(self):
        from unittest import mock
        from vaultkit import front
        yield "default"
        with mock.patch.object(front, "_C", False):
            yield "python"

    def test_note_front_is_none(self):
        for loader in self.each_loader():
            for what, text in self.BAD.items():
                with self.subTest(what, loader=loader):
                    self.assertIsNone(vaultkit.note_front("---\n%s\n---\nhi\n" % text))
                    self.assertTrue(vaultkit.front.broken_front("---\n%s\n---\nhi\n" % text))

    def test_good_values_are_as_before(self):
        import datetime
        good = {"d: 2024-02-29": datetime.date(2024, 2, 29), "d: 2024-01-01 23:00:00": datetime.datetime(2024, 1, 1, 23),
                "d: %d" % (1 << 1000): 1 << 1000, "d: 1:30": 90,
                'd: "\\U0001F3EE 町家"': "\U0001F3EE 町家", "d: [[A]]": [["A"]],
                "d: " + "[" * 20 + "]" * 20: eval("[" * 20 + "]" * 20)}
        for loader in self.each_loader():
            for text, want in good.items():
                with self.subTest(text[:40], loader=loader):
                    self.assertEqual(vaultkit.note_front("---\n%s\n---\n" % text), {"d": want})

    def test_what_is_not_frontmatter_is_not_broken(self):
        for text in ("no block", "---\n\n---\nempty\n", "---\njust words\n---\n", "---\ntitle: A\n---\n"):
            self.assertFalse(vaultkit.front.broken_front(text), text)

    def index(self, v):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            v.index()
        return out.getvalue()

    def test_the_rest_of_the_vault_is_indexed(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(tmp)
            good = vaultkit.Vault(tmp, "personal")
            good.index()
            self.assertEqual(good.skipped, {})
            for i, text in enumerate(self.BAD.values()):
                with open(os.path.join(tmp, "personal", "Bad %02d.md" % i), "w") as f:
                    f.write("---\n%s\n---\nSee [[Widget]].\n" % text)
            v = vaultkit.Vault(tmp, "personal")
            log = self.index(v)
            self.assertEqual(set(v.notes) - set(good.notes), {"Bad %02d.md" % i for i in range(len(self.BAD))})
            self.assertEqual([r for r in v.notes if not r.startswith("Bad")], list(good.notes))
            self.assertEqual(v.notes["Bad 11.md"].title, "Bad 11")            # a note without frontmatter, as before
            self.assertIn("Bad 11.md", v.backlinks["Projects/Widget.md"])
            self.assertEqual(set(v.skipped), {"Bad %02d.md" % i for i in range(len(self.BAD))})
            self.assertEqual(log.count("vault: Bad 03.md: its frontmatter can't be read"), 1)
            v.revision = "2"
            self.assertEqual(self.index(v), "")                              # said once, still listed
            self.assertEqual(len(v.skipped), len(self.BAD))
            for i in range(len(self.BAD)):
                os.unlink(os.path.join(tmp, "personal", "Bad %02d.md" % i))
            v.revision = "3"
            v.index()
            self.assertEqual(v.skipped, {})

    def test_a_note_that_fails_any_other_way_is_left_out(self):
        from unittest import mock
        from vaultkit import notes, vault
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(tmp)
            real_note, real_front = vault.Note, notes.note_front

            def note(rel, fm, text):
                if rel == "Loose.md":
                    raise KeyError("made up")
                return real_note(rel, fm, text)

            def front(text):
                if "machine/router" in text:
                    raise RecursionError("made up")
                return real_front(text)
            v = vaultkit.Vault(tmp, "personal")
            with mock.patch.object(vault, "Note", note), mock.patch.object(notes, "note_front", front):
                log = self.index(v)
            self.assertEqual(sorted(v.notes), ["Projects/Widget.md", "Repos/widget.git.md"])
            self.assertEqual(v.skipped, {"Loose.md": "left out: it can't be indexed (KeyError)",
                                         "Systems/router.md": "left out: it can't be read (RecursionError)"})
            self.assertEqual(sorted(log.splitlines()), ["vault: %s: %s" % x for x in sorted(v.skipped.items())])


class FastYamlTest(unittest.TestCase):
    """v0.28: frontmatter goes through LibYAML (PyYAML's C parser) when it's there, with the alias guard on the composed
    node graph; the result must be exactly what the pure-Python loader gives."""

    CASES = ["title: A", "a: &a 1\nb: 2", "tags: [x, y]", "d: 2026-10-08", "t: 2026-10-08T10:00:00", "n: 0o17",
             "n: 017", "b: yes", "b: on", "x: ~", "s: '[[Note]]'", "list:\n  - [[A]]", "k: 1e3", "k: 0x1F", "k: 1_000",
             "u: \"\\u00e9\"", "dup: 1\ndup: 2", "k: |\n  multi\n  line", "k: >\n  folded", "? complex\n: value",
             "k: [a, {b: c}]", "e: 町家", "k: 12:30", "k: 2026-1-8", "k: NaN", "k: .inf", "- a\n- b", "", "plain"]

    def corpus(self):
        out = list(self.CASES)
        for rel, fm, text in vaultkit.read_notes(os.path.join(ROOT, "sample-vault")):
            m = vaultkit.front.FRONT_RE.match(text)
            if m:
                out.append(m.group(1))
        return out

    def test_same_result_as_the_python_loader(self):
        from vaultkit import front
        import yaml
        if not front._C:
            self.skipTest("this PyYAML has no LibYAML")
        for text in self.corpus():
            try:
                want = front._load_py(text)
            except yaml.YAMLError:
                want = "error"
            try:
                got = front.load_yaml(text)
            except yaml.YAMLError:
                got = "error"
            self.assertEqual(got, want, text)

    def test_aliases_are_refused_by_the_c_loader_too(self):
        from vaultkit import front
        import yaml
        if not front._C:
            self.skipTest("this PyYAML has no LibYAML")
        with self.assertRaises(yaml.YAMLError):
            front._load_c(YamlBombTest.BOMB.split("---\n")[1])
        with self.assertRaises(yaml.YAMLError):
            front._load_c("a: &a [1]\nb: *a")
        self.assertEqual(front._load_c("title: &t A\ntags: [x]"), {"title": "A", "tags": ["x"]})

    def test_without_libyaml_the_python_loader_reads_it(self):
        from vaultkit import front
        from unittest import mock
        with mock.patch.object(front, "_C", False):
            self.assertEqual(front.load_yaml("title: A\ntags: [x]"), {"title": "A", "tags": ["x"]})
            self.assertIsNone(vaultkit.note_front(YamlBombTest.BOMB))


def cpu(fn, *args):
    """Seconds of this thread's own processor time, so a busy machine doesn't count."""
    start = time.thread_time()
    fn(*args)
    return time.thread_time() - start


class LimitsTest(unittest.TestCase):
    """v0.44: no note keeps a page waiting or an index from finishing. The patterns take time in proportion to the text,
    and a render that would take too much work is a line that says so, decided by counting, not by the clock."""

    UNITS = ("[[", "[[a ", "[[a|", "[[a#", "![[", "![[a|", "![", "![](", "![a](b", "<!--", "](", "> [!a] ", "`")
    WORK = {"brackets": "[" * 20000, "link starts": "[a](" * 10000, "image starts": "![" * 10000,
            "references": "[a]: " + '"' * 20000 + " x", "tags": "<a " * 40000,
            "attributes": "<a b='" * 20001, "comments": "<!-- " * 40000, "fences": "~~~a\n" * 20000,
            "wide tables": "|a" * 600 + "\n" + "|-" * 600 + "\n" + "|\n" * 40000, "hashes": "# a" + "#" * 60000 + "a", "rules": "___\n" * 30000,
            "open tags": "<p>" * 30000 + "</b>" * 30000, "paragraphs": "a\n\n" * 300000,
            "spaces after a fence": "```" + " " * 20000, "tabs after a fence": "~~~" + "\t" * 5000 + "a\n~~~",      # v0.44.1
            "spaces, then the note": "```" + " " * 1000 + "\n" + "a" * 200000}
    # What one Python-Markdown reads quickly takes another minutes: the first three are for 3.11, the others for later ones.
    EITHER = {"backticks": "`" * 20000 + "a", "stars": "***a " * 40000, "underscores": "__a _b " * 15000,
              "growing backticks": "".join("`" * n + "a" for n in range(1, 1400)), "a run of stars": "*a " + "*" * 100000 + " ",
              "stars in stars": " **a" * 40000 + "a*b" * 40000,
              "growing stars": " *a" * 200000 + "".join("a" + "*" * k + "b" for k in range(2, 800)),
              "comments in open tags": "<b><i><u>" * 100 + "<!--a-->" * 100000}
    # The same, where a tenth of the budget would be gone before the slow part.
    EITHER_WHOLE = {"stars closed at once": "*a " * 150000 + "a" + "*" * 150000,
                    "underscores closed": "_a " * 150000 + "a_ " * 150000,
                    "stars far apart": ("a" * 200 + "*" + "a" * 200 + "**") * 2400 + "a* "}

    def patterns(self):
        from vaultkit import front, notes, sanitize, vault
        out = {n: r.sub for n, r in {"wikilink": front.WIKILINK_RE, "link": notes.LINK_RE, "embed": vault.EMBED_RE,
                                     "image": vault.MDIMG_RE, "callout": vault.CALLOUT_RE}.items()}
        out = {n: (lambda text, sub=sub: sub("", text)) for n, sub in out.items()}
        return {**out, "first paragraph": notes.first_paragraph, "clean": lambda t: sanitize.clean(t, autolink=True)}

    def test_time_grows_with_the_text_and_no_faster(self):
        for name, fn in self.patterns().items():
            for unit in self.UNITS + ("<b>x", "<b>", "https://a" + ")" * 60, "<a "):
                with self.subTest(name, unit=unit):
                    small, large = unit * (8000 // len(unit)), unit * (128000 // len(unit))
                    took = cpu(fn, large)
                    # 16 times the text: 256 times the time if it were quadratic. Short times are noise, so skip them.
                    if took > 1:
                        self.assertLess(took, 80 * min(cpu(fn, small) for _ in range(3)))

    def test_links_match_as_before(self):
        from vaultkit.front import WIKILINK_RE
        from vaultkit.notes import LINK_RE
        from vaultkit.vault import EMBED_RE, MDIMG_RE
        text = ("[[A]] [[A#H]] [[A|b]] [[A#H|b c]] [[A\\|b]] [[ [[A]] [[A|b|c]] [[A|]] [[|b]] [[]] [[A]b]] [[A#]] ![[p.png]] "
                "![[p.png|20]] ![[p.png|]] ![[A#H]] ![a](b) ![](b.png) ![a](b c) ![a]() ![a ![b](c) [[A\nB]] ![a](b!c)")
        self.assertEqual([m.groups() for m in LINK_RE.finditer(text)], [
            ("A", None, None), ("A", "#H", None), ("A", None, "b"), ("A", "#H", "b c"), ("A\\", None, "b"),
            (" [[A", None, None), ("A", None, "b|c"), ("A", "#", None), ("A\nB", None, None)])
        self.assertEqual([m.groups() for m in WIKILINK_RE.finditer("[[A#H|b]] ![[c]]")], [("A", "b"), ("c", None)])
        self.assertEqual([m.groups() for m in EMBED_RE.finditer(text)],
                         [("p.png", None), ("p.png", "20"), ("p.png", ""), ("A", None)])
        self.assertEqual([m.groups() for m in MDIMG_RE.finditer(text)],
                         [("a", "b"), ("", "b.png"), ("a ![b", "c"), ("a", "b!c")])
        long = "![a](data:image/png;base64,%s)" % ("A" * 100000)
        self.assertEqual(MDIMG_RE.sub("", long), "")

    def vault(self):
        v = vaultkit.Vault("/nonexistent")
        v.notes, v.by_name, v.assets, v._key = {}, {}, {}, v.key()
        return v

    def render(self, v, text, rel="n.md", **kw):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            html = v.render(vaultkit.Note(rel, {}, text), "", **kw)
        return html, out.getvalue()

    def test_a_note_that_takes_too_much_work_says_so(self):
        from unittest import mock
        from vaultkit import limits
        from vaultkit.limits import TOO_LARGE
        v = self.vault()
        with mock.patch.object(limits, "BUDGET", limits.BUDGET // 10):              # the counting, in a tenth of the time
            for what, text in self.WORK.items():
                with self.subTest(what):
                    html, log = self.render(v, text, what + ".md")
                    self.assertEqual(html, TOO_LARGE)
                    self.assertIn("vault: %s.md: too large to render" % what, log)
        got = []
        self.assertLess(cpu(lambda: got.append(self.render(v, self.WORK["tags"], "b.md"))), 30)      # about 2 in fact
        self.assertEqual(got[0][0], TOO_LARGE)
        html, log = self.render(v, self.WORK["brackets"], "brackets.md")
        self.assertEqual((html, log), (TOO_LARGE, ""))                              # not tried or logged again
        self.assertEqual(self.render(v, "short now", "brackets.md")[0], "<p>short now</p>")

    def test_what_only_some_versions_read_slowly(self):
        from unittest import mock
        from vaultkit import limits
        v = self.vault()
        for texts, budget in ((self.EITHER, limits.BUDGET // 10), (self.EITHER_WHOLE, limits.BUDGET)):
            for what, text in texts.items():
                with self.subTest(what), mock.patch.object(limits, "BUDGET", budget):
                    got = []
                    self.assertLess(cpu(lambda: got.append(self.render(v, text, what + ".md")[0])), 20)     # 3 at most
                    self.assertTrue(got[0] == limits.TOO_LARGE or len(got[0]) >= len(text) // 2)

    def test_a_long_paragraph_of_links(self):
        text = "[some page](https://example.com/some/page) and\n" * 2400                 # 3.11.4 alone: a minute
        got = []
        self.assertLess(cpu(lambda: got.append(self.render(self.vault(), text)[0])), 20)
        self.assertEqual(got[0].count("<a "), 2400)

    def test_the_verdict_is_the_same_every_time(self):
        from vaultkit.limits import Budget, TooLarge, convert
        text = "Some *text* with [a link](https://example.com) and `code`.\n\n- a\n- b\n\n|a|b|\n|-|-|\n|1|2|\n" * 50
        used = []
        for _ in range(2):
            b = Budget()
            convert(text, b, extensions=["tables"])
            used.append(b.left)
        self.assertEqual(used[0], used[1])
        spent = Budget().left - used[0]
        self.assertLess(spent, 12 * len(text))                                     # an ordinary note is far below it
        convert(text, Budget(spent), extensions=["tables"])
        with self.assertRaises(TooLarge):
            convert(text, Budget(spent - 1), extensions=["tables"])

    def test_the_output_is_markdowns_own(self):
        import markdown
        from vaultkit.limits import convert
        ext = {"extensions": ["tables", "fenced_code", "sane_lists", "nl2br"], "output_format": "html"}
        marks = ["*", "**", "***", "_", "__", "___", "a", " ", "b c", "\n", "\\*", "`"]
        import random
        rnd = random.Random(44)
        texts = ["".join(rnd.choice(marks) for _ in range(rnd.randrange(4, 24))) for _ in range(600)]
        html = ["<div>", "</div>", "<b>", "</b>", "<!-- a -->", "<!--", "a", "\n", "\n\n", "<hr>", "```", "~~~", "- ", "> ", "|a|b|\n",
                "|-|-|\n", "[a](b)", "[a]", "[a]: b\n", "![a](b)", "&amp;", "<a href='b'>", "</a>", "# "]
        texts += ["".join(rnd.choice(html) for _ in range(rnd.randrange(3, 16))) for _ in range(600)]
        links = ["[", "]", "[a]", "](b)", "][c]", "[c]", "![", "`", "a", " ", "\\]", "\\[", "<b>", "<!-- [ -->", "</b>", "*", "\n",
                 "\n\n[c]: d\n\n"]
        texts += ["".join(rnd.choice(links) for _ in range(rnd.randrange(4, 24))) for _ in range(600)]
        texts += [text for _, _, text in vaultkit.read_notes(os.path.join(ROOT, "sample-vault"))]
        for text in texts:
            self.assertEqual(convert(text, **ext), markdown.markdown(text, **ext), repr(text))

    def test_sizes(self):
        import contextlib
        import io
        from vaultkit import limits
        v = self.vault()
        line = "An ordinary line of text, with a [[link]] in it.\n\n"
        ordinary = line * (300_000 // len(line))                                   # more than any note written by hand
        self.assertIn("An ordinary line", self.render(v, ordinary)[0])
        html, log = self.render(v, "a" * (limits.MAX_RENDER + 1))
        self.assertEqual(html, limits.TOO_LARGE)
        self.assertIn("too large to render", log)
        with tempfile.TemporaryDirectory() as tmp:
            for name, size in (("Big.md", limits.MAX_NOTE + 1), ("Fits.md", limits.MAX_NOTE)):
                with open(os.path.join(tmp, name), "w") as f:
                    f.write("a" * size)
            skipped = {}
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual([r for r, _, _ in vaultkit.read_notes(tmp, skipped)], ["Fits.md"])
            self.assertEqual(skipped, {"Big.md": "left out: it is larger than %d bytes" % limits.MAX_NOTE})

    def test_first_paragraph_without_comments(self):
        from vaultkit.notes import no_comments
        import re
        for text in ("a <!-- b --> c", "<!---->a", "<!-->a-->b", "<!-- a", "a --> b <!-- c --> <!-- d", "<!-- <!-- a --> --> b", ""):
            self.assertEqual(no_comments(text), re.sub(r"<!--.*?-->", "", text, flags=re.S), text)


class HiddenTest(unittest.TestCase):
    """v0.44: Obsidian's %% comments %% are for the writer. They don't show anywhere, unless they are in code."""

    def test_visible(self):
        cases = {
            "a %%x%% b": "a b", "%%x%%": "", "a\n%%x%%\nb": "a\nb", "a\n\n%%\nx\n\ny\n%%\n\nb": "a\n\n\nb", "a %%x\n\ny%% b": "a b",
            "%%x%% a %%y%%": " a ", "%%x%%%%y%%z": "z", "100%% sure": "100%% sure", "a\n%% never closed\n\nb": "a\n",
            "> %%x%% a": "> a", "- %%x%%\n- b": "- \n- b", "a\r\n%%x%%\r\nb": "a\r\nb",
            # in code it is text
            "`%%x%%` b": "`%%x%%` b", "``a ` %%x%%`` %%y%%": "``a ` %%x%%`` ", "```\n%%x%%\n```\n%%y%%\nz": "```\n%%x%%\n```\nz",
            "~~~mermaid\n%%{init: {}}%%\n%% note\n~~~\na": "~~~mermaid\n%%{init: {}}%%\n%% note\n~~~\na",
            "- a\n\n    ```\n    %%x%%\n    ```\n": "- a\n\n    ```\n    %%x%%\n    ```\n",
            "a\n\n    %%x%%\n\n    %%y%%\n\nb": "a\n\n    %%x%%\n\n    %%y%%\n\nb", "````\n```\n%%x%%\n```\n````": "````\n```\n%%x%%\n```\n````",
            # but what only looks like code isn't
            "```\n%%x%%": "```\n", "a ` b %%x%%\n\n` c": "a ` b \n\n` c", "\\`%%x%%`": "\\``", "- a ` b\n- %%x%% ` c": "- a ` b\n- ` c",
            "- a\n\n    b %%x%%": "- a\n\n    b ",
            # a comment that starts in an indented block and closes after it, over several lines
            "\t%%\nx\n%%\na": "a", "    %% y\n\nx\n%%\na": "a", "a\n\n    b\n    %% y\n\nx\n%%\nc": "a\n\n    b\nc", "\tb %%\nx\n%% c": "\tb c",
            "    %%x%%\n    %%\ny\n%%\na": "    %%x%%\na", "    %%\nx\n%%\n%%y%%\na": "a", "    a %% b\n\nc": "    a %% b\n\nc",
            "  \n    a %%x%%": "  \n    a ", "\n    %%x%%": "\n    %%x%%", "\r\n    %%x%%": "\r\n    %%x%%",
            # its %% could be code too, and the next one a comment's start: both are hidden
            "    %% tex\n\na %%x%%b": "    b", "    %% tex\n\na\n\n%%\nx\n%%\nb": "b",
            # on a fence's opening line: hidden, and what the line still opens stays code
            "~~~*%% x %%\na\n~~~": "~~~*\na\n~~~", "~~~ %%x%%\n%%a%%\n~~~\n%%y%%": "~~~ \n%%a%%\n~~~\n", "```sh %%x%% %%y%%\n%% a\n```": "```sh \n%% a\n```",
            "~~~sh %%\nx\n%%\n%%a%%\n~~~": "~~~sh \n%%a%%\n~~~", "~~~a b %%x%%\n%%y%%\n~~~\n": "~~~a b \n~~~\n", "~~~a 5%%\nb\n~~~": "~~~a 5%%\nb\n~~~",
            # code in a comment is part of the comment
            "%% `a %% b`": " b`", "%%\n```\nx\n%%\n\n```\n%%y%%\n```": "\n```\n%%y%%\n```", "<!-- 5%% --> a %%x%%": "<!-- 5%% --> a "}
        for text, want in cases.items():
            with self.subTest(text):
                self.assertEqual(vaultkit.visible(text), want)

    def test_pages_descriptions_and_backlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(tmp)
            with open(os.path.join(tmp, "personal", "Hidden.md"), "w") as f:
                f.write("---\ntitle: Hidden\n---\n%% [[Widget]] is private %%\n\nThe plain text %%but not this%% of the note, see [[router]].\n\n"
                        "%%\nnor this\n\n- or this\n%%\n\n`%%this%%` is code.\n\n```\n%% and this\n```\n")
            v = vaultkit.Vault(tmp, "personal")
            v.index()
            n = v.notes["Hidden.md"]
            for kw in ({"mode": "garden"}, {"mode": "all"}, {"retro": True}):
                html = v.render(n, "", **kw)
                for word in ("private", "but not this", "nor this", "or this", "Widget"):
                    self.assertNotIn(word, html)
                self.assertIn("<code>%%this%%</code>", html)
                self.assertIn("%% and this", html)
            self.assertEqual(n.description, "The plain text of the note, see router.")
            self.assertEqual(n.links, {"Systems/router.md"})
            self.assertNotIn("Hidden.md", v.backlinks.get("Projects/Widget.md", ()))

    def test_time_grows_with_the_text_and_no_faster(self):
        for unit in ("%%", "%% a\n", "`", "``a` ", "```\n", "~~~a\n", "````\n```\n", "<!--", "\\`", "\n\n    a\n", "- a\n", "> ",
                     "\n\n    %%\nx", "\n\n    %%a%%\n", "\n\n    a\n%%", "~~~%%a%%\n", "~~~%%\n", "~~~ %%a%%", "```%%\n%%\n"):
            with self.subTest(unit):
                self.assertLess(cpu(vaultkit.visible, unit * (200000 // len(unit))), 10)               # about 0.1 in fact
        self.assertLess(cpu(vaultkit.visible, "~~~%%a%%" + " " * 100000 + "?\n~~~"), 10)


class LogNameTest(unittest.TestCase):
    """v0.44.1: a file's name can't make a log line of its own."""

    def test_a_line_break_in_a_name(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "a\nvault: x\x1b[2J.md"), "w", encoding="utf-8") as f:
                f.write("---\n: [\n---\ntext\n")
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                vaultkit.read_notes(root)
        self.assertEqual(said.getvalue().count("\n"), 1, said.getvalue())
        self.assertIn(r"vault: a\nvault: x\x1b[2J.md: ", said.getvalue())
        self.assertEqual(vaultkit.notes.for_log("Caf\u00e9 \u65e5\u672c.md"), "Caf\u00e9 \u65e5\u672c.md")


class LinksInCodeTest(unittest.TestCase):
    """v0.44: what is written in code shows as it is written, and a link there is no link."""

    def test_sub_outside_code(self):
        from vaultkit.notes import LINK_RE
        for text, want in {
                "[[a]] `[[b]]` [[c]]": "<a> `[[b]]` <c>", "```\n[[a]]\n```\n[[b]]": "```\n[[a]]\n```\n<b>", "a\n\n    [[b]]\n\n[[c]]": "a\n\n    [[b]]\n\n<c>",
                "[[a|`x`]] [[b|c `d` e]]": "<a> <b>", "[[a|`x]] y` [[b]]": "[[a|`x]] y` <b>", "`[[a` ]] [[b]]": "`[[a` ]] <b>",
                "``[[a]] ` `` [[b]]": "``[[a]] ` `` <b>", "- x\n    [[a]]": "- x\n    <a>", "`unclosed [[a]]": "`unclosed <a>", "": "", "none": "none"}.items():
            with self.subTest(text):
                self.assertEqual(vaultkit.sub_outside_code(LINK_RE, lambda m: "<%s>" % m.group(1), text), want)

    def test_pages_and_backlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(tmp)
            with open(os.path.join(tmp, "personal", "Code.md"), "w") as f:
                f.write("Write `[[Widget]]` to link, as in [[router|the `router`]].\n\n```sh\nif [[ -f x ]]; then echo [[Widget]]; fi\n"
                        "> [!note] kept\n![[pic.png]] ![p](gone.png)\n```\n\n```mermaid\ngraph TD\n  A[[Widget]] --> B\n```\n\n"
                        "> [!tip] Use `x\n> y` here\n\n![[pic.png]]\n")
            v = vaultkit.Vault(tmp, "personal")
            v.index()
            n = v.notes["Code.md"]
            html = v.render(n, "", mode="all")
            for kept in ("<code>[[Widget]]</code>", "if [[ -f x ]]; then echo [[Widget]]; fi", "&gt; [!note] kept", "![[pic.png]] ![p](gone.png)",
                         "A[[Widget]] --&gt; B", '<a class="wikilink" href="/n/Systems/router">the <code>router</code></a>', "<strong>Tip:</strong>",
                         '<img src="/a/Attachments/pic.png"'):
                self.assertIn(kept, html)
            self.assertNotIn("&lt;a class", html)
            self.assertEqual(n.links, {"Systems/router.md"})
            self.assertNotIn("Code.md", v.backlinks.get("Projects/Widget.md", ()))
            self.assertEqual(n.description, "Write [[Widget]] to link, as in the router.")

    def test_time_grows_with_the_text_and_no_faster(self):
        from vaultkit.notes import LINK_RE
        for unit in ("`[[a]]` ", "[[a|`b]] ", "[[a]]", "[[a|`b`]]", "[[`a` ", "```\n[[a]]\n```\n", "\n\n    [[a]]\n"):
            with self.subTest(unit):
                self.assertLess(cpu(vaultkit.sub_outside_code, LINK_RE, lambda m: "x", unit * (200000 // len(unit))), 10)


class MigrationNamesTest(unittest.TestCase):
    """Legacy and current field names are both read (docs/frontmatter.md); the current ones win."""

    def test_created_and_status(self):
        from vaultkit.notes import created_of, note_status, stage_of
        self.assertEqual(created_of({"date": "2026-01-02"}), "2026-01-02")
        self.assertEqual(created_of({"created": "2026-03-04", "date": "2026-01-02"}), "2026-03-04")
        self.assertEqual(note_status({"tags": ["status/draft"]}), "draft")
        self.assertEqual(note_status({"status": "active", "tags": ["status/draft"]}), "active")
        self.assertEqual(note_status({"board": "wip", "tags": ["status/active"]}), "wip")
        self.assertEqual(note_status({"status": "done", "board": "wip"}), "done")
        self.assertEqual(stage_of({"status": "draft"}), "seedling")
        self.assertEqual(stage_of({"tags": ["status/draft"]}), "seedling")
        self.assertEqual(stage_of({"status": "active"}), "budding")
        self.assertEqual(stage_of({"board": "backlog", "tags": ["status/draft"]}), "seedling")   # legacy names
        self.assertEqual(stage_of({"status": "backlog"}), "seedling")                          # current names
        self.assertEqual(vaultkit.Note("a.md", {"created": "2026-05-06"}, "").planted, "2026-05-06")


class FrontmatterTest(unittest.TestCase):
    def test_edit_keeps_everything_else(self):
        text = "---\ntitle: A\ntags:\n  - topic/x\n# a comment\nnext: do it\n---\nBody [[x]]\n"
        out = vaultkit.edit_front(text, {"publish": True, "next": None, "growth": "evergreen"})
        self.assertEqual(out, "---\ntitle: A\ntags:\n  - topic/x\n# a comment\npublish: true\ngrowth: evergreen\n---\nBody [[x]]\n")
        self.assertEqual(vaultkit.edit_front(out, tags=["a/b"]).split("---")[1].count("a/b"), 1)
        with self.assertRaises(vaultkit.EditError):
            vaultkit.edit_front("no frontmatter", {"x": 1})

    def edit(self, text, scalars=None, tags=None):
        """edit_front, and what the note's frontmatter then says."""
        out = vaultkit.edit_front(text, scalars, tags)
        return out, vaultkit.note_front(out)

    def test_a_list_or_text_under_the_first_key_stays_whole(self):
        out, fm = self.edit("---\naliases:\n- Foo\n- Bar\ntitle: x\n---\nb\n", tags=["status/wip"])
        self.assertEqual(out, "---\naliases:\n- Foo\n- Bar\ntags:\n  - status/wip\ntitle: x\n---\nb\n")
        self.assertEqual(fm, {"aliases": ["Foo", "Bar"], "tags": ["status/wip"], "title": "x"})
        out, fm = self.edit("---\nsummary: |\n  one\n\n  two\ntitle: x\n---\nb\n", {"summary": "new"})
        self.assertEqual(out, "---\nsummary: new\ntitle: x\n---\nb\n")
        out, fm = self.edit("---\ntitle: x\nsummary: |\n  one\n\n  two\n---\nb\n", {"publish": True})
        self.assertEqual(out, "---\ntitle: x\nsummary: |\n  one\n\n  two\npublish: true\n---\nb\n")

    def test_empty_frontmatter(self):
        self.assertEqual(self.edit("---\n\n---\nbody\n", {"publish": False})[0], "---\npublish: false\n---\nbody\n")
        self.assertEqual(self.edit("---\n# only this\n---\n\n---\n", tags=["a"])[0], "---\n# only this\ntags:\n  - a\n---\n\n---\n")
        out, _ = self.edit("---\npublish: true\n---\nbody\n", {"publish": None})
        self.assertEqual(out, "---\n\n---\nbody\n")
        self.assertEqual(self.edit(out, {"publish": True})[0], "---\npublish: true\n---\nbody\n")

    def test_the_same_key_however_it_is_written(self):
        for key in ('"publish": true', "'publish': true", "publish : true", "publish:   true  # yes", "publish: true\npublish: false",
                    'publish: false\n"publish": true', "? publish\n: true"):
            with self.subTest(key):
                text = "---\n%s\ntitle: x\n---\nb\n" % key
                self.assertEqual(self.edit(text, {"publish": False})[0], "---\npublish: false\ntitle: x\n---\nb\n")
                self.assertEqual(self.edit(text, {"publish": None})[0], "---\ntitle: x\n---\nb\n")
        self.assertEqual(self.edit("---\npublished: 1\nx-publish: 2\n---\n", {"publish": True})[1],
                         {"published": 1, "x-publish": 2, "publish": True})

    def test_values_and_tags_read_back_as_written(self):
        import datetime
        import math
        values = ["a\npublish: true", "2025", "yes", "null", "~", "a #b", "a: b", "- a", "[a]", "{a", "'a", '"a', "*a", "&a", "!a", "%a",
                  "@a", "`a", "|", ">", "a ", " a", "#a", "町家", "\U0001F3EE", "a\u2028b", "a\x85b", "a\x9bb", "a\tb", "\x07", "\ufeffa",
                  "a\\nb", "---", "...", "0x1F", "1_000", "1:30", "2026-02-30", "2026-13-45", "٢٠٢٦-٠١-٠١", "0x_", "=", "<<", "a\r\nb"]
        for v in values:
            with self.subTest(v):
                self.assertEqual(self.edit("---\ntitle: x\n---\nb\n", {"k": v})[1], {"title": "x", "k": v})
                self.assertEqual(self.edit("---\ntitle: x\n---\nb\n", tags=[v, "b/c"])[1], {"title": "x", "tags": [v, "b/c"]})
                self.assertEqual(self.edit("---\ntitle: x\n---\nb\n", {v: "k"})[1], {"title": "x", v: "k"})
        self.assertEqual(self.edit("---\na: 1\n---\n", tags=["type/note", "町家", "c++", "a.b_c-d"])[0],
                         "---\na: 1\ntags:\n  - type/note\n  - 町家\n  - c++\n  - a.b_c-d\n---\n")            # bare as before
        self.assertEqual(vaultkit.yaml_scalar("2026-02-28"), "2026-02-28")
        self.assertEqual(vaultkit.yaml_scalar("2026-02-30"), '"2026-02-30"')
        for v in (True, 0, -3, 1.5, 1e16, math.inf, datetime.date(2026, 1, 2), datetime.datetime(2026, 1, 2, 3, 4, 5)):
            self.assertEqual(repr(self.edit("---\na: 1\n---\n", {"k": v})[1]["k"]), repr(v))

    def test_a_list_of_strings(self):
        links = ["[[Widget]]", "[[Projects/Lamp|the lamp]]"]
        out, fm = self.edit("---\ntitle: x\n---\nb\n", {"dependsOn": links, "repos": ["kura", "vault-mirror"]})
        self.assertEqual(out, '---\ntitle: x\ndependsOn:\n  - "[[Widget]]"\n  - "[[Projects/Lamp|the lamp]]"\nrepos:\n  - kura\n'
                              '  - vault-mirror\n---\nb\n')
        self.assertEqual(fm, {"title": "x", "dependsOn": links, "repos": ["kura", "vault-mirror"]})
        self.assertEqual(self.edit(out, {"dependsOn": links})[0], out)                                 # the same again: no change
        self.assertEqual(self.edit(out, {"dependsOn": [], "repos": None})[0], "---\ntitle: x\n---\nb\n")
        self.assertEqual(self.edit("---\ntitle: x\n---\nb\n", {"repos": []})[0], "---\ntitle: x\n---\nb\n")

    def test_a_list_replaces_whatever_was_there(self):
        olds = ("k: [a, b]", "k: [a, b]  # why", "k: [a,\n  b,\n\n  c]", "k:\n  - a\n  # why\n\n  - b", "k:\n- a\n# why\n\n- b", "k:\n  - a\n  # at the end",
                "k:\n  # first\n  - a", "k: a", "k:", "k: |\n  a\n\n  b", "k:\n  a: 1\n  b: [2]", '"k": [a]', "k: a\nk:\n- b", "? k\n: - a\n  - b")
        for eol in ("\n", "\r\n"):
            for old in olds:
                with self.subTest(old, eol=eol):
                    text = ("---\ntitle: x\n%s\n\n# about next\nnext: do\n---\nbody\n- k\n" % old).replace("\n", eol)
                    want = "---\ntitle: x\nk:\n  - new\n  - \"[[A]]\"\n\n# about next\nnext: do\n---\nbody\n- k\n".replace("\n", eol)
                    self.assertEqual(self.edit(text, {"k": ["new", "[[A]]"]})[0], want)
                    self.assertEqual(self.edit(text, {"k": []})[0], want.replace(('k:\n  - new\n  - "[[A]]"\n').replace("\n", eol), ""))

    def test_a_lists_items_read_back_or_are_refused(self):
        items = ["", "2025", "1.5", "yes", "null", "~", "2026-01-02", "2026-02-30", "a b", "a: b", "a #b", "- a", "a\nb: c", "a\r\nb", '"a', "'a", "[a, b]",
                 "{a", "町家", "\U0001F3EE", "a\u2028b", " a ", "---", "<<", "=", "1:30", "0x1F", "a,b", "_x", "a.b_c-d"]
        self.assertEqual(self.edit("---\na: 1\n---\nb\n", {"k": items})[1], {"a": 1, "k": items})
        for item in items:
            with self.subTest(item):
                self.assertEqual(self.edit("---\na: 1\n---\nb\n", {"k": [item]})[1], {"a": 1, "k": [item]})
        for bad in (1, 1.5, True, None, ["a"], {"a": 1}, b"a", "\ud800"):
            with self.subTest(bad), self.assertRaises(vaultkit.EditError) as caught:
                vaultkit.edit_front("---\na: 1\n---\nb\n", {"k": ["ok", bad]})
            self.assertEqual(caught.exception.status, 422)

    def test_crlf_and_the_body_stay(self):
        body = "\r\nBody\r\nwith both\nand ---\r\n---\r\nend"
        text = "---\r\ntitle: x\r\naliases:\r\n- a\r\nnext: do\r\n---\r\n" + body
        out, _ = self.edit(text, {"next": None, "growth": "budding"}, ["t"])
        self.assertEqual(out, "---\r\ntitle: x\r\ntags:\r\n  - t\r\naliases:\r\n- a\r\ngrowth: budding\r\n---\r\n" + body)
        self.assertEqual(self.edit("---\r\n\r\n---\r\n" + body, {"a": 1})[0], "---\r\na: 1\r\n---\r\n" + body)
        self.assertEqual(self.edit("---\r\na: 1\r\n---\r\n" + body, {"a": None})[0], "---\r\n\r\n---\r\n" + body)

    def test_what_cannot_be_edited_safely_is_refused(self):
        for text in ("---\n{title: x}\n---\n", "---\n- a\n---\n", "---\nwords\n---\n", "---\na: [\n---\n", "---\na: 1\n...\n---\n",
                     "---\nd: 2026-02-30\n---\n"):
            with self.subTest(text), self.assertRaises(vaultkit.EditError):
                vaultkit.edit_front(text, {"publish": True}, ["a"])
        for value in ("\ud800", "x" * 70000, 1 << 2000):
            with self.assertRaises(vaultkit.EditError):
                vaultkit.edit_front("---\na: 1\n---\n", {"publish": value})

    def test_key_extent_for_an_app_that_edits_the_lines_itself(self):
        from vaultkit.frontmatter import key_extent
        lines = "title: x\ntags:\n- a\n\n- b\n# note\ns: |\n  one\n\n  two\n\"q\": 1\ntitle: y".split("\n")
        self.assertEqual([key_extent(lines, k) for k in ("title", "tags", "s", "q", "gone", "a")],
                         [(0, 1), (1, 5), (6, 10), (10, 11), None, None])
        self.assertIsNone(key_extent([], "a"))
        for bad in (["{a: 1}"], ["a: ["], ["- a"]):
            with self.assertRaises(vaultkit.EditError):
                key_extent(bad, "a")

    def test_any_edit_changes_its_own_key_only_or_is_refused(self):
        import random
        rnd = random.Random(5)
        parts = ["a: 1", "publish: true", '"publish": no', "tags: [x, y]", "tags:\n- x\n- y", "tags:\n  - x\n\n  - y", "tags: x, y",
                 "s: |\n  one\n\n  # two", "s: >-\n  one\n   two\n", "q: \"one\n# two\"", "q: 'one\n\n  two'", "p: one\n  two", "# note",
                 "", "  # indented note", "m:\n  publish: 1\n  tags: [z]", "f: {publish: 1,\n  b: 2}", "e:", "l:\n- a: 1\n  b: 2\n# in\n- c",
                 "? k\n: v", "&x n: &y 1", "町: 家", "d: 2026-01-02"]
        edited = 0
        for _ in range(1500):
            eol = rnd.choice(("\n", "\r\n"))
            text = ("---\n%s\n---\nbody\n---\n" % "\n".join(rnd.choice(parts) for _ in range(rnd.randrange(1, 6)))).replace("\n", eol)
            before = vaultkit.note_front(text)
            scalars, tags = rnd.choice(({"publish": False}, {"s": "new"}, {"q": None}, {"l": None, "z": "2"}, {"l": ["[[a]]", "2"]}, {})), rnd.choice((None, ["n", "yes"]))
            try:
                out = vaultkit.edit_front(text, scalars, tags)
            except vaultkit.EditError:
                self.assertIsNone(before, repr(text))                               # only what can't be read, or is empty
                continue
            edited += 1
            after = vaultkit.note_front(out) or {}
            want = {k: v for k, v in (before or {}).items() if k not in scalars and (tags is None or k != "tags")}
            got = {k: v for k, v in after.items() if k not in scalars and (tags is None or k != "tags")}
            strip = lambda d: {k: v.rstrip("\n") if isinstance(v, str) else v for k, v in d.items()}        # noqa: E731
            self.assertEqual(strip(got), strip(want), repr(text))
            self.assertEqual({k: v for k, v in after.items() if k in scalars}, {k: v for k, v in scalars.items() if v is not None})
            if tags is not None:
                self.assertEqual(after["tags"], tags)
            self.assertTrue(out.endswith(eol + "---" + eol + "body" + eol + "---" + eol))
        self.assertGreater(edited, 1200)

    def test_merge_keeps_odd_tags(self):
        base = '---\ntitle: x\ntags:\n  - "a\\npublish: true"\n  - status/ready\n---\nb\n'
        m = vaultkit.merge_note(base, base.replace("status/ready", "status/wip"), base.replace("title: x", "title: y"))
        self.assertEqual(vaultkit.note_front(m), {"title": "y", "tags": ["a\npublish: true", "status/wip"]})

    def test_merge_note(self):
        base = "---\ntitle: A\ngrowth: seedling\n---\nbody\n"
        ours = "---\ntitle: A\ngrowth: budding\n---\nbody\n"
        theirs = "---\ntitle: A\ngrowth: seedling\nsummary: new\n---\nnew body\n"
        m = vaultkit.merge_note(base, ours, theirs)
        self.assertIn("growth: budding", m)
        self.assertIn("summary: new", m)
        self.assertTrue(m.endswith("new body\n"))


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


class OddNamesTest(unittest.TestCase):
    """v0.44: a file whose name isn't UTF-8 is left out and listed; everything else, dates included, is indexed."""

    def test_a_name_that_is_not_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(tmp)
            base = os.fsencode(os.path.join(tmp, "personal"))
            try:
                for name in (b"caf\xe9.md", b"caf\xe9.png"):
                    with open(os.path.join(base, name), "wb") as f:
                        f.write(b"[[Widget]]\n")
            except OSError:
                self.skipTest("this file system takes UTF-8 names only")
            with open(os.path.join(tmp, "personal", "caf\u00e9 two.md"), "w", encoding="utf-8") as f:
                f.write("fine\n")
            git(tmp, "add", "-A")
            git(tmp, "commit", "-qm", "names", "--date", "2026-03-04T00:00:00")
            v = vaultkit.Vault(tmp, "personal")
            v.index()
            self.assertIn("Projects/Widget.md", v.notes)
            self.assertIn("caf\u00e9 two.md", v.notes)
            self.assertTrue(v.tended["caf\u00e9 two.md"])
            self.assertEqual(sorted(v.skipped), ["caf\\xe9.md", "caf\\xe9.png"])
            for known in (v.notes, v.tended, v.assets, v.assets.values(), v.skipped, v.backlinks):
                "".join(known).encode("utf-8")                       # nothing a page or a log can't write

    def test_a_path_stays_on_its_log_line(self):
        from vaultkit.notes import for_log
        for rel in ("Projects/Widget.md", "caf\u00e9 \u753a\u5bb6.md", "it's \"so\".md"):
            self.assertEqual(for_log(rel), rel)
        for rel in ("a\nb.md", "a\r\x1b[2Jb.md", "a\u2028\x85b.md", "a\u202eb.md"):
            self.assertEqual(for_log(rel), repr(rel)[1:-1])
            self.assertEqual(len(for_log(rel).splitlines()), 1)
        self.assertEqual(for_log("caf\udce9\n.md"), "caf\\xe9\\n.md")

    def test_a_failure_that_names_one_can_be_printed(self):
        from vaultkit.git import failure
        failure(["add", "caf\udce9.md"], ValueError("caf\udce9.md")).encode("utf-8")


class GitSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        src = os.path.join(self.tmp, "src")
        os.makedirs(src)
        make_repo(src)
        self.remote = os.path.join(self.tmp, "remote.git")
        git(self.tmp, "clone", "-q", "--bare", src, self.remote)
        self.ours = os.path.join(self.tmp, "ours")
        self.theirs = os.path.join(self.tmp, "theirs")
        git(self.tmp, "clone", "-q", self.remote, self.ours)
        git(self.tmp, "clone", "-q", self.remote, self.theirs)
        self.pulled = []
        self.sync = vaultkit.GitSync(self.ours, ("garden", "garden@test"), ["personal", ".garden"],
                                     events_dir=".garden/events", label="garden", on_pull=self.pulled.append)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def edit(self, repo, rel, fn):
        path = os.path.join(repo, "personal", rel)
        with open(path) as f:
            text = f.read()
        with open(path, "w") as f:
            f.write(fn(text))

    def test_a_name_cannot_forge_a_log_line(self):
        """v0.44.1: every line about a note starts with its own path, whatever the file is called."""
        import contextlib
        import io
        from unittest import mock
        from vaultkit import limits, vault
        forged = "x\nvault: Other.md: made up"
        with tempfile.TemporaryDirectory() as tmp:
            names = [forged + end for end in (" front.md", " index.md", " large.md")]
            try:
                for name, text in zip(names, ("---\nd: 2024-02-30\n---\n", "a\n", "a" * (limits.MAX_RENDER + 1))):
                    with open(os.path.join(tmp, name), "w") as f:
                        f.write(text)
            except OSError:
                self.skipTest("this file system takes no line break in a name")
            real = vault.Note

            def note(rel, fm, text):
                if rel == names[1]:
                    raise KeyError("made up")
                return real(rel, fm, text)
            v = vaultkit.Vault(tmp, git=lambda *a: "")
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch.object(vault, "Note", note):
                v.index()
                self.assertEqual(v.render(v.notes[names[2]], ""), limits.TOO_LARGE)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        for name in names:
            self.assertEqual(sum(line.startswith("vault: %s: " % name.replace("\n", "\\n")) for line in lines), 1, lines)
        self.assertEqual(set(v.skipped), set(names[:2]))                 # as they are: a page or JSON escapes them itself

    def test_commit_push(self):
        self.edit(self.ours, "Projects/Widget.md", lambda t: vaultkit.edit_front(t, {"growth": "evergreen"}))
        os.makedirs(os.path.join(self.ours, ".garden", "events"))
        with open(os.path.join(self.ours, ".garden", "events", "2026-09.jsonl"), "a") as f:
            f.write('{"type": "garden"}\n')
        self.sync.touch("garden Widget")
        self.sync.commit()
        self.assertTrue(self.sync.pull())
        self.sync.push()
        self.assertEqual(self.sync.ahead(), 0)
        log = git(self.remote, "log", "-1", "--format=%an %s")
        self.assertEqual(log.strip(), "garden garden: 1 change (garden Widget)")
        self.assertIn(".garden/events/*.jsonl merge=union", git(self.remote, "show", "HEAD:.gitattributes"))

    def test_conflicting_upstream_edit_is_replayed(self):
        # upstream (a laptop) edits the same frontmatter line region and the body
        self.edit(self.theirs, "Projects/Widget.md",
                  lambda t: t.replace("publish: true", "publish: true\nsummary: from the laptop").replace("the project.", "the project!"))
        git(self.theirs, "commit", "-qam", "laptop edit")
        git(self.theirs, "push", "-q")
        self.edit(self.ours, "Projects/Widget.md", lambda t: vaultkit.edit_front(t, {"publish": False, "growth": "evergreen"}))
        self.sync.touch("unpublish Widget")
        self.sync.commit()
        self.assertTrue(self.sync.pull())
        self.sync.push()
        with open(os.path.join(self.ours, "personal", "Projects", "Widget.md")) as f:
            text = f.read()
        self.assertIn("summary: from the laptop", text)       # theirs kept
        self.assertIn("publish: false", text)                 # ours kept
        self.assertIn("growth: evergreen", text)
        self.assertIn("the project!", text)                   # the body is upstream's
        self.assertNotIn("<<<<<<<", text)
        self.assertEqual(self.sync.ahead(), 0)
        self.assertTrue(self.pulled)

    def raw(self, repo, rel, data=None):
        path = os.path.join(repo, rel)
        if data is None:
            with open(path, "rb") as f:
                return f.read()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def test_a_replayed_name_stays_on_its_log_line(self):
        """v0.44.1: a line break in a file name doesn't start a line of its own."""
        import contextlib
        import io
        name = "personal/x\nsync: made up.md"
        try:
            self.raw(self.theirs, name, b"theirs\n")
        except OSError:
            self.skipTest("this file system takes no line break in a name")
        git(self.theirs, "add", "-A")
        git(self.theirs, "commit", "-qm", "theirs")
        git(self.theirs, "push", "-q")
        self.raw(self.ours, name, b"ours\n")
        self.sync.touch("add x")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.sync.commit()
            self.assertTrue(self.sync.pull())
        lines = out.getvalue().splitlines()
        self.assertIn("sync: replay: personal/x\\nsync: made up.md: created on both sides; kept upstream", lines)
        self.assertEqual([line for line in lines if line.startswith("sync: made up")], [])

    def test_a_replay_keeps_every_byte_it_does_not_change(self):
        """v0.44: CRLF line ends, bytes that aren't UTF-8 and a U+2028 inside a JSON string come through a replay."""
        note, events = "personal/Dos.md", ".garden/events/2026-09.jsonl"
        start = b"---\r\ntitle: Dos\r\ngrowth: seedling\r\n---\r\nline one\r\ncaf\xe9\r\n"
        self.raw(self.theirs, note, start)
        self.raw(self.theirs, events, b'{"n": 1}\n')
        git(self.theirs, "add", "-A")
        git(self.theirs, "commit", "-qm", "start")
        git(self.theirs, "push", "-q")
        self.assertTrue(self.sync.pull())
        self.raw(self.theirs, note, start.replace(b"growth: seedling", b"growth: budding").replace(b"one", b"1"))
        self.raw(self.theirs, events, b'{"n": 1}\n{"n": 2}\n')
        git(self.theirs, "commit", "-qam", "theirs")
        git(self.theirs, "push", "-q")
        line = '{"n": 3, "s": "a\u2028b\u0085c"}\n'.encode()
        self.raw(self.ours, note, start.replace(b"growth: seedling", b"growth: evergreen"))
        self.raw(self.ours, events, b'{"n": 1}\n' + line)
        self.sync.touch("grow Dos")
        self.sync.commit()
        self.assertTrue(self.sync.pull())
        self.assertEqual(self.raw(self.ours, note),
                         start.replace(b"growth: seedling", b"growth: evergreen").replace(b"one", b"1"))
        got = self.raw(self.ours, events)
        self.assertEqual(sorted(got.split(b"\n")), sorted(b'{"n": 1}\n{"n": 2}\n'.split(b"\n") + [line.strip(b"\n")]))

    def test_a_staged_file_that_is_not_utf8_is_committed(self):
        self.raw(self.ours, "personal/Old.md", b"caf\xe9\n")
        self.sync.touch("add Old")
        self.sync.commit()
        self.assertEqual(self.sync.ahead(), 1)
        self.assertEqual(self.sync.pending, [])
        self.raw(self.ours, "personal/Old.md", b"caf\xe9\n<<<<<<< ours\n")      # and a marker is still seen
        self.sync.touch("break Old")
        self.sync.commit()
        self.assertIn("conflict markers", self.sync.error)


class ShellTest(unittest.TestCase):
    ENV = {"MACHIYA_ROOMS": "shiori=https://shiori.t/, konbini=https://konbini.t,niwa=https://niwa.t,kura=https://kura.t,"
                            "nogon=https://nogon.t,searxng=https://searxng.t"}

    def test_rooms_and_switcher(self):
        from vaultkit import shell
        links = shell.rooms(self.ENV)
        self.assertEqual(links["shiori"], "https://shiori.t")
        menu = shell.switcher("kura", links)
        self.assertIn('<b data-room="kura"><span class="seal icon" data-room="kura" title="Kura (蔵)" aria-hidden="true">蔵</span>Kura', menu)   # here, not a link
        css = open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8").read()
        for room in ("shiori", "konbini", "niwa", "kura", "nogon", "searxng", "machiya"):    # every icon is drawn
            self.assertIn('.seal.icon[data-room="%s"] { background-image: url("data:image/' % room, css)
        # 0.42: the old id's selector (data-room="hister", for genkan until it moved) is gone
        self.assertNotIn('data-room="hister"', css)
        self.assertIn('href="https://nogon.t/" data-room="nogon"', menu)
        self.assertLess(menu.index("Shiori"), menu.index("Konbini"))                          # front to back
        self.assertLess(menu.index("Niwa"), menu.index("Nogon"))                             # neighbours last
        self.assertIn('href="https://searxng.t/" data-room="searxng"', menu)
        self.assertEqual(shell.switcher("kura", {}), "")                                       # standalone: none
        self.assertEqual(shell.rooms({}), {})

    def test_house_row_and_footer_link(self):
        """v0.18: with `machiya=<url>` in MACHIYA_ROOMS every Rooms menu ends with "Machiya · home" (v0.19.1; before Settings)
        and the footer's "Part of Machiya" links there; without it, the menu is as before and the footer links to the
        project's site (v0.43), as it does on the landing page itself and in the public garden (house={})."""
        from vaultkit import shell
        plain = shell.rooms(self.ENV)
        links = shell.rooms(dict(self.ENV, MACHIYA_ROOMS=self.ENV["MACHIYA_ROOMS"] + ",machiya=https://machiya.t/"))
        self.assertEqual(links["machiya"], "https://machiya.t")
        self.assertEqual(shell.room_info("machiya"), ("machiya", "Machiya", "町", "home"))
        menu = shell.switcher("kura", links, settings=True)
        row = ('<hr><a href="https://machiya.t/" data-room="machiya"><span class="seal icon" data-room="machiya" '
               'title="Machiya (町)" aria-hidden="true">町</span>Machiya<small>home</small></a>')
        self.assertIn(row, menu)
        self.assertLess(menu.index("SearXNG"), menu.index(row))                                # after the engines
        self.assertLess(menu.index(row), menu.index("Settings"))                               # before Settings
        self.assertNotIn("machiya", shell.switcher("kura", plain, settings=True))              # no key: as before
        self.assertIn('<b data-room="machiya">', shell.switcher("machiya", links))             # the house itself: here
        self.assertIn("Machiya", shell.switcher("kura", {"machiya": "https://machiya.t"}))     # the only link still shows
        self.assertEqual(shell.switcher("machiya", {"machiya": "https://machiya.t"}), "")     # ... but not to itself
        self.assertTrue(shell.footer("kura", None, house=links).endswith(
            '<a href="https://machiya.t/" class="house">Part of Machiya</a></footer>'))
        public = '<a href="https://machiya-kobo.github.io/" rel="noopener">Part of Machiya</a></footer>'
        self.assertTrue(shell.footer("kura", None, house=plain).endswith(public))
        self.assertTrue(shell.footer("machiya", None, house=links).endswith(public))
        self.assertTrue(shell.footer("niwa", None, house={}).endswith(public))                 # the public garden
        self.assertNotIn("<span>Part of Machiya", shell.footer("niwa", None, house={}))
        self.assertIn('data-set="show_machiya"', "".join(shell.apps_section("kura", links, {})[1]))
        self.assertNotIn("show_machiya", "".join(shell.apps_section("kura", plain, {})[1]))
        self.assertNotIn("show_machiya", "".join(shell.apps_section("machiya", links, {})[1]))
        header = shell.header("machiya", [], "", links)
        self.assertIn('title="Machiya (町)"', header)
        css = open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8").read()
        self.assertIn('.seal.icon[data-room="machiya"] { background-image: url("data:image/svg+xml;base64,', css)

    def test_page_header_tabs_footer(self):
        from vaultkit import shell
        links = shell.rooms(self.ENV)
        ctx = shell.prefs("theme=auto; textSize=large")
        self.assertEqual((ctx.theme, ctx.text), ("system", "large"))
        body = shell.header("niwa", [("/", "home", "Niwa"), ("/tags", "tags", "Tags")], "tags", links)
        body += shell.footer("niwa", {"text": "synced abc1234 · 3 notes", "state": "stale"}, [("/api/status", "Status")])
        html = shell.page(ctx, "niwa", "t", body, tabs=[("/", "niwa", "Niwa")], current="niwa", links=links)
        self.assertIn('class="theme-system room-niwa" data-room="niwa" data-text="large"', html)
        self.assertIn('<span class="seal icon" data-room="niwa" title="Niwa (庭)" aria-hidden="true">庭</span><span class="word">Niwa</span>', html)
        self.assertIn('<b class="here">Tags</b>', html)
        self.assertIn('href="/settings"', html)
        self.assertIn("<span>Rooms</span>", html)                                              # the phone Rooms tab
        self.assertIn('<a href="/settings"><span class="neighbour">', html)                    # Settings on phones
        self.assertIn('class="status stale">Niwa · synced abc1234', html)
        self.assertLess(html.index("/static/machiya.css"), html.index("</head>"))
        self.assertRegex(html, r'/static/machiya\.css\?v=[0-9a-f]{10}"')              # versioned by content

    def test_every_text_is_readable_on_shioris_card(self):
        """v0.27: the result card (--card: --bg 40% toward --hl in a dark variant, --hl in a light one) keeps every text a
        card draws at its minimum (fg, fg2, menu-fg, menu-muted, each accent's panel shade), in every palette and both."""
        from vaultkit import palettes as P
        bad = []
        for key in P.PALETTES:
            for mode in ("dark", "light"):
                v = P.tokens(key, mode)
                for t, need in [("fg", 4.5), ("fg2", 4.5), ("menu-fg", 4.5), ("menu-muted", 4.5)] + \
                        [(a + "-panel", P.minimum(mode, a)) for a in P.ACCENTS]:
                    got = P.contrast(v[t], v["card"])
                    if got < need:
                        bad.append("%s %s: --%s on --card %.2f:1" % (key, mode, t, got))
        self.assertEqual(bad, [])

    def test_chips_have_no_fill_of_their_own_colour(self):
        """v0.26.2 (niwa's audit): a chip's text is its colour, and every accent is only guaranteed 4.5:1 on the bare page,
        panel or tint, so a chip draws an outline and no fill (an 18% fill failed 95 of 140 theme and colour pairs)."""
        import re
        css = open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8").read()
        rule = re.search(r"\n\.chip \{([^}]*)\}", css).group(1)
        self.assertIn("background: transparent", rule)
        self.assertIn("border: 1px solid currentColor", rule)
        self.assertNotIn("color-mix", rule)
        # v0.26.3 (kura's audit): a link chip's hover thickens, never fills. (A filter pill's hover fills 26% since v0.27.2,
        # the owner's call: a passing state, see the style guide.)
        for sel in (r"a\.chip\.link:hover",):
            hover = re.search(r"\n" + sel + r"[^{]*\{([^}]*)\}", css).group(1)
            self.assertNotIn("color-mix", hover, sel)
            self.assertNotIn("background", hover, sel)

    def test_tab_icon_is_the_small_variant(self):
        """v0.26.1 (the style guide's icons): the browser tab gets the room's small icon, an SVG with the detail that
        doesn't read at 16 px dropped, plus a 16/32/48 .ico for browsers without SVG favicons; the home-screen icon stays
        the full drawing."""
        from vaultkit import shell
        html = shell.page(shell.Prefs(), "kura", "t", "b")
        self.assertIn('<link rel="icon" href="/static/icons/kura-small.svg" type="image/svg+xml">', html)
        self.assertIn('<link rel="alternate icon" href="/static/icons/kura.ico" sizes="16x16 32x32 48x48">', html)
        self.assertIn('<link rel="apple-touch-icon" href="/static/icons/kura-apple-180.png">', html)
        self.assertNotIn('href="/static/icons/kura.svg"', html)

    def test_prefs_meta(self):
        from vaultkit import shell
        ctx = shell.Prefs()
        plain = shell.page(ctx, "kura", "t", "b")
        self.assertNotIn("machiya-prefs", plain)                                      # no principal: no sync
        html = shell.page(ctx, "kura", "t", "b", prefs_url="/api/prefs")
        self.assertIn('<meta name="machiya-prefs" content="/api/prefs">', html)
        self.assertLess(html.index("machiya-prefs"), html.index("</head>"))
        self.assertLess(html.index("machiya-prefs"), html.index("/static/machiya.js"))
        self.assertEqual(html.replace('<meta name="machiya-prefs" content="/api/prefs">\n', ""), plain)
        self.assertIn('content="/x/api/prefs?a=1&amp;b=&quot;"', shell.prefs_meta('/x/api/prefs?a=1&b="'))
        for bad in ("https://evil.example/api/prefs", "//evil.example/p", "/\\evil", "api/prefs", "/a b", "/a\n",
                    None, 5):
            self.assertEqual(shell.prefs_meta(bad), "", msg=repr(bad))
            self.assertEqual(shell.page(ctx, "kura", "t", "b", prefs_url=bad), plain, msg=repr(bad))

    def test_settings_page(self):
        from vaultkit import shell
        ctx = shell.Prefs("day", "small")
        page = shell.settings_page([shell.appearance_section(ctx),
                                    ("Reading", [shell.toggle("Preview Pane", "previewPane", True, cookie=True)],
                                     "Preview Pane shows a note beside the list."),
                                    shell.apps_section("kura", shell.rooms(self.ENV), {"nogon": False}),
                                    shell.about_section("kura", "0.3.0", "synced abc 3 min ago")], "kura")
        self.assertIn('<option value="day" selected>Light</option>', page)
        self.assertIn('<option value="small" selected>Small</option>', page)
        self.assertIn('data-set="previewPane" data-cookie checked', page)
        self.assertIn('data-set="show_nogon">', page)                                          # off
        self.assertNotIn('show_kura', page)                                                     # not itself
        self.assertIn('<h2 id="about">About</h2>', page)

class ShellPagesTest(unittest.TestCase):
    """v0.13: titles, security headers, message pages, the signed-in person, the status bar, the prefs footnote."""

    def setUp(self):
        from vaultkit import shell
        self.shell = shell

    def test_titles(self):
        self.assertEqual(self.shell.title("kura", "Lantern"), "Lantern - Kura")
        self.assertEqual(self.shell.title("konbini"), "Konbini")

    def test_security_headers(self):
        h = dict(self.shell.security_headers())
        csp = h["Content-Security-Policy"]
        self.assertIn("script-src 'self';", csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertNotIn("'unsafe-inline'", csp.split("script-src")[1].split(";")[0])
        for part in ("object-src 'none'", "base-uri 'self'", "form-action 'self'", "frame-ancestors 'self'"):
            self.assertIn(part, csp)
        self.assertEqual((h["X-Content-Type-Options"], h["Referrer-Policy"]), ("nosniff", "same-origin"))

    def test_manifest_colors_follow_the_device(self):
        mc, night, day = self.shell.manifest_colors, self.shell.NIGHT, self.shell.DAY
        self.assertEqual(mc("night", {"Sec-CH-Prefers-Color-Scheme": "light"}), night)     # a choice wins
        self.assertEqual(mc("day", {}), day)
        light = mc("system", {"Sec-CH-Prefers-Color-Scheme": '"light"'})
        self.assertEqual((light["background_color"], light["theme_color"]), (day["background_color"], day["theme_color"]))
        self.assertEqual(light["user_preferences"], {"color_scheme_dark": night})
        for headers in ({}, None, {"Sec-CH-Prefers-Color-Scheme": "dark"}, {"Sec-CH-Prefers-Color-Scheme": "weird"}):
            self.assertEqual(mc("system", headers)["background_color"], night["background_color"], headers)
        self.assertIn(("Accept-CH", "Sec-CH-Prefers-Color-Scheme"), self.shell.security_headers())

    def test_messages(self):
        nf = self.shell.not_found("niwa", "/n/<x>")
        self.assertIn("<h2>Not Found</h2>", nf)
        self.assertIn("/n/&lt;x&gt;", nf)
        self.assertIn('<a class="button primary" href="/">Go to Niwa</a>', nf)
        off = self.shell.offline("konbini")
        self.assertNotIn("Tailscale", off)
        self.assertIn("Konbini can&#x27;t be reached", off)
        self.assertIn('<a class="button primary" href="">Try Again</a>', off)      # the page asked for, not the home page
        # v0.44.3: a room can name a page it keeps on the device; without one, the page is v0.44.2's to the byte
        self.assertEqual(off, '<main class="msg"><div class="empty"><h2>Offline</h2><p>Konbini can&#x27;t be reached. Pages '
                              'you&#x27;ve opened before still work.</p><p class="actions"><a class="button primary" href="">'
                              'Try Again</a></p></div></main>')
        self.assertEqual(self.shell.offline("konbini", None), off)
        self.assertEqual(self.shell.offline("niwa", ("/visit?a=1&b", "Open <it>")).split("Try Again</a>")[1],
                         '<a class="button" href="/visit?a=1&amp;b">Open &lt;it&gt;</a></p></div></main>')

    def test_tabbar_brand_and_own_tabs(self):
        # v0.35 (owner, 2026-10-14): the first tab is the app, its icon and name, to its home page; a room's own tab may be
        # a button or a sheet, drawn like the others
        links = {"kura": "https://k", "niwa": "https://n"}
        bar = self.shell.tabbar([("/", "kura", "Home"), ("/recent", "recent", "Recent"),
                                 '<button type="button" data-x><span>Vault</span></button>'], "kura", "kura", links)
        self.assertTrue(bar.startswith('<nav class="tabbar" aria-label="Sections"><a href="/" class="here" aria-current="page">'
                                       '<span class="seal icon" data-room="kura"'))
        self.assertIn("</span><span>Kura</span></a>", bar)
        self.assertNotIn("<span>Home</span>", bar)
        self.assertIn('<button type="button" data-x><span>Vault</span></button>', bar)
        self.assertIn("<span>Home</span>", self.shell.tabbar([("/", "kura", "Home")], "", "kura", links, brand=False))
        css = open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8").read()
        # v0.35.2: the bar wears the header's frost, and each app's artwork is the same size
        self.assertIn("background: color-mix(in srgb, var(--bg) 70%, transparent);\n    -webkit-backdrop-filter: saturate(180%) blur(20px); backdrop-filter: saturate(180%) blur(20px);", css)
        self.assertNotIn("var(--tab-bg) 70%", css)
        for rule in (".tabbar > a, .tabbar > button, .tabbar > details > summary {",
                     ".tabbar .seal.icon { width: 22px; height: 22px; background-size: var(--tab-zoom, 100%); border-radius: 22%; }",
                     '.tabbar .seal.icon[data-room="niwa"] { --tab-zoom: 138%; }',
                     ".tabbar > details > .menu { top: auto; bottom: calc(100% + 14px); right: 0; }"):
            self.assertIn(rule, css)

    def test_a_finger_gets_room(self):
        """v0.44.3 (a review on an iPhone): on a touch screen, upright or on its side, Settings' fields are 16px (under that
        iOS zooms the page on focus), a header tab and a row of a Rooms menu are 44px to tap, Sign Out stands apart from Settings, and a menu taller
        than the screen scrolls. A mouse keeps the dense menu."""
        with open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8") as f:
            css = f.read()
        touch = css.split("@media (max-width: 760px), (pointer: coarse) {", 1)[1].split("\n}", 1)[0]
        for rule in ('.settings select, .settings input[type="text"], .settings input[type="url"] { font-size: 16px; }',
                     ".rooms .menu form.signout button { min-height: 44px; }",
                     '.nav a::after { content: ""; position: absolute; inset: -9px 0; }',
                     ".rooms .menu hr:has(+ form.signout) { margin-block: 14px; }",
                     ".tabbar > details > .menu { max-height: calc(100dvh - 116px - var(--sat) - var(--sab)); }"):
            self.assertIn(rule, touch)
        self.assertRegex(touch, r"\.rooms \.menu a, [^{]*\.tabsheet \.menu b \{ min-height: 44px; \}")
        self.assertRegex(touch, r"\.rooms \.menu, \.tabsheet \.menu \{ max-height: calc\(100dvh [^}]*overflow-y: auto;")
        for later in (".settings select,", ".rooms .menu form.signout button {"):       # it comes after what it changes
            self.assertLess(css.index(later), css.index("(pointer: coarse)"), later)
        self.assertNotIn("min-height: 44px", css.split("@media (max-width: 760px), (pointer: coarse)")[0].split(".rooms .menu a,")[1].split("}")[0])

    def test_the_back_button_is_one_quiet_arrow(self):
        """v0.44.3: the installed app's Back (a <button class="back"> each room's script puts into .topbar) is drawn here,
        for every room; Konbini had no rule of its own and drew it as a solid blue button. The selector outweighs a room's
        own rule for every button, in a stylesheet that loads later."""
        import re
        with open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8") as f:
            rule = re.search(r"\n\.topbar > \.back \{([^}]*)\}", f.read()).group(1)
        for part in ("border: 0", "background: transparent", "color: var(--fg)", "font-size: 26px", "padding: 0 0 3px"):
            self.assertIn(part, rule)

    def test_who_is_signed_in(self):
        links = {"kura": "https://k", "niwa": "https://n"}
        head = self.shell.header("kura", [], "", links, who="me<")
        self.assertIn('href="/settings" title="Signed in as me&lt;"', head)   # v0.42.1: Settings' top (owner)
        self.assertNotIn("#account", head)
        self.assertNotIn("Signed in", self.shell.header("kura", [], "", links))
        self.assertNotIn("Signed in", self.shell.header("kura", [], "", links, settings=False, who="me"))
        page = self.shell.page(self.shell.Prefs(), "kura", "t", "", tabs=[("/", "home", "Home")], links=links, who="me")
        self.assertIn('<a href="/settings" class="who">', page)
        self.assertNotIn("/settings#account", page)
        self.assertIn("<small>signed in</small>", page)

    def test_status_bar_style(self):
        # v0.32 dropped apple-mobile-web-app-status-bar-style; v0.33.0 brings black-translucent back (owner, 2026-10-14:
        # "Yes, bring it back everywhere"), the installed app drawing under the clock; Day keeps the default bar, whose
        # clock is dark (as before v0.32)
        for theme, style in (("day", "default"), ("night", "black-translucent"), ("system", "black-translucent")):
            page = self.shell.page(self.shell.Prefs(theme), "kura", "t", "")
            self.assertIn('<meta name="apple-mobile-web-app-status-bar-style" content="%s">' % style, page)
            self.assertIn('<meta name="theme-color"', page)
        system = self.shell.page(self.shell.Prefs("system"), "kura", "t", "")
        self.assertIn('media="(prefers-color-scheme: dark)"', system)
        self.assertIn('media="(prefers-color-scheme: light)"', system)

    def test_appearance_footnote(self):
        ctx = self.shell.Prefs()
        self.assertEqual(self.shell.appearance_section(ctx)[2], "Kept in this browser only.")
        self.assertIn("your other devices", self.shell.appearance_section(ctx, synced=True)[2])


class SourceLinkTest(unittest.TestCase):
    """MACHIYA_SOURCE_URL: the AGPL section 13 offer of the source, in the footer and in About, only when set."""

    def with_url(self, value):
        from unittest import mock
        env = {k: v for k, v in os.environ.items() if k != "MACHIYA_SOURCE_URL"}
        if value is not None:
            env["MACHIYA_SOURCE_URL"] = value
        return mock.patch.dict(os.environ, env, clear=True)

    def test_unset_changes_nothing(self):
        from vaultkit import shell
        with self.with_url(None):
            self.assertEqual(shell.source_url(), "")
            self.assertEqual(shell.footer("kura"), '<footer class="foot"><a href="https://machiya-kobo.github.io/" '
                                                   'rel="noopener">Part of Machiya</a></footer>')
            self.assertEqual(shell.footer("kura", {"text": "synced", "state": "ok"}, [("/a", "A")]),
                             '<footer class="foot"><span class="status">Kura · synced</span><a href="/a">A</a>'
                             '<a href="https://machiya-kobo.github.io/" rel="noopener">Part of Machiya</a></footer>')
            rows = shell.about_section("kura", "0.3.0", "synced abc", "v0.9.0 (abc)")[1]
            self.assertEqual(len(rows), 3)
            self.assertNotIn("Source", "".join(rows))
            self.assertNotIn("License", "".join(rows))

    def test_set_shows_a_link_in_the_footer_and_about(self):
        from vaultkit import shell
        with self.with_url("https://github.com/example/kura?a=1&b=2"):
            foot = shell.footer("kura", None, [("/s", "Settings")])
            self.assertIn('<a href="https://github.com/example/kura?a=1&amp;b=2" rel="noopener">Source code</a>', foot)
            self.assertTrue(foot.index("Settings") < foot.index("Source code") < foot.index("Part of Machiya"))
            rows = "".join(shell.about_section("kura", "0.3.0")[1])
            self.assertIn(">Source code</span>", rows)
            self.assertIn('href="https://github.com/example/kura?a=1&amp;b=2"', rows)
            self.assertIn("GNU AGPL-3.0-or-later", rows)

    def test_only_a_plain_http_address_counts(self):
        from vaultkit import shell
        for bad in ("javascript:alert(1)", "ftp://x/y", "//evil.example", "https://a b", 'https://x/"onmouseover="',
                    "https://x/<script>", "https://x/'y", "   ", ""):
            with self.with_url(bad):
                self.assertEqual(shell.source_url(), "", bad)
                self.assertNotIn("Source code", shell.footer("kura"))
        with self.with_url("  http://forge.example/o/r  "):
            self.assertEqual(shell.source_url(), "http://forge.example/o/r")
        self.assertEqual(shell.source_url({"MACHIYA_SOURCE_URL": "https://x.example/r"}), "https://x.example/r")
        self.assertEqual(shell.source_url({}), "")



class ExtraRoomsTest(unittest.TestCase):
    """MACHIYA_EXTRA_ROOMS: a deployment's own rooms in every Rooms menu and in Settings, Rooms. Unset changes nothing."""

    EXAMPLE = "example|Example Room|例|https://example.example.ts.net"
    LINKS = {"MACHIYA_ROOMS": "shiori=https://shiori.t,konbini=https://konbini.t,niwa=https://niwa.t,kura=https://kura.t,"
                              "hister=https://hister.t,searxng=https://searxng.t,machiya=https://machiya.t"}
    # sha256 of render_all() with the setting unset and the UI files' ?v= hashes normalised. If the shell's output
    # changes on purpose, recompute it and say so in the commit. v0.36.0 (before MACHIYA_EXTRA_ROOMS):
    # ce05658208a7598ac0a603b17280b7daa81004dcd75f8c6c08c771c973a43a2d; v0.41.0: the Nogon neighbour's data-room and
    # its Apps switch say nogon, not hister (60 data-room="…" and 18 show_… attributes; nothing else changed). LINKS
    # keeps the old key hister=, which is read as nogon.
    # v0.42.1: the person button and the Rooms menu's name row go to /settings, not /settings#account; with those two
    # hrefs put back the output hashes to 0.42.0's e97b3561…
    # v0.43.0: without a house room (and on the house itself) "Part of Machiya" links to the project's site instead of
    # being a <span> (13 footers); with the span put back the output hashes to 0.42.1's 7e7edce4…
    UNSET_SHA256 = "ed960f388ce7bcac7cd9bfa7cad06e3bd30a2a464ac7221201202b1e2db175fa"

    def env(self, value):
        from unittest import mock
        env = {k: v for k, v in os.environ.items()
               if k not in ("MACHIYA_EXTRA_ROOMS", "MACHIYA_SOURCE_URL", "MACHIYA_ROOMS")}
        if value is not None:
            env["MACHIYA_EXTRA_ROOMS"] = value
        return mock.patch.dict(os.environ, env, clear=True)

    def quiet(self):
        import contextlib
        import io
        self.err = io.StringIO()
        return contextlib.redirect_stderr(self.err)

    def render_all(self):
        """Every switcher, header, tab bar, page and Settings page for each room, with a full, empty and partial
        MACHIYA_ROOMS."""
        import re
        from unittest import mock
        from vaultkit import shell
        full = shell.rooms(self.LINKS)
        out = []
        with mock.patch.object(shell, "COOKIE_DOMAIN", ""):
            ctx = shell.prefs("theme=day; machiya_show_kura=false")
            for links in (full, {}, {"kura": "https://kura.t"}):
                for room in ("shiori", "konbini", "niwa", "kura", "machiya", "other"):
                    out.append(shell.switcher(room, links))
                    out.append(shell.switcher(room, links, settings=True, who="Example"))
                    out.append(shell.header(room, [("/", "home", "Home")], "home", links, who="Example"))
                    out.append(shell.tabbar([("/", "home", "Home"), ("/search", "search", "Search")], "home", room, links,
                                            who="Example"))
                    out.append(shell.page(ctx, room, "T", "<main></main>", tabs=[("/", "home", "Home")], current="home",
                                          links=links))
                    out.append(shell.settings_page([shell.shared_section(ctx, room, links),
                                                    shell.rooms_section(ctx, room, links),
                                                    shell.apps_section(room, links, {"niwa": False}),
                                                    shell.about_section(room, "1.0")], room))
                    out.append(repr(shell.room_info(room)) + shell.mark(room) + shell.footer(room, house=links))
        return re.sub(r"\?v=[0-9a-f]{10}\b", "?v=X", "\n".join(o or "" for o in out))

    def test_unset_is_byte_identical(self):
        import hashlib
        from vaultkit import shell
        with self.env(None):
            self.assertEqual(shell.extra_rooms(), [])
            unset = self.render_all()
        self.assertEqual(hashlib.sha256(unset.encode("utf-8")).hexdigest(), self.UNSET_SHA256)
        for value in ("", "  ", " ; ;", "Bad|x|y|https://x.example", "kura|Kura Again||https://x.example",
                      "nogon|Nogon Again||https://x.example", "hister|Hister Again||https://x.example"):
            with self.env(value), self.quiet():
                self.assertEqual(self.render_all(), unset, repr(value))
        self.assertNotIn("data-extra-room", unset)
        self.assertNotIn("seal extra", unset)

    def test_parsing(self):
        from vaultkit import shell
        value = (" example|Example Room|例|https://example.example.ts.net ;"
                 "second-2 | Salle d'Été ||/rooms/second/ | https://icons.example.com/i.png;")
        with self.env(value), self.quiet():
            got = shell.extra_rooms()
        self.assertEqual(got, [shell.ExtraRoom("example", "Example Room", "例", "https://example.example.ts.net", ""),
                               shell.ExtraRoom("second-2", "Salle d'Été", "", "/rooms/second/",
                                               "https://icons.example.com/i.png")])
        self.assertEqual(self.err.getvalue(), "")
        self.assertEqual(shell.extra_rooms({"MACHIYA_EXTRA_ROOMS": self.EXAMPLE})[0].key, "example")
        self.assertEqual(shell.extra_rooms({}), [])

    def test_invalid_entries_are_skipped_with_one_line_each_once(self):
        from vaultkit import shell
        builtin = [shell.ROOMS[0][0], shell.NEIGHBOURS[0][0], shell.HOUSE[0]]    # whatever the ids are called today
        bad = ["Example|Upper Case||https://x.example", "ex_ample|Underscore||https://x.example", "-x|Dash||https://x.example",
               "x" * 33 + "|Too Long||https://x.example", "example|Two Fields", "example|A|b|https://x.example|/i.png|more|again",
               "plain|Plain HTTP||http://x.example", "js|Script||javascript:alert(1)", "proto|Protocol Relative||//evil.example",
               "creds|Credentials||https://user:pw@x.example", "quote|Quote||https://x.example/\"onmouseover=\"",
               "space|Space||https://x.example/a b", "port|Bad Port||https://x.example:99999/", "nohost|No Host||https:///p",
               "seal2|Two Seals|例例|https://x.example", "mark|Combining|́|https://x.example",
               "noname|||https://x.example", "longname|" + "n" * 41 + "||https://x.example",
               "icon|Bad Icon||https://x.example|http://x.example/i.png", "nourl|No URL||",
               "longwhat|Long What||https://x.example||" + "w" * 21, "ctlwhat|Control||https://x.example||a\tb"]
        bad += ["%s|Clash||https://x.example" % k for k in builtin]
        value = ";".join([self.EXAMPLE] + bad + ["example|Again||https://y.example"])
        with self.env(value), self.quiet():
            got = shell.extra_rooms()
            first = self.err.getvalue()
            shell.extra_rooms()
            shell.switcher("kura", {})
        self.assertEqual([x.key for x in got], ["example"])
        lines = first.splitlines()
        self.assertEqual(len(lines), len(bad) + 1)                                    # one line per bad entry
        self.assertTrue(all(line.startswith("MACHIYA_EXTRA_ROOMS: skipped entry ") for line in lines))
        self.assertIn("already an extra room", lines[-1])
        self.assertEqual(self.err.getvalue(), first)                                 # said once, not on every page
        many = ";".join("r%d|Room %d||https://r%d.example" % (i, i, i) for i in range(shell.EXTRA_MAX + 2))
        with self.env(many), self.quiet():
            self.assertEqual(len(shell.extra_rooms()), shell.EXTRA_MAX)
        self.assertEqual(len(self.err.getvalue().splitlines()), 2)

    def test_what_it_is(self):
        """v0.40: an optional sixth field, what the room is, beside its name like a room's "notes"."""
        from vaultkit import shell
        links = shell.rooms(self.LINKS)
        value = ("desk|Desk|帳|https://desk.example||agents;pic|Pic||https://pic.example|https://pic.example/i.png|the <web>;"
                 "none|None||https://none.example||")
        with self.env(value), self.quiet():
            got = shell.extra_rooms()
            self.assertEqual([x.what for x in got], ["agents", "the <web>", ""])
            self.assertEqual(got[0], shell.ExtraRoom("desk", "Desk", "帳", "https://desk.example", "", "agents"))
            menu = shell.switcher("kura", links)
            self.assertIn('<span class="seal extra" data-room="desk" aria-hidden="true">帳</span>Desk<small>agents</small></a>',
                          menu)
            self.assertIn('Pic<small>the &lt;web&gt;</small></a>', menu)
            self.assertIn('</span>None</a>', menu)                                     # empty: no <small>, as before
            self.assertIn("Desk<small>here</small></b>", shell.switcher("desk", links))  # its own page: "here"
            self.assertEqual(shell.room_info("desk"), ("desk", "Desk", "帳", "agents"))
        self.assertEqual(self.err.getvalue(), "")
        self.assertEqual(shell.ExtraRoom("a", "A", "", "/a", ""), shell.ExtraRoom("a", "A", "", "/a", "", ""))

    def test_extra_url(self):
        from vaultkit import shell
        for good in ("https://example.ts.net", "https://example.ts.net/a?b=1&c=2#d", "/rooms/x", "/"):
            self.assertEqual(shell.extra_url(good), good)
        for bad in ("", "http://x.example", "HTTPS://x.example", "ftp://x", "//x.example", "/\\x", "x.example",
                    "https://", "https://a@b.example", "https://x.example/\n", "https://x.example/<s>", "https://x/'y",
                    "https://x/`y", "https://[::1", "data:text/html,x"):
            self.assertEqual(shell.extra_url(bad), "", repr(bad))

    def test_switcher_rows_and_glyphs(self):
        from vaultkit import shell
        links = shell.rooms(self.LINKS)
        value = self.EXAMPLE + ";plain|Plain Room||/plain;pic|Picture <Room>|例|https://pic.example|https://pic.example/i.png"
        with self.env(value):
            menu = shell.switcher("kura", links, settings=True)
            row = ('<a href="https://example.example.ts.net" data-room="example" data-extra-room="example">'
                   '<span class="seal extra" data-room="example" aria-hidden="true">例</span>Example Room</a>')
            self.assertIn(row, menu)
            self.assertIn('<a href="/plain" data-room="plain" data-extra-room="plain"><span class="neighbour" '
                          'aria-hidden="true">%s</span>Plain Room</a>' % shell.GLYPH["door"], menu)
            self.assertIn('<img class="seal icon" data-room="pic" src="https://pic.example/i.png" alt="" aria-hidden="true">'
                          'Picture &lt;Room&gt;</a>', menu)
            last_room, first_neighbour = shell.ROOMS[-1][1], shell.NEIGHBOURS[0][1]
            self.assertLess(menu.index(last_room + "<small>"), menu.index(row))      # after the rooms
            self.assertLess(menu.index("Picture"), menu.index(first_neighbour))      # before the neighbours
            self.assertLess(menu.index(row), menu.index("Plain Room"))               # in the setting's order
            # standalone (no MACHIYA_ROOMS): the extra rooms alone still make a menu
            self.assertIn(row, shell.switcher("kura", {}))
            # the phone's Rooms sheet
            tabs = shell.tabbar([("/", "home", "Home")], "home", "kura", links)
            self.assertIn(row, tabs)
            self.assertIn("<span>Rooms</span>", tabs)
            # an extra room's own pages (one that uses the shell itself): it is "here", and its mark is the generic one
            here = shell.switcher("example", links)
            self.assertIn('<b data-room="example" data-extra-room="example"><span class="seal extra" data-room="example" '
                          'aria-hidden="true">例</span>Example Room<small>here</small></b>', here)
            self.assertEqual(shell.room_info("example"), ("example", "Example Room", "例", ""))
            self.assertEqual(shell.room_info("plain"), ("plain", "Plain Room", "", ""))
            self.assertIn('<span class="seal extra" data-room="example"', shell.header("example", [], "", links))
        self.assertEqual(shell.room_info("example"), ("example", "Example", "", ""))  # unset: the old guess
        with open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8") as f:
            self.assertIn(".seal.extra {", f.read())

    def test_rooms_settings_toggles(self):
        from vaultkit import shell
        links = shell.rooms(self.LINKS)
        with self.env(self.EXAMPLE + ";plain|Plain Room||/plain"):
            ctx = shell.prefs("machiya_show_plain=false")
            rows = "".join(shell.rooms_section(ctx, "kura", links)[1])
            self.assertIn('<span>Example Room</span><input type="checkbox" role="switch" class="switch" '
                          'data-set="show_example" checked>', rows)
            self.assertIn('data-set="show_plain">', rows)                            # switched off on this device
            last_room = [r[1] for r in shell.ROOMS if r[0] != "kura"][-1]
            self.assertLess(rows.index(last_room), rows.index("Example Room"))
            self.assertLess(rows.index("Plain Room"), rows.index(shell.NEIGHBOURS[0][1]))
            self.assertIn("show_example", "".join(shell.apps_section("kura", {}, {})[1]))
            self.assertNotIn("show_example", "".join(shell.rooms_section(ctx, "example", links)[1]))   # not itself
            # the account's apps_hidden never names them (vaultkit.prefs.APPS is fixed)
            from vaultkit import prefs
            self.assertNotIn("example", prefs.APPS)
            ctx = shell.prefs("", account={"apps_hidden": "searxng"})
            self.assertEqual(shell.shown_of(ctx), {"searxng": False})


class ChangelogTest(unittest.TestCase):
    """v0.18: GET /api/changelog, an app's own CHANGELOG.md for the landing page."""

    def setUp(self):
        from vaultkit import changelog
        self.c = changelog
        self.dir = tempfile.mkdtemp(prefix="vaultkit-changelog-")
        self.path = os.path.join(self.dir, "CHANGELOG.md")
        self.addCleanup(shutil.rmtree, self.dir)

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)

    def test_serves_the_file_with_an_etag(self):
        self.write("# Changelog\n\n## 0.2.0\n\n- Ünïcode.\n")
        status, body, headers = self.c.handle(self.path, {})
        h = dict(headers)
        self.assertEqual((status, body.decode()), (200, "# Changelog\n\n## 0.2.0\n\n- Ünïcode.\n"))
        self.assertEqual(h["Content-Type"], "text/markdown; charset=utf-8")
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertRegex(h["ETag"], r'^"[0-9a-f]{20}"$')
        self.assertEqual(self.c.handle(self.path, {"If-None-Match": h["ETag"]})[:2], (304, b""))
        self.assertEqual(self.c.handle(self.path, {"If-None-Match": '"x", ' + h["ETag"]})[0], 304)
        self.assertEqual(self.c.handle(self.path, {"If-None-Match": '"other"'})[0], 200)
        self.write("# Changelog\n\n## 0.3.0\n")
        self.assertEqual(self.c.handle(self.path, {"If-None-Match": h["ETag"]})[0], 200)      # changed: a new tag

    def test_bounded_at_a_whole_line(self):
        self.write("## 1.0.0\n" + "".join("- line %05d\n" % i for i in range(20000)))
        status, body, _ = self.c.handle(self.path, None)
        self.assertEqual(status, 200)
        self.assertLessEqual(len(body), self.c.LIMIT)
        self.assertTrue(body.endswith(b"\n") and body.startswith(b"## 1.0.0\n"))
        self.assertEqual(self.c.load(self.path, limit=12), b"## 1.0.0\n")

    def test_missing_is_a_404(self):
        status, body, headers = self.c.handle(os.path.join(self.dir, "nope.md"))
        self.assertEqual((status, dict(headers)["Content-Type"]), (404, "text/plain; charset=utf-8"))
        self.assertIsNone(self.c.load(self.dir))                                              # a directory


class PalettesTest(unittest.TestCase):
    """v0.15: ten themes, each dark and light; the stylesheet is generated from vaultkit/palettes.py."""

    def setUp(self):
        from vaultkit import palettes, shell
        self.p, self.shell = palettes, shell

    def test_ten_themes_twenty_variants(self):
        self.assertEqual(list(self.p.PALETTES), ["tokyo-night", "solarized", "nord", "dracula", "catppuccin",
                                                 "gruvbox", "rose-pine", "kanagawa", "everforest", "ayu"])
        for key, (name, dark, light, variants) in self.p.PALETTES.items():
            self.assertEqual(set(variants), {"dark", "light"}, key)
            for mode, raw in variants.items():
                self.assertEqual(set(raw), set(self.p.TOKENS), (key, mode))

    def test_every_variant_is_readable(self):
        for key in self.p.PALETTES:
            for mode in ("dark", "light"):
                v = self.p.variant(key, mode)
                lum = self.p.luminance
                self.assertEqual(lum(v["bg"]) > lum(v["fg"]), mode == "light", (key, mode))
                for t in self.p.TEXT:
                    self.assertGreaterEqual(self.p.contrast(v[t], v["bg"]), self.p.minimum(mode, t), (key, mode, t))

    def test_shared_components_are_readable_where_they_are_drawn(self):
        """Text in the shell's own components >= 4.5:1 on the background it sits on, in every palette and both
        variants (2026-10-06, after genkan's report): the footer's status line and links on --bg, the settings and
        sign-in footnotes on --bg, the phone tab bar's current tab label on --tab-on (its icon, not text, >= 3:1),
        and the text in a settings or sign-in group on --dark (its buttons and pickers on --hl). Each selector's
        colour is read from ui/machiya.css, so moving a rule to another token is checked as drawn."""
        import re
        css = open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8").read()
        css = re.sub(r"/\*.*?\*/", "", css[css.index(self.p.END):], flags=re.S)     # the hand-written rules
        rules = [([s.strip() for s in m.group(1).split(",")], m.group(2))
                 for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)]

        def colour(*selectors, default="fg"):
            # the token of the first selector with a `color:` declaration (last rule wins, as in the cascade)
            for sel in selectors:
                found = [c.group(1) for sels, body in rules if sel in sels
                         for c in [re.search(r"(?:^|[;\s])color:\s*var\(--([a-z0-9-]+)", body)] if c]
                if found:
                    return found[-1]
            return default

        def tab_on(mode):
            pat = r"body\.theme-day \.tabbar \{[^}]*" if mode == "light" else r"\.tabbar \{ display: none;[^}]*"
            return re.search(pat + r"--tab-on: var\(--([a-z0-9-]+)\)", css).group(1)

        rooms = re.findall(r"body\.room-[a-z]+ +\{ --room: var\(--([a-z]+)\)", css)
        self.assertEqual(len(rooms), 4)
        here = colour(".tabbar > a.here > span", ".tabbar > a.here", default="room")
        failures = []
        for key in self.p.PALETTES:
            for mode in ("dark", "light"):
                v = self.p.tokens(key, mode)
                pairs = [
                    ("footer status", colour(".foot .status", ".foot"), "bg", 4.5),
                    ("footer link", colour(".foot a"), "bg", 4.5),
                    ("settings footnote", colour(".settings .footnote"), "bg", 4.5),
                    ("sign-in footnote", colour(".signin .footnote"), "bg", 4.5),
                    ("open Rooms tab", colour(".tabbar > details[open] > summary"), tab_on(mode), 4.5),
                    ("settings group text", colour(".settings .item", ".settings .group"), "dark", 4.5),
                    ("settings value", colour(".settings .item .value"), "dark", 4.5),
                    ("settings subhead", colour(".settings .item.subhead"), "dark", 4.5),
                    ("settings button", colour(".settings .item button"), "hl", 4.5),
                    ("settings picker", colour(".settings select"), "hl", 4.5),
                    ("sign-in group text", colour(".signin .item", ".signin .group"), "dark", 4.5),
                    ("sign-in label", colour(".signin .item > span"), "dark", 4.5),
                    ("code block text", colour(".nbody pre code", ".nbody pre"), "dark", 4.5),
                    ("inline code", colour("code"), "dark", 4.5),
                    ("search field text", colour("form.search.searchbar input"), "dark", 4.5),
                ]
                for room in rooms:
                    pairs.append(("current tab label (%s)" % room, room if here == "room" else here, tab_on(mode), 4.5))
                    pairs.append(("current tab icon (%s)" % room, room, tab_on(mode), 3.0))
                for what, fg, bg, need in pairs:
                    got = self.p.contrast(v[fg], v[bg])
                    if got < need:
                        failures.append("%s %s: %s, --%s on --%s, %.2f:1" % (key, mode, what, fg, bg, got))
        self.assertEqual(failures, [], "%d pairs under their minimum" % len(failures))

    PANELS = (".card", ".settings .group", ".signin .group", ".rooms .menu", ".tabsheet .menu", ".update-toast", ".nbody pre", ".tinted")

    def test_tinted_items_keep_their_text_readable(self):
        """v0.26 (Shiori's design language, owner 2026-10-07): a tinted item is its room colour's panel shade mixed into
        --tint-base at --tint-mix. Every text a panel draws (menu-fg, menu-muted, each accent's panel shade) stays at its
        minimum on it, under each room colour, in every palette and both variants; and the tint is there to see."""
        failures = []
        for key in self.p.PALETTES:
            for mode in ("dark", "light"):
                v = self.p.tokens(key, mode)
                # v0.27: tinted on Shiori's --card, 3% (Ayu dark) to 9%; the 55% outline carries the colour where the fill is faint
                self.assertGreaterEqual(v["tint-mix"], 3, "%s %s: tint-mix %s%% is too faint to see" % (key, mode, v["tint-mix"]))
                base = v[self.p.tint_base(mode)]
                texts = [("menu-fg", 4.5), ("menu-muted", 4.5)] + [(t + "-panel", self.p.minimum(mode, t)) for t in self.p.ACCENTS]
                for tint in self.p.TINTS:
                    bg = self.p.mix(v[tint + "-panel"], base, v["tint-mix"])
                    for name, need in texts:
                        got = self.p.contrast(v[name], bg)
                        if got < need:
                            failures.append("%s %s: --%s on a %s tint, %.2f:1" % (key, mode, name, tint, got))
        self.assertEqual(failures, [], "%d pairs under their minimum" % len(failures))

    def test_a_hovered_pill_stays_readable_and_tinted(self):
        """v0.27.4 (Shiori 0.18.0, the owner): a hovered filter pill is its hover shade on a fill of that same shade at
        HOVER_MIX% over --hl, as the stylesheet mixes it. The text reads at 4.5:1 in every palette, both variants, each
        accent; and the stylesheet draws it that way (the shade swap and the mix)."""
        failures = []
        for key in self.p.PALETTES:
            for mode in ("dark", "light"):
                v = self.p.tokens(key, mode)
                for t in self.p.ACCENTS:
                    got = self.p.contrast(v[t + "-hover"], self.p.mix(v[t + "-hover"], v["hl"], self.p.HOVER_MIX))
                    if got < 4.5:
                        failures.append("%s %s %s: %.2f:1" % (key, mode, t, got))
        self.assertEqual(failures, [], "%d hovered pills under 4.5:1" % len(failures))
        css = open(os.path.join(ROOT, "ui", "machiya.css")).read()
        rule = css[css.index(".pill:hover:not([aria-current])"):]
        rule = rule[:rule.index("}")]
        self.assertIn("color-mix(in srgb, var(--pill) %d%%, var(--hl))" % self.p.HOVER_MIX, rule)
        for t in self.p.ACCENTS:
            self.assertIn("--%s: var(--%s-hover)" % (t, t), rule)
        self.assertIn("--room: var(--room-hover)", rule)

    def test_card_style_has_shioris_four_choices(self):
        """v0.27.5 (the owner: Konbini's stripes tinted, or a choice, as Shiori's Result Style): every accent tints, and
        data-card-style switches a tinted card to solid, a left bar or none; tint is the default."""
        self.assertEqual(tuple(self.p.TINTS), tuple(self.p.ACCENTS))
        css = open(os.path.join(ROOT, "ui", "machiya.css")).read()
        for style in ("solid", "bar", "none"):
            self.assertIn('[data-card-style="%s"] .card.tinted' % style, css)
        self.assertIn("inset 3px 0 0 var(--tint)", css)

    def test_accents_are_readable_on_the_raised_panels(self):
        """v0.25 (owner, 2026-10-07): accent-coloured text on a raised panel (a card, a settings or sign-in group, the
        Rooms menu, the update toast, a code block) >= its minimum on --dark and on --hl, in every palette and both
        variants. A panel swaps each accent, and the house and room colours, for its <accent>-panel shade; this reads
        what each panel declares in ui/machiya.css, so a panel that keeps the page's accents is checked as drawn
        (91 pairs were under before: 68 on --dark in the light variants, 23 on --hl in the dark ones)."""
        import re
        css = open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8").read()
        css = re.sub(r"/\*.*?\*/", "", css[css.index(self.p.END):], flags=re.S)
        rules = [([s.strip() for s in m.group(1).split(",")], dict(re.findall(r"--([a-z0-9-]+):\s*var\(--([a-z0-9-]+)\)", m.group(2))))
                 for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)]

        def declared(selector):
            out = {}
            for sels, decl in rules:
                if selector in sels:
                    out.update(decl)
            return out

        rooms = {sel: declared(sel) for sel in ("body", "body.room-shiori", "body.room-konbini", "body.room-niwa", "body.room-kura")}
        for sel, decl in rooms.items():                  # each room names the panel shade of its own accents
            for name in ("room", "room2"):
                if name in decl and name + "-panel" in decl:
                    self.assertEqual(decl[name + "-panel"], decl[name] + "-panel", (sel, name))
        failures = set()
        for panel in self.PANELS:
            inside = declared(panel)
            drawn = [(inside.get(a, a), a) for a in self.p.ACCENTS]          # (the token drawn, the accent it stands for)
            drawn.append((inside.get("house", inside.get("blue", "blue")), "blue"))
            for decl in rooms.values():
                for name in ("room", "room2"):
                    accent = decl.get(name, rooms["body"][name])
                    via = inside.get(name)                                     # --room: var(--room-panel)
                    drawn.append((decl.get(via, rooms["body"].get(via)) if via else accent, accent))
            for key in self.p.PALETTES:
                for mode in ("dark", "light"):
                    v = self.p.tokens(key, mode)
                    for tok, accent in drawn:
                        for surface in ("dark", "hl"):
                            got = self.p.contrast(v[tok], v[surface])
                            if got < self.p.minimum(mode, accent):
                                failures.add("%s %s: --%s on --%s, %.2f:1" % (key, mode, tok, surface, got))
        self.assertEqual(sorted(failures), [], "%d pairs under their minimum" % len(failures))

    def test_tokyo_night_is_unchanged(self):
        night, day = self.p.variant("tokyo-night", "dark"), self.p.variant("tokyo-night", "light")
        self.assertEqual((night["bg"], night["fg"], night["comment"], night["blue"]), ("#1a1b26", "#c0caf5", "#565f89", "#7aa2f7"))
        self.assertEqual((day["bg"], day["fg"], day["comment"], day["blue"]), ("#e1e2e7", "#3760bf", "#5a6391", "#155fc5"))
        # v0.25: the panel shades leave Night's blue as it is and darken Day's only on a panel
        night, day = self.p.tokens("tokyo-night", "dark"), self.p.tokens("tokyo-night", "light")
        self.assertEqual((night["blue-panel"], day["blue-panel"]), ("#7aa2f7", "#1459b9"))

    def test_the_stylesheet_is_the_table(self):
        css = open(os.path.join(ROOT, "ui", "machiya.css"), encoding="utf-8").read()
        block = css[css.index(self.p.BEGIN) + len(self.p.BEGIN):css.index(self.p.END)]
        self.assertEqual(block, self.p.css(), "run: python3 -m vaultkit.palettes, and paste between the markers")

    def test_machiya_js_knows_the_same_themes(self):
        import re
        js = open(os.path.join(ROOT, "ui", "machiya.js"), encoding="utf-8").read()
        listed = re.search(r"const PALETTES = \[([^\]]*)\]", js).group(1)
        self.assertEqual(re.findall(r'"([a-z-]+)"', listed), list(self.p.PALETTES))

    def test_pages_and_manifest_wear_the_theme(self):
        sh = self.shell
        ctx = sh.prefs("palette=nord; theme=day")
        self.assertEqual(ctx.palette, "nord")
        page = sh.page(ctx, "kura", "t", "")
        self.assertIn('class="theme-day palette-nord room-kura"', page)
        self.assertIn('<meta name="theme-color" content="#eceff4">', page)
        self.assertIn('class="theme-system room-kura"', sh.page(sh.prefs(""), "kura", "t", ""))   # Tokyo Night: no class
        self.assertEqual(sh.prefs("palette=<script>").palette, "tokyo-night")                      # unknown: the default
        self.assertEqual(sh.prefs("palette=nord; machiya_palette=ayu").palette, "ayu")              # shared cookie wins
        self.assertTrue(sh.is_shared("palette"))
        m = sh.manifest_colors("system", {"Sec-CH-Prefers-Color-Scheme": "light"}, "gruvbox")
        self.assertEqual((m["background_color"], m["user_preferences"]["color_scheme_dark"]["background_color"]),
                         ("#fbf1c7", "#282828"))
        self.assertEqual(sh.manifest_colors("night", None, "dracula")["theme_color"], "#282a36")
        self.assertEqual(sh.manifest_colors("night", None, "nope")["theme_color"], "#1a1b26")
        section = sh.appearance_section(ctx)
        self.assertEqual(section[0], "Display")
        self.assertIn('<option value="nord" selected>Nord</option>', section[1][0])


class SharedUITest(unittest.TestCase):
    def setUp(self):
        import importlib
        self.shell = importlib.import_module("vaultkit.shell")

    def test_shared_cookie_wins(self):
        p = self.shell.prefs("theme=day; machiya_theme=night; textSize=small; machiya_show_nogon=false; group=family")
        self.assertEqual((p.theme, p.text), ("night", "small"))
        self.assertEqual(p.extra.get("show_nogon"), "false")
        self.assertEqual(p.extra.get("group"), "family")
        self.assertTrue(self.shell.is_shared("show_niwa") and not self.shell.is_shared("group"))

    def test_search_box_and_handoff(self):
        box = self.shell.search_box("a <b>", placeholder="Search Cards")
        self.assertIn('class="search"', box)
        self.assertIn('value="a &lt;b&gt;"', box)
        links = {"shiori": "https://shiori.t"}
        h = self.shell.handoff("vault sync & more", links)
        self.assertIn('href="https://shiori.t/#/search?q=vault%20sync%20%26%20more"', h)
        self.assertEqual(self.shell.handoff("x", {}), "")
        self.assertEqual(self.shell.handoff("", links), "")

    def test_search_bar_is_the_headers_second_row(self):
        bar = self.shell.search_bar("a <b>", "/v/work/search", "Search Notes", "Search every note")
        self.assertIn('class="search searchbar"', bar)
        self.assertIn('action="/v/work/search"', bar)
        self.assertIn('value="a &lt;b&gt;"', bar)
        self.assertIn('class="clear"', bar)
        h = self.shell.header("kura", [("/", "home", "Home")], "home", {}, search=bar)
        top, row = h.split('</div><div class="searchrow">', 1)       # after the top bar, inside the header
        self.assertNotIn("form", top)
        self.assertTrue(row.startswith(bar) and row.endswith("</div></header>\n"))
        self.assertNotIn("searchrow", self.shell.header("kura", [("/", "home", "Home")], "home", {}))

    def test_header_below_slot_and_cls(self):
        nav = [("/", "home", "Home")]
        plain = self.shell.header("kura", nav, "home", {})
        self.assertTrue(plain.startswith('<header class="top"><div class="topbar">'))
        self.assertNotIn("below", plain)
        bar = self.shell.search_bar("", "/search", "Search Notes", "Search")
        h = self.shell.header("kura", nav, "home", {}, search=bar, below="<p>stats</p>", cls='page"<b')
        self.assertTrue(h.startswith('<header class="top page&quot;&lt;b">'))
        self.assertTrue(h.endswith('</div><div class="below"><p>stats</p></div></header>\n'))   # after the search row, inside the header
        self.assertLess(h.index('class="searchrow"'), h.index('class="below"'))
        without = self.shell.header("kura", nav, "home", {}, search=bar)
        self.assertEqual(without.replace("</header>", '<div class="below"><p>stats</p></div></header>'),
                         self.shell.header("kura", nav, "home", {}, search=bar, below="<p>stats</p>"))

    def test_one_row_header_from_1100px(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        css = open(os.path.join(root, "ui", "machiya.css")).read()
        i = css.index("@media (min-width: 1100px) {\n  header.top { display: flex;")
        block = css[i:css.index("\n}\n", i)]
        for rule in ("header.top > .topbar, .topbar > .tools { display: contents; }", "header.top > .searchrow {", "header.top > .below {",
                     ".topbar > .subtitle { flex: 0 1 auto; max-width: clamp(", ".topbar > .nav { flex: 1 0 auto; }",
                     "width: clamp(180px, 75vw - 540px, 420px)", ".tools > :is(.rooms, .who, .gear) { order: 3; }"):
            self.assertIn(rule, block)
        self.assertNotIn("font-size: 15px", block)   # v0.35: annai's 16px at every width
        js = open(os.path.join(root, "ui", "machiya.js")).read()
        self.assertIn('setProperty("--hdr-h"', js)
        # v0.31.1: a refresh of the page applies a waiting version too, not only the toast's Reload (owner, 2026-10-11)
        self.assertIn('getEntriesByType("navigation")[0] || {}).type === "reload"', js)
        # v0.31.3 (owner, 2026-10-11): the field's focus is one ring on its edge, as Shiori Search's; a short page's footer sits at the window's bottom
        self.assertIn("form.search.searchbar input:focus-visible { outline: 2px solid var(--room); outline-offset: -2px; }", css)
        # v0.35 (owner, 2026-10-14): annai's field, 44px on --card at 16px, everywhere (v0.31.4's was 38px on --dark)
        self.assertIn("height: 44px; padding: 0 44px 0 16px; border-radius: 999px;\n  border: 1px solid var(--line2); background: var(--card); color: var(--menu-fg, var(--fg)); font: inherit; font-size: 16px;", css)
        self.assertIn("form.search.searchbar input::placeholder { color: var(--menu-muted, var(--muted)); opacity: 1; }", css)
        self.assertNotIn("height: 38px", css)
        self.assertIn('if (!foot || foot.parentElement !== document.body) return;', js)
        self.assertIn("if (reg.waiting && refreshed) {", js)
        # v0.32 (owner, 2026-10-14): Settings as a sheet: Cancel and Save, a preview kept only on Save, the phone's full screen
        for piece in ('class="sround cancel" aria-label="Cancel" title="Cancel"', 'class="sround save" aria-label="Save" title="Save"',
                      'dlg.addEventListener("cancel", (ev) => { ev.preventDefault(); finish(false); });',
                      'if (ev.target === dlg) { finish(false); return; }', 'url.pathname !== "/settings" || location.pathname === "/settings"',
                      'if (sheet) sheet.preview(key, value, cookie); else keep(key, value, cookie);', 'el.id = "msheet-" + el.id;',
                      'dlg.querySelector("#msheet-title").focus({ preventScroll: true });',
                      'if (typeof window.machiyaSettingsHTML === "function") main = toMain(await window.machiyaSettingsHTML(url));'):
            self.assertIn(piece, js)
        for rule in ("dialog.msheet::backdrop { background: rgb(0 0 0 / .45); -webkit-backdrop-filter: none; backdrop-filter: none; }",
                     "grid-template-columns: minmax(0, 1fr); grid-auto-rows: max-content;",
                     "html.dialog-open header.top, html.dialog-open .tabbar { visibility: hidden; }",
                     ".sround.save { background: var(--room); color: var(--bg); }"):
            self.assertIn(rule, css)
        # v0.33.0 (owner, 2026-10-14): under the see-through status bar the installed app's header is plain frost to the
        # top edge (annai's), no fade; on iOS its contents start 12px lower (v0.33.1; 24 left a large gap), past iOS 26's edge blur
        self.assertIn("header.top { background: color-mix(in srgb, var(--bg) 70%, transparent);\n    -webkit-backdrop-filter: saturate(180%) blur(20px); backdrop-filter: saturate(180%) blur(20px); }", css)
        self.assertNotIn("linear-gradient(to bottom, var(--bg) 0%", css)
        self.assertIn("@supports (-webkit-touch-callout: none) {\n  @media (display-mode: standalone) { header.top { padding-top: calc(var(--sat) + 12px); } }", css)
        self.assertNotIn("calc(var(--sat) + 24px)", css)
        # v0.34.0 (owner, 2026-10-14): on an iPhone, a header with a search box drops its name row; the box starts at
        # --sat + 32px under empty frost, the room's own buttons beside it; a header without one keeps its name row
        for rule in ("@media (display-mode: standalone) and (max-width: 760px) {",
                     "header.top:has(> .searchrow) { display: flex; flex-wrap: wrap; align-items: center; column-gap: 10px;\n      padding-top: calc(var(--sat) + 30px); }",
                     "header.top:has(> .searchrow) > .topbar, header.top:has(> .searchrow) > .topbar > .tools { display: contents; }",
                     "header.top:has(> .searchrow) > .topbar > .tools > :is(.rooms, .who, .gear) { display: none; }",
                     "header.top:has(> .searchrow) > .searchrow { order: 1; flex: 1 1 0; min-width: 0; }",
                     # v0.34.1: the rooms' Back button stays, left of the box
                     "header.top:has(> .searchrow) > .topbar > :not(.tools, .back),",
                     "header.top:has(> .searchrow) > .topbar > .back { order: 0; flex: none; margin-bottom: 8px; }"):
            self.assertIn(rule, css)
        # v0.42.1 (owner, 2026-11-28, iOS 26): the sheet's Cancel and Save start at --sat + 32px in the installed iPhone app,
        # after the phone rule (10px) so they win there
        sheet_ios = "  @media (display-mode: standalone) and (max-width: 760px) { .msheet .shead { padding-top: calc(var(--sat) + 32px); } }"
        self.assertIn(sheet_ios, css)
        self.assertGreater(css.index(sheet_ios), css.index(".msheet .shead { padding-top: calc(10px + var(--sat));"))
        self.assertEqual(self.shell._colors("tokyo-night", "dark")["theme_color"], "#1a1b26")   # the gradient's first colour, --bg
        self.assertIn('getPropertyValue("--bg")', js)
        # v0.31.5 (owner, 2026-10-14): with the Rooms sheet open, only Rooms is lit, not the page's tab too
        self.assertIn('.tabbar:has(> details[open]) > a:is(.here, [aria-current="page"]) { background: none; color: var(--fg); }', css)

    def test_service_worker_and_offline_row(self):
        js = self.shell.service_worker("abc123", ["/static/kura.css?v=1", "/offline"], notes={"match": "^/n/", "limit": 200},
                                       network=["^/search"], pins="/api/offline")
        first, rest = js.split("\n", 1)
        self.assertEqual(first, 'importScripts("/static/machiya-sw.js?v=%s");' % self.shell.UI_VERSION["machiya-sw.js"])
        cfg = json.loads(rest.strip()[len("machiyaSW("):-2])
        self.assertEqual(cfg["version"], "abc123-" + self.shell.UI_VERSION["machiya-sw.js"])   # a new core renames the cache
        self.assertEqual((cfg["precache"], cfg["notes"]["limit"], cfg["pins"]), (["/static/kura.css?v=1", "/offline"], 200, "/api/offline"))
        self.assertNotEqual(self.shell.UI_VERSION["machiya-sw.js"], "0")                       # the core ships in ui/
        row = self.shell.offline_row()
        self.assertIn("data-clear-offline", row)
        self.assertIn("Clear Offline Copies", row)
        self.assertEqual(self.shell.OFFLINE_PIN, '<meta name="machiya-offline" content="pin">')

    def test_service_worker_imports(self):
        """0.39.0: a room's own worker scripts load after the core and before machiyaSW(); none is byte-identical."""
        plain = self.shell.service_worker("abc123", ["/offline"])
        self.assertEqual(plain, self.shell.service_worker("abc123", ["/offline"], imports=()))
        self.assertEqual(plain, self.shell.service_worker("abc123", ["/offline"], imports=None))
        js = self.shell.service_worker("abc123", ["/offline"], imports=["/static/push-sw.js", "/static/b.js?v=1"])
        lines = js.split("\n")
        self.assertTrue(lines[0].startswith('importScripts("/static/machiya-sw.js'))
        self.assertEqual(lines[1:3], ['importScripts("/static/push-sw.js");', 'importScripts("/static/b.js?v=1");'])
        self.assertTrue(lines[3].startswith("machiyaSW("))
        for bad in ("//evil.example/x.js", "https://evil.example/x.js", "static/x.js", "/x.css", '/x.js");alert(1);//',
                    "/x .js", "/../x.js\n", 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.shell.service_worker("abc123", [], imports=[bad])

    def test_cookie_domain_on_body(self):
        old = self.shell.COOKIE_DOMAIN
        try:
            self.shell.COOKIE_DOMAIN = "tail.ts.net"
            html = self.shell.page(self.shell.prefs(""), "kura", "t", "", links={})
            self.assertIn('data-cookie-domain="tail.ts.net"', html)
            self.shell.COOKIE_DOMAIN = ""
            self.assertNotIn("data-cookie-domain", self.shell.page(self.shell.prefs(""), "kura", "t", "", links={}))
        finally:
            self.shell.COOKIE_DOMAIN = old


@unittest.skipUnless(shutil.which("node"), "needs node")
class ServiceWorkerCoreTest(unittest.TestCase):
    """The real ui/machiya-sw.js in Node (tests/js/sw_sim.mjs): slow answers, no network, the server's errors, and pages
    that are gone."""

    def test_the_worker(self):
        r = subprocess.run(["node", os.path.join(ROOT, "tests", "js", "sw_sim.mjs")], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])


@unittest.skipUnless(shutil.which("node"), "needs node")
class MenusAndPullTest(unittest.TestCase):
    """The real ui/machiya.js in Node (tests/js/ui_sim.mjs): menus closed on the way out and on return (the owner's
    report of 2026-10-05: Rooms -> Settings -> back showed the menu still open), and pull to refresh in an installed app."""

    @classmethod
    def setUpClass(cls):
        r = subprocess.run(["node", os.path.join(ROOT, "tests", "js", "ui_sim.mjs")], capture_output=True, text=True,
                           timeout=120)
        if r.returncode:
            raise AssertionError("ui_sim.mjs failed:\n" + r.stderr[-3000:])
        out = json.loads(r.stdout)
        cls.menus, cls.pull = out["menus"], out["pull"]

    ALL_CLOSED = {"headerRooms": False, "tabRooms": False, "cardMenu": False, "disclosure": True, "sheet": False,
                  "popover": False}

    def test_a_link_in_the_menu_closes_it_before_the_page_goes(self):
        m = self.menus
        self.assertFalse(m["settingsTap"])           # the report: so the back/forward cache keeps it closed
        self.assertFalse(m["otherRoomTap"])
        self.assertFalse(m["cardMenuTap"])           # a room's own <details data-menu>
        self.assertFalse(m["sheetTap"])              # a <dialog> sheet (Konbini's card sheet)
        self.assertFalse(m["popoverTap"])
        self.assertFalse(m["signoutSubmit"])         # Sign Out, though machiya.js holds that form a moment

    def test_this_page_stays_so_does_the_menu(self):
        m = self.menus
        self.assertTrue(m["blankTap"])               # target=_blank
        self.assertTrue(m["metaTap"])                # a new tab
        self.assertTrue(m["preventedTap"])           # the room handled the tap
        self.assertTrue(m["disclosureTap"])          # an ordinary <details> in the page is content, not a menu
        self.assertTrue(m["sheetFormHandled"])       # the room's own form in its sheet (fetch)
        self.assertFalse(m["sheetFormSubmit"])

    def test_shown_again_means_closed(self):
        m = self.menus
        self.assertFalse(m["bfcache"])
        for case in ("bfcacheAll", "popstate", "pagehide"):
            self.assertEqual(m[case], self.ALL_CLOSED, case)
        self.assertTrue(m["sheetCloseEvent"])        # dialog.close(): the room hears "close"
        # a fresh load closes menus only: a dialog or popover open then is the room's doing
        self.assertEqual(m["freshLoad"], dict(self.ALL_CLOSED, sheet=True, popover=True))
        # a browser without popovers (:popover-open throws): the rest still closes
        self.assertEqual(m["noPopoverSupport"], dict(self.ALL_CLOSED, popover=True))
        self.assertEqual(m["escape"], [False, False])
        self.assertFalse(m["outside"])

    def test_escape_keeps_the_place_on_the_keyboard(self):
        """v0.44.4: the menu closed over the focused row, so the focus fell back to the page and the next Tab began at the top."""
        f = self.menus["focus"]
        self.assertEqual(f["headerRooms"], [False, "headerRooms button"])
        self.assertEqual(f["tabRooms"], [False, "tabRooms button"])
        self.assertEqual(f["cardMenu"], [False, "cardMenu button"])      # a room's own <details data-menu>
        self.assertEqual(f["elsewhere"], [False, "field"])               # the focus was outside: it stays there
        self.assertEqual(f["closed"], "settings")
        self.assertEqual(f["disclosure"], [True, "disclosureLink"])

    MOVED = "main footer.foot"   # the page's flow; the header, the fixed toast, the dialog, the popover, the tab bar stay

    def mark(self, **kw):
        return dict({"top": "112px", "grow": "1.00", "turn": "270deg", "opacity": "1", "ready": True, "loading": False}, **kw)

    def test_the_content_follows_the_finger(self):
        """The owner's report (2026-10-05, iPhone): the pull reloaded but nothing moved. Now the content comes down after
        the finger (the header and the tab bar stay), with the mark in the gap under the header."""
        p = self.pull
        self.assertTrue(p["htmlClass"])              # machiya.css: no rubber band in the installed app
        self.assertEqual(p["atRest"], {"y": "", "settle": False, "moved": "", "mark": None})
        self.assertEqual(p["quarter"], {"y": "18px", "settle": False, "moved": self.MOVED, "mark": self.mark(
            grow="0.63", turn="69deg", opacity="0.43", ready=False)})
        self.assertEqual(p["sixty"], {"y": "42px", "settle": False, "moved": self.MOVED, "mark": self.mark(
            grow="0.80", turn="162deg", ready=False)})
        self.assertEqual(p["held"], {"y": "95px", "settle": False, "moved": self.MOVED, "mark": self.mark()})
        # once a frame: twenty moves before a frame draw nothing, then one frame draws the last
        self.assertEqual((p["beforeFrame"], p["framesQueued"]), ("", 1))

    def test_the_travel(self):
        t = self.pull["track"]
        self.assertEqual(t, sorted(t))               # never goes back while the finger goes on down
        self.assertEqual(t[2:13], [6, 12, 18, 24, 30, 36, 42, 48, 54, 60, 66])   # 0.6 of the finger up to ready
        steps = [b - a for a, b in zip(t[13:], t[14:])]
        self.assertLess(max(steps), 6)               # past ready, stiffer
        self.assertLess(t[-1], 130)                  # and never past PULL.max (an asymptote)

    def test_pull_reloads_once(self):
        p = self.pull
        # let go past ready: at once the content eases to rest 56 px down, the mark spinning; the reload after 200 ms
        self.assertEqual(p["released"], {"y": "56px", "settle": True, "moved": self.MOVED, "mark": self.mark(loading=True)})
        self.assertEqual((p["reloadsAt0"], p["reloadsAt199"], p["reloads"]), (0, 0, 1))
        self.assertEqual(p["reloadsAfter"], 1)       # a second touchend or pull while it reloads: nothing
        self.assertEqual(p["whileReloading"], p["released"])
        # back from the cache: the page as it was, and a pull works again
        self.assertEqual(p["afterRestore"], {"y": "0px", "settle": False, "moved": "", "mark": self.mark(
            grow="0.50", turn="0deg", opacity="0", ready=False)})
        self.assertEqual(p["reloadsRestored"], 2)
        self.assertEqual(p["justPast"], 1)
        self.assertEqual((p["flatPane"], p["iosStandalone"]), (1, 1))
        self.assertTrue(p["passive"])

    def test_short_of_ready_it_springs_back(self):
        s = self.pull["short"]
        self.assertFalse(s["ready"])
        rest = self.mark(grow="0.50", turn="0deg", opacity="0", ready=False)
        self.assertEqual(s["released"], {"y": "0px", "settle": True, "moved": self.MOVED, "mark": rest})   # easing back
        self.assertEqual(s["springing"], self.MOVED)                                                    # for 200 ms
        self.assertEqual(s["settled"], {"y": "0px", "settle": False, "moved": "", "mark": rest})        # no transform left
        self.assertEqual(s["reloads"], 0)
        # another script takes the gesture mid-pull (Konbini's card drag): it springs back too
        t = self.pull["takenMidPull"]
        self.assertEqual((t["y"], t["settle"], t["reloads"], t["after"]), ("0px", True, 0, ""))

    def test_reduced_motion_snaps(self):
        self.assertEqual(self.pull["still"], {"restedAt0": True, "reloadsAt49": 0, "reloads": 1})

    def test_no_pull_where_it_would_surprise(self):
        midway = {"menuOpensMidPull", "scrollsMidPull"}       # these began as pulls, and sprang back
        for case in ("scrolled", "menuOpen", "sheetOpen", "popoverOpen", "menuOpensMidPull", "innerPane", "field",
                     "tabbar", "optOut", "selection", "twoFingers", "takenOver", "sideways", "upFirst",
                     "scrollsMidPull", "browserTab"):
            r = self.pull[case]
            self.assertEqual((r["reloads"], r["rest"]), (0, True), case)
            self.assertEqual(r["peak"] > 0, case in midway, case)

    def test_browser_tabs_keep_their_own(self):
        self.assertEqual((self.pull["browserListeners"], self.pull["browserClass"]), (0, False))


class EnvFileTest(unittest.TestCase):
    TEXT = """# Kura on a server
KURA_BIND=127.0.0.1
export KURA_PORT = 8080
KURA_USERS="me@passkey"
KURA_TOKEN='a b#c $HOME'
KURA_NOTE=plain  # a comment after the value
KURA_HASH=abc#def
KURA_EMPTY=
KURA_PATH=$HOME/x ~/y \\n
"""

    def test_parse_rules(self):
        from vaultkit import envfile
        env = dict(envfile.parse(self.TEXT))
        self.assertEqual(env["KURA_BIND"], "127.0.0.1")
        self.assertEqual(env["KURA_PORT"], "8080")                      # export prefix, spaces around =
        self.assertEqual(env["KURA_USERS"], "me@passkey")
        self.assertEqual(env["KURA_TOKEN"], "a b#c $HOME")              # quoted: literal
        self.assertEqual(env["KURA_NOTE"], "plain")
        self.assertEqual(env["KURA_HASH"], "abc#def")                   # no space before #: part of the value
        self.assertEqual(env["KURA_EMPTY"], "")
        self.assertEqual(env["KURA_PATH"], "$HOME/x ~/y \\n")         # no expansion
        for bad in ("just words", "1KEY=x", "KEY='open", "=x"):
            with self.assertRaises(envfile.EnvFileError):
                envfile.parse(bad)
        for bad in ("KURA TOKEN=s3cret-value", "KURA_TOKEN='s3cret-value"):     # errors never echo a secret
            with self.assertRaises(envfile.EnvFileError) as cm:
                envfile.parse(bad, "/etc/kura.env")
            self.assertNotIn("s3cret", str(cm.exception))
            self.assertIn("/etc/kura.env, line 1", str(cm.exception))

    def test_load_real_environment_wins(self):
        from vaultkit import envfile
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "kura.env")
            with open(path, "w") as f:
                f.write(self.TEXT)
            env = {"KURA_BIND": "0.0.0.0"}
            applied = envfile.load(path, env)
            self.assertEqual(env["KURA_BIND"], "0.0.0.0")               # already set: left alone
            self.assertNotIn("KURA_BIND", applied)
            self.assertEqual(env["KURA_PORT"], "8080")
            env2 = {"KURA_ENV_FILE": path}
            self.assertEqual(envfile.load_for("kura", [], env2), path)  # <APP>_ENV_FILE
            self.assertEqual(env2["KURA_USERS"], "me@passkey")
            env3 = {}
            self.assertEqual(envfile.load_for("kura", ["--env-file", path], env3), path)
            self.assertEqual(envfile.load_for("kura", ["--env-file=" + path], {}), path)
            self.assertEqual(envfile.load_for("kura", [], {}), "")      # none named: nothing to do
            with self.assertRaises(OSError):
                envfile.load(os.path.join(tmp, "missing.env"), {})
        finally:
            shutil.rmtree(tmp)


class VendorTest(unittest.TestCase):
    def test_vendor_and_drift(self):
        tmp = tempfile.mkdtemp()
        try:
            here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
            sh("bash", os.path.join(here, "vendor.sh"), tmp)
            copy = os.path.join(tmp, "vaultkit")
            self.assertEqual(verify.check(copy), [])
            self.assertTrue(os.path.exists(os.path.join(copy, "ui", "machiya.css")))
            with open(os.path.join(copy, "ui", "machiya.css"), "a") as f:
                f.write("/* local tweak */\n")
            self.assertEqual(len(verify.check(copy)), 1)                                       # ui/ is checked too
            sh("bash", os.path.join(here, "vendor.sh"), tmp)
            self.assertEqual(verify.check(copy), [])
            with open(os.path.join(copy, "vault.py"), "a") as f:
                f.write("# local fix\n")
            self.assertEqual(len(verify.check(copy)), 1)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
