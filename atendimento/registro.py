"""Registro e limites: banco SQLite, mascaramento de dados, custo e relatório.

Tudo que é gravado passa por mascarar(): e-mail, CPF, telefone e números longos
viram marcadores, e o texto é cortado. O usuário é guardado como hash.
"""

import hashlib
import json
import os
import re
import sqlite3
import threading
from collections import Counter
from datetime import datetime

import config

TAMANHO_MAXIMO_LOG = 200

# A ordem importa: CPF e telefone são trocados antes dos números longos.
PADROES_PESSOAIS = [
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "[EMAIL]"),
    (re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "[CPF]"),
    (re.compile(r"(?<!\d)(\+?55\s?)?\(?\d{2}\)?\s?9?\d{4}[-\s]?\d{4}(?!\d)"), "[TELEFONE]"),
]
PADRAO_NUMERO_LONGO = (re.compile(r"\d{8,}"), "[NUMERO]")

SCHEMA = """
CREATE TABLE IF NOT EXISTS atendimentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    criado_em TEXT NOT NULL,
    dia TEXT NOT NULL,
    mes TEXT NOT NULL,
    usuario TEXT NOT NULL,
    origem TEXT NOT NULL,
    motivo TEXT,
    pontuacao REAL,
    tempo_ms INTEGER NOT NULL,
    chamou_claude INTEGER NOT NULL DEFAULT 0,
    tokens_entrada INTEGER NOT NULL DEFAULT 0,
    tokens_saida INTEGER NOT NULL DEFAULT 0,
    custo_usd REAL NOT NULL DEFAULT 0,
    pergunta TEXT NOT NULL,
    resposta TEXT
)
"""

TAMANHO_MAXIMO_RESPOSTA = 2000


def mascarar_pessoais(texto: str) -> str:
    """Troca e-mail, CPF e telefone por marcadores. Não corta nem altera o restante.

    É esta a função usada antes de qualquer envio ao Claude.
    """
    for padrao, troca in PADROES_PESSOAIS:
        texto = padrao.sub(troca, texto)
    return texto


def mascarar(texto: str) -> str:
    """Versão do registro: dados pessoais, números longos, espaços normalizados e corte de 200 caracteres."""
    texto = mascarar_pessoais(texto)
    padrao, troca = PADRAO_NUMERO_LONGO
    texto = padrao.sub(troca, texto)
    texto = " ".join(texto.split())
    return texto[:TAMANHO_MAXIMO_LOG]


def mascarar_resposta(texto: str) -> str:
    """Versão do registro para a resposta dada: mesma limpeza, com limite maior para caber a resposta inteira."""
    texto = mascarar_pessoais(texto)
    padrao, troca = PADRAO_NUMERO_LONGO
    texto = padrao.sub(troca, texto)
    return " ".join(texto.split())[:TAMANHO_MAXIMO_RESPOSTA]


def hash_usuario(usuario_id: str) -> str:
    """Identificador estável e não reversível para contar uso por usuário."""
    return hashlib.sha256(str(usuario_id).encode("utf-8")).hexdigest()[:16]


def calcular_custo(tokens_entrada: int, tokens_saida: int) -> float:
    return (tokens_entrada / 1_000_000 * config.PRECO_ENTRADA_USD_POR_MTOK
            + tokens_saida / 1_000_000 * config.PRECO_SAIDA_USD_POR_MTOK)


class Registro:
    def __init__(self, caminho: str = None, escaladas: str = None):
        self.caminho = caminho or config.BANCO_ARQUIVO
        self.escaladas = escaladas or config.PERGUNTAS_ESCALADAS_ARQUIVO
        os.makedirs(os.path.dirname(self.caminho), exist_ok=True)
        # check_same_thread=False + trava: a API usa o FAQ na requisição e o worker em outra thread.
        self.conexao = sqlite3.connect(self.caminho, check_same_thread=False)
        self._trava = threading.Lock()
        self.conexao.execute(SCHEMA)
        # Bancos criados antes desta coluna existir: acrescenta a coluna 'resposta'.
        colunas = [linha[1] for linha in self.conexao.execute("PRAGMA table_info(atendimentos)")]
        if "resposta" not in colunas:
            self.conexao.execute("ALTER TABLE atendimentos ADD COLUMN resposta TEXT")
        self.conexao.commit()

    def chamadas_do_dia(self, usuario: str, dia: str) -> int:
        with self._trava:
            linha = self.conexao.execute(
                "SELECT COUNT(*) FROM atendimentos WHERE usuario = ? AND dia = ? AND chamou_claude = 1",
                (usuario, dia),
            ).fetchone()
        return linha[0]

    def gasto_no_mes(self, mes: str) -> float:
        with self._trava:
            linha = self.conexao.execute(
                "SELECT COALESCE(SUM(custo_usd), 0) FROM atendimentos WHERE mes = ? AND chamou_claude = 1",
                (mes,),
            ).fetchone()
        return linha[0]

    def registrar(self, *, criado_em: datetime, usuario: str, origem: str, pergunta: str,
                  tempo_ms: int, motivo: str = None, pontuacao: float = None,
                  chamou_claude: bool = False, tokens_entrada: int = 0,
                  tokens_saida: int = 0, custo_usd: float = 0.0, resposta: str = None) -> None:
        with self._trava:
            self.conexao.execute(
                """INSERT INTO atendimentos (criado_em, dia, mes, usuario, origem, motivo, pontuacao,
                       tempo_ms, chamou_claude, tokens_entrada, tokens_saida, custo_usd, pergunta, resposta)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (criado_em.isoformat(timespec="seconds"), criado_em.strftime("%Y-%m-%d"),
                 criado_em.strftime("%Y-%m"), usuario, origem, motivo, pontuacao, tempo_ms,
                 int(chamou_claude), tokens_entrada, tokens_saida, custo_usd, mascarar(pergunta),
                 mascarar_resposta(resposta) if resposta else None),
            )
            self.conexao.commit()

    def registrar_escalada(self, pergunta: str, criado_em: datetime, resposta: str = "", origem: str = "") -> None:
        """Guarda, já mascaradas, a pergunta que foi ao Claude e a resposta que o cliente recebeu."""
        os.makedirs(os.path.dirname(self.escaladas), exist_ok=True)
        with open(self.escaladas, "a", encoding="utf-8") as f:
            linha = {
                "data": criado_em.isoformat(timespec="seconds"),
                "pergunta": mascarar(pergunta),
                "origem": origem,
                "resposta": mascarar_resposta(resposta) if resposta else None,
            }
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")

    def relatorio(self, agora: datetime = None) -> str:
        agora = agora or datetime.now()
        mes = agora.strftime("%Y-%m")
        linhas = [f"=== Relatório de {mes} ==="]

        with self._trava:
            por_origem = self.conexao.execute(
                "SELECT origem, COUNT(*) FROM atendimentos WHERE mes = ? GROUP BY origem ORDER BY origem",
                (mes,),
            ).fetchall()
            tokens_in, tokens_out, custo = self.conexao.execute(
                """SELECT COALESCE(SUM(tokens_entrada), 0), COALESCE(SUM(tokens_saida), 0),
                          COALESCE(SUM(custo_usd), 0)
                   FROM atendimentos WHERE mes = ?""",
                (mes,),
            ).fetchone()
        linhas.append("Atendimentos por origem:")
        linhas += [f"  {origem}: {total}" for origem, total in por_origem] or ["  (nenhum)"]
        linhas.append(f"Tokens: entrada {tokens_in}, saída {tokens_out}")
        linhas.append(f"Custo: US$ {custo:.4f} de US$ {config.ORCAMENTO_MENSAL_USD:.2f} de orçamento")

        linhas.append("Perguntas escaladas ao Claude (10 mais frequentes):")
        contagem = Counter()
        if os.path.exists(self.escaladas):
            with open(self.escaladas, encoding="utf-8") as f:
                for linha in f:
                    registro = json.loads(linha)
                    if registro["data"].startswith(mes):
                        contagem[registro["pergunta"]] += 1
        linhas += [f"  {total}x {pergunta}" for pergunta, total in contagem.most_common(10)] or ["  (nenhuma)"]

        return "\n".join(linhas)
