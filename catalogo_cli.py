from products.catalog import (
    adicionar_produto,
    listar_catalogo,
    pesquisar_catalogo,
    obter_detalhes,
    editar_produto,
    excluir_produto,
    listar_excluidos,
    recuperar_produto,
    formatar_preco,
    adicionar_servico,
    listar_servicos,
    pesquisar_servicos,
    obter_detalhes_servico,
    editar_servico,
    arquivar_servico,
    listar_servicos_arquivados,
    recuperar_servico,
)
from products.research import (
    PesquisaProdutoError,
    pesquisar_produto_online,
    salvar_fontes_produto,
    obter_fontes_produto,
)
from database.database import inicializar_banco


def _ler_preco(rotulo):
    while True:
        texto = input(rotulo).strip().replace("R$", "").replace(" ", "")
        try:
            valor = float(texto.replace(".", "").replace(",", "."))
            if valor < 0:
                raise ValueError
            return valor
        except ValueError:
            print("Informe um valor válido, por exemplo: 249,90")


def _mostrar_pesquisa(dados):
    print("\n--- RESULTADO DA PESQUISA ---")
    print(f"Correspondência: {dados['correspondencia']}")
    if dados.get("provedor_pesquisa"):
        print(f"Busca realizada por: {dados['provedor_pesquisa']}")
    print(f"Nome: {dados['nome'] or 'Não identificado'}")
    print(f"Marca: {dados['marca'] or 'Não identificada'}")
    print(f"Categoria: {dados['categoria'] or 'Não identificada'}")
    print(f"\nDescrição sugerida:\n{dados['descricao'] or 'Não disponível'}")

    especificacoes = dados.get("especificacoes") or []
    if especificacoes:
        print("\nEspecificações confirmadas:")
        for item in especificacoes:
            print(f"  • {item}")

    if dados.get("observacoes"):
        print(f"\nObservações: {dados['observacoes']}")

    alternativas = dados.get("modelos_alternativos") or []
    if alternativas:
        print("\nModelos que podem corresponder ao termo:")
        for item in alternativas:
            if isinstance(item, dict):
                print(f"  • {item.get('nome', 'Modelo')}: {item.get('diferenca', '')}")
            else:
                print(f"  • {item}")

    print("\nFontes consultadas:")
    for fonte in dados.get("fontes", []):
        print(f"  • {fonte.get('titulo') or 'Fonte'}: {fonte.get('url')}")
    if not dados.get("fontes"):
        print("  Nenhum link verificável foi retornado.")


def cadastrar_pesquisando():
    print("\n--- CADASTRO INTELIGENTE DE PRODUTO ---")
    termo = input("Marca e modelo (ex.: Pioneer DEH-3UB): ").strip()
    if not termo:
        print("Informe o modelo do produto.")
        return

    print("\nPesquisando na internet com buscadores públicos gratuitos + Gemini...")
    try:
        dados = pesquisar_produto_online(termo)
    except (PesquisaProdutoError, ValueError) as erro:
        print(f"Não foi possível pesquisar o produto: {erro}")
        return

    _mostrar_pesquisa(dados)

    if dados["correspondencia"] == "nao_encontrada":
        print("\nNão foi possível identificar o modelo com segurança. Produto não cadastrado.")
        return

    if dados["correspondencia"] == "ambigua":
        print("\nO termo retornou modelos possivelmente diferentes. Refine a busca e tente novamente.")
        return

    if not dados.get("fontes"):
        print("\nSem fontes verificáveis. Cadastro automático bloqueado.")
        return

    confirmar = input("\nOs dados correspondem ao produto que você tem? [S/n]: ").strip().lower()
    if confirmar not in ("", "s", "sim"):
        print("Cadastro cancelado.")
        return

    nome = input(f"Nome [{dados['nome']}], ENTER mantém: ").strip() or dados["nome"]
    categoria = input(f"Categoria [{dados['categoria']}], ENTER mantém: ").strip() or dados["categoria"]
    descricao_padrao = dados["descricao"]
    if dados.get("especificacoes"):
        descricao_padrao += "\n\nEspecificações: " + "; ".join(dados["especificacoes"])
    descricao = input("Descrição [ENTER mantém a descrição pesquisada]: ").strip() or descricao_padrao

    condicao_opcao = input("Condição (1-Novo / 2-Usado): ").strip()
    if condicao_opcao not in ("1", "2"):
        print("Opção inválida. Cadastro cancelado.")
        return
    condicao = "novo" if condicao_opcao == "1" else "usado"

    preco = _ler_preco("Preço de venda: R$ ")
    minimo = input("Preço mínimo interno (ENTER para ignorar): ").strip()
    preco_minimo = float(minimo.replace(".", "").replace(",", ".")) if minimo else None
    if preco_minimo is not None and (preco_minimo < 0 or preco_minimo > preco):
        print("Preço mínimo inválido: ele deve ser positivo e não pode superar o preço de venda.")
        return

    try:
        estoque = int(input("Estoque: ").strip())
        if estoque < 0:
            raise ValueError
    except ValueError:
        print("Estoque inválido. Cadastro cancelado.")
        return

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
        entrega=entrega,
    )

    try:
        salvar_fontes_produto(produto_id, dados["fontes"])
    except Exception as erro:
        print(f"Produto cadastrado, mas não consegui salvar os links das fontes: {erro}")
        print("Guarde os links exibidos acima para referência.")

    print(f"\nProduto cadastrado! ID: {produto_id}")



def atualizar_descricao_pesquisando():
    """Pesquisa novamente um produto existente e atualiza somente sua descrição."""
    print("\n--- ATUALIZAR DESCRIÇÃO COM PESQUISA ---")
    try:
        produto_id = int(input("ID do produto: ").strip())
    except ValueError:
        print("ID inválido.")
        return

    produto = obter_detalhes(produto_id)
    if not produto:
        print("Produto não encontrado.")
        return

    termo_padrao = produto.get("nome", "")
    termo = input(f"Marca/modelo para pesquisar [{termo_padrao}]: ").strip() or termo_padrao
    print("\nPesquisando em buscadores públicos gratuitos...")

    try:
        dados = pesquisar_produto_online(termo)
    except (PesquisaProdutoError, ValueError) as erro:
        print(f"Não foi possível pesquisar o produto: {erro}")
        return

    _mostrar_pesquisa(dados)
    if dados["correspondencia"] != "confirmada":
        print("\nNão houve correspondência suficientemente segura. Produto mantido sem alterações.")
        return
    if not dados.get("fontes"):
        print("\nNão há fontes verificáveis. Produto mantido sem alterações.")
        return

    confirmar = input("\nA pesquisa corresponde a este produto? Atualizar somente a descrição? [S/n]: ").strip().lower()
    if confirmar not in ("", "s", "sim"):
        print("Atualização cancelada.")
        return

    descricao_sugerida = dados["descricao"]
    if dados.get("especificacoes"):
        descricao_sugerida += "\n\nEspecificações: " + "; ".join(dados["especificacoes"])
    descricao = input("Descrição [ENTER usa a sugestão]: ").strip() or descricao_sugerida

    # Preserva explicitamente os dados comerciais e a identificação existentes.
    sucesso = editar_produto(
        produto_id,
        nome=produto["nome"],
        categoria=produto.get("categoria"),
        descricao=descricao,
        condicao=produto["condicao"],
        preco=produto["preco"],
        preco_minimo=produto.get("preco_minimo"),
        estoque=produto["estoque"],
        garantia=produto.get("garantia"),
        pagamento=produto.get("pagamento"),
        entrega=produto.get("entrega"),
    )

    if not sucesso:
        print("Não foi possível atualizar a descrição.")
        return

    try:
        salvar_fontes_produto(produto_id, dados["fontes"])
    except Exception as erro:
        print(f"Descrição atualizada, mas não consegui salvar as fontes: {erro}")
        return

    print("Descrição atualizada! Preço, estoque, condição e demais dados comerciais foram preservados.")


def cadastrar_manual():
    """Mantém a possibilidade de cadastrar sem pesquisa online."""
    print("\n--- CADASTRO MANUAL DE PRODUTO ---")
    nome = input("Nome: ").strip()
    categoria = input("Categoria: ").strip()
    descricao = input("Descrição: ").strip()

    condicao_opcao = input("Condição (1-Novo / 2-Usado): ").strip()
    if condicao_opcao not in ("1", "2"):
        print("Opção inválida.")
        return
    condicao = "novo" if condicao_opcao == "1" else "usado"

    preco = _ler_preco("Preço: R$ ")
    minimo = input("Preço mínimo interno (ENTER para ignorar): ").strip()
    preco_minimo = float(minimo.replace(".", "").replace(",", ".")) if minimo else None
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
        entrega=entrega,
    )
    print(f"\nProduto cadastrado! ID: {produto_id}")


def cadastrar_servico_manual():
    print("\n--- CADASTRO MANUAL DE SERVIÇO ---")
    nome = input("Nome do serviço: ").strip()
    categoria = input("Categoria: ").strip()
    descricao = input("Descrição: ").strip()
    agendamento = input("Como agendar: ").strip()
    orcamento = input("Como obter orçamento: ").strip()
    servico_id = adicionar_servico(
        nome=nome,
        categoria=categoria or None,
        descricao=descricao,
        agendamento=agendamento or None,
        orcamento=orcamento or None,
    )
    print(f"\nServiço cadastrado! ID: {servico_id}")


def listar_servicos_cli(servicos=None):
    servicos = [dict(s) for s in (servicos if servicos is not None else listar_servicos())]
    print("\n--- SERVIÇOS ATIVOS ---")
    if not servicos:
        print("Nenhum serviço cadastrado.")
        return
    for servico in servicos:
        print(
            f"\nID: {servico['id']} | {servico['nome']}"
            f"\nCategoria: {servico.get('categoria') or 'Não informada'}"
            f"\nDescrição: {servico['descricao']}"
            f"\nAgendamento: {servico.get('agendamento') or 'Não informado'}"
            f"\nOrçamento: {servico.get('orcamento') or 'Não informado'}"
        )


def pesquisar_servico_cli():
    termo = input("\nNome ou termo do serviço: ").strip()
    listar_servicos_cli(pesquisar_servicos(termo))


def editar_servico_cli():
    try:
        servico_id = int(input("ID do serviço: ").strip())
    except ValueError:
        print("ID inválido.")
        return
    atual = obter_detalhes_servico(servico_id)
    if not atual:
        print("Serviço não encontrado.")
        return
    atual = dict(atual)
    campos = {
        "nome": pedir_texto("Nome", atual["nome"], obrigatorio=True),
        "categoria": pedir_texto("Categoria", atual["categoria"]),
        "descricao": pedir_texto("Descrição", atual["descricao"], obrigatorio=True),
        "agendamento": pedir_texto("Como agendar", atual["agendamento"]),
        "orcamento": pedir_texto("Como obter orçamento", atual["orcamento"]),
    }
    print("Serviço atualizado!" if editar_servico(servico_id, **campos) else "Não foi possível atualizar.")


def arquivar_servico_cli():
    try:
        servico_id = int(input("ID do serviço: ").strip())
    except ValueError:
        print("ID inválido.")
        return
    servico = obter_detalhes_servico(servico_id)
    if not servico:
        print("Serviço não encontrado.")
        return
    print(f"Serviço: {servico['nome']}")
    if input("Digite SIM para arquivar: ").strip() == "SIM":
        print("Serviço arquivado." if arquivar_servico(servico_id) else "Não foi possível arquivar.")
    else:
        print("Operação cancelada.")


def restaurar_servico_cli():
    arquivados = listar_servicos_arquivados()
    print("\n--- SERVIÇOS ARQUIVADOS ---")
    if not arquivados:
        print("Não existem serviços arquivados.")
        return
    for servico in arquivados:
        print(f"ID: {servico['id']} | {servico['nome']}")
    try:
        servico_id = int(input("ID que deseja restaurar: ").strip())
    except ValueError:
        print("ID inválido.")
        return
    print("Serviço restaurado!" if recuperar_servico(servico_id) else "Serviço não encontrado nos arquivados.")


def listar():
    produtos = [dict(p) for p in listar_catalogo()]
    print("\n--- PRODUTOS ATIVOS ---")
    if not produtos:
        print("Nenhum produto cadastrado.")
        return
    for p in produtos:
        print(
            f"\nID: {p['id']} | {p['nome']}"
            f"\nCategoria: {p.get('categoria') or 'Não informada'}"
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
        try:
            fontes = obter_fontes_produto(p["id"])
        except Exception:
            fontes = []
        if fontes:
            print("Fontes da descrição:")
            for fonte in fontes:
                print(f"  • {fonte['titulo']}: {fonte['url']}")


def pedir_texto(rotulo, atual, obrigatorio=False):
    entrada = input(f"{rotulo} [{atual or 'vazio'}] (ENTER mantém, - limpa): ").strip()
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
    return float(entrada.replace(".", "").replace(",", "."))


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
    condicao = input(f"Condição (novo/usado) [{p['condicao']}]: ").strip().lower() or p["condicao"]
    if condicao not in ("novo", "usado"):
        print("Condição inválida.")
        return
    preco = pedir_numero("Preço", p["preco"])

    minimo_atual = p["preco_minimo"]
    minimo_texto = input(
        f"Preço mínimo [{minimo_atual if minimo_atual is not None else 'não definido'}] (ENTER mantém, - remove): "
    ).strip()
    if minimo_texto == "-":
        preco_minimo = None
    elif minimo_texto:
        preco_minimo = float(minimo_texto.replace(".", "").replace(",", "."))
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
        entrega=entrega,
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
    if input("Digite SIM para arquivar: ").strip() == "SIM":
        print("Produto arquivado com sucesso." if excluir_produto(produto_id) else "Não foi possível arquivar.")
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
    print("Produto restaurado!" if recuperar_produto(produto_id) else "Produto não encontrado nos arquivados.")


def menu():
    inicializar_banco()
    while True:
        print("""
========== GERENCIADOR DE PRODUTOS ==========

1 - Cadastrar produto (pesquisa automática)
2 - Cadastrar produto manualmente
3 - Listar produtos
4 - Pesquisar produto
5 - Editar produto
6 - Arquivar produto
7 - Restaurar produto
8 - Atualizar descrição pesquisando na internet
9 - Cadastrar serviço
10 - Listar serviços
11 - Pesquisar serviço
12 - Editar serviço
13 - Arquivar serviço
14 - Restaurar serviço
0 - Sair

=============================================
""")
        opcao = input("Escolha: ").strip()
        try:
            if opcao == "1":
                cadastrar_pesquisando()
            elif opcao == "2":
                cadastrar_manual()
            elif opcao == "3":
                listar()
            elif opcao == "4":
                pesquisar()
            elif opcao == "5":
                editar()
            elif opcao == "6":
                excluir()
            elif opcao == "7":
                restaurar()
            elif opcao == "8":
                atualizar_descricao_pesquisando()
            elif opcao == "9":
                cadastrar_servico_manual()
            elif opcao == "10":
                listar_servicos_cli()
            elif opcao == "11":
                pesquisar_servico_cli()
            elif opcao == "12":
                editar_servico_cli()
            elif opcao == "13":
                arquivar_servico_cli()
            elif opcao == "14":
                restaurar_servico_cli()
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
