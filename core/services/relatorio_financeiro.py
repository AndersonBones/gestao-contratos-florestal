"""
Relatório Financeiro por fornecedor (aba Financeiro de Gestão de Contratos).

Parte das partidas FBL1N do fornecedor e entrega a posição de cada nota
fiscal — PAGO, A PAGAR ou VENCIDO — com os três cards do topo. Mesma regra de
documento das outras rotas de envio: a prévia do modal (HTML) e o PDF saem
da MESMA estrutura (`montar_relatorio_financeiro`), para o que se revisa ser o
que se envia. O documento é só o PDF — sem planilha, por decisão da área.

QUAIS PARTIDAS: as notas, não os pagamentos. No FBL1N o pagamento é um
documento à parte (ZP/KZ, positivo) que compensa as faturas; listá-lo como
"nota" duplicaria o valor pago e poria linhas sem NF no relatório. O que fica
é fatura, nota de crédito e estorno — e o estorno continua listado, com sinal
oposto, para a nota estornada não aparecer como paga.

SINAL: o valor sai do ponto de vista do fornecedor — a nota a receber
positiva (no SAP o crédito ao fornecedor vem negativo). É o número que ele
compara com a nota que emitiu.

STATUS de cada nota:
  PAGO     — compensada no SAP; a data de pagamento é a da compensação
  VENCIDO  — em aberto e já passou do vencimento líquido
  A PAGAR  — em aberto, ainda no prazo (ou sem vencimento informado)
São mutuamente exclusivos: os três cards somam o total das notas.
"""
from dataclasses import dataclass, field
from datetime import date

from core.services import tema
from core.services.relatorio_render import (
    _data, _esc, _marca_e_rodape, _num, _pdf_estilos, _pdf_tabela,
    _MARGEM_TOPO_MM,
)

# Tipos de documento de PAGAMENTO no FBL1N (ver a nota do topo).
TIPOS_PAGAMENTO = ("ZP", "KZ")

PAGO, A_PAGAR, VENCIDO = "PAGO", "A_PAGAR", "VENCIDO"
ROTULO_STATUS = {PAGO: "Pago", A_PAGAR: "A pagar", VENCIDO: "Vencido"}


@dataclass
class NotaFinanceira:
    status: str
    nota_fiscal: str
    documento_compras: object
    material: str
    data_lancamento: object
    vencimento: object
    data_pagamento: object
    valor: float
    texto: str
    tipo_documento: str = ""
    divisao: object = None


@dataclass
class RelatorioFinanceiro:
    conta: int
    fornecedor_nome: str
    periodo_rotulo: str
    posicao_em: date
    notas: list = field(default_factory=list)

    def _soma(self, status):
        return round(sum(n.valor for n in self.notas if n.status == status), 2)

    def _qtd(self, status):
        return sum(1 for n in self.notas if n.status == status)

    @property
    def pago(self):      return self._soma(PAGO)
    @property
    def a_pagar(self):   return self._soma(A_PAGAR)
    @property
    def vencido(self):   return self._soma(VENCIDO)
    @property
    def qtd_pago(self):    return self._qtd(PAGO)
    @property
    def qtd_a_pagar(self): return self._qtd(A_PAGAR)
    @property
    def qtd_vencido(self): return self._qtd(VENCIDO)
    @property
    def total(self):     return round(sum(n.valor for n in self.notas), 2)


def status_da_partida(p, hoje):
    if not p.em_aberto:
        return PAGO
    if p.vencimento_liquido and p.vencimento_liquido < hoje:
        return VENCIDO
    return A_PAGAR


def montar_relatorio_financeiro(conta, partidas, fornecedor_nome, periodo_rotulo,
                                hoje=None):
    """`partidas`: queryset de Fbl1nLancamento do fornecedor, já filtrado."""
    hoje = hoje or date.today()
    rel = RelatorioFinanceiro(conta=int(conta), fornecedor_nome=fornecedor_nome,
                              periodo_rotulo=periodo_rotulo, posicao_em=hoje)
    qs = (partidas.exclude(tipo_documento__in=TIPOS_PAGAMENTO)
                  .order_by("data_lancamento", "referencia", "numero_documento"))
    for p in qs:
        status = status_da_partida(p, hoje)
        rel.notas.append(NotaFinanceira(
            status=status,
            nota_fiscal=p.referencia or "",
            documento_compras=p.documento_compras,
            material=p.denom_material or "",
            data_lancamento=p.data_lancamento,
            vencimento=p.vencimento_liquido,
            data_pagamento=p.data_compensacao if status == PAGO else None,
            valor=round(-(p.montante or 0.0), 2),
            texto=p.texto or "",
            tipo_documento=p.tipo_documento or "",
            divisao=p.divisao,
        ))
    return rel


# =============================================================================
# HTML (prévia do modal)
# =============================================================================

_COR_STATUS = {PAGO: tema.VERDE_MEDIO, A_PAGAR: "#B7791F", VENCIDO: tema.VERMELHO}


def _card_html(rotulo, valor, qtd, cor):
    return (f'<td style="padding:8px 12px;border:1px solid {tema.DIVISORIA};'
            f'border-top:3px solid {cor};width:33%">'
            f'<div style="font-size:10px;color:{tema.TEXTO_SECUNDARIO}">{rotulo}</div>'
            f'<div style="font-size:16px;font-weight:700;color:{cor}">R$ {_num(valor) if valor else "0,00"}</div>'
            f'<div style="font-size:10px;color:{tema.TEXTO_SECUNDARIO}">{qtd} nota(s)</div></td>')


def montar_html_financeiro(rel):
    th = (f"background:{tema.CABECALHO_FUNDO};color:{tema.CABECALHO_TEXTO};"
          "font-size:10px;font-weight:600;padding:5px 7px;white-space:nowrap")
    td = f"padding:4px 7px;border-bottom:1px solid {tema.DIVISORIA};white-space:nowrap"
    cards = ("<table style='border-collapse:separate;border-spacing:6px 0;width:100%;"
             "margin:0 0 10px -6px'><tr>"
             + _card_html("Pago", rel.pago, rel.qtd_pago, _COR_STATUS[PAGO])
             + _card_html("A pagar", rel.a_pagar, rel.qtd_a_pagar, _COR_STATUS[A_PAGAR])
             + _card_html("Vencido", rel.vencido, rel.qtd_vencido, _COR_STATUS[VENCIDO])
             + "</tr></table>")
    cab = ["Status", "NFe", "Doc. Compras", "Material", "Dt. Lançamento",
           "Vencimento", "Dt. Pagamento", "Valor (R$)", "Texto"]
    linhas = []
    for n in rel.notas:
        cor = _COR_STATUS[n.status]
        linhas.append(
            "<tr>"
            f'<td style="{td};color:{cor};font-weight:600">{ROTULO_STATUS[n.status]}</td>'
            f'<td style="{td};font-weight:500">{_esc(n.nota_fiscal or "—")}</td>'
            f'<td style="{td}">{_esc(n.documento_compras or "—")}</td>'
            f'<td style="{td}">{_esc(n.material or "—")}</td>'
            f'<td style="{td}">{_data(n.data_lancamento)}</td>'
            f'<td style="{td}">{_data(n.vencimento)}</td>'
            f'<td style="{td}">{_data(n.data_pagamento)}</td>'
            f'<td style="{td};text-align:right{";color:" + tema.NEGATIVO if n.valor < 0 else ""}">{_num(n.valor)}</td>'
            f'<td style="{td};white-space:normal;color:{tema.TEXTO_SECUNDARIO}">{_esc(n.texto)}</td>'
            "</tr>")
    if not linhas:
        corpo = (f'<tr><td colspan="9" style="{td};color:{tema.TEXTO_SECUNDARIO}">'
                 "Nenhuma nota fiscal no filtro selecionado.</td></tr>")
    else:
        corpo = "".join(linhas) + (
            f'<tr><td colspan="7" style="{td};font-weight:700;background:{tema.TOTAL_FUNDO}">TOTAL</td>'
            f'<td style="{td};text-align:right;font-weight:700;background:{tema.TOTAL_FUNDO}">{_num(rel.total)}</td>'
            f'<td style="{td};background:{tema.TOTAL_FUNDO}"></td></tr>')
    return (
        f'<div style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;'
        f'font-size:12px;color:{tema.TEXTO}">'
        f'<div style="font-size:15px;font-weight:700">{_esc(rel.fornecedor_nome)}</div>'
        f'<div style="font-size:11px;color:{tema.TEXTO_SECUNDARIO};margin:0 0 10px">'
        f'BP {rel.conta} · período: {_esc(rel.periodo_rotulo)} · posição em '
        f'{_data(rel.posicao_em)}</div>'
        + cards +
        "<table style='border-collapse:collapse;width:100%'><thead><tr>"
        + "".join(f'<th style="{th};text-align:{"right" if h.startswith("Valor") else "left"}">{h}</th>'
                  for h in cab)
        + f"</tr></thead><tbody>{corpo}</tbody></table></div>")


# =============================================================================
# PDF
# =============================================================================

def montar_pdf_financeiro(rel):
    import io as _io
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    est = _pdf_estilos()
    buf = _io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(A4),
        leftMargin=8 * mm, rightMargin=8 * mm,
        topMargin=_MARGEM_TOPO_MM * mm, bottomMargin=9 * mm,
        title=f"Relatorio Financeiro - {rel.fornecedor_nome}",
    )
    largura = doc.width

    def cabecalho_rodape(canvas, documento):
        _marca_e_rodape(canvas, documento,
                        f"{rel.fornecedor_nome} - BP {rel.conta} - {rel.periodo_rotulo}")

    fluxo = [
        Paragraph(f"Relatorio Financeiro - {_esc(rel.fornecedor_nome)}", est["titulo"]),
        Paragraph(f"BP {rel.conta} - periodo: {_esc(rel.periodo_rotulo)} - "
                  f"posicao em {_data(rel.posicao_em)}", est["sub"]),
    ]

    # -- Cards: uma tabela de 3 celulas, cada uma com rotulo / valor / qtd.
    rot = ParagraphStyle("card_rot", fontName="Helvetica", fontSize=8,
                         textColor=colors.HexColor(tema.TEXTO_SECUNDARIO))

    def card(rotulo, valor, qtd, status):
        cor = colors.HexColor(_COR_STATUS[status])
        val = ParagraphStyle(f"card_v_{status}", fontName="Helvetica-Bold",
                             fontSize=14, leading=17, textColor=cor)
        return [Paragraph(rotulo, rot),
                Paragraph(f"R$ {_num(valor) if valor else '0,00'}", val),
                Paragraph(f"{qtd} nota(s)", rot)]

    cards = Table([[card("Pago", rel.pago, rel.qtd_pago, PAGO),
                    card("A pagar", rel.a_pagar, rel.qtd_a_pagar, A_PAGAR),
                    card("Vencido", rel.vencido, rel.qtd_vencido, VENCIDO)]],
                  colWidths=[largura / 3 - 4] * 3)
    estilo_cards = [
        ("BOX", (i, 0), (i, 0), 0.5, colors.HexColor(tema.DIVISORIA_PDF))
        for i in range(3)
    ] + [
        ("LINEABOVE", (i, 0), (i, 0), 2.5, colors.HexColor(_COR_STATUS[s]))
        for i, s in enumerate((PAGO, A_PAGAR, VENCIDO))
    ] + [("VALIGN", (0, 0), (-1, -1), "TOP"),
         ("LEFTPADDING", (0, 0), (-1, -1), 8),
         ("TOPPADDING", (0, 0), (-1, -1), 5),
         ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]
    cards.setStyle(TableStyle(estilo_cards))
    fluxo += [cards, Spacer(1, 8)]

    fluxo.append(Paragraph("Notas fiscais", est["secao"]))
    if not rel.notas:
        fluxo.append(Paragraph("Nenhuma nota fiscal no filtro selecionado.", est["base"]))
    else:
        cab = ["Status", "NFe", "Doc. Compras", "Material", "Dt. Lancamento",
               "Vencimento", "Dt. Pagamento", "Valor (R$)", "Texto"]
        esquerda = (0, 1, 2, 3, 4, 5, 6, 8)
        dados = [[Paragraph(h, est["cab_esq"] if i in esquerda else est["cab"])
                  for i, h in enumerate(cab)]]
        cores = []
        for n in rel.notas:
            linha = len(dados)
            dados.append([
                ROTULO_STATUS[n.status],
                Paragraph(_esc(n.nota_fiscal or "-"), est["base"]),
                str(n.documento_compras or "-"),
                Paragraph(_esc(n.material or "-"), est["base"]),
                _data(n.data_lancamento), _data(n.vencimento),
                _data(n.data_pagamento), _num(n.valor),
                Paragraph(_esc(n.texto), est["base"]),
            ])
            cores.append(("TEXTCOLOR", (0, linha), (0, linha),
                          colors.HexColor(_COR_STATUS[n.status])))
            cores.append(("FONTNAME", (0, linha), (0, linha), "Helvetica-Bold"))
            if n.valor < 0:
                cores.append(("TEXTCOLOR", (7, linha), (7, linha),
                              colors.HexColor(tema.NEGATIVO)))
        dados.append(["TOTAL", "", "", "", "", "", "", _num(rel.total), ""])
        prop = [0.06, 0.08, 0.08, 0.17, 0.07, 0.07, 0.07, 0.09, 0.31]
        t = _pdf_tabela(dados, [largura * x for x in prop],
                        colunas_esquerda=esquerda, destacar_ultima=True)
        t.setStyle(TableStyle(cores))
        fluxo.append(t)

    doc.build(fluxo, onFirstPage=cabecalho_rodape, onLaterPages=cabecalho_rodape)
    return buf.getvalue()
