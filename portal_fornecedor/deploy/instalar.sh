#!/usr/bin/env bash
# Instala (ou atualiza) o Portal do Fornecedor num Ubuntu 24.04. Pode ser a
# MESMA máquina do Portal de Campo: serviço, banco, pasta, porta e endereço
# próprios; o Caddy atende os dois (cada site num arquivo em /etc/caddy/sites/).
#
#     sudo bash instalar.sh fornecedor_AAAAMMDD_HHMM.tar.gz
#
# Primeira vez: instala Postgres, Caddy e Python; cria o banco, as chaves
# (/etc/portal-fornecedor.env) e o serviço. Nas próximas, só troca o código,
# migra e reinicia — banco, PDFs e chaves ficam.
#
# Endereço: sem DOMINIO, usa fornecedor.<ip-público>.sslip.io (demonstração).
# Para valer: sudo DOMINIO=fornecedor.exemplo.com.br bash instalar.sh ...
set -euo pipefail

PACOTE="${1:?Informe o pacote: sudo bash instalar.sh fornecedor_AAAAMMDD_HHMM.tar.gz}"
[ "$(id -u)" = 0 ] || { echo "Rode com sudo."; exit 1; }
[ -f "$PACOTE" ] || { echo "Pacote não encontrado: $PACOTE"; exit 1; }
PACOTE="$(readlink -f "$PACOTE")"
cd /tmp

BASE=/opt/portal-fornecedor
DADOS=/var/lib/portal-fornecedor
BACKUP=/var/backups/portal-fornecedor
ENV=/etc/portal-fornecedor.env
USUARIO=portalforn
BANCO=portal_fornecedor
PORTA=8010
SERVICO=portal-fornecedor

passo() { echo; echo "==> $*"; }

# ── 1. Pacotes do sistema ────────────────────────────────────────────────────
passo "Pacotes do sistema"
export DEBIAN_FRONTEND=noninteractive
FALTA=""
for p in python3-venv postgresql caddy curl; do
  dpkg -s "$p" >/dev/null 2>&1 || FALTA="$FALTA $p"
done
if [ -n "$FALTA" ]; then
  apt-get update -q
  apt-get install -y -q $FALTA
fi

# ── 2. Usuário e pastas ──────────────────────────────────────────────────────
id "$USUARIO" >/dev/null 2>&1 || useradd --system --home-dir "$DADOS" --shell /usr/sbin/nologin "$USUARIO"
mkdir -p "$BASE/versoes" "$DADOS/media" "$BACKUP"
chown -R "$USUARIO:$USUARIO" "$DADOS"
chmod 750 "$DADOS" "$BACKUP"

# ── 3. Endereço, chaves e banco (só na primeira vez) ────────────────────────
if [ ! -f "$ENV" ]; then
  passo "Primeira instalação: endereço, chaves e banco"
  if [ -z "${DOMINIO:-}" ]; then
    IP="$(curl -fsS --max-time 10 https://api.ipify.org || curl -fsS --max-time 10 https://ifconfig.me)"
    [ -n "$IP" ] || { echo "Não achei o IP público. Rode com DOMINIO=..."; exit 1; }
    DOMINIO="fornecedor.$(echo "$IP" | tr . -).sslip.io"
  fi
  SENHA_BANCO="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
  SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
  TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(40))')"
  [ "$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='$BANCO'")" = 1 ] \
    || sudo -u postgres psql -qc "CREATE ROLE $BANCO LOGIN PASSWORD '$SENHA_BANCO'"
  sudo -u postgres psql -qc "ALTER ROLE $BANCO PASSWORD '$SENHA_BANCO'"
  [ "$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='$BANCO'")" = 1 ] \
    || sudo -u postgres createdb -O "$BANCO" "$BANCO"
  umask 077
  cat > "$ENV" <<EOF
# Portal do Fornecedor — gerado pelo instalar.sh em $(date -Iseconds). NÃO compartilhar.
PORTAL_DEBUG=0
PORTAL_SECRET_KEY=$SECRET
PORTAL_PONTE_TOKEN=$TOKEN
PORTAL_ALLOWED_HOSTS=$DOMINIO
PORTAL_CSRF_ORIGINS=https://$DOMINIO
PORTAL_URL_PUBLICA=https://$DOMINIO
PORTAL_DATABASE_URL=postgres://$BANCO:$SENHA_BANCO@127.0.0.1:5432/$BANCO
PORTAL_MEDIA_ROOT=$DADOS/media
HOME=$DADOS
# E-mail do convite (o portal manda o link ao fornecedor). Preencher e
# reiniciar o serviço; sem PORTAL_EMAIL_HOST o link aparece na tela para copiar.
#PORTAL_EMAIL_HOST=smtp.exemplo.com
#PORTAL_EMAIL_PORTA=587
#PORTAL_EMAIL_USUARIO=
#PORTAL_EMAIL_SENHA=
#PORTAL_EMAIL_REMETENTE=Portal do Fornecedor FS <portal@exemplo.com>
#PORTAL_EMAIL_RESPONDER=
EOF
  umask 022
  chown root:"$USUARIO" "$ENV"
  chmod 640 "$ENV"
  PRIMEIRA=1
else
  PRIMEIRA=0
fi
DOMINIO="$(sed -n 's/^PORTAL_ALLOWED_HOSTS=//p' "$ENV" | cut -d, -f1)"

# ── 4. Código novo numa pasta nova (a anterior fica para voltar) ────────────
passo "Código"
VERSAO="$BASE/versoes/$(date +%Y%m%d_%H%M%S)"
mkdir -p "$VERSAO"
tar -xzf "$PACOTE" -C "$VERSAO"
chown -R root:root "$VERSAO"
ls "$VERSAO"/relatorios/raizes_icp/*.c* >/dev/null 2>&1 \
  || echo "ATENÇÃO: sem as AC Raiz da ICP-Brasil no pacote — toda assinatura irá para análise manual."

passo "Bibliotecas Python"
[ -x "$BASE/venv/bin/python" ] || python3 -m venv "$BASE/venv"
"$BASE/venv/bin/pip" install -q --upgrade pip
"$BASE/venv/bin/pip" install -q -r "$VERSAO/requirements.txt"

passo "Banco (migrate) e arquivos estáticos"
rodar() { sudo -u "$USUARIO" env $(grep -v '^#' "$ENV" | xargs) "$BASE/venv/bin/python" "$VERSAO/manage.py" "$@"; }
rodar check --deploy --fail-level ERROR
rodar migrate --noinput
mkdir -p "$VERSAO/staticfiles" && chown "$USUARIO" "$VERSAO/staticfiles"
rodar collectstatic --noinput -v 0

ln -sfn "$VERSAO" "$BASE/atual"

# ── 5. Serviço (gunicorn) ────────────────────────────────────────────────────
passo "Serviço"
cat > /etc/systemd/system/$SERVICO.service <<EOF
[Unit]
Description=Portal do Fornecedor (Django + gunicorn)
After=network.target postgresql.service

[Service]
User=$USUARIO
Group=$USUARIO
WorkingDirectory=$BASE/atual
EnvironmentFile=$ENV
ExecStart=$BASE/venv/bin/gunicorn portal.wsgi --bind 127.0.0.1:$PORTA --workers 2 --threads 4 --timeout 120 --access-logfile -
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q $SERVICO
systemctl restart $SERVICO

# ── 6. HTTPS: um arquivo por site, o Caddyfile só importa ───────────────────
# O instalador antigo do Portal de Campo gravava o site direto no Caddyfile;
# ele é movido para sites/portal-campo.caddy em vez de ser apagado.
mkdir -p /etc/caddy/sites
if ! grep -q '^import /etc/caddy/sites/\*.caddy' /etc/caddy/Caddyfile 2>/dev/null; then
  if grep -q 'reverse_proxy 127.0.0.1:8000' /etc/caddy/Caddyfile 2>/dev/null; then
    cp /etc/caddy/Caddyfile /etc/caddy/sites/portal-campo.caddy
  fi
  echo 'import /etc/caddy/sites/*.caddy' > /etc/caddy/Caddyfile
fi
cat > /etc/caddy/sites/portal-fornecedor.caddy <<EOF
$DOMINIO {
	encode gzip
	request_body {
		max_size 64MB
	}
	reverse_proxy 127.0.0.1:$PORTA
}
EOF
caddy validate --config /etc/caddy/Caddyfile >/dev/null
systemctl enable -q caddy
systemctl reload caddy 2>/dev/null || systemctl restart caddy

# ── 7. Firewall da imagem da Oracle ─────────────────────────────────────────
if ! iptables -C INPUT -p tcp -m multiport --dports 80,443 -m conntrack --ctstate NEW -j ACCEPT 2>/dev/null; then
  iptables -I INPUT 1 -p tcp -m multiport --dports 80,443 -m conntrack --ctstate NEW -j ACCEPT
  command -v netfilter-persistent >/dev/null && netfilter-persistent save >/dev/null 2>&1 || true
fi

# ── 8. Backup diário (banco + PDFs publicados e assinados, 30 dias) ─────────
# A assinatura é prova: o desktop também arquiva o PDF assinado na rede da FS,
# mas o backup daqui não pode faltar. Copiar /var/backups/portal-fornecedor
# para fora da máquina é recomendado.
cat > /etc/cron.daily/$SERVICO-backup <<EOF
#!/bin/sh
set -e
D=\$(date +%Y%m%d)
sudo -u postgres pg_dump -Fc $BANCO > $BACKUP/banco_\$D.dump
tar -czf $BACKUP/arquivos_\$D.tar.gz -C $DADOS media
find $BACKUP -type f -mtime +30 -delete
EOF
chmod 755 /etc/cron.daily/$SERVICO-backup

ls -1dt "$BASE"/versoes/* | tail -n +4 | xargs -r rm -rf

# ── 9. Conferência ──────────────────────────────────────────────────────────
passo "Conferindo"
for i in $(seq 1 20); do
  curl -fsS -o /dev/null http://127.0.0.1:$PORTA/entrar/ -H "Host: $DOMINIO" -H "X-Forwarded-Proto: https" && break
  sleep 1
done
curl -fsS -o /dev/null http://127.0.0.1:$PORTA/entrar/ -H "Host: $DOMINIO" -H "X-Forwarded-Proto: https" \
  && echo "Portal do Fornecedor respondendo." || { echo "Não respondeu. Veja: journalctl -u $SERVICO -n 50"; exit 1; }

echo
echo "Pronto: https://$DOMINIO/"
if [ "$PRIMEIRA" = 1 ]; then
  echo
  echo "Próximos passos:"
  echo "  1. Criar o primeiro usuário da equipe FS:"
  echo "     sudo -u $USUARIO env \$(sudo grep -v '^#' $ENV | xargs) $BASE/venv/bin/python $BASE/atual/manage.py criar_equipe SEU_EMAIL \"Seu Nome\""
  echo "  2. Chave da ponte (vai no portal_fornecedor.json, na pasta da base da rede):"
  echo "     sudo grep PONTE_TOKEN $ENV"
fi
