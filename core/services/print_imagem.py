"""
Imagem (PNG) do 📷 Print do Recebimento Diário (03/12/2026, pedido do usuário):
o mesmo print sai em PDF e em imagem.

O PDF vetorial continua sendo gerado pelo WebView2 (print_pdf em
src-tauri/src/lib.rs). A imagem é esse PDF rasterizado (pypdfium2), então os
dois saem idênticos. Resolução alta para o zoom não borrar: até 288 dpi (3×
o tamanho da tela), limitada a 16.000 px no lado maior e 120 milhões de pixels
— um relatório muito largo sai com resolução menor, mas inteiro.

PNG, não JPEG: texto e linhas finas ficam nítidos (o JPEG cria borrões em
volta das letras). No WhatsApp, mandar como DOCUMENTO: como foto, o WhatsApp
recomprime e reduz a imagem.
"""
import os
from pathlib import Path

# A mesma pasta do print_pdf (PASTA_PRINTS em src-tauri/src/lib.rs). Nomes
# FIXOS, sobrescritos a cada print: o robô do WhatsApp pega sempre os mesmos.
PASTA_PRINTS = Path(r"C:\Temp\Recebimento_diario")
NOME_PDF = "Recebimento_Diario.pdf"
NOME_PNG = "Recebimento_Diario.png"

ESCALA_MAX = 4.0          # sobre 72 pt/pol → 288 dpi (3× os 96 px/pol da tela)
MAX_LADO_PX = 16_000
MAX_PIXELS = 120_000_000


def escala_para(largura_pt, altura_pt):
    """Escala de renderização (1 = 72 dpi) dentro dos limites de tamanho."""
    return min(ESCALA_MAX, MAX_LADO_PX / max(largura_pt, altura_pt),
               (MAX_PIXELS / (largura_pt * altura_pt)) ** 0.5)


def pdf_para_png(pdf_path, png_path):
    """Rasteriza a 1ª página do PDF em PNG. Grava num arquivo temporário e
    troca no fim, para o robô nunca pegar uma imagem pela metade.
    Devolve {largura, altura, dpi}."""
    import pypdfium2 as pdfium

    pdf_path, png_path = Path(pdf_path), Path(png_path)
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        pagina = doc[0]
        largura_pt, altura_pt = pagina.get_size()
        escala = escala_para(largura_pt, altura_pt)
        img = pagina.render(scale=escala).to_pil()
    finally:
        doc.close()
    tmp = png_path.with_name(png_path.name + ".tmp")
    img.save(tmp, format="PNG", compress_level=6)
    os.replace(tmp, png_path)
    return {"largura": img.width, "altura": img.height, "dpi": round(72 * escala)}
