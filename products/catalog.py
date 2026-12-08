
from database.database import (
    cadastrar_produto as db_cadastrar,
    listar_produtos,
    buscar_produto,
    obter_produto,
    atualizar_produto as db_atualizar,
    arquivar_produto as db_arquivar,
    listar_arquivados as db_arquivados,
    restaurar_produto as db_restaurar,
    cadastrar_servico as db_cadastrar_servico,
    listar_servicos as db_listar_servicos,
    buscar_servicos as db_buscar_servicos,
    obter_servico as db_obter_servico,
    atualizar_servico as db_atualizar_servico,
    arquivar_servico as db_arquivar_servico,
    listar_servicos_arquivados as db_servicos_arquivados,
    restaurar_servico as db_restaurar_servico,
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


def adicionar_servico(**dados):
    return db_cadastrar_servico(**dados)


def listar_servicos():
    return db_listar_servicos()


def pesquisar_servicos(termo):
    return db_buscar_servicos(termo)


def obter_detalhes_servico(servico_id):
    return db_obter_servico(servico_id)


def editar_servico(servico_id, **campos):
    return db_atualizar_servico(servico_id, **campos)


def arquivar_servico(servico_id):
    return db_arquivar_servico(servico_id)


def listar_servicos_arquivados():
    return db_servicos_arquivados()


def recuperar_servico(servico_id):
    return db_restaurar_servico(servico_id)


def formatar_preco(valor):
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
