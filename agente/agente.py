"""
NexoDesk - Agente (roda no PC de casa)

Transmite a tela e recebe mouse/teclado, sempre através do servidor.
A janela do console fica aberta enquanto o agente roda: assim é sempre
visível que o PC está disponível para acesso remoto. Feche-a para parar.

Configuração em config.json (na mesma pasta):
  {
    "servidor": "wss://seu-app.onrender.com",
    "senha": "a mesma senha do servidor"
  }
"""
import asyncio
import ctypes
import hashlib
import io
import json
import sys
import time
from pathlib import Path

import mss
import websockets
from PIL import Image
from pynput.keyboard import Controller as Teclado, Key, KeyCode
from pynput.mouse import Button, Controller as Mouse

# Faz o Windows informar o tamanho real da tela (sem escala de DPI),
# para o clique cair no lugar certo em telas com zoom 125%/150%.
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

PASTA = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
if not (PASTA / "config.json").exists():
    raise SystemExit("Falta o config.json. Copie config.exemplo.json para config.json e preencha servidor e senha.")
CONFIG = json.loads((PASTA / "config.json").read_text(encoding="utf-8"))
SERVIDOR = CONFIG["servidor"].rstrip("/") + "/ws/agente"
SENHA = CONFIG["senha"]
FPS_MAX = CONFIG.get("fps_max", 15)
LARGURA_MAX = CONFIG.get("largura_max", 1366)
EM_VOO_MAX = CONFIG.get("quadros_em_voo", 3)  # quadros enviados sem esperar confirmação

mouse = Mouse()
teclado = Teclado()
BOTOES = {"left": Button.left, "right": Button.right, "middle": Button.middle}

TECLAS_ESPECIAIS = {
    "Enter": Key.enter, "Backspace": Key.backspace, "Tab": Key.tab, "Escape": Key.esc,
    "Delete": Key.delete, "Insert": Key.insert, "Home": Key.home, "End": Key.end,
    "PageUp": Key.page_up, "PageDown": Key.page_down,
    "ArrowUp": Key.up, "ArrowDown": Key.down, "ArrowLeft": Key.left, "ArrowRight": Key.right,
    "Shift": Key.shift, "Control": Key.ctrl, "Alt": Key.alt, "AltGraph": Key.alt_gr,
    "Meta": Key.cmd, "CapsLock": Key.caps_lock, "ContextMenu": Key.menu,
    " ": Key.space, "PrintScreen": Key.print_screen,
    **{f"F{i}": getattr(Key, f"f{i}") for i in range(1, 13)},
}
MODIFICADORES = [Key.shift, Key.ctrl, Key.alt, Key.alt_gr, Key.cmd]


def log(msg: str) -> None:
    print(time.strftime("[%H:%M:%S]"), msg, flush=True)


class Agente:
    def __init__(self):
        self.ws = None
        self.transmitindo = False
        self.em_voo = 0
        self.cond = None
        self.qualidade = 60
        self.tarefa_tela = None
        self.sct = None
        self.monitor = None
        self.ack_forcar = False

    # ---------- captura de tela ----------
    def capturar(self) -> tuple[bytes, str]:
        if self.sct is None:
            self.sct = (getattr(mss, "MSS", None) or mss.mss)()
            self.monitor = self.sct.monitors[1]  # tela principal
        shot = self.sct.grab(self.monitor)
        q = self.qualidade
        # amostra rápida p/ detectar mudança (inclui a qualidade: se mudar, reenvia)
        assinatura = hashlib.md5(shot.bgra[::97]).hexdigest() + f"-{q}"
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if img.width > LARGURA_MAX:
            altura = int(img.height * LARGURA_MAX / img.width)
            img = img.resize((LARGURA_MAX, altura), Image.BILINEAR, reducing_gap=2.0)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=q, optimize=False)
        return buf.getvalue(), assinatura

    async def loop_tela(self):
        ultima = None
        intervalo = 1 / FPS_MAX
        # thread própria para o mss (ele não pode trocar de thread)
        loop = asyncio.get_running_loop()
        from concurrent.futures import ThreadPoolExecutor
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            while self.transmitindo:
                inicio = time.monotonic()
                jpeg, assinatura = await loop.run_in_executor(executor, self.capturar)
                if assinatura != ultima or self.ack_forcar:
                    self.ack_forcar = False
                    ultima = assinatura
                    # só espera se já tiver muitos quadros "no caminho" (evita lag acumulado)
                    async with self.cond:
                        try:
                            await asyncio.wait_for(self.cond.wait_for(lambda: self.em_voo < EM_VOO_MAX), timeout=3)
                        except asyncio.TimeoutError:
                            self.em_voo = 0  # algum ack se perdeu; destrava
                        self.em_voo += 1
                    await self.ws.send(jpeg)
                espera = intervalo - (time.monotonic() - inicio)
                if espera > 0:
                    await asyncio.sleep(espera)
        finally:
            executor.shutdown(wait=False)

    def iniciar_tela(self):
        self.parar_tela()
        self.transmitindo = True
        self.ack_forcar = True
        self.em_voo = 0
        self.cond = asyncio.Condition()
        self.tarefa_tela = asyncio.create_task(self.loop_tela())

    def parar_tela(self):
        self.transmitindo = False
        if self.tarefa_tela:
            self.tarefa_tela.cancel()
            self.tarefa_tela = None

    # ---------- entrada ----------
    def ponto(self, m) -> tuple[int, int]:
        mon = self.monitor or {"left": 0, "top": 0, "width": 1920, "height": 1080}
        x = mon["left"] + int(float(m["x"]) * (mon["width"] - 1))
        y = mon["top"] + int(float(m["y"]) * (mon["height"] - 1))
        return x, y

    def tecla(self, m):
        key, code = m.get("key", ""), m.get("code", "")
        if key in TECLAS_ESPECIAIS:
            return TECLAS_ESPECIAIS[key]
        if len(key) == 1:
            atalho = m.get("ctrl") or m.get("meta") or (m.get("alt") and key.isascii())
            if atalho:
                # Ctrl+C, Alt+F4 etc.: usa a tecla física
                if code.startswith("Key"):
                    return KeyCode.from_char(code[3:].lower())
                if code.startswith("Digit"):
                    return KeyCode.from_char(code[5:])
                return KeyCode.from_char(key.lower())
            return "digitar"
        return None

    def tratar_entrada(self, m):
        t = m.get("tipo")
        if t == "mouse_move":
            mouse.position = self.ponto(m)
        elif t == "mouse_down":
            mouse.position = self.ponto(m)
            mouse.press(BOTOES.get(m.get("botao"), Button.left))
        elif t == "mouse_up":
            mouse.position = self.ponto(m)
            mouse.release(BOTOES.get(m.get("botao"), Button.left))
        elif t == "scroll":
            mouse.scroll(0, int(m.get("dy", 0)))
        elif t == "tecla_down":
            k = self.tecla(m)
            if k == "digitar":
                teclado.type(m["key"])  # respeita acentos e ç
            elif k is not None:
                teclado.press(k)
        elif t == "tecla_up":
            k = self.tecla(m)
            if k not in (None, "digitar"):
                teclado.release(k)
        elif t == "soltar_tudo":
            for k in MODIFICADORES:
                try:
                    teclado.release(k)
                except Exception:
                    pass

    # ---------- conexão ----------
    async def sessao(self):
        async with websockets.connect(SERVIDOR, max_size=None, ping_interval=20, open_timeout=60) as ws:
            self.ws = ws
            await ws.send(json.dumps({"senha": SENHA}))
            resp = json.loads(await ws.recv())
            if resp.get("tipo") != "ok":
                raise PermissionError(resp.get("msg", "Recusado pelo servidor"))
            log("Conectado ao servidor. PC disponível para acesso remoto.")
            try:
                async for bruto in ws:
                    if isinstance(bruto, bytes):
                        continue
                    m = json.loads(bruto)
                    t = m.get("tipo")
                    if t == "viewer_on":
                        log(">>> Sessão remota INICIADA")
                        self.iniciar_tela()
                    elif t == "viewer_off":
                        log("<<< Sessão remota encerrada")
                        self.parar_tela()
                        self.tratar_entrada({"tipo": "soltar_tudo"})
                    elif t == "ack":
                        if self.cond is not None:
                            async with self.cond:
                                self.em_voo = max(0, self.em_voo - 1)
                                self.cond.notify_all()
                    elif t == "qualidade":
                        self.qualidade = max(20, min(90, int(m.get("valor", 60))))
                    else:
                        try:
                            self.tratar_entrada(m)
                        except Exception as e:
                            log(f"Erro na entrada: {e}")
            finally:
                self.parar_tela()

    async def rodar(self):
        log(f"NexoDesk agente iniciando — servidor: {SERVIDOR}")
        espera = 2
        while True:
            try:
                await self.sessao()
                espera = 2
            except PermissionError as e:
                log(f"Servidor recusou: {e}. Confira a senha no config.json.")
                espera = 60
            except Exception as e:
                log(f"Sem conexão ({type(e).__name__}). Tentando de novo em {espera}s…")
            await asyncio.sleep(espera)
            espera = min(espera * 2, 30)


if __name__ == "__main__":
    try:
        asyncio.run(Agente().rodar())
    except KeyboardInterrupt:
        log("Encerrado.")
