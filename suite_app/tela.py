"""
Tela do app da suíte (13/12/2026, pedido do usuário: "está muito complexo
para instalar a suíte"). Quatro partes:

1. Onde a suíte roda — instalar nesta máquina, ASSUMIR de outra (a antiga
   para sozinha: dona.json) ou desinstalar; o usuário do Windows que a roda.
2. Contas — SGF e LogBio: conferir a sessão, entrar, trocar de conta (a senha
   fica só no Edge do robô); SAP: a conexão do SAP Logon e o que fazer com
   "Logon múltiplo".
3. Situação — o que está rodando, a última execução e "Rodar agora".
4. Avançado — o banco (padrão: PRODUÇÃO no F:; uma cópia para testar).

Tudo o que demora (Edge, Agendador, SAP) roda numa thread; a tela só mostra.
"""
import os
import subprocess
import tempfile
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from suite_app import config_app
from suite_app.versao import VERSAO

VERDE, VERMELHO, AMBAR, CINZA = "#1f7a4d", "#b3261e", "#9a6700", "#5f6368"
ROTULOS = [("SGF", "SGF"), ("ZSD033N", "ZSD033N"), ("ZCP015", "ZCP015"), ("VIAGENS", "LogBio")]


def _suite():
    from core.services import suite_bases
    return suite_bases


def _contas():
    from core.services import contas_robos
    return contas_robos


def registrar_como_admin(cmd, timeout=60):
    """Roda o comando do Agendador num PowerShell com administrador (pede a
    confirmação do Windows) — para criar a tarefa de OUTRO usuário. O
    processo elevado não enxerga o F: (unidade do usuário): só mexe no
    Agendador; o resto (dona.json etc.) fica com o processo normal."""
    with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8-sig") as fh:
        fh.write("$ErrorActionPreference = 'Stop'\ntry {\n" + cmd + "\n} catch { Write-Error $_; exit 1 }\n")
        script = fh.name
    try:
        externo = ("$p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
                   f"-ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"{script}\"'; exit $p.ExitCode")
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", externo],
                           capture_output=True, text=True, timeout=timeout + 120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        err = p.stderr.strip()
        if p.returncode != 0 and not err:
            err = "o Windows não deu permissão de administrador (ou o comando falhou)."
        return p.returncode, p.stdout.strip(), err
    finally:
        try:
            os.unlink(script)
        except OSError:
            pass


class Tela:
    def __init__(self, raiz):
        self.r = raiz
        self.suite = _suite()
        self.cfg = config_app.ler()
        self.ocupado = False
        raiz.title(f"Suíte de Atualização das bases — Biomassa {VERSAO}")
        raiz.geometry("860x760")
        raiz.minsize(760, 640)
        st = ttk.Style(raiz)
        try:
            st.theme_use("vista")
        except tk.TclError:
            pass
        st.configure("Tit.TLabel", font=("Segoe UI", 15, "bold"))
        st.configure("Sec.TLabelframe.Label", font=("Segoe UI", 10, "bold"))

        corpo = ttk.Frame(raiz, padding=14)
        corpo.pack(fill="both", expand=True)
        ttk.Label(corpo, text="Suíte de Atualização das bases", style="Tit.TLabel").pack(anchor="w")
        self.l_maquina = ttk.Label(corpo, foreground=CINZA)
        self.l_maquina.pack(anchor="w", pady=(0, 8))
        self.l_banco = ttk.Label(corpo, wraplength=820)
        self.l_banco.pack(anchor="w", pady=(0, 8))

        self._parte_maquina(corpo)
        self._parte_contas(corpo)
        self._parte_situacao(corpo)
        self._parte_avancado(corpo)

        self.l_msg = ttk.Label(corpo, wraplength=820)
        self.l_msg.pack(anchor="w", pady=(6, 0))
        self.atualizar()
        raiz.after(5000, self._laco)

    # ── montagem ─────────────────────────────────────────────────────────
    def _parte_maquina(self, pai):
        f = ttk.LabelFrame(pai, text="1. Onde a suíte roda", padding=10, style="Sec.TLabelframe")
        f.pack(fill="x", pady=4)
        self.l_onde = ttk.Label(f, wraplength=800)
        self.l_onde.grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(f, text="Usuário do Windows que roda a suíte:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.v_usuario = tk.StringVar(value=self.cfg.get("usuario") or self.suite.usuario_windows())
        ttk.Entry(f, textvariable=self.v_usuario, width=34).grid(row=1, column=1, sticky="w", pady=(8, 0), padx=6)
        self.b_instalar = ttk.Button(f, text="Instalar nesta máquina", command=self.instalar)
        self.b_instalar.grid(row=1, column=2, padx=4, pady=(8, 0))
        self.b_desinstalar = ttk.Button(f, text="Desinstalar desta máquina", command=self.desinstalar)
        self.b_desinstalar.grid(row=1, column=3, padx=4, pady=(8, 0))
        ttk.Label(f, foreground=CINZA, wraplength=800, text=(
            "A suíte roda numa máquina só, com o usuário acima logado no Windows (ela sobe sozinha ao entrar). "
            "Outro usuário: o Windows pede administrador, e as contas abaixo têm de ser feitas entrando no "
            "Windows com ele. Instalar numa máquina nova assume a suíte: a antiga para sozinha.")
        ).grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))

    def _parte_contas(self, pai):
        f = ttk.LabelFrame(pai, text="2. Contas dos sistemas", padding=10, style="Sec.TLabelframe")
        f.pack(fill="x", pady=4)
        self.l_conta = {}
        for i, nome in enumerate(("SGF", "LogBio")):
            ttk.Label(f, text=nome, width=8, font=("Segoe UI", 9, "bold")).grid(row=i, column=0, sticky="w")
            self.l_conta[nome] = ttk.Label(f, text="Não conferida.", foreground=CINZA, width=52)
            self.l_conta[nome].grid(row=i, column=1, sticky="w")
            ttk.Button(f, text="Conferir", command=lambda n=nome: self.conferir(n)).grid(row=i, column=2, padx=3)
            ttk.Button(f, text="Entrar", command=lambda n=nome: self.entrar(n, False)).grid(row=i, column=3, padx=3)
            ttk.Button(f, text="Trocar conta", command=lambda n=nome: self.entrar(n, True)).grid(row=i, column=4, padx=3)
        ttk.Label(f, text="SAP", width=8, font=("Segoe UI", 9, "bold")).grid(row=2, column=0, sticky="nw", pady=(10, 0))
        sap = ttk.Frame(f)
        sap.grid(row=2, column=1, columnspan=4, sticky="w", pady=(10, 0))
        conexoes = [c["nome"] for c in _contas().conexoes_sap()]
        self.v_conexao = tk.StringVar()
        ttk.Label(sap, text="Conexão:").grid(row=0, column=0, sticky="w")
        self.c_conexao = ttk.Combobox(sap, textvariable=self.v_conexao, values=conexoes, width=52)
        self.c_conexao.grid(row=0, column=1, sticky="w", padx=4)
        ttk.Label(sap, text="Usuário já em uso:").grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.logon = dict(self.suite.LOGON_MULTIPLO)
        self.v_logon = tk.StringVar()
        ttk.Combobox(sap, textvariable=self.v_logon, values=list(self.logon.values()), width=52,
                     state="readonly").grid(row=1, column=1, sticky="w", padx=4, pady=(4, 0))
        ttk.Button(sap, text="Salvar", command=self.salvar_sap).grid(row=0, column=2, padx=3)
        ttk.Button(sap, text="Testar conexão", command=self.testar_sap).grid(row=1, column=2, padx=3, pady=(4, 0))
        ttk.Label(sap, foreground=CINZA, wraplength=640, text=(
            "O SAP entra pelo Windows (SSO): a conta do SAP é a do usuário do Windows que roda a suíte."
            + ("" if conexoes else " Nenhuma conexão encontrada no SAP Logon desta máquina."))
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))

    def _parte_situacao(self, pai):
        f = ttk.LabelFrame(pai, text="3. Situação", padding=10, style="Sec.TLabelframe")
        f.pack(fill="x", pady=4)
        self.l_situacao = ttk.Label(f, wraplength=800, justify="left")
        self.l_situacao.grid(row=0, column=0, columnspan=7, sticky="w")
        self.v_etapas = {}
        for i, (k, r) in enumerate(ROTULOS):
            self.v_etapas[k] = tk.BooleanVar(value=False)
            ttk.Checkbutton(f, text=r, variable=self.v_etapas[k]).grid(row=1, column=i, sticky="w", pady=(8, 0))
        ttk.Button(f, text="Rodar agora", command=self.rodar).grid(row=1, column=4, padx=6, pady=(8, 0))
        ttk.Button(f, text="Abrir registro", command=self.abrir_registro).grid(row=1, column=5, padx=3, pady=(8, 0))

    def _parte_avancado(self, pai):
        f = ttk.LabelFrame(pai, text="4. Avançado", padding=10, style="Sec.TLabelframe")
        f.pack(fill="x", pady=4)
        ttk.Label(f, text="Banco:").grid(row=0, column=0, sticky="w")
        self.v_banco = tk.StringVar(value=self.cfg["banco"])
        ttk.Entry(f, textvariable=self.v_banco, width=80).grid(row=0, column=1, sticky="w", padx=4)
        ttk.Button(f, text="Salvar", command=self.salvar_banco).grid(row=0, column=2, padx=3)
        ttk.Label(f, foreground=CINZA, wraplength=800, text=(
            "Padrão: o banco de PRODUÇÃO no F:. Para testar, aponte para uma cópia: a pasta da suíte passa a "
            "ser a pasta \"suite\" ao lado dela. Mudou? Feche e abra o app de novo.")
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))

    # ── utilidades ───────────────────────────────────────────────────────
    def msg(self, texto, cor=None):
        self.l_msg.configure(text=texto, foreground=cor or "")

    def em_segundo_plano(self, rotulo, fazer, depois=None):
        """Roda `fazer` numa thread; o resultado (ou o erro) volta para a tela."""
        if self.ocupado:
            self.msg("Espere terminar o que está em andamento.", AMBAR)
            return
        self.ocupado = True
        self.msg(rotulo + "…", CINZA)
        self.r.configure(cursor="watch")

        def correr():
            try:
                r, erro = fazer(), None
            except Exception as e:   # noqa: BLE001 — vai para a tela
                r, erro = None, e
            self.r.after(0, lambda: self._fim(r, erro, depois))
        threading.Thread(target=correr, daemon=True).start()

    def _fim(self, r, erro, depois):
        self.ocupado = False
        self.r.configure(cursor="")
        if erro is not None:
            self.msg(str(erro), VERMELHO)
        elif depois:
            depois(r)
        self.atualizar()

    def _laco(self):
        if not self.ocupado:
            try:
                self.atualizar()
            except Exception:   # noqa: BLE001 — rede caiu: tenta de novo
                pass
        self.r.after(5000, self._laco)

    # ── leitura ──────────────────────────────────────────────────────────
    def atualizar(self):
        s = self.suite
        eu = s._maquina()
        self.l_maquina.configure(text=f"Esta máquina: {eu} · Windows: {s.usuario_windows()} · app {VERSAO}")
        banco = self.cfg["banco"]
        if config_app.e_producao(banco):
            self.l_banco.configure(text=f"Banco: PRODUÇÃO ({banco})", foreground="")
        else:
            self.l_banco.configure(text=f"Banco de TESTE: {banco} — nada vai para a produção.", foreground=AMBAR)
        if not s._existe(s._base().parent, 6):
            self.l_onde.configure(text=f"Sem acesso à pasta da suíte ({s._base()}): confira a VPN e o F:.",
                                  foreground=VERMELHO)
            self.l_situacao.configure(text="—")
            return
        v, dona = s.vigia_info(), s.dona()
        dona_maq = (dona.get("maquina") or v.get("maquina") or "") if v["instalada"] else ""
        if not v["instalada"]:
            txt, cor, botao = "A suíte ainda não está instalada em nenhuma máquina.", AMBAR, "Instalar nesta máquina"
        elif dona_maq.upper() == eu.upper():
            sinal = "no ar" if v["no_ar"] else f"sem sinal desde {s._fmt(v.get('visto_em'))}"
            txt = f"Roda NESTA máquina, com {dona.get('usuario') or v.get('usuario') or '?'} — {sinal}."
            cor, botao = (VERDE if v["no_ar"] else AMBAR), "Reinstalar / atualizar"
        else:
            sinal = "no ar" if v["no_ar"] else f"sem sinal desde {s._fmt(v.get('visto_em'))}"
            txt = f"Roda em {dona_maq} ({dona.get('usuario') or v.get('usuario') or '?'}) — {sinal}."
            cor, botao = CINZA, "Assumir a suíte nesta máquina"
        self.l_onde.configure(text=txt, foreground=cor)
        self.b_instalar.configure(text=botao)
        self.b_desinstalar.state(["!disabled"] if dona_maq.upper() == eu.upper() else ["disabled"])

        cfg = s.ler_config()
        if not self.v_conexao.get():
            self.v_conexao.set(cfg["sap_conexao"])
        if not self.v_logon.get():
            self.v_logon.set(self.logon.get(cfg["sap_logon_multiplo"], ""))

        estado = s.ler_estado()
        linhas = []
        rod = estado.get("rodando")
        if rod:
            linhas.append(f"Rodando agora ({rod.get('origem')}): " + ", ".join(
                f"{e['etapa']} {e.get('situacao', '')}" for e in rod.get("etapas", [])))
        elif s.pedido_atual():
            linhas.append("Pedido na fila: a máquina da suíte começa em segundos.")
        for k, r in ROTULOS:
            u = estado["ultimas"].get(k)
            if u:
                linhas.append(f"{r}: {u.get('situacao', '?').upper()} em {s._fmt(u.get('fim') or u.get('inicio'))}"
                              f" — {u.get('resumo') or u.get('erro') or ''}"[:150])
        agenda = f"Agendamento: {', '.join(cfg['horas'])}" if cfg["ativa"] else "Agendamento desligado"
        linhas.append(agenda + " (muda pelo painel do app, em Atualização das bases).")
        self.l_situacao.configure(text="\n".join(linhas))

    # ── ações ────────────────────────────────────────────────────────────
    def instalar(self):
        s = self.suite
        try:
            usuario = s.usuario_windows(self.v_usuario.get())
        except s.FalhaSuite as e:
            self.msg(str(e), VERMELHO)
            return
        v, dona = s.vigia_info(), s.dona()
        eu = s._maquina().upper()
        outra = (dona.get("maquina") or (v.get("maquina") if v["no_ar"] else "") or "").upper()
        assumir = bool(outra) and outra != eu
        if assumir and not messagebox.askyesno(
                "Assumir a suíte", f"A suíte roda hoje em {outra}.\n\nPassar para esta máquina ({eu})? "
                f"{outra} para sozinha (termina o que estiver rodando).", parent=self.r):
            return
        outro_usuario = usuario.upper() != s.usuario_windows().upper()
        if outro_usuario and not messagebox.askokcancel(
                "Outro usuário do Windows", f"A suíte vai rodar com {usuario}. O Windows vai pedir administrador.\n\n"
                f"Depois, entre no Windows com {usuario} e abra este app para fazer as contas do SGF e do LogBio.",
                parent=self.r):
            return

        def fazer():
            exe = config_app.copiar_app() if config_app.exe_atual() else None
            if v["esta_maquina"] and v["no_ar"]:
                self._parar_vigia_daqui()
            s.instalar_tarefa(usuario=usuario, executavel=str(exe) if exe else None, assumir=assumir,
                              registrar=registrar_como_admin if outro_usuario else None)
            config_app.gravar(usuario=usuario)
            if exe:
                config_app.limpar_versoes_antigas()   # a vigia da versão anterior já parou
            return exe

        def depois(exe):
            self.msg(f"Instalada: a suíte roda nesta máquina com {usuario}"
                     + (" (assumida de " + outra + ")." if assumir else ".")
                     + (f" App em {exe.parent}." if exe else ""), VERDE)
        self.em_segundo_plano("Instalando", fazer, depois)

    def _parar_vigia_daqui(self, espera_s=120):
        """Reinstalar/atualizar: a vigia desta máquina (talvez a versão
        anterior) para antes de a nova subir."""
        import time
        s = self.suite
        if s.ler_estado().get("rodando"):
            raise s.FalhaSuite("A suíte está rodando agora: reinstale quando terminar.")
        s._gravar_json("parar_vigia.json", {"maquina": s._maquina(), "em": s._agora()})
        fim = time.time() + espera_s
        while time.time() < fim:
            if not s.vigia_info()["no_ar"]:
                return
            time.sleep(2)
        raise s.FalhaSuite("A vigia desta máquina não parou em 2 min: tente de novo.")

    def desinstalar(self):
        if not messagebox.askyesno("Desinstalar", "Tirar a suíte desta máquina? Ninguém vai rodá-la até "
                                   "instalar em outra (ou de novo nesta).", parent=self.r):
            return
        self.em_segundo_plano("Desinstalando", self.suite.desinstalar_tarefa,
                              lambda _r: self.msg("Desinstalada desta máquina: a vigia para em segundos.", VERDE))

    def conferir(self, nome):
        def depois(r):
            ok, texto = r
            self.l_conta[nome].configure(text=texto, foreground=VERDE if ok else (AMBAR if ok is None else VERMELHO))
            self.msg("")
        self.em_segundo_plano(f"Conferindo a sessão do {nome}", lambda: _contas().conferir(nome), depois)

    def entrar(self, nome, trocar):
        if trocar and not messagebox.askyesno(
                "Trocar conta", f"Apagar a sessão guardada do {nome} e entrar com outra conta?", parent=self.r):
            return

        def depois(_r):
            self.l_conta[nome].configure(text="Sessão válida: a suíte entra sozinha.", foreground=VERDE)
            self.msg(f"{nome}: pronto.", VERDE)
        self.em_segundo_plano(f"Abrindo o Edge para entrar no {nome} (entre na janela que abriu)",
                              lambda: _contas().entrar(nome, trocar=trocar), depois)

    def _logon_escolhido(self):
        return next((k for k, r in self.logon.items() if r == self.v_logon.get()), None)

    def salvar_sap(self):
        conexao = self.v_conexao.get().strip()
        if not conexao:
            self.msg("Escolha a conexão do SAP.", VERMELHO)
            return
        dados = {"sap_conexao": conexao}
        if self._logon_escolhido():
            dados["sap_logon_multiplo"] = self._logon_escolhido()
        self.em_segundo_plano("Salvando", lambda: self.suite.gravar_config(dados),
                              lambda _r: self.msg("Configuração do SAP salva (vale para a próxima execução).", VERDE))

    def testar_sap(self):
        s = self.suite
        conexao = self.v_conexao.get().strip()
        modo = self._logon_escolhido() or s.ler_config()["sap_logon_multiplo"]
        linhas = []
        self.em_segundo_plano(f"Abrindo o SAP ({conexao})",
                              lambda: s._cscript(s.RAIZ_PROJETO / "scripts" / "sap_conectar.vbs", [conexao, modo],
                                                 180, linhas.append),
                              lambda _r: self.msg("SAP conectado: " + (" ".join(linhas)[-200:] or "ok."), VERDE))

    def rodar(self):
        etapas = [k for k, v in self.v_etapas.items() if v.get()]
        if not etapas:
            self.msg("Marque ao menos uma base.", VERMELHO)
            return
        quem = f"{os.environ.get('USERNAME', '')} (app da suíte)"
        self.em_segundo_plano("Pedindo", lambda: self.suite.disparar(etapas, quem=quem),
                              lambda r: self.msg(f"Pedido feito: {', '.join(r['etapas'])} em {r['maquina']}.", VERDE))

    def abrir_registro(self):
        arq = self.suite.pasta() / "ultima_execucao.log"
        if arq.exists():
            os.startfile(str(arq))     # noqa: S606 — abre no Bloco de Notas
        else:
            self.msg("Ainda não há registro.", AMBAR)

    def salvar_banco(self):
        banco = self.v_banco.get().strip() or config_app.BANCO_PRD
        if not os.path.isfile(banco):
            self.msg(f"Banco não encontrado: {banco}", VERMELHO)
            return
        config_app.gravar(banco=banco)
        self.msg("Banco salvo. Feche e abra o app de novo para valer"
                 + ("" if config_app.e_producao(banco) else " (TESTE: a vigia instalada também passa a usar este)."),
                 AMBAR)


def abrir():
    raiz = tk.Tk()
    Tela(raiz)
    raiz.mainloop()
