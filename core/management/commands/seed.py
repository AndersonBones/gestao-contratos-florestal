from django.core.management.base import BaseCommand
from core.models import ClasseCusto, MaterialConversao

CLASSES_CUSTO = [
    (40200102, "Biomassa - insumos",                               "MATERIAL"),
    (40120308, "Exaustão biologico",                               "MATERIAL"),
    (40120606, "Serviços de industrialização Biomassa (picagem)",  "COLHEITA"),
    (40120616, "Serviços agrícolas",                               "COLHEITA"),
    (40120202, "Aluguel de máquinas e equipamentos",               "COLHEITA"),
    (40120908, "Despesas com fretes Biomassa",                     "FRETE"),
    (40120907, "Despesas com fretes armazenagem",                  "FRETE"),
    (40120101, "Manutenção das instalações",                       "ESTRADAS"),
    (40121111, "Despesas combustíveis nas máquinas",               "ESTRADAS"),
    (49900104, "Transferência Estoque Semi-acabado",               "VOLUME_ESTOQUE"),
    (40120501, "Energia elétrica",                                 "OUTROS"),
    (40120504, "Serviço de internet",                              "OUTROS"),
    (40120603, "Serviços de consultoria",                          "OUTROS"),
    (40120605, "Serviços de assessoria jurídica",                  "OUTROS"),
    (40120608, "Serviços de higienização e descontaminação",       "OUTROS"),
    (40120610, "Serviços de limpeza e jardinagem",                 "OUTROS"),
    (40120611, "Serviços Manutenção e Assistência de Sistema",     "OUTROS"),
    (40120612, "Serviços Prestados por Pessoa Jurídica",           "OUTROS"),
    (40120615, "Serviços Análises",                                "OUTROS"),
    (40121107, "Bens de pequeno valor",                            "OUTROS"),
]

# (codigo, descricao_sap, label, grupo, unidade_medida, fator_conversao)
MATERIAIS_CONVERSAO = [
    ("200003", "CAVACO DE EUCALIPTO SECO",     "Eucalipto",                  "Eucalipto",          "M3", 1.0     ),
    ("200004", "RESIDUO FLORESTAL",            "Resíduo Florestal",          "Resíduo Florestal",  "M3", 1.06    ),
    ("200002", "CASCA DE ARROZ",               "Casca de Arroz",             "Outros",             "KG", 0.0042  ),
    ("200057", "SERRAGEM (PO DE SERRA)",        "Pó de Serra",               "Pó de Serra",        "M3", 0.79    ),
    ("200060", "CAVACO DE TECA",               "Cavaco de Teca",             "Outros",             "M3", 0.82    ),
    ("200080", "BAGACO DE CANA DE ACUCAR",     "Bagaço",                     "Outros",             "TO", 1.98    ),
    ("200070", "BAGACO DE CANA DE ACUCAR",     "Bagaço",                     "Outros",             "TO", 0.00198 ),
    ("201118", "CAVACO DE MADEIRA DE PALETE",  "Palete",                     "Outros",             "M3", 0.9     ),
    ("200105", "CAPULHO DE ALGODAO",           "Capulho/Soqueira",           "Outros",             "KG", 0.00342 ),
    ("200181", "CAROCO DE ACAI",               "Caroço de Açaí",             "Outros",             "TO", 2.94    ),
    ("200332", "CAVACO DE SERINGUEIRA",        "Seringueira",                "Seringueira",        "M3", 0.89    ),
    ("250008", "CAVACO DE BAMBU M3",           "Bambu",                      "Bambu",              "M3", 0.92    ),
    ("200327", "RESIDUO DE PALHA PRENSADO",    "Resíduo de Palha",           "Outros",             "KG", 4.2     ),
    ("200097", "CAROCO DE ALGODAO",            "Caroço de Algodão",          "Outros",             "KG", 0.00496 ),
    ("250049", "BRIQUETE DE ALGODAO",          "Briquete de Algodão",        "Outros",             "KG", 0.0042  ),
    ("250086", "PALHA MILHO KG",               "Palha de Milho",             "Outros",             "KG", 0.004   ),
    ("200391", "CASCA DE CAROCO DE ALGODAO",   "Casca de Caroço de Algodão", "Outros",             "KG", 0.00342 ),
]

# Códigos obsoletos a remover do banco
CODIGOS_REMOVER = ["200118", "200110", "200180", "200270", "250016", "200341"]


class Command(BaseCommand):
    help = "Popula tabelas de referência: classes_custo e materiais_conversao"

    def handle(self, *args, **kwargs):
        # ── Classes de custo ─────────────────────────────────────────────────
        ins_cc = 0
        for codigo, descricao, elemento in CLASSES_CUSTO:
            _, created = ClasseCusto.objects.get_or_create(
                codigo=codigo,
                defaults={"descricao": descricao, "elemento_custo": elemento},
            )
            if created:
                ins_cc += 1
        self.stdout.write(self.style.SUCCESS(
            f"classes_custo: {ins_cc} inseridas, {len(CLASSES_CUSTO) - ins_cc} já existiam."
        ))

        # ── Materiais de conversão ───────────────────────────────────────────
        rem = MaterialConversao.objects.filter(codigo__in=CODIGOS_REMOVER).delete()[0]
        if rem:
            self.stdout.write(self.style.WARNING(f"materiais_conversao: {rem} registros obsoletos removidos."))

        ins_mc = upd_mc = 0
        for codigo, descricao, label, grupo, unidade, fator in MATERIAIS_CONVERSAO:
            _, created = MaterialConversao.objects.update_or_create(
                codigo=codigo,
                defaults={
                    "descricao":       descricao,
                    "label":           label,
                    "grupo":           grupo,
                    "unidade_medida":  unidade,
                    "fator_conversao": fator,
                },
            )
            if created:
                ins_mc += 1
            else:
                upd_mc += 1
        self.stdout.write(self.style.SUCCESS(
            f"materiais_conversao: {ins_mc} inseridos, {upd_mc} atualizados."
        ))
