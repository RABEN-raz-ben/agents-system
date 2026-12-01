"""Trusted build tools supplied by the broker and run only inside the execution image."""

import ast
from html.parser import HTMLParser
from pathlib import Path
import sys
import unittest


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.doctype = False
        self.roots = []
        self.title = False

    def handle_decl(self, declaration):
        if declaration.casefold().split() == ["doctype", "html"]:
            self.doctype = True

    def handle_starttag(self, tag, attrs):
        if tag in {"html", "body"} or tag == "title" and "body" not in self.roots:
            self.roots.append(tag)

    def handle_endtag(self, tag):
        if tag in {"html", "body"} or tag == "title" and "body" not in self.roots:
            self.roots.append("/" + tag)

    def handle_data(self, text):
        if self.roots[-1:] == ["title"] and text.strip():
            self.title = True


def check_html(path):
    document = Document()
    document.feed(path.read_text(encoding="utf-8"))
    document.close()
    if not document.doctype or not document.title or document.roots != ["html", "title", "/title", "body", "/body", "/html"]:
        raise SystemExit("HTML requires a doctype, a titled document and a body")


def lint_python(root):
    files = sorted(root.rglob("*.py"))
    if not files:
        raise SystemExit("No Python source to lint")
    for path in files:
        content = path.read_text(encoding="utf-8")
        try:
            ast.parse(content)
        except SyntaxError as error:
            raise SystemExit(f"Invalid Python syntax at {path.relative_to(root)}:{error.lineno}") from None
        for number, line in enumerate(content.splitlines(), 1):
            indent = line[:len(line) - len(line.lstrip())]
            if line != line.rstrip() or "\t" in indent:
                raise SystemExit(f"Unexpected whitespace at {path.relative_to(root)}:{number}")


if __name__ == "__main__":
    operation, *arguments = sys.argv[1:]
    if operation == "html":
        check_html(Path(arguments[0]))
    elif operation == "lint":
        lint_python(Path("/workspace"))
    elif operation == "unittest":
        # Import the immutable image's unittest before exposing project imports or installed wheel modules.
        sys.path.insert(0, "/workspace")
        if Path("/tmp/relay-installed").is_dir():
            sys.path.insert(1, "/tmp/relay-installed")
        unittest.main(module=None, argv=["unittest", "discover", *arguments])
    else:
        raise SystemExit("Unknown development check")
