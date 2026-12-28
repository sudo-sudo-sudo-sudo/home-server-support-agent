"""Camada 1: respostas prontas da FAQ, sem IA e sem custo.

Como funciona:
1. Normaliza o texto (minúsculas, sem acentos, sem pontuação, sem palavras vazias).
2. Compara com cada variação de pergunta da FAQ usando rapidfuzz.
3. Só responde se a nota for alta, se as negações baterem e se não houver empate.
"""

import logging
import random
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

import yaml
from rapidfuzz import fuzz

log = logging.getLogger(__name__)

# Palavras muito comuns que não ajudam a identificar a pergunta.
# As negações (não, nunca, sem, nem...) ficam FORA desta lista de propósito:
# "não recebi" e "recebi" têm sentidos opostos.
STOPWORDS = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas",
    "de", "do", "da", "dos", "das", "em", "no", "na", "nos", "nas",
    "e", "ou", "por", "para", "pra", "pro", "com", "que", "se", "ao", "aos",
    "eu", "me", "meu", "minha", "meus", "minhas", "voce", "vc", "vcs",
}

# Palavras de negação: a FAQ e a pergunta precisam ter as mesmas negações.
NEGACOES = {"nao", "nunca", "sem", "nem", "jamais", "ninguem", "nenhum", "nenhuma", "nada"}

# Nota mínima para duas palavras serem consideradas a mesma (aceita erro de digitação).
PALAVRA_MINIMA = 80

PLACEHOLDER = "[PREENCHER"


@dataclass
class EntradaFAQ:
    id: str
    perguntas: list[str]  # já normalizadas
    respostas: list[str]  # uma delas é sorteada a cada resposta


@dataclass
class Achado:
    id: str
    resposta: str
    pontos: float


def normalizar(texto: str) -> str:
    """Deixa o texto em uma forma comparável: 'Não recebi!' -> 'nao recebi'."""
    texto = unicodedata.normalize("NFKD", texto.lower())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = re.sub(r"[^a-z0-9]+", " ", texto)
    palavras = [p for p in texto.split() if p not in STOPWORDS]
    return " ".join(palavras)


def _negacoes(texto_normalizado: str) -> list[str]:
    return sorted(p for p in texto_normalizado.split() if p in NEGACOES)


def _mesmo_assunto(a: str, b: str) -> bool:
    """Cada palavra de um lado precisa ter correspondente no outro.

    Impede que sobre palavra de um dos lados: 'oi, qual o prazo de entrega'
    não casa com 'qual o prazo de entrega', e 'entrega' não casa com
    'prazo de entrega'. Erros de digitação continuam aceitos ('obrigdo' ~ 'obrigado').
    """
    palavras_a, palavras_b = a.split(), b.split()
    return (all(any(fuzz.ratio(x, y) >= PALAVRA_MINIMA for y in palavras_b) for x in palavras_a)
            and all(any(fuzz.ratio(y, x) >= PALAVRA_MINIMA for x in palavras_a) for y in palavras_b))


def carregar_faq(caminho: str) -> list[EntradaFAQ]:
    """Lê o YAML e devolve só os itens completos.

    Itens com [PREENCHER] são ignorados e geram aviso no log.
    """
    with open(caminho, encoding="utf-8") as f:
        dados = yaml.safe_load(f)

    entradas = []
    for item in dados["itens"]:
        id_item = item["id"]
        perguntas = item["perguntas"]
        # Aceita 'resposta' (um texto) ou 'respostas' (lista de textos).
        respostas = item.get("respostas") or item.get("resposta")
        if isinstance(respostas, str):
            respostas = [respostas]

        if (not isinstance(perguntas, list) or not perguntas
                or not isinstance(respostas, list) or not respostas
                or not all(isinstance(r, str) for r in respostas)):
            raise ValueError(f"Item '{id_item}' com formato inválido no faq.yaml")

        if any(PLACEHOLDER in r for r in respostas) or any(PLACEHOLDER in p for p in perguntas):
            log.warning("FAQ: item '%s' ignorado, falta preencher informação", id_item)
            continue

        entradas.append(EntradaFAQ(
            id=id_item,
            perguntas=[normalizar(p) for p in perguntas],
            respostas=respostas,
        ))
    return entradas


def buscar(texto: str, entradas: list[EntradaFAQ], limiar: int = 85, margem: int = 3) -> Optional[Achado]:
    """Devolve a resposta da FAQ, ou None se não houver certeza.

    Usa token_sort_ratio: compara a frase inteira e ignora apenas a ordem
    das palavras. Não usa token_set_ratio, que dá nota alta quando uma frase
    está contida na outra (ex.: 'entrega' contra 'qual o prazo de entrega').
    Além da nota, exige que as duas frases tenham as mesmas palavras (_mesmo_assunto).
    """
    consulta = normalizar(texto)
    if not consulta:
        return None
    negacoes_consulta = _negacoes(consulta)

    # Melhor nota de cada item (entre suas variações).
    melhores = []
    for entrada in entradas:
        nota_item = None
        for pergunta in entrada.perguntas:
            # Negações diferentes: sentido oposto, nunca é o mesmo assunto.
            if _negacoes(pergunta) != negacoes_consulta:
                continue
            if not _mesmo_assunto(consulta, pergunta):
                continue
            nota = fuzz.token_sort_ratio(consulta, pergunta)
            if nota_item is None or nota > nota_item:
                nota_item = nota
        if nota_item is not None:
            melhores.append((nota_item, entrada))

    if not melhores:
        return None

    melhores.sort(key=lambda par: par[0], reverse=True)
    nota, entrada = melhores[0]

    if nota < limiar:
        return None

    # Empate: outro item com nota quase igual -> não arrisca, vai ao Claude.
    if len(melhores) > 1 and nota - melhores[1][0] < margem:
        return None

    return Achado(id=entrada.id, resposta=random.choice(entrada.respostas), pontos=nota)
