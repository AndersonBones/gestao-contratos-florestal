"""Excel do botão "↓ Exportar" de Parceiros de Negócio: cadastro e contato.

Uma linha por parceiro, com os contratos vigentes (fim hoje ou depois) para
saber com quem a FS está trabalhando agora. Pedido de 10/12/2026.
"""
import io
from collections import defaultdict

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from core.models import Contrato, Fornecedor
from core.services.filiais_fs import formatar_cnpj

COLUNAS = [  # (título, largura)
    ("BP", 10), ("Nome", 42), ("Tipo", 15), ("CNPJ/CPF", 20), ("Status", 9),
    ("Localização", 22), ("E-mails", 45), ("Telefones", 32), ("Nomes no SGF", 30),
    ("Contratos vigentes", 30), ("Vigência mais longa até", 14), ("Total de contratos", 10),
    ("Cadastrado em", 13),
]
_QUEBRA = {"E-mails", "Telefones", "Nomes no SGF", "Contratos vigentes"}
VERDE = "1B7754"


def formatar_doc(digitos):
    """CNPJ 00.000.000/0000-00, CPF 000.000.000-00; o resto como veio."""
    d = str(digitos or "")
    if len(d) == 11 and d.isdigit():
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    return formatar_cnpj(d)


def _linhas(parceiros):
    hoje = timezone.localdate()
    contratos = defaultdict(list)
    for c in Contrato.objects.filter(fornecedor__in=parceiros).only(
            "fornecedor_id", "numero_jur", "numero_contrato", "data_fim"):
        contratos[c.fornecedor_id].append(c)
    rotulo_tipo = dict(Fornecedor.TIPOS)
    for f in parceiros:
        cs = contratos.get(f.id, [])
        vigentes = [c for c in cs if c.data_fim and c.data_fim >= hoje]
        numeros = sorted({c.numero_jur or c.numero_contrato for c in vigentes} - {None, ""})
        fim = max((c.data_fim for c in vigentes), default=None)
        yield [
            f.bp, f.nome, rotulo_tipo.get(f.tipo, f.tipo), formatar_doc(f.cnpj_cpf), f.status,
            f.localizacao or "", f.email or "", f.telefone or "", ", ".join(f.nomes_sgf or []),
            ", ".join(numeros), fim, len(cs), timezone.localtime(f.criado_em).date() if f.criado_em else None,
        ]


def planilha_parceiros(parceiros):
    """(bytes do .xlsx, nome do arquivo)."""
    parceiros = list(parceiros.order_by("tipo", "nome"))
    wb = Workbook()
    ws = wb.active
    ws.title = "Parceiros"
    ws.append([t for t, _ in COLUNAS])
    for linha in _linhas(parceiros):
        ws.append(linha)
    for cel in ws[1]:
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor=VERDE)
        cel.alignment = Alignment(vertical="center", wrap_text=True)
    for i, (titulo, largura) in enumerate(COLUNAS, 1):
        ws.column_dimensions[get_column_letter(i)].width = largura
        quebra = titulo in _QUEBRA
        for (cel,) in ws.iter_rows(min_row=2, min_col=i, max_col=i):
            cel.alignment = Alignment(vertical="top", wrap_text=quebra)
            if titulo in ("Vigência mais longa até", "Cadastrado em"):
                cel.number_format = "DD/MM/YYYY"
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), f"parceiros_de_negocio_{timezone.localdate():%Y%m%d}.xlsx"
