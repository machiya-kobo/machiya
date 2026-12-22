# Blog repo (read by Niwa)

A Jekyll blog whose repository is also an Obsidian vault. Niwa can read it as a second source, beside the vault it gardens, and show the blog's posts on its desk. The blog's own tools own this format; the blog's README defines it. Niwa reads only what is below. A change here goes through the Machiya lead: readers first, writers after.

Niwa works out every state from the files in git (the main branch and the publish branch), never from the prepare step's report.

## Branches

- `main`: what the author writes, drafts included.
- `publish`: what the public host serves, built from `main` by the blog's publish step with drafts and withheld files left out.

## Post states

| State | Where | `published` |
|---|---|---|
| Draft | `_drafts/<any name>.md` | `false`, or no line |
| Ready (the author flipped it; the next prepare run turns it into a held post) | `_drafts/<any name>.md` | `true` |
| Held, waiting for its publish approval | `_posts/YYYY-MM-DD-<slug>.md` (subfolders such as `_posts/YYYY/` count too), **not** on `publish` | `false` |
| Unpublishing (the author withdrew a live post; the next publish removes it) | `_posts/YYYY-MM-DD-<slug>.md`, **also** on `publish` | `false` |
| Live | `_posts/YYYY-MM-DD-<slug>.md` (or `.html` for old posts) | no line, or `true` |

The blog's prepare step turns each ready draft into a dated post held at `published: false`. Its release step removes that line once the post's publish approval is granted. Niwa never runs either step.

Pages (`_pages/*.md`, `index.md`, `404.md`) can also say `published: false` and are withheld the same way. They are pages, not posts.

Niwa passes over:
- `_templates/`;
- sync-conflict copies named `<name> (phone conflict <date>).md`, which are never published.

## Frontmatter Niwa reads

**Posts** (`_posts/`):
- **Date:** comes from the file name `YYYY-MM-DD-<slug>`, never from frontmatter. The URL is `/blog/YYYY/<slug>/`.
- `title`, `description`, `category`, `tags`: `tags` is one line, space-separated and lowercase. Many old posts have no `description` or `tags`.
- **Address:** a post's `permalink:`, when set, is its URL instead of `/blog/YYYY/<slug>/` (a few old posts). Each `redirect_from` entry is an old URL of the same post, so a link to it counts as a link to the post.
- `layout` is the blog's own.
- **Old posts:** these are `.html` with frontmatter. Niwa never changes them.

**Drafts** (`_drafts/`):
- **File name:** any. A missing `title` falls back to the file name.
- **Fields that may be empty until ready:** `description`, `category` and `tags`.
- **Tags:** a draft's `tags` may be a YAML list (Obsidian's Properties panel writes one); prepare rewrites it to one line.
- **Date:** `date: "YYYY-MM-DD"` may be absent, in which case prepare uses its run date.
- **Optional overrides:** `slug:` sets the URL slug and `topic:` sets the image folder.

Other keys are the blog's and are passed over.

## What Niwa may write

Niwa doesn't write to the blog repo unless it is given its own write key. With one, it writes exactly two kinds of change, each only on an explicit press by the owner, each as one commit on `main` rebased onto the author's latest changes.

**Publish**, on a draft: that draft's `published` set to `true` (the line changed in place, or added to the front matter when there is none), as one commit on `main` rebased onto the author's latest changes. If the draft changed state or was removed since the page was drawn, Niwa refuses and writes nothing. It never edits a body, never touches `_posts/` or `publish`, and never pushes to the blog's public host. Publishing stays with the blog's own prepare step, its publish approval and its release step.

**Promote to post**, on a garden note's owner page: a new draft made from a note the garden already publishes. The commit only adds files and never overwrites one; if any path exists, Niwa refuses and writes nothing.

- `_drafts/<slug>.md`, the slug from the blog's slugify of the title. Front matter: `title` (quoted), `description` (the note's summary), `category` left empty (prepare refuses until the owner fills it), `tags` on one line, lowercase, space-separated, only `[a-z0-9-]` (nested tags such as `a/b` are dropped), and `published: false`. No `date`, `slug`, `topic` or `layout`: prepare sets them. No key naming the garden note, since every key that prepare doesn't drop goes public.
- The body is only what the garden publishes of the note (its Garden section, and Updates if any). A wikilink to a live blog post is written as `[[<post file stem>|<post title>]]` (for example `[[2025-01-23-Switching-to-Ghostty|Switching to Ghostty]]`), the form prepare resolves and Obsidian's autocomplete writes. Every other wikilink becomes plain text: the garden is on the tailnet, and the blog refuses tailnet names.
- Each image the copied part embeds goes to `_attachments/<file>`, embedded as `![[file|alt]]` with alt text, as a draft from the phone would. Prepare moves it to `assets/`, strips EXIF and GPS data, and removes the attachment.
- The draft is scanned as `niwa check` would scan it, and an error finding refuses the promote.
- The scan also looks for what the blog would treat differently from the garden. Liquid (`{%` or `{{`, in code too) is an error, since Jekyll would run it, and HTML that stays in the draft is a warning (Niwa 0.25.1). A kramdown command (`kramdown`) and a second picture in a photo that isn't copied (`dropped-picture`) are warnings (0.26.0).
- Niwa remembers which note became which draft in its own state, never in the repo. It follows the draft to its post through prepare's commit, which removes `_drafts/<file>` and adds `_posts/…` in one change, and shows "Became a blog post" on the note's owner page.

## `niwa check`, as the blog calls it

The blog's own checks are the gate. They run unattended and never depend on Niwa. The blog may also run `python3 <niwa>/app/niwa.py check <file>...` when Niwa is installed, and treat a failure to run as a warning. It sends nothing to archive.org unless `NIWA_ARCHIVE=wayback` is set explicitly, so a draft's links stay put until it is published.

On stdout it prints one JSON object per line for each file (JSON Lines), with the path as given. A finding's `severity` is `error` or `warning`:

```json
{"file": "_drafts/example.md", "findings": [{"line": 12, "severity": "error", "rule": "tailnet-name", "message": "a tailnet name"}]}
```

Rules added in Niwa 0.26.0: `obsidian-comment` (text between `%%`, which Obsidian hides) is an error, and `local-name` (a web address on a local network) is a warning.

It exits 0 when clean or with warnings only, 1 on any error finding, 2 on a usage error (including a file it can't read) and 3 when it can't run at all (nothing on stdout; the blog treats 2 and 3 as a warning, never as a passed check). **A message never repeats the matched value** (the output goes into approval cards and agent messages): it names the rule and the line.

## Publish-card state (read by Niwa)

The blog's host publishes each held post's publish-approval state as a read-only JSON file next to its preview, at `<preview>/_preview/publish.json`:

```json
{"posts": {"_posts/2026/2026-12-18-example.md": {"state": "pending", "approval": "<approval id>", "asked": "2026-12-18T20:00:00Z", "answered": null}}}
```

- **Keys:** post paths on `main`.
- **`state`:** `pending`, `approved`, `declined`, `expired` or `published`.
- **Timestamps:** `asked` and `answered` are ISO 8601 UTC, or `null`.
- **Changes:** additive only.

A missing file, a missing post or an unknown state means nothing to show. Niwa never acts on it: it only shows it.

## Prepare's report

The prepare step prints JSON: `{"posts": [{"title", "post", "url", "draft", "images", "removed", "files"}], "cleaned": [], "errors": [], "warnings": [], "dry_run": false}`. Changes to it are additive only. It is the input for the publish approval, not for Niwa.
