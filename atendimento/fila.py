"""Fila em memória com 1 worker para as perguntas que vão ao Claude.

- Fila cheia: enfileirar() levanta FilaCheia (a API responde 429).
- Resultados ficam guardados por um tempo limitado e depois expiram.
- Uma exceção no processamento vira status "erro" e não derruba o worker.
"""

import logging
import queue
import threading
import time
import uuid
from typing import Callable, Optional

from atendente import Resposta

log = logging.getLogger(__name__)


class FilaCheia(Exception):
    pass


class FilaAtendimento:
    def __init__(self, processar: Callable[[str, str, list], Resposta], tamanho_maximo: int, expira_em: float):
        self._processar = processar
        self._fila = queue.Queue(maxsize=tamanho_maximo)
        self._expira_em = expira_em
        self._resultados: dict[str, dict] = {}
        self._trava = threading.Lock()
        self._thread = threading.Thread(target=self._laco, name="worker-atendimento", daemon=True)

    def iniciar(self) -> None:
        self._thread.start()

    def parar(self) -> None:
        try:
            self._fila.put(None, timeout=5)
        except queue.Full:
            log.error("Fila cheia na hora de parar o worker")
        self._thread.join(timeout=10)

    def enfileirar(self, pergunta: str, usuario_id: str, historico: list) -> str:
        id_ = uuid.uuid4().hex
        with self._trava:
            self._limpar_expirados()
            self._resultados[id_] = {"status": "na_fila", "criado_em": time.monotonic()}
        try:
            self._fila.put_nowait((id_, pergunta, usuario_id, historico))
        except queue.Full:
            with self._trava:
                del self._resultados[id_]
            raise FilaCheia()
        return id_

    def registrar_pronta(self, resposta: Resposta) -> str:
        """Guarda uma resposta que já foi dada na hora (FAQ), sem passar pela fila."""
        id_ = uuid.uuid4().hex
        with self._trava:
            self._limpar_expirados()
            self._resultados[id_] = {
                "status": "concluido",
                "resposta": resposta.texto,
                "origem": resposta.origem,
                "tempo_ms": resposta.tempo_ms,
                "criado_em": time.monotonic(),
            }
        return id_

    def obter(self, id_: str) -> Optional[dict]:
        with self._trava:
            self._limpar_expirados()
            registro = self._resultados.get(id_)
            if registro is None:
                return None
            return {chave: valor for chave, valor in registro.items() if chave != "criado_em"}

    def _atualizar(self, id_: str, **campos) -> None:
        with self._trava:
            if id_ in self._resultados:
                self._resultados[id_].update(campos)

    def _limpar_expirados(self) -> None:
        """Deve ser chamado com a trava já adquirida."""
        agora = time.monotonic()
        expirados = [id_ for id_, r in self._resultados.items() if agora - r["criado_em"] > self._expira_em]
        for id_ in expirados:
            del self._resultados[id_]

    def _laco(self) -> None:
        while True:
            item = self._fila.get()
            if item is None:
                return
            id_, pergunta, usuario_id, historico = item
            self._atualizar(id_, status="processando")
            try:
                resposta = self._processar(pergunta, usuario_id, historico)
                self._atualizar(id_, status="concluido", resposta=resposta.texto,
                                origem=resposta.origem, tempo_ms=resposta.tempo_ms)
            except Exception:
                # Sem o texto da pergunta no log: a exceção pode citá-lo.
                log.exception("Falha ao processar a pergunta %s", id_)
                self._atualizar(id_, status="erro", resposta=None, origem=None, tempo_ms=None)
            finally:
                self._fila.task_done()
