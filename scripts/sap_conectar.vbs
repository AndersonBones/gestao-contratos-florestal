' Suite de atualizacao das bases (core/services/suite_bases.py): garante o SAP
' Logon aberto e a conexao feita (login pelo Windows / SSO) antes dos scripts
' gravados da ZSD033N e da ZCP015.
' Uso: cscript //nologo sap_conectar.vbs "<descricao da conexao no SAP Logon>" [modo]
' modo = o que fazer se o mesmo usuario ja estiver logado em outro lugar
' (janela "Logon multiplo" do SAP):
'   junto_ou_derrubar (padrao): entra junto sem derrubar; se o SAP nao deixar,
'                               encerra o outro acesso
'   derrubar: encerra o outro acesso
'   parar:    desiste (erro 13)
' Saida 0 = pronto; 10+ = erro (a mensagem sai no registro da suite).
Option Explicit
Dim desc, modo, shell, gui, app, i, achou, t, conn, sess
If WScript.Arguments.Count < 1 Then WScript.Echo "Informe a conexao do SAP Logon." : WScript.Quit 9
desc = WScript.Arguments(0)
modo = "junto_ou_derrubar"
If WScript.Arguments.Count >= 2 Then modo = LCase(WScript.Arguments(1))
Set shell = CreateObject("WScript.Shell")

On Error Resume Next
Set gui = GetObject("SAPGUI")
If Err.Number <> 0 Then
  Err.Clear
  WScript.Echo "Abrindo o SAP Logon..."
  shell.Run """C:\Program Files\SAP\FrontEnd\SAPgui\saplogon.exe""", 7
  For t = 1 To 60
    WScript.Sleep 1000
    Err.Clear
    Set gui = GetObject("SAPGUI")
    If Err.Number = 0 Then Exit For
  Next
End If
If Not IsObject(gui) Then WScript.Echo "O SAP Logon nao abriu." : WScript.Quit 10
Err.Clear
Set app = gui.GetScriptingEngine
If Err.Number <> 0 Then WScript.Echo "Scripting do SAP indisponivel: " & Err.Description : WScript.Quit 11

achou = False
'  CInt(i): com o contador do laco direto o SAP responde "Bad index type for
'  collection access" (erro 618, escondido pelo On Error) - conferido 13/12/2026.
For i = 0 To app.Children.Count - 1
  If app.Children(CInt(i)).Description = desc Then achou = True
Next
If achou Then
  WScript.Echo "SAP ja conectado: " & desc
  WScript.Quit 0
End If
Err.Clear
Set conn = app.OpenConnection(desc, True)
If Err.Number <> 0 Then WScript.Echo "Nao abriu a conexao '" & desc & "': " & Err.Description : WScript.Quit 12

' Espera o login terminar. Com o mesmo usuario logado em outro PC, o SAP
' para na janela "Logon multiplo" ate alguem escolher uma opcao.
For t = 1 To 30
  Err.Clear
  Set sess = Nothing
  If conn.Children.Count > 0 Then Set sess = conn.Children(0)
  If Not sess Is Nothing Then
    If ExisteCampo("wnd[1]/usr/radMULTI_LOGON_OPT1") Then
      LogonMultiplo
      Exit For
    End If
    If sess.Info.Transaction <> "" And sess.Info.Transaction <> "S000" Then Exit For
  End If
  WScript.Sleep 1000
Next
WScript.Echo "Conexao aberta: " & desc
WScript.Quit 0

Function ExisteCampo(id)
  Dim c
  On Error Resume Next
  Err.Clear
  Set c = sess.findById(id)
  ExisteCampo = (Err.Number = 0)
  Err.Clear
End Function

Sub LogonMultiplo()
  On Error Resume Next
  If modo = "parar" Then
    sess.findById("wnd[1]/usr/radMULTI_LOGON_OPT3").select
    sess.findById("wnd[1]").sendVKey 0
    WScript.Echo "SAP: o usuario ja esta logado em outro lugar; a suite desistiu (configuracao: parar e avisar)."
    WScript.Quit 13
  End If
  If modo <> "derrubar" And ExisteCampo("wnd[1]/usr/radMULTI_LOGON_OPT2") Then
    sess.findById("wnd[1]/usr/radMULTI_LOGON_OPT2").select
    sess.findById("wnd[1]").sendVKey 0
    WScript.Echo "SAP: o usuario ja estava logado em outro lugar; entrou junto, sem derrubar o outro acesso."
  Else
    sess.findById("wnd[1]/usr/radMULTI_LOGON_OPT1").select
    sess.findById("wnd[1]").sendVKey 0
    WScript.Echo "SAP: o usuario ja estava logado em outro lugar; o outro acesso foi encerrado as " & FormatDateTime(Now, vbShortTime) & "."
  End If
  WScript.Sleep 2000
  If ExisteCampo("wnd[1]/usr/radMULTI_LOGON_OPT1") Then
    WScript.Echo "SAP: a janela de logon multiplo nao fechou."
    WScript.Quit 14
  End If
End Sub
