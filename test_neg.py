
from database.database import (
    inicializar_banco,
    registrar_ou_atualizar_negociacao,
    consultar_historico_negociacao
)

from products.catalog import listar_catalogo


def main():

    inicializar_banco()

    conversa_id = input("ID da conversa: ").strip()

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

    produto_id = int(input("\nID do produto: "))

    preco = float(
        input("Preço anunciado: R$ ").replace(",", ".")
    )

    negociacao_id = registrar_ou_atualizar_negociacao(
        conversa_id=conversa_id,
        produto_id=produto_id,
        status="interessado",
        preco_anunciado=preco
    )

    print(f"\nNegociação registrada: {negociacao_id}")

    novo_preco = float(
        input("Simule uma nova proposta de preço: R$ ").replace(",", ".")
    )

    registrar_ou_atualizar_negociacao(
        conversa_id=conversa_id,
        produto_id=produto_id,
        preco_final=novo_preco,
        status="aguardando_confirmacao"
    )

    print("\n--- HISTÓRICO DA NEGOCIAÇÃO ---")

    eventos = consultar_historico_negociacao(negociacao_id)

    for evento in eventos:
        print(
            f"\nEvento: {evento['tipo_evento']}"
            f"\nAnterior: {evento['valor_anterior']}"
            f"\nNovo: {evento['valor_novo']}"
            f"\nDetalhe: {evento['detalhe']}"
        )


if __name__ == "__main__":
    main()
