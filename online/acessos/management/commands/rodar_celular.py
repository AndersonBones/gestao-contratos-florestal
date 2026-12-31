"""
Servidor de TESTE para abrir o Portal de Campo no celular, na rede local:

    python manage.py rodar_celular            (porta 8891)
    python manage.py rodar_celular --porta 8443

A 8891 para não brigar com o runserver de sempre (127.0.0.1:8890), que segue
sendo o da ponte do desktop: os dois usam o mesmo online.db.

O que ele faz, e por quê:
- escuta em todas as interfaces (0.0.0.0), não só em 127.0.0.1;
- aceita os IPs desta máquina na rede local como host (ALLOWED_HOSTS só
  nesta execução — o settings.py não muda);
- serve em HTTPS com um certificado autoassinado: câmera (foto da placa,
  leitor do DANFE) e GPS só funcionam em HTTPS no celular. O certificado é
  gerado uma vez com o openssl (o do Git serve) em online/.cert/ e refeito
  quando o IP da máquina muda. O celular avisa "conexão não particular":
  toque em Avançado → Continuar.

Recarrega sozinho quando um .py ou template muda (como o runserver): sem
isso o celular continuava vendo a versão antiga até alguém reiniciar.

Só com ONLINE_DEBUG=1 (o padrão em desenvolvimento). Não é servidor de
produção: um processo, sem gunicorn, para testar.
"""
import shutil
import socket
import ssl
import subprocess
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

from django.conf import settings
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application
from django.utils import autoreload


class _Servidor(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class _Requisicao(WSGIRequestHandler):
    def get_environ(self):
        env = super().get_environ()
        env["HTTPS"] = "on"          # wsgi.url_scheme = https → request.is_secure()
        return env

    def log_message(self, fmt, *args):
        print(f"{self.client_address[0]} · {fmt % args}")


def _ips_locais():
    ips = set()
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    # O IP da interface que sai para a rede (sem mandar nada: UDP não conecta).
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def _openssl():
    achado = shutil.which("openssl")
    if achado:
        return achado
    git = shutil.which("git")
    if git:
        raiz = Path(git).resolve().parent.parent
        for p in (raiz / "mingw64" / "bin" / "openssl.exe", raiz / "usr" / "bin" / "openssl.exe"):
            if p.exists():
                return str(p)
    return None


def _certificado(pasta, ips):
    """(cert, chave) autoassinados para estes IPs; refaz se os IPs mudaram."""
    pasta.mkdir(exist_ok=True)
    cert, chave, marca = pasta / "cert.pem", pasta / "chave.pem", pasta / "ips.txt"
    alvo = ",".join(ips)
    if cert.exists() and chave.exists() and marca.exists() and marca.read_text() == alvo:
        return cert, chave
    openssl = _openssl()
    if not openssl:
        raise CommandError("openssl não encontrado (vem com o Git para Windows). Instale o Git ou "
                           "coloque o openssl no PATH.")
    san = ",".join(["DNS:localhost", "IP:127.0.0.1", *(f"IP:{ip}" for ip in ips)])
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365",
                    "-keyout", str(chave), "-out", str(cert),
                    "-subj", "/CN=Portal de Campo (teste local)", "-addext", f"subjectAltName={san}"],
                   check=True, capture_output=True)
    marca.write_text(alvo)
    return cert, chave


class Command(BaseCommand):
    help = "Portal de Campo em HTTPS na rede local, para testar no celular (só em desenvolvimento)."

    def add_arguments(self, parser):
        parser.add_argument("--porta", type=int, default=8891)

    def handle(self, *args, porta, **opts):
        if not settings.DEBUG:
            raise CommandError("Só para teste: rode com ONLINE_DEBUG=1.")
        autoreload.run_with_reloader(self._servir, porta=porta)

    def _servir(self, porta):
        ips = _ips_locais()
        if not ips:
            raise CommandError("Não achei o IP desta máquina na rede local.")
        settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, *ips]
        cert, chave = _certificado(Path(settings.BASE_DIR) / ".cert", ips)

        servidor = _Servidor(("0.0.0.0", porta), _Requisicao)
        servidor.set_app(StaticFilesHandler(get_wsgi_application()))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(cert), str(chave))
        servidor.socket = ctx.wrap_socket(servidor.socket, server_side=True)

        self.stdout.write("Portal de Campo para o celular (mesma rede Wi-Fi):")
        for ip in ips:
            self.stdout.write(f"  https://{ip}:{porta}/")
        self.stdout.write("No celular: o aviso de certificado é esperado (toque em Avançado e depois em Continuar).\n"
                          "Se não abrir, libere a porta no Firewall do Windows. Ctrl+C para parar.")
        try:
            servidor.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            servidor.server_close()
