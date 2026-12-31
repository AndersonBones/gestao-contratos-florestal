"""
Camada de serviço: regra de negócio que não é view nem model.

Este arquivo precisa existir mesmo vazio. `server_entry.spec` coleta os
submódulos de `core` com `collect_submodules("core")`, e um namespace package
implícito (sem __init__.py) não é coletado de forma confiável no build
congelado — daria o clássico "funciona em dev e quebra no .exe".
"""
