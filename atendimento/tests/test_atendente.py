import time
from datetime import datetime
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

import config
import registro
from atendente import Atendente
from camada_claude import MENSAGEM_INDISPONIVEL, carregar_instrucoes
from faq import carregar_faq

AGORA = datetime(2026, 10, 24, 10, 0)


class FakeMessages:
    def __init__(self, resposta=None, erro=None):
        self.resposta = resposta
        self.erro = erro
        self.chamadas = 0

    def create(self, **kwargs):
        self.chamadas += 1
        if self.erro:
            raise self.erro
        return self.resposta


class FakeCliente:
    def __init__(self, resposta=None, erro=None):
        self.messages = FakeMessages(resposta, erro)


def resposta_claude(texto="Resposta do modelo.", entrada=1000, saida=100):
    return SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text=texto)],
        usage=SimpleNamespace(input_tokens=entrada, output_tokens=saida),
    )


@pytest.fixture
def reg(tmp_path):
    return registro.Registro(caminho=str(tmp_path / "t.db"),
                             escaladas=str(tmp_path / "escaladas.jsonl"))


@pytest.fixture
def entradas():
    return carregar_faq(config.FAQ_ARQUIVO)


@pytest.fixture
def instrucoes():
    return carregar_instrucoes()


def criar(reg, entradas, instrucoes, cliente=None):
    return Atendente(entradas, instrucoes, reg, cliente=cliente, relogio=lambda: AGORA)


def test_faq_responde_sem_chamar_o_claude(reg, entradas, instrucoes):
    cliente = FakeCliente(erro=AssertionError("não deveria chamar o Claude"))
    atendente = criar(reg, entradas, instrucoes, cliente)

    inicio = time.perf_counter()
    resposta = atendente.responder("Muito obrigdo!!", "cliente-1")
    duracao = time.perf_counter() - inicio

    assert resposta.origem == "faq"
    assert cliente.messages.chamadas == 0
    assert duracao < 1.0


def test_pergunta_fora_da_faq_vai_ao_claude_e_e_registrada(reg, entradas, instrucoes):
    cliente = FakeCliente(resposta_claude("Posso ajudar com isso."))
    atendente = criar(reg, entradas, instrucoes, cliente)

    resposta = atendente.responder("qual o valor do frete para Recife", "cliente-1")

    assert resposta.origem == "claude"
    assert resposta.texto == "Posso ajudar com isso."
    assert cliente.messages.chamadas == 1
    linha = reg.conexao.execute(
        "SELECT origem, chamou_claude, tokens_entrada, tokens_saida, custo_usd FROM atendimentos"
    ).fetchone()
    assert linha[0] == "claude"
    assert linha[1] == 1
    assert (linha[2], linha[3]) == (1000, 100)
    assert linha[4] > 0
    assert "qual o valor do frete" in open(reg.escaladas, encoding="utf-8").read()


def test_limite_diario_bloqueia_sem_chamar_a_api(reg, entradas, instrucoes, monkeypatch):
    monkeypatch.setattr(config, "LIMITE_DIARIO_CLAUDE", 2)
    usuario = registro.hash_usuario("cliente-1")
    for _ in range(2):
        reg.registrar(criado_em=AGORA, usuario=usuario, origem="claude", pergunta="x",
                      tempo_ms=1, chamou_claude=True)

    cliente = FakeCliente(resposta_claude())
    atendente = criar(reg, entradas, instrucoes, cliente)
    resposta = atendente.responder("qual o valor do frete para Recife", "cliente-1")

    assert resposta.origem == "indisponivel"
    assert resposta.motivo == "limite_diario"
    assert resposta.texto == MENSAGEM_INDISPONIVEL
    assert cliente.messages.chamadas == 0


def test_limite_diario_e_por_usuario(reg, entradas, instrucoes, monkeypatch):
    monkeypatch.setattr(config, "LIMITE_DIARIO_CLAUDE", 1)
    reg.registrar(criado_em=AGORA, usuario=registro.hash_usuario("outro"), origem="claude",
                  pergunta="x", tempo_ms=1, chamou_claude=True)

    cliente = FakeCliente(resposta_claude())
    atendente = criar(reg, entradas, instrucoes, cliente)
    resposta = atendente.responder("qual o valor do frete para Recife", "cliente-1")

    assert resposta.origem == "claude"


def test_orcamento_mensal_esgotado_desliga_a_camada(reg, entradas, instrucoes, monkeypatch):
    monkeypatch.setattr(config, "ORCAMENTO_MENSAL_USD", 5.0)
    reg.registrar(criado_em=AGORA, usuario="x", origem="claude", pergunta="x", tempo_ms=1,
                  chamou_claude=True, custo_usd=5.0)

    cliente = FakeCliente(resposta_claude())
    atendente = criar(reg, entradas, instrucoes, cliente)
    resposta = atendente.responder("qual o valor do frete para Recife", "cliente-2")

    assert resposta.origem == "indisponivel"
    assert resposta.motivo == "orcamento"
    assert cliente.messages.chamadas == 0


def test_falha_da_api_vira_indisponivel_e_conta_a_tentativa(reg, entradas, instrucoes):
    requisicao = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    erro = anthropic.APIConnectionError(message="falha de rede", request=requisicao)
    atendente = criar(reg, entradas, instrucoes, FakeCliente(erro=erro))

    resposta = atendente.responder("qual o valor do frete para Recife", "cliente-1")

    assert resposta.origem == "indisponivel"
    assert resposta.motivo == "falha_claude"
    # A requisição saiu (e falhou): conta para o limite diário.
    linha = reg.conexao.execute("SELECT chamou_claude FROM atendimentos").fetchone()
    assert linha[0] == 1


def test_sem_chave_nao_conta_como_chamada(reg, entradas, instrucoes, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    atendente = criar(reg, entradas, instrucoes, cliente=None)

    resposta = atendente.responder("qual o valor do frete para Recife", "cliente-1")

    assert resposta.origem == "indisponivel"
    linha = reg.conexao.execute("SELECT chamou_claude FROM atendimentos").fetchone()
    assert linha[0] == 0


def test_log_nao_guarda_dados_pessoais(reg, entradas, instrucoes):
    atendente = criar(reg, entradas, instrucoes, FakeCliente(resposta_claude()))
    atendente.responder("meu CPF 123.456.789-09 e e-mail ana@exemplo.com, qual o prazo", "cliente-1")

    gravada = reg.conexao.execute("SELECT pergunta FROM atendimentos").fetchone()[0]
    escalada = open(reg.escaladas, encoding="utf-8").read()
    for texto in (gravada, escalada):
        assert "123.456.789-09" not in texto
        assert "ana@exemplo.com" not in texto
    assert "[CPF]" in gravada and "[EMAIL]" in gravada
