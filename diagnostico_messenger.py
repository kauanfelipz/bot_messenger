"""Inspeciona a conversa aberta no Messenger usando a sessão persistente.

O script apenas lê a estrutura visível da conversa. Não envia mensagens,
 não clica em conversas e não altera dados.
"""

from pathlib import Path
from playwright.sync_api import sync_playwright

RAIZ_PROJETO = Path(__file__).resolve().parent
PASTA_PERFIL = RAIZ_PROJETO / "kakajotta_auto"
URL_MARKETPLACE = "https://www.messenger.com/marketplace"


def main() -> None:
    PASTA_PERFIL.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        contexto = p.chromium.launch_persistent_context(
            user_data_dir=str(PASTA_PERFIL),
            headless=False,
        )

        try:
            pagina = contexto.pages[0] if contexto.pages else contexto.new_page()
            pagina.set_default_timeout(15_000)
            pagina.goto(URL_MARKETPLACE, wait_until="domcontentloaded")

            print("Marketplace aberto.")
            input(
                "Abra manualmente uma conversa de TESTE e pressione ENTER "
                "para inspecionar os elementos visíveis... "
            )

            resultado = pagina.locator('[data-scope="messages_table"]').evaluate_all(
                """elements => elements.map((el, index) => {
                    const rect = el.getBoundingClientRect();
                    const text = (el.innerText || el.textContent || '')
                        .replace(/\\s+/g, ' ')
                        .trim();
                    const style = window.getComputedStyle(el);
                    return {
                        index,
                        tag: el.tagName.toLowerCase(),
                        role: el.getAttribute('role'),
                        aria_label: el.getAttribute('aria-label'),
                        data_scope: el.getAttribute('data-scope'),
                        class_name: String(el.className || '').slice(0, 180),
                        texto: text.slice(0, 240),
                        texto_tamanho: text.length,
                        x: Math.round(rect.x),
                        y: Math.round(rect.y),
                        largura: Math.round(rect.width),
                        altura: Math.round(rect.height),
                        display: style.display,
                        visivel: !!(rect.width && rect.height && style.visibility !== 'hidden'),
                        filhos: Array.from(el.children).slice(0, 4).map(child => ({
                            tag: child.tagName.toLowerCase(),
                            role: child.getAttribute('role'),
                            aria_label: child.getAttribute('aria-label'),
                            class_name: String(child.className || '').slice(0, 120),
                            texto: (child.innerText || child.textContent || '')
                                .replace(/\\s+/g, ' ').trim().slice(0, 160)
                        }))
                    };
                })"""
            )

            print("\n--- ELEMENTOS DA CONVERSA ---")
            if not resultado:
                print("Nenhum elemento [data-scope='messages_table'] encontrado.")
            else:
                for item in resultado:
                    print(item)

            print("\n--- CAMPO DE RESPOSTA ---")
            caixas = pagina.locator('[role="textbox"][contenteditable="true"]').evaluate_all(
                """elements => elements.map(el => ({
                    aria_label: el.getAttribute('aria-label'),
                    placeholder: el.getAttribute('data-placeholder'),
                    texto_atual: (el.innerText || '').trim(),
                    class_name: String(el.className || '').slice(0, 180)
                }))"""
            )
            for caixa in caixas:
                print(caixa)

            print(
                "\nInspeção concluída. Nada foi enviado. "
                "Revise e oculte nomes/trechos privados antes de compartilhar a saída."
            )
            input("Pressione ENTER para fechar o navegador... ")

        finally:
            contexto.close()


if __name__ == "__main__":
    main()
