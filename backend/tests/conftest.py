"""O app recusa escrita sem `X-NVS: 1` (bloqueio de origem, C4). Os testes falam como as telas do NVS:
todo TestClient já sai com o cabeçalho. Teste que quer o pedido "de fora" apaga com `del c.headers["X-NVS"]`."""
from starlette.testclient import TestClient

_init_original = TestClient.__init__


def _init_como_tela_do_nvs(self, *args, **kwargs):
    _init_original(self, *args, **kwargs)
    self.headers["X-NVS"] = "1"


TestClient.__init__ = _init_como_tela_do_nvs
