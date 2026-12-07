"""Atendimento assistido do Marketplace usando Playwright + Gemini + SQLite.

Monitora somente a conversa que estiver aberta no navegador. Mensagens novas
recebidas geram uma sugestao de resposta, mas o envio exige confirmacao no
terminal. O script nao percorre nem abre automaticamente outras conversas.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Optional

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from ai.assistant import IAIndisponivelError, gerar_resposta
from browser.marketplace import (
    encerrar_sessao_marketplace,
    iniciar_sessao_marketplace,
)
from database.database import (
    criar_conversa,
    inicializar_banco,
    listar_conversas_cliente,
    obter_historico_conversa,
    registrar_cliente,
    salvar_mensagem,
)


SELETOR_MENSAGENS = 'div[data-scope="messages_table"][aria-label^="Às"]'
SELETOR_COMPOSER = 'div[role="textbox"][contenteditable="true"]'
PREFIXO_COMPOSER = "Escrever para "
INTERVALO_POLL_SEGUNDOS = 2
LIMITE_HISTORICO_INICIAL = 40
ATRASO_DIGITACAO_MS = 65  # efeito visual de digitação sequencial, em ritmo fixo


@dataclass(frozen=True)
class MensagemVisivel:
    chave: str
    horario: str
    remetente: str
    role: str
    texto: str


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


def obter_identificacao_conversa(pagina) -> tuple[str, str]:
    composer = pagina.locator(SELETOR_COMPOSER).first
    aria_label = composer.get_attribute("aria-label") or ""

    if not aria_label.startswith(PREFIXO_COMPOSER):
        raise RuntimeError(
            "Não consegui identificar a conversa aberta. "
            "Abra uma conversa do Marketplace e tente novamente."
        )

    titulo = aria_label[len(PREFIXO_COMPOSER):].strip()
    if not titulo:
        raise RuntimeError("O Messenger não informou o título da conversa.")

    # O título combina comprador e anúncio, por exemplo:
    # 'Maria Jose · Tv de tubo (funcionando)'. É usado como chave de ligação
    # local até termos acesso a um identificador estável de thread.
    nome_cliente = titulo.split("·", 1)[0].strip() or titulo
    chave_externa = titulo.casefold()
    return nome_cliente, chave_externa


def obter_ou_criar_conversa(nome_cliente: str, chave_externa: str) -> str:
    cliente_id = registrar_cliente(
        nome=nome_cliente,
        canal="facebook_marketplace",
        identificador_externo=chave_externa,
    )

    conversas = listar_conversas_cliente(cliente_id)
    for conversa in conversas:
        if conversa["status"] == "aberta":
            return conversa["id"]

    return criar_conversa(
        cliente_id=cliente_id,
        origem="facebook_marketplace",
    )


def importar_contexto_inicial(conversa_id: str, mensagens: list[MensagemVisivel]) -> None:
    """Importa as mensagens já visíveis apenas quando a conversa está vazia."""
    historico_atual = obter_historico_conversa(conversa_id)
    if historico_atual:
        return

    for mensagem in mensagens[-LIMITE_HISTORICO_INICIAL:]:
        salvar_mensagem(conversa_id, mensagem.role, mensagem.texto)

    if mensagens:
        print(
            f"Contexto inicial importado: "
            f"{min(len(mensagens), LIMITE_HISTORICO_INICIAL)} mensagens."
        )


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


def enviar_com_confirmacao(pagina, conversa_id: str, mensagem_cliente: str, resposta: str) -> bool:
    print("\nSugestão do Gemini:")
    print(f"{resposta}\n")

    decisao = input("Enviar esta resposta pelo Messenger? [s/N]: ").strip().casefold()
    if decisao not in {"s", "sim"}:
        print("Resposta não enviada. Vou guardar a mensagem recebida no histórico.")
        salvar_mensagem_se_nova(conversa_id, "user", mensagem_cliente)
        return False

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
        print(
            "Não consegui confirmar visualmente o envio. "
            "Confira a conversa antes de tentar enviar novamente."
        )
        return False

    # Registra a interação somente depois de localizar a resposta enviada no DOM.
    salvar_mensagem_se_nova(conversa_id, "user", mensagem_cliente)
    salvar_mensagem_se_nova(conversa_id, "assistant", resposta)
    print("Resposta enviada e histórico atualizado.")
    return True


def monitorar_conversa(pagina) -> None:
    try:
        pagina.locator(SELETOR_COMPOSER).first.wait_for(timeout=180_000)
    except PlaywrightTimeoutError as erro:
        raise RuntimeError(
            "Nenhuma conversa foi aberta em 3 minutos. "
            "Abra uma conversa e execute novamente."
        ) from erro

    nome_cliente, chave_externa = obter_identificacao_conversa(pagina)
    conversa_id = obter_ou_criar_conversa(nome_cliente, chave_externa)

    mensagens_iniciais = ler_mensagens_visiveis(pagina)
    importar_contexto_inicial(conversa_id, mensagens_iniciais)

    # As mensagens presentes ao iniciar são tratadas como histórico, não como
    # novas mensagens a responder. Só mensagens que surgirem depois serão lidas.
    mensagens_vistas = {mensagem.chave for mensagem in mensagens_iniciais}

    print(f"\nMonitorando: {nome_cliente}")
    print(f"Conversa local: {conversa_id}")
    print("Somente esta conversa será monitorada.")
    print("Pressione Ctrl+C para parar.\n")

    titulo_inicial = pagina.locator(SELETOR_COMPOSER).first.get_attribute("aria-label")

    while True:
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

            # Marca como vista antes do processamento para não duplicar chamadas
            # durante o mesmo ciclo de polling.
            mensagens_vistas.add(mensagem.chave)

            if mensagem.role == "assistant":
                # Registra também respostas digitadas manualmente no Messenger.
                salvar_mensagem_se_nova(conversa_id, "assistant", mensagem.texto)
                continue

            print(f"\nNova mensagem de {mensagem.remetente}: {mensagem.texto}")
            historico = obter_historico_conversa(conversa_id)

            try:
                resposta = gerar_resposta(mensagem.texto, historico)
                enviar_com_confirmacao(
                    pagina,
                    conversa_id,
                    mensagem.texto,
                    resposta,
                )
            except IAIndisponivelError as erro:
                salvar_mensagem_se_nova(conversa_id, "user", mensagem.texto)
                print(f"Gemini indisponível: {erro}")
            except Exception as erro:
                salvar_mensagem_se_nova(conversa_id, "user", mensagem.texto)
                print(f"Erro ao processar a mensagem: {erro}")

        time.sleep(INTERVALO_POLL_SEGUNDOS)


def main() -> None:
    inicializar_banco()
    playwright = None
    contexto = None

    try:
        playwright, contexto, pagina = iniciar_sessao_marketplace()
        input(
            "\nNo navegador, abra manualmente a conversa que deseja monitorar. "
            "Depois pressione ENTER aqui... "
        )
        monitorar_conversa(pagina)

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
