"""Montagem de dados para os testes das três apps."""
from django.contrib.auth import get_user_model

from acessos.models import Perfil

from .ponte import gravar_retrato


def talhao(codigo, bloqueado=False, saldo=None, status="TRANSPORTANDO", **extra):
    d = {"talhao": codigo, "status": status, "bloqueado": bloqueado,
         "saldo_ate_bloqueio_m3": saldo, "limite_transporte_efetivo": 90 if saldo is not None else None,
         "area_ha": 10.0, "volume_m3": 1000.0, "transportado_m3": 400.0, "saldo_m3": 600.0,
         "pct_transportado": 40.0, "entregue_m3": 400.0, "faturado_entregue_m3": 380.0,
         "diferenca_medicao_m3": 20.0, "conversao": 2.5}
    d.update(extra)
    return d


def carga(id_sgf, talhao_sgf, jur_id=10, nota=None, volume=100.0, placa="ABC1D23"):
    nota = nota or str(5000 + id_sgf)
    return {"id_sgf": id_sgf, "jur_id": jur_id, "talhao_sgf": talhao_sgf,
            "romaneio_sap": f"10008{id_sgf:05d}", "data_carregamento": "2026-11-10T08:30:00-04:00",
            "placa": placa, "transportadora": "FS FLORESTAL S.A", "volume_sgf_m3": volume,
            "volume_nf_m3": volume,
            "notas": [{"nota": nota, "data_nf": "2026-11-10", "tipo": "FS",
                       "cliente": "FS INDUSTRIA", "volume_m3": volume, "peso_nf_t": None,
                       "status": "EM_ABERTO"}]}


def retrato(talhoes=None, cargas=None, jur_id=10, nome="AUTOMETAL III", outras=()):
    talhoes = talhoes if talhoes is not None else [talhao("049", saldo=500.0), talhao("050", saldo=50.0),
                                                   talhao("053", bloqueado=True, saldo=-10.0)]
    fazendas = [{"jur_id": jur_id, "numero_jur": "M0004 V", "fazenda": nome, "projeto_sgf": "AUT3",
                 "totais": {}, "talhoes": talhoes}, *outras]
    return {"versao": 1, "gerado_em": "2026-11-14T10:00:00-04:00",
            "colheita": {"resumo": {}, "por_status": [], "fazendas": fazendas},
            "cargas": cargas if cargas is not None else [carga(1, "049"), carga(2, "050")]}


def montar(**kw):
    return gravar_retrato(retrato(**kw))


def usuario(login, papel, fazendas=(), todas=False, ativo=True, abas=None):
    """Operador sem `abas` recebe as do padrão (Apontamento escrita, Meus
    apontamentos leitura)."""
    from acessos.models import ABAS_PADRAO_OPERADOR
    from operacao.models import Fazenda
    u = get_user_model().objects.create_user(login, password="senha-forte-123", first_name=login.title(),
                                             is_active=ativo)
    if abas is None:
        abas = ABAS_PADRAO_OPERADOR if papel == Perfil.OPERADOR else {}
    p = Perfil.objects.create(usuario=u, papel=papel, todas_fazendas=todas, abas=dict(abas))
    p.fazendas.set(Fazenda.objects.filter(jur_id__in=fazendas))
    return u
