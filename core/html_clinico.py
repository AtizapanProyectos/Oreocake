from html import escape
from html.parser import HTMLParser


class _FragmentoClinico(HTMLParser):
    etiquetas = {'p', 'ul', 'ol', 'li', 'b', 'strong', 'em', 'i', 'h2', 'h3', 'h4', 'br'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.fragmentos = []

    def handle_starttag(self, tag, attrs):
        if tag in self.etiquetas:
            self.fragmentos.append(f'<{tag}>')

    def handle_endtag(self, tag):
        if tag in self.etiquetas and tag != 'br':
            self.fragmentos.append(f'</{tag}>')

    def handle_data(self, data):
        if self.cdata_elem is None:
            self.fragmentos.append(escape(data))


def html_clinico(texto):
    parser = _FragmentoClinico()
    parser.feed((texto or '').strip().replace('```html', '').replace('```', ''))
    parser.close()
    return ''.join(parser.fragmentos)
