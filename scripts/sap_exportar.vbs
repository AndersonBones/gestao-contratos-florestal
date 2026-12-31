' Suite de atualizacao das bases (core/services/suite_bases.py): exporta UMA
' base do SAP para planilha, a partir do script gravado pelo usuario em
' 29/11/2026 (variante do usuario 3001, periodo do dia informado ate 31/12/2099;
' ZSD033N com o layout /ABONES; exportacao "Planilha" do ALV).
'
' Uso: cscript //nologo sap_exportar.vbs <ZCP015|ZSD033N> <DDMMAAAA inicio> <pasta> <arquivo.xlsx> [conexao]
' Com [conexao], usa a conexao com essa descricao no SAP Logon (nao a primeira
' aberta: a pessoa pode ter outra, de QAS, aberta antes).
'
' Diferenca da gravacao: abre uma JANELA PROPRIA do SAP (CreateSession) e a
' fecha no fim, para nao tirar da tela a sessao em que a pessoa esta trabalhando.
' Saida 0 = exportou; 2x = erro (a mensagem sai no registro da suite).
Option Explicit
Dim base, inicio, pasta, arquivo, desc, SapGuiAuto, application, connection, session, antes, t, n, i

If WScript.Arguments.Count < 4 Then
  WScript.Echo "Uso: sap_exportar.vbs <ZCP015|ZSD033N> <DDMMAAAA> <pasta> <arquivo.xlsx>"
  WScript.Quit 20
End If
base = UCase(WScript.Arguments(0))
inicio = WScript.Arguments(1)
pasta = WScript.Arguments(2)
arquivo = WScript.Arguments(3)
desc = ""
If WScript.Arguments.Count >= 5 Then desc = WScript.Arguments(4)

On Error Resume Next
Set SapGuiAuto = GetObject("SAPGUI")
Set application = SapGuiAuto.GetScriptingEngine
If Err.Number <> 0 Then WScript.Echo "SAP nao esta aberto: " & Err.Description : WScript.Quit 21
If desc = "" Then
  Set connection = application.Children(0)
  If Err.Number <> 0 Then WScript.Echo "Nenhuma conexao do SAP aberta." : WScript.Quit 22
Else
  Set connection = Nothing
  For i = 0 To application.Children.Count - 1
    ' CInt(i): com o contador do laco direto o SAP responde "Bad index type"
    ' (erro 618, escondido pelo On Error) - conferido 13/12/2026.
    If application.Children(CInt(i)).Description = desc Then Set connection = application.Children(CInt(i))
  Next
  If connection Is Nothing Then WScript.Echo "A conexao '" & desc & "' nao esta aberta no SAP Logon." : WScript.Quit 22
End If
Err.Clear

' Janela propria: cria a sessao e pega a ultima da lista.
antes = connection.Children.Count
connection.Children(0).CreateSession
For t = 1 To 30
  WScript.Sleep 1000
  If connection.Children.Count > antes Then Exit For
Next
If connection.Children.Count <= antes Then WScript.Echo "O SAP nao abriu uma janela nova (limite de sessoes?)." : WScript.Quit 23
Set session = connection.Children(connection.Children.Count - 1)
Err.Clear

Sub Falha(codigo, texto)
  Dim msg
  On Error Resume Next
  msg = ""
  msg = session.findById("wnd[0]/sbar").Text
  WScript.Echo base & ": " & texto & IIf(msg <> "", " | SAP: " & msg, "")
  Fechar
  WScript.Quit codigo
End Sub

Function IIf(c, a, b)
  If c Then IIf = a Else IIf = b
End Function

Sub Fechar()
  On Error Resume Next
  session.findById("wnd[0]/tbar[0]/okcd").text = "/i"
  session.findById("wnd[0]").sendVKey 0
End Sub

session.findById("wnd[0]").maximize
session.findById("wnd[0]/tbar[0]/okcd").text = "/N" & base
session.findById("wnd[0]").sendVKey 0
' Obter variante (do usuario 3001)
session.findById("wnd[0]/tbar[1]/btn[17]").press
session.findById("wnd[1]/usr/txtENAME-LOW").text = "3001"
session.findById("wnd[1]/tbar[0]/btn[8]").press
If Err.Number <> 0 Then Falha 24, "nao carregou a variante do usuario 3001."

If base = "ZCP015" Then
  session.findById("wnd[0]/usr/ctxtS_DT_ROM-LOW").text = inicio
  session.findById("wnd[0]/usr/ctxtS_DT_ROM-HIGH").text = "31122099"
ElseIf base = "ZSD033N" Then
  session.findById("wnd[0]/usr/ctxtS_DOCDAT-LOW").text = inicio
  session.findById("wnd[0]/usr/ctxtS_DOCDAT-HIGH").text = "31122099"
  session.findById("wnd[0]/usr/ctxtP_VARI").text = "/ABONES"
Else
  Falha 20, "base desconhecida."
End If
If Err.Number <> 0 Then Falha 25, "a tela de selecao mudou (campo de data nao encontrado)."

' Executar (F8) e esperar o relatorio
session.findById("wnd[0]/tbar[1]/btn[8]").press
Err.Clear
session.findById("wnd[0]/usr/shell").pressToolbarContextButton "&MB_EXPORT"
If Err.Number <> 0 Then Falha 26, "o relatorio nao trouxe a lista (sem dados no periodo?)."
session.findById("wnd[0]/usr/shell").selectContextMenuItem "&XXL"

If base = "ZCP015" Then
  ' Dialogo "Exportar como" do ALV (como na gravacao)
  session.findById("wnd[1]/usr/ssubSUB_CONFIGURATION:SAPLSALV_GUI_CUL_EXPORT_AS:0512/txtGS_EXPORT-FILE_NAME").text = Replace(arquivo, ".xlsx", "")
  session.findById("wnd[1]").sendVKey 0
Else
  session.findById("wnd[1]/tbar[0]/btn[20]").press
End If
' Dialogo de salvar: pasta e nome explicitos (a gravacao dependia da ultima pasta usada)
Err.Clear
session.findById("wnd[1]/usr/ctxtDY_PATH").text = pasta
Err.Clear
session.findById("wnd[1]/usr/ctxtDY_FILENAME").text = arquivo
Err.Clear
session.findById("wnd[1]/tbar[0]/btn[11]").press
If Err.Number <> 0 Then Falha 27, "nao conseguiu salvar a planilha."

' Volta para o menu e fecha a janela propria
Fechar
WScript.Echo base & ": exportado para " & pasta & "\" & arquivo
WScript.Quit 0
