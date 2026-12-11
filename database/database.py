"""Persistência do atendimento.

O módulo mantém uma API pequena e compatível com o protótipo, mas agora
também oferece idempotência de mensagens, outbox transacional, estados de
processamento e controle de supervisão humana.
"""

from __future__ import annotations

import sqlite3
import uuid
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


DB_PATH = Path(os.getenv("BOT_DB_PATH", Path(__file__).resolve().parent / "produtos.db"))
STATUS_NEGOCIACAO = {
    "aberta", "interessado", "aguardando_confirmacao",
    "retirada_combinada", "concluida", "cancelada",
}
MODOS_ATENDIMENTO = {
    "automatico", "pausado", "humano", "aguardando_humano", "encerrado",
}


@contextmanager
def conectar() -> Iterator[sqlite3.Connection]:
    """Abre uma conexão curta, com foreign keys e tolerância a contenção."""
    caminho = Path(DB_PATH)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conexao = sqlite3.connect(caminho, timeout=10.0)
    conexao.row_factory = sqlite3.Row
    conexao.execute("PRAGMA foreign_keys = ON")
    conexao.execute("PRAGMA busy_timeout = 10000")
    try:
        yield conexao
        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()


def _colunas(db: sqlite3.Connection, tabela: str) -> set[str]:
    return {linha["name"] for linha in db.execute(f"PRAGMA table_info({tabela})")}


def _adicionar_coluna(db: sqlite3.Connection, tabela: str, definicao: str) -> None:
    nome = definicao.split()[0]
    if nome not in _colunas(db, tabela):
        db.execute(f"ALTER TABLE {tabela} ADD COLUMN {definicao}")


def inicializar_banco() -> None:
    """Cria o schema e aplica migrações compatíveis com o banco legado."""
    with conectar() as db:
        if "loja_sku" in _colunas(db, "produtos"):
            # A venda de balcão confirma estoque e venda em dois arquivos no mesmo commit.
            db.execute("PRAGMA journal_mode = DELETE")
            db.execute("PRAGMA synchronous = FULL")
        else:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA synchronous = NORMAL")
        db.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                aplicado_em DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS clientes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT,
                canal TEXT NOT NULL DEFAULT 'manual',
                identificador_externo TEXT,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS produtos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                categoria TEXT,
                descricao TEXT NOT NULL,
                condicao TEXT NOT NULL CHECK(condicao IN ('novo', 'usado')),
                preco REAL NOT NULL CHECK(preco >= 0),
                preco_minimo REAL,
                estoque INTEGER NOT NULL DEFAULT 1 CHECK(estoque >= 0),
                garantia TEXT,
                pagamento TEXT,
                entrega TEXT,
                ativo INTEGER NOT NULL DEFAULT 1,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS servicos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                categoria TEXT,
                descricao TEXT NOT NULL,
                agendamento TEXT,
                orcamento TEXT,
                ativo INTEGER NOT NULL DEFAULT 1,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS conversas (
                id TEXT PRIMARY KEY,
                origem TEXT NOT NULL DEFAULT 'teste',
                cliente_id INTEGER,
                status TEXT NOT NULL DEFAULT 'aberta',
                modo_atendimento TEXT NOT NULL DEFAULT 'automatico',
                responsavel_humano TEXT,
                titulo_anuncio TEXT,
                ultima_falha TEXT,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                atualizado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(cliente_id) REFERENCES clientes(id) ON DELETE SET NULL
            )
        """)

        # Compatibilidade com tabelas criadas pelo protótipo.
        _adicionar_coluna(db, "conversas", "cliente_id INTEGER")
        _adicionar_coluna(db, "conversas", "status TEXT NOT NULL DEFAULT 'aberta'")
        _adicionar_coluna(db, "conversas", "modo_atendimento TEXT NOT NULL DEFAULT 'automatico'")
        _adicionar_coluna(db, "conversas", "responsavel_humano TEXT")
        _adicionar_coluna(db, "conversas", "titulo_anuncio TEXT")
        _adicionar_coluna(db, "conversas", "ultima_falha TEXT")

        db.execute("""
            CREATE TABLE IF NOT EXISTS mensagens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversa_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                texto TEXT NOT NULL,
                external_id TEXT,
                status TEXT NOT NULL DEFAULT 'processada',
                origem TEXT NOT NULL DEFAULT 'manual',
                canal_timestamp TEXT,
                processado_em DATETIME,
                erro TEXT,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(conversa_id) REFERENCES conversas(id) ON DELETE CASCADE
            )
        """)
        _adicionar_coluna(db, "mensagens", "external_id TEXT")
        _adicionar_coluna(db, "mensagens", "status TEXT NOT NULL DEFAULT 'processada'")
        _adicionar_coluna(db, "mensagens", "origem TEXT NOT NULL DEFAULT 'manual'")
        _adicionar_coluna(db, "mensagens", "canal_timestamp TEXT")
        _adicionar_coluna(db, "mensagens", "processado_em DATETIME")
        _adicionar_coluna(db, "mensagens", "erro TEXT")
        _adicionar_coluna(db, "mensagens", "resposta_outbox_id INTEGER")

        db.execute("""
            CREATE TABLE IF NOT EXISTS negociacoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversa_id TEXT NOT NULL,
                produto_id INTEGER,
                status TEXT NOT NULL DEFAULT 'interessado',
                quantidade INTEGER NOT NULL DEFAULT 1 CHECK(quantidade > 0),
                preco_anunciado REAL,
                preco_final REAL,
                preco_proposto_cliente REAL,
                preco_acordado REAL,
                forma_pagamento TEXT,
                observacoes TEXT,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                atualizado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(conversa_id) REFERENCES conversas(id) ON DELETE CASCADE,
                FOREIGN KEY(produto_id) REFERENCES produtos(id) ON DELETE SET NULL
            )
        """)
        _adicionar_coluna(db, "negociacoes", "preco_proposto_cliente REAL")
        _adicionar_coluna(db, "negociacoes", "preco_acordado REAL")

        db.execute("""
            CREATE TABLE IF NOT EXISTS historico_negociacoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                negociacao_id INTEGER NOT NULL,
                tipo_evento TEXT NOT NULL,
                valor_anterior TEXT,
                valor_novo TEXT,
                detalhe TEXT,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(negociacao_id) REFERENCES negociacoes(id) ON DELETE CASCADE
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS outbox_respostas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversa_id TEXT NOT NULL,
                mensagem_origem_id INTEGER,
                idempotency_key TEXT NOT NULL,
                texto TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pendente',
                tentativas INTEGER NOT NULL DEFAULT 0,
                external_id TEXT,
                ultimo_erro TEXT,
                disponivel_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                atualizado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(conversa_id) REFERENCES conversas(id) ON DELETE CASCADE,
                FOREIGN KEY(mensagem_origem_id) REFERENCES mensagens(id) ON DELETE SET NULL
            )
        """)
        _adicionar_coluna(db, "outbox_respostas", "reconciliar_por_id INTEGER NOT NULL DEFAULT 0")
        db.execute("""
            CREATE TABLE IF NOT EXISTS duvidas_operador (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chave TEXT NOT NULL UNIQUE,
                titulo_anuncio TEXT,
                pergunta TEXT NOT NULL,
                resposta TEXT,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                respondido_em DATETIME
            )
        """)

        # A versão inicial não tinha índice único. Consolida duplicatas antigas
        # antes de criar a restrição, preservando o primeiro cliente e
        # religando suas conversas.
        duplicados = db.execute("""
            SELECT canal, identificador_externo, MIN(id) AS principal
            FROM clientes
            WHERE identificador_externo IS NOT NULL AND identificador_externo <> ''
            GROUP BY canal, identificador_externo
            HAVING COUNT(*) > 1
        """).fetchall()
        for duplicado in duplicados:
            ids = db.execute("""
                SELECT id FROM clientes
                WHERE canal = ? AND identificador_externo = ? AND id <> ?
            """, (duplicado["canal"], duplicado["identificador_externo"], duplicado["principal"])).fetchall()
            for linha in ids:
                db.execute("UPDATE conversas SET cliente_id = ? WHERE cliente_id = ?", (duplicado["principal"], linha["id"]))
                db.execute("DELETE FROM clientes WHERE id = ?", (linha["id"],))

        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cliente_externo ON clientes(canal, identificador_externo) WHERE identificador_externo IS NOT NULL AND identificador_externo <> ''")
        db.execute("CREATE INDEX IF NOT EXISTS idx_conversas_cliente ON conversas(cliente_id, atualizado_em)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_mensagens_conversa ON mensagens(conversa_id, id)")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_mensagem_externa ON mensagens(conversa_id, external_id) WHERE external_id IS NOT NULL AND external_id <> ''")
        db.execute("CREATE INDEX IF NOT EXISTS idx_mensagens_status ON mensagens(status, id)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_negociacoes_conversa ON negociacoes(conversa_id)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_negociacoes_status ON negociacoes(status)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_historico_negociacoes ON historico_negociacoes(negociacao_id, id)")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_outbox_idempotencia ON outbox_respostas(idempotency_key)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_outbox_pendente ON outbox_respostas(status, disponivel_em, id)")
        # Um encerramento abrupto não pode deixar mensagens eternamente
        # presas em processamento. Elas voltam para retry/revisão explícita.
        db.execute("UPDATE mensagens SET status = 'falha', erro = COALESCE(erro, 'processamento interrompido') WHERE status = 'processando'")
        db.execute("UPDATE outbox_respostas SET status = 'revisao', ultimo_erro = COALESCE(ultimo_erro, 'envio interrompido') WHERE status = 'processando'")
        # Limpa confirmações gravadas por versões anteriores que não removiam
        # o item enviado da fila. A mensagem correspondente segue no histórico.
        db.execute("DELETE FROM outbox_respostas WHERE status = 'enviada'")
        db.execute("INSERT OR IGNORE INTO schema_migrations(version) VALUES (1)")


def registrar_duvida(chave, pergunta, titulo_anuncio=None):
    """Registra uma dúvida uma vez por anúncio e pergunta normalizada."""
    with conectar() as db:
        cursor = db.execute(
            "INSERT OR IGNORE INTO duvidas_operador(chave, titulo_anuncio, pergunta) VALUES (?, ?, ?)",
            (chave, titulo_anuncio, pergunta),
        )
        return cursor.rowcount == 1


def obter_resposta_duvida(chave):
    with conectar() as db:
        linha = db.execute(
            "SELECT resposta FROM duvidas_operador WHERE chave = ?", (chave,)
        ).fetchone()
        return linha["resposta"] if linha else None


def listar_duvidas_pendentes():
    with conectar() as db:
        return db.execute(
            "SELECT id, titulo_anuncio, pergunta FROM duvidas_operador "
            "WHERE resposta IS NULL ORDER BY id"
        ).fetchall()


def responder_duvida(duvida_id, resposta):
    if not resposta or not resposta.strip():
        raise ValueError("Informe uma resposta confirmada.")
    with conectar() as db:
        cursor = db.execute(
            "UPDATE duvidas_operador SET resposta = ?, respondido_em = CURRENT_TIMESTAMP "
            "WHERE id = ? AND resposta IS NULL",
            (resposta.strip(), duvida_id),
        )
        return cursor.rowcount == 1


def _validar_produto(nome, descricao, condicao, preco, estoque, preco_minimo):
    if not nome or not nome.strip():
        raise ValueError("O nome do produto é obrigatório.")
    if not descricao or not descricao.strip():
        raise ValueError("A descrição do produto é obrigatória.")
    if condicao not in ("novo", "usado"):
        raise ValueError("Condição deve ser novo ou usado.")
    if preco < 0 or estoque < 0:
        raise ValueError("Preço e estoque não podem ser negativos.")
    if preco_minimo is not None and not 0 <= preco_minimo <= preco:
        raise ValueError("Preço mínimo inválido.")


def cadastrar_produto(nome, descricao, condicao, preco, categoria=None, preco_minimo=None, estoque=1, garantia=None, pagamento=None, entrega=None):
    _validar_produto(nome, descricao, condicao, preco, estoque, preco_minimo)
    with conectar() as db:
        cursor = db.execute("""
            INSERT INTO produtos(nome, categoria, descricao, condicao, preco, preco_minimo, estoque, garantia, pagamento, entrega)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (nome.strip(), categoria, descricao.strip(), condicao, preco, preco_minimo, estoque, garantia, pagamento, entrega))
        return cursor.lastrowid


def listar_produtos():
    with conectar() as db:
        return db.execute("SELECT * FROM produtos WHERE ativo = 1 ORDER BY nome").fetchall()


def buscar_produto(termo):
    with conectar() as db:
        termo = (termo or "").strip()
        return db.execute("""
            SELECT * FROM produtos
            WHERE ativo = 1 AND (nome LIKE ? OR descricao LIKE ? OR categoria LIKE ?)
            ORDER BY nome
        """, (f"%{termo}%", f"%{termo}%", f"%{termo}%")).fetchall()


def obter_produto(produto_id):
    with conectar() as db:
        return db.execute("SELECT * FROM produtos WHERE id = ? AND ativo = 1", (produto_id,)).fetchone()


def listar_arquivados():
    with conectar() as db:
        return db.execute("SELECT * FROM produtos WHERE ativo = 0 ORDER BY nome").fetchall()


def atualizar_produto(produto_id, *, estoque_esperado=None, **campos):
    permitidos = {"nome", "categoria", "descricao", "condicao", "preco", "preco_minimo", "estoque", "garantia", "pagamento", "entrega"}
    campos = {chave: valor for chave, valor in campos.items() if chave in permitidos}
    if not campos:
        raise ValueError("Nenhum campo válido informado.")
    colunas = ", ".join(f"{campo} = ?" for campo in campos)
    with conectar() as db:
        db.execute("BEGIN IMMEDIATE")
        produto = db.execute("SELECT * FROM produtos WHERE id = ? AND ativo = 1", (produto_id,)).fetchone()
        if produto is None:
            return False
        if "estoque" in campos and estoque_esperado is not None and produto["estoque"] != estoque_esperado:
            raise ValueError("O estoque mudou durante a edição. Reabra o produto para conferir o saldo.")
        dados = dict(produto)
        dados.update(campos)
        _validar_produto(dados["nome"], dados["descricao"], dados["condicao"], dados["preco"], dados["estoque"], dados["preco_minimo"])
        cursor = db.execute(f"UPDATE produtos SET {colunas} WHERE id = ? AND ativo = 1", (*campos.values(), produto_id))
        return cursor.rowcount > 0


def arquivar_produto(produto_id):
    with conectar() as db:
        cursor = db.execute("UPDATE produtos SET ativo = 0 WHERE id = ? AND ativo = 1", (produto_id,))
        return cursor.rowcount > 0


def restaurar_produto(produto_id):
    with conectar() as db:
        cursor = db.execute("UPDATE produtos SET ativo = 1 WHERE id = ? AND ativo = 0", (produto_id,))
        return cursor.rowcount > 0


def cadastrar_servico(nome, descricao, categoria=None, agendamento=None, orcamento=None):
    if not nome or not nome.strip():
        raise ValueError("O nome do serviço é obrigatório.")
    if not descricao or not descricao.strip():
        raise ValueError("A descrição do serviço é obrigatória.")
    with conectar() as db:
        cursor = db.execute(
            """
            INSERT INTO servicos(nome, categoria, descricao, agendamento, orcamento)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                nome.strip(), categoria.strip() if categoria else None,
                descricao.strip(), agendamento.strip() if agendamento else None,
                orcamento.strip() if orcamento else None,
            ),
        )
        return cursor.lastrowid


def listar_servicos():
    with conectar() as db:
        return db.execute(
            "SELECT * FROM servicos WHERE ativo = 1 ORDER BY nome"
        ).fetchall()


def buscar_servicos(termo):
    termo = (termo or "").strip()
    if not termo:
        return []
    like = f"%{termo}%"
    with conectar() as db:
        return db.execute(
            """
            SELECT * FROM servicos
            WHERE ativo = 1 AND (nome LIKE ? OR categoria LIKE ? OR descricao LIKE ?)
            ORDER BY nome
            """,
            (like, like, like),
        ).fetchall()


def obter_servico(servico_id):
    with conectar() as db:
        return db.execute(
            "SELECT * FROM servicos WHERE id = ? AND ativo = 1",
            (servico_id,),
        ).fetchone()


def atualizar_servico(servico_id, **campos):
    permitidos = {"nome", "categoria", "descricao", "agendamento", "orcamento"}
    campos = {chave: valor for chave, valor in campos.items() if chave in permitidos}
    if not campos:
        raise ValueError("Nenhum campo válido informado.")
    existente = obter_servico(servico_id)
    if existente is None:
        return False
    dados = dict(existente)
    dados.update(campos)
    if not dados["nome"] or not str(dados["nome"]).strip():
        raise ValueError("O nome do serviço é obrigatório.")
    if not dados["descricao"] or not str(dados["descricao"]).strip():
        raise ValueError("A descrição do serviço é obrigatória.")
    colunas = ", ".join(f"{campo} = ?" for campo in campos)
    valores = [valor.strip() if isinstance(valor, str) else valor for valor in campos.values()]
    with conectar() as db:
        cursor = db.execute(
            f"UPDATE servicos SET {colunas} WHERE id = ? AND ativo = 1",
            (*valores, servico_id),
        )
        return cursor.rowcount > 0


def arquivar_servico(servico_id):
    with conectar() as db:
        cursor = db.execute(
            "UPDATE servicos SET ativo = 0 WHERE id = ? AND ativo = 1",
            (servico_id,),
        )
        return cursor.rowcount > 0


def listar_servicos_arquivados():
    with conectar() as db:
        return db.execute(
            "SELECT * FROM servicos WHERE ativo = 0 ORDER BY nome"
        ).fetchall()


def restaurar_servico(servico_id):
    with conectar() as db:
        cursor = db.execute(
            "UPDATE servicos SET ativo = 1 WHERE id = ? AND ativo = 0",
            (servico_id,),
        )
        return cursor.rowcount > 0


def obter_historico_conversa(conversa_id, limite=None, excluir_id=None):
    if not conversa_id or not conversa_id.strip():
        raise ValueError("Identificador da conversa obrigatório.")
    if limite is not None:
        limite = max(1, int(limite))
    with conectar() as db:
        if limite is None and excluir_id is None:
            linhas = db.execute(
                "SELECT role, texto FROM mensagens WHERE conversa_id = ? ORDER BY id ASC",
                (conversa_id,),
            ).fetchall()
        elif limite is None:
            linhas = db.execute(
                "SELECT role, texto FROM mensagens WHERE conversa_id = ? AND id <> ? ORDER BY id ASC",
                (conversa_id, excluir_id),
            ).fetchall()
        elif excluir_id is None:
            linhas = db.execute("SELECT role, texto FROM mensagens WHERE conversa_id = ? ORDER BY id DESC LIMIT ?", (conversa_id, limite)).fetchall()
        else:
            linhas = db.execute("SELECT role, texto FROM mensagens WHERE conversa_id = ? AND id <> ? ORDER BY id DESC LIMIT ?", (conversa_id, excluir_id, limite)).fetchall()
    if limite is not None:
        linhas = reversed(linhas)
    return [{"role": linha["role"], "text": linha["texto"]} for linha in linhas]


def _atualizar_conversa(db, conversa_id, falha=None):
    db.execute("UPDATE conversas SET atualizado_em = CURRENT_TIMESTAMP, ultima_falha = ? WHERE id = ?", (falha, conversa_id))


def salvar_mensagem(conversa_id, role, texto, *, external_id=None, status="processada", origem="manual", canal_timestamp=None):
    if role not in ("user", "assistant"):
        raise ValueError("Tipo de mensagem inválido.")
    if not texto or not texto.strip():
        raise ValueError("Texto da mensagem obrigatório.")
    with conectar() as db:
        if external_id:
            existente = db.execute("SELECT id FROM mensagens WHERE conversa_id = ? AND external_id = ?", (conversa_id, external_id)).fetchone()
            if existente:
                return existente["id"]
        cursor = db.execute("""
            INSERT INTO mensagens(conversa_id, role, texto, external_id, status, origem, canal_timestamp, processado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?, CASE WHEN ? = 'processada' THEN CURRENT_TIMESTAMP ELSE NULL END)
        """, (conversa_id, role, texto.strip(), external_id, status, origem, canal_timestamp, status))
        _atualizar_conversa(db, conversa_id)
        return cursor.lastrowid


def registrar_mensagem_recebida(conversa_id, texto, *, external_id=None, origem="canal", canal_timestamp=None):
    """Registra entrada de forma idempotente. Retorna ``(id, criada)``."""
    if not texto or not texto.strip():
        raise ValueError("Texto da mensagem obrigatório.")
    with conectar() as db:
        if external_id:
            db.execute("BEGIN IMMEDIATE")
            existente = db.execute("SELECT id FROM mensagens WHERE conversa_id = ? AND external_id = ?", (conversa_id, external_id)).fetchone()
            if existente:
                return existente["id"], False
        cursor = db.execute("""
            INSERT INTO mensagens(conversa_id, role, texto, external_id, status, origem, canal_timestamp)
            VALUES (?, 'user', ?, ?, 'recebida', ?, ?)
        """, (conversa_id, texto.strip(), external_id, origem, canal_timestamp))
        _atualizar_conversa(db, conversa_id)
        return cursor.lastrowid, True


def obter_mensagem(mensagem_id):
    with conectar() as db:
        return db.execute("SELECT * FROM mensagens WHERE id = ?", (mensagem_id,)).fetchone()


def obter_mensagem_por_external_id(conversa_id, external_id):
    if not external_id:
        return None
    with conectar() as db:
        return db.execute(
            "SELECT * FROM mensagens WHERE conversa_id = ? AND external_id = ?",
            (conversa_id, external_id),
        ).fetchone()


def reivindicar_mensagem(mensagem_id):
    with conectar() as db:
        cursor = db.execute("UPDATE mensagens SET status = 'processando', erro = NULL WHERE id = ? AND status IN ('recebida', 'falha')", (mensagem_id,))
        return cursor.rowcount == 1


def atualizar_texto_mensagem_em_processamento(mensagem_id, texto):
    with conectar() as db:
        db.execute(
            "UPDATE mensagens SET texto = ? WHERE id = ? AND status = 'processando'",
            (texto, mensagem_id),
        )


def marcar_mensagem_processada(mensagem_id):
    with conectar() as db:
        db.execute("UPDATE mensagens SET status = 'processada', processado_em = CURRENT_TIMESTAMP, erro = NULL WHERE id = ?", (mensagem_id,))


def marcar_mensagem_falha(mensagem_id, erro):
    with conectar() as db:
        db.execute("UPDATE mensagens SET status = 'falha', erro = ? WHERE id = ?", (str(erro)[:1000], mensagem_id))
        linha = db.execute("SELECT conversa_id FROM mensagens WHERE id = ?", (mensagem_id,)).fetchone()
        if linha:
            _atualizar_conversa(db, linha["conversa_id"], str(erro)[:1000])


def salvar_interacao(conversa_id, mensagem_cliente, resposta_vendedor):
    if not conversa_id or not conversa_id.strip():
        raise ValueError("Identificador da conversa obrigatório.")
    with conectar() as db:
        db.execute("INSERT INTO conversas(id) VALUES (?) ON CONFLICT(id) DO UPDATE SET atualizado_em = CURRENT_TIMESTAMP", (conversa_id,))
        db.executemany("INSERT INTO mensagens(conversa_id, role, texto, status, origem, processado_em) VALUES (?, ?, ?, 'processada', 'teste', CURRENT_TIMESTAMP)", [(conversa_id, "user", mensagem_cliente), (conversa_id, "assistant", resposta_vendedor)])


def registrar_cliente(nome=None, canal="manual", identificador_externo=None):
    if not canal or not canal.strip():
        raise ValueError("Canal obrigatório.")
    canal = canal.strip()
    identificador_externo = identificador_externo.strip() if identificador_externo else None
    with conectar() as db:
        if identificador_externo:
            db.execute("INSERT OR IGNORE INTO clientes(nome, canal, identificador_externo) VALUES (?, ?, ?)", (nome.strip() if nome else None, canal, identificador_externo))
            linha = db.execute("SELECT id FROM clientes WHERE canal = ? AND identificador_externo = ?", (canal, identificador_externo)).fetchone()
            if nome and nome.strip():
                db.execute("UPDATE clientes SET nome = ? WHERE id = ?", (nome.strip(), linha["id"]))
            return linha["id"]
        cursor = db.execute("INSERT INTO clientes(nome, canal, identificador_externo) VALUES (?, ?, NULL)", (nome.strip() if nome else None, canal))
        return cursor.lastrowid


def vincular_cliente_conversa(conversa_id, cliente_id):
    with conectar() as db:
        if not db.execute("SELECT id FROM clientes WHERE id = ?", (cliente_id,)).fetchone():
            raise ValueError("Cliente não encontrado.")
        cursor = db.execute("UPDATE conversas SET cliente_id = ?, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?", (cliente_id, conversa_id))
        return cursor.rowcount > 0


def criar_conversa(cliente_id, origem="teste", titulo_anuncio=None):
    with conectar() as db:
        if not db.execute("SELECT id FROM clientes WHERE id = ?", (cliente_id,)).fetchone():
            raise ValueError("Cliente não encontrado.")
        conversa_id = f"conv_{uuid.uuid4().hex}"
        db.execute("INSERT INTO conversas(id, origem, cliente_id, status, modo_atendimento, titulo_anuncio) VALUES (?, ?, ?, 'aberta', 'automatico', ?)", (conversa_id, origem, cliente_id, titulo_anuncio))
        return conversa_id


def atualizar_titulo_anuncio(conversa_id, titulo_anuncio):
    titulo = (titulo_anuncio or "").strip() or None
    with conectar() as db:
        cursor = db.execute(
            "UPDATE conversas SET titulo_anuncio = ?, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?",
            (titulo, conversa_id),
        )
        return cursor.rowcount > 0


def obter_conversa(conversa_id):
    with conectar() as db:
        return db.execute("SELECT * FROM conversas WHERE id = ?", (conversa_id,)).fetchone()


def listar_conversas_cliente(cliente_id):
    with conectar() as db:
        return db.execute("SELECT * FROM conversas WHERE cliente_id = ? ORDER BY atualizado_em DESC, criado_em DESC", (cliente_id,)).fetchall()


def atualizar_modo_atendimento(conversa_id, modo, responsavel=None):
    if modo not in MODOS_ATENDIMENTO:
        raise ValueError("Modo de atendimento inválido.")
    with conectar() as db:
        cursor = db.execute("UPDATE conversas SET modo_atendimento = ?, responsavel_humano = ?, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?", (modo, responsavel, conversa_id))
        return cursor.rowcount > 0


def conversa_pode_automatizar(conversa_id):
    conversa = obter_conversa(conversa_id)
    return bool(conversa and conversa["modo_atendimento"] == "automatico")


def _validar_negociacao(status, quantidade, *precos):
    if status is not None and status not in STATUS_NEGOCIACAO:
        raise ValueError("Status de negociação inválido.")
    if quantidade is not None and quantidade <= 0:
        raise ValueError("Quantidade inválida.")
    if any(valor is not None and valor < 0 for valor in precos):
        raise ValueError("Preço não pode ser negativo.")


def criar_negociacao(conversa_id, produto_id=None, status="interessado", quantidade=1, preco_anunciado=None, preco_final=None, forma_pagamento=None, observacoes=None):
    _validar_negociacao(status, quantidade, preco_anunciado, preco_final)
    if produto_id is None:
        with conectar() as db:
            if not db.execute("SELECT id FROM conversas WHERE id = ?", (conversa_id,)).fetchone():
                raise ValueError("Conversa não encontrada.")
            cursor = db.execute("""
                INSERT INTO negociacoes(conversa_id, produto_id, status, quantidade, preco_anunciado, preco_final, forma_pagamento, observacoes)
                VALUES (?, NULL, ?, ?, ?, ?, ?, ?)
            """, (conversa_id, status, quantidade, preco_anunciado, preco_final, forma_pagamento, observacoes))
            db.execute("INSERT INTO historico_negociacoes(negociacao_id, tipo_evento, valor_novo, detalhe) VALUES (?, 'criacao', ?, ?)", (cursor.lastrowid, status, "Nova negociação sem produto vinculado."))
            return cursor.lastrowid
    return registrar_ou_atualizar_negociacao(conversa_id, produto_id, status=status, quantidade=quantidade, preco_anunciado=preco_anunciado, preco_final=preco_final, forma_pagamento=forma_pagamento, observacoes=observacoes)


def registrar_ou_atualizar_negociacao(conversa_id, produto_id, status=None, quantidade=None, preco_anunciado=None, preco_final=None, preco_proposto_cliente=None, preco_acordado=None, forma_pagamento=None, observacoes=None):
    _validar_negociacao(status, quantidade, preco_anunciado, preco_final, preco_proposto_cliente, preco_acordado)
    campos = {
        "status": status, "quantidade": quantidade, "preco_anunciado": preco_anunciado,
        "preco_final": preco_final, "preco_proposto_cliente": preco_proposto_cliente,
        "preco_acordado": preco_acordado, "forma_pagamento": forma_pagamento,
        "observacoes": observacoes,
    }
    eventos = {
        "status": "status", "quantidade": "quantidade", "preco_anunciado": "preco_anunciado",
        "preco_final": "preco_final", "preco_proposto_cliente": "proposta_cliente",
        "preco_acordado": "preco_acordado", "forma_pagamento": "pagamento", "observacoes": "observacao",
    }
    with conectar() as db:
        if not db.execute("SELECT id FROM conversas WHERE id = ?", (conversa_id,)).fetchone():
            raise ValueError("Conversa não encontrada.")
        if not db.execute("SELECT id FROM produtos WHERE id = ? AND ativo = 1", (produto_id,)).fetchone():
            raise ValueError("Produto não encontrado ou arquivado.")
        existente = db.execute("SELECT * FROM negociacoes WHERE conversa_id = ? AND produto_id = ? AND status NOT IN ('concluida', 'cancelada') ORDER BY id DESC LIMIT 1", (conversa_id, produto_id)).fetchone()
        if existente is None:
            valores = {chave: valor for chave, valor in campos.items() if valor is not None}
            novo_status = valores.get("status", "interessado")
            nova_quantidade = valores.get("quantidade", 1)
            cursor = db.execute("""
                INSERT INTO negociacoes(conversa_id, produto_id, status, quantidade, preco_anunciado, preco_final, preco_proposto_cliente, preco_acordado, forma_pagamento, observacoes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (conversa_id, produto_id, novo_status, nova_quantidade, valores.get("preco_anunciado"), valores.get("preco_final"), valores.get("preco_proposto_cliente"), valores.get("preco_acordado"), valores.get("forma_pagamento"), valores.get("observacoes")))
            negociacao_id = cursor.lastrowid
            db.execute("INSERT INTO historico_negociacoes(negociacao_id, tipo_evento, valor_novo, detalhe) VALUES (?, 'criacao', ?, ?)", (negociacao_id, novo_status, "Nova negociação cadastrada."))
            return negociacao_id
        atualizacoes = {}
        for campo, novo_valor in campos.items():
            if novo_valor is None or str(existente[campo]) == str(novo_valor):
                continue
            atualizacoes[campo] = novo_valor
            db.execute("INSERT INTO historico_negociacoes(negociacao_id, tipo_evento, valor_anterior, valor_novo, detalhe) VALUES (?, ?, ?, ?, ?)", (existente["id"], eventos[campo], str(existente[campo]) if existente[campo] is not None else None, str(novo_valor), f"Campo {campo} atualizado."))
        if atualizacoes:
            colunas = ", ".join(f"{campo} = ?" for campo in atualizacoes)
            db.execute(f"UPDATE negociacoes SET {colunas}, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?", (*atualizacoes.values(), existente["id"]))
        return existente["id"]


def atualizar_status_negociacao(negociacao_id, status):
    _validar_negociacao(status, None)
    with conectar() as db:
        existente = db.execute("SELECT status FROM negociacoes WHERE id = ?", (negociacao_id,)).fetchone()
        if not existente:
            return False
        if existente["status"] != status:
            db.execute("UPDATE negociacoes SET status = ?, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?", (status, negociacao_id))
            db.execute("INSERT INTO historico_negociacoes(negociacao_id, tipo_evento, valor_anterior, valor_novo, detalhe) VALUES (?, 'status', ?, ?, ?)", (negociacao_id, existente["status"], status, "Status atualizado."))
        return True


def listar_negociacoes(conversa_id=None):
    with conectar() as db:
        sql = "SELECT n.*, p.nome AS produto_nome FROM negociacoes n LEFT JOIN produtos p ON p.id = n.produto_id"
        if conversa_id:
            return db.execute(sql + " WHERE n.conversa_id = ? ORDER BY n.id DESC", (conversa_id,)).fetchall()
        return db.execute(sql + " ORDER BY n.id DESC").fetchall()


def consultar_historico_negociacao(negociacao_id):
    with conectar() as db:
        return db.execute("SELECT * FROM historico_negociacoes WHERE negociacao_id = ? ORDER BY id ASC", (negociacao_id,)).fetchall()


def consultar_negociacao_ativa(conversa_id, produto_id):
    with conectar() as db:
        return db.execute("SELECT * FROM negociacoes WHERE conversa_id = ? AND produto_id = ? AND status NOT IN ('concluida', 'cancelada') ORDER BY id DESC LIMIT 1", (conversa_id, produto_id)).fetchone()


def enfileirar_resposta(
    conversa_id, mensagem_origem_id, texto, idempotency_key=None, *,
    finalizar_mensagem=False, reconciliar_por_id=False,
):
    if not texto or not texto.strip():
        raise ValueError("Texto da resposta obrigatório.")
    idempotency_key = idempotency_key or f"msg-{mensagem_origem_id}"
    with conectar() as db:
        if finalizar_mensagem:
            db.execute("""
                UPDATE mensagens SET status = 'processada', processado_em = CURRENT_TIMESTAMP, erro = NULL
                WHERE id = ? AND conversa_id = ? AND status = 'processando'
            """, (mensagem_origem_id, conversa_id))
        existente = db.execute("SELECT id FROM outbox_respostas WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
        if existente:
            return existente["id"]
        cursor = db.execute(
            "INSERT INTO outbox_respostas(conversa_id, mensagem_origem_id, idempotency_key, texto, reconciliar_por_id) VALUES (?, ?, ?, ?, ?)",
            (conversa_id, mensagem_origem_id, idempotency_key, texto.strip(), reconciliar_por_id),
        )
        return cursor.lastrowid


def atualizar_outbox_texto(outbox_id, texto):
    """Substitui uma sugestão antes do envio e devolve o item à fila segura."""
    if not texto or not texto.strip():
        raise ValueError("Texto da resposta obrigatório.")
    with conectar() as db:
        cursor = db.execute(
            """
            UPDATE outbox_respostas
            SET texto = ?, status = 'pendente', ultimo_erro = NULL,
                disponivel_em = CURRENT_TIMESTAMP,
                atualizado_em = CURRENT_TIMESTAMP
            WHERE id = ? AND status IN ('pendente', 'falha', 'revisao')
            """,
            (texto.strip(), outbox_id),
        )
        return cursor.rowcount == 1


def listar_outbox_pendente(limite=20):
    """Lista somente itens seguros para tentativa normal de envio."""
    with conectar() as db:
        return db.execute(
            "SELECT * FROM outbox_respostas "
            "WHERE status IN ('pendente', 'falha') "
            "AND disponivel_em <= CURRENT_TIMESTAMP ORDER BY id LIMIT ?",
            (max(1, min(int(limite), 100)),),
        ).fetchall()


def listar_outbox_para_recuperacao(limite=200):
    """Lista respostas que precisam ser reconciliadas após uma reinicialização.

    Inclui `revisao`, mas não significa autorização para reenviá-las: o
    adaptador deve primeiro verificar no histórico do canal se o texto já foi
    enviado e pedir confirmação humana quando o resultado continuar incerto.
    """
    with conectar() as db:
        return db.execute(
            """
            SELECT
                o.*,
                c.titulo_anuncio,
                c.origem AS conversa_origem,
                c.modo_atendimento,
                cl.nome AS cliente_nome,
                cl.identificador_externo,
                m.texto AS mensagem_origem_texto,
                m.external_id AS mensagem_origem_external_id
            FROM outbox_respostas AS o
            JOIN conversas AS c ON c.id = o.conversa_id
            LEFT JOIN clientes AS cl ON cl.id = c.cliente_id
            LEFT JOIN mensagens AS m ON m.id = o.mensagem_origem_id
            WHERE o.status IN ('pendente', 'falha', 'revisao')
              AND o.disponivel_em <= CURRENT_TIMESTAMP
            ORDER BY o.id
            LIMIT ?
            """,
            (max(1, min(int(limite), 1000)),),
        ).fetchall()


def reabrir_outbox_para_envio(outbox_id):
    """Recoloca um item em revisão/falha na fila após decisão explícita.

    Não reabre itens enviados, cancelados ou que ainda estejam em processamento.
    """
    with conectar() as db:
        cursor = db.execute(
            """
            UPDATE outbox_respostas
            SET status = 'pendente', ultimo_erro = NULL,
                disponivel_em = CURRENT_TIMESTAMP,
                atualizado_em = CURRENT_TIMESTAMP
            WHERE id = ? AND status IN ('falha', 'revisao')
            """,
            (outbox_id,),
        )
        return cursor.rowcount == 1


def reivindicar_outbox(outbox_id):
    with conectar() as db:
        cursor = db.execute("UPDATE outbox_respostas SET status = 'processando', tentativas = tentativas + 1, atualizado_em = CURRENT_TIMESTAMP WHERE id = ? AND status IN ('pendente', 'falha')", (outbox_id,))
        return cursor.rowcount == 1


def marcar_outbox_enviada(outbox_id, external_id=None):
    with conectar() as db:
        db.execute("UPDATE outbox_respostas SET status = 'enviada', external_id = ?, ultimo_erro = NULL, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?", (external_id, outbox_id))


def remover_outbox_enviada(outbox_id):
    """Remove da fila um item cuja entrega já foi confirmada pelo canal."""
    with conectar() as db:
        cursor = db.execute(
            "DELETE FROM outbox_respostas WHERE id = ? AND status = 'enviada'",
            (outbox_id,),
        )
        return cursor.rowcount == 1


def confirmar_outbox_enviada(outbox_id, external_id=None):
    """Confirma e remove da outbox em uma única transação."""
    with conectar() as db:
        cursor = db.execute(
            "UPDATE outbox_respostas SET status = 'enviada', external_id = ?, "
            "ultimo_erro = NULL, atualizado_em = CURRENT_TIMESTAMP "
            "WHERE id = ? AND status IN ('pendente', 'falha', 'revisao', 'processando', 'enviada')",
            (external_id, outbox_id),
        )
        if cursor.rowcount != 1:
            return False
        if external_id:
            db.execute("""
                UPDATE mensagens SET resposta_outbox_id = ?
                WHERE conversa_id = (SELECT conversa_id FROM outbox_respostas WHERE id = ?)
                    AND role = 'assistant' AND external_id = ? AND resposta_outbox_id IS NULL
            """, (outbox_id, outbox_id, external_id))
        db.execute(
            "DELETE FROM outbox_respostas WHERE id = ? AND status = 'enviada'",
            (outbox_id,),
        )
        return True


def obter_resposta_assistente_da_outbox(outbox_id, *, por_id=False):
    """Retorna uma resposta local criada depois da mensagem que gerou a outbox."""
    with conectar() as db:
        return db.execute(
            """
            SELECT resposta.*
            FROM outbox_respostas AS o
            JOIN mensagens AS origem ON origem.id = o.mensagem_origem_id
            JOIN mensagens AS resposta
              ON resposta.conversa_id = origem.conversa_id
             AND resposta.id > origem.id
             AND resposta.role = 'assistant'
             AND (resposta.resposta_outbox_id = ? OR ? = 0)
            WHERE o.id = ?
            ORDER BY resposta.resposta_outbox_id IS NULL, resposta.id
            LIMIT 1
            """,
            (outbox_id, por_id, outbox_id),
        ).fetchone()


def marcar_outbox_falha(outbox_id, erro):
    with conectar() as db:
        db.execute("UPDATE outbox_respostas SET status = 'falha', ultimo_erro = ?, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?", (str(erro)[:1000], outbox_id))


def cancelar_outbox(outbox_id, motivo="cancelada pelo operador"):
    with conectar() as db:
        db.execute("UPDATE outbox_respostas SET status = 'cancelada', ultimo_erro = ?, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?", (motivo[:1000], outbox_id))


def marcar_outbox_revisao(outbox_id, motivo="envio não confirmado"):
    with conectar() as db:
        db.execute("UPDATE outbox_respostas SET status = 'revisao', ultimo_erro = ?, atualizado_em = CURRENT_TIMESTAMP WHERE id = ?", (motivo[:1000], outbox_id))
