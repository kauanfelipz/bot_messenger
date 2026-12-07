
from ai.assistant import gerar_resposta

from database.database import (
    inicializar_banco,
    obter_historico_conversa,
    salvar_interacao
)


def main():

    inicializar_banco()

    print("\n================================")
    print("      VENDEDOR VIRTUAL - IA")
    print("================================")

    conversa_id = input(
        "Identificador da conversa: "
    ).strip()

    if not conversa_id:
        print("Identificador obrigatório.")
        return

    historico = obter_historico_conversa(conversa_id)

    if historico:
        print("\nHistórico anterior recuperado!")
    else:
        print("\nNova conversa iniciada!")

    print("\nDigite SAIR para encerrar.\n")

    while True:

        mensagem = input("Cliente: ").strip()

        if mensagem.upper() == "SAIR":
            print("Atendimento encerrado.")
            break

        try:

            resposta = gerar_resposta(
                mensagem,
                historico
            )

            salvar_interacao(
                conversa_id,
                mensagem,
                resposta
            )

            historico = obter_historico_conversa(
                conversa_id
            )

            print(f"\nVendedor virtual: {resposta}\n")

        except Exception as erro:
            print(f"\nErro: {erro}\n")


if __name__ == "__main__":
    main()
