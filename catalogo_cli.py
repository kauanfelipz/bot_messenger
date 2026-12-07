
from products.catalog import (
    adicionar_produto,
    listar_catalogo,
    pesquisar_catalogo,
    obter_detalhes,
    editar_produto,
    excluir_produto,
    listar_excluidos,
    recuperar_produto,
    formatar_preco
)


def cadastrar():
    print("\n--- CADASTRO DE PRODUTO ---")

    nome = input("Nome: ").strip()
    categoria = input("Categoria: ").strip()
    descricao = input("Descrição: ").strip()

    condicao_opcao = input("Condição (1-Novo / 2-Usado): ").strip()

    if condicao_opcao not in ("1", "2"):
        print("Opção inválida.")
        return

    condicao = "novo" if condicao_opcao == "1" else "usado"

    preco = float(input("Preço: R$ ").replace(",", "."))

    minimo = input("Preço mínimo interno (ENTER para ignorar): ").strip()
    preco_minimo = float(minimo.replace(",", ".")) if minimo else None

    estoque = int(input("Estoque: "))

    garantia = input("Garantia: ").strip()
    pagamento = input("Pagamento: ").strip()
    entrega = input("Entrega/retirada: ").strip()

    produto_id = adicionar_produto(
        nome=nome,
        categoria=categoria,
        descricao=descricao,
        condicao=condicao,
        preco=preco,
        preco_minimo=preco_minimo,
        estoque=estoque,
        garantia=garantia,
        pagamento=pagamento,
        entrega=entrega
    )

    print(f"\nProduto cadastrado! ID: {produto_id}")


def listar():
    produtos = listar_catalogo()

    print("\n--- PRODUTOS ATIVOS ---")

    if not produtos:
        print("Nenhum produto cadastrado.")
        return

    for p in produtos:
        print(
            f"\nID: {p['id']} | {p['nome']}"
            f"\nCondição: {p['condicao']}"
            f"\nPreço: {formatar_preco(p['preco'])}"
            f"\nEstoque: {p['estoque']}"
        )


def pesquisar():
    termo = input("\nNome do produto: ").strip()
    produtos = pesquisar_catalogo(termo)

    if not produtos:
        print("Nenhum produto encontrado.")
        return

    for p in produtos:
        print(f"\nID: {p['id']} - {p['nome']}")
        print(f"Preço: {formatar_preco(p['preco'])}")
        print(f"Descrição: {p['descricao']}")


def pedir_texto(rotulo, atual, obrigatorio=False):
    entrada = input(
        f"{rotulo} [{atual or 'vazio'}] (ENTER mantém, - limpa): "
    ).strip()

    if entrada == "":
        return atual

    if entrada == "-":
        if obrigatorio:
            print("Campo obrigatório. Mantendo valor atual.")
            return atual
        return None

    return entrada


def pedir_numero(rotulo, atual):
    entrada = input(f"{rotulo} [{atual}]: ").strip()

    if not entrada:
        return atual

    return float(entrada.replace(",", "."))


def editar():
    print("\n--- EDITAR PRODUTO ---")

    produto_id = int(input("ID do produto: "))
    p = obter_detalhes(produto_id)

    if not p:
        print("Produto não encontrado.")
        return

    print(f"\nEditando: {p['nome']}")
    print("Pressione ENTER para manter cada informação.")

    nome = pedir_texto("Nome", p["nome"], True)
    categoria = pedir_texto("Categoria", p["categoria"])
    descricao = pedir_texto("Descrição", p["descricao"], True)

    condicao_atual = p["condicao"]
    condicao = input(
        f"Condição (novo/usado) [{condicao_atual}]: "
    ).strip().lower()

    if not condicao:
        condicao = condicao_atual

    preco = pedir_numero("Preço", p["preco"])

    minimo_atual = p["preco_minimo"]
    minimo_texto = input(
        f"Preço mínimo [{minimo_atual if minimo_atual is not None else 'não definido'}] "
        "(ENTER mantém, - remove): "
    ).strip()

    if minimo_texto == "-":
        preco_minimo = None
    elif minimo_texto:
        preco_minimo = float(minimo_texto.replace(",", "."))
    else:
        preco_minimo = minimo_atual

    estoque = int(pedir_numero("Estoque", p["estoque"]))

    garantia = pedir_texto("Garantia", p["garantia"])
    pagamento = pedir_texto("Pagamento", p["pagamento"])
    entrega = pedir_texto("Entrega", p["entrega"])

    sucesso = editar_produto(
        produto_id,
        nome=nome,
        categoria=categoria,
        descricao=descricao,
        condicao=condicao,
        preco=preco,
        preco_minimo=preco_minimo,
        estoque=estoque,
        garantia=garantia,
        pagamento=pagamento,
        entrega=entrega
    )

    print("Produto atualizado!" if sucesso else "Não foi possível atualizar.")


def excluir():
    print("\n--- ARQUIVAR PRODUTO ---")

    produto_id = int(input("ID do produto: "))
    produto = obter_detalhes(produto_id)

    if not produto:
        print("Produto não encontrado.")
        return

    print(f"Produto: {produto['nome']}")
    confirmacao = input("Digite SIM para arquivar: ").strip()

    if confirmacao == "SIM":
        if excluir_produto(produto_id):
            print("Produto arquivado com sucesso.")
        else:
            print("Não foi possível arquivar.")
    else:
        print("Operação cancelada.")


def restaurar():
    produtos = listar_excluidos()

    print("\n--- PRODUTOS ARQUIVADOS ---")

    if not produtos:
        print("Não existem produtos arquivados.")
        return

    for p in produtos:
        print(f"ID: {p['id']} | {p['nome']}")

    produto_id = int(input("\nID que deseja restaurar: "))

    if recuperar_produto(produto_id):
        print("Produto restaurado!")
    else:
        print("Produto não encontrado nos arquivados.")


def menu():
    while True:
        print("""
========== GERENCIADOR DE PRODUTOS ==========

1 - Cadastrar produto
2 - Listar produtos
3 - Pesquisar produto
4 - Editar produto
5 - Arquivar produto
6 - Restaurar produto
0 - Sair

=============================================
""")

        opcao = input("Escolha: ").strip()

        try:
            if opcao == "1":
                cadastrar()
            elif opcao == "2":
                listar()
            elif opcao == "3":
                pesquisar()
            elif opcao == "4":
                editar()
            elif opcao == "5":
                excluir()
            elif opcao == "6":
                restaurar()
            elif opcao == "0":
                break
            else:
                print("Opção inválida.")

        except (ValueError, TypeError) as erro:
            print(f"Erro nos dados: {erro}")
        except Exception as erro:
            print(f"Erro inesperado: {erro}")


if __name__ == "__main__":
    menu()
