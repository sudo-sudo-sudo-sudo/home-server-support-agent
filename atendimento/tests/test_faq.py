import logging
import os
import random
import re
import time

import pytest
import yaml

import config
from faq import EntradaFAQ, buscar, carregar_faq, normalizar

TEMAS_SOCIAIS = ["saudacao", "agradecimento", "despedida"]

TEMAS_LOJA = TEMAS_SOCIAIS + [
    "prazo_envio_pronto", "prazo_producao", "prazo_entrega",
    "frete", "pagamento", "parcelamento", "produtos_prontos", "materiais",
    "como_fazer_encomenda", "peca_personalizada", "orcamento", "arquivo_do_cliente",
    "alteracao_apos_producao", "cuidados_com_o_produto", "peca_danificada",
    "rastreamento", "cancelamento", "contato_humano", "horario_atendimento",
    "troca_produto_pronto", "troca_personalizado",
    "devolucao_produto_pronto", "devolucao_personalizado",
    "arrependimento_produto_pronto", "arrependimento_personalizado",
]

TEMAS_PRONTO = {
    "produtos_prontos", "prazo_envio_pronto", "troca_produto_pronto",
    "devolucao_produto_pronto", "arrependimento_produto_pronto",
}

TEMAS_ENCOMENDA = {
    "prazo_producao", "como_fazer_encomenda", "peca_personalizada", "orcamento",
    "arquivo_do_cliente", "alteracao_apos_producao", "troca_personalizado",
    "devolucao_personalizado", "arrependimento_personalizado",
}

TEMAS_JURIDICO = [
    "troca_produto_pronto", "troca_personalizado",
    "devolucao_produto_pronto", "devolucao_personalizado",
    "arrependimento_produto_pronto", "arrependimento_personalizado",
    "peca_danificada",
]

COMENTARIO_JURIDICO = "# TEXTO: revise com um advogado antes de usar em produção"
COMENTARIO_JURIDICO_90_DIAS = "# PRAZO DE 90 DIAS: revise com um advogado antes de usar em produção"

PENDENTES = {
    "parcelamento": "número de parcelas",
    "prazo_envio_pronto": "postagem",
    "produtos_prontos": "reposição",
    "rastreamento": "canal",
    "cancelamento": "24 horas",
}


def entrada(id_, perguntas, resposta="resposta de teste"):
    return EntradaFAQ(id=id_, perguntas=[normalizar(p) for p in perguntas], respostas=[resposta])


def respostas_do(faq, id_):
    return next(e.respostas for e in faq if e.id == id_)


def itens_do_yaml():
    with open(config.FAQ_ARQUIVO, encoding="utf-8") as f:
        return yaml.safe_load(f)["itens"]


def linhas_do_yaml():
    with open(config.FAQ_ARQUIVO, encoding="utf-8") as f:
        return f.read().splitlines()


def comentarios_acima(id_):
    # Comentários que estão logo acima da linha '- id: ...' do item.
    linhas = linhas_do_yaml()
    i = linhas.index(f"  - id: {id_}")
    comentarios = []
    i -= 1
    while i >= 0 and linhas[i].strip().startswith("#"):
        comentarios.insert(0, linhas[i].strip())
        i -= 1
    return comentarios


def faq_completa():
    # Todos os itens, inclusive os com [PREENCHER], para testar o roteamento de cada tema.
    return [entrada(item["id"], item["perguntas"]) for item in itens_do_yaml()]


def resposta_do_item(id_):
    return next(i for i in itens_do_yaml() if i["id"] == id_)["resposta"]


@pytest.fixture(scope="module")
def faq_real():
    return carregar_faq(config.FAQ_ARQUIVO)


def test_normalizar_remove_acento_pontuacao_e_stopwords():
    assert normalizar("Não recebi o pedido!") == "nao recebi pedido"
    assert normalizar("Ação, código e ÇÃO") == "acao codigo cao"


def test_negacao_nao_e_removida_como_stopword():
    assert "nao" in normalizar("eu nao recebi").split()


def test_pergunta_com_erro_de_digitacao_e_sem_acento_responde_pela_faq(faq_real):
    inicio = time.perf_counter()
    achado = buscar("Muito obrigdo!!", faq_real, limiar=85, margem=3)
    duracao = time.perf_counter() - inicio

    assert achado is not None
    assert achado.id == "agradecimento"
    assert duracao < 1.0


def test_negacao_diferente_nao_casa_mesmo_com_nota_alta():
    # Sem a regra de negação, 'não recebi meu pedido' daria ~89 contra 'recebi meu pedido'.
    item = entrada("recebimento", ["recebi meu pedido"])
    assert buscar("não recebi meu pedido", [item], limiar=85, margem=3) is None


def test_negacao_igual_casa_normalmente():
    item = entrada("nao_recebimento", ["nao recebi meu pedido"])
    achado = buscar("Não recebi meu pedido.", [item], limiar=85, margem=3)
    assert achado is not None and achado.id == "nao_recebimento"


def test_palavra_contida_em_frase_longa_nao_casa():
    # token_set_ratio daria nota 100 aqui; token_sort_ratio não.
    item = entrada("prazo", ["prazo de entrega"])
    assert buscar("entrega", [item], limiar=85, margem=3) is None
    assert buscar("qual o prazo de entrega do meu pedido", [item], limiar=85, margem=3) is None


def test_empate_entre_dois_itens_vai_ao_claude():
    a = entrada("a", ["oi"])
    b = entrada("b", ["oi"])
    assert buscar("oi", [a, b], limiar=85, margem=3) is None


def test_consulta_vazia_retorna_none(faq_real):
    assert buscar("???", faq_real, limiar=85, margem=3) is None


def test_item_com_placeholder_e_ignorado_e_gera_aviso(tmp_path, caplog):
    arquivo = tmp_path / "faq.yaml"
    arquivo.write_text(
        'itens:\n'
        '  - id: completo\n'
        '    perguntas: [oi]\n'
        '    resposta: "Olá!"\n'
        '  - id: incompleto\n'
        '    perguntas: [qual o frete]\n'
        '    resposta: "[PREENCHER: regras de frete]"\n',
        encoding="utf-8",
    )
    with caplog.at_level(logging.WARNING):
        entradas = carregar_faq(str(arquivo))

    assert [e.id for e in entradas] == ["completo"]
    assert "incompleto" in caplog.text


def test_faq_real_responde_prazo_de_entrega(faq_real):
    achado = buscar("qual o prazo de entrega", faq_real, limiar=85, margem=3)
    assert achado is not None and achado.id == "prazo_entrega"
    assert "região de destino" in achado.resposta


def test_faq_real_carrega_so_itens_sem_placeholder(faq_real):
    esperados = {i["id"] for i in itens_do_yaml() if "[PREENCHER" not in str(i)}
    assert {e.id for e in faq_real} == esperados
    assert {"saudacao", "agradecimento", "despedida"} <= esperados


@pytest.mark.parametrize("id_", TEMAS_SOCIAIS)
def test_tema_social_tem_de_3_a_5_respostas(faq_real, id_):
    assert 3 <= len(respostas_do(faq_real, id_)) <= 5


@pytest.mark.parametrize("id_", TEMAS_SOCIAIS)
def test_cada_variacao_do_tema_casa_com_o_proprio_tema(faq_real, id_):
    item = next(e for e in faq_real if e.id == id_)
    cadastradas = set(item.respostas)
    random.seed(7)
    for pergunta in item.perguntas:
        achado = buscar(pergunta, faq_real, limiar=85, margem=3)
        assert achado is not None, f"'{pergunta}' não casou com nenhum tema"
        assert achado.id == id_, f"'{pergunta}' casou com '{achado.id}', não com '{id_}'"
        assert achado.resposta in cadastradas


@pytest.mark.parametrize("id_", TEMAS_SOCIAIS)
def test_resposta_sorteada_e_uma_das_cadastradas(faq_real, id_):
    cadastradas = respostas_do(faq_real, id_)
    texto = next(e.perguntas[0] for e in faq_real if e.id == id_)
    random.seed(11)
    for _ in range(50):
        achado = buscar(texto, faq_real, limiar=85, margem=3)
        assert achado.resposta in cadastradas


def test_sorteio_usa_todas_as_respostas_do_tema(faq_real):
    random.seed(3)
    obtidas = {buscar("oi", faq_real, limiar=85, margem=3).resposta for _ in range(200)}
    assert obtidas == set(respostas_do(faq_real, "saudacao"))


@pytest.mark.parametrize("texto,id_", [
    ("Oie!", "saudacao"),
    ("E aí?", "saudacao"),
    ("bom dia", "saudacao"),
    ("Brigadão!", "agradecimento"),
    ("valeu", "agradecimento"),
    ("Tchau!", "despedida"),
    ("flw", "despedida"),
    ("Até mais", "despedida"),
])
def test_formas_comuns_de_escrever_caem_no_tema_certo(faq_real, texto, id_):
    achado = buscar(texto, faq_real, limiar=85, margem=3)
    assert achado is not None and achado.id == id_


def test_palavra_sobrando_dos_dois_lados_nao_casa():
    item = entrada("prazo", ["qual o prazo de entrega"])
    assert buscar("prazo de entrega", [item], limiar=85, margem=3) is None
    assert buscar("qual o prazo de entrega", [item], limiar=85, margem=3).id == "prazo"


def test_oi_com_pergunta_de_prazo_nao_casa_saudacao(faq_real):
    # Mesmo com o tema de prazo completo na FAQ, a saudação não pode absorver a pergunta.
    prazo = entrada("prazo_entrega", ["qual o prazo de entrega"])
    assert buscar("oi, qual o prazo de entrega?", faq_real + [prazo], limiar=85, margem=3) is None


@pytest.mark.parametrize("id_", TEMAS_LOJA)
def test_tema_existe_no_yaml(id_):
    assert id_ in {item["id"] for item in itens_do_yaml()}


@pytest.mark.parametrize("id_", TEMAS_LOJA)
def test_cada_pergunta_do_tema_casa_com_o_proprio_tema(id_):
    faq = faq_completa()
    item = next(i for i in itens_do_yaml() if i["id"] == id_)
    for pergunta in item["perguntas"]:
        achado = buscar(pergunta, faq, limiar=85, margem=3)
        assert achado is not None, f"'{pergunta}' não casou com nenhum tema"
        assert achado.id == id_, f"'{pergunta}' casou com '{achado.id}', não com '{id_}'"


@pytest.mark.parametrize("consulta", [
    "quero um orcamento",
    "quanto custa uma peca personalizada",
    "quero encomendar uma peca",
    "voces fazem peca personalizada",
    "como envio o modelo 3d",
])
def test_encomenda_ou_orcamento_nao_casa_com_produto_pronto(consulta):
    achado = buscar(consulta, faq_completa(), limiar=85, margem=3)
    assert achado is None or achado.id not in TEMAS_PRONTO


@pytest.mark.parametrize("consulta", [
    "quero trocar um produto",
    "qual o prazo de envio",
    "quais cores tem",
    "quero devolver um produto",
    "desisti da compra",
])
def test_produto_pronto_nao_casa_com_encomenda(consulta):
    achado = buscar(consulta, faq_completa(), limiar=85, margem=3)
    assert achado is None or achado.id not in TEMAS_ENCOMENDA


def test_devolver_personalizado_em_perfeito_estado_nao_afirma_aceite(faq_real):
    achado = buscar("posso devolver a peca personalizada em perfeito estado", faq_real,
                    limiar=85, margem=3)
    assert achado is not None and achado.id == "devolucao_personalizado"
    assert "não aceita devolução" in achado.resposta
    assert "é aceita" not in achado.resposta and "aceitamos" not in achado.resposta.lower()


def test_peca_personalizada_com_defeito_remete_a_regra_de_defeito(faq_real):
    achado = buscar("a peca personalizada chegou com defeito", faq_real, limiar=85, margem=3)
    assert achado is not None and achado.id == "peca_danificada"
    assert "90 dias" in achado.resposta
    assert "WhatsApp" in achado.resposta


@pytest.mark.parametrize("id_", TEMAS_JURIDICO)
def test_itens_juridicos_tem_comentario_de_confirmacao(id_):
    assert COMENTARIO_JURIDICO in comentarios_acima(id_)


def test_peca_danificada_tem_comentario_do_prazo_de_90_dias():
    assert COMENTARIO_JURIDICO_90_DIAS in comentarios_acima("peca_danificada")


@pytest.mark.parametrize("id_,trecho", PENDENTES.items())
def test_pendentes_tem_comentario_com_o_que_falta(id_, trecho):
    comentarios = comentarios_acima(id_)
    assert any(c.startswith("# TODO: defina para a sua loja") and trecho in c for c in comentarios), comentarios


def test_respostas_ativas_sem_placeholder_nem_dados_sensiveis():
    for item in itens_do_yaml():
        if item["id"] in TEMAS_SOCIAIS:
            continue
        textos = [item["resposta"]] if "resposta" in item else item["respostas"]
        for texto in textos:
            assert "[PREENCHER" not in texto, item["id"]
            assert "R$" not in texto, item["id"]
            assert not re.search(r"\d{5,}|\d{3}\.\d{3}", texto), item["id"]


def test_respostas_ativas_tem_no_maximo_4_frases_e_sem_exclamacao():
    for item in itens_do_yaml():
        if item["id"] in TEMAS_SOCIAIS:
            continue
        texto = item["resposta"]
        assert "!" not in texto and "?" not in texto, item["id"]
        frases = re.split(r"(?<=[.])\s+", texto.strip())
        assert len(frases) <= 4, item["id"]


def test_respostas_nao_pedem_arquivo_ao_agente():
    # Se a resposta fala em enviar arquivo, foto, imagem ou modelo, deve direcionar ao WhatsApp.
    for item in itens_do_yaml():
        if item["id"] in TEMAS_SOCIAIS:
            continue
        texto = item["resposta"]
        if re.search(r"\b(envi\w*|mand\w*|anex\w*)\b", texto, re.IGNORECASE) and \
                re.search(r"arquivo|foto|imagem|vídeo|modelo", texto, re.IGNORECASE):
            assert "WhatsApp" in texto and "atendimento humano" in texto, item["id"]


@pytest.mark.parametrize("consulta,id_", [
    ("aceita cartao de credito", "pagamento"),
    ("tem parcelamento", "parcelamento"),
    ("em quantas vezes posso pagar", "parcelamento"),
])
def test_pagamento_e_parcelamento_roteiam_para_o_tema_certo(faq_real, consulta, id_):
    achado = buscar(consulta, faq_real, limiar=85, margem=3)
    assert achado is not None and achado.id == id_


def test_pagamento_informa_cartao_de_credito_e_nao_nega_parcelamento(faq_real):
    achado = buscar("quais as formas de pagamento", faq_real, limiar=85, margem=3)
    assert achado.id == "pagamento"
    assert "cartão de crédito" in achado.resposta
    assert "não há parcelamento" not in achado.resposta


def test_conhecimento_nao_cita_dropshipping():
    for nome in os.listdir(config.PASTA_CONHECIMENTO):
        with open(os.path.join(config.PASTA_CONHECIMENTO, nome), encoding="utf-8") as f:
            assert "dropship" not in f.read().lower(), nome
