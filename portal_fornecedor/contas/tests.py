from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from relatorios.models import Fornecedor

from .models import Convite, Perfil

User = get_user_model()


class ConviteEmailTests(TestCase):
    """01/12/2026, pedido do usuário: o portal manda o link de acesso por
    e-mail — a equipe não copia e cola mais. O link só aparece na tela quando
    o e-mail não sai (para não perder o convite)."""

    def setUp(self):
        from relatorios.models import Fornecedor as F
        self.f = F.objects.create(bp="800100", nome="Fazenda Teste", documento="12345678000190",
                                  emails="contato@fazenda.test")
        u = User.objects.create_user("equipe@fs.test", "equipe@fs.test", "senha-forte-123")
        Perfil.objects.create(usuario=u, papel=Perfil.EQUIPE)
        self.client.force_login(u)
        self.url = f"/relatorios/fornecedores/{self.f.pk}/convidar/"

    def test_envia_o_email_com_o_link_e_nao_mostra_o_link(self):
        from django.core import mail
        from django.test import override_settings
        with override_settings(EMAIL_RESPONDER=["originacao@fs.test"]):
            r = self.client.post(self.url, {"nome": "João", "email": "Joao@Fazenda.test"}, follow=True)
        self.assertContains(r, "Convite enviado por e-mail para joao@fazenda.test")
        self.assertNotContains(r, "/contas/convite/")       # o link não aparece na tela
        (m,) = mail.outbox
        self.assertEqual(m.to, ["joao@fazenda.test"])
        self.assertEqual(m.reply_to, ["originacao@fs.test"])
        self.assertIn("Fazenda Teste", m.subject)
        link = next(l for l in m.body.split() if "/contas/convite/" in l)
        html = m.alternatives[0][0]
        self.assertIn(f'href="{link}"', html)
        c = Convite.objects.get()
        self.assertIsNotNone(c.enviado_em)
        self.assertEqual(c.erro_envio, "")
        # O link do e-mail funciona.
        self.client.logout()
        self.assertEqual(self.client.get(link.split("testserver")[-1]).status_code, 200)

    def test_email_que_nao_sai_mostra_o_erro_e_o_link(self):
        from unittest import mock
        import smtplib
        with mock.patch("django.core.mail.EmailMultiAlternatives.send",
                        side_effect=smtplib.SMTPAuthenticationError(535, b"senha errada")):
            r = self.client.post(self.url, {"nome": "João", "email": "joao@fazenda.test"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Não consegui enviar o e-mail para joao@fazenda.test")
        self.assertContains(r, "/contas/convite/")
        c = Convite.objects.get()
        self.assertIsNone(c.enviado_em)
        self.assertIn("SMTPAuthenticationError", c.erro_envio)
        self.assertContains(self.client.get("/relatorios/fornecedores/"), "e-mail não saiu")

    def test_servidor_sem_email_configurado_mostra_o_link(self):
        from django.core import mail
        from django.test import override_settings
        with override_settings(ENVIA_EMAIL=False):
            self.assertContains(self.client.get(self.url), "não está configurado")
            r = self.client.post(self.url, {"nome": "João", "email": "joao@fazenda.test"})
        self.assertContains(r, "ainda não está configurado")
        self.assertContains(r, "/contas/convite/")
        self.assertEqual(len(mail.outbox), 0)

    def test_formulario_sugere_os_emails_do_cadastro(self):
        r = self.client.get(self.url)
        self.assertContains(r, '<option value="contato@fazenda.test">')
        self.assertContains(r, 'value="contato@fazenda.test" autocomplete')


class ConviteTests(TestCase):
    def setUp(self):
        self.f = Fornecedor.objects.create(bp="800100", nome="Fazenda Teste", documento="12345678000190")

    def aceitar(self, token, senha="Biomassa#2026x", **extra):
        return self.client.post(f"/contas/convite/{token}/", {
            "nome": "João da Silva", "senha": senha, "senha2": senha, "aceite": "on", **extra})

    def test_convite_cria_usuario_do_fornecedor_e_vale_uma_vez(self):
        c, token = Convite.criar(self.f, "João", "Joao@Fazenda.test")
        self.assertNotIn(token, c.token_hash)            # só o hash fica no banco
        r = self.aceitar(token)
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(username="joao@fazenda.test")
        self.assertEqual((u.perfil.papel, u.perfil.fornecedor), (Perfil.FORNECEDOR, self.f))
        self.assertEqual(self.client.get(f"/contas/convite/{token}/").status_code, 410)

    def test_convite_vencido_ou_token_errado(self):
        c, token = Convite.criar(self.f, "João", "joao@fazenda.test")
        Convite.objects.filter(pk=c.pk).update(expira_em=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.client.get(f"/contas/convite/{token}/").status_code, 410)
        self.assertEqual(self.client.get("/contas/convite/inventado/").status_code, 410)

    def test_senha_fraca_e_sem_aceite_dos_termos(self):
        _c, token = Convite.criar(self.f, "João", "joao@fazenda.test")
        r = self.aceitar(token, senha="1234567890")
        self.assertEqual(r.status_code, 200)
        r = self.client.post(f"/contas/convite/{token}/", {
            "nome": "João", "senha": "Biomassa#2026x", "senha2": "Biomassa#2026x"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.exists())

    def test_novo_convite_serve_para_nova_senha(self):
        _c, t1 = Convite.criar(self.f, "João", "joao@fazenda.test")
        self.aceitar(t1)
        _c, t2 = Convite.criar(self.f, "João", "joao@fazenda.test")
        self.client.logout()
        self.aceitar(t2, senha="Outra#Senha2026")
        self.assertTrue(self.client.login(username="joao@fazenda.test", password="Outra#Senha2026"))

    def test_email_de_outro_fornecedor_nao_e_sequestrado(self):
        outro = Fornecedor.objects.create(bp="800200", nome="Outro")
        _c, t1 = Convite.criar(outro, "Maria", "maria@x.test")
        self.aceitar(t1)
        _c, t2 = Convite.criar(self.f, "Maria", "maria@x.test")
        self.client.logout()
        self.assertEqual(self.aceitar(t2).status_code, 410)
        self.assertEqual(User.objects.get(username="maria@x.test").perfil.fornecedor, outro)


class LoginTests(TestCase):
    def test_login_pelo_email_e_limite_de_tentativas(self):
        f = Fornecedor.objects.create(bp="1", nome="F")
        u = User.objects.create_user("ana@f.test", "ana@f.test", "Senha#Forte2026")
        Perfil.objects.create(usuario=u, fornecedor=f)
        r = self.client.post("/entrar/", {"username": "ANA@f.test", "password": "Senha#Forte2026"})
        self.assertEqual(r.status_code, 302)
        self.client.logout()
        for _ in range(5):
            self.client.post("/entrar/", {"username": "ana@f.test", "password": "errada"})
        r = self.client.post("/entrar/", {"username": "ana@f.test", "password": "Senha#Forte2026"})
        self.assertContains(r, "Muitas tentativas")


class CriarEquipeTests(TestCase):
    def test_cria_equipe_e_nao_converte_fornecedor(self):
        call_command("criar_equipe", "Ana@FS.test", "Ana Souza", senha="Senha#Forte2026")
        self.assertTrue(User.objects.get(username="ana@fs.test").perfil.equipe)
        f = Fornecedor.objects.create(bp="1", nome="F")
        u = User.objects.create_user("b@f.test", "b@f.test", "x")
        Perfil.objects.create(usuario=u, fornecedor=f)
        with self.assertRaises(CommandError):
            call_command("criar_equipe", "b@f.test", "B", senha="Senha#Forte2026")
