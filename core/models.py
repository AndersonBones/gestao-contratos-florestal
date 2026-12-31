from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator, EmailValidator

ALIQUOTA_PADRAO = 0.0925

# Aceita telefone brasileiro com/sem DDD entre parênteses, com/sem hífen
# antes dos 4 últimos dígitos, fixo (8 dígitos) ou celular (9 dígitos) —
# ex: "(66) 99999-0000", "66999990000", "66 9999-0000".
validar_telefone = RegexValidator(
    regex=r'^\(?\d{2}\)?[\s.-]?\d{4,5}-?\d{4}$',
    message="Telefone inválido — use um formato como (66) 99999-0000.",
)

_validador_email_unico = EmailValidator(message="Email inválido.")


def validar_emails(value):
    """Fornecedor.email aceita um ou mais emails separados por vírgula —
    cada um validado individualmente."""
    for email in value.split(","):
        email = email.strip()
        if email:
            _validador_email_unico(email)


def normalizar_cnpj_cpf(value):
    """CNPJ (14 dígitos) ou CPF (11 dígitos) só com os números — aceita
    digitado com pontos, barra e traço. Vazio continua vazio. Levanta
    ValidationError se o tamanho ou os dígitos verificadores não conferem."""
    import re
    from django.core.exceptions import ValidationError
    digitos = re.sub(r"\D", "", value or "")
    if not digitos:
        return ""
    if len(digitos) not in (11, 14):
        raise ValidationError("Informe um CNPJ (14 dígitos) ou um CPF (11 dígitos) — "
                              f"vieram {len(digitos)} dígitos.")
    tipo = "CPF" if len(digitos) == 11 else "CNPJ"
    if digitos == digitos[0] * len(digitos):
        raise ValidationError(f"{tipo} inválido.")

    def dv(base, pesos):
        resto = sum(int(d) * p for d, p in zip(base, pesos)) % 11
        return "0" if resto < 2 else str(11 - resto)
    if tipo == "CPF":
        ok = (dv(digitos[:9], range(10, 1, -1)) == digitos[9]
              and dv(digitos[:10], range(11, 1, -1)) == digitos[10])
    else:
        p = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
        ok = dv(digitos[:12], p[1:]) == digitos[12] and dv(digitos[:13], p) == digitos[13]
    if not ok:
        raise ValidationError(f"{tipo} inválido (dígitos verificadores não conferem).")
    return digitos


def validar_cnpj_cpf(value):
    normalizar_cnpj_cpf(value)


def validar_telefones(value):
    """Fornecedor.telefone aceita um ou mais telefones separados por
    vírgula — cada um validado individualmente (ver validar_telefone)."""
    for tel in value.split(","):
        tel = tel.strip()
        if tel:
            validar_telefone(tel)


def validar_filiais_csv(value):
    """Contrato.filiais_bonificacao aceita um ou mais códigos de filial
    separados por vírgula. Vazio é válido e significa "todas as filiais"."""
    if not value:
        return
    codigos = [c.strip() for c in str(value).split(",") if c.strip()]
    existentes = set(Filial.objects.filter(pk__in=codigos).values_list("codigo", flat=True))
    faltando = [c for c in codigos if c not in existentes]
    if faltando:
        raise ValidationError("Filial(is) não cadastrada(s): " + ", ".join(faltando))


class Filial(models.Model):
    codigo = models.CharField(max_length=10, primary_key=True)
    nome   = models.CharField(max_length=100)
    sigla  = models.CharField(max_length=10)
    ativo  = models.BooleanField(default=True)

    class Meta:
        ordering = ["codigo"]

    def __str__(self):
        return f"{self.codigo} – {self.nome}"


class Fornecedor(models.Model):
    """Parceiro de negócio (BP do SAP): fornecedor de biomassa ou transportadora.

    A classe mantém o nome histórico (FKs, tabela e API usam "fornecedor");
    na tela o cadastro se chama "Parceiros de Negócio" e `tipo` diz o papel.
    """
    TIPO_FORNECEDOR     = "FORNECEDOR"
    TIPO_TRANSPORTADORA = "TRANSPORTADORA"
    TIPOS = [(TIPO_FORNECEDOR, "Fornecedor"), (TIPO_TRANSPORTADORA, "Transportadora")]

    nome      = models.CharField(max_length=200)
    tipo      = models.CharField(max_length=15, choices=TIPOS, default=TIPO_FORNECEDOR,
                    help_text="Papel do parceiro: Fornecedor ou Transportadora.")
    # O SGF só traz o NOME da transportadora ("Empresa"), sem BP, e às vezes
    # escrito diferente do SAP. Aqui ficam os nomes do SGF que são desta
    # transportadora: é por eles que a ponte põe o BP em cada carga e o
    # Portal de Campo mostra a um usuário Transportadora só as cargas dela.
    nomes_sgf = models.JSONField(default=list, blank=True,
                    help_text='Transportadora: nomes dela no SGF ("Empresa"), cada um em um só parceiro.')
    bp        = models.CharField(max_length=20, unique=True)
    cnpj_cpf  = models.CharField(max_length=14, blank=True, default="", db_index=True,
                    validators=[validar_cnpj_cpf],
                    help_text="CNPJ (14) ou CPF (11), só os dígitos (ver normalizar_cnpj_cpf).")
    status       = models.CharField(max_length=10, default="Ativo")
    localizacao   = models.CharField(max_length=200, blank=True, null=True,
                        help_text="Cidade/UF do fornecedor (ex: Vera/MT)")
    email         = models.CharField(max_length=500, blank=True, null=True,
                        validators=[validar_emails],
                        help_text="Um ou mais emails separados por vírgula.")
    telefone      = models.CharField(max_length=300, blank=True, null=True,
                        validators=[validar_telefones],
                        help_text="Um ou mais telefones separados por vírgula.")
    criado_em     = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nome"]

    def __str__(self):
        return f"{self.bp} – {self.nome}"

    @classmethod
    def tipo_de_texto(cls, valor):
        """Tipo a partir do texto de uma planilha ("Transportadora", "fornecedor"...).

        None quando vazio ou desconhecido: a importação então não mexe no tipo.
        """
        texto = str(valor or "").strip().upper()
        if texto.startswith("TRANSP"):
            return cls.TIPO_TRANSPORTADORA
        if texto.startswith("FORN"):
            return cls.TIPO_FORNECEDOR
        return None


class Contrato(models.Model):
    """Contrato — condições gerais com o fornecedor. Sem filial."""
    fornecedor            = models.ForeignKey(Fornecedor, on_delete=models.PROTECT, related_name="contratos")
    numero_jur            = models.CharField(max_length=20, blank=True, null=True,
                               help_text="Número JUR (ex: N0327)")
    numero_contrato       = models.CharField(max_length=50, blank=True, null=True)
    tipo                  = models.CharField(max_length=10)           # SPOT | JURIDICO
    data_inicio           = models.DateField()
    data_fim              = models.DateField()
    material_codigo       = models.CharField(max_length=20)
    material_descricao    = models.CharField(max_length=100, blank=True, null=True)
    unidade_medida        = models.CharField(max_length=5, default="M3")
    preco_material        = models.FloatField()
    base_ipca             = models.DateField(
                               null=True, blank=True,
                               help_text="Data-base para consulta do índice IPCA, usada no cálculo do "
                                          "reajuste do preço do material.")
    modalidade_transporte = models.CharField(max_length=5)            # CIF | FOB
    tem_frete             = models.BooleanField(default=False)
    # Modalidades de frete
    frete_reversa         = models.BooleanField(default=False)
    frete_dedicado        = models.BooleanField(default=False)
    frete_bio_piranha     = models.BooleanField(default=False)
    tem_colheita          = models.BooleanField(default=False)
    preco_colheita_fixo   = models.FloatField(
                               null=True, blank=True,
                               help_text="Preço de colheita fixado no contrato (R$/m³). Se preenchido, aplicado em todos os meses.")
    tem_estradas          = models.BooleanField(default=False)
    preco_estradas_fixo   = models.FloatField(
                               null=True, blank=True,
                               help_text="Preço de estradas fixado no contrato (R$/m³). Se preenchido, aplicado em todos os meses.")
    # Reclassificação do realizado: lançamentos KOB1 de classe "Outros" das
    # ordens DESTE contrato passam a contar no elemento indicado. A classe de
    # custo (ClasseCusto.elemento_custo) é global — trocá-la mudaria todos os
    # contratos. Caso real, 11/2026: 4600000645 (FS FLORESTAL NVM I, bambu
    # intercompany) recebe a colheita própria como "Transf. custo" (48800106/
    # 48800104), que caía em Outros. Aplicado em projecoes.py::_realizado_bulk,
    # analises.py::_real_bulk e na abertura do elemento (top_lancamentos).
    OUTROS_COMO = [("COLHEITA", "Colheita"), ("ESTRADAS", "Estradas"), ("FRETE", "Frete")]
    outros_como           = models.CharField(
                               max_length=20, blank=True, null=True, choices=OUTROS_COMO,
                               help_text="Realizado KOB1 de 'Outros' deste contrato contabilizado neste elemento.")
    tem_bonificacao       = models.BooleanField(default=False)
    aliquota_imposto      = models.FloatField(null=True, blank=True,
                               help_text="Alíquota PIS/COFINS. Padrão 9,25%.")
    desconta_credito_pis_cofins = models.BooleanField(
                               default=False,
                               help_text="Desconta o crédito de PIS/COFINS apurado da alíquota PIS/COFINS do contrato.")
    credito_pis_cofins_pct = models.FloatField(
                               null=True, blank=True,
                               help_text="Parcela do valor sobre a qual o PIS/COFINS incide (ex: 0.85 = 9,25% sobre 85% do valor).")
    quantidade_contrato   = models.FloatField(null=True, blank=True)
    cadencia_mensal_m3    = models.FloatField(
                               null=True, blank=True,
                               help_text="Volume mensal contratado (cadência esperada), na unidade do contrato "
                                          "(M3/TO). Usado para alertar quando o volume projetado do mês desviar "
                                          "muito desse valor, em Projeção de Compra.")
    pre_contrato          = models.BooleanField(
                               default=False,
                               help_text="Contrato ainda não formalizado no SAP. Usado para projeções em negociação.")
    # 02/12/2026: o corte automático do Saldo á Projetar
    # (core/services/saldo_projecao.py) pula o contrato enquanto o cadastro é
    # revisto (ex.: projeção até 2038, um mês com o contrato inteiro).
    # Desmarcar libera o corte, que roda na hora.
    projecao_em_revisao   = models.BooleanField(
                               default=False,
                               help_text="Projeção em revisão: fica fora do corte automático do Saldo á Projetar.")
    # ── Bonificação ──────────────────────────────────────────────────────
    TIPOS_BONUS = [
        ("MENSAL",            "Cadência mensal"),
        ("VOLUME_ACUMULADO",  "A cada N m³ acumulados"),
        ("FIM_CONTRATO",      "Fim do contrato"),
    ]
    tipo_bonificacao    = models.CharField(
                              max_length=20, choices=TIPOS_BONUS,
                              blank=True, null=True,
                              help_text="Tipo de condição para pagamento da bonificação.")
    meta_volume_bonus   = models.FloatField(
                              null=True, blank=True,
                              help_text="Volume condicional (m³). Usado em MENSAL e VOLUME_ACUMULADO.")
    preco_bonificacao   = models.FloatField(
                              null=True, blank=True,
                              help_text="R$/m³ da bonificação. Igual para todas as filiais "
                                        "que recebem o bônus (ver filiais_bonificacao).")
    filiais_bonificacao = models.CharField(
                              max_length=200, blank=True, null=True,
                              validators=[validar_filiais_csv],
                              help_text="Códigos de filial separados por vírgula (ex: 1001,1002) "
                                        "em que esta bonificação é apurada. VAZIO = todas as "
                                        "filiais do contrato (comportamento padrão). Preenchido: "
                                        "só o volume dessas filiais conta para a meta e só elas "
                                        "recebem o bônus — a meta continua sendo a do contrato, "
                                        "não é dividida entre as filiais, então um bônus de Fim "
                                        "de Contrato com vínculo pode nunca atingir.")
    STATUS_CONTRATO = [
        ("ATIVO",      "Ativo"),
        ("ENCERRADO",  "Encerrado"),
        ("A_INICIAR",  "A iniciar"),
        ("SUSPENSO",   "Suspenso"),
    ]
    status_contrato       = models.CharField(
                               max_length=15,
                               choices=STATUS_CONTRATO,
                               default="ATIVO",
                               help_text="Situação atual do contrato.")
    tipo_fornecimento     = models.CharField(
                               max_length=15,
                               choices=[("EXTERNO","Fornecedor Externo"),("INTERCOMPANY","Intercompany FS Florestal")],
                               default="EXTERNO",
                               help_text="EXTERNO = fornecedor direto. INTERCOMPANY = FS Florestal.")
    # Campos exclusivos de contratos INTERCOMPANY (origem florestal)
    fazenda               = models.CharField(max_length=200, blank=True, null=True)
    area_hectares         = models.FloatField(null=True, blank=True)
    volume_estimado_m3    = models.FloatField(null=True, blank=True,
                               help_text="Volume estimado pelo inventário (m³).")
    observacoes           = models.TextField(blank=True, null=True)
    # ── Antecipação financeira ──────────────────────────────────────────
    valor_antecipacao_financeira = models.FloatField(
                               null=True, blank=True,
                               help_text="Valor total antecipado financeiramente ao fornecedor (R$).")
    parcela_compensacao   = models.FloatField(
                               null=True, blank=True,
                               help_text="Valor de cada parcela de compensação da antecipação (R$).")
    qtde_parcelas         = models.IntegerField(
                               null=True, blank=True,
                               help_text="Quantidade de parcelas para compensação da antecipação.")
    valor_compensado      = models.FloatField(
                               null=True, blank=True,
                               help_text="Valor já compensado da antecipação financeira (R$).")
    criado_em             = models.DateTimeField(auto_now_add=True)
    atualizado_em         = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("fornecedor", "numero_contrato")]
        ordering = ["fornecedor__nome", "numero_contrato"]

    def __str__(self):
        return f"{self.numero_contrato} ({self.fornecedor.nome})"

    @property
    def filiais_bonus(self):
        """
        Conjunto de códigos de filial em que o bônus é apurado, ou None quando
        vale para todas (campo vazio — comportamento padrão e retrocompatível).

        None e não set() vazio de propósito: é o único jeito de distinguir
        "todas as filiais" de "nenhuma filial" num único valor de retorno.
        Todo consumidor testa `is None` primeiro.

        É AQUI que a regra do vínculo mora — bonus_engine, o rateio dos
        relatórios e os exports consultam esta propriedade, nunca o campo cru.
        """
        if not self.filiais_bonificacao:
            return None
        return {c.strip() for c in self.filiais_bonificacao.split(",") if c.strip()}

    def filial_tem_bonus(self, filial):
        """Se esta filial entra na apuração do bônus deste contrato."""
        fb = self.filiais_bonus
        return fb is None or (filial or "") in fb

    @property
    def aliquota_base(self):
        """Alíquota PIS/COFINS cheia do contrato (sem desconto de crédito).
        Aplicada a todos os elementos de custo, exceto MATERIAL."""
        return self.aliquota_imposto if self.aliquota_imposto is not None else ALIQUOTA_PADRAO

    @property
    def aliquota_efetiva(self):
        """
        Alíquota aplicada ao custo de MATERIAL, quando o contrato marca
        `desconta_credito_pis_cofins`.

        `credito_pis_cofins_pct` é a PARCELA DO VALOR sobre a qual o imposto
        incide: com 85%, o PIS/COFINS de 9,25% vale só para 85% do montante, o
        que dá 9,25% × 0,85 = 7,8625% sobre o total.

        Até 14/10/2026 a conta era `aliq × (1 − pct)` — ou seja, 85% significava
        perder 85% do crédito e sobrar 1,3875%. Era o complemento disto, e a
        diferença não é pequena: 5,7× no exemplo acima. A leitura atual foi
        confirmada pelo usuário; se algum número antigo for reconferido, é por
        aqui que ele diverge.
        """
        aliq = self.aliquota_base
        if self.desconta_credito_pis_cofins and self.credito_pis_cofins_pct:
            aliq *= self.credito_pis_cofins_pct
        return aliq

    def aliquota_elemento(self, elemento):
        """Alíquota aplicável a um elemento de custo: o desconto de crédito
        PIS/COFINS (quando configurado) aplica-se apenas a MATERIAL."""
        return self.aliquota_efetiva if elemento == "MATERIAL" else self.aliquota_base

    @property
    def saldo_antecipacao(self):
        """Saldo da antecipação financeira = valor antecipado - valor já compensado."""
        if self.valor_antecipacao_financeira is None:
            return None
        return self.valor_antecipacao_financeira - (self.valor_compensado or 0)


class PedidoFilho(models.Model):
    """Pedido — vincula o contrato a uma filial específica."""
    contrato      = models.ForeignKey(Contrato, on_delete=models.CASCADE, related_name="pedidos")
    filial        = models.CharField(max_length=10)                   # 1001 | 1002 | 2003 | 2001
    numero_pedido = models.CharField(max_length=50, blank=True, null=True,
                       help_text="Número do pedido de compra (opcional)")
    data_inicio   = models.DateField(null=True, blank=True)
    data_fim      = models.DateField(null=True, blank=True)
    # Qual CADÊNCIA de bônus este pedido cobre, em contratos VOLUME_ACUMULADO
    # (1 = primeira, 2 = segunda...). O contrato vale `quantidade_contrato` e o
    # bônus dispara a cada `meta_volume_bonus`, então ele se divide em
    # quantidade/meta blocos — e cada pedido é um recorte do volume de um bloco.
    #
    # Cadastrado, e não derivado da ordem das entregas: a correspondência não é
    # 1-para-1 (na base há contrato com 6 pedidos para 5 cadências e outro com
    # 2 para 3), então nenhuma regra automática acerta. Vazio = pedido ainda
    # não atribuído; ele aparece numa linha "Sem cadência" para o volume não
    # sumir da tela (ver core/services/relatorio_bonificacao.py).
    cadencia_bonus = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Cadência de bônus que este pedido cobre (contratos "
                  "'A cada N m³ acumulados'). Vazio = não atribuído.")
    observacoes   = models.TextField(blank=True, null=True)
    criado_em     = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["contrato__fornecedor__nome", "filial"]

    def __str__(self):
        return f"{self.contrato.numero_contrato} / {self.filial}"


class OrdemProducao(models.Model):
    pedido_filho = models.ForeignKey(PedidoFilho, on_delete=models.CASCADE, related_name="ordens")
    numero_ordem = models.CharField(max_length=20)
    descricao    = models.CharField(max_length=200, blank=True, null=True)

    class Meta:
        unique_together = [("pedido_filho", "numero_ordem")]

    def __str__(self):
        return self.numero_ordem



class ContratoCustoMensal(models.Model):
    """Preços mensais — ligados ao contrato (valem para todos os pedidos)."""
    TIPOS = [
        ("FRETE",              "Frete"),
        ("FRETE_REVERSA",      "Frete Reversa"),
        ("FRETE_DEDICADO",     "Frete Dedicado"),
        ("FRETE_BIO_PIRANHA",  "Bio de Piranha"),
        ("COLHEITA",           "Colheita"),
        ("ESTRADAS",           "Estradas"),
        ("BONIFICACAO",        "Bonificação"),
        ("OUTROS",             "Outros"),
    ]
    contrato    = models.ForeignKey(Contrato, on_delete=models.CASCADE, related_name="custos_mensais")
    ano         = models.IntegerField()
    mes         = models.IntegerField()
    tipo_custo  = models.CharField(max_length=20, choices=TIPOS)  # noqa: max_length covers FRETE_BIO_PIRANHA (17)
    preco       = models.FloatField()
    meta_volume = models.FloatField(null=True, blank=True)
    observacoes = models.TextField(blank=True, null=True)
    criado_em   = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("contrato", "ano", "mes", "tipo_custo")]
        ordering = ["contrato", "ano", "mes", "tipo_custo"]



class PedidoCustoMensal(models.Model):
    """
    Preços mensais por elemento de custo — vinculados ao PedidoFilho (filial).
    Preço pode variar por filial (ex: frete LRV ≠ frete SMT).
    """
    TIPOS = [
        ("MATERIAL",           "Material"),
        ("FRETE",              "Frete"),
        ("FRETE_REVERSA",      "Frete Reversa"),
        ("FRETE_DEDICADO",     "Frete Dedicado"),
        ("FRETE_BIO_PIRANHA",  "Bio de Piranha"),
        ("COLHEITA",           "Colheita"),
        ("ESTRADAS",           "Estradas"),
        ("BONIFICACAO",        "Bonificação"),
        ("OUTROS",             "Outros"),
    ]
    pedido_filho = models.ForeignKey(
        PedidoFilho, on_delete=models.CASCADE, related_name="custos_mensais")
    ano          = models.IntegerField()
    mes          = models.IntegerField()
    tipo_custo   = models.CharField(max_length=20, choices=TIPOS)
    preco        = models.FloatField()
    meta_volume  = models.FloatField(null=True, blank=True)
    # Custo do mês em VALOR TOTAL (R$), para o que não é preço por m³: colheita
    # de mês sem entrega, frete de acerto, estorno de material. Quando
    # preenchido, vence `preco` para esse elemento naquele mês — o R$ do mês
    # passa a ser este valor, sem multiplicar pelo volume (ver
    # projecoes.py::_custo_mes_pedido).
    #
    # Existe porque Projeção de Compra modelava custo só como preço × volume, e
    # com volume zero nenhum preço unitário produz dinheiro. Eram 67 pedido/mês
    # e R$ 17,07 mi do FY 2026 que a tela não conseguia representar, enquanto
    # Gestão de Custos de Entrada os mostrava — a divergência que este campo
    # existe para fechar. Segue a mesma regra de alíquota de `preco`: bruto por
    # padrão, já-NET quando o elemento está em Projecao.custos_fechados.
    valor_total  = models.FloatField(null=True, blank=True)

    class Meta:
        unique_together = [("pedido_filho", "ano", "mes", "tipo_custo")]
        ordering = ["pedido_filho", "ano", "mes", "tipo_custo"]

    def __str__(self):
        return f"{self.pedido_filho} — {self.tipo_custo} {self.mes}/{self.ano}"


class Projecao(models.Model):
    """Projeção de volume — por pedido (filial específica)."""
    pedido_filho = models.ForeignKey(PedidoFilho, on_delete=models.CASCADE, related_name="projecoes")
    ano          = models.IntegerField()
    mes          = models.IntegerField()
    volume_m3    = models.FloatField(default=0)
    fechado      = models.BooleanField(default=False)
    custos_fechados = models.CharField(
        max_length=100, blank=True, default='',
        help_text="CSV de elementos congelados ao realizado no fechamento do mês (ex: 'MATERIAL,BONIFICACAO').")
    congelar_custos = models.BooleanField(
        default=False,
        help_text="O fechamento do mês pediu para igualar custos ao realizado. "
                  "Distingue 'fechei só o volume' de 'pedi custos mas nenhum "
                  "elemento tinha realizado no KOB1' — nos dois casos "
                  "custos_fechados fica vazio, e o efeito tem de ser diferente: "
                  "só o primeiro deixa os custos seguirem o cadastro (ver "
                  "core/views/projecoes.py::_custo_mes_pedido).")
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("pedido_filho", "ano", "mes")]
        ordering = ["pedido_filho", "ano", "mes"]


class ProjecaoFechamento(models.Model):
    """"Projeção de fechamento" do mês (04/12/2026, pedido do usuário): linha
    digitada na Projeção de Compra, embaixo do volume, para projetar como o mês
    vai fechar. Só acompanhamento: não entra em R$, Saldo á Projetar, corte do
    excesso, bônus, Gestão de Custos, Recebimento Diário, Excel nem no Fechar
    Mês — tudo isso segue Projecao.volume_m3. Tabela própria justamente para
    não tocar na Projecao."""
    pedido_filho  = models.ForeignKey(PedidoFilho, on_delete=models.CASCADE, related_name="projecoes_fechamento")
    ano           = models.IntegerField()
    mes           = models.IntegerField()
    volume_m3     = models.FloatField()
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("pedido_filho", "ano", "mes")]
        ordering = ["pedido_filho", "ano", "mes"]


class ProjecaoGrade(models.Model):
    """Contratos ativos na grade de projeções."""
    pedido_filho = models.OneToOneField(
        PedidoFilho, on_delete=models.CASCADE,
        related_name="grade_projecao")
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pedido_filho__contrato__fornecedor__nome"]

    def __str__(self):
        return f"Grade: {self.pedido_filho}"


class ClasseCusto(models.Model):
    ELEMENTOS = [
        ("MATERIAL",       "Material"),
        ("FRETE",          "Frete"),
        ("COLHEITA",       "Colheita/Picagem"),
        ("ESTRADAS",       "Estradas"),
        ("VOLUME_ESTOQUE", "Volume p/ Estoque"),
        ("OUTROS",         "Outros"),
    ]
    codigo         = models.IntegerField(primary_key=True)
    descricao      = models.CharField(max_length=100)
    elemento_custo = models.CharField(max_length=20, choices=ELEMENTOS)

    class Meta:
        ordering = ["codigo"]

    def __str__(self):
        return f"{self.codigo} – {self.descricao}"


class ContaContabil(models.Model):
    """Conta do razão geral (FAGLL03) mapeada para elemento de custo."""
    ELEMENTOS = [
        ("MATERIAL",       "Material"),
        ("FRETE",          "Frete"),
        ("COLHEITA",       "Colheita/Picagem"),
        ("ESTRADAS",       "Estradas"),
        ("VOLUME_ESTOQUE", "Volume p/ Estoque"),
        ("OUTROS",         "Outros"),
    ]
    codigo         = models.CharField(max_length=20, primary_key=True)
    descricao      = models.CharField(max_length=200)
    elemento_custo = models.CharField(max_length=20, choices=ELEMENTOS, blank=True, null=True)

    class Meta:
        ordering = ["codigo"]

    def __str__(self):
        return f"{self.codigo} – {self.descricao}"


class Kob1Lancamento(models.Model):
    nr_doc_referencia = models.CharField(max_length=30)
    divisao           = models.IntegerField()
    ordem             = models.IntegerField()
    denom_objeto      = models.CharField(max_length=200, blank=True, null=True)
    classe_custo      = models.ForeignKey(ClasseCusto, on_delete=models.PROTECT, db_column="classe_custo_id")
    valor             = models.FloatField()
    quantidade        = models.FloatField(default=0)
    unidade           = models.CharField(max_length=5, blank=True, null=True)
    documento_compras = models.IntegerField(null=True, blank=True)
    item_doc          = models.IntegerField(default=0)
    data_documento    = models.DateField(null=True, blank=True)
    data_lancamento   = models.DateField(null=True, blank=True)
    periodo           = models.IntegerField()
    exercicio         = models.IntegerField()
    tipo_documento    = models.CharField(max_length=5, blank=True, null=True)
    operacao_ref      = models.CharField(max_length=10, blank=True, null=True)
    importado_em      = models.DateTimeField(auto_now=True)

    class Meta:
        # SEM unique_together (removido em 15/10/2026).
        #
        # A chave era (nr_doc_referencia, item_doc, ordem, classe_custo, valor,
        # periodo, exercicio) e vinha de uma correção anterior, quando
        # doc+item sozinhos colidiam nos estornos. Mas o KOB1 emite lançamentos
        # de rateio (SF/BKPFF, "COFINS a recuperar", fechamento do mês) que são
        # IDÊNTICOS nas 28 colunas do export: mesmo documento, item=0, mesma
        # ordem, mesma classe, mesmo valor, sem quantidade e sem documento de
        # compras. Num arquivo real eram 805 linhas em 18 chaves — 511 delas
        # num grupo só —, e o `INSERT OR REPLACE` guardava UMA de cada,
        # perdendo R$ 34.147,26.
        #
        # Nenhuma coluna do export separa essas linhas (testados Documento de
        # compras, Data de lançamento e Qtd. total entrada): não existe chave
        # natural possível. Por isso o import passou a TROCAR O PERÍODO
        # inteiro, como KKML0 e FBL1N já faziam — ver core/views/kob1.py.
        indexes = [
            models.Index(fields=["ordem", "periodo", "exercicio"]),
            models.Index(fields=["divisao", "periodo", "exercicio"]),
            models.Index(fields=["exercicio", "periodo"], name="kob1_periodo_idx"),
        ]


class Kob1ImportLog(models.Model):
    nome_arquivo      = models.CharField(max_length=200, blank=True, null=True)
    total_lidas       = models.IntegerField()
    inseridas         = models.IntegerField()
    # Mantido por compatibilidade com os logs antigos: desde 15/10/2026 o
    # import troca o período inteiro em vez de fazer upsert, então nada é
    # "atualizado" — grava 0. `periodos` diz quais meses o arquivo substituiu,
    # igual a Kkml0ImportLog e Fbl1nImportLog.
    atualizadas       = models.IntegerField()
    periodos          = models.CharField(max_length=200, blank=True, default="")
    ignoradas         = models.IntegerField()
    avisos            = models.TextField(blank=True, null=True)
    duracao_segundos  = models.FloatField(null=True)
    importado_em      = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-importado_em"]


class Fbl1nLancamento(models.Model):
    """
    Relatório SAP FBL1N (partidas de fornecedor) — uma linha por item de
    documento contábil do fornecedor, aberto ou compensado.

    Diferente do KKML0, aqui existe chave de documento (`numero_documento`),
    mas o MESMO documento aparece em várias linhas (uma por partida), então a
    reimportação troca o PERÍODO inteiro em vez de fazer upsert linha a linha
    — ver `importar()` em core/views/fbl1n.py.

    Três campos não vêm da planilha, são derivados na importação:

      exercicio / periodo  da Data de lançamento (é a data contábil, a que
                           define em que mês a partida pertence — não a de
                           documento nem a de vencimento)
      em_aberto            verdadeiro quando não há Data de compensação. É a
                           definição do próprio FBL1N: partida sem compensação
                           é partida em aberto.
    """
    # Identificação do fornecedor e da unidade
    conta             = models.IntegerField()
    nome              = models.CharField(max_length=200, blank=True, default="")
    empresa           = models.IntegerField(null=True, blank=True)
    divisao           = models.IntegerField(null=True, blank=True)

    # Datas
    data_documento     = models.DateField(null=True, blank=True)
    data_lancamento    = models.DateField(null=True, blank=True)
    data_pagamento     = models.DateField(null=True, blank=True)
    vencimento_liquido = models.DateField(null=True, blank=True)
    data_entrada       = models.DateField(null=True, blank=True)
    data_compensacao   = models.DateField(null=True, blank=True)

    # Documentos
    numero_documento  = models.BigIntegerField(null=True, blank=True)
    doc_compensacao   = models.BigIntegerField(null=True, blank=True)
    documento_compras = models.BigIntegerField(null=True, blank=True)
    ordem             = models.BigIntegerField(null=True, blank=True)
    tipo_documento    = models.CharField(max_length=4,   blank=True, default="")
    referencia        = models.CharField(max_length=100, blank=True, default="")
    referencia_fatura = models.CharField(max_length=100, blank=True, default="")
    atribuicao        = models.CharField(max_length=100, blank=True, default="")
    texto             = models.CharField(max_length=200, blank=True, default="")
    usuario           = models.CharField(max_length=50,  blank=True, default="")
    denom_material    = models.CharField(max_length=200, blank=True, default="")
    elemento_pep      = models.CharField(max_length=50,  blank=True, default="")

    # Condições de pagamento
    banco_empresa       = models.CharField(max_length=20, blank=True, default="")
    bloqueio_pgto       = models.CharField(max_length=10, blank=True, default="")
    condicoes_pagamento = models.CharField(max_length=20, blank=True, default="")
    forma_pagamento     = models.CharField(max_length=10, blank=True, default="")
    receb_pagto         = models.CharField(max_length=50, blank=True, default="")

    # Valores. `montante` é o da MOEDA INTERNA (BRL) — é o que soma entre
    # documentos; `montante_moeda_doc` fica só para conferência da origem.
    montante               = models.FloatField(default=0)
    montante_moeda_doc     = models.FloatField(default=0)
    montante_base_desconto = models.FloatField(default=0)
    montante_base_irf      = models.FloatField(default=0)
    montante_irf           = models.FloatField(default=0)
    taxa_cambio            = models.FloatField(default=0)
    moeda_documento        = models.CharField(max_length=5, blank=True, default="")
    moeda_interna          = models.CharField(max_length=5, blank=True, default="")

    # Colunas de símbolo do FBL1N: vêm vazias no export atual, mas existem no
    # layout — mantidas para o import não quebrar se o SAP passar a preenchê-las.
    simbolo_partida    = models.CharField(max_length=20, blank=True, default="")
    cod_razao_especial = models.CharField(max_length=10, blank=True, default="")
    simbolo_vencimento = models.CharField(max_length=20, blank=True, default="")

    # Derivados (ver docstring)
    exercicio    = models.IntegerField()
    periodo      = models.IntegerField()
    em_aberto    = models.BooleanField(default=True)
    importado_em = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["exercicio", "periodo"], name="fbl1n_periodo_idx"),
            models.Index(fields=["conta", "em_aberto"],   name="fbl1n_conta_aberto_idx"),
            models.Index(fields=["divisao", "exercicio", "periodo"]),
            models.Index(fields=["vencimento_liquido"]),
        ]

    def __str__(self):
        return f"{self.numero_documento} - {self.nome}"


class Fbl1nImportLog(models.Model):
    nome_arquivo     = models.CharField(max_length=200, blank=True, null=True)
    total_lidas      = models.IntegerField()
    inseridas        = models.IntegerField()
    periodos         = models.CharField(max_length=200, blank=True, default="")
    duracao_segundos = models.FloatField(null=True)
    importado_em     = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-importado_em"]


class Zmm172Item(models.Model):
    """
    Relatório SAP ZMM172 (contratos de compra e seus pedidos) — uma linha por
    item de contrato × item de pedido. O mesmo contrato/item aparece numa
    linha por pedido filho; a `qtd_contrato` e o `valor_pedido_bruto` vêm só
    na PRIMEIRA linha do item (nas outras o SAP manda 0), então somar a coluna
    não conta o contrato duas vezes.

    É uma FOTOGRAFIA da posição atual, não um movimento por período: cada
    importação substitui a base inteira (ver core/views/zmm172.py::importar).
    """
    empresa              = models.IntegerField(null=True, blank=True)
    safra                = models.CharField(max_length=30, blank=True, default="")
    status_contrato      = models.CharField(max_length=30, blank=True, default="")
    numero_jur           = models.CharField(max_length=30, blank=True, default="")
    numero_contrato      = models.BigIntegerField()
    item                 = models.IntegerField(null=True, blank=True)
    numero_pedido        = models.BigIntegerField(null=True, blank=True)
    item_pedido          = models.IntegerField(null=True, blank=True)

    fornecedor           = models.BigIntegerField(null=True, blank=True)   # BP
    nome_fornecedor      = models.CharField(max_length=200, blank=True, default="")
    fazenda_origem       = models.CharField(max_length=200, blank=True, default="")
    municipio            = models.CharField(max_length=100, blank=True, default="")

    inicio_validade      = models.DateField(null=True, blank=True)
    fim_validade         = models.DateField(null=True, blank=True)
    data_ipca            = models.DateField(null=True, blank=True)

    # Texto, como Contrato.material_codigo — é por ele que se cruza com o cadastro.
    material_codigo      = models.CharField(max_length=20, blank=True, default="")
    material_descricao   = models.CharField(max_length=200, blank=True, default="")
    unidade              = models.CharField(max_length=10, blank=True, default="")
    modalidade_pagamento = models.CharField(max_length=50, blank=True, default="")

    area_ha              = models.FloatField(default=0)
    expectativa_min_mst_ha = models.FloatField(null=True, blank=True)
    preco_bruto          = models.FloatField(default=0)
    valor_pedido_bruto   = models.FloatField(default=0)
    qtd_contrato         = models.FloatField(default=0)
    qtd_pedido           = models.FloatField(default=0)
    qtd_entregue         = models.FloatField(default=0)
    saldo_pedido         = models.FloatField(default=0)
    saldo_contrato       = models.FloatField(default=0)

    # Layout de 18/11/2026 (52 colunas). Vazios quando o arquivo é do layout
    # antigo (28 colunas). Conferido contra o cadastro na mesma data:
    # Incoterms bate com Contrato.modalidade_transporte em 328 de 342 linhas;
    # Ordem com a OrdemProducao em 340 de 346; Centro com a filial do pedido
    # nas 14 em que vem; Colheita própria/Custo estrada (Sim/Não) com
    # tem_colheita/tem_estradas quando preenchidos. Os demais (bônus,
    # adiantamento, preço unitário, tipo de fornecedor, projeto) NÃO batem com
    # o cadastro e ficam só para consulta.
    projeto              = models.CharField(max_length=30, blank=True, default="")
    tipo_fornecedor      = models.CharField(max_length=10, blank=True, default="")
    centro               = models.CharField(max_length=10, blank=True, default="")
    matricula_fazenda    = models.CharField(max_length=200, blank=True, default="")
    complemento          = models.FloatField(null=True, blank=True)
    qtd_faturada         = models.FloatField(null=True, blank=True)
    cadencia_mensal      = models.FloatField(null=True, blank=True)
    modalidade_bonus     = models.IntegerField(null=True, blank=True,
                               help_text="Código do SAP: 1 mensal, 2 fim do contrato, 3 volume acumulado.")
    valor_adiantado      = models.FloatField(null=True, blank=True)
    valor_compensado     = models.FloatField(null=True, blank=True)
    saldo_adiantamento   = models.FloatField(null=True, blank=True)
    regra_abatimento     = models.CharField(max_length=100, blank=True, default="")
    nr_rotacoes          = models.IntegerField(null=True, blank=True)
    regiao               = models.CharField(max_length=10, blank=True, default="")
    elemento_pep         = models.CharField(max_length=50, blank=True, default="")
    cessao_onerosa       = models.CharField(max_length=100, blank=True, default="")
    mais_valia           = models.FloatField(null=True, blank=True)
    garantias            = models.CharField(max_length=200, blank=True, default="")
    ordem                = models.CharField(max_length=20, blank=True, default="")
    incoterms            = models.CharField(max_length=10, blank=True, default="")
    colheita_propria     = models.CharField(max_length=5, blank=True, default="")   # "Sim"/"Não"/""
    custo_estrada        = models.CharField(max_length=5, blank=True, default="")   # "Sim"/"Não"/""
    preco_unitario       = models.FloatField(null=True, blank=True)
    cod_modalidade_pagamento = models.IntegerField(null=True, blank=True)

    importado_em         = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["numero_contrato"]),
            models.Index(fields=["numero_pedido"]),
            models.Index(fields=["numero_jur"]),
            models.Index(fields=["status_contrato"]),
            models.Index(fields=["safra"]),
        ]

    def __str__(self):
        return f"{self.numero_contrato}/{self.item} - {self.numero_pedido}"


class Zmm172ImportLog(models.Model):
    nome_arquivo     = models.CharField(max_length=200, blank=True, null=True)
    total_lidas      = models.IntegerField()
    inseridas        = models.IntegerField()
    duracao_segundos = models.FloatField(null=True)
    importado_em     = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-importado_em"]


class SgfRomaneio(models.Model):
    """
    Romaneio de carregamento do SGF (sistema de gestão florestal) — traz o que
    o SAP não tem: o TALHÃO (e a quadra/pilha) de onde saiu cada carga.

    Liga com a ZSD033N pelo `romaneio_sap` (coluna "Extra 01" do SGF) =
    ZSD033NLancamento.nr_romaneio: daí vêm contrato de venda, nota e cliente.
    Medido no primeiro export (14/11/2026): 1.001 de 1.237 romaneios batem.

    A importação ACUMULA (ver core/views/sgf.py::importar): o export do SGF é
    por período, então cada arquivo substitui só os romaneios que traz (pelo
    `id_sgf`) e mantém os das importações anteriores.
    """
    id_sgf                  = models.BigIntegerField(unique=True, help_text="Id do romaneio no SGF.")
    num_cem                 = models.BigIntegerField(null=True, blank=True, db_index=True,
                                  help_text="Nº do romaneio (CEM) no SGF.")
    serie                   = models.CharField(max_length=10, blank=True, default="")
    aprovacao               = models.CharField(max_length=30, blank=True, default="")
    romaneio_sap            = models.CharField(max_length=20, blank=True, default="", db_index=True,
                                  help_text='Nº do romaneio no SAP ("Extra 01") — liga com a ZSD033N.')
    nota_fiscal             = models.CharField(max_length=20, blank=True, default="")
    unidade_gestao          = models.CharField(max_length=100, blank=True, default="")
    regiao                  = models.CharField(max_length=100, blank=True, default="")
    projeto_codigo          = models.CharField(max_length=30, blank=True, default="", db_index=True)
    projeto                 = models.CharField(max_length=100, blank=True, default="",
                                  help_text="Nome do projeto (fazenda) no SGF.")
    talhao                  = models.CharField(max_length=30, blank=True, default="", db_index=True)
    quadra_pilha            = models.CharField(max_length=50, blank=True, default="")
    data_emissao            = models.DateTimeField(null=True, blank=True, db_index=True)
    inicio_carga            = models.DateTimeField(null=True, blank=True)
    fim_carga               = models.DateTimeField(null=True, blank=True)
    chegada_balanca         = models.DateTimeField(null=True, blank=True)
    saida_balanca           = models.DateTimeField(null=True, blank=True)
    inicio_descarga         = models.DateTimeField(null=True, blank=True)
    fim_descarga            = models.DateTimeField(null=True, blank=True)
    data_vencimento         = models.DateField(null=True, blank=True)
    registro                = models.DateField(null=True, blank=True)
    localidade              = models.CharField(max_length=100, blank=True, default="")
    distancia               = models.FloatField(null=True, blank=True)
    distancia_chao          = models.FloatField(null=True, blank=True)
    distancia_asfalto       = models.FloatField(null=True, blank=True)
    transportadora          = models.CharField(max_length=200, blank=True, default="",
                                  help_text='"Empresa" no SGF.')
    fornecedor              = models.CharField(max_length=200, blank=True, default="")
    fornecedor_carregamento = models.CharField(max_length=200, blank=True, default="")
    tipo_conjunto           = models.CharField(max_length=50, blank=True, default="")
    cavalo_mecanico         = models.CharField(max_length=30, blank=True, default="")
    implementos             = models.CharField(max_length=100, blank=True, default="")
    peso_bruto              = models.FloatField(null=True, blank=True)
    tara                    = models.FloatField(null=True, blank=True)
    peso_liquido            = models.FloatField(null=True, blank=True)
    volume                  = models.FloatField(null=True, blank=True)
    volume_pivotex          = models.FloatField(null=True, blank=True)
    produto_origem          = models.CharField(max_length=100, blank=True, default="")
    produto_destino         = models.CharField(max_length=100, blank=True, default="")
    local_destino           = models.CharField(max_length=200, blank=True, default="")
    patio_destino           = models.CharField(max_length=100, blank=True, default="")
    criado_por              = models.CharField(max_length=100, blank=True, default="")
    modificado_por          = models.CharField(max_length=100, blank=True, default="")
    ultima_atualizacao      = models.DateTimeField(null=True, blank=True)
    importado_em            = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-data_emissao", "-num_cem"]

    def __str__(self):
        return f"SGF {self.num_cem} – talhão {self.talhao}"


class SgfImportLog(models.Model):
    nome_arquivo     = models.CharField(max_length=200, blank=True, null=True)
    total_lidas      = models.IntegerField()
    inseridas        = models.IntegerField()
    atualizadas      = models.IntegerField()
    ignoradas        = models.IntegerField()
    duracao_segundos = models.FloatField(null=True)
    importado_em     = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-importado_em"]


class MedicaoCliente(models.Model):
    """
    Medição dos clientes EXTERNOS: o volume que o cliente mediu/recebeu em
    cada nota da FS Florestal (planilha "Medição Clientes", mantida à mão com
    todo o histórico). Cruza com a ZSD033N por BP do cliente + nº da nota
    (ver core/services/medicao_clientes.py).

    A planilha é a fonte inteira: cada importação SUBSTITUI a base. Linhas
    repetidas (mesma nota duas vezes) entram como vieram e são apontadas na
    conciliação.
    """
    linha_planilha    = models.IntegerField(null=True, blank=True)
    cliente           = models.CharField(max_length=200, blank=True, default="")
    bp_cliente        = models.CharField(max_length=20, db_index=True)
    localidade        = models.CharField(max_length=100, blank=True, default="")
    data_pesagem      = models.DateField(null=True, blank=True,
                            help_text="Dt. Pesagem Inicial no cliente.")
    nota_fiscal       = models.CharField(max_length=20, db_index=True,
                            help_text="Nº da nota da FS Florestal, sem zeros à esquerda.")
    nota_fiscal_terceiro = models.CharField(max_length=30, blank=True, default="")
    unidade           = models.CharField(max_length=5, blank=True, default="",
                            help_text="Unidade da medição (M3 ou TO).")
    bp_transportadora = models.CharField(max_length=20, blank=True, default="")
    transportadora    = models.CharField(max_length=200, blank=True, default="")
    quantidade        = models.FloatField(null=True, blank=True,
                            help_text="Qtde. Entregue medida pelo cliente.")
    umidade           = models.FloatField(null=True, blank=True)
    importado_em      = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-data_pesagem", "bp_cliente", "nota_fiscal"]

    def __str__(self):
        return f"NF {self.nota_fiscal} – BP {self.bp_cliente}"


class MedicaoClienteImportLog(models.Model):
    nome_arquivo     = models.CharField(max_length=200, blank=True, null=True)
    total_lidas      = models.IntegerField()
    inseridas        = models.IntegerField()
    ignoradas        = models.IntegerField()
    duracao_segundos = models.FloatField(null=True)
    importado_em     = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-importado_em"]


class ApontamentoCampo(models.Model):
    """
    Apontamento de carregamento feito na aplicação online (online/), trazido
    pela ponte (core/services/ponte_online.py). O operador confirma na fazenda
    o talhão de cada carga do SGF; se marcar outro talhão, o supervisor de
    operação decide. Dono do dado: a aplicação online — aqui é só a cópia.

    No cálculo da colheita (_sgf_por_projeto), a carga com situação APROVADO
    passa a contar no talhão apontado, e não no do SGF.
    """
    SITUACOES = [
        ("CONFIRMADO", "Confirmado"),     # mesmo talhão do SGF
        ("PENDENTE",   "Aguardando aprovação"),
        ("APROVADO",   "Aprovado"),       # vale o talhão apontado
        ("REPROVADO",  "Reprovado"),      # vale o talhão do SGF
    ]
    id_online       = models.BigIntegerField(unique=True,
                          help_text="Id do apontamento na aplicação online.")
    seq_online      = models.BigIntegerField(default=0, db_index=True,
                          help_text="Sequência da última alteração no online; o maior valor "
                                    "é até onde a ponte já buscou.")
    id_sgf          = models.BigIntegerField(db_index=True, help_text="Carga (SgfRomaneio.id_sgf).")
    talhao_sgf      = models.CharField(max_length=30, blank=True, default="")
    talhao_apontado = models.CharField(max_length=30)
    placa           = models.CharField(max_length=7, blank=True, default="",
                          help_text="Placa do caminhão (foto da placa no apontamento).")
    situacao        = models.CharField(max_length=12, choices=SITUACOES)
    operador        = models.CharField(max_length=150, blank=True, default="")
    apontado_em     = models.DateTimeField(null=True, blank=True)
    decidido_por    = models.CharField(max_length=150, blank=True, default="")
    decidido_em     = models.DateTimeField(null=True, blank=True)
    observacao      = models.TextField(blank=True, default="")
    recebido_em     = models.DateTimeField(auto_now=True)
    # Nota FORA DO SGF (venda da FS Florestal sem romaneio no SGF): o operador
    # leu a chave do DANFE no Portal e escolheu a fazenda e o talhão. id_sgf é
    # um número do Portal (não há SgfRomaneio); a nota se acha pela chave na
    # ZSD033N e conta no talhão apontado (florestal.py::_linhas_fora_do_sgf).
    avulsa          = models.BooleanField(default=False, db_default=False)
    chave_nfe       = models.CharField(max_length=44, blank=True, default="", db_default="",
                          db_index=True)
    jur_id          = models.IntegerField(null=True, blank=True,
                          help_text="Fazenda escolhida no Portal (ContratoJUR.id) — nota fora do SGF.")
    # Caminhão programado no LogBio (13/12/2026): a(s) placa(s) que o Portal
    # sugeriu e se a placa apontada era outra. Só aviso — não muda nada.
    placa_logbio      = models.CharField(max_length=40, blank=True, default="")
    placa_fora_logbio = models.BooleanField(default=False)

    class Meta:
        ordering = ["-apontado_em"]


class TicketDescarga(models.Model):
    """
    Ticket de descarga de uma nota de CLIENTE externo, lançado pela
    transportadora no Portal de Campo (online/descarga) e trazido pela ponte
    (core/services/ponte_online.py). Dono do dado: o Portal — aqui é a cópia.

    No cálculo da colheita (_sgf_por_projeto) a nota de cliente sem a
    planilha Medição Clientes e com ticket conta como ENTREGUE pelo volume do
    ticket (status TICKET). Quando a planilha chega, vale ela, e a diferença
    entre a planilha e o ticket aparece na aba Descarga Clientes.

    Casa com a nota por BP do cliente + nº da nota + data da nota (a mesma
    chave da Medição Clientes).
    """
    id_online       = models.BigIntegerField(unique=True, help_text="Id do ticket no Portal de Campo.")
    seq_online      = models.BigIntegerField(default=0, db_index=True,
                          help_text="Sequência da última alteração no Portal; o maior valor é até "
                                    "onde a ponte já buscou.")
    id_sgf          = models.BigIntegerField(db_index=True, help_text="Carga (SgfRomaneio.id_sgf).")
    nota            = models.CharField(max_length=20, db_index=True)
    data_nf         = models.DateField(null=True, blank=True)
    bp_cliente      = models.CharField(max_length=20, blank=True, default="")
    cliente         = models.CharField(max_length=200, blank=True, default="")
    transportadora  = models.CharField(max_length=200, blank=True, default="")
    numero_ticket   = models.CharField(max_length=30)
    descarregado_em = models.DateTimeField(null=True, blank=True)
    peso_liquido_t  = models.FloatField(null=True, blank=True)
    volume_m3       = models.FloatField(null=True, blank=True)
    observacao      = models.TextField(blank=True, default="")
    lancado_por     = models.CharField(max_length=150, blank=True, default="")
    lancado_em      = models.DateTimeField(null=True, blank=True)
    recebido_em     = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-descarregado_em"]


class ComplementoPortal(models.Model):
    """
    Carga do SGF carimbada no Portal de Campo pelo Administrador como NOTA DE
    COMPLEMENTO (12/12/2026): não tem caminhão. No SGF ela tem romaneio
    próprio, igual a uma carga normal, então só o carimbo diz o que é.
    Trazida pela ponte (GET /api/ponte/complementos); dono do dado: o Portal.

    No cálculo da colheita (_sgf_por_projeto) a nota de CLIENTE da carga
    carimbada conta como entregue com o próprio volume faturado (status
    COMPLEMENTAR), igual à linha sem quantidade da Medição Clientes — que
    continua valendo antes dela. Nota FS não muda: espera a entrada na ZCP015.
    Desfeito no Portal = ativo False.
    """
    id_online   = models.BigIntegerField(unique=True, help_text="Id do carimbo no Portal de Campo.")
    seq_online  = models.BigIntegerField(default=0, db_index=True,
                      help_text="Sequência da última alteração no Portal; o maior valor é até "
                                "onde a ponte já buscou.")
    id_sgf      = models.BigIntegerField(db_index=True, help_text="Carga (SgfRomaneio.id_sgf).")
    notas       = models.JSONField(default=list, blank=True, help_text="Nº das notas da carga no carimbo.")
    ativo       = models.BooleanField(default=True)
    marcado_por = models.CharField(max_length=150, blank=True, default="")
    marcado_em  = models.DateTimeField(null=True, blank=True)
    recebido_em = models.DateTimeField(auto_now=True)


class ViagemLogistica(models.Model):
    """
    Viagem do sistema logístico LogBio ("Controle de Viagens", 12/12/2026):
    status operacional de cada caminhão/nota e o horário de cada etapa,
    carimbado pelo rastreador ao cruzar as cercas eletrônicas. Trazida pelo
    robô (core/services/viagens_robo.py) na suíte de atualização; dono do
    dado: o LogBio. Só para MOSTRAR (pedido do usuário): não muda volume,
    entrega nem apontamento.

    Casa com a nota da ZSD033N pelo NÚMERO (nf_numero) e a data mais próxima
    (core/services/viagens.py::viagem_da_nota) — medido em 12/12/2026: sem
    nenhuma ambiguidade num mês.
    """
    codigo       = models.CharField(max_length=20, unique=True, help_text="Código da viagem no LogBio.")
    status       = models.CharField(max_length=30, blank=True, default="",
                                    help_text="Como o LogBio mostra: Em Carregamento, Viagem Descarga…")
    alerta       = models.BooleanField(default=False)
    fazenda      = models.CharField(max_length=120, blank=True, default="")
    cliente      = models.CharField(max_length=120, blank=True, default="")
    nota_fiscal  = models.CharField(max_length=30, blank=True, default="", help_text="Como veio (\"sem nota\").")
    nf_numero    = models.BigIntegerField(null=True, blank=True, db_index=True)
    quantidade_nf = models.CharField(max_length=30, blank=True, default="", help_text="Ex.: 105 m³, 35 t.")
    descarregada_m3 = models.FloatField(null=True, blank=True)
    cte          = models.CharField(max_length=30, blank=True, default="")
    transportador = models.CharField(max_length=200, blank=True, default="")
    placa        = models.CharField(max_length=10, blank=True, default="")
    motorista    = models.CharField(max_length=120, blank=True, default="",
                                    help_text="Nome do motorista da viagem (só o nome; CPF e telefone não vêm).")
    # Marcos da viagem (início de cada etapa).
    saida_vazio                = models.DateTimeField(null=True, blank=True)
    chegada_patio_carregamento = models.DateTimeField(null=True, blank=True)
    inicio_carregamento        = models.DateTimeField(null=True, blank=True)
    saida_carregado            = models.DateTimeField(null=True, blank=True)
    chegada_patio_descarga     = models.DateTimeField(null=True, blank=True)
    inicio_descarga            = models.DateTimeField(null=True, blank=True)
    finalizada_em              = models.DateTimeField(null=True, blank=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-codigo"]

    def __str__(self):
        return f"Viagem {self.codigo} ({self.status})"


class VeiculoLogistica(models.Model):
    """
    Cadastro de veículos do LogBio (tela Veículos, 13/12/2026): o conjunto
    que a placa do cavalo puxa — carreta, capacidade, pesos, eixos — e a
    transportadora. Trazido pelo robô junto com as viagens; o Portal de Campo
    mostra ao operador o caminhão programado antes de apontar (pedido do
    usuário). Dono do dado: o LogBio. Do motorista, só o nome principal.
    """
    placa_cavalo    = models.CharField(max_length=10, unique=True)
    placa_carreta   = models.CharField(max_length=10, blank=True, default="")
    transportadora  = models.CharField(max_length=200, blank=True, default="")
    motorista       = models.CharField(max_length=120, blank=True, default="",
                                       help_text="Motorista principal (só o nome).")
    volume_reboque_m3 = models.FloatField(null=True, blank=True, help_text="Capacidade da carreta (m³).")
    peso_tara_kg    = models.FloatField(null=True, blank=True)
    peso_bruto_kg   = models.FloatField(null=True, blank=True)
    eixos           = models.CharField(max_length=10, blank=True, default="")
    tracao          = models.CharField(max_length=10, blank=True, default="")
    operacao        = models.CharField(max_length=30, blank=True, default="", help_text="Ex.: spot, dedicado.")
    ativo           = models.BooleanField(default=True)
    atualizado_em   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["placa_cavalo"]

    def __str__(self):
        return self.placa_cavalo


class MaterialConversao(models.Model):
    codigo          = models.CharField(max_length=20, primary_key=True)
    descricao       = models.CharField(max_length=100)
    label           = models.CharField(max_length=100, blank=True, default="")
    grupo           = models.CharField(max_length=50,  blank=True, default="")
    unidade_medida  = models.CharField(max_length=5,   default="M3")
    fator_conversao = models.FloatField()

    class Meta:
        ordering = ["codigo"]

    def __str__(self):
        return f"{self.codigo} – {self.descricao} (×{self.fator_conversao})"



# ═══════════════════════════════════════════════════════════════════════════════
# Módulo FS FLORESTAL
# ═══════════════════════════════════════════════════════════════════════════════

class MaterialEntrada(models.Model):
    """Materiais que entram na FS Indústria (ZCP015)."""
    codigo    = models.CharField(max_length=20, primary_key=True)
    descricao = models.CharField(max_length=100)
    class Meta:
        ordering = ["codigo"]
    def __str__(self):
        return f"{self.codigo} – {self.descricao}"


class MaterialVenda(models.Model):
    """Materiais vendidos pela FS Florestal (ZSD033N)."""
    TIPOS = [("EXTERNO", "Cliente Externo"), ("INTERCOMPANY", "Intercompany FS Indústria")]
    UMS   = [("M3", "m³"), ("TO", "Toneladas"), ("KG", "Quilogramas")]
    codigo          = models.CharField(max_length=20, primary_key=True)
    descricao       = models.CharField(max_length=100)
    tipo            = models.CharField(max_length=15, choices=TIPOS, default="EXTERNO",
                          help_text="Tipo de cliente: Externo ou Intercompany.")
    unidade_medida  = models.CharField(max_length=5, choices=UMS,
                          help_text="Unidade de medida do material (M3, TO ou KG).")
    class Meta:
        ordering = ["codigo"]
    def __str__(self):
        return f"{self.codigo} – {self.descricao}"


class Cliente(models.Model):
    """Clientes da FS Florestal — internos (FS Indústria) e externos."""
    TIPOS = [("INTERNO", "Interno FS Indústria"), ("EXTERNO", "Externo")]
    bp        = models.CharField(max_length=20, unique=True)
    nome      = models.CharField(max_length=200)
    cnpj_cpf  = models.CharField(max_length=14, blank=True, default="", db_index=True,
                    validators=[validar_cnpj_cpf],
                    help_text="CNPJ (14) ou CPF (11), só os dígitos (ver normalizar_cnpj_cpf).")
    tipo      = models.CharField(max_length=10, choices=TIPOS, default="EXTERNO")
    status    = models.CharField(max_length=10, default="Ativo")
    # O que o ticket de descarga deste cliente traz (Portal de Campo): a
    # medição em m³ ou o peso da balança. Vazio = pela unidade do material da
    # nota. Ex.: a NEOVIA compra em m³ mas pesa em kg (21/11/2026).
    TICKET_UNIDADES = [("", "Pela unidade do material"), ("M3", "Medição (m³)"), ("TO", "Peso (kg / t)")]
    ticket_unidade = models.CharField(max_length=2, blank=True, default="", db_default="",
                                      choices=TICKET_UNIDADES)
    criado_em = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ["nome"]
    def __str__(self):
        return f"{self.bp} – {self.nome}"


class ContratoJUR(models.Model):
    """
    Contrato JUR — representa o direito de exploração de uma fazenda.
    É o nível mais alto da hierarquia de contratos.
    Um JUR pode ter múltiplos contratos de venda para destinos diferentes.
    """
    numero_jur        = models.CharField(max_length=20, unique=True, db_index=True)
    nome_fomentado    = models.CharField(max_length=200, blank=True, null=True,
                            help_text="Nome do fomentado / proprietário da fazenda.")
    fazenda           = models.CharField(max_length=200, blank=True, null=True)
    area_hectares     = models.FloatField(null=True, blank=True)
    volume_estimado_m3= models.FloatField(null=True, blank=True,
                            help_text="Volume estimado pelo inventário (m³).")
    fornecedor        = models.ForeignKey(
                            Fornecedor, on_delete=models.SET_NULL,
                            null=True, blank=True,
                            related_name="contratos_jur",
                            help_text="Fornecedor SAP vinculado (opcional).")
    data_inicio       = models.DateField(null=True, blank=True)
    data_fim          = models.DateField(null=True, blank=True)
    ativo             = models.BooleanField(default=True)
    observacoes       = models.TextField(blank=True, null=True)
    projeto_sgf       = models.CharField(max_length=30, blank=True, default="",
                            help_text="Código do projeto no SGF (ex.: AUT3) — de onde vem o "
                                      "transportado por talhão. Vazio: o projeto do SGF com o "
                                      "mesmo nome da fazenda.")
    # Tolerância PADRÃO dos talhões do inventário (cada talhão pode ter a sua,
    # ver InventarioTalhao). Vazio = sem limite.
    limite_transporte_pct = models.FloatField(null=True, blank=True,
                                help_text="Padrão: % do inventário transportado a partir do "
                                          "qual o talhão é bloqueado para apontamento.")
    # Desde 10/12/2026 o bloqueio padrão é editado no Portal de Campo e chega
    # pela ponte (GET /api/ponte/fazendas); o maior valor é até onde já buscou.
    seq_fazenda_online = models.BigIntegerField(default=0, help_text=(
        "Sequência da última edição do bloqueio padrão recebida do Portal de Campo."))
    criado_em         = models.DateTimeField(auto_now_add=True)
    atualizado_em     = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["numero_jur"]

    def __str__(self):
        return f"JUR {self.numero_jur} – {self.fazenda or self.fornecedor.nome}"


class InventarioTalhao(models.Model):
    """
    Inventário florestal da fazenda do JUR, por talhão: área e volume por
    hectare. Com inventário cadastrado, a área e o volume estimado do JUR são
    os TOTAIS dele (ver core/views/florestal.py::_gravar_inventario).
    """
    # Etapa da operação no talhão, na ordem em que acontece: cada etapa tem a
    # fase em andamento (-ando) e a concluída (-ado).
    STATUS = [
        ("EM_PE",         "Em pé"),
        ("DERRUBANDO",    "Derrubando"),
        ("DERRUBADO",     "Derrubado"),
        ("ARRASTANDO",    "Arrastando"),
        ("ARRASTADO",     "Arrastado"),
        ("PICANDO",       "Picando"),
        ("TRANSPORTANDO", "Transportando"),
        ("FINALIZADO",    "Finalizado"),
    ]

    contrato_jur = models.ForeignKey(ContratoJUR, on_delete=models.CASCADE,
                                     related_name="inventario")
    talhao       = models.CharField(max_length=30)
    area_ha      = models.FloatField(help_text="Área do talhão (ha).")
    volume_m3_ha = models.FloatField(help_text="Volume do inventário por hectare (m³/ha).")
    # Colhido, arrastado e estoque: DONO é a aplicação online (quem está no
    # campo edita lá); chegam pela ponte (core/services/ponte_online.py) e,
    # aqui, salvar o JUR não os altera nos talhões que já existem.
    colhido_m3   = models.FloatField(null=True, blank=True, help_text="Volume colhido (m³).")
    arrastado_m3 = models.FloatField(null=True, blank=True, help_text="Volume arrastado (m³).")
    estoque_m3   = models.FloatField(null=True, blank=True, help_text="Volume em estoque (m³), informado.")
    seq_operacao_online = models.BigIntegerField(default=0, help_text=(
        "Sequência da última edição de colhido/arrastado/estoque recebida do online; o maior "
        "valor é até onde a ponte já buscou."))
    status       = models.CharField(max_length=15, choices=STATUS, default="EM_PE")
    # Tolerância do talhão. A nota é emitida para um talhão, mas a carga pode
    # sair de outro (o operador marca o real no apontamento) — permitido
    # dentro do saldo até o bloqueio. Vazio = usa o padrão do JUR.
    limite_transporte_pct = models.FloatField(null=True, blank=True,
                                help_text="% do inventário transportado que bloqueia o talhão "
                                          "para apontamento (ex.: 90). Vazio: o padrão do JUR.")

    class Meta:
        ordering = ["talhao"]
        constraints = [
            models.UniqueConstraint(fields=["contrato_jur", "talhao"],
                                    name="unique_inventario_jur_talhao"),
        ]

    @property
    def volume_m3(self):
        return round((self.area_ha or 0.0) * (self.volume_m3_ha or 0.0), 3)

    def __str__(self):
        return f"{self.contrato_jur.numero_jur} – talhão {self.talhao}"


class ContratoVenda(models.Model):
    """
    Contrato de venda da FS Florestal vinculado a um JUR.
    Cada contrato tem um cliente destino (interno ou externo).
    Para vendas intercompany, há um contrato de compra na FS Indústria.
    """
    TIPOS = [("INTERCOMPANY", "Intercompany FS Indústria"), ("EXTERNO", "Cliente Externo")]
    UMS   = [("M3", "m³"), ("TO", "Toneladas")]

    contrato_jur      = models.ForeignKey(
                            ContratoJUR, on_delete=models.CASCADE,
                            related_name="contratos_venda")
    numero_contrato   = models.CharField(max_length=50, unique=True,
                            help_text="Nº contrato de venda SAP (ex: 40031043).")
    tipo              = models.CharField(max_length=15, choices=TIPOS)
    cliente           = models.ForeignKey(
                            Cliente, on_delete=models.PROTECT,
                            related_name="contratos_venda",
                            null=True, blank=True)
    bp_cliente        = models.CharField(max_length=20,
                            help_text="BP do cliente destino.")
    nome_cliente      = models.CharField(max_length=200, blank=True, null=True)
    unidade_venda     = models.CharField(max_length=5, choices=UMS, default="M3")
    # Para intercompany: relaciona com o pedido de compra da FS Indústria
    pedido_compra_industria = models.ForeignKey(
                            "PedidoFilho", on_delete=models.SET_NULL,
                            null=True, blank=True,
                            related_name="contrato_venda_florestal",
                            help_text="Pedido SAP de compra na FS Indústria (ex: 4700025554).")
    centro_vendedor   = models.CharField(max_length=10, blank=True, null=True,
                            help_text="Centro SAP da FS Florestal vendedora (ex: 404E).")
    volume_contratado = models.FloatField(null=True, blank=True,
                            help_text="Volume contratado para este destino (m³ ou TO).")
    observacoes       = models.TextField(blank=True, null=True)
    criado_em         = models.DateTimeField(auto_now_add=True)
    atualizado_em     = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["contrato_jur", "numero_contrato"]

    def __str__(self):
        return f"{self.numero_contrato} → {self.nome_cliente or self.bp_cliente}"


class ContratoVendaIndu(models.Model):
    """
    Contrato de venda da FS Indústria (lado comprador).
    Vincula origem florestal (JUR), fornecedor, cliente, material de venda, centro SAP.
    """
    # Origem
    contrato_jur    = models.ForeignKey(
                          ContratoJUR, on_delete=models.SET_NULL,
                          null=True, blank=True,
                          related_name="contratos_venda_indu",
                          help_text="Contrato de Origem Florestal (JUR) vinculado.")
    fornecedor      = models.ForeignKey(
                          Fornecedor, on_delete=models.SET_NULL,
                          null=True, blank=True,
                          related_name="contratos_venda_indu",
                          help_text="Fornecedor SAP vinculado à origem.")
    # Destino
    cliente             = models.ForeignKey(Cliente, on_delete=models.PROTECT,
                              related_name="contratos_venda_indu")
    centro              = models.CharField(max_length=4,
                              help_text="Centro SAP (4 caracteres, ex: 1001).")
    numero_contrato_sap = models.CharField(max_length=8, unique=True,
                              help_text="Número do contrato de venda SAP (8 dígitos).")
    material_venda      = models.ForeignKey(MaterialVenda, on_delete=models.PROTECT,
                              related_name="contratos_venda_indu")
    tipo_cliente        = models.CharField(max_length=15,
                              choices=[("EXTERNO","Cliente Externo"),("INTERCOMPANY","Intercompany FS Indústria")],
                              blank=True, default="",
                              help_text="Preenchido automaticamente pelo material de venda.")
    preco_unitario      = models.FloatField(help_text="Preço unitário (R$/m³).")
    contrato_compra     = models.ForeignKey(Contrato, on_delete=models.SET_NULL,
                              null=True, blank=True,
                              related_name="contratos_venda_indu",
                              help_text="Contrato de compra INTERCOMPANY vinculado (opcional).")
    contrato_venda_comercial = models.ForeignKey(
                              "ContratoVendaComercial", on_delete=models.SET_NULL,
                              null=True, blank=True,
                              related_name="contratos_venda_indu",
                              help_text="Contrato de venda comercial vinculado.")
    ativo               = models.BooleanField(default=True)
    criado_em           = models.DateTimeField(auto_now_add=True)
    atualizado_em       = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["cliente__nome", "numero_contrato_sap"]

    def __str__(self):
        return f"{self.numero_contrato_sap} → {self.cliente.nome}"


class ZCP015Lancamento(models.Model):
    """
    Romaneio de ENTRADA na FS Indústria (ZCP015).
    ATENÇÃO: um mesmo romaneio pode ter MÚLTIPLAS linhas — caminhão com carga
    dividida entre compartimentos, cada um faturado numa Nota Fiscal (e Guia
    Florestal) diferente. NÃO há mais unique constraint em nr_romaneio
    sozinho (havia até aqui, e cada segunda linha de um romaneio dividido
    sobrescrevia silenciosamente a primeira na importação — perdendo volume
    real). Chave única: (nr_romaneio, nr_nota_fiscal, volume_m3), mesmo
    padrão de ZSD033NLancamento (split 30/70 nas vendas).

    EXCETO nota só de valor (romaneio "0", volume zero — bônus, complemento):
    aí a chave inclui o pedido (contrato_compra). Sem isso, a NF 81 de um
    fornecedor e a NF 81 de outro tinham a mesma chave ("0", "81", 0) e a
    última do arquivo APAGAVA a outra no INSERT OR REPLACE (16/11/2026: NF
    81 do pedido 4700026075, R$ 150.365,50, sumiu sob a NF 81 do 4700022716).
    Linha de romaneio de verdade continua sem o pedido na chave: se o SAP
    trocar o pedido de um romaneio, a linha é substituída, não duplicada.
    Ligação com ContratoVenda via contrato_compra → PedidoFilho.numero_pedido.
    """
    nr_romaneio       = models.CharField(max_length=50, db_index=True)
    contrato_compra   = models.CharField(max_length=20,
                            help_text="Pedido SAP de compra FS Indústria (col: Contrato/Pedido).")
    bp_fornecedor     = models.CharField(max_length=20,
                            help_text="BP da FS Florestal fornecedora (col: Parceiro).")
    nome_fornecedor   = models.CharField(max_length=200, blank=True, null=True)
    filial_destino    = models.CharField(max_length=10, blank=True, null=True,
                            help_text="Centro de destino na FS Indústria (col: Centro).")
    centro_descricao  = models.CharField(max_length=100, blank=True, null=True,
                            help_text="col: Denom. Centro.")
    material_codigo   = models.CharField(max_length=20, blank=True, null=True)
    material_descricao= models.CharField(max_length=100, blank=True, null=True)
    volume_m3         = models.FloatField()
    unidade           = models.CharField(max_length=5, default="M3")
    peso_bruto        = models.FloatField(null=True, blank=True)
    peso_liquido      = models.FloatField(null=True, blank=True)
    peso_nota_fiscal  = models.FloatField(null=True, blank=True,
                            help_text="Volume faturado (col: Peso na Nota Fiscal no ZCP015). "
                                       "Apesar do nome, os valores estão na mesma escala de "
                                       "Quantidade/m³, não de peso em kg — é o volume "
                                       "efetivamente faturado, usado no cálculo de Volume "
                                       "Faturado/Volume a Faturar (não confundir com peso_liquido).")
    nr_nota_fiscal    = models.CharField(max_length=20, blank=True, null=True)
    serie_nota_fiscal = models.CharField(max_length=10, blank=True, null=True,
                            help_text="col: Série Nota Fiscal.")
    data_nota_fiscal  = models.DateField(null=True, blank=True,
                            help_text="col: Data Nota Fiscal.")
    valor_total       = models.FloatField(null=True, blank=True)
    valor_frete_bruto = models.FloatField(null=True, blank=True,
                            help_text="Valor do frete bruto (col: Valor do Frete Bruto no ZCP015).")
    valor_frete_prov  = models.FloatField(null=True, blank=True,
                            help_text="Valor do frete provisório (col: Valor frete prov. no ZCP015).")
    valor_imp_frete   = models.FloatField(null=True, blank=True,
                            help_text="Valor do imposto sobre frete (col: Val Imp. sobre Frete no ZCP015).")
    data_pesagem      = models.DateField(null=True, blank=True)
    hora_pesagem      = models.CharField(max_length=8, blank=True, null=True,
                            help_text="HH:MM:SS (col: Hora Pesagem Inicial).")
    data_agendamento  = models.DateField(null=True, blank=True,
                            help_text="col: Dt. Agendamento.")
    bp_transportador     = models.CharField(max_length=20, blank=True, null=True,
                            help_text="col: Transportador.")
    nome_transportador   = models.CharField(max_length=200, blank=True, null=True,
                            help_text="col: Nome do transportado.")
    tipo_romaneio        = models.CharField(max_length=5, blank=True, null=True,
                            help_text="col: Tp. Roman.")
    tipo_romaneio_descricao = models.CharField(max_length=30, blank=True, null=True,
                            help_text="col: Denom. Tipo (ex: Fluxo, Avulso).")
    fluxo             = models.CharField(max_length=30, blank=True, null=True,
                            help_text="col: Fluxo (ex: FLX_ENTRADA_BIO_M3).")
    incoterms         = models.CharField(max_length=5, blank=True, null=True,
                            help_text="col: Incoterms (CIF/FOB).")
    descricao_frete   = models.CharField(max_length=50, blank=True, null=True,
                            help_text="Modalidade de frete do romaneio (col: Descrição — ex: "
                                       "Caminhão Dedicado/Reversa/Oportunidade/Boi Piranha).")
    guia_florestal    = models.CharField(max_length=20, blank=True, null=True,
                            help_text="col: Guia Florestal.")
    placa_caminhao    = models.CharField(max_length=10, blank=True, null=True,
                            help_text="col: Placa Caminhão.")
    placa_carreta     = models.CharField(max_length=10, blank=True, null=True,
                            help_text="col: Placa Carreta.")
    placa_carreta2    = models.CharField(max_length=10, blank=True, null=True,
                            help_text="col: Placa 2ª Carreta.")
    placa_carreta3    = models.CharField(max_length=10, blank=True, null=True,
                            help_text="col: Placa 3ª Carreta.")
    cidade_origem     = models.CharField(max_length=100, blank=True, null=True,
                            help_text="col: Cidade Origem Roman.")
    observacao        = models.TextField(blank=True, null=True,
                            help_text="col: Observação.")
    usuario_criacao   = models.CharField(max_length=20, blank=True, null=True,
                            help_text="Código do usuário SAP que criou o romaneio (col: Nome Usuário — "
                                       "apesar do nome, é um código numérico, não o nome do usuário).")
    data_criacao_sap  = models.DateField(null=True, blank=True,
                            help_text="col: Data de criação (no SAP, não confundir com importado_em).")
    hora_criacao_sap  = models.CharField(max_length=8, blank=True, null=True,
                            help_text="HH:MM:SS (col: Hora Criação).")
    exercicio         = models.IntegerField(null=True, blank=True)
    periodo           = models.IntegerField(null=True, blank=True)
    importado_em      = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["contrato_compra"], name="zcp015_contrato_idx"),
            models.Index(fields=["bp_fornecedor"],   name="zcp015_bp_idx"),
            models.Index(fields=["nr_nota_fiscal"],  name="zcp015_nf_idx"),
            models.Index(fields=["exercicio", "periodo"], name="zcp015_periodo_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["nr_romaneio", "nr_nota_fiscal", "volume_m3"],
                condition=~models.Q(nr_romaneio="0"),
                name="unique_zcp015_linha",
            ),
            models.UniqueConstraint(
                fields=["nr_romaneio", "nr_nota_fiscal", "volume_m3", "contrato_compra"],
                condition=models.Q(nr_romaneio="0"),
                name="unique_zcp015_nota_valor",
            ),
        ]


class ZCP015ImportLog(models.Model):
    nome_arquivo     = models.CharField(max_length=200, blank=True, null=True)
    total_lidas      = models.IntegerField()
    inseridas        = models.IntegerField()
    atualizadas      = models.IntegerField()
    ignoradas        = models.IntegerField()
    avisos           = models.TextField(blank=True, null=True)
    duracao_segundos = models.FloatField(null=True)
    importado_em     = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ["-importado_em"]


class ZSD033NLancamento(models.Model):
    """
    Romaneio de SAÍDA da FS Florestal (ZSD033N).
    ATENÇÃO: um mesmo romaneio pode ter MÚLTIPLAS linhas (split 30%/70%
    para vendas intercompany). Não há unique constraint em nr_romaneio.
    Chave única: (nr_romaneio, nr_documento, quantidade) via constraint.
    Ligação com ContratoVenda via contrato_venda → ContratoVenda.numero_contrato.
    """
    nr_romaneio       = models.CharField(max_length=50, db_index=True)
    nr_documento      = models.CharField(max_length=20, blank=True, null=True,
                            help_text="Nº documento de faturamento SAP.")
    contrato_venda    = models.CharField(max_length=50, db_index=True,
                            help_text="Nº contrato de venda FS Florestal (col: Doc. Origem).")
    referencia_cliente= models.CharField(max_length=100, blank=True, null=True,
                            help_text="Referência do cliente (pode conter nº pedido compra).")
    bp_cliente        = models.CharField(max_length=20, db_index=True)
    nome_cliente      = models.CharField(max_length=200, blank=True, null=True)
    material_codigo   = models.CharField(max_length=20, blank=True, null=True)
    material_descricao= models.CharField(max_length=100, blank=True, null=True)
    centro_vendedor   = models.CharField(max_length=10, blank=True, null=True)
    volume_m3         = models.FloatField()
    unidade           = models.CharField(max_length=5, default="M3")
    valor_unitario    = models.FloatField(null=True, blank=True)
    valor_total       = models.FloatField(null=True, blank=True)
    pis               = models.FloatField(null=True, blank=True)
    cofins            = models.FloatField(null=True, blank=True)
    icms              = models.FloatField(null=True, blank=True)
    nr_nota_fiscal    = models.CharField(max_length=20, blank=True, null=True)
    chave_nfe         = models.CharField(
                            max_length=44, blank=True, default="", db_default="", db_index=True,
                            help_text="Chave de acesso da NF-e (44 dígitos), com o CNPJ do "
                                      "emitente. Layout novo da ZSD033N; vazia nas linhas "
                                      "importadas antes dele (ver core/chave_nfe.py). "
                                      "db_default: a importação grava por SQL direto e o "
                                      "layout antigo não manda a coluna.")
    data_documento    = models.DateField(null=True, blank=True)
    exercicio         = models.IntegerField(null=True, blank=True)
    periodo           = models.IntegerField(null=True, blank=True)
    importado_em      = models.DateTimeField(auto_now=True)

    class Meta:
        # Chave única: mesmo romaneio pode ter linhas de split diferentes (30%+70%)
        # identificadas pelo nr_documento + volume arredondado
        constraints = [
            models.UniqueConstraint(
                fields=["nr_romaneio", "nr_documento", "volume_m3"],
                name="unique_zsd033n_linha"
            )
        ]
        indexes = [
            models.Index(fields=["contrato_venda"], name="zsd033n_contrato_idx"),
            models.Index(fields=["bp_cliente"],     name="zsd033n_bp_idx"),
            models.Index(fields=["nr_nota_fiscal"], name="zsd033n_nf_idx"),
            models.Index(fields=["exercicio", "periodo"], name="zsd033n_periodo_idx"),
            models.Index(fields=["data_documento"], name="zsd033n_data_idx"),
        ]


class CronogramaVendaMes(models.Model):
    """Cabeçalho do cronograma diário: qual contrato SAP está agendado em qual mês."""
    contrato_venda_indu = models.ForeignKey(
        "ContratoVendaIndu", on_delete=models.CASCADE,
        related_name="cronograma_meses")
    ano       = models.IntegerField()
    mes       = models.IntegerField()
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("contrato_venda_indu", "ano", "mes")]
        ordering = ["ano", "mes", "contrato_venda_indu"]


class CronogramaVendaDia(models.Model):
    """Volumes diários projetados/carregados/realizados para um contrato/mês."""
    cronograma_mes = models.ForeignKey(
        CronogramaVendaMes, on_delete=models.CASCADE,
        related_name="dias")
    dia         = models.IntegerField()
    volume_proj = models.FloatField(null=True, blank=True)
    volume_carr = models.FloatField(null=True, blank=True)
    volume_real = models.FloatField(null=True, blank=True)

    class Meta:
        unique_together = [("cronograma_mes", "dia")]
        ordering = ["dia"]


class ZSD033NImportLog(models.Model):
    nome_arquivo     = models.CharField(max_length=200, blank=True, null=True)
    total_lidas      = models.IntegerField()
    inseridas        = models.IntegerField()
    atualizadas      = models.IntegerField()
    ignoradas        = models.IntegerField()
    avisos           = models.TextField(blank=True, null=True)
    duracao_segundos = models.FloatField(null=True)
    importado_em     = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ["-importado_em"]


class ContratoVendaComercial(models.Model):
    """
    Contrato de venda comercial da FS Florestal.
    Vincula um número JUR (informado manualmente) a um cliente com quantidade, preço e vigência.
    """
    UMS = [("M3", "m³"), ("TO", "Toneladas"), ("KG", "Quilogramas")]

    numero_jur       = models.CharField(max_length=50, help_text="Número do JUR informado manualmente.")
    cliente          = models.ForeignKey(
                           Cliente, on_delete=models.PROTECT,
                           related_name="contratos_venda_comercial")
    unidade_medida   = models.CharField(max_length=5, choices=UMS, default="M3",
                           help_text="Unidade de medida da quantidade contratada.")
    quantidade_total = models.FloatField(help_text="Quantidade total contratada.")
    preco_unitario   = models.FloatField(help_text="Preço unitário (R$/unidade).")
    data_inicio      = models.DateField()
    data_fim         = models.DateField()
    ativo            = models.BooleanField(default=True)
    criado_em        = models.DateTimeField(auto_now_add=True)
    atualizado_em    = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["numero_jur", "cliente__nome"]

    def __str__(self):
        return f"JUR {self.numero_jur} → {self.cliente.nome}"


class FatorConversaoFlorestal(models.Model):
    """
    Fator de conversão mensal para contratos de origem florestal.
    Converte vendas em toneladas (ZSD033N) para m³ por material, JUR e mês de referência.
    """
    material_venda  = models.ForeignKey(
                          MaterialVenda, on_delete=models.PROTECT,
                          related_name="fatores_conversao",
                          help_text="Material de venda (INTERCOMPANY ou EXTERNO) ao qual o fator se aplica.")
    contrato_jur    = models.ForeignKey(
                          "ContratoJUR", on_delete=models.PROTECT,
                          null=True, blank=True,
                          related_name="fatores_conversao",
                          help_text="Contrato JUR (fazenda) ao qual o fator se aplica.")
    ano             = models.IntegerField(help_text="Ano de referência do fator (ex: 2025).")
    mes             = models.IntegerField(help_text="Mês de referência (1–12).")
    fator_conversao = models.FloatField(
                          help_text="Fator de conversão TON → m³. Ex: 1.42 significa 1 TON = 1,42 m³.")
    observacoes     = models.TextField(blank=True, null=True)
    criado_em       = models.DateTimeField(auto_now_add=True)
    atualizado_em   = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("material_venda", "contrato_jur", "ano", "mes")]
        ordering = ["contrato_jur", "material_venda", "ano", "mes"]

    def __str__(self):
        return f"{self.material_venda_id} – JUR {self.contrato_jur.numero_jur} – {self.mes:02d}/{self.ano} (×{self.fator_conversao})"


class TarifaFrete(models.Model):
    MODALIDADES = [
        ("REVERSA",     "Frete Reversa"),
        ("BIO_PIRANHA", "Bio de Piranha"),
        ("DEDICADO",    "Dedicado"),
    ]
    contrato      = models.ForeignKey("Contrato", on_delete=models.CASCADE, related_name="tarifas_frete")
    filial        = models.CharField(max_length=10)
    modalidade    = models.CharField(max_length=20, choices=MODALIDADES)
    preco         = models.FloatField(help_text="R$/m³")
    data_inicio   = models.DateField()
    data_fim      = models.DateField()
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["contrato__fornecedor__nome", "filial", "modalidade", "data_inicio"]

    def __str__(self):
        return f"{self.contrato} / {self.filial} / {self.get_modalidade_display()} → R${self.preco:.2f}/m³"


class ContratoPrestacaoServico(models.Model):
    """
    Contrato com o PRESTADOR que executa colheita e/ou estradas.

    O prestador é um Fornecedor: não existe cadastro separado de prestador no
    projeto, e é pelo Fornecedor que ele se liga ao BP do SAP.

    É a fonte de preço por vigência que COLHEITA e ESTRADAS nunca tiveram — o
    mesmo papel que `TarifaFrete` cumpre para o FRETE. Antes disso os dois
    elementos só tinham `PedidoCustoMensal` digitado mês a mês
    (core/views/projecoes.py::_custo_mes_pedido), e sem cadastro mensal o custo
    do mês era 0,00. Consumido por `_prestacao_map`.

    O preço mora aqui, por tipo, e vale para todos os alvos do contrato; quem
    diz a QUAIS contratos de compra ele se aplica é `PrestacaoServicoAlvo`.
    """
    prestador       = models.ForeignKey(
                          Fornecedor, on_delete=models.PROTECT,
                          related_name="contratos_prestacao",
                          help_text="Fornecedor que executa o serviço.")
    numero_contrato = models.CharField(max_length=50, blank=True, null=True)
    data_inicio     = models.DateField()
    data_fim        = models.DateField()
    # BRUTO e na UNIDADE NATIVA do material, como todo cadastro de preço do
    # projeto. Quem converte é a exibição: a Projeção de Compra neta pelo
    # toggle Bruto/NET (projecoes.js::_pvElem) e divide pelo fator no toggle
    # Eq. Eucalipto (::_custoExibir). Gravar já netado ou já convertido faria o
    # valor ser descontado/convertido duas vezes.
    preco_colheita  = models.FloatField(null=True, blank=True,
                          help_text="R$ por unidade nativa do material, BRUTO (sem descontar PIS/COFINS).")
    preco_estradas  = models.FloatField(null=True, blank=True,
                          help_text="R$ por unidade nativa do material, BRUTO (sem descontar PIS/COFINS).")
    ativo           = models.BooleanField(
                          default=True,
                          help_text="Desmarcado, o contrato para de alimentar o custo projetado.")
    observacoes     = models.TextField(blank=True, null=True)
    criado_em       = models.DateTimeField(auto_now_add=True)
    atualizado_em   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["prestador__nome", "-data_inicio"]
        unique_together = [("prestador", "numero_contrato")]

    def __str__(self):
        return f"{self.prestador.nome} / {self.numero_contrato or 's/nº'}"

    def preco_do_tipo(self, tipo):
        """Preço do tipo de prestação, ou None se não cadastrado."""
        return self.preco_colheita if tipo == "COLHEITA" else self.preco_estradas


class PrestacaoServicoAlvo(models.Model):
    """
    Cliente-alvo de um contrato de prestação: qual contrato de COMPRA é
    atendido, e em qual tipo de prestação.

    O alvo é o contrato de compra, e não a fazenda, porque fazenda não é chave
    confiável na base: `ContratoJUR` é esparso e o vínculo `Contrato.numero_jur`
    é join por string, não FK. O contrato de compra está sempre preenchido,
    carrega o fornecedor e resolve a fazenda quando existe (ver
    core/views/analises.py::_fazenda_map).
    """
    TIPOS = [("COLHEITA", "Colheita"), ("ESTRADAS", "Estradas")]

    contrato_prestacao = models.ForeignKey(
                             ContratoPrestacaoServico, on_delete=models.CASCADE,
                             related_name="alvos")
    contrato_compra    = models.ForeignKey(
                             "Contrato", on_delete=models.PROTECT,
                             related_name="prestacoes_servico")
    tipo               = models.CharField(max_length=10, choices=TIPOS)

    class Meta:
        unique_together = [("contrato_prestacao", "contrato_compra", "tipo")]
        ordering = ["tipo", "contrato_compra__fornecedor__nome"]

    def __str__(self):
        return f"{self.get_tipo_display()} → {self.contrato_compra}"


class ContratoTroca(models.Model):
    contrato_compra = models.ForeignKey(
        'Contrato', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='trocas_compra'
    )
    contrato_jur = models.ForeignKey(
        'ContratoJUR', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='trocas'
    )
    contrato_vendas = models.ManyToManyField(
        'ContratoVendaIndu', blank=True, related_name='trocas'
    )
    contrato_venda_mae = models.ForeignKey(
        'ContratoVendaComercial', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='trocas'
    )
    volume = models.FloatField(null=True, blank=True)
    numero_referencia = models.CharField(max_length=50, blank=True, null=True)
    descricao         = models.CharField(max_length=200, blank=True, null=True)
    status            = models.CharField(
        max_length=15,
        choices=[('ATIVO', 'Ativo'), ('ENCERRADO', 'Encerrado')],
        default='ATIVO'
    )
    observacoes   = models.TextField(blank=True, null=True)
    criado_em     = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-criado_em']

    def __str__(self):
        compra = self.contrato_compra.numero_contrato if self.contrato_compra else '—'
        return f"Troca {self.numero_referencia or self.pk} | Compra {compra}"


class PerfilUsuario(models.Model):
    """
    Acesso de um usuário do sistema, por seção do menu — não por filial:
    cada seção (Cadastros/Planejamento/Dados/Administração) tem um nível
    independente (sem acesso / visualização / edição). Login é feito por
    e-mail — o e-mail é gravado tanto em User.email quanto em User.username
    (que já é único no Django), sem precisar de um AUTH_USER_MODEL customizado.
    """
    NIVEL_CHOICES = [
        ("NENHUM",       "Sem acesso"),
        ("VISUALIZACAO", "Visualização"),
        ("EDICAO",       "Edição"),
    ]

    user          = models.OneToOneField(User, on_delete=models.CASCADE, related_name="perfil")
    cadastros     = models.CharField(max_length=15, choices=NIVEL_CHOICES, default="NENHUM")
    planejamento  = models.CharField(max_length=15, choices=NIVEL_CHOICES, default="NENHUM")
    dados         = models.CharField(max_length=15, choices=NIVEL_CHOICES, default="NENHUM")
    administracao = models.CharField(max_length=15, choices=NIVEL_CHOICES, default="NENHUM")

    class Meta:
        ordering = ["user__first_name", "user__email"]

    def __str__(self):
        return self.user.email


class OperacaoEmAndamento(models.Model):
    """
    Trava leve pra evitar que dois PCs rodem a MESMA operação sensível
    (Fechar Mês/Recalcular, importações KOB1/ZCP015/ZSD033N) ao mesmo tempo,
    quando o banco é compartilhado por rede entre várias instalações (ver
    core/utils_lock.py). `nome` identifica a operação (ex. "fechar_mes",
    "import_kob1"), não um recurso específico — propositalmente simples:
    trava por TIPO de operação, não por período/pedido.
    """
    nome        = models.CharField(max_length=50, unique=True)
    usuario     = models.CharField(max_length=150, blank=True)
    iniciado_em = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.nome} ({self.usuario or '—'})"


class EnvioRelatorioFornecedor(models.Model):
    """
    Log de envios de relatório ao fornecedor (Faturamento ou Bonificação).

    `status` nasce PREPARADO e essa é a única coisa que o backend pode
    honestamente afirmar: o app monta o e-mail e abre no Outlook do usuário —
    quem clica em Enviar é a pessoa, e isso acontece fora do nosso alcance. A
    UI oferece confirmar depois; ignorado, fica PREPARADO, que é a verdade.

    Guarda um SNAPSHOT dos números enviados de propósito: o ZCP015 é
    reimportado toda semana, então sem o snapshot a pergunta "que números
    mandamos para ele em agosto?" fica sem resposta. Os dois campos de snapshot
    servem aos dois relatórios: em FATURAMENTO guardam volume e valor A FATURAR;
    em BONIFICACAO, o volume ENTREGUE e o valor do BÔNUS apurado.
    """
    CANAIS = [("EMAIL", "E-mail"), ("WHATSAPP", "WhatsApp")]
    RELATORIOS = [("FATURAMENTO", "Recebimento e Faturamento"),
                  ("BONIFICACAO", "Fechamento de Bonificação")]
    STATUS = [("PREPARADO", "Preparado"), ("CONFIRMADO", "Confirmado pelo usuário"),
              ("CANCELADO", "Cancelado"), ("FALHOU", "Falhou")]

    fornecedor    = models.ForeignKey(Fornecedor, on_delete=models.PROTECT,
                                      related_name="envios_relatorio")
    canal         = models.CharField(max_length=10, choices=CANAIS)
    # Sem isto o aviso de "já enviado nas últimas horas" cruzaria os dois
    # relatórios: preparar a bonificação marcaria o faturamento como repetido.
    relatorio     = models.CharField(max_length=12, choices=RELATORIOS,
                                     default="FATURAMENTO")
    status        = models.CharField(max_length=12, choices=STATUS, default="PREPARADO")
    # Os destinatários EXATOS usados no envio: o cadastro do fornecedor muda, e
    # o log precisa dizer para onde foi na época, não para onde iria hoje.
    destinatarios = models.TextField(blank=True, default="")
    assunto       = models.CharField(max_length=300, blank=True, default="")
    periodo       = models.CharField(max_length=20, blank=True, default="")
    contratos_jur = models.TextField(blank=True, default="")
    qtd_contratos = models.IntegerField(default=0)
    volume_a_faturar = models.FloatField(default=0)
    valor_a_faturar  = models.FloatField(default=0)
    hash_conteudo = models.CharField(max_length=64, blank=True, default="")
    # CharField e não FK para User: segue OperacaoEmAndamento.usuario — um log de
    # auditoria tem que sobreviver à exclusão do usuário que o gerou.
    usuario       = models.CharField(max_length=150, blank=True, default="")
    erro          = models.TextField(blank=True, default="")
    enviado_em    = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-enviado_em"]
        indexes = [models.Index(fields=["fornecedor", "-enviado_em"])]

    def __str__(self):
        return (f"{self.fornecedor_id} {self.relatorio} {self.canal} "
                f"{self.status} {self.enviado_em:%d/%m/%Y %H:%M}")


class PublicacaoPortal(models.Model):
    """
    Espelho, no desktop, de cada documento publicado no Portal do Fornecedor
    (projeto portal_fornecedor/ do repositório): o que foi publicado daqui e a
    situação que o fornecedor deu lá (visto, assinado, contestado...).

    Quem manda na situação é o PORTAL; o desktop só copia, pela ponte
    (core/services/ponte_fornecedor.py): `portal_id` é a chave lá e
    `seq_portal` o cursor do "o que mudou depois do N". Uma linha por VERSÃO —
    a versão substituída fica, com a situação SUBSTITUIDO.

    O PDF assinado é baixado para a pasta da base na rede
    (`arquivo_assinado`): a prova da concordância também fica com a FS, não só
    no servidor do portal.
    """
    TIPOS = [("FATURAMENTO", "Recebimento e Faturamento"),
             ("FINANCEIRO", "Relatório Financeiro"),
             ("BONIFICACAO", "Fechamento de Bonificação")]

    fornecedor = models.ForeignKey(Fornecedor, on_delete=models.PROTECT,
                                   related_name="publicacoes_portal")
    # De QUAL portal veio a linha (ponte_fornecedor.chave_portal: o endereço).
    # `portal_id` e `seq_portal` são números de lá: um portal de teste e o de
    # verdade repetem os mesmos, então toda leitura filtra pelo portal atual.
    # Linha com portal "" (antes da 0121) não pertence a nenhum e é ignorada.
    portal = models.CharField(max_length=200, blank=True, default="", db_index=True)
    portal_id = models.BigIntegerField()
    competencia = models.CharField(max_length=7, db_index=True)      # "2026-10"
    recorte = models.CharField(max_length=200, blank=True, default="")
    tipo = models.CharField(max_length=12, choices=TIPOS)
    versao = models.PositiveIntegerField(default=1)
    nome_arquivo = models.CharField(max_length=255, blank=True, default="")
    sha256 = models.CharField(max_length=64, blank=True, default="")
    exige_assinatura = models.BooleanField(default=False)
    situacao = models.CharField(max_length=12, default="DISPONIVEL")
    publicado_em = models.DateTimeField(null=True, blank=True)
    publicado_por = models.CharField(max_length=150, blank=True, default="")
    visto_em = models.DateTimeField(null=True, blank=True)
    concluido_em = models.DateTimeField(null=True, blank=True)
    substituido_em = models.DateTimeField(null=True, blank=True)
    signatario = models.CharField(max_length=300, blank=True, default="")
    assinatura_portal_id = models.BigIntegerField(null=True, blank=True)
    arquivo_assinado = models.CharField(max_length=500, blank=True, default="")
    contestacao = models.TextField(blank=True, default="")
    seq_portal = models.BigIntegerField(default=0, db_index=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-competencia", "fornecedor_id", "tipo", "-versao"]
        indexes = [models.Index(fields=["competencia", "fornecedor"])]
        constraints = [models.UniqueConstraint(fields=["portal", "portal_id"],
                                               name="publicacao_portal_unica")]

    def __str__(self):
        return f"{self.fornecedor_id} {self.competencia} {self.tipo} v{self.versao} {self.situacao}"


class FechamentoBonificacao(models.Model):
    """
    Fechamento de bonificação de um fornecedor num período — o processo de
    pagamento do bônus, do "fechado" até a nota fiscal recebida.

    Nasce por um botão próprio na aba Bonificação (decisão do usuário,
    12/11/2026), não no envio do e-mail nem na geração do PDF: fechar é uma
    decisão, e o e-mail pode ser reenviado ou nem existir.

    Guarda os números de quando foi fechado (`FechamentoBonificacaoPedido`) e
    não recalcula depois: a ZCP015 é reimportada toda semana e o contrato pode
    mudar, mas o que foi combinado com o fornecedor não muda. Corrigir é
    cancelar (com motivo) e fechar de novo.

    O status do fechamento é DERIVADO dos pedidos (ver `atualizar_status`):
    o fornecedor emite UMA NOTA POR PEDIDO, então o fechamento só fica
    concluído quando todos os pedidos têm nota.
    """
    STATUS = [("AGUARDANDO_NF", "Aguardando NF"), ("CONCLUIDO", "Concluído"),
              ("CANCELADO", "Cancelado")]

    fornecedor    = models.ForeignKey(Fornecedor, on_delete=models.PROTECT,
                                      related_name="fechamentos_bonificacao")
    # Período como a tela o filtrou (ver relatorio_fornecedor.PERIODO): ano e
    # meses ("7,8,9"). As datas são o mesmo período em dias — é o que a
    # checagem de sobreposição e a busca de nota usam.
    exercicio     = models.IntegerField()
    meses         = models.CharField(max_length=40, blank=True, default="")
    data_inicio   = models.DateField()
    data_fim      = models.DateField()
    periodo_rotulo = models.CharField(max_length=40, blank=True, default="")
    # Filtros da tela no momento do fechamento (JSON), para saber depois por
    # que um contrato do fornecedor ficou de fora.
    filtros       = models.TextField(blank=True, default="")
    status        = models.CharField(max_length=15, choices=STATUS, default="AGUARDANDO_NF")
    total_bruto   = models.FloatField(default=0)
    total_net     = models.FloatField(default=0)
    observacoes   = models.TextField(blank=True, default="")
    # CharField, não FK para User — mesma razão de EnvioRelatorioFornecedor.
    fechado_por   = models.CharField(max_length=150, blank=True, default="")
    fechado_em    = models.DateTimeField(auto_now_add=True)
    cancelado_por = models.CharField(max_length=150, blank=True, default="")
    cancelado_em  = models.DateTimeField(null=True, blank=True)
    motivo_cancelamento = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-fechado_em"]
        indexes = [models.Index(fields=["fornecedor", "status"]),
                   models.Index(fields=["exercicio", "status"])]

    def __str__(self):
        return f"Fechamento {self.pk} {self.fornecedor_id} {self.periodo_rotulo} {self.status}"

    def atualizar_status(self):
        """AGUARDANDO_NF ↔ CONCLUIDO conforme os pedidos. Cancelado não volta."""
        if self.status == "CANCELADO":
            return
        pedidos = list(self.pedidos.all())
        novo = ("CONCLUIDO" if pedidos and all(p.status == "CONCLUIDO" for p in pedidos)
                else "AGUARDANDO_NF")
        if novo != self.status:
            self.status = novo
            self.save(update_fields=["status"])


class FechamentoBonificacaoPedido(models.Model):
    """
    Um pedido dentro de um fechamento — a unidade da nota fiscal (o
    fornecedor emite uma nota por pedido).

    `valor_bruto` é o que a nota deve trazer: o bônus apurado é bruto (o NET
    só existe na leitura de custo, ver relatorio_bonificacao.netar).

    A nota é guardada por CÓPIA (número, série, data, valor) e não por FK para
    a ZCP015Lancamento: a importação da ZCP015 apaga e regrava o período, e
    uma FK perderia o vínculo — ou impediria a importação — toda semana.
    """
    STATUS = [("AGUARDANDO_NF", "Aguardando NF"), ("NF_SUGERIDA", "NF sugerida"),
              ("CONCLUIDO", "Concluído")]

    fechamento    = models.ForeignKey(FechamentoBonificacao, on_delete=models.CASCADE,
                                      related_name="pedidos")
    contrato      = models.ForeignKey(Contrato, on_delete=models.SET_NULL, null=True,
                                      blank=True, related_name="+")
    numero_contrato = models.CharField(max_length=50, blank=True, default="")
    numero_jur    = models.CharField(max_length=20, blank=True, default="")
    numero_pedido = models.CharField(max_length=50)
    filial        = models.CharField(max_length=10, blank=True, default="")
    tipo_bonificacao = models.CharField(max_length=20, blank=True, default="")
    entregue      = models.FloatField(default=0)
    aliquota      = models.FloatField(default=0)
    valor_bruto   = models.FloatField(default=0)
    valor_net     = models.FloatField(default=0)
    status        = models.CharField(max_length=15, choices=STATUS, default="AGUARDANDO_NF")
    # Nota vinculada
    nf_numero     = models.CharField(max_length=20, blank=True, default="")
    nf_serie      = models.CharField(max_length=10, blank=True, default="")
    nf_data       = models.DateField(null=True, blank=True)
    nf_valor      = models.FloatField(null=True, blank=True)
    justificativa = models.TextField(blank=True, default="")
    # Por que o pedido entrou no fechamento SEM a nota lançada (16/11/2026:
    # todo pedido do período entra no fechamento; sem NF, só com justificativa).
    # Separada de `justificativa`, que é a da diferença de valor da nota e é
    # regravada no vínculo.
    justificativa_sem_nf = models.TextField(blank=True, default="")
    vinculado_por = models.CharField(max_length=150, blank=True, default="")
    vinculado_em  = models.DateTimeField(null=True, blank=True)
    # Sugestão da importação da ZCP015 (uma única nota com valor exato).
    # Só sugere: quem confirma é a pessoa (decisão do usuário, 12/11/2026).
    sug_nf_numero = models.CharField(max_length=20, blank=True, default="")
    sug_nf_serie  = models.CharField(max_length=10, blank=True, default="")
    sug_nf_data   = models.DateField(null=True, blank=True)
    sug_nf_valor  = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["numero_contrato", "filial", "numero_pedido"]
        indexes = [models.Index(fields=["numero_pedido", "status"]),
                   models.Index(fields=["nf_numero"])]

    def __str__(self):
        return f"{self.numero_pedido} R$ {self.valor_bruto:.2f} {self.status}"

    @property
    def nf_diferenca(self):
        if self.nf_valor is None:
            return None
        return round(self.nf_valor - self.valor_bruto, 2)
