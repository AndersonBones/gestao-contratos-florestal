"""
Relatórios publicados para o fornecedor, a assinatura de cada um e a trilha.

Fluxo de um documento (ver README):

  desktop publica ──► DISPONIVEL ──(fornecedor abre)──► VISTO
                                                         │
             ┌───────────── documento que exige assinatura ┤
             ▼                                           ▼
  envia o PDF assinado:                        contesta (texto) ──► CONTESTADO
    conferido sozinho  ──► ASSINADO                       │ equipe responde
    algo a confirmar   ──► EM_ANALISE ─(equipe)─► ASSINADO ou volta a VISTO
    recusado (sem assinatura, alterado) ── continua onde estava, com o motivo

Republicar o mesmo (fornecedor, competência, recorte, tipo) com conteúdo
diferente cria a VERSÃO seguinte; a anterior vira SUBSTITUIDO e fica no
histórico com o que já tinha (inclusive a assinatura). Conteúdo idêntico não
cria versão.

Cada mudança de situação ganha um `seq` novo — é por ele que o desktop busca
"o que mudou depois do N" (GET /api/ponte/situacao).
"""
from django.conf import settings
from django.db import models, transaction
from django.db.models import F

MESES = ["", "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho",
         "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]


def rotulo_competencia(comp):
    """'2026-10' → 'Outubro/2026'."""
    try:
        ano, mes = comp.split("-")
        return f"{MESES[int(mes)]}/{ano}"
    except (ValueError, IndexError, AttributeError):
        return comp or ""


class Sequencia(models.Model):
    """Contador da ponte (igual ao do Portal de Campo)."""
    nome = models.CharField(max_length=30, primary_key=True)
    valor = models.BigIntegerField(default=0)

    @classmethod
    def proximo(cls, nome):
        with transaction.atomic():
            cls.objects.get_or_create(nome=nome)
            cls.objects.filter(nome=nome).update(valor=F("valor") + 1)
            return cls.objects.select_for_update().get(nome=nome).valor


class Fornecedor(models.Model):
    """Espelho do cadastro do desktop (chave: BP). Quem escreve é a ponte."""
    bp = models.CharField(max_length=20, unique=True)
    nome = models.CharField(max_length=200)
    documento = models.CharField(max_length=14, blank=True, default="",
                                 help_text="CNPJ ou CPF, só dígitos — conferido contra o certificado.")
    emails = models.TextField(blank=True, default="")
    ativo = models.BooleanField(default=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nome"]

    def __str__(self):
        return f"{self.nome} (BP {self.bp})"

    @property
    def documento_formatado(self):
        d = self.documento
        if len(d) == 14:
            return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
        if len(d) == 11:
            return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
        return d

    def lista_emails(self):
        return [e.strip() for e in self.emails.replace(";", ",").split(",") if e.strip()]


def _caminho_publicado(doc, nome):
    return f"publicados/{doc.competencia}/{doc.fornecedor.bp}/v{doc.versao}_{nome}"


def _caminho_assinado(ass, nome):
    import uuid
    d = ass.documento
    return f"assinados/{d.competencia}/{d.fornecedor.bp}/v{d.versao}_{uuid.uuid4().hex[:8]}_{nome}"


class Documento(models.Model):
    FATURAMENTO, FINANCEIRO, BONIFICACAO = "FATURAMENTO", "FINANCEIRO", "BONIFICACAO"
    TIPOS = [(FATURAMENTO, "Recebimento e Faturamento"),
             (FINANCEIRO, "Relatório Financeiro"),
             (BONIFICACAO, "Fechamento de Bonificação")]
    ORDEM_TIPO = {FATURAMENTO: 0, FINANCEIRO: 1, BONIFICACAO: 2}

    DISPONIVEL, VISTO, EM_ANALISE, ASSINADO, CONTESTADO, SUBSTITUIDO = (
        "DISPONIVEL", "VISTO", "EM_ANALISE", "ASSINADO", "CONTESTADO", "SUBSTITUIDO")
    SITUACOES = [(DISPONIVEL, "Disponível"), (VISTO, "Visto"),
                 (EM_ANALISE, "Assinatura em análise"), (ASSINADO, "Assinado"),
                 (CONTESTADO, "Contestado"), (SUBSTITUIDO, "Substituído")]

    fornecedor = models.ForeignKey(Fornecedor, on_delete=models.PROTECT, related_name="documentos")
    competencia = models.CharField(max_length=7, db_index=True)        # "2026-10"
    # Recorte do envio (ex.: "FS Sorriso"): o mesmo mês pode ir por filial.
    recorte = models.CharField(max_length=200, blank=True, default="")
    tipo = models.CharField(max_length=12, choices=TIPOS)
    versao = models.PositiveIntegerField(default=1)
    nome_arquivo = models.CharField(max_length=255)
    arquivo = models.FileField(upload_to=_caminho_publicado, max_length=400)
    sha256 = models.CharField(max_length=64)
    tamanho = models.PositiveIntegerField(default=0)
    exige_assinatura = models.BooleanField(default=False)
    publicado_em = models.DateTimeField(auto_now_add=True)
    publicado_por = models.CharField(max_length=150, blank=True, default="")
    situacao = models.CharField(max_length=12, choices=SITUACOES, default=DISPONIVEL, db_index=True)
    visto_em = models.DateTimeField(null=True, blank=True)
    concluido_em = models.DateTimeField(null=True, blank=True)
    substituido_em = models.DateTimeField(null=True, blank=True, db_index=True)
    seq = models.BigIntegerField(default=0, db_index=True)

    class Meta:
        ordering = ["-competencia", "fornecedor__nome", "recorte", "tipo", "-versao"]
        constraints = [models.UniqueConstraint(
            fields=["fornecedor", "competencia", "recorte", "tipo", "versao"], name="doc_versao_unica")]

    def __str__(self):
        return f"{self.get_tipo_display()} {self.rotulo_competencia} v{self.versao} — {self.fornecedor.nome}"

    @property
    def rotulo_competencia(self):
        return rotulo_competencia(self.competencia)

    @property
    def ativo(self):
        return self.substituido_em is None

    @property
    def pendente(self):
        """Falta ação do FORNECEDOR: abrir (qualquer documento) e, se exige,
        assinar. Contestado e em análise esperam a FS, não ele."""
        if not self.ativo:
            return False
        if self.exige_assinatura:
            return self.situacao in (self.DISPONIVEL, self.VISTO)
        return self.situacao == self.DISPONIVEL

    @property
    def pill(self):
        """(classe, rótulo) da situação na tela. Documento sem assinatura,
        depois de aberto, é "Ciente" — não fica esperando nada."""
        if not self.exige_assinatura and self.situacao == self.VISTO:
            return "CIENTE", "Ciente"
        if self.exige_assinatura and self.situacao == self.VISTO:
            return "VISTO", "Visto — falta assinar"
        if self.situacao == self.DISPONIVEL:
            return "DISPONIVEL", "Não aberto"
        return self.situacao, self.get_situacao_display()

    @property
    def concluido(self):
        return self.situacao == self.ASSINADO or (not self.exige_assinatura and self.situacao == self.VISTO)

    def marcar(self, situacao, **campos):
        """Muda a situação (e campos) com seq novo — o desktop vê a mudança."""
        self.situacao = situacao
        for k, v in campos.items():
            setattr(self, k, v)
        self.seq = Sequencia.proximo("documento")
        self.save()

    def assinatura_valida(self):
        return self.assinaturas.filter(situacao=Assinatura.VALIDA).order_by("-enviado_em").first()

    def para_ponte(self):
        a = self.assinatura_valida()
        c = self.contestacoes.order_by("-criado_em").first()
        return {
            "id": self.pk, "seq": self.seq, "bp": self.fornecedor.bp,
            "competencia": self.competencia, "recorte": self.recorte, "tipo": self.tipo,
            "versao": self.versao, "nome_arquivo": self.nome_arquivo, "sha256": self.sha256,
            "exige_assinatura": self.exige_assinatura, "situacao": self.situacao,
            "publicado_em": self.publicado_em, "visto_em": self.visto_em,
            "concluido_em": self.concluido_em, "substituido_em": self.substituido_em,
            "assinatura": None if a is None else {
                "id": a.pk, "signatario": a.signatario_nome, "cpf": a.signatario_cpf,
                "cnpj": a.signatario_cnpj, "assinado_em": a.assinado_em,
                "conferida_por": a.decidido_por or "automática", "nome_arquivo": a.nome_arquivo,
            },
            "contestacao": None if c is None else {
                "texto": c.texto, "em": c.criado_em, "resposta": c.resposta,
                "respondido_em": c.respondido_em},
        }


class Assinatura(models.Model):
    VALIDA, EM_ANALISE, RECUSADA = "VALIDA", "EM_ANALISE", "RECUSADA"
    SITUACOES = [(VALIDA, "Válida"), (EM_ANALISE, "Em análise"), (RECUSADA, "Recusada")]

    documento = models.ForeignKey(Documento, on_delete=models.PROTECT, related_name="assinaturas")
    arquivo = models.FileField(upload_to=_caminho_assinado, max_length=400)
    nome_arquivo = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64)
    tamanho = models.PositiveIntegerField(default=0)
    enviado_em = models.DateTimeField(auto_now_add=True)
    enviado_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                                    related_name="+")
    ip = models.CharField(max_length=100, blank=True, default="")
    navegador = models.CharField(max_length=300, blank=True, default="")
    situacao = models.CharField(max_length=12, choices=SITUACOES)
    motivo = models.TextField(blank=True, default="")
    verificacao = models.JSONField(default=dict, blank=True)
    signatario_nome = models.CharField(max_length=300, blank=True, default="")
    signatario_cpf = models.CharField(max_length=11, blank=True, default="")
    signatario_cnpj = models.CharField(max_length=14, blank=True, default="")
    emissor = models.CharField(max_length=300, blank=True, default="")
    assinado_em = models.DateTimeField(null=True, blank=True)
    decidido_por = models.CharField(max_length=150, blank=True, default="")
    decidido_em = models.DateTimeField(null=True, blank=True)
    # Como chegou: o PDF assinado fora (Adobe etc.) e enviado, ou assinado no
    # próprio portal com o certificado A1 (relatorios/assinatura_web.py).
    ARQUIVO, PORTAL = "ARQUIVO", "PORTAL"
    FORMAS = [(ARQUIVO, "PDF assinado enviado"), (PORTAL, "Assinado no portal")]
    forma = models.CharField(max_length=8, choices=FORMAS, default=ARQUIVO)

    class Meta:
        ordering = ["-enviado_em"]


class PreparoAssinatura(models.Model):
    """Assinatura no portal em andamento (relatorios/assinatura_web.py).

    Entre o "preparar" (o servidor monta o PDF com a página de assinatura e
    devolve os atributos a assinar) e o "concluir" (o navegador manda a
    assinatura feita com a chave do .pfx), o PDF preparado fica aqui. Vale
    poucos minutos e é apagado no concluir. A chave privada nunca passa pelo
    servidor: só o certificado (público) e a assinatura."""
    token = models.CharField(max_length=64, unique=True)
    documento = models.ForeignKey(Documento, on_delete=models.CASCADE, related_name="+")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    pdf = models.BinaryField()
    atributos = models.BinaryField(help_text="Atributos assinados (DER) que o navegador assina.")
    certificados = models.JSONField(default=list, help_text="Certificados em base64 (DER), o do titular primeiro.")
    digest = models.BinaryField()
    regiao_inicio = models.PositiveIntegerField()
    regiao_fim = models.PositiveIntegerField()
    criado_em = models.DateTimeField(auto_now_add=True)


class Contestacao(models.Model):
    documento = models.ForeignKey(Documento, on_delete=models.PROTECT, related_name="contestacoes")
    texto = models.TextField()
    autor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    criado_em = models.DateTimeField(auto_now_add=True)
    resposta = models.TextField(blank=True, default="")
    respondido_por = models.CharField(max_length=150, blank=True, default="")
    respondido_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-criado_em"]


class Evento(models.Model):
    """Trilha do documento: quem fez o quê, quando e de onde. Só cresce."""
    PUBLICADO, VISTO, BAIXADO, ASSINATURA_ENVIADA, ASSINATURA_VALIDA = (
        "PUBLICADO", "VISTO", "BAIXADO", "ASSINATURA_ENVIADA", "ASSINATURA_VALIDA")
    ASSINATURA_ANALISE, ASSINATURA_RECUSADA, ASSINATURA_APROVADA, ASSINATURA_REPROVADA = (
        "ASSINATURA_ANALISE", "ASSINATURA_RECUSADA", "ASSINATURA_APROVADA", "ASSINATURA_REPROVADA")
    CONTESTADO, RESPONDIDO, SUBSTITUIDO = "CONTESTADO", "RESPONDIDO", "SUBSTITUIDO"
    TIPOS = [
        (PUBLICADO, "Publicado"), (VISTO, "Aberto pela 1ª vez"), (BAIXADO, "Baixado"),
        (ASSINATURA_ENVIADA, "PDF assinado enviado"), (ASSINATURA_VALIDA, "Assinatura conferida"),
        (ASSINATURA_ANALISE, "Assinatura em análise"), (ASSINATURA_RECUSADA, "Assinatura recusada"),
        (ASSINATURA_APROVADA, "Assinatura aprovada pela equipe"),
        (ASSINATURA_REPROVADA, "Assinatura reprovada pela equipe"),
        (CONTESTADO, "Contestado"), (RESPONDIDO, "Contestação respondida"),
        (SUBSTITUIDO, "Substituído por nova versão"),
    ]
    documento = models.ForeignKey(Documento, on_delete=models.CASCADE, related_name="eventos")
    tipo = models.CharField(max_length=24, choices=TIPOS)
    usuario = models.CharField(max_length=150, blank=True, default="")
    em = models.DateTimeField(auto_now_add=True)
    ip = models.CharField(max_length=100, blank=True, default="")
    detalhe = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["em", "pk"]
