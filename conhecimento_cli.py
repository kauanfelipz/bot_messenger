"""Responde dúvidas pendentes da operação, sem abrir o navegador."""

from database.database import inicializar_banco, listar_duvidas_pendentes, responder_duvida


def main() -> None:
    inicializar_banco()
    duvidas = listar_duvidas_pendentes()
    if not duvidas:
        print("Nenhuma dúvida pendente.")
        return
    for duvida in duvidas:
        print(f"\nDúvida #{duvida['id']} — anúncio: {duvida['titulo_anuncio'] or 'não informado'}")
        print(f"Cliente: {duvida['pergunta']}")
        resposta = input("Resposta confirmada (ENTER para deixar pendente): ").strip()
        if resposta:
            responder_duvida(duvida["id"], resposta)
            print("Resposta salva para perguntas iguais neste anúncio.")


if __name__ == "__main__":
    main()
