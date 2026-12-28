"""API HTTP do atendimento. Escuta só em 127.0.0.1 (ver a unit do systemd).

Rotas:
- POST /perguntas        -> 202 {id}. Resposta da FAQ já sai "concluido".
- GET  /perguntas/{id}   -> {status, resposta, origem, tempo_ms}
- GET  /saude            -> 200 (sem chave)

Todas as demais rotas exigem o cabeçalho X-API-Key.
"""

import hmac
import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, field_validator

import config
from atendente import Atendente, criar_atendente
from fila import FilaAtendimento, FilaCheia

log = logging.getLogger(__name__)


class ItemHistorico(BaseModel):
    pergunta: str = Field(max_length=2000)
    resposta: str = Field(max_length=2000)


class PerguntaEntrada(BaseModel):
    texto: str = Field(max_length=2000)
    usuario_id: str = Field(min_length=1, max_length=100)
    historico: list[ItemHistorico] = Field(default_factory=list, max_length=10)

    @field_validator("texto")
    @classmethod
    def texto_nao_vazio(cls, valor: str) -> str:
        if not valor.strip():
            raise ValueError("o texto não pode ser vazio")
        return valor


class PerguntaAceita(BaseModel):
    id: str


class ResultadoPergunta(BaseModel):
    status: str
    resposta: Optional[str] = None
    origem: Optional[str] = None
    tempo_ms: Optional[int] = None


def exigir_chave(x_api_key: Optional[str] = Header(default=None)) -> None:
    esperada = config.AGENTE_KEY
    # Comparação em tempo constante. Sem chave configurada, nada passa.
    if not esperada or not x_api_key or not hmac.compare_digest(
            x_api_key.encode("utf-8"), esperada.encode("utf-8")):
        raise HTTPException(status_code=401, detail="chave de API inválida")


def criar_app(atendente: Atendente, fila_maxima: int = None, expira_em: float = None) -> FastAPI:
    fila = FilaAtendimento(
        processar=atendente.consultar_claude,
        tamanho_maximo=fila_maxima or config.FILA_MAXIMA,
        expira_em=expira_em or config.RESULTADO_EXPIRA_SEGUNDOS,
    )

    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI):
        if not config.AGENTE_KEY:
            log.warning("AGENTE_KEY não configurada: todas as rotas protegidas recusarão acesso")
        fila.iniciar()
        yield
        fila.parar()

    app = FastAPI(title="Atendimento", lifespan=ciclo_de_vida,
                  docs_url=None, redoc_url=None, openapi_url=None)
    protegido = [Depends(exigir_chave)]

    @app.get("/saude")
    def saude() -> dict:
        return {"status": "ok"}

    @app.post("/perguntas", status_code=202, response_model=PerguntaAceita, dependencies=protegido)
    def enviar_pergunta(entrada: PerguntaEntrada) -> dict:
        historico = [item.model_dump() for item in entrada.historico]
        # A FAQ responde na hora e não ocupa a fila.
        resposta = atendente.tentar_faq(entrada.texto, entrada.usuario_id)
        if resposta:
            return {"id": fila.registrar_pronta(resposta)}
        try:
            return {"id": fila.enfileirar(entrada.texto, entrada.usuario_id, historico)}
        except FilaCheia:
            raise HTTPException(status_code=429, detail="fila cheia, tente novamente em instantes",
                                headers={"Retry-After": "5"})

    @app.get("/perguntas/{id_pergunta}", response_model=ResultadoPergunta, dependencies=protegido)
    def consultar_pergunta(id_pergunta: str) -> dict:
        resultado = fila.obter(id_pergunta)
        if resultado is None:
            raise HTTPException(status_code=404, detail="pergunta não encontrada ou expirada")
        return resultado

    return app


def criar_app_padrao() -> FastAPI:
    """Ponto de entrada do uvicorn: uvicorn api:criar_app_padrao --factory"""
    return criar_app(criar_atendente())
