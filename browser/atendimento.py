"""Atendimento do Marketplace pelo navegador persistente.

O módulo usa o núcleo idempotente da aplicação e uma outbox persistente. Por
padrão, a execução varre a caixa do Marketplace, abre as conversas que ainda
não foram visitadas ou que têm mensagem nova, processa a última mensagem do
cliente e volta para a caixa. O modo de uma conversa aberta continua
disponível para diagnóstico.
"""

from __future__ import annotations

import json
import random
import re
import select
import sys
import time
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from typing import Optional
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from ai.assistant import IAIndisponivelError, gerar_resposta
from ai.transcricao import AudioInvalidoError
from config import ATENDER_AUDIO_MESSENGER, AUTO_ENVIAR_RESPOSTAS
from browser.audio import (
    CapturaAudioError, LEITURA_LINHA, ROTULO_AUDIO, ROTULO_TRILHA_AUDIO, capturar_audio,
)
from browser.marketplace import (
    encerrar_sessao_marketplace,
    iniciar_sessao_marketplace,
    URL_MARKETPLACE,
)
from database.database import (
    conversa_pode_automatizar,
    confirmar_outbox_enviada,
    criar_conversa,
    inicializar_banco,
    listar_conversas_cliente,
    listar_outbox_para_recuperacao,
    marcar_outbox_falha,
    marcar_outbox_revisao,
    obter_historico_conversa,
    obter_mensagem_por_external_id,
    obter_resposta_assistente_da_outbox,
    atualizar_outbox_texto,
    registrar_cliente,
    reabrir_outbox_para_envio,
    reivindicar_outbox,
    salvar_mensagem,
    atualizar_titulo_anuncio,
)
from services.atendimento import (
    AUDIO_INCOMPREENSIVEL,
    AUDIO_PENDENTE,
    ORIGEM_AUDIO_MESSENGER,
    RESPOSTA_AUDIO_INCOMPREENSIVEL,
    receber_e_processar,
)


SELETOR_MENSAGENS = 'div[data-scope="messages_table"][aria-label^="Às"]'
FORMATO_ARIA_MENSAGEM = re.compile(r"^Às\s+(.+?),\s*(.+?):\s*(.*)$", re.DOTALL)
PREVIA_AUDIO = re.compile(r"\b(?:mensagem de (?:voz|áudio)|voice message|audio clip)\b")
SELETOR_COMPOSER = 'div[role="textbox"][contenteditable="true"]'
PREFIXO_COMPOSER = "Escrever para "
INTERVALO_POLL_SEGUNDOS = round(random.uniform(4, 10), 2)
INTERVALO_POLL_CAIXA_SEGUNDOS = round(random.uniform(8,15), 2)
ATRASO_DIGITACAO_MS = round(random.uniform(60, 109), 2)  # efeito visual de digitação sequencial, em ritmo fixo
# Pausas operacionais fixas para a página estabilizar e o fluxo não atravessar
# conversas em sequência sem dar tempo de ler/carregar o conteúdo.
ATRASO_APOS_ABRIR_MS = round(random.uniform(2_000, 5_000), 2)
ATRASO_APOS_LEITURA_MS = round(random.uniform(2_000, 5_000), 2)
ATRASO_ANTES_DO_ENVIO_MS = 1_500
ATRASO_ENTRE_CONVERSAS_SEGUNDOS = round(random.uniform(5.0, 10.0), 2)
MODO_SOMENTE_LEITURA = False

# O Messenger alterna entre links /messages/t/... e /t/... conforme a conta,
# a largura da janela e a versão da interface. Os seletores são intencionalmente
# amplos; a validação do href/texto abaixo impede que links de configurações,
# anúncios e navegação sejam tratados como conversas.
SELETORES_ITENS_CAIXA = (
    'a[href*="/marketplace/t/"]',
    'a[href*="/messages/"]',
    'a[href*="/t/"]',
    '[role="link"][href*="/messages/"]',
    '[role="link"][href*="/t/"]',
)
SELETORES_ITENS_CAIXA_SEM_HREF = (
    '[role="main"] [role="row"]',
    '[role="main"] [role="listitem"]',
    '[role="main"] [role="gridcell"]',
)


@dataclass(frozen=True)
class MensagemVisivel:
    chave: str
    horario: str
    remetente: str
    role: str
    texto: str
    audio: bool = False


@dataclass(frozen=True)
class ConversaInbox:
    """Referência estável a um item da lista de conversas."""

    chave: str
    href: str | None
    rotulo: str
    nao_lida: bool
    assinatura: str = ""
    idade_segundos: int | None = None

    @property
    def dentro_janela_12h(self) -> bool:
        return self.idade_segundos is not None and self.idade_segundos < 12 * 60 * 60

    @property
    def dentro_janela_2h(self) -> bool:
        return self.idade_segundos is not None and self.idade_segundos < 2 * 60 * 60


def interpretar_aria_label(aria_label: Optional[str]) -> Optional[MensagemVisivel]:
    """Converte 'Às 13:53, Maria: texto' em uma mensagem estruturada."""
    if not aria_label:
        return None

    correspondencia = FORMATO_ARIA_MENSAGEM.match(aria_label.strip())
    if not correspondencia:
        return None

    horario, remetente, texto = correspondencia.groups()
    remetente = remetente.strip()
    texto = texto.strip()

    # Esse elemento representa o evento de abertura da conversa, não uma
    # mensagem escrita pelo comprador.
    if "iniciou esta conversa" in texto.casefold():
        return None

    texto_normalizado = texto.casefold()
    eventos_nao_textuais = (
        "um anexo de conteúdo avançado anexado",
        "anexo de conteúdo avançado anexado",
        "enviou um anexo",
        "enviou uma foto",
        "enviou um vídeo",
        "sent an attachment",
        "sent a photo",
        "sent a video",
        "sticker",
        "está aguardando a sua resposta",
        "esta aguardando a sua resposta",
        "aguardando a sua resposta",
        "is waiting for your response",
        "is waiting for a response",
    )
    if any(evento in texto_normalizado for evento in eventos_nao_textuais):
        return None

    if not texto:
        return None

    remetente_normalizado = remetente.casefold()
    role = "assistant" if remetente_normalizado in {"você", "you"} else "user"

    return MensagemVisivel(
        chave=aria_label.strip(),
        horario=horario.strip(),
        remetente=remetente,
        role=role,
        texto=texto,
    )


def _ler_linhas_com_audio(pagina):
    elementos = pagina.locator(SELETOR_MENSAGENS)
    linhas = elementos.evaluate_all(f"linhas => linhas.map({LEITURA_LINHA})")
    repeticoes = Counter()
    for indice, linha in enumerate(linhas):
        aria = (linha["aria"] or "").strip()
        campos = FORMATO_ARIA_MENSAGEM.match(aria)
        if not campos:
            continue
        horario, remetente, _ = (parte.strip() for parte in campos.groups())
        audio = (
            linha["nativo"]
            or any(ROTULO_AUDIO.fullmatch(nome) for nome in linha["controles"])
            or any(ROTULO_TRILHA_AUDIO.search(nome) for nome in linha["trilhas"])
        )
        if audio:
            repeticoes[aria] += 1
            chave = linha["id"] or (
                f"audio:{sha256(aria.encode()).hexdigest()}:{repeticoes[aria]}"
            )
            role = "assistant" if remetente.casefold() in {"você", "you"} else "user"
            mensagem = MensagemVisivel(chave, horario, remetente, role, AUDIO_PENDENTE, True)
        else:
            mensagem = interpretar_aria_label(aria)
        if mensagem is not None:
            yield indice, linha, mensagem


def _carregar_audio_mensagem(pagina, chave: str) -> bytes:
    elementos = pagina.locator(SELETOR_MENSAGENS)
    try:
        for indice, metadados, mensagem in _ler_linhas_com_audio(pagina):
            if mensagem.chave != chave or not mensagem.audio or mensagem.role != "user":
                continue
            if metadados["id"]:
                identificador = json.dumps(chave, ensure_ascii=False)
                alvo = elementos.and_(pagina.locator(
                    f'[data-message-id={identificador}], [id={identificador}], '
                    f'[data-message-id={identificador}] {SELETOR_MENSAGENS}, '
                    f'[id={identificador}] {SELETOR_MENSAGENS}'
                ))
            else:
                alvo = elementos.nth(indice)
            linha = alvo.element_handle(timeout=2000)
            try:
                atual = linha.evaluate(LEITURA_LINHA)
                campos = FORMATO_ARIA_MENSAGEM.match(atual["aria"] or "")
                if not campos or campos[2].strip().casefold() != mensagem.remetente.casefold():
                    break
                if atual["id"] != metadados["id"] or (
                    not atual["id"] and atual["aria"] != metadados["aria"]
                ):
                    break
                return capturar_audio(pagina, linha, atual["controles"])
            finally:
                linha.dispose()
    except (CapturaAudioError, PlaywrightError):
        raise AudioInvalidoError("Não foi possível obter o áudio do Messenger.") from None
    raise AudioInvalidoError("O áudio original não está mais visível.")


def ler_mensagens_visiveis(pagina) -> list[MensagemVisivel]:
    if ATENDER_AUDIO_MESSENGER:
        return [mensagem for _, _, mensagem in _ler_linhas_com_audio(pagina)]
    elementos = pagina.locator(SELETOR_MENSAGENS)
    mensagens: list[MensagemVisivel] = []

    for indice in range(elementos.count()):
        elemento = elementos.nth(indice)
        aria_label = elemento.get_attribute("aria-label")
        mensagem = interpretar_aria_label(aria_label)
        if mensagem:
            mensagens.append(mensagem)

    return mensagens


def ler_mensagens_recentes_visiveis(
    pagina, limite: int = 6
) -> list[MensagemVisivel]:
    """Lê uma janela curta do DOM para contexto, sem percorrer o histórico todo."""
    if ATENDER_AUDIO_MESSENGER:
        return ler_mensagens_visiveis(pagina)[-max(1, limite):]
    elementos = pagina.locator(SELETOR_MENSAGENS)
    total = elementos.count()
    mensagens = []
    inicio = max(0, total - max(1, limite))
    for indice in range(total - 1, inicio - 1, -1):
        mensagem = interpretar_aria_label(
            elementos.nth(indice).get_attribute("aria-label")
        )
        if mensagem:
            mensagens.append(mensagem)
    return list(reversed(mensagens))


def _extrair_texto_elemento(elemento) -> list[str]:
    valores = []
    try:
        valor = elemento.inner_text(timeout=1000)
    except Exception:
        valor = None
    if valor:
        valores.append(valor)
    for atributo in ("aria-label", "title"):
        valor = elemento.get_attribute(atributo)
        if valor:
            valores.append(valor)

    linhas = []
    for valor in valores:
        for linha in re.split(r"[\r\n]+", valor):
            linha = " ".join(linha.split()).strip(" ·•")
            if linha and linha not in linhas:
                linhas.append(linha)
    return linhas


def _href_parece_conversa(href: str | None) -> bool:
    if not href:
        return False
    caminho = urlparse(href).path.casefold()
    if not caminho or "/marketplace/item/" in caminho:
        return False
    if caminho.rstrip("/") in {"/t", "/messages", "/messages/t", "/marketplace/t"}:
        return False
    if "/messages/" not in caminho and "/t/" not in caminho:
        return False
    partes_bloqueadas = ("/settings", "/new", "/requests", "/help")
    return not any(parte in caminho for parte in partes_bloqueadas)


def extrair_idade_conversa(texto: str) -> int | None:
    """Converte o horário relativo mostrado no preview em segundos.

    Se a interface apresentar uma data que não conseguimos interpretar,
    devolvemos ``None`` e aplicamos a política segura de não responder.
    """
    normalizado = normalizar_texto(texto)
    if re.search(r"\bagora\b|\bnow\b|\bjust now\b", normalizado):
        return 0
    if re.search(r"\bontem\b|\byesterday\b", normalizado):
        return 24 * 60 * 60

    unidades = {
        "s": 1,
        "seg": 1,
        "segundo": 1,
        "segundos": 1,
        "min": 60,
        "mins": 60,
        "minuto": 60,
        "minutos": 60,
        "h": 60 * 60,
        "hora": 60 * 60,
        "horas": 60 * 60,
        "d": 24 * 60 * 60,
        "dia": 24 * 60 * 60,
        "dias": 24 * 60 * 60,
    }
    padrao = re.compile(
        r"(?:há\s*)?(\d+)\s*(s|seg|segundos?|mins?|minutos?|h|horas?|d|dias?)\b"
    )
    encontrados = []
    for numero, unidade in padrao.findall(normalizado):
        encontrados.append(int(numero) * unidades[unidade])
    # O último horário do preview fica depois do nome e da prévia da
    # mensagem. Usamos o último match para não confundir, por exemplo, uma
    # mensagem que diz "há 3 dias" com o horário real "7 min" do preview.
    return encontrados[-1] if encontrados else None


def interpretar_item_inbox(
    href: str | None,
    aria_label: str | None = None,
    title: str | None = None,
    texto: str | None = None,
) -> ConversaInbox | None:
    """Normaliza um item da lista do Messenger sem depender do DOM real.

    Esta função é separada da leitura Playwright para que mudanças nos
    seletores possam ser testadas sem abrir uma sessão logada.
    """
    if href and not _href_parece_conversa(href):
        return None

    candidatos = []
    for valor in (aria_label, title, texto):
        if valor:
            for linha in re.split(r"[\r\n]+", valor):
                linha = " ".join(linha.split()).strip(" ·•")
                if linha and linha not in candidatos:
                    candidatos.append(linha)

    if not candidatos and not href:
        return None

    rotulo = next(
        (
            candidato
            for candidato in candidatos
            if candidato.casefold() not in {
                "messenger",
                "marketplace",
                "mensagens",
                "messages",
            }
        ),
        "Conversa sem nome",
    )
    marcadores_nao_lida = (
        "não lida",
        "nao lida",
        "não lido",
        "nao lido",
        "nova mensagem",
        "novas mensagens",
        "new message",
        "unread",
    )
    texto_completo = " ".join(candidatos).casefold()
    nao_lida = any(marcador in texto_completo for marcador in marcadores_nao_lida)
    chave = href or normalizar_texto(rotulo)
    assinatura = re.sub(r"\b\d{1,2}:\d{2}\b", "", texto_completo)
    assinatura = re.sub(
        r"(?:há\s*)?\d+\s*(?:s|seg|segundos|min|minutos|h|horas|d|dias)\b",
        "",
        assinatura,
    )
    assinatura = re.sub(r"\b(?:agora|ontem|yesterday|now)\b", "", assinatura)
    assinatura = " ".join(assinatura.split()).strip() or chave
    idade_segundos = extrair_idade_conversa(texto_completo)
    return ConversaInbox(
        chave=chave,
        href=href,
        rotulo=rotulo,
        nao_lida=nao_lida,
        assinatura=assinatura,
        idade_segundos=idade_segundos,
    )


def _rotulo_e_cabecalho_inbox(rotulo: str) -> bool:
    """Evita tratar títulos de navegação como uma conversa sem href."""
    normalizado = normalizar_texto(rotulo)
    return (
        normalizado.startswith("conversas")
        or normalizado.startswith("marketplace")
        or normalizado.startswith("pedidos")
        or normalizado.startswith("itens arquivados")
        or normalizado.startswith("pular para")
        or normalizado.startswith("nenhuma conversa")
    )


def _rolar_lista_inbox(pagina) -> bool:
    """Rola o contêiner virtualizado da caixa e informa se avançou."""
    try:
        resultado = pagina.evaluate(
            """() => {
                const candidatos = [...document.querySelectorAll('div')]
                    .filter((el) => el.scrollHeight > el.clientHeight + 100
                        && el.clientHeight > 300)
                    .sort((a, b) =>
                        (b.scrollHeight - b.clientHeight) -
                        (a.scrollHeight - a.clientHeight));
                const alvo = candidatos[0];
                if (!alvo) return null;
                const antes = alvo.scrollTop;
                const passo = Math.max(350, Math.floor(alvo.clientHeight * 0.8));
                alvo.scrollTop = Math.min(alvo.scrollTop + passo, alvo.scrollHeight);
                return {
                    antes,
                    depois: alvo.scrollTop,
                    maximo: alvo.scrollHeight - alvo.clientHeight,
                };
            }"""
        )
    except Exception:
        return False
    if not resultado:
        return False
    return resultado["depois"] > resultado["antes"]


def _resetar_scroll_lista_inbox(pagina) -> None:
    """Reposiciona a lista virtualizada no topo antes de uma nova varredura."""
    try:
        pagina.evaluate(
            """() => {
                const candidatos = [...document.querySelectorAll('div')]
                    .filter((el) => el.scrollHeight > el.clientHeight + 100
                        && el.clientHeight > 300)
                    .sort((a, b) =>
                        (b.scrollHeight - b.clientHeight) -
                        (a.scrollHeight - a.clientHeight));
                if (candidatos[0]) candidatos[0].scrollTop = 0;
            }"""
        )
    except Exception:
        pass


def listar_conversas_inbox(
    pagina, *, rolar_toda_lista: bool = True
) -> list[ConversaInbox]:
    """Lê conversas visíveis na caixa sem manter handles após navegação."""
    conversas: list[ConversaInbox] = []
    chaves: set[str] = set()

    # Após um goto, o Messenger entrega o HTML inicial antes de montar a
    # lista React. Aguarde somente um item real por alguns segundos; sem isso
    # a primeira varredura pode capturar apenas o cabeçalho "Conversas".
    try:
        itens_reais = pagina.locator(
            'a[href*="/marketplace/t/"], a[href*="/messages/t/"]'
        )
        itens_reais.first.wait_for(timeout=5_000)
        # A lista virtualizada costuma aparecer com dois itens e completar os
        # demais logo depois. Esse pequeno intervalo evita varrer só o topo.
        pagina.wait_for_timeout(1_500)
    except Exception:
        pass

    if rolar_toda_lista:
        _resetar_scroll_lista_inbox(pagina)
        pagina.wait_for_timeout(300)

    def coletar_itens_visiveis() -> int:
        novos = 0
        try:
            elementos = pagina.evaluate(
                """() => [...document.querySelectorAll('a, [role="link"]')]
                    .map((el) => ({
                        href: el.getAttribute('href'),
                        aria: el.getAttribute('aria-label'),
                        title: el.getAttribute('title'),
                        texto: el.innerText || '',
                    }))
                    .filter((item) => item.href &&
                        (item.href.includes('/marketplace/t/') ||
                         item.href.includes('/messages/t/') ||
                         /^\\/t\\//.test(item.href)))"""
            )
        except Exception:
            return 0

        for elemento in elementos:
            item = interpretar_item_inbox(
                elemento.get("href"),
                aria_label=elemento.get("aria"),
                title=elemento.get("title"),
                texto=elemento.get("texto"),
            )
            if item is None or item.chave in chaves:
                continue
            if _rotulo_e_cabecalho_inbox(item.rotulo):
                continue
            chaves.add(item.chave)
            conversas.append(item)
            novos += 1
        return novos

    coletar_itens_visiveis()
    if rolar_toda_lista:
        ciclos_sem_novos = 0
        for _ in range(24):
            if not _rolar_lista_inbox(pagina):
                break
            pagina.wait_for_timeout(350)
            novos = coletar_itens_visiveis()
            ciclos_sem_novos = ciclos_sem_novos + 1 if not novos else 0
            # A lista pode aumentar seu scrollHeight mesmo sem novos links.
            # Duas telas sem conversas novas encerram esta varredura completa.
            if ciclos_sem_novos >= 2:
                break
        _resetar_scroll_lista_inbox(pagina)

    # Algumas versões da interface não deixam href no item da lista. Só
    # tentamos os papéis genéricos se não encontramos nenhum link confiável;
    # assim não confundimos bolhas de mensagem com conversas.
    if conversas:
        return conversas

    for seletor in SELETORES_ITENS_CAIXA_SEM_HREF:
        try:
            elementos = pagina.locator(seletor)
            for indice in range(elementos.count()):
                elemento = elementos.nth(indice)
                valores = _extrair_texto_elemento(elemento)
                item = interpretar_item_inbox(
                    None,
                    aria_label=elemento.get_attribute("aria-label"),
                    title=elemento.get_attribute("title"),
                    texto="\n".join(valores),
                )
                if item is None or item.chave in chaves:
                    continue
                if _rotulo_e_cabecalho_inbox(item.rotulo):
                    continue
                chaves.add(item.chave)
                conversas.append(item)
        except Exception:
            continue

    return conversas


def abrir_conversa_inbox(pagina, conversa: ConversaInbox) -> None:
    """Abre uma conversa encontrada na caixa e aguarda o campo de resposta."""
    if conversa.href:
        url = urljoin(pagina.url, conversa.href)
        pagina.goto(url, wait_until="domcontentloaded", timeout=60_000)
    else:
        # Fallback para interfaces que renderizam a lista como botões sem href.
        pagina.get_by_text(conversa.rotulo, exact=False).first.click()

    pagina.locator(SELETOR_COMPOSER).first.wait_for(timeout=30_000)
    pagina.wait_for_timeout(ATRASO_APOS_ABRIR_MS)


def voltar_para_inbox(pagina) -> None:
    """Retorna à caixa por URL conhecida, evitando depender do botão Voltar."""
    if pagina.is_closed():
        return
    if pagina.url.rstrip("/") != URL_MARKETPLACE.rstrip("/"):
        pagina.goto(
            URL_MARKETPLACE,
            wait_until="domcontentloaded",
            timeout=60_000,
        )


def extrair_titulo_anuncio_da_pagina(pagina) -> str | None:
    """Lê o título do cartão do anúncio, quando o composer não o informa."""
    seletores = (
        'a[href*="/marketplace/item/"]',
        'a[href*="/marketplace/"]',
        '[role="link"][href*="marketplace"]',
        '[data-testid*="marketplace"]',
    )
    ignorar = {
        "marketplace", "ver marketplace", "abrir marketplace", "see marketplace",
        "ver mais", "see more", "mensagens", "message",
    }
    for seletor in seletores:
        try:
            elementos = pagina.locator(seletor)
            for indice in range(elementos.count()):
                elemento = elementos.nth(indice)
                for candidato in _extrair_texto_elemento(elemento):
                    normalizado = candidato.casefold()
                    if normalizado in ignorar:
                        continue
                    if 3 <= len(candidato) <= 180:
                        return candidato
        except Exception:
            # O Messenger muda os seletores entre telas e contas. Tentamos o
            # próximo seletor sem derrubar o atendimento.
            continue
    return None


def obter_identificacao_conversa(pagina) -> tuple[str, str, str | None]:
    composer = pagina.locator(SELETOR_COMPOSER).first
    aria_label = composer.get_attribute("aria-label") or ""

    titulo = None
    if aria_label.startswith(PREFIXO_COMPOSER):
        titulo = aria_label[len(PREFIXO_COMPOSER):].strip()
    elif aria_label.casefold().startswith("write to "):
        titulo = aria_label[9:].strip()

    # Ao abrir um link diretamente, o Messenger pode deixar o composer com o
    # rótulo genérico "Escreva uma mensagem". O cabeçalho da conversa é mais
    # estável e contém o mesmo nome e anúncio.
    if not titulo or titulo.casefold() in {
        "escreva uma mensagem",
        "escrever",
        "write a message",
    }:
        for tentativa in range(10):
            for seletor in ("h2", "h3", '[role="heading"]'):
                try:
                    elementos = pagina.locator(seletor)
                    for indice in range(elementos.count()):
                        for candidato in _extrair_texto_elemento(elementos.nth(indice)):
                            candidato = re.sub(
                                r"^conversa intitulada\s*",
                                "",
                                candidato,
                                flags=re.IGNORECASE,
                            ).strip()
                            if (
                                "·" in candidato
                                and 3 <= len(candidato) <= 180
                                and candidato.casefold() not in {"marketplace", "mensagens"}
                            ):
                                titulo = candidato
                                break
                        if titulo:
                            break
                except Exception:
                    continue
                if titulo:
                    break
            if titulo:
                break
            if tentativa < 9:
                pagina.wait_for_timeout(300)

    if not titulo:
        # Última tentativa: alguns layouts só expõem o texto no cartão do
        # anúncio e o nome do comprador no composer.
        nome_no_composer = aria_label.strip()
        if nome_no_composer and nome_no_composer.casefold() not in {
            "escreva uma mensagem",
            "escrever",
            "write a message",
        }:
            titulo = nome_no_composer

    if not titulo:
        raise RuntimeError(
            "Não consegui identificar a conversa aberta. "
            "O Messenger ainda não exibiu o nome do comprador/anúncio."
        )

    # Algumas telas combinam comprador e anúncio no composer; outras exibem
    # somente o comprador e deixam o anúncio em um cartão/link separado.
    partes = [parte.strip() for parte in titulo.split("·", 1)]
    nome_cliente = partes[0] or titulo
    titulo_anuncio = partes[1] if len(partes) == 2 and partes[1] else None
    titulo_anuncio = titulo_anuncio or extrair_titulo_anuncio_da_pagina(pagina)
    chave_externa = f"{nome_cliente} · {titulo_anuncio}".casefold() if titulo_anuncio else titulo.casefold()
    return nome_cliente, chave_externa, titulo_anuncio


def obter_ou_criar_conversa(nome_cliente: str, chave_externa: str, titulo_anuncio=None) -> str:
    cliente_id = registrar_cliente(
        nome=nome_cliente,
        canal="facebook_marketplace",
        identificador_externo=chave_externa,
    )

    conversas = listar_conversas_cliente(cliente_id)
    for conversa in conversas:
        if conversa["status"] == "aberta":
            atualizar_titulo_anuncio(conversa["id"], titulo_anuncio)
            return conversa["id"]

    return criar_conversa(
        cliente_id=cliente_id,
        origem="facebook_marketplace",
        titulo_anuncio=titulo_anuncio,
    )


def processar_mensagens_iniciais(
    pagina,
    conversa_id: str,
    mensagens: list[MensagemVisivel],
    titulo_anuncio=None,
    auto_enviar=AUTO_ENVIAR_RESPOSTAS,
    somente_ultima=False,
    usar_historico=True,
) -> bool:
    """Importa contexto e responde mensagens pendentes já presentes no DOM.

    O Messenger não expõe de forma confiável um ``unread`` estável nos
    seletores usados pelo projeto. Portanto, uma mensagem inicial é pendente
    somente quando aparece depois da última mensagem do vendedor. Isso evita
    responder novamente todo o histórico antigo da conversa.
    """
    # Mantém a escolha da última entrada no fluxo textual. Um lote com áudio
    # processa as entradas em ordem para registrar as transcrições e atender
    # também o texto que chegou junto com elas.
    ultimo_assistente = max(
        (indice for indice, item in enumerate(mensagens) if item.role == "assistant"),
        default=-1,
    )
    pendentes = [
        indice
        for indice, item in enumerate(mensagens)
        if indice > ultimo_assistente and item.role == "user"
    ]
    pendencias_audio = {
        indice for indice, mensagem in enumerate(mensagens)
        if mensagem.audio and mensagem.role == "user" and indice not in pendentes
        and (registro := obter_mensagem_por_external_id(conversa_id, mensagem.chave))
        and registro["status"] in ("recebida", "falha")
    }
    lote_com_audio = bool(pendencias_audio) or any(mensagens[i].audio for i in pendentes)
    indices = set(pendentes if lote_com_audio else pendentes[-1:]) | pendencias_audio

    sem_falha = True
    for indice, mensagem in enumerate(mensagens):
        if indice in indices:
            ok = _atender_entrada_visivel(
                pagina, conversa_id, mensagem, titulo_anuncio, auto_enviar,
                usar_historico=usar_historico, reconciliar_por_id=lote_com_audio,
            )
            sem_falha = ok and sem_falha
        elif not mensagem.audio or mensagem.role == "assistant":
            salvar_mensagem(
                conversa_id, mensagem.role, mensagem.texto,
                external_id=mensagem.chave, origem="facebook_marketplace",
            )

    if lote_com_audio:
        # A transcrição e o envio podem demorar. Leia novamente a conversa
        # antes de voltar para a caixa e capture entradas que surgiram nesse
        # intervalo, inclusive as que apareceram antes da nossa resposta.
        vistas = {mensagem.chave for mensagem in mensagens}
        while True:
            atuais = ler_mensagens_visiveis(pagina)
            ultima_vista = max(
                (i for i, mensagem in enumerate(atuais) if mensagem.chave in vistas),
                default=len(atuais),
            )
            novas = [item for item in atuais[ultima_vista + 1:] if item.role == "user"]
            if not novas:
                break
            vistas.update(mensagem.chave for mensagem in atuais)
            for mensagem in novas:
                ok = _atender_entrada_visivel(
                    pagina, conversa_id, mensagem, titulo_anuncio, auto_enviar,
                    usar_historico=usar_historico, reconciliar_por_id=True,
                )
                sem_falha = ok and sem_falha

    return sem_falha


def _atender_entrada_visivel(
    pagina, conversa_id, mensagem, titulo_anuncio, auto_enviar, *,
    usar_historico=True, reconciliar_por_id=False,
) -> bool:
    if mensagem.role != "user":
        return True
    parametros = {}
    origem = "facebook_marketplace"
    if mensagem.audio:
        origem = ORIGEM_AUDIO_MESSENGER
        parametros["carregar_audio"] = lambda: _carregar_audio_mensagem(pagina, mensagem.chave)
    if reconciliar_por_id:
        parametros["reconciliar_por_id"] = True

    try:
        resultado = receber_e_processar(
            conversa_id, mensagem.texto, external_id=mensagem.chave, origem=origem,
            titulo_anuncio=titulo_anuncio, usar_historico=usar_historico, **parametros,
        )
        if resultado.resposta and resultado.outbox_id:
            print(f"Resposta gerada e colocada na outbox #{resultado.outbox_id}.")
            opcoes = {}
            if mensagem.audio or reconciliar_por_id:
                opcoes["external_id_origem"] = mensagem.chave
                opcoes["nova_resposta"] = True
            if mensagem.audio:
                opcoes["texto_origem"] = obter_mensagem_por_external_id(
                    conversa_id, mensagem.chave
                )["texto"]
            else:
                opcoes["texto_origem"] = mensagem.texto
            enviar_com_confirmacao(
                pagina, conversa_id, resultado.outbox_id, resultado.resposta,
                titulo_anuncio=titulo_anuncio, auto_enviar=auto_enviar, **opcoes,
            )
        return True
    except IAIndisponivelError as erro:
        print("Gemini indisponível para o áudio." if mensagem.audio else f"Gemini indisponível: {erro}")
    except Exception as erro:
        print("Falha ao atender a mensagem de áudio." if mensagem.audio else f"Erro ao processar a mensagem: {erro}")
    return False


def normalizar_texto(texto: str) -> str:
    return " ".join(texto.split()).casefold()


def salvar_mensagem_se_nova(conversa_id: str, role: str, texto: str) -> None:
    """Evita duplicar uma mensagem quando ela já foi salva pelo próprio fluxo."""
    historico = obter_historico_conversa(conversa_id, limite=50)
    if historico:
        ultima = historico[-1]
        if ultima["role"] == role and normalizar_texto(ultima["text"]) == normalizar_texto(texto):
            return
    salvar_mensagem(conversa_id, role, texto)


def _localizar_resposta_no_dom(
    pagina, resposta: str, texto_origem: str | None = None, *,
    external_id_origem: str | None = None, ignorar_chaves=(),
) -> MensagemVisivel | None:
    """Procura a resposta depois da mensagem de origem, reduzindo falso positivo."""
    mensagens = ler_mensagens_visiveis(pagina)
    inicio = 0
    if external_id_origem or texto_origem:
        origem_normalizada = normalizar_texto(texto_origem or "")
        origem_encontrada = False
        for indice in range(len(mensagens) - 1, -1, -1):
            mensagem = mensagens[indice]
            corresponde = (
                mensagem.chave == external_id_origem if external_id_origem
                else normalizar_texto(mensagem.texto) == origem_normalizada
            )
            if mensagem.role == "user" and corresponde:
                inicio = indice + 1
                origem_encontrada = True
                break
        if not origem_encontrada:
            # Sem localizar a entrada correspondente, não podemos afirmar que
            # uma resposta igual em outra parte do histórico seja deste item.
            return None

    alvo = normalizar_texto(resposta)
    for mensagem in reversed(mensagens[inicio:]):
        if (
            mensagem.role == "assistant" and mensagem.chave not in ignorar_chaves
            and normalizar_texto(mensagem.texto) == alvo
        ):
            return mensagem
    return None


def _localizar_resposta_apos_origem(
    pagina, texto_origem: str | None
) -> MensagemVisivel | None:
    """Localiza qualquer resposta do vendedor posterior à entrada da outbox."""
    if not texto_origem:
        return None
    mensagens = ler_mensagens_visiveis(pagina)
    origem_normalizada = normalizar_texto(texto_origem)
    indice_origem = next(
        (
            indice
            for indice in range(len(mensagens) - 1, -1, -1)
            if mensagens[indice].role == "user"
            and normalizar_texto(mensagens[indice].texto) == origem_normalizada
        ),
        None,
    )
    if indice_origem is None:
        return None
    return next(
        (
            mensagem for mensagem in mensagens[indice_origem + 1:]
            if mensagem.role == "assistant"
        ),
        None,
    )


def _registrar_outbox_ja_enviada(
    pagina, conversa_id: str, outbox_id: int, resposta: str,
    texto_origem: str | None = None, *, external_id_origem: str | None = None,
) -> bool:
    """Reconcilia a outbox quando a resposta aparece após a entrada de origem."""
    resposta_local = obter_resposta_assistente_da_outbox(
        outbox_id, por_id=bool(external_id_origem),
    )
    if resposta_local:
        confirmar_outbox_enviada(outbox_id, resposta_local["external_id"])
        print(f"Outbox #{outbox_id}: já havia resposta no histórico local; item removido.")
        return True

    ignorar_chaves = set()
    while True:
        mensagem = _localizar_resposta_no_dom(
            pagina, resposta, texto_origem, external_id_origem=external_id_origem,
            ignorar_chaves=ignorar_chaves,
        )
        if mensagem is None or not external_id_origem:
            break
        registro = obter_mensagem_por_external_id(conversa_id, mensagem.chave)
        if not registro or registro["resposta_outbox_id"] in (None, outbox_id):
            break
        ignorar_chaves.add(mensagem.chave)
    if mensagem is None and not external_id_origem:
        mensagem = _localizar_resposta_apos_origem(pagina, texto_origem)
    if mensagem is None:
        return False
    salvar_mensagem(
        conversa_id,
        "assistant",
        mensagem.texto,
        external_id=mensagem.chave,
        origem="facebook_marketplace",
    )
    confirmar_outbox_enviada(outbox_id, mensagem.chave)
    print(f"Outbox #{outbox_id}: encontrei uma resposta após a mensagem original; item removido.")
    return True


def _refazer_resposta_outbox(
    conversa_id: str,
    texto_origem: str | None,
    titulo_anuncio: str | None,
) -> str | None:
    """Gera uma nova sugestão usando o histórico atual da conversa."""
    if not texto_origem:
        print("Não há mensagem original suficiente para refazer a resposta.")
        return None
    if texto_origem == AUDIO_INCOMPREENSIVEL:
        return RESPOSTA_AUDIO_INCOMPREENSIVEL
    historico = obter_historico_conversa(conversa_id)
    historico_dict = [dict(item) for item in historico]
    nova_resposta = gerar_resposta(
        texto_origem,
        historico_dict,
        titulo_anuncio=titulo_anuncio,
    )
    if not nova_resposta or not nova_resposta.strip():
        print("A IA não gerou uma nova resposta utilizável.")
        return None
    return nova_resposta.strip()


def enviar_com_confirmacao(
    pagina,
    conversa_id: str,
    outbox_id: int,
    resposta: str,
    *,
    texto_origem: str | None = None,
    external_id_origem: str | None = None,
    titulo_anuncio: str | None = None,
    auto_enviar=None,
    nova_resposta=False,
) -> bool:
    # Primeiro reconcilia. Isso evita reenviar uma mensagem que chegou ao
    # destinatário, mas cuja confirmação não foi persistida antes do restart.
    if not (external_id_origem and nova_resposta) and _registrar_outbox_ja_enviada(
        pagina, conversa_id, outbox_id, resposta, texto_origem,
        external_id_origem=external_id_origem,
    ):
        return True

    if MODO_SOMENTE_LEITURA:
        marcar_outbox_revisao(
            outbox_id,
            "Modo somente leitura: nenhuma mensagem foi enviada ao canal.",
        )
        print("Modo somente leitura ativo; resposta mantida para revisão.")
        return False

    if not conversa_pode_automatizar(conversa_id):
        print("Automação desativada nesta conversa; resposta permanece na outbox.")
        return False

    if auto_enviar is None:
        auto_enviar = AUTO_ENVIAR_RESPOSTAS

    if not auto_enviar:
        while True:
            print("\nResposta pendente da outbox:")
            print(f"{resposta}\n")
            decisao = input(
                "[s] enviar | [r] refazer e repensar | [n] adiar: "
            ).strip().casefold()
            if decisao in {"s", "sim", "enviar", "confirmar"}:
                break
            if decisao in {"r", "refazer", "repensar", "regerar"}:
                try:
                    nova_resposta = _refazer_resposta_outbox(
                        conversa_id,
                        texto_origem,
                        titulo_anuncio,
                    )
                except IAIndisponivelError as erro:
                    print(f"Não foi possível refazer agora: {erro}")
                    continue
                except Exception as erro:
                    print(f"Falha ao refazer a resposta: {erro}")
                    continue
                if not nova_resposta:
                    continue
                if not atualizar_outbox_texto(outbox_id, nova_resposta):
                    print("A outbox mudou de estado; não atualizei esta sugestão.")
                    return False
                resposta = nova_resposta
                print("Nova sugestão gerada e salva na outbox. Revise-a antes de enviar.")
                continue
            print("Envio adiado. A resposta continua guardada na outbox.")
            return False
    else:
        print("\nResposta pendente da outbox:")
        print(f"{resposta}\n")

    # Reivindica o item antes de interagir com o navegador. Se o processo cair
    # durante o envio, a inicialização do banco o moverá para revisão.
    if not reivindicar_outbox(outbox_id):
        print(f"Outbox #{outbox_id} não está mais pendente; nenhum envio foi feito.")
        return False

    envio_iniciado = False
    try:
        print("Enviando resposta...")
        pagina.wait_for_timeout(ATRASO_ANTES_DO_ENVIO_MS)
        chaves_anteriores = (
            {item.chave for item in ler_mensagens_visiveis(pagina) if item.role == "assistant"}
            if external_id_origem else ()
        )
        composer = pagina.locator(SELETOR_COMPOSER).first
        composer.click()
        composer.fill("")
        for indice, linha in enumerate(resposta.splitlines()):
            if indice:
                composer.press("Shift+Enter")
            if linha:
                composer.press_sequentially(linha, delay=ATRASO_DIGITACAO_MS)
        envio_iniciado = True
        composer.press("Enter")
        pagina.wait_for_timeout(1200)

        mensagem_confirmada = _localizar_resposta_no_dom(
            pagina, resposta, texto_origem, external_id_origem=external_id_origem,
            ignorar_chaves=chaves_anteriores,
        )
        if mensagem_confirmada is None:
            marcar_outbox_revisao(
                outbox_id,
                "O DOM não confirmou o envio; verificar manualmente antes de repetir.",
            )
            print(
                "Não consegui confirmar visualmente o envio. "
                "O item foi para revisão para evitar uma resposta duplicada."
            )
            return False

        salvar_mensagem(
            conversa_id,
            "assistant",
            resposta,
            external_id=mensagem_confirmada.chave,
            origem="facebook_marketplace",
        )
        confirmar_outbox_enviada(outbox_id, mensagem_confirmada.chave)
        print("Resposta enviada e histórico atualizado.")
        return True

    except Exception as erro:
        if envio_iniciado:
            marcar_outbox_revisao(
                outbox_id,
                f"Falha após iniciar o envio; confirmar no canal antes de repetir: {erro}",
            )
        else:
            marcar_outbox_falha(outbox_id, str(erro))
        print(f"Falha ao enviar outbox #{outbox_id}: {erro}")
        return False


def _retomar_item_outbox(pagina, conversa_id: str, item, *, auto_enviar=None) -> None:
    outbox_id = item["id"]
    status = item["status"]
    texto = item["texto"]
    external_id_origem = (
        item["mensagem_origem_external_id"] if item["reconciliar_por_id"] else None
    )

    print(f"\nResposta pendente encontrada (outbox #{outbox_id}, status={status}).")
    if _registrar_outbox_ja_enviada(
        pagina, conversa_id, outbox_id, texto, item["mensagem_origem_texto"],
        external_id_origem=external_id_origem,
    ):
        return
    if MODO_SOMENTE_LEITURA:
        return

    tentativas = int(item["tentativas"] or 0)
    if status == "revisao" or (status == "falha" and tentativas > 0):
        print(
            "O envio anterior ficou incerto e não encontrei a resposta no histórico visível."
        )
        decisao = input(
            "[s] tentar enviar | [r] refazer e repensar | [n] manter em revisão: "
        ).strip().casefold()
        if decisao in {"r", "refazer", "repensar", "regerar"}:
            try:
                nova_resposta = _refazer_resposta_outbox(
                    conversa_id,
                    item["mensagem_origem_texto"],
                    item["titulo_anuncio"],
                )
            except IAIndisponivelError as erro:
                print(f"Não foi possível refazer agora: {erro}")
                return
            except Exception as erro:
                print(f"Falha ao refazer a resposta: {erro}")
                return
            if not nova_resposta or not atualizar_outbox_texto(outbox_id, nova_resposta):
                print("Não consegui salvar a nova sugestão na outbox.")
                return
            texto = nova_resposta
            print("Nova sugestão gerada e salva na outbox. Ela ainda precisa de confirmação.")
            enviar_com_confirmacao(
                pagina,
                conversa_id,
                outbox_id,
                texto,
                texto_origem=item["mensagem_origem_texto"],
                external_id_origem=external_id_origem,
                titulo_anuncio=item["titulo_anuncio"],
                auto_enviar=False,
            )
            return
        if decisao not in {"s", "sim", "enviar", "confirmar"}:
            print("Mantido para revisão. Nenhuma mensagem foi enviada.")
            return
        if not reabrir_outbox_para_envio(outbox_id):
            print("Não foi possível reabrir o item; o estado pode ter mudado.")
            return
        # Esta confirmação vale apenas para este item incerto.
        enviar_com_confirmacao(
            pagina,
            conversa_id,
            outbox_id,
            texto,
            texto_origem=item["mensagem_origem_texto"],
            external_id_origem=external_id_origem,
            titulo_anuncio=item["titulo_anuncio"],
            auto_enviar=True,
        )
        return

    enviar_com_confirmacao(
        pagina,
        conversa_id,
        outbox_id,
        texto,
        texto_origem=item["mensagem_origem_texto"],
        external_id_origem=external_id_origem,
        titulo_anuncio=item["titulo_anuncio"],
        auto_enviar=auto_enviar,
    )


def retomar_outbox_da_conversa(
    pagina, conversa_id: str, *, auto_enviar=None
) -> None:
    """Retoma itens persistidos da conversa aberta, com reconciliação prévia."""
    itens = [
        item for item in listar_outbox_para_recuperacao(1000)
        if item["conversa_id"] == conversa_id
    ]
    for item in itens:
        _retomar_item_outbox(
            pagina,
            conversa_id,
            item,
            auto_enviar=auto_enviar,
        )


def _encontrar_conversa_inbox_para_outbox(item, conversas: list[ConversaInbox]):
    """Só associa por identificador completo; nunca escolhe apenas pelo nome."""
    identificador = normalizar_texto(item["identificador_externo"] or "")
    if not identificador:
        return None

    exatas = [
        conversa for conversa in conversas
        if normalizar_texto(conversa.rotulo) == identificador
    ]
    if len(exatas) == 1:
        return exatas[0]
    if len(exatas) > 1:
        return None

    por_assinatura = [
        conversa for conversa in conversas
        if identificador in normalizar_texto(conversa.assinatura)
    ]
    return por_assinatura[0] if len(por_assinatura) == 1 else None


def recuperar_outbox_pendente(pagina, *, auto_enviar=None) -> None:
    """Recupera globalmente a outbox ao iniciar ou sob comando do operador.

    A associação é feita pelo identificador completo salvo para cliente/anúncio.
    Conversas ambíguas ou não encontradas são deixadas intactas para revisão.
    """
    itens = listar_outbox_para_recuperacao(1000)
    if not itens:
        print("Outbox: nenhuma resposta pendente ou em revisão.")
        return

    print(f"Outbox: {len(itens)} resposta(s) precisam ser verificadas.")
    try:
        conversas = listar_conversas_inbox(pagina)
    except Exception as erro:
        print(f"Não foi possível listar a caixa para recuperar a outbox: {erro}")
        return

    grupos: dict[str, list] = {}
    for item in itens:
        grupos.setdefault(item["conversa_id"], []).append(item)

    for conversa_id, itens_conversa in grupos.items():
        referencia = itens_conversa[0]
        conversa_inbox = _encontrar_conversa_inbox_para_outbox(referencia, conversas)
        if conversa_inbox is None:
            print(
                f"Outbox da conversa {conversa_id}: não encontrei uma conversa "
                "com identificador completo e único; itens preservados."
            )
            continue

        try:
            abrir_conversa_inbox(pagina, conversa_inbox)
            _nome, chave_aberta, _titulo = obter_identificacao_conversa(pagina)
            chave_esperada = normalizar_texto(referencia["identificador_externo"] or "")
            if normalizar_texto(chave_aberta) != chave_esperada:
                print(
                    f"Outbox da conversa {conversa_id}: o identificador aberto não "
                    "confere com o banco; nenhum envio foi feito."
                )
                continue

            for item in itens_conversa:
                # Primeiro permite reconciliar envios antigos, mesmo quando a
                # janela de atendimento já expirou. Novos envios respeitam a
                # janela verificada na lista do canal.
                if _registrar_outbox_ja_enviada(
                    pagina,
                    conversa_id,
                    item["id"],
                    item["texto"],
                    item["mensagem_origem_texto"],
                    external_id_origem=(
                        item["mensagem_origem_external_id"] if item["reconciliar_por_id"] else None
                    ),
                ):
                    continue

                if not conversa_inbox.dentro_janela_12h:
                    print(
                        f"Outbox #{item['id']} preservada: a conversa está fora "
                        "da janela operacional permitida ou sem horário verificável."
                    )
                    continue

                _retomar_item_outbox(
                    pagina,
                    conversa_id,
                    item,
                    auto_enviar=auto_enviar,
                )
        except Exception as erro:
            print(f"Falha ao recuperar outbox da conversa {conversa_id}: {erro}")
        finally:
            try:
                voltar_para_inbox(pagina)
            except Exception as erro:
                print(f"Não consegui voltar para a caixa após recuperação: {erro}")


def ler_comando_console() -> str | None:
    """Lê comandos sem bloquear o monitoramento do navegador."""
    if not sys.stdin.isatty():
        return None
    pronto, _, _ = select.select([sys.stdin], [], [], 0)
    if not pronto:
        return None
    return sys.stdin.readline().strip().casefold()


def preparar_conversa_aberta(
    pagina, *, auto_enviar=None, somente_ultima=False,
    usar_historico=True, retomar_outbox=True,
) -> tuple[str, str, str | None, bool]:
    """Importa e processa o estado atual da conversa aberta uma única vez."""
    try:
        pagina.locator(SELETOR_COMPOSER).first.wait_for(timeout=30_000)
    except PlaywrightTimeoutError as erro:
        raise RuntimeError(
            "A conversa abriu, mas o campo de resposta não apareceu em 30 segundos."
        ) from erro

    nome_cliente, chave_externa, titulo_anuncio = obter_identificacao_conversa(pagina)
    conversa_id = obter_ou_criar_conversa(nome_cliente, chave_externa, titulo_anuncio)

    print(f"\nMonitorando: {nome_cliente}")
    print(f"Anúncio relacionado: {titulo_anuncio or 'não identificado'}")
    print(f"Conversa local: {conversa_id}")

    # Lê todo o histórico que o Messenger já deixou carregado no DOM para
    # alimentar o contexto local. A seleção de pendências abaixo continua
    # processando somente a mensagem mais recente sem resposta; não fazemos
    # scroll para carregar conversas antigas.
    mensagens_iniciais = ler_mensagens_visiveis(pagina)
    pagina.wait_for_timeout(ATRASO_APOS_LEITURA_MS)
    processamento_ok = processar_mensagens_iniciais(
        pagina,
        conversa_id,
        mensagens_iniciais,
        titulo_anuncio,
        auto_enviar=auto_enviar,
        somente_ultima=somente_ultima,
        usar_historico=usar_historico,
    )
    if retomar_outbox:
        retomar_outbox_da_conversa(
            pagina,
            conversa_id,
            auto_enviar=auto_enviar,
        )
    return conversa_id, nome_cliente, titulo_anuncio, processamento_ok


def processar_conversa_aberta(
    pagina, *, auto_enviar=None, somente_ultima=False,
    usar_historico=True, retomar_outbox=True,
) -> bool:
    """Processa uma conversa aberta e devolve ao chamador o estado local."""
    _conversa_id, _nome_cliente, _titulo_anuncio, processamento_ok = (
        preparar_conversa_aberta(
            pagina,
            auto_enviar=auto_enviar,
            somente_ultima=somente_ultima,
            usar_historico=usar_historico,
            retomar_outbox=retomar_outbox,
        )
    )
    return processamento_ok


def _houve_atividade_inbox(anterior, atual) -> bool:
    if anterior is None or anterior.assinatura != atual.assinatura:
        return True
    if not ATENDER_AUDIO_MESSENGER:
        return False
    # Mensagens de voz consecutivas podem ter a mesma prévia textual.
    return (atual.nao_lida and not anterior.nao_lida) or (
        atual.idade_segundos is not None
        and anterior.idade_segundos is not None
        and atual.idade_segundos < anterior.idade_segundos
    )


def _revisitar_previa_audio(conversa, ultima_abertura, agora) -> bool:
    return (
        ATENDER_AUDIO_MESSENGER
        and conversa.idade_segundos is not None
        and conversa.idade_segundos <= 120
        and bool(PREVIA_AUDIO.search(conversa.assinatura))
        and agora - ultima_abertura >= 60
    )


def monitorar_inbox(pagina, *, somente_novas=True) -> None:
    """Varre a caixa e atende conversas sem exigir abertura manual.

    O estado ``assinatura`` evita reabrir a mesma conversa em loop. Por padrão,
    a primeira varredura apenas memoriza a caixa e o bot atende mensagens que
    chegarem depois de entrar em espera. ``somente_novas=False`` habilita a
    recuperação do backlog anterior.
    """
    auto_enviar = AUTO_ENVIAR_RESPOSTAS
    conversas_vistas: dict[str, ConversaInbox] = {}
    proxima_tentativa: dict[str, float] = {}
    ultimas_aberturas: dict[str, float] = {}
    ultimo_status = None
    baseline_pronto = not somente_novas
    primeira_listagem = True

    if somente_novas:
        print("\nModo standby: vou aguardar mensagens novas e ignorar o histórico atual.")
        print("Respostas antigas da outbox ficam guardadas; use [r] para recuperá-las manualmente.")
    else:
        print("\nRecuperando respostas já guardadas na outbox...")
        recuperar_outbox_pendente(pagina, auto_enviar=auto_enviar)

    print("\nMonitoramento automático da caixa do Marketplace iniciado.")
    print("Comandos: [p] pausar automático | [a] ativar automático | [r] recuperar outbox | [s] sair.\n")

    while True:
        comando = ler_comando_console()
        if comando in {"s", "sair", "q", "quit", "exit"}:
            print("Monitoramento encerrado pelo comando do terminal.")
            return
        if comando in {"p", "pausar", "pause"}:
            auto_enviar = False
            print("Envio automático pausado nesta execução. Respostas pedirão confirmação.")
        elif comando in {"a", "ativar", "auto", "resume"}:
            auto_enviar = True
            print("Envio automático ativado nesta execução.")
        elif comando in {"r", "recuperar", "outbox"}:
            recuperar_outbox_pendente(pagina, auto_enviar=auto_enviar)
        elif comando in {"h", "ajuda", "help"}:
            print("Comandos: [p] pausar | [a] ativar | [r] recuperar outbox | [s] sair")

        if pagina.is_closed():
            print("A página do navegador foi fechada.")
            return

        try:
            voltar_para_inbox(pagina)
            conversas = listar_conversas_inbox(
                pagina,
                rolar_toda_lista=primeira_listagem,
            )
            primeira_listagem = False
        except Exception as erro:
            print(f"Falha ao ler a caixa do Marketplace: {erro}")
            time.sleep(INTERVALO_POLL_CAIXA_SEGUNDOS)
            continue

        if not conversas:
            if not baseline_pronto:
                baseline_pronto = True
                print("Standby ativo: a caixa estava vazia; aguardando novas mensagens.")
            if ultimo_status != "vazia":
                print(
                    "Nenhuma conversa encontrada na caixa. "
                    "Verifique se o perfil do navegador está conectado ao Messenger."
                )
                ultimo_status = "vazia"
            time.sleep(INTERVALO_POLL_CAIXA_SEGUNDOS)
            continue

        ultimo_status = "com conversas"
        if not baseline_pronto:
            conversas_vistas.update({conversa.chave: conversa for conversa in conversas})
            baseline_pronto = True
            fila = [
                conversa for conversa in conversas
                if conversa.dentro_janela_2h
            ]
            print(
                f"Standby ativo: {len(fila)} conversas com atividade recente; "
                f"{len(conversas) - len(fila)} fora da janela ignoradas."
            )
        else:
            agora = time.monotonic()
            fila = [
                conversa
                for conversa in conversas
                if (
                    conversa.dentro_janela_2h
                    if somente_novas else conversa.dentro_janela_12h
                )
                and (
                    conversa.chave in proxima_tentativa
                    or _houve_atividade_inbox(conversas_vistas.get(conversa.chave), conversa)
                    or _revisitar_previa_audio(conversa, ultimas_aberturas.get(conversa.chave, 0), agora)
                )
                and agora >= proxima_tentativa.get(conversa.chave, 0)
            ]

        for conversa in conversas:
            dentro_janela = (
                conversa.dentro_janela_2h
                if somente_novas else conversa.dentro_janela_12h
            )
            if not dentro_janela:
                # Memoriza a assinatura para não tentar abrir uma conversa
                # antiga/sem data a cada ciclo. Se chegar mensagem nova, o
                # preview e a assinatura mudam; a nova data será reavaliada.
                conversas_vistas[conversa.chave] = conversa
                proxima_tentativa.pop(conversa.chave, None)

        if not fila:
            time.sleep(INTERVALO_POLL_CAIXA_SEGUNDOS)
            continue

        for conversa in fila:
            comando = ler_comando_console()
            if comando in {"s", "sair", "q", "quit", "exit"}:
                print("Monitoramento encerrado pelo comando do terminal.")
                return
            if comando in {"p", "pausar", "pause"}:
                auto_enviar = False
                print("Envio automático pausado nesta execução. Respostas pedirão confirmação.")
            elif comando in {"a", "ativar", "auto", "resume"}:
                auto_enviar = True
                print("Envio automático ativado nesta execução.")
            elif comando in {"r", "recuperar", "outbox"}:
                recuperar_outbox_pendente(pagina, auto_enviar=auto_enviar)

            print(f"\nAbrindo conversa detectada: {conversa.rotulo}")
            try:
                abrir_conversa_inbox(pagina, conversa)
                if processar_conversa_aberta(
                    pagina,
                    auto_enviar=auto_enviar,
                    somente_ultima=somente_novas,
                    usar_historico=True,
                    retomar_outbox=not somente_novas,
                ):
                    conversas_vistas[conversa.chave] = conversa
                    proxima_tentativa.pop(conversa.chave, None)
                else:
                    # Uma falha nessa conversa não deve removê-la da fila
                    # permanentemente. Reavaliamos depois de um intervalo,
                    # enquanto o monitor continua atendendo as demais.
                    proxima_tentativa[conversa.chave] = time.monotonic() + 60
            except IAIndisponivelError as erro:
                print(f"Gemini indisponível: {erro}")
                proxima_tentativa[conversa.chave] = time.monotonic() + 60
            except Exception as erro:
                print(f"Falha ao atender a conversa {conversa.rotulo}: {erro}")
                # Falhas transitórias não viram conversas concluídas: tenta
                # novamente mais tarde sem bloquear o restante da inbox.
                proxima_tentativa[conversa.chave] = time.monotonic() + 60
            finally:
                ultimas_aberturas[conversa.chave] = time.monotonic()
                try:
                    voltar_para_inbox(pagina)
                except Exception as erro:
                    print(f"Não consegui voltar para a caixa: {erro}")
                time.sleep(ATRASO_ENTRE_CONVERSAS_SEGUNDOS)

        time.sleep(INTERVALO_POLL_CAIXA_SEGUNDOS)


def monitorar_conversa(pagina) -> None:
    try:
        pagina.locator(SELETOR_COMPOSER).first.wait_for(timeout=180_000)
    except PlaywrightTimeoutError as erro:
        raise RuntimeError(
            "Nenhuma conversa foi aberta em 3 minutos. "
            "Abra uma conversa e execute novamente."
        ) from erro

    nome_cliente, chave_externa, titulo_anuncio = obter_identificacao_conversa(pagina)
    conversa_id = obter_ou_criar_conversa(nome_cliente, chave_externa, titulo_anuncio)

    print(f"\nMonitorando: {nome_cliente}")
    print(f"Anúncio relacionado: {titulo_anuncio or 'não identificado'}")
    print(f"Conversa local: {conversa_id}")
    print("Somente esta conversa será monitorada.")
    print("Comandos: [p] pausar automático | [a] ativar automático | [s] sair.\n")

    mensagens_iniciais = ler_mensagens_visiveis(pagina)
    auto_enviar = AUTO_ENVIAR_RESPOSTAS
    processamento_inicial_ok = processar_mensagens_iniciais(
        pagina,
        conversa_id,
        mensagens_iniciais,
        titulo_anuncio,
        auto_enviar=auto_enviar,
    )

    # As mensagens presentes ao iniciar são tratadas como histórico, não como
    # novas mensagens a responder. Só mensagens que surgirem depois serão lidas.
    mensagens_vistas = {mensagem.chave for mensagem in mensagens_iniciais}
    if not processamento_inicial_ok:
        ultimo_assistente = max(
            (i for i, item in enumerate(mensagens_iniciais) if item.role == "assistant"),
            default=-1,
        )
        pendentes = [
            item for i, item in enumerate(mensagens_iniciais)
            if i > ultimo_assistente and item.role == "user"
        ]
        for item in pendentes:
            registro = obter_mensagem_por_external_id(conversa_id, item.chave)
            if registro and registro["status"] == "falha":
                mensagens_vistas.discard(item.chave)

    titulo_inicial = pagina.locator(SELETOR_COMPOSER).first.get_attribute("aria-label")
    retomar_outbox_da_conversa(pagina, conversa_id)

    while True:
        comando = ler_comando_console()
        if comando in {"s", "sair", "q", "quit", "exit"}:
            print("Monitoramento encerrado pelo comando do terminal.")
            break
        if comando in {"p", "pausar", "pause"}:
            auto_enviar = False
            print("Envio automático pausado nesta execução. Respostas pedirão confirmação.")
        elif comando in {"a", "ativar", "auto", "resume"}:
            auto_enviar = True
            print("Envio automático ativado nesta execução.")
        elif comando in {"h", "ajuda", "help"}:
            print("Comandos: [p] pausar | [a] ativar | [s] sair")

        if pagina.is_closed():
            print("A página do navegador foi fechada.")
            break

        titulo_atual = pagina.locator(SELETOR_COMPOSER).first.get_attribute("aria-label")
        if titulo_atual != titulo_inicial:
            print("A conversa aberta mudou. Pare o monitor e reinicie na conversa desejada.")
            break

        try:
            mensagens_atuais = ler_mensagens_visiveis(pagina)
        except Exception as erro:
            print(f"Falha ao ler a conversa: {erro}")
            time.sleep(INTERVALO_POLL_SEGUNDOS)
            continue

        for mensagem in mensagens_atuais:
            if mensagem.chave in mensagens_vistas:
                continue

            if mensagem.role == "assistant":
                # Registra também respostas digitadas manualmente no Messenger.
                if mensagem.audio:
                    salvar_mensagem(
                        conversa_id, "assistant", mensagem.texto,
                        external_id=mensagem.chave, origem="facebook_marketplace",
                    )
                else:
                    salvar_mensagem_se_nova(conversa_id, "assistant", mensagem.texto)
                mensagens_vistas.add(mensagem.chave)
                continue

            if _atender_entrada_visivel(
                pagina, conversa_id, mensagem, titulo_anuncio, auto_enviar,
            ):
                mensagens_vistas.add(mensagem.chave)

        time.sleep(INTERVALO_POLL_SEGUNDOS)


def main() -> None:
    global MODO_SOMENTE_LEITURA
    MODO_SOMENTE_LEITURA = "--somente-leitura" in sys.argv
    processar_pendentes_iniciais = "--processar-pendentes-iniciais" in sys.argv
    inicializar_banco()
    playwright = None
    contexto = None

    try:
        playwright, contexto, pagina = iniciar_sessao_marketplace()
        if MODO_SOMENTE_LEITURA:
            print("Modo somente leitura ativo: nenhuma mensagem será enviada.\n")
        if "--conversa-aberta" in sys.argv:
            print("Abra a conversa que deseja monitorar no navegador.")
            monitorar_conversa(pagina)
        else:
            monitorar_inbox(pagina, somente_novas=not processar_pendentes_iniciais)

    except KeyboardInterrupt:
        print("\nMonitoramento encerrado pelo usuário.")

    except Exception as erro:
        print(f"\nFalha no atendimento do Marketplace: {erro}")
        raise

    finally:
        if playwright is not None and contexto is not None:
            encerrar_sessao_marketplace(playwright, contexto)


if __name__ == "__main__":
    main()
