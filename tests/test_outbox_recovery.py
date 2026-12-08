import tempfile
import unittest
from pathlib import Path

from database import database


class OutboxRecoveryDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.tmp.name) / "teste.db"
        database.inicializar_banco()
        cliente_id = database.registrar_cliente(
            nome="Cliente Teste",
            canal="teste",
            identificador_externo="cliente teste · produto x",
        )
        self.conversa_id = database.criar_conversa(
            cliente_id,
            origem="teste",
            titulo_anuncio="Produto X",
        )
        mensagem_id, criada = database.registrar_mensagem_recebida(
            self.conversa_id,
            "Ainda está disponível?",
            external_id="entrada-1",
            origem="teste",
        )
        self.assertTrue(criada)
        self.outbox_id = database.enfileirar_resposta(
            self.conversa_id,
            mensagem_id,
            "Sim, está disponível.",
        )

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.tmp.cleanup()

    def test_lista_outbox_com_dados_da_conversa(self):
        itens = database.listar_outbox_para_recuperacao()
        self.assertEqual(len(itens), 1)
        item = itens[0]
        self.assertEqual(item["id"], self.outbox_id)
        self.assertEqual(item["status"], "pendente")
        self.assertEqual(item["cliente_nome"], "Cliente Teste")
        self.assertEqual(
            item["identificador_externo"],
            "cliente teste · produto x",
        )

    def test_revisao_nao_vira_pendente_sem_decisao_explicita(self):
        database.reivindicar_outbox(self.outbox_id)
        database.marcar_outbox_revisao(
            self.outbox_id,
            "Envio interrompido; conferir canal.",
        )

        itens = database.listar_outbox_para_recuperacao()
        self.assertEqual(itens[0]["status"], "revisao")
        self.assertFalse(database.reivindicar_outbox(self.outbox_id))

        self.assertTrue(database.reabrir_outbox_para_envio(self.outbox_id))
        self.assertTrue(database.reivindicar_outbox(self.outbox_id))

    def test_itens_enviados_nao_entram_na_recuperacao(self):
        database.marcar_outbox_enviada(self.outbox_id, "saida-1")
        self.assertEqual(database.listar_outbox_para_recuperacao(), [])


if __name__ == "__main__":
    unittest.main()
