import tempfile
import unittest
from pathlib import Path

import database.database as database
from services.atendimento import receber_e_processar
from services.outbox import processar_outbox


class ServicesTestCase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.original_path = database.DB_PATH
        database.DB_PATH = Path(self.tempdir.name) / "test.sqlite"
        database.inicializar_banco()
        cliente_id = database.registrar_cliente("Bruno", "teste", "cliente-2")
        self.conversa_id = database.criar_conversa(cliente_id)
        database.cadastrar_produto("Mesa", "Mesa usada", "usado", 200)

    def tearDown(self):
        database.DB_PATH = self.original_path
        self.tempdir.cleanup()

    def test_receber_e_processar_chama_gerador_uma_vez(self):
        chamadas = []

        def gerador(texto, historico, **kwargs):
            chamadas.append((texto, historico, kwargs))
            return "Resposta mock"

        resultado = receber_e_processar(
            self.conversa_id,
            "Tenho interesse",
            external_id="msg-1",
            titulo_anuncio="TS400",
            gerador=gerador,
        )
        duplicada = receber_e_processar(
            self.conversa_id,
            "Tenho interesse",
            external_id="msg-1",
            gerador=gerador,
        )
        self.assertTrue(resultado.processada)
        self.assertEqual(resultado.resposta, "Resposta mock")
        self.assertFalse(duplicada.processada)
        self.assertEqual(len(chamadas), 1)
        self.assertEqual(chamadas[0][2]["titulo_anuncio"], "TS400")
        self.assertEqual(database.listar_outbox_pendente()[0]["texto"], "Resposta mock")

    def test_historico_completo_chega_ao_gerador(self):
        for indice in range(15):
            database.salvar_mensagem(
                self.conversa_id, "user", f"Mensagem do cliente {indice}"
            )
            database.salvar_mensagem(
                self.conversa_id, "assistant", f"Resposta anterior {indice}"
            )

        chamadas = []

        def gerador(texto, historico, **kwargs):
            chamadas.append((texto, historico))
            return "Resposta nova"

        receber_e_processar(
            self.conversa_id,
            "Minha nova pergunta",
            external_id="msg-historico-completo",
            gerador=gerador,
        )

        historico_recebido = chamadas[0][1]
        self.assertEqual(len(historico_recebido), 30)
        self.assertEqual(historico_recebido[0]["text"], "Mensagem do cliente 0")
        self.assertEqual(historico_recebido[-1]["text"], "Resposta anterior 14")

    def test_reacao_apos_despedida_marca_mensagem_sem_criar_outbox(self):
        database.salvar_mensagem(
            self.conversa_id,
            "assistant",
            "Combinado! Ficamos te aguardando às 15:30 na loja. Até já!",
        )
        chamadas = []

        def gerador(texto, historico, **kwargs):
            chamadas.append(texto)
            return "Resposta desnecessária"

        resultado = receber_e_processar(
            self.conversa_id,
            "👍",
            external_id="reacao-final",
            gerador=gerador,
        )

        self.assertTrue(resultado.processada)
        self.assertIsNone(resultado.resposta)
        self.assertIsNone(resultado.outbox_id)
        self.assertEqual(resultado.motivo, "acknowledgement_after_farewell")
        self.assertEqual(chamadas, [])
        self.assertEqual(database.listar_outbox_pendente(), [])

    def test_outbox_captura_falha_do_canal(self):
        resultado = receber_e_processar(
            self.conversa_id,
            "Oi",
            external_id="msg-2",
            gerador=lambda texto, historico, **kwargs: "Olá",
        )

        def enviador(_item):
            raise RuntimeError("canal indisponível")

        estados = processar_outbox(enviador)
        self.assertEqual(estados, [(resultado.outbox_id, "falha")])
        self.assertEqual(database.listar_outbox_pendente()[0]["status"], "falha")


if __name__ == "__main__":
    unittest.main()
