import unittest

from products.research import (
    _deduplicar_resultados,
    _extrair_json,
    _montar_contexto_fontes,
    _normalizar_url,
    _parse_bing_rss,
)


class TestResearchHelpers(unittest.TestCase):
    def test_parse_json_direct(self):
        data = _extrair_json('{"nome":"Pioneer DEH-3UB"}')
        self.assertEqual(data["nome"], "Pioneer DEH-3UB")

    def test_parse_json_fenced(self):
        data = _extrair_json('```json\n{"nome":"Pioneer DEH-3UB"}\n```')
        self.assertEqual(data["nome"], "Pioneer DEH-3UB")

    def test_reject_invalid_json(self):
        with self.assertRaises(Exception):
            _extrair_json("sem json aqui")

    def test_deduplicate_and_reject_invalid_urls(self):
        results = [
            {"titulo": "Manual", "url": "https://example.com/manual", "trecho": "Specs"},
            {"titulo": "Manual duplicate", "url": "https://example.com/manual#top", "trecho": ""},
            {"titulo": "Bad", "url": "javascript:alert(1)", "trecho": ""},
            {"titulo": "Catalog", "url": "https://shop.example.org/p/1", "trecho": "Price"},
        ]
        out = _deduplicar_resultados(results)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["url"], "https://example.com/manual")

    def test_unwrap_duckduckgo_redirect(self):
        wrapped = "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fmanual"
        self.assertEqual(_normalizar_url(wrapped), "https://example.com/manual")

    def test_parse_bing_rss(self):
        rss = b'''<?xml version="1.0"?><rss version="2.0"><channel>
          <item><title>Pioneer DEH-3UB manual</title>
          <link>https://www.pioneer.example/manual</link>
          <description>Manual e especificacoes do aparelho.</description></item>
        </channel></rss>'''
        out = _parse_bing_rss(rss)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["titulo"], "Pioneer DEH-3UB manual")
        self.assertIn("especificacoes", out[0]["trecho"])

    def test_parse_bing_rss_invalid_xml(self):
        with self.assertRaises(Exception):
            _parse_bing_rss(b"<rss><channel><item>")

    def test_context_marks_sources_as_external_records(self):
        txt = _montar_contexto_fontes([{
            "titulo": "Manual oficial",
            "url": "https://example.com/manual",
            "trecho": "USB frontal",
        }])
        self.assertIn("FONTE 1", txt)
        self.assertIn("https://example.com/manual", txt)
        self.assertIn("USB frontal", txt)


if __name__ == "__main__":
    unittest.main()
