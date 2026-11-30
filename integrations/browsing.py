"""Replay approved retrieved webpages in Relay's networkless browser broker."""

from html import escape
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin

from execution.browser import BrowserCheck
from pydantic import ValidationError

from .sdk import IntegrationError

INPUT = {"type": "object", "properties": {
    "url": {"type": "string", "maxLength": 512},
    "additional_urls": {"type": "array", "maxItems": 2, "items": {"type": "string", "maxLength": 512}},
    "actions": {"type": "array", "maxItems": 8, "items": {"type": "object"}},
    "viewports": {"type": "array", "maxItems": 3, "items": {"type": "integer"}},
}, "required": ["url"], "additionalProperties": False}
OUTPUT = {"type": "object", "properties": {
    "pages": {"type": "array", "maxItems": 3, "items": {"type": "object"}},
    "observation": {"type": "object"}, "screenshot": {"type": ["object", "null"]},
}, "required": ["pages", "observation"], "additionalProperties": False}

_TAGS = frozenset("a article aside b blockquote br button code dd div dl dt em fieldset footer form h1 h2 h3 h4 h5 h6 header hr i input label legend li main nav ol option p pre section select small span strong table tbody td textarea th thead tr ul".split())
_VOID = {"br", "hr", "input"}
_HIDDEN = {"script", "style", "svg", "math", "template", "noscript", "iframe", "head"}
_STYLE = """body{max-width:70rem;margin:2rem auto;padding:0 1rem;font:1rem system-ui;overflow-wrap:anywhere;color:#152e27}
input,select,textarea,button{font:inherit;max-width:100%;margin:.3rem}pre,table{max-width:100%;overflow:auto}a{color:#185a58}"""


class Snapshot(HTMLParser):
    def __init__(self, url, routes):
        super().__init__(convert_charrefs=True)
        self.url, self.routes = url, routes
        self.output, self.hidden = [], []

    def handle_starttag(self, tag, attrs):
        if tag in _HIDDEN:
            self.hidden.append(tag)
            return
        if self.hidden or tag not in _TAGS:
            return
        safe = {}
        for key, value in attrs:
            if not value or len(value) > 250:
                continue
            if key in {"id", "for", "placeholder", "aria-label", "title"}:
                safe[key] = value
            elif tag == "a" and key == "href":
                resource, fragment = urldefrag(urljoin(self.url, value))
                if resource in self.routes:
                    safe["href"] = self.routes[resource] + ("#" + fragment if fragment else "")
        if tag in {"button", "input"}:
            safe["type"] = "button" if tag == "button" else "text"
        if tag == "form":
            tag = "section"
        attributes = "".join(f' {key}="{escape(value, quote=True)}"' for key, value in safe.items())
        self.output.append(f"<{tag}{attributes}>")

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in _TAGS and tag not in _VOID:
            self.output.append("</section>" if tag == "form" else f"</{tag}>")

    def handle_data(self, text):
        if not self.hidden:
            self.output.append(escape(text))


def build_snapshot(document, routes):
    parser = Snapshot(document["url"], routes)
    parser.feed(document["html"][:50_000])
    prefix = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
              '<meta http-equiv="Content-Security-Policy" content="default-src \'none\';style-src \'unsafe-inline\';'
              'form-action \'none\';base-uri \'none\';connect-src \'none\'">'
              f'<title>{escape(document["title"][:120])}</title><style>{_STYLE}</style>')
    body = "".join(parser.output)
    return (prefix + body).encode("utf-8")[:32_000].decode("utf-8", errors="ignore")


def browser_check(args):
    try:
        return BrowserCheck.model_validate({"server": "static", "entry": ".", "path": "/",
                                            "actions": args.get("actions", []),
                                            "viewports": args.get("viewports", [390, 1280])})
    except ValidationError as error:
        raise IntegrationError("invalid_browser", "Unsupported isolated browser actions") from error


async def run(provider, args, *, transport, broker, project):
    if broker is None:
        raise IntegrationError("broker_unavailable", "The optional browser broker is disabled")
    check = browser_check(args)
    urls = list(dict.fromkeys([args["url"], *args.get("additional_urls", [])]))
    pages = [await provider.snapshot(url, transport=transport) for url in urls]
    names = ["index.html", *(f"page-{index}.html" for index in range(2, len(pages) + 1))]
    routes = {page["url"]: "/" + name for page, name in zip(pages, names, strict=True)}
    files = {name: build_snapshot(page, routes) for page, name in zip(pages, names, strict=True)}
    result = await broker.call(project, "browser.snapshot", {"files": files, "check": check.model_dump()})
    return {"pages": [{"url": page["url"], "title": page["title"]} for page in pages],
            "observation": result["observation"], "screenshot": result.get("screenshot")}
