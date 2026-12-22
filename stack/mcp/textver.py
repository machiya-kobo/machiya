"""A note's version: what notes_read returns and notes_update must send back. Line endings and trailing blank lines
don't count, and bytes that aren't UTF-8 count as the replacement character: that is how Kura reads a note, so its copy
and the file in the write clone agree."""
import hashlib


def plain(text):
    """text with every line end (CRLF, or CR alone) as a newline, as Python reads a text file."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def text_version(text):
    text = text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return hashlib.sha1((plain(text).rstrip() + "\n").encode("utf-8")).hexdigest()[:12]
