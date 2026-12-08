import unittest
from decimal import Decimal
from unittest.mock import patch

from products.pricing import (
    calcular_parcelamento,
    calcular_preco,
    calcular_precos,
    formatar_preco,
)


class PricingTests(unittest.TestCase):
    def test_desconto_de_cinco_por_cento_arredonda_centavos(self):
        self.assertEqual(
            calcular_preco(597, modalidade="pix", preco_minimo=550),
            Decimal("567.15"),
        )

    def test_preco_minimo_apenas_limita_o_desconto(self):
        self.assertEqual(
            calcular_preco(350, modalidade="pix", preco_minimo=340),
            Decimal("340.00"),
        )
        self.assertEqual(
            calcular_preco(350, modalidade="cartao", preco_minimo=340),
            Decimal("350.00"),
        )

    def test_modalidades_tem_preco_cheio_e_descontado(self):
        precos = calcular_precos(100)
        self.assertEqual(precos["cartao"], Decimal("100.00"))
        self.assertEqual(precos["pix"], Decimal("95.00"))
        self.assertEqual(precos["dinheiro"], Decimal("95.00"))

    def test_desconto_configuravel(self):
        with patch("products.pricing.DESCONTO_PIX_DINHEIRO_PERCENTUAL", "10"):
            self.assertEqual(
                calcular_preco(100, modalidade="pix"),
                Decimal("90.00"),
            )

    def test_formata_moeda_brasileira(self):
        self.assertEqual(formatar_preco("1234.5"), "R$ 1.234,50")

    def test_parcelamento_de_280_fica_em_tres_parcelas(self):
        parcelamento = calcular_parcelamento(280)
        self.assertEqual(parcelamento["quantidade"], 3)
        self.assertEqual(parcelamento["valor_parcela"], Decimal("93.33"))
        self.assertTrue(parcelamento["sem_juros"])

    def test_parcelamento_respeita_teto_configurado(self):
        parcelamento = calcular_parcelamento(2000, max_parcelas=6)
        self.assertEqual(parcelamento["quantidade"], 6)
        self.assertEqual(parcelamento["valor_parcela"], Decimal("333.33"))


if __name__ == "__main__":
    unittest.main()
