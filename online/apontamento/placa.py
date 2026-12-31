"""
Foto da placa do caminhão no apontamento.

- ler_placa(): acha a placa na foto e lê os caracteres (fast-alpr: detector
  YOLOv9-s 608 px + OCR CCT-s v2, ONNX na CPU). Lê a foto inteira e, se não
  resolver, o centro e uma grade 3×3 de recortes (do centro para fora), e fica com a
  placa mais votada — a foto é do caminhão inteiro, a placa sai pequena e
  some quando a foto inteira é reduzida para o detector. Os modelos (~33 MB)
  baixam uma vez para o cache do usuário do servidor. Sem a biblioteca,
  devolve None e o operador digita.
- normalizar_placa(): só formato brasileiro — antigo (ABC1234) ou Mercosul
  (ABC1D23) — corrigindo as trocas típicas do OCR pela posição (O↔0, I↔1…).
- carimbar(): grava NA FOTO a localização e a data/hora:
    * nos metadados EXIF (GPS e DateTimeOriginal — o que visualizadores de
      foto e mapas leem);
    * impressos numa faixa na própria imagem (sobrevive a WhatsApp, print
      etc., que apagam os metadados).
- gps_do_exif(): localização que já venha na foto (câmera nativa), se vier.
"""
import io
import logging
import re
import threading
from collections import defaultdict
from datetime import datetime
from fractions import Fraction

from PIL import Image, ImageDraw, ImageFont, ImageOps

log = logging.getLogger(__name__)

ANTIGA = re.compile(r"^[A-Z]{3}[0-9]{4}$")
MERCOSUL = re.compile(r"^[A-Z]{3}[0-9][A-Z][0-9]{2}$")

_PARA_LETRA = {"0": "O", "1": "I", "2": "Z", "4": "A", "5": "S", "6": "G", "7": "T", "8": "B"}
_PARA_NUMERO = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "A": "4", "S": "5", "G": "6",
                "T": "7", "B": "8"}


def normalizar_placa(texto, corrigir_ocr=False):
    """Validador de placa brasileira: antiga (ABC1234) ou Mercosul
    (ABC1D23). Devolve só letras e números em maiúsculas, ou None se não for
    placa válida.

    corrigir_ocr=True (só para o que a FOTO leu): corrige as trocas típicas
    do OCR pela posição (O↔0, I↔1, B↔8…). O que o operador DIGITA é validado
    sem correção — "ABCD123" é inválida, não vira ABC0123."""
    s = re.sub(r"[^A-Z0-9]", "", (texto or "").upper())
    if len(s) != 7:
        return None
    if ANTIGA.match(s) or MERCOSUL.match(s):
        return s
    if not corrigir_ocr:
        return None
    letras = "".join(_PARA_LETRA.get(c, c) for c in s[:3])
    num = _PARA_NUMERO.get(s[3], s[3])
    fim = "".join(_PARA_NUMERO.get(c, c) for c in s[5:])
    # 5º caractere: letra no Mercosul, número na antiga — fica o que o OCR leu
    # se for válido, senão tenta as duas formas.
    for quinto in (s[4], _PARA_LETRA.get(s[4], s[4]), _PARA_NUMERO.get(s[4], s[4])):
        p = letras + num + quinto + fim
        if ANTIGA.match(p) or MERCOSUL.match(p):
            return p
    return None


def formatar_placa(p):
    """ABC-1234 (antiga) ou ABC1D23 (Mercosul)."""
    if p and ANTIGA.match(p):
        return f"{p[:3]}-{p[3:]}"
    return p or ""


# ── Leitura (OCR) ────────────────────────────────────────────────────────────

_alpr = None
_trava = threading.Lock()

# Medido em 20/11/2026 nas fotos de teste (placa na tela do PC a 70 cm): o
# detector t-384 não achava a placa na foto inteira (BRA2A26 só nos
# recortes); o s-608 com o OCR cct-s-v2 lê na foto inteira. ~0,8 s por
# passada do detector no servidor (1 núcleo ARM), ~0,08 s por leitura do OCR.
DETECTOR = "yolo-v9-s-608-license-plate-end2end"
OCR = "cct-s-v2-global-model"
# Confiança média do OCR a partir da qual uma leitura é "confiável".
CONFIANCA_BASTA = 0.95
# Confiança mínima do PIOR caractere para a leitura valer. A média esconde o
# caractere chutado: em 12/12/2026, nas fotos de teste reduzidas até a placa
# ter 28–35 px, o OCR devolvia placas válidas e erradas com média 0,7–0,9
# (UAG1172 no lugar de UAU1A72); com este corte as leituras erradas caíram
# de 16 para 3 em 84 fotos, perdendo 1 acerto.
CONFIANCA_MIN_CARACTERE = 0.6
# Grade de recortes quando a foto inteira não resolve: 3×3, cada recorte com
# 45% do lado (sobreposição — a placa na divisa aparece inteira em um deles).
# Medido em 12/12/2026 (fotos de teste reduzidas e coladas numa foto do
# tamanho enviado, 2048 px): placa de 45 px de largura 14 de 14 (antes 7),
# de 35 px 9 de 14 (antes 4); abaixo de ~30 px não há o que ler.
GRADE = 3
LADO_RECORTE = 0.45


def _leitor():
    global _alpr
    if _alpr is None:
        with _trava:
            if _alpr is None:
                from fast_alpr import ALPR   # import pesado: só quando a 1ª foto chega
                _alpr = ALPR(detector_model=DETECTOR, ocr_model=OCR)
    return _alpr


def _recortes(img):
    """(recorte, (x, y) do canto dele na foto): a foto inteira, o centro
    (80% × 60%: a placa grande, de perto, que não cabe inteira num recorte da
    grade) e a grade GRADE×GRADE, do centro para fora (a placa costuma estar
    perto do meio da foto)."""
    w, h = img.size
    yield img, (0, 0)
    x0, y0 = int(w * .1), int(h * .2)
    yield img.crop((x0, y0, int(w * .9), int(h * .8))), (x0, y0)
    rw, rh = int(w * LADO_RECORTE), int(h * LADO_RECORTE)
    xs = [round(i * (w - rw) / (GRADE - 1)) for i in range(GRADE)]
    ys = [round(i * (h - rh) / (GRADE - 1)) for i in range(GRADE)]
    caixas = [(x, y, x + rw, y + rh) for y in ys for x in xs]
    caixas.sort(key=lambda c: abs(c[0] + rw / 2 - w / 2) / w + abs(c[1] + rh / 2 - h / 2) / h)
    for c in caixas:
        yield img.crop(c), c[:2]


def _confiancas(conf):
    if isinstance(conf, (list, tuple)):
        return [float(c) for c in conf] or [0.0]
    try:
        return [float(c) for c in conf]   # numpy
    except TypeError:
        return [float(conf)]


def _leituras(leitor, img):
    """[(placa válida, confiança média do OCR, confiança da detecção, largura
    da placa em px, caixa (x1, y1, x2, y2) no recorte ou None)] de uma
    imagem — só as leituras com todos os caracteres acima do mínimo. Os
    recortes não são redimensionados: a largura vale em pixels da foto,
    comparável entre recortes."""
    import numpy as np
    bgr = np.array(img)[:, :, ::-1].copy()
    saida = []
    for r in leitor.predict(bgr):
        if not r.ocr or not r.ocr.text:
            continue
        confs = _confiancas(r.ocr.confidence)
        if min(confs) < CONFIANCA_MIN_CARACTERE:
            continue
        placa = normalizar_placa(r.ocr.text, corrigir_ocr=True)
        if placa:
            det = float(getattr(r.detection, "confidence", 1.0) or 1.0)
            caixa = getattr(r.detection, "bounding_box", None)
            largura = float(caixa.x2 - caixa.x1) if caixa is not None else 1.0
            xyxy = (int(caixa.x1), int(caixa.y1), int(caixa.x2), int(caixa.y2)) if caixa is not None else None
            saida.append((placa, sum(confs) / len(confs), det, max(largura, 1.0), xyxy))
    return saida


def ler_placa(imagem):
    """(placa, confiança 0–1) da placa da foto (PIL.Image), ou (None, None)
    se não achou/não leu — o operador digita. Ver ler_placa_e_caixa()."""
    return ler_placa_e_caixa(imagem)[:2]


def ler_placa_e_caixa(imagem):
    """(placa, confiança 0–1, caixa) — a caixa (x1, y1, x2, y2) é onde a placa
    escolhida está na foto já endireitada pelo EXIF (a maior leitura dela),
    para o carimbo mostrá-la ampliada; (None, None, None) se não leu.

    Foto inteira primeiro; com leitura confiável (≥ CONFIANCA_BASTA), para
    aí. Senão lê os recortes e cada placa válida soma votos (confiança do
    OCR × da detecção). Fica a de maior votos × largura²: com mais de uma
    placa na foto (outro caminhão na fila, atrás), vale a MAIOR — o caminhão
    enquadrado —, e não a pequena que aparece em mais recortes sobrepostos;
    leituras diferentes da mesma placa têm a mesma largura e os votos
    decidem. Para antes do fim da grade quando a mesma placa já foi lida com
    confiança em dois recortes."""
    try:
        leitor = _leitor()
    except Exception as e:   # biblioteca ausente ou modelo indisponível
        log.warning("Leitor de placa indisponível: %s", e)
        return None, None, None
    # A câmera nativa grava a foto deitada com a rotação no EXIF: sem
    # endireitar, o detector vê a placa de lado.
    img = ImageOps.exif_transpose(imagem).convert("RGB")
    votos, conf_ocr, confiaveis, largura, caixa = defaultdict(float), {}, defaultdict(int), {}, {}
    try:
        for i, (recorte, (ox, oy)) in enumerate(_recortes(img)):
            for placa, conf, det, larg, xyxy in _leituras(leitor, recorte):
                votos[placa] += conf * det
                if larg >= largura.get(placa, 0.0):
                    largura[placa] = larg
                    caixa[placa] = (xyxy[0] + ox, xyxy[1] + oy, xyxy[2] + ox, xyxy[3] + oy) if xyxy else None
                conf_ocr[placa] = max(conf_ocr.get(placa, 0.0), conf)
                confiaveis[placa] += conf >= CONFIANCA_BASTA
            if i == 0 and conf_ocr and max(conf_ocr.values()) >= CONFIANCA_BASTA:
                break
            if i > 0 and confiaveis and max(confiaveis.values()) >= 2:
                break
    except Exception as e:
        log.warning("Falha ao ler a placa: %s", e)
    if not votos:
        return None, None, None
    placa = max(votos, key=lambda p: votos[p] * largura[p] ** 2)
    return placa, round(conf_ocr[placa], 3), caixa.get(placa)


# ── Metadados e carimbo ──────────────────────────────────────────────────────

def _racional(v):
    from PIL.TiffImagePlugin import IFDRational
    f = Fraction(v).limit_denominator(1_000_000)
    return IFDRational(f.numerator, f.denominator)


def _graus(v):
    v = abs(v)
    g = int(v)
    m = int((v - g) * 60)
    s = round(((v - g) * 60 - m) * 60, 4)
    return (_racional(g), _racional(m), _racional(s))


def gps_do_exif(imagem):
    """(lat, lon) gravados na foto pela câmera, se houver."""
    try:
        gps = imagem.getexif().get_ifd(0x8825)
        if not gps or 2 not in gps or 4 not in gps:
            return None

        def dec(valor, ref):
            g, m, s = (float(x) for x in valor)
            d = g + m / 60 + s / 3600
            return -d if ref in ("S", "W") else d
        return dec(gps[2], gps.get(1, "N")), dec(gps[4], gps.get(3, "E"))
    except Exception:
        return None


def _fonte(tamanho):
    for nome in ("DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            return ImageFont.truetype(nome, tamanho)
        except OSError:
            continue
    return ImageFont.load_default(size=tamanho)


def _placa_ampliada(img, caixa, largura):
    """Recorte da placa (com folga) da foto em resolução cheia, ampliado para
    `largura` px — a foto é do caminhão inteiro e, reduzida a lado_max, a
    placa fica pequena demais para quem confere."""
    x1, y1, x2, y2 = caixa
    fx, fy = (x2 - x1) * .25, (y2 - y1) * .6
    rec = img.crop((max(0, int(x1 - fx)), max(0, int(y1 - fy)),
                    min(img.width, int(x2 + fx)), min(img.height, int(y2 + fy))))
    if rec.width < 2 or rec.height < 2:
        return None
    return rec.resize((largura, max(1, round(rec.height * largura / rec.width))), Image.LANCZOS)


def carimbar(imagem, latitude, longitude, precisao_m, quando, linhas_extra=(), lado_max=1600, caixa_placa=None):
    """JPEG (bytes) da foto com a localização e a data/hora gravadas no EXIF
    e impressas numa faixa embaixo. `quando` é datetime com fuso (o do
    servidor ao receber). Com `caixa_placa` (de ler_placa_e_caixa), a placa
    é marcada na foto e aparece ampliada na faixa (12/12/2026)."""
    cheia = ImageOps.exif_transpose(imagem).convert("RGB")
    img = cheia.copy()
    img.thumbnail((lado_max, lado_max))
    w, h = img.size
    w0 = cheia.width
    ampliada = _placa_ampliada(cheia, caixa_placa, max(1, min(w - w // 24, max(240, w // 2)))) if caixa_placa else None
    if caixa_placa:
        k = w / w0
        x1, y1, x2, y2 = (round(v * k) for v in caixa_placa)
        borda = max(2, w // 300)
        ImageDraw.Draw(img).rectangle((x1 - borda * 2, y1 - borda * 2, x2 + borda * 2, y2 + borda * 2),
                                      outline=(255, 210, 0), width=borda)
    fonte = _fonte(max(14, w // 48))
    com_gps = latitude is not None and longitude is not None
    texto = [f"{quando:%d/%m/%Y %H:%M:%S} (UTC{quando:%z}"[:-2] + ":" + f"{quando:%z}"[-2:] + ")",
             f"Lat {latitude:.6f}  Lon {longitude:.6f}  ± {precisao_m:.0f} m" if com_gps
             else "Localização não obtida (GPS negado, desligado ou sem sinal)", *linhas_extra]
    alt_linha = int(fonte.size * 1.35)
    margem = fonte.size // 2
    alt_placa = ampliada.height + margem if ampliada else 0
    faixa = alt_placa + alt_linha * len(texto) + fonte.size
    final = Image.new("RGB", (w, h + faixa), (0, 0, 0))
    final.paste(img, (0, 0))
    if ampliada:
        final.paste(ampliada, (margem, h + margem))
    d = ImageDraw.Draw(final)
    for i, t in enumerate(texto):
        d.text((margem, h + alt_placa + margem + i * alt_linha), t, fill=(255, 255, 255), font=fonte)

    exif = Image.Exif()
    data_exif = quando.strftime("%Y:%m:%d %H:%M:%S")
    exif[0x0132] = data_exif                                   # DateTime
    exif[0x010F] = "FS Portal de Campo"                        # Make (origem)
    sub = exif.get_ifd(0x8769)
    sub[0x9003] = data_exif                                    # DateTimeOriginal
    sub[0x9011] = quando.strftime("%z")[:3] + ":" + quando.strftime("%z")[3:]   # OffsetTimeOriginal
    saida = io.BytesIO()
    if not com_gps:                                            # sem bloco GPS no EXIF
        final.save(saida, "JPEG", quality=85, exif=exif)
        return saida.getvalue()
    gps = exif.get_ifd(0x8825)
    gps[0] = b"\x02\x03\x00\x00"                               # GPSVersionID
    gps[1] = "N" if latitude >= 0 else "S"
    gps[2] = _graus(latitude)
    gps[3] = "E" if longitude >= 0 else "W"
    gps[4] = _graus(longitude)
    gps[31] = _racional(round(float(precisao_m), 1))           # GPSHPositioningError (m)
    utc = quando.astimezone(__import__("datetime").timezone.utc)
    gps[7] = (_racional(utc.hour), _racional(utc.minute), _racional(utc.second))   # GPSTimeStamp
    gps[29] = utc.strftime("%Y:%m:%d")                         # GPSDateStamp
    final.save(saida, "JPEG", quality=85, exif=exif)
    return saida.getvalue()


def ler_exif_carimbo(jpeg):
    """(lat, lon, DateTimeOriginal) do EXIF que carimbar() gravou — usado
    nos testes e para conferir uma foto baixada."""
    img = Image.open(io.BytesIO(jpeg))
    ll = gps_do_exif(img)
    original = img.getexif().get_ifd(0x8769).get(0x9003)
    return (*(ll or (None, None)), original)


def abrir_imagem(arquivo, limite_mb=15):
    """PIL.Image do upload; ValueError se não for imagem ou for grande demais."""
    dados = arquivo.read()
    if len(dados) > limite_mb * 1024 * 1024:
        raise ValueError(f"Foto maior que {limite_mb} MB.")
    try:
        img = Image.open(io.BytesIO(dados))
        img.load()
    except Exception:
        raise ValueError("O arquivo enviado não é uma foto.")
    return img


__all__ = ["normalizar_placa", "formatar_placa", "ler_placa", "ler_placa_e_caixa", "carimbar", "gps_do_exif", "ler_exif_carimbo",
           "abrir_imagem", "datetime"]
