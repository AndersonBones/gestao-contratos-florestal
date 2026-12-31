"""
Mede a leitura de placa (apontamento.placa.ler_placa) numa pasta de fotos:

    python manage.py avaliar_placas "C:\\caminho\\das\\fotos"

Se a pasta tiver um gabarito.csv (arquivo;placa — uma linha por foto, a
placa sem traço), mostra acerto por foto e a taxa de acerto; sem ele, só o
que foi lido. Use para comparar antes e depois de mudar modelo ou ajuste,
sempre com as mesmas fotos (de dia, à noite, suja, de lado…).

Medido em 20/11/2026 com 7 fotos reais de caminhão (frente, dia, Mercosul,
comprimidas pelo WhatsApp): 7 de 7, 0,3–0,7 s por foto.
"""
import csv
import time
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from PIL import Image

from apontamento.placa import ler_placa, normalizar_placa

EXTENSOES = {".jpg", ".jpeg", ".png", ".webp"}


class Command(BaseCommand):
    help = "Mede a leitura de placa numa pasta de fotos (com gabarito.csv opcional)."

    def add_arguments(self, parser):
        parser.add_argument("pasta")

    def handle(self, pasta, **opts):
        pasta = Path(pasta)
        if not pasta.is_dir():
            raise CommandError(f"Pasta não encontrada: {pasta}")
        gabarito = {}
        arq_gab = pasta / "gabarito.csv"
        if arq_gab.exists():
            with open(arq_gab, encoding="utf-8-sig", newline="") as f:
                for linha in csv.reader(f, delimiter=";"):
                    if len(linha) >= 2 and linha[0].strip() and linha[0].strip().lower() != "arquivo":
                        gabarito[linha[0].strip()] = normalizar_placa(linha[1]) or linha[1].strip().upper()
        fotos = sorted(p for p in pasta.iterdir() if p.suffix.lower() in EXTENSOES)
        if not fotos:
            raise CommandError("Nenhuma foto (.jpg, .jpeg, .png, .webp) na pasta.")

        acertos, tempos = 0, []
        for foto in fotos:
            with Image.open(foto) as img:
                inicio = time.time()
                placa, conf = ler_placa(img)
                tempos.append(time.time() - inicio)
            certo = gabarito.get(foto.name)
            marca = "" if certo is None else ("  ok" if placa == certo else f"  ERRO (certo: {certo})")
            acertos += bool(certo) and placa == certo
            self.stdout.write(f"{foto.name}: {placa or '(não leu)'}"
                              f"{f' conf {conf:.2f}' if conf is not None else ''} "
                              f"{tempos[-1]:.2f} s{marca}")
        media = sum(tempos) / len(tempos)
        if gabarito:
            avaliadas = sum(1 for f in fotos if f.name in gabarito)
            self.stdout.write(f"\nAcertos: {acertos} de {avaliadas} "
                              f"({100 * acertos / avaliadas:.0f}%) · {media:.2f} s por foto")
        else:
            self.stdout.write(f"\n{len(fotos)} fotos · {media:.2f} s por foto "
                              "(sem gabarito.csv: só o que foi lido)")
