import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from catalogo_cli import atualizar_descricao_pesquisando
from products.research import (
    PesquisaProdutoError,
    _deduplicar_resultados,
    _extrair_json,
    _montar_contexto_fontes,
    _normalizar_url,
    _parse_bing_rss,
    buscar_na_web,
    pesquisar_produto_online,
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

    def test_consulta_secundaria_prioriza_codigo_exato_apesar_de_resultados_suficientes(self):
        errado = {"titulo": "Pioneer DEH-3UBX", "url": "https://example.com/outro", "trecho": "Manual"}
        exato = {"titulo": "Pioneer DEH 3UB", "url": "https://example.com/manual", "trecho": "USB"}
        with patch("products.research._buscar_ddgs", side_effect=[[errado], [exato]]) as busca:
            resultados, _ = buscar_na_web("Pioneer DEH-3UB", max_resultados=1)
        self.assertEqual(busca.call_count, 2)
        self.assertEqual(resultados, [exato])

    def test_links_exigem_leitura_e_citacao_para_confirmar_descricao(self):
        link = "https://example.com/manual.pdf"
        inacessivel = "https://example.com/bloqueado"
        dados = {
            "correspondencia": "confirmada", "nome": "Pioneer DEH-3UB",
            "categoria": "Som automotivo", "descricao": "Reproduz músicas por USB.",
            "fontes_relevantes": [1, 2],
        }
        metadados = {"url_metadata": [
            {"retrieved_url": link, "url_retrieval_status": "URL_RETRIEVAL_STATUS_SUCCESS"},
            {"retrieved_url": inacessivel, "url_retrieval_status": "URL_RETRIEVAL_STATUS_ERROR"},
        ]}
        resposta = SimpleNamespace(
            text=json.dumps(dados), candidates=[{"url_context_metadata": metadados}]
        )
        with (
            patch("products.research.buscar_na_web") as buscar,
            patch("products.research._ler_configuracao", return_value=("fake", "fake")),
            patch("google.genai.Client") as cliente,
        ):
            gerar = cliente.return_value.models.generate_content
            gerar.return_value = resposta
            with self.assertRaisesRegex(PesquisaProdutoError, "fontes acessíveis"):
                pesquisar_produto_online("Pioneer DEH-3UB", links=[link, inacessivel])
            dados["fontes_relevantes"] = [1]
            resposta.text = json.dumps(dados)
            resultado = pesquisar_produto_online("Pioneer DEH-3UB", links=[link, inacessivel])
            self.assertIsNotNone(gerar.call_args.kwargs["config"].tools[0].url_context)
            self.assertIn(link, gerar.call_args.kwargs["contents"])
            buscar.assert_not_called()
            resposta.candidates = []
            with self.assertRaisesRegex(PesquisaProdutoError, "não conseguiu ler"):
                pesquisar_produto_online("Pioneer DEH-3UB", links=[link])
        self.assertEqual(resultado["fontes"], [{"titulo": "example.com", "url": link}])
        self.assertEqual(resultado["links_indisponiveis"], [inacessivel])

    def test_atualizacao_repete_a_pesquisa_com_link_e_edita_so_a_descricao(self):
        termo = "Pioneer DEH-3UB"
        link = "https://example.com/manual.pdf"
        dados = {
            "correspondencia": "confirmada", "nome": termo, "marca": "Pioneer",
            "categoria": "Som automotivo", "descricao": "Reproduz músicas por USB.",
            "especificacoes": ["USB frontal"], "fontes": [{"titulo": "Manual", "url": link}],
        }
        with (
            patch("catalogo_cli.obter_detalhes", return_value={"nome": termo}),
            patch("catalogo_cli.pesquisar_produto_online") as pesquisar,
            patch("catalogo_cli.editar_produto", return_value=True) as editar,
            patch("catalogo_cli.salvar_fontes_produto") as salvar_fontes,
            patch("builtins.input", side_effect=["42", "", link, "s", ""]),
            patch("builtins.print"),
        ):
            pesquisar.side_effect = [PesquisaProdutoError("Busca indisponível"), dados]
            atualizar_descricao_pesquisando()
        pesquisar.assert_called_with(termo, links=[link])
        editar.assert_called_once_with(
            42, descricao="Reproduz músicas por USB.\n\nEspecificações\n- USB frontal"
        )
        salvar_fontes.assert_called_once_with(42, dados["fontes"])


if __name__ == "__main__":
    unittest.main()
