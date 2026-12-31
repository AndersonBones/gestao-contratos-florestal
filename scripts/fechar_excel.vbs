' Fecha, SEM salvar, a planilha passada (caminho completo) no Excel que a
' estiver usando - o SAP abre o Excel sozinho depois do export (&XXL), e com a
' planilha aberta o tratamento nao consegue regravar o arquivo nem o SAP
' consegue substitui-lo na proxima vez.
' Fecha so ESSA planilha: as outras que o usuario tiver abertas ficam. Se o
' Excel ficar sem nenhuma planilha (fora a PERSONAL.XLSB), fecha o Excel.
' Uso: cscript //nologo fechar_excel.vbs "C:\Temp\ZCP015.xlsx"
'
' 07/12/2026: procura a planilha no Excel JA ABERTO (GetObject(, "Excel.
' Application") e a lista de pastas). Antes era GetObject(caminho): quando o
' Excel aberto nao estava na tabela de objetos do Windows, o COM abria OUTRO
' Excel, oculto, que travava no aviso "arquivo em uso" - e o script nunca
' voltava (a suite agora trata uma copia e nao depende deste fechamento).
Option Explicit
Dim caminho, wb, alvo, app, nome, i, restantes
If WScript.Arguments.Count < 1 Then WScript.Echo "Uso: fechar_excel.vbs <planilha>" : WScript.Quit 2
caminho = WScript.Arguments(0)

On Error Resume Next
Set app = GetObject(, "Excel.Application")
If Err.Number <> 0 Then
  WScript.Echo "Excel: nenhum Excel aberto acessivel (" & Err.Description & ")"
  WScript.Quit 3
End If
Set alvo = Nothing
For Each wb In app.Workbooks
  If LCase(wb.FullName) = LCase(caminho) Then Set alvo = wb
Next
If alvo Is Nothing Then
  WScript.Echo "Excel: " & caminho & " nao esta aberta neste Excel"
  WScript.Quit 3
End If
nome = alvo.Name
app.DisplayAlerts = False
alvo.Close False
If Err.Number <> 0 Then
  WScript.Echo "Excel: nao conseguiu fechar " & nome & " (" & Err.Description & ")"
  app.DisplayAlerts = True
  WScript.Quit 4
End If
WScript.Echo "Excel: fechada " & nome

restantes = 0
For i = 1 To app.Workbooks.Count
  If UCase(Left(app.Workbooks(i).Name, 8)) <> "PERSONAL" Then restantes = restantes + 1
Next
If restantes = 0 Then
  app.Quit
  WScript.Echo "Excel: fechado (sem outras planilhas abertas)"
Else
  app.DisplayAlerts = True
End If
WScript.Quit 0
