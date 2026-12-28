import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import config
import registro
from api import criar_app
from atendente import Atendente, Resposta
from camada_claude import carregar_instrucoes
from faq import carregar_faq
from fila import FilaAtendimento

CHAVE = "chave-de-teste"
CABECALHO = {"X-API-Key": CHAVE}


class FakeMessages:
    def create(self, **kwargs):
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text="Resposta do modelo.")],
            usage=SimpleNamespace(input_tokens=500, output_tokens=40),
        )


class FakeCliente:
    messages = FakeMessages()


class AtendenteBloqueado:
    """Simula uma consulta lenta ao Claude, para testar a fila cheia."""

    def __init__(self):
        self.iniciou = threading.Event()
        self.liberar = threading.Event()

    def tentar_faq(self, texto, usuario_id):
        return None

    def consultar_claude(self, texto, usuario_id, historico=None):
        self.iniciou.set()
        self.liberar.wait(5)
        return Resposta("ok", "claude")


@pytest.fixture(autouse=True)
def chave(monkeypatch):
    monkeypatch.setattr(config, "AGENTE_KEY", CHAVE)


@pytest.fixture
def atendente(tmp_path):
    return Atendente(
        entradas=carregar_faq(config.FAQ_ARQUIVO),
        instrucoes=carregar_instrucoes(),
        registro_=registro.Registro(caminho=str(tmp_path / "t.db"),
                                    escaladas=str(tmp_path / "e.jsonl")),
        cliente=FakeCliente(),
    )


def esperar_resultado(client, id_, status_final="concluido", limite=5.0):
    fim = time.monotonic() + limite
    while time.monotonic() < fim:
        dados = client.get(f"/perguntas/{id_}", headers=CABECALHO).json()
        if dados["status"] == status_final:
            return dados
        time.sleep(0.02)
    raise AssertionError(f"status não chegou a {status_final}: {dados}")


def test_saude_nao_exige_chave(atendente):
    with TestClient(criar_app(atendente)) as client:
        assert client.get("/saude").status_code == 200


def test_rotas_protegidas_recusam_sem_chave_ou_com_chave_errada(atendente):
    corpo = {"texto": "oi", "usuario_id": "cliente-1"}
    with TestClient(criar_app(atendente)) as client:
        assert client.post("/perguntas", json=corpo).status_code == 401
        assert client.post("/perguntas", json=corpo, headers={"X-API-Key": "errada"}).status_code == 401
        assert client.get("/perguntas/abc").status_code == 401


def test_sem_chave_configurada_ninguem_entra(atendente, monkeypatch):
    monkeypatch.setattr(config, "AGENTE_KEY", "")
    with TestClient(criar_app(atendente)) as client:
        assert client.post("/perguntas", json={"texto": "oi", "usuario_id": "u"},
                           headers={"X-API-Key": ""}).status_code == 401


def test_faq_responde_concluido_na_hora(atendente):
    with TestClient(criar_app(atendente)) as client:
        resposta = client.post("/perguntas", json={"texto": "Muito obrigdo!!", "usuario_id": "u"},
                               headers=CABECALHO)
        assert resposta.status_code == 202

        dados = client.get(f"/perguntas/{resposta.json()['id']}", headers=CABECALHO).json()
        assert dados["status"] == "concluido"
        assert dados["origem"] == "faq"
        assert isinstance(dados["tempo_ms"], int)
        assert dados["resposta"]


def test_pergunta_do_claude_passa_pela_fila_e_conclui(atendente):
    with TestClient(criar_app(atendente)) as client:
        aceita = client.post("/perguntas", json={"texto": "qual o valor do frete para Recife",
                                                  "usuario_id": "u"}, headers=CABECALHO)
        assert aceita.status_code == 202

        dados = esperar_resultado(client, aceita.json()["id"])
        assert dados["origem"] == "claude"
        assert dados["resposta"] == "Resposta do modelo."


def test_fila_cheia_devolve_429():
    bloqueado = AtendenteBloqueado()
    with TestClient(criar_app(bloqueado, fila_maxima=2)) as client:
        def enviar(texto):
            return client.post("/perguntas", json={"texto": texto, "usuario_id": "u"}, headers=CABECALHO)

        assert enviar("primeira pergunta do frete").status_code == 202
        # Espera o worker pegar a primeira, para a fila começar vazia.
        assert bloqueado.iniciou.wait(5)

        assert enviar("segunda pergunta do frete").status_code == 202
        assert enviar("terceira pergunta do frete").status_code == 202
        recusada = enviar("quarta pergunta do frete")

        assert recusada.status_code == 429
        assert recusada.headers["Retry-After"] == "5"
        bloqueado.liberar.set()


def test_entrada_fora_dos_limites_recebe_422(atendente):
    with TestClient(criar_app(atendente)) as client:
        muito_longo = {"texto": "a" * 2001, "usuario_id": "u"}
        assert client.post("/perguntas", json=muito_longo, headers=CABECALHO).status_code == 422

        so_espacos = {"texto": "   ", "usuario_id": "u"}
        assert client.post("/perguntas", json=so_espacos, headers=CABECALHO).status_code == 422

        historico_grande = {"texto": "oi", "usuario_id": "u",
                            "historico": [{"pergunta": "p", "resposta": "r"}] * 11}
        assert client.post("/perguntas", json=historico_grande, headers=CABECALHO).status_code == 422


def test_pergunta_desconhecida_recebe_404(atendente):
    with TestClient(criar_app(atendente)) as client:
        assert client.get("/perguntas/nao-existe", headers=CABECALHO).status_code == 404


def test_resultado_expira_depois_do_prazo():
    fila = FilaAtendimento(processar=None, tamanho_maximo=5, expira_em=0.05)
    id_ = fila.registrar_pronta(Resposta("oi", "faq"))

    assert fila.obter(id_) is not None
    time.sleep(0.1)
    assert fila.obter(id_) is None
