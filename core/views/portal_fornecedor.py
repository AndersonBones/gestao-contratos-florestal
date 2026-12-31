"""
Portal do Fornecedor, lado do desktop: publicar o relatório do mês e
acompanhar o que o fornecedor fez lá (ver core/services/ponte_fornecedor.py e
portal_fornecedor/README.md).

Os PDFs publicados são OS MESMOS do e-mail: saem das mesmas funções
(core/views/relatorio_fornecedor.py), com o mesmo período e filtros da tela.
Se o portal tivesse um gerador próprio, o documento assinado poderia divergir
do que a pessoa conferiu na prévia.
"""
from contextlib import contextmanager

from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core.models import Fornecedor, PublicacaoPortal
from core.services import ponte_fornecedor as ponte
from core.services.relatorio_render import montar_pdf, montar_pdf_bonificacao
from core.services.relatorio_financeiro import montar_pdf_financeiro
from core.views.relatorio_fornecedor import (
    FILTROS, PERIODO, SemConteudo, _assunto_e_anexos, _corte_do_request, _filiais_fs, _params,
    _relatorio, _relatorio_bonus, _relatorio_financeiro, _usuario,
)
from core.views.romaneios import meses_de_texto

# Filtros que mudam o conteúdo do relatório de um fornecedor. O de filial vira
# o "recorte" (o mesmo mês publicado por filial); os outros só avisam.
_FILTROS_DE_CONTEUDO = [f for f in FILTROS if f not in ("busca", "filial")]


def competencia_do_request(request):
    """'AAAA-MM' do período da tela; SemConteudo se não for UM mês só."""
    p = _params(request, PERIODO)
    meses = meses_de_texto(p.get("periodo"))
    if p.get("data_inicio") or p.get("data_fim") or len(meses) != 1 or not p.get("exercicio"):
        raise SemConteudo("Para publicar no portal, escolha UM mês (e o ano) no período da tela.")
    return f"{int(p['exercicio']):04d}-{meses[0]:02d}"


def _sim(v):
    return str(v).lower() in ("1", "true", "sim", "on")


@contextmanager
def _pdf_estavel():
    """Mesmo conteúdo → mesmos bytes. Sem isto o reportlab grava data de
    criação e ID novos a cada geração, e republicar o mês sem mudança nenhuma
    criava versão nova no portal — derrubando a assinatura que o fornecedor já
    tinha dado. O portal compara pelo SHA-256 do PDF."""
    from reportlab import rl_config
    antes = rl_config.invariant
    rl_config.invariant = 1
    try:
        yield
    finally:
        rl_config.invariant = antes


def montar_documentos(fornecedor, request):
    """[(tipo, nome, pdf)], recorte e avisos — o que vai para o portal.

    `incluir_bonificacao`: "1" inclui (erro se não houver contrato com bônus),
    "auto" inclui quando há bônus apurado no período (é o que o "publicar
    todos" usa), vazio não inclui. `incluir_fbl1n` (padrão: sim — todo
    fornecedor recebe o financeiro): sem nota no período, vai sem ele e avisa.
    """
    fonte = request.data
    rel = _relatorio(fornecedor, request)
    if not rel.contratos:
        raise SemConteudo("Nenhum contrato do fornecedor no filtro/período.")
    avisos = []

    modo_bonus = str(fonte.get("incluir_bonificacao") or "").lower()
    rel_bonus = None
    if modo_bonus in ("1", "true", "sim", "auto"):
        rb = _relatorio_bonus(fornecedor, request)
        if modo_bonus == "auto":
            rel_bonus = rb if (rb.contratos and rb.total_bonus > 0.005) else None
        elif not rb.contratos:
            raise SemConteudo("Nenhum contrato com bonificação no filtro selecionado.")
        else:
            rel_bonus = rb

    rel_fin = None
    if _sim(fonte.get("incluir_fbl1n", "1")):
        if not str(fornecedor.bp or "").strip().isdigit():
            avisos.append("Sem BP numérico: relatório financeiro não publicado.")
        else:
            rel_fin = _relatorio_financeiro(fornecedor, rel, *_corte_do_request(request, rel))
            if not rel_fin.notas:
                avisos.append("Nenhuma nota FBL1N no período de corte: relatório financeiro não publicado.")
                rel_fin = None

    _assunto, nomes = _assunto_e_anexos(fornecedor, rel, rel_bonus, com_fbl1n=rel_fin is not None)
    with _pdf_estavel():
        docs = [("FATURAMENTO", nomes[0], montar_pdf(rel))]
        if rel_bonus is not None:
            docs.append(("BONIFICACAO", nomes[2], montar_pdf_bonificacao(rel_bonus)))
        if rel_fin is not None:
            docs.append(("FINANCEIRO", nomes[-1], montar_pdf_financeiro(rel_fin)))

    filtros = _params(request, FILTROS)
    recorte = _filiais_fs(rel) if filtros.get("filial") else ""
    ativos = [f for f in _FILTROS_DE_CONTEUDO if filtros.get(f)]
    if ativos:
        avisos.append("Publicado com filtros da tela: " + ", ".join(ativos) + ".")
    return docs, recorte, avisos


def _resumo(fornecedor_ids, competencia):
    """{fornecedor_id: [publicações ATIVAS do mês]} do espelho local — só as do
    portal configurado agora (ver ponte.chave_portal)."""
    saida = {}
    portal = ponte.portal_atual()
    if not portal:
        return saida
    qs = (PublicacaoPortal.objects.filter(portal=portal, competencia=competencia,
                                          fornecedor_id__in=fornecedor_ids, substituido_em__isnull=True)
          .order_by("fornecedor_id", "recorte", "tipo"))
    for p in qs:
        saida.setdefault(p.fornecedor_id, []).append({
            "tipo": p.tipo, "tipo_rotulo": p.get_tipo_display(), "recorte": p.recorte,
            "versao": p.versao, "situacao": p.situacao, "exige_assinatura": p.exige_assinatura,
            "visto_em": p.visto_em, "concluido_em": p.concluido_em, "signatario": p.signatario,
            "contestacao": p.contestacao, "arquivo_assinado": p.arquivo_assinado,
            "publicado_em": p.publicado_em,
        })
    return saida


@api_view(["POST"])
def publicar(request, pk):
    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    try:
        competencia = competencia_do_request(request)
        docs, recorte, avisos = montar_documentos(fornecedor, request)
        r = ponte.publicar(fornecedor, competencia, recorte, docs, usuario=_usuario(request))
    except SemConteudo as e:
        return Response({"detail": str(e)}, status=400)
    except ponte.PonteDesligada as e:
        return Response({"detail": str(e)}, status=503)
    except ponte.FalhaPonte as e:
        return Response({"detail": f"Portal do Fornecedor: {e}"}, status=502)
    novos = [d for d in r.get("documentos", []) if d.get("novo")]
    substituiu_assinado = [d for d in novos if (d.get("substituiu") or {}).get("situacao") == "ASSINADO"]
    if substituiu_assinado:
        avisos.append("Atenção: a versão nova substituiu um documento que já estava ASSINADO — "
                      "o fornecedor terá de assinar de novo.")
    if not r.get("tem_usuario"):
        avisos.append("O fornecedor ainda não tem acesso ao portal: envie o convite.")
    return Response({
        "competencia": competencia, "recorte": recorte, "novos": len(novos),
        "iguais": len(r.get("documentos", [])) - len(novos), "tem_usuario": r.get("tem_usuario"),
        "documentos": r.get("documentos", []), "avisos": avisos,
        "portal": _resumo([fornecedor.id], competencia).get(fornecedor.id, []),
    })


@api_view(["GET"])
def situacao(request):
    """Situação no portal dos fornecedores do mês (?competencia=AAAA-MM ou o
    período da tela). Busca o que mudou no portal antes; sem portal, devolve o
    último conhecido e diz por quê."""
    try:
        comp = request.GET.get("competencia") or competencia_do_request(request)
    except SemConteudo:
        return Response({"competencia": None, "fornecedores": {}, "aviso": ""})
    aviso, sinc = "", None
    if request.GET.get("sincronizar", "1") != "0":
        try:
            sinc = ponte.sincronizar()
            if sinc["erros"]:
                aviso = "Alguns PDFs assinados não foram arquivados: " + "; ".join(sinc["erros"][:3])
        except ponte.PonteDesligada as e:
            return Response({"competencia": comp, "fornecedores": {}, "desligado": True, "aviso": str(e)})
        except ponte.FalhaPonte as e:
            aviso = f"Sem conexão com o portal agora — mostrando a última situação conhecida ({e})."
    ids = list(PublicacaoPortal.objects.filter(portal=ponte.portal_atual() or "", competencia=comp)
               .values_list("fornecedor_id", flat=True).distinct())
    return Response({"competencia": comp, "fornecedores": _resumo(ids, comp), "aviso": aviso,
                     "sincronizacao": sinc, "url": ponte.url_portal()})


@api_view(["POST"])
def abrir(request):
    """Abre o Portal do Fornecedor no navegador padrão — como o "↗ Portal de
    Campo" (core/views/florestal.py::abrir_portal): só o endereço configurado."""
    import webbrowser
    from core.middleware import em_modo_offline
    url = ponte.url_para_abrir(sem_rede=em_modo_offline())
    if not url:
        return Response({"detail": "Esta máquina ainda não sabe o endereço do Portal do Fornecedor: "
                                   "abra o app uma vez com acesso ao F: (portal_fornecedor.json na pasta da base)."},
                        status=400)
    try:
        aberto = bool(webbrowser.open(url, new=2))
    except Exception:   # noqa: BLE001 — sem navegador registrado: a tela abre pelo link
        aberto = False
    return Response({"aberto": aberto, "url": url})


@api_view(["POST"])
def convidar(request, pk):
    """Convida para o portal: o PORTAL manda o e-mail com o link (01/12/2026,
    pedido do usuário: não copiar o link). Se o e-mail não sair de lá (SMTP
    não configurado, recusado), abre o rascunho no Outlook com o link."""
    from core.services import envio_outlook

    fornecedor = get_object_or_404(Fornecedor, pk=pk)
    email = (request.data.get("email") or "").strip()
    nome = (request.data.get("nome") or "").strip() or fornecedor.nome
    if not email:
        return Response({"detail": "Informe o e-mail de quem vai acessar."}, status=400)
    try:
        r = ponte.convidar(fornecedor, nome, email, usuario=_usuario(request), enviar=True)
    except ponte.PonteDesligada as e:
        return Response({"detail": str(e)}, status=503)
    except ponte.FalhaPonte as e:
        return Response({"detail": f"Portal do Fornecedor: {e}"}, status=502)
    if r.get("enviado"):
        return Response({"enviado": True, "email": email, "expira_em": r.get("expira_em")})
    corpo = (
        f"Olá, {nome}.\n\n"
        "A partir de agora os relatórios mensais de recebimento, faturamento e financeiro da FS "
        "ficam no Portal do Fornecedor. Lá você confere, assina com o certificado digital e "
        "acompanha o histórico.\n\n"
        f"Crie seu acesso por este link (vale 7 dias, uma vez só):\n{r['url']}\n\n"
        "Seu login é este e-mail. Qualquer dúvida, responda esta mensagem.")
    rascunho = True
    try:
        envio_outlook.abrir_rascunho([email], f"Acesso ao Portal do Fornecedor FS - {fornecedor.nome}",
                                     corpo_texto=corpo, rotulo=f"convite_{fornecedor.nome}")
    except OSError:
        rascunho = False
    return Response({"enviado": False, "erro_envio": r.get("erro_envio") or "", "url": r["url"],
                     "expira_em": r.get("expira_em"), "rascunho": rascunho})
