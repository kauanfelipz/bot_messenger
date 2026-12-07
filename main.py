from playwright.sync_api import sync_playwright

def main():
    with sync_playwright() as p:

        contexto = p.chromium.launch_persistent_context(
            user_data_dir="./kakajotta_auto",
            headless=False
        )

        pagina = (
            contexto.pages[0]
            if contexto.pages
            else contexto.new_page()
        )

        pagina.goto("https://www.messenger.com/marketplace")

        print("Título:", pagina.title())
        print("URL:", pagina.url)

        input("\nPressione ENTER para encerrar...")

        contexto.close()


if __name__ == "__main__":
    main()