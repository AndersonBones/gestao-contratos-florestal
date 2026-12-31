#!/usr/bin/env bash
# Instala (ou atualiza) o Portal de Campo num Ubuntu 24.04 (Oracle Cloud ARM ou
# qualquer VPS). Rodar no servidor, como root, com o pacote do empacotar.py:
#
#     sudo bash instalar.sh portal_AAAAMMDD_HHMM.tar.gz
#
# Primeira vez: instala Postgres, Caddy (HTTPS automático do Let's Encrypt) e
# Python; cria o banco, as chaves (/etc/portal.env) e o serviço. Nas próximas,
# só troca o código, migra e reinicia — banco, fotos e chaves ficam.
#
# Endereço: sem DOMINIO, usa <ip-público>.sslip.io (não precisa comprar
# domínio). Com domínio próprio: sudo DOMINIO=portal.exemplo.com.br bash instalar.sh ...
set -euo pipefail

PACOTE="${1:?Informe o pacote: sudo bash instalar.sh portal_AAAAMMDD_HHMM.tar.gz}"
[ "$(id -u)" = 0 ] || { echo "Rode com sudo."; exit 1; }
[ -f "$PACOTE" ] || { echo "Pacote não encontrado: $PACOTE"; exit 1; }
PACOTE="$(readlink -f "$PACOTE")"
cd /tmp   # o psql (usuário postgres) reclama se a pasta atual for a do root

BASE=/opt/portal
DADOS=/var/lib/portal
BACKUP=/var/backups/portal
ENV=/etc/portal.env
USUARIO=portal

passo() { echo; echo "==> $*"; }

# ── 1. Pacotes do sistema (só falta o que não tem) ──────────────────────────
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
    DOMINIO="$(echo "$IP" | tr . -).sslip.io"
  fi
  SENHA_BANCO="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
  SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
  TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(40))')"
  [ "$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='portal'")" = 1 ] \
    || sudo -u postgres psql -qc "CREATE ROLE portal LOGIN PASSWORD '$SENHA_BANCO'"
  sudo -u postgres psql -qc "ALTER ROLE portal PASSWORD '$SENHA_BANCO'"
  [ "$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='portal'")" = 1 ] \
    || sudo -u postgres createdb -O portal portal
  umask 077
  cat > "$ENV" <<EOF
# Portal de Campo — gerado pelo instalar.sh em $(date -Iseconds). NÃO compartilhar.
ONLINE_DEBUG=0
ONLINE_SECRET_KEY=$SECRET
ONLINE_PONTE_TOKEN=$TOKEN
ONLINE_ALLOWED_HOSTS=$DOMINIO
ONLINE_CSRF_ORIGINS=https://$DOMINIO
ONLINE_DATABASE_URL=postgres://portal:$SENHA_BANCO@127.0.0.1:5432/portal
ONLINE_MEDIA_ROOT=$DADOS/media
HOME=$DADOS
EOF
  umask 022
  chown root:"$USUARIO" "$ENV"
  chmod 640 "$ENV"
  PRIMEIRA=1
else
  PRIMEIRA=0
fi
DOMINIO="$(sed -n 's/^ONLINE_ALLOWED_HOSTS=//p' "$ENV" | cut -d, -f1)"

# ── 4. Código novo numa pasta nova (a anterior fica para voltar) ────────────
passo "Código"
VERSAO="$BASE/versoes/$(date +%Y%m%d_%H%M%S)"
mkdir -p "$VERSAO"
tar -xzf "$PACOTE" -C "$VERSAO"
chown -R root:root "$VERSAO"

passo "Bibliotecas Python (a primeira vez demora alguns minutos)"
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

# ── 5. Serviço do Portal (gunicorn) ─────────────────────────────────────────
passo "Serviço"
# 1 processo com 4 threads: os modelos da leitura (ticket e placa) carregam uma
# vez só (~600 MB no pico). Timeout alto: a leitura do ticket leva 10–30 s.
cat > /etc/systemd/system/portal.service <<EOF
[Unit]
Description=Portal de Campo (Django + gunicorn)
After=network.target postgresql.service

[Service]
User=$USUARIO
Group=$USUARIO
WorkingDirectory=$BASE/atual
EnvironmentFile=$ENV
ExecStart=$BASE/venv/bin/gunicorn servidor.wsgi --bind 127.0.0.1:8000 --workers 1 --threads 4 --timeout 180 --access-logfile -
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q portal
systemctl restart portal

# ── 6. HTTPS (Caddy pede e renova o certificado sozinho) ─────────────────────
# Um arquivo por site em /etc/caddy/sites/ e o Caddyfile só importa: a mesma
# máquina pode ter o Portal do Fornecedor (portal_fornecedor/deploy), e
# reescrever o Caddyfile inteiro aqui derrubaria o endereço dele.
mkdir -p /etc/caddy/sites
grep -q '^import /etc/caddy/sites/\*.caddy' /etc/caddy/Caddyfile 2>/dev/null \
  || echo 'import /etc/caddy/sites/*.caddy' > /etc/caddy/Caddyfile
cat > /etc/caddy/sites/portal-campo.caddy <<EOF
$DOMINIO {
	encode gzip
	reverse_proxy 127.0.0.1:8000
}
EOF
caddy validate --config /etc/caddy/Caddyfile >/dev/null
systemctl enable -q caddy
systemctl reload caddy 2>/dev/null || systemctl restart caddy

# ── 7. Firewall da imagem da Oracle (o Ubuntu dela só libera a porta 22) ───
if ! iptables -C INPUT -p tcp -m multiport --dports 80,443 -m conntrack --ctstate NEW -j ACCEPT 2>/dev/null; then
  iptables -I INPUT 1 -p tcp -m multiport --dports 80,443 -m conntrack --ctstate NEW -j ACCEPT
  command -v netfilter-persistent >/dev/null && netfilter-persistent save >/dev/null 2>&1 || true
fi

# ── 8. Backup diário (banco + fotos, 14 dias) ───────────────────────────────
cat > /etc/cron.daily/portal-backup <<EOF
#!/bin/sh
# Backup diário do Portal: banco (pg_dump) e fotos/PDFs. Guarda 14 dias.
set -e
D=\$(date +%Y%m%d)
sudo -u postgres pg_dump -Fc portal > $BACKUP/banco_\$D.dump
tar -czf $BACKUP/arquivos_\$D.tar.gz -C $DADOS media
find $BACKUP -type f -mtime +14 -delete
EOF
chmod 755 /etc/cron.daily/portal-backup

# Mantém as 3 últimas versões do código
ls -1dt "$BASE"/versoes/* | tail -n +4 | xargs -r rm -rf

# ── 9. Conferência ──────────────────────────────────────────────────────────
passo "Conferindo"
for i in $(seq 1 20); do
  curl -fsS -o /dev/null http://127.0.0.1:8000/entrar/ -H "Host: $DOMINIO" -H "X-Forwarded-Proto: https" && break
  sleep 1
done
curl -fsS -o /dev/null http://127.0.0.1:8000/entrar/ -H "Host: $DOMINIO" -H "X-Forwarded-Proto: https" \
  && echo "Portal respondendo." || { echo "O Portal não respondeu. Veja: journalctl -u portal -n 50"; exit 1; }

echo
echo "Pronto: https://$DOMINIO/"
echo "(o certificado HTTPS sai no primeiro acesso; pode levar até 1 minuto)"
if [ "$PRIMEIRA" = 1 ]; then
  echo
  echo "Próximos passos:"
  echo "  1. Criar o administrador:"
  echo "     sudo -u $USUARIO env \$(sudo grep -v '^#' $ENV | xargs) $BASE/venv/bin/python $BASE/atual/manage.py criar_admin SEU_LOGIN --nome \"Seu Nome\""
  echo "  2. Chave da ponte (vai no desktop, BIOMASSA_ONLINE_TOKEN):"
  echo "     sudo grep PONTE_TOKEN $ENV"
fi
