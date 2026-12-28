#!/bin/bash
# Verificação automática depois que o servidor liga.

PASTA=/home/USUARIO/atendimento
SAIDA=/home/USUARIO/verificacao
LOG="$SAIDA/ultimo_boot.log"
HIST="$SAIDA/historico.log"
ERROS=0
AVISOS=0

ok()    { echo "[OK]     $1"; }
aviso() { echo "[AVISO]  $1"; AVISOS=$((AVISOS+1)); }
erro()  { echo "[ERRO]   $1"; ERROS=$((ERROS+1)); }

# Espera o sistema terminar de subir
sleep 20

{
echo "=== Verificação pós-boot: $(date '+%d/%m/%Y %H:%M:%S') ==="
echo "Servidor ligado há: $(uptime -p)"
echo

# 1. Serviço do atendimento
if systemctl is-active --quiet atendimento.service; then
  ok "Serviço atendimento.service ativo"
else
  erro "Serviço atendimento.service NÃO está ativo"
fi

# 2. API responde (tenta por até 60 segundos)
SAUDE=0
for i in $(seq 1 12); do
  if curl -s -m 3 http://127.0.0.1:8000/saude | grep -q '"ok"'; then SAUDE=1; break; fi
  sleep 5
done
if [ "$SAUDE" = "1" ]; then ok "API responde em /saude"; else erro "API não respondeu em /saude"; fi

# 3. API barra quem não tem a chave
CODIGO=$(curl -s -m 5 -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:8000/perguntas -H 'Content-Type: application/json' -d '{"texto":"oi","usuario_id":"verificacao"}')
if [ "$CODIGO" = "401" ]; then ok "API recusa pergunta sem chave (401)"; else erro "Esperado 401 sem chave, veio: $CODIGO"; fi

# 4. Permissão do arquivo de chaves
PERM=$(stat -c '%a %U:%G' /etc/agente-ia.env 2>/dev/null)
if [ "$PERM" = "600 root:root" ]; then ok "Arquivo de chaves com permissão 600 root:root"; else erro "Arquivo de chaves com permissão inesperada: $PERM"; fi

# 5. Erros graves de disco
if dmesg 2>/dev/null | grep -Eiq 'ext4-fs error|i/o error|buffer i/o'; then
  erro "dmesg mostra possível erro de disco (confira com: sudo dmesg | grep -Ei 'ext4-fs error|i/o error')"
else
  ok "Sem erros graves de disco no dmesg"
fi

# 6. Espaço em disco
USO=$(df --output=pcent / | tail -1 | tr -dc '0-9')
if [ "$USO" -ge 90 ]; then erro "Disco com ${USO}% de uso"
elif [ "$USO" -ge 85 ]; then aviso "Disco com ${USO}% de uso"
else ok "Disco com ${USO}% de uso"; fi

# 7. Banco de dados
BANCO="$PASTA/dados/atendimento.db"
if [ -f "$BANCO" ]; then
  RES=$(runuser -u USUARIO -- "$PASTA/venv/bin/python" -c "import sqlite3; c=sqlite3.connect('file:$BANCO?mode=ro', uri=True); print(c.execute('PRAGMA integrity_check').fetchone()[0])" 2>&1 | tail -1)
  if [ "$RES" = "ok" ]; then ok "Banco de dados íntegro"; else erro "Banco de dados com problema: $RES"; fi
else
  aviso "Banco de dados ainda não existe (normal se ninguém usou o atendimento)"
fi

# 8. Testes do projeto (não gastam dinheiro)
SAIDA_TESTE=$(cd "$PASTA" && runuser -u USUARIO -- ./venv/bin/python -m pytest -q 2>&1 | tail -3)
RESUMO_TESTE=$(echo "$SAIDA_TESTE" | tail -1)
if echo "$RESUMO_TESTE" | grep -q passed && ! echo "$RESUMO_TESTE" | grep -qiE 'failed|error'; then
  ok "Testes: $RESUMO_TESTE"
else
  erro "Testes com problema: $RESUMO_TESTE"
fi

# 9. Ollama
if systemctl is-active --quiet ollama.service; then ok "Ollama ativo"; else aviso "Ollama não está ativo"; fi

# 10. Internet
if ping -c 2 -W 3 google.com > /dev/null 2>&1; then ok "Internet e DNS funcionando"; else erro "Sem internet ou DNS"; fi

# 11. WiFi deve ficar desligado
WIFI=$(cat /sys/class/net/wlp7s0/operstate 2>/dev/null)
if [ "$WIFI" = "up" ]; then aviso "WiFi (wlp7s0) voltou a ficar ativo"; else ok "WiFi desligado"; fi

# 12. Temperatura do processador
TEMP=$(sensors 2>/dev/null | grep -m1 'Package id 0' | grep -oE '\+[0-9]+' | head -1 | tr -d '+')
if [ -n "$TEMP" ]; then
  if [ "$TEMP" -ge 80 ]; then aviso "Processador a ${TEMP} °C"; else ok "Processador a ${TEMP} °C"; fi
fi

# 13. Bateria
if [ -d /sys/class/power_supply/BAT0 ]; then
  ok "Bateria: $(cat /sys/class/power_supply/BAT0/capacity)% ($(cat /sys/class/power_supply/BAT0/status))"
else
  aviso "O sistema não enxerga bateria"
fi

echo
if [ "$ERROS" -gt 0 ]; then
  RESULTADO="PROBLEMAS: $ERROS erro(s) e $AVISOS aviso(s)"
elif [ "$AVISOS" -gt 0 ]; then
  RESULTADO="OK COM AVISOS: $AVISOS aviso(s)"
else
  RESULTADO="TUDO OK"
fi
echo "RESULTADO: $RESULTADO"
} > "$LOG" 2>&1

echo "$(date '+%d/%m/%Y %H:%M') - $RESULTADO" >> "$HIST"
chown USUARIO:USUARIO "$LOG" "$HIST"

# O serviço fica marcado como "failed" se houve algum erro
[ "$ERROS" -eq 0 ]
