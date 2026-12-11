import tempfile
import unittest
from pathlib import Path

import database.database as database


class DatabaseTestCase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.original_path = database.DB_PATH
        database.DB_PATH = Path(self.tempdir.name) / "test.sqlite"
        database.inicializar_banco()

    def tearDown(self):
        database.DB_PATH = self.original_path
        self.tempdir.cleanup()

    def criar_contexto(self):
        cliente_id = database.registrar_cliente("Ana", "teste", "cliente-1")
        conversa_id = database.criar_conversa(cliente_id)
        produto_id = database.cadastrar_produto(
            "Notebook",
            "Notebook usado em bom estado",
            "usado",
            1000,
            preco_minimo=800,
        )
        return conversa_id, produto_id

    def test_mensagem_externa_e_idempotente(self):
        conversa_id, _ = self.criar_contexto()
        primeira = database.registrar_mensagem_recebida(
            conversa_id, "Olá", external_id="channel-1"
        )
        segunda = database.registrar_mensagem_recebida(
            conversa_id, "Olá duplicada", external_id="channel-1"
        )
        self.assertTrue(primeira[1])
        self.assertFalse(segunda[1])
        self.assertEqual(primeira[0], segunda[0])
        self.assertEqual(len(database.obter_historico_conversa(conversa_id)), 1)

    def test_negociacao_atualiza_precos_e_historico(self):
        conversa_id, produto_id = self.criar_contexto()
        negociacao_id = database.registrar_ou_atualizar_negociacao(
            conversa_id,
            produto_id,
            preco_proposto_cliente=750,
            preco_acordado=800,
        )
        database.registrar_ou_atualizar_negociacao(
            conversa_id,
            produto_id,
            status="aguardando_confirmacao",
            preco_final=800,
        )
        negociacao = database.listar_negociacoes(conversa_id)[0]
        self.assertEqual(negociacao["preco_proposto_cliente"], 750)
        self.assertEqual(negociacao["preco_acordado"], 800)
        self.assertEqual(negociacao["status"], "aguardando_confirmacao")
        self.assertGreaterEqual(
            len(database.consultar_historico_negociacao(negociacao_id)), 3
        )

    def test_outbox_tem_idempotencia_e_ciclo_de_envio(self):
        conversa_id, _ = self.criar_contexto()
        mensagem_id = database.salvar_mensagem(conversa_id, "user", "Oi")
        primeiro = database.enfileirar_resposta(
            conversa_id, mensagem_id, "Olá", "key-1"
        )
        segundo = database.enfileirar_resposta(
            conversa_id, mensagem_id, "Outra resposta", "key-1"
        )
        self.assertEqual(primeiro, segundo)
        item = database.listar_outbox_pendente()[0]
        self.assertTrue(database.reivindicar_outbox(item["id"]))
        database.marcar_outbox_enviada(item["id"], "sent-1")
        self.assertEqual(database.listar_outbox_pendente(), [])

    def test_outbox_pode_ser_reescrita_antes_da_confirmacao(self):
        conversa_id, _ = self.criar_contexto()
        mensagem_id = database.salvar_mensagem(conversa_id, "user", "Como pode fazer?")
        outbox_id = database.enfileirar_resposta(
            conversa_id,
            mensagem_id,
            "Resposta inicial",
            "key-reescrita",
        )
        self.assertTrue(database.atualizar_outbox_texto(outbox_id, "Resposta repensada"))
        item = database.listar_outbox_pendente()[0]
        self.assertEqual(item["texto"], "Resposta repensada")
        self.assertEqual(item["status"], "pendente")

        database.reivindicar_outbox(outbox_id)
        database.marcar_outbox_revisao(outbox_id, "teste")
        self.assertTrue(database.atualizar_outbox_texto(outbox_id, "Resposta revisada novamente"))
        item = database.listar_outbox_para_recuperacao()[0]
        self.assertEqual(item["texto"], "Resposta revisada novamente")
        self.assertEqual(item["status"], "pendente")

    def test_modo_humano_impede_automacao(self):
        conversa_id, _ = self.criar_contexto()
        self.assertTrue(database.atualizar_modo_atendimento(conversa_id, "humano", "operador"))
        self.assertFalse(database.conversa_pode_automatizar(conversa_id))

    def test_edicao_de_estoque_rejeita_saldo_desatualizado(self):
        _, produto_id = self.criar_contexto()
        self.assertTrue(database.atualizar_produto(produto_id, estoque=0))
        with self.assertRaisesRegex(ValueError, "estoque mudou"):
            database.atualizar_produto(produto_id, estoque=3, estoque_esperado=1)
        self.assertTrue(database.atualizar_produto(produto_id, descricao="Descrição revisada", estoque_esperado=1))
        self.assertEqual(database.obter_produto(produto_id)["estoque"], 0)


if __name__ == "__main__":
    unittest.main()
