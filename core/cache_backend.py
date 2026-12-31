"""
Cache em arquivo que não guarda resultado calculado sobre dados velhos.

O cache dos relatórios não expira (CACHE_TTL_SEGUNDOS = None em
core/views/romaneios.py): uma entrada só sai num `cache.clear()` — feito ao
importar e ao trocar a cópia local (core/db_sync.py). Isso deixava uma janela:
uma leitura que começou ANTES de uma escrita (ou antes da troca da cópia
local) calcula sobre o dado antigo, termina DEPOIS do `clear()` e grava o
resultado velho, que então ficava servido indefinidamente. Era uma das formas
de "importei a ZCP015 e o relatório não mudou".

A regra aqui: a requisição guarda a versão dos dados com que começou (ver
core/middleware.py::RoteamentoBancoMiddleware); se a versão mudou até o
momento de gravar no cache, não grava. A resposta daquela requisição em si
segue normal — só não vira cache. Fora de requisição (thread de sync,
management command) não há versão registrada e o cache funciona como sempre.
"""
from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.cache.backends.filebased import FileBasedCache


def _dados_mudaram_nesta_requisicao():
    from core.db_sync import versao_dados
    from core.middleware import _contexto_requisicao
    inicio = getattr(_contexto_requisicao, "versao_dados", None)
    return inicio is not None and inicio != versao_dados()


class FileBasedCacheVersaoDados(FileBasedCache):
    def set(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        if _dados_mudaram_nesta_requisicao():
            return
        super().set(key, value, timeout, version)

    def add(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        if _dados_mudaram_nesta_requisicao():
            return False
        return super().add(key, value, timeout, version)

    def set_many(self, data, timeout=DEFAULT_TIMEOUT, version=None):
        if _dados_mudaram_nesta_requisicao():
            return list(data)
        return super().set_many(data, timeout, version)
