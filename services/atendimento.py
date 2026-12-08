"""Casos de uso do atendimento, independentes de navegador ou terminal."""

from __future__ import annotations

from dataclasses import dataclass

from ai.assistant import gerar_resposta
from database.database import (
    conversa_pode_automatizar,
    enfileirar_resposta,
    marcar_mensagem_falha,
    marcar_mensagem_processada,
    obter_historico_conversa,
    obter_mensagem,
    registrar_mensagem_recebida,
    reivindicar_mensagem,
)


@dataclass(frozen=True)
class ResultadoProcessamento:
    mensagem_id: int
    criada: bool
    processada: bool
    resposta: str | None = None
    outbox_id: int | None = None
    motivo: str | None = None


def registrar_entrada(conversa_id, texto, *, external_id=None, origem="canal", canal_timestamp=None):
    return registrar_mensagem_recebida(
        conversa_id,
        texto,
        external_id=external_id,
        origem=origem,
        canal_timestamp=canal_timestamp,
    )


def processar_mensagem(
    conversa_id,
    mensagem_id,
    *,
    titulo_anuncio=None,
    usar_historico=True,
    limite_historico=None,
    gerador=gerar_resposta,
):
    """Processa uma entrada exatamente uma vez e cria uma tarefa de envio.

    O lock é obtido no banco. Assim, dois workers concorrentes não chamam a
    IA para a mesma mensagem.
    """
    mensagem = obter_mensagem(mensagem_id)
    if not mensagem or mensagem["conversa_id"] != conversa_id:
        raise ValueError("Mensagem não pertence à conversa informada.")

    if not conversa_pode_automatizar(conversa_id):
        return ResultadoProcessamento(
            mensagem_id=mensagem_id,
            criada=False,
            processada=False,
            motivo="automacao_pausada_ou_modo_humano",
        )

    if not reivindicar_mensagem(mensagem_id):
        return ResultadoProcessamento(
            mensagem_id=mensagem_id,
            criada=False,
            processada=False,
            motivo="mensagem_ja_reivindicada_ou_processada",
        )

    historico = (
        obter_historico_conversa(
            conversa_id,
            limite=limite_historico,
            excluir_id=mensagem_id,
        )
        if usar_historico else []
    )
    try:
        if titulo_anuncio:
            resposta = gerador(
                mensagem["texto"],
                historico,
                titulo_anuncio=titulo_anuncio,
            )
        else:
            # Mantém compatibilidade com geradores de teste/canais legados
            # que ainda aceitam somente (mensagem, histórico).
            resposta = gerador(mensagem["texto"], historico)
        outbox_id = enfileirar_resposta(conversa_id, mensagem_id, resposta)
        marcar_mensagem_processada(mensagem_id)
        return ResultadoProcessamento(
            mensagem_id=mensagem_id,
            criada=False,
            processada=True,
            resposta=resposta,
            outbox_id=outbox_id,
        )
    except Exception as erro:
        marcar_mensagem_falha(mensagem_id, str(erro))
        raise


def receber_e_processar(
    conversa_id,
    texto,
    *,
    external_id=None,
    origem="canal",
    canal_timestamp=None,
    titulo_anuncio=None,
    usar_historico=True,
    limite_historico=None,
    gerador=gerar_resposta,
):
    mensagem_id, criada = registrar_entrada(
        conversa_id,
        texto,
        external_id=external_id,
        origem=origem,
        canal_timestamp=canal_timestamp,
    )
    if not criada:
        existente = obter_mensagem(mensagem_id)
        if existente and existente["status"] == "falha":
            resultado = processar_mensagem(
                conversa_id,
                mensagem_id,
                titulo_anuncio=titulo_anuncio,
                usar_historico=usar_historico,
                limite_historico=limite_historico,
                gerador=gerador,
            )
            return ResultadoProcessamento(
                mensagem_id=mensagem_id,
                criada=False,
                processada=resultado.processada,
                resposta=resultado.resposta,
                outbox_id=resultado.outbox_id,
                motivo="mensagem_reprocessada",
            )
        return ResultadoProcessamento(
            mensagem_id=mensagem_id,
            criada=False,
            processada=False,
            motivo="mensagem_duplicada",
        )
    resultado = processar_mensagem(
        conversa_id,
        mensagem_id,
        titulo_anuncio=titulo_anuncio,
        usar_historico=usar_historico,
        limite_historico=limite_historico,
        gerador=gerador,
    )
    return ResultadoProcessamento(
        mensagem_id=mensagem_id,
        criada=True,
        processada=resultado.processada,
        resposta=resultado.resposta,
        outbox_id=resultado.outbox_id,
        motivo=resultado.motivo,
    )
