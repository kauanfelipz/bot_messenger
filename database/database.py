
import sqlite3
from pathlib import Path
from contextlib import contextmanager

DB_PATH = Path(__file__).resolve().parent / "produtos.db"


@contextmanager
def conectar():
    conexao = sqlite3.connect(DB_PATH)
    conexao.row_factory = sqlite3.Row
    conexao.execute("PRAGMA foreign_keys = ON")

    try:
        yield conexao
        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()


def inicializar_banco():
    with conectar() as db:
        
        db.execute("""
            CREATE TABLE IF NOT EXISTS produtos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                categoria TEXT,
                descricao TEXT NOT NULL,
                condicao TEXT NOT NULL,
                preco REAL NOT NULL,
                preco_minimo REAL,
                estoque INTEGER DEFAULT 1,
                garantia TEXT,
                pagamento TEXT,
                entrega TEXT,
                ativo INTEGER DEFAULT 1,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,

                CHECK (condicao IN ('novo', 'usado')),
                CHECK (preco >= 0),
                CHECK (estoque >= 0)
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS conversas (
                id TEXT PRIMARY KEY,
                origem TEXT DEFAULT 'teste',
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                atualizado_em DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS mensagens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversa_id TEXT NOT NULL,
                role TEXT NOT NULL
                    CHECK(role IN ('user', 'assistant')),
                texto TEXT NOT NULL,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (conversa_id)
                    REFERENCES conversas(id)
                    ON DELETE CASCADE
            )
        """)

        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_mensagens_conversa
            ON mensagens(conversa_id, id)
        """)
        # Cadastro individual de clientes
        db.execute("""
            CREATE TABLE IF NOT EXISTS clientes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT,
                canal TEXT NOT NULL DEFAULT 'manual',
                identificador_externo TEXT,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Identifica cada cliente pelo identificador do canal.
        # Nomes iguais não causam mistura de clientes.
        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_cliente_externo
            ON clientes(canal, identificador_externo)
            WHERE identificador_externo IS NOT NULL
            AND identificador_externo <> ''
        """)

        # Histórico de alterações das negociações
        db.execute("""
            CREATE TABLE IF NOT EXISTS historico_negociacoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                negociacao_id INTEGER NOT NULL,
                tipo_evento TEXT NOT NULL,
                valor_anterior TEXT,
                valor_novo TEXT,
                detalhe TEXT,
                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (negociacao_id)
                    REFERENCES negociacoes(id)
                    ON DELETE CASCADE
            )
        """)

        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_historico_negociacoes
            ON historico_negociacoes(negociacao_id, id)
        """)


        # Migração segura da tabela de conversas existente
        colunas = {
            coluna["name"]
            for coluna in db.execute(
                "PRAGMA table_info(conversas)"
            ).fetchall()
        }

        if "cliente_id" not in colunas:
            db.execute("""
                ALTER TABLE conversas
                ADD COLUMN cliente_id INTEGER
                REFERENCES clientes(id) ON DELETE SET NULL
            """)

        if "status" not in colunas:
            db.execute("""
                ALTER TABLE conversas
                ADD COLUMN status TEXT NOT NULL DEFAULT 'aberta'
            """)

        # Registro das negociações
        db.execute("""
            CREATE TABLE IF NOT EXISTS negociacoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,

                conversa_id TEXT NOT NULL,
                produto_id INTEGER,

                status TEXT NOT NULL DEFAULT 'interessado'
                    CHECK(status IN (
                        'aberta',
                        'interessado',
                        'aguardando_confirmacao',
                        'retirada_combinada',
                        'concluida',
                        'cancelada'
                    )),

                quantidade INTEGER NOT NULL DEFAULT 1
                    CHECK(quantidade > 0),

                preco_anunciado REAL,
                preco_final REAL,
                forma_pagamento TEXT,
                observacoes TEXT,

                criado_em DATETIME DEFAULT CURRENT_TIMESTAMP,
                atualizado_em DATETIME DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (conversa_id)
                    REFERENCES conversas(id)
                    ON DELETE CASCADE,

                FOREIGN KEY (produto_id)
                    REFERENCES produtos(id)
                    ON DELETE SET NULL
            )
        """)

        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_negociacoes_conversa
            ON negociacoes(conversa_id)
        """)

        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_negociacoes_status
            ON negociacoes(status)
        """)

        # Novos campos para controle de propostas e acordos
        colunas_negociacoes = {
            coluna["name"]
            for coluna in db.execute(
                "PRAGMA table_info(negociacoes)"
            ).fetchall()
        }

        if "preco_proposto_cliente" not in colunas_negociacoes:
            db.execute("""
                ALTER TABLE negociacoes
                ADD COLUMN preco_proposto_cliente REAL
            """)

        if "preco_acordado" not in colunas_negociacoes:
            db.execute("""
                ALTER TABLE negociacoes
                ADD COLUMN preco_acordado REAL
            """)

        




def cadastrar_produto(
    nome,
    descricao,
    condicao,
    preco,
    categoria=None,
    preco_minimo=None,
    estoque=1,
    garantia=None,
    pagamento=None,
    entrega=None
):
    if not nome.strip():
        raise ValueError("O nome do produto é obrigatório.")

    if condicao not in ("novo", "usado"):
        raise ValueError("Condição deve ser novo ou usado.")

    if preco < 0 or estoque < 0:
        raise ValueError("Preço e estoque não podem ser negativos.")

    if preco_minimo is not None:
        if not 0 <= preco_minimo <= preco:
            raise ValueError("Preço mínimo inválido.")

    with conectar() as db:
        cursor = db.execute("""
            INSERT INTO produtos (
                nome, categoria, descricao, condicao,
                preco, preco_minimo, estoque,
                garantia, pagamento, entrega
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            nome, categoria, descricao, condicao,
            preco, preco_minimo, estoque,
            garantia, pagamento, entrega
        ))

        return cursor.lastrowid


def listar_produtos():
    with conectar() as db:
        return db.execute("""
            SELECT * FROM produtos
            WHERE ativo = 1
            ORDER BY nome
        """).fetchall()


def buscar_produto(termo):
    with conectar() as db:
        return db.execute("""
            SELECT * FROM produtos
            WHERE ativo = 1
            AND (
                nome LIKE ?
                OR descricao LIKE ?
                OR categoria LIKE ?
            )
            ORDER BY nome
        """, (f"%{termo}%", f"%{termo}%", f"%{termo}%")).fetchall()

def obter_produto(produto_id):
    with conectar() as db:
        return db.execute("""
            SELECT * FROM produtos
            WHERE id = ? AND ativo = 1
        """, (produto_id,)).fetchone()


def listar_arquivados():
    with conectar() as db:
        return db.execute("""
            SELECT * FROM produtos
            WHERE ativo = 0
            ORDER BY nome
        """).fetchall()


def atualizar_produto(produto_id, **campos):
    permitidos = {
        "nome", "categoria", "descricao", "condicao",
        "preco", "preco_minimo", "estoque",
        "garantia", "pagamento", "entrega"
    }

    campos = {
        chave: valor
        for chave, valor in campos.items()
        if chave in permitidos
    }

    if not campos:
        raise ValueError("Nenhum campo válido informado.")

    produto = obter_produto(produto_id)

    if produto is None:
        return False

    dados = dict(produto)
    dados.update(campos)

    if not dados["nome"] or not dados["nome"].strip():
        raise ValueError("O nome não pode ficar vazio.")

    if not dados["descricao"] or not dados["descricao"].strip():
        raise ValueError("A descrição não pode ficar vazia.")

    if dados["condicao"] not in ("novo", "usado"):
        raise ValueError("Condição inválida.")

    if dados["preco"] < 0 or dados["estoque"] < 0:
        raise ValueError("Preço e estoque não podem ser negativos.")

    minimo = dados["preco_minimo"]

    if minimo is not None and not 0 <= minimo <= dados["preco"]:
        raise ValueError("Preço mínimo inválido.")

    colunas = ", ".join(f"{campo} = ?" for campo in campos)
    valores = list(campos.values())

    with conectar() as db:
        cursor = db.execute(
            f"""
            UPDATE produtos
            SET {colunas}
            WHERE id = ? AND ativo = 1
            """,
            (*valores, produto_id)
        )

        return cursor.rowcount > 0


def arquivar_produto(produto_id):
    with conectar() as db:
        cursor = db.execute("""
            UPDATE produtos
            SET ativo = 0
            WHERE id = ? AND ativo = 1
        """, (produto_id,))

        return cursor.rowcount > 0


def restaurar_produto(produto_id):
    with conectar() as db:
        cursor = db.execute("""
            UPDATE produtos
            SET ativo = 1
            WHERE id = ? AND ativo = 0
        """, (produto_id,))

        return cursor.rowcount > 0


def obter_historico_conversa(conversa_id, limite=12):
    if not conversa_id or not conversa_id.strip():
        raise ValueError("Identificador da conversa obrigatório.")

    limite = max(1, min(int(limite), 50))

    with conectar() as db:
        linhas = db.execute("""
            SELECT role, texto
            FROM mensagens
            WHERE conversa_id = ?
            ORDER BY id DESC
            LIMIT ?
        """, (conversa_id, limite)).fetchall()

    return [
        {
            "role": linha["role"],
            "text": linha["texto"]
        }
        for linha in reversed(linhas)
    ]


def salvar_interacao(conversa_id, mensagem_cliente, resposta_vendedor):
    if not conversa_id or not conversa_id.strip():
        raise ValueError("Identificador da conversa obrigatório.")

    with conectar() as db:

        db.execute("""
            INSERT INTO conversas (id)
            VALUES (?)
            ON CONFLICT(id) DO UPDATE SET
                atualizado_em = CURRENT_TIMESTAMP
        """, (conversa_id,))

        db.executemany("""
            INSERT INTO mensagens (conversa_id, role, texto)
            VALUES (?, ?, ?)
        """, [
            (conversa_id, "user", mensagem_cliente),
            (conversa_id, "assistant", resposta_vendedor)
        ])

def registrar_cliente(
    nome=None,
    canal="manual",
    identificador_externo=None
):
    if not canal or not canal.strip():
        raise ValueError("Canal obrigatório.")

    canal = canal.strip()

    identificador_externo = (
        identificador_externo.strip()
        if identificador_externo
        else None
    )

    with conectar() as db:

        # Se houver identificador externo, procurar
        # o cliente existente naquele canal.
        if identificador_externo:
            existente = db.execute("""
                SELECT id FROM clientes
                WHERE canal = ?
                AND identificador_externo = ?
            """, (canal, identificador_externo)).fetchone()

            if existente:
                cliente_id = existente["id"]

                if nome and nome.strip():
                    db.execute("""
                        UPDATE clientes
                        SET nome = ?
                        WHERE id = ?
                    """, (nome.strip(), cliente_id))

                return cliente_id

        cursor = db.execute("""
            INSERT INTO clientes (
                nome,
                canal,
                identificador_externo
            )
            VALUES (?, ?, ?)
        """, (
            nome.strip() if nome else None,
            canal,
            identificador_externo
        ))

        return cursor.lastrowid


def vincular_cliente_conversa(conversa_id, cliente_id):
    with conectar() as db:

        cliente = db.execute("""
            SELECT id FROM clientes WHERE id = ?
        """, (cliente_id,)).fetchone()

        if not cliente:
            raise ValueError("Cliente não encontrado.")

        cursor = db.execute("""
            UPDATE conversas
            SET cliente_id = ?,
                atualizado_em = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (cliente_id, conversa_id))

        return cursor.rowcount > 0


def criar_negociacao(
    conversa_id,
    produto_id=None,
    status="interessado",
    quantidade=1,
    preco_anunciado=None,
    preco_final=None,
    forma_pagamento=None,
    observacoes=None
):
    status_validos = {
        "aberta",
        "interessado",
        "aguardando_confirmacao",
        "retirada_combinada",
        "concluida",
        "cancelada"
    }

    if status not in status_validos:
        raise ValueError("Status de negociação inválido.")

    if quantidade <= 0:
        raise ValueError("Quantidade inválida.")

    with conectar() as db:

        conversa = db.execute("""
            SELECT id FROM conversas WHERE id = ?
        """, (conversa_id,)).fetchone()

        if not conversa:
            raise ValueError("Conversa não encontrada.")

        if produto_id is not None:
            produto = db.execute("""
                SELECT id FROM produtos
                WHERE id = ? AND ativo = 1
            """, (produto_id,)).fetchone()

            if not produto:
                raise ValueError("Produto não encontrado ou arquivado.")

        cursor = db.execute("""
            INSERT INTO negociacoes (
                conversa_id,
                produto_id,
                status,
                quantidade,
                preco_anunciado,
                preco_final,
                forma_pagamento,
                observacoes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            conversa_id,
            produto_id,
            status,
            quantidade,
            preco_anunciado,
            preco_final,
            forma_pagamento,
            observacoes
        ))

        return cursor.lastrowid


def salvar_mensagem(conversa_id, role, texto):
    if role not in ("user", "assistant"):
        raise ValueError("Tipo de mensagem inválido.")

    with conectar() as db:
        cursor = db.execute("""
            INSERT INTO mensagens (conversa_id, role, texto)
            VALUES (?, ?, ?)
        """, (conversa_id, role, texto))

        db.execute("""
            UPDATE conversas
            SET atualizado_em = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (conversa_id,))

        return cursor.lastrowid


def listar_negociacoes(conversa_id=None):
    with conectar() as db:

        if conversa_id:
            return db.execute("""
                SELECT
                    n.*,
                    p.nome AS produto_nome
                FROM negociacoes n
                LEFT JOIN produtos p
                    ON p.id = n.produto_id
                WHERE n.conversa_id = ?
                ORDER BY n.id DESC
            """, (conversa_id,)).fetchall()

        return db.execute("""
            SELECT
                n.*,
                p.nome AS produto_nome
            FROM negociacoes n
            LEFT JOIN produtos p
                ON p.id = n.produto_id
            ORDER BY n.id DESC
        """).fetchall()

import uuid


def criar_conversa(cliente_id, origem="teste"):
    with conectar() as db:

        cliente = db.execute("""
            SELECT id FROM clientes WHERE id = ?
        """, (cliente_id,)).fetchone()

        if not cliente:
            raise ValueError("Cliente não encontrado.")

        conversa_id = f"conv_{uuid.uuid4().hex}"

        db.execute("""
            INSERT INTO conversas (
                id, origem, cliente_id, status
            )
            VALUES (?, ?, ?, 'aberta')
        """, (conversa_id, origem, cliente_id))

        return conversa_id


def obter_conversa(conversa_id):
    with conectar() as db:
        return db.execute("""
            SELECT *
            FROM conversas
            WHERE id = ?
        """, (conversa_id,)).fetchone()


def listar_conversas_cliente(cliente_id):
    with conectar() as db:
        return db.execute("""
            SELECT *
            FROM conversas
            WHERE cliente_id = ?
            ORDER BY criado_em DESC
        """, (cliente_id,)).fetchall()


def atualizar_status_negociacao(negociacao_id, status):
    status_validos = {
        "aberta",
        "interessado",
        "aguardando_confirmacao",
        "retirada_combinada",
        "concluida",
        "cancelada"
    }

    if status not in status_validos:
        raise ValueError("Status inválido.")

    with conectar() as db:
        cursor = db.execute("""
            UPDATE negociacoes
            SET status = ?,
                atualizado_em = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (status, negociacao_id))

        return cursor.rowcount > 0


def registrar_ou_atualizar_negociacao(
    conversa_id,
    produto_id,
    status=None,
    quantidade=None,
    preco_anunciado=None,
    preco_final=None,
    preco_proposto_cliente=None,
    preco_acordado=None,
    forma_pagamento=None,
    observacoes=None
):
    status_validos = {
        "aberta",
        "interessado",
        "aguardando_confirmacao",
        "retirada_combinada",
        "concluida",
        "cancelada"
    }

    if status is not None and status not in status_validos:
        raise ValueError("Status de negociação inválido.")

    if quantidade is not None and quantidade <= 0:
        raise ValueError("Quantidade inválida.")

    for valor in (preco_anunciado, preco_final):
        if valor is not None and valor < 0:
            raise ValueError("Preço não pode ser negativo.")

    with conectar() as db:

        conversa = db.execute("""
            SELECT id FROM conversas
            WHERE id = ?
        """, (conversa_id,)).fetchone()

        if not conversa:
            raise ValueError("Conversa não encontrada.")

        produto = db.execute("""
            SELECT id FROM produtos
            WHERE id = ? AND ativo = 1
        """, (produto_id,)).fetchone()

        if not produto:
            raise ValueError("Produto não encontrado ou arquivado.")

        existente = db.execute("""
            SELECT *
            FROM negociacoes
            WHERE conversa_id = ?
            AND produto_id = ?
            AND status NOT IN ('concluida', 'cancelada')
            ORDER BY id DESC
            LIMIT 1
        """, (conversa_id, produto_id)).fetchone()

        # Dicionário dos campos que poderão ser atualizados
        campos = {
            "status": status,
            "quantidade": quantidade,
            "preco_anunciado": preco_anunciado,
            "preco_final": preco_final,
            "preco_proposto_cliente": preco_proposto_cliente,
            "preco_acordado": preco_acordado,
            "forma_pagamento": forma_pagamento,
            "observacoes": observacoes
        }

        if existente is None:

            novo_status = status or "interessado"
            nova_quantidade = quantidade or 1

            cursor = db.execute("""
                INSERT INTO negociacoes (
                    conversa_id,
                    produto_id,
                    status,
                    quantidade,
                    preco_anunciado,
                    preco_final,
                    forma_pagamento,
                    observacoes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                conversa_id,
                produto_id,
                novo_status,
                nova_quantidade,
                preco_anunciado,
                preco_final,
                forma_pagamento,
                observacoes
            ))

            negociacao_id = cursor.lastrowid

            db.execute("""
                INSERT INTO historico_negociacoes (
                    negociacao_id,
                    tipo_evento,
                    valor_novo,
                    detalhe
                )
                VALUES (?, 'criacao', ?, ?)
            """, (
                negociacao_id,
                novo_status,
                "Nova negociação cadastrada."
            ))

            return negociacao_id

        negociacao_id = existente["id"]

        campos_eventos = {
            "status": "status",
            "quantidade": "quantidade",
            "preco_anunciado": "preco_anunciado",
            "preco_final": "preco_final",
            "preco_proposto_cliente": "proposta_cliente",
            "preco_acordado": "preco_acordado",
            "forma_pagamento": "pagamento",
            "observacoes": "observacao"
        }

        atualizacoes = {}

        for campo, novo_valor in campos.items():

            if novo_valor is None:
                continue

            valor_antigo = existente[campo]

            if str(valor_antigo) == str(novo_valor):
                continue

            atualizacoes[campo] = novo_valor

            db.execute("""
                INSERT INTO historico_negociacoes (
                    negociacao_id,
                    tipo_evento,
                    valor_anterior,
                    valor_novo,
                    preco_proposto_cliente,
                    preco_acordado
                    detalhe
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                negociacao_id,
                campos_eventos[campo],
                str(valor_antigo) if valor_antigo is not None else None,
                str(novo_valor),
                f"Campo {campo} atualizado."
            ))

        if atualizacoes:

            colunas = ", ".join(
                f"{campo} = ?" for campo in atualizacoes
            )

            valores = list(atualizacoes.values())

            db.execute(f"""
                UPDATE negociacoes
                SET {colunas},
                    atualizado_em = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (*valores, negociacao_id))

        return negociacao_id


def consultar_historico_negociacao(negociacao_id):

    with conectar() as db:
        return db.execute("""
            SELECT *
            FROM historico_negociacoes
            WHERE negociacao_id = ?
            ORDER BY id ASC
        """, (negociacao_id,)).fetchall()


def consultar_negociacao_ativa(conversa_id, produto_id):

    with conectar() as db:
        return db.execute("""
            SELECT *
            FROM negociacoes
            WHERE conversa_id = ?
            AND produto_id = ?
            AND status NOT IN ('concluida', 'cancelada')
            ORDER BY id DESC
            LIMIT 1
        """, (conversa_id, produto_id)).fetchone()

