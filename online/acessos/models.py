"""
Acessos e responsabilidades.

Perfis:
- ADMINISTRADOR (engloba o supervisor): todas as fazendas e, por padrão,
  escrita em todas as abas. Desde 29/11/2026 as abas dele podem ser escolhidas
  no cadastro, mas Acessos é sempre escrita — sempre existe alguém que
  consegue destravar o resto.
- OPERADOR: só as abas escolhidas no cadastro, cada uma com o nível
  LEITURA (só ver) ou ESCRITA (ver e agir); vale nas fazendas dele.
- TRANSPORTADORA: usuário EXTERNO da transportadora. Só a aba Tickets de
  descarga, com escrita, e só as notas de cliente das cargas que a(s)
  transportadora(s) dele levaram (nome da transportadora no SGF). Não vê
  fazendas, dashboard nem apontamento.

O que a ESCRITA libera em cada aba:
- Apontamento: confirmar/corrigir o talhão das cargas (leitura: só ver a fila);
- Aprovações: aprovar/reprovar e receber a notificação (leitura: só ver);
- Acessos: cadastrar e editar operadores (leitura: só ver os usuários);
- Dashboard: editar colhido, arrastado e estoque dos talhões (leitura: só ver);
- Tickets de descarga: lançar o ticket da descarga no cliente (leitura: só ver).
Carregamento, Meus apontamentos e Apontamentos da equipe são só de leitura.
"""
from django.conf import settings
from django.db import models

LEITURA, ESCRITA = "LEITURA", "ESCRITA"
NIVEIS = [(LEITURA, "Leitura"), (ESCRITA, "Escrita")]

# (chave, rótulo, níveis possíveis) — na ordem do menu.
ABAS = [
    ("dashboard", "Dashboard", (LEITURA, ESCRITA)),
    ("carregamento", "Carregamento", (LEITURA,)),
    # Mapa da fazenda (12/12/2026): talhões georreferenciados. Escrita =
    # configurar a geolocalização (subir o contorno dos talhões).
    ("mapa", "Mapa da fazenda", (LEITURA, ESCRITA)),
    ("apontar", "Apontamento", (LEITURA, ESCRITA)),
    ("meus", "Meus apontamentos", (LEITURA,)),
    # Supervisão (29/11/2026): os apontamentos de TODOS nas fazendas do
    # usuário, por operador, período e talhão. O administrador tem sempre;
    # um operador que supervisiona pode receber.
    ("apontamentos", "Apontamentos da equipe", (LEITURA,)),
    ("aprovacoes", "Aprovações", (LEITURA, ESCRITA)),
    ("acessos", "Acessos", (LEITURA, ESCRITA)),
    ("descarga", "Tickets de descarga", (LEITURA, ESCRITA)),
]
NIVEIS_DA_ABA = {k: n for k, _r, n in ABAS}
ROTULO_DA_ABA = {k: r for k, r, _n in ABAS}

# O que um operador novo recebe.
ABAS_PADRAO_OPERADOR = {"apontar": ESCRITA, "meus": LEITURA}
# A transportadora não escolhe abas: é sempre esta.
ABAS_TRANSPORTADORA = {"descarga": ESCRITA}


def abas_validas(abas):
    """Só abas conhecidas, com nível permitido para cada uma."""
    return {k: v for k, v in (abas or {}).items() if v in NIVEIS_DA_ABA.get(k, ())}


class Perfil(models.Model):
    ADMINISTRADOR, OPERADOR, TRANSPORTADORA = "ADMIN", "OPERADOR", "TRANSP"
    PAPEIS = [
        (ADMINISTRADOR, "Administrador"),
        (OPERADOR, "Operador"),
        (TRANSPORTADORA, "Transportadora"),
    ]
    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                   related_name="perfil")
    papel = models.CharField(max_length=12, choices=PAPEIS, default=OPERADOR)
    abas = models.JSONField(default=dict, blank=True,
                            help_text='Operador: {"aba": "LEITURA" | "ESCRITA"}; aba ausente = sem acesso.')
    todas_fazendas = models.BooleanField(default=False)
    fazendas = models.ManyToManyField("operacao.Fazenda", blank=True, related_name="responsaveis")
    telefone = models.CharField(max_length=30, blank=True, default="")
    transportadoras = models.JSONField(
        default=list, blank=True,
        help_text="Perfil Transportadora: nomes da transportadora como vêm no SGF (Carga.transportadora).")

    class Meta:
        ordering = ["usuario__first_name", "usuario__username"]

    def __str__(self):
        return f"{self.usuario.get_full_name() or self.usuario.username} ({self.get_papel_display()})"

    @property
    def administrador(self):
        return self.papel == self.ADMINISTRADOR

    @property
    def transportadora(self):
        return self.papel == self.TRANSPORTADORA

    def nivel(self, aba):
        """None (sem acesso), LEITURA ou ESCRITA."""
        niveis = NIVEIS_DA_ABA.get(aba, ())
        if self.administrador:
            # Sem abas escolhidas: acesso total (o padrão). Com abas (29/11/2026,
            # o supervisor pode ter abas escolhidas): valem as escolhidas, mas
            # Acessos é sempre escrita — alguém sempre consegue destravar o resto.
            if not self.abas or aba == "acessos":
                return niveis[-1] if niveis else None
            v = self.abas.get(aba)
            return v if v in niveis else None
        v = (ABAS_TRANSPORTADORA if self.transportadora else self.abas or {}).get(aba)
        return v if v in niveis else None

    def pode(self, aba, escrita=False):
        n = self.nivel(aba)
        return n == ESCRITA if escrita else n is not None

    def acessos(self):
        """{aba: nível} de tudo o que o usuário acessa (para o menu)."""
        return {k: n for k, _r, _ns in ABAS if (n := self.nivel(k))}

    def resumo_abas(self):
        """"Apontamento (escrita), Meus apontamentos (leitura)" — para a lista de usuários."""
        if self.administrador and not self.abas:
            return "Todas (acesso total)"
        return ", ".join(f"{ROTULO_DA_ABA[k]} ({n.lower()})" for k, n in self.acessos().items()) or "Nenhuma"


class TentativaLogin(models.Model):
    """Senha errada no login, por chave ("u:<login>" ou "ip:<endereço>").
    Com o Portal na internet, barra quem tenta senha atrás de senha
    (acessos.forms.LoginComLimiteForm). Fica no banco, não no cache: vale
    para todos os processos do servidor e sobrevive a reinício."""
    chave = models.CharField(max_length=200, unique=True)
    falhas = models.PositiveIntegerField(default=0)
    primeira_em = models.DateTimeField()
    bloqueado_ate = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "tentativa de login"

    def __str__(self):
        return f"{self.chave}: {self.falhas}"
