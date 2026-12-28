"""Orquestrador do atendimento: FAQ -> Claude (com limites) -> mensagem de indisponível.

Uso:
    ./venv/bin/python atendente.py --relatorio   # resumo do mês atual
"""

import argparse
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

import anthropic

import config
import registro
from camada_claude import MENSAGEM_INDISPONIVEL, carregar_instrucoes, perguntar_claude
from faq import EntradaFAQ, buscar, carregar_faq

log = logging.getLogger(__name__)


@dataclass
class Resposta:
    texto: str
    origem: str  # "faq", "claude" ou "indisponivel"
    motivo: Optional[str] = None
    tempo_ms: int = 0


class Atendente:
    def __init__(self, entradas: list[EntradaFAQ], instrucoes: str, registro_: registro.Registro,
                 cliente: Optional[anthropic.Anthropic] = None, relogio=None):
        self.entradas = entradas
        self.instrucoes = instrucoes
        self.registro = registro_
        self.cliente = cliente
        self.relogio = relogio or datetime.now

    def responder(self, pergunta: str, usuario_id: str, historico: list[dict] = None) -> Resposta:
        return self.tentar_faq(pergunta, usuario_id) or self.consultar_claude(pergunta, usuario_id, historico)

    def tentar_faq(self, pergunta: str, usuario_id: str) -> Optional[Resposta]:
        """Responde pela FAQ, se houver certeza. Não chama o Claude nem usa a fila."""
        inicio = time.perf_counter()
        agora = self.relogio()
        usuario = registro.hash_usuario(usuario_id)

        achado = buscar(pergunta, self.entradas, limiar=config.FAQ_LIMIAR, margem=config.FAQ_MARGEM)
        if not achado:
            return None
        return self._concluir(pergunta, usuario, agora, inicio,
                              Resposta(achado.resposta, "faq"), pontuacao=achado.pontos)

    def consultar_claude(self, pergunta: str, usuario_id: str, historico: list[dict] = None) -> Resposta:
        """Resposta pelo Claude, respeitando limites. Pode levar dezenas de segundos."""
        inicio = time.perf_counter()
        agora = self.relogio()
        usuario = registro.hash_usuario(usuario_id)

        motivo = self._motivo_bloqueio(usuario, agora)
        if motivo:
            log.warning("Claude bloqueado: %s", motivo)
            return self._concluir(pergunta, usuario, agora, inicio,
                                  Resposta(MENSAGEM_INDISPONIVEL, "indisponivel", motivo))

        resposta_claude = perguntar_claude(pergunta, historico or [], self.entradas,
                                           self.instrucoes, cliente=self.cliente)
        custo = registro.calcular_custo(resposta_claude.tokens_entrada, resposta_claude.tokens_saida)
        # Gravada depois da resposta, para o relatório mostrar o que o cliente recebeu.
        self.registro.registrar_escalada(pergunta, agora, resposta_claude.texto, resposta_claude.origem)

        resposta = Resposta(resposta_claude.texto, resposta_claude.origem,
                            None if resposta_claude.origem == "claude" else "falha_claude")
        return self._concluir(pergunta, usuario, agora, inicio, resposta,
                              chamou_claude=resposta_claude.chamou_api,
                              tokens_entrada=resposta_claude.tokens_entrada,
                              tokens_saida=resposta_claude.tokens_saida,
                              custo_usd=custo)

    def _motivo_bloqueio(self, usuario: str, agora: datetime) -> Optional[str]:
        if self.registro.chamadas_do_dia(usuario, agora.strftime("%Y-%m-%d")) >= config.LIMITE_DIARIO_CLAUDE:
            return "limite_diario"
        if self.registro.gasto_no_mes(agora.strftime("%Y-%m")) >= config.ORCAMENTO_MENSAL_USD:
            return "orcamento"
        return None

    def _concluir(self, pergunta: str, usuario: str, agora: datetime, inicio: float,
                  resposta: Resposta, pontuacao: float = None, chamou_claude: bool = False,
                  tokens_entrada: int = 0, tokens_saida: int = 0, custo_usd: float = 0.0) -> Resposta:
        resposta.tempo_ms = int((time.perf_counter() - inicio) * 1000)
        self.registro.registrar(
            criado_em=agora,
            usuario=usuario,
            origem=resposta.origem,
            pergunta=pergunta,
            tempo_ms=resposta.tempo_ms,
            motivo=resposta.motivo,
            pontuacao=pontuacao,
            chamou_claude=chamou_claude,
            tokens_entrada=tokens_entrada,
            tokens_saida=tokens_saida,
            custo_usd=custo_usd,
            resposta=resposta.texto,
        )
        return resposta


def criar_atendente() -> Atendente:
    """Monta o atendente com a configuração real do projeto."""
    return Atendente(
        entradas=carregar_faq(config.FAQ_ARQUIVO),
        instrucoes=carregar_instrucoes(),
        registro_=registro.Registro(),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Atendimento virtual: FAQ, Claude e registros.")
    parser.add_argument("--relatorio", action="store_true", help="mostra o resumo do mês atual")
    args = parser.parse_args()

    if args.relatorio:
        print(registro.Registro().relatorio())
        return

    parser.print_help()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    main()
