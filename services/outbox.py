"""Entrega de respostas com retry e confirmação persistida."""

from __future__ import annotations

from database.database import (
    confirmar_outbox_enviada,
    conversa_pode_automatizar,
    listar_outbox_pendente,
    marcar_outbox_falha,
    reivindicar_outbox,
)


def processar_outbox(enviador, limite=20):
    """Entrega itens pendentes.

    ``enviador`` recebe a linha da outbox e deve retornar o ID externo da
    mensagem enviada, se o canal fornecer um. Exceções ficam persistidas.
    """
    resultados = []
    for item in listar_outbox_pendente(limite):
        if not conversa_pode_automatizar(item["conversa_id"]):
            continue
        if not reivindicar_outbox(item["id"]):
            continue
        try:
            external_id = enviador(item)
            confirmar_outbox_enviada(item["id"], external_id)
            resultados.append((item["id"], "enviada"))
        except Exception as erro:
            marcar_outbox_falha(item["id"], str(erro))
            resultados.append((item["id"], "falha"))
    return resultados
