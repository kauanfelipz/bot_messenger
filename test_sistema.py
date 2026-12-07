"""Menu unificado para testar atendimento, IA e negociações do Messenger Bot."""

from ai.assistant import gerar_resposta, IAIndisponivelError
from database.database import (
    inicializar_banco,
    registrar_cliente,
    criar_conversa,
    obter_conversa,
    obter_historico_conversa,
    salvar_mensagem,
    salvar_interacao,
    registrar_ou_atualizar_negociacao,
    consultar_historico_negociacao,
)
from products.catalog import listar_catalogo


def ler_preco(prompt):
    """Lê um preço positivo aceitando vírgula ou ponto decimal."""
    while True:
        valor = input(prompt).strip().replace("R$", "").strip()
        try:
            preco = float(valor.replace(",", "."))
            if preco <= 0:
                print("Digite um valor maior que zero.")
                continue
            return preco
        except ValueError:
            print("Preço inválido. Exemplo: 219,90")


def atendimento_completo():
    """Registra/recupera cliente e conversa; salva cada mensagem separadamente."""
    print("\n========== ATENDIMENTO COMPLETO ==========")

    nome = input("Nome do cliente: ").strip()
    identificador = input("Identificador único do cliente (ex: joao_01): ").strip()

    if not nome or not identificador:
        print("Nome e identificador são obrigatórios.")
        return

    cliente_id = registrar_cliente(
        nome=nome,
        canal="teste",
        identificador_externo=identificador,
    )
    print(f"\nCliente reconhecido! ID: {cliente_id}")

    conversa_id = input("ID da conversa existente (ENTER para criar uma): ").strip()

    if conversa_id:
        conversa = obter_conversa(conversa_id)
        if not conversa:
            print("Conversa não encontrada.")
            return
        if conversa["cliente_id"] != cliente_id:
            print("Essa conversa pertence a outro cliente.")
            return
    else:
        conversa_id = criar_conversa(cliente_id=cliente_id, origem="teste")

    print(f"\nConversa: {conversa_id}")
    historico = obter_historico_conversa(conversa_id)
    print(f"Mensagens recuperadas: {len(historico)}")
    executar_chat(conversa_id, salvar_mensagem_separada=True)


def atendimento_ia_por_id():
    """Testa a IA em uma conversa existente, usando salvar_interacao."""
    print("\n========== TESTE DIRETO DA IA ==========")

    conversa_id = input("Identificador da conversa existente: ").strip()
    if not conversa_id:
        print("Identificador obrigatório.")
        return

    historico = obter_historico_conversa(conversa_id)
    if historico:
        print("\nHistórico anterior recuperado!")
    else:
        print("\nNenhum histórico encontrado para essa conversa.")

    print("Digite SAIR para encerrar.\n")

    while True:
        mensagem = input("Cliente: ").strip()

        if mensagem.upper() == "SAIR":
            print("Atendimento encerrado.")
            break
        if not mensagem:
            continue

        try:
            resposta = gerar_resposta(mensagem, historico)
            salvar_interacao(conversa_id, mensagem, resposta)
            historico = obter_historico_conversa(conversa_id)
            print(f"\nVendedor virtual: {resposta}\n")
        except IAIndisponivelError as erro:
            print(f"\nVendedor virtual: {erro}\n")
        except Exception as erro:
            print(f"\nErro no teste de IA: {erro}\n")


def executar_chat(conversa_id, salvar_mensagem_separada=True):
    """Loop compartilhado do atendimento completo."""
    print("\nAtendimento iniciado! Digite SAIR para encerrar.\n")

    while True:
        mensagem = input("Cliente: ").strip()

        if mensagem.upper() == "SAIR":
            print("Atendimento encerrado.")
            break
        if not mensagem:
            continue

        try:
            # O histórico é lido antes de registrar a nova mensagem do cliente.
            historico_anterior = obter_historico_conversa(conversa_id)

            if salvar_mensagem_separada:
                salvar_mensagem(conversa_id, "user", mensagem)

            resposta = gerar_resposta(mensagem, historico_anterior)

            if salvar_mensagem_separada:
                salvar_mensagem(conversa_id, "assistant", resposta)
            else:
                salvar_interacao(conversa_id, mensagem, resposta)

            print(f"\nVendedor virtual: {resposta}\n")

        except IAIndisponivelError as erro:
            print(f"\nVendedor virtual: {erro}\n")
        except Exception as erro:
            print(f"\nErro inesperado: {erro}\n")


def testar_negociacao():
    """Registra uma negociação, atualiza a proposta e exibe seu histórico."""
    print("\n========== TESTE DE NEGOCIAÇÃO ==========")

    conversa_id = input("ID da conversa: ").strip()
    if not conversa_id:
        print("ID da conversa é obrigatório.")
        return

    produtos = listar_catalogo()
    if not produtos:
        print("Nenhum produto cadastrado.")
        return

    print("\nPRODUTOS DISPONÍVEIS:")
    for produto in produtos:
        print(
            f"{produto['id']} - {produto['nome']} "
            f"- R$ {produto['preco']:.2f}"
        )

    ids_disponiveis = {str(produto["id"]) for produto in produtos}
    while True:
        produto_id = input("\nID do produto: ").strip()
        if produto_id in ids_disponiveis:
            # Mantém o tipo do ID retornado pelo catálogo.
            produto_id = next(
                produto["id"] for produto in produtos
                if str(produto["id"]) == produto_id
            )
            break
        print("ID de produto não encontrado no catálogo.")

    preco_anunciado = ler_preco("Preço anunciado: R$ ")
    negociacao_id = registrar_ou_atualizar_negociacao(
        conversa_id=conversa_id,
        produto_id=produto_id,
        status="interessado",
        preco_anunciado=preco_anunciado,
    )
    print(f"\nNegociação registrada: {negociacao_id}")

    novo_preco = ler_preco("Simule uma nova proposta de preço: R$ ")
    registrar_ou_atualizar_negociacao(
        conversa_id=conversa_id,
        produto_id=produto_id,
        preco_final=novo_preco,
        status="aguardando_confirmacao",
    )

    print("\n--- HISTÓRICO DA NEGOCIAÇÃO ---")
    eventos = consultar_historico_negociacao(negociacao_id)
    if not eventos:
        print("Nenhum evento encontrado para essa negociação.")
        return

    for evento in eventos:
        print(
            f"\nEvento: {evento['tipo_evento']}"
            f"\nAnterior: {evento['valor_anterior']}"
            f"\nNovo: {evento['valor_novo']}"
            f"\nDetalhe: {evento['detalhe']}"
        )


def main():
    try:
        inicializar_banco()
    except Exception as erro:
        print(f"Não foi possível inicializar o banco de dados: {erro}")
        return

    while True:
        print("\n========================================")
        print("          MESSENGER BOT - TESTES")
        print("========================================")
        print("1 - Atendimento completo (cliente + conversa + IA)")
        print("2 - Teste direto da IA (conversa existente)")
        print("3 - Teste de negociação e histórico")
        print("0 - Sair")

        opcao = input("\nEscolha uma opção: ").strip()

        if opcao == "1":
            atendimento_completo()
        elif opcao == "2":
            atendimento_ia_por_id()
        elif opcao == "3":
            testar_negociacao()
        elif opcao == "0":
            print("Encerrando testes.")
            break
        else:
            print("Opção inválida. Escolha 0, 1, 2 ou 3.")


if __name__ == "__main__":
    main()
