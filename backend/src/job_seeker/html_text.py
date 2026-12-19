"""Plain text from the HTML of descriptions and web pages, and back."""

import re
from html import escape
from html.parser import HTMLParser

# Not part of the text, or only of the website around it.
_HIDDEN = {
    "script", "style", "template", "noscript", "svg", "head",
    "nav", "footer", "button", "select", "dialog",
}  # fmt: skip
_INLINE = {"a", "abbr", "b", "code", "em", "font", "i", "mark", "small", "span", "strong", "u"}


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _HIDDEN:
            self._hidden.append(tag)
        elif tag == "body":
            self._hidden.clear()  # an unclosed <head> must not hide the page
        if self._hidden:
            return
        if tag == "li":
            self.parts.append("\n- ")
        elif tag not in _INLINE:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._hidden:
            while self._hidden.pop() != tag:
                pass
        if tag not in _INLINE:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(re.sub(r"\s+", " ", data) if data.strip() else " ")


def html_to_text(html: str) -> str:
    parser = _TextParser()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    text = "\n".join(line for line in lines if line)
    return re.sub(r"^-\n(?!-)", "- ", text, flags=re.MULTILINE)  # <li><p>item</p></li>


def text_to_html(text: str) -> str:
    """Paragraphs and line breaks as typed, everything else literal."""
    paragraphs = re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip())
    return "".join(f"<p>{escape(p.strip()).replace(chr(10), '<br>')}</p>" for p in paragraphs if p)
