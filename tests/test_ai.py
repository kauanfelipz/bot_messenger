import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from ai.assistant import (
    RESPOSTA_SOMENTE_VENDAS,
    _produtos_relevantes,
    _resposta_catalogo_direta,
    _resposta_fora_do_escopo,
    _eh_proposta_de_troca,
    _resposta_agendamento_retirada,
    _corrigir_oferta_retirada_fechada,
    _ack_final_apos_despedida,
    gerar_resposta,
)


class FakeModels:
    def generate_content(self, **kwargs):
        self.last_call = kwargs

        class Response:
            text = "Resposta segura"

        return Response()


class FakeClient:
    def __init__(self):
        self.models = FakeModels()


class RespostaTruncada:
    text = "Catalog:** 8 items"

    class Candidate:
        finish_reason = "STOP"

    candidates = [Candidate()]


class FakeModelsTruncados:
    def generate_content(self, **kwargs):
        class Response(RespostaTruncada):
            pass

        return Response()


class FakeClientTruncado:
    def __init__(self):
        self.models = FakeModelsTruncados()


class FakeModelsRecusando:
    def generate_content(self, **kwargs):
        class Response:
            text = "Olá! Não consegui identificar a qual produto você se refere."
            candidates = []

        return Response()


class FakeClientRecusando:
    def __init__(self):
        self.models = FakeModelsRecusando()


class AITestCase(unittest.TestCase):
    def setUp(self):
        self.resposta_salva = patch("ai.assistant.obter_resposta_duvida", return_value=None)
        self.registro_duvida = patch("ai.assistant.registrar_duvida", return_value=False)
        self.resposta_salva.start()
        self.registro_duvida.start()
        self.addCleanup(self.resposta_salva.stop)
        self.addCleanup(self.registro_duvida.stop)

    def test_combinacao_de_retirada_vai_para_whatsapp(self):
        with patch("ai.assistant.WHATSAPP_LOJA", "(31) 99999-0000"):
            resposta = gerar_resposta(
                "Posso buscar amanhã às 15h?",
                titulo_anuncio="Pioneer 3UB",
            )
        self.assertIn("WhatsApp da loja (31) 99999-0000", resposta)
        self.assertIn("confirmamos o melhor horário", resposta)
        self.assertNotIn("15h confirmado", resposta)

    def test_horario_de_funcionamento_nao_vira_agendamento(self):
        self.assertIsNone(_resposta_agendamento_retirada("Qual o horário da loja?"))

    def test_quando_posso_buscar_redireciona_para_whatsapp(self):
        self.assertIn(
            "WhatsApp da loja",
            _resposta_agendamento_retirada("Quando posso buscar o aparelho?"),
        )

    def test_pedir_retirada_depois_do_expediente_vai_para_whatsapp(self):
        agora = datetime(2026, 12, 11, 23, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
        with (
            patch("ai.assistant._agora_local", return_value=agora),
            patch("ai.assistant.WHATSAPP_LOJA", "(31) 99999-0000"),
        ):
            resposta = gerar_resposta(
                "Quero buscar o aparelho", titulo_anuncio="Pioneer 3UB",
            )
        self.assertIn("fora do horário", resposta)
        self.assertIn("WhatsApp da loja (31) 99999-0000", resposta)

    def test_reescreve_convite_de_retirada_gerado_com_loja_fechada(self):
        agora = datetime(2026, 12, 11, 23, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))
        with patch("ai.assistant.WHATSAPP_LOJA", ""):
            resposta = _corrigir_oferta_retirada_fechada(
                "O aparelho custa R$ 350,00. Quer retirar na loja hoje?", agora,
            )
        self.assertIn("O aparelho custa R$ 350,00", resposta)
        self.assertIn("fora do horário", resposta)
        self.assertIn("WhatsApp da loja", resposta)

    def test_gerar_resposta_corrige_convite_de_retirada_fora_de_horario(self):
        agora = datetime(2026, 12, 11, 23, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))

        class Models:
            def generate_content(self, **kwargs):
                class Response:
                    text = "O aparelho custa R$ 350,00. Quer retirar na loja hoje?"

                return Response()

        class Client:
            models = Models()

        produtos = [{
            "id": 1,
            "nome": "Pioneer DEH-3UB",
            "categoria": "Som automotivo",
            "descricao": "Aparelho de som",
            "condicao": "usado",
            "preco": 350,
            "preco_minimo": 300,
            "estoque": 1,
            "garantia": None,
            "pagamento": None,
            "entrega": None,
        }]
        with (
            patch("ai.assistant._agora_local", return_value=agora),
            patch("ai.assistant.obter_catalogo", return_value=produtos),
            patch("ai.assistant.obter_servicos", return_value=[]),
            patch("ai.assistant.WHATSAPP_LOJA", ""),
        ):
            resposta = gerar_resposta(
                "Tenho uma dúvida sobre o aparelho",
                titulo_anuncio="Pioneer DEH-3UB",
                cliente=Client(),
            )

        self.assertIn("O aparelho custa R$ 350,00", resposta)
        self.assertIn("fora do horário", resposta)
        self.assertIn("WhatsApp da loja", resposta)
        self.assertNotIn("Quer retirar na loja", resposta)

    def test_nao_repete_horario_ja_informado(self):
        resposta_anterior = (
            "Nosso horário de atendimento é de segunda a sexta, das 8h às 18h, "
            "e aos sábados, das 8h às 12h."
        )
        historico = [{"role": "assistant", "text": resposta_anterior}]
        resposta = gerar_resposta("Qual o horário da loja?", historico)
        self.assertNotEqual(resposta, resposta_anterior)
        self.assertIn("já está na mensagem acima", resposta)

    def test_acknowledgment_apos_despedida_nao_precisa_de_resposta(self):
        historico = [{
            "role": "assistant",
            "text": "Combinado, ficamos te aguardando às 15:30. Até já!",
        }]
        self.assertTrue(_ack_final_apos_despedida("👍", historico))
        self.assertTrue(_ack_final_apos_despedida("Valeu, obrigado!", historico))
        self.assertFalse(_ack_final_apos_despedida("Posso chegar às 16h?", historico))

    def test_nao_ignora_resposta_se_ultima_mensagem_tinha_pergunta(self):
        historico = [{
            "role": "assistant",
            "text": "Você gostaria de retirar na loja? Até já!",
        }]
        self.assertFalse(_ack_final_apos_despedida("👍", historico))

    def test_historico_completo_chega_ao_prompt_do_modelo(self):
        fake = FakeClient()
        produtos = [{
            "id": 1,
            "nome": "Produto",
            "categoria": "geral",
            "descricao": "Descrição cadastrada",
            "condicao": "novo",
            "preco": 100,
            "preco_minimo": 80,
            "estoque": 2,
            "garantia": None,
            "pagamento": None,
            "entrega": None,
        }]
        historico = [
            item
            for indice in range(15)
            for item in (
                {"role": "user", "text": f"Mensagem antiga {indice}"},
                {"role": "assistant", "text": f"Resposta salva {indice}"},
            )
        ]
        with (
            patch("ai.assistant.obter_catalogo", return_value=produtos),
            patch("ai.assistant.obter_servicos", return_value=[]),
        ):
            gerar_resposta(
                "Pode me explicar o item?",
                historico,
                titulo_anuncio="Produto",
                cliente=fake,
            )

        conteudo = fake.models.last_call["contents"]
        self.assertIn("Mensagem antiga 0", conteudo)
        self.assertIn("Resposta salva 14", conteudo)

    def test_combinacao_de_retirada_considera_historico(self):
        historico = [{"role": "user", "text": "Quero retirar na loja"}]
        with patch("ai.assistant.WHATSAPP_LOJA", ""):
            resposta = gerar_resposta("Pode ser amanhã?", historico)
        self.assertIn("WhatsApp da loja", resposta)
        self.assertNotIn("()", resposta)

    def test_gerador_pode_ser_testado_sem_chave_real(self):
        fake = FakeClient()
        with patch(
            "ai.assistant.listar_catalogo",
            return_value=[
                {
                    "id": 1,
                    "nome": "Produto",
                    "categoria": "geral",
                    "descricao": "Descrição",
                    "condicao": "novo",
                    "preco": 10,
                    "preco_minimo": 5,
                    "estoque": 1,
                    "garantia": None,
                    "pagamento": None,
                    "entrega": None,
                }
            ],
        ):
            resposta = gerar_resposta(
                "Gostaria de saber mais",
                [],
                titulo_anuncio="Produto",
                cliente=fake,
            )
        self.assertEqual(resposta, "Resposta segura")
        conteudo = fake.models.last_call["contents"]
        self.assertIn("Gostaria de saber mais", conteudo)
        self.assertIn("Produto", conteudo)
        self.assertNotIn('"preco_minimo"', conteudo)

    def test_fallback_consulta_catalogo_para_pergunta_de_preco(self):
        fake = FakeClientTruncado()
        with patch(
            "ai.assistant.listar_catalogo",
            return_value=[
                {
                    "id": 1,
                    "nome": "TS400 X4",
                    "categoria": "som",
                    "descricao": "Amplificador",
                    "condicao": "novo",
                    "preco": 219,
                    "preco_minimo": 100,
                    "estoque": 2,
                    "garantia": None,
                    "pagamento": None,
                    "entrega": None,
                }
            ],
        ):
            resposta = gerar_resposta(
                "Qual o valor?",
                [],
                titulo_anuncio="TS400",
                cliente=fake,
            )
        self.assertIn("219,00", resposta)

    def test_titulo_limita_contexto_a_um_unico_produto(self):
        produtos = [
            {
                "id": 1, "nome": "Ts400x4 Taramps", "categoria": "som",
                "descricao": "Amplificador", "condicao": "novo", "preco": 219,
                "estoque": 2,
            },
            {
                "id": 2, "nome": "Fonte 650W Husky", "categoria": "pc",
                "descricao": "Fonte", "condicao": "novo", "preco": 297,
                "estoque": 1,
            },
        ]
        resultado = _produtos_relevantes(produtos, "qual o valor?", "TS400X4")
        self.assertEqual(len(resultado), 1)
        self.assertEqual(resultado[0]["nome"], "Ts400x4 Taramps")

    def test_titulo_de_colecao_mantem_apenas_modelos_do_escopo(self):
        produtos = [
            {
                "id": 1, "nome": "Ts400x4 Taramps", "categoria": "Amplificador",
                "descricao": "Amplificador", "condicao": "novo", "preco": 219,
                "estoque": 2,
            },
            {
                "id": 2, "nome": "Ts400x4 Taramps", "categoria": "Amplificador",
                "descricao": "Duplicado", "condicao": "novo", "preco": 170,
                "estoque": 1,
            },
            {
                "id": 3, "nome": "DS800x4 Taramps", "categoria": "Amplificador",
                "descricao": "Amplificador", "condicao": "novo", "preco": 350,
                "estoque": 1,
            },
            {
                "id": 4, "nome": "Fonte 650W Husky", "categoria": "PC",
                "descricao": "Fonte", "condicao": "novo", "preco": 297,
                "estoque": 1,
            },
        ]
        resultado = _produtos_relevantes(produtos, "Quais produtos?", "Amplificador Taramps")
        self.assertEqual([produto["nome"] for produto in resultado], [
            "Ts400x4 Taramps", "DS800x4 Taramps"
        ])

    def test_disponibilidade_vem_diretamente_do_banco(self):
        resposta = _resposta_catalogo_direta(
            "Oi, esse item está disponível?",
            [{"nome": "DS800x4 Taramps", "preco": 350, "estoque": 2}],
        )
        self.assertEqual(resposta, "Sim, DS800x4 Taramps: disponível.")

    def test_anuncio_agrupado_lista_modelos_diretamente(self):
        resposta = _resposta_catalogo_direta(
            "Quais produtos vocês têm?",
            [
                {"nome": "DS800x4 Taramps", "preco": 350, "estoque": 2},
                {"nome": "Ts400x4 Taramps", "preco": 170, "estoque": 2},
                {"nome": "Outro Taramps", "preco": 100, "estoque": 0},
            ],
        )
        self.assertEqual(resposta, "DS800x4 Taramps - R$ 350,00\nTs400x4 Taramps - R$ 170,00")

    def test_saudacao_e_disponibilidade_generica_listam_so_os_produtos(self):
        produtos = [
            {"nome": "Pioneer DEH-6280BT", "preco": 549, "estoque": 2},
            {"nome": "Pioneer Golfinho DEH-P6000UB", "preco": 897, "estoque": 1},
        ]
        esperada = "Pioneer DEH-6280BT - R$ 549,00\nPioneer Golfinho DEH-P6000UB - R$ 897,00"
        for mensagem in ("Oi", "Tenho interesse!", "Ainda está disponível?"):
            with self.subTest(mensagem=mensagem):
                resposta = _resposta_catalogo_direta(mensagem, produtos)
                self.assertEqual(resposta, esperada)

    def test_modelo_parecido_mas_ausente_nao_mostra_a_lista(self):
        produtos = [
            {"nome": "Pioneer DEH-6280BT", "preco": 549, "estoque": 2},
            {"nome": "Pioneer Golfinho DEH-P6000UB", "preco": 897, "estoque": 1},
        ]
        with patch("ai.assistant.obter_catalogo", return_value=produtos):
            resposta = gerar_resposta(
                "Tem o modelo Pioneer DEH-6289BT?", titulo_anuncio="Som Pioneer",
                cliente=FakeClient(),
            )
        self.assertEqual(resposta, "Esse modelo não está disponível.")

    def test_modelo_exato_responde_apenas_sobre_ele(self):
        produtos = [
            {"nome": "Pioneer DEH-6280BT", "preco": 549, "estoque": 2},
            {"nome": "Pioneer Golfinho DEH-P6000UB", "preco": 897, "estoque": 1},
        ]
        with patch("ai.assistant.obter_catalogo", return_value=produtos):
            for pergunta in ("Tem o 6280BT?", "Tem o modelo DEH 6280 BT?"):
                with self.subTest(pergunta=pergunta):
                    resposta = gerar_resposta(pergunta, titulo_anuncio="Som Pioneer", cliente=FakeClient())
                    self.assertEqual(resposta, "Sim, Pioneer DEH-6280BT: disponível.")
            resposta = gerar_resposta(
                "Quanto custa o Golfinho no Pix?", titulo_anuncio="Som Pioneer", cliente=FakeClient(),
            )
            self.assertEqual(
                resposta,
                "Pioneer Golfinho DEH-P6000UB: R$ 852,15 no Pix — última unidade disponível.",
            )

    def test_cliente_pode_escolher_os_dois_modelos_depois_da_lista(self):
        produtos = [
            {"nome": "Pioneer DEH-6280BT", "preco": 549, "estoque": 2},
            {"nome": "Pioneer Golfinho DEH-P6000UB", "preco": 897, "estoque": 1},
        ]
        historico = [{"role": "assistant", "text": _resposta_catalogo_direta("Oi", produtos)}]
        with patch("ai.assistant.obter_catalogo", return_value=produtos):
            resposta = gerar_resposta("Quero os dois", historico, titulo_anuncio="Som Pioneer")
        self.assertIn("R$ 1.446,00 no cartão", resposta)
        self.assertIn("R$ 1.373,70 no Pix/dinheiro", resposta)

    def test_menor_preco_usa_valor_de_negociacao_sem_ir_para_ia(self):
        resposta = _resposta_catalogo_direta(
            "Qual o menor preço vc faz nele?",
            [{
                "nome": "Ryzen 5 5500",
                "preco": 597,
                "preco_minimo": 550,
                "estoque": 1,
            }],
        )
        self.assertEqual(
            resposta,
            "O melhor valor que consigo fazer no Ryzen 5 5500 é R$ 567,15 no Pix ou dinheiro — última unidade disponível.",
        )

    def test_preco_sem_modalidade_mostra_cartao_e_pix(self):
        resposta = _resposta_catalogo_direta(
            "Qual o preço?",
            [{
                "nome": "Ryzen 5 5500",
                "preco": 597,
                "preco_minimo": 550,
                "estoque": 1,
            }],
        )
        self.assertIn("cartão R$ 597,00", resposta)
        self.assertIn("em até 6x sem juros de R$ 99,50", resposta)
        self.assertIn("Pix/dinheiro R$ 567,15", resposta)
        self.assertNotIn("550,00", resposta)

    def test_preco_por_modalidade_mostra_somente_modalidade_solicitada(self):
        resposta = _resposta_catalogo_direta(
            "Quanto fica no Pix?",
            [{"nome": "Ryzen 5 5500", "preco": 597, "preco_minimo": 550}],
        )
        self.assertEqual(resposta, "Ryzen 5 5500: R$ 567,15 no Pix.")
        self.assertNotIn("cartão", resposta)

    def test_preco_no_cartao_informa_parcelamento(self):
        resposta = _resposta_catalogo_direta(
            "Quanto fica no cartão?",
            [{"nome": "Amplificador", "preco": 280, "preco_minimo": 250}],
        )
        self.assertEqual(
            resposta,
            "Amplificador: cartão R$ 280,00 em até 3x sem juros de R$ 93,33.",
        )

    def test_disponibilidade_nao_revela_quantidade_normalmente(self):
        resposta = _resposta_catalogo_direta(
            "Esse item está disponível?",
            [{"nome": "Amplificador", "preco": 280, "estoque": 2}],
        )
        self.assertEqual(resposta, "Sim, Amplificador: disponível.")
        self.assertNotIn("2", resposta)

    def test_disponibilidade_avisa_ultima_unidade(self):
        resposta = _resposta_catalogo_direta(
            "Esse item está disponível?",
            [{"nome": "Amplificador", "preco": 280, "estoque": 1}],
        )
        self.assertNotIn("última unidade disponível", resposta)
        self.assertNotIn("1 unidade", resposta)

    def test_quantidade_so_aparece_se_for_perguntada(self):
        resposta = _resposta_catalogo_direta(
            "Quantas unidades vocês têm?",
            [{"nome": "Amplificador", "preco": 280, "estoque": 2}],
        )
        self.assertEqual(resposta, "Sim, Amplificador: 2 unidades disponíveis.")

    def test_titulo_som_pioneer_exclui_acessorios_e_outras_marcas(self):
        produtos = [
            {"nome": "Pioneer 3UB", "categoria": "Som Automotivo"},
            {"nome": "Pioneer DEH-3050UB", "categoria": "CD Receiver"},
            {"nome": "Chicote Pioneer", "categoria": "Acessorios para som"},
            {"nome": "Voltimetro Simples", "categoria": "Som"},
            {"nome": "DS800x4 Taramps", "categoria": "Amplificadores de Som"},
        ]
        resultado = _produtos_relevantes(produtos, "Oi", "Som Pioneer's")
        self.assertEqual(
            [produto["nome"] for produto in resultado],
            ["Pioneer 3UB", "Pioneer DEH-3050UB"],
        )

    def test_piso_interno_so_e_usado_se_desconto_passar_dele(self):
        resposta = _resposta_catalogo_direta(
            "Qual o menor preço?",
            [{"nome": "Produto", "preco": 350, "preco_minimo": 340}],
        )
        self.assertEqual(
            resposta,
            "O melhor valor que consigo fazer no Produto é R$ 340,00 no Pix ou dinheiro.",
        )

    def test_troca_e_interceptada_antes_da_ia(self):
        self.assertTrue(_eh_proposta_de_troca("Aceita meu celular como parte do pagamento?"))
        self.assertEqual(gerar_resposta("Aceita troca?"), RESPOSTA_SOMENTE_VENDAS)

    def test_rejeita_fuga_da_ia_e_responde_disponibilidade_do_banco(self):
        fake = FakeClientRecusando()
        with patch(
            "ai.assistant.listar_catalogo",
            return_value=[
                {
                    "id": 1,
                    "nome": "DS800x4 Taramps",
                    "categoria": "Amplificador",
                    "descricao": "Amplificador",
                    "condicao": "novo",
                    "preco": 350,
                    "preco_minimo": 300,
                    "estoque": 2,
                    "garantia": None,
                    "pagamento": None,
                    "entrega": None,
                }
            ],
        ):
            resposta = gerar_resposta(
                "Oi, esse item está disponível?",
                [],
                titulo_anuncio="Amplificador DS800x4",
                cliente=fake,
            )
        self.assertEqual(resposta, "Sim, DS800x4 Taramps: disponível.")

    def test_detecta_resposta_fora_do_anuncio(self):
        permitido = [{"nome": "DS800x4 Taramps"}]
        catalogo = permitido + [{"nome": "Fonte 650W Husky"}]
        self.assertTrue(
            _resposta_fora_do_escopo(
                "Também temos a Fonte 650W Husky.", permitido, catalogo
            )
        )


if __name__ == "__main__":
    unittest.main()
