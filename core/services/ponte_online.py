"""
Ponte entre o app desktop e a aplicação online (online/ no repositório).

A base do desktop fica na rede da empresa e não é alcançável pela internet,
então a aplicação online nunca busca nada aqui: é o desktop que ENVIA e BUSCA,
por HTTPS, com uma chave secreta no cabeçalho. As duas conexões saem da rede,
como um navegador abrindo um site.

  desktop ── POST /api/ponte/retrato ──────────────► online
             (Operação de Colheita + cargas do SGF com as notas)
  desktop ◄─ GET  /api/ponte/apontamentos?depois_de ─ online
             (talhão confirmado/corrigido na fazenda e a decisão do supervisor)
  desktop ◄─ GET  /api/ponte/operacao?depois_de ───── online
             (colhido, arrastado, estoque, status e bloqueio do talhão editados
              no campo, e talhão novo criado no Portal)
  desktop ◄─ GET  /api/ponte/fazendas?depois_de ───── online
             (bloqueio de transporte padrão da fazenda)

Dono de cada dado do inventário (10/12/2026): o que muda com a operação é
do Portal (status, colhido, arrastado, estoque e os bloqueios de transporte);
o que é fixo (código do talhão, área e m³/ha) é do desktop. O Portal também
cria talhão novo — o desktop o cria aqui e, daí em diante, área e m³/ha são
daqui.
  desktop ◄─ GET  /api/ponte/tickets?depois_de ────── online
             (ticket de descarga das notas de cliente, lançado pela transportadora)

Ordem em sincronizar(): primeiro busca (o talhão aprovado e o ticket mudam o
cálculo), depois publica o retrato já com eles — e o status TICKET da nota
volta ao Portal.

Configuração (a primeira que existir):
  - variáveis BIOMASSA_ONLINE_URL e BIOMASSA_ONLINE_TOKEN;
  - ponte_online.json na pasta da base da rede: {"url": "...", "token": "..."}
    (vale para todas as máquinas).
Sem URL a ponte fica desligada.
"""
import gzip
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

logger = logging.getLogger(__name__)

VERSAO_RETRATO = 1
_TIMEOUT_S = 60


class PonteDesligada(Exception):
    pass


class FalhaPonte(Exception):
    def __init__(self, mensagem, status=None):
        super().__init__(mensagem)
        self.status = status   # código HTTP, quando a aplicação online respondeu


# Endereço do Portal de Campo quando nem a variável nem o ponte_online.json
# (no F:) respondem. É público (o mesmo link que o operador abre no celular);
# a CHAVE da ponte nunca fica no código. 09/12/2026: "deve poder acessar sem
# ter acesso ao F:" — quem não tem o F: (ou está sem VPN) também abre o Portal.
URL_PORTAL_PADRAO = "https://64-181-174-224.sslip.io"


def _arquivo_url_local():
    """Último endereço lido do ponte_online.json, guardado NESTA máquina."""
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Biomassa" / "portal_campo_url.txt"


def url_online(sem_rede=False):
    """Endereço da aplicação online (sem a chave), para o link do desktop.
    Ordem: variável BIOMASSA_ONLINE_URL → ponte_online.json na pasta da base
    (pulado com `sem_rede`: sem VPN, abrir o F: só esperaria o tempo limite)
    → o último lido nesta máquina → URL_PORTAL_PADRAO. Nunca None."""
    url = os.environ.get("BIOMASSA_ONLINE_URL", "").strip()
    if url:
        return url.rstrip("/")
    local = _arquivo_url_local()
    if not sem_rede:
        base = settings.DATABASES.get("rede", settings.DATABASES["default"])["NAME"]
        arq = Path(str(base)).parent / "ponte_online.json"
        try:
            url = (json.loads(arq.read_text(encoding="utf-8")).get("url") or "").strip().rstrip("/")
        except (OSError, ValueError, AttributeError):
            url = ""
        if url:
            try:
                if not local.is_file() or local.read_text(encoding="utf-8").strip() != url:
                    local.parent.mkdir(parents=True, exist_ok=True)
                    local.write_text(url, encoding="utf-8")
            except OSError:
                pass
            return url
    try:
        url = local.read_text(encoding="utf-8").strip().rstrip("/")
    except OSError:
        url = ""
    return url or URL_PORTAL_PADRAO


def configuracao():
    """{"url", "token"} da aplicação online; levanta PonteDesligada sem URL."""
    url = os.environ.get("BIOMASSA_ONLINE_URL", "").strip()
    token = os.environ.get("BIOMASSA_ONLINE_TOKEN", "").strip()
    if not url:
        base = settings.DATABASES.get("rede", settings.DATABASES["default"])["NAME"]
        arq = Path(str(base)).parent / "ponte_online.json"
        if arq.exists():
            try:
                cfg = json.loads(arq.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise FalhaPonte(f"ponte_online.json inválido: {e}")
            url, token = (cfg.get("url") or "").strip(), (cfg.get("token") or "").strip()
    if not url:
        raise PonteDesligada("Aplicação online não configurada (BIOMASSA_ONLINE_URL).")
    if not token:
        raise FalhaPonte("Falta a chave da aplicação online (BIOMASSA_ONLINE_TOKEN).")
    return {"url": url.rstrip("/"), "token": token}


def _json_padrao(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    raise TypeError(f"{type(v).__name__} não é serializável")


_tls = None


def contexto_tls():
    """Certificados do certifi, não só o repositório do Windows: em 22/11/2026
    o urllib com o repositório do Windows recusou ("certificate has expired") os
    certificados da geração nova do Let's Encrypt (YE1/YE2), que é o que a
    hospedagem da aplicação online vai emitir. Sem certifi, o padrão."""
    global _tls
    if _tls is None:
        import ssl
        try:
            import certifi
            _tls = ssl.create_default_context(cafile=certifi.where())
        except (ImportError, OSError):
            _tls = ssl.create_default_context()
    return _tls


def _chamar(metodo, caminho, corpo=None, cfg=None):
    cfg = cfg or configuracao()
    cab = {"Authorization": f"Bearer {cfg['token']}", "Accept": "application/json"}
    dados = None
    if corpo is not None:
        dados = gzip.compress(json.dumps(corpo, default=_json_padrao).encode("utf-8"))
        cab.update({"Content-Type": "application/json", "Content-Encoding": "gzip"})
    req = urllib.request.Request(cfg["url"] + caminho, data=dados, headers=cab, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S, context=contexto_tls()) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raise FalhaPonte(f"{metodo} {caminho}: HTTP {e.code} {e.read()[:300]!r}", status=e.code)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FalhaPonte(f"{metodo} {caminho}: sem conexão com a aplicação online ({e})")


# ── Envio: retrato da Operação de Colheita ───────────────────────────────────

def montar_retrato():
    """O que a aplicação online precisa, calculado aqui com a MESMA conta da
    tela do desktop:
    - colheita: dados_colheita() (dashboard, talhões, saldo e bloqueio);
    - cargas: cada romaneio do SGF das fazendas com inventário, com o talhão
      DO SGF (o que o operador vai confirmar) e as notas da ZSD033N, com o
      volume da nota em m³ (é o volume da carga: o caminhão só é medido na
      entrega)."""
    from core.models import SgfRomaneio
    from core.views.florestal import _sgf_por_projeto, dados_colheita

    sgf = _sgf_por_projeto(com_notas=True)
    colheita = dados_colheita(sgf=sgf)
    jur_do_projeto = {f["projeto_sgf"]: f["jur_id"] for f in colheita["fazendas"] if f["projeto_sgf"]}

    from core.services import viagens
    idx_viagens = viagens.indice()
    veiculos = viagens.cadastro_veiculos()
    # Fazenda do LogBio → JUR (13/12/2026): aprendido de todas as notas; a
    # viagem só casa com nota de carga da mesma fazenda (NF repetida em filiais).
    mapa_logbio = viagens.mapa_fazendas(
        idx_viagens, [(jur, n["nota"], n["data_nf"]) for codigo, jur in jur_do_projeto.items()
                      for notas in sgf.get(codigo, {}).get("notas", {}).values() for n in notas],
        [(f["jur_id"], f["fazenda"]) for f in colheita["fazendas"]])
    # Por que a nota segue em aberto (13/12/2026): a tela Notas pendentes do
    # Portal (só o Administrador) agrupa por isso — ver core/services/pendencias_nf.py.
    from core.services.pendencias_nf import pistas
    pista_da_nota = pistas([n for codigo in jur_do_projeto for notas in sgf.get(codigo, {}).get("notas", {}).values()
                            for n in notas if n["status"] in ("EM_ABERTO", "SEM_FATOR")])
    notas_do_romaneio = {}
    for codigo, jur in jur_do_projeto.items():
        for notas in sgf.get(codigo, {}).get("notas", {}).values():
            for n in notas:
                notas_do_romaneio.setdefault(n["romaneio"], []).append({
                    "nota": n["nota"], "data_nf": n["data_nf"], "tipo": n["tipo"],
                    # BP do cliente: chave com que o ticket de descarga volta
                    # (BP + nota + data, como a Medição Clientes).
                    "bp": n["bp"],
                    "cliente": n["cliente"], "volume_m3": n["medicao_nf_m3"],
                    # Volume ENTREGUE da nota em m³ (12/12/2026): chipmeter da
                    # ZCP015 (FS), Medição Clientes, ticket ou o faturado da
                    # complementar; None enquanto em aberto.
                    "entregue_m3": n.get("medicao_final_m3"),
                    # Entrada na FS (ZCP015): romaneio e filial (sem a prevista).
                    "romaneio_zcp015": n.get("romaneio_zcp015") or "",
                    "filial_entrada": (n.get("filial_fs") or "") if not n.get("filial_fs_prevista") else "",
                    # Pesagem na FS (ZCP015) da nota FS entregue: hora,
                    # transportadora, placa do caminhão e peso líquido (t).
                    "pesagem": ({"hora": n.get("hora_pesagem"), "transportadora": n.get("transportadora_zcp015"),
                                 "placa": n.get("placa_zcp015"), "peso_t": n.get("peso_liquido_t")}
                                if n.get("transportadora_zcp015") or n.get("placa_zcp015") else None),
                    # Peso da nota quando ela é vendida em tonelada: o ticket
                    # compara o peso lido com ele (> 20% pede o "Conferi").
                    "peso_nf_t": n.get("quantidade_nf") if n.get("unidade_nf") == "TO" else None,
                    # O que o ticket de descarga pede: medição (M3) ou peso (TO).
                    # Vem do cadastro do cliente (a NEOVIA compra em m³ mas pesa
                    # em kg); sem cadastro, a unidade do material da ZSD033N.
                    "unidade": n.get("unidade_ticket") or n.get("unidade_nf") or "",
                    "status": n["status"],
                    # Data em que a nota chegou (pesagem na ZCP015 da FS, ou na
                    # Medição Clientes) — usada para registrar o carregamento
                    # histórico no Portal de Campo.
                    "data_entrega": n["data_recebimento"],
                    # Chave de acesso da NF-e (ZSD033N, layout novo): o
                    # leitor do DANFE no Portal casa por ela, exata, e
                    # confere o CNPJ do emitente.
                    "chave": n.get("chave") or "",
                    # Viagem do LogBio (status e horários) — só para mostrar.
                    # Com o veículo do cadastro (carreta, capacidade…) desde 13/12/2026.
                    "viagem": viagens.resumo(viagens.viagem_da_nota(idx_viagens, n["nota"], n["data_nf"],
                                                                    jur, mapa_logbio), veiculos),
                    # {"motivo", "texto"} da nota em aberto; None nas outras.
                    "pista": pista_da_nota.get((n["romaneio"], n["nota"])),
                })

    from core.views.florestal import mapa_talhoes_inventario, talhao_do_inventario
    from core.services.transportadoras import bp_por_nome_sgf, transportadoras
    inventario = mapa_talhoes_inventario()
    # O SGF só traz o nome: o BP vem do vínculo marcado em Parceiros de Negócio.
    bp_transp = bp_por_nome_sgf()
    cargas = []
    for r in (SgfRomaneio.objects.filter(projeto_codigo__in=list(jur_do_projeto))
              .order_by("id_sgf")
              .values("id_sgf", "num_cem", "projeto_codigo", "talhao", "romaneio_sap", "nota_fiscal",
                      "data_emissao", "cavalo_mecanico", "transportadora", "volume")):
        notas = notas_do_romaneio.get(r["romaneio_sap"], []) if r["romaneio_sap"] else []
        vol_nf = [n["volume_m3"] for n in notas if n["volume_m3"] is not None]
        cargas.append({
            "id_sgf": r["id_sgf"], "jur_id": jur_do_projeto[r["projeto_codigo"]],
            # o código do inventário ("049"), mesmo que o SGF traga "49": é com
            # ele que o Portal marca o talhão do SGF no apontamento
            "talhao_sgf": talhao_do_inventario(inventario, jur_do_projeto[r["projeto_codigo"]], r["talhao"]),
            "romaneio_sap": r["romaneio_sap"],
            # nº do romaneio no SGF (CEM), para o relatório trazer os três romaneios
            "romaneio_sgf": str(r["num_cem"]) if r["num_cem"] else "",
            "data_carregamento": r["data_emissao"], "placa": r["cavalo_mecanico"],
            "transportadora": r["transportadora"],
            "bp_transportadora": bp_transp.get(r["transportadora"], ""),
            "volume_sgf_m3": r["volume"],
            "volume_nf_m3": round(sum(vol_nf), 3) if vol_nf else None,
            "notas": notas or ([{"nota": r["nota_fiscal"], "data_nf": None, "tipo": None,
                                 "cliente": "", "volume_m3": None, "status": None}]
                               if r["nota_fiscal"] else []),
        })
    cargas += _cargas_fora_do_sgf(notas_do_romaneio)
    # Caminhão programado (13/12/2026): os caminhões do LogBio indo para a
    # fazenda/carregando, para o Portal sugerir a placa antes do apontamento.
    return {"versao": VERSAO_RETRATO, "gerado_em": timezone.now(),
            "colheita": colheita, "cargas": cargas, "emitentes": _emitentes_fs(),
            "caminhoes": viagens.caminhoes_a_caminho(mapa_logbio, veiculos),
            # Para o cadastro de usuário Transportadora no Portal de Campo.
            "transportadoras": [{"bp": f.bp, "nome": f.nome, "ativa": f.status == "Ativo"}
                                for f in transportadoras()]}


def _cargas_fora_do_sgf(notas_do_romaneio):
    """Cargas criadas no Portal pela chave do DANFE (nota fora do SGF): voltam
    no retrato, com os dados da nota quando a ZSD033N chegar (pela chave),
    para o Portal mostrar o status delas. Uma por carga (id_sgf do Portal),
    o apontamento mais recente."""
    from core.chave_nfe import numero_da_chave
    from core.models import ApontamentoCampo, ZSD033NLancamento

    aps = {}
    for a in (ApontamentoCampo.objects.filter(avulsa=True).exclude(chave_nfe="")
              .exclude(jur_id=None).order_by("seq_online")):
        aps[a.id_sgf] = a
    if not aps:
        return []
    rom_da_chave = dict(ZSD033NLancamento.objects.filter(chave_nfe__in={a.chave_nfe for a in aps.values()})
                        .values_list("chave_nfe", "nr_romaneio"))
    cargas = []
    for a in aps.values():
        rom = rom_da_chave.get(a.chave_nfe, "")
        notas = notas_do_romaneio.get(rom, []) if rom else []
        if not notas:
            notas = [{"nota": numero_da_chave(a.chave_nfe), "data_nf": None, "tipo": None, "bp": "",
                      "cliente": "", "volume_m3": None, "status": "EM_ABERTO", "data_entrega": None,
                      "chave": a.chave_nfe}]
        vol_nf = [n["volume_m3"] for n in notas if n["volume_m3"] is not None]
        cargas.append({
            "id_sgf": a.id_sgf, "jur_id": a.jur_id, "talhao_sgf": "", "romaneio_sap": rom,
            "data_carregamento": a.apontado_em, "placa": a.placa, "transportadora": "",
            "volume_sgf_m3": None, "volume_nf_m3": round(sum(vol_nf), 3) if vol_nf else None,
            "notas": notas, "avulsa": True, "chave": a.chave_nfe,
        })
    return cargas


def _emitentes_fs():
    """CNPJs que emitem as notas da ZSD033N (pela chave): o Portal só aceita
    apontar nota fora do SGF de um deles."""
    from django.db.models.functions import Substr
    from core.models import ZSD033NLancamento
    return sorted(set(ZSD033NLancamento.objects.exclude(chave_nfe="")
                      .annotate(cnpj=Substr("chave_nfe", 7, 14))
                      .values_list("cnpj", flat=True).distinct()))


def publicar(cfg=None):
    retrato = montar_retrato()
    resp = _chamar("POST", "/api/ponte/retrato", retrato, cfg)
    return {"cargas": len(retrato["cargas"]), "resposta": resp}


# ── Busca: apontamentos feitos na fazenda ────────────────────────────────────

def _cursor():
    from django.db.models import Max
    from core.db_router import alias_escrita
    from core.models import ApontamentoCampo
    return (ApontamentoCampo.objects.using(alias_escrita())
            .aggregate(m=Max("seq_online"))["m"] or 0)


def gravar_apontamentos(lista):
    """Grava (ou atualiza) pelo id do online — buscar de novo não duplica."""
    from core.models import ApontamentoCampo
    for a in lista:
        ApontamentoCampo.objects.update_or_create(id_online=a["id"], defaults={
            "seq_online": a["seq"], "id_sgf": a["id_sgf"],
            "talhao_sgf": a.get("talhao_sgf") or "", "talhao_apontado": a["talhao_apontado"],
            "placa": a.get("placa") or "",
            "situacao": a["situacao"], "operador": a.get("operador") or "",
            "apontado_em": parse_datetime(a["apontado_em"]) if a.get("apontado_em") else None,
            "decidido_por": a.get("decidido_por") or "",
            "decidido_em": parse_datetime(a["decidido_em"]) if a.get("decidido_em") else None,
            "observacao": a.get("observacao") or "",
            # nota fora do SGF (carga criada no Portal pela chave do DANFE)
            "avulsa": bool(a.get("avulsa")), "chave_nfe": a.get("chave") or "",
            "jur_id": a.get("jur_id"),
            # caminhão programado no LogBio (13/12/2026): só aviso
            "placa_logbio": (a.get("placa_logbio") or "")[:40],
            "placa_fora_logbio": bool(a.get("placa_fora_logbio")),
        })
    return len(lista)


def buscar_apontamentos(cfg=None):
    """Traz tudo o que mudou no online depois do cursor, em páginas."""
    total = 0
    while True:
        resp = _chamar("GET", f"/api/ponte/apontamentos?depois_de={_cursor()}", cfg=cfg)
        lista = resp.get("apontamentos") or []
        total += gravar_apontamentos(lista)
        if not resp.get("tem_mais") or not lista:
            return total


# ── Busca: colhido / arrastado / estoque editados no online ──────────────────

def _cursor_operacao():
    from django.db.models import Max
    from core.db_router import alias_escrita
    from core.models import InventarioTalhao
    return (InventarioTalhao.objects.using(alias_escrita())
            .aggregate(m=Max("seq_operacao_online"))["m"] or 0)


def gravar_operacao(lista):
    """Aplica no inventário do JUR o que foi editado no online, dono de
    colhido/arrastado/estoque, desde 29/11/2026 do STATUS e desde 10/12/2026
    do bloqueio de transporte do talhão (o desktop só mostra). Status vazio
    ou desconhecido não mexe no atual; sem a chave `limite_transporte_pct`,
    o bloqueio fica como está (None = usa o padrão do JUR).
    Talhão que não existe aqui: criado se veio do Portal como `novo`;
    senão, ignorado. Devolve quantos talhões foram atualizados/criados."""
    from core.models import InventarioTalhao
    validos = {k for k, _ in InventarioTalhao.STATUS}
    n = 0
    for e in lista:
        campos = {"colhido_m3": e.get("colhido_m3"), "arrastado_m3": e.get("arrastado_m3"),
                  "estoque_m3": e.get("estoque_m3"), "seq_operacao_online": e["seq"]}
        if e.get("status") in validos:
            campos["status"] = e["status"]
        if "limite_transporte_pct" in e:
            campos["limite_transporte_pct"] = e["limite_transporte_pct"]
        feitos = InventarioTalhao.objects.filter(contrato_jur_id=e["jur_id"], talhao=e["talhao"]).update(**campos)
        if not feitos and e.get("novo"):
            feitos = _criar_talhao_do_portal(e, campos)
        n += feitos
    return n


def _criar_talhao_do_portal(e, campos):
    """Cria no inventário do JUR o talhão criado no Portal (código, área e
    m³/ha vêm de lá só desta vez) e refaz os totais do JUR, como
    core/views/florestal.py::_gravar_inventario. 1 se criou, 0 se não deu
    (JUR que não existe mais aqui, área ou volume inválidos)."""
    from django.db.models import Sum
    from core.models import ContratoJUR, InventarioTalhao
    j = ContratoJUR.objects.filter(pk=e["jur_id"]).first()
    novo = e.get("novo") or {}
    try:
        area, vol_ha = float(novo.get("area_ha")), float(novo.get("volume_m3_ha"))
    except (TypeError, ValueError):
        return 0
    if j is None or area <= 0 or vol_ha < 0:
        return 0
    InventarioTalhao.objects.create(contrato_jur=j, talhao=e["talhao"], area_ha=round(area, 4),
                                    volume_m3_ha=round(vol_ha, 4), status=campos.get("status", "EM_PE"),
                                    **{k: v for k, v in campos.items() if k != "status"})
    talhoes = list(InventarioTalhao.objects.filter(contrato_jur=j).values_list("area_ha", "volume_m3_ha"))
    j.area_hectares = round(sum(a for a, _ in talhoes), 4)
    j.volume_estimado_m3 = round(sum(a * v for a, v in talhoes), 3)
    j.save(update_fields=["area_hectares", "volume_estimado_m3", "atualizado_em"])
    return 1


def buscar_operacao(cfg=None):
    total = 0
    while True:
        resp = _chamar("GET", f"/api/ponte/operacao?depois_de={_cursor_operacao()}", cfg=cfg)
        lista = resp.get("talhoes") or []
        aplicados = gravar_operacao(lista)
        total += aplicados
        # Sem nenhum aplicado o cursor não anda (talhão que sumiu daqui):
        # para, em vez de pedir a mesma página para sempre.
        if not resp.get("tem_mais") or not lista or not aplicados:
            return total


# ── Busca: bloqueio de transporte padrão das fazendas ────────────────────────

def _cursor_fazendas():
    from django.db.models import Max
    from core.db_router import alias_escrita
    from core.models import ContratoJUR
    return (ContratoJUR.objects.using(alias_escrita())
            .aggregate(m=Max("seq_fazenda_online"))["m"] or 0)


def gravar_fazendas(lista):
    """Bloqueio de transporte padrão do JUR editado no Portal (dono desde
    10/12/2026). JUR que não existe mais aqui é ignorado."""
    from core.models import ContratoJUR
    n = 0
    for e in lista:
        n += ContratoJUR.objects.filter(pk=e["jur_id"]).update(
            limite_transporte_pct=e.get("limite_transporte_pct"), seq_fazenda_online=e["seq"])
    return n


def buscar_fazendas(cfg=None):
    total = 0
    while True:
        try:
            resp = _chamar("GET", f"/api/ponte/fazendas?depois_de={_cursor_fazendas()}", cfg=cfg)
        except FalhaPonte as e:
            if e.status == 404:   # Portal de antes de 10/12/2026: não tem a rota
                return total
            raise
        lista = resp.get("fazendas") or []
        aplicados = gravar_fazendas(lista)
        total += aplicados
        if not resp.get("tem_mais") or not lista or not aplicados:
            return total


# ── Busca: tickets de descarga das notas de cliente ──────────────────────────

def _cursor_tickets():
    from django.db.models import Max
    from core.db_router import alias_escrita
    from core.models import TicketDescarga
    return (TicketDescarga.objects.using(alias_escrita())
            .aggregate(m=Max("seq_online"))["m"] or 0)


def gravar_tickets(lista):
    """Grava (ou atualiza) pelo id do Portal — buscar de novo não duplica."""
    from core.models import TicketDescarga
    for t in lista:
        TicketDescarga.objects.update_or_create(id_online=t["id"], defaults={
            "seq_online": t["seq"], "id_sgf": t["id_sgf"], "nota": t["nota"],
            "data_nf": parse_date(t["data_nf"]) if t.get("data_nf") else None,
            "bp_cliente": t.get("bp_cliente") or "", "cliente": t.get("cliente") or "",
            "transportadora": t.get("transportadora") or "",
            "numero_ticket": t.get("numero_ticket") or "",
            "descarregado_em": parse_datetime(t["descarregado_em"]) if t.get("descarregado_em") else None,
            "peso_liquido_t": t.get("peso_liquido_t"), "volume_m3": t.get("volume_m3"),
            "observacao": t.get("observacao") or "", "lancado_por": t.get("lancado_por") or "",
            "lancado_em": parse_datetime(t["lancado_em"]) if t.get("lancado_em") else None,
        })
    return len(lista)


def buscar_tickets(cfg=None):
    total = 0
    while True:
        resp = _chamar("GET", f"/api/ponte/tickets?depois_de={_cursor_tickets()}", cfg=cfg)
        lista = resp.get("tickets") or []
        total += gravar_tickets(lista)
        if not resp.get("tem_mais") or not lista:
            return total


# ── Busca: notas de complemento carimbadas no Portal ─────────────────────────

def _cursor_complementos():
    from django.db.models import Max
    from core.db_router import alias_escrita
    from core.models import ComplementoPortal
    return (ComplementoPortal.objects.using(alias_escrita())
            .aggregate(m=Max("seq_online"))["m"] or 0)


def gravar_complementos(lista):
    """Grava (ou atualiza) pelo id do Portal — buscar de novo não duplica;
    o desfazer chega como ativo False."""
    from core.models import ComplementoPortal
    for c in lista:
        ComplementoPortal.objects.update_or_create(id_online=c["id"], defaults={
            "seq_online": c["seq"], "id_sgf": c["id_sgf"], "notas": c.get("notas") or [],
            "ativo": bool(c.get("ativo")), "marcado_por": c.get("marcado_por") or "",
            "marcado_em": parse_datetime(c["marcado_em"]) if c.get("marcado_em") else None,
        })
    return len(lista)


def buscar_complementos(cfg=None):
    total = 0
    while True:
        try:
            resp = _chamar("GET", f"/api/ponte/complementos?depois_de={_cursor_complementos()}", cfg=cfg)
        except FalhaPonte as e:
            if e.status == 404:   # Portal de antes de 12/12/2026: não tem a rota
                return total
            raise
        lista = resp.get("complementos") or []
        total += gravar_complementos(lista)
        if not resp.get("tem_mais") or not lista:
            return total


@contextmanager
def _lendo_da_copia_local():
    """O retrato lido da CÓPIA LOCAL, posta em dia antes (12/12/2026).

    O "⇅ Atualizar" é um POST e a atualização automática roda fora de
    requisição: nos dois casos o roteador manda toda leitura para o banco da
    REDE (core/db_router.py). montar_retrato() lê a base inteira — 9 s no
    disco local, mais de 5 min pelo F: na VPN; de 08/12 a 12/12 nenhum retrato
    chegou ao Portal. Aqui a cópia local recebe por linha o que a busca acabou
    de gravar (e o que outras máquinas gravaram) e o retrato é montado dela.
    Se a cópia não ficar em dia, lê da rede como antes (lento, mas certo)."""
    from core import db_sync
    from core.middleware import _contexto_requisicao
    if not settings.DUAL_DB_ATIVO:
        yield
        return
    try:
        db_sync.sincronizar_copia_local(esperar=True, motivo="escrita")
    except Exception:   # noqa: BLE001 — sem cópia nova, o retrato sai da rede
        logger.warning("Cópia local não atualizada antes do retrato: lendo da rede", exc_info=True)
    antes = getattr(_contexto_requisicao, "leitura_local_ok", False)
    _contexto_requisicao.leitura_local_ok = antes or db_sync.copia_local_em_dia()
    try:
        yield
    finally:
        _contexto_requisicao.leitura_local_ok = antes


def sincronizar():
    """Busca os apontamentos, as edições de colhido/arrastado/estoque, os
    tickets de descarga e as notas de complemento, e publica o retrato já
    com eles."""
    cfg = configuracao()
    recebidos = buscar_apontamentos(cfg)
    operacao = buscar_operacao(cfg)
    fazendas = buscar_fazendas(cfg)
    tickets = buscar_tickets(cfg)
    complementos = buscar_complementos(cfg)
    if recebidos or operacao or fazendas or tickets or complementos:
        from django.core.cache import cache
        # o talhão aprovado, os volumes do campo e os tickets mudam os relatórios
        cache.clear()
    with _lendo_da_copia_local():
        pub = publicar(cfg)
    ULTIMA.update(em=timezone.now().isoformat(), ok=True,
                  texto=f"{pub['cargas']} carga(s) enviada(s)")
    return {"apontamentos_recebidos": recebidos, "talhoes_atualizados": operacao,
            "fazendas_atualizadas": fazendas, "tickets_recebidos": tickets,
            "complementos_recebidos": complementos, "cargas_publicadas": pub["cargas"]}


# ── Atualização automática depois das bases (12/12/2026) ─────────────────────
# Pedido do usuário: ao atualizar as bases, o Portal recebe as atualizações
# sem ninguém clicar em "⇅ Atualizar". Pela tela, cada importação/remoção que
# termina bem (fila de gravação, core/services/operacoes.py::_rodar) agenda
# uma sincronização; a suíte (suite_bases.py) sincroniza uma vez no fim.
# Mesmo trabalho e mesma trava do botão; falha no Portal não estraga a
# importação — fica registrada aqui e no log.

BASES_DO_PORTAL = {"SGF", "ZSD033N", "ZCP015", "Medição Clientes"}   # o que entra no retrato
ESPERA_APOS_S = 15          # junta importações seguidas numa atualização só
ESPERA_FILA_MAX_S = 30 * 60
ESPERA_TRAVA_S = 60         # outra máquina atualizando o Portal: tenta de novo
TENTATIVAS_TRAVA = 5

# Última sincronização feita por ESTE processo (botão ou automática) — a
# Operação de Colheita mostra ao lado do frescor das bases.
ULTIMA = {}
_auto_lock = threading.Lock()
_auto = {"rodando": False, "de_novo": False}


def atualizar_portal(motivo, log=None):
    """Sincroniza agora (busca + publica), com a trava do botão. Nunca levanta:
    devolve (ok, texto). Sem Portal configurado ou sem a rede: não faz nada."""
    from core.middleware import em_modo_offline
    from core.utils_lock import OperacaoOcupada, travar

    def avisar(texto):
        if log:
            log(texto)
    if em_modo_offline():
        return False, "Portal de Campo não atualizado: o app está sem a base da rede (modo offline)."
    for n in range(1, TENTATIVAS_TRAVA + 1):
        try:
            with travar("ponte_online", f"automático ({motivo})"):
                r = sincronizar()
        except OperacaoOcupada as e:
            if n == TENTATIVAS_TRAVA:
                texto = f"Portal de Campo não atualizado: {e}"
                break
            avisar(f"Portal de Campo: outra atualização em andamento — tentando de novo em {ESPERA_TRAVA_S} s")
            time.sleep(ESPERA_TRAVA_S)
            continue
        except PonteDesligada:
            return False, "Portal de Campo não configurado (ponte_online.json): não atualizado."
        except FalhaPonte as e:
            texto = f"Portal de Campo não atualizado: {e}"
            break
        except Exception as e:   # noqa: BLE001 — a importação já terminou; o erro só é registrado
            logger.exception("Atualização automática do Portal falhou (%s)", motivo)
            texto = f"Portal de Campo não atualizado: {type(e).__name__}: {e}"
            break
        texto = (f"Portal de Campo atualizado: {r['cargas_publicadas']} carga(s) enviada(s), "
                 f"{r['apontamentos_recebidos']} apontamento(s) e {r.get('complementos_recebidos', 0)} "
                 "complemento(s) recebidos.")
        logger.info("%s (%s)", texto, motivo)
        return True, texto
    ULTIMA.update(em=timezone.now().isoformat(), ok=False, texto=texto)
    logger.warning("%s (%s)", texto, motivo)
    return False, texto


def agendar_apos_importacao(base):
    """Depois de importar/remover uma base que entra no retrato: espera um
    pouco e a fila de gravação esvaziar e atualiza o Portal, em segundo
    plano. Várias importações seguidas viram uma atualização só. Desligado
    nos testes (settings.PONTE_APOS_IMPORTACAO)."""
    if base not in BASES_DO_PORTAL or not getattr(settings, "PONTE_APOS_IMPORTACAO", True):
        return False
    with _auto_lock:
        if _auto["rodando"]:
            _auto["de_novo"] = True
            return True
        _auto.update(rodando=True, de_novo=False)
    threading.Thread(target=_rodar_apos_importacao, args=(base,), daemon=True,
                     name="portal-apos-importacao").start()
    return True


def _rodar_apos_importacao(base):
    from django.db import connections
    from core.services.operacoes import quem_grava
    try:
        while True:
            time.sleep(ESPERA_APOS_S)
            inicio = time.monotonic()
            while time.monotonic() - inicio < ESPERA_FILA_MAX_S:
                try:
                    if not quem_grava():
                        break
                except Exception:   # noqa: BLE001 — banco piscou: tenta sincronizar assim mesmo
                    break
                time.sleep(5)
            with _auto_lock:
                _auto["de_novo"] = False
            atualizar_portal(f"depois de importar {base}")
            with _auto_lock:
                if not _auto["de_novo"]:
                    return
    finally:
        with _auto_lock:
            _auto.update(rodando=False, de_novo=False)
        connections.close_all()
