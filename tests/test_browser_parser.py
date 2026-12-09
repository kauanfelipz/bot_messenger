import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from browser import atendimento
from browser.atendimento import (
    ConversaInbox,
    MensagemVisivel,
    interpretar_aria_label,
    extrair_idade_conversa,
    interpretar_item_inbox,
    obter_identificacao_conversa,
    processar_mensagens_iniciais,
)


class BrowserParserTestCase(unittest.TestCase):
    def test_ignora_evento_de_anexo(self):
        self.assertIsNone(
            interpretar_aria_label(
                "Às 10:00, Cliente: Um anexo de conteúdo avançado anexado"
            )
        )

    def test_ignora_aviso_de_resposta_pendente(self):
        self.assertIsNone(
            interpretar_aria_label(
                "Às 10:00, Jorge: Jorge está aguardando a sua resposta."
            )
        )

    def test_le_mensagem_textual(self):
        mensagem = interpretar_aria_label("Às 10:01, Cliente: Oi")
        self.assertIsNotNone(mensagem)
        self.assertEqual(mensagem.texto, "Oi")
        self.assertEqual(mensagem.role, "user")

    def test_extrai_nome_e_titulo_do_anuncio(self):
        class Composer:
            @property
            def first(self):
                return self

            def get_attribute(self, nome):
                return "Escrever para João · TS400"

        class Pagina:
            def locator(self, seletor):
                return Composer()

        nome, chave, anuncio = obter_identificacao_conversa(Pagina())
        self.assertEqual(nome, "João")
        self.assertEqual(chave, "joão · ts400")
        self.assertEqual(anuncio, "TS400")

    def test_extrai_titulo_do_cartao_quando_composer_so_tem_cliente(self):
        class Elemento:
            def get_attribute(self, nome):
                return "" if nome != "aria-label" else "TS400 X4 Taramps"

            def inner_text(self, timeout=None):
                return "TS400 X4 Taramps"

        class Composer:
            @property
            def first(self):
                return self

            def get_attribute(self, nome):
                return "Escrever para Jorge"

        class Colecao:
            def count(self):
                return 1

            def nth(self, indice):
                return Elemento()

        class Pagina:
            def locator(self, seletor):
                if "contenteditable" in seletor:
                    return Composer()
                return Colecao()

        nome, chave, anuncio = obter_identificacao_conversa(Pagina())
        self.assertEqual(nome, "Jorge")
        self.assertEqual(anuncio, "TS400 X4 Taramps")
        self.assertIn("ts400", chave)

    def test_fallback_do_cabecalho_quando_composer_tem_rotulo_generico(self):
        class Elemento:
            def __init__(self, texto):
                self.texto = texto

            def get_attribute(self, nome):
                return None

            def inner_text(self, timeout=None):
                return self.texto

        class Colecao:
            def __init__(self, elementos):
                self.elementos = elementos

            def count(self):
                return len(self.elementos)

            def nth(self, indice):
                return self.elementos[indice]

        class Composer:
            @property
            def first(self):
                return self

            def get_attribute(self, nome):
                return "Escreva uma mensagem"

        class Pagina:
            def locator(self, seletor):
                if "contenteditable" in seletor:
                    return Composer()
                if seletor == "h2":
                    return Colecao([Elemento("Conversa intitulada Jorge · DS800x4 Taramps")])
                return Colecao([])

        nome, chave, anuncio = obter_identificacao_conversa(Pagina())
        self.assertEqual(nome, "Jorge")
        self.assertEqual(chave, "jorge · ds800x4 taramps")
        self.assertEqual(anuncio, "DS800x4 Taramps")

    def test_mensagem_inicial_recebe_titulo_do_anuncio(self):
        mensagem = MensagemVisivel(
            chave="msg-1",
            horario="10:00",
            remetente="Cliente",
            role="user",
            texto="Está disponível?",
        )
        with patch(
            "browser.atendimento.receber_e_processar",
            return_value=SimpleNamespace(resposta="Sim", outbox_id=1, motivo=None),
        ) as receber, patch("browser.atendimento.salvar_mensagem"), patch(
            "browser.atendimento.enviar_com_confirmacao"
        ):
            processar_mensagens_iniciais(
                object(), "conv-1", [mensagem], "DS800x4 Taramps", auto_enviar=True
            )
        self.assertEqual(receber.call_args.kwargs["titulo_anuncio"], "DS800x4 Taramps")

    def test_envia_lista_com_quebras_em_uma_unica_mensagem(self):
        pagina = Mock()
        composer = pagina.locator.return_value.first
        resposta = "Pioneer DEH-6280BT - R$ 549,00\nPioneer Golfinho - R$ 897,00"
        with (
            patch.object(atendimento, "_registrar_outbox_ja_enviada", return_value=False),
            patch.object(atendimento, "conversa_pode_automatizar", return_value=True),
            patch.object(atendimento, "reivindicar_outbox", return_value=True),
            patch.object(atendimento, "_localizar_resposta_no_dom"),
            patch.object(atendimento, "salvar_mensagem"),
            patch.object(atendimento, "confirmar_outbox_enviada"),
            patch("builtins.print"),
        ):
            self.assertTrue(atendimento.enviar_com_confirmacao(
                pagina, "conv-1", 1, resposta, auto_enviar=True,
            ))
        self.assertEqual(composer.method_calls, [
            call.click(),
            call.fill(""),
            call.press_sequentially("Pioneer DEH-6280BT - R$ 549,00", delay=atendimento.ATRASO_DIGITACAO_MS),
            call.press("Shift+Enter"),
            call.press_sequentially("Pioneer Golfinho - R$ 897,00", delay=atendimento.ATRASO_DIGITACAO_MS),
            call.press("Enter"),
        ])

    def test_identifica_conversa_nao_lida_por_href_e_rotulo(self):
        item = interpretar_item_inbox(
            "/messages/t/123",
            aria_label="Jorge, nova mensagem: Qual o valor?",
            texto="Jorge\nQual o valor?",
        )
        self.assertIsInstance(item, ConversaInbox)
        self.assertEqual(item.chave, "/messages/t/123")
        self.assertEqual(item.rotulo, "Jorge, nova mensagem: Qual o valor?")
        self.assertTrue(item.nao_lida)

    def test_ignora_link_de_anuncio_como_conversa(self):
        self.assertIsNone(
            interpretar_item_inbox(
                "/marketplace/item/123",
                aria_label="DS800x4 Taramps",
            )
        )

    def test_janela_de_atendimento_e_de_doze_horas(self):
        self.assertEqual(extrair_idade_conversa("Cliente · Produto · 7 min"), 7 * 60)
        self.assertEqual(extrair_idade_conversa("Cliente · Produto · 2h"), 2 * 60 * 60)
        self.assertEqual(extrair_idade_conversa("Cliente · Produto · ontem"), 24 * 60 * 60)
        self.assertIsNone(extrair_idade_conversa("Cliente · Produto · 12 de março"))
        dentro = interpretar_item_inbox(
            "/marketplace/t/124",
            aria_label="Conversa: Cliente · Produto",
            texto="Cliente · Produto\nCliente: Oi\n·\n1h",
        )
        limite = interpretar_item_inbox(
            "/marketplace/t/125",
            aria_label="Conversa: Cliente · Produto",
            texto="Cliente · Produto\nCliente: Oi\n·\n2h",
        )
        self.assertTrue(dentro.dentro_janela_2h)
        self.assertFalse(limite.dentro_janela_2h)
        self.assertTrue(limite.dentro_janela_12h)
        item = interpretar_item_inbox(
            "/marketplace/t/123",
            aria_label="Conversa em grupo: Cliente · Produto",
            texto="Cliente · Produto\nCliente: Oi\n·\n3 dias",
        )
        self.assertIsNotNone(item)
        self.assertFalse(item.dentro_janela_2h)
        self.assertFalse(item.dentro_janela_12h)


if __name__ == "__main__":
    unittest.main()
