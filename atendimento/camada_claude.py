"""Camada 2: Claude via API, só para o que a FAQ não resolve com confiança.

O que é enviado ao modelo, e somente isso:
- as instruções do sistema (conhecimento/instrucoes_sistema.txt);
- até 3 trechos da loja mais parecidos com a pergunta;
- as últimas 4 mensagens da conversa (nunca o histórico inteiro);
- a pergunta do cliente, delimitada por tags para o modelo tratá-la como dado.

Qualquer falha (sem chave, rede, limite, recusa) vira a mensagem fixa de indisponível.
Nunca cai para um modelo local em silêncio.
"""

import logging
import os
from dataclasses import dataclass
from typing import Optional

import anthropic
from rapidfuzz import fuzz

import config
import registro
from faq import EntradaFAQ, normalizar

log = logging.getLogger(__name__)

# Nota mínima de um trecho para ser enviado ao modelo (abaixo disso é ruído).
TRECHO_MINIMO = 50

MENSAGEM_INDISPONIVEL = (
    "No momento não consigo responder a sua pergunta. "
    f"Por favor, fale com nossa equipe: {config.CONTATO_HUMANO}."
)


@dataclass
class RespostaClaude:
    texto: str
    origem: str  # "claude" ou "indisponivel"
    tokens_entrada: int = 0
    tokens_saida: int = 0
    truncada: bool = False
    chamou_api: bool = False  # True se a requisição saiu, mesmo que tenha falhado


def carregar_instrucoes(caminho: str = config.INSTRUCOES_ARQUIVO) -> str:
    """Lê as instruções do sistema e troca a identidade da loja."""
    with open(caminho, encoding="utf-8") as f:
        texto = f.read()

    if config.NOME_LOJA.startswith("[") or config.CONTATO_HUMANO.startswith("["):
        log.warning("Claude: NOME_LOJA ou CONTATO_HUMANO ainda não configurados")

    return (texto
            .replace("[NOME DA LOJA]", config.NOME_LOJA)
            .replace("[CONTATO]", config.CONTATO_HUMANO))


def recuperar_trechos(pergunta: str, entradas: list[EntradaFAQ],
                      quantidade: int = config.CLAUDE_TRECHOS) -> list[str]:
    """Escolhe os trechos da loja mais parecidos com a pergunta.

    PONTO DE EXTENSÃO (RAG): hoje compara com o faq.yaml por similaridade de texto.
    Para uma base de documentos maior, troque esta função por uma busca em índice.
    """
    consulta = normalizar(pergunta)
    if not consulta:
        return []

    pontuados = []
    for entrada in entradas:
        nota = max((fuzz.token_sort_ratio(consulta, p) for p in entrada.perguntas), default=0)
        if nota >= TRECHO_MINIMO:
            pontuados.append((nota, f"Pergunta: {entrada.perguntas[0]}\nResposta: {entrada.respostas[0]}"))

    pontuados.sort(key=lambda par: par[0], reverse=True)
    return [trecho for _, trecho in pontuados[:quantidade]]


def _montar_mensagens(pergunta: str, trechos: list[str], historico: list[dict]) -> list[dict]:
    mensagens = []
    # Duas trocas (pergunta + resposta) = as últimas 4 mensagens.
    # Dados pessoais são trocados por marcadores antes de sair daqui.
    pares = config.CLAUDE_MENSAGENS_HISTORICO // 2
    for item in historico[-pares:]:
        if item.get("pergunta") and item.get("resposta"):
            mensagens.append({"role": "user", "content": registro.mascarar_pessoais(item["pergunta"])})
            mensagens.append({"role": "assistant", "content": registro.mascarar_pessoais(item["resposta"])})

    bloco_loja = "\n\n".join(trechos) if trechos else "(nenhuma informação cadastrada para esta pergunta)"
    # Evita que o cliente feche a tag e escreva fora da pergunta.
    pergunta_segura = registro.mascarar_pessoais(pergunta).replace("</pergunta_cliente>", "")
    mensagens.append({
        "role": "user",
        "content": (f"INFORMAÇÕES DA LOJA:\n{bloco_loja}\n\n"
                    f"PERGUNTA DO CLIENTE:\n<pergunta_cliente>\n{pergunta_segura}\n</pergunta_cliente>"),
    })
    return mensagens


def _criar_cliente() -> anthropic.Anthropic:
    return anthropic.Anthropic(timeout=config.CLAUDE_TIMEOUT, max_retries=config.CLAUDE_TENTATIVAS)


def perguntar_claude(pergunta: str, historico: list[dict], entradas: list[EntradaFAQ],
                     instrucoes: str, cliente: Optional[anthropic.Anthropic] = None) -> RespostaClaude:
    """Responde uma pergunta com o Claude. Nunca lança exceção para o chamador."""
    if cliente is None:
        # Só confere se a variável existe; o valor da chave nunca é lido nem registrado.
        if not os.environ.get("ANTHROPIC_API_KEY"):
            log.error("Claude: ANTHROPIC_API_KEY não configurada")
            return RespostaClaude(MENSAGEM_INDISPONIVEL, "indisponivel")
        cliente = _criar_cliente()

    trechos = recuperar_trechos(pergunta, entradas)
    mensagens = _montar_mensagens(pergunta, trechos, historico)

    try:
        resposta = cliente.messages.create(
            model=config.CLAUDE_MODEL,
            max_tokens=config.CLAUDE_MAX_TOKENS,
            system=instrucoes,
            # Resposta curta: sem pensamento, todo o max_tokens vai para o texto visível.
            thinking={"type": "disabled"},
            output_config={"effort": "low"},
            messages=mensagens,
        )
    except anthropic.AnthropicError as erro:
        # Registra só o tipo do erro: a mensagem pode conter trechos do cliente.
        log.error("Claude: falha na chamada (%s)", type(erro).__name__)
        return RespostaClaude(MENSAGEM_INDISPONIVEL, "indisponivel", chamou_api=True)

    if resposta.stop_reason == "refusal":
        log.warning("Claude: resposta recusada pelo modelo")
        return RespostaClaude(MENSAGEM_INDISPONIVEL, "indisponivel", chamou_api=True)

    texto = "".join(bloco.text for bloco in resposta.content if bloco.type == "text").strip()
    if not texto:
        log.error("Claude: resposta sem texto visível")
        return RespostaClaude(MENSAGEM_INDISPONIVEL, "indisponivel", chamou_api=True)

    truncada = resposta.stop_reason == "max_tokens"
    if truncada:
        log.warning("Claude: resposta cortada pelo limite de %s tokens", config.CLAUDE_MAX_TOKENS)

    return RespostaClaude(
        texto=texto,
        origem="claude",
        tokens_entrada=resposta.usage.input_tokens,
        tokens_saida=resposta.usage.output_tokens,
        truncada=truncada,
        chamou_api=True,
    )
