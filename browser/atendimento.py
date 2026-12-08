"""Atendimento do Marketplace pelo navegador persistente.

O módulo usa o núcleo idempotente da aplicação e uma outbox persistente. Por
padrão, a execução varre a caixa do Marketplace, abre as conversas que ainda
não foram visitadas ou que têm mensagem nova, processa a última mensagem do
cliente e volta para a caixa. O modo de uma conversa aberta continua
disponível para diagnóstico.
"""

from __future__ import annotations

import re
import select
import sys
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from ai.assistant import IAIndisponivelError, gerar_resposta
from config import AUTO_ENVIAR_RESPOSTAS
from browser.marketplace import (
    encerrar_sessao_marketplace,
    iniciar_sessao_marketplace,
    URL_MARKETPLACE,
)
from database.database import (
    cancelar_outbox,
    criar_conversa,
    inicializar_banco,
    listar_conversas_cliente,
    listar_outbox_pendente,
    marcar_outbox_enviada,
    marcar_outbox_revisao,
    obter_historico_conversa,
    registrar_cliente,
    salvar_mensagem,
    atualizar_titulo_anuncio,
)
from services.atendimento import receber_e_processar


SELETOR_MENSAGENS = 'div[data-scope="messages_table"][aria-label^="Às"]'
SELETOR_COMPOSER = 'div[role="textbox"][contenteditable="true"]'
PREFIXO_COMPOSER = "Escrever para "
INTERVALO_POLL_SEGUNDOS = 2
INTERVALO_POLL_CAIXA_SEGUNDOS = 4
LIMITE_HISTORICO_INICIAL = 40
ATRASO_DIGITACAO_MS = 65  # efeito visual de digitação sequencial, em ritmo fixo
# Pausas operacionais fixas para a página estabilizar e o fluxo não atravessar
# conversas em sequência sem dar tempo de ler/carregar o conteúdo.
ATRASO_APOS_ABRIR_MS = 1_500
ATRASO_APOS_LEITURA_MS = 1_200
ATRASO_ANTES_DO_ENVIO_MS = 1_500
ATRASO_ENTRE_CONVERSAS_SEGUNDOS = 1.5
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
    def dentro_janela_48h(self) -> bool:
        return self.idade_segundos is not None and self.idade_segundos < 48 * 60 * 60


def interpretar_aria_label(aria_label: Optional[str]) -> Optional[MensagemVisivel]:
    """Converte 'Às 13:53, Maria: texto' em uma mensagem estruturada."""
    if not aria_label:
        return None

    correspondencia = re.match(
        r"^Às\s+(.+?),\s*(.+?):\s*(.*)$",
        aria_label.strip(),
        flags=re.DOTALL,
    )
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


def ler_mensagens_visiveis(pagina) -> list[MensagemVisivel]:
    elementos = pagina.locator(SELETOR_MENSAGENS)
    mensagens: list[MensagemVisivel] = []

    for indice in range(elementos.count()):
        elemento = elementos.nth(indice)
        aria_label = elemento.get_attribute("aria-label")
        mensagem = interpretar_aria_label(aria_label)
        if mensagem:
            mensagens.append(mensagem)

    return mensagens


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


def listar_conversas_inbox(pagina) -> list[ConversaInbox]:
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
    ciclos_sem_novos = 0
    for _ in range(24):
        if not _rolar_lista_inbox(pagina):
            break
        pagina.wait_for_timeout(350)
        novos = coletar_itens_visiveis()
        ciclos_sem_novos = ciclos_sem_novos + 1 if not novos else 0
        # A lista pode aumentar seu scrollHeight mesmo quando não há mais
        # conversas novas. Duas telas sem novos hrefs são suficientes para
        # encerrar a varredura e evitar espera indefinida.
        if ciclos_sem_novos >= 2:
            break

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
) -> None:
    """Importa contexto e responde mensagens pendentes já presentes no DOM.

    O Messenger não expõe de forma confiável um ``unread`` estável nos
    seletores usados pelo projeto. Portanto, uma mensagem inicial é pendente
    somente quando aparece depois da última mensagem do vendedor. Isso evita
    responder novamente todo o histórico antigo da conversa.
    """
    mensagens = mensagens[-LIMITE_HISTORICO_INICIAL:]

    # Ao abrir uma conversa, o DOM pode conter várias mensagens do cliente
    # consecutivas. Elas não são várias notificações novas: normalmente são
    # partes do histórico que ficou sem resposta. Processar todas gera uma
    # sequência de respostas automáticas e pode parecer um looping. Mantemos
    # tudo como contexto e processamos somente a mensagem mais recente após a
    # última resposta do vendedor.
    ultimo_assistente = max(
        (indice for indice, item in enumerate(mensagens) if item.role == "assistant"),
        default=-1,
    )
    pendentes = [
        indice
        for indice, item in enumerate(mensagens)
        if indice > ultimo_assistente and item.role == "user"
    ]
    indice_a_processar = pendentes[-1] if pendentes else None

    for indice, mensagem in enumerate(mensagens):
        if mensagem.role == "assistant":
            salvar_mensagem(
                conversa_id,
                mensagem.role,
                mensagem.texto,
                external_id=mensagem.chave,
                origem="facebook_marketplace",
            )
            continue

        pendente = indice == indice_a_processar
        if not pendente:
            salvar_mensagem(
                conversa_id,
                mensagem.role,
                mensagem.texto,
                external_id=mensagem.chave,
                origem="facebook_marketplace",
            )
            continue

        print(f"\nMensagem pendente encontrada: {mensagem.texto}")
        try:
            resultado = receber_e_processar(
                conversa_id,
                mensagem.texto,
                external_id=mensagem.chave,
                origem="facebook_marketplace",
                titulo_anuncio=titulo_anuncio,
            )
            if resultado.resposta and resultado.outbox_id:
                print(f"Resposta gerada e colocada na outbox #{resultado.outbox_id}.")
                enviar_com_confirmacao(
                    pagina,
                    conversa_id,
                    resultado.outbox_id,
                    resultado.resposta,
                    auto_enviar=auto_enviar,
                )
            else:
                print(f"Mensagem não enviada: {resultado.motivo or 'sem resposta gerada'}.")
        except IAIndisponivelError as erro:
            print(f"Gemini indisponível para mensagem inicial: {erro}")
        except Exception as erro:
            print(f"Erro ao processar mensagem inicial: {erro}")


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


def enviar_com_confirmacao(
    pagina,
    conversa_id: str,
    outbox_id: int,
    resposta: str,
    *,
    auto_enviar=None,
) -> bool:
    print("\nSugestão do Gemini:")
    print(f"{resposta}\n")

    if MODO_SOMENTE_LEITURA:
        marcar_outbox_revisao(
            outbox_id,
            "Modo somente leitura: nenhuma mensagem foi enviada ao Messenger.",
        )
        print("Modo somente leitura ativo; resposta não enviada.")
        return False

    if auto_enviar is None:
        auto_enviar = AUTO_ENVIAR_RESPOSTAS

    if not auto_enviar:
        decisao = input("Enviar esta resposta pelo Messenger? [s/N]: ").strip().casefold()
        if decisao not in {"s", "sim"}:
            print("Resposta não enviada. O item foi cancelado na outbox.")
            cancelar_outbox(outbox_id, "envio recusado no modo assistido")
            return False
    else:
        print("Envio automático habilitado; enviando resposta...")

    pagina.wait_for_timeout(ATRASO_ANTES_DO_ENVIO_MS)
    composer = pagina.locator(SELETOR_COMPOSER).first
    composer.click()
    composer.fill("")
    # Escreve caractere por caractere em ritmo fixo. Não usa variação aleatória
    # nem tenta contornar mecanismos de detecção da plataforma.
    composer.press_sequentially(resposta, delay=ATRASO_DIGITACAO_MS)
    composer.press("Enter")
    pagina.wait_for_timeout(1200)

    resposta_normalizada = normalizar_texto(resposta)
    mensagens_atuais = ler_mensagens_visiveis(pagina)
    confirmada = any(
        mensagem.role == "assistant"
        and normalizar_texto(mensagem.texto) == resposta_normalizada
        for mensagem in mensagens_atuais[-5:]
    )

    if not confirmada:
        marcar_outbox_revisao(
            outbox_id,
            "O DOM não confirmou o envio; verificar manualmente antes de repetir.",
        )
        print(
            "Não consegui confirmar visualmente o envio. "
            "Confira a conversa antes de tentar enviar novamente."
        )
        return False

    mensagem_confirmada = next(
        mensagem for mensagem in reversed(mensagens_atuais)
        if mensagem.role == "assistant"
        and normalizar_texto(mensagem.texto) == resposta_normalizada
    )
    salvar_mensagem(
        conversa_id,
        "assistant",
        resposta,
        external_id=mensagem_confirmada.chave,
        origem="facebook_marketplace",
    )
    marcar_outbox_enviada(outbox_id, mensagem_confirmada.chave)
    print("Resposta enviada e histórico atualizado.")
    return True


def retomar_outbox_da_conversa(
    pagina, conversa_id: str, *, auto_enviar=None
) -> None:
    """Oferece retomada segura de respostas persistidas antes de um restart."""
    pendentes = [
        item for item in listar_outbox_pendente()
        if item["conversa_id"] == conversa_id
    ]
    for item in pendentes:
        print(f"\nResposta pendente encontrada (outbox #{item['id']}).")
        enviar_com_confirmacao(
            pagina,
            conversa_id,
            item["id"],
            item["texto"],
            auto_enviar=auto_enviar,
        )


def ler_comando_console() -> str | None:
    """Lê comandos sem bloquear o monitoramento do navegador."""
    if not sys.stdin.isatty():
        return None
    pronto, _, _ = select.select([sys.stdin], [], [], 0)
    if not pronto:
        return None
    return sys.stdin.readline().strip().casefold()


def preparar_conversa_aberta(pagina, *, auto_enviar=None) -> tuple[str, str, str | None]:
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

    mensagens_iniciais = ler_mensagens_visiveis(pagina)
    pagina.wait_for_timeout(ATRASO_APOS_LEITURA_MS)
    processar_mensagens_iniciais(
        pagina,
        conversa_id,
        mensagens_iniciais,
        titulo_anuncio,
        auto_enviar=auto_enviar,
    )
    retomar_outbox_da_conversa(
        pagina,
        conversa_id,
        auto_enviar=auto_enviar,
    )
    return conversa_id, nome_cliente, titulo_anuncio


def processar_conversa_aberta(pagina, *, auto_enviar=None) -> bool:
    """Processa uma conversa aberta e devolve ao chamador o estado local."""
    preparar_conversa_aberta(pagina, auto_enviar=auto_enviar)
    return True


def monitorar_inbox(pagina) -> None:
    """Varre a caixa e atende conversas sem exigir abertura manual.

    O estado ``assinatura`` de cada item evita reabrir a mesma conversa em
    loop. Quando o preview, o marcador de não lida ou o conteúdo do item muda,
    a conversa volta para a fila. A primeira varredura visita os itens
    visíveis para atender mensagens antigas que já chegaram antes do bot.
    """
    auto_enviar = AUTO_ENVIAR_RESPOSTAS
    assinaturas_vistas: dict[str, str] = {}
    ultimo_status = None

    print("\nMonitoramento automático da caixa do Marketplace iniciado.")
    print("Comandos: [p] pausar automático | [a] ativar automático | [s] sair.\n")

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
        elif comando in {"h", "ajuda", "help"}:
            print("Comandos: [p] pausar | [a] ativar | [s] sair")

        if pagina.is_closed():
            print("A página do navegador foi fechada.")
            return

        try:
            voltar_para_inbox(pagina)
            conversas = listar_conversas_inbox(pagina)
        except Exception as erro:
            print(f"Falha ao ler a caixa do Marketplace: {erro}")
            time.sleep(INTERVALO_POLL_CAIXA_SEGUNDOS)
            continue

        if not conversas:
            if ultimo_status != "vazia":
                print(
                    "Nenhuma conversa encontrada na caixa. "
                    "Verifique se o perfil do navegador está conectado ao Messenger."
                )
                ultimo_status = "vazia"
            time.sleep(INTERVALO_POLL_CAIXA_SEGUNDOS)
            continue

        ultimo_status = "com conversas"
        fila = [
            conversa
            for conversa in conversas
            if conversa.dentro_janela_48h
            and assinaturas_vistas.get(conversa.chave) != conversa.assinatura
        ]

        for conversa in conversas:
            if not conversa.dentro_janela_48h:
                # Memoriza a assinatura para não tentar abrir uma conversa
                # antiga/sem data a cada ciclo. Se chegar mensagem nova, o
                # preview e a assinatura mudam; a nova data será reavaliada.
                assinaturas_vistas[conversa.chave] = conversa.assinatura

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

            print(f"\nAbrindo conversa detectada: {conversa.rotulo}")
            try:
                abrir_conversa_inbox(pagina, conversa)
                processar_conversa_aberta(pagina, auto_enviar=auto_enviar)
                assinaturas_vistas[conversa.chave] = conversa.assinatura
            except IAIndisponivelError as erro:
                print(f"Gemini indisponível: {erro}")
                # Não marca como concluída: a conversa será tentada novamente
                # quando a chave voltar a responder.
            except Exception as erro:
                print(f"Falha ao atender a conversa {conversa.rotulo}: {erro}")
                # Erros de uma conversa não podem derrubar o monitor inteiro.
                # Marcamos a assinatura para não abrir em loop a cada 4 s;
                # uma alteração no preview a coloca novamente na fila.
                assinaturas_vistas[conversa.chave] = conversa.assinatura
            finally:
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
    processar_mensagens_iniciais(
        pagina,
        conversa_id,
        mensagens_iniciais,
        titulo_anuncio,
        auto_enviar=auto_enviar,
    )

    # As mensagens presentes ao iniciar são tratadas como histórico, não como
    # novas mensagens a responder. Só mensagens que surgirem depois serão lidas.
    mensagens_vistas = {mensagem.chave for mensagem in mensagens_iniciais}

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
                salvar_mensagem_se_nova(conversa_id, "assistant", mensagem.texto)
                mensagens_vistas.add(mensagem.chave)
                continue

            print(f"\nNova mensagem de {mensagem.remetente}: {mensagem.texto}")
            try:
                resultado = receber_e_processar(
                    conversa_id,
                    mensagem.texto,
                    external_id=mensagem.chave,
                    origem="facebook_marketplace",
                    titulo_anuncio=titulo_anuncio,
                )
                if resultado.resposta is None or resultado.outbox_id is None:
                    mensagens_vistas.add(mensagem.chave)
                    continue
                enviar_com_confirmacao(
                    pagina,
                    conversa_id,
                    resultado.outbox_id,
                    resultado.resposta,
                    auto_enviar=auto_enviar,
                )
                mensagens_vistas.add(mensagem.chave)
            except IAIndisponivelError as erro:
                print(f"Gemini indisponível: {erro}")
            except Exception as erro:
                print(f"Erro ao processar a mensagem: {erro}")

        time.sleep(INTERVALO_POLL_SEGUNDOS)


def main() -> None:
    global MODO_SOMENTE_LEITURA
    MODO_SOMENTE_LEITURA = "--somente-leitura" in sys.argv
    inicializar_banco()
    playwright = None
    contexto = None

    try:
        playwright, contexto, pagina = iniciar_sessao_marketplace()
        if MODO_SOMENTE_LEITURA:
            print("Modo somente leitura ativo: nenhuma mensagem será enviada.\n")
        monitorar_inbox(pagina)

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
