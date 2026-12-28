from html import unescape
from html.parser import HTMLParser
import re


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "iframe", "object"):
            self.ignored += 1
        if tag == "br" and not self.ignored:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "iframe", "object"):
            self.ignored = max(0, self.ignored - 1)
        if tag == "p" and not self.ignored:
            self.parts.append("\n")

    def handle_data(self, value):
        if not self.ignored:
            self.parts.append(value)


def plain(value):
    parser = PlainText()
    parser.feed(re.sub(r"^(?:\\[rn])+|(?:\\[rn])+$", "", str(value or "")))
    # 不同 Python 版本对 EOF 处的半个标签处理不同，保留普通文本里的字面比较式。
    tail, before = parser.rawdata, len(parser.parts)
    parser.close()
    if not parser.ignored and len(parser.parts) == before and re.match(r"</?[A-Za-z]", tail):
        parser.parts.append(unescape(tail))
    return "".join(parser.parts).strip()
