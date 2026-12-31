"""
Dados que chegam do app desktop pela ponte (POST /api/ponte/retrato). Dono:
o desktop — aqui é só leitura; cada retrato substitui o anterior.

A conta da Operação de Colheita (transportado, saldo, bloqueio) é feita no
desktop (core/views/florestal.py::dados_colheita) e chega pronta, para as
duas pontas mostrarem exatamente os mesmos números.
"""
from django.conf import settings
from django.db import models


def timezone_local(dt):
    """'12/12 16:37' na hora local; '—' sem data."""
    from django.utils import timezone
    return timezone.localtime(dt).strftime("%d/%m %H:%M") if dt else "—"


class Retrato(models.Model):
    """O último retrato recebido (uma linha só, id=1)."""
    versao = models.IntegerField(default=1)
    gerado_em = models.DateTimeField(null=True, help_text="Quando o desktop calculou.")
    recebido_em = models.DateTimeField(auto_now=True)
    resumo = models.JSONField(default=dict)
    por_status = models.JSONField(default=list)
    emitentes = models.JSONField(default=list, help_text="CNPJs que emitem as notas da ZSD033N "
                                                         "(pelas chaves): só deles se aponta nota fora do SGF.")
    transportadoras = models.JSONField(
        default=list, blank=True,
        help_text='[{"bp", "nome", "ativa"}] do cadastro Parceiros de Negócio do desktop '
                  "(tipo Transportadora): opções do usuário Transportadora.")
    # Caminhões do LogBio indo para a fazenda/no pátio/carregando (13/12/2026,
    # core/services/viagens.py::caminhoes_a_caminho no desktop): o apontamento
    # mostra o caminhão e avisa quando a placa apontada é outra (operacao/logbio.py).
    caminhoes = models.JSONField(default=list, blank=True)

    @classmethod
    def nomes_transportadoras(cls):
        """{BP: nome} das transportadoras do último retrato."""
        r = cls.atual()
        return {t["bp"]: t.get("nome") or t["bp"] for t in (r.transportadoras if r else []) if t.get("bp")}

    @classmethod
    def atual(cls):
        return cls.objects.filter(pk=1).first()


class Fazenda(models.Model):
    """Um Contrato de Origem Florestal (JUR) com inventário por talhão."""
    jur_id = models.IntegerField(unique=True, help_text="ContratoJUR.id no desktop.")
    numero_jur = models.CharField(max_length=30)
    nome = models.CharField(max_length=200, blank=True, default="")
    projeto_sgf = models.CharField(max_length=30, blank=True, default="")
    totais = models.JSONField(default=dict)
    limite_transporte_pct = models.FloatField(null=True, blank=True,
                                              help_text="Bloqueio de transporte padrão do JUR (%).")
    ativa = models.BooleanField(default=True, help_text="Veio no último retrato.")

    class Meta:
        ordering = ["nome", "numero_jur"]

    def __str__(self):
        return f"{self.nome or '—'} ({self.numero_jur})"


class Talhao(models.Model):
    fazenda = models.ForeignKey(Fazenda, on_delete=models.CASCADE, related_name="talhoes")
    codigo = models.CharField(max_length=30)
    status = models.CharField(max_length=20, blank=True, default="")
    bloqueado = models.BooleanField(default=False,
                                    help_text="Chegou ao limite de transporte: não aceita apontamento.")
    saldo_ate_bloqueio_m3 = models.FloatField(null=True, blank=True)
    dados = models.JSONField(default=dict, help_text="A linha inteira do relatório.")

    class Meta:
        ordering = ["fazenda", "codigo"]
        unique_together = [("fazenda", "codigo")]

    def __str__(self):
        return self.codigo


class OperacaoTalhao(models.Model):
    """Colhido, arrastado e estoque do talhão, editados no dashboard por quem
    está no campo. DONO: a aplicação online — o desktop recebe pela ponte
    (GET /api/ponte/operacao) e não altera mais esses campos. Fica separado de
    Talhao porque o retrato do desktop recria os talhões a cada envio."""
    fazenda = models.ForeignKey(Fazenda, on_delete=models.CASCADE, related_name="operacao_talhoes")
    talhao = models.CharField(max_length=30)
    colhido_m3 = models.FloatField(null=True, blank=True)
    arrastado_m3 = models.FloatField(null=True, blank=True)
    estoque_m3 = models.FloatField(null=True, blank=True)
    # Etapa do talhão (Em pé … Finalizado). Desde 29/11/2026 só muda AQUI —
    # o desktop mostra e não edita. Vazio = ainda não mexido no campo: vale o
    # status que veio no retrato do desktop.
    status = models.CharField(max_length=20, blank=True, default="")
    # Bloqueio de transporte do talhão (%). Desde 10/12/2026 o que muda com a
    # operação é do Portal; o desktop fica com o fixo (código, área, m³/ha).
    # `limite_definido` separa "nunca mexido aqui" (vale o do desktop) de
    # "limpo de propósito" (None = usa o padrão da fazenda).
    limite_transporte_pct = models.FloatField(null=True, blank=True)
    limite_definido = models.BooleanField(default=False)
    # Talhão criado no Portal: área e m³/ha só valem para CRIAR no desktop;
    # depois de criado lá, os dois são do desktop (chegam no retrato).
    novo = models.BooleanField(default=False)
    area_ha = models.FloatField(null=True, blank=True)
    volume_m3_ha = models.FloatField(null=True, blank=True)
    alterado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name="+")
    alterado_em = models.DateTimeField(auto_now=True)
    seq = models.BigIntegerField(default=0, db_index=True)

    CAMPOS = ("colhido_m3", "arrastado_m3", "estoque_m3")

    class Meta:
        unique_together = [("fazenda", "talhao")]

    def save(self, *a, **kw):
        from apontamento.models import Sequencia
        self.seq = Sequencia.proximo("operacao")
        super().save(*a, **kw)

    def para_ponte(self):
        u = self.alterado_por
        d = {"jur_id": self.fazenda.jur_id, "talhao": self.talhao, "seq": self.seq,
             **{c: getattr(self, c) for c in self.CAMPOS}, "status": self.status,
             "alterado_por": (u.get_full_name() or u.username) if u else "",
             "alterado_em": self.alterado_em.isoformat() if self.alterado_em else None}
        if self.limite_definido:
            d["limite_transporte_pct"] = self.limite_transporte_pct
        if self.novo:
            d["novo"] = {"area_ha": self.area_ha, "volume_m3_ha": self.volume_m3_ha}
        return d


class OperacaoFazenda(models.Model):
    """Bloqueio de transporte PADRÃO da fazenda (vale para os talhões sem
    limite próprio). Dono: o Portal (10/12/2026) — o desktop recebe pela
    ponte (GET /api/ponte/fazendas). Separado de Fazenda porque o retrato
    reescreve a fazenda a cada envio."""
    fazenda = models.OneToOneField(Fazenda, on_delete=models.CASCADE, related_name="operacao")
    limite_transporte_pct = models.FloatField(null=True, blank=True)
    alterado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name="+")
    alterado_em = models.DateTimeField(auto_now=True)
    seq = models.BigIntegerField(default=0, db_index=True)

    def save(self, *a, **kw):
        from apontamento.models import Sequencia
        self.seq = Sequencia.proximo("fazenda")
        super().save(*a, **kw)

    def para_ponte(self):
        u = self.alterado_por
        return {"jur_id": self.fazenda.jur_id, "seq": self.seq,
                "limite_transporte_pct": self.limite_transporte_pct,
                "alterado_por": (u.get_full_name() or u.username) if u else "",
                "alterado_em": self.alterado_em.isoformat() if self.alterado_em else None}


def nf_em_aberto(notas):
    """A carga só está disponível para apontamento com nota emitida
    (ZSD033N) e ainda não entregue: todas as notas com status EM_ABERTO
    (calculado no desktop — ENTREGUE/COMPLEMENTAR já chegaram; sem status,
    a carga ainda não tem nota)."""
    status = [n.get("status") for n in notas or []]
    return bool(status) and all(s == "EM_ABERTO" for s in status)


class Carga(models.Model):
    """Um romaneio de carregamento do SGF, com as notas da ZSD033N. O volume
    da carga é o da nota (o caminhão só é medido na entrega)."""
    id_sgf = models.BigIntegerField(unique=True)
    fazenda = models.ForeignKey(Fazenda, on_delete=models.PROTECT, related_name="cargas")
    talhao_sgf = models.CharField(max_length=30, blank=True, default="")
    romaneio_sap = models.CharField(max_length=20, blank=True, default="")
    # Nº do romaneio no SGF (CEM) — 12/12/2026, para o relatório trazer os
    # três romaneios (SGF, ZSD033N, ZCP015). Vazio: retrato antigo ou fora do SGF.
    romaneio_sgf = models.CharField(max_length=20, blank=True, default="")
    data_carregamento = models.DateTimeField(null=True, blank=True)
    placa = models.CharField(max_length=30, blank=True, default="")
    transportadora = models.CharField(max_length=200, blank=True, default="")
    bp_transportadora = models.CharField(
        max_length=20, blank=True, default="", db_index=True,
        help_text="BP da transportadora (vínculo nome do SGF → parceiro, feito no desktop).")
    volume_sgf_m3 = models.FloatField(null=True, blank=True)
    volume_nf_m3 = models.FloatField(null=True, blank=True)
    notas = models.JSONField(default=list)
    busca = models.TextField(blank=True, default="",
                             help_text="Nota(s), romaneio e placa, para a pesquisa do operador.")
    ativa = models.BooleanField(default=True, help_text="Veio no último retrato.")
    em_aberto = models.BooleanField(default=True, db_index=True,
                                    help_text="Nota emitida e ainda não entregue (ver nf_em_aberto): "
                                              "só essas aparecem para apontar.")
    # Nota FORA DO SGF: carga criada aqui, pela chave do DANFE, numa fazenda
    # escolhida pelo operador (apontamento.servicos.criar_carga_fora_sgf).
    # id_sgf é um número do Portal (≥ ID_FORA_SGF), não do SGF.
    avulsa = models.BooleanField(default=False)
    chave = models.CharField(max_length=44, blank=True, default="", db_index=True)
    tem_nota_cliente = models.BooleanField(default=False, db_index=True,
                                           help_text="Alguma nota é de cliente externo: entra nos "
                                                     "tickets de descarga.")

    class Meta:
        ordering = ["-data_carregamento", "-id_sgf"]

    def __str__(self):
        return f"Carga {self.id_sgf}"

    @property
    def numeros_nf(self):
        return ", ".join(n["nota"] for n in self.notas if n.get("nota")) or "—"

    @property
    def cliente(self):
        return next((n["cliente"] for n in self.notas if n.get("cliente")), "")

    @property
    def data_nf(self):
        """Data da (primeira) nota, "AAAA-MM-DD" como vem no retrato."""
        return next((n["data_nf"] for n in self.notas if n.get("data_nf")), None)

    @property
    def romaneio_zcp015(self):
        """Romaneio(s) de entrada na FS (ZCP015) das notas FS entregues."""
        return ", ".join(dict.fromkeys(n["romaneio_zcp015"] for n in self.notas if n.get("romaneio_zcp015")))

    @property
    def filial_entrada(self):
        return next((n["filial_entrada"] for n in self.notas if n.get("filial_entrada")), "")

    @property
    def pesagem_fs(self):
        """Pesagem na FS (ZCP015) da nota FS entregue (12/12/2026, vem pronta
        no retrato): {"hora", "transportadora", "placa", "peso_t"}; None sem
        pesagem, nota de cliente ou retrato antigo."""
        return next((n["pesagem"] for n in self.notas if n.get("pesagem")), None)

    @property
    def volume_entregue_m3(self):
        """m³ ENTREGUE da carga (12/12/2026, vem pronto do desktop no
        retrato): chipmeter da ZCP015 (FS), Medição Clientes, ticket ou o
        faturado da complementar. None se nenhuma nota chegou (ou retrato
        antigo, sem o campo)."""
        vals = [float(n["entregue_m3"]) for n in self.notas if n.get("entregue_m3") is not None]
        return round(sum(vals), 3) if vals else None

    # Etapas da viagem no LogBio, na ordem (rótulo do marco).
    MARCOS_VIAGEM = [("saida_vazio", "Saída vazio"), ("chegada_patio_carregamento", "Pátio carregamento"),
                     ("inicio_carregamento", "Em carregamento"), ("saida_carregado", "Saída carregado"),
                     ("chegada_patio_descarga", "Pátio descarga"), ("inicio_descarga", "Em descarga"),
                     ("finalizada_em", "Finalizada")]
    COR_VIAGEM = {"Finalizada": "green", "Cancelada": "red", "Em Carregamento": "amber",
                  "Pátio Carregamento": "amber", "Viagem Carregamento": "gray", "Viagem Descarga": "blue",
                  "Pátio Descarga": "blue", "Em Descarga": "blue"}

    @property
    def viagem(self):
        """A viagem do LogBio da nota (12/12/2026, vem pronta do desktop no
        retrato): status, desde quando, cor e os horários de cada etapa —
        só para mostrar. None sem viagem (ou retrato antigo)."""
        from django.utils.dateparse import parse_datetime
        v = next((n["viagem"] for n in self.notas if n.get("viagem")), None)
        if not v:
            return None
        quando = lambda s: parse_datetime(s) if s else None
        marcos = v.get("marcos") or {}
        return {**v, "desde": quando(v.get("desde")), "cor": self.COR_VIAGEM.get(v.get("status"), "gray"),
                "etapas": [(r, quando(marcos.get(k))) for k, r in self.MARCOS_VIAGEM if marcos.get(k)],
                "dica": " · ".join(f"{r}: {timezone_local(quando(marcos[k]))}" for k, r in self.MARCOS_VIAGEM
                                   if marcos.get(k))}

    @property
    def volume_quebrado(self):
        """Quantidade da nota (na unidade do material) com casas decimais:
        quase sempre é nota de complemento — medido em 12/12/2026, 74% das
        complementares contra 2% das notas normais (que saem com 100, 103,
        35 t...). Só nota de CLIENTE: nas notas FS o volume quebrado é comum
        (44 de 93 em aberto no servidor) e a dica viraria ruído. Só uma dica
        para o Administrador; quem carimba é ele."""
        if not self.notas or any(n.get("tipo") != "CLIENTE" for n in self.notas):
            return False
        q = self.quantidade_nf_nativa
        return bool(q) and abs(q[0] - round(q[0])) > 0.005

    @property
    def quantidade_nf_nativa(self):
        """(quantidade, unidade) das notas na unidade do material, a mesma em
        que o SGF lança a carga (`volume_sgf_m3`, apesar do nome): toneladas
        quando a nota é vendida em TO (`peso_nf_t`), senão m³ (sem conversão).
        A conversão para m³ só acontece na entrega. None quando não dá para
        saber: retrato antigo sem `peso_nf_t`, notas em unidades diferentes ou
        sem quantidade."""
        if not self.notas or any("peso_nf_t" not in n for n in self.notas):
            return None
        pesos = [n["peso_nf_t"] for n in self.notas]
        if all(p is not None for p in pesos):
            return (sum(pesos), "t") if sum(pesos) else None
        if all(p is None for p in pesos):
            return (self.volume_nf_m3, "m³") if self.volume_nf_m3 else None
        return None

    @property
    def data_nf(self):
        """Data de emissão da (primeira) nota fiscal da carga."""
        from datetime import date
        txt = next((n["data_nf"] for n in self.notas if n.get("data_nf")), None)
        try:
            return date.fromisoformat(txt[:10]) if txt else None
        except ValueError:
            return None
