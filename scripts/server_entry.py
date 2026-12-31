"""
Ponto de entrada do backend empacotado (PyInstaller) — invocado pelo sidecar
Rust do app desktop (src-tauri), nunca em dev (dev continua usando
manage.py normalmente).

Lê BIOMASSA_DB_PATH_LOCAL/BIOMASSA_DB_PATH_REDE/BIOMASSA_PORT/
BIOMASSA_APP_VERSION do ambiente (setados pelo processo Tauri antes de
spawnar este .exe — ver config/settings.py::DATABASES/DUAL_DB_ATIVO), roda as
migrações uma única vez por (versão do app, banco de rede) — ver
_ja_migrado_nesta_maquina — protegido por um lock de arquivo simples quando
precisa mesmo migrar (evita duas instâncias migrando o mesmo banco
compartilhado ao mesmo tempo), garante que a cópia local exista (primeira
execução da instalação — ver core/db_sync.py), e sobe o servidor. Só toca a
rede quando alguma dessas duas coisas é realmente necessária — o boot normal
(sem migração pendente, com cópia local já existente) nunca depende dela.
"""
import json
import os
import socket
import threading
import time
from pathlib import Path


def _caminho_acessivel(caminho: Path, timeout_s: float = 8.0) -> bool:
    """
    Path.exists()/mkdir sobre um caminho de rede (VPN, compartilhamento SMB)
    não tem timeout embutido — numa conexão lenta/instável pode travar por
    muito mais tempo do que vale a pena esperar (mesmo problema já corrigido
    do lado Rust, ver src-tauri/src/lib.rs — esta é a versão do lado Python,
    usada nos dois pontos em que ESTE processo genuinamente precisa tocar a
    rede: rodar `migrate` pendente e puxar a primeira cópia local). Roda a
    checagem numa thread separada e desiste depois de `timeout_s`, tratando
    "demorou demais" igual a "não achei".
    """
    resultado = {}

    def _checar():
        resultado["existe"] = caminho.exists()

    t = threading.Thread(target=_checar, daemon=True)
    t.start()
    t.join(timeout_s)
    return resultado.get("existe", False)


def _marker_path(db_path: Path) -> Path:
    # Local à máquina (nunca no compartilhamento de rede onde fica o banco) —
    # mesma convenção do CACHES FileBasedCache em config/settings.py.
    return Path(os.environ.get("LOCALAPPDATA", str(db_path.parent))) / "Biomassa" / "migrate_state.json"


def _ja_migrado_nesta_maquina(marker_path: Path, versao_atual: str, db_path_str: str) -> bool:
    """
    True se esta máquina já rodou `migrate` com sucesso para esta MESMA versão
    do app contra este MESMO caminho de banco — nesse caso não há nada de novo
    pra aplicar (as migrações vêm empacotadas com o build) e dá pra pular o
    lock + `migrate` inteiros, economizando os round-trips ao banco de rede
    que isso custaria em todo boot. Muda de versão (novo build, possivelmente
    com migrações novas) ou de caminho de banco (rede reapontada) invalida a
    marca e volta a migrar normalmente.
    """
    if not versao_atual:
        return False
    try:
        data = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return data.get("app_version") == versao_atual and data.get("db_path") == db_path_str


def _gravar_marker_migrate(marker_path: Path, versao_atual: str, db_path_str: str) -> None:
    try:
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(
            json.dumps({"app_version": versao_atual, "db_path": db_path_str}),
            encoding="utf-8",
        )
    except OSError:
        pass  # best-effort — só significa que vai migrar de novo no próximo boot


def _rodar_migrate_com_lock(
    lock_path: Path,
    marker_path: Path,
    versao_atual: str,
    db_path_str: str,
    espera_max_s: int = 60,
    lock_obsoleto_s: int = 120,
) -> None:
    """
    Guarda contra duas instâncias do app rodando `migrate` ao mesmo tempo
    contra o mesmo arquivo compartilhado (ex.: dois usuários abrindo o app
    quase simultaneamente contra um banco novo/vazio). Não é um lock
    distribuído robusto — só evita a corrida óbvia.
    """
    esperado = 0
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w") as f:
                f.write(f"host={socket.gethostname()} pid={os.getpid()} ts={time.time()}\n")
            break
        except FileExistsError:
            try:
                idade = time.time() - lock_path.stat().st_mtime
            except OSError:
                idade = 0
            if idade > lock_obsoleto_s:
                # dono anterior provavelmente crashou sem limpar o lock
                try:
                    lock_path.unlink()
                except OSError:
                    pass
                continue
            if esperado >= espera_max_s:
                # desiste de esperar; segue sem migrar de novo — o outro
                # processo provavelmente já terminou a migração (não grava o
                # marker aqui — não foi ESTE processo que confirmou o sucesso)
                return
            time.sleep(1)
            esperado += 1

    try:
        from django.core.management import call_command
        # database="rede" — a cópia local ("default") nunca roda migrate
        # sozinha, ela herda o schema via cópia de arquivo inteira (ver
        # core/db_sync.py e core/db_router.py::allow_migrate). Em dev/teste
        # (DUAL_DB_ATIVO=False) "rede" é o mesmo arquivo de sempre, sem
        # diferença de comportamento.
        call_command("migrate", database="rede", interactive=False, verbosity=1)
        _gravar_marker_migrate(marker_path, versao_atual, db_path_str)
    finally:
        try:
            lock_path.unlink()
        except OSError:
            pass


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    import django
    django.setup()

    from django.conf import settings
    from django.core.management import call_command

    # "rede" é a fonte da verdade — é nela que o migrate roda (ver
    # core/db_router.py::allow_migrate). O marker/lock de migração também
    # ficam baseados no caminho dela, não no da cópia local.
    rede_path      = Path(settings.DATABASES["rede"]["NAME"])
    rede_path_str  = str(rede_path)
    versao_atual   = os.environ.get("BIOMASSA_APP_VERSION", "")
    marker_path    = _marker_path(rede_path)
    local_path     = Path(settings.DATABASES["default"]["NAME"])

    precisa_migrar        = not _ja_migrado_nesta_maquina(marker_path, versao_atual, rede_path_str)
    # Primeira execução desta instalação: ainda não existe cópia local
    # nenhuma. Sem-op quando DUAL_DB_ATIVO é False (dev/teste/single-machine)
    # — "default" já É a rede nesse caso, não tem cópia pra puxar.
    precisa_copia_inicial = settings.DUAL_DB_ATIVO and not local_path.exists()

    # Só toca a rede quando genuinamente precisa — a grande maioria dos boots
    # (nem migração pendente, nem cópia local faltando) nunca chega aqui, e
    # portanto nunca depende da rede pra subir e servir a cópia local já
    # existente (ver core/db_sync.py). Checagem com timeout ANTES de
    # qualquer coisa que toque a rede sem proteção (mkdir, lock de migração,
    # sqlite3.connect) — sem isso, uma VPN lenta/instável trava o processo
    # inteiro sem nenhum limite, até o timeout de 90s do lado Rust estourar
    # com uma mensagem genérica que não diz o motivo real.
    # Versão nova sem rede, mas com cópia local: sobe em modo offline (somente
    # leitura, ver core/rede_status.py) em vez de recusar abrir. O marker não
    # é gravado, então o migrate e a recópia rodam no próximo boot com rede.
    # Sem cópia local nenhuma não há o que mostrar — aí a rede é obrigatória.
    if (precisa_migrar and not precisa_copia_inicial and local_path.exists()
            and not _caminho_acessivel(rede_path.parent)):
        print("[biomassa] banco de rede inacessível — subindo em modo offline com a "
              "cópia local; migrate/recópia ficam para o próximo boot com rede.", flush=True)
        precisa_migrar = False
        # A cópia antiga não tem as colunas da versão nova: sem migrá-la, as
        # telas que as usam dariam 500 mesmo offline.
        try:
            from core.db_sync import migrar_copia_local
            migrar_copia_local()
        except Exception as e:
            print(f"[biomassa] não deu para migrar a cópia local offline: {e}", flush=True)

    copia_em_segundo_plano = False

    if precisa_migrar or precisa_copia_inicial:
        if not _caminho_acessivel(rede_path.parent):
            raise RuntimeError(
                f"Não foi possível acessar a pasta do banco de rede ({rede_path.parent}) "
                "— verifique a conexão/VPN. Necessário na primeira execução desta "
                "instalação ou logo após uma atualização do app."
            )
        rede_path.parent.mkdir(parents=True, exist_ok=True)

        if precisa_migrar:
            lock_path = rede_path.with_name(rede_path.name + ".migrate.lock")
            _rodar_migrate_com_lock(lock_path, marker_path, versao_atual, rede_path_str)

        # Depois de migrar a rede, a cópia local antiga não tem o schema novo —
        # toda leitura (GET) que tocar coluna/tabela nova estouraria "no such
        # column" (500). Sem cópia nenhuma (1ª execução), não há o que mostrar:
        # espera a cópia inteira. Com cópia (atualização do app): migra a
        # cópia no disco local (segundos) e abre na hora; a cópia inteira vem
        # em segundo plano (antes, o boot esperava por ela — minutos pela VPN).
        # Se migrar a cópia falhar, volta a esperar a cópia inteira. Também
        # cobre a base de QAS copiada por cima da de PRD (a cópia inteira de
        # fundo traz os dados novos).
        from core.db_sync import migrar_copia_local, sincronizar_copia_local
        if precisa_copia_inicial:
            sincronizar_copia_local()
        elif precisa_migrar:
            try:
                migrar_copia_local()
                copia_em_segundo_plano = True
            except Exception as e:
                print(f"[biomassa] migrar a cópia local falhou ({e}) — esperando a cópia inteira", flush=True)
                sincronizar_copia_local()

    # Traz sozinho o que OUTRAS máquinas gravarem (ver core/db_sync.py) — sem
    # isso só chegava com o "Atualizar". Sem-op fora do app instalado.
    from core.db_sync import copiar_em_segundo_plano, iniciar_vigia
    iniciar_vigia()
    if copia_em_segundo_plano:
        copiar_em_segundo_plano("boot")

    porta = os.environ.get("BIOMASSA_PORT", "8765")
    call_command("runserver", f"127.0.0.1:{porta}", use_reloader=False, skip_checks=True)


if __name__ == "__main__":
    main()
