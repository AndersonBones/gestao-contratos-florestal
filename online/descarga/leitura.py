"""Leitura do ticket de descarga pela foto (OCR local, sem serviço externo).

Lê os campos que a transportadora digitaria — data/hora da descarga e a
medição (nota vendida em m³) ou o peso líquido (em t) — e confere se a nota
e a placa da carga aparecem no ticket. Não existe modelo por cliente: procura rótulos e padrões
que todo ticket tem, e só devolve um valor quando ele se confirma:

- peso: a balança imprime bruto, tara e líquido; o trio que fecha
  (bruto − tara = líquido) é a confirmação. Sem trio, o número do rótulo
  "líquido"/"recebido".
- medição: o formulário "Controle de Recebimento de Biomassas" da Bunge
  (igual em todas as filiais) traz C, A, L, E e a metragem total escritos à
  mão; o total só vale se bater com [(E/2)+A]×L×C (ou se for lido com a
  vírgula e não houver fórmula para contrariar).
- data: a do rótulo do ticket (DATA, entrada/saída, pesagem), entre a
  emissão da nota e 20 dias depois — nunca a emissão da NF;
- placa: a do rótulo "PLACA", corrigida pela posição; confere com a
  placa apontada tolerando as trocas do OCR.

O que não se confirma fica em branco para digitar. Motor: RapidOCR
(PP-OCRv5 mobile, latino) com os modelos em descarga/modelos/ — sem
download na hora (proxy). Ver README, "Leitura do ticket pela foto".
"""
import re
import threading
import unicodedata
from datetime import date, timedelta
from pathlib import Path

MODELOS = Path(__file__).resolve().parent / "modelos"
LADO_MAX = 2400            # a foto é reduzida a isto antes da leitura

_motor = None
_trava_motor = threading.Lock()
_trava_leitura = threading.Lock()     # uma leitura por vez: cada uma usa ~1 núcleo e ~400 MB


def _ocr():
    global _motor
    if _motor is None:
        with _trava_motor:
            if _motor is None:
                from rapidocr import EngineType, LangRec, ModelType, OCRVersion, RapidOCR  # import pesado
                params = {
                    "Det.ocr_version": OCRVersion.PPOCRV5, "Rec.ocr_version": OCRVersion.PPOCRV5,
                    "Det.model_type": ModelType.MOBILE, "Rec.model_type": ModelType.MOBILE,
                    "Det.engine_type": EngineType.ONNXRUNTIME, "Rec.engine_type": EngineType.ONNXRUNTIME,
                    "Cls.engine_type": EngineType.ONNXRUNTIME, "Rec.lang_type": LangRec.LATIN,
                }
                locais = {"Det.model_path": "ch_PP-OCRv5_det_mobile.onnx",
                          "Cls.model_path": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
                          "Rec.model_path": "latin_PP-OCRv5_rec_mobile.onnx"}
                for chave, nome in locais.items():
                    if (MODELOS / nome).exists():
                        params[chave] = str(MODELOS / nome)
                _motor = RapidOCR(params=params)
    return _motor


def norm(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def ler_textos(img):
    """[(x0, y0, x1, y1, texto, confiança)] da imagem PIL (RGB)."""
    import numpy as np
    r = _ocr()(np.array(img))
    out = []
    for caixa, txt, conf in zip(r.boxes if r.txts else [], r.txts or [], r.scores or []):
        xs, ys = [p[0] for p in caixa], [p[1] for p in caixa]
        out.append((min(xs), min(ys), max(xs), max(ys), txt, float(conf)))
    return out


ANCORAS = re.compile(r"ticket|peso|liquid|bruto|tara|placa|nota|fiscal|data|metragem|comprimento|altura|largura|"
                     r"umidade|recebimento|balanc|entrada|saida|produto|motorista|biomassa|fornecedor|cavaco|lenha")


def orientar(img):
    """Gira a foto para o texto ficar de pé: conta os rótulos de ticket com a
    caixa na horizontal em 0°, 90°, 270° e 180° (cópia reduzida). O OCR lê
    texto de lado também — por isso só vale caixa deitada."""
    melhor = (-1, 0)
    for ang in (0, 90, 270, 180):
        peq = img.rotate(ang, expand=True)
        peq.thumbnail((1100, 1100))
        n = sum(1 for x0, y0, x1, y1, txt, _ in ler_textos(peq)
                if ANCORAS.search(norm(txt)) and (x1 - x0) > 1.5 * (y1 - y0))
        if n > melhor[0]:
            melhor = (n, ang)
        if ang == 0 and n >= 5:
            break
    return img.rotate(melhor[1], expand=True) if melhor[1] else img


# ── Números escritos à mão (formulário da Bunge) ─────────────────────────────
# Trocas típicas do OCR em algarismo manuscrito.
_TROCA = str.maketrans({"/": "1", "|": "1", "l": "1", "I": "1", "i": "1", "S": "5", "s": "5", "O": "0",
                        "o": "0", "C": "0", "D": "0", "B": "8", "Z": "2", "z": "2", "G": "6", "q": "9", "g": "9"})
_NUM = re.compile(r"[0-9/|lIiSsOoCDBZzGqg]{1,4}[.,][0-9/|lIiSsOoCDBZzGqg]{1,3}")
_INTEIRO = re.compile(r"[0-9/|lIiSsOoCDBZzGqg]{2,5}")


def numero(txt, minimo, maximo):
    """(valor, forte) do 1º número plausível. forte = lido com vírgula/ponto;
    sem separador ("1235") tenta pôr a vírgula — palpite, só vale confirmado."""
    limpo = (txt or "").replace(" ", "")
    for m in _NUM.finditer(limpo):
        try:
            v = float(m.group(0).translate(_TROCA).replace(",", "."))
        except ValueError:
            continue
        if minimo <= v <= maximo:
            return v, True
    for m in _INTEIRO.finditer(limpo):
        s = m.group(0).translate(_TROCA)
        if s.isdigit():
            for div in (100, 10):
                v = int(s) / div
                if minimo <= v <= maximo:
                    return v, False
    return None


def valor_do_rotulo(itens, rot, minimo, maximo, conv=numero):
    """Valor de um rótulo: depois de ":" no mesmo texto, na mesma linha à
    direita (a mais próxima na vertical) ou logo abaixo."""
    x0, y0, x1, y1, txt, _ = rot
    h = max(8, y1 - y0)
    depois = txt.split(":", 1)[1] if ":" in txt else ""
    v = conv(depois, minimo, maximo)
    if v is not None:
        return v
    cy = (y0 + y1) / 2
    cands = []
    for b in itens:
        if b is rot:
            continue
        dy = abs((b[1] + b[3]) / 2 - cy)
        mesma_linha = dy < 0.8 * h and b[0] > x0
        abaixo = 0 < b[1] - y1 < 2.5 * h and abs(b[0] - x0) < 8 * h
        if mesma_linha or abaixo:
            v = conv(b[4], minimo, maximo)
            if v is not None:
                cands.append(((dy, b[0] - x1) if mesma_linha else (5 * h + b[1] - y1, abs(b[0] - x0)), v))
    return min(cands)[1] if cands else None


_CAMPOS_BUNGE = {
    "C": (re.compile(r"comprim"), 6.0, 22.0),
    "A": (re.compile(r"altura"), 1.0, 4.5),
    "L": (re.compile(r"largura"), 1.8, 3.3),
    "E": (re.compile(r"excesso"), 0.0, 2.0),
    "total": (re.compile(r"metragem\s*tot"), 20.0, 250.0),
}


# Medição da Bunge × volume da nota: entre −4% e +21% em 98% das 960 notas
# medidas (mediana +6%). Total fora de −8%…+25% é algarismo trocado. Sem o
# volume da nota, a faixa de uma carga de cavaco.
FAIXA_MEDICAO = (-0.08, 0.25)
FAIXA_SEM_NOTA = (85.0, 160.0)
# "(m³)" ao lado do total, que o OCR lê "(my)", "(rm2)", "(m))"…
_UNIDADE = re.compile(r"\(\s*[mrn][^)\d]{0,3}\)+|\[\s*m[^\]]{0,3}\]|m[³3²2]")
_NUMERO_TOTAL = re.compile(r"(\d{2,3})[.,](\d{1,3})(?!\d)")


def na_faixa_da_nota(v, volume_nf):
    if not volume_nf:
        return FAIXA_SEM_NOTA[0] <= v <= FAIXA_SEM_NOTA[1]
    return FAIXA_MEDICAO[0] <= v / volume_nf - 1 <= FAIXA_MEDICAO[1]


def numeros_do_total(txt):
    """Candidatos a total num texto: tira o "(m³)", lê ")", "]", "|", "/"
    como o "1" manuscrito e, se faltou a centena ("06,68"), tenta com 1."""
    s = _UNIDADE.sub(" ", norm(txt))
    s = re.sub(r"[)\]|/!il](?=[\d)\]|/!il,.]*\d)", "1", s).replace(" ", "")
    out = []
    for m in _NUMERO_TOTAL.finditer(s):
        inteiro, dec = m.group(1), m.group(2)
        for alt in (f"{inteiro}.{dec}", f"1{inteiro}.{dec}" if len(inteiro) == 2 else None):
            if alt and 20 <= float(alt) <= 250:
                out.append(float(alt))
    return out


def _rotulos_total(itens):
    rots = [b for b in itens if re.search(r"metrag\w*\s*tot", norm(b[4]))]
    if rots:
        return rots
    # "Metragem" e "Total" em caixas separadas na mesma linha
    return [b for b in itens if re.match(r"\W*tota", norm(b[4]))
            and any("metrag" in norm(a[4]) and abs(a[1] - b[1]) < (b[3] - b[1]) and a[0] < b[0] for a in itens)]


def _totais_escritos(itens):
    """Totais lidos ao lado do rótulo "Metragem Total" (mesma linha)."""
    for rot in _rotulos_total(itens):
        x0, y0, x1, y1 = rot[:4]
        h = max(8, y1 - y0)
        resto = re.split(r"tota\w*", norm(rot[4]), maxsplit=1)
        textos = [resto[1] if len(resto) > 1 else ""]
        cy = (y0 + y1) / 2
        vizinhos = sorted((b for b in itens if b is not rot and b[0] > x0 - h
                           and abs((b[1] + b[3]) / 2 - cy) < 1.2 * h), key=lambda b: b[0])
        textos += [b[4] for b in vizinhos[:4]]
        for i in range(len(textos)):
            for junto in (textos[i], "".join(textos[i:i + 2])):   # número partido em duas caixas
                vs = numeros_do_total(junto)
                if vs:
                    return vs
    return []


# Números com cara de total (vírgula e 1–3 casas) soltos no ticket; fora de
# contexto de %, R$, kg, CNPJ, inscrição, CEP e data.
_CONTEXTO_RUIM = re.compile(r"%|r\$|\bkg|k8|cnpj|cnp|insc|est\.|cep|\d{2}[./]\d{2}[./]\d{2,4}|/\d{4}-\d{2}")
_NUM_DEC = re.compile(r"(?<![\d.,])(\d{2,3})[.,](\d{1,3})(?![\d.,]*\d)")


def _limpo_total(txt):
    s = _UNIDADE.sub(" ", norm(txt))
    return re.sub(r"[)\]|/!il](?=[\d)\]|/!il,.]*\d)", "1", s).replace(" ", "")


def _totais_soltos(itens):
    """[(valor, caixa)] em caixas curtas (o número sozinho ou quase)."""
    out = []
    for b in itens:
        n = norm(b[4])
        if _CONTEXTO_RUIM.search(n) or len(n) > 22:
            continue
        for m in _NUM_DEC.finditer(_limpo_total(b[4])):
            v = float(f"{m.group(1)}.{m.group(2)}")
            if 20 <= v <= 250:
                out.append((v, b))
    return out


def _distantes(b, c):
    h = max(b[3] - b[1], c[3] - c[1], 8)
    return abs((b[0] + b[2]) / 2 - (c[0] + c[2]) / 2) + abs((b[1] + b[3]) / 2 - (c[1] + c[3]) / 2) > 4 * h


def _metragem_impressa(itens, texto, volume_nf):
    """O "Registro de Peso" impresso da balança (fica na frente do formulário)
    traz "metragem 113,62": no mesmo texto ou com o valor na caixa ao lado."""
    m = re.search(r"metrag\w*\s*(\d{2,3}[.,]\d{1,3})", texto)
    if m:
        v = float(m.group(1).replace(",", "."))
        if na_faixa_da_nota(v, volume_nf):
            return v
    for rot in itens:
        if not re.fullmatch(r"metrag\w*", norm(rot[4]).strip(" :.")):
            continue
        h = max(8, rot[3] - rot[1])
        cy = (rot[1] + rot[3]) / 2
        viz = sorted((b for b in itens if b is not rot and b[0] > rot[2] - h
                      and abs((b[1] + b[3]) / 2 - cy) < 0.7 * h and b[0] - rot[2] < 15 * h), key=lambda b: b[0])
        for b in viz[:2]:
            for mm in _NUM_DEC.finditer(_limpo_total(b[4])):
                v = float(f"{mm.group(1)}.{mm.group(2)}")
                if na_faixa_da_nota(v, volume_nf):
                    return v
    return None


def metragem_bunge(itens, texto, volume_nf=None):
    """(m³, origem, confiança) do formulário "Controle de Recebimento de
    Biomassas". Regra v3 de 22/11/2026 (80 tickets reais: v2 52 certos e 10
    em alta → v3 56 certos e 19 em alta; o erro em alta que sobra é o
    impresso miúdo lido trocado, que já existia):
    1. o impresso da balança ("metragem 117,18", no texto ou na caixa ao lado
       do rótulo) — alta;
    2. total escrito que bate com [(E/2)+A]×L×C — alta;
    3. o mesmo valor em dois lugares longe um do outro (manuscrito e
       impresso) — alta;
    4. total escrito na faixa do volume da nota — média (confira);
    5. fórmula com os 4 valores bem lidos, na faixa — média;
    6. um único número com cara de metragem no ticket, na faixa (o comprovante
       na frente esconde o rótulo) — média.
    O total bem lido não é descartado só porque a fórmula (montada com
    algarismos duvidosos) discorda."""
    v = _metragem_impressa(itens, texto, volume_nf)
    if v is not None:
        return v, "metragem impressa no comprovante", "alta"
    totais = _totais_escritos(itens)
    out = {}
    for nome, (pad, mi, ma) in _CAMPOS_BUNGE.items():
        if nome == "total":
            continue
        for rot in (b for b in itens if pad.search(norm(b[4]))):
            v = valor_do_rotulo(itens, rot, mi, ma)
            if v is not None:
                out[nome], out["forte_" + nome] = v
                break
    calc = None
    if all(k in out for k in "CALE"):
        calc = round((out["E"] / 2 + out["A"]) * out["L"] * out["C"], 2)
    for t in totais:
        if calc and abs(calc - t) <= max(0.15, t * 0.003):
            return t, "metragem total confere com a fórmula", "alta"
    # O volume da própria nota impresso (canhoto, DANFE) não conta como medição.
    soltos = [(v, b) for v, b in _totais_soltos(itens)
              if na_faixa_da_nota(v, volume_nf) and not (volume_nf and abs(v - volume_nf) < 0.005)]
    for i, (v, b) in enumerate(soltos):
        for w, c in soltos[i + 1:]:
            if abs(v - w) <= 0.011 and _distantes(b, c):
                return v, "metragem lida em dois lugares do ticket", "alta"
    for t in totais:
        if na_faixa_da_nota(t, volume_nf):
            return t, "metragem total (sem a fórmula para conferir)", "media"
    if calc and all(out.get("forte_" + k) for k in "CALE") and na_faixa_da_nota(calc, volume_nf):
        return calc, "fórmula [(E/2)+A]×L×C", "media"
    distintos = sorted({round(v, 3) for v, _ in soltos})
    if len(distintos) == 1:
        return distintos[0], "número com cara de metragem no ticket", "media"
    return None, "", ""


def medicao_generica(itens):
    for r in (b for b in itens if re.search(r"metrag|volume|m3", norm(b[4]))):
        v = valor_do_rotulo(itens, r, 20.0, 250.0)
        if v is not None and v[1]:
            return v[0], "rótulo metragem/volume"
    return None, ""


# ── Peso da balança ──────────────────────────────────────────────────────────
_KG = re.compile(r"(?<![\d.,])(\d{1,2}[.,]?\d{3})(?:[.,]0{1,3})?(?!\d)")


def _kgs(txt):
    """Números que parecem kg de caminhão (5.000 a 80.000)."""
    out = []
    for m in _KG.finditer((txt or "").replace(" ", "")):
        v = int(re.sub(r"\D", "", m.group(1)))
        if 5000 <= v <= 80000:
            out.append(v)
    return out


def _kg_do_texto(txt, minimo, maximo):
    v = next((x for x in _kgs(txt) if minimo <= x <= maximo), None)
    return None if v is None else (v, True)


def peso_liquido(itens):
    """(toneladas, origem). O trio bruto − tara = líquido fecha nos dois
    sentidos (bruto − líquido = tara): o rótulo "líquido"/"recebido" decide;
    sem rótulo, o líquido é o maior dos dois (a carga de biomassa pesa mais
    que o caminhão vazio)."""
    todos = sorted({v for b in itens for v in _kgs(b[4])})
    trios = set()
    for a in todos:
        for b in todos:
            if a > b:
                c = next((x for x in todos if x not in (a, b) and abs(x - (a - b)) <= 10), None)
                if c is not None:
                    trios.add((a, min(b, c), max(b, c)))
    liq_rot = None
    for r in (b for b in itens if re.search(r"l[i1]q|receb", norm(b[4]))):
        v = valor_do_rotulo(itens, r, 5000, 80000, conv=_kg_do_texto)
        if v is not None:
            liq_rot = v[0]
            break
    if trios:
        if liq_rot and any(abs(liq_rot - x) <= 10 for _a, m, M in trios for x in (m, M)):
            return liq_rot / 1000, "bruto − tara = líquido"
        if len({a for a, _m, _M in trios}) == 1:
            return max(trios)[2] / 1000, "bruto − tara = líquido"
    if liq_rot:
        return liq_rot / 1000, "rótulo peso líquido"
    return None, ""


# ── Placa, data, nota e nº do ticket ─────────────────────────────────────────
_PLACA = re.compile(r"(?<![A-Z])([A-Z]{3})[- ]?([0-9][A-Z0-9][0-9]{2})(?![0-9])")
_LETRA = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z"})
_DIG = str.maketrans({"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2", "G": "6"})


def _placas_soltas(itens):
    """Placas em formato quase perfeito em qualquer lugar do ticket; perto do rótulo "placa" primeiro."""
    achadas = []
    rot = [b for b in itens if "placa" in norm(b[4])]
    for b in sorted(itens, key=lambda b: min((abs(b[1] - r[1]) + abs(b[0] - r[0]) for r in rot), default=0)):
        for m in _PLACA.finditer((b[4] or "").upper()):
            resto = m.group(2)
            p = m.group(1).translate(_LETRA) + resto[0].translate(_DIG) + resto[1] + resto[2:].translate(_DIG)
            if re.fullmatch(r"[A-Z]{3}[0-9][A-Z0-9][0-9]{2}", p) and p not in achadas:
                achadas.append(p)
    return achadas


# Placa escrita à mão no "PLACA:" do formulário ou impressa no comprovante:
# corrige cada caractere pela posição (3 letras, 1 número, letra ou número, 2
# números). Regra de 22/11/2026: placa achada em 23 → 49 de 80 tickets da Bunge.
_PRE_PLACA = str.maketrans({"+": "T", "|": "I", "$": "S", "€": "E"})
_POS_LETRA = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z", "6": "G", "4": "A", "7": "T", "3": "B"})
_POS_DIG = str.maketrans({"O": "0", "D": "0", "Q": "0", "U": "0", "I": "1", "L": "1", "J": "1", "T": "1", "S": "5",
                          "B": "8", "Z": "2", "G": "6", "A": "4", "E": "3", "Y": "4"})
# Trocas típicas do OCR, para conferir com a placa apontada (S=5, O=0, I=1…)
_CLASSE_PLACA = str.maketrans({"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "J": "1", "S": "5", "B": "8",
                               "Z": "2", "G": "6", "A": "4"})
_FIM_TRECHO_PLACA = re.compile(r"n[uú]mero|numer|n\s*f\b|nf:|ticket|data|fornec|compart|modalid", re.I)


def _placa_corrigida(bruto):
    s = re.sub(r"[^A-Z0-9]", "", bruto.upper().translate(_PRE_PLACA))[:7]
    # Cara de placa ANTES de corrigir ("RECEBIMENTO" não vira placa): 2+ letras
    # no começo, o 4º com cara de número e ao menos 1 algarismo no fim.
    if (len(s) < 7 or sum(ch.isalpha() for ch in s[:3]) < 2 or not (s[3].isdigit() or s[3] in "ODQILJTSBZG")
            or not any(ch.isdigit() for ch in s[3:])):
        return None
    p = s[:3].translate(_POS_LETRA) + s[3].translate(_POS_DIG) + s[4] + s[5:7].translate(_POS_DIG)
    return p if re.fullmatch(r"[A-Z]{3}[0-9][A-Z0-9][0-9]{2}", p) else None


def _trechos_placa(itens):
    """Onde a placa deve estar: depois do rótulo "placa" na mesma caixa, na
    caixa seguinte da linha e logo abaixo (comprovante impresso). O "PLACA DO
    VEÍCULO" da DANFE vem do SGF (fictícia) e fica de fora."""
    out = []
    for rot in itens:
        n = norm(rot[4])
        m = re.search(r"placa\s*[:.]?\s*", n)
        if not m or re.search(r"placa\W*(do|da)\W*ve", n):
            continue
        h = max(8, rot[3] - rot[1])
        depois = _FIM_TRECHO_PLACA.split(rot[4][m.end():])[0]
        cy = (rot[1] + rot[3]) / 2
        direita = sorted((b for b in itens if b is not rot and b[0] > rot[2] - h
                          and abs((b[1] + b[3]) / 2 - cy) < 0.8 * h and b[0] - rot[2] < 8 * h), key=lambda b: b[0])
        abaixo = sorted((b for b in itens if b is not rot and 0 < b[1] - rot[3] < 2.5 * h
                         and abs(b[0] - rot[0]) < 4 * h), key=lambda b: b[1])
        if depois.strip(" :.-"):
            out.append(depois)
            if direita:
                out.append(depois + _FIM_TRECHO_PLACA.split(direita[0][4])[0])
        for b in direita[:1] + abaixo[:1]:
            out.append(_FIM_TRECHO_PLACA.split(b[4])[0])
    return out


def placas(itens):
    """Placas lidas (ABC1234 / ABC1D23): primeiro as do rótulo "placa", depois
    as que aparecem soltas no ticket."""
    achadas = []
    for trecho in _trechos_placa(itens):
        sem = re.sub(r"[^A-Za-z0-9]", "", trecho.upper().translate(_PRE_PLACA))
        for i in range(0, min(2, max(1, len(sem) - 6))):      # a placa abre o trecho
            p = _placa_corrigida(sem[i:i + 7])
            if p:
                if p not in achadas:
                    achadas.append(p)
                break
    return achadas + [p for p in _placas_soltas(itens) if p not in achadas]


def _canon_placa(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper().translate(_PRE_PLACA)).translate(_CLASSE_PLACA)


def placa_confere(itens, apontada, lidas=None):
    """A placa apontada (foto do carregamento) aparece no ticket? Compara sem
    separadores e pelas trocas do OCR (S=5, O=0, I=1, B=8…); aceita 1
    caractere diferente numa placa reconhecida ou no trecho do rótulo.
    22/11/2026: 3 → 8 de 9 tickets com a placa conhecida; 0,26% de falso
    "confere" com placas da mesma frota."""
    alvo = _canon_placa(apontada)
    if len(alvo) != 7:
        return False
    if alvo in _canon_placa("".join(b[4] for b in itens)):
        return True
    for p in (placas(itens) if lidas is None else lidas):
        if sum(x != y for x, y in zip(_canon_placa(p), alvo)) <= 1:
            return True
    for trecho in _trechos_placa(itens):
        s = _canon_placa(trecho)
        for i in range(0, max(1, len(s) - 6)):
            janela = s[i:i + 7]
            if len(janela) == 7 and sum(a != b for a, b in zip(janela, alvo)) <= 1:
                return True
    return False


_DATA = re.compile(r"(?<!\d)(\d{2})[/.-](\d{2})[/.-](\d{4}|\d{2})(?!\d)")
_HORA = re.compile(r"(?<!\d)([01]\d|2[0-3])[:h.]([0-5]\d)")
# Rótulo da data DO TICKET (formulário "DATA:", "Data/Hora entrada|saída",
# "Data da Pesagem"); a da NF (emissão, recebimento do canhoto, DPS) não é.
_ROT_DATA = re.compile(r"^\W*(data\b(?!.*(emiss|recebim|recebe|prevista|competencia|prestac|cientif))|"
                       r"data\s*/?\s*h\w*\s*(entrad|saida|salda|taida)|.*\bpesagem\b|dt\.?\s*pesag)")
_ROT_DATA_NF = re.compile(r"emiss|recebim|prevista|competencia|prestac|vencim|cientif|dps|nfs")
_DIG_DATA = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "|": "1", "S": "5",
                           "s": "5", "B": "8", "Z": "2", "z": "2", "G": "6", "q": "9", "g": "9", "J": "1",
                           "]": "1", ")": "1"})
# Como a data manuscrita sai do OCR (dia, mês, ano opcional)
_FORMAS_DATA = [
    re.compile(r"(?<!\d)(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{2,4})(?!\d)"),   # 24 /08 / 26
    re.compile(r"(?<!\d)(\d{2})\s*1\s*(\d{2})\s*[/.\-]\s*(\d{2,4})(?!\d)"),             # 09106 /26 (barra lida "1")
    re.compile(r"(?<!\d)(\d{2})(\d{2})\s*[/.\-]\s*(\d{2,4})(?!\d)"),                     # 1408/26
    re.compile(r"(?<!\d)(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s+(\d{2,4})(?!\d)"),              # 30 /06 0026
    re.compile(r"(?<!\d)(\d{1,2})\s*[/.\-]\s*(\d{1,2})(?!\s*[/.\-]?\s*\d)"),            # 17 /8 /  (sem ano)
]


def _montar_data(d, m, a, ref):
    """Dia e mês lidos (0 lido como 9: "98" → 08); o ano lido só vale se for o
    da referência (emissão) ou o seguinte — senão usa o da referência."""
    d, m = int(d), int(m)
    if m > 12 and str(m).startswith("9"):
        m -= 90
    if d > 31 and str(d).startswith("9"):
        d -= 90
    anos = [ref.year, ref.year + 1]
    if a:
        a = int(a) + (2000 if len(a) == 2 else 0)
        if a in anos:
            anos = [a] + [x for x in anos if x != a]
    for ano in anos:
        try:
            return date(ano, m, d)
        except ValueError:
            continue
    return None


def _datas_lidas(txt, ref):
    """[(date, forma, texto depois)] — forma 0 é a data completa com separadores."""
    s = txt.translate(_DIG_DATA)
    out = []
    for i, rx in enumerate(_FORMAS_DATA):
        for mm in rx.finditer(s):
            g = mm.groups()
            dt = _montar_data(g[0], g[1], g[2] if len(g) > 2 else "", ref)
            if dt:
                out.append((dt, i, s[mm.end():mm.end() + 30]))
    return out


def _hora_de(txt):
    h = _HORA.search(txt)
    return f"{h.group(1)}:{h.group(2)}" if h else ""


def data_e_hora(itens, emissao, hoje=None):
    """(date, "HH:MM" ou "") da descarga. Regra de 22/11/2026 (80 tickets da
    Bunge: 22 → 38 certas e 10 → 2 erradas; outros clientes 48 → 52):
    1. a data ao lado (ou embaixo) do rótulo do ticket — "DATA:", "Data/Hora
       entrada/saída", "Data da Pesagem" —, lida com tolerância (espaços, barra
       lida como 1, 0 lido como 9, ano trocado); a mais repetida, e entre
       iguais a mais recente;
    2. sem rótulo: a data completa mais recente, fora dos campos da NF
       (emissão, recebimento do canhoto) — a emissão não é a descarga.
    Sempre entre a emissão da nota e 20 dias depois (sem a emissão, no último
    ano) e nunca no futuro."""
    hoje = hoje or date.today()
    ref = emissao or hoje

    def na_janela(dt):
        if dt > hoje + timedelta(days=1):
            return False
        if emissao:
            return emissao <= dt <= emissao + timedelta(days=20)
        return dt >= hoje - timedelta(days=400)

    rotulados = []
    for rot in itens:
        if not _ROT_DATA.search(norm(rot[4])):
            continue
        h = max(8, rot[3] - rot[1])
        cy = (rot[1] + rot[3]) / 2
        viz = sorted((b for b in itens if b is not rot and b[0] > rot[0] and abs((b[1] + b[3]) / 2 - cy) < 0.8 * h
                      and b[0] - rot[2] < 12 * h), key=lambda b: b[0])
        abaixo = sorted((b for b in itens if b is not rot and 0 < b[1] - rot[3] < 2.5 * h
                         and b[0] < rot[2] and b[2] > rot[0]), key=lambda b: b[1])
        resto = re.split(r"data\w*|entrad\w*|sa[il]da|pesagem", rot[4], flags=re.I)[-1]
        textos = [resto] + [b[4] for b in viz[:2] + abaixo[:1]] + [resto + " " + " ".join(b[4] for b in viz[:2])]
        for t in textos:
            for dt, _forma, depois in _datas_lidas(t, ref):
                if na_janela(dt):
                    rotulados.append((dt, _hora_de(depois)))
    if rotulados:
        cont = {}
        for d, _h in rotulados:
            cont[d] = cont.get(d, 0) + 1
        melhor = max(cont, key=lambda d: (cont[d], d))
        return melhor, next((hh for d, hh in rotulados if d == melhor and hh), "")
    campos_nf = [b for b in itens if _ROT_DATA_NF.search(norm(b[4]))]
    livres = []
    for b in itens:
        hb = max(8, b[3] - b[1])
        if any(abs(r[1] - b[1]) < 3 * hb and -2 * hb < b[0] - r[0] < 20 * hb for r in campos_nf):
            continue
        for dt, forma, depois in _datas_lidas(b[4], ref):
            if forma == 0 and na_janela(dt):
                hora = _hora_de(depois)
                if not hora:            # a hora na caixa seguinte da mesma linha
                    cy = (b[1] + b[3]) / 2
                    viz = sorted((x for x in itens if x is not b and x[0] > b[0]
                                  and abs((x[1] + x[3]) / 2 - cy) < 0.8 * hb and x[0] - b[2] < 10 * hb),
                                 key=lambda x: x[0])
                    hora = _hora_de(viz[0][4]) if viz else ""
                livres.append((dt, hora))
    if livres:
        melhor = max(d for d, _h in livres)
        return melhor, next((hh for d, hh in livres if d == melhor and hh), "")
    return None, ""


# ── De que cliente é o ticket (22/11/2026) ───────────────────────────────────
# Nome, marca do formulário ou do layout. Medido em 4 tickets reais de cada
# um: Neovia 4/4, ADM 3/4, Bunge 3/4, LDC 2/4, Gelnex 0/4 (o nome não sai
# impresso) — onde não reconhece, não acusa nada. O CNPJ do cliente
# (cadastro do desktop) entra quando o retrato trouxer.
CLIENTES = (
    ("BUNGE", re.compile(r"\bbunge\b|controle de recebimento de biomassas")),
    ("ADM", re.compile(r"\badm do brasil\b|controle de recebimento (?:de )?cavaco|archer daniels")),
    ("NEOVIA", re.compile(r"\bneovia\b|neo via nutri")),
    ("LDC", re.compile(r"louis dreyfus|\bldc\b")),
    ("GELNEX", re.compile(r"\bgelnex\b")),
)


def cliente_do_texto(texto, itens=()):
    """Cliente reconhecido no ticket, ou "" se nenhum (ou empate)."""
    pontos = {c: len(rx.findall(texto)) for c, rx in CLIENTES}
    # "ADM" sozinho numa caixa (o logotipo); no meio de texto seria abreviação.
    pontos["ADM"] += sum(1 for b in itens if norm(b[4]).strip(" .") == "adm")
    melhor = max(pontos.values())
    vencedores = [c for c, n in pontos.items() if n == melhor]
    return vencedores[0] if melhor and len(vencedores) == 1 else ""


def cliente_da_nota(nome):
    """O mesmo reconhecimento no nome do cliente da nota ("BUNGE - SORRISO")."""
    return cliente_do_texto(norm(nome))


def numeros_no_texto(texto):
    """Números do texto sem zeros à esquerda ("12.555" também vale 12555)."""
    return {d.lstrip("0") for d in re.findall(r"\d{3,10}", re.sub(r"(?<=\d)[.](?=\d{3}(?!\d))", "", texto))}


def campos(itens, nota, emissao=None, unidade="", volume_nf=None, placa_apontada="", hoje=None):
    """Os campos do ticket a partir dos textos lidos (separado do OCR para
    testar sem o motor). `unidade` da nota: 'M3' lê só a medição, 'TO' só o
    peso líquido, '' (desconhecida) os dois. `volume_nf` (m³ da nota) dá a
    faixa em que uma medição lida é plausível (ver FAIXA_MEDICAO).
    `placa_apontada` (foto do carregamento) é procurada no ticket com
    tolerância às trocas do OCR (placa_confere)."""
    texto = norm(" ".join(b[4] for b in itens))
    nums = numeros_no_texto(texto)
    peso, origem_peso = (None, "") if unidade == "M3" else peso_liquido(itens)
    med, origem_med, conf_med = None, "", ""
    if unidade != "TO":
        if "metragem" in texto or "comprimento" in texto:
            med, origem_med, conf_med = metragem_bunge(itens, texto, volume_nf)
        else:
            med, origem_med = medicao_generica(itens)
            conf_med = "media" if med else ""
            if med and not na_faixa_da_nota(med, volume_nf):
                med, origem_med, conf_med = None, "", ""
    dt, hora = data_e_hora(itens, emissao, hoje)
    # Nada no período da NF: a data que o ticket traz (último ano) só vira
    # aviso — ticket de outra nota, ou a NF lida errada. Não preenche.
    fora = data_e_hora(itens, None, hoje)[0] if dt is None and emissao else None
    lidas = placas(itens)
    return {
        "cliente_detectado": cliente_do_texto(texto, itens),
        "nota_confere": str(nota).lstrip("0") in nums,
        "data": dt.isoformat() if dt else "",
        "hora": hora,
        "data_fora_nf": fora.isoformat() if fora else "",
        "peso_liquido_t": round(peso, 3) if peso else None, "origem_peso": origem_peso,
        "volume_m3": round(med, 3) if med else None, "origem_volume": origem_med,
        # "alta": confirmada (fórmula ou impresso); "media": confira com atenção
        "confianca_volume": conf_med,
        "placas": lidas[:3],
        "placa_confere": bool(placa_apontada) and placa_confere(itens, placa_apontada, lidas),
        "textos": len(itens),
    }


def realcar_se_escura(img):
    """Foto escura (noite sem flash): autocontraste + gama antes do OCR. Pelo
    brilho das partes mais claras (percentil 90 < 120) — de dia não mexe.
    Ensaio de 22/11/2026 com noturnas simuladas de tickets reais: sem flash o
    valor saía em 0 de 3; realçada, em 2 de 3. Com flash já lia (3 de 3) e o
    realce não muda nada."""
    import numpy as np
    from PIL import ImageOps
    if np.percentile(np.asarray(img.convert("L")), 90) >= 120:
        return img
    img = ImageOps.autocontrast(img, cutoff=1)
    return img.point(lambda v: int(255 * (v / 255) ** 0.6))


def abrir_comprovante(arquivo, abrir_imagem):
    """PIL.Image do comprovante enviado: a própria imagem, ou a 1ª página do
    PDF renderizada a ~200 dpi (pypdfium2). ValueError se não for nenhum."""
    dados = arquivo.read()
    if dados[:5] != b"%PDF-":
        import io
        return abrir_imagem(io.BytesIO(dados))
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(dados)
        try:
            pagina = pdf[0]
            return pagina.render(scale=200 / 72).to_pil().convert("RGB")
        finally:
            pdf.close()
    except Exception as e:
        raise ValueError(f"Não deu para abrir o PDF ({e}).")


def ler_campo(img, campo, volume_nf=None):
    """Foto DE PERTO de um campo só (a câmera guiada pede quando a foto
    inteira não deu a medição ou o peso): o número ocupa a tela inteira, que
    é o melhor caso para o manuscrito. Devolve {"volume_m3"|"peso_liquido_t":
    valor ou None, "lido": textos}.
    - volume: o número de m³ que cair na faixa do volume da nota;
    - peso: o maior número de kg (5.000–80.000) lido — na foto de perto do
      "peso líquido" é ele."""
    from PIL import ImageOps
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((LADO_MAX, LADO_MAX))
    img = realcar_se_escura(img)
    with _trava_leitura:
        if max(img.size) < 1600:
            img = img.resize((img.width * 2, img.height * 2))
        itens = ler_textos(img)
    textos = [b[4] for b in sorted(itens, key=lambda b: (b[1], b[0]))]
    if campo == "volume":
        candidatos = []
        for t in textos + ["".join(textos)]:
            candidatos += numeros_do_total(t)
        valor = next((v for v in candidatos if na_faixa_da_nota(v, volume_nf)), None)
        return {"volume_m3": round(valor, 3) if valor else None, "lido": textos}
    kgs = [v for t in textos for v in _kgs(t)]
    return {"peso_liquido_t": round(max(kgs) / 1000, 3) if kgs else None, "lido": textos}


def ler_ticket(img, nota, emissao=None, unidade="", volume_nf=None, placa_apontada=""):
    """Campos lidos da foto (PIL). Uma leitura por vez no servidor."""
    from PIL import ImageOps
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((LADO_MAX, LADO_MAX))
    img = realcar_se_escura(img)
    with _trava_leitura:
        img = orientar(img)
        if max(img.size) < 2000:      # foto pequena: amplia para o OCR pegar o manuscrito
            img = img.resize((img.width * 2, img.height * 2))
        itens = ler_textos(img)
    return campos(itens, nota, emissao, unidade, volume_nf, placa_apontada)
