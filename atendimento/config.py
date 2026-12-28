"""Configurações do atendimento, lidas de variáveis de ambiente.

Os valores padrão valem quando a variável não existe.
Segredos (chaves de API) nunca ficam aqui: vêm do ambiente.
"""

import os

# Nota de confiança mínima (0 a 100) para a FAQ responder sem IA.
FAQ_LIMIAR = int(os.environ.get("FAQ_LIMIAR", "85"))

# Diferença mínima de nota entre a melhor e a segunda opção da FAQ.
# Se for menor, a pergunta é considerada ambígua e vai para o Claude.
FAQ_MARGEM = int(os.environ.get("FAQ_MARGEM", "3"))

# Caminho do arquivo de respostas prontas, relativo a esta pasta.
PASTA_CONHECIMENTO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "conhecimento")
FAQ_ARQUIVO = os.path.join(PASTA_CONHECIMENTO, "faq.yaml")

# Identidade da loja, usada nas instruções do sistema e na mensagem de indisponível.
NOME_LOJA = os.environ.get("NOME_LOJA", "[NOME DA LOJA]")
CONTATO_HUMANO = os.environ.get("CONTATO_HUMANO", "[CONTATO]")

# Camada Claude (chamada à API só quando a FAQ não responde).
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")
CLAUDE_MAX_TOKENS = int(os.environ.get("CLAUDE_MAX_TOKENS", "300"))
CLAUDE_TIMEOUT = float(os.environ.get("CLAUDE_TIMEOUT", "30"))
# Novas tentativas do SDK em erro temporário (429, 5xx, rede).
CLAUDE_TENTATIVAS = int(os.environ.get("CLAUDE_TENTATIVAS", "1"))
# Quantas mensagens recentes da conversa são enviadas (nunca o histórico inteiro).
CLAUDE_MENSAGENS_HISTORICO = 4
# Quantos trechos da loja são enviados junto com a pergunta.
CLAUDE_TRECHOS = 3
INSTRUCOES_ARQUIVO = os.path.join(PASTA_CONHECIMENTO, "instrucoes_sistema.txt")

# API HTTP (etapa 4). A chave vem do ambiente (/etc/agente-ia.env em produção).
AGENTE_KEY = os.environ.get("AGENTE_KEY", "")
FILA_MAXIMA = int(os.environ.get("FILA_MAXIMA", "5"))  # perguntas aguardando; cheia -> 429
RESULTADO_EXPIRA_SEGUNDOS = int(os.environ.get("RESULTADO_EXPIRA_SEGUNDOS", "1800"))

# Dados gerados em execução: banco de registros e perguntas escaladas.
PASTA_DADOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dados")
BANCO_ARQUIVO = os.path.join(PASTA_DADOS, "atendimento.db")
PERGUNTAS_ESCALADAS_ARQUIVO = os.path.join(PASTA_DADOS, "perguntas_escaladas.jsonl")

# Limites e custo da camada Claude.
LIMITE_DIARIO_CLAUDE = int(os.environ.get("LIMITE_DIARIO_CLAUDE", "10"))  # por usuário, por dia
ORCAMENTO_MENSAL_USD = float(os.environ.get("ORCAMENTO_MENSAL_USD", "5"))
# Preços por milhão de tokens (Haiku 5.5, prompts de até 100 mil tokens).
PRECO_ENTRADA_USD_POR_MTOK = float(os.environ.get("PRECO_ENTRADA_USD_POR_MTOK", "0.10"))
PRECO_SAIDA_USD_POR_MTOK = float(os.environ.get("PRECO_SAIDA_USD_POR_MTOK", "0.50"))
