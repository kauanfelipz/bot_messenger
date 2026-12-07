
from ai.assistant import gerar_resposta, IAIndisponivelError
from database.database import (
    inicializar_banco,
    registrar_cliente,
    criar_conversa,
    obter_conversa,
    obter_historico_conversa,
    salvar_mensagem
)


def main():

    inicializar_banco()

    print("\n====================================")
    print("       GERENCIADOR DE ATENDIMENTO")
    print("====================================")

    nome = input("\nNome do cliente: ").strip()

    identificador = input(
        "Identificador único do cliente (ex: joao_01): "
    ).strip()

    if not nome or not identificador:
        print("Nome e identificador são obrigatórios.")
        return

    cliente_id = registrar_cliente(
        nome=nome,
        canal="teste",
        identificador_externo=identificador
    )

    print(f"\nCliente reconhecido! ID: {cliente_id}")

    conversa_id = input(
        "\nID da conversa existente (ENTER para nova): "
    ).strip()

    if conversa_id:

        conversa = obter_conversa(conversa_id)

        if not conversa:
            print("Conversa não encontrada.")
            return

        if conversa["cliente_id"] != cliente_id:
            print("Essa conversa pertence a outro cliente.")
            return

    else:

        conversa_id = criar_conversa(
            cliente_id=cliente_id,
            origem="teste"
        )

    print(f"\nConversa: {conversa_id}")

    historico = obter_historico_conversa(conversa_id)

    print(f"Mensagens recuperadas: {len(historico)}")
    print("\nAtendimento iniciado!")
    print("Digite SAIR para encerrar.\n")

    
    while True:

        mensagem = input("Cliente: ").strip()

        if mensagem.upper() == "SAIR":
            print("Atendimento encerrado.")
            break

        if not mensagem:
            continue

        try:
            # Recupera o histórico antes da nova mensagem
            historico_anterior = obter_historico_conversa(
                conversa_id
            )

            # Registra a mensagem recebida
            salvar_mensagem(
                conversa_id,
                "user",
                mensagem
            )

            # Consulta a inteligência artificial
            resposta = gerar_resposta(
                mensagem,
                historico_anterior
            )

            # Registra somente respostas válidas
            salvar_mensagem(
                conversa_id,
                "assistant",
                resposta
            )

            print(f"\nVendedor virtual: {resposta}\n")

        except IAIndisponivelError as erro:
            print(f"\nVendedor virtual: {erro}\n")

        except Exception as erro:
            print(f"\nErro inesperado: {erro}\n")


if __name__ == "__main__":
    main()
