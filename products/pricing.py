"""Cálculo de preços comerciais exibíveis ao cliente.

O catálogo guarda o preço cheio e, opcionalmente, um piso interno de
negociação. Este módulo é o único lugar que transforma esses dados em preços
por modalidade de pagamento. O piso nunca é retornado diretamente: ele só é
usado para impedir que o desconto configurado gere um valor abaixo do limite
comercial.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from config import (
    DESCONTO_PIX_DINHEIRO_PERCENTUAL,
    MAX_PARCELAS_SEM_JUROS,
    VALOR_ALVO_PARCELA_CARTAO,
)


CENTAVOS = Decimal("0.01")
MODALIDADES = {"cartao", "pix", "dinheiro"}


def _decimal(valor: Any, nome: str) -> Decimal:
    try:
        resultado = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError) as erro:
        raise ValueError(f"{nome} inválido.") from erro
    if not resultado.is_finite():
        raise ValueError(f"{nome} inválido.")
    return resultado


def _centavos(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def obter_desconto_percentual(valor: Any = None) -> Decimal:
    """Retorna o desconto configurado, validando o intervalo permitido."""
    desconto = _decimal(
        DESCONTO_PIX_DINHEIRO_PERCENTUAL if valor is None else valor,
        "Desconto",
    )
    if desconto < 0 or desconto > 100:
        raise ValueError("O desconto deve estar entre 0 e 100 por cento.")
    return desconto


def calcular_preco(
    preco_cartao: Any,
    *,
    modalidade: str = "cartao",
    preco_minimo: Any = None,
    desconto_percentual: Any = None,
) -> Decimal:
    """Calcula o preço final de uma modalidade sem expor o piso interno.

    O preço cadastrado é o valor cheio do cartão. Pix e dinheiro recebem o
    desconto configurado, mas nunca ficam abaixo de ``preco_minimo``.
    """
    modalidade = str(modalidade or "").strip().casefold()
    if modalidade not in MODALIDADES:
        raise ValueError("Modalidade de pagamento inválida.")

    base = _centavos(_decimal(preco_cartao, "Preço"))
    if base < 0:
        raise ValueError("Preço não pode ser negativo.")

    if modalidade == "cartao":
        return base

    desconto = obter_desconto_percentual(desconto_percentual)
    valor_com_desconto = _centavos(base * (Decimal("1") - desconto / Decimal("100")))

    if preco_minimo is None:
        return valor_com_desconto

    piso = _centavos(_decimal(preco_minimo, "Preço mínimo"))
    if piso < 0 or piso > base:
        raise ValueError("Preço mínimo inválido.")
    return max(valor_com_desconto, piso)


def calcular_precos(
    preco_cartao: Any,
    *,
    preco_minimo: Any = None,
    desconto_percentual: Any = None,
) -> dict[str, Decimal]:
    """Calcula somente os preços que podem ser usados nas respostas."""
    return {
        modalidade: calcular_preco(
            preco_cartao,
            modalidade=modalidade,
            preco_minimo=preco_minimo,
            desconto_percentual=desconto_percentual,
        )
        for modalidade in ("cartao", "pix", "dinheiro")
    }


def formatar_preco(valor: Any) -> str:
    """Formata um valor monetário no padrão brasileiro."""
    quantia = _centavos(_decimal(valor, "Preço"))
    return f"R$ {quantia:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def calcular_parcelamento(
    preco_cartao: Any,
    *,
    valor_alvo: Any = None,
    max_parcelas: Any = None,
) -> dict[str, Any]:
    """Calcula parcelas sem juros próximas do valor-alvo configurado.

    O arredondamento da quantidade é comercial: escolhe o número inteiro de
    parcelas mais próximo da razão preço/valor-alvo, sempre com pelo menos uma
    parcela e respeitando o teto configurado.
    """
    preco = _centavos(_decimal(preco_cartao, "Preço"))
    if preco < 0:
        raise ValueError("Preço não pode ser negativo.")

    alvo = _decimal(
        VALOR_ALVO_PARCELA_CARTAO if valor_alvo is None else valor_alvo,
        "Valor alvo da parcela",
    )
    if alvo <= 0:
        raise ValueError("O valor alvo da parcela deve ser maior que zero.")

    try:
        teto = int(MAX_PARCELAS_SEM_JUROS if max_parcelas is None else max_parcelas)
    except (TypeError, ValueError) as erro:
        raise ValueError("Limite de parcelas inválido.") from erro
    if teto < 1:
        raise ValueError("O limite de parcelas deve ser pelo menos 1.")

    quantidade = int(
        (preco / alvo).to_integral_value(rounding=ROUND_HALF_UP)
    )
    quantidade = max(1, min(quantidade, teto))
    valor_parcela = _centavos(preco / Decimal(quantidade))
    return {
        "quantidade": quantidade,
        "valor_parcela": valor_parcela,
        "sem_juros": True,
    }


def descricao_pagamento(preco_cartao: Any, preco_minimo: Any = None) -> str:
    """Gera a condição comercial pronta para catálogo e atendimento."""
    cartao = calcular_preco(
        preco_cartao,
        modalidade="cartao",
        preco_minimo=preco_minimo,
    )
    pix = calcular_preco(
        preco_cartao,
        modalidade="pix",
        preco_minimo=preco_minimo,
    )
    parcelamento = calcular_parcelamento(cartao)
    return (
        f"Cartão: {formatar_preco(cartao)} em até {parcelamento['quantidade']}x "
        f"sem juros de {formatar_preco(parcelamento['valor_parcela'])} por parcela; "
        f"Pix/dinheiro: {formatar_preco(pix)}."
    )
