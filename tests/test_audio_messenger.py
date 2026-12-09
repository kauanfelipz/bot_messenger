import io
import json
import os
import tempfile
import threading
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

from ai import transcricao
from ai.assistant import IAIndisponivelError, RESPOSTA_SOMENTE_VENDAS
from browser import atendimento
from browser.audio import _baixar_fonte
from database import database
from services import atendimento as servico


def wav_teste():
    arquivo = io.BytesIO()
    with wave.open(arquivo, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x01\x00" * 800)
    return arquivo.getvalue()


class TranscricaoTestCase(unittest.TestCase):
    def cliente(self, texto):
        cliente = Mock()
        cliente.models.generate_content.return_value.text = json.dumps(
            {"transcricao": texto}, ensure_ascii=False,
        )
        cliente.models.generate_content.return_value.candidates = []
        return cliente

    def test_transcreve_usando_o_modelo_configurado_e_os_bytes(self):
        texto = "Quanto custa o Galaxy S24 256 GB? É R$ 2.499 no Pix?"
        cliente = self.cliente(texto)
        dados = wav_teste()

        self.assertEqual(transcricao.transcrever_audio(dados, cliente=cliente), texto)
        chamada = cliente.models.generate_content.call_args.kwargs
        self.assertEqual(chamada["model"], transcricao.GEMINI_AUDIO_MODEL)
        self.assertEqual(chamada["contents"][1].inline_data.data, dados)
        self.assertEqual(chamada["contents"][1].inline_data.mime_type, "audio/wav")
        self.assertIn("Não responda perguntas", chamada["config"].system_instruction)
        self.assertIsNone(chamada["config"].tools)

    def test_rejeita_arquivo_invalido_ou_truncado_antes_do_gemini(self):
        cliente = self.cliente("texto")
        for dados in (b"", b"<html>login</html>", wav_teste()[:-10]):
            with self.subTest(tamanho=len(dados)), self.assertRaises(transcricao.AudioInvalidoError):
                transcricao.transcrever_audio(dados, cliente=cliente)
        cliente.models.generate_content.assert_not_called()

    def test_audio_inaudivel_e_transcricao_parcial(self):
        cliente = self.cliente("[inaudível].")
        with self.assertRaises(transcricao.AudioInvalidoError):
            transcricao.transcrever_audio(wav_teste(), cliente=cliente)
        cliente = self.cliente("Galaxy [inaudível], cento e vinte reais.")
        self.assertIn("[inaudível]", transcricao.transcrever_audio(wav_teste(), cliente=cliente))

    def test_falha_de_conexao_nao_expoe_erro_bruto(self):
        cliente = self.cliente("")
        cliente.models.generate_content.side_effect = ConnectionError("credencial=privada")
        with self.assertRaises(IAIndisponivelError) as erro:
            transcricao.transcrever_audio(wav_teste(), cliente=cliente)
        self.assertNotIn("credencial", str(erro.exception))


class AtendimentoAudioTestCase(unittest.TestCase):
    def setUp(self):
        pasta = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(database, "DB_PATH", Path(pasta) / "teste.db"))
        database.inicializar_banco()
        cliente_id = database.registrar_cliente("Cliente Teste")
        self.conversa_id = database.criar_conversa(cliente_id)
        self.anuncio = "Celular Galaxy S24"
        database.cadastrar_produto(
            self.anuncio, "256 GB", "novo", 1000, preco_minimo=900, estoque=4,
        )

    def processar_audio(self, chave="mid.audio", carregar=None):
        return servico.receber_e_processar(
            self.conversa_id, servico.AUDIO_PENDENTE,
            origem=servico.ORIGEM_AUDIO_MESSENGER, external_id=chave,
            titulo_anuncio=self.anuncio, carregar_audio=carregar or wav_teste,
        )

    def test_pergunta_pix_por_audio_e_texto_usam_o_mesmo_preco(self):
        pergunta = "Quanto fica esse celular no Pix?"
        with patch.object(servico, "transcrever_audio", return_value=pergunta) as transcrever:
            audio = self.processar_audio()
            texto = servico.receber_e_processar(
                self.conversa_id, pergunta, external_id="texto", titulo_anuncio=self.anuncio,
            )
            duplicata = self.processar_audio()
        self.assertIn("950", audio.resposta)
        self.assertNotIn("900", audio.resposta)
        self.assertEqual(audio.resposta, texto.resposta)
        self.assertFalse(duplicata.processada)
        transcrever.assert_called_once()
        origem = database.obter_mensagem(audio.mensagem_id)
        self.assertEqual(origem["texto"], pergunta)
        self.assertEqual(origem["external_id"], "mid.audio")
        self.assertEqual(origem["status"], "processada")
        outbox = next(item for item in database.listar_outbox_para_recuperacao() if item["id"] == audio.outbox_id)
        self.assertEqual(outbox["mensagem_origem_id"], audio.mensagem_id)
        self.assertEqual(outbox["mensagem_origem_external_id"], "mid.audio")
        self.assertTrue(outbox["reconciliar_por_id"])

    def test_proposta_de_troca_por_audio(self):
        with patch.object(servico, "transcrever_audio", return_value=(
            "Boa tarde, você aceita meu videogame na troca desse celular?"
        )):
            self.assertEqual(self.processar_audio().resposta, RESPOSTA_SOMENTE_VENDAS)

    def test_invalido_inaudivel_e_falha_de_captura_pedem_nova_mensagem(self):
        invalido = self.processar_audio(chave="invalido", carregar=lambda: b"html")
        with patch.object(servico, "transcrever_audio", side_effect=transcricao.AudioInvalidoError):
            inaudivel = self.processar_audio(chave="inaudivel")
        with patch.object(atendimento, "_ler_linhas_com_audio", return_value=[]):
            falha = self.processar_audio(
                chave="faltando", carregar=lambda: atendimento._carregar_audio_mensagem(Mock(), "faltando"),
            )
        for resultado in (invalido, inaudivel, falha):
            self.assertEqual(resultado.resposta, servico.RESPOSTA_AUDIO_INCOMPREENSIVEL)
            self.assertEqual(database.obter_mensagem(resultado.mensagem_id)["texto"], servico.AUDIO_INCOMPREENSIVEL)

    def test_conexao_falha_e_audio_pode_ser_reprocessado_sem_duplicar(self):
        texto = "Quanto custa esse celular no cartão?"
        with patch.object(servico, "transcrever_audio", side_effect=IAIndisponivelError):
            with self.assertRaises(IAIndisponivelError):
                self.processar_audio()
        registro = database.obter_mensagem_por_external_id(self.conversa_id, "mid.audio")
        self.assertEqual(registro["status"], "falha")
        self.assertEqual(database.listar_outbox_para_recuperacao(), [])
        with patch.object(servico, "transcrever_audio", return_value=texto):
            resultado = self.processar_audio()
        self.assertEqual(registro["id"], resultado.mensagem_id)
        self.assertEqual(len(database.listar_outbox_para_recuperacao()), 1)

    def test_transcricao_confirmada_e_reutilizada_se_a_resposta_falhar(self):
        gerador = Mock(side_effect=IAIndisponivelError("indisponível"))
        with patch.object(servico, "transcrever_audio", return_value="Ainda está disponível?") as transcrever:
            with self.assertRaises(IAIndisponivelError):
                servico.receber_e_processar(
                    self.conversa_id, servico.AUDIO_PENDENTE,
                    origem=servico.ORIGEM_AUDIO_MESSENGER, external_id="mid.audio",
                    carregar_audio=wav_teste, gerador=gerador,
                )
            self.assertTrue(self.processar_audio().processada)
        transcrever.assert_called_once()

    def test_dois_workers_reivindicam_o_mesmo_clipe_uma_vez(self):
        iniciou = threading.Event()
        liberar = threading.Event()

        def carregar():
            iniciou.set()
            liberar.wait(timeout=5)
            return wav_teste()

        with patch.object(servico, "transcrever_audio", return_value="Qual o preço no Pix?") as transcrever:
            with ThreadPoolExecutor(max_workers=2) as executor:
                primeira = executor.submit(self.processar_audio, carregar=carregar)
                try:
                    self.assertTrue(iniciou.wait(timeout=5))
                    segunda = executor.submit(self.processar_audio, carregar=carregar)
                    self.assertFalse(segunda.result(timeout=5).processada)
                finally:
                    liberar.set()
                self.assertTrue(primeira.result(timeout=5).processada)
        transcrever.assert_called_once()

    def test_texto_durante_transcricao_e_audio_do_vendedor_em_somente_leitura(self):
        cliente = atendimento.MensagemVisivel("mid.1", "10:00", "Cliente", "user", servico.AUDIO_PENDENTE, True)
        pessoal = atendimento.MensagemVisivel("mid.0", "09:58", "Você", "assistant", servico.AUDIO_PENDENTE, True)
        texto = atendimento.interpretar_aria_label("Às 10:01, Cliente: Aceita troca?")
        pagina = Mock()
        with (
            patch.object(atendimento, "MODO_SOMENTE_LEITURA", True),
            patch.object(atendimento, "ler_mensagens_visiveis", return_value=[pessoal, cliente, texto]),
            patch.object(atendimento, "_carregar_audio_mensagem", return_value=wav_teste()) as carregar,
            patch.object(servico, "transcrever_audio", return_value="Qual o preço no Pix?"),
        ):
            self.assertTrue(atendimento.processar_mensagens_iniciais(
                pagina, self.conversa_id, [pessoal, cliente], self.anuncio, auto_enviar=True,
            ))
        carregar.assert_called_once_with(pagina, "mid.1")
        pagina.locator.assert_not_called()
        itens = database.listar_outbox_para_recuperacao()
        self.assertEqual(len(itens), 2)
        self.assertTrue(all(item["status"] == "revisao" for item in itens))
        self.assertEqual(itens[1]["texto"], RESPOSTA_SOMENTE_VENDAS)

    def test_outbox_reconcilia_audio_por_id_e_nao_reaproveita_resposta_de_outro_item(self):
        item = self.processar_audio(carregar=lambda: b"invalido")
        outro = self.processar_audio(chave="mid.outro", carregar=lambda: b"invalido")
        origem = atendimento.MensagemVisivel("mid.audio", "10:00", "Cliente", "user", servico.AUDIO_PENDENTE, True)
        segunda = atendimento.MensagemVisivel("mid.outro", "10:00", "Cliente", "user", servico.AUDIO_PENDENTE, True)
        resposta = atendimento.MensagemVisivel("saida", "10:02", "Você", "assistant", item.resposta)
        with patch.object(atendimento, "ler_mensagens_visiveis", return_value=[origem, segunda, resposta]):
            self.assertTrue(atendimento._registrar_outbox_ja_enviada(
                Mock(), self.conversa_id, item.outbox_id, item.resposta,
                external_id_origem=origem.chave,
            ))
            self.assertFalse(atendimento._registrar_outbox_ja_enviada(
                Mock(), self.conversa_id, outro.outbox_id, outro.resposta,
                external_id_origem=segunda.chave,
            ))
        self.assertEqual(database.listar_outbox_para_recuperacao()[0]["id"], outro.outbox_id)


class CapturaContextoTestCase(unittest.TestCase):
    def test_busca_autenticada_usa_o_contexto_e_libera_resposta(self):
        pagina = Mock()
        pagina.evaluate.return_value = None
        resposta = pagina.context.request.get.return_value
        dados = wav_teste()
        resposta.status = 206
        resposta.headers = {"content-range": f"bytes 0-{len(dados)-1}/{len(dados)}"}
        resposta.body.return_value = dados
        url = "https://example.fbcdn.net/clipe?assinatura=teste"
        self.assertEqual(_baixar_fonte(pagina, url), dados)
        self.assertEqual(pagina.context.request.get.call_args.args, (url,))
        resposta.dispose.assert_called_once()

    def test_ignora_resposta_parcial_e_nao_busca_links_de_terceiros(self):
        pagina = Mock()
        pagina.evaluate.return_value = None
        resposta = pagina.context.request.get.return_value
        resposta.status = 206
        resposta.headers = {"content-range": "bytes 0-24/100"}
        self.assertIsNone(_baixar_fonte(pagina, "https://example.fbcdn.net/clipe"))
        self.assertIsNone(_baixar_fonte(pagina, "https://fbcdn.net.example.org/clipe"))
        resposta.body.assert_not_called()
        pagina.context.request.get.assert_called_once()


@unittest.skipUnless(os.getenv("TESTAR_PLAYWRIGHT") == "1", "Requer Chromium Playwright local")
class CapturaPlaywrightTestCase(unittest.TestCase):
    def test_le_texto_e_captura_blob_criado_ao_reproduzir_em_player_destacado(self):
        amostra = list(wav_teste())
        with sync_playwright() as playwright:
            with playwright.chromium.launch(headless=True) as navegador:
                pagina = navegador.new_page()
                pagina.set_content("""
                    <div data-scope="messages_table" aria-label="Às 10:00, Cliente: Oi"></div>
                    <div data-scope="messages_table" data-message-id="mid.saida"
                         aria-label="Às 10:00, Você: Áudio">
                      <button aria-label="Reproduzir"></button>
                      <div role="slider" aria-label="Posição do áudio"></div>
                    </div>
                    <div data-scope="messages_table" data-message-id="mid.entrada"
                         aria-label="Às 10:01, Cliente: Áudio">
                      <button aria-label="Reproduzir"></button>
                      <div role="slider" aria-label="Posição do áudio"></div>
                    </div>
                """)
                pagina.evaluate("""dados => {
                    document.querySelector('[data-message-id="mid.entrada"] button').onclick = () => {
                        const arquivo = new Blob([Uint8Array.from(dados)], {type: 'audio/wav'});
                        const audio = new Audio(URL.createObjectURL(arquivo));
                        audio.play();
                    };
                }""", amostra)
                with patch.object(atendimento, "ATENDER_AUDIO_MESSENGER", True):
                    texto, enviado, recebido = atendimento.ler_mensagens_visiveis(pagina)
                self.assertEqual(texto.texto, "Oi")
                self.assertFalse(texto.audio)
                self.assertEqual((enviado.role, recebido.role), ("assistant", "user"))
                self.assertTrue(enviado.audio and recebido.audio)
                self.assertEqual(recebido.chave, "mid.entrada")
                self.assertEqual(atendimento._carregar_audio_mensagem(pagina, recebido.chave), wav_teste())
                with self.assertRaises(transcricao.AudioInvalidoError):
                    atendimento._carregar_audio_mensagem(pagina, enviado.chave)


if __name__ == "__main__":
    unittest.main()
