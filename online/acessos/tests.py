from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from operacao.models import Fazenda
from operacao.testes_base import montar, usuario

from .models import Perfil


class AcessosTests(TestCase):
    def setUp(self):
        montar()
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)

    def test_so_administrador_entra(self):
        self.client.force_login(usuario("op", Perfil.OPERADOR, fazendas=[10]))
        self.assertEqual(self.client.get("/acessos/").status_code, 403)

    def test_cria_operador_com_fazenda_e_aparece_na_matriz(self):
        self.client.force_login(self.adm)
        f = Fazenda.objects.get(jur_id=10)
        base = {"username": "Maria", "nome": "Maria Souza", "papel": "OPERADOR",
                "senha": "colheita-2026!", "ativo": "on"}
        # Sem aba nenhuma, e depois sem fazenda: recusa.
        self.assertContains(self.client.post("/acessos/novo/", base), "pelo menos uma aba")
        base.update(aba_apontar="ESCRITA", aba_meus="LEITURA")
        self.assertContains(self.client.post("/acessos/novo/", base), "O operador precisa de ao menos uma fazenda")
        # Nível que a aba não tem (escrita em Meus apontamentos) é recusado.
        self.client.post("/acessos/novo/", {**base, "fazendas": [f.pk], "aba_meus": "ESCRITA"})
        self.assertFalse(get_user_model().objects.filter(username="maria").exists())
        r = self.client.post("/acessos/novo/", {**base, "fazendas": [f.pk]})
        self.assertEqual(r.status_code, 302)
        u = get_user_model().objects.get(username="maria")
        self.assertTrue(u.check_password("colheita-2026!"))
        self.assertEqual((u.perfil.papel, list(u.perfil.fazendas.all())), ("OPERADOR", [f]))
        self.assertEqual(u.perfil.abas, {"apontar": "ESCRITA", "meus": "LEITURA"})
        r = self.client.get("/acessos/")
        m = r.context["matriz"][0]
        self.assertEqual([p.usuario.username for p in m["operadores"]], ["maria"])
        self.assertEqual([p.usuario.username for p in r.context["admins"]], ["adm"])
        # Edição sem senha mantém a atual; virar administrador dispensa fazenda
        # e passa a valer para todas.
        r = self.client.post(f"/acessos/{u.pk}/", {"username": "maria", "nome": "Maria S.",
                                                   "papel": "ADMIN", "ativo": "on"})
        self.assertEqual(r.status_code, 302)
        u.refresh_from_db()
        self.assertTrue(u.check_password("colheita-2026!"))
        self.assertEqual((u.perfil.papel, u.perfil.todas_fazendas, u.perfil.abas), ("ADMIN", True, {}))
        # Login repetido é recusado.
        r = self.client.post("/acessos/novo/", {"username": "MARIA", "nome": "x", "papel": "OPERADOR",
                                                "senha": "colheita-2026!", "ativo": "on", "todas_fazendas": "on",
                                                "aba_meus": "LEITURA"})
        self.assertContains(r, "Já existe")

    def test_admin_nao_tira_o_proprio_acesso(self):
        self.client.force_login(self.adm)
        r = self.client.post(f"/acessos/{self.adm.pk}/", {"username": "adm", "nome": "Adm",
                                                          "papel": "OPERADOR", "ativo": "on",
                                                          "todas_fazendas": "on", "aba_meus": "LEITURA"})
        self.assertContains(r, "próprio acesso")

    def test_criar_admin_e_login(self):
        call_command("criar_admin", "chefe", "--nome", "Chefe", "--senha", "colheita-2026!")
        u = get_user_model().objects.get(username="chefe")
        self.assertEqual((u.perfil.papel, u.perfil.todas_fazendas), ("ADMIN", True))
        r = self.client.post("/entrar/", {"username": "chefe", "password": "colheita-2026!"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get("/")["Location"], "/operacao/")
        # Usuário sem perfil (nem superusuário) não acessa nada.
        get_user_model().objects.create_user("semperfil", password="colheita-2026!")
        self.client.post("/entrar/", {"username": "semperfil", "password": "colheita-2026!"})
        self.assertEqual(self.client.get("/operacao/").status_code, 403)


class MigracaoDoisPerfisTests(TestCase):
    """0002: supervisor vira administrador (todas as fazendas); consulta vira
    operador."""

    def test_converte_os_perfis_antigos(self):
        from importlib import import_module
        from django.apps import apps as apps_atuais
        from django.db import connection
        mig = import_module("acessos.migrations.0002_dois_perfis")
        montar()
        sup = usuario("sup", Perfil.OPERADOR, fazendas=[10])
        cons = usuario("cons", Perfil.OPERADOR, todas=True)
        Perfil.objects.filter(usuario=sup).update(papel="SUPERVISOR")
        Perfil.objects.filter(usuario=cons).update(papel="CONSULTA")
        mig.converter(apps_atuais, connection.schema_editor())
        sup.perfil.refresh_from_db()
        cons.perfil.refresh_from_db()
        self.assertEqual((sup.perfil.papel, sup.perfil.todas_fazendas), ("ADMIN", True))
        self.assertEqual(cons.perfil.papel, "OPERADOR")


class PermissoesPorAbaTests(TestCase):
    """Cada operador tem as abas escolhidas no cadastro, com leitura ou
    escrita; o administrador tem tudo."""

    def setUp(self):
        from operacao.models import Carga
        montar()
        self.carga = Carga.objects.get(id_sgf=1)

    def test_menu_e_inicio_seguem_as_abas(self):
        u = usuario("dash", Perfil.OPERADOR, fazendas=[10], abas={"dashboard": "LEITURA", "meus": "LEITURA"})
        self.client.force_login(u)
        self.assertEqual(self.client.get("/")["Location"], "/operacao/")
        menu = self.client.get("/apontamento/notificacoes/").content.decode()
        self.assertIn("Dashboard", menu)
        # Sem "apontar": o item Apontamento leva direto aos meus, sem a lista de cargas.
        self.assertNotIn('href="/apontamento/"', menu)
        self.assertIn('href="/apontamento/meus/"', menu)
        self.assertEqual(self.client.get("/operacao/").status_code, 200)
        self.assertEqual(self.client.get("/apontamento/meus/").status_code, 200)
        for url in ("/apontamento/", "/apontamento/aprovacoes/", "/acessos/"):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        # Sem aba nenhuma: tela de sem acesso.
        self.client.force_login(usuario("nada", Perfil.OPERADOR, fazendas=[10], abas={}))
        r = self.client.get("/")
        self.assertContains(r, "não tem acesso a nenhuma aba", status_code=403)

    def test_apontar_so_leitura_ve_mas_nao_aponta(self):
        from apontamento.models import Apontamento
        from apontamento.servicos import RegraApontamento, apontar
        u = usuario("ver", Perfil.OPERADOR, fazendas=[10], abas={"apontar": "LEITURA"})
        self.client.force_login(u)
        r = self.client.get("/apontamento/carga/1/")
        self.assertContains(r, "só de leitura")
        self.assertContains(r, "<fieldset disabled")
        r = self.client.post("/apontamento/carga/1/", {"talhao": "049"})
        self.assertContains(r, "só de leitura")
        self.assertFalse(Apontamento.objects.exists())
        with self.assertRaisesMessage(RegraApontamento, "não permite apontar"):
            apontar(u, self.carga, "049")

    def test_aprovacoes_escrita_recebe_notificacao_e_decide_so_na_sua_fazenda(self):
        from apontamento.models import Apontamento, Notificacao
        from apontamento.servicos import apontar
        from operacao.models import Carga
        from operacao.ponte import gravar_retrato
        from operacao.testes_base import carga, retrato, talhao
        outra = {"jur_id": 20, "numero_jur": "F2", "fazenda": "OUTRA", "projeto_sgf": "", "totais": {},
                 "talhoes": [talhao("049", saldo=500.0), talhao("050", saldo=500.0)]}
        gravar_retrato(retrato(cargas=[carga(1, "049", volume=10.0), carga(2, "050", volume=10.0),
                                       carga(9, "049", jur_id=20)], outras=[outra]))
        usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        aprov = usuario("aprov", Perfil.OPERADOR, fazendas=[10], abas={"aprovacoes": "ESCRITA"})
        ver = usuario("ver", Perfil.OPERADOR, fazendas=[10], abas={"aprovacoes": "LEITURA"})
        op = usuario("op", Perfil.OPERADOR, fazendas=[10, 20])
        a1 = apontar(op, Carga.objects.get(id_sgf=1), "050", "x")
        a9 = apontar(op, Carga.objects.get(id_sgf=9), "050", "y")

        def quem(a):
            return sorted(Notificacao.objects.filter(titulo__contains=f"NF {a.carga.numeros_nf} ")
                          .values_list("usuario__username", flat=True))
        self.assertEqual(quem(a1), ["adm", "aprov"])          # leitura não recebe
        self.assertEqual(quem(a9), ["adm"])                   # fazenda que o aprov não tem
        # Leitura: só as solicitações que ele mesmo fez, sem botões; POST de
        # decisão recusado. O `ver` não pediu nada: lista vazia, contador zero.
        self.client.force_login(ver)
        r = self.client.get("/apontamento/aprovacoes/")
        self.assertContains(r, "Minhas solicitações de aprovação")
        self.assertEqual((list(r.context["pendentes"]), r.context["aprovacoes_pendentes"]), ([], 0))
        self.assertEqual(self.client.post(f"/apontamento/aprovacoes/{a1.pk}/decidir/",
                                          {"decisao": "aprovar"}).status_code, 403)
        # O operador que pediu (com leitura em Aprovações) vê os dois pedidos
        # dele, mas não o de outro operador da mesma fazenda.
        outro = usuario("outro", Perfil.OPERADOR, fazendas=[10])
        a_outro = apontar(outro, Carga.objects.get(id_sgf=2), "049", "z")
        op.perfil.abas = {**op.perfil.abas, "aprovacoes": "LEITURA"}
        op.perfil.save()
        self.client.force_login(op)
        r = self.client.get("/apontamento/aprovacoes/")
        self.assertEqual(sorted(a.pk for a in r.context["pendentes"]), sorted([a1.pk, a9.pk]))
        self.assertEqual(r.context["aprovacoes_pendentes"], 2)
        self.assertNotContains(r, "Aprovar talhão")
        # Escrita: decide na fazenda dele; a outra nem aparece.
        self.client.force_login(aprov)
        r = self.client.get("/apontamento/aprovacoes/")
        self.assertEqual(sorted(a.pk for a in r.context["pendentes"]), sorted([a1.pk, a_outro.pk]))
        self.client.post(f"/apontamento/aprovacoes/{a9.pk}/decidir/", {"decisao": "aprovar"})
        self.client.post(f"/apontamento/aprovacoes/{a1.pk}/decidir/", {"decisao": "aprovar"})
        self.assertEqual(Apontamento.objects.get(pk=a1.pk).situacao, "APROVADO")
        self.assertEqual(Apontamento.objects.get(pk=a9.pk).situacao, "PENDENTE")

    def test_acessos_escrita_sem_ser_administrador_so_cuida_de_operadores(self):
        from operacao.models import Fazenda
        adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        gestor = usuario("gestor", Perfil.OPERADOR, fazendas=[10], abas={"acessos": "ESCRITA"})
        leitor = usuario("leitor", Perfil.OPERADOR, fazendas=[10], abas={"acessos": "LEITURA"})
        f = Fazenda.objects.get(jur_id=10)
        # Leitura: vê a lista, sem novo/editar.
        self.client.force_login(leitor)
        r = self.client.get("/acessos/")
        self.assertContains(r, "Somente leitura")
        self.assertNotContains(r, "Novo usuário")
        self.assertEqual(self.client.get("/acessos/novo/").status_code, 403)
        # Escrita: cria operador, mas não administrador; não edita admin nem a si.
        self.client.force_login(gestor)
        dados = {"username": "novo", "nome": "Novo", "senha": "colheita-2026!", "ativo": "on",
                 "fazendas": [f.pk], "aba_apontar": "ESCRITA"}
        r = self.client.post("/acessos/novo/", {**dados, "papel": "ADMIN"})
        self.assertEqual(r.status_code, 200)                  # papel ADMIN não é opção
        self.assertFalse(get_user_model().objects.filter(username="novo").exists())
        self.assertEqual(self.client.post("/acessos/novo/", {**dados, "papel": "OPERADOR"}).status_code, 302)
        self.assertEqual(self.client.get(f"/acessos/{adm.pk}/").status_code, 403)
        self.assertEqual(self.client.get(f"/acessos/{gestor.pk}/").status_code, 403)
        r = self.client.get("/acessos/")
        editaveis = {p.usuario.username for p in r.context["perfis"] if p.editavel}
        self.assertEqual(editaveis, {"leitor", "novo"})

    def test_administrador_sem_abas_tem_tudo_e_com_abas_segue_as_escolhidas(self):
        # 29/11/2026: as abas do administrador (o supervisor) podem ser
        # escolhidas; sem nenhuma escolhida continua o acesso total, e Acessos
        # é sempre escrita.
        from .models import ABAS
        total = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        self.assertEqual(total.perfil.acessos(), {k: n[-1] for k, _r, n in ABAS})
        self.assertEqual(total.perfil.resumo_abas(), "Todas (acesso total)")
        sup = usuario("sup", Perfil.ADMINISTRADOR, todas=True,
                      abas={"dashboard": "LEITURA", "apontamentos": "LEITURA", "acessos": "LEITURA"})
        self.assertEqual(sup.perfil.acessos(),
                         {"dashboard": "LEITURA", "apontamentos": "LEITURA", "acessos": "ESCRITA"})
        self.assertFalse(sup.perfil.pode("aprovacoes"))

    def test_editar_as_abas_do_administrador_pela_tela(self):
        chefe = usuario("chefe", Perfil.ADMINISTRADOR, todas=True)
        sup = usuario("sup", Perfil.ADMINISTRADOR, todas=True)
        self.client.force_login(chefe)
        r = self.client.get(f"/acessos/{sup.pk}/")
        self.assertEqual(r.context["form"].initial["aba_aprovacoes"], "ESCRITA")   # acesso total aparece cheio
        self.assertContains(r, 'id="tabela-abas"')
        dados = {"username": "sup", "nome": "Supervisor", "papel": "ADMIN", "ativo": "on",
                 "aba_dashboard": "LEITURA", "aba_apontamentos": "LEITURA", "aba_aprovacoes": "ESCRITA",
                 "aba_acessos": ""}                                    # tentar tirar Acessos não tira
        self.assertEqual(self.client.post(f"/acessos/{sup.pk}/", dados).status_code, 302)
        sup.perfil.refresh_from_db()
        self.assertEqual(sup.perfil.abas, {"dashboard": "LEITURA", "apontamentos": "LEITURA",
                                           "aprovacoes": "ESCRITA", "acessos": "ESCRITA"})
        self.assertTrue(sup.perfil.todas_fazendas)
        self.client.force_login(sup)
        menu = self.client.get("/operacao/").content.decode()
        self.assertIn('href="/apontamento/equipe/"', menu)    # o item Apontamento leva à equipe
        self.assertNotIn("Tickets de descarga", menu)
        self.assertEqual(self.client.get("/apontamento/").status_code, 403)    # Apontamento sem acesso
        # Tudo no máximo volta a ser "acesso total" (abas vazias).
        from .forms import ABAS_TOTAL
        self.client.force_login(chefe)
        cheio = {**dados, **{f"aba_{k}": v for k, v in ABAS_TOTAL.items()}}
        self.client.post(f"/acessos/{sup.pk}/", cheio)
        sup.perfil.refresh_from_db()
        self.assertEqual(sup.perfil.abas, {})


class LimiteDeLoginTests(TestCase):
    """22/11/2026: Portal na internet → senha errada 5x no mesmo login (ou 20x
    do mesmo endereço) em 15 min barra por 15 min, até com a senha certa."""

    def setUp(self):
        usuario("ana", Perfil.ADMINISTRADOR)

    def _entrar(self, login="ana", senha="errada", ip="200.1.1.1"):
        return self.client.post("/entrar/", {"username": login, "password": senha},
                                REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR=f"1.2.3.4, {ip}")

    def test_cinco_erros_barram_o_login_ate_com_a_senha_certa(self):
        from datetime import timedelta
        from unittest import mock
        from django.utils import timezone
        for _ in range(4):
            self.assertContains(self._entrar(), "Login ou senha incorretos")
        self.assertRedirects(self._entrar(senha="senha-forte-123"), "/", fetch_redirect_response=False)  # acerto zera
        self.client.logout()
        for _ in range(5):
            self._entrar()
        r = self._entrar(senha="senha-forte-123")
        self.assertContains(r, "Muitas tentativas")
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(self._entrar(login="Ana", senha="senha-forte-123", ip="200.9.9.9"),
                            "Muitas tentativas")                     # maiúscula/outro endereço não fura
        depois = timezone.now() + timedelta(minutes=16)
        with mock.patch("django.utils.timezone.now", return_value=depois):
            self.assertRedirects(self._entrar(senha="senha-forte-123"), "/", fetch_redirect_response=False)

    def test_vinte_erros_do_mesmo_endereco_barram_qualquer_login(self):
        for i in range(20):
            self._entrar(login=f"chute{i}")
        self.assertContains(self._entrar(senha="senha-forte-123"), "Muitas tentativas")
        self.assertRedirects(self._entrar(senha="senha-forte-123", ip="200.2.2.2"), "/",
                             fetch_redirect_response=False)          # outro endereço segue normal

    def test_endereco_so_vem_do_cabecalho_quando_atras_do_caddy(self):
        from django.test import RequestFactory
        from .forms import ip_do_cliente
        rf = RequestFactory()
        self.assertEqual(ip_do_cliente(rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="9.9.9.9, 8.8.8.8")),
                         "8.8.8.8")
        self.assertEqual(ip_do_cliente(rf.get("/", REMOTE_ADDR="177.1.1.1", HTTP_X_FORWARDED_FOR="8.8.8.8")),
                         "177.1.1.1")                                # direto: cabeçalho pode ser forjado


from django.core import mail  # noqa: E402
from django.test import override_settings  # noqa: E402


class LinkDeAcessoTests(TestCase):
    """Convite de primeiro acesso e nova senha: o usuário cria a senha pelo
    link (e-mail quando há SMTP; senão o administrador copia ou manda pelo
    WhatsApp)."""

    def setUp(self):
        montar()
        self.adm = usuario("adm", Perfil.ADMINISTRADOR, todas=True)
        self.client.force_login(self.adm)

    def _novo(self, **extra):
        dados = {"username": "joao", "nome": "João Lima", "papel": "OPERADOR", "ativo": "on",
                 "aba_apontar": "ESCRITA", "fazendas": [Fazenda.objects.get(jur_id=10).pk],
                 "email": "joao@exemplo.com", "telefone": "(66) 99999-1234", **extra}
        return self.client.post("/acessos/novo/", dados)

    def _link(self, r):
        return r.context["link"].replace("http://testserver", "")

    @override_settings(EMAIL_ATIVO=True)
    def test_convite_por_email_cria_a_senha_e_entra(self):
        r = self._novo()
        self.assertContains(r, "Link enviado para joao@exemplo.com")
        u = get_user_model().objects.get(username="joao")
        self.assertFalse(u.has_usable_password())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(r.context["link"], mail.outbox[0].body)
        self.assertIn("crie sua senha", mail.outbox[0].subject)
        self.assertIn("https://wa.me/5566999991234?text=", r.context["whatsapp"])
        self.assertContains(self.client.get("/acessos/"), "Aguardando 1º acesso")

        self.client.logout()
        link = self._link(r)
        form = self.client.get(link, follow=True)
        self.assertContains(form, "Criar sua senha")
        r2 = self.client.post(form.redirect_chain[-1][0], {"new_password1": "talhao-049-ok",
                                                           "new_password2": "talhao-049-ok"}, follow=True)
        self.assertContains(r2, "Senha criada")
        u.refresh_from_db()
        self.assertTrue(u.check_password("talhao-049-ok"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), u.pk)       # já entrou
        # O link vale uma vez só.
        self.client.logout()
        self.assertContains(self.client.get(link, follow=True), "venceu ou já foi usado")

    def test_sem_smtp_mostra_o_link_para_copiar(self):
        r = self._novo(email="")
        self.assertContains(r, "E-mail não enviado")
        self.assertContains(r, "O envio de e-mail não está configurado")
        self.assertIn("/senha/criar/", r.context["link"])
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(r["Cache-Control"].count("no-store"), 1)

    def test_senha_digitada_pelo_admin_continua_valendo(self):
        r = self._novo(senha="colheita-2026!")
        self.assertRedirects(r, "/acessos/")
        self.assertTrue(get_user_model().objects.get(username="joao").check_password("colheita-2026!"))

    def test_admin_gera_link_de_nova_senha(self):
        joao = usuario("joao", Perfil.OPERADOR, fazendas=[10])
        r = self.client.post(f"/acessos/{joao.pk}/link/")
        self.assertContains(r, "Link de nova senha")
        self.assertTrue(get_user_model().objects.get(pk=joao.pk).check_password("senha-forte-123"))  # até usar
        self.assertEqual(self.client.get(f"/acessos/{joao.pk}/link/").status_code, 405)
        self.assertEqual(self.client.post(f"/acessos/{self.adm.pk}/link/").status_code, 403)   # a própria: Trocar senha
        joao.is_active = False
        joao.save()
        self.assertRedirects(self.client.post(f"/acessos/{joao.pk}/link/"), f"/acessos/{joao.pk}/")

    def test_operador_com_acessos_nao_gera_link_de_administrador(self):
        chefe = usuario("chefe", Perfil.OPERADOR, fazendas=[10], abas={"acessos": "ESCRITA"})
        self.client.force_login(chefe)
        self.assertEqual(self.client.post(f"/acessos/{self.adm.pk}/link/").status_code, 403)

    def test_link_de_usuario_inativo_nao_vale(self):
        r = self._novo()
        u = get_user_model().objects.get(username="joao")
        u.is_active = False
        u.save()
        self.client.logout()
        self.assertContains(self.client.get(self._link(r), follow=True), "venceu ou já foi usado")

    @override_settings(EMAIL_ATIVO=True)
    def test_esqueci_minha_senha_por_login_ou_email_sem_revelar_quem_existe(self):
        joao = usuario("joao", Perfil.OPERADOR, fazendas=[10])
        joao.email = "Joao@Exemplo.com"
        joao.save()
        self.client.logout()
        r = self.client.post("/senha/esqueci/", {"login": "joao@exemplo.com"})
        self.assertContains(r, "Se o login ou e-mail estiver cadastrado")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("nova senha", mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, ["Joao@Exemplo.com"])
        r = self.client.post("/senha/esqueci/", {"login": "ninguem"})
        self.assertContains(r, "Se o login ou e-mail estiver cadastrado")
        self.assertEqual(len(mail.outbox), 1)
        # 3 pedidos por login em 15 min; o 4º não manda (resposta igual).
        for _ in range(3):
            self.client.post("/senha/esqueci/", {"login": "JOAO"})
        self.assertEqual(len(mail.outbox), 3)

    def test_esqueci_sem_smtp_manda_pedir_ao_administrador(self):
        self.client.logout()
        self.assertContains(self.client.get("/senha/esqueci/"), "Peça ao administrador")
        self.client.post("/senha/esqueci/", {"login": "adm"})
        self.assertEqual(len(mail.outbox), 0)
        self.assertContains(self.client.get("/entrar/"), "Esqueci minha senha")

    def test_numero_whatsapp(self):
        from .convite import numero_whatsapp
        self.assertEqual(numero_whatsapp("(66) 99999-1234"), "5566999991234")
        self.assertEqual(numero_whatsapp("+55 66 3333-1234"), "556633331234")
        self.assertIsNone(numero_whatsapp("1234"))
        self.assertIsNone(numero_whatsapp(""))
