# Suíte de Atualização — instalar e cuidar da suíte numa máquina

O `SuiteBiomassa.exe` instala e mantém a suíte que atualiza SGF, ZSD033N, ZCP015 e LogBio
no banco de produção. Ele já traz tudo dentro (Python, robôs, Playwright): não precisa
clonar o projeto nem instalar pacotes.

## O que a máquina precisa

- Windows com o usuário que vai rodar a suíte **logado** (ela roda na sessão dele).
- Microsoft Edge.
- SAP GUI com a conexão de produção no SAP Logon e o scripting liberado.
- Acesso ao `F:` (VPN, se fora da rede).
- Excel (o SAP abre a planilha exportada).

## Antes de instalar

O app só grava na produção se o banco estiver na mesma versão do app. Instale primeiro
a versão do desktop gerada junto com ele e abra-a uma vez na rede (ela atualiza o banco).
Se o banco estiver atrás, o app avisa e não roda nada.

## Instalar

1. Copie `SuiteBiomassa_<versão>.zip` para a máquina e extraia em qualquer pasta.
2. Abra `SuiteBiomassa.exe`.
3. Em **1. Onde a suíte roda**, confira o **usuário do Windows** e clique em
   **Instalar nesta máquina**. O app se copia para `C:\ProgramData\Biomassa\Suite\app\<versão>`
   e cria a tarefa "Biomassa - Atualizar bases" no Agendador. A pasta extraída pode
   ser apagada depois.
4. Em **2. Contas dos sistemas**:
   - **SGF** e **LogBio**: clique em **Conferir**. Se pedir, clique em **Entrar** e faça o
     login na janela do Edge que abrir (no SGF, marque "Manter conectado: Sim").
   - **SAP**: escolha a **conexão** de produção, o que fazer se o usuário já estiver logado
     em outro PC, e clique em **Salvar**. Use **Testar conexão** para conferir.
5. Em **3. Situação**, marque uma base e clique em **Rodar agora** para testar.

Os horários do dia continuam sendo ajustados pelo painel do app do desktop
(**Atualização das bases**), de qualquer PC.

## Trocar

- **De máquina**: instale o app na máquina nova e clique em **Assumir a suíte nesta
  máquina**. A antiga termina o que estiver rodando, para e tira a própria tarefa.
  Se ela estiver desligada, faz isso quando ligar.
- **De usuário do Windows**: troque o usuário no campo e clique em **Reinstalar /
  atualizar**. O Windows pede administrador. Depois, entre no Windows com esse usuário,
  abra o app e faça as contas do SGF e do LogBio (cada usuário tem as suas).
- **De conta do SGF ou do LogBio**: **Trocar conta** apaga a sessão guardada e abre o
  Edge para entrar com a outra conta. A senha nunca fica salva no app.
- **De conexão do SAP**: escolha outra em **Conexão** e clique em **Salvar**. A conta do
  SAP é a do usuário do Windows (SSO).

## Atualizar o app

Extraia a versão nova, abra e clique em **Reinstalar / atualizar**. A vigia da versão
anterior para antes de a nova subir. Se a suíte estiver rodando, espere terminar.

## Onde ficam os registros

- Última execução: **Abrir registro** na tela (ou `ultima_execucao.log` na pasta `suite`
  ao lado do banco).
- Vigia desta máquina: `%LOCALAPPDATA%\Biomassa\suite\suite.log`.

## Para quem gera o app

Na raiz do projeto, com o `.venv`: `suite_app\gerar.bat`, que gera
`dist\SuiteBiomassa_<versão>.zip`. Suba `suite_app/versao.py` a cada entrega.
Para testar sem a produção, use **4. Avançado → Banco**: aponte para uma cópia do banco;
a pasta da suíte passa a ser a `suite` ao lado dela.
