"""Casos de uso do atendimento, independentes de navegador ou terminal."""

from __future__ import annotations

from dataclasses import dataclass

from ai.assistant import IAIndisponivelError, _ack_final_apos_despedida, gerar_resposta
from ai.transcricao import AudioInvalidoError, transcrever_audio
from database.database import (
    atualizar_texto_mensagem_em_processamento,
    conversa_pode_automatizar,
    enfileirar_resposta,
    marcar_mensagem_falha,
    marcar_mensagem_processada,
    obter_historico_conversa,
    obter_mensagem,
    registrar_mensagem_recebida,
    reivindicar_mensagem,
)

ORIGEM_AUDIO_MESSENGER = "facebook_marketplace_audio"
AUDIO_PENDENTE = "[Mensagem de áudio]"
AUDIO_INCOMPREENSIVEL = "[Áudio incompreensível]"
RESPOSTA_AUDIO_INCOMPREENSIVEL = (
    "Não consegui entender o áudio. Pode enviar novamente ou escrever a mensagem, por favor?"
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
    carregar_audio=None,
    reconciliar_por_id=False,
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

    eh_audio = mensagem["origem"] == ORIGEM_AUDIO_MESSENGER
    try:
        # Uma tentativa anterior pode ter gravado a transcrição entre a
        # primeira leitura e a reivindicação desta tentativa.
        texto = obter_mensagem(mensagem_id)["texto"] if eh_audio else mensagem["texto"]
        if eh_audio and texto == AUDIO_PENDENTE:
            if carregar_audio is None:
                raise ValueError("Captura de áudio indisponível para esta mensagem.")
            try:
                texto = transcrever_audio(carregar_audio())
            except AudioInvalidoError:
                texto = AUDIO_INCOMPREENSIVEL
            atualizar_texto_mensagem_em_processamento(mensagem_id, texto)

        if eh_audio and texto == AUDIO_INCOMPREENSIVEL:
            resposta = RESPOSTA_AUDIO_INCOMPREENSIVEL
        else:
            historico = (
                obter_historico_conversa(
                    conversa_id, limite=limite_historico, excluir_id=mensagem_id,
                )
                if usar_historico else []
            )
            if _ack_final_apos_despedida(texto, historico):
                marcar_mensagem_processada(mensagem_id)
                print("Reação/agradecimento após despedida ignorado; aguardando nova mensagem.")
                return ResultadoProcessamento(
                    mensagem_id=mensagem_id,
                    criada=False,
                    processada=True,
                    motivo="acknowledgement_after_farewell",
                )
            contexto = {"titulo_anuncio": titulo_anuncio} if titulo_anuncio else {}
            resposta = gerador(texto, historico, **contexto)
        outbox_id = enfileirar_resposta(
            conversa_id, mensagem_id, resposta, finalizar_mensagem=True,
            reconciliar_por_id=eh_audio or reconciliar_por_id,
        )
        return ResultadoProcessamento(
            mensagem_id=mensagem_id,
            criada=False,
            processada=True,
            resposta=resposta,
            outbox_id=outbox_id,
        )
    except Exception as erro:
        if eh_audio:
            mensagem_segura = "Falha ao processar a mensagem de áudio."
            marcar_mensagem_falha(mensagem_id, mensagem_segura)
            if not isinstance(erro, IAIndisponivelError):
                raise RuntimeError(mensagem_segura) from None
            raise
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
    carregar_audio=None,
    reconciliar_por_id=False,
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
        if existente and (
            existente["status"] == "falha" or (
                existente["status"] == "recebida" and origem == ORIGEM_AUDIO_MESSENGER
            )
        ):
            resultado = processar_mensagem(
                conversa_id,
                mensagem_id,
                titulo_anuncio=titulo_anuncio,
                usar_historico=usar_historico,
                limite_historico=limite_historico,
                gerador=gerador,
                carregar_audio=carregar_audio,
                reconciliar_por_id=reconciliar_por_id,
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
        carregar_audio=carregar_audio,
        reconciliar_por_id=reconciliar_por_id,
    )
    return ResultadoProcessamento(
        mensagem_id=mensagem_id,
        criada=True,
        processada=resultado.processada,
        resposta=resultado.resposta,
        outbox_id=resultado.outbox_id,
        motivo=resultado.motivo,
    )
