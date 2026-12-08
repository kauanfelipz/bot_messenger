"""Abre uma sessão persistente do Chromium no Facebook Marketplace.

A pasta de perfil é criada na raiz do projeto e mantém o login entre execuções.
Ela deve permanecer no .gitignore (não enviar cookies/sessão ao GitHub).
"""

from pathlib import Path
from typing import Tuple
from random import uniform, randint

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright


# Resolve o caminho pela localização deste arquivo, não pelo diretório do terminal.
RAIZ_PROJETO = Path(__file__).resolve().parents[1]
PASTA_PERFIL = RAIZ_PROJETO / "kakajotta_auto"
URL_MARKETPLACE = "https://www.messenger.com/marketplace"
TIMEOUT_PADRAO_MS = randint(60_000, 100_000)

def iniciar_sessao_marketplace(
    *, headless: bool = False, timeout_ms: int = TIMEOUT_PADRAO_MS
) -> Tuple[Playwright, BrowserContext, Page]:
    """Inicia o Chromium com perfil persistente e abre o Marketplace.

    Retorna (playwright, contexto, pagina). O chamador deve fechar a sessão
    usando encerrar_sessao_marketplace() quando terminar.
    """
    PASTA_PERFIL.mkdir(parents=True, exist_ok=True)
    playwright = sync_playwright().start()

    try:
        contexto = playwright.chromium.launch_persistent_context(
            user_data_dir=str(PASTA_PERFIL),
            headless=headless,
        )

        pagina = contexto.pages[0] if contexto.pages else contexto.new_page()
        pagina.set_default_timeout(timeout_ms)
        pagina.goto(
            URL_MARKETPLACE,
            wait_until="domcontentloaded",
            timeout=timeout_ms,
        )

        print(f"Título: {pagina.title()}")
        print(f"URL: {pagina.url}")
        return playwright, contexto, pagina

    except Exception:
        playwright.stop()
        raise


def encerrar_sessao_marketplace(
    playwright: Playwright, contexto: BrowserContext
) -> None:
    """Fecha o contexto e encerra o Playwright, mesmo se houver erro ao fechar."""
    try:
        contexto.close()
    finally:
        playwright.stop()


def main() -> None:
    playwright = None
    contexto = None

    try:
        playwright, contexto, _pagina = iniciar_sessao_marketplace()
        input("\nMarketplace aberto. Pressione ENTER para encerrar... ")

    except KeyboardInterrupt:
        print("\nExecução interrompida.")

    except Exception as erro:
        print(f"\nFalha ao abrir o Marketplace: {erro}")
        raise

    finally:
        if playwright is not None and contexto is not None:
            encerrar_sessao_marketplace(playwright, contexto)


if __name__ == "__main__":
    main()
