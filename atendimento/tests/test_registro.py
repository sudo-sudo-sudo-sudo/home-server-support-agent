import json
from datetime import datetime

import pytest

import config
import registro


@pytest.fixture
def reg(tmp_path):
    return registro.Registro(caminho=str(tmp_path / "teste.db"),
                             escaladas=str(tmp_path / "escaladas.jsonl"))


def test_mascara_email_cpf_telefone_e_numero_longo():
    texto = "Meu e-mail é ana@exemplo.com, CPF 123.456.789-09, tel (11) 98765-4321 pedido 2026123456789"
    mascarado = registro.mascarar(texto)

    assert "ana@exemplo.com" not in mascarado
    assert "123.456.789-09" not in mascarado
    assert "98765-4321" not in mascarado
    assert "2026123456789" not in mascarado
    assert "[EMAIL]" in mascarado
    assert "[CPF]" in mascarado
    assert "[TELEFONE]" in mascarado
    assert "[NUMERO]" in mascarado


def test_mascara_pessoais_nao_corta_nem_mexe_no_resto():
    texto = "pedido 2026123456789 e CPF 123.456.789-09, texto " + "a " * 150
    mascarado = registro.mascarar_pessoais(texto)

    assert mascarado.startswith("pedido 2026123456789 e CPF [CPF], texto")
    assert len(mascarado) == len(texto) - len("123.456.789-09") + len("[CPF]")


def test_mascara_corta_em_200_caracteres_e_normaliza_espacos():
    assert len(registro.mascarar("a " * 300)) == 200
    assert registro.mascarar("oi    tudo\n\nbem") == "oi tudo bem"


def test_hash_usuario_nao_expoe_o_id():
    h = registro.hash_usuario("cliente-42")
    assert "cliente-42" not in h
    assert h == registro.hash_usuario("cliente-42")
    assert len(h) == 16


def test_custo_com_precos_do_haiku(monkeypatch):
    monkeypatch.setattr(config, "PRECO_ENTRADA_USD_POR_MTOK", 0.10)
    monkeypatch.setattr(config, "PRECO_SAIDA_USD_POR_MTOK", 0.50)
    assert registro.calcular_custo(1_000_000, 1_000_000) == pytest.approx(0.60)


def test_contagem_diaria_so_conta_chamadas_ao_claude(reg):
    agora = datetime(2026, 10, 24, 10, 0)
    usuario = registro.hash_usuario("a")
    reg.registrar(criado_em=agora, usuario=usuario, origem="faq", pergunta="oi", tempo_ms=1)
    reg.registrar(criado_em=agora, usuario=usuario, origem="claude", pergunta="x",
                  tempo_ms=1, chamou_claude=True)

    assert reg.chamadas_do_dia(usuario, "2026-10-24") == 1
    assert reg.chamadas_do_dia(usuario, "2026-10-25") == 0


def test_gasto_do_mes_soma_so_o_mes_pedido(reg):
    usuario = registro.hash_usuario("a")
    reg.registrar(criado_em=datetime(2026, 10, 3), usuario=usuario, origem="claude",
                  pergunta="x", tempo_ms=1, chamou_claude=True, custo_usd=1.5)
    reg.registrar(criado_em=datetime(2026, 10, 9), usuario=usuario, origem="claude",
                  pergunta="y", tempo_ms=1, chamou_claude=True, custo_usd=0.5)
    reg.registrar(criado_em=datetime(2026, 9, 30), usuario=usuario, origem="claude",
                  pergunta="z", tempo_ms=1, chamou_claude=True, custo_usd=9.0)

    assert reg.gasto_no_mes("2026-10") == pytest.approx(2.0)


def test_pergunta_gravada_no_banco_ja_vem_mascarada(reg):
    reg.registrar(criado_em=datetime(2026, 10, 24), usuario="u", origem="claude",
                  pergunta="meu CPF é 123.456.789-09", tempo_ms=1)
    gravada = reg.conexao.execute("SELECT pergunta FROM atendimentos").fetchone()[0]

    assert "123.456.789-09" not in gravada
    assert "[CPF]" in gravada


def test_escalada_grava_pergunta_mascarada_em_jsonl(reg):
    reg.registrar_escalada("me liga no 11 98765-4321", datetime(2026, 10, 24, 9, 30))

    with open(reg.escaladas, encoding="utf-8") as f:
        linha = json.loads(f.readline())
    assert "98765-4321" not in linha["pergunta"]
    assert linha["pergunta"] == "me liga no [TELEFONE]"


def test_relatorio_mostra_origens_custo_e_escaladas_mais_frequentes(reg):
    agora = datetime(2026, 10, 24, 12, 0)
    usuario = registro.hash_usuario("a")
    reg.registrar(criado_em=agora, usuario=usuario, origem="faq", pergunta="oi", tempo_ms=1)
    reg.registrar(criado_em=agora, usuario=usuario, origem="claude", pergunta="x", tempo_ms=1,
                  chamou_claude=True, tokens_entrada=1000, tokens_saida=100, custo_usd=0.0001)
    reg.registrar_escalada("qual o frete para Recife", agora)
    reg.registrar_escalada("qual o frete para Recife", agora)
    reg.registrar_escalada("tem loja física", agora)

    texto = reg.relatorio(agora)

    assert "faq: 1" in texto
    assert "claude: 1" in texto
    assert "Tokens: entrada 1000, saída 100" in texto
    assert "2x qual o frete para Recife" in texto
    assert "1x tem loja física" in texto


def test_resposta_fica_gravada_no_banco_e_na_escalada(reg):
    agora = datetime(2026, 10, 24, 9, 30)
    reg.registrar(criado_em=agora, usuario="u", origem="claude", pergunta="qual o frete",
                  tempo_ms=1, chamou_claude=True, resposta="O frete é grátis acima de R$ 200. Fale com 11 98765-4321.")
    reg.registrar_escalada("qual o frete", agora, "O frete é grátis acima de R$ 200. Fale com 11 98765-4321.", "claude")

    gravada = reg.conexao.execute("SELECT resposta FROM atendimentos").fetchone()[0]
    with open(reg.escaladas, encoding="utf-8") as f:
        linha = json.loads(f.readline())

    assert gravada == "O frete é grátis acima de R$ 200. Fale com 11 98765-4321.".replace("11 98765-4321", "[TELEFONE]")
    assert linha["resposta"] == gravada
    assert linha["origem"] == "claude"


def test_banco_antigo_ganha_coluna_resposta(tmp_path):
    import sqlite3
    caminho = str(tmp_path / "antigo.db")
    antiga = sqlite3.connect(caminho)
    antiga.execute("CREATE TABLE atendimentos (id INTEGER PRIMARY KEY AUTOINCREMENT, criado_em TEXT NOT NULL, "
                   "dia TEXT NOT NULL, mes TEXT NOT NULL, usuario TEXT NOT NULL, origem TEXT NOT NULL, "
                   "motivo TEXT, pontuacao REAL, tempo_ms INTEGER NOT NULL, chamou_claude INTEGER NOT NULL DEFAULT 0, "
                   "tokens_entrada INTEGER NOT NULL DEFAULT 0, tokens_saida INTEGER NOT NULL DEFAULT 0, "
                   "custo_usd REAL NOT NULL DEFAULT 0, pergunta TEXT NOT NULL)")
    antiga.commit()
    antiga.close()

    reg = registro.Registro(caminho=caminho, escaladas=str(tmp_path / "e.jsonl"))
    colunas = [linha[1] for linha in reg.conexao.execute("PRAGMA table_info(atendimentos)")]
    assert "resposta" in colunas
