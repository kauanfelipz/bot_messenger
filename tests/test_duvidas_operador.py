import tempfile
import unittest
from pathlib import Path

from ai.assistant import _chave_duvida, _pedir_informacao_ao_operador, RESPOSTA_SEM_CADASTRO
from database import database


class DuvidasOperadorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original = database.DB_PATH
        database.DB_PATH = Path(self.tmp.name) / "teste.sqlite"
        database.inicializar_banco()

    def tearDown(self):
        database.DB_PATH = self.original
        self.tmp.cleanup()

    def test_pergunta_uma_vez_e_reutiliza_resposta_no_mesmo_anuncio(self):
        pergunta = "Tem controle remoto?"
        titulo = "Pioneer 3UB"
        self.assertEqual(_pedir_informacao_ao_operador(pergunta, titulo), RESPOSTA_SEM_CADASTRO)
        self.assertEqual(_pedir_informacao_ao_operador(pergunta, titulo), RESPOSTA_SEM_CADASTRO)
        pendentes = database.listar_duvidas_pendentes()
        self.assertEqual(len(pendentes), 1)
        self.assertTrue(database.responder_duvida(pendentes[0]["id"], "Acompanha controle remoto."))
        self.assertEqual(
            database.obter_resposta_duvida(_chave_duvida(pergunta, titulo)),
            "Acompanha controle remoto.",
        )
        self.assertNotEqual(_chave_duvida(pergunta, titulo), _chave_duvida(pergunta, "Outro Pioneer"))


if __name__ == "__main__":
    unittest.main()
