"""
Excel do Recebimento Diário — planilha VIVA (24/11/2026).

Pedido: um usuário sem acesso ao F: precisa do Recebimento Diário enquanto a
TI não libera. Ele tem a ZCP015 do SAP, então a planilha calcula sozinha a
partir dela: cola-se o export inteiro na aba "ZCP015" e Resumo, Recebimento e
Contratos na base se refazem — inclusive com pedidos e fornecedores que
apareceram depois da exportação (saem como "Sem cadastro", com o nome do SAP).

Abas:
  Resumo             os cards totalizadores da tela e os totais por filial
  Recebimento        Filial/Material/Fornecedor/Fazenda × plano, realizado,
                     indicadores até hoje e uma coluna por dia
  Contratos na base  pedidos da base: projetado no mês (fixo, do momento do
                     export) e entregue/situação (da ZCP015 colada)
  ZCP015             o export do SAP como sai do SAP (cabeçalho na linha 1)
  Cadastro           pedido → filial, fornecedor, fazenda, material, fator e
                     plano do mês; materiais; filiais
  Como atualizar     o passo a passo
  Base (oculta)      parâmetros e colunas auxiliares derramadas da ZCP015

Fórmulas dinâmicas do Excel 365 (UNIQUE, FILTER, XLOOKUP, VSTACK…), gravadas
com o XlsxWriter — o openpyxl não grava fórmula que derrama. As colunas da
ZCP015 são achadas pelo NOME do cabeçalho (XMATCH): a ordem das colunas do
export pode mudar. As regras repetem as da tela
(romaneios.zcp015_recebimento_diario e gestao_contratos.js::_gcIndicadores):
entregue pela Dt. Pesagem Inicial e pelo Centro; fornecedor e fazenda do
cadastro do pedido; plano = Projecao.volume_m3 do mês, na filial do pedido.
"""
import calendar
import io
from datetime import date, datetime

import xlsxwriter
from django.db.models import Q, Sum
from django.http import HttpResponse
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core.models import (Filial, MaterialConversao, MaterialEntrada, PedidoFilho, Projecao, ProjecaoFechamento,
                         ZCP015Lancamento)
from core.services import tema
from core.views.romaneios import ZCP015_MAP

MESES = ["", "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho",
         "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]
MESES_CURTO = ["", "jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set",
               "out", "nov", "dez"]

# Mesmas cores da tela (gestao_contratos.js::_GC_RD_COR_FILIAL).
COR_FILIAL = {"1001": "#1B7754", "1002": "#FFC000", "2003": "#114E69", "2005": "#C15714"}
COR_FILIAL_PADRAO = "#5C6062"

# A ordem das colunas do export da ZCP015 (C:\Temp\ZCP015.xlsx, 11/2026). A
# planilha acha cada coluna pelo nome, então outra ordem também funciona.
COLUNAS_ZCP015 = [
    "Romaneio", "Centro", "Denom. Centro", "Dt. Agendamento", "Dt. Pesagem Inicial",
    "Hora Pesagem Inicial", "Material", "Denom. Material", "Parceiro", "Nome Parceiro",
    "Transportador", "Nome do transportado", "Quantidade", "UM básica", "Peso Bruto",
    "Peso Líquido", "Tp. Roman.", "Denom. Tipo", "Observação", "Placa Caminhão",
    "Placa Carreta", "Placa 2ª Carreta", "Placa 3ª Carreta", "Pedido", "Nº Nota Fiscal",
    "Série Nota Fiscal", "Data Nota Fiscal", "Peso na Nota Fiscal", "Valor total",
    "Guia Florestal", "Incoterms", "Nome Usuário", "Data de criação", "Hora Criação",
    "Cidade Origem Roman.", "Descrição", "Valor Frete Prov.", "Valor do Frete Bruto",
    "Val Imp. sobre Frete", "Fluxo",
]
_CODIGOS_NUMERICOS = {"Romaneio", "Centro", "Material", "Parceiro", "Transportador", "Pedido",
                      "Nº Nota Fiscal", "Série Nota Fiscal", "Tp. Roman.", "Nome Usuário"}
_MAX_LINHAS_FMT = 3000   # linhas do relatório que recebem formatação condicional


def _luminancia(hexcor):
    h = hexcor.lstrip("#")
    canais = []
    for i in (0, 2, 4):
        x = int(h[i:i + 2], 16) / 255
        canais.append(x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4)
    return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2]


def _texto_sobre(fundo):
    """O texto (claro ou escuro) de maior contraste — _gcCorTextoSobre da tela."""
    claro, escuro = "#FFFFFF", "#103B39"

    def contraste(a, b):
        la, lb = _luminancia(a), _luminancia(b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
    return claro if contraste(fundo, claro) >= contraste(fundo, escuro) else escuro


def _a(ref):
    """A referência derramada `ref#` como o arquivo grava (ANCHORARRAY)."""
    return f"ANCHORARRAY({ref})"


def _periodo(request):
    hoje = date.today()
    try:
        mes = int(request.GET.get("periodo") or hoje.month)
        ano = int(request.GET.get("exercicio") or hoje.year)
    except ValueError:
        mes, ano = hoje.month, hoje.year
    return mes, ano, calendar.monthrange(ano, mes)[1]


# ── Dados do banco ───────────────────────────────────────────────────────────

def _materiais():
    """codigo -> (nome como a tela mostra, fator para Eq. Eucalipto)."""
    nomes = dict(MaterialEntrada.objects.values_list("codigo", "descricao"))
    mats = {m.codigo: (nomes.get(m.codigo) or m.label or m.descricao or m.codigo, m.fator_conversao or 1.0)
            for m in MaterialConversao.objects.all()}
    for codigo, nome in nomes.items():
        mats.setdefault(codigo, (nome or codigo, 1.0))
    return mats


def _materiais_do_filtro(request):
    if request.GET.get("material"):
        return [request.GET["material"]]
    if request.GET.get("grupo"):
        return list(MaterialConversao.objects.filter(grupo=request.GET["grupo"])
                    .values_list("codigo", flat=True))
    return []


def _fechamento_por_chave(mes, ano, filial_filtro, materiais_filtro):
    """Projeção de fechamento DIGITADA na Projeção de Compra (ProjecaoFechamento),
    somada na mesma chave da linha do relatório. Fixa, do momento do export,
    como o plano. Só as chaves que têm digitação (04/12/2026)."""
    fech = {}
    for pf in (ProjecaoFechamento.objects.filter(mes=mes, ano=ano)
               .select_related("pedido_filho__contrato__fornecedor")):
        ped, c = pf.pedido_filho, pf.pedido_filho.contrato
        if filial_filtro and ped.filial != filial_filtro:
            continue
        if materiais_filtro and c.material_codigo not in materiais_filtro:
            continue
        chave = f"{ped.filial or ''}|{c.material_codigo or ''}|{c.fornecedor.nome}|{c.fazenda or ''}|0"
        fech[chave] = fech.get(chave, 0.0) + (pf.volume_m3 or 0.0)
    return sorted((k, round(v, 3)) for k, v in fech.items())


def _plano_por_chave(mes, ano, filial_filtro, materiais_filtro):
    """Plano do mês somado na chave da linha do relatório, sobre TODAS as
    projeções — inclusive de pedido sem número (pré-contrato) ou com número
    repetido em duas filiais, que a lista de pedidos do Cadastro não tem.
    Mesmo agrupamento de romaneios.zcp015_recebimento_diario."""
    plano = {}
    qs = (Projecao.objects.filter(mes=mes, ano=ano)
          .select_related("pedido_filho__contrato__fornecedor"))
    for p in qs:
        pf, c = p.pedido_filho, p.pedido_filho.contrato
        if filial_filtro and pf.filial != filial_filtro:
            continue
        if materiais_filtro and c.material_codigo not in materiais_filtro:
            continue
        chave = f"{pf.filial or ''}|{c.material_codigo or ''}|{c.fornecedor.nome}|{c.fazenda or ''}|0"
        plano[chave] = plano.get(chave, 0.0) + (p.volume_m3 or 0.0)
    return sorted((k, round(v, 3)) for k, v in plano.items() if v)


def _cadastro(mes, ano, filial_filtro, materiais_filtro, mats):
    """Uma linha por número de pedido: dá fornecedor e fazenda aos romaneios.
    O plano do mês do pedido vai como informação; o relatório soma o plano
    pelo bloco de _plano_por_chave."""
    plano = dict(Projecao.objects.filter(mes=mes, ano=ano).values("pedido_filho_id")
                 .annotate(v=Sum("volume_m3")).values_list("pedido_filho_id", "v"))
    linhas, vistos = [], set()
    for p in (PedidoFilho.objects.select_related("contrato__fornecedor")
              .exclude(numero_pedido__isnull=True).exclude(numero_pedido="")
              .order_by("numero_pedido", "id")):
        if p.numero_pedido in vistos:
            continue
        vistos.add(p.numero_pedido)
        c = p.contrato
        dentro = ((not filial_filtro or p.filial == filial_filtro)
                  and (not materiais_filtro or c.material_codigo in materiais_filtro))
        v = (plano.get(p.id) or 0.0) if dentro else 0.0
        nome_mat, fator = mats.get(c.material_codigo, (c.material_descricao or c.material_codigo, 1.0))
        linhas.append({
            "pedido": p.numero_pedido, "filial": p.filial or "", "fornecedor": c.fornecedor.nome,
            "fazenda": c.fazenda or "", "material": c.material_codigo or "", "nome_material": nome_mat,
            "fator": fator, "plano": round(v, 3),
            "chave": f"{p.filial or ''}|{c.material_codigo or ''}|{c.fornecedor.nome}|{c.fazenda or ''}|0",
            "jur": c.numero_jur or "", "contrato": c.numero_contrato or "", "bp": c.fornecedor.bp,
        })
    return linhas


def _zcp015_do_mes(mes, ano):
    """As linhas da ZCP015 do mês no layout do export do SAP."""
    campo = {k.lower(): v for k, v in ZCP015_MAP.items()}
    campos = [campo.get(c.lower()) for c in COLUNAS_ZCP015]
    validos = {f.name for f in ZCP015Lancamento._meta.get_fields()}
    campos = [f if f in validos else None for f in campos]
    linhas = []
    for row in (ZCP015Lancamento.objects.filter(data_pesagem__year=ano, data_pesagem__month=mes)
                .order_by("data_pesagem", "nr_romaneio")
                .values(*[f for f in campos if f])):
        linha = []
        for col, f in zip(COLUNAS_ZCP015, campos):
            v = row.get(f) if f else None
            if col in _CODIGOS_NUMERICOS and isinstance(v, str) and v.strip().isdigit():
                v = int(v.strip())
            linha.append(v)
        linhas.append(linha)
    return linhas


def _pedidos_da_base(mes, ano, dias_no_mes, filial_filtro, materiais_filtro):
    """Pedidos dos contratos vigentes no mês, mais os que têm projeção ou
    entrega nele — no recorte da tela."""
    inicio, fim = date(ano, mes, 1), date(ano, mes, dias_no_mes)
    proj = dict(Projecao.objects.filter(mes=mes, ano=ano).values("pedido_filho_id")
                .annotate(v=Sum("volume_m3")).values_list("pedido_filho_id", "v"))
    entregue = dict(ZCP015Lancamento.objects.filter(data_pesagem__year=ano, data_pesagem__month=mes)
                    .exclude(contrato_compra__isnull=True).exclude(contrato_compra="")
                    .values("contrato_compra").annotate(v=Sum("volume_m3"))
                    .values_list("contrato_compra", "v"))
    qs = (PedidoFilho.objects.select_related("contrato__fornecedor")
          .filter(Q(contrato__data_inicio__lte=fim, contrato__data_fim__gte=inicio)
                  | Q(id__in=[k for k, v in proj.items() if v])
                  | Q(numero_pedido__in=[k for k, v in entregue.items() if v])))
    if filial_filtro:
        qs = qs.filter(filial=filial_filtro)
    if materiais_filtro:
        qs = qs.filter(contrato__material_codigo__in=materiais_filtro)
    return qs, proj


# ── A planilha ───────────────────────────────────────────────────────────────

class _Formatos:
    def __init__(self, wb):
        verde, cinza = tema.VERDE_MEDIO, tema.CINZA_ESCURO
        borda = {"border": 1, "border_color": tema.BORDA}
        self.titulo = wb.add_format({"bold": True, "font_size": 14, "font_color": verde})
        self.nota = wb.add_format({"italic": True, "font_size": 9, "font_color": cinza})
        self.cab = wb.add_format({"bold": True, "font_size": 10, "font_color": "#FFFFFF", "bg_color": verde,
                                  "align": "center", "valign": "vcenter", "text_wrap": True, **borda})
        self.num = wb.add_format({"num_format": "#,##0;[Red]-#,##0;;@"})
        self.sinal = wb.add_format({"num_format": "+#,##0;[Red]-#,##0;0;@"})
        self.pct = wb.add_format({"num_format": "0.0%"})
        self.data = wb.add_format({"num_format": "dd/mm/yyyy"})
        self.hora = wb.add_format({"num_format": "hh:mm:ss"})
        self.total = wb.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": tema.VERDE_ESCURO,
                                    "num_format": "#,##0;-#,##0;;@", **borda})
        self.total_sinal = wb.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": tema.VERDE_ESCURO,
                                          "num_format": "+#,##0;-#,##0;0;@", **borda})
        self.total_pct = wb.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": tema.VERDE_ESCURO,
                                        "num_format": "0.0%", **borda})
        self.cf_borda = wb.add_format(borda)
        self.cf_sem_cad = wb.add_format({"bg_color": "#F9EEDA"})
        self.cf_vermelho = wb.add_format({"font_color": tema.VERMELHO})
        self.cf_verde = wb.add_format({"font_color": verde})
        self.texto = wb.add_format({"text_wrap": True, "valign": "top"})
        self.passo = wb.add_format({"bold": True, "font_color": verde, "valign": "top"})
        self.card_rot = wb.add_format({"font_size": 9, "font_color": cinza, "bg_color": "#F6F7F4",
                                       "top": 1, "left": 1, "right": 1, "border_color": "#D8DCD5",
                                       "valign": "bottom", "indent": 1})
        self.filial = {cod: wb.add_format({"bg_color": cor, "font_color": _texto_sobre(cor), "bold": True})
                       for cod, cor in COR_FILIAL.items()}
        self.filial_padrao = wb.add_format({"bg_color": COR_FILIAL_PADRAO,
                                            "font_color": _texto_sobre(COR_FILIAL_PADRAO), "bold": True})
        self._cards = {}
        self._wb = wb

    def card(self, cor, fmt):
        chave = (cor, fmt)
        if chave not in self._cards:
            self._cards[chave] = self._wb.add_format({
                "font_size": 16, "bold": True, "font_color": cor, "bg_color": "#F6F7F4",
                "bottom": 1, "left": 1, "right": 1, "border_color": "#D8DCD5",
                "valign": "top", "indent": 1, "num_format": fmt, "align": "left"})
        return self._cards[chave]


def _aba_zcp015(ws, fm, linhas):
    for c, nome in enumerate(COLUNAS_ZCP015):
        ws.write_string(0, c, nome, fm.cab)
    for r, linha in enumerate(linhas, 1):
        for c, v in enumerate(linha):
            if v is None or v == "":
                continue
            if isinstance(v, datetime):
                ws.write_datetime(r, c, v, fm.data)
            elif isinstance(v, date):
                ws.write_datetime(r, c, datetime(v.year, v.month, v.day), fm.data)
            elif hasattr(v, "hour") and hasattr(v, "minute"):
                ws.write_datetime(r, c, datetime(1899, 12, 31, v.hour, v.minute, v.second), fm.hora)
            elif isinstance(v, (int, float)):
                ws.write_number(r, c, v)
            else:
                ws.write_string(r, c, str(v))
    ws.set_column(0, len(COLUNAS_ZCP015) - 1, 14)
    ws.freeze_panes(1, 0)


def _aba_cadastro(ws, fm, cad, mats, filiais, plano_chave, fech_chave=()):
    cab = ["Pedido", "Filial", "Fornecedor", "Fazenda", "Material", "Nome do material", "Fator Eq.",
           "Plano do mês (Und. Bruta)", "Chave", "Nº JUR", "Contrato SAP", "BP"]
    for c, t in enumerate(cab):
        ws.write_string(0, c, t, fm.cab)
    for r, l in enumerate(cad, 1):
        for c, k in enumerate(["pedido", "filial", "fornecedor", "fazenda", "material", "nome_material"]):
            if l[k]:
                ws.write_string(r, c, str(l[k]))
        ws.write_number(r, 6, l["fator"])
        ws.write_number(r, 7, l["plano"], fm.num)
        ws.write_string(r, 8, l["chave"])
        for c, k in ((9, "jur"), (10, "contrato"), (11, "bp")):
            if l[k]:
                ws.write_string(r, c, str(l[k]))
    # Materiais e filiais, à direita
    ws.write_string(0, 14, "Material", fm.cab)
    ws.write_string(0, 15, "Nome", fm.cab)
    ws.write_string(0, 16, "Fator Eq.", fm.cab)
    for r, (cod, (nome, fator)) in enumerate(sorted(mats.items()), 1):
        ws.write_string(r, 14, cod)
        ws.write_string(r, 15, nome)
        ws.write_number(r, 16, fator)
    ws.write_string(0, 18, "Filial", fm.cab)
    ws.write_string(0, 19, "Nome", fm.cab)
    for r, (cod, f) in enumerate(sorted(filiais.items()), 1):
        ws.write_string(r, 18, cod)
        ws.write_string(r, 19, f"{f.sigla} — {f.nome} ({cod})")
    # Plano do mês por linha do relatório (é o que o Recebimento soma)
    ws.write_string(0, 21, "Plano: chave da linha", fm.cab)
    ws.write_string(0, 22, "Plano do mês (Und. Bruta)", fm.cab)
    for r, (chave, v) in enumerate(plano_chave, 1):
        ws.write_string(r, 21, chave)
        ws.write_number(r, 22, v, fm.num)
    # Projeção de fechamento digitada na Projeção de Compra, por linha do relatório
    ws.write_string(0, 24, "Projeção de fechamento: chave da linha", fm.cab)
    ws.write_string(0, 25, "Projeção de fechamento (Und. Bruta)", fm.cab)
    for r, (chave, v) in enumerate(fech_chave, 1):
        ws.write_string(r, 24, chave)
        ws.write_number(r, 25, v, fm.num)
    for c, w in enumerate([13, 8, 34, 20, 10, 24, 9, 14, 50, 10, 13, 10, 2, 2, 10, 26, 9, 2, 8, 30, 2, 50, 14,
                           2, 50, 14]):
        ws.set_column(c, c, w)
    ws.set_column(8, 8, 50, None, {"hidden": True})
    ws.freeze_panes(1, 1)


class _Refs:
    """Endereços fixos usados nas fórmulas."""

    def __init__(self, n_cad, n_mat, n_fil, n_matfiltro, n_plano, n_fech=0):
        n_cad, n_mat, n_fil, n_plano = max(n_cad, 1), max(n_mat, 1), max(n_fil, 1), max(n_plano, 1)
        # projeção de fechamento digitada (bloco Y:Z do Cadastro)
        self.cad_fech_chave = f"Cadastro!$Y$2:$Y${max(n_fech, 1) + 1}"
        self.cad_fech = f"Cadastro!$Z$2:$Z${max(n_fech, 1) + 1}"
        self.cad_pedido = f"Cadastro!$A$2:$A${n_cad + 1}"
        self.cad_forn = f"Cadastro!$C$2:$C${n_cad + 1}"
        self.cad_faz = f"Cadastro!$D$2:$D${n_cad + 1}"
        # o plano vem do bloco por chave (V:W), não da lista de pedidos
        self.cad_chave = f"Cadastro!$V$2:$V${n_plano + 1}"
        self.cad_plano = f"Cadastro!$W$2:$W${n_plano + 1}"
        self.mat_cod = f"Cadastro!$O$2:$O${n_mat + 1}"
        self.mat_nome = f"Cadastro!$P$2:$P${n_mat + 1}"
        self.mat_fator = f"Cadastro!$Q$2:$Q${n_mat + 1}"
        self.fil_cod = f"Cadastro!$S$2:$S${n_fil + 1}"
        self.fil_nome = f"Cadastro!$T$2:$T${n_fil + 1}"
        self.mat_filtro = f"Base!$U$2:$U${max(n_matfiltro, 1) + 1}"
        # parâmetros (aba Base, coluna C)
        self.ano, self.mes, self.dias, self.corridos = "Base!$C$1", "Base!$C$2", "Base!$C$3", "Base!$C$4"
        self.eq, self.linhas = "Base!$C$5", "Base!$C$6"
        # colunas derramadas da aba Base
        self.pedido, self.centro, self.material = _a("Base!$E$2"), _a("Base!$F$2"), _a("Base!$G$2")
        self.qtd, self.no_mes, self.dia = _a("Base!$J$2"), _a("Base!$K$2"), _a("Base!$L$2")
        self.chave, self.qtd_eq, self.data = _a("Base!$Q$2"), _a("Base!$R$2"), _a("Base!$I$2")


def _aba_base(ws, fm, rf, mes, ano, dias_no_mes, unidade_eq, filial_filtro, materiais_filtro):
    """Parâmetros e as colunas da ZCP015 lidas pelo nome do cabeçalho."""
    p = [("Ano", ano), ("Mês", mes), ("Dias no mês", dias_no_mes)]
    for r, (rot, v) in enumerate(p):
        ws.write_string(r, 1, rot)
        ws.write_number(r, 2, v)
    ws.write_string(3, 1, "Dias corridos")
    # Mês futuro 0; mês corrente o dia de hoje; mês passado o mês inteiro.
    ws.write_formula(3, 2, "=IF(DATE(C1,C2,1)>TODAY(),0,IF(AND(YEAR(TODAY())=C1,MONTH(TODAY())=C2),"
                           "DAY(TODAY()),C3))")
    ws.write_string(4, 1, "Dias em Eq. Eucalipto (1) ou Und. Bruta (0)")
    ws.write_number(4, 2, 1 if unidade_eq else 0)
    ws.write_string(5, 1, "Linhas na aba ZCP015")
    ws.write_formula(5, 2, '=IFERROR(MAX(0,COUNTA(INDEX(ZCP015!$A:$CZ,0,XMATCH("Romaneio",ZCP015!$1:$1)))-1),0)')
    colunas = [("Pedido", '=IFERROR(XMATCH("Pedido",ZCP015!$1:$1),XMATCH("Contrato",ZCP015!$1:$1))'),
               ("Centro", '=XMATCH("Centro",ZCP015!$1:$1)'),
               ("Material", '=XMATCH("Material",ZCP015!$1:$1)'),
               ("Nome Parceiro", '=XMATCH("Nome Parceiro",ZCP015!$1:$1)'),
               ("Dt. Pesagem Inicial", '=XMATCH("Dt. Pesagem Inicial",ZCP015!$1:$1)'),
               ("Quantidade", '=XMATCH("Quantidade",ZCP015!$1:$1)')]
    for i, (rot, f) in enumerate(colunas):
        ws.write_string(6 + i, 1, f"Coluna {rot}")
        ws.write_formula(6 + i, 2, f)
    ws.write_string(12, 1, "Filtro de filial")
    ws.write_string(12, 2, filial_filtro or "")
    ws.write_string(13, 1, "Materiais no filtro")
    ws.write_number(13, 2, len(materiais_filtro))
    ws.write_string(0, 20, "Materiais do filtro")
    for r, cod in enumerate(materiais_filtro, 1):
        ws.write_string(r, 20, cod)

    def col(linha_param):
        return f"DROP(TAKE(INDEX(ZCP015!$A:$CZ,0,$C${linha_param}),$C$6+1),1)"
    formulas = {
        "E": ("Pedido", f'=IF($C$6=0,"",{col(7)}&"")'),
        "F": ("Centro", f'=IF($C$6=0,"",{col(8)}&"")'),
        "G": ("Material", f'=IF($C$6=0,"",{col(9)}&"")'),
        "H": ("Nome Parceiro", f'=IF($C$6=0,"",{col(10)}&"")'),
        "I": ("Dt. Pesagem", f"=IF($C$6=0,0,{col(11)})"),
        "J": ("Quantidade", f"=IF($C$6=0,0,IFERROR(--{col(12)},0))"),
        "K": ("No mês e no filtro",
              f"=(IFERROR(YEAR({_a('I2')}),0)=$C$1)*(IFERROR(MONTH({_a('I2')}),0)=$C$2)"
              f'*IF($C$13="",1,--({_a("F2")}=$C$13))'
              f"*IF($C$14=0,1,--ISNUMBER(XMATCH({_a('G2')},{rf.mat_filtro.replace('Base!', '')})))"),
        "L": ("Dia", f"=IFERROR(DAY({_a('I2')}),0)"),
        "M": ("Fornecedor", f"=IF(ISNA(XMATCH({_a('E2')},{rf.cad_pedido})),{_a('H2')},"
                            f"XLOOKUP({_a('E2')},{rf.cad_pedido},{rf.cad_forn})&\"\")"),
        "N": ("Fazenda", f'=IF(ISNA(XMATCH({_a("E2")},{rf.cad_pedido})),"",'
                         f'XLOOKUP({_a("E2")},{rf.cad_pedido},{rf.cad_faz})&"")'),
        "O": ("Sem cadastro", f"=--ISNA(XMATCH({_a('E2')},{rf.cad_pedido}))"),
        "P": ("Fator", f"=IFERROR(XLOOKUP({_a('G2')},{rf.mat_cod},{rf.mat_fator}),1)"),
        "Q": ("Chave", f'={_a("F2")}&"|"&{_a("G2")}&"|"&{_a("M2")}&"|"&{_a("N2")}&"|"&{_a("O2")}'),
        "R": ("Quantidade Eq.", f"={_a('J2')}*{_a('P2')}"),
    }
    for letra, (rot, f) in formulas.items():
        ws.write_string(f"{letra}1", rot)
        ws.write_dynamic_array_formula(f"{letra}2", f)
    ws.set_column("B:B", 34)
    ws.set_column("I:I", 11, fm.data)
    ws.hide()


def _aba_recebimento(ws, fm, rf, mes, ano, dias_no_mes, unidade_eq, filtros_txt):
    # Colunas: A chave (oculta), B código da filial (oculta), C..F rótulos,
    # G..O valores, depois os dias, a observação e duas auxiliares ocultas.
    C_DIA0 = 15                       # coluna P
    c_obs = C_DIA0 + dias_no_mes
    c_fator, c_mtd = c_obs + 1, c_obs + 2
    L = xlsxwriter.utility.xl_col_to_name
    lf, lm = L(c_fator), L(c_mtd)
    R0 = 6                            # primeira linha de dados (Excel, 1-based)

    ws.write_string("C1", f"Recebimento Diário — {MESES[mes]}/{ano}", fm.titulo)
    ws.write_string("C2", "Realizado: aba ZCP015 (Dt. Pesagem Inicial). Plano: Projeção de Compra no momento "
                          f"do export. Dias em {'Eq. Eucalipto' if unidade_eq else 'Und. Bruta'}. "
                          "Indicadores até hoje. Projeção de fechamento: a digitada na Projeção de Compra, "
                          "no momento do export." + (f" Filtros: {filtros_txt}." if filtros_txt else ""),
                    fm.nota)
    cab = ["Chave", "Cód. filial", "Filial", "Material", "Fornecedor", "Fazenda",
           "Plano\nUnd. Bruta", "Plano\nEq. Eucalipto", "Realizado\nUnd. Bruta", "Realizado\nEq. Eucalipto",
           "Plano até hoje\n(Eq.)", "Desvio até hoje\n(Eq.)", "Projeção de\nfechamento (Eq.)",
           "Ritmo realizado\n(Eq./dia)", "Ritmo necessário\n(Eq./dia)"]
    cab += [f"{d:02d}/{mes:02d}" for d in range(1, dias_no_mes + 1)] + ["Observação", "Fator", "Real. até hoje Eq."]
    for c, t in enumerate(cab):
        ws.write_string(3, c, t, fm.cab)
    ws.set_row(3, 42)

    a = lambda ref: _a(f"{ref}{R0}")        # noqa: E731
    chave = a("A")
    mat = f'TEXTBEFORE(TEXTAFTER({chave},"|"),"|")'
    cor, dias = rf.corridos, rf.dias
    pmtd = f"{a('H')}*{cor}/{dias}"
    f = {
        "A": (f"=SORT(UNIQUE(FILTER(VSTACK({rf.chave},{rf.cad_chave},{rf.cad_fech_chave}),"
              f'VSTACK(({rf.no_mes}=1)*({rf.qtd}<>0),--({rf.cad_plano}>0),--({rf.cad_fech}>0)),"")))'),
        "B": f'=IFERROR(TEXTBEFORE({chave},"|"),"")',
        "C": f"=IFERROR(XLOOKUP({a('B')},{rf.fil_cod},{rf.fil_nome}),{a('B')})",
        "D": f'=IFERROR(XLOOKUP({mat},{rf.mat_cod},{rf.mat_nome}),IFERROR({mat},""))',
        "E": f'=IFERROR(TEXTBEFORE(TEXTAFTER({chave},"|",2),"|"),"")',
        "F": f'=IFERROR(TEXTBEFORE(TEXTAFTER({chave},"|",3),"|"),"")',
        "G": f"=SUMIFS({rf.cad_plano},{rf.cad_chave},{chave})",
        "H": f"={a('G')}*{a(lf)}",
        "I": f"=SUMIFS({rf.qtd},{rf.chave},{chave},{rf.no_mes},1)",
        "J": f"={a('I')}*{a(lf)}",
        "K": f'=IF({cor}=0,"",{pmtd})',
        "L": f'=IF({cor}=0,"",{a(lm)}-{pmtd})',
        # Projeção de fechamento DIGITADA na Projeção de Compra (em Eq.); sem
        # digitação, vazio (04/12/2026 — antes era a conta plano − plano até
        # hoje + realizado).
        "M": (f'=IF(COUNTIF({rf.cad_fech_chave},{chave})=0,"",'
              f"SUMIFS({rf.cad_fech},{rf.cad_fech_chave},{chave})*{a(lf)})"),
        "N": f'=IF({cor}=0,"",{a(lm)}/{cor})',
        "O": (f'=IF({dias}-{cor}<=0,"",IF({a("H")}>0,'
              f'IF({a("H")}-{a(lm)}<0,0,{a("H")}-{a(lm)})/({dias}-{cor}),""))'),
        L(C_DIA0): (f"=SUMIFS({rf.qtd},{rf.chave},{chave},{rf.no_mes},1,{rf.dia},SEQUENCE(1,{dias}))"
                    f"*IF({rf.eq}=1,{a(lf)},1)"),
        L(c_obs): (f'=IF(IFERROR(TEXTAFTER({chave},"|",4),"0")="1","Sem cadastro: pedido fora de Contratos",'
                   f'IF(({a("G")}>0)*({a("I")}=0),"Planejado sem entrega no mês",""))'),
        lf: f"=IFERROR(XLOOKUP({mat},{rf.mat_cod},{rf.mat_fator}),1)",
        lm: f'=SUMIFS({rf.qtd},{rf.chave},{chave},{rf.no_mes},1,{rf.dia},"<="&{cor})*{a(lf)}',
    }
    for col, formula in f.items():
        ws.write_dynamic_array_formula(f"{col}{R0}", formula)

    # Linha de total (fixa, acima dos dados: os dados derramam para baixo)
    t = R0 - 1
    tot = {
        "H":(f"=SUM({a('H')})", fm.total), "J": (f"=SUM({a('J')})", fm.total),
        lm: (f"=SUM({a(lm)})", fm.total),
        "K": (f'=IF({cor}=0,"",H{t}*{cor}/{dias})', fm.total),
        "L": (f'=IF({cor}=0,"",{lm}{t}-H{t}*{cor}/{dias})', fm.total_sinal),
        "M": (f'=IF(COUNT({a("M")})=0,"",SUM({a("M")}))', fm.total),
        "N": (f'=IF({cor}=0,"",{lm}{t}/{cor})', fm.total),
        "O": (f'=IF(OR({dias}-{cor}<=0,H{t}<=0),"",MAX(0,H{t}-{lm}{t})/({dias}-{cor}))', fm.total),
    }
    for c in range(2, c_obs + 1):
        ws.write_blank(t - 1, c, None, fm.total)
    ws.write_string(t - 1, 2, "Total geral", fm.total)
    for col, (formula, fmt) in tot.items():
        ws.write_dynamic_array_formula(f"{col}{t}", formula, fmt)
    ws.write_dynamic_array_formula(
        f"{L(C_DIA0)}{t}", f'=IF({rf.eq}=1,SUMIFS({rf.qtd_eq},{rf.no_mes},1,{rf.dia},SEQUENCE(1,{dias})),"")',
        fm.total)

    # Formatos por coluna (valem para o que derramar)
    ws.set_column("A:B", 8, None, {"hidden": True})
    ws.set_column("C:C", 30)
    ws.set_column("D:D", 24)
    ws.set_column("E:E", 36)
    ws.set_column("F:F", 20)
    ws.set_column("G:K", 13, fm.num)
    ws.set_column("L:L", 13, fm.sinal)
    ws.set_column("M:O", 13, fm.num)
    ws.set_column(C_DIA0, c_obs - 1, 8, fm.num)
    ws.set_column(c_obs, c_obs, 40)
    ws.set_column(c_fator, c_mtd, 10, fm.num, {"hidden": True})
    # Formatação das linhas que vierem a ter dados
    fim = R0 + _MAX_LINHAS_FMT
    area = f"C{R0}:{L(c_obs)}{fim}"
    ws.conditional_format(area, {"type": "formula", "criteria": f'=RIGHT($A{R0},1)="1"',
                                 "format": fm.cf_sem_cad})
    ws.conditional_format(area, {"type": "formula", "criteria": f'=$A{R0}<>""', "format": fm.cf_borda})
    for cod, fmt in fm.filial.items():
        ws.conditional_format(f"C{R0}:C{fim}", {"type": "formula", "criteria": f'=$B{R0}="{cod}"',
                                                "format": fmt, "stop_if_true": True})
    ws.conditional_format(f"C{R0}:C{fim}", {"type": "formula", "criteria": f'=$B{R0}<>""',
                                            "format": fm.filial_padrao})
    ws.freeze_panes(R0 - 1, 6)
    ws.set_zoom(90)
    ws.set_landscape()
    ws.fit_to_pages(1, 0)
    ws.repeat_rows(3)
    return lm, R0


def _aba_resumo(ws, fm, rf, mes, ano, lm, R0, filtros_txt):
    t = R0 - 1
    rec = lambda col: f"Recebimento!${col}${t}"       # noqa: E731
    cor, dias = rf.corridos, rf.dias
    ws.write_string("B1", f"Recebimento Diário — {MESES[mes]}/{ano} · Resumo", fm.titulo)
    ws.write_string("B2", "Consolidado de todas as filiais do filtro, em Eq. Eucalipto. Tudo se recalcula ao "
                          "colar uma ZCP015 nova na aba ZCP015 (veja Como atualizar)."
                          + (f" Filtros: {filtros_txt}." if filtros_txt else ""), fm.nota)
    ws.write_string("B3", "Romaneios na aba ZCP015:", fm.nota)
    ws.write_formula("D3", f"={rf.linhas}", fm.num)
    ws.write_string("E3", "Última pesagem no mês:", fm.nota)
    ws.write_dynamic_array_formula(
        "G3", f'=IFERROR(1/(1/MAXIFS({rf.data},{rf.no_mes},1)),"—")', fm.data)

    azul, verde, texto, cinza, ambar = "#185FA5", tema.VERDE_MEDIO, tema.TEXTO, tema.CINZA_ESCURO, "#B45309"
    num, sinal, pct = "#,##0;-#,##0;0", "+#,##0;-#,##0;0", "0.0%"
    pmtd = rec("K")
    cards = [
        ("Plano do Mês", f"={rec('H')}", num, azul),
        ("Realizado do Mês", f"={rec('J')}", num, verde),
        ("Plano até Hoje", f'=IF({cor}=0,"—",{pmtd})', num, texto),
        ("Desvio até Hoje", f'=IF({cor}=0,"—",{rec("L")})', sinal, "desvio"),
        ("Projeção de Fechamento", f'=IF({rec("M")}="","—",{rec("M")})', num, azul),
        ("Desvio Projetado", f'=IF({rec("M")}="","—",{rec("M")}-{rec("H")})', sinal, "desvio_proj"),
        ("Ritmo Realizado (m³/dia)", f'=IF({cor}=0,"—",{rec("N")})', num, texto),
        ("Ritmo do Plano (m³/dia)", f'=IF({rec("H")}<=0,"—",{rec("H")}/{dias})', num, cinza),
        ("Ritmo Necessário (m³/dia)", f'=IF({rec("O")}="","—",{rec("O")})', num, ambar),
        ("MAPE", f'=IF(OR({cor}=0,N({pmtd})<=0),"—",ABS({pmtd}-{rec(lm)})/{pmtd})', pct, "desvio"),
    ]
    for i, (rotulo, formula, fmt, cor_card) in enumerate(cards):
        linha = 4 + (i // 5) * 3                      # 0-based: linhas 5-6 e 8-9
        c1 = 1 + (i % 5) * 2                          # B:C, D:E, F:G, H:I, J:K
        ws.merge_range(linha, c1, linha, c1 + 1, rotulo, fm.card_rot)
        base = verde if cor_card in ("desvio", "desvio_proj") else cor_card
        ws.merge_range(linha + 1, c1, linha + 1, c1 + 1, "", fm.card(base, fmt))
        ws.write_formula(linha + 1, c1, formula, fm.card(base, fmt))
        if cor_card in ("desvio", "desvio_proj"):
            cel = xlsxwriter.utility.xl_rowcol_to_cell(linha + 1, c1)
            criterio = (f"=N({rec('L')})<0" if cor_card == "desvio"
                        else f'=AND({rec("M")}<>"",N({rec("M")})<{rec("H")})')
            ws.conditional_format(cel, {"type": "formula", "criteria": criterio,
                                        "format": fm.cf_vermelho})
        ws.set_row(linha, 18)
        ws.set_row(linha + 1, 30)

    # Totais por filial: total geral na linha fixa, filiais derramando abaixo
    ws.write_string("B12", "Totais por filial (Eq. Eucalipto)", fm.passo)
    cab = ["Filial", "Plano do mês", "Realizado do mês", "Plano até hoje", "Desvio até hoje",
           "Projeção de fechamento", "Ritmo necessário (m³/dia)", "MAPE"]
    for j, titulo in enumerate(cab):
        ws.write_string(12, 1 + j, titulo, fm.cab)
    ws.set_row(12, 32)
    ws.write_string("B14", "Total geral", fm.total)
    for col, formula, fmt in [
        ("C", f"={rec('H')}", fm.total), ("D", f"={rec('J')}", fm.total),
        ("E", f'=IF({cor}=0,"",{pmtd})', fm.total), ("F", f'=IF({cor}=0,"",{rec("L")})', fm.total_sinal),
        ("G", f"={rec('M')}", fm.total), ("H", f"={rec('O')}", fm.total),
        ("I", f'=IF(OR({cor}=0,N({pmtd})<=0),"",ABS({pmtd}-{rec(lm)})/{pmtd})', fm.total_pct),
    ]:
        ws.write_formula(f"{col}14", formula, fmt)

    R = 15
    a = lambda c: _a(f"{c}{R}")                   # noqa: E731
    rb = _a(f"Recebimento!$B${R0}")
    soma = lambda col: f"SUMIFS({_a(f'Recebimento!${col}${R0}')},{rb},{a('A')})"   # noqa: E731
    pm = f"{a('C')}*{cor}/{dias}"
    formulas = {
        "A": f'=SORT(UNIQUE(FILTER({rb},{rb}<>"")))',
        "B": f"=IFERROR(XLOOKUP({a('A')},{rf.fil_cod},{rf.fil_nome}),{a('A')})",
        "C": f"={soma('H')}",
        "D": f"={soma('J')}",
        # realizado até hoje (auxiliar oculta; J e K são dos cards)
        "M": f"={soma(lm)}",
        "E": f'=IF({cor}=0,"",{pm})',
        "F": f'=IF({cor}=0,"",{a("M")}-{pm})',
        # Projeção de fechamento digitada (soma da coluna M do Recebimento);
        # filial sem nenhuma digitação fica vazia.
        "G": (f'=IF(COUNTIFS({rb},{a("A")},{_a(f"Recebimento!$M${R0}")},">=0")=0,"",'
              f"SUMIFS({_a(f'Recebimento!$M${R0}')},{rb},{a('A')}))"),
        "H": (f'=IF({dias}-{cor}<=0,"",IF({a("C")}>0,IF({a("C")}-{a("M")}<0,0,'
              f'{a("C")}-{a("M")})/({dias}-{cor}),""))'),
        "I": f'=IF({cor}=0,"",IF({a("C")}>0,ABS({pm}-{a("M")})/({pm}),""))',
    }
    for col, formula in formulas.items():
        ws.write_dynamic_array_formula(f"{col}{R}", formula)
    fim = R + 40
    ws.conditional_format(f"B{R}:I{fim}", {"type": "formula", "criteria": f'=$A{R}<>""', "format": fm.cf_borda})
    for cod, fmt in fm.filial.items():
        ws.conditional_format(f"B{R}:B{fim}", {"type": "formula", "criteria": f'=$A{R}="{cod}"',
                                               "format": fmt, "stop_if_true": True})
    ws.conditional_format(f"B{R}:B{fim}", {"type": "formula", "criteria": f'=$A{R}<>""',
                                           "format": fm.filial_padrao})
    ws.set_column("A:A", 3, None, {"hidden": True})
    ws.set_column("B:B", 30)
    ws.set_column("C:H", 15, fm.num)
    ws.set_column("F:F", 15, fm.sinal)
    ws.set_column("I:I", 15, fm.pct)
    ws.set_column("J:K", 15)
    ws.set_column("M:M", 10, fm.num, {"hidden": True})
    ws.hide_gridlines(2)
    ws.set_landscape()
    ws.fit_to_pages(1, 0)
    ws.activate()


def _aba_contratos(ws, fm, rf, pedidos, proj, mats, filiais, mes, ano):
    cab = ["Filial", "Fornecedor", "BP", "Nº JUR", "Contrato SAP", "Pedido", "Material", "Unidade",
           "Status do contrato", "Início vigência", "Fim vigência", f"Projetado em {MESES_CURTO[mes]}/{ano}",
           "Volume projetado (Und. Bruta)", "Entregue no mês (Und. Bruta)", "Situação"]
    linhas = []
    for p in pedidos:
        c = p.contrato
        f = filiais.get(p.filial)
        v_proj = proj.get(p.id) or 0.0
        linhas.append((p.filial or "", [
            f"{f.sigla} — {f.nome} ({p.filial})" if f else (p.filial or ""),
            c.fornecedor.nome, c.fornecedor.bp, c.numero_jur or "", c.numero_contrato or "",
            p.numero_pedido or "", mats.get(c.material_codigo, (c.material_descricao or c.material_codigo, 1))[0],
            c.unidade_medida or "", c.get_status_contrato_display(), c.data_inicio, c.data_fim,
            "Sim" if v_proj else "Não", round(v_proj, 3) if v_proj else None,
        ]))
    linhas.sort(key=lambda x: (x[0], x[1][1].upper(), x[1][4], x[1][5]))
    for j, t in enumerate(cab):
        ws.write_string(0, j, t, fm.cab)
    ws.set_row(0, 32)
    for i, (_cod, l) in enumerate(linhas, 1):
        r = i + 1   # linha do Excel
        for j, v in enumerate(l):
            if v is None or v == "":
                continue
            if isinstance(v, date):
                ws.write_datetime(i, j, datetime(v.year, v.month, v.day), fm.data)
            elif isinstance(v, (int, float)):
                ws.write_number(i, j, v, fm.num)
            else:
                ws.write_string(i, j, str(v))
        ws.write_dynamic_array_formula(f"N{r}", f"=SUMIFS({rf.qtd},{rf.pedido},F{r},{rf.no_mes},1)", fm.num)
        ws.write_dynamic_array_formula(
            f"O{r}", f'=IF(AND(N(M{r})>0,N{r}>0),"Projetado e entregue",IF(N(M{r})>0,"Projetado, sem entrega",'
                     f'IF(N{r}<>0,"Entregue sem projeção","Sem projeção e sem entrega")))')
    n = len(linhas)
    if n:
        ws.autofilter(0, 0, n, len(cab) - 1)
        ws.conditional_format(1, 11, n, 11, {"type": "cell", "criteria": "==", "value": '"Não"',
                                             "format": fm.cf_sem_cad})
        ws.conditional_format(1, 14, n, 14, {"type": "text", "criteria": "begins with", "value": "Sem",
                                             "format": fm.cf_sem_cad})
    else:
        ws.write_string(1, 0, "Nenhum contrato vigente, projetado ou com entrega neste mês.")
    for j, w in enumerate([28, 36, 9, 10, 13, 13, 24, 8, 13, 11, 11, 13, 15, 15, 26]):
        ws.set_column(j, j, w)
    ws.freeze_panes(1, 2)


def _aba_como_atualizar(ws, fm, mes, ano):
    ws.write_string("B2", "Como atualizar esta planilha", fm.titulo)
    passos = [
        f"No SAP, exporte a ZCP015 de {MESES[mes].lower()}/{ano} em Excel, do jeito de sempre.",
        "Abra o export, selecione tudo (Ctrl+A) e copie (Ctrl+C).",
        "Aqui, vá à aba ZCP015, clique na célula A1, selecione tudo (Ctrl+A) e apague (Delete).",
        "Com a célula A1 selecionada, cole (Ctrl+V). O cabeçalho do SAP tem de ficar na linha 1.",
        "Pronto: Resumo, Recebimento e Contratos na base se recalculam sozinhos. Se não, aperte F9.",
        "Pedido que não está no Cadastro aparece como \"Sem cadastro\", em amarelo, com o nome do parceiro do SAP.",
        "O plano e a lista de contratos são do dia em que o arquivo foi gerado. Para trazer plano ou contrato "
        "novo, gere o arquivo de novo no app (Gestão de Contratos › Recebimento Diário › ↓ Excel).",
        "Cole sempre o export inteiro do mês, não só o dia: a aba ZCP015 é a fonte de tudo.",
    ]
    for i, texto in enumerate(passos):
        ws.write_string(3 + i * 2, 1, f"{i + 1}.", fm.passo)
        ws.write_string(3 + i * 2, 2, texto, fm.texto)
    ws.set_column("A:A", 2)
    ws.set_column("B:B", 4)
    ws.set_column("C:C", 110)
    ws.hide_gridlines(2)


@api_view(["GET"])
def exportar_recebimento_diario_xlsx(request):
    """GET ?exercicio=AAAA&periodo=M[&grupo&material&filial&unidade=eq|bruta]"""
    mes, ano, dias_no_mes = _periodo(request)
    unidade_eq = (request.GET.get("unidade") or "eq") != "bruta"
    filial_filtro = request.GET.get("filial") or ""
    materiais_filtro = _materiais_do_filtro(request)
    mats = _materiais()
    filiais = {f.codigo: f for f in Filial.objects.all()}

    filtros = []
    if request.GET.get("grupo"):
        filtros.append(f"grupo {request.GET['grupo']}")
    if request.GET.get("material"):
        filtros.append(f"material {mats.get(request.GET['material'], (request.GET['material'],))[0]}")
    if filial_filtro:
        f = filiais.get(filial_filtro)
        filtros.append(f"filial {f.sigla if f else filial_filtro}")
    filtros_txt = ", ".join(filtros)

    cad = _cadastro(mes, ano, filial_filtro, materiais_filtro, mats)
    plano_chave = _plano_por_chave(mes, ano, filial_filtro, materiais_filtro)
    fech_chave = _fechamento_por_chave(mes, ano, filial_filtro, materiais_filtro)
    rf = _Refs(len(cad), len(mats), len(filiais), len(materiais_filtro), len(plano_chave), len(fech_chave))
    pedidos, proj = _pedidos_da_base(mes, ano, dias_no_mes, filial_filtro, materiais_filtro)

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "use_future_functions": True})
    fm = _Formatos(wb)
    ws_resumo = wb.add_worksheet("Resumo")
    ws_rec = wb.add_worksheet("Recebimento")
    ws_ctr = wb.add_worksheet("Contratos na base")
    ws_zcp = wb.add_worksheet("ZCP015")
    ws_cad = wb.add_worksheet("Cadastro")
    ws_como = wb.add_worksheet("Como atualizar")
    ws_base = wb.add_worksheet("Base")

    _aba_zcp015(ws_zcp, fm, _zcp015_do_mes(mes, ano))
    _aba_cadastro(ws_cad, fm, cad, mats, filiais, plano_chave, fech_chave)
    _aba_base(ws_base, fm, rf, mes, ano, dias_no_mes, unidade_eq, filial_filtro, materiais_filtro)
    lm, r0 = _aba_recebimento(ws_rec, fm, rf, mes, ano, dias_no_mes, unidade_eq, filtros_txt)
    _aba_resumo(ws_resumo, fm, rf, mes, ano, lm, r0, filtros_txt)
    _aba_contratos(ws_ctr, fm, rf, pedidos, proj, mats, filiais, mes, ano)
    _aba_como_atualizar(ws_como, fm, mes, ano)
    wb.close()

    resp = HttpResponse(buf.getvalue(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="Recebimento_Diario_{MESES_CURTO[mes]}_{ano}.xlsx"'
    return resp


# GET de propósito: não grava nada no banco, só gera um arquivo em C:\Temp. Como
# POST, seria tratado como gravação — bloqueado no modo offline e sem acesso
# para quem só tem leitura —, e o PDF desse mesmo print funciona nos dois casos.
@api_view(["GET"])
def recebimento_diario_imagem(request):
    """📷 Print do Recebimento Diário em imagem: converte o PDF que o app acabou
    de gravar (C:\Temp\Recebimento_diario\Recebimento_Diario.pdf) em PNG de alta
    resolução, na mesma pasta (core/services/print_imagem.py). Caminhos fixos:
    nada vem da requisição."""
    from core.services import print_imagem as pi
    pdf = pi.PASTA_PRINTS / pi.NOME_PDF
    png = pi.PASTA_PRINTS / pi.NOME_PNG
    if not pdf.is_file():
        return Response({"detail": f"PDF do print não encontrado em {pdf}."}, status=404)
    try:
        info = pi.pdf_para_png(pdf, png)
    except PermissionError:
        return Response({"detail": f"Não foi possível gravar {png}: feche a imagem se estiver aberta "
                                   "e tente de novo."}, status=409)
    return Response({"caminho": str(png), **info})

