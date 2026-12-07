
from database.database import (
    cadastrar_produto as db_cadastrar,
    listar_produtos,
    buscar_produto,
    obter_produto,
    atualizar_produto as db_atualizar,
    arquivar_produto as db_arquivar,
    listar_arquivados as db_arquivados,
    restaurar_produto as db_restaurar
)


def adicionar_produto(**dados):
    return db_cadastrar(**dados)


def listar_catalogo():
    return listar_produtos()


def pesquisar_catalogo(termo):
    if not termo or not termo.strip():
        return []

    return buscar_produto(termo.strip())


def obter_detalhes(produto_id):
    return obter_produto(produto_id)


def editar_produto(produto_id, **campos):
    return db_atualizar(produto_id, **campos)


def excluir_produto(produto_id):
    return db_arquivar(produto_id)


def listar_excluidos():
    return db_arquivados()


def recuperar_produto(produto_id):
    return db_restaurar(produto_id)


def formatar_preco(valor):
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
